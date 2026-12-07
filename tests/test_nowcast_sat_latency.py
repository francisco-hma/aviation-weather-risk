"""Live satellite latency logger: expected slots, polling windows, dedupe, downloads and the LAT_SAT rule (synthetic)."""
import importlib.util
import json
import signal
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from awr.nowcast import sat_latency as sl
from awr.nowcast.sat_store import Item


def at(hhmm, day=7):
    return datetime(2026, 12, day, int(hhmm[:2]), int(hhmm[3:5]), tzinfo=UTC)


class FakeStore:
    """Publishes each product ``delay`` after the nominal time; only what is already published at ``self.now`` is listed."""

    def __init__(self, delay=timedelta(minutes=13, seconds=30)):
        self.delay, self.now, self.searches = delay, at("12:00"), 0

    def search(self, product, start, end):
        self.searches += 1
        extra = timedelta(seconds=20) if product == "CTH" else timedelta()
        out, slot = [], sl.floor_slot(start)
        while slot <= end:
            if slot >= start and slot + self.delay + extra <= self.now:
                out.append(Item(f"{product}-{slot:%H%M}", slot, slot + self.delay + extra))
            slot += sl.SLOT
        return out


def run(root, store, hhmmss, fetch_pair=None):
    store.now = at(hhmmss[:5]) + timedelta(seconds=int(hhmmss[6:] or 0))
    return sl.poll_once(root, lambda: store, now=lambda: store.now, fetch_pair=fetch_pair)


def rows(root):
    return [json.loads(line) for p in sorted((root / "slots").glob("*.jsonl")) for line in p.read_text().splitlines()]


def test_expected_slots_are_every_quarter_hour_after_the_scan():
    pending = sl.pending_slots(at("12:20"), seen=set())
    slots = sorted({s for s, _ in pending})
    assert slots[-1] == at("12:00")  # 12:15 is only 5 min old: not expected yet
    assert slots[0] == at("09:30")  # gives up after 3 h
    assert {p for _, p in pending} == {"CLM", "CTH"}
    assert sl.scan_end(at("12:00")) == at("12:00") + timedelta(minutes=12, seconds=30)


def test_first_appearance_is_recorded_once_with_the_previous_miss(tmp_path):
    store = FakeStore()
    seed = {(s, p) for s, p in sl.pending_slots(at("12:13"), set()) if s < at("12:00")}
    for slot, product in seed:
        sl.append_row(tmp_path, {"slot": sl.iso(slot), "product": product, "status": "ok", "published": sl.iso(slot)})
    run(tmp_path, store, "12:13:00")
    run(tmp_path, store, "12:14:00")
    run(tmp_path, store, "12:15:00")
    new = [r for r in rows(tmp_path) if r["slot"] == "2026-12-07T12:00:00Z"]
    assert sorted(r["product"] for r in new) == ["CLM", "CTH"]
    clm = next(r for r in new if r["product"] == "CLM")
    assert clm["first_seen"] == "2026-12-07T12:14:00Z"
    assert clm["prior_miss_at"] == "2026-12-07T12:13:00Z"
    assert clm["published"] == "2026-12-07T12:13:30Z"
    assert clm["scan_end_est"] == "2026-12-07T12:12:30Z"


def test_no_query_when_nothing_is_due(tmp_path):
    store = FakeStore()
    run(tmp_path, store, "12:14:00")  # records the whole 3 h backlog and 12:00
    n = store.searches
    out = run(tmp_path, store, "12:24:00")  # 12:15 is only 9 min old
    assert store.searches == n and out["status"] == "idle"


def test_slot_never_published_is_closed_as_not_seen(tmp_path):
    store = FakeStore(delay=timedelta(days=1))
    run(tmp_path, store, "12:14:00")
    run(tmp_path, store, "15:20:00")
    gone = [r for r in rows(tmp_path) if r["slot"] == "2026-12-07T12:00:00Z"]
    assert {r["status"] for r in gone} == {"not_seen"} and len(gone) == 2


def test_network_failure_is_logged_and_records_nothing(tmp_path):
    def broken():
        raise ConnectionError("no network")

    out = sl.poll_once(tmp_path, broken, now=lambda: at("12:14"))
    assert out["status"] == "failed" and "no network" in out["cause"]
    assert not rows(tmp_path)


def test_selected_fresh_pair_is_downloaded_once(tmp_path):
    slot = next(s for s in (at("12:00") + i * sl.SLOT for i in range(7)) if sl.selected(s))
    calls = []

    def fetch_pair(store, items):
        calls.append(sorted(items))
        return {"airports": np.array(["X"]), "CLM": np.zeros((1, 7, 7)), "CTH": np.zeros((1, 7, 7))}, {"total_s": 3.0}

    store = FakeStore()
    for minutes in (14, 15, 16):
        store.now = slot + timedelta(minutes=minutes)
        sl.poll_once(tmp_path, lambda: store, now=lambda: store.now, fetch_pair=fetch_pair)
    mine = [r for r in sl.downloads(tmp_path) if r["slot"] == sl.iso(slot)]
    assert calls == [["CLM", "CTH"]] and len(mine) == 1
    assert (tmp_path / "live" / f"{slot:%Y%m%dT%H%M}.npz").exists()


def test_selected_pairs_spread_over_day_and_night():
    hours = {(at("00:00", 1) + i * sl.SLOT).hour for i in range(96 * 7) if sl.selected(at("00:00", 1) + i * sl.SLOT)}
    assert hours == set(range(24))


def seed(root, slot, product, seen_min=None, miss_min=None, published_min=13.5, status="ok", asked_min=None):
    """One row, with times in minutes after the nominal slot time."""
    def t(m):
        return None if m is None else sl.iso(slot + timedelta(minutes=m))

    sl.append_row(root, {"slot": sl.iso(slot), "product": product, "status": status, "first_seen": t(seen_min),
                         "prior_miss_at": t(miss_min), "published": t(published_min) if status == "ok" else None,
                         "scan_end_est": sl.iso(sl.scan_end(slot)),
                         **({"asked_at": t(asked_min)} if asked_min is not None else {}),
                         **({"looked_until": t(seen_min or miss_min)} if status == "not_seen" else {})})


def started(root, when):
    sl.append_jsonl(root / "runs.jsonl", {"at": sl.iso(when), "status": "ok"})


def observed_pair(root, slot, minutes_after_end=1.5):
    for product in sl.PRODUCTS:
        seed(root, slot, product, seen_min=12.5 + minutes_after_end, miss_min=11.5 + minutes_after_end)


def test_a_sighting_without_bracket_is_censored_and_the_catalogue_time_is_kept_apart(tmp_path):
    started(tmp_path, at("12:00"))
    observed_pair(tmp_path, at("12:00"))
    seed(tmp_path, at("12:15"), "CLM", seen_min=200, miss_min=13)  # the Mac slept between the two polls
    seed(tmp_path, at("12:15"), "CTH", seen_min=200, miss_min=13)
    rep = sl.report(tmp_path, now=at("18:00"))
    assert rep["pairs"]["observed"] == 1 and rep["pairs"]["censored"] == 1
    assert rep["pair_latency_observed_min"] == {"n": 1, "p50": 1.5, "p95": 1.5, "p99": 1.5, "max": 1.5}
    assert rep["catalogue_published_minus_scan_end_min"]["CLM"]["n"] == 2


def test_a_censored_pair_has_a_lower_bound_and_no_upper_one(tmp_path):
    started(tmp_path, at("12:00"))
    observed_pair(tmp_path, at("12:00"))
    seed(tmp_path, at("12:15"), "CLM", seen_min=200, miss_min=45)  # not there 32.5 min after the scan end
    seed(tmp_path, at("12:15"), "CTH", seen_min=14, miss_min=13)
    rep = sl.report(tmp_path, now=at("18:00"))
    assert (rep["lat_sat_rule_low_min"], rep["lat_sat_rule_high_min"], rep["lat_sat_rule_min"]) == (35, None, None)


def test_a_slot_present_at_the_first_poll_is_bounded_by_that_poll(tmp_path):
    started(tmp_path, at("12:00"))
    seed(tmp_path, at("12:00"), "CLM", seen_min=14)
    seed(tmp_path, at("12:00"), "CTH", seen_min=15)
    rep = sl.report(tmp_path, now=at("18:00"))
    assert rep["pairs"]["present_at_first_poll"] == 1
    assert rep["pair_latency_observed_min"]["max"] == 2.5
    assert (rep["lat_sat_rule_low_min"], rep["lat_sat_rule_high_min"]) == (20, 20)


def test_a_slot_never_seen_is_unavailable_and_has_no_upper_bound(tmp_path):
    started(tmp_path, at("12:00"))
    observed_pair(tmp_path, at("12:00"))
    seed(tmp_path, at("12:15"), "CLM", seen_min=14, miss_min=13)
    seed(tmp_path, at("12:15"), "CTH", miss_min=190, status="not_seen")
    rep = sl.report(tmp_path, now=at("18:00"))
    assert rep["pairs"]["unavailable"] == 1 and rep["pairs"]["unavailable_with_one_product"] == 1
    assert rep["unavailable_looked_until_min"]["max"] == 177.5
    assert rep["lat_sat_rule_high_min"] is None and rep["lat_sat_status"] == "insuficiente, no congelable"


def test_incomplete_never_polled_pending_and_backlog_are_counted_apart(tmp_path):
    started(tmp_path, at("12:00"))
    seed(tmp_path, at("09:00"), "CLM", seen_min=180)  # scanned before the logger started
    observed_pair(tmp_path, at("12:00"))
    seed(tmp_path, at("12:15"), "CLM", seen_min=14, miss_min=13)  # the other product was never recorded
    observed_pair(tmp_path, at("12:45"))  # 12:30 has no row at all
    rep = sl.report(tmp_path, now=at("16:00"))
    got = rep["pairs"]
    assert (got["observed"], got["incomplete"], got["never_polled"], got["backlog_before_start"]) == (2, 1, 2, 1)
    assert got["pending"] == 1  # 13:00 is exactly 3 h old: still being looked for
    assert rep["lat_sat_rule_high_min"] is None  # the incomplete pair has no upper bound


def test_a_slot_asked_and_missed_but_never_resolved_has_no_upper_bound(tmp_path):
    started(tmp_path, at("12:00"))
    observed_pair(tmp_path, at("12:00"))
    miss = {f"{sl.iso(at('12:15'))}|{p}": sl.iso(at("12:29")) for p in sl.PRODUCTS}
    (tmp_path / "state.json").write_text(json.dumps({"misses": miss}))  # the network went down after the miss
    rep = sl.report(tmp_path, now=at("18:00"))
    assert rep["pairs"]["unresolved"] == 1 and rep["lat_sat_rule_high_min"] is None


def test_holes_from_sleep_and_failed_runs_are_published_apart(tmp_path):
    for hhmm, status in (("12:00", "ok"), ("12:10", "ok"), ("14:10", "ok"), ("14:11", "failed")):
        sl.append_jsonl(tmp_path / "runs.jsonl", {"at": sl.iso(at(hhmm)), "status": status})
    rep = sl.report(tmp_path, now=at("14:20"))
    assert rep["holes"] == {"over_min": 20, "n": 1, "hours": 2.0, "failed_runs": 1}


def test_lat_sat_is_freezable_only_after_seven_covered_days(tmp_path):
    started(tmp_path, at("00:00", 1))

    def fill(day):
        for i in range(48):
            observed_pair(tmp_path, at("00:00", day) + i * sl.SLOT)

    for day in range(1, 7):
        fill(day)
    rep = sl.report(tmp_path, now=at("23:00", 7))
    assert rep["coverage"]["days_counted"] == 6 and rep["lat_sat_status"] == "insuficiente, no congelable"
    fill(7)
    rep = sl.report(tmp_path, now=at("23:00", 7))
    assert rep["coverage"]["days_counted"] == 7 and rep["lat_sat_status"] == "congelable"
    assert rep["lat_sat_rule_min"] == 20


def week(root, per_day=48):
    started(root, at("00:00", 1))
    for day in range(1, 8):
        for i in range(per_day):
            observed_pair(root, at("00:00", day) + i * sl.SLOT)


def censored_pair(root, slot):
    for product in sl.PRODUCTS:
        seed(root, slot, product, seen_min=40, miss_min=13)  # between 0.5 min and unknown


def test_seven_partial_days_with_enough_censored_pairs_to_move_p99_are_not_freezable(tmp_path):
    week(tmp_path)
    for day in range(1, 8):
        censored_pair(tmp_path, at("12:00", day))  # 7 of 343: 2 %
    rep = sl.report(tmp_path, now=at("23:00", 7))
    assert rep["coverage"]["days_counted"] == 7
    assert (rep["lat_sat_rule_low_min"], rep["lat_sat_rule_high_min"], rep["lat_sat_rule_min"]) == (20, None, None)
    assert rep["lat_sat_status"] == "insuficiente, no congelable"
    assert any("sin cota superior" in reason for reason in rep["lat_sat_reasons"])


def test_censored_pairs_below_one_percent_do_not_block(tmp_path):
    week(tmp_path)
    censored_pair(tmp_path, at("12:00", 1))
    rep = sl.report(tmp_path, now=at("23:00", 7))
    assert rep["lat_sat_status"] == "congelable" and rep["lat_sat_rule_min"] == 20


def test_low_and_high_that_round_to_different_values_are_not_freezable(tmp_path):
    week(tmp_path)
    for day in range(1, 8):
        for product in sl.PRODUCTS:  # present at a first poll made on time, but only 10.5 min after the scan end
            seed(tmp_path, at("12:00", day), product, seen_min=23)
    rep = sl.report(tmp_path, now=at("23:00", 7))
    assert rep["lat_sat_status"] == "congelable"  # both bounds are still under the 20 min floor
    for day in range(1, 8):
        for product in sl.PRODUCTS:
            seed(tmp_path, at("13:00", day), product, seen_min=50, miss_min=48)  # 35.5 to 37.5 min
    rep = sl.report(tmp_path, now=at("23:00", 7))
    assert (rep["lat_sat_rule_low_min"], rep["lat_sat_rule_high_min"], rep["lat_sat_rule_min"]) == (40, 40, 40)
    for day in range(1, 8):
        for product in sl.PRODUCTS:
            seed(tmp_path, at("14:00", day), product, seen_min=53, miss_min=51)  # 38.5 to 40.5 min
    rep = sl.report(tmp_path, now=at("23:00", 7))
    assert (rep["lat_sat_rule_low_min"], rep["lat_sat_rule_high_min"], rep["lat_sat_rule_min"]) == (40, 45, None)
    assert rep["lat_sat_status"] == "insuficiente, no congelable"


def test_our_own_gaps_are_lost_data_and_do_not_block(tmp_path):
    week(tmp_path)
    for day in range(1, 8):
        for i in range(60, 72):  # asleep: asked hours later and found already published
            for product in sl.PRODUCTS:
                seed(tmp_path, at("00:00", day) + i * sl.SLOT, product, seen_min=45 + 5 * (i - 60))
    rep = sl.report(tmp_path, now=at("23:00", 7))
    assert rep["pairs"]["lost_to_our_gaps"] == 84 and rep["pairs"]["never_polled"] > 0
    assert rep["lat_sat_status"] == "congelable" and rep["lat_sat_rule_min"] == 20


def test_a_miss_is_confirmed_again_before_a_slot_is_given_up_after_sleep(tmp_path):
    store = FakeStore()
    run(tmp_path, store, "12:13:00")  # 12:00 not published yet, then the Mac sleeps
    run(tmp_path, store, "17:00:00")
    mine = [r for r in rows(tmp_path) if r["slot"] == "2026-12-07T12:00:00Z"]
    assert {r["status"] for r in mine} == {"ok"}  # published while asleep: not "not_seen"
    assert {r["prior_miss_at"] for r in mine} == {"2026-12-07T12:13:00Z"}


def first_selected():
    return next(s for s in (at("12:00") + i * sl.SLOT for i in range(7)) if sl.selected(s))


def good_pair(store, ids):
    return {"airports": np.array(["X"])}, {"total_s": 3.0}


def drive(root, slot, minutes, fetch_pair):
    store = FakeStore()
    for m in minutes:
        store.now = slot + timedelta(minutes=m)
        sl.poll_once(root, lambda: store, now=lambda: store.now, fetch_pair=fetch_pair)


def test_a_failed_download_is_recorded_retried_and_counts_against_90_seconds(tmp_path):
    slot, calls = first_selected(), []

    def flaky(store, ids):
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionError("read timed out")
        return good_pair(store, ids)

    drive(tmp_path, slot, (14, 15, 16), flaky)
    got = sl.download_report(tmp_path, now=slot + timedelta(hours=1))
    assert (got["attempts"], got["ok"], got["failed"], got["unfinished"]) == (2, 1, 1, 0)
    assert got["share_within_90s"] == 0.5 and got["p95_s"] is None and got["meets_90s"] is False
    assert got["slots_recovered"] == 1 and got["slots_lost"] == 0


def test_a_watchdog_timeout_inside_a_download_is_a_failed_attempt(tmp_path):
    slot = first_selected()

    def hung(store, ids):
        raise sl.Watchdog("run exceeded 300 s")

    drive(tmp_path, slot, (14,), hung)
    got = sl.download_report(tmp_path, now=slot + timedelta(hours=1))
    assert got["failed"] == 1 and got["slots_lost"] == 1 and got["meets_90s"] is False


def test_an_attempt_killed_half_way_is_unfinished_and_counts_as_failed(tmp_path):
    slot = first_selected()

    def killed(store, ids):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        drive(tmp_path, slot, (14,), killed)
    got = sl.download_report(tmp_path, now=slot + timedelta(hours=1))
    assert (got["attempts"], got["unfinished"], got["meets_90s"]) == (1, 1, False)
    assert sl.download_report(tmp_path, now=slot + timedelta(minutes=15))["attempts"] == 0  # still running


def test_a_selected_pair_that_was_already_stale_is_recorded_as_skipped(tmp_path):
    slot = first_selected()
    started(tmp_path, slot)
    drive(tmp_path, slot, (60, 61), good_pair)
    got = sl.download_report(tmp_path, now=slot + timedelta(hours=2))
    assert got["attempts"] == 0 and got["skipped_stale"] == 1


def test_downloads_recorded_before_attempts_existed_still_count(tmp_path):
    sl.append_jsonl(tmp_path / "downloads.jsonl", {"slot": "2026-12-07T14:15:00Z", "total_s": 3.9, "rss_mb": 300})
    got = sl.download_report(tmp_path, now=at("23:00"))
    assert (got["attempts"], got["ok"], got["p95_s"], got["meets_90s"]) == (1, 1, 3.9, True)


def test_a_slow_search_is_timed_at_its_answer_not_at_the_start_of_the_run(tmp_path):
    clock = [at("12:14")]
    store = FakeStore()
    store.now = at("12:20")
    answer = store.search

    def slow(product, start, end):
        clock[0] += timedelta(seconds=45)
        return answer(product, start, end)

    store.search = slow
    sl.poll_once(tmp_path, lambda: store, now=lambda: clock[0])
    got = {r["product"]: r for r in rows(tmp_path) if r["slot"] == "2026-12-07T12:00:00Z"}
    assert (got["CLM"]["asked_at"], got["CLM"]["first_seen"]) == ("2026-12-07T12:14:00Z", "2026-12-07T12:14:45Z")
    assert (got["CTH"]["asked_at"], got["CTH"]["first_seen"]) == ("2026-12-07T12:14:45Z", "2026-12-07T12:15:30Z")


def test_the_watchdog_raises_inside_the_run_instead_of_killing_it(monkeypatch):
    path = Path(__file__).resolve().parent.parent / "scripts" / "phase8_sat_latency.py"
    spec = importlib.util.spec_from_file_location("phase8_sat_latency_script", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    before = signal.getsignal(signal.SIGALRM)
    try:
        script.watchdog(1)
        with pytest.raises(sl.Watchdog):
            time.sleep(3)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, before)


def test_recent_misses_move_p99_while_the_slots_are_still_being_looked_for(tmp_path):
    week(tmp_path)
    miss = {f"{sl.iso(at('20:15', 7) + i * sl.SLOT)}|{p}": sl.iso(at('20:28', 7) + i * sl.SLOT)
            for i in range(10) for p in sl.PRODUCTS}  # all of them under 3 h old
    (tmp_path / "state.json").write_text(json.dumps({"misses": miss}))
    rep = sl.report(tmp_path, now=at("23:00", 7))
    assert rep["pairs"]["unresolved"] == 10
    assert rep["lat_sat_rule_high_min"] is None and rep["lat_sat_status"] == "insuficiente, no congelable"


def test_a_query_started_in_the_window_and_answered_after_it_is_on_time(tmp_path):
    started(tmp_path, at("12:00"))
    for product in sl.PRODUCTS:
        seed(tmp_path, at("12:00"), product, seen_min=24, asked_min=22)
    rep = sl.report(tmp_path, now=at("18:00"))
    assert rep["pairs"]["present_at_first_poll"] == 1 and rep["pairs"]["lost_to_our_gaps"] == 0
    assert rep["pair_latency_observed_min"]["max"] == 11.5  # the answer, not the start, bounds the latency


def test_a_pair_is_lost_only_when_both_products_were_asked_late(tmp_path):
    started(tmp_path, at("12:00"))
    seed(tmp_path, at("12:00"), "CLM", seen_min=62, miss_min=61)  # asked late and not there: it counts
    seed(tmp_path, at("12:00"), "CTH", seen_min=61, asked_min=61)
    seed(tmp_path, at("12:15"), "CLM", seen_min=23, asked_min=22.9)
    seed(tmp_path, at("12:15"), "CTH", seen_min=24, asked_min=23.5)
    rep = sl.report(tmp_path, now=at("18:00"))
    got = rep["pairs"]
    assert (got["observed"], got["present_at_first_poll"], got["lost_to_our_gaps"]) == (1, 1, 0)
    assert rep["pair_latency_observed_min"]["max"] == 49.5


def test_a_slot_older_than_the_logger_that_was_asked_and_missed_counts(tmp_path):
    started(tmp_path, at("12:00"))
    observed_pair(tmp_path, at("12:00"))
    miss = {f"{sl.iso(at('10:00'))}|{p}": sl.iso(at("12:00")) for p in sl.PRODUCTS}
    (tmp_path / "state.json").write_text(json.dumps({"misses": miss}))
    rep = sl.report(tmp_path, now=at("18:00"))
    assert rep["pairs"]["unresolved"] == 1 and rep["lat_sat_rule_high_min"] is None


def test_a_search_that_fails_for_one_product_keeps_what_the_other_one_said(tmp_path):
    store = FakeStore()
    store.now = at("12:13")  # 12:00 is not published yet
    answer = store.search

    def half(product, start, end):
        if product == "CTH":
            raise ConnectionError("reset")
        return answer(product, start, end)

    store.search = half
    out = sl.poll_once(tmp_path, lambda: store, now=lambda: store.now)
    assert out["status"] == "failed"
    assert f"{sl.iso(at('12:00'))}|CLM" in json.loads((tmp_path / "state.json").read_text())["misses"]


def test_the_misses_are_on_disk_before_the_download_starts(tmp_path):
    slot, seen = first_selected(), []

    def look(store, ids):
        seen.append(json.loads((tmp_path / "state.json").read_text())["misses"])
        return good_pair(store, ids)

    drive(tmp_path, slot, (27.5,), look)  # the next slot is asked and not there yet
    assert f"{sl.iso(slot + sl.SLOT)}|CLM" in seen[0]
