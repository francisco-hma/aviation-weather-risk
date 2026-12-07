"""Live satellite latency logger: expected slots, polling windows, dedupe, downloads and the LAT_SAT rule (synthetic)."""
import json
from datetime import UTC, datetime, timedelta

import numpy as np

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


def test_report_rule_uses_the_bracketed_poll_or_the_catalogue_time(tmp_path):
    def row(slot, product, seen_min, miss_min, published_min):
        t = lambda m: None if m is None else sl.iso(slot + timedelta(minutes=m))  # noqa: E731
        sl.append_row(tmp_path, {"slot": sl.iso(slot), "product": product, "status": "ok", "first_seen": t(seen_min),
                                 "prior_miss_at": t(miss_min), "published": t(published_min),
                                 "scan_end_est": sl.iso(sl.scan_end(slot))})

    row(at("12:00"), "CLM", 15, 14, 13.5)  # bracketed: 15 - 12.5 = 2.5 min
    row(at("12:00"), "CTH", 200, None, 38.5)  # found late after sleep: the catalogue time, 26 min
    rep = sl.report(tmp_path)
    assert rep["pairs"] == 1 and rep["pair_latency_min"]["p99"] == 26.0
    assert rep["lat_sat_rule_min"] == 30
    assert rep["enough_days"] is False


def test_lat_sat_floor_is_20_minutes():
    assert sl.lat_rule(1.3) == 20 and sl.lat_rule(20.1) == 25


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
    row = next(r for r in rows(tmp_path) if r["slot"] == "2026-12-07T12:00:00Z")
    assert row["first_seen"] == "2026-12-07T12:15:30Z"  # after both searches
