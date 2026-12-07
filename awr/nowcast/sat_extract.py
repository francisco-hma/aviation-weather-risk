"""Bulk extraction of the MSG CLM/CTH crops of the 12 airports (phase 8, T6b).

No feature is computed here.  Per slot (HH:00 and HH:30) and airport the raw crop is kept: CLM classes in 15x15 pixels
centred on the airport pixel (255 = no value) and the 7x7 CTH segments centred on the segment of that pixel (m, NaN =
no value).  CTH segment (i, j) is CLM rows 3i..3i+2 and columns 3j..3j+2 in stored order; this was checked on a real
slot, and it is not what ecCodes navigation of the CTH grid says (one segment off), so CTH is never navigated.  The
products carry no quality value per segment; the quality status of the whole product is in the metadata.

Layout under ``$AWR_DATA_DIR/phase8``: ``custody/sat/YYYY-MM/part-*.npz`` (2025 on, mode 000 once written) or
``dev/sat/...`` (to 2024); outside custody and without any value, ``sat_extract/manifest/<set>/YYYY-MM.jsonl`` (name,
SHA-256, size and slot keys of every part) and ``sat_extract/index/<set>/YYYY-MM.jsonl`` (slot, state, part).  A part
is made durable, then entered in the manifest, then its slots in the index.  A slot counts only while its part is
there with the size of the manifest, so a lost part is extracted again.

A pair is saved only if both ids name the same platform, both fields carry the nominal time of the slot and the same
satellite number, and both grids are the reference 0 degree grids.  Final states: complete, absent or partial (the
catalogue said so in two passes) and exhausted (too many failures), which is not coverage and is only retried after
``reopen``.
"""
from __future__ import annotations

import hashlib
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
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import numpy as np

from awr.nowcast import sat_store, satellite
from awr.nowcast.sat_latency import MIN_FREE_BYTES, SCAN, iso, parse
from awr.nowcast.sat_pilot import FLOWS, exclusive, run_batch

PRODUCTS = ("CLM", "CTH")
CLM_RADIUS, CTH_RADIUS, NO_CLASS = 7, 3, 255
SHARD = 48
MIN_RAM_BYTES = 1.5e9
MAX_HARD, MAX_FAILED = 6, 30  # a slot is given up after this many bad-file failures, or failures of any kind
BREAKER = 6  # consecutive failures before pausing
MAX_WAIT_S = 600
SLOT_BUDGET_S, LIST_BUDGET_S = 180, 300  # all attempts of a slot; one week of listing
GRIDS = {"CLM": {"Nx": 3712, "Ny": 3712, "Xp": 1856000, "Yp": 1856000, "dx": 3622, "dy": 3610, "Xo": 0, "Yo": 0,
                 "Nr": 6610700},
         "CTH": {"Nx": 1237, "Ny": 1237, "Xp": 619000, "Yp": 619000, "dx": 1207, "dy": 1203, "Xo": 0, "Yo": 0,
                 "Nr": 6610700}}
STATES = ("ok", "partial", "absent", "failed", "failed_hard", "reopen")
_PART = re.compile(r"^(\d{4}-\d{2})/part-\d{8}T\d{6}Z-\d+\.npz$")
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


def platform_of(product_id: str) -> str:
    return product_id.split("-", 1)[0]


def list_slots(store, wanted: list[datetime], catalogue: dict | None = None) -> dict[str, dict[str, str]]:
    """Product ids of the wanted slots: one paged search per product.  Of several candidates, a CLM and a CTH of the
    same platform are taken.  ``catalogue`` receives the times of each id and how many candidates there were."""
    keys = {iso(t) for t in wanted}
    candidates: dict[str, dict[str, list[str]]] = {}
    for product in PRODUCTS:
        found = store.list_products(product, min(wanted), max(wanted))
        if catalogue is not None:
            catalogue.update(found)
        for pid in sorted(found):
            key = iso(parse_nominal(pid))
            if key in keys:
                candidates.setdefault(key, {}).setdefault(product, []).append(pid)
    out = {}
    for key, by_product in candidates.items():
        common = set.intersection(*({platform_of(p) for p in ids} for ids in by_product.values()))
        chosen = {}
        for product, ids in by_product.items():
            pool = [p for p in ids if platform_of(p) == max(common)] if common else ids
            chosen[product] = pool[-1]
            if catalogue is not None:
                catalogue[pool[-1]] = {**catalogue.get(pool[-1], {}), "candidates": len(ids)}
        out[key] = chosen
    return out


class TimeMismatch(ValueError):
    """A field does not carry the nominal time of its slot."""


class PlatformMismatch(ValueError):
    """The two products of a pair come from different satellites."""


class GeometryMismatch(ValueError):
    """A field is not on the reference grid."""


class NoReference(Exception):
    """A CTH without CLM before any CLM has located the airports: left pending."""


def eop_metadata(path: Path) -> dict:
    with ZipFile(path) as archive:
        if "EOPMetadata.xml" not in archive.namelist():
            return {}
        text = archive.read("EOPMetadata.xml").decode("utf-8", "replace")
    found = {name: re.search(tag + r"([^<]*)<", text) for name, tag in _EOP_TAGS.items()}
    return {name: m[1] for name, m in found.items() if m}


def read_crop(paths: dict, coords: dict[str, tuple[float, float]], cache_dir: Path | None,
              metadata: Callable | None = None, memo: dict | None = None, slot: str | None = None) -> dict:
    """The crops of one slot from the downloaded products, after checking that they are what they are said to be.
    ``memo`` holds the airport pixels of a verified CLM, for a slot that only has CTH."""
    sites = list(coords)
    clm = np.full((len(sites), 2 * CLM_RADIUS + 1, 2 * CLM_RADIUS + 1), NO_CLASS, np.uint8)
    cth = np.full((len(sites), 2 * CTH_RADIUS + 1, 2 * CTH_RADIUS + 1), np.nan, np.float32)
    memo = {} if memo is None else memo
    numbers = {}

    def verified(name):
        grid = satellite.read_grid(paths[name], name, coords if name == "CLM" else {},
                                   cache_dir if name == "CLM" else None)
        if grid.geometry != GRIDS[name] or grid.values.shape != (GRIDS[name]["Ny"], GRIDS[name]["Nx"]):
            raise GeometryMismatch(name)
        if slot is not None and iso(grid.nominal_time) != slot:
            raise TimeMismatch(name)
        numbers[name] = grid.satellite
        return grid

    if "CLM" in paths:
        grid = verified("CLM")
        rc = np.array([[grid.pixels[s].row, grid.pixels[s].col] for s in sites], np.int32)
        for k, (row, col) in enumerate(rc):
            values = satellite.crop(grid.values, row, col, CLM_RADIUS, grid.missing)
            clm[k] = np.where(np.isin(values, (0, 1, 2, 3)), values, NO_CLASS)
        del grid
        memo["rc"] = rc
    rc = memo.get("rc")
    if "CTH" in paths:
        if rc is None:
            raise NoReference("CTH")
        grid = verified("CTH")
        for k, (row, col) in enumerate(rc):
            cth[k] = satellite.crop(grid.values, row // 3, col // 3, CTH_RADIUS, grid.missing)
    if len(set(numbers.values())) > 1:
        raise PlatformMismatch("satelliteNumber")
    return {"clm": clm, "cth": cth, "pixel_rc": rc,
            "products": {name: (metadata or eop_metadata)(path) for name, path in paths.items()}}


def http_status(error: BaseException | None) -> int | None:
    while error is not None:
        if isinstance(error, sat_store.Throttled):
            return 429
        status = getattr(getattr(error, "response", None), "status_code", None)
        extra = getattr(error, "extra_info", None)
        status = status or (extra.get("status") if isinstance(extra, dict) else None)
        if isinstance(status, int):
            return status
        error = error.__cause__
    return None


def describe(stage: str, error: BaseException) -> str:
    """All that is ever logged of an error: library messages can quote the access token."""
    text = f"stage={stage} type={type(error).__name__} http={http_status(error)}"
    errno = getattr(error, "errno", None)  # of this machine's disk or sockets
    return f"{text} errno={errno}" if isinstance(errno, int) else text


def is_hard(error: Exception) -> bool:
    """A bad file, as opposed to the network or the service."""
    import requests

    if isinstance(error, requests.RequestException):
        return False
    return isinstance(error, (ValueError, KeyError, BadZipFile)) or type(error).__module__.startswith("gribapi")


def process_slot(slot: str, ids: dict[str, str], *, fetch: Callable, decode: Callable, workdir: Path,
                 sleep: Callable[[float], None] = time.sleep, attempts: int = 3) -> dict:
    """Download, check, crop and delete one slot, all inside ``SLOT_BUDGET_S``.  ``fetch(product, id, dest)`` returns
    the catalogue times, ``decode(paths, slot)`` the crops."""
    if not ids:
        return {"slot": slot, "status": "absent"}
    catalogued = [name for name in PRODUCTS if name in ids]
    stage = "pair"
    try:
        if len({platform_of(ids[n]) for n in catalogued}) > 1:
            raise PlatformMismatch("ids")
        with sat_store.budget(SLOT_BUDGET_S):
            for attempt in range(1, attempts + 1):
                try:
                    with tempfile.TemporaryDirectory(dir=workdir) as tmp:
                        stage, paths, info = "download", {}, {}
                        for name in catalogued:
                            paths[name] = Path(tmp) / f"{name}.zip"
                            info[name] = fetch(name, ids[name], paths[name])
                        stage = "decode"
                        out = decode(paths, slot)
                    break
                except (sat_store.Throttled, sat_store.DeadlineExceeded, NoReference):
                    raise
                except Exception:
                    if attempt == attempts:
                        raise
                    sleep(5 * attempt)
        metadata = out.pop("products")
        for name in catalogued:
            if metadata.get(name, {}).get("platform", platform_of(ids[name])) != platform_of(ids[name]):
                raise PlatformMismatch("metadata")
    except Exception as e:  # noqa: BLE001 - recorded and retried by a later pass
        return {"slot": slot, "status": "failed", "hard": is_hard(e), "throttled": http_status(e) == 429,
                "retry_after": getattr(e, "retry_after", None), "cause": describe(stage, e)}
    products = {n: {"id": ids[n], **info[n], **metadata.get(n, {})} for n in catalogued}
    # "present" are the crops saved here, "catalogued" what the catalogue offered
    meta = {"slot": slot, "scan_end_est": iso(parse(slot) + SCAN), "catalogued": catalogued, "present": catalogued,
            "products": products}
    return {"slot": slot, "status": "ok" if len(catalogued) == len(PRODUCTS) else "partial",
            "record": {**out, "meta": meta}}


def store_workers(make_store: Callable, coords: dict, cache_dir: Path, workdir: Path) -> tuple[Callable, Callable]:
    """``(work, lister)`` of ``run`` against the Data Store: one connection per thread (dropped after an error) and one
    GRIB decoding at a time.  The airport pixels of the last verified CLM are kept in ``cache_dir``."""
    local, decoding, catalogue = threading.local(), threading.Lock(), {}
    reference = Path(cache_dir) / "reference_pixels.json"
    memo: dict = {}
    if reference.exists():
        saved = json.loads(reference.read_text())
        if saved["airports"] == list(coords):
            memo["rc"] = np.array(saved["rc"], np.int32)

    def call(method, *args):
        if getattr(local, "store", None) is None:
            local.store = make_store()
        try:
            return method(local.store, *args)
        except Exception:
            local.store = None
            raise

    def decode(paths, slot):
        with decoding:
            first = "rc" not in memo
            out = read_crop(paths, coords, cache_dir, memo=memo, slot=slot)
            if first and "rc" in memo:
                reference.parent.mkdir(parents=True, exist_ok=True)
                reference.write_text(json.dumps({"airports": list(coords), "rc": memo["rc"].tolist()}))
            return out

    def fetch(product, product_id, dest):
        call(lambda store: store.download(product, product_id, dest))
        return catalogue.get(product_id, {})

    def work(slot, ids):
        return process_slot(slot, ids, fetch=fetch, decode=decode, workdir=workdir)

    def lister(wanted):
        with sat_store.budget(LIST_BUDGET_S):
            return call(list_slots, wanted, catalogue)

    return work, lister


def output_root(data_dir: Path, set_name: str) -> Path:
    return Path(data_dir) / "phase8" / ("custody" if set_name == "custody" else "dev") / "sat"


def state_root(data_dir: Path) -> Path:
    return Path(data_dir) / "phase8" / "sat_extract"


def index_root(data_dir: Path, set_name: str) -> Path:
    return state_root(data_dir) / "index" / set_name


def manifest_root(data_dir: Path, set_name: str) -> Path:
    return state_root(data_dir) / "manifest" / set_name


def flows_allowed(data_dir: Path) -> int:
    path = state_root(data_dir) / "flows"
    return 1 if path.exists() and path.read_text().strip() == "1" else FLOWS


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _read_lines(path: Path) -> list[dict]:
    """The rows of a jsonl file.  A line torn by a power cut is ignored."""
    out = []
    if path.exists():
        for line in path.read_text().splitlines():
            with suppress(ValueError):
                row = json.loads(line)
                if isinstance(row, dict):
                    out.append(row)
    return out


def _append_lines(path: Path, rows: list[dict]) -> None:
    """Append and make durable, the file and its directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    torn = path.exists() and path.stat().st_size and not path.read_bytes().endswith(b"\n")
    with open(path, "a") as fh:
        fh.write(("\n" if torn else "") + "".join(json.dumps(row) + "\n" for row in rows))
        fh.flush()
        os.fsync(fh.fileno())
    _fsync_dir(path.parent)


def append_index(path: Path, rows: list[tuple]) -> None:
    """``(slot, state)`` or ``(slot, state, part)``."""
    _append_lines(path, [dict(zip(("slot", "status", "part"), row, strict=False)) for row in rows])


def manifest_entries(data_dir: Path, set_name: str) -> dict[str, dict]:
    return {row["part"]: row for path in sorted(manifest_root(data_dir, set_name).glob("*.jsonl"))
            for row in _read_lines(path) if "part" in row}


def valid_parts(data_dir: Path, set_name: str) -> set[str]:
    """Parts of the manifest that are on disk with their size.  Only ``stat``: custody files are not opened."""
    out = output_root(data_dir, set_name)
    return {name for name, row in manifest_entries(data_dir, set_name).items()
            if (out / name).is_file() and (out / name).stat().st_size == row["size"]}


def read_index(path: Path, parts: set[str]) -> dict[str, Counter]:
    """State counts per slot.  A saved crop counts only if its part is in ``parts``; ``reopen`` forgets what was seen
    of a slot that is not complete."""
    out: dict[str, Counter] = {}
    for row in _read_lines(path):
        slot, status = row.get("slot"), row.get("status")
        if status not in STATES or (status in ("ok", "partial") and row.get("part") not in parts):
            continue
        seen = out.setdefault(slot, Counter())
        if status != "reopen":
            seen[status] += 1
        elif not seen["ok"]:
            seen.clear()
    return out


def classify(seen: Counter) -> str:
    """complete, absent, partial, exhausted or pending."""
    if seen["ok"]:
        return "complete"
    if seen["absent"] + seen["partial"] >= 2:  # the catalogue said the same in two passes
        return "partial" if seen["partial"] else "absent"
    if seen["failed_hard"] >= MAX_HARD or seen["failed_hard"] + seen["failed"] >= MAX_FAILED:
        return "exhausted"
    return "pending"


def coverage(data_dir: Path, set_name: str, wanted: list[datetime]) -> dict[str, list[str]]:
    parts, months, out = valid_parts(data_dir, set_name), {}, {}
    for t in wanted:
        month, key = f"{t:%Y-%m}", iso(t)
        if month not in months:
            months[month] = read_index(index_root(data_dir, set_name) / f"{month}.jsonl", parts)
        out.setdefault(classify(months[month].get(key, Counter())), []).append(key)
    return out


def reopen(data_dir: Path, set_name: str, what: list[str]) -> int:
    """Ask again for slots that are not complete: ``what`` holds slot keys or the classes exhausted, partial, absent."""
    found = coverage(data_dir, set_name, slots(*window(set_name)))
    keys = {k for item in what for k in found.get(item, [])} | {item for item in what if "T" in item}
    keys -= set(found.get("complete", []))
    for key in sorted(keys):
        append_index(index_root(data_dir, set_name) / f"{key[:7]}.jsonl", [(key, "reopen")])
    return len(keys)


def write_part(folder: Path, records: list[dict], airports: list[str], closed: bool) -> dict:
    """A durable part file; returns its manifest row."""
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
    row = {"part": f"{folder.name}/{path.name}", "sha256": hashlib.sha256(tmp.read_bytes()).hexdigest(),
           "size": tmp.stat().st_size, "slots": [r["meta"]["slot"] for r in records]}
    if closed:
        os.chmod(tmp, 0)
    os.replace(tmp, path)
    _fsync_dir(folder)
    _fsync_dir(folder.parent)
    return row


def verify_hashes(data_dir: Path, set_name: str) -> list[str]:
    """Blind check of every part against its SHA-256: bytes are hashed, nothing is decoded.  A part that differs is
    renamed to ``.bad``, so its slots are extracted again.  A closed file is opened only for the hashing."""
    out, bad = output_root(data_dir, set_name), []
    for name, row in manifest_entries(data_dir, set_name).items():
        path = out / name
        if not path.is_file():
            continue
        mode = path.stat().st_mode & 0o777
        path.chmod(0o400)
        try:
            same = hashlib.sha256(path.read_bytes()).hexdigest() == row["sha256"]
        finally:
            path.chmod(mode)
        if not same:
            path.rename(path.with_suffix(".bad"))
            bad.append(name)
    return bad


def _load_part(path: Path) -> tuple[list[str], list[dict], dict]:
    with np.load(path, allow_pickle=False) as part:
        if set(part.files) != {"airports", "meta", "clm", "cth", "pixel_rc"}:
            raise ValueError("not a part file")
        return (part["airports"].tolist(), [json.loads(t) for t in part["meta"].tolist()],
                {key: part[key] for key in ("clm", "cth", "pixel_rc")})


def read_parts(data_dir: Path, set_name: str) -> dict[str, dict]:
    """``{slot: record}`` of the parts of the manifest; of a repeated slot, the one written last.  Custody parts have
    mode 000 and can only be read after whoever may open them has unlocked them."""
    out: dict[str, dict] = {}
    for name in sorted(valid_parts(data_dir, set_name), key=lambda n: int(n.rsplit("-", 1)[1].split(".")[0])):
        airports, metas, arrays = _load_part(output_root(data_dir, set_name) / name)
        for i, meta in enumerate(metas):
            out[meta["slot"]] = {"airports": airports, "meta": meta, **{k: v[i] for k, v in arrays.items()}}
    return out


def import_checkpoint(source: Path, data_dir: Path, start: datetime, end: datetime) -> dict:
    """Bring the development parts of another ``phase8`` folder (a Kaggle output).  Only what its manifest declares is
    copied, and everything is checked before the first write: names, keys inside [start, end], states, SHA-256 and the
    slots inside each file.  A declared part that is missing or differs is left out, with its index rows."""
    source = Path(source)
    start, end = window("dev", start, end)
    allowed = {iso(t) for t in slots(start, end)}

    def files(kind):
        for path in sorted((source / "sat_extract" / kind / "dev").glob("*.jsonl")):
            if not re.fullmatch(r"\d{4}-\d{2}", path.stem):
                raise ValueError("unexpected file name in the checkpoint")
            yield path.stem, _read_lines(path)

    entries, good, lost = {}, {}, []
    for month, rows in files("manifest"):
        for row in rows:
            found = _PART.match(str(row.get("part")))
            if (set(row) != {"part", "sha256", "size", "slots"} or not found or found[1] != month or not row["slots"]
                    or not all(s in allowed and s[:7] == month for s in row["slots"])):
                raise ValueError("manifest row outside the assigned period or with an unexpected schema")
            entries[row["part"]] = row
            path = source / "dev" / "sat" / row["part"]
            if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
                lost.append(row["part"])
                continue
            if [m["slot"] for m in _load_part(path)[1]] != row["slots"]:
                raise ValueError("a part does not hold the slots its manifest says")
            good[row["part"]] = row
    index = {}
    for month, rows in files("index"):
        kept = []
        for row in rows:
            saved = row.get("status") in ("ok", "partial")
            if (set(row) != ({"slot", "status", "part"} if saved else {"slot", "status"}) or row["status"] not in STATES
                    or row["slot"] not in allowed or row["slot"][:7] != month):
                raise ValueError("index row outside the assigned period or with an unexpected schema")
            if saved and row["slot"] not in entries.get(row["part"], {}).get("slots", []):
                raise ValueError("index row of a slot its part does not declare")
            if not saved or row["part"] in good:
                kept.append(row)
        index[month] = kept

    for name, row in good.items():
        target = output_root(data_dir, "dev") / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((source / "dev" / "sat" / name).read_bytes())
        _fsync_dir(target.parent)
        _append_lines(manifest_root(data_dir, "dev") / f"{name[:7]}.jsonl", [row])
    for month, rows in index.items():
        _append_lines(index_root(data_dir, "dev") / f"{month}.jsonl", rows)
    return {"parts": len(good), "lost": len(lost)}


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
    """Extract every pending slot, month by month, in two passes.  0: the period is reconciled (every slot complete or
    confirmed absent or partial); 1: some slots are still due; 2: another extraction holds the lock; 3: nothing due but
    some slots are exhausted; 130: stopped."""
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

        def one_flow():
            state_root(data_dir).joinpath("flows").write_text("1")

        try:
            with sat_store.on_throttle(one_flow):
                _passes(set_name, data_dir, airports, work, slots(start, end), out, closed, lister=lister, flows=flows,
                        shard=shard, stop=stop, sleep=sleep, resources=resources, log=log, beat=beat)
        except Exception as e:  # noqa: BLE001 - no traceback: it could quote the token
            log(f"run failed: {describe('run', e)}")
            return 1
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        if stop.is_set():
            log("stopped; run again to resume")
            return 130
        found = {k: len(v) for k, v in coverage(data_dir, set_name, slots(start, end)).items()}
        log(f"{set_name}: end of run; " + ", ".join(
            f"{name} {found.get(name, 0)}" for name in ("complete", "absent", "partial", "pending", "exhausted")))
        return 1 if found.get("pending") else 3 if found.get("exhausted") else 0


def _passes(set_name, data_dir, airports, work, wanted, out, closed, *, lister, flows, shard, stop, sleep, resources,
            log, beat) -> None:
    flows = min(flows, flows_allowed(data_dir))
    serial = threading.Lock()
    index = index_root(data_dir, set_name)
    months: dict[str, list[datetime]] = {}
    for t in wanted:
        months.setdefault(f"{t:%Y-%m}", []).append(t)
    found = coverage(data_dir, set_name, wanted)
    total = len(wanted)
    done = {k for name, keys in found.items() if name != "pending" for k in keys}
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

    def listing(todo):
        """A week at a time, so that a failed page costs one week and not the month."""
        weeks: dict = {}
        for t in todo:
            weeks.setdefault((t.day - 1) // 7, []).append(t)
        ids = {}
        for week in weeks.values():
            for attempt in range(1, 5):
                if stop.is_set():
                    return ids
                beat()
                try:
                    ids.update(lister(week))
                    break
                except Exception as e:  # noqa: BLE001
                    log(f"listing failed ({attempt}/4): {describe('list', e)}")
                    if attempt == 4:
                        raise
                    sleep(min(getattr(e, "retry_after", None) or (60 if http_status(e) == 429 else 5 * attempt),
                              MAX_WAIT_S))
        return ids

    for number in (1, 2):
        for month, in_month in months.items():
            if stop.is_set():
                return
            path = index / f"{month}.jsonl"
            seen = read_index(path, valid_parts(data_dir, set_name))
            todo = [t for t in in_month if classify(seen.get(iso(t), Counter())) == "pending"]
            if not todo:
                continue
            ids = listing(todo)
            if stop.is_set():
                return
            buffer: list[dict] = []
            statuses: list[tuple[str, str]] = []

            def flush(buffer=buffer, statuses=statuses, month=month, path=path):
                if not buffer:
                    return
                row = write_part(out / month, buffer, airports, closed)
                _append_lines(manifest_root(data_dir, set_name) / f"{month}.jsonl", [row])
                append_index(path, [(slot, status, row["part"]) for slot, status in statuses])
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
                    if result.get("throttled"):
                        if flows_allowed(data_dir) > 1:
                            state_root(data_dir).joinpath("flows").write_text("1")
                        log("429 from the service: 1 flujo")
                        sleep(min(result.get("retry_after") or 60, MAX_WAIT_S))
                    elif streak >= BREAKER:
                        sleep(min(60 * (streak - BREAKER + 1), MAX_WAIT_S))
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
