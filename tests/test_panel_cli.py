"""Phase 7 panel, T13: ``scripts/phase7_panel.py`` (orchestration, archive, zip, check, report) on the synthetic day.

No network, no git, no real capture: the factory (``tests/panel_factory.py``) writes manifests, members, METAR, cells and upper-air
products under a temporary folder and the script runs on them through its own command line.
"""
from __future__ import annotations

import copy
import fcntl
import hashlib
import importlib.util
import json
import os
import plistlib
import re
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import panel_factory as fac  # noqa: E402

from awr.panel import inputs as pin  # noqa: E402
from awr.panel import observed as ob  # noqa: E402
from awr.panel import schema as sch  # noqa: E402
from awr.panel import site, upper_site  # noqa: E402
from awr.panel import verification as ver  # noqa: E402
from awr.prospective_common import REPO  # noqa: E402

SCRIPT = REPO / "scripts" / "phase7_panel.py"
spec = importlib.util.spec_from_file_location("phase7_panel", SCRIPT)
panel = importlib.util.module_from_spec(spec)
sys.modules["phase7_panel"] = panel
spec.loader.exec_module(panel)

DAY = "20261215"
NOW = "2026-12-15T09:30:00Z"


# =========================================================================== helpers
class World:
    """A synthetic capture (``fac.make_day``) plus an output root; ``cli`` runs the script against them."""

    def __init__(self, tmp: Path, day: str = DAY, **kw):
        self.tmp = Path(tmp)
        self.day = fac.make_day(self.tmp / "in", day, **kw)
        self.root = self.tmp / "panel"
        self.paths = self.day.paths

    def cli(self, *args: str, now: str = NOW) -> int:
        return panel.main(["--root", str(self.root), "--live", str(self.paths.live), "--receipts", str(self.paths.receipts),
                           "--results", str(self.paths.results), "--now", now, "--synthetic", *args])

    def ctx(self, now: str = NOW) -> panel.Ctx:
        return panel.Ctx(self.paths, self.root, pd.Timestamp(now), True, log=lambda m: None)

    @property
    def site(self) -> Path:
        return self.root / "site"

    def products(self, day: str = DAY, **kw) -> None:
        fac.write_products(self.root, day, **kw)


def tree(root: Path) -> dict[str, str]:
    """``{relative path: sha256}`` of every file under ``root``."""
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(root).rglob("*")) if p.is_file()}


def read_key(w: World, key: str) -> dict:
    return sch.from_js((w.site / "data" / f"{key}.js").read_text())[1]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """One finished day (both stages) with the 12 airports sealed, built once and only read by the tests that use it."""
    w = World(tmp_path_factory.mktemp("built"), extra=True)
    w.products()
    assert w.cli("daily", "--upper", "existing") == 0
    return w


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


# =========================================================================== the factory (the loose ends of T6)
def test_the_factory_metar_has_a_report_every_30_minutes_and_observed_labels_it(world):
    m = pin.read_metar(world.paths, "LEBL")
    assert (m["valid"].diff().dropna() == pd.Timedelta(minutes=30)).all()
    obs = ob.build_month("LEBL", "2026-12", m, asof=m["valid"].max(), generated_at="2026-12-19T00:00:00Z")
    labels = [v for v in obs["wind"]["label"] if v is not None]
    assert len(labels) > 20 and set(labels) <= {0, 1}  # with one report per hour it labelled nothing
    assert any(v is not None for v in obs["fog"]["label"])


def test_the_factory_has_the_real_runway_ends_of_lebl_and_can_seal_lemd_and_lemg(tmp_path):
    d = fac.make_day(tmp_path, extra=True)
    s = fac.surface_file(d)
    assert set(s["airports"]["LEBL"]["wind"]["members"]["ends"]) == {"24L", "24R"}  # not an invented 06 / 24
    assert s["airports"]["LEBL"]["wind"]["event_id"] == "aip_lebl_dia"
    for icao in ("LEMD", "LEMG"):
        assert s["airports"][icao]["status"] == "ok" and "fog" in s["airports"][icao]
    plain = fac.surface_file(fac.make_day(tmp_path / "plain"))
    assert plain["airports"]["LEMD"]["status"] == "no_data"  # unchanged without the option
    assert sch.validate("surface", s) and sch.validate("upper", fac.upper_file(d))


# =========================================================================== daily: two stages, idempotence, archive
def test_daily_writes_both_stages_and_the_whole_site_checks(built):
    meta = read_key(built, f"days/{DAY}/meta")
    assert meta["stage"] == 2 and meta["files"]["upper"] and meta["risks"][:2] == ["wind", "fog"] and "icing" in meta["risks"]
    for what in ("surface", "upper"):  # the meta names the exact bytes of its files
        assert meta["files"][what] == site.sha256_bytes((built.site / "data" / "days" / DAY / f"{what}.js").read_bytes())
    sch.validate_js((built.site / "data" / "days" / DAY / "upper.js").read_text())
    assert read_key(built, "days/index")["days"] == [DAY]
    assert built.cli("check") == 0


def test_two_builds_of_the_same_day_give_the_same_bytes(built, tmp_path):
    other = World(tmp_path, extra=True)
    other.products()
    assert other.cli("daily", "--upper", "existing") == 0
    a, b = tree(built.site), tree(other.site)
    assert a.keys() == b.keys() and a == b


def test_a_second_daily_changes_no_file(built):
    before = tree(built.site)
    mtimes = {p: p.stat().st_mtime_ns for p in built.site.rglob("*") if p.is_file()}
    assert built.cli("daily", "--upper", "existing") == 0
    assert tree(built.site) == before
    assert {p: p.stat().st_mtime_ns for p in built.site.rglob("*") if p.is_file()} == mtimes


def test_an_archived_day_is_not_rewritten_without_force_and_force_leaves_a_record(tmp_path, capsys):
    w = World(tmp_path)
    w.products()
    assert w.cli("daily", "--upper", "existing") == 0
    surface = w.site / "data" / "days" / DAY / "surface.js"
    mt = surface.stat().st_mtime_ns
    surface.write_bytes(surface.read_bytes() + b" ")  # someone touched the archived file
    touched = surface.read_bytes()
    assert w.cli("build", "--date", DAY) == 0
    assert "archived (untouched)" in capsys.readouterr().out and surface.read_bytes() == touched and surface.stat().st_mtime_ns != mt
    assert w.cli("check") == 1  # the meta no longer matches the file: the archive is verifiable
    assert w.cli("build", "--date", DAY, "--force") == 0
    assert read_key(w, f"days/{DAY}/meta")["forced"] is True
    assert w.cli("check") == 0


def test_a_day_that_is_over_is_archived_even_at_stage_1(tmp_path, capsys):
    w = World(tmp_path)
    assert w.cli("build", "--date", DAY, "--upper", "skip", now="2026-12-16T08:00:00Z") == 0
    assert read_key(w, f"days/{DAY}/meta")["stage"] == 1
    w.products()
    assert w.cli("build", "--date", DAY, now="2026-12-16T09:00:00Z") == 0
    assert "archived (untouched)" in capsys.readouterr().out and read_key(w, f"days/{DAY}/meta")["stage"] == 1


def test_stage_1_is_written_before_the_upper_air_and_stays_valid_if_it_fails(world, monkeypatch, capsys):
    from awr.panel import upper_display as ud

    seen = {}

    def boom(init, root, **kw):
        seen["stage1_on_disk"] = (Path(root) / "site" / "data" / "days" / DAY / "surface.js").is_file()
        raise RuntimeError("GEFS is down")

    monkeypatch.setattr(ud, "run_day", boom)
    assert world.cli("daily", "--upper", "extract") == 0
    assert seen["stage1_on_disk"], "the surface panel must be ready before the upper air is attempted"
    assert read_key(world, f"days/{DAY}/meta")["stage"] == 1 and "GEFS is down" in capsys.readouterr().out + panel_runs(world)
    assert world.cli("check") == 0  # the panel is valid without the upper air
    world.products()  # the next trigger of the same UTC day completes the day
    assert world.cli("daily", "--upper", "existing") == 0
    assert read_key(world, f"days/{DAY}/meta")["stage"] == 2


def panel_runs(w: World) -> str:
    return (w.root / "log" / "runs.jsonl").read_text()


def test_a_later_day_leaves_the_earlier_ones_untouched_and_in_the_index(tmp_path):
    w = World(tmp_path)
    w.products()
    assert w.cli("daily", "--upper", "existing") == 0
    first = tree(w.site / "data" / "days" / DAY)
    fac.write_manifests(w.paths.receipts, "20261216")
    assert w.cli("daily", "--upper", "skip", now="2026-12-16T09:30:00Z") == 0
    assert tree(w.site / "data" / "days" / DAY) == first
    assert read_key(w, "days/index")["days"] == [DAY, "20261216"] and read_key(w, "days/index")["latest"] == "20261216"
    assert w.cli("check", now="2026-12-16T09:30:00Z") == 0


def test_daily_builds_the_earlier_passes_the_mac_slept_through(tmp_path):
    w = World(tmp_path)
    for d in ("20261213", "20261214"):
        fac.write_manifests(w.paths.receipts, d)
    assert w.cli("daily", "--upper", "skip") == 0
    assert read_key(w, "days/index")["days"] == ["20261213", "20261214", DAY]


# =========================================================================== "capture finished" (C0 / D1)
def register_lost(w: World, day: str, cause: str, detail: str = "x") -> None:
    for risk in pin.MANIFEST_RISKS:
        pin.pr.register_missed(w.paths.receipts, risk, day, cause, detail, pd.Timestamp(NOW))


def done_file(w: World, day: str, wind: str = "sealed", complete: bool = True, rehearsal: bool = False, cause: str | None = None) -> None:
    risks = {"wind": {"status": wind}, "fog": {"status": wind}}
    if wind == "lost":
        risks = {r: {"status": "lost", "cause": cause or "source_unavailable", "detail": "x"} for r in ("wind", "fog")}
    p = w.paths.live / "done" / day / "done.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"day": day, "rehearsal": rehearsal, "complete": complete, "risks": risks, "written_utc": NOW}))


def test_done_json_is_the_witness_when_the_capture_writes_it(world):
    assert pin.capture_status(world.paths, DAY)["witness"] == "manifest"  # no done.json yet: the substitute of C0
    done_file(world, DAY, complete=False)
    assert pin.capture_status(world.paths, DAY) == {"state": "pending", "witness": "done.json", "rehearsal": False}
    done_file(world, DAY)
    assert pin.capture_status(world.paths, DAY) == {"state": "done", "witness": "done.json", "rehearsal": False} and pin.capture_done(world.paths, DAY)
    done_file(world, DAY, wind="lost", cause="source_unavailable")
    st = pin.capture_status(world.paths, DAY)
    assert st["state"] == "lost" and st["cause"] == "source_unavailable" and not pin.capture_done(world.paths, DAY)


def test_the_substitute_witness_needs_the_manifest_or_a_lost_entry_and_a_free_lock(world):
    assert pin.capture_status(world.paths, "20261216")["state"] == "pending"  # nothing for that day
    lock = world.paths.live / "pass.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "w") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)  # the capture is running
        assert pin.capture_running(world.paths) and pin.capture_status(world.paths, DAY)["state"] == "running"
    assert not pin.capture_running(world.paths) and pin.capture_status(world.paths, DAY)["state"] == "done"
    register_lost(world, "20261216", "machine_off")
    assert pin.capture_status(world.paths, "20261216") == {"state": "lost", "witness": "manifest", "rehearsal": False, "cause": "machine_off"}


def test_daily_waits_while_the_capture_has_not_finished(tmp_path, capsys):
    w = World(tmp_path)
    done_file(w, DAY, complete=False)
    assert w.cli("daily") == 0
    assert not w.site.exists() and "has not finished" in capsys.readouterr().out
    lock = w.paths.live / "pass.lock"
    (w.paths.live / "done" / DAY / "done.json").unlink()
    with open(lock, "w") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert w.cli("daily") == 0
    assert not w.site.exists()


def test_a_lost_pass_regenerates_the_site_with_the_last_day_and_says_why(tmp_path):
    w = World(tmp_path)
    w.products()
    assert w.cli("daily", "--upper", "existing") == 0
    register_lost(w, "20261216", "source_unavailable", "/Users/x/secret")
    done_file(w, "20261216", wind="lost")
    assert w.cli("daily", now="2026-12-16T13:00:00Z") == 0
    idx = read_key(w, "days/index")
    assert idx["days"] == [DAY] and {"pass_date": "20261216", "cause": "source_unavailable"} in idx["lost"]
    assert "/Users/" not in (w.site / "data" / "days" / "index.js").read_text()  # the detail text stays out
    assert w.cli("check", now="2026-12-16T13:00:00Z") == 0


def test_a_rehearsal_pass_is_read_marked_and_never_counted(tmp_path):
    w = World(tmp_path, rehearsal=True, rehearsal_dir=True)  # rehearsal/manifest/...: where the capture stores it
    assert pin.list_pass_dates(w.paths, "wind") == [] and pin.list_pass_dates(w.paths, "wind", rehearsal=True) == [DAY]
    assert pin.read_manifest(w.paths, "wind", DAY).rehearsal
    done_file(w, DAY, rehearsal=True)
    assert w.cli("daily", "--upper", "skip") == 0
    assert read_key(w, f"days/{DAY}/meta")["rehearsal"] is True


# =========================================================================== the loose ends of the notes
def test_runways_have_the_pairs_and_the_ends_of_the_event(built):
    rw = read_key(built, "static/runways")["airports"]
    assert rw["LEBL"]["pairs"] == [["02", "20"], ["06L", "24R"], ["06R", "24L"]] and rw["LEBL"]["event_ends"] == ["24L", "24R"]
    assert rw["LEBL"]["event_id"] == "aip_lebl_dia"
    assert rw["LEMD"]["event_id"] == "E3" and rw["LEMD"]["event_ends"] == ["32L", "32R", "36L", "36R"]
    assert set(rw) == set(sch.AIRPORTS)
    for icao, a in rw.items():
        in_pairs = sorted(d for p in a["pairs"] for d in p)
        assert in_pairs == sorted(e["d"] for e in a["ends"]), icao  # every end is in exactly one pair
        assert set(a["event_ends"]) <= set(in_pairs)


def test_the_verification_file_gets_receipts_coverage_and_now_and_is_reproducible(tmp_path):
    w = World(tmp_path)
    man = w.paths.receipts / "manifest" / "wind" / f"{DAY}.json"
    rec = w.paths.receipts / "receipts" / ("a" * 40 + ".json")
    rec.parent.mkdir(parents=True)
    rec.write_text(json.dumps({"commit_sha": "a" * 40, "manifest_path": f"manifest/wind/{DAY}.json", "manifest_sha256": hashlib.sha256(man.read_bytes()).hexdigest(),
                               "entry": {"timestamp": "2026-12-15T07:50:00Z"}}))
    cov = {r["lead_h"]: r for r in panel.coverage_rows(w.paths)}
    assert cov[9]["confirmatory"] == 0 and cov[9]["n"] == 10  # deadline 06 UTC, before the receipt
    assert cov[12]["share"] == 1.0 and cov[72]["share"] == 1.0
    a, b = panel.build_verification(w.ctx()), panel.build_verification(w.ctx())
    assert a == b and a["generated_at"] == NOW  # the same sources and the same ``now``: the same bytes
    blocks = {x["id"]: x for x in a["blocks"]}
    assert "prospective-coverage" in blocks and blocks["prospective-coverage"]["rows"][0][0] == "9"
    assert not ver.check(a, REPO, receipts_root=w.paths.receipts, coverage=panel.coverage_rows(w.paths))
    assert panel.build_verification(w.ctx("2026-12-16T09:30:00Z"))["generated_at"] != NOW


def test_lemd_and_lemg_candidate_b_enters_the_switch_with_its_seal(built):
    s = read_key(built, f"days/{DAY}/surface")["airports"]
    for icao in ("LEMD", "LEMG"):
        assert "B" in s[icao]["wind"]["arms"] and "B" in s[icao]["fog"]["arms"]  # the manifest brings B: the switch has it
    # the seal text comes from the REAL cells (the synthetic ``served.json`` has no per-arm table)
    real = panel.Ctx(pin.PanelPaths.default(), built.root, pd.Timestamp(NOW), True)
    obj = panel.build_seals(real)
    cells = {c["cell"]: c for c in obj["switch"]["cells"]}
    for icao in ("LEMD", "LEMG"):
        b = next(o for o in cells[f"{icao}|fog"]["options"] if o["arm"] == "B")
        assert b["role"] == "candidate" and b["short"] == {"en": "candidate, no evidence at this airport", "es": "candidato, sin evidencia en este aeropuerto"}
    lebl = next(o for o in cells["LEBL|wind"]["options"] if o["arm"] == "B")
    assert lebl["short"] != panel.CANDIDATE_NO_EVIDENCE  # only the airports with no evidence of their own


def test_the_site_is_written_with_the_ten_airports_only_when_the_extra_freeze_is_not_there(world):
    world.products()
    assert world.cli("daily", "--upper", "existing") == 0
    s = read_key(world, f"days/{DAY}/surface")["airports"]
    assert s["LEMD"] == {"status": "no_data", "reason": "not sealed in the manifest of the pass"}


# =========================================================================== refusals (plan 5.3)
def test_the_generator_refuses_to_write_if_cells_json_is_not_current(world, capsys):
    cells = world.paths.results / "phase7" / "panel" / "cells.json"
    obj = json.loads(cells.read_text())
    obj["cells"][0]["field1"] = "demostrada (test cerrado)"  # a cell edited by hand
    cells.write_text(json.dumps(obj))
    assert world.cli("daily", "--upper", "skip") == 2
    assert not world.site.exists() and "cells.json is not current" in capsys.readouterr().err


def test_the_generator_refuses_to_start_with_less_than_2_gb_free(world, monkeypatch, capsys):
    monkeypatch.setattr(pin, "free_gb", lambda p: 1.0)
    assert world.cli("daily", "--upper", "skip") == 2
    assert not world.site.exists() and "needs at least" in capsys.readouterr().err


def test_a_manifest_with_an_arm_missing_is_refused_and_nothing_is_written(tmp_path):
    w = World(tmp_path)
    p = w.paths.receipts / "manifest" / "wind" / f"{DAY}.json"
    man = json.loads(p.read_text())
    man["arms"].pop("A0")  # a sealed manifest without the hash of one arm: the reader refuses it, it is not repaired
    p.write_text(json.dumps(man))
    assert w.cli("daily", "--upper", "skip") == 2 and not w.site.exists()


def test_a_second_job_does_not_run_while_the_first_holds_the_lock(world):
    world.root.mkdir(parents=True)
    with open(world.root / "panel.lock", "w") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert world.cli("daily", "--upper", "skip") == 0  # a trigger that finds the panel busy does nothing
        assert world.cli("rebuild-static") == 2
    assert not world.site.exists()


# =========================================================================== isolation (plan 5.4, tests 1 to 4)
def test_the_panel_writes_only_in_its_root_and_runs_no_git(tmp_path, monkeypatch):
    w = World(tmp_path)
    w.products()
    before = {n: tree(p) for n, p in (("receipts", w.paths.receipts), ("live", w.paths.live), ("results", w.paths.results))}
    for p in (w.paths.receipts, w.paths.live, w.paths.results):  # read-only, as the isolation test of the plan asks
        for f in p.rglob("*"):
            f.chmod(f.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
    calls = []
    real_run, real_popen = subprocess.run, subprocess.Popen
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append(a) or real_run(*a, **k))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: calls.append(a) or real_popen(*a, **k))
    try:
        assert w.cli("daily", "--upper", "existing") == 0 and w.cli("check") == 0 and w.cli("zip") == 0
    finally:
        for p in (w.paths.receipts, w.paths.live, w.paths.results):
            for f in p.rglob("*"):
                f.chmod(f.stat().st_mode | stat.S_IWUSR)
    assert {n: tree(p) for n, p in (("receipts", w.paths.receipts), ("live", w.paths.live), ("results", w.paths.results))} == before
    assert calls == []  # no git, no process of any kind


def test_the_script_opens_nothing_it_must_not():
    code = ("import sys; sys.path.insert(0, 'scripts'); import phase7_panel; "
            "bad = [m for m in ('awr.prospective_eval', 'awr.prospective_blind', 'awr.m4_entry') if m in sys.modules]; "
            "print(','.join(bad))")
    r = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, check=True)
    assert r.stdout.strip() == ""
    src = SCRIPT.read_text() + (REPO / "awr" / "panel" / "upper_site.py").read_text()
    assert "test_predictions" not in src and "import subprocess" not in src


def test_check_catches_a_hand_edit_a_private_path_and_a_token(tmp_path):
    w = World(tmp_path)
    w.products()
    assert w.cli("daily", "--upper", "existing") == 0 and w.cli("check") == 0
    ver_js = w.site / "data" / "static" / "verification.js"
    good = ver_js.read_text()
    payload = json.loads(good[good.index("]=") + 2:good.rindex(";")])
    row = next(b for b in payload["blocks"] if b["type"] == "table" and b["rows"])
    cell = next(i for i, c in enumerate(row["rows"][0]) if isinstance(c, str) and any(ch.isdigit() for ch in c))
    row["rows"][0][cell] = "999"  # a figure changed by hand
    ver_js.write_text(sch.to_js("static/verification", payload))
    assert w.cli("check") == 1
    ver_js.write_text(good)
    assert w.cli("check") == 0
    leak = w.site / "data" / "leak.txt"  # a file the byte-for-byte comparison does not know: only the privacy scan can catch it
    owner = pin.read_result_json(w.paths, "phase7/receipts_config.json")["owner"]
    for text in (b"/Users/someone/secret", b"ghp_" + b"a" * 30, b"github_pat_" + b"b" * 30, b"AWR_RECEIPTS_TOKEN", owner.encode()):
        leak.write_bytes(text)
        assert w.cli("check") == 1, text
    leak.unlink()
    assert w.cli("check") == 0


def test_check_reports_a_frozen_file_that_changed(world, monkeypatch, capsys):
    world.products()
    assert world.cli("daily", "--upper", "existing") == 0
    monkeypatch.setattr(pin, "frozen_code_mismatches", lambda paths: ["awr/crosswind.py"])
    assert world.cli("check") == 1 and "frozen file changed: awr/crosswind.py" in capsys.readouterr().err


# =========================================================================== rebuild-static
def test_rebuild_static_touches_no_day(built):
    days = tree(built.site / "data" / "days" / DAY)
    css = built.site / "assets" / "app.css"
    css.write_text("/* stale */")
    assert built.cli("check") == 1
    assert built.cli("rebuild-static") == 0
    assert tree(built.site / "data" / "days" / DAY) == days and built.cli("check") == 0
    assert read_key(built, "days/index")["days"] == [DAY]  # the index is rebuilt from the days on disk


# =========================================================================== zip (P6)
def many_days(w: World, first: str, n: int) -> list[str]:
    """``n`` consecutive days from ``first`` written into the site by cloning the synthetic day with its times shifted (cheap)."""
    base = {k: v for k, v in fac.site_files(w.day).items() if k.startswith("days/")}
    out, t0 = [], pd.Timestamp(first, tz="UTC")
    files = {}
    shift_rx = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
    for i in range(n):
        t = t0 + pd.Timedelta(days=i)
        d = t.strftime("%Y%m%d")
        delta = t - pd.Timestamp(DAY, tz="UTC")
        out.append(d)
        for key, obj in base.items():
            text = shift_rx.sub(lambda m, delta=delta: (pd.Timestamp(m[0]) + delta).strftime("%Y-%m-%dT%H:%M:%SZ"), json.dumps(obj))
            files[key.replace(DAY, d)] = json.loads(text.replace(DAY, d))
    files.update({k: v for k, v in fac.site_files(w.day).items() if not k.startswith("days/")})
    site.write_site(w.site, files, paths=w.paths)
    return out


def test_the_zip_carries_the_last_day_and_the_30_before_and_opens_in_a_clean_folder(tmp_path):
    w = World(tmp_path)
    days = many_days(w, "20261101", 45)  # 1 Nov .. 15 Dec
    out = tmp_path / "x" / "p.zip"
    res = panel.write_zip(w.ctx(), out)
    assert res["days"] == days[-31:] and len(res["days"]) == 31  # today and the 30 days before it
    clean = tmp_path / "clean"
    with zipfile.ZipFile(out) as z:
        assert z.testzip() is None
        z.extractall(clean)
    idx = sch.from_js((clean / "data" / "days" / "index.js").read_text())[1]
    assert idx["days"] == days[-31:] and idx["latest"] == "20261215"
    assert not (clean / "data" / "days" / days[-32]).exists() and (clean / "data" / "days" / days[-31] / "meta.js").is_file()
    assert (clean / "index.html").is_file() and (clean / "assets" / "js" / "core.js").is_file()
    for p in sorted((clean / "data").rglob("*.js")):  # every data file in the zip is valid and the page has all it loads
        key = p.relative_to(clean / "data").with_suffix("").as_posix()
        assert sch.from_js(p.read_text())[0] == key
        if not panel.is_static_key(key):
            sch.validate(sch.kind_of(key), sch.from_js(p.read_text())[1], key)
    html = (clean / "index.html").read_text()
    for src in re.findall(r'(?:src|href)="(assets/[^"]+)"', html):
        assert (clean / src).is_file(), src
    assert panel.write_zip(w.ctx(), tmp_path / "x" / "q.zip") and (tmp_path / "x" / "q.zip").read_bytes() == out.read_bytes()  # same bytes


def test_zip_of_a_single_day_and_the_cli(built, tmp_path):
    out = tmp_path / "one.zip"
    assert built.cli("zip", "--out", str(out), "--days", "0") == 0
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
    assert f"data/days/{DAY}/upper.js" in names and "index.html" in names and names == sorted(names)
    assert not any(n.startswith("data/days/2026121") and DAY not in n for n in names)


def test_the_zip_packs_only_the_files_of_the_site_and_does_the_privacy_check(tmp_path):
    w = World(tmp_path)
    w.products()
    assert w.cli("daily", "--upper", "existing") == 0
    strays = [w.site / "notes.txt", w.site / "data" / "leak.txt", w.site / "data" / "static" / "copy of palette.js", w.site / "assets" / "js" / "mine.js",
              w.site / "assets" / "vendor" / "key.pem", w.site / "assets" / "app.css.bak", w.site / "export.csv"]
    for p in strays:
        p.write_text("nothing special")
    out = tmp_path / "site.zip"
    assert w.cli("zip", "--out", str(out)) == 0
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
    assert all(panel.is_site_file(n) for n in names) and "index.html" in names
    assert not {p.relative_to(w.site).as_posix() for p in strays} & set(names)
    # something private in a file of the site: the zip is not written (the same scan as ``check``)
    page = w.site / "assets" / "js" / "core.js"
    good = page.read_bytes()
    out2 = tmp_path / "private.zip"
    for text in (b"/Users/someone/secret", b"ghp_" + b"a" * 30):
        page.write_bytes(good + b"\n// " + text)
        assert w.cli("zip", "--out", str(out2)) == 2 and not out2.exists(), text
    page.write_bytes(good)
    assert w.cli("zip", "--out", str(out2)) == 0 and out2.is_file()


# =========================================================================== report: times and sizes against the budgets of section 7
def test_the_report_measures_times_and_sizes_and_the_synthetic_day_is_within_budget(built, tmp_path):
    out = tmp_path / "build_report.json"
    assert built.cli("report", "--out", str(out)) == 0
    rep = json.loads(out.read_text())
    # peak RSS is ru_maxrss of the whole process: in the CLI that is the build, inside pytest it is the whole
    # session so far, so only the memory row may deviate here (its budget is checked on real runs)
    assert rep["synthetic"] is True and not [d for d in rep["deviations"] if not d.startswith("memory.peak_rss")]
    assert rep["within_budget"] is (not rep["deviations"])
    items = {b["item"]: b for b in rep["budgets"]}
    for k, budget in panel.SIZE_BUDGETS_MB.items():
        assert items[f"size.{k}"]["budget"] == budget and items[f"size.{k}"]["value"] > 0, k
    assert items["size.upper_day"]["value"] <= 1.0 and items["size.surface_day"]["value"] <= 0.4 and items["size.initial_load"]["value"] <= 3.5
    assert items["time.stage1"]["ok"] and items["time.metar_and_score"]["ok"] and items["time.upper_extraction"]["ok"] is None
    assert any("synthetic day" in n for n in rep["notes"]) and any("extraction was not run" in n for n in rep["notes"])
    assert rep["sizes_mb"]["zip_30_days"] >= rep["sizes_mb"]["zip_one_day"]
    assert "/Users/" not in out.read_text()


def test_the_report_flags_a_deviation(built, monkeypatch):
    monkeypatch.setitem(panel.SIZE_BUDGETS_MB, "surface_day", 0.001)
    rep = panel.make_report(built.ctx())
    assert not rep["within_budget"] and any("size.surface_day" in d for d in rep["deviations"])


def test_report_without_a_run_says_so(world, capsys):
    assert world.cli("report", "--out", str(world.tmp / "r.json")) == 2 and "no run to report" in capsys.readouterr().err


# =========================================================================== upper file from the products (T7 -> site)
def products_frame(rows):
    d = {"init_time": pd.Timestamp("2026-12-15", tz="UTC"), "unit": "FL", "verified": True, "n_members": 31}
    return pd.DataFrame([{**d, "valid_time": d["init_time"] + pd.Timedelta(hours=r["lead_h"]), **r} for r in rows])


def test_upper_file_zones_winds_and_layers_follow_the_products():
    from awr.panel import upper_display as ud

    n = ud.DOMAIN["nlat"] * ud.DOMAIN["nlon"]
    masks = upper_site.zone_masks(ud.DOMAIN)
    assert masks["iberia_baleares"].sum() > 100 and masks["canarias"].sum() > 10 and not (masks["iberia_baleares"] & masks["canarias"]).any()
    field = np.zeros((ud.DOMAIN["nlat"], ud.DOMAIN["nlon"]))
    field[masks["canarias"]] = 0.8  # the product everywhere in the Canary box, nowhere in the peninsula
    ms = np.full(n, 10.0)
    df = products_frame([
        {"lead_h": 30, "risk": "icing", "level": 100, "values": field.ravel().astype("float32")},  # day 1
        {"lead_h": 30, "risk": "icing", "level": 50, "values": np.where(field > 0, 0.4, 0.0).ravel().astype("float32")},
        {"lead_h": 6, "risk": "turbulence", "level": 300, "values": np.zeros(n, "float32")},  # day 0
        {"lead_h": 36, "risk": "contrails", "level": 250, "unit": "hPa", "values": field.ravel().astype("float32")},
        {"lead_h": 30, "risk": "wind_u", "level": 300, "verified": None, "values": ms.astype("float32")},
        {"lead_h": 30, "risk": "wind_v", "level": 300, "verified": None, "values": (-ms).astype("float32")},
    ])
    meta = {"init_time": "2026-12-15T00:00:00Z", "domain": ud.DOMAIN, "thresholds": {"icing": 0.3, "turbulence": 0.07}}
    up = upper_site.build_upper(df, meta, "20261215")
    z = up["zones"]
    assert z["canarias"]["icing"][1] == {"day": 1, "area_share": 1.0, "worst_level": 100, "color": "red"}  # the worst level of the day
    assert z["iberia_baleares"]["icing"][1]["area_share"] == 0.0 and z["iberia_baleares"]["icing"][1]["color"] == "green"
    assert z["canarias"]["icing"][0] == {"day": 0, "area_share": None, "worst_level": None, "color": "grey"}
    assert z["canarias"]["turbulence"][0]["area_share"] == 0.0 and z["canarias"]["contrails"][1]["color"] == "red"
    assert z["canarias"]["contrails"][2]["area_share"] is None  # contrails exist at 24 and 36 h only
    assert sch.decode_pct(up["layers"][0]["grid"], 39, 53).shape == (39, 53)
    wind = up["winds"][0]
    assert np.nanmax(np.abs(sch.decode_signed(wind["u"], 39, 53) - 19.4)) <= 1.0  # 10 m/s in whole knots
    assert np.nanmax(np.abs(sch.decode_signed(wind["v"], 39, 53) + 19.4)) <= 1.0
    assert [(ly["risk"], ly["level"]) for ly in up["layers"]] == [("icing", 50), ("icing", 100), ("turbulence", 300), ("contrails", 250)]
    assert "contrails_model_sha256" not in up  # no frozen contrail model in the products: the file does not name one
    with pytest.raises(upper_site.UpperSiteError, match="run"):
        upper_site.build_upper(df, {**meta, "init_time": "2026-12-16T00:00:00Z"}, "20261215")


def test_the_products_of_the_factory_make_a_valid_upper_file_within_the_budget(tmp_path):
    from awr.panel import upper_display as ud

    path = fac.write_products(tmp_path, DAY)
    df, meta = ud.read_products(path)
    up = upper_site.build_upper(df, meta, DAY)
    assert len(up["layers"]) == 126 and len(up["winds"]) == 60 and upper_site.risks_present(up) == ["icing", "turbulence", "contrails"]
    assert len(up["contrails_model_sha256"]) == 64
    assert len(sch.to_js(f"days/{DAY}/upper", up).encode()) / 1e6 <= 1.0  # the budget of plan 7.1
    assert sch.validate("upper", copy.deepcopy(up))


# =========================================================================== launchd template
def test_the_launchd_template_follows_the_capture_and_is_not_loaded():
    p = REPO / "scripts" / "launchd" / "com.francisco.awr-panel.plist"
    d = plistlib.loads(p.read_bytes())
    assert d["Label"] == "com.francisco.awr-panel" and d["ProgramArguments"] == ["__PYTHON__", "__REPO__/scripts/phase7_panel.py", "daily"]
    assert "/Users/" not in p.read_text() and d["EnvironmentVariables"]["AWR_DATA_DIR"] == "__DATA_DIR__"  # markers, no user paths
    assert [(x["Hour"], x["Minute"]) for x in d["StartCalendarInterval"]] == [(9, 30), (11, 30), (14, 30), (18, 30)]
    assert d["WatchPaths"][0].endswith("prospective/done/latest.json") and d["Nice"] == 10 and d["LowPriorityIO"] is True
    loaded = subprocess.run(["launchctl", "list"], capture_output=True, text=True).stdout if sys.platform == "darwin" else ""
    assert "com.francisco.awr-panel" not in loaded  # the coordinator installs it, not this task
    assert os.access(SCRIPT, os.R_OK)


def test_report_writes_under_the_root_and_never_in_the_results_tree(built):
    before = tree(built.paths.results)
    assert built.cli("report") == 0
    rep = built.root / "build_report.json"
    assert rep.is_file() and json.loads(rep.read_text())["kind"] == "build_report"
    assert tree(built.paths.results) == before  # nothing outside --root
