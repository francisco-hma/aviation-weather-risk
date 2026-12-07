"""Bulk extraction of MSG CLM/CTH crops (phase 8, T6b): resume, custody, lock, guards.  No network, no ecCodes."""
import hashlib
import importlib.util
import io
import json
import logging
import os
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import requests

from awr.nowcast import sat_extract as sx
from awr.nowcast import sat_pilot as sp
from awr.nowcast import sat_store, satellite

SITES = {"LEMD": (40.47, -3.56), "LEBL": (41.3, 2.08)}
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


def pid(product, slot="20250101000000", platform="MSG3"):
    kind = {"CLM": "MSGCLMK", "CTH": "MSGCLTH"}[product]
    return f"{platform}-SEVI-{kind}-0100-0100-{slot}.000000000Z-NA"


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
    assert len(rows) == 8 and all(set(r) == {"id", "slot", "status", "part"} for r in rows)
    manifest = sx.manifest_entries(tmp_path, "custody")
    assert sorted(s for e in manifest.values() for s in e["slots"]) == sorted(r["slot"] for r in rows)
    assert all(set(e) == {"part", "sha256", "size", "slots"} for e in manifest.values())
    assert not (sx.output_root(tmp_path, "custody") / ".work").exists()
    unlock(closed)
    assert sorted(sx.read_parts(tmp_path, "custody")) == [sx.iso(t) for t in sx.slots(START, END)]
    unlock(closed)
    assert all(hashlib.sha256((sx.output_root(tmp_path, "custody") / n).read_bytes()).hexdigest() == e["sha256"]
               for n, e in manifest.items())


def test_development_parts_stay_readable(tmp_path):
    start, end = datetime(2024, 1, 1, tzinfo=UTC), datetime(2024, 1, 1, 1, tzinfo=UTC)
    assert extract(tmp_path, "dev", start=start, end=end) == 0
    saved = sx.read_parts(tmp_path, "dev")
    assert len(saved) == 3 and saved[sx.iso(start)]["clm"].shape == (2, 15, 15)
    assert saved[sx.iso(start)]["airports"] == list(SITES)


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
    messages = []
    assert extract(tmp_path, log=messages.append) == 1 and "type=OSError" in messages[-1]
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

    messages = []
    codes = [extract(tmp_path, work=work, log=messages.append) for _ in range(4)]
    assert codes == [1, 1, 3, 3]  # 2 passes a run; exhausted at the sixth hard failure is never success
    assert sum(r["slot"] == sx.iso(START) for r in index_rows(tmp_path)) == sx.MAX_HARD
    assert "exhausted 1" in messages[-1] and "complete 7" in messages[-1]

    asked = []
    assert sx.reopen(tmp_path, "custody", ["exhausted", sx.iso(END)]) == 1  # a complete key is left alone
    assert extract(tmp_path, work=lambda s, i: asked.append(s) or ok_work(s, i)) == 0
    assert asked == [sx.iso(START)]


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
            return {"slot": slot, "status": "failed", "hard": False, "throttled": True, "retry_after": 5000,
                    "cause": "429"}
        return ok_work(slot, ids)

    messages, waits = [], []
    extract(tmp_path, work=work, log=messages.append, sleep=waits.append)
    assert sx.flows_allowed(tmp_path) == 1 and any("1 flujo" in m for m in messages)
    assert waits and max(waits) == sx.MAX_WAIT_S


def test_the_log_carries_no_values(tmp_path):
    messages = []
    extract(tmp_path, work=lambda s, i: {"slot": s, "status": "ok", "record": record(s, 4321)}, log=messages.append)
    assert messages and not any("4321" in m for m in messages)


def crops(paths, slot):
    return {"clm": np.zeros((2, 15, 15), np.uint8), "cth": np.zeros((2, 7, 7), np.float32),
            "pixel_rc": np.zeros((2, 2), np.int32), "products": {p: {"platform": "MSG3"} for p in paths}}


def test_process_slot_marks_what_is_missing_and_what_failed(tmp_path):
    calls = []

    def fetch(product, product_id, dest):
        calls.append(product)
        dest.write_bytes(b"x")
        return {"ingested": "2025-01-01T00:15:00Z"}

    slot = "2025-01-01T00:00:00Z"
    ids = {"CLM": pid("CLM"), "CTH": pid("CTH")}
    kw = {"fetch": fetch, "decode": crops, "workdir": tmp_path, "sleep": lambda s: None}
    assert sx.process_slot(slot, {}, **kw)["status"] == "absent" and not calls
    partial = sx.process_slot(slot, {"CLM": ids["CLM"]}, **kw)
    assert partial["status"] == "partial" and partial["record"]["meta"]["present"] == ["CLM"]
    meta = sx.process_slot(slot, ids, **kw)["record"]["meta"]
    assert meta["scan_end_est"] == "2025-01-01T00:12:30Z" and meta["catalogued"] == meta["present"] == ["CLM", "CTH"]
    assert meta["products"]["CTH"]["id"] == ids["CTH"] and meta["products"]["CTH"]["ingested"]
    assert not list(tmp_path.iterdir())  # every download is deleted

    def broken(paths, slot):
        raise ValueError("unexpected grid")

    out = sx.process_slot(slot, ids, **{**kw, "decode": broken})
    assert out["status"] == "failed" and out["hard"] and not out.get("record")
    assert out["cause"] == "stage=decode type=ValueError http=None"
    assert not list(tmp_path.iterdir())


def test_a_pair_of_two_platforms_is_never_ok(tmp_path):
    slot = "2025-01-01T00:00:00Z"
    kw = {"fetch": lambda *a: {}, "decode": crops, "workdir": tmp_path, "sleep": lambda s: None}
    mixed = sx.process_slot(slot, {"CLM": pid("CLM"), "CTH": pid("CTH", platform="MSG4")}, **kw)
    assert mixed["status"] == "failed" and "PlatformMismatch" in mixed["cause"]
    # the file itself says another platform than its id
    other = sx.process_slot(slot, {"CLM": pid("CLM", platform="MSG4"), "CTH": pid("CTH", platform="MSG4")}, **kw)
    assert other["status"] == "failed" and "PlatformMismatch" in other["cause"]


def test_the_listing_takes_a_pair_of_one_platform():
    class Fake:
        def list_products(self, product, start, end):
            ids = [pid("CLM", platform="MSG3"), pid("CLM", platform="MSG4")] if product == "CLM" else [
                pid("CTH", platform="MSG3")]
            return {i: {} for i in ids}

    catalogue = {}
    got = sx.list_slots(Fake(), [datetime(2025, 1, 1, tzinfo=UTC)], catalogue)["2025-01-01T00:00:00Z"]
    assert got == {"CLM": pid("CLM", platform="MSG3"), "CTH": pid("CTH", platform="MSG3")}
    assert catalogue[got["CLM"]]["candidates"] == 2


RC = (3167, 1952)


def fake_grids(monkeypatch, nominal="2025-01-01T00:00:00Z", numbers=None, geometry=None):
    clm = np.arange(3712 * 3712, dtype=float).reshape(3712, 3712) % 4
    cth = np.arange(1237 * 1237, dtype=float).reshape(1237, 1237)
    cth[1055, 650] = 9999

    def grid(path, name, coords, cache_dir=None):
        pixels = {s: satellite.AirportPixel(*RC, 0.0, 0.0, 0.0) for s in coords}
        return satellite.Grid(pd.Timestamp(nominal), clm if name == "CLM" else cth, pixels, 9999.0,
                              dict((geometry or sx.GRIDS)[name]), (numbers or {}).get(name, 57))

    monkeypatch.setattr(satellite, "read_grid", grid)
    return clm, cth


COORDS = {"LEMD": (40.0, -3.0)}


def crop(paths, memo=None, slot="2025-01-01T00:00:00Z"):
    return sx.read_crop(paths, COORDS, None, metadata=lambda p: {}, memo=memo, slot=slot)


def test_crop_takes_the_cth_segments_that_cover_the_clm_window(monkeypatch):
    """CTH segment (i, j) is CLM rows 3i..3i+2 and columns 3j..3j+2 (checked on a real slot, T6b)."""
    clm, cth = fake_grids(monkeypatch)
    out = crop({"CLM": "c", "CTH": "h"})
    assert out["clm"].shape == (1, 15, 15) and out["cth"].shape == (1, 7, 7)
    assert np.array_equal(out["clm"][0], clm[3160:3175, 1945:1960])
    assert np.isnan(out["cth"][0, 3, 3]) and out["cth"][0, 0, 0] == cth[1052, 647]
    assert out["pixel_rc"].tolist() == [list(RC)]


def test_a_field_of_another_time_satellite_or_grid_is_refused(monkeypatch):
    fake_grids(monkeypatch, nominal="2025-01-01T00:30:00Z")
    with pytest.raises(sx.TimeMismatch):
        crop({"CLM": "c", "CTH": "h"})
    fake_grids(monkeypatch, numbers={"CTH": 70})
    with pytest.raises(sx.PlatformMismatch):
        crop({"CLM": "c", "CTH": "h"})
    fake_grids(monkeypatch, geometry={**sx.GRIDS, "CTH": {**sx.GRIDS["CTH"], "Xp": 618000}})
    with pytest.raises(sx.GeometryMismatch):
        crop({"CLM": "c", "CTH": "h"})


def test_a_lone_cth_needs_a_verified_reference_and_is_never_saved_blank(monkeypatch, tmp_path):
    _, cth = fake_grids(monkeypatch)
    memo = {}
    with pytest.raises(sx.NoReference):
        crop({"CTH": "h"}, memo)
    crop({"CLM": "c"}, memo)
    assert crop({"CTH": "h"}, memo)["cth"][0, 0, 0] == cth[1052, 647]
    out = sx.process_slot("2025-01-01T00:00:00Z", {"CTH": pid("CTH")}, fetch=lambda *a: {}, workdir=tmp_path,
                          decode=lambda p, s: crop(p, {}, s), sleep=lambda s: None)
    assert out["status"] == "failed" and not out["hard"] and "NoReference" in out["cause"]


def test_the_catalogue_times_come_from_the_listing_and_the_reference_survives_a_restart(tmp_path, monkeypatch):
    fake_grids(monkeypatch)
    ids = {"CLM": pid("CLM"), "CTH": pid("CTH")}

    class Fake:
        def list_products(self, product, start, end):
            return {ids[product]: {"ingested": "2025-01-01T00:15:09Z", "sensing": "a/b"}}

        def download(self, product, product_id, dest):
            dest.write_bytes(b"x")

    monkeypatch.setattr(sx, "eop_metadata", lambda path: {})
    work, lister = sx.store_workers(Fake, COORDS, tmp_path / "cache", tmp_path)
    slot = "2025-01-01T00:00:00Z"
    assert lister([datetime(2025, 1, 1, tzinfo=UTC)]) == {slot: ids}
    got = work(slot, ids)["record"]["meta"]["products"]["CTH"]
    assert got == {"id": ids["CTH"], "ingested": "2025-01-01T00:15:09Z", "sensing": "a/b", "candidates": 1}
    again, _ = sx.store_workers(Fake, COORDS, tmp_path / "cache", tmp_path)
    assert again(slot, {"CTH": ids["CTH"]})["status"] == "partial"


TOKEN = "Bearer synthetic-token-0123456789 access_token=synthetic-token-0123456789"


def test_no_error_message_reaches_the_log_from_download_or_listing(tmp_path, capsys):
    def fetch(*a):
        raise RuntimeError(TOKEN)

    messages = []
    work = lambda slot, ids: sx.process_slot(slot, {"CLM": pid("CLM")}, fetch=fetch, decode=crops,  # noqa: E731
                                             workdir=sx.output_root(tmp_path, "custody"), sleep=lambda s: None)
    assert extract(tmp_path, work=work, log=messages.append) == 1

    def lister_fails(todo):
        raise RuntimeError(TOKEN) from requests.ConnectionError(TOKEN)

    assert extract(tmp_path / "b", lister=lister_fails, log=messages.append) == 1
    text = "\n".join(messages) + "".join(capsys.readouterr())
    assert "synthetic-token" not in text and "type=RuntimeError" in text and "listing failed" in text


def test_the_library_loggers_are_silenced(caplog):
    sat_store._quiet_library()
    logging.getLogger("eumdac").warning(TOKEN)
    logging.getLogger("urllib3.connectionpool").warning(TOKEN)
    assert "synthetic-token" not in caplog.text


def test_a_lost_or_truncated_part_is_extracted_again(tmp_path):
    assert extract(tmp_path) == 0
    first, second, *_ = parts(tmp_path)
    lost = [s for n, e in sx.manifest_entries(tmp_path, "custody").items()
            if n.endswith((first.name, second.name)) for s in e["slots"]]
    first.unlink()
    second.chmod(0o600)
    second.write_bytes(second.read_bytes()[:-10])
    second.chmod(0)
    asked = []
    assert extract(tmp_path, work=lambda s, i: asked.append(s) or ok_work(s, i)) == 0
    assert sorted(asked) == sorted(lost)


def test_the_blind_hash_check_sets_a_corrupt_part_aside(tmp_path):
    assert extract(tmp_path) == 0
    victim = parts(tmp_path)[0]
    data = bytearray((victim.chmod(0o600), victim.read_bytes())[1])
    data[40] ^= 1
    victim.write_bytes(bytes(data))
    victim.chmod(0)
    assert [len(found) for found in sx.verify_hashes(tmp_path, "custody")] == [1, 0]
    assert all(stat.S_IMODE(p.stat().st_mode) == 0 for p in parts(tmp_path))
    assert len(sx.coverage(tmp_path, "custody", sx.slots(START, END))["pending"]) == 3


def test_the_part_is_durable_before_its_slots_are_published(tmp_path, monkeypatch):
    events = []
    real_dir, real_lines = sx._fsync_dir, sx._append_lines
    monkeypatch.setattr(sx, "_fsync_dir", lambda p: events.append(("dir", p.name)) or real_dir(p))
    monkeypatch.setattr(sx, "_append_lines",
                        lambda p, rows: events.append(("rows", p.parent.parent.name)) or real_lines(p, rows))
    assert extract(tmp_path, end=datetime(2025, 3, 31, 22, 0, tzinfo=UTC)) == 0
    order = [e for e in events if e[1] in ("2025-03", "manifest", "index") and e != ("dir", "custody")]
    assert order.index(("dir", "2025-03")) < order.index(("rows", "manifest")) < order.index(("rows", "index"))


class Reply:
    def __init__(self, status):
        self.status_code, self.headers = status, {"Retry-After": "30"}

    def json(self):
        raise ValueError


def test_the_first_429_surfaces_and_the_budget_bounds_requests(monkeypatch):
    calls, hits = [], []
    monkeypatch.setattr(requests.Session, "request", lambda self, m, u, **kw: calls.append(kw["timeout"]) or Reply(429))
    sat_store._guard_transport(20)
    with sat_store.on_throttle(hits.append), pytest.raises(sat_store.Throttled) as raised:
        requests.Session().request("GET", "https://example.invalid")
    assert hits == [30] and raised.value.retry_after == 30 and calls == [20]
    clock = [100.0]
    monkeypatch.setattr(sat_store.time, "monotonic", lambda: clock[0])
    with sat_store.budget(5):
        with pytest.raises(sat_store.Throttled):
            requests.Session().request("GET", "https://example.invalid")
        assert calls[-1] == 5
        clock[0] += 6
        with pytest.raises(sat_store.DeadlineExceeded):
            requests.Session().request("GET", "https://example.invalid")
    assert len(calls) == 2 and sat_store.remaining() == float("inf")
    assert sat_store._adapter(3, 0.3).max_retries.respect_retry_after_header is False


def test_a_throttled_slot_is_not_retried_inside(tmp_path):
    calls = []

    def fetch(*a):
        calls.append(1)
        raise sat_store.Throttled(30)

    out = sx.process_slot("2025-01-01T00:00:00Z", {"CLM": pid("CLM")}, fetch=fetch, decode=crops, workdir=tmp_path)
    assert calls == [1] and out["throttled"] and out["retry_after"] == 30 and not out["hard"]


def test_sigterm_during_the_hash_leaves_the_part_closed(tmp_path, monkeypatch):
    assert extract(tmp_path) == 0
    real = Path.read_bytes
    opened = []

    def interrupted(self):
        if self.suffix == ".npz":
            opened.append(stat.S_IMODE(self.stat().st_mode))
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(0.2)
        return real(self)

    before = signal.getsignal(signal.SIGTERM)
    monkeypatch.setattr(Path, "read_bytes", interrupted)
    with pytest.raises(sx.Terminated):
        sx.verify_hashes(tmp_path, "custody")
    assert opened == [0o400] and all(stat.S_IMODE(p.stat().st_mode) == 0 for p in parts(tmp_path))
    assert signal.getsignal(signal.SIGTERM) == before
    messages = []
    assert extract(tmp_path, log=messages.append) == 130 and "verifying" in messages[-1]


def test_every_start_closes_what_was_left_open(tmp_path):
    assert extract(tmp_path) == 0
    left = parts(tmp_path)[0]
    left.chmod(0o400)  # a power cut in the middle of a verification
    seen = []
    assert extract(tmp_path, log=seen.append, resources=lambda p: seen.append(stat.S_IMODE(left.stat().st_mode))
                   or (1e12, 1e12)) == 0
    assert stat.S_IMODE(left.stat().st_mode) == 0 and "closed 1 custody parts found open" in seen[0]


def test_the_checkpoint_refuses_other_airports(tmp_path):
    assert extract(tmp_path) == 0
    messages = []
    assert sx.run("custody", tmp_path, {"LEMD": (40.47, -3.56)}, ok_work, lister=lister, start=START, end=END,
                  log=messages.append) == 1
    assert "type=ValueError" in messages[-1]


def test_a_missing_satellite_number_or_another_orientation_is_refused(monkeypatch):
    fake_grids(monkeypatch, numbers={"CLM": None, "CTH": None})
    with pytest.raises(sx.PlatformMismatch):
        crop({"CLM": "c", "CTH": "h"})
    for key in ("latitudeOfSubSatellitePoint", "orientationOfTheGrid"):
        fake_grids(monkeypatch, geometry={**sx.GRIDS, "CLM": {**sx.GRIDS["CLM"], key: 1}})
        with pytest.raises(sx.GeometryMismatch):
            crop({"CLM": "c", "CTH": "h"})


class Trickle:
    """A local server that answers and then sends one byte at a time for ever (or never ends its headers)."""

    def __init__(self, headers_end=True):
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.listener.getsockname()[1]}/"
        self.closed = threading.Event()
        self.head = b"HTTP/1.1 200 OK\r\nContent-Length: 1000000\r\n" + (b"\r\n" if headers_end else b"X-Slow: ")
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            client.recv(65536)
            try:
                client.sendall(self.head)
                while True:
                    client.sendall(b"a")
                    time.sleep(0.02)  # far inside any socket timeout
            except OSError:
                self.closed.set()
            finally:
                client.close()


def fake_store(url, opened):
    class Product:
        @contextmanager
        def open(self):
            with requests.get(url, stream=True, timeout=20) as response:
                opened.append(response)
                yield response.raw

    store = object.__new__(sat_store.Store)
    store.datastore = type("D", (), {"get_product": lambda *a: Product()})()
    return store


@pytest.mark.parametrize("headers_end", [True, False])
def test_a_trickling_request_is_closed_at_the_deadline_and_nothing_stays_running(tmp_path, headers_end):
    server = Trickle(headers_end)
    sat_store._guard_transport(20)
    alive = threading.active_count()
    for _ in range(3):
        server.closed.clear()
        started = time.monotonic()
        with sat_store.budget(0.5), pytest.raises(sat_store.DeadlineExceeded):
            fake_store(server.url, []).download("CLM", "id", tmp_path / "x.zip")
        assert time.monotonic() - started < 3
        assert server.closed.wait(2)  # the server sees the connection gone: the stream is really over
        assert threading.active_count() <= alive
        (tmp_path / "x.zip").unlink(missing_ok=True)
    server.listener.close()


class Paced:
    """A local server that sends ``chunks`` of a body with ``gap`` seconds between them, and falls silent after
    ``stop_after``.  It counts the connections it accepts."""

    def __init__(self, chunks=1, gap=0.0, stop_after=None):
        self.chunks, self.gap, self.stop_after, self.accepted = chunks, gap, stop_after, 0
        self.done = threading.Event()
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.listener.getsockname()[1]}/"
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                client, _ = self.listener.accept()
            except OSError:
                return
            self.accepted += 1
            threading.Thread(target=self.answer, args=(client,), daemon=True).start()

    def answer(self, client):
        with client, suppress(OSError):
            client.recv(65536)
            client.sendall(b"HTTP/1.1 200 OK\r\nContent-Disposition: attachment; filename=\"x.zip\"\r\n"
                           b"Content-Length: %d\r\nConnection: close\r\n\r\n" % (1000 * self.chunks))
            for k in range(self.chunks):
                if k == self.stop_after:
                    self.done.wait(10)
                    return
                time.sleep(self.gap)
                client.sendall(b"a" * 1000)

    def close(self):
        self.done.set()
        self.listener.close()


def untimed_store(url):
    """As eumdac: the download request names no timeout, so the guard decides it."""
    class Product:
        @contextmanager
        def open(self):
            with requests.get(url, stream=True) as response:
                response.raise_for_status()
                yield response.raw

    store = object.__new__(sat_store.Store)
    store.datastore = type("D", (), {"get_product": lambda *a: Product()})()
    return store


def test_only_a_download_has_the_short_silence_limit(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(requests.Session, "request",
                        lambda self, m, u, **kw: calls.append(kw["timeout"]) or Reply(200))
    sat_store._guard_transport(60)

    class Product:
        @contextmanager
        def open(self):
            requests.Session().request("GET", "https://example.invalid")
            requests.Session().request("POST", "https://example.invalid", timeout=30)  # a token renewal keeps its own
            yield io.BytesIO(b"zip")

    store = object.__new__(sat_store.Store)
    store.datastore = type("D", (), {"get_product": lambda *a: Product()})()
    monkeypatch.setattr(store, "_list_products",
                        lambda *a: requests.Session().request("GET", "https://example.invalid"))
    assert store.download("CLM", "id", tmp_path / "x.zip") == 3
    store.list_products("CLM", START, END)
    requests.Session().request("GET", "https://example.invalid")
    assert calls == [20, 30, 60, 60]  # the listing, and what comes after a download, are as before
    assert (sat_store.DOWNLOAD_WALL_S, sat_store.LISTING_WALL_S, sx.SLOT_BUDGET_S) == (90, 300, 180)


def test_a_silent_download_is_cut_and_one_that_keeps_sending_is_not(tmp_path, monkeypatch):
    monkeypatch.setattr(sat_store, "DOWNLOAD_SILENCE_S", 0.5)
    sat_store._guard_transport(20)
    slow = Paced(chunks=12, gap=0.15)  # 1.8 s in all, far more than the limit on silence
    started = time.monotonic()
    assert untimed_store(slow.url).download("CLM", "id", tmp_path / "slow.zip") == 12000
    assert time.monotonic() - started > 1.5
    slow.close()
    stuck = Paced(chunks=4, stop_after=2)
    started = time.monotonic()
    with pytest.raises(Exception, match="timed out"):
        untimed_store(stuck.url).download("CLM", "id", tmp_path / "stuck.zip")
    assert time.monotonic() - started < 3
    stuck.close()


def test_eumdac_opens_one_connection_for_a_file(tmp_path, monkeypatch):
    """The ceiling of 15 parallel connections is counted as one per flow: so it has to be."""
    eumdac = pytest.importorskip("eumdac")
    server = Paced(chunks=3)
    sat_store._guard_transport(20)
    datastore = object.__new__(eumdac.DataStore)
    datastore.urls = type("U", (), {"get": lambda *a, **k: server.url})()
    datastore.token = type("T", (), {"auth": None})()
    store = object.__new__(sat_store.Store)
    store.datastore = datastore
    assert store.download("CLM", "id", tmp_path / "x.zip") == 3000
    assert server.accepted == 1
    server.close()


def test_the_extraction_runs_the_flows_asked_for_and_one_after_a_429(tmp_path):
    lock, running, peak = threading.Lock(), [0], []

    def work(slot, ids):
        with lock:
            running[0] += 1
            peak.append(running[0])
        time.sleep(0.1)
        with lock:
            running[0] -= 1
        return ok_work(slot, ids)

    assert extract(tmp_path / "three", work=work, flows=3) == 0 and max(peak) == 3
    peak.clear()
    assert extract(tmp_path / "default", work=work) == 0 and max(peak) == 2
    peak.clear()
    state = sx.state_root(tmp_path / "throttled")
    state.mkdir(parents=True)
    (state / "flows").write_text("1")
    assert extract(tmp_path / "throttled", work=work, flows=3) == 0 and max(peak) == 1


def throttle(retry_after):
    """What the transport guard does on a 429."""
    for callback in list(sat_store._ON_THROTTLE):
        callback(retry_after)


def test_a_429_takes_one_flow_away_once_however_many_flows_receive_it(tmp_path, monkeypatch):
    clock, messages = [1000.0], []
    monkeypatch.setattr(sx.time, "monotonic", lambda: clock[0])
    sx.state_root(tmp_path).mkdir(parents=True)
    backoff = sx.StepDown(tmp_path, 4, threading.Event(), messages.append)
    for expected in (3, 2, 1, 1):
        for _ in range(4):  # the other flows in flight get theirs too
            backoff.throttled(None)
        assert sx.flows_allowed(tmp_path, 4) == expected
        clock[0] += 59
        backoff.throttled(None)  # still inside the pause: the same episode, which it prolongs
        assert sx.flows_allowed(tmp_path, 4) == expected
        clock[0] += 61
    assert [m.split()[-2] for m in messages] == ["3", "2", "1", "1"]


def test_with_step_down_no_slot_starts_before_the_retry_after_and_one_flow_less_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(sx, "MIN_HOLD_S", 0)
    end = datetime(2025, 3, 1, 11, 30, tzinfo=UTC)  # 24 slots of one month
    start = datetime(2025, 3, 1, tzinfo=UTC)
    lock, running, begun, hit = threading.Lock(), [0], [], []
    together = threading.Barrier(4, timeout=5)

    def work(slot, ids):
        with lock:
            running[0] += 1
            begun.append((time.monotonic(), running[0]))
            number = len(begun)
        try:
            if number <= 4:
                together.wait()  # four flows in flight
            if number == 1:
                hit.append(time.monotonic())
                throttle(0.6)
                return {"slot": slot, "status": "failed", "hard": False, "throttled": True, "retry_after": 0.6,
                        "cause": "429"}
            time.sleep(0.1)
            return ok_work(slot, ids)
        finally:
            with lock:
                running[0] -= 1

    waits = []
    assert extract(tmp_path, work=work, start=start, end=end, flows=4, step_down=True, sleep=waits.append) == 0
    assert not waits  # the pause is the gate's: results that arrive together do not stack one each
    assert max(n for _, n in begun[:4]) == 4
    later = begun[4:]
    assert min(t for t, _ in later) - hit[0] >= 0.55 and max(n for _, n in later) == 3
    assert sx.flows_allowed(tmp_path, 4) == 3


def test_a_stop_during_the_pause_ends_the_run_without_starting_what_waited(tmp_path):
    stop, begun = threading.Event(), []

    def work(slot, ids):
        begun.append(slot)
        throttle(500)
        threading.Timer(0.3, stop.set).start()
        return {"slot": slot, "status": "failed", "hard": False, "throttled": True, "retry_after": 500, "cause": "429"}

    started = time.monotonic()
    assert extract(tmp_path, work=work, flows=1, step_down=True, stop=stop) == 130
    assert time.monotonic() - started < 10 and len(begun) == 1 and not parts(tmp_path)


def test_the_lock_protects_the_closing_of_parts(tmp_path, capsys):
    assert extract(tmp_path) == 0
    part = parts(tmp_path)[0]
    part.chmod(0o400)  # another process is hashing it
    spec = importlib.util.spec_from_file_location(
        "sat_extract_cli", Path(__file__).resolve().parent.parent / "scripts" / "phase8_sat_extract.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    args = ["--data-dir", str(tmp_path), "--set", "custody", "--verify"]
    with sp.exclusive(sx.state_root(tmp_path)) as alone:
        assert alone and extract(tmp_path) == 2 and cli.main(args) == 2
        assert stat.S_IMODE(part.stat().st_mode) == 0o400
    assert cli.main(args) == 0 and stat.S_IMODE(part.stat().st_mode) == 0
    assert "closed 1 custody parts" in capsys.readouterr().out


def test_parts_without_a_descriptor_are_never_attributed(tmp_path):
    assert extract(tmp_path) == 0
    before = [p.name for p in parts(tmp_path)]
    sx.checkpoint_path(tmp_path, "custody").unlink()  # as left by a code that wrote none
    asked, messages = [], []
    assert extract(tmp_path, work=lambda s, i: asked.append(s) or ok_work(s, i), log=messages.append) == 0
    assert len(asked) == 8 and any("without a descriptor" in m for m in messages)
    aside = sorted(p.name for p in sx.output_root(tmp_path, "custody").glob("*/*.unbound"))
    assert aside == sorted(f"{n}.unbound" for n in before)
    assert all(stat.S_IMODE(p.stat().st_mode) == 0 for p in sx.output_root(tmp_path, "custody").glob("*/*.unbound"))
    assert not set(before) & {p.name for p in parts(tmp_path)}


@pytest.mark.parametrize("harm", ["gone", "shorter"])
def test_a_part_lost_between_the_coverage_and_the_hash_is_not_reconciled(tmp_path, monkeypatch, harm):
    real = sx.verify_hashes

    def harmed(data_dir, set_name, expected):
        victim = parts(tmp_path)[0]
        if harm == "gone":
            victim.unlink()
        else:
            victim.chmod(0o600)
            victim.write_bytes(victim.read_bytes()[:-1])
            victim.chmod(0)
        return real(data_dir, set_name, expected)

    monkeypatch.setattr(sx, "verify_hashes", harmed)
    messages = []
    assert extract(tmp_path, log=messages.append) == 1 and "due again" in messages[-1]


def test_same_size_corruption_never_ends_as_reconciled(tmp_path):
    assert extract(tmp_path) == 0
    victim = parts(tmp_path)[0]
    victim.chmod(0o600)
    data = bytearray(victim.read_bytes())
    data[40] ^= 1
    victim.write_bytes(bytes(data))
    victim.chmod(0)
    messages, asked = [], []
    assert extract(tmp_path, work=lambda s, i: pytest.fail("size alone says it is there"), log=messages.append) == 1
    assert "SHA-256" in messages[-1]
    assert extract(tmp_path, work=lambda s, i: asked.append(s) or ok_work(s, i), log=messages.append) == 0
    assert len(asked) == 3 and "reconciled" in messages[-1]


def load_cli():
    spec = importlib.util.spec_from_file_location(
        "sat_extract_cli", Path(__file__).resolve().parent.parent / "scripts" / "phase8_sat_extract.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    return cli


def test_an_unreadable_part_is_excluded_and_verify_does_not_report_success(tmp_path, monkeypatch, capsys):
    assert extract(tmp_path) == 0
    victim = parts(tmp_path)[0]
    slots_of = sx.manifest_entries(tmp_path, "custody")[f"{victim.parent.name}/{victim.name}"]["slots"]
    real = Path.read_bytes

    def failing(self):
        if self.name == victim.name:
            raise OSError(5, "Input/output error")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", failing)
    args = ["--data-dir", str(tmp_path), "--set", "custody", "--verify"]
    assert load_cli().main(args) == 1
    assert "could not be read" in capsys.readouterr().out
    assert victim.exists() and stat.S_IMODE(victim.stat().st_mode) == 0  # closed again, never renamed blindly
    assert sorted(sx.coverage(tmp_path, "custody", sx.slots(START, END))["pending"]) == sorted(slots_of)
    assert load_cli().main(args) == 0  # it no longer counts, so it is not read again
    monkeypatch.setattr(Path, "read_bytes", real)
    asked = []
    assert extract(tmp_path, work=lambda s, i: asked.append(s) or ok_work(s, i)) == 0
    assert sorted(asked) == sorted(slots_of)


def test_an_io_error_during_the_final_hash_is_not_reconciled(tmp_path, monkeypatch):
    assert extract(tmp_path) == 0
    real = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(OSError(5, "EIO"))
                        if self.suffix == ".npz" else real(self))
    messages = []
    assert extract(tmp_path, work=lambda s, i: pytest.fail("nothing is due yet"), log=messages.append) == 1
    assert any("could not be read" in m for m in messages)
    assert sx.valid_parts(tmp_path, "custody") == set()


@pytest.fixture
def slow_dns(monkeypatch):
    """Name resolution that blocks, as a stuck resolver does, before any socket exists."""
    calls = []

    def resolve(seconds):
        def getaddrinfo(host, *args, **kwargs):
            calls.append(time.monotonic())
            if host != "127.0.0.1":  # a number needs no resolver
                time.sleep(seconds)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 9))]
        monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
        return calls

    return resolve


def test_a_resolution_past_the_limit_but_inside_the_grace_ends_cooperatively(monkeypatch, slow_dns):
    hung, connects = [], []
    monkeypatch.setattr(sat_store, "_hung", lambda: hung.append(1))
    monkeypatch.setattr(socket.socket, "connect", lambda self, sa: connects.append(sa))
    slow_dns(0.3)
    alive = threading.active_count()
    started = time.monotonic()
    with pytest.raises(sat_store.DeadlineExceeded), sat_store.wall_clock(0.05):
        requests.get("http://example.invalid/", timeout=20)
    assert 0.3 <= time.monotonic() - started < 0.8
    assert not hung and not connects  # nothing starts after the limit
    assert threading.active_count() <= alive


def test_a_resolution_stuck_past_the_grace_ends_the_process_at_the_bound(monkeypatch, slow_dns):
    hung = []
    monkeypatch.setattr(sat_store, "HANG_GRACE_S", 0.2)
    monkeypatch.setattr(sat_store, "_hung", lambda: hung.append(time.monotonic()))
    slow_dns(1.0)
    alive = threading.active_count()
    started = time.monotonic()
    with pytest.raises(sat_store.DeadlineExceeded), sat_store.wall_clock(0.05):
        requests.get("http://example.invalid/", timeout=20)
    assert len(hung) == 1 and 0.25 - 0.05 <= hung[0] - started < 0.25 + 0.3  # limit + grace, not the resolver's time
    assert threading.active_count() <= alive


def test_the_hang_exit_is_the_temporary_failure_code(monkeypatch):
    exits = []
    monkeypatch.setattr(sat_store.os, "_exit", exits.append)
    monkeypatch.setattr(sat_store.os, "write", lambda fd, data: len(data))
    sat_store._hung()
    assert exits == [75] and sat_store.HANG_GRACE_S == 30


def test_a_full_stderr_pipe_does_not_keep_a_hung_process_alive(tmp_path):
    """The real exit path, in a child whose stderr is a pipe nobody reads and that is already full."""
    code = """
import os, socket, time
import requests
from awr.nowcast import sat_store
os.set_blocking(2, False)
try:
    while True:
        os.write(2, b"x" * 4096)
except BlockingIOError:
    pass
os.set_blocking(2, True)  # as a log reader that stopped draining leaves it
socket.getaddrinfo = lambda *a, **k: time.sleep(60)
sat_store.HANG_GRACE_S = 0.1
with sat_store.wall_clock(0.05):
    requests.get("http://example.invalid/", timeout=20)
"""
    child = subprocess.Popen([sys.executable, "-c", code], stderr=subprocess.PIPE, stdout=subprocess.DEVNULL,
                             cwd=Path(__file__).resolve().parent.parent)
    try:
        assert child.wait(timeout=20) == sat_store.HUNG_EXIT
    finally:
        child.kill()
        child.stderr.close()
