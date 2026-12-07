"""Satellite pilot of plan 9.3: fixed sample, resume, retries, cancellation, throughput, projection, branch, comparison
(synthetic)."""
import importlib.util
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from awr.nowcast import sat_pilot as sp


def test_fixed_sample_and_continuous_week():
    fixed = sp.fixed_slots()
    assert len(fixed) == 24 and len(set(fixed)) == 24
    assert {t.day for t in fixed} == {15} and {t.month for t in fixed} == {1, 3, 5, 7, 9, 11}
    assert {t.year for t in fixed} == {2023, 2024}
    assert {(t.hour, t.minute) for t in fixed} == {(3, 45), (14, 15)}
    week = sp.week_slots()
    assert len(week) == 336 and 2 * len(week) == 672
    assert week[-1] - week[0] == timedelta(days=7) - timedelta(minutes=30)
    assert max(week).year <= 2024  # no 2025+ data in the batch
    assert sp.TOTAL_SLOTS == 107424


def test_resume_skips_what_is_done_and_retries_what_failed():
    slots = sp.week_slots()[:4]
    rows = [{"slot": sp.iso(slots[0]), "status": "ok"}, {"slot": sp.iso(slots[1]), "status": "failed"},
            {"slot": sp.iso(slots[2]), "status": "missing"}]
    assert sp.pending(slots, rows) == [slots[1], slots[3]]


def test_retries_then_gives_the_cause():
    calls, waits = [], []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError("reset")
        return "ok"

    assert sp.with_retries(flaky, sleep=waits.append) == ("ok", 3)
    assert waits == [5, 10]
    with pytest.raises(ConnectionError):
        sp.with_retries(lambda: (_ for _ in ()).throw(ConnectionError("down")), sleep=waits.append)


def test_batch_never_has_more_than_two_slots_in_flight_and_can_be_cancelled():
    lock, live, peak, done = threading.Lock(), [0], [0], []
    stop = threading.Event()

    def work(task):
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        threading.Event().wait(0.01)
        with lock:
            live[0] -= 1
        return task

    def record(row):
        done.append(row)
        if len(done) == 4:
            stop.set()

    with ThreadPoolExecutor(4) as pool:
        submitted = sp.run_batch(list(range(20)), work, record, pool, stop, flows=2)
    assert peak[0] <= 2 and submitted == len(done) and 4 <= len(done) <= 6


def test_worst_sustained_rate_ignores_the_gap_between_sessions():
    def rows(session, start, steps):
        t, out = start, []
        for step in steps:
            t += step
            out.append({"status": "ok", "session": session, "finished": t})
        return out

    a = rows("a", 0, [1] * 60 + [4] * 48)  # a slow stretch of 48 slots at 0.25 slot/s
    b = rows("b", 100_000, [1] * 50)
    got = sp.throughput(a + b, block=48)
    assert got["worst_slots_per_s"] == pytest.approx(0.25)
    assert got["mean_slots_per_s"] == pytest.approx((107 + 49) / (59 + 4 * 48 + 49), rel=1e-3)


def test_projection_applies_the_margin_and_the_branch_rule():
    hours = sp.projection_hours(1.0, listing_s_per_slot=0.0)
    assert hours == pytest.approx(107424 / 3600 * 1.2)
    assert sp.branch(70, meets_90s=True, live_n=48) == {"branch": "L2 en el Mac", "status": "cumple la regla"}
    assert sp.branch(70, meets_90s=True, live_n=10)["status"] == "provisional"
    assert sp.branch(73, meets_90s=True, live_n=48)["branch"].startswith("mixta")
    assert sp.branch(10, meets_90s=False, live_n=48)["branch"] != "L2 en el Mac"
    assert sp.branch(10, meets_90s=None, live_n=0)["status"] == "provisional"


def test_geolocation_needs_clear_land_and_coastal_water_at_every_airport():
    def row(centre_lemg, water_lemg):
        sites = {a: [1, 40, 5] for a in sp.AIRPORTS}
        sites["LEMD"] = sites["LEZL"] = [1, 49, 0]
        sites["LEMG"] = [centre_lemg, 40, water_lemg]
        return {"status": "ok", "geo": sites}

    assert sp.geolocation([row(2, 0), row(1, 6)])["pass"] is True
    assert sp.geolocation([row(2, 6)])["failed"] == ["LEMG"]  # never clear at the centre
    assert sp.geolocation([row(1, 0)])["failed"] == ["LEMG"]  # a coastal airport with no sea around
    assert sp.geolocation([row(0, 6), row(1, 6)])["failed"] == ["LEMG"]  # sea under the airport


def test_cadence_reports_the_real_steps():
    t0 = datetime(2023, 11, 6, tzinfo=UTC)
    times = [t0 + timedelta(minutes=15 * i) for i in range(8) if i != 4]
    assert sp.cadence(times) == {"n": 7, "steps_min": {"15": 5, "30": 1}}


def test_archive_and_live_windows_compare_class_by_class_with_nan_equal():
    live = {"CLM": np.ones((12, 7, 7)), "CTH": np.full((12, 7, 7), np.nan)}
    archive = {k: v.copy() for k, v in live.items()}
    archive["CLM"][0, 0, :3] = 2
    archive["CTH"][1, 0, 0] = 800.0
    got = sp.compare_windows(live, archive)
    assert got == {"CLM": {"pixels": 588, "different": 3}, "CTH": {"pixels": 588, "different": 1}}
    summary = sp.compare_summary([{"products": got}])
    assert summary["pairs_compared"] == 1 and summary["different_fraction"] == pytest.approx(4 / 1176)
    assert summary["above_1_percent"] is False


def test_server_stalls_are_reported_apart():
    got = sp.stalls([{"total_s": 4.0}] * 9 + [{"total_s": 64.0}], listing_s_per_slot=0.0)
    assert got["stalled"] == 1 and got["share_of_slot_seconds"] == 0.64
    assert got["hours_mean_without_stalls"] == pytest.approx(107424 * 2 * 1.2 / 3600, abs=0.1)


def test_a_second_pilot_run_is_refused_before_it_touches_the_work_directory(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parent.parent / "scripts" / "phase8_sat_pilot.py"
    monkeypatch.syspath_prepend(str(path.parent))
    spec = importlib.util.spec_from_file_location("phase8_sat_pilot", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setattr(script, "listing", lambda root: pytest.fail("the second run went on"))
    root = script.pilot_root(tmp_path)
    (root / "work").mkdir(parents=True)
    in_transit = root / "work" / "CLM.zip"
    in_transit.write_bytes(b"the first run is using this")
    with sp.exclusive(root) as first:
        assert first
        assert script.run(tmp_path) == 2
    assert in_transit.exists()
    with sp.exclusive(root) as again:
        assert again  # released when the first run ends
