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
import pandas as pd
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
    ({"versions": {"eccodes": "2.0.0", "eumdac": "3.0.0"}}, "eumdac"),
    ({"decoding_sha256": "0" * 64}, "decoding_sha256"),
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


def test_the_kernel_may_run_another_eccodes_than_the_mac_and_both_are_recorded(tmp_path):
    mac, kaggle = _side(tmp_path / "mac"), _side(tmp_path / "kaggle")
    _rewrite_info(kaggle, versions={"eccodes": "2.0.0", "eumdac": version("eumdac")})
    result = par.compare(mac, kaggle, ELEVATIONS)
    assert result["pass"] and result["provenance"]["kaggle"]["versions"]["eccodes"] == "2.0.0"
    assert result["provenance"]["mac"]["versions"]["eccodes"] == version("eccodes")


def test_a_result_without_its_figures_or_provenance_is_not_accepted(tmp_path):
    result = par.compare(_side(tmp_path / "mac"), _side(tmp_path / "kaggle"), ELEVATIONS)
    for broken in ({"pass": True}, {**result, "slots": 23}, {**result, "clm_mismatches": 1},
                   {k: v for k, v in result.items() if k != "provenance"}):
        with pytest.raises(ValueError):
            par.check_result(broken)


def test_the_parity_kernel_crops_only_the_given_slots(tmp_path, monkeypatch, capfd):
    build = _load(REPO / "kaggle/sat_extract/build.py", "sat_kaggle_build_g0")
    ids = {slot: {"CLM": f"clm-{slot}", "CTH": f"cth-{slot}"} for slot in par.fixed_keys()}
    sessions = [{"versions": {"eccodes": "2.99.0"}}, {"versions": {"eccodes": "2.99.0", "eccodeslib": "unknown"}}]
    pins = build.session_pins(sessions)
    assert pins == ["eccodes==2.99.0"]
    with pytest.raises(SystemExit, match="several"):
        build.session_pins([*sessions, {"versions": {"eccodes": "2.50.1"}}])
    folder = build.build_parity(tmp_path / "build", {"LEMD": [40.47, -3.56]}, "someone", ids, pins)
    meta = json.loads((folder / "kernel-metadata.json").read_text())
    assert meta["is_private"] == "true" and meta["kernel_sources"] == [] and meta["id"] == "someone/awr-sat-parity"
    script = (folder / meta["code_file"]).read_text()
    assert """KERNEL, ECCODES = "someone/awr-sat-parity", ["eccodes==2.99.0"]""" in script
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
    printed = capfd.readouterr().out
    assert "part parity: FINISHED" in printed
    assert json.loads(re.search(r"^versions: (.*)$", printed, re.MULTILINE)[1])["eccodes"] == version("eccodes")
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


HEAD = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True,
                      check=True).stdout.strip()


def _session(tmp_path, part, start="2026-12-07T16:08:00Z", hours=1.0, said=None, **more):
    log = tmp_path / f"log-{part}-{start[8:16].replace(':', '')}-{hours}.log"
    said = {"eccodes": version("eccodes")} if said is None else said
    first = f"versions: {json.dumps(said)}\n" if said else "no versions here\n"
    log.write_text(json.dumps([{"time": 1.0, "data": first}, {"time": hours * 3600, "data": "end\n"}]))
    return {"part": part, "start_utc": start, "commit": HEAD, "log": str(log), **more}


def _sessions(tmp_path, *sessions):
    path = tmp_path / "sessions.json"
    path.write_text(json.dumps({"sessions": list(sessions)}))
    return path


def _three(tmp_path, hours=(1.0, 2.0, 0.5)):
    return [_session(tmp_path, part, hours=h) for part, h in enumerate(hours, 1)]


def test_the_hours_are_the_slowest_place_with_every_session(tmp_path):
    failed = _session(tmp_path, 1, "2026-12-08T06:00:00Z", 0.25, said={}, versions={"eccodes": version("eccodes")},
                      versions_source="synthetic")
    cancelled = {"part": 1, "start_utc": "2026-12-08T09:00:00Z", "commit": HEAD, "end_utc": "2026-12-08T11:00:00Z",
                 "source": "version history", "versions": {"eccodes": version("eccodes")}, "versions_source": "x"}
    sessions, digests = br.read_sessions(_sessions(tmp_path, *_three(tmp_path), failed, cancelled))
    assert br.kaggle_hours(sessions) == 3.25  # place 1: 1 + 0.25 + 2; the gaps do not count
    assert min(s["end_utc"] for s in sessions) == "2026-12-07T16:38:00Z"
    assert all(s["commit"] == HEAD for s in sessions) and len(digests) == 4


@pytest.mark.parametrize("spoil, what", [
    (lambda t, s: s.pop(2), "first session"),
    (lambda t, s: s[0].update(start_utc="2026-12-08T06:00:00Z"), "first session"),
    (lambda t, s: s.append(dict(s[0])), "overlap"),
    (lambda t, s: s[0].pop("commit"), "commit"),
    (lambda t, s: s.__setitem__(0, _session(t, 1, said={})), "versions_source"),
    (lambda t, s: s[0].update(versions={"eccodes": "0.1"}), "not those of its log"),
    (lambda t, s: Path(s[0]["log"]).write_text(json.dumps([{"time": 1, "data": "parity: 24 slots saved"}])), "parity"),
])
def test_an_incomplete_list_of_sessions_is_refused(tmp_path, spoil, what):
    sessions = _three(tmp_path)
    spoil(tmp_path, sessions)
    with pytest.raises(br.Refused, match=what):
        br.read_sessions(_sessions(tmp_path, *sessions))


def _parity(**kaggle):
    side = {"decoding_sha256": sx.decoding_sha256(), "versions": {"eccodes": version("eccodes")}}
    return {"pass": True, "provenance": {"mac": side, "kaggle": {**side, **kaggle}}}


def test_every_session_must_decode_as_the_parity_did(tmp_path):
    sessions, _ = br.read_sessions(_sessions(tmp_path, *_three(tmp_path)))
    br.check_against_parity(sessions, _parity())
    for parity, what in ((_parity(versions={"eccodes": "0.1"}), "eccodes"),
                         (_parity(decoding_sha256="0" * 64), "decoding code"), ({"pass": True}, "decoding code")):
        with pytest.raises(br.Refused, match=what):
            br.check_against_parity(sessions, parity)
    with pytest.raises(br.Refused, match="no awr/nowcast"):
        br.check_against_parity([{**sessions[0], "commit": "0" * 40}], _parity())


def test_the_decoding_hash_sees_the_crop_and_not_the_transport():
    here = REPO / "awr/nowcast"
    satellite, extract = (here / "satellite.py").read_text(), (here / "sat_extract.py").read_text()
    base = sx.decoding_sha256(satellite, extract)
    assert base == sx.decoding_sha256()
    assert sx.decoding_sha256(satellite, extract.replace("SLOT_BUDGET_S, LIST_BUDGET_S = 180",
                                                         "SLOT_BUDGET_S, LIST_BUDGET_S = 999")) == base
    assert sx.decoding_sha256(satellite, extract.replace("(0, 1, 2, 3)), values", "(0, 1, 2)), values")) != base
    assert sx.decoding_sha256(satellite + "\n# changed", extract) != base


def _receipts(tmp_path, monkeypatch):
    """A synthetic receipts working copy with A3 pushed, and the activity event; the stamps are stubs."""
    repo = tmp_path / "receipts"

    def put(name, content):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(content)

    for name in ("preregistration/manifest.json", "amendments/A1/manifest.json", "amendments/A2/manifest.json"):
        put(name, name)
    digest = br.nc.file_sha256
    put("amendments/A3/manifest.json", json.dumps({
        "files": {"nowcast_protocol_amendment_03.md": digest(REPO / br.A3["document"])},
        "preregistration_manifest_sha256": digest(repo / "preregistration/manifest.json"),
        "amendment_A1_manifest_sha256": digest(repo / "amendments/A1/manifest.json"),
        "amendment_A2_manifest_sha256": digest(repo / "amendments/A2/manifest.json")}))
    for tsa in ("digicert", "sectigo"):
        put(f"stamps/{tsa}/amendment_A3.tsr", tsa)

    def git(*args):
        return br.nc.git(repo, *br.nc.GIT_IDENTITY, *args).stdout.decode().strip()

    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "seal")
    commit = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/main", commit)
    monkeypatch.setattr(br, "A3", {**br.A3, "commit": commit,
                                   "manifest_sha256": digest(repo / "amendments/A3/manifest.json")})
    monkeypatch.setattr(br, "receipts_repo", lambda: repo)
    stamps = {"gentime": "2026-12-07T22:45:00Z", "bad": None}
    monkeypatch.setattr(br.nc, "verified_at_gentime", lambda r, tsa, response, d: None if tsa.name == stamps["bad"] else 1)
    monkeypatch.setattr(br.nc, "timestamp_time", lambda response, openssl: pd.Timestamp(stamps["gentime"]))
    monkeypatch.setattr(br.nc, "openssl3", lambda path=None: "openssl")
    event = {"id": br.A3["activity_id"], "before": "0" * 40, "after": commit, "ref": "refs/heads/main",
             "timestamp": "2026-12-07T22:45:15Z", "activity_type": "push"}
    activity = tmp_path / "activity.json"
    activity.write_text(json.dumps([{"id": 1}, event]))
    return repo, activity, event, stamps


FIRST_END = "2026-12-08T03:08:00Z"


def test_a3_raises_the_ceiling_only_when_it_is_shown_in_time(tmp_path, monkeypatch):
    repo, activity, event, stamps = _receipts(tmp_path, monkeypatch)
    shown = br.accredit_a3(activity, FIRST_END)
    assert shown["applies"] and shown["limit_h"] == 72, shown
    assert shown["event"] == event and set(shown["gentimes"]) == {"digicert", "sectigo"}

    def refused(first_end=FIRST_END, path=activity):
        found = br.accredit_a3(path, first_end)
        assert not found["applies"] and found["limit_h"] == 27
        return found["reason"]

    assert "activity" in refused(path=None)
    assert "first session" in refused("2026-12-07T22:45:15Z")  # the push is not earlier
    stamps["gentime"] = "2026-12-08T04:00:00Z"
    assert "first session" in refused()
    stamps.update(gentime="2026-12-07T22:45:00Z", bad="sectigo")
    assert "sectigo" in refused()
    stamps["bad"] = None
    for key, value in (("id", 7), ("after", "1" * 40), ("activity_type", "force_push"),
                       ("timestamp", "2026-12-07T22:00:00Z")):
        activity.write_text(json.dumps({**event, key: value}))
        assert "activity event" in refused()
    activity.write_text(json.dumps(event))
    br.nc.git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    assert "remote branch" in refused()
    (repo / "amendments/A3/manifest.json").write_text("{}")
    assert "not the sealed one" in refused()


def test_the_branch_follows_the_ceiling_that_a3_gives(tmp_path, monkeypatch, resolved_dev):
    _, activity, _, _ = _receipts(tmp_path, monkeypatch)
    g0, argv = _evidence(tmp_path, hours=(10.0, 30.0, 10.0))  # between 27 and 72 h
    br.main(argv, verify=lambda d, logs: None)
    result = json.loads((g0 / "sat_branch.json").read_text())
    assert result["branch"] == "none" and result["values"]["kaggle_limit_h"] == 27 and not result["a3"]["applies"]
    br.main([*argv, "--activity", str(activity)], verify=lambda d, logs: None)
    result = json.loads((g0 / "sat_branch.json").read_text())
    assert result["branch"] == "mixed" and result["limits"]["kaggle_h"] == 72 and result["a3"]["applies"]
    br.verify_record(result, g0, tmp_path)
    activity.write_text("[]")
    with pytest.raises(ValueError):
        br.verify_record(result, g0, tmp_path)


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


@pytest.fixture
def resolved_dev(tmp_path, monkeypatch):
    """A development period of one slot, resolved, in ``tmp_path``."""
    _given_up(tmp_path, monkeypatch, "2020-10-15T00:00:00Z", ["absent", "absent"])


def _evidence(tmp_path, g0=None, p95=60.0, emissions=48, hours=(1.0, 3.0, 0.5), accepted=None, report=None):
    """The files the branch reads; a pilot report or a parity already in ``g0`` is kept."""
    g0 = g0 or tmp_path / "g0"
    g0.mkdir(parents=True, exist_ok=True)
    for name, content in (("pilot_report.json", {"projection": {"hours_worst": 120.0}}),
                          ("sat_parity.json", _parity())):
        if not (g0 / name).exists():
            (g0 / name).write_text(json.dumps(content))
    listed = {} if accepted is None else {"accepted_low_ram_slots": accepted, "passed": True,
                                          "first": "20261208T0920", "last": "20261209T0850"}
    listed |= report or {}
    (tmp_path / "check.json").write_text(json.dumps({"criteria": {"latencies": {
        "satellite_p95_s": p95, "emissions_with_satellite_time": emissions}}, **listed}))
    argv = ["--rehearsal-check", str(tmp_path / "check.json"), "--g0", str(g0), "--data-dir", str(tmp_path),
            "--custody-log", str(_custody_log(tmp_path / "log")),
            "--sessions", str(_sessions(tmp_path, *_three(tmp_path, hours)))]
    return g0, argv


def test_the_command_records_what_was_measured(tmp_path, resolved_dev):
    g0, argv = _evidence(tmp_path)
    verified = []
    assert br.main(argv, verify=lambda d, logs: verified.append(d)) == 0
    result = json.loads((g0 / "sat_branch.json").read_text())
    assert result["branch"] == "mixed" and verified == [tmp_path] and result["reason"]
    values = result["values"]
    assert values["kaggle_h"] == 3 and values["mac_custody_h"] == 8 and values["live_p95_s"] == 60
    assert "kaggle_all_h" not in values and "sat_parity" in result["inputs_sha256"]
    assert [s["commit"] for s in result["sessions"]] == [HEAD] * 3
    br.verify_record(result, g0, tmp_path)


SLOT_A, SLOT_B, SLOT_C = "20261208T1220", "20261208T1250", "20261208T1320"


@pytest.mark.parametrize(("emissions", "accepted"), [(48, []), (47, [SLOT_A]), (46, [SLOT_A, SLOT_B])])
def test_the_stretch_may_lack_the_slots_the_check_accepted(tmp_path, monkeypatch, resolved_dev, emissions, accepted):
    asked = []
    monkeypatch.setattr(br.rh, "amendment_sealed", lambda receipts, cfg, document, name: asked.append((document, name)))
    g0, argv = _evidence(tmp_path, emissions=emissions, accepted=accepted)
    assert br.main(argv, verify=lambda d, logs: None) == 0
    br.verify_record(json.loads((g0 / "sat_branch.json").read_text()), g0, tmp_path)
    wanted = (br.REPO / "docs/nowcast_protocol_amendment_04.md", "A4")
    assert asked == ([wanted] * 2 if accepted else [])  # at the decision and again at G0


@pytest.mark.parametrize(("emissions", "accepted"), [
    (47, None), (47, []), (46, [SLOT_A]), (48, [SLOT_A]), (45, [SLOT_A, SLOT_B, SLOT_C]), (46, [SLOT_A, SLOT_A]),
    (47, SLOT_A), (47, [None]), (47, [{}]), (47, ["20261210T1220"]),
])
def test_a_stretch_short_of_emissions_the_check_does_not_list_is_refused(tmp_path, monkeypatch, emissions, accepted):
    monkeypatch.setattr(br.rh, "amendment_sealed", lambda *a: {})
    _evidence(tmp_path, emissions=emissions, accepted=accepted)
    with pytest.raises(br.Refused):
        br.live_p95(tmp_path / "check.json")


@pytest.mark.parametrize("report", [
    {"passed": False},  # e.g. a timed emission left out of the verified index
    {"passed": None}, {"passed": "yes"}, {"first": None}, {"first": "no slot"}, {"last": "20261209T0920"},
])
def test_a_reduced_stretch_needs_a_passed_check_of_its_48_slots(tmp_path, monkeypatch, report):
    monkeypatch.setattr(br.rh, "amendment_sealed", lambda *a: {})
    _evidence(tmp_path, emissions=47, accepted=[SLOT_A], report=report)
    with pytest.raises(br.Refused):
        br.live_p95(tmp_path / "check.json")


def test_accepted_slots_need_the_stamps_of_a4_at_g0(tmp_path, monkeypatch, resolved_dev):
    def sealed(receipts, cfg, document, name):
        raise br.nc.ReceiptsError("amendment A4 is not sealed")

    monkeypatch.setattr(br.rh, "amendment_sealed", lambda *a: {})
    g0, argv = _evidence(tmp_path, emissions=47, accepted=[SLOT_A])
    br.main(argv, verify=lambda d, logs: None)
    record = json.loads((g0 / "sat_branch.json").read_text())
    monkeypatch.setattr(br.rh, "amendment_sealed", sealed)
    with pytest.raises(br.Refused, match="A4"):
        br.live_p95(tmp_path / "check.json")
    with pytest.raises(ValueError, match="A4"):
        br.verify_record(record, g0, tmp_path)


def test_all_in_kaggle_needs_a_measured_complete_extraction(tmp_path, resolved_dev):
    g0, argv = _evidence(tmp_path)
    slow = [*argv, "--mac-hours", "80", "--mac-source", "synthetic"]  # the mixed branch does not fit
    br.main(slow, verify=lambda d, logs: None)
    result = json.loads((g0 / "sat_branch.json").read_text())
    assert result["branch"] == "none" and "no measured time" in result["reason"]  # 3 h of development do not scale
    br.verify_record(result, g0, tmp_path)
    br.main([*slow, "--kaggle-all-hours", "20", "--kaggle-all-source", "synthetic run"], verify=lambda d, logs: None)
    result = json.loads((g0 / "sat_branch.json").read_text())
    assert result["branch"] == "kaggle"
    br.verify_record(result, g0, tmp_path)


@pytest.mark.parametrize("change", [
    lambda r: r.update(branch="mac"),
    lambda r: r["values"].update(kaggle_h=1.0),
    lambda r: r["values"].update(mac_projection_h=10.0),
    lambda r: r.pop("values"),
    lambda r: r["sources"].pop("dev_import"),
    lambda r: r["sources"].update(rehearsal_check="/nowhere"),
])
def test_a_record_that_its_files_do_not_give_is_refused(tmp_path, change, resolved_dev):
    g0, argv = _evidence(tmp_path)
    br.main(argv, verify=lambda d, logs: None)
    result = json.loads((g0 / "sat_branch.json").read_text())
    br.verify_record(result, g0, tmp_path)  # as written it passes: what refuses it below is the change
    change(result)
    with pytest.raises(ValueError):
        br.verify_record(result, g0, tmp_path)


def test_the_command_refuses_a_short_stretch_or_an_unverified_import(tmp_path):
    g0, argv = _evidence(tmp_path, emissions=47)
    with pytest.raises(br.Refused, match="48"):
        br.main(argv, verify=lambda d, logs: None)

    def broken(data_dir, logs):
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


MIXED = "2021-02-11T09:30:00Z"
HARD = ["failed_hard"] * sx.MAX_HARD


def _mismatch(slot, kind="PlatformMismatch"):
    return f"failed {slot}: stage=pair type={kind} http=None\n"


def _given_up(tmp_path, monkeypatch, slot, states):
    """A development period of one slot, with ``states`` in its index and no part."""
    at = pd.Timestamp(slot).to_pydatetime()
    monkeypatch.setattr(sx, "SETS", {**sx.SETS, "dev": (at, at)})
    index = sx.index_root(tmp_path, "dev")
    index.mkdir(parents=True, exist_ok=True)
    sx.append_index(index / f"{slot[:7]}.jsonl", [(slot, state) for state in states])


def _kaggle_log(tmp_path, text):
    path = tmp_path / "kaggle.log"
    path.write_text(json.dumps([{"time": 1.0, "data": "versions: {}\n"}, {"time": 2.0, "data": text}]))
    return path


def test_the_listed_slots_are_the_two_with_products_of_two_platforms():
    assert sorted(br.MIXED_SLOTS) == ["2021-02-11T09:30:00Z", "2024-08-20T09:30:00Z"]
    for slot, ids in br.MIXED_SLOTS.items():
        assert set(ids) == {"CLM", "CTH"} and sx.platform_of(ids["CLM"]) != sx.platform_of(ids["CTH"])
        assert {sx.iso(sx.parse_nominal(pid)) for pid in ids.values()} == {slot}


@pytest.mark.parametrize("slot", ["2021-02-11T09:30:00Z", "2024-08-20T09:30:00Z"])
def test_a_listed_slot_given_up_for_its_platforms_is_accepted(tmp_path, monkeypatch, slot):
    _given_up(tmp_path, monkeypatch, slot, HARD)
    log = _kaggle_log(tmp_path, _mismatch(slot))
    assert br.verify_dev(tmp_path, [log]) == {slot: br.MIXED_SLOTS[slot]}


@pytest.mark.parametrize(("slot", "states", "line"), [
    (MIXED, [*HARD, "failed"], _mismatch(MIXED)),  # a network failure among its counts
    (MIXED, HARD[1:] + ["failed"] * (sx.MAX_FAILED - sx.MAX_HARD + 1), _mismatch(MIXED)),  # exhausted, too few hard
    (MIXED, HARD[1:], _mismatch(MIXED)),  # too few hard: still pending
    (MIXED, [], _mismatch(MIXED)),  # never tried
    (MIXED, HARD, ""),
    (MIXED, HARD, _mismatch("2024-08-20T09:30:00Z")),
    (MIXED, HARD, _mismatch(MIXED, "TimeMismatch")),
    ("2021-02-11T10:00:00Z", HARD, _mismatch("2021-02-11T10:00:00Z")),  # not in the list
])
def test_any_other_unresolved_slot_is_refused(tmp_path, monkeypatch, slot, states, line):
    _given_up(tmp_path, monkeypatch, slot, states)
    with pytest.raises(br.Refused, match="incomplete"):
        br.verify_dev(tmp_path, [_kaggle_log(tmp_path, line)])


def _say(tmp_path, text):
    """``text`` in the log of the second session of ``_evidence``."""
    log = Path(json.loads((tmp_path / "sessions.json").read_text())["sessions"][1]["log"])
    rows = json.loads(log.read_text())
    log.write_text(json.dumps([*rows[:-1], {"time": 2.0, "data": text}, *rows[-1:]]))


def test_the_record_lists_the_accepted_slots_and_is_checked_again(tmp_path, monkeypatch):
    _given_up(tmp_path, monkeypatch, MIXED, HARD)
    g0, argv = _evidence(tmp_path)
    _say(tmp_path, _mismatch(MIXED))
    assert br.main(argv) == 0
    result = json.loads((g0 / "sat_branch.json").read_text())
    assert result["mixed_platform_slots"] == {MIXED: br.MIXED_SLOTS[MIXED]}
    br.verify_record(result, g0, tmp_path)
    other = "2024-08-20T09:30:00Z"
    for spoiled in ({}, {MIXED: br.MIXED_SLOTS[other]}, {**result["mixed_platform_slots"], other: br.MIXED_SLOTS[other]},
                    {**result["mixed_platform_slots"], "2021-02-11T10:00:00Z": None}, None):
        with pytest.raises(ValueError, match="mixed-platform"):
            br.verify_record({**result, "mixed_platform_slots": spoiled}, g0, tmp_path)
    removed = {k: v for k, v in result.items() if k != "mixed_platform_slots"}
    with pytest.raises(ValueError, match="mixed-platform"):
        br.verify_record(removed, g0, tmp_path)


@pytest.mark.parametrize(("states", "refusal"), [
    (HARD[1:], "incomplete"),  # still pending
    ([], "incomplete"),  # never tried
    (["failed"] * sx.MAX_FAILED, "incomplete"),  # exhausted and not accepted
    (["absent", "absent"], "mixed-platform"),  # resolved, but without the counts of an exception
])
def test_a_slot_added_to_the_record_is_refused(tmp_path, monkeypatch, states, refusal):
    other = "2024-08-20T09:30:00Z"
    _given_up(tmp_path, monkeypatch, MIXED, HARD)
    g0, argv = _evidence(tmp_path)
    _say(tmp_path, _mismatch(MIXED) + _mismatch(other))
    assert br.main(argv) == 0
    result = json.loads((g0 / "sat_branch.json").read_text())
    _given_up(tmp_path, monkeypatch, other, states)
    both = [pd.Timestamp(t).to_pydatetime() for t in (MIXED, other)]
    monkeypatch.setattr(sx, "slots", lambda start, end: both)
    if refusal == "incomplete":  # the record as written, too
        with pytest.raises(ValueError, match=refusal):
            br.verify_record(result, g0, tmp_path)
    else:
        br.verify_record(result, g0, tmp_path)
    added = {**result, "mixed_platform_slots": {**result["mixed_platform_slots"], other: br.MIXED_SLOTS[other]}}
    with pytest.raises(ValueError, match=refusal):
        br.verify_record(added, g0, tmp_path)


def test_an_index_lost_after_the_import_is_refused(tmp_path, monkeypatch):
    _given_up(tmp_path, monkeypatch, MIXED, HARD)
    g0, argv = _evidence(tmp_path)
    _say(tmp_path, _mismatch(MIXED))
    assert br.main(argv) == 0
    result = json.loads((g0 / "sat_branch.json").read_text())
    br.verify_record(result, g0, tmp_path)
    (sx.index_root(tmp_path, "dev") / "2021-02.jsonl").unlink()
    for record in (result, {k: v for k, v in result.items() if k != "mixed_platform_slots"}):
        with pytest.raises(ValueError, match="incomplete"):
            br.verify_record(record, g0, tmp_path)


def test_a_record_must_cite_every_session_log_it_was_decided_with(tmp_path, resolved_dev):
    g0, argv = _evidence(tmp_path)
    br.main(argv, verify=lambda d, logs: None)
    result = json.loads((g0 / "sat_branch.json").read_text())
    del result["inputs_sha256"][next(k for k in result["inputs_sha256"] if k.startswith("kaggle_log_"))]
    with pytest.raises(ValueError, match="kaggle_log"):
        br.verify_record(result, g0, tmp_path)


@pytest.mark.parametrize("emissions", [24, 47, 48])
def test_partial_reading_accepts_a_stretch_not_yet_finished(tmp_path, emissions):
    _evidence(tmp_path, emissions=emissions, report={"passed": False})
    assert br.live_p95(tmp_path / "check.json", 24) == 60.0
    assert br.live_emissions(tmp_path / "check.json", 24) == emissions


@pytest.mark.parametrize(("emissions", "p95", "minimum"), [
    (23, 60.0, 24), (49, 60.0, 24), (30, None, 24), (24, 60.0, 0), (24, 60.0, True), (24.0, 60.0, 24)])
def test_partial_reading_refuses_what_is_out_of_its_bounds(tmp_path, emissions, p95, minimum):
    _evidence(tmp_path, emissions=emissions, p95=p95)
    with pytest.raises(br.Refused):
        br.live_p95(tmp_path / "check.json", minimum)


def test_default_reading_still_refuses_24_emissions(tmp_path):
    _evidence(tmp_path, emissions=24)
    with pytest.raises(br.Refused):
        br.live_p95(tmp_path / "check.json")


def test_partial_reading_keeps_the_a4_conditions(tmp_path, monkeypatch):
    monkeypatch.setattr(br.rh, "amendment_sealed", lambda *a: {})
    _evidence(tmp_path, emissions=30, accepted=[SLOT_A], report={"passed": False})
    with pytest.raises(br.Refused):
        br.live_p95(tmp_path / "check.json", 24)
    _evidence(tmp_path, emissions=47, accepted=[SLOT_A, SLOT_B, SLOT_C])
    with pytest.raises(br.Refused):
        br.live_p95(tmp_path / "check.json", 24)


def test_partial_record_round_trip(tmp_path, resolved_dev):
    g0, argv = _evidence(tmp_path, emissions=24, report={"passed": False})
    br.main([*argv, "--live-min-emissions", "24"], verify=lambda d, logs: None)
    result = json.loads((g0 / "sat_branch.json").read_text())
    assert result["values"]["live_emissions"] == 24 and result["values"]["live_min_emissions"] == 24
    br.verify_record(result, g0, tmp_path)
    result["values"]["live_emissions"] = 25
    with pytest.raises(ValueError):
        br.verify_record(result, g0, tmp_path)
    result["values"]["live_emissions"] = 24
    result["values"]["live_min_emissions"] = 30
    with pytest.raises(ValueError):
        br.verify_record(result, g0, tmp_path)


def test_default_mode_writes_no_partial_keys(tmp_path, resolved_dev):
    g0, argv = _evidence(tmp_path)
    br.main(argv, verify=lambda d, logs: None)
    values = json.loads((g0 / "sat_branch.json").read_text())["values"]
    assert "live_emissions" not in values and "live_min_emissions" not in values


def test_main_refuses_24_emissions_without_the_flag(tmp_path, resolved_dev):
    _, argv = _evidence(tmp_path, emissions=24)
    with pytest.raises(br.Refused):
        br.main(argv, verify=lambda d, logs: None)


def test_partial_measure_reads_the_check_once(tmp_path, monkeypatch, resolved_dev):
    g0, argv = _evidence(tmp_path, emissions=24, report={"passed": False})
    check = tmp_path / "check.json"
    original = check.read_bytes()
    other = json.dumps({"criteria": {"latencies": {"satellite_p95_s": 99.0, "emissions_with_satellite_time": 40}},
                        "passed": False}).encode()
    real_bytes, real_text = Path.read_bytes, Path.read_text

    def swap(path):
        if path == check:
            check.write_bytes(other)

    def read_bytes(self):
        data = real_bytes(self)
        swap(self)
        return data

    def read_text(self, *a, **k):
        data = real_text(self, *a, **k)
        swap(self)
        return data

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    monkeypatch.setattr(Path, "read_text", read_text)
    br.main([*argv, "--live-min-emissions", "24"], verify=lambda d, logs: None)
    monkeypatch.undo()
    result = json.loads((g0 / "sat_branch.json").read_text())
    import hashlib
    assert result["values"]["live_p95_s"] == 60.0 and result["values"]["live_emissions"] == 24
    assert result["inputs_sha256"]["rehearsal_check"] == hashlib.sha256(original).hexdigest()


def test_partial_record_needs_a_strict_int_count_equal_to_the_check(tmp_path, resolved_dev):
    g0, argv = _evidence(tmp_path, emissions=1, report={"passed": False})
    br.main([*argv, "--live-min-emissions", "1"], verify=lambda d, logs: None)
    result = json.loads((g0 / "sat_branch.json").read_text())
    br.verify_record(result, g0, tmp_path)
    for bad in (True, 1.0, 2):
        record = json.loads(json.dumps(result))
        record["values"]["live_emissions"] = bad
        with pytest.raises(ValueError):
            br.verify_record(record, g0, tmp_path)
    record = json.loads(json.dumps(result))
    record["values"]["live_min_emissions"] = True
    with pytest.raises(ValueError):
        br.verify_record(record, g0, tmp_path)
