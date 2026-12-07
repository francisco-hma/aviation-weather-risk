"""Kaggle <-> Mac parity and the satellite branch of G0, on synthetic crops and logs; nothing touches the network."""
import importlib.util
import json
import re
import subprocess
import sys
import textwrap
from importlib.metadata import version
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


def _ids(slots):
    return {slot: {"CLM": f"clm-{slot}", "CTH": f"cth-{slot}"} for slot in slots}


def _side(folder, change=None, slots=None, kernel=None):
    slots = par.fixed_keys() if slots is None else slots
    kernel = kernel or ("mac" if folder.name == "mac" else "someone/awr-sat-parity")

    def work(slot, ids):
        return {"slot": slot, "status": "ok", "record": _record(slot, change if slot == slots[3] else None)}

    assert sx.extract_slots(folder, _ids(slots), COORDS, work, kernel, log=lambda m: None) == 0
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
    with pytest.raises(par.Refused, match="24 slots"):
        par.compare(_side(tmp_path / "mac"), _side(tmp_path / "kaggle", slots=par.fixed_keys()[:23]), ELEVATIONS)


def test_a_failed_slot_saves_nothing(tmp_path):
    def work(slot, ids):
        return {"slot": slot, "status": "failed", "cause": "stage=download"}

    assert sx.extract_slots(tmp_path, {par.fixed_keys()[0]: {}}, COORDS, work, "mac", log=lambda m: None) == 1
    assert not (tmp_path / "parity").exists()


@pytest.mark.parametrize("alias", ["same folder", "linked folder", "linked file"])
def test_one_extraction_compared_with_itself_is_refused(tmp_path, alias):
    mac = _side(tmp_path / "mac", kernel="someone/awr-sat-parity")
    other = mac
    if alias == "linked folder":
        other = tmp_path / "kaggle"
        other.symlink_to(mac)
    elif alias == "linked file":
        other = tmp_path / "kaggle"
        (other / "parity").mkdir(parents=True)
        for path in (mac / "parity").iterdir():
            (other / "parity" / path.name).hardlink_to(path)
    with pytest.raises(par.Refused, match="same file"):
        par.compare(mac, other, ELEVATIONS)


def _rewrite_info(folder, **changes):
    path = folder / "parity/info.json"
    info = json.loads(path.read_text())
    info["provenance"].update(changes)
    path.write_text(json.dumps(info))


@pytest.mark.parametrize("changes, what", [
    ({"kernel": "mac"}, "parity kernel"),
    ({"code_sha256": "0" * 64}, "code_sha256"),
    ({"versions": {"eccodes": "2.0.0", "eumdac": "4.0.0"}}, "eccodes"),
    ({"product_ids": {}}, "24 slots"),
])
def test_a_side_of_another_run_code_or_versions_is_refused(tmp_path, changes, what):
    mac, kaggle = _side(tmp_path / "mac"), _side(tmp_path / "kaggle")
    result = par.compare(mac, kaggle, ELEVATIONS)
    par.check_result(result)
    assert result["provenance"]["mac"]["code_sha256"] == sx.code_sha256()
    assert result["provenance"]["kaggle"]["versions"]["eccodes"]
    _rewrite_info(kaggle, **changes)
    with pytest.raises(par.Refused, match=what):
        par.compare(mac, kaggle, ELEVATIONS)


def test_a_result_without_its_figures_or_provenance_is_not_accepted(tmp_path):
    result = par.compare(_side(tmp_path / "mac"), _side(tmp_path / "kaggle"), ELEVATIONS)
    for broken in ({"pass": True}, {**result, "slots": 23}, {**result, "clm_mismatches": 1},
                   {k: v for k, v in result.items() if k != "provenance"}):
        with pytest.raises(ValueError):
            par.check_result(broken)


def test_the_parity_kernel_crops_only_the_given_slots(tmp_path, monkeypatch, capfd):
    build = _load(REPO / "kaggle/sat_extract/build.py", "sat_kaggle_build_g0")
    ids = {slot: {"CLM": f"clm-{slot}", "CTH": f"cth-{slot}"} for slot in par.fixed_keys()}
    folder = build.build_parity(tmp_path / "build", {"LEMD": [40.47, -3.56]}, "someone", ids)
    meta = json.loads((folder / "kernel-metadata.json").read_text())
    assert meta["is_private"] == "true" and meta["kernel_sources"] == [] and meta["id"] == "someone/awr-sat-parity"
    script = (folder / meta["code_file"]).read_text()
    assert f'"someone/awr-sat-parity", "eccodes=={version("eccodes")}"' in script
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
    info = json.loads((tmp_path / "working/parity/info.json").read_text())["provenance"]
    assert info["kernel"] == "someone/awr-sat-parity" and info["code_sha256"] == sx.code_sha256()
    assert info["product_ids"] == ids
    airports, metas, _ = sx._load_part(next((tmp_path / "working/parity").glob("part-*.npz")))
    assert airports == ["LEMD"] and [m["slot"] for m in metas] == par.fixed_keys()


def test_the_extraction_kernels_stay_out_of_parity_mode(tmp_path):
    build = _load(REPO / "kaggle/sat_extract/build.py", "sat_kaggle_build_g0b")
    folder = build.build(tmp_path, {"LEMD": [40.47, -3.56]}, "someone", resume=False)[0]
    assert "\nPARITY = None  " in (folder / "awr-sat-extract-1.py").read_text()


BASE = {"live_p95_s": 60.0, "mac_projection_h": 100.0, "parity": True, "kaggle_h": 20.0, "mac_custody_h": 30.0,
        "kaggle_all_h": 29.0}
UNMEASURED = {"kaggle_all_h": None}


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
    ({"mac_custody_h": 73.0, **{"kaggle_all_h": None}}, "none"),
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


def _custody_log(path, tail=("2026-12-07T08:00:00Z custody: every part passes its SHA-256: reconciled",)):
    lines = ["2026-12-07T00:00:00Z custody: start",
             "2026-12-07T02:00:00Z custody pass 1 2025-01: +48 saved; 48/100 slots",
             "2026-12-07T05:00:00Z custody: start",  # a restart: the wall clock goes on
             "2026-12-07T06:00:00Z custody pass 1 2025-02: +48 saved; 96/100 slots",
             *tail]
    path.write_text("\n".join(lines) + "\n")
    return path


RECONCILED = "custody: every part passes its SHA-256: reconciled"


def test_custody_hours_run_to_the_reconciliation_of_the_last_run(tmp_path):
    assert br.custody_log_hours(_custody_log(tmp_path / "log")) == 8  # not 6, the last block saved


@pytest.mark.parametrize("tail, what", [
    ((), "not reconciled"),
    ((RECONCILED,), "no instant"),  # the log of today: that line carries no time
    (("2026-12-07T08:00:00Z " + RECONCILED, "2026-12-07T09:00:00Z custody: start"), "not reconciled"),  # an old success
    (("2026-12-07T08:00:00Z " + RECONCILED, "2026-12-07T09:00:00Z custody pass 2 2025-02: +1 saved"), "not reconciled"),
])
def test_custody_hours_need_the_instant_the_last_run_reconciled(tmp_path, tail, what):
    with pytest.raises(br.Refused, match=what):
        br.custody_log_hours(_custody_log(tmp_path / "log", tail))


def _evidence(tmp_path, g0=None, p95=60.0, emissions=48):
    """The files the branch reads; a pilot report or a parity already in ``g0`` is kept."""
    g0 = g0 or tmp_path / "g0"
    g0.mkdir(parents=True, exist_ok=True)
    for name, content in (("pilot_report.json", {"projection": {"hours_worst": 120.0}}),
                          ("sat_parity.json", {"pass": True})):
        if not (g0 / name).exists():
            (g0 / name).write_text(json.dumps(content))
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
    assert result["branch"] == "mixed" and verified == [tmp_path] and result["reason"]
    values = result["values"]
    assert values["kaggle_h"] == 3 and values["mac_custody_h"] == 8 and values["live_p95_s"] == 60
    assert "kaggle_all_h" not in values and "sat_parity" in result["inputs_sha256"]
    br.verify_record(result, g0)


def test_all_in_kaggle_needs_a_measured_complete_extraction(tmp_path):
    g0, argv = _evidence(tmp_path)
    slow = [*argv, "--mac-hours", "80", "--mac-source", "synthetic"]  # the mixed branch does not fit
    br.main(slow, verify=lambda d: None)
    result = json.loads((g0 / "sat_branch.json").read_text())
    assert result["branch"] == "none" and "no measured time" in result["reason"]  # 3 h of development do not scale
    br.verify_record(result, g0)
    br.main([*slow, "--kaggle-all-hours", "20", "--kaggle-all-source", "synthetic run"], verify=lambda d: None)
    result = json.loads((g0 / "sat_branch.json").read_text())
    assert result["branch"] == "kaggle"
    br.verify_record(result, g0)


@pytest.mark.parametrize("change", [
    lambda r: r.update(branch="mac"),
    lambda r: r["values"].update(kaggle_h=1.0),
    lambda r: r["values"].update(mac_projection_h=10.0),
    lambda r: r.pop("values"),
    lambda r: r["sources"].pop("dev_import"),
    lambda r: r["sources"].update(rehearsal_check="/nowhere"),
])
def test_a_record_that_its_files_do_not_give_is_refused(tmp_path, change):
    g0, argv = _evidence(tmp_path)
    br.main(argv, verify=lambda d: None)
    result = json.loads((g0 / "sat_branch.json").read_text())
    change(result)
    with pytest.raises(ValueError):
        br.verify_record(result, g0)


def test_the_command_refuses_a_short_stretch_or_an_unverified_import(tmp_path):
    g0, argv = _evidence(tmp_path, emissions=47)
    with pytest.raises(br.Refused, match="48"):
        br.main(argv, verify=lambda d: None)

    def broken(data_dir):
        raise br.Refused("development import incomplete")

    _evidence(tmp_path)
    with pytest.raises(br.Refused, match="incomplete"):
        br.main(argv, verify=broken)
    assert not (g0 / "sat_branch.json").exists()


def _dev(tmp_path, monkeypatch):
    start = sx.window("dev")[0]
    monkeypatch.setattr(sx, "SETS", {**sx.SETS, "dev": (start, start)})

    def work(slot, ids):
        return {"slot": slot, "status": "ok", "record": _record(slot)}

    sx.run("dev", tmp_path, COORDS, work, lister=lambda t: {}, resources=lambda p: (1e12, 1e12), log=lambda m: None)
    br.verify_dev(tmp_path)
    return next((tmp_path / "phase8/dev/sat").glob("*/part-*.npz"))


def test_the_development_import_is_verified_by_hash(tmp_path, monkeypatch):
    part = _dev(tmp_path, monkeypatch)
    data = bytearray(part.read_bytes())
    data[-1] ^= 1
    part.write_bytes(data)
    with pytest.raises(br.Refused, match="SHA-256"):
        br.verify_dev(tmp_path)


@pytest.mark.parametrize("escape", ["linked file", "hard link", "linked month", "linked sat", "relative name",
                                    "later period"])
def test_a_development_part_that_leads_elsewhere_is_never_read(tmp_path, monkeypatch, escape):
    part = _dev(tmp_path, monkeypatch)
    custody = tmp_path / "phase8/custody/sat/2025-01"
    custody.mkdir(parents=True)
    elsewhere = custody / part.name
    elsewhere.write_bytes(part.read_bytes())  # same bytes: only where they are can give it away
    manifest = next((tmp_path / "phase8/sat_extract/manifest/dev").glob("*.jsonl"))
    row = json.loads(manifest.read_text().splitlines()[0])
    if escape == "linked file":
        part.unlink()
        part.symlink_to(elsewhere)
    elif escape == "hard link":
        part.unlink()
        part.hardlink_to(elsewhere)
    elif escape in ("linked month", "linked sat"):
        folder = part.parent if escape == "linked month" else part.parent.parent
        moved = tmp_path / "moved"
        folder.rename(moved)
        folder.symlink_to(moved)
    else:
        name = (f"2020-10/../../../custody/sat/2025-01/{part.name}" if escape == "relative name"
                else "2025-01/part-20250101T000000Z-1.npz")
        if escape == "later period":
            (part.parent.parent / "2025-01").mkdir()
            (part.parent.parent / name).write_bytes(part.read_bytes())
        manifest.write_text(manifest.read_text() + json.dumps({**row, "part": name, "slots": []}) + "\n")
    opened = []
    monkeypatch.setattr(br.hashlib, "sha256", lambda data: opened.append(data))
    with pytest.raises(br.Refused, match="development"):
        br.verify_dev(tmp_path)
    assert not opened
