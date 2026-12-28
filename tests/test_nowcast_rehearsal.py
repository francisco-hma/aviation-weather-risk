"""Rehearsal, real sources (with fake network) and the two entry scripts (T12b)."""
import importlib.util
import json
import plistlib
import time
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from test_nowcast_live import PHASE7_AIRPORTS, SITES, T0, Clock, Sources, at, metar_rows
from test_nowcast_receipts import Env, config, git, no_activity
from test_nowcast_receipts import authorities as authorities  # fixture

from awr.nowcast import features as ft
from awr.nowcast import live, provisional
from awr.nowcast import live_sources as ls
from awr.nowcast import receipts_nc as nc
from awr.nowcast import rehearsal as rh
from awr.nowcast import sat_extract as se
from awr.nowcast.asof import AsofReader, SlotCalendar
from awr.nowcast.sat_latency import iso
from awr.nowcast.sat_store import Item
from awr.nowcast.tramo import utc

# 49 min (replay) and 14 min (rehearsal) of the 88 min of the offline suite: run locally, skipped in CI (-m "not slow")
pytestmark = pytest.mark.slow

ROOT = Path(__file__).resolve().parent.parent
HALF = pd.Timedelta(minutes=30)


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --------------------------------------------------------------------------- the 24 hours
AMENDMENT = ROOT / "docs/nowcast_protocol_amendment_02.md"
SEAL_SCRIPT = ROOT / "scripts/phase8_seal.py"


def a2_receipts(folder, cfg, tsas, authorities, *, leave_out=None, pushed=True):
    """The receipts working copy of the window with amendment A2 sealed."""
    clock, tsas.clock = tsas.clock, Clock(utc("2027-01-01 00:00Z"))
    (folder / "tsa").mkdir(parents=True)
    for tsa in cfg.tsas:
        for relative in tsa.files():
            name = relative.split("/")[1].split(".")[0]
            (folder / relative).write_bytes((authorities / name / "tsa.crt").read_bytes())
    for name in ("preregistration/manifest.json", "amendments/A1/manifest.json"):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(name)
    held = {"amendment": nc.file_sha256(AMENDMENT), "pre": nc.file_sha256(folder / "preregistration/manifest.json"),
            "a1": nc.file_sha256(folder / "amendments/A1/manifest.json")}
    held.pop(leave_out, None)
    manifest = folder / "amendments/A2/manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"files": held}))
    for tsa in cfg.tsas:
        if tsa.name == leave_out:
            continue
        response = nc.request_timestamp(nc.file_sha256(manifest), tsa.url, tsas.post, nc.openssl3())
        path = folder / f"stamps/{tsa.name}/amendment_A2.tsr"
        path.parent.mkdir(parents=True)
        path.write_bytes(response)
    nc.git(folder, "init", "-q")
    nc.git(folder, "add", "-A")
    nc.git(folder, "commit", "-q", "-m", "seal")
    if pushed:
        nc.git(folder, "update-ref", "refs/remotes/origin/main", "HEAD")
    tsas.clock = clock
    return folder


AMENDMENT4 = ROOT / "docs/nowcast_protocol_amendment_04.md"
LOW_RAM = "low_ram: 1.34 GB < 1.5 GB"


def a4_seal(folder, cfg, tsas, authorities, *, leave_out=None, pushed=True):
    """Amendment A4 sealed on top of the receipts copy of :func:`a2_receipts`."""
    clock, tsas.clock = tsas.clock, Clock(utc("2027-01-14 00:00Z"))
    other = folder / "amendments/A3/manifest.json"
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_text("a3")
    held = {"amendment": nc.file_sha256(AMENDMENT4),
            "pre": nc.file_sha256(folder / "preregistration/manifest.json")}
    held |= {name.lower(): nc.file_sha256(folder / f"amendments/{name}/manifest.json") for name in ("A1", "A2", "A3")}
    held.pop(leave_out, None)
    manifest = folder / "amendments/A4/manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"files": held}))
    for tsa in cfg.tsas:
        if tsa.name == leave_out:
            continue
        response = nc.request_timestamp(nc.file_sha256(manifest), tsa.url, tsas.post, nc.openssl3())
        (folder / f"stamps/{tsa.name}/amendment_A4.tsr").write_bytes(response)
    nc.git(folder, "add", "-A")
    nc.git(folder, "commit", "-q", "-m", "seal A4")
    if pushed:
        nc.git(folder, "update-ref", "refs/remotes/origin/main", "HEAD")
    tsas.clock = clock


class Day:
    """An attempt: a reconciliation drill (one slot nobody runs), then 48 emissions, the seal job at 00:35 and 00:45
    of both nights, and the lines the two jobs log."""

    def __init__(self, tmp_path, authorities, monkeypatch, *, drill=True):
        env = self.env = Env(tmp_path, authorities, monkeypatch, "ensayo/x")
        env.monkeypatch, self.authorities = monkeypatch, authorities
        self.receipts = a2_receipts(tmp_path / "window", env.cfg, env.tsas, authorities)
        if drill:
            (env.repo / ".drill.json").write_text(json.dumps({"defer": ["2350"], "fail_push": True}))
        self.live = tmp_path / "live"
        self.live.mkdir(exist_ok=True)
        config_file = tmp_path / "config.json"
        config_file.write_text("{}")
        self.first = T0 - 3 * HALF
        self.attempt = rh.new_attempt(
            name="x", started_at=at(self.first) - pd.Timedelta(minutes=1), artifact_spec="a", artefact_sha256="a" * 64,
            sat_anchor="anchor", config_path=config_file, seal_script=SEAL_SCRIPT, commit="c")

    def run(self, *, slots=48, skip=(), reconcile=True, refused=None):
        """``refused``: ``{index: cause}`` of slots an emitter refused, recorded as such by the next run."""
        refused = {live.slot_key(T0 + i * HALF): cause for i, cause in (refused or {}).items()}
        skip = {*skip, *(i for i in range(slots) if live.slot_key(T0 + i * HALF) in refused)}
        self.env.monkeypatch.setattr(live._State, "cause", lambda state, key: refused.get(key, "no_run"))
        env, attempt = self.env, self.attempt
        nights = self.first.floor("D")
        jobs = [nights + pd.Timedelta(days=d, minutes=m) for d in (1, 2) for m in (35, 45)]

        def seal_job(until):
            while jobs and jobs[0] < until:
                when = jobs.pop(0)
                status = env.seal(when)  # the order of the job: inventory, then retries
                env.retry(when)
                self.log("seal_runs.jsonl", status=status, branch=attempt["branch"], code=attempt["code"],
                         seal_code=attempt["seal_code"], config_sha256=attempt["config_sha256"])

        before = [self.first, T0 - HALF] if reconcile else [T0 - HALF]
        for t0 in before:
            self.emit(t0, 0)
        for i in range(slots):
            if i not in skip:
                seal_job(at(T0 + i * HALF))
                self.emit(T0 + i * HALF, i)
        seal_job(T0 + pd.Timedelta(days=2))
        self.slots = [live.slot_key(T0 + i * HALF) for i in range(48)]
        self.parity()
        return self

    def log(self, name, **row):
        with open(self.live / name, "a") as handle:
            handle.write(json.dumps(row) + "\n")

    def emit(self, t0, i):
        attempt = self.attempt
        self.env.after(self.env.emit(t0))
        self.log("runs.jsonl", slot=live.slot_key(t0), status="emitted", seconds=20.0 + i, rss_mb=250.0,
                 swap_used_gb=1.0 + i / 100, free_disk_gb=40.0, satellite_s=5.0, sat_publication_min=1.5,
                 code=attempt["code"], config_sha256=attempt["config_sha256"], sources=attempt["sources"],
                 sat_anchor=attempt["sat_anchor"])

    def parity(self, **kw):
        row = {"attempt": rh.attempt_id(self.attempt), "slots": self.slots, "share": 0.0} | kw
        (self.live / "parity.json").write_text(json.dumps(row))

    def seal_a4(self, **kw):
        self.env.monkeypatch.setattr(rh, "A4_AUTHORITIES", ("one", "two"))  # the synthetic ones stand for the two
        a4_seal(self.receipts, self.env.cfg, self.env.tsas, self.authorities, **kw)

    def activity(self, url, headers, params):
        """The server's record: one entry per commit that is in the remote branch."""
        branch = params["ref"]
        commits = git(self.env.bare, "rev-list", branch).split()
        return 200, {}, [{"after": c, "activity_type": "push", "id": i} for i, c in enumerate(commits)]

    def check(self, cfg=None, start=None, http_get=None, **kw):
        result = rh.check(self.env.repo, self.live, cfg or self.env.cfg, self.attempt, receipts=self.receipts,
                          amendment=AMENDMENT, amendment4=AMENDMENT4, start=start,
                          http_get=http_get or self.activity)
        return result | {"bad": [n for n, c in result["criteria"].items() if not c["ok"]]}


def test_a_clean_day_passes_and_each_piece_of_evidence_counts(tmp_path, authorities, monkeypatch):
    day = Day(tmp_path, authorities, monkeypatch).run()
    result = day.check()
    assert result["passed"], result
    criteria = result["criteria"]
    assert result["first"] == "20270112T0920" and result["last"] == "20270113T0850"
    assert criteria["late_stamp_after_index_still_confirmatory"]["slots"] == ["20270112T2350"]
    assert criteria["reconciliation"]["slots"] == ["20270112T0820"]
    assert criteria["failed_push_retried"]["indexes"] == ["20270112"]
    assert criteria["p95_seconds"]["value"] == 20.0 + 45
    assert criteria["latencies"]["metar_min"]["max"] == 4.0 and criteria["latencies"]["satellite_p95_s"] == 5.0
    assert result["emissions_stamped_by_tsa"] == {"one": 48, "two": 48}
    assert result["emission_stamps_by_chain_version"] == {"one v1": 48, "two v1": 48}
    # .seal.json is only a cache: without it the remote still proves the day
    (day.env.repo / ".seal.json").unlink()
    assert day.check()["passed"]

    # no record of the push on the server: nothing is evidence
    empty = day.check(http_get=no_activity)
    assert {"remote_evidence", "all_in_a_verified_index", "index_stamped_by_both_tsas"} <= set(empty["bad"])
    # an authority that did not stamp the published commit
    third = replace(day.env.cfg.tsas[0], name="three")
    found = day.check(cfg=replace(day.env.cfg, tsas=(*day.env.cfg.tsas, third)))
    assert "remote_evidence" in found["bad"]
    assert "stamps of ['one', 'two'] only" in found["criteria"]["remote_evidence"]["errors"]["20270112"]

    runs = [json.loads(line) for line in (day.live / "runs.jsonl").read_text().splitlines()]

    def with_runs(change):
        rows = [r | change if i >= 40 else r for i, r in enumerate(runs)]
        (day.live / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        return day.check()["bad"]

    for change, name in (({"seconds": 181.0}, "p95_seconds"), ({"rss_mb": 401.0}, "rss_mb"),
                         ({"swap_used_gb": 2.6}, "swap_growth_gb"), ({"free_disk_gb": 1.9}, "free_disk_gb"),
                         ({"satellite_s": 91.0}, "latencies"), ({"satellite_s": None}, "latencies"),
                         ({"code": "other"}, "one_attempt"), ({"config_sha256": "other"}, "one_attempt"),
                         ({"sat_anchor": "other"}, "one_attempt")):
        assert with_runs(change) == [name], (change, name)
    # one measure of swap out of 48 is not enough: every emission needs its own
    with_runs({"swap_used_gb": None})
    found = day.check()
    assert found["bad"] == ["swap_growth_gb"]
    swap = found["criteria"]["swap_growth_gb"]
    assert swap["pending"] and swap["unmeasured"] and swap["value"] <= 1
    assert with_runs({}) == []
    day.parity(attempt="of another attempt")
    assert day.check()["bad"] == ["parity"]
    day.parity()
    # the attempt starts after the stretch began, with other code, or without its amendment
    original = dict(day.attempt)
    day.attempt["started_at"] = "2027-01-12T12:00:00Z"
    assert "one_attempt" in day.check(start="20270112T0920")["bad"]
    day.attempt.update(original, artefact="b" * 64)
    assert "one_attempt" in day.check()["bad"]
    day.attempt.update(original)
    (day.receipts / "stamps/two/amendment_A2.tsr").unlink()
    assert day.check()["bad"] == ["amendment_a2_sealed"]

    # the branch is gone from the remote: the local copy proves nothing
    git(day.env.bare, "update-ref", "-d", "refs/heads/ensayo/x")
    gone = day.check()
    assert {"remote_evidence", "all_in_a_verified_index", "failed_push_retried"} <= set(gone["bad"])


def test_without_the_drills_the_day_does_not_pass(tmp_path, authorities, monkeypatch):
    day = Day(tmp_path, authorities, monkeypatch, drill=False).run(reconcile=False)
    assert day.check()["bad"] == ["late_stamp_after_index_still_confirmatory", "reconciliation",
                                  "failed_push_retried"]


def test_one_authority_down_all_day_never_seals(tmp_path, authorities, monkeypatch):
    day = Day(tmp_path, authorities, monkeypatch)
    day.env.tsas.down = {"one"}
    receipts_down = day.env.tsas.down
    result = day.run().check()
    assert receipts_down == {"one"}
    assert {"remote_evidence", "all_in_a_verified_index", "index_stamped_by_both_tsas"} <= set(result["bad"])
    assert result["emissions_stamped_by_tsa"] == {"one": 0, "two": 48}


def test_a_lost_emission_fails_and_the_stretch_starts_again(tmp_path, authorities, monkeypatch):
    day = Day(tmp_path, authorities, monkeypatch).run(slots=60, skip=(5,))
    judged = day.check(start="20270112T0920")
    assert judged["criteria"]["no_lost_emission"] == {"ok": False, "missed": ["20270112T1150"]}
    since = day.attempt["started_at"]
    assert rh.window(day.env.repo, since=since)[-1] == "20270113T1450"  # the latest 48 consecutive emitted ones
    assert rh.window(day.env.repo, since=since)[0] == "20270112T1520"
    assert rh.window(day.env.repo, since="2027-01-13T00:00:00Z")[0] < "20270113T0000"  # nothing older than the attempt qualifies


# --------------------------------------------------------------------------- amendment A4.2
@pytest.mark.parametrize("indices", [(5,), (5, 20)])
def test_with_a4_up_to_two_slots_refused_for_ram_do_not_break_the_stretch(tmp_path, authorities, monkeypatch, indices):
    day = Day(tmp_path, authorities, monkeypatch).run(refused=dict.fromkeys(indices, LOW_RAM))
    accepted = [day.slots[i] for i in indices]
    emitted = [s for s in day.slots if s not in accepted]
    day.parity(slots=emitted)
    # without A4 the rule is the one of before
    before = day.check(start="20270112T0920")
    assert before["criteria"]["no_lost_emission"] == {"ok": False, "missed": accepted}
    assert before["accepted_low_ram_slots"] == [] and not before["amendment_a4"]["applies"]
    assert {"all_in_a_verified_index", "latencies", "p95_seconds", "rss_mb", "swap_growth_gb", "parity"} <= set(
        before["bad"])

    day.seal_a4()
    # the code of the checker is not the one of the attempt: only what the attempt recorded is compared
    monkeypatch.setattr(live, "code_sha256", lambda *a: "code of the checker")
    result = day.check()  # the stretch is found without being named
    assert result["passed"], result
    assert result["accepted_low_ram_slots"] == accepted and result["amendment_a4"]["applies"]
    assert result["first"] == "20270112T0920" and result["last"] == "20270113T0850"
    criteria, n = result["criteria"], 48 - len(indices)
    assert criteria["latencies"]["emissions_with_satellite_time"] == n and criteria["p95_seconds"]["runs"] == n
    assert result["emissions_stamped_by_tsa"] == {"one": n, "two": n}

    # parity over the slots that were not emitted is not the one of this stretch
    day.parity()
    assert day.check()["bad"] == ["parity"]
    day.parity(slots=emitted)
    # the refusal is evidence like any other: without a verified index it does not count
    unproven = day.check(start="20270112T0920", http_get=no_activity)
    assert unproven["accepted_low_ram_slots"] == []
    assert unproven["criteria"]["no_lost_emission"]["missed"] == accepted
    # a stamp of A4 gone: back to the rule of before
    (day.receipts / "stamps/two/amendment_A4.tsr").unlink()
    unsealed = day.check(start="20270112T0920")
    assert unsealed["criteria"]["no_lost_emission"]["missed"] == accepted and not unsealed["passed"]


@pytest.mark.parametrize(("refused", "lost"), [
    ({5: LOW_RAM, 20: LOW_RAM, 30: LOW_RAM}, (5, 20, 30)),
    ({5: LOW_RAM, 20: "low_disk: 1.90 GB < 2.0 GB"}, (20,)),
    ({20: "no_run"}, (20,)),
])
def test_with_a4_a_third_refusal_or_another_cause_breaks_the_stretch(tmp_path, authorities, monkeypatch, refused, lost):
    day = Day(tmp_path, authorities, monkeypatch).run(refused=refused)
    day.seal_a4()
    result = day.check(start="20270112T0920")
    assert not result["passed"]
    assert result["criteria"]["no_lost_emission"]["missed"] == [day.slots[i] for i in lost]
    assert result["accepted_low_ram_slots"] == [day.slots[i] for i in sorted(set(refused) - set(lost))]


@pytest.mark.parametrize("damage", [None, "amendment", "pre", "a1", "a2", "a3", "two", "unpushed"])
def test_a4_counts_only_sealed_by_both_and_pushed(tmp_path, authorities, monkeypatch, damage):
    env = Env(tmp_path, authorities, monkeypatch)
    cfg = named(env.cfg, "digicert", "sectigo")
    folder = a2_receipts(tmp_path / "w", cfg, env.tsas, authorities)
    a4_seal(folder, cfg, env.tsas, authorities, leave_out={"two": "sectigo"}.get(damage, damage),
            pushed=damage != "unpushed")
    if damage is None:
        assert set(rh.amendment_sealed(folder, cfg, AMENDMENT4, "A4")) == {"digicert", "sectigo"}
        return
    with pytest.raises(nc.ReceiptsError):
        rh.amendment_sealed(folder, cfg, AMENDMENT4, "A4")


def named(cfg, *names):
    return replace(cfg, tsas=tuple(replace(tsa, name=name) for tsa, name in zip(cfg.tsas, names, strict=True)))


@pytest.mark.parametrize("names", [("one", "two"), ("digicert", "two")])
def test_two_valid_stamps_of_other_authorities_do_not_activate_a4(tmp_path, authorities, monkeypatch, names):
    env = Env(tmp_path, authorities, monkeypatch)
    cfg = named(env.cfg, *names)
    folder = a2_receipts(tmp_path / "w", cfg, env.tsas, authorities)
    a4_seal(folder, cfg, env.tsas, authorities)
    found = rh.amendment_a4(folder, cfg, AMENDMENT4)
    assert not found["applies"] and "sectigo" in found["error"]


def test_the_parity_command_compares_the_emitted_slots_only_with_a4(tmp_path, authorities, monkeypatch):
    day = Day(tmp_path, authorities, monkeypatch).run(refused={5: LOW_RAM})
    data = tmp_path / "data"
    root = data / "phase8/ensayo/x"
    root.mkdir(parents=True)
    (root / "receipts_repo").symlink_to(day.env.repo)
    (root / "live").symlink_to(day.live)
    (data / "phase8/receipts_repo").symlink_to(day.receipts)
    (root / "attempt.json").write_text(json.dumps(day.attempt))
    command = script("phase8_rehearsal")
    monkeypatch.setattr(command.nc.Config, "load", lambda path: day.env.cfg)
    monkeypatch.setattr(command, "download_iem", lambda slots: {})
    seen = []
    monkeypatch.setattr(command.rh, "parity", lambda repo, slots, iem, attempt: seen.append(slots) or {"share": 0.0})
    argv = ["parity", "--name", "x", "--data-dir", str(data), "--start", "20270112T0920"]
    assert command.main(argv) == 0 and seen[-1] == day.slots
    day.seal_a4()
    assert command.main(argv) == 0 and seen[-1] == [s for s in day.slots if s != day.slots[5]]


def test_a_stamp_that_made_the_first_index_is_not_the_late_case(tmp_path, authorities, monkeypatch):
    day = Day(tmp_path, authorities, monkeypatch, drill=False)
    env = day.env
    env.tsas.down = {"one", "two"}
    env.after(env.emit(T0))
    env.tsas.down = set()
    env.retry(T0 + pd.Timedelta(minutes=10))  # late for t0, but before the index
    env.after(env.emit(T0 + HALF))
    assert env.seal("2027-01-13 00:35Z") == "sealed"
    criteria = day.check(start="20270112T0920")["criteria"]
    assert criteria["stamped_before_t0"]["late"] == ["20270112T0920"]
    assert not criteria["late_stamp_after_index_still_confirmatory"]["ok"]


@pytest.mark.parametrize("change", ["deleted", "replaced"])
def test_an_index_whose_stamp_was_later_removed_from_the_remote_does_not_count(tmp_path, authorities, monkeypatch,
                                                                               change):
    env = Env(tmp_path, authorities, monkeypatch)
    env.after(env.emit(T0))
    assert env.seal("2027-01-13 00:35Z") == "sealed"

    def activity(url, headers, params):
        return 200, {}, [{"after": c, "activity_type": "push"} for c in git(env.bare, "rev-list", "main").split()]

    good, errors = rh.remote_indexes(env.repo, env.cfg, "main", activity)
    assert list(good) == ["20270112"] and not errors
    other = tmp_path / "other"
    nc.git(tmp_path, "clone", "-q", "-b", "main", str(env.bare), str(other))
    stamp = other / "stamps/two/index/20270112.tsr"
    if change == "deleted":
        stamp.unlink()
    else:
        stamp.write_bytes((other / "stamps/one/index/20270112.tsr").read_bytes())
    nc.git(other, "commit", "-q", "-am", change)
    nc.git(other, "push", "-q", "origin", "main")
    good, errors = rh.remote_indexes(env.repo, env.cfg, "main", activity)
    assert not good and "changed later" in errors["20270112"]


@pytest.mark.parametrize("damage", ["amendment", "pre", "a1", "two", "unpushed"])
def test_a_rehearsal_needs_amendment_a2_sealed_by_both_and_pushed(tmp_path, authorities, monkeypatch, damage):
    env = Env(tmp_path, authorities, monkeypatch)
    good = a2_receipts(tmp_path / "good", env.cfg, env.tsas, authorities)
    assert set(rh.amendment_sealed(good, env.cfg, AMENDMENT)) == {"one", "two"}
    bad = a2_receipts(tmp_path / "bad", env.cfg, env.tsas, authorities, leave_out=damage,
                      pushed=damage != "unpushed")
    with pytest.raises(nc.ReceiptsError):
        rh.amendment_sealed(bad, env.cfg, AMENDMENT)


def test_the_manifest_of_a2_must_hold_the_chain_files_of_its_authority(tmp_path, authorities, monkeypatch):
    env = Env(tmp_path, authorities, monkeypatch)
    folder = a2_receipts(tmp_path / "w", env.cfg, env.tsas, authorities)
    monkeypatch.setattr(rh, "AMENDMENT_AUTHORITY", "two")
    with pytest.raises(nc.ReceiptsError, match="two CA file"):
        rh.amendment_sealed(folder, env.cfg, AMENDMENT)


# --------------------------------------------------------------------------- working copy and launchd
def test_init_and_render(tmp_path, authorities, monkeypatch):
    env = Env(tmp_path, authorities, monkeypatch)
    data = tmp_path / "data"
    config_file = tmp_path / "other_config.json"
    config_file.write_text("{}")
    loaded = []
    monkeypatch.setattr(nc.Config, "load", classmethod(lambda cls, path=None: loaded.append(str(path)) or env.cfg))
    module = script("phase8_rehearsal")
    argv = ["--name", "n", "--data-dir", str(data), "--config", str(config_file)]
    clock = Clock("2027-01-12 08:00Z")
    with pytest.raises(nc.ReceiptsError, match="not sealed"):
        module.main(["init", *argv], commit=lambda: "abc", now=clock)
    assert not (data / "phase8/ensayo").exists()
    a2_receipts(data / "phase8/receipts_repo", env.cfg, env.tsas, authorities)
    assert module.main(["init", *argv], commit=lambda: "abc", now=clock) == 0
    root = data / "phase8/ensayo/n"
    assert nc.branch_of(root / "receipts_repo") == "ensayo/n"
    assert json.loads((root / "receipts_repo/.drill.json").read_text()) == {"defer": ["2350"], "fail_push": True}
    attempt = json.loads((root / "attempt.json").read_text())
    assert attempt["code"] == live.code_sha256() and attempt["artefact"] == provisional.Provisional.sha256
    assert attempt["config_sha256"] == nc.file_sha256(config_file) and attempt["commit"] == "abc"
    assert attempt["started_at"] == "2027-01-12T08:00:00Z"
    with pytest.raises(nc.ReceiptsError, match="not empty"):
        module.main(["init", *argv], commit=lambda: "abc", now=clock)

    loaded.clear()
    module.main(["render", "--name", "n", "--data-dir", str(data), "--out", str(tmp_path / "out")])
    assert loaded == [str(config_file)]  # the one of the attempt
    emit = plistlib.loads((tmp_path / "out/com.francisco.awr-nowcast.plist").read_bytes())
    seal = plistlib.loads((tmp_path / "out/com.francisco.awr-nowcast-seal.plist").read_bytes())
    assert [i["Minute"] for i in emit["StartCalendarInterval"]] == [12, 42] and emit["RunAtLoad"]
    assert [i["Minute"] for i in seal["StartCalendarInterval"]] == [0, 10, 20, 30, 40, 50]

    def value(plist, flag):
        args = plist["ProgramArguments"]
        return args[args.index(flag) + 1]

    for plist in (emit, seal):
        assert Path(plist["ProgramArguments"][1]).is_file()
        assert value(plist, "--repo-root") == str(root / "receipts_repo")
        assert value(plist, "--config") == str(config_file)
        assert Path(nc.openssl3(plist["EnvironmentVariables"]["PATH"])).is_file()  # any OpenSSL 3, not only Homebrew's
    assert value(seal, "--branch") == "ensayo/n"
    assert value(emit, "--panel-root") == f"{data}/panel"
    for flag, wanted in (("--lat-metar-min", "10"), ("--lat-sat-min", "20"),
                         ("--after", "awr.nowcast.receipts_nc:after"), ("--sat-anchor", "2026-12-01T00:12:30Z"),
                         ("--artifact", "awr.nowcast.provisional:factory"),
                         ("--sources", "awr.nowcast.live_sources:factory")):
        assert value(emit, flag) == wanted
    # the rendered arguments are accepted by both scripts
    for name, plist in (("phase8_emit", emit), ("phase8_seal", seal)):
        flags = {a for a in plist["ProgramArguments"][2:] if a.startswith("--")}
        source = (ROOT / f"scripts/{name}.py").read_text()
        assert all(f'"{flag}"' in source for flag in flags)
    with pytest.raises(ValueError, match="does not install"):
        rh.render(tmp_path / "Library/LaunchAgents", {}, ROOT / "scripts/launchd")
    with pytest.raises(ValueError, match="marker"):
        rh.render(tmp_path / "other", {}, ROOT / "scripts/launchd")


def test_a_rehearsal_copy_only_on_an_ensayo_branch(tmp_path, authorities):
    cfg = config(authorities)
    for branch in ("main", "ensayos"):
        with pytest.raises(nc.ReceiptsError, match="ensayo/"):
            rh.init_repo(tmp_path / "a", cfg, branch=branch, certs=tmp_path)


# --------------------------------------------------------------------------- entry scripts
def test_the_emission_script_stamps_acknowledges_and_logs_its_budgets(tmp_path, authorities, monkeypatch):
    env = Env(tmp_path, authorities, monkeypatch)
    loaded = []
    monkeypatch.setattr(nc.Config, "load", classmethod(lambda cls, path=None: loaded.append(path) or env.cfg))
    monkeypatch.setattr(nc, "http_post", env.tsas.post)
    monkeypatch.setattr(nc.after, "__kwdefaults__", {"cfg": None, "post": None, "now": env.clock})
    monkeypatch.setattr(live, "free_resources", lambda path: (8.0, 50.0))
    monkeypatch.setattr(ft, "airport_elevations", lambda: dict.fromkeys(PHASE7_AIRPORTS, 10.0))
    module = script("phase8_emit")
    specs = {"a": lambda: provisional.factory(), "s": lambda: Sources(env.clock), "n": nc.after}
    monkeypatch.setattr(module, "load", lambda spec: specs[spec])
    config_file = tmp_path / "other_config.json"
    config_file.write_text("{}")
    argv = ["--artifact", "a", "--sources", "s", "--after", "n", "--lat-metar-min", "10", "--lat-sat-min", "20",
            "--live-root", str(tmp_path / "live"), "--repo-root", str(env.repo), "--config", str(config_file)]
    assert module.main(argv, now=env.clock) == 0
    assert loaded == [config_file]
    assert set(nc.valid_stamps(env.repo, "manifest/20270112/0920.json", env.cfg.tsas)) == {"one", "two"}
    assert json.loads((env.repo / ".handoff.json").read_text())["last"] == "20270112T0920"
    row = json.loads((tmp_path / "live/runs.jsonl").read_text())
    assert row["slot"] == "20270112T0920" and row["status"] == "emitted" and row["after_ok"]
    assert row["seconds"] > 0 and row["rss_mb"] > 10 and row["free_disk_gb"] > 0
    assert row["code"] == live.code_sha256() and row["config_sha256"] == nc.file_sha256(config_file)
    assert row["sources"] == "s" and row["satellite_s"] is None
    # a step that fails is logged and not acknowledged
    env.clock.now = at(T0 + HALF)
    specs["n"] = lambda result, **kw: (_ for _ in ()).throw(RuntimeError("boom"))
    with pytest.raises(RuntimeError, match="boom"):
        module.main(argv, now=env.clock)
    last = json.loads((tmp_path / "live/runs.jsonl").read_text().splitlines()[-1])
    assert last["slot"] == "20270112T0950" and not last["after_ok"]
    assert json.loads((env.repo / ".handoff.json").read_text())["last"] == "20270112T0920"


def test_the_seal_script_checks_the_destination_and_reports_a_failed_push(tmp_path, authorities, monkeypatch):
    env = Env(tmp_path, authorities, monkeypatch)
    env.emit(T0)  # T0 is in the future of the real clock the script uses: nothing is due yet
    monkeypatch.setattr(nc.Config, "load", classmethod(lambda cls, path=None: env.cfg))
    config_file = tmp_path / "config.json"
    config_file.write_text("{}")
    module = script("phase8_seal")
    argv = ["--live-root", str(tmp_path / "live"), "--repo-root", str(env.repo), "--config", str(config_file)]
    asked = []
    assert module.main(argv, token=asked.append, post=env.tsas.post, http_get=no_activity) == 0
    assert asked == ["AWR_RECEIPTS_TOKEN"]
    row = json.loads((tmp_path / "live/seal_runs.jsonl").read_text())
    assert row["status"] == "nothing_due" and row["branch"] == "main" and row["seal_code"] == nc.file_sha256(SEAL_SCRIPT)
    assert not (env.repo / "keys").exists()
    sent = len(env.tsas.sent)
    with pytest.raises(nc.ReceiptsError, match="working copy is on"):
        module.main([*argv, "--branch", "ensayo/other"], token=asked.append, post=env.tsas.post)
    assert len(env.tsas.sent) == sent and len(asked) == 1
    monkeypatch.setattr(nc, "seal", lambda *a, **k: "push_failed")
    assert module.main(argv, token=asked.append, post=env.tsas.post) == 1
    monkeypatch.setattr(nc, "seal", lambda *a, **k: "sealed")
    assert module.main(argv, token=asked.append, post=env.tsas.post) == 0
    assert (env.repo / "keys/nowcast_wind.parquet").is_file()
    with pytest.raises(nc.ReceiptsError, match="working copy"):
        module.main(["--repo-root", str(tmp_path / "empty")], token=asked.append)


# --------------------------------------------------------------------------- parity AWC <-> IEM
def iem_of(*untils):
    rows = {(r["icaoId"], r["obsTime"]): r["rawOb"] for until in untils for r in metar_rows(until)}
    return {icao: pd.DataFrame([(pd.Timestamp(t, unit="s", tz="UTC"), raw.removeprefix("METAR "))
                                for (site, t), raw in sorted(rows.items()) if site == icao],
                               columns=["valid", "metar"])
            for icao in PHASE7_AIRPORTS}


def test_parity_of_the_captured_features_against_iem(tmp_path, authorities, monkeypatch):
    env = Env(tmp_path, authorities, monkeypatch)
    env.emit(T0)
    env.emit(T0 + HALF)
    slots = ["20270112T0920", "20270112T0950"]
    iem = iem_of(at(T0), utc("2027-01-12 12:00Z"))  # also later reports, which the reader must not use
    same = rh.parity(env.repo, slots, iem)
    assert same["cases"] == 2 * len(SITES) and same["differing"] == 0 and same["share"] == 0
    changed = dict(iem)
    frame = iem["LEMD"].copy()
    last = frame["valid"] == utc("2027-01-12 09:00Z")
    frame.loc[last, "metar"] = frame.loc[last, "metar"].str.replace("Q10", "Q09")
    changed["LEMD"] = frame
    found = rh.parity(env.repo, slots, changed)
    assert found["differing"] == 1 and found["causes"] == {"different report text": 1}  # LEMD at 09:20 only
    assert found["share"] == pytest.approx(1 / 6) and any("qnh" in c for c in found["columns"]), found["columns"]
    changed["LEMD"] = iem["LEMD"][~last]
    assert rh.parity(env.repo, slots, changed)["causes"] == {"report only in the AWC capture": 1}


# --------------------------------------------------------------------------- real sources, fake network
def test_the_metar_and_taf_requests():
    asked = []

    def get(url, params):
        asked.append((url, params))
        return b"[]"

    sources = ls.LiveSources(get=get, now=Clock(at(T0)))
    assert sources.metar() == (b"[]", at(T0)) and sources.taf() == (b"[]", at(T0))
    metar, taf = asked
    assert metar[0].endswith("/api/data/metar") and metar[1]["hours"] >= 8
    assert metar[1]["ids"].split(",") == list(PHASE7_AIRPORTS) and taf[0].endswith("/api/data/taf")


class Store:
    def __init__(self, absent=(), fail=False):
        self.absent, self.fail, self.downloads = set(absent), fail, []

    def search(self, product, start, end):
        if self.fail:
            raise RuntimeError("token=SECRETVALUE rejected")
        if (product, iso(start)) in self.absent:
            return []
        pid = f"MSG3-SEVI-{product}-0100-0100-{start:%Y%m%d%H%M%S}.000000000Z-NA-{iso(start)}"
        return [Item(pid, start, start + timedelta(minutes=14))]

    def download(self, product, product_id, dest):
        self.downloads.append((product, product_id))
        Path(dest).write_bytes(b"zip")
        return 3


def fake_crop(paths, coords, cache_dir, slot=None):
    """Cloudy everywhere; the cloud top is 100 m higher in each later slot, so a trend is visible."""
    sites = len(coords)
    height = 500.0 + 100.0 * (pd.Timestamp(slot).timestamp() // 1800 % 48)
    return {"clm": np.full((sites, 15, 15), 2, np.uint8), "cth": np.full((sites, 7, 7), height, np.float32),
            "pixel_rc": np.full((sites, 2), 100, np.int32), "products": {}}


def satellite(tmp_path, store, now):
    coords = {icao: (40.0, -3.0) for icao in PHASE7_AIRPORTS}
    return ls.LiveSatellite(tmp_path / "sat", coords=coords, elevations=dict.fromkeys(PHASE7_AIRPORTS, 10.0),
                            store=lambda: store, read_crop=fake_crop, now=now)


CALENDAR = SlotCalendar(utc("2026-12-01 00:12:30Z"), HALF)


def emission_with(source, t0=T0):
    reader = AsofReader(live=True, slot_calendar=CALENDAR, **rh.LATENCIES)
    return ft.emission_features("LEMD", t0, reader, versions=[], daily={}, elevation_m=10.0, satellite=source)


def test_the_live_satellite_uses_the_expected_slot_and_downloads_each_once(tmp_path):
    store = Store()
    got = emission_with(satellite(tmp_path, store, Clock(at(T0))))
    assert got.features["sat_missing"] == 0 and got.features["cloud_frac_r1"] == 1
    assert got.features["d30_cth_min_r1"] == 100 and got.features["d60_cth_min_r1"] == 200
    # t_cut 09:12 - 20 min -> scan end 08:42:30, nominal 08:30
    assert got.certificate["sat_slot_end"] == utc("2027-01-12 08:42:30Z")
    assert sorted({p[1][-20:] for p in store.downloads}) == [
        "2027-01-12T07:30:00Z", "2027-01-12T08:00:00Z", "2027-01-12T08:30:00Z"]
    again = Store()
    emission_with(satellite(tmp_path, again, Clock(at(T0 + HALF))), T0 + HALF)
    assert sorted({p[1][-20:] for p in again.downloads}) == ["2027-01-12T09:00:00Z"]


def test_a_pair_downloaded_after_t0_is_not_used(tmp_path):
    assert emission_with(satellite(tmp_path, Store(), Clock(T0))).features["sat_missing"] == 1


def test_a_missing_product_or_a_failing_service_only_marks_the_satellite_missing(tmp_path):
    absent = Store(absent={("CTH", "2027-01-12T08:30:00Z")})
    assert emission_with(satellite(tmp_path / "a", absent, Clock(at(T0)))).features["sat_missing"] == 1
    got = emission_with(satellite(tmp_path / "b", Store(fail=True), Clock(at(T0))))
    assert got.features["sat_missing"] == 1
    log = (tmp_path / "b/sat/errors.jsonl").read_text()
    assert "RuntimeError" in log and "SECRETVALUE" not in log


def test_the_provisional_artefact_emits_with_the_real_satellite_source(tmp_path):
    clock = Clock(at(T0))
    source = satellite(tmp_path, Store(), clock)
    emitter = live.Emitter(
        paths=live.Paths(tmp_path / "live", tmp_path / "repo"),
        reader=AsofReader(live=True, slot_calendar=CALENDAR, **rh.LATENCIES), artifact=provisional.factory,
        sources=lambda: Sources(clock, satellite=source), elevations=lambda: dict.fromkeys(PHASE7_AIRPORTS, 10.0),
        now=clock, resources=lambda path: (8.0, 50.0))
    result = live.run_once(emitter)
    assert result.status == "emitted", result.cause
    doc = json.loads((tmp_path / "repo/manifest/20270112/0920.json").read_bytes())
    assert doc["sat_missing"] == [] and {p["event"] for p in doc["predictions"]} == {
        "wind", "wind3h", "v800", "v1500"}
    assert doc["hashes"]["artefact"] == provisional.Provisional.sha256


def test_the_real_crop_function_is_the_default(tmp_path):
    source = ls.LiveSatellite(tmp_path, coords={}, elevations={})
    assert source._read_crop is se.read_crop


class Slow(Store):
    def __init__(self, what):
        super().__init__()
        self.what = what

    def search(self, product, start, end):
        if self.what == "catalogue":
            time.sleep(20)
        return super().search(product, start, end)

    def download(self, product, product_id, dest):
        if self.what == "download":
            time.sleep(20)
        return super().download(product, product_id, dest)


@pytest.mark.parametrize("what", ["catalogue", "download"])
def test_a_slow_service_is_abandoned_at_the_limit_and_the_emission_goes_out(tmp_path, what):
    clock = Clock(T0 - ls.RESERVE - pd.Timedelta(seconds=1))  # one second left for the satellite
    source = satellite(tmp_path, Slow(what), clock)
    emitter = live.Emitter(
        paths=live.Paths(tmp_path / "live", tmp_path / "repo"),
        reader=AsofReader(live=True, slot_calendar=CALENDAR, **rh.LATENCIES), artifact=provisional.factory,
        sources=lambda: Sources(clock, satellite=source), elevations=lambda: dict.fromkeys(PHASE7_AIRPORTS, 10.0),
        now=clock, resources=lambda path: (8.0, 50.0))
    started = time.monotonic()
    result = live.run_once(emitter)
    assert result.status == "emitted", result.cause
    assert time.monotonic() - started < 15 and source.seconds < 3
    doc = json.loads((tmp_path / "repo/manifest/20270112/0920.json").read_bytes())
    assert doc["sat_missing"] == list(PHASE7_AIRPORTS)
    assert "deadline" in (tmp_path / "sat/errors.jsonl").read_text()


def test_the_slow_slot_does_not_cost_the_cached_ones(tmp_path):
    emission_with(satellite(tmp_path, Store(), Clock(at(T0))))
    store = Slow("catalogue")
    source = satellite(tmp_path, store, Clock(T0 + HALF - ls.RESERVE - pd.Timedelta(seconds=1)))
    got = emission_with(source, T0 + HALF)
    assert got.features["sat_missing"] == 1  # the expected slot is the slow one: no older pair takes its place
    assert source.seconds < 3
