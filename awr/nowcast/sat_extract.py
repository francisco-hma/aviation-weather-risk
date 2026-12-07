"""Bulk extraction of the MSG CLM/CTH crops of the 12 airports (phase 8, T6b).

No feature is computed here.  Per slot (HH:00 and HH:30) and airport the raw crop is kept: CLM classes in 15x15 pixels
centred on the airport pixel (255 = no value) and the 7x7 CTH segments centred on the segment of that pixel (m, NaN =
no value).  CTH segment (i, j) is CLM rows 3i..3i+2 and columns 3j..3j+2 in stored order; this was checked on a real
slot, and it is not what ecCodes navigation of the CTH grid says (one segment off), so CTH is never navigated.  The
products carry no quality value per segment; the quality status of the whole product is in the metadata.

Layout under ``$AWR_DATA_DIR/phase8``: ``custody/sat/YYYY-MM/part-*.npz`` (2025 on, mode 000 once written) or
``dev/sat/...`` (to 2024), and ``sat_extract/index/<set>/YYYY-MM.jsonl`` with only slot keys and state, which is all
that resuming reads.  A slot is entered as done only after its part is on disk, so a part may repeat a slot after a
crash: ``read_parts`` keeps the last one.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import numpy as np

from awr.nowcast import satellite
from awr.nowcast.sat_latency import MIN_FREE_BYTES, SCAN, iso, parse
from awr.nowcast.sat_pilot import FLOWS, exclusive, run_batch, with_retries

PRODUCTS = ("CLM", "CTH")
CLM_RADIUS, CTH_RADIUS, NO_CLASS = 7, 3, 255
SHARD = 48
MIN_RAM_BYTES = 1.5e9
MAX_HARD, MAX_FAILED = 6, 30  # a slot is given up after this many bad-file failures, or failures of any kind
BREAKER = 6  # consecutive failures before pausing
_HALF = timedelta(minutes=30)
SETS = {"dev": (datetime(2020, 10, 15, tzinfo=UTC), datetime(2024, 12, 31, 23, 30, tzinfo=UTC)),
        "custody": (datetime(2025, 1, 1, tzinfo=UTC), datetime(2026, 11, 30, 23, 30, tzinfo=UTC))}
_EOP_TAGS = {"platform": r"<eop:Platform>\s*<eop:shortName>", "quality": "<eop:productQualityStatus>",
             "timeliness": "<eop:timeliness>", "processing_date": "<eop:processingDate>",
             "method_version": "<eop:methodVersion>", "processor_version": "<eop:processorVersion>",
             "version": "<eop:version>"}


def window(set_name: str, start: datetime | None = None, end: datetime | None = None) -> tuple[datetime, datetime]:
    """The period of a set, or a part of it.  Nothing of 2025 on can be written to the development side."""
    first, last = SETS[set_name]
    start, end = start or first, end or last
    if not first <= start <= end <= last:
        raise ValueError(f"{set_name}: the period must lie in {iso(first)} .. {iso(last)}")
    return start, end


def slots(start: datetime, end: datetime) -> list[datetime]:
    """Nominal HH:00 and HH:30 in [start, end]."""
    step = _HALF.total_seconds()
    t = datetime.fromtimestamp(-(-start.timestamp() // step) * step, UTC)
    out = []
    while t <= end:
        out.append(t)
        t += _HALF
    return out


def parse_nominal(product_id: str) -> datetime:
    found = re.search(r"-(\d{14})\.\d+Z-", product_id)
    if not found:
        raise ValueError(f"no nominal time in product id {product_id!r}")
    return datetime.strptime(found[1], "%Y%m%d%H%M%S").replace(tzinfo=UTC)


def list_slots(store, wanted: list[datetime], catalogue: dict | None = None) -> dict[str, dict[str, str]]:
    """Product ids of the wanted slots: one paged search per product.  ``catalogue`` receives the times of each id."""
    keys = {iso(t) for t in wanted}
    out: dict[str, dict[str, str]] = {}
    for product in PRODUCTS:
        found = store.list_products(product, min(wanted), max(wanted))
        if catalogue is not None:
            catalogue.update(found)
        for pid in sorted(found):  # the last id wins a repeat
            key = iso(parse_nominal(pid))
            if key in keys:
                out.setdefault(key, {})[product] = pid
    return out


def eop_metadata(path: Path) -> dict:
    with ZipFile(path) as archive:
        if "EOPMetadata.xml" not in archive.namelist():
            return {}
        text = archive.read("EOPMetadata.xml").decode("utf-8", "replace")
    found = {name: re.search(tag + r"([^<]*)<", text) for name, tag in _EOP_TAGS.items()}
    return {name: m[1] for name, m in found.items() if m}


def read_crop(paths: dict, coords: dict[str, tuple[float, float]], cache_dir: Path | None,
              metadata: Callable = eop_metadata, memo: dict | None = None) -> dict:
    """The crops of one slot from the downloaded products.  ``memo`` keeps the airport pixels of the last CLM, so that
    a slot with only CTH can still be cropped (the 0 degree grid is fixed)."""
    sites = list(coords)
    clm = np.full((len(sites), 2 * CLM_RADIUS + 1, 2 * CLM_RADIUS + 1), NO_CLASS, np.uint8)
    cth = np.full((len(sites), 2 * CTH_RADIUS + 1, 2 * CTH_RADIUS + 1), np.nan, np.float32)
    memo = {} if memo is None else memo
    if "CLM" in paths:
        grid = satellite.read_grid(paths["CLM"], "CLM", coords, cache_dir)
        if grid.values.shape != (3712, 3712):
            raise ValueError("CLM: unexpected grid shape")
        memo["rc"] = np.array([[grid.pixels[s].row, grid.pixels[s].col] for s in sites], np.int32)
        for k, (row, col) in enumerate(memo["rc"]):
            values = satellite.crop(grid.values, row, col, CLM_RADIUS, grid.missing)
            clm[k] = np.where(np.isin(values, (0, 1, 2, 3)), values, NO_CLASS)
        del grid
    rc = memo.get("rc")
    if "CTH" in paths and rc is not None:
        grid = satellite.read_grid(paths["CTH"], "CTH", {}, None)
        if grid.values.shape != (1237, 1237):
            raise ValueError("CTH: unexpected grid shape")
        for k, (row, col) in enumerate(rc):
            cth[k] = satellite.crop(grid.values, row // 3, col // 3, CTH_RADIUS, grid.missing)
    return {"clm": clm, "cth": cth, "pixel_rc": np.full((len(sites), 2), -1, np.int32) if rc is None else rc,
            "products": {name: metadata(path) for name, path in paths.items()}}


def is_throttled(error: Exception) -> bool:
    status = getattr(getattr(error, "response", None), "status_code", None)
    status = status or (getattr(error, "extra_info", None) or {}).get("status")
    return status == 429 or "Too Many Requests" in str(error)


def is_hard(error: Exception) -> bool:
    """A bad file, as opposed to the network or the service."""
    import requests

    if isinstance(error, requests.RequestException):
        return False
    return isinstance(error, (ValueError, KeyError, BadZipFile)) or type(error).__module__.startswith("gribapi")


def process_slot(slot: str, ids: dict[str, str], *, fetch: Callable, decode: Callable, workdir: Path,
                 sleep: Callable[[float], None] = time.sleep) -> dict:
    """Download, crop and delete one slot.  ``fetch(product, id, dest)`` returns the catalogue times."""
    if not ids:
        return {"slot": slot, "status": "absent"}

    def attempt():
        with tempfile.TemporaryDirectory(dir=workdir) as tmp:
            paths, info = {}, {}
            for name in PRODUCTS:
                if name in ids:
                    paths[name] = Path(tmp) / f"{name}.zip"
                    info[name] = fetch(name, ids[name], paths[name])
            return decode(paths), info

    try:
        (out, info), _ = with_retries(attempt, sleep=sleep)
    except Exception as e:  # noqa: BLE001 - recorded and retried by a later pass
        return {"slot": slot, "status": "failed", "hard": is_hard(e), "throttled": is_throttled(e),
                "cause": f"{type(e).__name__}: {e}"[:200]}
    present = [name for name in PRODUCTS if name in ids]
    metadata = out.pop("products")
    products = {n: {"id": ids[n], **info[n], **metadata.get(n, {})} for n in present}
    meta = {"slot": slot, "scan_end_est": iso(parse(slot) + SCAN), "present": present, "products": products}
    return {"slot": slot, "status": "ok" if len(present) == len(PRODUCTS) else "partial",
            "record": {**out, "meta": meta}}


def store_workers(make_store: Callable, coords: dict, cache_dir: Path, workdir: Path) -> tuple[Callable, Callable]:
    """``(work, lister)`` of ``run`` against the Data Store: one connection per thread (dropped after an error) and one
    GRIB decoding at a time."""
    local, decoding, memo, catalogue = threading.local(), threading.Lock(), {}, {}

    def call(method, *args):
        if getattr(local, "store", None) is None:
            local.store = make_store()
        try:
            return method(local.store, *args)
        except Exception:
            local.store = None
            raise

    def decode(paths):
        with decoding:
            return read_crop(paths, coords, cache_dir, memo=memo)

    def fetch(product, product_id, dest):
        call(lambda store: store.download(product, product_id, dest))
        return catalogue.get(product_id, {})

    def work(slot, ids):
        return process_slot(slot, ids, fetch=fetch, decode=decode, workdir=workdir)

    return work, lambda wanted: call(list_slots, wanted, catalogue)


def output_root(data_dir: Path, set_name: str) -> Path:
    return Path(data_dir) / "phase8" / ("custody" if set_name == "custody" else "dev") / "sat"


def state_root(data_dir: Path) -> Path:
    return Path(data_dir) / "phase8" / "sat_extract"


def index_root(data_dir: Path, set_name: str) -> Path:
    return state_root(data_dir) / "index" / set_name


def flows_allowed(data_dir: Path) -> int:
    path = state_root(data_dir) / "flows"
    return 1 if path.exists() and path.read_text().strip() == "1" else FLOWS


def read_index(path: Path) -> dict[str, Counter]:
    """State counts per slot.  A line torn by a power cut is ignored."""
    out: dict[str, Counter] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            try:
                row = json.loads(line)
                out.setdefault(row["slot"], Counter())[row["status"]] += 1
            except (ValueError, KeyError):
                continue
    return out


def append_index(path: Path, rows: list[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    torn = path.exists() and path.stat().st_size and not path.read_bytes().endswith(b"\n")
    with open(path, "a") as fh:
        fh.write(("\n" if torn else "") + "".join(json.dumps({"slot": s, "status": st}) + "\n" for s, st in rows))
        fh.flush()
        os.fsync(fh.fileno())


def given_up(seen: Counter) -> bool:
    return seen["failed_hard"] >= MAX_HARD or seen["failed_hard"] + seen["failed"] >= MAX_FAILED


def is_done(seen: Counter) -> bool:
    """Extracted; or not in the catalogue (whole or half) in two passes; or given up."""
    return bool(seen["ok"]) or seen["absent"] + seen["partial"] >= 2 or given_up(seen)


def write_part(folder: Path, records: list[dict], airports: list[str], closed: bool) -> Path:
    folder.mkdir(mode=0o700 if closed else 0o755, parents=True, exist_ok=True)
    first = records[0]["meta"]["slot"].replace("-", "").replace(":", "")
    path = folder / f"part-{first}-{time.time_ns()}.npz"
    tmp = folder / f".{path.name}.tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if closed else 0o644), "wb") as fh:
        np.savez_compressed(
            fh, airports=np.array(airports), meta=np.array([json.dumps(r["meta"]) for r in records]),
            **{key: np.stack([r[key] for r in records]) for key in ("clm", "cth", "pixel_rc")})
        fh.flush()
        os.fsync(fh.fileno())
    if closed:
        os.chmod(tmp, 0)
    os.replace(tmp, path)
    return path


def read_parts(root: Path) -> dict[str, dict]:
    """``{slot: record}`` of every part under ``root``; of a repeated slot, the one written last.  Custody parts have
    mode 000 and can only be read after whoever may open them has unlocked them."""
    out: dict[str, dict] = {}
    for path in sorted(Path(root).glob("*/part-*.npz"), key=lambda p: int(p.stem.rsplit("-", 1)[1])):
        with np.load(path) as part:
            arrays = {key: part[key] for key in ("clm", "cth", "pixel_rc")}
            airports = part["airports"].tolist()
            for i, text in enumerate(part["meta"].tolist()):
                meta = json.loads(text)
                out[meta["slot"]] = {"airports": airports, "meta": meta, **{k: v[i] for k, v in arrays.items()}}
    return out


def _resources(path: Path) -> tuple[float, float]:
    try:
        import psutil
    except ImportError:
        return shutil.disk_usage(path).free, float("inf")
    return shutil.disk_usage(path).free, psutil.virtual_memory().available


def run(set_name: str, data_dir: Path, airports: list[str], work: Callable[[str, dict], dict], *,
        lister: Callable, start: datetime | None = None, end: datetime | None = None, flows: int = FLOWS,
        shard: int = SHARD, stop: threading.Event | None = None, sleep: Callable[[float], None] | None = None,
        resources: Callable = _resources, log: Callable[[str], None] = print,
        beat: Callable[[], None] = lambda: None) -> int:
    """Extract every pending slot, month by month, in two passes.  0: nothing left; 1: some failed and are due again;
    2: another extraction holds the lock; 130: stopped."""
    start, end = window(set_name, start, end)
    stop = stop or threading.Event()
    sleep = sleep or stop.wait
    with exclusive(state_root(data_dir)) as alone:
        if not alone:
            log("another extraction holds the lock: not started")
            return 2
        out = output_root(data_dir, set_name)
        closed = set_name == "custody"
        for folder in (out.parent, out):
            folder.mkdir(mode=0o700 if closed else 0o755, parents=True, exist_ok=True)
        for leftover in out.glob("*/.*.tmp"):  # a part half written by a killed run
            leftover.unlink()
        workdir = out / ".work"
        shutil.rmtree(workdir, ignore_errors=True)
        workdir.mkdir(mode=0o700)
        try:
            months: dict[str, list[datetime]] = {}
            for t in slots(start, end):
                months.setdefault(f"{t:%Y-%m}", []).append(t)
            index = index_root(data_dir, set_name)
            _passes(set_name, data_dir, airports, work, months, index, out, closed, lister=lister, flows=flows,
                    shard=shard, stop=stop, sleep=sleep, resources=resources, log=log, beat=beat)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        if stop.is_set():
            log("stopped; run again to resume")
            return 130
        left = lost = 0
        for month, wanted in months.items():
            seen = read_index(index / f"{month}.jsonl")
            left += sum(not is_done(seen.get(iso(t), Counter())) for t in wanted)
            lost += sum(given_up(seen.get(iso(t), Counter())) and not seen[iso(t)]["ok"]
                        for t in wanted if iso(t) in seen)
        log(f"{set_name}: end of run; pending {left}, given up {lost}")
        return 1 if left else 0


def _passes(set_name, data_dir, airports, work, months, index, out, closed, *, lister, flows, shard, stop, sleep,
            resources, log, beat) -> None:
    flows = min(flows, flows_allowed(data_dir))
    serial = threading.Lock()
    total = sum(map(len, months.values()))
    done = {k for m, wanted in months.items() for k, seen in read_index(index / f"{m}.jsonl").items() if is_done(seen)}
    started, before, failures, streak = time.monotonic(), len(done), 0, 0

    def one(task):
        slot, ids = task
        if flows_allowed(data_dir) == 1:
            with serial:
                return work(slot, ids)
        return work(slot, ids)

    def guard():
        waited = 0
        while not stop.is_set():
            beat()
            disk, ram = resources(out)
            if disk >= MIN_FREE_BYTES and ram >= MIN_RAM_BYTES:
                return
            if waited % 600 == 0:
                log(f"waiting: free disk {disk / 1e9:.1f} GB, free RAM {ram / 1e9:.1f} GB")
            sleep(15)
            waited += 15

    for number in (1, 2):
        for month, wanted in months.items():
            if stop.is_set():
                return
            path = index / f"{month}.jsonl"
            seen = read_index(path)
            todo = [t for t in wanted if not is_done(seen.get(iso(t), Counter()))]
            if not todo:
                continue
            beat()
            ids, _ = with_retries(lambda todo=todo: lister(todo), attempts=4, sleep=sleep)
            buffer: list[dict] = []
            statuses: list[tuple[str, str]] = []

            def flush(buffer=buffer, statuses=statuses, month=month, path=path):
                if not buffer:
                    return
                write_part(out / month, buffer, airports, closed)
                append_index(path, statuses)
                done.update(s for s, _ in statuses)
                rate = max(len(done) - before, 1) / max(time.monotonic() - started, 1e-9)
                log(f"{iso(datetime.now(UTC))} {set_name} pass {number} {month}: +{len(buffer)} saved; "
                    f"{len(done)}/{total} slots; failures {failures}; {rate:.3f} slots/s; "
                    f"{(total - len(done)) / rate / 3600:.1f} h left")
                buffer.clear()
                statuses.clear()

            def record(result, path=path, buffer=buffer, statuses=statuses, flush=flush):
                nonlocal failures, streak
                beat()
                slot, status = result["slot"], result["status"]
                if status == "failed":
                    failures += 1
                    streak += 1
                    append_index(path, [(slot, "failed_hard" if result.get("hard") else "failed")])
                    log(f"failed {slot}: {result.get('cause', '')}")
                    if result.get("throttled") and flows_allowed(data_dir) > 1:
                        (state_root(data_dir) / "flows").write_text("1")
                        log("429 from the service: bajo a 1 flujo")
                    if result.get("throttled") or streak >= BREAKER:
                        sleep(min(60 * max(1, streak - BREAKER + 1), 600))
                    return
                streak = 0
                if status == "absent":
                    append_index(path, [(slot, status)])
                    done.add(slot)
                    return
                buffer.append(result["record"])
                statuses.append((slot, status))
                if len(buffer) >= shard:
                    flush()

            with ThreadPoolExecutor(flows) as pool:
                run_batch([(iso(t), ids.get(iso(t), {})) for t in todo], one, record, pool, stop, flows=flows,
                          before_submit=guard)
            flush()
