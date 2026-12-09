"""Live emission without network (T12a): synthetic reports, a fake artefact, a clock under the test's control."""
import dataclasses
import errno
import hashlib
import importlib.util
import json
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from awr.custody import PHASE7_AIRPORTS
from awr.nowcast import features, live, panel_data
from awr.nowcast.asof import AsofReader, SatellitePair, SlotCalendar
from awr.nowcast.live_daily import CANDIDATE, WIND_LEADS, current_run
from awr.nowcast.live_sources import LiveSatellite
from awr.nowcast.sat_store import Item
from awr.nowcast.tramo import utc

LAT = {"lat_metar": pd.Timedelta(minutes=10), "lat_sat": pd.Timedelta(minutes=20)}
CALENDAR = SlotCalendar(pd.Timestamp("2027-01-01 00:12Z"), pd.Timedelta(minutes=30))
SITES = ("LEBL", "LEMD", "LEZL")  # the other nine have no report: no candidate key
HALF = pd.Timedelta(minutes=30)
T0 = utc("2027-01-12 09:20")


def at(t0, minutes=-8):
    return t0 + pd.Timedelta(minutes=minutes)


def metar_rows(until, extra=()):
    """Every report received by ``until``: one every 30 min per site, received 4 min after its observation."""
    rows = []
    for t in pd.date_range(until.floor("30min") - pd.Timedelta(hours=13), until, freq="30min"):
        received = t + pd.Timedelta(minutes=4)
        if received > until:
            continue
        step = int(t.timestamp() // 1800)
        for site in SITES:
            raw = (f"METAR {site} {t:%d%H%M}Z {('27003KT', '34028G35KT', '09012KT')[step % 3]} "
                   f"{('9999 FEW012', '0500 FG VV002')[step % 2]} 1{step % 7}/07 Q10{10 + step % 9}")
            rows.append({"icaoId": site, "obsTime": int(t.timestamp()), "rawOb": raw,
                         "receiptTime": received.isoformat()})
    return rows + list(extra)


class Satellite:
    def __init__(self, extra=0.0, after=None):
        self.extra, self.after = extra, after

    def pairs(self, station, ends):
        out = []
        for end in ends:
            value = float(end.timestamp() // 1800 % 5)
            if self.after is not None and end > self.after:
                value += self.extra
            out.append(SatellitePair(end, value, value, end + pd.Timedelta(minutes=12),
                                     end + pd.Timedelta(minutes=13), end + pd.Timedelta(minutes=14)))
        # a slot that is later than anything the emission may read
        late = max(ends) + HALF
        return [*out, SatellitePair(late, self.extra, self.extra, late, late, late)]

    def features(self, station, current, minus30, minus60):
        return {name: float(current.clm) for name in features.SATELLITE_COLUMNS} | {"sat_missing": 0.0}


class Sources:
    def __init__(self, clock, extra=(), satellite=None, daily=None, taf=None):
        self.clock, self.extra, self._satellite, self._daily, self._taf = clock, extra, satellite, daily, taf

    def metar(self):
        now = self.clock()
        return json.dumps(metar_rows(now, self.extra)).encode(), now

    def taf(self):
        return None if self._taf is None else (self._taf(self.clock()), self.clock())

    def satellite(self):
        return self._satellite

    def daily(self, risk, cutoff):
        return None if self._daily is None else self._daily(risk, cutoff)


class Artifact:
    """Fake: each probability is a hash of everything the batch gives for its airport, so one bit changes it."""

    sha256 = "a" * 64

    def __init__(self):
        self.batches = []

    def predict(self, batch):
        self.batches.append(batch)
        rows = []
        for icao in batch.features.index:
            seen = batch.features.loc[icao].to_numpy(float).tobytes()
            seen += "".join(r.raw for r in batch.metar[icao]).encode()
            daily = batch.daily[batch.daily["icao"] == icao]
            seen += daily["logit"].to_numpy(float).tobytes()
            if batch.history is not None:
                seen += batch.history.loc[batch.history["icao"] == icao,
                                          list(live.HISTORY_COLUMNS)].to_numpy(float).tobytes()
            for risk, event in (("wind", "wind"), ("fog", "v800"), ("fog", "v1500")):
                for lead in range(1, 7):
                    for series in ("N", "N_noL2", "C", "P", "D_B", "D_A0"):
                        digest = hashlib.sha256(seen + f"{event}{lead}{series}".encode()).digest()
                        p = int.from_bytes(digest[:6], "big") / 2**48
                        if series in ("D_B", "D_A0"):
                            used = daily[(daily["risk"] == risk) & (daily["lead"] == lead)
                                         & (daily["series"] == series[2:])]
                            backed = event in ("wind", "v800")
                            p = p if backed and np.isfinite(used["logit"].to_numpy(float)).all() else np.nan
                        rows.append((icao, lead, risk, event, series, p))
        return pd.DataFrame(rows, columns=["icao", "lead", "risk", "event", "series", "p"])


class Clock:
    def __init__(self, now):
        self.now = utc(now)

    def __call__(self):
        return self.now


def emitter(tmp_path, clock=None, *, sources=None, artifact=None, ram=8.0, disk=50.0, live_root=None):
    clock = clock or Clock(at(T0))
    sources = sources or Sources(clock, satellite=Satellite())
    artifact = artifact or Artifact()
    return live.Emitter(
        paths=live.Paths(live_root or tmp_path / "live", tmp_path / "repo"),
        reader=AsofReader(live=True, slot_calendar=CALENDAR, **LAT),
        artifact=lambda: artifact, sources=lambda: sources,
        elevations=lambda: dict.fromkeys(PHASE7_AIRPORTS, 10.0),
        now=clock, resources=lambda path: (ram, disk),
    ), clock


def read(path):
    return json.loads(Path(path).read_bytes())


def manifest(tmp_path, t0):
    return read(tmp_path / "repo" / f"manifest/{t0:%Y%m%d}/{t0:%H%M}.json")


def missed_log(tmp_path):
    path = tmp_path / "live/missed.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def records(tmp_path):
    return sorted(p.relative_to(tmp_path / "repo").as_posix()
                  for kind in ("manifest", "missed") for p in (tmp_path / "repo").glob(f"{kind}/*/*.json"))


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


# --------------------------------------------------------------------------- slot keys
@pytest.mark.parametrize(("now", "key"), [
    ("2027-01-12 09:12:00", "20270112T0920"), ("2027-01-12 09:11:59", "20270112T0850"),
    ("2027-01-12 09:41:59", "20270112T0920"), ("2027-01-12 09:42:00", "20270112T0950"),
    ("2027-01-01 00:00:00", "20261231T2350"), ("2027-01-12 10:12:00+01:00", "20270112T0920"),
])
def test_the_current_slot_is_the_last_one_whose_cut_has_passed_in_utc(now, key):
    assert live.slot_key(live.current_slot(utc(now))) == key


# --------------------------------------------------------------------------- a synthetic day
def test_a_synthetic_day_emits_48_chained_manifests_with_the_candidate_keys(tmp_path):
    start = utc("2027-01-12 00:20")
    emit, clock = emitter(tmp_path, Clock(at(start)))
    for i in range(48):
        clock.now = at(start + i * HALF)
        result = live.run_once(emit)
        assert (result.status, result.slot) == ("emitted", live.slot_key(start + i * HALF))

    chain = live.walk_chain(tmp_path / "repo")
    assert [r["slot"] for r in chain] == [live.slot_key(start + i * HALF) for i in range(48)]
    assert missed_log(tmp_path) == [] and chain[0]["previous"] is None

    doc = manifest(tmp_path, T0)
    assert doc["t_cut"] == "2027-01-12T09:12:00Z" and doc["t0"] == "2027-01-12T09:20:00Z"
    assert doc["generated_at"] < doc["t0"]
    assert {k[0] for k in doc["keys"]["fog"]} == set(SITES)
    assert [k[1] for k in doc["keys"]["fog"] if k[0] == "LEBL"] == [1, 2, 3, 4, 5, 6]
    for icao, cert in doc["certificate"].items():
        assert cert["avail_assumed"] <= doc["t_cut"], icao
    inputs = (tmp_path / "repo/inputs/20270112/0920.json").read_bytes()
    assert doc["hashes"]["inputs"] == hashlib.sha256(inputs).hexdigest()
    assert doc["hashes"]["artefact"] == "a" * 64 and len(doc["hashes"]["code"]) == 64
    assert doc["sat_missing"] == []
    row = next(r for r in doc["predictions"] if (r["icao"], r["lead"], r["event"]) == ("LEMD", 1, "v800"))
    assert set(row["p"]) == {"N", "N_noL2", "C", "P", "D_B", "D_A0", "TAF"} and row["p"]["D_B"] is None
    state = read(tmp_path / "live/state.json")
    assert state["last_closed"] == "20270112T2350"


def test_lebl_wind_keys_only_for_valid_times_in_the_local_window(tmp_path):
    t0 = utc("2027-01-12 19:20")  # local 20:20 in winter: t_k 21:20, 22:20 inside, from 23:20 outside
    emit, _ = emitter(tmp_path, Clock(at(t0)))
    live.run_once(emit)
    doc = manifest(tmp_path, t0)
    assert [k[1] for k in doc["keys"]["wind"] if k[0] == "LEBL"] == [1, 2]
    assert len([k for k in doc["keys"]["wind"] if k[0] == "LEZL"]) == 6
    assert len([k for k in doc["keys"]["fog"] if k[0] == "LEBL"]) == 6
    assert {(r["icao"], r["lead"]) for r in doc["predictions"] if r["risk"] == "wind"} == {
        tuple(k) for k in doc["keys"]["wind"]}


def test_candidate_keys_are_per_hazard_the_one_whose_magnitude_was_reported(tmp_path):
    seen = utc("2027-01-12 09:00")
    extra = [{"icaoId": site, "obsTime": int(seen.timestamp()), "receiptTime": (seen + pd.Timedelta(minutes=4)).isoformat(),
              "rawOb": f"METAR {site} 120900Z {body} FEW012 15/07 Q1015"}
             for site, body in (("LEVC", "/////KT 9999"), ("LEAL", "27003KT ////"))]
    clock = Clock(at(T0))
    emit, _ = emitter(tmp_path, clock, sources=Sources(clock, extra=extra, satellite=Satellite()))
    assert live.run_once(emit).status == "emitted"
    doc = manifest(tmp_path, T0)
    assert {k[0] for k in doc["keys"]["wind"]} == {*SITES, "LEAL"}
    assert {k[0] for k in doc["keys"]["fog"]} == {*SITES, "LEVC"}
    for risk, absent in (("wind", "LEVC"), ("fog", "LEAL")):
        assert absent not in {r["icao"] for r in doc["predictions"] if r["risk"] == risk}


def test_the_batch_of_the_audit_is_rebuilt_from_the_inputs_alone(tmp_path):
    artifact = Artifact()
    emit, _ = emitter(tmp_path, artifact=artifact)
    live.run_once(emit)
    again = Artifact().predict(live.load_batch(read(tmp_path / "repo/inputs/20270112/0920.json")))
    pd.testing.assert_frame_equal(again, artifact.predict(artifact.batches[0]))


# --------------------------------------------------------------------------- idempotence and lost slots
def test_a_second_run_of_the_same_slot_changes_nothing(tmp_path):
    emit, clock = emitter(tmp_path)
    live.run_once(emit)
    before = snapshot(tmp_path)
    clock.now = at(T0, -5)
    assert live.run_once(emit).status == "already_closed"
    clock.now = at(T0, 15)  # after t0, still the same current slot
    assert live.run_once(emit).status == "already_closed"
    assert snapshot(tmp_path) == before


def test_a_slot_whose_t0_has_passed_is_lost_and_never_redone(tmp_path):
    emit, clock = emitter(tmp_path, Clock(T0))  # exactly t0: too late
    result = live.run_once(emit)
    assert result.status == "missed" and not (tmp_path / "repo/manifest").exists()
    assert [(m["slot"], m["cause"]) for m in missed_log(tmp_path)] == [("20270112T0920", "no_run")]
    assert read(tmp_path / "repo/missed/20270112/0920.json") == missed_log(tmp_path)[0]
    clock.now = at(T0)  # the clock goes back: the slot stays lost
    assert live.run_once(emit).status == "already_closed"
    assert not (tmp_path / "repo/manifest").exists()


def test_sleep_and_restart_record_every_skipped_slot_in_the_chain(tmp_path):
    emit, clock = emitter(tmp_path)
    live.run_once(emit)
    # restart: a new process, nothing in memory; the machine slept three hours and wakes at 12:30 (RunAtLoad)
    emit, clock = emitter(tmp_path, Clock("2027-01-12 12:30"))
    assert live.run_once(emit).status == "missed"
    lost = [live.slot_key(T0 + i * HALF) for i in range(1, 7)]  # 09:50 ... 12:20
    assert [m["slot"] for m in missed_log(tmp_path)] == lost
    clock.now = utc("2027-01-12 12:42")
    assert live.run_once(emit).status == "emitted"
    chain = live.walk_chain(tmp_path / "repo")
    assert [(r["kind"], r["slot"]) for r in chain] == [
        ("manifest", "20270112T0920"), *(("missed", key) for key in lost), ("manifest", "20270112T1250")]
    last = tmp_path / "repo/missed/20270112/1220.json"
    assert chain[-1]["previous"] == {"path": "missed/20270112/1220.json",
                                     "sha256": hashlib.sha256(last.read_bytes()).hexdigest()}


@pytest.mark.parametrize(("first", "last"), [("2027-03-28", "2027-03-28"), ("2027-10-31", "2027-10-31")])
def test_clock_change_launchd_in_local_time_keys_in_utc(tmp_path, first, last):
    """launchd fires at local :12 and :42; a wall time that does not exist, or the repeated hour, fires once or
    never.  Every UTC half hour still gets exactly one record."""
    zone = ZoneInfo("Europe/Madrid")
    fires = []
    wall = datetime.fromisoformat(f"{first} 00:12")
    while wall <= datetime.fromisoformat(f"{last} 05:12"):
        moment = wall.replace(tzinfo=zone).astimezone(ZoneInfo("UTC"))
        if moment.astimezone(zone).replace(tzinfo=None) == wall:
            fires.append(pd.Timestamp(moment))
        wall += timedelta(minutes=30)
    emit, clock = emitter(tmp_path, Clock(fires[0]))
    for moment in fires:
        clock.now = moment
        assert live.run_once(emit).status == "emitted"
    keys = [r["slot"] for r in live.walk_chain(tmp_path / "repo")]
    expected = pd.date_range(live.current_slot(fires[0]), live.current_slot(fires[-1]), freq="30min")
    assert keys == [live.slot_key(t) for t in expected]
    assert len(keys) == len(set(keys))
    if first == "2027-10-31":  # the second 02:xx local is two UTC slots nobody ran
        assert [m["slot"] for m in missed_log(tmp_path)] == ["20271031T0120", "20271031T0150"]


# --------------------------------------------------------------------------- concurrency, atomicity, recovery
def test_two_runs_at_once_the_second_one_does_nothing(tmp_path):
    inside, release, results = threading.Event(), threading.Event(), []
    clock = Clock(at(T0))

    class Slow(Sources):
        def metar(self):
            inside.set()
            assert release.wait(30)
            return super().metar()

    emit, _ = emitter(tmp_path, clock, sources=Slow(clock))
    thread = threading.Thread(target=lambda: results.append(live.run_once(emit)))
    thread.start()
    try:
        assert inside.wait(30)
        other, _ = emitter(tmp_path, clock)
        assert live.run_once(other).status == "locked"
        elsewhere, _ = emitter(tmp_path, clock, live_root=tmp_path / "live2")  # same repository, other state
        assert live.run_once(elsewhere).status == "locked"
        assert not (tmp_path / "repo/manifest").exists()
    finally:
        release.set()
        thread.join(30)
    assert results[0].status == "emitted" and len(live.walk_chain(tmp_path / "repo")) == 1


def test_a_half_written_manifest_is_never_visible(tmp_path, monkeypatch):
    import os

    target = tmp_path / "repo/manifest/20270112/0920.json"
    link = os.link

    def crash(source, destination):
        if Path(destination) == target:
            assert not target.exists()  # until the last instruction only the temporary file exists
            assert json.loads(Path(source).read_bytes())["slot"] == "20270112T0920"  # and it is already whole
            raise KeyboardInterrupt  # the process dies here
        return link(source, destination)

    monkeypatch.setattr(os, "link", crash)
    emit, _ = emitter(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        live.run_once(emit)
    assert records(tmp_path) == [] and not list((tmp_path / "repo").glob("inputs/*/*"))
    assert not list((tmp_path / "repo").rglob("*.tmp"))
    monkeypatch.setattr(os, "link", link)
    assert live.run_once(emit).status == "emitted"  # still before t0
    doc = manifest(tmp_path, T0)
    inputs = (tmp_path / "repo/inputs/20270112/0920.json").read_bytes()
    assert doc["hashes"]["inputs"] == hashlib.sha256(inputs).hexdigest()


def test_a_crash_after_the_manifest_and_a_lost_state_do_not_break_the_chain(tmp_path):
    emit, clock = emitter(tmp_path)
    live.run_once(emit)
    state = (tmp_path / "live/state.json").read_bytes()
    clock.now = at(T0 + HALF)
    live.run_once(emit)
    (tmp_path / "live/state.json").write_bytes(state)  # as if it died before writing the state
    clock.now = at(T0 + 2 * HALF)
    assert live.run_once(emit).status == "emitted"
    (tmp_path / "live/state.json").unlink()
    clock.now = at(T0 + 3 * HALF)
    assert live.run_once(emit).status == "emitted"
    assert [r["kind"] for r in live.walk_chain(tmp_path / "repo")] == ["manifest"] * 4
    assert missed_log(tmp_path) == []


@pytest.mark.parametrize("with_state", [True, False])
@pytest.mark.parametrize(("damage", "which"), [("altered", 0), ("altered", 1), ("deleted", 1), ("altered", 2),
                                              ("deleted", 2)])
def test_a_damaged_record_stops_the_run_before_anything_is_appended(tmp_path, with_state, damage, which):
    emit, clock = emitter(tmp_path)
    for i in range(3):
        clock.now = at(T0 + i * HALF)
        live.run_once(emit)
    path = tmp_path / "repo" / records(tmp_path)[which]
    if damage == "altered":
        path.write_bytes(path.read_bytes() + b" ")
    else:
        path.unlink()
    if not with_state:
        (tmp_path / "live/state.json").unlink()
        if which == 2:
            return  # without any state, nothing witnesses the last record
    before = records(tmp_path)
    clock.now = at(T0 + 4 * HALF)  # one lost slot to reconcile, then one to emit
    with pytest.raises(live.LiveError):
        live.run_once(emit)
    assert records(tmp_path) == before


def test_a_crash_between_the_manifest_and_its_inputs_is_finished_by_the_next_run(tmp_path, monkeypatch):
    import os

    target = tmp_path / "repo/inputs/20270112/0920.json"
    link = os.link

    def crash(source, destination):
        if Path(destination) == target:
            raise KeyboardInterrupt
        return link(source, destination)

    monkeypatch.setattr(os, "link", crash)
    emit, clock = emitter(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        live.run_once(emit)
    assert records(tmp_path) == ["manifest/20270112/0920.json"] and not target.exists()
    published = (tmp_path / "repo/manifest/20270112/0920.json").read_bytes()
    monkeypatch.setattr(os, "link", link)
    clock.now = at(T0, -4)
    assert live.run_once(emit).status == "already_closed"
    assert (tmp_path / "repo/manifest/20270112/0920.json").read_bytes() == published
    assert hashlib.sha256(target.read_bytes()).hexdigest() == manifest(tmp_path, T0)["hashes"]["inputs"]
    assert not list((tmp_path / "repo/.pending").iterdir())


def die_before_inputs(tmp_path, monkeypatch):
    """An emission killed right after its manifest was published; returns the emitter and its clock."""
    import os

    target = tmp_path / "repo/inputs/20270112/0920.json"
    link = os.link

    def crash(source, destination):
        if Path(destination) == target:
            raise KeyboardInterrupt
        return link(source, destination)

    monkeypatch.setattr(os, "link", crash)
    emit, clock = emitter(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        live.run_once(emit)
    monkeypatch.setattr(os, "link", link)
    return emit, clock


@pytest.mark.parametrize("damage", ["pending altered", "pending deleted", "final altered"])
def test_inputs_that_do_not_match_their_manifest_stop_the_run_and_are_kept(tmp_path, monkeypatch, damage):
    emit, clock = die_before_inputs(tmp_path, monkeypatch)
    pending = tmp_path / "repo/.pending/20270112T0920.json"
    if damage == "pending altered":
        pending.write_bytes(pending.read_bytes() + b" ")
    elif damage == "pending deleted":
        pending.unlink()
    else:
        target = tmp_path / "repo/inputs/20270112/0920.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"other bytes")
    before = snapshot(tmp_path / "repo")
    clock.now = at(T0 + 2 * HALF)  # a lost slot and a new one would follow
    for _ in range(2):
        with pytest.raises(live.LiveError, match="inputs"):
            live.run_once(emit)
        assert snapshot(tmp_path / "repo") == before


def test_a_stray_pending_file_is_dropped_when_the_published_inputs_match(tmp_path):
    emit, clock = emitter(tmp_path)
    live.run_once(emit)
    stray = tmp_path / "repo/.pending/20270112T0920.json"
    stray.write_bytes(b"left over")
    clock.now = at(T0 + HALF)
    assert live.run_once(emit).status == "emitted" and not stray.exists()


def test_a_manifest_closed_by_a_dead_run_is_handed_to_the_hook(tmp_path, monkeypatch):
    emit, clock = die_before_inputs(tmp_path, monkeypatch)
    path = tmp_path / "repo/manifest/20270112/0920.json"
    published = path.read_bytes()
    clock.now = at(T0, -4)
    result = live.run_once(emit)
    assert (result.status, result.records, result.handoff) == ("already_closed", (), (path,))
    assert result.handoff[0].read_bytes() == published
    assert (tmp_path / "repo/inputs/20270112/0920.json").is_file()
    # not acknowledged (the hook failed): offered again; acknowledged: never again
    assert live.run_once(emit).handoff == (path,)
    live.acknowledge(emit.paths.repo, result.handoff)
    assert live.run_once(emit).handoff == ()
    clock.now = at(T0 + 2 * HALF)
    later = live.run_once(emit)
    assert later.handoff == later.records and len(later.handoff) == 2  # one lost slot, one manifest


@pytest.mark.parametrize("damage", [None, "deleted", "altered"])
def test_migrating_a_state_without_chain_keeps_its_anchor(tmp_path, damage):
    emit, clock = emitter(tmp_path)
    for i in range(2):
        clock.now = at(T0 + i * HALF)
        live.run_once(emit)
    path = tmp_path / "repo" / records(tmp_path)[-1]
    old = {"schema": live.STATE_SCHEMA, "last_closed": "20270112T0950", "pending": None,
           "head": {"path": records(tmp_path)[-1], "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}}
    (tmp_path / "live/state.json").write_text(json.dumps(old))  # as 835f5c3 wrote it
    if damage == "deleted":
        path.unlink()
    elif damage == "altered":
        path.write_bytes(path.read_bytes() + b" ")
    clock.now = at(T0 + 2 * HALF)
    if damage is None:
        assert live.run_once(emit).status == "emitted"
        assert len(read(tmp_path / "live/state.json")["chain"]) == 3
        return
    before = records(tmp_path)
    for _ in range(2):
        with pytest.raises(live.LiveError):
            live.run_once(emit)
    assert records(tmp_path) == before and read(tmp_path / "live/state.json") == old


def test_another_live_root_never_replaces_published_inputs(tmp_path):
    emit, clock = emitter(tmp_path)
    live.run_once(emit)
    before = snapshot(tmp_path / "repo")
    clock.now = at(T0, -3)
    other, _ = emitter(tmp_path, clock, live_root=tmp_path / "live2", sources=Sources(clock))
    assert live.run_once(other).status == "already_closed"
    assert snapshot(tmp_path / "repo") == before


def test_the_first_slot_attempted_is_never_forgotten(tmp_path):
    clock = Clock(at(T0))

    class Dies(Sources):
        def metar(self):
            raise KeyboardInterrupt  # killed: no handler of the emission sees it

    emit, _ = emitter(tmp_path, clock, sources=Dies(clock))
    with pytest.raises(KeyboardInterrupt):
        live.run_once(emit)
    emit, _ = emitter(tmp_path, Clock(at(T0 + HALF)))
    assert live.run_once(emit).status == "emitted"
    (lost,) = missed_log(tmp_path)
    assert lost["slot"] == "20270112T0920" and lost["cause"].startswith("interrupted")
    assert [r["kind"] for r in live.walk_chain(tmp_path / "repo")] == ["missed", "manifest"]


# --------------------------------------------------------------------------- the t0 deadline
@pytest.mark.parametrize("stage", ["inference", "preparation"])
@pytest.mark.parametrize("minutes_after_t0", [0, 3])
def test_a_run_that_reaches_t0_publishes_nothing_and_loses_the_slot(tmp_path, monkeypatch, stage, minutes_after_t0):
    clock = Clock(at(T0))

    def cross():
        clock.now = at(T0, minutes_after_t0)

    class Slow(Artifact):
        def predict(self, batch):
            if stage == "inference":
                cross()
            return super().predict(batch)

    code = live.code_sha256

    def slow_code():  # while the manifest is being put together
        if stage == "preparation":
            cross()
        return code()

    monkeypatch.setattr(live, "code_sha256", slow_code)
    emit, _ = emitter(tmp_path, clock, artifact=Slow())
    result = live.run_once(emit)
    assert result.status == "missed" and result.cause.startswith("deadline")
    assert records(tmp_path) == ["missed/20270112/0920.json"]
    assert not list((tmp_path / "repo").glob("inputs/*/*")) and not list((tmp_path / "repo/.pending").iterdir())
    assert missed_log(tmp_path)[0]["recorded_at"] == clock.now.isoformat().replace("+00:00", "Z")
    clock.now = at(T0)
    assert live.run_once(emit).status == "already_closed"


# --------------------------------------------------------------------------- inputs frozen at t_cut
def test_inputs_after_the_cut_never_change_a_prediction(tmp_path):
    cutoff = at(T0)
    run_time = at(T0, -2)

    def daily_runs(root, p):
        for risk, event in (("wind", "main"), ("fog", "V800")):
            for run, value in ((utc("2027-01-12"), 0.2), (utc("2027-01-13"), p)):
                hours = [run + pd.Timedelta(hours=h) for h in WIND_LEADS] if risk == "wind" else [
                    run + pd.Timedelta(days=1)]
                cases = [{"site": "LEBL", "event": event, "valid_time": v.isoformat(), "p": {"A0": value, "B": value}}
                         for v in hours]
                path = root / f"manifest/{risk}/{run:%Y%m%d}.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({"risk": risk, "init_time": run.isoformat(), "cases": cases,
                                            "coverage": {"arm_hashes_by_group": {"new_airports": CANDIDATE[risk]}}}))
        return lambda risk, cut: current_run(risk, cut, root, lambda *_: utc("2027-01-12 07:00"))

    def emit(name, extra=(), shift=0.0, later_run=0.2):
        clock = Clock(run_time)
        sources = Sources(clock, extra, Satellite(shift, after=cutoff - LAT["lat_sat"]),
                          daily_runs(tmp_path / name / "phase7_like", later_run))
        built, _ = emitter(tmp_path / name, clock, sources=sources)
        assert live.run_once(built).status == "emitted"
        return manifest(tmp_path / name, T0), read(tmp_path / name / "repo/inputs/20270112/0920.json")

    base, base_inputs = emit("a")
    assert any(row[4] is not None for row in base_inputs["daily"])  # the daily input is really there
    late = [
        # observed after the cut
        {"icaoId": "LEBL", "obsTime": int((cutoff + pd.Timedelta("1min")).timestamp()),
         "rawOb": "SPECI LEBL 120913Z 34040G55KT 0050 FG VV001 12/12 Q0990",
         "receiptTime": (cutoff + pd.Timedelta("2min")).isoformat()},
        # observed in time but received after the cut
        {"icaoId": "LEBL", "obsTime": int((cutoff - pd.Timedelta("11min")).timestamp()),
         "rawOb": "SPECI LEBL 120901Z 34040G55KT 0050 FG VV001 12/12 Q0990",
         "receiptTime": (cutoff + pd.Timedelta("1min")).isoformat()},
    ]
    changed, changed_inputs = emit("b", extra=late, shift=100.0, later_run=0.9)
    assert changed_inputs["metar"]["sha256"] != base_inputs["metar"]["sha256"]  # the raw copy does keep them
    for key in ("keys", "predictions", "certificate", "sat_missing"):
        assert changed[key] == base[key], key
    assert changed_inputs["airports"] == base_inputs["airports"] and changed_inputs["daily"] == base_inputs["daily"]


def test_the_taf_used_is_the_previous_capture_and_only_within_35_minutes(tmp_path):
    artifact = Artifact()
    clock = Clock(at(T0))
    sources = Sources(clock, taf=lambda now: f"TAF at {now:%H%M}".encode())
    emit, _ = emitter(tmp_path, clock, sources=sources, artifact=artifact)
    live.run_once(emit)
    assert manifest(tmp_path, T0)["hashes"]["taf"] is None and artifact.batches[-1].taf is None
    clock.now = at(T0 + HALF)
    live.run_once(emit)
    assert artifact.batches[-1].taf == "TAF at 0912"
    doc = manifest(tmp_path, T0 + HALF)
    assert doc["taf_used"] == {"slot": "20270112T0920", "retrieved_at": "2027-01-12T09:12:00Z",
                               "sha256": hashlib.sha256(b"TAF at 0912").hexdigest()}
    assert doc["hashes"]["taf"] == doc["taf_used"]["sha256"]
    clock.now = at(T0 + 3 * HALF)  # one slot lost: the 09:42 capture is 60 min old
    live.run_once(emit)
    assert artifact.batches[-1].taf is None


def test_the_emission_refuses_an_archive_reader(tmp_path):
    with pytest.raises(ValueError, match="live reader"):
        live.Emitter(live.Paths(tmp_path / "live", tmp_path / "repo"), AsofReader(live=False, **LAT), Artifact, Sources)


# --------------------------------------------------------------------------- failures
def test_little_free_ram_does_not_cost_the_slot(tmp_path):  # amendment A4.1
    emit, _ = emitter(tmp_path, ram=0.1)
    assert live.run_once(emit).status == "emitted"


@pytest.mark.parametrize(("limits", "cause"), [({"disk": 1.9}, "low_disk")])
def test_the_guards_hold_the_slot_and_the_next_run_records_the_cause(tmp_path, limits, cause):
    emit, clock = emitter(tmp_path, **limits)
    result = live.run_once(emit)
    assert result.status == "failed" and result.cause.startswith(cause)
    assert records(tmp_path) == []
    emit, _ = emitter(tmp_path, Clock(at(T0 + HALF)))
    assert live.run_once(emit).status == "emitted"
    (lost,) = missed_log(tmp_path)
    assert lost["slot"] == "20270112T0920" and lost["cause"].startswith(cause)


def test_a_failed_capture_can_be_retried_before_t0(tmp_path):
    clock = Clock(at(T0))

    class Down(Sources):
        def metar(self):
            raise ConnectionError("AWC down")

    emit, _ = emitter(tmp_path, clock, sources=Down(clock))
    result = live.run_once(emit)
    assert result.status == "failed" and "AWC down" in result.cause
    emit, _ = emitter(tmp_path, Clock(at(T0, -3)))
    assert live.run_once(emit).status == "emitted" and missed_log(tmp_path) == []


def test_an_artefact_without_a_required_probability_emits_nothing(tmp_path):
    class Holes(Artifact):
        def predict(self, batch):
            out = super().predict(batch)
            return out[~((out["series"] == "P") & (out["lead"] == 3))]

    emit, _ = emitter(tmp_path, artifact=Holes())
    result = live.run_once(emit)
    assert result.status == "failed" and "P" in result.cause
    assert not (tmp_path / "repo/manifest").exists()


def wind_passes(root, leads=WIND_LEADS, sealed="2027-01-12 07:00"):
    run = utc("2027-01-12")
    cases = [{"site": "LEBL", "event": "main", "valid_time": (run + pd.Timedelta(hours=h)).isoformat(),
              "p": {"A0": 0.2, "B": 0.3}} for h in leads]
    path = root / "manifest/wind/20270112.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"risk": "wind", "init_time": run.isoformat(), "cases": cases,
                                "coverage": {"arm_hashes_by_group": {"new_airports": CANDIDATE["wind"]}}}))
    return lambda risk, cut: current_run(risk, cut, root, lambda *_: utc(sealed))


class Always(Artifact):
    """Gives D_B and D_A0 whatever the daily input says."""

    def __init__(self, series):
        super().__init__()
        self.series = series

    def predict(self, batch):
        out = super().predict(batch)
        out.loc[out["series"] == self.series, "p"] = 0.5
        return out


@pytest.mark.parametrize("series", ["D_B", "D_A0"])
@pytest.mark.parametrize("passes", [{"sealed": "2027-01-12 09:13"}, {"leads": (9, 15, 18)}, None])
def test_a_daily_rival_without_its_input_is_an_error(tmp_path, series, passes):
    clock = Clock(at(T0))
    daily = None if passes is None else wind_passes(tmp_path / "daily", **passes)
    emit, _ = emitter(tmp_path, clock, sources=Sources(clock, daily=daily), artifact=Always(series))
    result = live.run_once(emit)
    assert result.status == "failed" and f"{series} without its daily input" in result.cause
    assert records(tmp_path) == []


def fog_passes(root):
    run = utc("2027-01-12")
    cases = [{"site": "LEBL", "event": "V800", "valid_time": (run + pd.Timedelta(days=1)).isoformat(),
              "p": {"A0": 0.2, "B": 0.3}}]
    path = root / "manifest/fog/20270112.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"risk": "fog", "init_time": run.isoformat(), "cases": cases,
                                "coverage": {"arm_hashes_by_group": {"new_airports": CANDIDATE["fog"]}}}))
    return lambda risk, cut: current_run(risk, cut, root, lambda *_: utc("2027-01-12 07:00"))


class Extra(Artifact):
    """Sets one rival of LEBL at +1 h for one event."""

    def __init__(self, event, series):
        super().__init__()
        self.where = event, series

    def predict(self, batch):
        out = super().predict(batch)
        event, series = self.where
        out.loc[(out["icao"] == "LEBL") & (out["lead"] == 1) & (out["event"] == event)
                & (out["series"] == series), "p"] = 0.5
        return out


@pytest.mark.parametrize("series", ["D_B", "D_A0"])
@pytest.mark.parametrize(("event", "status"), [("v800", "emitted"), ("v1500", "failed")])
def test_a_daily_rival_belongs_only_to_the_event_of_its_input(tmp_path, series, event, status):
    t0 = utc("2027-01-13 04:20")  # +1 h falls in the night the pass of the 12th covers
    clock = Clock(at(t0))
    sources = Sources(clock, daily=fog_passes(tmp_path / "daily"))
    emit, _ = emitter(tmp_path, clock, sources=sources, artifact=Extra(event, series))
    result = live.run_once(emit)
    assert result.status == status, result.cause
    if status == "failed":
        assert f"{series} without its daily input" in result.cause
    else:
        row = next(r for r in manifest(tmp_path, t0)["predictions"]
                   if (r["icao"], r["lead"], r["event"]) == ("LEBL", 1, "v800"))
        assert row["p"][series] == 0.5


def test_daily_rivals_are_sealed_exactly_where_the_input_is_frozen(tmp_path):
    clock = Clock(at(T0))
    emit, _ = emitter(tmp_path, clock, sources=Sources(clock, daily=wind_passes(tmp_path / "daily", (9, 12, 15))))
    assert live.run_once(emit).status == "emitted"
    doc = manifest(tmp_path, T0)
    given = {(r["icao"], r["risk"], r["lead"]) for r in doc["predictions"] if r["p"]["D_B"] is not None}
    # 12 and 15 UTC bracket t_k only up to +5 h (14:20)
    assert given == {("LEBL", "wind", lead) for lead in range(1, 6)}


def test_nothing_is_ever_written_under_phase7(tmp_path):
    with pytest.raises(ValueError, match="phase7"):
        live.Paths(tmp_path / "live", tmp_path / "phase7/prospective/receipts_repo")
    with pytest.raises(ValueError, match="phase7"):
        live.Paths(tmp_path / "phase7/live", tmp_path / "repo")
    default = live.Paths.default(tmp_path)
    assert (default.live, default.repo) == (tmp_path / "phase8/live", tmp_path / "phase8/receipts_repo")


# --------------------------------------------------------------------------- script
def test_the_script_loads_the_factories_and_runs_the_hook(tmp_path, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("phase8_emit", Path(__file__).parents[1] / "scripts/phase8_emit.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    done = []
    monkeypatch.setattr(script, "load", {"art:f": Artifact, "src:f": lambda: Sources(Clock(utc("2027-01-12 09:12"))),
                                         "hook:f": done.append}.__getitem__)
    monkeypatch.setattr(live, "free_resources", lambda path: (8.0, 50.0))
    monkeypatch.setattr(features, "airport_elevations", lambda: dict.fromkeys(PHASE7_AIRPORTS, 10.0))
    argv = ["--live-root", str(tmp_path / "live"), "--repo-root", str(tmp_path / "repo"), "--artifact", "art:f",
            "--sources", "src:f", "--after", "hook:f", "--lat-metar-min", "10", "--lat-sat-min", "20"]
    assert script.main(argv, now=Clock(at(T0))) == 0
    assert done[0].status == "emitted" and done[0].records == (tmp_path / "repo/manifest/20270112/0920.json",)
    assert json.loads(capsys.readouterr().out)["slot"] == "20270112T0920"
    assert script.main(argv, now=Clock(at(T0, -4))) == 0 and done[-1].handoff == ()


def test_the_script_does_not_acknowledge_a_hook_that_failed(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("phase8_emit", Path(__file__).parents[1] / "scripts/phase8_emit.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    seen = []

    def hook(result):
        seen.append(result.handoff)
        if len(seen) == 1:
            raise ConnectionError("TSA down")

    monkeypatch.setattr(script, "load", {"art:f": Artifact, "src:f": lambda: Sources(Clock(utc("2027-01-12 09:12"))),
                                         "hook:f": hook}.__getitem__)
    monkeypatch.setattr(live, "free_resources", lambda path: (8.0, 50.0))
    monkeypatch.setattr(features, "airport_elevations", lambda: dict.fromkeys(PHASE7_AIRPORTS, 10.0))
    argv = ["--live-root", str(tmp_path / "live"), "--repo-root", str(tmp_path / "repo"), "--artifact", "art:f",
            "--sources", "src:f", "--after", "hook:f", "--lat-metar-min", "10", "--lat-sat-min", "20"]
    with pytest.raises(ConnectionError):
        script.main(argv, now=Clock(at(T0)))
    assert script.main(argv, now=Clock(at(T0, -4))) == 0
    assert seen[1] == seen[0] != ()


def working_copy(repo, branch):
    repo.mkdir(exist_ok=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "symbolic-ref", "HEAD", f"refs/heads/{branch}"], check=True)


def child(code):
    """``images_command`` that runs ``code`` in a child instead of ``sat_image``: no test reaches the network.  ``code``
    finds the live root in ``live``."""
    def command(repo, root, now):
        return [sys.executable, "-c", f"import pathlib, sys, time; live = pathlib.Path(sys.argv[1]); {code}",
                str(root.parent / "live")]

    return command


ANSWER = """print('{"status": "published", "error": null}')"""


def emission_script(tmp_path, monkeypatch, hook, branch="main"):
    spec = importlib.util.spec_from_file_location("phase8_emit", Path(__file__).parents[1] / "scripts/phase8_emit.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setattr(script, "load", {"art:f": Artifact, "src:f": lambda: Sources(Clock(utc("2027-01-12 09:12"))),
                                         "hook:f": hook}.__getitem__)
    monkeypatch.setattr(live, "free_resources", lambda path: (8.0, 50.0))
    monkeypatch.setattr(features, "airport_elevations", lambda: dict.fromkeys(PHASE7_AIRPORTS, 10.0))
    monkeypatch.setattr(panel_data, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(script, "images_command", child(ANSWER))  # a test of the images gives its own
    if branch:
        working_copy(tmp_path / "repo", branch)
    argv = ["--live-root", str(tmp_path / "live"), "--repo-root", str(tmp_path / "repo"), "--artifact", "art:f",
            "--sources", "src:f", "--after", "hook:f", "--lat-metar-min", "10", "--lat-sat-min", "20",
            "--panel-root", str(tmp_path / "panel")]
    return script, argv


def last_run(tmp_path):
    return json.loads((tmp_path / "live/runs.jsonl").read_text().splitlines()[-1])


def last_images(tmp_path):
    return json.loads((tmp_path / "live/images.jsonl").read_text().splitlines()[-1])


def handed(tmp_path):
    return json.loads((tmp_path / "repo/.handoff.json").read_text())["last"]


def test_after_the_hook_the_script_publishes_the_panel(tmp_path, monkeypatch):
    order = []
    script, argv = emission_script(tmp_path, monkeypatch, lambda result: order.append("stamp"))
    real = panel_data.publish_after

    def publish_after(*args, **kwargs):
        order.append("panel")
        assert handed(tmp_path) == "20270112T0920"  # stamped and acknowledged before
        return real(*args, **kwargs)

    monkeypatch.setattr(panel_data, "publish_after", publish_after)
    assert script.main(argv, now=Clock(at(T0))) == 0
    assert order == ["stamp", "panel"] and (tmp_path / "panel/site/data/nowcast/latest.js").is_file()
    assert (last_run(tmp_path)["panel"], last_run(tmp_path)["panel_error"]) == ("published", None)


def test_a_failed_publication_is_recorded_and_costs_no_stamp(tmp_path, monkeypatch):
    stamped = []
    script, argv = emission_script(tmp_path, monkeypatch, lambda result: stamped.append(result.handoff))

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(panel_data, "publish_after", broken)
    assert script.main(argv, now=Clock(at(T0))) == 0
    assert stamped[0] and handed(tmp_path) == "20270112T0920"
    row = last_run(tmp_path)
    assert row["after_ok"] and row["panel"] is None and row["panel_error"] == "OSError: disk full"


def test_a_publication_that_hangs_is_abandoned(tmp_path, monkeypatch):
    script, argv = emission_script(tmp_path, monkeypatch, lambda result: None)
    release = threading.Event()
    monkeypatch.setattr(script, "PANEL_LIMIT_S", 0.2)
    monkeypatch.setattr(panel_data, "publish_after", lambda *a, **k: release.wait(30))
    try:
        started = time.monotonic()
        assert script.main(argv, now=Clock(at(T0))) == 0
        assert time.monotonic() - started < 20
        assert last_run(tmp_path)["panel_error"].startswith("TimeoutError")
        assert handed(tmp_path) == "20270112T0920"
    finally:
        release.set()


def test_the_panel_is_published_even_when_the_stamps_fail(tmp_path, monkeypatch):
    def hook(result):
        raise ConnectionError("TSA down")

    script, argv = emission_script(tmp_path, monkeypatch, hook)
    with pytest.raises(ConnectionError):
        script.main(argv, now=Clock(at(T0)))
    assert (tmp_path / "panel/site/data/nowcast/latest.js").is_file()
    assert not last_run(tmp_path)["after_ok"] and last_run(tmp_path)["panel"] == "published"
    assert not (tmp_path / "repo/.handoff.json").exists()


def test_a_rehearsal_never_writes_in_the_panel(tmp_path, monkeypatch):
    script, argv = emission_script(tmp_path, monkeypatch, lambda result: None, branch="ensayo/x")
    assert script.main(argv, now=Clock(at(T0))) == 0
    assert not (tmp_path / "panel").exists()
    assert (tmp_path / "live/panel_ensayo/site/data/nowcast/latest.js").is_file()


def test_the_images_are_asked_for_once_the_run_is_recorded(tmp_path, monkeypatch):
    script, argv = emission_script(tmp_path, monkeypatch, lambda result: None)
    recorded = "assert (live / 'runs.jsonl').read_text().count(chr(10)) == 1; "
    monkeypatch.setattr(script, "images_command", child(recorded + ANSWER))
    assert script.main(argv, now=Clock(at(T0))) == 0
    assert (last_images(tmp_path)["images"], last_images(tmp_path)["images_error"]) == ("published", None)
    assert last_images(tmp_path)["slot"] == "20270112T0920" and last_run(tmp_path)["panel"] == "published"


def test_the_child_of_the_script_is_the_module_of_the_images(tmp_path):
    spec = importlib.util.spec_from_file_location("phase8_emit", Path(__file__).parents[1] / "scripts/phase8_emit.py")
    real = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(real)
    empty = tmp_path / "empty"  # no manifest: it asks nothing of the network
    done = subprocess.run(real.images_command(empty, tmp_path / "panel", utc("2027-01-12 09:12")), cwd=real.CODE_ROOT,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    assert json.loads(done.stdout) == {"status": "empty", "error": None}


@pytest.mark.parametrize("case", ["no_panel_root", "no_hook", "other_branch", "panel_failed"])
def test_without_a_published_panel_nothing_is_asked_of_the_network(tmp_path, monkeypatch, case):
    script, argv = emission_script(tmp_path, monkeypatch, lambda result: None,
                                   branch="prueba" if case == "other_branch" else "main")
    asked = []
    monkeypatch.setattr(script, "images_command", lambda *args: asked.append(args))
    if case == "no_panel_root":
        argv = argv[:argv.index("--panel-root")]
    if case == "no_hook":
        del argv[argv.index("--after"):argv.index("--after") + 2]
    if case == "panel_failed":
        monkeypatch.setattr(panel_data, "publish_after", lambda *a, **k: 1 / 0)
    assert script.main(argv, now=Clock(at(T0))) == 0
    assert asked == [] and not (tmp_path / "live/images.jsonl").exists()


@pytest.mark.parametrize("case, code, error", [
    ("error", "sys.exit(3)", "ChildError: exit 3"),
    ("killed", "import os, signal; os.kill(os.getpid(), signal.SIGKILL)", "ChildError: exit -9"),
    ("garbage", "print('no')", "JSONDecodeError"),
    ("hang", "time.sleep(60)", "TimeoutError"),
])
@pytest.mark.parametrize("status, code_of_the_run", [("emitted", 0), ("missed", 1)])
def test_whatever_the_images_do_the_exit_code_is_that_of_the_emission(
        tmp_path, monkeypatch, case, code, error, status, code_of_the_run):
    stamped = []
    script, argv = emission_script(tmp_path, monkeypatch, lambda result: stamped.append(result.handoff))
    run_once = live.run_once
    monkeypatch.setattr(live, "run_once", lambda emitter: dataclasses.replace(run_once(emitter), status=status))
    monkeypatch.setattr(script, "images_command", child(code))
    if case == "hang":
        monkeypatch.setattr(script, "IMAGES_LIMIT_S", 0.5)
    started = time.monotonic()
    assert script.main(argv, now=Clock(at(T0))) == code_of_the_run
    assert time.monotonic() - started < 30
    assert stamped[0] and handed(tmp_path) == "20270112T0920"
    assert last_run(tmp_path)["panel"] == "published"
    assert last_images(tmp_path)["images"] is None and last_images(tmp_path)["images_error"].startswith(error)


def test_an_emission_that_ends_just_before_its_watchdog_is_not_killed_by_the_images(tmp_path, monkeypatch):
    script, argv = emission_script(tmp_path, monkeypatch, lambda result: None)
    monkeypatch.setattr(script, "images_command", child("time.sleep(1.6); " + ANSWER))
    log_run = script.log_run

    def last_second(*args):
        log_run(*args)
        signal.alarm(1)  # what is left of the watchdog of the emission

    monkeypatch.setattr(script, "log_run", last_second)
    fired = []
    previous = signal.signal(signal.SIGALRM, lambda *a: fired.append(True))  # the real one kills the process
    try:
        assert script.main(argv, now=Clock(at(T0))) == 0
        assert signal.alarm(0) == 0 and not fired
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    assert last_images(tmp_path)["images"] == "published"


def detach(repo):
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    subprocess.run([*git, "checkout", "-q", "--detach"], check=True)


@pytest.mark.parametrize("case", ["detached", "other_branch", "no_working_copy", "git_error"])
def test_only_a_verified_production_branch_writes_in_the_panel(tmp_path, monkeypatch, case):
    branch = {"other_branch": "prueba", "no_working_copy": None}.get(case, "main")
    script, argv = emission_script(tmp_path, monkeypatch, lambda result: None, branch=branch)
    if case == "detached":
        detach(tmp_path / "repo")
    if case == "git_error":
        (tmp_path / "repo/.git/HEAD").write_text("nonsense")
    assert script.main(argv, now=Clock(at(T0))) == 0
    assert not (tmp_path / "panel").exists() and not (tmp_path / "live/panel_ensayo").exists()
    row = last_run(tmp_path)
    assert row["after_ok"] and row["panel"] is None and row["panel_error"].startswith("ReceiptsError")


def no_space(*args, **kwargs):
    raise OSError(28, "No space left on device")


@pytest.mark.parametrize("hook_fails", [False, True])
def test_telemetry_without_space_hides_neither_the_result_nor_the_error_of_the_stamps(
        tmp_path, monkeypatch, capsys, hook_fails):
    def hook(result):
        if hook_fails:
            raise ConnectionError("TSA down")

    script, argv = emission_script(tmp_path, monkeypatch, hook)
    monkeypatch.setattr(script, "log_run", no_space)
    if hook_fails:
        with pytest.raises(ConnectionError):
            script.main(argv, now=Clock(at(T0)))
    else:
        assert script.main(argv, now=Clock(at(T0))) == 0 and handed(tmp_path) == "20270112T0920"
    assert "No space left" in capsys.readouterr().err


def test_a_publication_thread_that_cannot_start_is_recorded(tmp_path, monkeypatch):
    script, argv = emission_script(tmp_path, monkeypatch, lambda result: None)

    class Thread:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(script, "threading", type("fake", (), {"Thread": Thread}))
    assert script.main(argv, now=Clock(at(T0))) == 0
    assert last_run(tmp_path)["panel_error"] == "RuntimeError: can't start new thread"
    assert handed(tmp_path) == "20270112T0920"


@pytest.mark.parametrize("number", [errno.ENOSPC, errno.EPIPE])
def test_an_output_that_cannot_be_written_does_not_keep_the_emission_from_its_stamps(tmp_path, monkeypatch, number):
    order = []

    class Broken:
        closed = False

        def write(self, text):
            order.append("stdout")
            raise OSError(number, os.strerror(number))

        def flush(self):
            pass

        def close(self):
            self.closed = True  # so that the interpreter does not try to flush it again on its way out

    script, argv = emission_script(tmp_path, monkeypatch, lambda result: order.append("stamp"))
    broken = Broken()
    monkeypatch.setattr(sys, "stdout", broken)
    assert script.main(argv, now=Clock(at(T0))) == 0
    assert order[:2] == ["stamp", "stdout"] and broken.closed and handed(tmp_path) == "20270112T0920"
    assert last_run(tmp_path)["after_ok"] and last_run(tmp_path)["panel"] == "published"


@pytest.mark.parametrize(("free_gb", "status"), [(50.0, "emitted"), (1.9, "failed")])
def test_the_default_pre_flight_reads_the_disk_and_never_probes_the_ram(tmp_path, monkeypatch, free_gb, status):
    def probe(*args, **kwargs):
        raise OSError("the RAM probe was called")

    emit, _ = emitter(tmp_path)
    monkeypatch.setattr(subprocess, "run", probe)  # vm_stat
    monkeypatch.setattr(os, "sysconf", probe)
    monkeypatch.setattr(live.shutil, "disk_usage", lambda path: type("Usage", (), {"free": free_gb * 1e9}))
    result = live.run_once(dataclasses.replace(emit, resources=None))
    assert result.status == status, result.cause
    assert status == "emitted" or result.cause.startswith("low_disk")


def test_free_resources_reads_this_machine(tmp_path):
    ram, disk = live.free_resources(tmp_path / "not" / "yet")
    assert ram is None and disk > 0  # amendment A4.1: free RAM is not read


@pytest.mark.parametrize(("offset_min", "used"), [(-35, True), (-36, False), (0, True), (1, False)])
def test_a_taf_capture_counts_only_if_retrieved_in_the_35_minutes_up_to_the_cut(tmp_path, offset_min, used):
    retrieved = at(T0 + HALF) + pd.Timedelta(minutes=offset_min)

    class Stamped(Sources):
        def taf(self):
            return b"TAF", retrieved

    clock, artifact = Clock(at(T0)), Artifact()
    emit, _ = emitter(tmp_path, clock, sources=Stamped(clock), artifact=artifact)
    live.run_once(emit)
    clock.now = at(T0 + HALF)
    assert live.run_once(emit).status == "emitted"
    assert (artifact.batches[-1].taf == "TAF") is used


def test_an_old_acknowledge_resumed_late_never_moves_the_mark_back(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    old, new = (repo / f"manifest/20270112/{name}.json" for name in ("0920", "0950"))
    repo.mkdir()
    paused, resume = threading.Event(), threading.Event()
    read_mark = live._handed

    def suspended(path):
        mark = read_mark(path)
        if threading.current_thread().name == "old":  # between its read and its write
            paused.set()
            assert resume.wait(30)
        return mark

    monkeypatch.setattr(live, "_handed", suspended)
    first = threading.Thread(target=live.acknowledge, args=(repo, (old,)), name="old")
    second = threading.Thread(target=live.acknowledge, args=(repo, (new,)), name="new")
    first.start()
    try:
        assert paused.wait(30)
        second.start()
        second.join(1)  # publishes now if nothing excludes it; otherwise it waits for the old one
    finally:
        resume.set()
        first.join(30)
        second.join(30)
    assert not first.is_alive() and not second.is_alive()
    assert read(repo / ".handoff.json") == {"last": "20270112T0950"}


@pytest.mark.parametrize("name", ["awr-nowcast-inputs-v1", "other", None])
def test_inputs_under_any_other_schema_name_are_rejected(tmp_path, name):
    emit, _ = emitter(tmp_path)
    assert live.run_once(emit).status == "emitted"
    document = read(tmp_path / "repo/inputs/20270112/0920.json")
    assert document["schema"] == "awr-nowcast-inputs-v3"
    assert live.load_batch(document).history is not None
    old = {k: v for k, v in document.items() if k != "history_columns"}
    old["airports"] = {icao: {k: v for k, v in a.items() if k != "history"} for icao, a in document["airports"].items()}
    assert live.load_batch(old | {"schema": "awr-nowcast-inputs-v2"}).history is None
    with pytest.raises(live.LiveError, match="only 'awr-nowcast-inputs-v2' or 'awr-nowcast-inputs-v3' is read"):
        live.load_batch(document | {"schema": name})


# --------------------------------------------------------------------------- the pair of the live satellite
class _Catalogue:
    """Candidates per product as ``(platform, published)``, in the order the search gives them."""

    def __init__(self, nominal, **candidates):  # published: True (14 min after), False (not yet) or its minutes
        self.items = {product: [Item(f"{name}-SEVI-{product}-0100-0100-{nominal:%Y%m%d%H%M%S}.000000000Z-NA", nominal,
                                     None if published is False else
                                     nominal + timedelta(minutes=14 if published is True else published))
                                for name, published in found]
                      for product, found in candidates.items()}
        self.downloads = []

    def search(self, product, start, end):
        return self.items[product]

    def download(self, product, product_id, dest):
        self.downloads.append(product_id.split("-")[0] + " " + product)
        Path(dest).write_bytes(b"zip")


def _live_satellite(tmp_path, clm, cth, now=None):
    slot = "2027-01-12T08:30:00Z"
    store = _Catalogue(datetime.fromisoformat(slot), CLM=clm, CTH=cth)

    def crop(paths, coords, cache_dir, slot=None):
        return {"clm": np.zeros((1, 15, 15), np.uint8), "cth": np.zeros((1, 7, 7), np.float32),
                "pixel_rc": np.zeros((1, 2), np.int32), "products": {}}

    source = LiveSatellite(tmp_path, coords={"LEMD": (40.0, -3.0)}, elevations={"LEMD": 600.0},
                           store=lambda: store, read_crop=crop, **({"now": lambda: now} if now is not None else {}))
    return source, slot, store.downloads


def _fetch_pair(tmp_path, clm, cth):
    source, slot, downloads = _live_satellite(tmp_path, clm, cth)
    return source._fetch(slot, utc("2027-01-12 09:12")), downloads


@pytest.mark.parametrize(("clm", "cth", "taken"), [
    (["MSG3", "MSG2"], ["MSG2"], "MSG2"),  # the first CLM is not of the platform of the only CTH
    (["MSG4", "MSG3"], ["MSG3", "MSG2"], "MSG3"),
    (["MSG3", "MSG2"], ["MSG2", "MSG3"], "MSG3"),  # two common platforms: the tie-break of list_slots
    (["MSG3"], ["MSG3"], "MSG3"),
])
def test_the_live_pair_is_of_one_platform_when_there_is_one(tmp_path, clm, cth, taken):
    record, downloads = _fetch_pair(tmp_path, [(p, True) for p in clm], [(p, True) for p in cth])
    assert record is not None and downloads == [f"{taken} CLM", f"{taken} CTH"]


def test_a_candidate_not_yet_published_does_not_hide_a_published_one(tmp_path):
    _, downloads = _fetch_pair(tmp_path, [("MSG4", False), ("MSG3", True)], [("MSG3", True)])
    assert downloads == ["MSG3 CLM", "MSG3 CTH"]


@pytest.mark.parametrize("cth", [[], [("MSG3", False)]])
def test_a_product_without_a_published_candidate_leaves_no_pair(tmp_path, cth):
    assert _fetch_pair(tmp_path, [("MSG3", True)], cth) == (None, [])


def test_single_candidates_of_two_platforms_are_still_a_mismatch(tmp_path):
    with pytest.raises(RuntimeError, match="stage=pair type=PlatformMismatch"):
        _fetch_pair(tmp_path, [("MSG3", True)], [("MSG4", True)])


@pytest.mark.parametrize(("late", "taken"), [(43, "MSG3"), (42, "MSG4")])  # t_cut 09:12 is 42 min after 08:30
def test_a_pair_published_after_t_cut_does_not_displace_one_published_before(tmp_path, late, taken):
    clm = cth = [("MSG3", True), ("MSG4", late)]
    source, slot, downloads = _live_satellite(tmp_path, clm, cth, now=at(T0))
    got = source.pairs("LEMD", [utc(slot) + pd.Timedelta(minutes=12, seconds=30)])
    assert downloads == [f"{taken} CLM", f"{taken} CTH"]
    assert max(got[0].clm_published_at, got[0].cth_published_at) <= at(T0)
