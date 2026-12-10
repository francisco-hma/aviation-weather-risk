"""Phase 7 panel, T2: the read-only readers, the schemas of the site files and the synthetic day (plan 5.1, 5.2, 5.4).

Tests 1, 2 and 5 of 5.4 are here: nothing frozen changes, the panel opens nothing, and these tests never touch the network.
"""
import ast
import copy
import hashlib
import json
import shutil
import socket
import subprocess
from pathlib import Path

import numpy as np
import panel_factory as fac  # tests/panel_factory.py: the synthetic day (tests/ is on sys.path)
import pytest

from awr import prospective as pr
from awr.panel import inputs as pin
from awr.panel import schema as sch
from awr.prospective_common import REPO

PANEL_DIR = REPO / "awr" / "panel"
REAL = pin.PanelPaths.default()


# --------------------------------------------------------------------------- guards (5.4: tests 1 and 5)
@pytest.fixture(autouse=True, scope="module")
def frozen_files_unchanged():
    """Test 1: the SHA-256 of every frozen file is the same before and after this battery (and the frozen one)."""
    before = pin.current_code_sha256(REAL)
    assert pin.frozen_code_mismatches(REAL) == [], "a frozen file differs from code_sha256 before the tests start"
    yield
    assert pin.current_code_sha256(REAL) == before, "this battery changed a frozen file"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Test 5: any attempt to connect fails the test."""
    def boom(*a, **k):
        raise AssertionError("the panel's tests do not touch the network")
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "create_connection", boom)


@pytest.fixture
def day(tmp_path):
    return fac.make_day(tmp_path)


def tree_hash(root: Path) -> dict:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


# =========================================================================== the synthetic day
def test_every_site_file_of_the_synthetic_day_validates(day):
    files = fac.site_files(day)
    assert set(sch.kind_of(k) for k in files) == set(sch.KINDS) - {"nowcast"}  # phase 8, not a file of the day
    for key, obj in files.items():
        sch.validate(sch.kind_of(key), obj, key)


def test_synthetic_day_round_trips_through_the_js_envelope(day):
    for key, obj in fac.site_files(day).items():
        text = sch.to_js(key, obj)
        assert text.startswith("window.AWR=window.AWR||{data:{}};")
        k2, o2 = sch.validate_js(text)
        assert (k2, o2) == (key, json.loads(sch.dumps(obj)))
        assert sch.to_js(key, o2) == text  # deterministic bytes


def test_synthetic_manifests_pass_the_real_manifest_reader(day):
    for risk in pin.MANIFEST_RISKS:
        man = pr.read_manifest(pin.manifest_path(day.paths, risk, day.pass_date))
        assert man["risk"] == risk and set(man["arms"]) >= {"A0", "B", "C"}


def test_synthetic_cells_pass_panel_cells_check(day):
    pin.cells_check(day.paths)
    cells = pin.read_cells(day.paths)
    by = {c["cell"]: c for c in cells["cells"]}
    assert by["LEBL|wind"]["field1"] == "demostrada (test cerrado)"
    assert len(cells["cells"]) == 12 + 10  # wind in 12 airports, fog in 10


# =========================================================================== schema
def test_the_slider_and_airports_are_the_plans():
    from awr import frozen_refs
    assert tuple(frozen_refs.WIND_LEADS) == sch.WIND_LEADS and len(sch.WIND_LEADS) == 22
    assert len(sch.AIRPORTS) == 12 and len(set(sch.AIRPORTS)) == 12


@pytest.mark.parametrize("kind", ["meta", "surface", "upper", "obs", "score", "seals", "verification"])
def test_unknown_schema_version_and_unknown_keys_are_refused(day, kind):
    obj = next(o for k, o in fac.site_files(day).items() if sch.kind_of(k) == kind)
    bad = copy.deepcopy(obj)
    bad["schema"] = 2
    with pytest.raises(sch.PanelSchemaError, match="schema version"):
        sch.validate(kind, bad)
    bad = copy.deepcopy(obj)
    bad["surprise"] = 1
    with pytest.raises(sch.PanelSchemaError, match="unknown keys"):
        sch.validate(kind, bad)
    bad = copy.deepcopy(obj)
    bad["kind"] = "other"
    with pytest.raises(sch.PanelSchemaError, match="kind"):
        sch.validate(kind, bad)
    with pytest.raises(sch.PanelSchemaError, match="unknown kind"):
        sch.validate("nope", obj)


def surface_of(day):
    return fac.surface_file(day)


def test_surface_rules(day):
    ok = surface_of(day)
    sch.validate("surface", ok)
    # an airport not in the manifest is 'no data', carries no series, and says why
    assert ok["airports"]["LEMD"]["status"] == "no_data"
    bad = copy.deepcopy(ok)
    bad["airports"]["LEMD"].pop("reason")
    with pytest.raises(sch.PanelSchemaError, match="reason"):
        sch.validate("surface", bad)
    bad = copy.deepcopy(ok)
    bad["airports"]["LEMD"]["wind"] = ok["airports"]["LEBL"]["wind"]
    with pytest.raises(sch.PanelSchemaError, match="no series"):
        sch.validate("surface", bad)
    # the switch exists for every airport: arms of the series equal the arms listed, the default one is among them
    bad = copy.deepcopy(ok)
    bad["airports"]["LEBL"]["wind"]["default_arm"] = "P"
    with pytest.raises(sch.PanelSchemaError, match="default_arm"):
        sch.validate("surface", bad)
    bad = copy.deepcopy(ok)
    bad["airports"]["LEBL"]["wind"]["p"].pop("B")
    with pytest.raises(sch.PanelSchemaError, match="missing keys"):
        sch.validate("surface", bad)
    bad = copy.deepcopy(ok)
    bad["airports"]["LEBL"]["wind"]["p"]["A0"][3] = 1.2
    with pytest.raises(sch.PanelSchemaError, match="outside"):
        sch.validate("surface", bad)
    bad = copy.deepcopy(ok)
    bad["airports"]["LEBL"]["wind"]["p"]["A0"] = bad["airports"]["LEBL"]["wind"]["p"]["A0"][:-1]
    with pytest.raises(sch.PanelSchemaError, match="22 values"):
        sch.validate("surface", bad)
    bad = copy.deepcopy(ok)
    bad["valid_times"][0] = bad["valid_times"][1]
    with pytest.raises(sch.PanelSchemaError, match="init time"):
        sch.validate("surface", bad)
    bad = copy.deepcopy(ok)
    bad["airports"]["LEBL"]["wind"]["tiles"]["A0"][0].update(max_p=None, color="red")
    with pytest.raises(sch.PanelSchemaError, match="grey"):
        sch.validate("surface", bad)
    bad = copy.deepcopy(ok)
    bad["airports"]["ZZZZ"] = bad["airports"]["LEBL"]
    with pytest.raises(sch.PanelSchemaError, match="ZZZZ"):
        sch.validate("surface", bad)


def test_the_default_arm_of_canary_wind_is_the_one_the_sealed_rule_serves(day):
    ap = surface_of(day)["airports"]  # decision of Francisco, 2026-12-10: the sealed rule serves A0 at GCLP and GCTS
    assert ap["GCLP"]["wind"]["default_arm"] == "A0" and "posthoc" not in ap["GCLP"]["wind"]  # E-3 is superseded
    assert ap["GCTS"]["wind"]["default_arm"] == "A0" and ap["GCTS"]["wind"]["served_arm"] == "A0"


def test_upper_rules(day):
    ok = fac.upper_file(day)
    sch.validate("upper", ok)
    bad = copy.deepcopy(ok)
    c = next(ly for ly in bad["layers"] if ly["risk"] == "contrails")
    c["lead_h"] = 48  # the contrail model only distinguishes 24 and 36 h: nothing is drawn outside them
    with pytest.raises(sch.PanelSchemaError, match="not drawn"):
        sch.validate("upper", bad)
    bad = copy.deepcopy(ok)
    bad["layers"][0]["grid"] = bad["layers"][0]["grid"][:-8]
    with pytest.raises(sch.PanelSchemaError):
        sch.validate("upper", bad)
    bad = copy.deepcopy(ok)
    bad["layers"].append(copy.deepcopy(bad["layers"][0]))
    with pytest.raises(sch.PanelSchemaError, match="twice"):
        sch.validate("upper", bad)
    bad = copy.deepcopy(ok)
    bad["domain"]["nlon"] = 50
    with pytest.raises(sch.PanelSchemaError, match="nlat and nlon"):
        sch.validate("upper", bad)
    bad = copy.deepcopy(ok)
    bad["layers"][0]["unit"] = "hPa"
    with pytest.raises(sch.PanelSchemaError, match="flight levels"):
        sch.validate("upper", bad)
    # outside 24-48 h the layer is marked as not verified (the web side hatches it)
    assert any(not ly["verified"] for ly in ok["layers"]) and any(ly["verified"] for ly in ok["layers"])


def test_meta_stage_one_has_no_upper_file(day):
    sch.validate("meta", fac.meta_file(day, stage=1))
    bad = fac.meta_file(day, stage=1)
    bad["files"]["upper"] = "a" * 64
    with pytest.raises(sch.PanelSchemaError, match="stage 1"):
        sch.validate("meta", bad)
    bad = fac.meta_file(day)
    bad["pass_date"] = "20261216"
    with pytest.raises(sch.PanelSchemaError, match="00 UTC"):
        sch.validate("meta", bad)


def test_score_is_provisional_and_needs_the_minimum_sample():
    ok = fac.score_file()
    sch.validate("score", ok)
    assert [r["sufficient"] for r in ok["rows"]] == [True, False, False]
    bad = copy.deepcopy(ok)
    bad["provisional"] = False
    with pytest.raises(sch.PanelSchemaError, match="true"):
        sch.validate("score", bad)
    bad = copy.deepcopy(ok)
    bad["rows"][1]["bss"] = 0.3  # 4 events: no BSS
    with pytest.raises(sch.PanelSchemaError, match="no BSS"):
        sch.validate("score", bad)
    bad = copy.deepcopy(ok)
    bad["rows"][1]["sufficient"] = True
    with pytest.raises(sch.PanelSchemaError, match="sufficient"):
        sch.validate("score", bad)
    bad = copy.deepcopy(ok)
    bad["rows"][0]["risk"] = "icing"  # there is no truth aloft over Spain
    with pytest.raises(sch.PanelSchemaError, match="icing"):
        sch.validate("score", bad)


def test_obs_labels_and_month():
    ok = fac.obs_file()
    sch.validate("obs", ok)
    bad = copy.deepcopy(ok)
    bad["wind"]["label"][0] = 2
    with pytest.raises(sch.PanelSchemaError, match="0, 1 or null"):
        sch.validate("obs", bad)
    bad = copy.deepcopy(ok)
    bad["wind"]["valid_times"][0] = "2027-01-01T00:00:00Z"
    with pytest.raises(sch.PanelSchemaError, match="outside the month"):
        sch.validate("obs", bad)


def test_every_verification_block_names_its_sources(day):
    ok = fac.verification_file()
    sch.validate("verification", ok)
    bad = copy.deepcopy(ok)
    bad["blocks"][0]["sources"] = []
    with pytest.raises(sch.PanelSchemaError, match="sources"):
        sch.validate("verification", bad)


def test_nothing_private_leaves_in_a_file(day):
    for text in ("/Users/someone/data/x.parquet", "~/data/x", "see /home/u/x"):
        bad = fac.verification_file()
        bad["blocks"][0]["sources"] = [text]
        with pytest.raises(sch.PanelSchemaError, match="private|absolute"):
            sch.validate("verification", bad)
    bad = fac.verification_file()
    bad["blocks"][1]["sources"] = ["/var/folders/x/y"]
    with pytest.raises(sch.PanelSchemaError, match="absolute"):
        sch.validate("verification", bad)


def test_grid_codec_round_trips_to_the_whole_percent():
    g = np.array([[0.0, 0.004, 0.5], [0.996, 1.0, np.nan]])
    out = sch.decode_pct(sch.encode_pct(g), 2, 3)
    assert np.allclose(out[~np.isnan(g)], np.round(g[~np.isnan(g)], 2)) and np.isnan(out[1, 2])
    s = np.array([[-130.0, -3.4, 0.0], [12.6, 127.0, np.nan]])
    o = sch.decode_signed(sch.encode_signed(s), 2, 3)
    assert list(o[0]) == [-127, -3, 0] and list(o[1][:2]) == [13, 127] and np.isnan(o[1, 2])
    with pytest.raises(sch.PanelSchemaError):
        sch.decode_pct(sch.encode_pct(g), 3, 3)  # wrong size
    import base64
    with pytest.raises(sch.PanelSchemaError):
        sch.decode_pct(base64.b64encode(bytes([101, 5])).decode(), 1, 2)  # 101 is neither % nor no-data


def test_js_envelope_rejects_what_is_not_an_assignment():
    with pytest.raises(sch.PanelSchemaError):
        sch.from_js("alert(1)")
    with pytest.raises(sch.PanelSchemaError):
        sch.to_js("/abs/key", {})
    with pytest.raises(sch.PanelSchemaError):
        sch.to_js("a/../b", {})
    with pytest.raises(sch.PanelSchemaError):
        sch.kind_of("days/20261215/other")


# =========================================================================== readers: manifests
def test_read_manifest_and_series(day):
    m = pin.read_manifest(day.paths, "wind", day.pass_date)
    assert m.risk == "wind" and not m.rehearsal and len(m.sha256) == 64
    assert m.sites() == sorted(fac.NEW_AIRPORTS) and m.arms_of("LEBL") == ["A0", "B", "C"] and m.arms_of("LEMD") == []
    s = m.series("LEBL", "B")
    assert len(s) == 22 and s == [fac.prob("LEBL", lead, "B") for lead in sch.WIND_LEADS]
    assert m.series("LEMD", "A0") == [None] * 22  # not in the manifest: no data, never filled
    assert m.series("LEBL", "A1") == [None] * 22  # an arm that is not in the manifest
    f = pin.read_manifest(day.paths, "fog", day.pass_date)
    assert f.night("LEBL", "A0") == fac.prob("LEBL", 24, "A0") and f.night("LEMD", "A0") is None


def test_seal_all_twelve_airports(tmp_path):
    d = fac.make_day(tmp_path, sealed=sch.AIRPORTS)
    assert pin.read_manifest(d.paths, "wind", d.pass_date).sites() == sorted(sch.AIRPORTS)
    assert fac.surface_file(d)["airports"]["LEMD"]["status"] == "ok"


def test_manifest_with_an_arm_missing_is_refused(tmp_path):
    d = fac.make_day(tmp_path, drop_arm="B")
    with pytest.raises(pin.PanelInputError, match="arms"):
        pin.read_manifest(d.paths, "wind", d.pass_date)


def test_manifest_with_an_unknown_schema_is_refused(day):
    path = pin.manifest_path(day.paths, "wind", day.pass_date)
    man = json.loads(path.read_text())
    man["schema"] = 99
    path.write_text(json.dumps(man))
    with pytest.raises(pin.PanelInputError, match="schema"):
        pin.read_manifest(day.paths, "wind", day.pass_date)


def test_manifest_that_does_not_belong_to_its_file_is_refused(day):
    p = pin.manifest_path(day.paths, "wind", day.pass_date)
    other = p.with_name("20261216.json")
    shutil.copy(p, other)
    with pytest.raises(pin.PanelInputError, match="not the file"):
        pin.read_manifest(day.paths, "wind", "20261216")


def test_manifest_with_a_foreign_airport_or_lead_is_refused(day):
    path = pin.manifest_path(day.paths, "wind", day.pass_date)
    man = json.loads(path.read_text())
    man["cases"][0]["site"] = "LEXX"
    path.write_text(json.dumps(man))
    with pytest.raises(pin.PanelInputError, match="LEXX"):
        pin.read_manifest(day.paths, "wind", day.pass_date)
    man["cases"][0]["site"] = "LEBL"
    man["cases"][0]["lead_h"] = 6
    man["cases"][0]["valid_time"] = "2026-12-15T06:00:00Z"
    man["cases"][0]["deadline"] = "2026-12-15T03:00:00Z"
    path.write_text(json.dumps(man))
    with pytest.raises(pin.PanelInputError, match="lead"):
        pin.read_manifest(day.paths, "wind", day.pass_date)


def test_missing_manifest_and_unknown_risk(day):
    with pytest.raises(pin.PanelInputError, match="no wind manifest"):
        pin.read_manifest(day.paths, "wind", "20200101")
    with pytest.raises(pin.PanelInputError, match="icing"):
        pin.read_manifest(day.paths, "icing", day.pass_date)


def test_pass_dates_witness_and_lost_passes(day):
    assert pin.list_pass_dates(day.paths, "wind") == [day.pass_date] and pin.latest_pass_date(day.paths) == day.pass_date
    assert pin.capture_done(day.paths, day.pass_date) and not pin.capture_done(day.paths, "20261216")
    assert pin.read_lost_passes(day.paths, "wind") == []
    pr.register_missed(day.paths.receipts, "wind", "20261214", "machine_off", "laptop asleep")
    assert pin.read_lost_passes(day.paths, "wind")[0]["cause"] == "machine_off"


# =========================================================================== readers: members, METAR, results
def test_read_members_filters_the_run_and_checks_columns(day):
    for model, n in fac.EXPECTED_MEMBERS.items():
        df = pin.read_members(day.paths, model, "LEBL", day.pass_date)
        assert len(df) == n * len(fac.MEMBER_LEADS) and set(df["lead_h"]) == set(fac.MEMBER_LEADS)
    assert pin.read_members(day.paths, "ifs", "LEBL", "20261101").empty  # no file for that month
    assert pin.read_members(day.paths, "ifs", "LEBL", "20261216").empty  # file exists, run not in it
    with pytest.raises(pin.PanelInputError):
        pin.read_members(day.paths, "aifs", "LEBL", day.pass_date)
    with pytest.raises(pin.PanelInputError):
        pin.read_members(day.paths, "ifs", "LEXX", day.pass_date)


def test_read_metar(day):
    m = pin.read_metar(day.paths, "LEBL")
    assert list(m.columns[:3]) == ["valid", "drct", "sknt"] and m["valid"].is_monotonic_increasing and len(m) == 2 * (48 + 96) + 1  # one report every 30 minutes
    assert pin.read_metar(day.paths, "LEMD")["valid"].dt.tz is not None
    import pandas as pd
    p = day.paths.live / "metar" / "LEMD.parquet"
    pd.read_parquet(p).drop(columns=["vsby"]).to_parquet(p)
    with pytest.raises(pin.PanelInputError, match="vsby"):
        pin.read_metar(day.paths, "LEMD")
    p.unlink()
    assert pin.read_metar(day.paths, "LEMD").empty


def test_the_readers_write_nothing(day):
    before = tree_hash(day.root)
    pin.read_manifest(day.paths, "wind", day.pass_date)
    pin.read_manifest(day.paths, "fog", day.pass_date)
    pin.read_members(day.paths, "gefs", "LEBL", day.pass_date)
    pin.read_metar(day.paths, "LEBL")
    pin.read_cells(day.paths)
    pin.cells_check(day.paths)
    pin.read_lost_passes(day.paths, "fog")
    pin.read_event_assignment(day.paths)
    pin.read_windows(day.paths)
    assert tree_hash(day.root) == before


def test_result_files_are_read_through_an_allow_list():
    t = pin.read_result_table(REAL, "phase7/test/served.csv")
    assert {"hazard", "icao", "served"} <= set(t.columns)
    assert pin.read_result_json(REAL, "phase7/test/summary.json")["principal"]
    for rel in ("phase7/test/" + "test_predictions" + ".parquet", "phase7/custody_manifest.json", "phase7/custody/x.csv",
                "../README.md", "/etc/hosts", "phase7/test/../test/served.csv", "phase7/a0/wind_A0.json", "pirep/x.csv"):
        with pytest.raises(pin.PanelInputError, match="allow-list"):
            pin.read_result_table(REAL, rel)
    with pytest.raises(pin.PanelInputError, match="not a JSON"):
        pin.read_result_json(REAL, "phase7/test/served.csv")


def test_event_assignment_airports_runways_and_windows():
    ev = pin.read_event_assignment(REAL)
    assert ev["LEBL"] == "aip_lebl_dia" and ev["GCLP"] == "comun_20_10" and len(ev) == 10
    xy = pin.airport_coordinates(REAL)
    assert set(xy) == set(sch.AIRPORTS)
    assert xy["LEBL"] == pytest.approx((41.2969, 2.0783), abs=1e-3) and xy["GCLP"] == pytest.approx((27.9319, -15.3867), abs=1e-3)
    assert xy["LEMD"] == (40.4719, -3.5626)  # awr.config.SITES, frozen
    assert pin.parse_arp("393306N 0024420E. See AD 2-LEPA/LESJ ADC.")[0] == pytest.approx(39.5517, abs=1e-3)
    with pytest.raises(pin.PanelInputError):
        pin.parse_arp("nothing")
    d0 = pin.day0_of_risk(REAL, "wind")
    assert d0 is None or d0.strftime("%Y-%m-%d") >= "2026-12-03"


def test_cells_check_refuses_a_hand_edited_cells_file(day):
    p = day.paths.panel_cells_dir / "cells.json"
    cells = json.loads(p.read_text())
    cells["cells"][0]["field1"] = "confirmada"
    p.write_text(json.dumps(cells, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    with pytest.raises(pin.PanelInputError, match="not current"):
        pin.cells_check(day.paths)
    cells["cells"][0]["field1"] = "made up"
    p.write_text(json.dumps(cells))
    with pytest.raises(pin.PanelInputError, match="vocabulary"):
        pin.read_cells(day.paths)


def test_missing_cells_file_is_an_error(tmp_path):
    paths = pin.PanelPaths(repo=REPO, results=tmp_path, live=tmp_path, receipts=tmp_path)
    with pytest.raises(pin.PanelInputError):
        pin.read_cells(paths)
    assert pin.read_windows(paths) is None and pin.day0_of_risk(paths, "wind") is None
    with pytest.raises(pin.PanelInputError):
        pin.cells_check(paths)


def test_disk_guard(tmp_path):
    assert pin.check_free_space(tmp_path / "does" / "not" / "exist", 0.0) >= 0
    with pytest.raises(pin.PanelInputError, match="GB free"):
        pin.check_free_space(tmp_path, 1e9)


# =========================================================================== 5.4: isolation
FORBIDDEN_IMPORTS = ("awr.prospective_eval", "awr.prospective_blind", "awr.m4_entry", "awr.custody", "awr.receipts",
                     "awr.prospective_pass", "awr.sources.pirep", "awr.sources.igra", "awr.sources.opensky")
NETWORK_MODULES = ("requests", "urllib", "socket", "http", "boto3", "s3fs", "fsspec", "aiohttp", "httpx", "ftplib")
MAY_USE_NETWORK = {"upper_display"}  # T7 reads GEFS from S3 (the only download of the panel)


def panel_modules():
    return sorted(PANEL_DIR.glob("*.py"))


def imports_of(path: Path) -> set[str]:
    out = set()
    for n in ast.walk(ast.parse(path.read_text())):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            base = ("." * n.level) + (n.module or "")
            out.add(base)
            out |= {f"{base}.{a.name}" for a in n.names}
    return out


def code_strings(path: Path) -> list[str]:
    """String constants of a module that are not docstrings."""
    tree = ast.parse(path.read_text())
    docs = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.body \
                and isinstance(n.body[0], ast.Expr) and isinstance(getattr(n.body[0], "value", None), ast.Constant):
            docs.add(id(n.body[0].value))
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


def test_the_panel_opens_nothing():
    mods = panel_modules()
    assert {m.stem for m in mods} >= {"__init__", "inputs", "schema"}
    for m in mods:
        imps = imports_of(m)
        bad = sorted(i for i in imps if any(i == f or i.startswith(f + ".") for f in FORBIDDEN_IMPORTS))
        assert not bad, f"{m.name} imports what opens or writes things: {bad}"
        for s in code_strings(m):
            assert "test_predictions" not in s and "custody" not in s.lower(), f"{m.name}: a closed file named in code: {s[:50]!r}"
            assert not any(w in s.lower() for w in ("pirep", "igra", "sounding")) or m.stem == "labels", \
                f"{m.name}: names a closed label source: {s[:50]!r}"


def test_the_panel_asks_for_no_url_and_imports_no_network_module():
    for m in panel_modules():
        if m.stem in MAY_USE_NETWORK:
            continue
        bad = sorted(i for i in imports_of(m) if i.split(".")[0] in NETWORK_MODULES)
        assert not bad, f"{m.name} imports a network module: {bad}"
        urls = [s for s in code_strings(m) if s.startswith(("http://", "https://", "s3://"))]
        assert not urls or m.stem in ("site", "labels"), f"{m.name} can request: {urls}"


def test_the_only_dependencies_of_the_readers_are_read_only_modules():
    assert imports_of(PANEL_DIR / "schema.py").isdisjoint({"awr.prospective", "awr.panel_cells", "awr.panel.inputs"})
    assert "awr.prospective" in imports_of(PANEL_DIR / "inputs.py")  # its manifest reader, reused as it is


def test_no_frozen_file_is_modified_in_the_working_tree():
    """Test 1, second half: git sees no change in any file of ``code_sha256``, and the panel only adds files."""
    frozen = sorted(pin.frozen_code_sha256(REAL))
    try:
        r = subprocess.run(["git", "diff", "--name-only", "HEAD", "--", *frozen], cwd=REPO, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git is not available")
    if r.returncode != 0:
        pytest.skip("not a git checkout")
    assert r.stdout.strip() == "", f"frozen files changed: {r.stdout}"


@pytest.mark.data
def test_reader_matches_the_real_live_store_layout():
    """The capture's own members, if this machine has them: same columns, 31 GEFS members, 27 leads per run."""
    root = REAL.live / "ens" / "gefs" / "LEBL"
    files = sorted(root.glob("*.parquet")) if root.is_dir() else []
    if not files:
        pytest.skip("no live store on this machine")
    import pandas as pd
    first = pd.read_parquet(files[0], columns=["init_time"])["init_time"].iloc[0]
    df = pin.read_members(REAL, "gefs", "LEBL", first)
    assert df["member"].nunique() == 31 and df["lead_h"].nunique() == 27 and set(pin.MEMBER_COLUMNS) <= set(df.columns)
