"""Kaggle <-> Mac parity and the satellite branch of G0, on synthetic crops and logs; nothing touches the network."""
import importlib.util
import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import numpy as np
import pytest

from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import sat_extract as sx

REPO = Path(__file__).resolve().parent.parent


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


par = _load(REPO / "scripts/phase8_sat_parity.py", "phase8_sat_parity")
br = _load(REPO / "scripts/phase8_sat_branch.py", "phase8_sat_branch")
COORDS = {site: (40.0 + i / 10, -3.0) for i, site in enumerate(PHASE7_AIRPORTS)}
ELEVATIONS = dict.fromkeys(PHASE7_AIRPORTS, 100.0)


def _record(slot, change=None):
    n = len(COORDS)
    record = {"clm": np.full((n, 15, 15), 2, np.uint8), "cth": np.full((n, 7, 7), 900.0, np.float32),
              "pixel_rc": np.full((n, 2), 100, np.int32),
              "meta": {"slot": slot, "present": ["CLM", "CTH"], "catalogued": ["CLM", "CTH"]}}
    record["cth"][0, 0, 0] = np.nan
    if change:
        change(record)
    return record


def _side(folder, change=None, slots=None):
    slots = par.fixed_keys() if slots is None else slots

    def work(slot, ids):
        return {"slot": slot, "status": "ok", "record": _record(slot, change if slot == slots[3] else None)}

    assert sx.extract_slots(folder, {s: {} for s in slots}, COORDS, work, log=lambda m: None) == 0
    return folder


def test_equal_crops_pass(tmp_path):
    result = par.compare(_side(tmp_path / "mac"), _side(tmp_path / "kaggle"), ELEVATIONS)
    assert result["pass"] and result["slots"] == 24 and result["airports"] == 12
    assert result["cth_max_abs_diff"] == result["feature_max_abs_diff"] == 0


def _set(name, index, value):
    return lambda record: record[name].__setitem__(index, value)


@pytest.mark.parametrize("change, counter", [
    (_set("clm", (4, 0, 0), 1), "clm_mismatches"),
    (_set("pixel_rc", (2, 1), 101), "pixel_mismatches"),
    (_set("cth", (5, 6, 6), 900.01), "cth_max_abs_diff"),
    (_set("cth", (5, 6, 6), np.nan), "cth_gap_mismatches"),
    (_set("cth", (1, 3, 3), 2000.0), "feature_max_abs_diff"),
])
def test_any_difference_fails(tmp_path, change, counter):
    result = par.compare(_side(tmp_path / "mac"), _side(tmp_path / "kaggle", change), ELEVATIONS)
    assert not result["pass"] and result[counter] > 0


def test_a_side_without_the_24_slots_is_refused(tmp_path):
    with pytest.raises(par.Refused, match="24 fixed slots"):
        par.compare(_side(tmp_path / "mac"), _side(tmp_path / "kaggle", slots=par.fixed_keys()[:23]), ELEVATIONS)


def test_a_failed_slot_saves_nothing(tmp_path):
    def work(slot, ids):
        return {"slot": slot, "status": "failed", "cause": "stage=download"}

    assert sx.extract_slots(tmp_path, {par.fixed_keys()[0]: {}}, COORDS, work, log=lambda m: None) == 1
    assert not (tmp_path / "parity").exists()


def test_the_parity_kernel_crops_only_the_given_slots(tmp_path, monkeypatch, capfd):
    build = _load(REPO / "kaggle/sat_extract/build.py", "sat_kaggle_build_g0")
    ids = {slot: {"CLM": f"clm-{slot}", "CTH": f"cth-{slot}"} for slot in par.fixed_keys()}
    folder = build.build_parity(tmp_path / "build", {"LEMD": [40.47, -3.56]}, "someone", ids)
    meta = json.loads((folder / "kernel-metadata.json").read_text())
    assert meta["is_private"] == "true" and meta["kernel_sources"] == [] and meta["id"] == "someone/awr-sat-parity"
    script = (folder / meta["code_file"]).read_text()
    assert not re.search(r"__[A-Z]+__", script)
    for old, new in (("/kaggle/working", "working"), ("/kaggle/input", "input"), ("/tmp/awr_code", "code"),
                     ("/tmp/awr_parity_work", "scratch")):
        script = script.replace(old, str(tmp_path / new))
    (tmp_path / "working").mkdir()
    fake = """
    import numpy as np

    def work(slot, ids):
        assert ids == {"CLM": "clm-" + slot, "CTH": "cth-" + slot}
        return {"slot": slot, "status": "ok", "record": {
            "clm": np.zeros((1, 15, 15), np.uint8), "cth": np.zeros((1, 7, 7), np.float32),
            "pixel_rc": np.zeros((1, 2), np.int32),
            "meta": {"slot": slot, "present": ["CLM", "CTH"], "catalogued": ["CLM", "CTH"]}}}

    def no_run(*a, **k):
        raise AssertionError("the bulk extraction must not run")

    sx.store_workers, sx.run = (lambda *a: (work, None)), no_run
    """
    (tmp_path / "fake.py").write_text(textwrap.dedent(fake))
    script = script.replace("\nmain()\n", f"\nexec(open({str(tmp_path / 'fake.py')!r}).read())\nmain()\n")
    secrets = type(sys)("kaggle_secrets")
    secrets.UserSecretsClient = lambda: type("S", (), {"get_secret": lambda self, name: "value"})()
    monkeypatch.setitem(sys.modules, "kaggle_secrets", secrets)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(sys, "path", list(sys.path))
    exec(compile(script, "kernel", "exec"), {"__name__": "__main__"})
    assert "part parity: FINISHED" in capfd.readouterr().out
    airports, metas, _ = sx._load_part(next((tmp_path / "working/parity").glob("part-*.npz")))
    assert airports == ["LEMD"] and [m["slot"] for m in metas] == par.fixed_keys()


def test_the_extraction_kernels_stay_out_of_parity_mode(tmp_path):
    build = _load(REPO / "kaggle/sat_extract/build.py", "sat_kaggle_build_g0b")
    folder = build.build(tmp_path, {"LEMD": [40.47, -3.56]}, "someone", resume=False)[0]
    assert "\nPARITY = None  " in (folder / "awr-sat-extract-1.py").read_text()


BASE = {"live_p95_s": 60.0, "mac_projection_h": 100.0, "parity": True, "kaggle_h": 20.0, "mac_custody_h": 30.0,
        "kaggle_all_h": 29.0}


@pytest.mark.parametrize("change, branch", [
    ({"mac_projection_h": 72.0}, "mac"),
    ({}, "mixed"),
    ({"kaggle_h": 27.0, "mac_custody_h": 72.0}, "mixed"),
    ({"mac_custody_h": 73.0, "kaggle_all_h": 27.0}, "kaggle"),
    ({"kaggle_h": 28.0}, "none"),
    ({"mac_custody_h": 73.0}, "none"),
    ({"parity": False}, "none"),
    ({"live_p95_s": 91.0}, "none"),
    ({"live_p95_s": 91.0, "mac_projection_h": 10.0}, "none"),
])
def test_every_branch_of_section_17(change, branch):
    assert br.decide(**{**BASE, **change}) == branch


def test_missing_figures_do_not_give_a_branch():
    with pytest.raises(br.Refused):
        br.decide(live_p95_s=60.0, mac_projection_h=100.0)


def test_kaggle_log_hours_reads_both_layouts(tmp_path):
    rows = [{"stream_name": "stdout", "time": 3.0, "data": "a"}, {"stream_name": "stdout", "time": 7200.0, "data": "b"}]
    (tmp_path / "array.log").write_text(json.dumps(rows))
    (tmp_path / "lines.log").write_text("[" + "\n,".join(json.dumps(r) for r in rows) + "\n]x\n")
    assert br.kaggle_log_hours(tmp_path / "array.log") == br.kaggle_log_hours(tmp_path / "lines.log") == 2
    (tmp_path / "empty.log").write_text("part 1: FINISHED\n")
    with pytest.raises(br.Refused):
        br.kaggle_log_hours(tmp_path / "empty.log")


def _custody_log(path, reconciled=True):
    lines = ["2026-12-07T00:00:00Z custody: start",
             "2026-12-07T02:00:00Z custody pass 1 2025-01: +48 saved; 48/100 slots",
             "2026-12-07T05:00:00Z custody: start",  # a restart: the wall clock goes on
             "2026-12-07T06:00:00Z custody pass 1 2025-02: +48 saved; 96/100 slots",
             "2026-12-09T00:00:00Z dev: start",
             "2026-12-09T09:00:00Z dev pass 1 2020-10: +48 saved"]
    if reconciled:
        lines.append("custody: every part passes its SHA-256: reconciled")
    path.write_text("\n".join(lines) + "\n")
    return path


def test_custody_hours_are_the_wall_clock_of_a_finished_log(tmp_path):
    assert br.custody_log_hours(_custody_log(tmp_path / "log")) == 6
    with pytest.raises(br.Refused, match="reconciled"):
        br.custody_log_hours(_custody_log(tmp_path / "log", reconciled=False))


def _evidence(tmp_path, p95=60.0, emissions=48):
    g0 = tmp_path / "g0"
    g0.mkdir()
    (g0 / "pilot_report.json").write_text(json.dumps({"projection": {"hours_worst": 120.0}}))
    (g0 / "sat_parity.json").write_text(json.dumps({"pass": True}))
    (tmp_path / "check.json").write_text(json.dumps({"criteria": {"latencies": {
        "satellite_p95_s": p95, "emissions_with_satellite_time": emissions}}}))
    argv = ["--rehearsal-check", str(tmp_path / "check.json"), "--g0", str(g0), "--data-dir", str(tmp_path),
            "--custody-log", str(_custody_log(tmp_path / "log"))]
    for part, seconds in (("1", 3600), ("2", 7200), ("2", 3600), ("3", 1800)):
        log = tmp_path / f"{part}-{seconds}.log"
        log.write_text(json.dumps([{"time": seconds}]))
        argv += ["--kaggle-log", part, str(log)]
    return g0, argv


def test_the_command_records_what_was_measured(tmp_path):
    g0, argv = _evidence(tmp_path)
    verified = []
    assert br.main(argv, verify=verified.append) == 0
    result = json.loads((g0 / "sat_branch.json").read_text())
    assert result["branch"] == "mixed" and verified == [tmp_path]
    values = result["values"]
    assert values["kaggle_h"] == 3 and values["mac_custody_h"] == 6 and values["live_p95_s"] == 60
    assert values["kaggle_all_h"] > values["kaggle_h"]
    assert "sat_parity" in result["inputs_sha256"]


def test_the_command_refuses_a_short_stretch_or_an_unverified_import(tmp_path):
    g0, argv = _evidence(tmp_path, emissions=47)
    with pytest.raises(br.Refused, match="48"):
        br.main(argv, verify=lambda d: None)

    def broken(data_dir):
        raise br.Refused("development import incomplete")

    (tmp_path / "check.json").write_text(json.dumps({"criteria": {"latencies": {
        "satellite_p95_s": 60.0, "emissions_with_satellite_time": 48}}}))
    with pytest.raises(br.Refused, match="incomplete"):
        br.main(argv, verify=broken)
    assert not (g0 / "sat_branch.json").exists()


def test_the_development_import_is_verified_by_hash(tmp_path, monkeypatch):
    start = sx.window("dev")[0]
    monkeypatch.setattr(sx, "SETS", {**sx.SETS, "dev": (start, start)})

    def work(slot, ids):
        return {"slot": slot, "status": "ok", "record": _record(slot)}

    sx.run("dev", tmp_path, COORDS, work, lister=lambda t: {}, resources=lambda p: (1e12, 1e12), log=lambda m: None)
    br.verify_dev(tmp_path)
    part = next((tmp_path / "phase8/dev/sat").glob("*/part-*.npz"))
    data = bytearray(part.read_bytes())
    data[-1] ^= 1
    part.write_bytes(data)
    with pytest.raises(br.Refused, match="SHA-256"):
        br.verify_dev(tmp_path)
