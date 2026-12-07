"""Bulk extraction of MSG CLM/CTH crops (phase 8, T6b): resume, custody, lock, guards.  No network, no ecCodes."""
import json
import stat
import threading
from datetime import UTC, datetime

import numpy as np
import pytest

from awr.nowcast import sat_extract as sx

SITES = ["LEMD", "LEBL"]
START, END = datetime(2025, 3, 31, 22, 0, tzinfo=UTC), datetime(2025, 4, 1, 1, 30, tzinfo=UTC)  # 8 slots, 2 months


def lister(slots):
    return {sx.iso(t): {"CLM": f"clm-{sx.iso(t)}", "CTH": f"cth-{sx.iso(t)}"} for t in slots}


def record(slot, value=7):
    return {"clm": np.full((2, 15, 15), value % 4, np.uint8), "cth": np.full((2, 7, 7), value, np.float32),
            "pixel_rc": np.zeros((2, 2), np.int32), "meta": {"slot": slot, "present": ["CLM", "CTH"]}}


def ok_work(slot, ids):
    return {"slot": slot, "status": "ok", "record": record(slot)}


def extract(tmp_path, set_name="custody", work=ok_work, start=START, end=END, **kw):
    kw.setdefault("lister", lister)
    kw.setdefault("sleep", lambda s: None)
    kw.setdefault("resources", lambda path: (1e12, 1e12))
    kw.setdefault("log", lambda msg: None)
    return sx.run(set_name, tmp_path, SITES, work, start=start, end=end, shard=3, **kw)


def parts(tmp_path, set_name="custody"):
    return sorted(sx.output_root(tmp_path, set_name).glob("*/part-*.npz"))


def index_rows(tmp_path, set_name="custody"):
    return [json.loads(line) for p in sorted(sx.index_root(tmp_path, set_name).glob("*.jsonl"))
            for line in p.read_text().splitlines()]


def unlock(paths):
    for p in paths:
        p.chmod(0o600)


def test_slot_grid_is_half_hourly_and_inside_the_set():
    slots = sx.slots(START, END)
    assert len(slots) == 8 and all(t.minute in (0, 30) for t in slots)
    for bad in ((datetime(2024, 12, 31, 23, 30, tzinfo=UTC), END), (START, datetime(2026, 12, 1, tzinfo=UTC))):
        with pytest.raises(ValueError):
            sx.window("custody", *bad)
    with pytest.raises(ValueError):
        sx.window("dev", datetime(2024, 1, 1, tzinfo=UTC), datetime(2025, 1, 1, tzinfo=UTC))
    assert sx.window("dev")[1] == datetime(2024, 12, 31, 23, 30, tzinfo=UTC)
    assert sx.window("custody")[0] == datetime(2025, 1, 1, tzinfo=UTC)


def test_nominal_time_comes_from_the_product_id():
    pid = "MSG4-SEVI-MSGCLMK-0100-0100-20230115034500.000000000Z-NA"
    assert sx.parse_nominal(pid) == datetime(2023, 1, 15, 3, 45, tzinfo=UTC)
    with pytest.raises(ValueError):
        sx.parse_nominal("MSG4-nothing")


def test_custody_parts_are_closed_and_the_index_holds_only_keys_and_state(tmp_path):
    assert extract(tmp_path) == 0
    closed = parts(tmp_path)
    assert closed and all(stat.S_IMODE(p.stat().st_mode) == 0 for p in closed)
    assert sx.output_root(tmp_path, "custody") == tmp_path / "phase8" / "custody" / "sat"
    assert "custody" not in sx.index_root(tmp_path, "custody").relative_to(tmp_path / "phase8").parts[0]
    rows = index_rows(tmp_path)
    assert len(rows) == 8 and all(set(r) == {"slot", "status"} for r in rows)
    assert not (sx.output_root(tmp_path, "custody") / ".work").exists()
    unlock(closed)
    assert sorted(sx.read_parts(sx.output_root(tmp_path, "custody"))) == [sx.iso(t) for t in sx.slots(START, END)]


def test_development_parts_stay_readable(tmp_path):
    start, end = datetime(2024, 1, 1, tzinfo=UTC), datetime(2024, 1, 1, 1, tzinfo=UTC)
    assert extract(tmp_path, "dev", start=start, end=end) == 0
    saved = sx.read_parts(sx.output_root(tmp_path, "dev"))
    assert len(saved) == 3 and saved[sx.iso(start)]["clm"].shape == (2, 15, 15)
    assert saved[sx.iso(start)]["airports"] == SITES


def test_resume_after_a_stop_does_only_what_is_left(tmp_path):
    stop, seen = threading.Event(), []

    def first(slot, ids):
        seen.append(slot)
        if len(seen) == 4:
            stop.set()
        return ok_work(slot, ids)

    assert extract(tmp_path, work=first, stop=stop, flows=1) == 130
    done_first = list(seen)
    assert len(done_first) == 4
    again = []
    assert extract(tmp_path, work=lambda s, i: again.append(s) or ok_work(s, i)) == 0
    assert not set(again) & set(done_first) and len(done_first) + len(again) == 8
    assert extract(tmp_path, work=lambda s, i: pytest.fail("nothing left")) == 0


def test_records_not_yet_saved_are_not_marked_done(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise OSError("disk gone")

    monkeypatch.setattr(sx, "write_part", boom)
    with pytest.raises(OSError):
        extract(tmp_path)
    assert not [r for r in index_rows(tmp_path) if r["status"] == "ok"]


def test_absent_and_partial_slots_are_asked_again_once(tmp_path):
    asked = []

    def work(slot, ids):
        asked.append(slot)
        if slot == sx.iso(START):
            return {"slot": slot, "status": "absent"}
        return ok_work(slot, ids)

    assert extract(tmp_path, work=work) == 0
    assert asked.count(sx.iso(START)) == 2 and len(asked) == 9


def test_failed_slots_are_retried_and_leave_a_nonzero_exit_until_given_up(tmp_path):
    def work(slot, ids):
        if slot == sx.iso(START):
            return {"slot": slot, "status": "failed", "hard": True, "cause": "ValueError: bad file"}
        return ok_work(slot, ids)

    codes = [extract(tmp_path, work=work) for _ in range(3)]
    assert codes == [1, 1, 0]  # 2 passes a run, given up at the sixth hard failure
    assert sum(r["slot"] == sx.iso(START) for r in index_rows(tmp_path)) == sx.MAX_HARD


def test_network_failures_do_not_use_up_the_hard_limit(tmp_path):
    def work(slot, ids):
        return {"slot": slot, "status": "failed", "hard": False, "cause": "ConnectionError"}

    assert [extract(tmp_path, work=work) for _ in range(4)] == [1, 1, 1, 1]


def test_a_second_run_cannot_start_while_the_lock_is_held(tmp_path):
    inner = []

    def work(slot, ids):
        if not inner:
            inner.append(extract(tmp_path, work=lambda s, i: pytest.fail("second run worked")))
        return ok_work(slot, ids)

    assert extract(tmp_path, work=work, flows=1) == 0 and inner == [2]


@pytest.mark.parametrize("low", [(1e9, 1e12), (1e12, 1e9)])
def test_nothing_is_submitted_while_disk_or_ram_is_short(tmp_path, low):
    stop, waits = threading.Event(), []

    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 3:
            stop.set()

    assert extract(tmp_path, work=lambda s, i: pytest.fail("no resources"), stop=stop, sleep=sleep,
                   resources=lambda path: low) == 130
    assert len(waits) == 3 and not parts(tmp_path)


def test_throttling_drops_to_one_flow_for_good(tmp_path):
    def work(slot, ids):
        if slot == sx.iso(START):
            return {"slot": slot, "status": "failed", "hard": False, "throttled": True, "cause": "429"}
        return ok_work(slot, ids)

    messages = []
    extract(tmp_path, work=work, log=messages.append)
    assert sx.flows_allowed(tmp_path) == 1 and any("1 flujo" in m for m in messages)


def test_the_log_carries_no_values(tmp_path):
    messages = []
    extract(tmp_path, work=lambda s, i: {"slot": s, "status": "ok", "record": record(s, 4321)}, log=messages.append)
    assert messages and not any("4321" in m for m in messages)


def test_process_slot_marks_what_is_missing_and_what_failed(tmp_path):
    calls = []

    def fetch(product, product_id, dest):
        calls.append(product)
        dest.write_bytes(b"x")
        return {"ingested": "2025-01-01T00:15:00Z"}

    def decode(paths):
        return {"clm": np.zeros((2, 15, 15), np.uint8), "cth": np.zeros((2, 7, 7), np.float32),
                "pixel_rc": np.zeros((2, 2), np.int32), "products": {p: {} for p in paths}}

    slot = "2025-01-01T00:00:00Z"
    kw = {"fetch": fetch, "decode": decode, "workdir": tmp_path, "sleep": lambda s: None}
    assert sx.process_slot(slot, {}, **kw)["status"] == "absent" and not calls
    partial = sx.process_slot(slot, {"CLM": "a"}, **kw)
    assert partial["status"] == "partial" and partial["record"]["meta"]["present"] == ["CLM"]
    meta = sx.process_slot(slot, {"CLM": "a", "CTH": "b"}, **kw)["record"]["meta"]
    assert meta["scan_end_est"] == "2025-01-01T00:12:30Z"
    assert meta["products"]["CTH"]["id"] == "b" and meta["products"]["CTH"]["ingested"]
    assert not list(tmp_path.iterdir())  # every download is deleted

    def broken(paths):
        raise ValueError("unexpected grid")

    out = sx.process_slot(slot, {"CLM": "a", "CTH": "b"}, **{**kw, "decode": broken})
    assert out["status"] == "failed" and out["hard"] and not out.get("record")
    assert not list(tmp_path.iterdir())


def test_crop_takes_the_cth_segments_that_cover_the_clm_window(monkeypatch):
    """CTH segment (i, j) is CLM rows 3i..3i+2 and columns 3j..3j+2 (checked on a real slot, T6b)."""
    from awr.nowcast import satellite as sat

    clm = np.arange(3712 * 3712, dtype=float).reshape(3712, 3712) % 4
    cth = np.arange(1237 * 1237, dtype=float).reshape(1237, 1237)
    cth[1055, 650] = 9999

    def grid(path, name, coords, cache_dir=None):
        values = clm if name == "CLM" else cth
        pixels = {s: sat.AirportPixel(3167, 1952, 0.0, 0.0, 0.0) for s in coords}
        return sat.Grid(None, values, pixels, 9999.0)

    monkeypatch.setattr(sat, "read_grid", grid)
    out = sx.read_crop({"CLM": "c", "CTH": "h"}, {"LEMD": (40.0, -3.0)}, None, metadata=lambda p: {})
    assert out["clm"].shape == (1, 15, 15) and out["cth"].shape == (1, 7, 7)
    assert np.array_equal(out["clm"][0], clm[3160:3175, 1945:1960])
    assert np.isnan(out["cth"][0, 3, 3]) and out["cth"][0, 0, 0] == cth[1052, 647]
    assert out["pixel_rc"].tolist() == [[3167, 1952]]


def test_the_catalogue_times_come_from_the_listing_into_each_record(tmp_path, monkeypatch):
    pid = {"CLM": "MSG4-SEVI-MSGCLMK-0100-0100-20250101000000.000000000Z-NA",
           "CTH": "MSG4-SEVI-MSGCLTH-0100-0100-20250101000000.000000000Z-NA"}

    class Fake:
        def list_products(self, product, start, end):
            return {pid[product]: {"ingested": "2025-01-01T00:15:09Z", "sensing": "a/b"}}

        def download(self, product, product_id, dest):
            dest.write_bytes(b"x")

    monkeypatch.setattr(sx, "read_crop", lambda paths, *a, **k: {
        "clm": np.zeros((1, 15, 15), np.uint8), "products": {p: {"quality": "NOMINAL"} for p in paths}})
    work, lister = sx.store_workers(Fake, {}, tmp_path, tmp_path)
    ids = lister([datetime(2025, 1, 1, tzinfo=UTC)])
    slot = "2025-01-01T00:00:00Z"
    assert ids == {slot: pid}
    got = work(slot, ids[slot])["record"]["meta"]["products"]["CTH"]
    assert got == {"id": pid["CTH"], "ingested": "2025-01-01T00:15:09Z", "sensing": "a/b", "quality": "NOMINAL"}
