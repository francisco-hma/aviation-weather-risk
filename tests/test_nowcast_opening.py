"""The single opening of phase 8 on a wholly synthetic layout: nothing reads custody without the authorisation,
the opening happens once, and the rehearsal runs the same pipeline on development data only."""
import ast
import hashlib
import importlib.util
import json
import os
import shutil
import signal
import stat
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr import custody as phase7
from awr import g0_audit
from awr.config import DATA_DIR
from awr.custody import PHASE7_AIRPORTS, PROSPECTIVE_ONLY
from awr.nowcast import features as ft
from awr.nowcast import opening, refs, sat_extract
from awr.nowcast.custody import _metar_path
from awr.nowcast.labels import report_events, wind_event, window_labels
from awr.nowcast.metar_text import from_iem
from awr.nowcast.sat_latency import SCAN
from awr.nowcast.tramo import Case, assign_tramo
from awr.panel import terrain

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("phase8_open_test", ROOT / "scripts/phase8_open_test.py")
ot = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ot
spec.loader.exec_module(ot)

ELEVATIONS = {site: 10.0 for site in PHASE7_AIRPORTS}
TEST = ot.Period("test", pd.Timestamp("2025-01-01", tz="UTC"), pd.Timestamp("2025-01-04", tz="UTC"),
                 pd.Timestamp("2025-01-01", tz="UTC"))
VALIDATION = ot.Period("validacion", pd.Timestamp("2024-12-27", tz="UTC"), pd.Timestamp("2024-12-30", tz="UTC"),
                       pd.Timestamp("2024-01-01", tz="UTC"))
FAKES = '''"""Synthetic predictor of the opening tests."""
import pandas as pd

CALLS, FAIL = [], []


class Predictor:
    def predict(self, icao, table):
        CALLS.append((icao, list(table.columns), table["t0"].min(), len(table)))
        if FAIL:
            raise RuntimeError(FAIL.pop())
        rows = []
        for lead in range(1, 7):
            for event, series in (("wind", "N"), ("wind", "N_noL2"), ("wind", "N_sens"), ("v800", "N"),
                                  ("v800", "N_noL2"), ("v800", "N_sens"), ("v1500", "N"), ("wind3h", "N")):
                if event == "wind3h" and lead < 3:
                    continue
                rows.append(pd.DataFrame({"icao": icao, "t0": table["t0"], "lead": lead, "event": event,
                                          "series": series, "p": 0.1 + lead / 100}))
        return pd.concat(rows, ignore_index=True)


def factory(frozen, resolve_file):
    return Predictor()
'''

MODEL = "results/phase8/models/wind_N.bin"
CONFIGS = {"wind": ("c", {"max_leaf_nodes": 15}), "fog": ("b", {"C": 1.0})}  # rung of N* and its configuration
ENTRY = "scripts.t11_fakes:factory"
ANCHOR_SLOT = (pd.Timestamp("2025-01-01", tz="UTC") + SCAN).isoformat()

# every open / chmod of a path under a custody directory (or of a canary), whoever asks and whatever the alias
TOUCHED: list = []


def _audit(event, args):
    if event in ("open", "os.chmod") and args and isinstance(args[0], (str, os.PathLike)):
        path = os.fspath(args[0])
        if "t11-world" in path and any(word in os.path.realpath(path) or word in path
                                       for word in ("/custody/", "canary", "alias")):
            TOUCHED.append((event, path))


sys.addaudithook(_audit)


def _metar_frame(site, start, stop, fog_every=11):
    valid = pd.date_range(start, stop, freq="30min", inclusive="left", tz="UTC")
    text = []
    for i, t in enumerate(valid):
        wind = ("24012KT", "36025G35KT", "09008KT")[i % 7 % 3]
        sky = "0300 FG VV001" if (i // 3) % fog_every == 0 else "9999 FEW020"
        text.append(f"{site} {t:%d%H%M}Z {wind} {sky} 12/08 Q1015")
    return pd.DataFrame({"valid": valid, "metar": text})


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _daily(paths, period):
    rows = []
    for run in pd.date_range("2024-12-24", "2025-01-04", tz="UTC"):
        for site in PHASE7_AIRPORTS:
            for series in ("A0", "B"):
                if series == "B" and site in PROSPECTIVE_ONLY:
                    continue
                for risk, hours in (("wind", range(3, 73, 3)), ("fog", (24, 48))):  # as the A0 files: +3 and +6
                    event = wind_event(site).event_id if risk == "wind" else "v800"
                    rows += [{"risk": risk, "icao": site, "event": event, "series": series, "init_time": run,
                              "valid_time": run + pd.Timedelta(hours=h), "p": 0.05 + (h % 5) / 20,
                              "source": "synthetic", "source_sha256": "0" * 64, "fit_cut": run} for h in hours]
    daily = pd.DataFrame(rows)
    return daily.loc[daily["init_time"] < period.stop].reset_index(drop=True)


def _write_references(results):
    labels, cases = [], []
    for site in PHASE7_AIRPORTS:
        reports = list(from_iem(site, _metar_frame(site, "2024-12-16", "2025-01-01")))
        site_labels, site_cases, _ = refs.site_frames(site, reports, "2024-12-17", "2025-01-01",
                                                      pd.Timedelta(minutes=10))
        labels.append(refs.compact_labels(site_labels))
        cases.append(refs.compact(site_cases))
    cut = pd.Timestamp("2025-01-01", tz="UTC")
    maps = {"maps": {
        f"D_{series}_{risk}": {"risk": risk, "event": refs.MAP_EVENT[risk], "b": 1.0, "intercepts": (
            {s: 0.0 for s in PHASE7_AIRPORTS} if risk == "wind" else {str(h): 0.0 for h in range(12)})}
        for series in ("B", "A0") for risk in ("wind", "fog")}, "meta": {}, "failures": {}}
    built = refs.build_refs(pd.concat(labels, ignore_index=True), pd.concat(cases, ignore_index=True), None, cut,
                            pd.Timedelta(minutes=10), maps=maps)
    protocol = _digest(ROOT / opening.PROTOCOL)
    built.meta["protocol_sha256"] = protocol
    refs.write_refs(built, results / "refs")
    return built


def _annex(**changes):
    coverage = {h: {site: {"archive": True, "test": site not in PROSPECTIVE_ONLY, "window": True}
                    for site in PHASE7_AIRPORTS} for h in ("wind", "fog")}
    counts = {"days": 1, "on_time": 1, "late": 0, "undetermined": 0}
    return {"closed_utc": "2026-01-02T00:00:00Z", "LAT_METAR_min": 10, "LAT_SAT_min": 20, "satellite_branch": "none",
            "slot_grid": {"step_min": 30, "scan_end_anchor": ANCHOR_SLOT},
            "latency_logs": {"metar": {**counts, "reports": 1, "captures_run": 1, "captures_scheduled": 1},
                             "satellite": {**counts, "due": 1}},
            "rival": {"wind": "D_B", "fog": "D_B"}, "rival_coverage": coverage, **changes}


def _weights(hazard, model):
    return f"results/phase8/models/{hazard}_{model}.bin"


def _artefacts(repo):
    return {"schema": opening.ARTEFACTS_SCHEMA, "artefacts": [
        {"key": _weights(hazard, model), "sha256": _digest(repo / _weights(hazard, model)), "hazard": hazard,
         "variant": opening.VARIANTS[model], "rung": CONFIGS[hazard][0], "config": CONFIGS[hazard][1],
         "cut": "2025-01-01"} for hazard, models in opening.MODEL_IDS.items() for model in models]}


def _inventory():
    columns = ["item", "variant", "hazard", "cut", "fit_period", "rung", "config"]
    rows = [(item, "", hazard, "2025-01-01", "") for item in
            ("reference_C", "reference_P", "mapping_D_B", "mapping_D_A0") for hazard in ("wind", "fog")]
    rows += [("final_refit", opening.VARIANTS[model], hazard, "2025-01-01", "2012-01-01..2024-12-31")
             for hazard, models in opening.MODEL_IDS.items() for model in models]
    rows = [(*row, "", "") for row in rows]
    rows += [("ladder", "main", hazard, "2024-01-01", "2012-01-01..2022-12-31", rung, json.dumps(config, sort_keys=True))
             for hazard, (rung, config) in CONFIGS.items()]
    return pd.DataFrame(rows, columns=columns)


class World:
    def __init__(self, root: Path, template: Path, monkeypatch):
        root = root / "t11-world"
        shutil.copytree(template, root)
        self.root = root
        results = root / "repo/results/phase8"
        self.paths = opening.Paths(results, root / "repo", root / "data", results / "custody.json",
                                   results / "allow.json")
        monkeypatch.syspath_prepend(str(self.paths.repo))
        for name in ("scripts", "scripts.t11_fakes"):
            monkeypatch.delitem(sys.modules, name, raising=False)
        importlib.invalidate_caches()
        self.fakes = importlib.import_module("scripts.t11_fakes")
        self.hooks = ot.Hooks(daily=_daily, elevations=lambda: ELEVATIONS, test=TEST, validation=VALIDATION,
                              seal=lambda: _digest(self.paths.repo / opening.PROTOCOL), n_boot=200,
                              resources=lambda path: (1e11, 1e10))
        for entry in json.loads(self.paths.custody_manifest.read_text())["metar"].values():
            os.chmod(self.paths.data_dir / entry["path"], 0)
        references = dict(opening.REFERENCE_KEYS)
        models = {h: {name: [_weights(h, name)] for name in ids} for h, ids in opening.MODEL_IDS.items()}
        keys = [*references.values(), opening.REFS_MANIFEST_KEY, opening.ANNEX_KEY, opening.INVENTORY_KEY,
                opening.ARTEFACTS_KEY, opening.FOG_A0_KEY,
                opening.AIP_KEY, opening.ETOPO_KEY, opening.E4_KEY, *(k for by_model in models.values() for ks in by_model.values() for k in ks)]
        files = {key: _digest(self.paths.file(key)) for key in keys}
        pins = opening.pins(self.paths, (ENTRY,))
        pins["code_sha256"] |= {n: _digest(self.paths.repo / n) for n in opening.FREEZE_CODE}
        self.freeze(**pins, amendments_sha256={n: _digest(self.paths.repo / n) for n in opening.AMENDMENTS},
                    mode="synthetic", files=files,
                    n_star_rung={"wind": "c", "fog": "b"}, rival={"wind": "D_B", "fog": "D_B"}, models=models,
                    references=references, predictor=ENTRY, satellite={"branch": "none"})
        TOUCHED.clear()

    def freeze(self, **changes):
        content = json.loads(self.paths.frozen.read_text()) if self.paths.frozen.exists() else {}
        self.paths.frozen.write_text(json.dumps({**content, **changes}, indent=1))

    def repin(self, key, text):
        """Rewrite a pinned input and pin what it now holds."""
        self.paths.file(key).write_text(text)
        files = json.loads(self.paths.frozen.read_text())["files"]
        self.freeze(files={**files, key: _digest(self.paths.file(key))})

    def gates(self, **g4_changes):
        digest = _digest(self.paths.frozen)
        # the record a rehearsal leaves (test_the_rehearsal_* run the real one)
        self.paths.rehearsal.write_text(json.dumps({"status": "completed", "frozen_sha256": digest}))
        self.paths.g3.write_text(json.dumps({"gate": "G3", "passed": True, "frozen_sha256": digest,
                                             "rehearsal_sha256": _digest(self.paths.rehearsal)}))
        self.paths.g4.write_text(json.dumps({"gate": "G4", "authorized": True, "authorized_by": "author",
                                             "date": "2027-01-01", "frozen_sha256": digest, **g4_changes}))
        TOUCHED.clear()

    def custody_modes(self):
        return {p.stat().st_mode & 0o777 for p in (self.paths.data_dir).glob("phase*/custody/metar/*.parquet")}

    def open(self, **kwargs):
        return ot.run_final(self.paths, self.hooks, **kwargs)


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    root = tmp_path_factory.mktemp("template")
    repo, data, results = root / "repo", root / "data", root / "repo/results/phase8"
    for name in (*opening.REQUIRED_CODE, *opening.FREEZE_CODE, opening.PROTOCOL, *opening.AMENDMENTS):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, repo / name)
    (repo / "scripts/t11_fakes.py").write_text(FAKES)
    for folder in (results / "models", results / "g0"):
        folder.mkdir(parents=True, exist_ok=True)
    for hazard, models in opening.MODEL_IDS.items():
        for model in models:
            (repo / _weights(hazard, model)).write_bytes(f"weights {hazard} {model}".encode())
    (repo / opening.ARTEFACTS_KEY).write_text(json.dumps(_artefacts(repo)))
    (repo / opening.ANNEX_KEY).write_text(json.dumps(_annex()))
    (repo / opening.FOG_A0_KEY).write_text(json.dumps({"output_sha256": "0" * 64}))
    (repo / opening.E4_KEY).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / opening.E4_KEY, repo / opening.E4_KEY)
    etopo = data / opening.ETOPO_KEY.removeprefix("$AWR_DATA_DIR/")
    for path, content in ((repo / opening.AIP_KEY, b"synthetic runways"), (etopo, b"synthetic relief")):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    _inventory().to_csv(repo / opening.INVENTORY_KEY, index=False)
    allowed, closed = {}, {}
    for site in PHASE7_AIRPORTS:
        rel = _metar_path(site, "dev")
        (data / rel).parent.mkdir(parents=True, exist_ok=True)
        _metar_frame(site, "2024-12-24", "2025-01-01").to_parquet(data / rel, index=False)
        allowed[rel] = {"icao": site, "kind": "metar_dev", "sha256": _digest(data / rel)}
        phase = "phase8" if site in PROSPECTIVE_ONLY else "phase7"
        rel = f"{phase}/custody/metar/{site}.parquet"
        (data / rel).parent.mkdir(parents=True, exist_ok=True)
        _metar_frame(site, "2025-01-01", "2025-01-05", fog_every=5).to_parquet(data / rel, index=False)
        closed[site] = {"path": rel, "sha256": _digest(data / rel)}
    (results / "allow.json").write_text(json.dumps({"files": allowed}))
    (results / "custody.json").write_text(json.dumps({"metar": closed}))
    _write_references(results)
    return root


@pytest.fixture
def w(tmp_path, template, monkeypatch):
    return World(tmp_path, template, monkeypatch)


def _refused(w, match):
    with pytest.raises(opening.OpeningRefused, match=match):
        w.open()
    assert TOUCHED == [] and w.custody_modes() == {0} and not w.paths.opened.exists() and not w.paths.out.exists()


# --------------------------------------------------------------------------- nothing without authorisation
def test_the_audit_sees_a_custody_read(w):
    path = next((w.paths.data_dir / "phase8/custody/metar").glob("*.parquet"))
    with pytest.raises(PermissionError):
        path.read_bytes()
    assert TOUCHED


@pytest.mark.parametrize("missing", ["g3", "g4", "rehearsal", "frozen"])
def test_each_gate_record_is_required(w, missing):
    w.gates()
    getattr(w.paths, missing).unlink()
    _refused(w, "no |freeze")


@pytest.mark.parametrize("change", [{"authorized": False}, {"authorized": "yes"}, {"authorized_by": " "},
                                    {"date": ""}, {"gate": "G3"}, {"frozen_sha256": "0" * 64}])
def test_the_g4_authorisation_must_cover_these_choices(w, change):
    w.gates(**change)
    _refused(w, "G4 authorisation")


def test_g3_must_pass_and_match_the_rehearsal(w):
    w.gates()
    record = json.loads(w.paths.g3.read_text())
    w.paths.g3.write_text(json.dumps({**record, "passed": False}))
    _refused(w, "G3 record")
    w.paths.g3.write_text(json.dumps(record))
    report = json.loads(w.paths.rehearsal.read_text())
    w.paths.rehearsal.write_text(json.dumps({**report, "total_seconds": 0}))
    _refused(w, "rehearsal of G3")


def test_the_seal_must_be_that_of_the_protocol_on_disk(w):
    w.gates()
    w.hooks = ot.Hooks(**{**w.hooks.__dict__, "seal": lambda: "0" * 64})
    _refused(w, "sealed protocol")


@pytest.mark.parametrize(("change", "match"), [
    ({"LAT_METAR_min": 15}, "LAT_METAR_min"),
    ({"mode": "final"}, "mode"),
    ({"environment": {}}, "environment"),
    ({"contrast_inventory_sha256": "0"}, "contrast_inventory"),
    ({"bootstrap": {}}, "bootstrap"),
    ({"models": {"wind": {}, "fog": {}}}, "N\\* of"),
    ({"files": {}}, "not pinned"),
    ({"rival": {"wind": "C", "fog": "D_B"}}, "rival"),
    ({"references": {}}, "malformed"),
    ({"references": {**opening.REFERENCE_KEYS, "maps": MODEL}}, "not the one of the cut"),
])
def test_the_frozen_choices_are_checked(w, change, match):
    w.freeze(**change)
    with pytest.raises(opening.OpeningRefused, match=match):
        opening.check_frozen(w.paths)


@pytest.mark.parametrize("name", ["awr/nowcast/features.py", "scripts/phase8_open_test.py", "scripts/t11_fakes.py",
                                  MODEL, "docs/nowcast_protocol.md"])
def test_a_changed_pinned_file_stops_the_opening(w, name):
    w.gates()
    with open(w.paths.repo / name, "ab") as handle:
        handle.write(b"\n# changed\n")
    _refused(w, "mismatches")


def test_unlocked_or_missing_custody_stops_before_the_reservation(w):
    w.gates()
    path = w.paths.data_dir / "phase7/custody/metar/LEBL.parquet"
    os.chmod(path, 0o400)
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused, match="unlocked"):
        w.open()
    os.chmod(path, 0)
    path.rename(path.with_suffix(".gone"))
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused, match="missing"):
        w.open()
    assert not w.paths.opened.exists()


def test_the_real_custody_manifest_is_accepted_and_nothing_else(w):
    real = opening.custody_files(opening.REAL)  # the committed manifest: only its JSON is read
    assert set(real) == set(PHASE7_AIRPORTS)
    manifest = json.loads(w.paths.custody_manifest.read_text())
    for rel in ("metar/LEBL.parquet", "phase7/custody/metar/../../../metar/LEBL.parquet", "/etc/hosts"):
        manifest["metar"]["LEBL"]["path"] = rel
        w.paths.custody_manifest.write_text(json.dumps(manifest))
        with pytest.raises(opening.OpeningRefused, match="not a METAR custody path"):
            opening.custody_files(w.paths)


def test_no_order_no_custody(w, tmp_path):
    for order in (None, object(), "G4"):
        with pytest.raises(opening.OpeningRefused, match="opening order"):
            opening.Custody(order)
    with pytest.raises(opening.OpeningRefused, match="only by reserve"):
        opening.Order(w.paths, {"frozen_sha256": "", "g4_sha256": ""})
    # a valid order of phase 7 opens nothing here
    frozen, opened = tmp_path / "f7.json", tmp_path / "o7.json"
    frozen.write_text("{}")
    opened.write_text(json.dumps({"frozen_sha256": _digest(frozen)}))
    with pytest.raises(opening.OpeningRefused, match="phase 8 opening order"):
        opening.Custody(phase7.authorize_opening(frozen, opened))
    inputs = ot.prepare(w.paths, opening.check_frozen(w.paths)[0], TEST, w.hooks)
    with pytest.raises(opening.OpeningRefused, match="opening order"):
        ot.predictions(inputs, None, w.paths.sealed)
    assert TOUCHED == [] and w.custody_modes() == {0}


def test_the_order_dies_with_its_authorisation(w):
    w.gates()
    order = opening.reserve(w.paths, w.paths.frozen.read_bytes(), w.hooks.seal)
    reader = opening.Custody(order)
    assert reader.metar("LEBL") and w.custody_modes() == {0}
    w.paths.g4.unlink()
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused, match="no longer holds"):
        reader.metar("LEBL")
    assert TOUCHED == []


def test_a_custody_file_that_differs_is_refused_and_locked_again(w):
    w.gates()
    path = w.paths.data_dir / "phase7/custody/metar/LEBL.parquet"
    os.chmod(path, 0o600)
    path.write_bytes(b"other")
    os.chmod(path, 0)
    order = opening.reserve(w.paths, w.paths.frozen.read_bytes(), w.hooks.seal)
    with pytest.raises(opening.OpeningRefused, match="custody manifest"):
        opening.Custody(order).metar("LEBL")
    assert stat.S_IMODE(path.stat().st_mode) == 0


def test_a_daily_input_that_cannot_be_used_fails_before_the_reservation(w):
    w.gates()
    w.hooks = ot.Hooks(**{**w.hooks.__dict__, "daily": lambda p, period: pd.concat([_daily(p, period)] * 2)})
    with pytest.raises(ValueError, match="two daily probabilities"):
        w.open()
    assert TOUCHED == [] and not w.paths.opened.exists()


def test_the_real_layout_takes_no_substitute(w, monkeypatch):
    with pytest.raises(opening.OpeningRefused, match="real sources"):
        ot.run_final(opening.REAL, w.hooks)
    for field in ("results", "data_dir", "custody_manifest"):
        mixed = opening.Paths(**{**w.paths.__dict__, field: getattr(opening.REAL, field)})
        with pytest.raises(opening.OpeningRefused, match="real one"):
            opening.check_paths(mixed)
    w.gates()
    monkeypatch.setattr(opening, "REAL", w.paths)  # these paths now play the real layout
    with pytest.raises(opening.OpeningRefused, match="real protocol seal"):
        opening.check_gates(w.paths, _digest(w.paths.frozen), w.hooks.seal)


# --------------------------------------------------------------------------- rehearsal
def test_the_rehearsal_runs_everything_without_custody(w):
    report = ot.run_rehearsal(w.paths, w.hooks)
    assert TOUCHED == [] and w.custody_modes() == {0} and not w.paths.opened.exists() and not w.paths.out.exists()
    assert report["status"] == "completed" and report["frozen_sha256"] == _digest(w.paths.frozen)
    assert report["cases"] > 0 and report["peak_rss_bytes"] > 0
    assert set(report["seconds"]) == {"inputs", "features_and_predictions", "labels", "blind_counter", "contrasts"}
    out = w.paths.data_dir / "phase8/rehearsal"
    assert {p.name for p in out.iterdir()} >= set(ot.OUTPUTS)
    late = ot.Hooks(**{**w.hooks.__dict__, "validation": TEST})
    with pytest.raises(opening.OpeningRefused, match="never reaches"):
        ot.run_rehearsal(w.paths, late)


def test_check_reads_no_custody(w):
    problems = " ".join(ot.check(w.paths))
    assert "no G3 record" in problems
    assert TOUCHED == [] and w.custody_modes() == {0}


# --------------------------------------------------------------------------- the single opening
def test_one_opening_end_to_end(w, monkeypatch):
    w.gates()
    w.fakes.CALLS.clear()
    seen = []
    original = opening._read_locked

    def spy(path, digest):
        seen.append(json.loads(w.paths.opened.read_text())["status"])  # the record exists before any read
        return original(path, digest)

    monkeypatch.setattr(opening, "_read_locked", spy)
    summary = w.open()
    assert seen[0] == "reserved" and len(seen) == 24 and w.custody_modes() == {0}
    record = json.loads(w.paths.opened.read_text())
    assert record["status"] == "completed" and record["frozen_sha256"] == _digest(w.paths.frozen)
    assert set(record["outputs"]) == set(ot.OUTPUTS) and record["unlocked"] is None
    assert len(pd.read_csv(w.paths.out / "coverage.csv")) and len(pd.read_csv(w.paths.out / "scores.csv"))
    assert set(pd.read_csv(w.paths.out / "exclusions.csv").columns) == {"hazard", "event", "icao", "lead", "reason", "n"}
    contrasts = pd.read_csv(w.paths.out / "contrasts.csv")
    assert len(contrasts) == 131 and len(pd.read_csv(w.paths.out / "served.csv")) == 24
    assert summary["period"] == "test" and summary["exposure"].startswith("test fuera de muestra")
    preds, labels = (pd.concat([pd.read_parquet(w.paths.sealed / f"{kind}_{h}.parquet") for h in ("wind", "fog")],
                               ignore_index=True) for kind in ("predictions", "labels"))
    assert "o" not in preds and len(labels) == len(preds)
    assert preds[ot.KEYS].astype(str).equals(labels[ot.KEYS].astype(str)) and not preds[ot.KEYS].duplicated().any()
    assert preds["t0"].min() >= TEST.start + pd.Timedelta(minutes=8) and preds["valid"].max() < TEST.stop
    assert (preds["t0"].min(), labels["o"].sum() > 0) == (pd.Timestamp("2025-01-01 00:20", tz="UTC"), True)
    assert preds.loc[preds["event"] == "v800", "p_P"].notna().all()
    assert preds.loc[preds["event"] == "wind3h", "p_raw_B"].notna().any()
    assert preds.loc[(preds["icao"] == "LEMD"), "p_D_B"].isna().all()
    # the predictor never sees a label, and gets the 11 emissions before the period
    for _, columns, first, _ in w.fakes.CALLS:
        assert columns == ["icao", "t0", "has_metar_wind", "has_metar_fog", *ft.FEATURE_COLUMNS]
        assert first == pd.Timestamp("2024-12-31 18:50", tz="UTC")
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused, match="no second opening"):
        w.open()
    with pytest.raises(opening.OpeningRefused, match="completed"):
        w.open(resume="again")
    assert TOUCHED == []


def test_the_membership_of_cases_is_that_of_the_periods(w):
    reports = list(from_iem("LEBL", _metar_frame("LEBL", "2024-12-31", "2025-01-02")))
    t0 = pd.date_range("2024-12-31 22:20", "2025-01-01 02:20", freq="30min", tz="UTC")
    table = pd.DataFrame({"t0": t0, "has_metar_wind": True, "has_metar_fog": True})
    period = ot.Period("test", TEST.start, pd.Timestamp("2025-01-01 06:00", tz="UTC"), TEST.start)
    cases = ot.site_cases(period, "LEBL", reports, table)
    found = set(zip(cases.loc[cases["event"] == "v800", "t0"], cases.loc[cases["event"] == "v800", "lead"]))
    expected = {(t, k) for t in t0 for k in range(1, 7)
                if assign_tramo(Case(t, k)) == "test" and Case(t, k).valid < period.stop}
    assert found == expected
    assert cases.loc[cases["event"] == "wind", "valid"].dt.tz_convert("Europe/Madrid").dt.hour.between(7, 22).all()


def test_interrupted_before_the_seal(w):
    w.gates()
    w.fakes.FAIL.append("power cut")
    with pytest.raises(RuntimeError, match="power cut"):
        w.open()
    assert json.loads(w.paths.opened.read_text())["status"] == "reserved" and w.custody_modes() == {0}
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused, match="no second opening"):
        w.open()
    with pytest.raises(opening.OpeningRefused, match="needs a reason"):
        w.open(resume=" ")
    assert TOUCHED == []
    w.open(resume="power cut")
    record = json.loads(w.paths.opened.read_text())
    assert record["status"] == "completed" and [r["reason"] for r in record["resumes"]] == ["power cut"]


def test_interrupted_after_the_seal_predicts_nothing_again(w, monkeypatch):
    w.gates()
    original = ot.labels

    def broken(*args):
        raise RuntimeError("stop")

    monkeypatch.setattr(ot, "labels", broken)
    with pytest.raises(RuntimeError):
        w.open()
    assert json.loads(w.paths.opened.read_text())["status"] == "predictions_sealed"
    monkeypatch.setattr(ot, "labels", original)
    w.fakes.CALLS.clear()
    sealed = _digest(w.paths.sealed / "predictions_wind.parquet")
    w.open(resume="labels failed")
    assert w.fakes.CALLS == [] and _digest(w.paths.sealed / "predictions_wind.parquet") == sealed


def test_changed_sealed_predictions_are_not_scored(w, monkeypatch):
    w.gates()
    original = ot.labels
    monkeypatch.setattr(ot, "labels", lambda *args: (_ for _ in ()).throw(RuntimeError("stop")))
    with pytest.raises(RuntimeError):
        w.open()
    monkeypatch.setattr(ot, "labels", original)
    path = w.paths.sealed / "predictions_fog.parquet"
    pd.read_parquet(path).assign(p_N=0.0).to_parquet(path, index=False)
    with pytest.raises(opening.OpeningRefused, match="do not match their record"):
        w.open(resume="tampered")


def test_a_case_without_label_does_not_exist(tmp_path):
    t0 = pd.date_range("2025-01-01 00:20", periods=3, freq="30min", tz="UTC")
    cases = pd.DataFrame({"hazard": "fog", "icao": "LEBL", "event": "v800", "t0": t0, "lead": 1,
                          "valid": t0 + pd.Timedelta(hours=1), "state": 0.0, "night": True,
                          **{f"p_{name}": 0.5 for name in ot.evaluate.SERIES}})
    with ot._writers(tmp_path, "predictions", ot.PREDICTION_SCHEMA) as (write, _):
        write("fog", cases.assign(**{f"has_{name}": True for name in ot.evaluate.SERIES}))
    with ot._writers(tmp_path, "labels", ot.LABEL_SCHEMA) as (write, _):
        write("fog", cases.assign(o=[1.0, np.nan, 0.0], reason=["", "pocos_partes", ""]))
    (frame,) = ot.loader(tmp_path)("fog")
    assert list(frame["o"]) == [1.0, 0.0] and list(frame["t0"]) == [t0[0], t0[2]]


def test_labels_match_a_direct_computation(w):
    reports = list(from_iem("LEBL", _metar_frame("LEBL", "2024-12-27", "2024-12-30")))
    events = report_events("LEBL", reports)
    valid = pd.date_range("2024-12-28 08:20", periods=12, freq="30min", tz="UTC")
    keys = pd.DataFrame({"event": ["wind", "v800", "v1500", "wind3h"] * 3, "valid": valid})
    got, reason = ot._site_labels("LEBL", events, keys)
    assert np.array_equal(reason == "", np.isfinite(got))
    for i, row in keys.iterrows():
        hours, column = (3, "wind") if row["event"] == "wind3h" else (1, row["event"])
        expected = window_labels("LEBL", events, [row["valid"]], hours=hours)[column].iloc[0]
        assert np.array_equal(got[i], float(expected), equal_nan=True)
    assert np.nansum(got) > 0


def test_a_resume_cannot_change_the_choices(w):
    w.gates()
    w.fakes.FAIL.append("stop")
    with pytest.raises(RuntimeError):
        w.open()
    w.freeze(note="other choices, as valid as the first")
    w.gates()  # a new rehearsal and authorisation of other choices
    with pytest.raises(opening.OpeningRefused, match="differ from those of the reservation"):
        w.open(resume="new choices")
    assert TOUCHED == []


def test_a_pinned_model_must_cover_every_case_and_an_unpinned_one_stays_out(w):
    frozen = opening.check_frozen(w.paths)[0]
    frozen["models"] = {"wind": {"N": [MODEL]}, "fog": {"N": [MODEL]}}
    inputs = ot.prepare(w.paths, frozen, VALIDATION, w.hooks)
    reports = ot.site_reports(inputs, None, "LEBL")
    table = ot.site_table(inputs, "LEBL", reports, None)
    cases = ot.site_cases(VALIDATION, "LEBL", reports, table)
    cases = cases.join(ot.reference_columns(inputs, "LEBL", cases))
    columns = ot.model_columns(inputs, "LEBL", table, cases)
    assert columns["p_N"][cases["event"] == "wind"].notna().all()
    assert columns["p_N"][cases["event"].isin(["wind3h", "v1500"])].isna().all()
    assert columns[["p_N_noL2", "p_N_sens"]].isna().all().all()
    inputs.frozen["n_star_rung"] = {"wind": "a", "fog": "a"}
    persistence = ot.model_columns(inputs, "LEBL", table, cases)
    wind = cases["event"] == "wind"
    assert np.array_equal(persistence["p_N"][wind], cases["p_P"][wind])
    inputs.frozen["n_star_rung"] = {"wind": "c", "fog": "c"}
    predict = inputs.predictor.predict
    inputs.predictor.predict = lambda site, t: predict(site, t).iloc[100:]
    with pytest.raises(opening.OpeningRefused, match="lacks"):
        ot.model_columns(inputs, "LEBL", table, cases)


def test_references_are_read_back_as_built(w):
    built = _write_references(w.paths.results)
    frozen = opening.check_frozen(w.paths)[0]
    ctable, ptables, _ = ot.load_references(w.paths, frozen)
    cases = pd.DataFrame({"icao": "LEBL", "event": "v800", "lead": [1, 2, 3, 4], "state": [0, 1, 0, 1],
                          "t0": pd.date_range("2025-01-01 00:20", periods=4, freq="5h", tz="UTC")})
    expected = refs.persistence_at(built.ptables, built.climatology, cases)
    got = refs.persistence_at(ptables, ctable, cases)
    assert np.allclose(got["p"], expected["p"], atol=1e-10) and np.array_equal(got["level"], expected["level"])


# --------------------------------------------------------------------------- satellite custody
def _part(data, month):
    record = {"meta": {"slot": f"{month}-01T00:00:00Z", "present": ["CLM", "CTH"]},
              "clm": np.zeros((12, 15, 15), np.uint8), "cth": np.zeros((12, 7, 7)), "pixel_rc": np.zeros((12, 2))}
    folder = sat_extract.output_root(data, "custody") / month
    row = sat_extract.write_part(folder, [record], list(PHASE7_AIRPORTS), closed=True)
    manifest = sat_extract.manifest_root(data, "custody") / f"{month}.jsonl"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(row) + "\n")
    return folder / Path(row["part"]).name


def test_satellite_custody_needs_the_order_and_every_month(w):
    part = _part(w.paths.data_dir, f"{datetime(2025, 1, 1):%Y-%m}")
    w.repin(opening.ANNEX_KEY, json.dumps(_annex(satellite_branch="mac")))
    w.freeze(satellite={"branch": "mac", "factory": ENTRY, "slot_anchor": ANCHOR_SLOT})
    with pytest.raises(opening.OpeningRefused, match="not pinned"):
        opening.check_frozen(w.paths)
    files = json.loads(w.paths.frozen.read_text())["files"]
    files |= {key: _digest(w.paths.file(key)) for key in opening.sat_manifests(w.paths)}
    w.freeze(files=files)
    frozen = opening.check_frozen(w.paths)[0]
    with pytest.raises(opening.OpeningRefused, match="2025-02 not extracted"):
        opening.check_custody_closed(w.paths, frozen, TEST.start, pd.Timestamp("2025-03-01", tz="UTC"))
    opening.check_custody_closed(w.paths, frozen, TEST.start, TEST.stop)
    entries = opening.satellite_entries(w.paths, frozen)
    with pytest.raises(PermissionError):
        part.read_bytes()
    w.paths.g3.write_text(json.dumps({"gate": "G3", "passed": True, "frozen_sha256": _digest(w.paths.frozen),
                                      "rehearsal_sha256": ""}))
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused):
        opening.reserve(w.paths, w.paths.frozen.read_bytes(), w.hooks.seal)
    assert TOUCHED == []
    w.paths.rehearsal.write_text(json.dumps({"status": "completed", "frozen_sha256": _digest(w.paths.frozen)}))
    w.paths.g3.write_text(json.dumps({"gate": "G3", "passed": True, "frozen_sha256": _digest(w.paths.frozen),
                                      "rehearsal_sha256": _digest(w.paths.rehearsal)}))
    w.paths.g4.write_text(json.dumps({"gate": "G4", "authorized": True, "authorized_by": "author",
                                      "date": "2027-01-01", "frozen_sha256": _digest(w.paths.frozen)}))
    order = opening.reserve(w.paths, w.paths.frozen.read_bytes(), w.hooks.seal)
    with pytest.raises(opening.OpeningRefused, match="captured"):
        opening.Custody(order).satellite()
    records = opening.Custody(order, entries).satellite()
    assert list(records) == ["2025-01-01T00:00:00Z"] and stat.S_IMODE(part.stat().st_mode) == 0


def test_the_authorisation_is_checked_before_every_satellite_part(w, monkeypatch):
    for month in ("2025-01", "2025-02"):
        _part(w.paths.data_dir, month)
    entries = sat_extract.manifest_entries(w.paths.data_dir, "custody")
    w.gates()
    order = opening.reserve(w.paths, w.paths.frozen.read_bytes(), w.hooks.seal)
    original, read = opening._read_locked, []

    def revoke(path, digest):
        read.append(path)
        data = original(path, digest)
        w.paths.g4.write_text(json.dumps({"gate": "G4", "authorized": False}))
        return data

    monkeypatch.setattr(opening, "_read_locked", revoke)
    with pytest.raises(opening.OpeningRefused, match="no longer holds"):
        opening.Custody(order, entries).satellite()
    assert len(read) == 1


# --------------------------------------------------------------------------- paths named by the freeze
def _aliases(w):
    """Files the freeze must not be able to reach: all readable, so only the guard can stop the open."""
    canary = w.root / "canary.bin"
    canary.write_bytes(b"secret")
    models = w.paths.repo / "results/phase8/models"
    closed = w.paths.data_dir / "phase7/custody/metar/LEBL.parquet"
    os.symlink(canary, models / "alias.bin")
    os.symlink(closed, models / "alias_custody.bin")
    os.symlink(closed.parent, models / "alias_dir")
    os.link(canary, models / "alias_hard.bin")
    readable = w.paths.data_dir / "phase8/dev/custody/canary.bin"
    readable.parent.mkdir(parents=True)
    readable.write_bytes(b"secret")
    return canary


@pytest.mark.parametrize("key", [
    "CANARY", "results/phase8/models/../../../../canary.bin", "results/phase8/models/alias.bin",
    "results/phase8/models/alias_custody.bin", "results/phase8/models/alias_dir/LEBL.parquet",
    "results/phase8/models/alias_hard.bin", "$AWR_DATA_DIR/phase8/dev/custody/canary.bin",
    "$AWR_DATA_DIR/phase7/custody/metar/LEBL.parquet", "$AWR_DATA_DIR/phase8/models/../../phase7/custody/x",
    "canary.bin",
])
@pytest.mark.parametrize("where", ["files", "code_sha256"])
def test_the_freeze_reaches_nothing_outside_the_list(w, key, where):
    canary = _aliases(w)
    key = str(canary) if key == "CANARY" else key
    frozen = json.loads(w.paths.frozen.read_text())
    w.freeze(**{where: {**frozen[where], key: _digest(canary)}})
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused, match="not allowed|through a link|second name"):
        opening.check_frozen(w.paths)
    assert TOUCHED == []


def test_the_audit_sees_through_aliases(w):
    _aliases(w)
    TOUCHED.clear()
    (w.paths.repo / "results/phase8/models/alias.bin").read_bytes()
    (w.paths.repo / "results/phase8/models/alias_hard.bin").read_bytes()
    assert len(TOUCHED) == 2


def test_a_pinned_input_that_is_a_link_is_not_read(w):
    _aliases(w)
    path = w.paths.repo / MODEL
    path.unlink()
    os.symlink(w.root / "canary.bin", path)
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused, match="through a link"):
        opening.check_frozen(w.paths)
    assert TOUCHED == []


# --------------------------------------------------------------------------- the freeze against G0 and the cut
def _change_json(w, key, change):
    content = json.loads(w.paths.file(key).read_text())
    change(content)
    w.repin(key, json.dumps(content))


@pytest.mark.parametrize(("key", "change", "match"), [
    (opening.ANNEX_KEY, lambda a: a["rival"].update(wind="D_A0"), "differs from the G0 annex"),
    (opening.ANNEX_KEY, lambda a: a.pop("rival"), "differs from the G0 annex"),
    (opening.ANNEX_KEY, lambda a: a.pop("rival_coverage"), "rival_coverage"),
    (opening.ANNEX_KEY, lambda a: a["rival_coverage"]["fog"]["LEMD"].update(test=True), "does not exist"),
    (opening.ANNEX_KEY, lambda a: [row.update(test=False) for row in a["rival_coverage"]["wind"].values()],
     "at no airport of the test"),
    (opening.ANNEX_KEY, lambda a: a.pop("closed_utc"), "G0 annex is not complete"),
    (opening.ANNEX_KEY, lambda a: a.update(satellite_branch="mac"), "satellite branch"),
    (opening.REFS_MANIFEST_KEY, lambda m: m.update(cut="2024-01-01T00:00:00+00:00"), "not the cut"),
    (opening.REFS_MANIFEST_KEY, lambda m: m["persistence"]["v800"].update(last="2025-01-01T00:00:00+00:00"),
     "past the cut"),
    (opening.REFS_MANIFEST_KEY, lambda m: m["files"].update({"maps.json": "0" * 64}), "not that of their manifest"),
    (opening.REFS_MANIFEST_KEY, lambda m: m.update(lat_metar_min=15), "LAT_METAR"),
    (opening.REFS_MANIFEST_KEY, lambda m: m["code_sha256"].update({"refs.py": "0"}), "built with another"),
    (opening.REFS_MANIFEST_KEY, lambda m: m.pop("protocol_sha256"), "another protocol"),
])
def test_the_freeze_is_checked_against_g0_and_the_references(w, key, change, match):
    opening.check_frozen(w.paths)
    _change_json(w, key, change)
    with pytest.raises(opening.OpeningRefused, match=match):
        opening.check_frozen(w.paths)


@pytest.mark.parametrize(("change", "match"), [
    (lambda t: t.loc[t["variant"] != "since_2020_10"], "no final refit of"),
    (lambda t: t.loc[t["item"] != "mapping_D_B"], "no mapping_D_B"),
    (lambda t: t.replace("2012-01-01..2024-12-31", "2012-01-01..2025-06-30"), "past the cut"),
])
def test_the_freeze_is_checked_against_the_fit_inventory(w, change, match):
    w.repin(opening.INVENTORY_KEY, change(_inventory()).to_csv(index=False))
    with pytest.raises(opening.OpeningRefused, match=match):
        opening.check_frozen(w.paths)


@pytest.mark.parametrize("key", [opening.ANNEX_KEY, opening.INVENTORY_KEY, opening.REFS_MANIFEST_KEY])
def test_the_freeze_needs_annex_inventory_and_reference_manifest(w, key):
    files = json.loads(w.paths.frozen.read_text())["files"]
    del files[key]
    w.freeze(files=files)
    with pytest.raises(opening.OpeningRefused, match="not pinned"):
        opening.check_frozen(w.paths)


# --------------------------------------------------------------------------- one reading of the authorisation
@pytest.mark.parametrize("substitute", [{"authorized": False}, {"authorized": True, "authorized_by": "another"}])
def test_an_authorisation_swapped_during_the_seal_check_reserves_nothing(w, substitute):
    w.gates()
    swapped = {**json.loads(w.paths.g4.read_text()), **substitute}

    def seal():
        w.paths.g4.write_text(json.dumps(swapped))
        return _digest(w.paths.repo / opening.PROTOCOL)

    with pytest.raises(opening.OpeningRefused, match="changed while"):
        opening.reserve(w.paths, w.paths.frozen.read_bytes(), seal)
    assert TOUCHED == [] and not w.paths.opened.exists()


def test_the_seal_is_that_of_amendment_a1_with_digicert_only(tmp_path):
    receipts = tmp_path / "receipts"
    protocol, amendment = ROOT / opening.PROTOCOL, ROOT / opening.AMENDMENT
    for folder in ("preregistration", "amendments/A1", "stamps/digicert", "tsa"):
        (receipts / folder).mkdir(parents=True)
    pre = receipts / "preregistration/manifest.json"
    pre.write_text(json.dumps({"files": {"nowcast_protocol.md": _digest(protocol)}}))
    a1 = receipts / "amendments/A1/manifest.json"
    a1.write_text(json.dumps({"preregistration_manifest_sha256": _digest(pre),
                              "files": {"nowcast_protocol_amendment_01.md": _digest(amendment)}}))
    for name in ("ca.pem", "chain.pem"):
        (receipts / "tsa" / name).write_text(name)
    for stem in ("preregistration", "amendment_A1"):
        (receipts / "stamps/digicert" / f"{stem}.tsr").write_bytes(stem.encode())
    config = tmp_path / "config.json"

    def pin():
        config.write_text(json.dumps({
            "preregistration": {"manifest_sha256": _digest(pre)}, "amendment_A1": {"manifest_sha256": _digest(a1)},
            "tsas": [{"name": "digicert", "ca_file": "tsa/ca.pem", "untrusted": "tsa/chain.pem",
                      "ca_sha256": _digest(receipts / "tsa/ca.pem"),
                      "untrusted_sha256": _digest(receipts / "tsa/chain.pem")}]}))

    pin()
    seen = []

    def seal(verify=lambda *args: seen.append(args[1]) or True):
        return opening._real_seal(protocol=protocol, config=config, repo=receipts, verify=verify,
                                  amendment=amendment)

    assert seal() == _digest(protocol) and seen == [_digest(pre), _digest(a1)]
    with pytest.raises(opening.OpeningRefused, match="does not verify"):
        seal(lambda tsr, digest, *chain: digest != _digest(a1))
    good = a1.read_text()
    a1.write_text(good + " ")
    with pytest.raises(opening.OpeningRefused, match="differs from the SHA-256 pinned"):
        seal()
    a1.write_text(good.replace(_digest(amendment), "0" * 64))
    pin()
    with pytest.raises(opening.OpeningRefused, match="amendment on disk"):
        seal()
    a1.write_text(good)
    pin()
    (receipts / "stamps/digicert/amendment_A1.tsr").unlink()
    with pytest.raises(opening.OpeningRefused, match="missing stamp"):
        seal()


# --------------------------------------------------------------------------- abrupt ends
def _killed(monkeypatch_target, name, action, when=lambda *args: True, after=False):
    """Run ``action`` in a child that is SIGKILLed when ``name`` is called: no ``finally`` runs."""
    pid = os.fork()
    if pid == 0:
        original = getattr(monkeypatch_target, name)

        def die(*args, **kwargs):
            if not when(*args):
                return original(*args, **kwargs)
            if after:
                original(*args, **kwargs)
            os.kill(os.getpid(), signal.SIGKILL)

        setattr(monkeypatch_target, name, die)
        try:
            action()
        finally:
            os._exit(7)
    status = os.waitpid(pid, 0)[1]
    assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL


@pytest.mark.parametrize("step", ["fsync", "link"])
def test_killed_while_publishing_the_reservation_leaves_none(w, step):
    w.gates()
    _killed(os, step, lambda: opening.reserve(w.paths, w.paths.frozen.read_bytes(), w.hooks.seal))
    assert not w.paths.opened.exists() and TOUCHED == []
    assert w.open()["period"] == "test"


def test_killed_after_publishing_the_reservation_leaves_it_whole(w):
    w.gates()
    _killed(os, "link", lambda: opening.reserve(w.paths, w.paths.frozen.read_bytes(), w.hooks.seal), after=True)
    assert json.loads(w.paths.opened.read_text())["status"] == "reserved"
    with pytest.raises(opening.OpeningRefused, match="no second opening"):
        w.open()
    w.open(resume="killed")


def test_killed_with_a_custody_file_open_the_resume_closes_it(w):
    w.gates()
    path = w.paths.data_dir / "phase7/custody/metar/LEBL.parquet"

    def read():
        opening.Custody(opening.reserve(w.paths, w.paths.frozen.read_bytes(), w.hooks.seal)).metar("LEBL")

    _killed(Path, "read_bytes", read, when=lambda self: self == path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o400
    assert json.loads(w.paths.opened.read_text())["unlocked"] == "phase7/custody/metar/LEBL.parquet"
    g4 = w.paths.g4.read_text()
    w.paths.g4.unlink()
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused, match="no G4"):
        w.open(resume="killed")
    assert stat.S_IMODE(path.stat().st_mode) == 0  # closed although the authorisation was withdrawn
    assert {event for event, _ in TOUCHED} == {"os.chmod"}  # and nothing was opened
    w.paths.g4.write_text(g4)
    other = w.paths.data_dir / "phase7/custody/metar/LEPA.parquet"
    os.chmod(other, 0o400)  # a file the record does not name is not closed silently
    with pytest.raises(opening.OpeningRefused, match="LEPA: custody METAR unlocked"):
        w.open(resume="killed")
    os.chmod(other, 0)
    w.open(resume="killed")
    record = json.loads(w.paths.opened.read_text())
    assert record["status"] == "completed" and w.custody_modes() == {0}
    assert [r["path"] for r in record["relocked"]] == ["phase7/custody/metar/LEBL.parquet"]


# --------------------------------------------------------------------------- room and locks
@pytest.mark.parametrize("free", [(1e11, 1e9), (1e9, 1e10)])
def test_no_room_reserves_nothing(w, free):
    w.gates()
    w.hooks = ot.Hooks(**{**w.hooks.__dict__, "resources": lambda path: free})
    _refused(w, "not enough room")


def test_the_opening_shares_the_custody_lock_of_the_satellite_extraction(w, monkeypatch):
    w.gates()
    state = sat_extract.state_root(w.paths.data_dir)
    with sat_extract.exclusive(state) as alone:
        assert alone
        _refused(w, "custody lock")
    held, original = [], ot.predictions

    def spy(*args):
        with sat_extract.exclusive(state) as free:
            held.append(not free)
        return original(*args)

    monkeypatch.setattr(ot, "predictions", spy)
    w.open()
    assert held == [True]


# --------------------------------------------------------------------------- the blind counter
def test_the_blind_counter_never_reads_a_probability(w, monkeypatch):
    out = w.paths.data_dir / "phase8/rehearsal"
    frozen = opening.check_frozen(w.paths)[0]
    inputs = ot.prepare(w.paths, frozen, VALIDATION, w.hooks)
    ot.predictions(inputs, None, out)
    ot.labels(inputs, None, out)
    read, original = [], ot.pq.ParquetFile.read_row_group

    def spy(self, group, columns=None, **kwargs):
        read.append(columns)
        return original(self, group, columns=columns, **kwargs)

    monkeypatch.setattr(ot.pq.ParquetFile, "read_row_group", spy)
    monkeypatch.setattr(ot.pq, "read_table", lambda *a, **k: pytest.fail("a whole table was read"))
    counts = ot.blind(out, frozen, VALIDATION, w.paths.results / "blind")
    assert counts["n_cases"].sum() > 0 and read
    assert all(columns is not None and not any(c.startswith("p_") for c in columns) for columns in read)


def test_a_key_without_enough_reports_or_visibility_is_counted_by_reason():
    reports = list(from_iem("LEBL", pd.DataFrame({
        "valid": pd.to_datetime(["2025-01-01 10:00", "2025-01-01 12:00", "2025-01-01 12:30"], utc=True),
        "metar": ["LEBL 011000Z 24012KT 9999 12/08 Q1015", "LEBL 011200Z 24012KT 9999 12/08 Q1015",
                  "LEBL 011230Z 24012KT 12/08 Q1015"]})))
    keys = pd.DataFrame({"event": ["v800", "v800", "wind"],
                         "valid": pd.to_datetime(["2025-01-01 10:20", "2025-01-01 12:50", "2025-01-01 12:50"],
                                                 utc=True)})
    o, reason = ot._site_labels("LEBL", report_events("LEBL", reports), keys)
    assert list(reason) == ["pocos_partes", "pocos_con_visibilidad", ""] and np.isnan(o[:2]).all() and o[2] == 0


@pytest.mark.parametrize("obstacle", ["no_g4", "no_room", "frozen_changed", "no_resume"])
def test_what_stops_an_opening_never_leaves_the_file_of_a_killed_one_open(w, obstacle):
    w.gates()
    path = w.paths.data_dir / "phase7/custody/metar/LEBL.parquet"

    def read():
        opening.Custody(opening.reserve(w.paths, w.paths.frozen.read_bytes(), w.hooks.seal)).metar("LEBL")

    _killed(Path, "read_bytes", read, when=lambda self: self == path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o400
    if obstacle == "no_g4":
        w.paths.g4.unlink()
    elif obstacle == "no_room":
        w.hooks = ot.Hooks(**{**w.hooks.__dict__, "resources": lambda p: (1e9, 1e8)})
    elif obstacle == "frozen_changed":
        w.freeze(LAT_METAR_min=15)
    with pytest.raises(opening.OpeningRefused):
        w.open(resume=None if obstacle == "no_resume" else "killed")
    assert stat.S_IMODE(path.stat().st_mode) == 0
    record = json.loads(w.paths.opened.read_text())
    assert record["unlocked"] is None and record["status"] == "reserved"


# --------------------------------------------------------------------------- satellite manifests under the lock
def _with_satellite(w):
    _part(w.paths.data_dir, "2025-01")
    w.repin(opening.ANNEX_KEY, json.dumps(_annex(satellite_branch="mac")))
    pins = opening.pins(w.paths, ("awr.nowcast.sat_features:CropSource",))["code_sha256"]
    code = json.loads(w.paths.frozen.read_text())["code_sha256"]
    files = json.loads(w.paths.frozen.read_text())["files"]
    files |= {key: _digest(w.paths.file(key)) for key in opening.sat_manifests(w.paths)}
    w.freeze(files=files, code_sha256={**code, **pins},
             satellite={"branch": "mac", "factory": "awr.nowcast.sat_features:CropSource", "slot_anchor": ANCHOR_SLOT})
    w.gates()
    return sat_extract.manifest_root(w.paths.data_dir, "custody") / "2025-01.jsonl"


def _add_part(w, manifest):
    """What another extraction would do: a new part of the month, with its row appended."""
    folder = sat_extract.output_root(w.paths.data_dir, "custody") / "2025-01"
    record = {"meta": {"slot": "2025-01-02T00:00:00Z", "present": ["CLM", "CTH"]},
              "clm": np.zeros((12, 15, 15), np.uint8), "cth": np.zeros((12, 7, 7)), "pixel_rc": np.zeros((12, 2))}
    row = sat_extract.write_part(folder, [record], list(PHASE7_AIRPORTS), closed=True)
    with open(manifest, "a") as handle:
        handle.write(json.dumps(row) + "\n")
    return Path(row["part"]).name


def test_a_manifest_changed_before_the_lock_reserves_nothing(w, monkeypatch):
    manifest = _with_satellite(w)
    opening.check_frozen(w.paths)
    original = opening.custody_lock

    def late(paths):
        _add_part(w, manifest)  # between any earlier check and the lock
        TOUCHED.clear()  # what the test itself wrote
        return original(paths)

    monkeypatch.setattr(opening, "custody_lock", late)
    TOUCHED.clear()
    with pytest.raises(opening.OpeningRefused, match="2025-01.jsonl"):
        w.open()
    # the manifest is hashed; no part of the custody is opened
    assert not w.paths.opened.exists() and not [t for t in TOUCHED if "/data/phase8/custody/" in t[1]]


def test_the_opening_reads_the_parts_it_captured_to_the_end(w, monkeypatch):
    manifest = _with_satellite(w)
    added, read = [], []
    prepare, locked = ot.prepare, opening._read_locked

    def later(*args):
        inputs = prepare(*args)
        added.append(_add_part(w, manifest))  # after the capture, as a process ignoring the lock would
        return inputs

    def spy(path, digest):
        read.append(path.name)
        return locked(path, digest)

    monkeypatch.setattr(ot, "prepare", later)
    monkeypatch.setattr(opening, "_read_locked", spy)
    w.open()
    parts = [name for name in read if name.startswith("part-")]
    assert len(parts) == 1 and added[0] not in read


# --------------------------------------------------------------------------- what each weight file is
def _swap(models, a, b):
    models[a[0]][a[1]], models[b[0]][b[1]] = models[b[0]][b[1]], models[a[0]][a[1]]


@pytest.mark.parametrize("pair", [(("wind", "N"), ("wind", "N_sens")), (("wind", "N"), ("fog", "N"))])
def test_two_valid_artefacts_in_each_other_s_place_are_refused(w, pair):
    models = json.loads(w.paths.frozen.read_text())["models"]
    _swap(models, *pair)
    w.freeze(models=models)
    with pytest.raises(opening.OpeningRefused, match="is not the fit of"):
        opening.check_frozen(w.paths)


def test_two_artefacts_with_swapped_contents_are_refused(w):
    a, b = (w.paths.repo / _weights("wind", name) for name in ("N", "N_sens"))
    first, second = a.read_bytes(), b.read_bytes()
    w.repin(_weights("wind", "N"), second.decode())
    w.repin(_weights("wind", "N_sens"), first.decode())
    with pytest.raises(opening.OpeningRefused, match="is not the file listed"):
        opening.check_frozen(w.paths)


@pytest.mark.parametrize(("change", "match"), [
    (lambda a: a["artefacts"].pop(0), "is not listed"),
    (lambda a: a["artefacts"].append(a["artefacts"][0]), "listed twice"),
    (lambda a: a["artefacts"][0].update(cut="2024-01-01"), "is not the fit of"),
    (lambda a: a["artefacts"][0].update(config={"max_leaf_nodes": 31}), "not in the fit inventory"),
    (lambda a: a["artefacts"][0].update(rung="b"), "N\\* needs"),
    (lambda a: a.update(schema="other"), "unknown schema"),
])
def test_the_artefact_manifest_is_checked(w, change, match):
    opening.check_frozen(w.paths)
    _change_json(w, opening.ARTEFACTS_KEY, change)
    with pytest.raises(opening.OpeningRefused, match=match):
        opening.check_frozen(w.paths)


def test_the_variants_of_a_rung_share_its_configuration(w):
    other = {"max_leaf_nodes": 31}
    table = _inventory()
    row = table.loc[(table["item"] == "ladder") & (table["hazard"] == "wind")].assign(config=json.dumps(other))
    w.repin(opening.INVENTORY_KEY, pd.concat([table, row]).to_csv(index=False))
    _change_json(w, opening.ARTEFACTS_KEY, lambda a: a["artefacts"][1].update(config=other))
    with pytest.raises(opening.OpeningRefused, match="share one configuration"):
        opening.check_frozen(w.paths)


def test_the_freeze_needs_the_artefact_manifest(w):
    files = json.loads(w.paths.frozen.read_text())["files"]
    del files[opening.ARTEFACTS_KEY]
    w.freeze(files=files)
    with pytest.raises(opening.OpeningRefused, match="not pinned"):
        opening.check_frozen(w.paths)


def test_the_code_that_produces_test_predictions_is_pinned():
    producers = [f"awr/nowcast/{name}.py" for name in ("ladder", "gru", "gru_data", "ensemble", "fog_a0")]
    producers += ["awr/panel/inputs.py", "awr/panel/terrain.py"]  # the elevations of the satellite features
    assert set(producers) <= set(opening.REQUIRED_CODE)
    # and whatever of this repository the models, and the paths that build their inputs and the references, import
    paths = [f"awr/nowcast/{name}.py" for name in (
        "ladder", "gru", "gru_data", "ensemble", "features", "refs", "daily", "live_daily", "custody", "labels",
        "metar_text", "solar", "asof", "sat_features")]
    paths += [f"scripts/phase8_{name}.py" for name in ("open_test", "features", "refs")]
    gate = {"awr/nowcast/receipts_nc.py"}  # phase8_refs checks the seal of the protocol with it: not an input
    for name in paths:
        for node in ast.walk(ast.parse((ROOT / name).read_text())):
            if not isinstance(node, ast.ImportFrom) or not (node.module or "").startswith("awr"):
                continue
            for module in (node.module, *(f"{node.module}.{alias.name}" for alias in node.names)):
                file = module.replace(".", "/") + ".py"
                assert not (ROOT / file).is_file() or file in opening.REQUIRED_CODE or file in gate, \
                    f"{name} imports {file}"


@pytest.mark.parametrize("name", ["awr/nowcast/fog_a0.py", "awr/nowcast/gentime.py", "awr/nowcast/gru.py"])
def test_a_changed_dependency_of_the_predictions_stops_the_opening(w, name):
    w.gates()
    path = w.paths.repo / name
    path.write_text(path.read_text() + "\n# changed after the freeze\n")
    _refused(w, f"code {name}")


def test_the_record_that_identifies_the_fog_a0_output_is_pinned(w):
    w.gates()
    (w.paths.repo / opening.FOG_A0_KEY).write_text(json.dumps({"output_sha256": "1" * 64}))
    _refused(w, "fog_a0.json")
    files = json.loads(w.paths.frozen.read_text())["files"]
    w.freeze(files={k: v for k, v in files.items() if k != opening.FOG_A0_KEY})
    w.gates()
    _refused(w, "not pinned")


def test_the_files_of_the_elevations_are_those_the_features_read():
    assert opening.AIP_KEY == "awr/data/runways_spain.json"
    assert ROOT / opening.AIP_KEY == g0_audit.RUNWAYS_JSON and (ROOT / opening.AIP_KEY).is_file()
    assert opening.ETOPO_KEY == "$AWR_DATA_DIR/" + (terrain.ETOPO_DIR / terrain.NPZ_NAME).relative_to(DATA_DIR).as_posix()


@pytest.mark.parametrize("key", [opening.AIP_KEY, opening.ETOPO_KEY])
def test_a_changed_airport_input_after_g3_stops_the_opening(w, key):
    w.gates()
    w.paths.file(key).write_bytes(b"changed after the freeze")
    _refused(w, key.rsplit("/", 1)[1])


@pytest.mark.parametrize("key", [opening.AIP_KEY, opening.ETOPO_KEY])
def test_the_freeze_needs_the_airport_inputs(w, key):
    files = json.loads(w.paths.frozen.read_text())["files"]
    w.freeze(files={k: v for k, v in files.items() if k != key})
    w.gates()
    _refused(w, "not pinned")


# --------------------------------------------------------------------------- wind events and development crops (T10)
def test_the_wind_events_are_frozen_and_read_from_the_checked_bytes(w):
    frozen = opening.check_frozen(w.paths)[0]
    opening.check_wind_events(w.paths, frozen)
    path = w.paths.file(opening.E4_KEY)
    other = path.read_text().replace("comun_20_10", "comun_15_10", 1)
    path.write_text(other)
    with pytest.raises(opening.OpeningRefused, match="event_assignment"):
        opening.check_frozen(w.paths)
    with pytest.raises(opening.OpeningRefused, match="event_assignment"):
        ot.prepare(w.paths, frozen, TEST, w.hooks)  # changed after the check
    w.repin(opening.E4_KEY, other)  # frozen as it is now, but not what the code of the airport events reads
    with pytest.raises(opening.OpeningRefused, match="wind event"):
        ot.prepare(w.paths, opening.check_frozen(w.paths)[0], TEST, w.hooks)


def _dev_part(data, month="2024-12"):
    record = {"meta": {"slot": f"{month}-31T00:00:00Z", "present": ["CLM", "CTH"]},
              "clm": np.zeros((12, 15, 15), np.uint8), "cth": np.zeros((12, 7, 7)), "pixel_rc": np.zeros((12, 2))}
    folder = sat_extract.output_root(data, "dev") / month
    row = sat_extract.write_part(folder, [record], list(PHASE7_AIRPORTS), closed=False)
    manifest = sat_extract.manifest_root(data, "dev") / f"{month}.jsonl"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(row) + "\n")
    return folder / Path(row["part"]).name, manifest


def test_the_development_crops_are_frozen_and_read_from_the_checked_bytes(w):
    part, manifest = _dev_part(w.paths.data_dir)
    w.repin(opening.ANNEX_KEY, json.dumps(_annex(satellite_branch="mac")))
    w.freeze(satellite={"branch": "mac", "factory": ENTRY, "slot_anchor": ANCHOR_SLOT})
    with pytest.raises(opening.OpeningRefused, match="manifest/dev/2024-12.jsonl not pinned"):
        opening.check_frozen(w.paths)
    files = json.loads(w.paths.frozen.read_text())["files"]
    w.freeze(files=files | {key: _digest(w.paths.file(key)) for key in opening.sat_dev_manifests(w.paths)})
    with pytest.raises(opening.OpeningRefused, match="sat_dev_parts"):
        opening.check_frozen(w.paths)
    # a row whose part did not count at the freeze (renamed to .bad and extracted again) is not read
    stale = {**json.loads(manifest.read_text()), "part": "2024-12/part-20241231T000000Z-1.npz"}
    manifest.write_text(json.dumps(stale) + "\n" + manifest.read_text())
    key = opening.sat_dev_manifests(w.paths)[0]
    w.repin(key, manifest.read_text())
    w.freeze(sat_dev_parts=[f"2024-12/{part.name}"])
    frozen = opening.check_frozen(w.paths)[0]
    assert list(ot._sat_dev(w.paths, TEST, frozen)) == ["2024-12-31T00:00:00Z"]
    kept_part, kept_manifest = part.read_bytes(), manifest.read_text()
    part.write_bytes(kept_part + b" ")  # a substituted crop
    with pytest.raises(opening.OpeningRefused, match="development crop"):
        ot._sat_dev(w.paths, TEST, frozen)
    part.unlink()
    with pytest.raises(opening.OpeningRefused, match="development crop"):
        ot._sat_dev(w.paths, TEST, frozen)
    part.write_bytes(kept_part)
    manifest.write_text(kept_manifest.replace('"size"', '"size_"') + "\n")  # changed with the freeze written
    with pytest.raises(opening.OpeningRefused, match="2024-12.jsonl"):
        opening.check_frozen(w.paths)
    with pytest.raises(opening.OpeningRefused, match="2024-12.jsonl"):
        ot._sat_dev(w.paths, TEST, frozen)
