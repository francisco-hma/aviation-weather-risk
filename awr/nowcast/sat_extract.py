"""Bulk extraction of the MSG CLM/CTH crops of the 12 airports (phase 8, T6b).

No feature is computed here.  Per slot (HH:00 and HH:30) and airport the raw crop is kept: CLM classes in 15x15 pixels
centred on the airport pixel (255 = no value) and the 7x7 CTH segments centred on the segment of that pixel (m, NaN =
no value).  CTH segment (i, j) is CLM rows 3i..3i+2 and columns 3j..3j+2 in stored order; this was checked on a real
slot, and it is not what ecCodes navigation of the CTH grid says (one segment off), so CTH is never navigated.  The
products carry no quality value per segment; the quality status of the whole product is in the metadata.

Layout under ``$AWR_DATA_DIR/phase8``: ``custody/sat/YYYY-MM/part-*.npz`` (2025 on, mode 000 once written) or
``dev/sat/...`` (to 2024); outside custody and without any value, ``sat_extract/manifest/<set>/YYYY-MM.jsonl`` (name,
SHA-256, size and slot keys of every part) and ``sat_extract/index/<set>/YYYY-MM.jsonl`` (id of the observation, slot, state, part),
and ``sat_extract/checkpoint/<set>.json`` (schema, airports and grids the parts are bound to).  A part is made durable,
then entered in the manifest, then its slots in the index.  A slot counts only while its part is there with the size
of the manifest, so a lost part is extracted again; and the period is only reconciled after the blind SHA-256 of every
part has passed.  Every start closes (mode 000), under the lock, whatever custody part was left open.  Parts found
without a descriptor are never attributed to it: they are set aside (``.unbound``) and their slots extracted again.

A pair is saved only if both ids name the same platform, both fields carry the nominal time of the slot and the same
satellite number, and both grids are the reference 0 degree grids.  Final states: complete, absent or partial (the
catalogue said so in two passes) and exhausted (too many failures), which is not coverage and is only retried after
``reopen``.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import platform
import re
import shutil
import signal
import tempfile
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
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
MIN_HOLD_S = 10  # step-down: the 429s of the flows already in flight belong to the same episode
SLOT_BUDGET_S, LIST_BUDGET_S = 180, 300  # all attempts of a slot; one week of listing
_GEOS = {"latitudeOfSubSatellitePoint": 0, "longitudeOfSubSatellitePoint": 0, "orientationOfTheGrid": 0,
         "scanningMode": 192, "Xo": 0, "Yo": 0, "Nr": 6610700}
GRIDS = {"CLM": {"Nx": 3712, "Ny": 3712, "Xp": 1856000, "Yp": 1856000, "dx": 3622, "dy": 3610, **_GEOS},
         "CTH": {"Nx": 1237, "Ny": 1237, "Xp": 619000, "Yp": 619000, "dx": 1207, "dy": 1203, **_GEOS}}
SCHEMA = "awr-sat-crops-2"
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
        if grid.satellite is None:
            raise PlatformMismatch(name)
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


def _versions() -> dict[str, str]:
    from importlib.metadata import PackageNotFoundError, version

    out = {"python": platform.python_version()}
    for name in ("eccodes", "eccodeslib", "eumdac", "numpy"):
        try:
            out[name] = version(name)
        except PackageNotFoundError:
            out[name] = "unknown"
    try:
        import eccodes

        out["eccodes_c_library"] = str(eccodes.codes_get_api_version())
    except Exception:  # noqa: BLE001 - only recorded
        out["eccodes_c_library"] = "unknown"
    return out


CODE_FILES = ("sat_extract.py", "sat_latency.py", "sat_pilot.py", "sat_store.py", "satellite.py")


def code_sha256() -> str:
    """One hash of the modules that make a crop, the same bytes on the Mac and inside a kernel."""
    digest = hashlib.sha256()
    for name in CODE_FILES:
        digest.update(name.encode() + b"\0" + (Path(__file__).parent / name).read_bytes())
    return digest.hexdigest()


_DECODING = ("PRODUCTS", "CLM_RADIUS", "_GEOS", "GRIDS", "read_crop")  # what turns two products into a crop


def decoding_sha256(satellite_source: str | None = None, extract_source: str | None = None) -> str:
    """One hash of the decoding and cropping code (amendment A3.2): ``satellite.py`` and, of this module, the grids,
    sizes and ``read_crop``.  Transport (downloads, time-outs, retries) is not in it.  The sources are those running
    unless given, as those of the commit of a Kaggle session."""
    satellite_source = satellite_source or (Path(__file__).parent / "satellite.py").read_text()
    extract_source = extract_source or Path(__file__).read_text()
    found = []
    for node in ast.parse(extract_source).body:
        if isinstance(node, ast.FunctionDef):
            names = {node.name}
        elif isinstance(node, ast.Assign):
            names = {n.id for target in node.targets for n in ast.walk(target) if isinstance(n, ast.Name)}
        else:
            continue
        if names & set(_DECODING):
            found.append(ast.get_source_segment(extract_source, node))
    if len(found) != len(_DECODING):
        raise ValueError("the decoding code is not where it is looked for")
    return hashlib.sha256("\0".join([satellite_source, *found]).encode()).hexdigest()


def extract_slots(out: Path, ids: dict[str, dict], coords: dict, work: Callable[[str, dict], dict], kernel: str,
                  log: Callable[[str], None] = print) -> int:
    """The crops of a few chosen slots into ``out/parity``, all of them or none (0 or 1): the same code on both sides of
    the Kaggle <-> Mac parity of protocol 17.  ``kernel`` says who ran it: the Kaggle kernel or ``mac``."""
    with ThreadPoolExecutor(FLOWS) as pool:
        results = list(pool.map(lambda slot: work(slot, ids[slot]), sorted(ids)))
    bad = [r for r in results if r["status"] != "ok"]
    for r in bad:
        log(f"{r['slot']}: {r['status']} {r.get('cause', '')}")
    if bad:
        return 1
    folder = Path(out) / "parity"
    for old in folder.glob("part-*.npz"):
        old.unlink()
    write_part(folder, [r["record"] for r in results], list(coords), closed=False)
    provenance = {"kernel": kernel, "code_sha256": code_sha256(), "decoding_sha256": decoding_sha256(),
                  "product_ids": ids, "versions": _versions()}
    (folder / "info.json").write_text(json.dumps({"descriptor": descriptor(coords), "provenance": provenance}) + "\n")
    log(f"parity: {len(results)} slots saved")
    return 0


def output_root(data_dir: Path, set_name: str) -> Path:
    return Path(data_dir) / "phase8" / ("custody" if set_name == "custody" else "dev") / "sat"


def state_root(data_dir: Path) -> Path:
    return Path(data_dir) / "phase8" / "sat_extract"


def index_root(data_dir: Path, set_name: str) -> Path:
    return state_root(data_dir) / "index" / set_name


def manifest_root(data_dir: Path, set_name: str) -> Path:
    return state_root(data_dir) / "manifest" / set_name


def flows_allowed(data_dir: Path, wanted: int = FLOWS) -> int:
    """``wanted``, or the lower number a 429 left: 1, or one less each time with ``StepDown``."""
    path = state_root(data_dir) / "flows"
    left = path.read_text().strip() if path.exists() else ""
    return max(1, min(wanted, int(left))) if left.isdigit() else wanted


class StepDown:
    """The 429 rule of the Kaggle kernels (the Mac drops to one flow at once): each episode takes one flow away, and no
    slot starts before the Retry-After of the service has passed."""

    def __init__(self, data_dir: Path, flows: int, stop: threading.Event, log: Callable[[str], None]) -> None:
        self.data_dir, self.flows, self.stop, self.log = data_dir, flows, stop, log
        self.active, self.hold_until = 0, 0.0
        self.changed = threading.Condition()

    def throttled(self, retry_after: float | None = None) -> None:
        with self.changed:
            now = time.monotonic()
            if now >= self.hold_until:  # not one of the answers of an episode already counted
                left = max(1, flows_allowed(self.data_dir, self.flows) - 1)
                state_root(self.data_dir).joinpath("flows").write_text(str(left))
                self.log(f"429 from the service: {left} flujos")
            wait = min(max(retry_after or 60, MIN_HOLD_S), MAX_WAIT_S)
            self.hold_until = max(self.hold_until, now + wait)

    def call(self, work: Callable, slot: str, ids: dict) -> dict | None:
        """``work`` when its turn comes; None if the stop comes first."""
        while True:
            if self.stop.is_set():
                return None
            with self.changed:
                held = self.hold_until - time.monotonic()
                if held <= 0:
                    if self.active < flows_allowed(self.data_dir, self.flows):
                        self.active += 1
                        break
                    self.changed.wait(1)
                    continue
            self.stop.wait(min(held, 5))
        try:
            return work(slot, ids)
        finally:
            with self.changed:
                self.active -= 1
                self.changed.notify_all()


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
    """``(slot, state)`` or ``(slot, state, part)``.  Each row is one observation, with an id that travels with it."""
    _append_lines(path, [{"id": uuid.uuid4().hex, **dict(zip(("slot", "status", "part"), row, strict=False))}
                         for row in rows])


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
    ids: set = set()
    for row in _read_lines(path):
        slot, status = row.get("slot"), row.get("status")
        if status not in STATES or (status in ("ok", "partial") and row.get("part") not in parts):
            continue
        if "id" in row:  # the same observation twice is still one
            if row["id"] in ids:
                continue
            ids.add(row["id"])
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


def coverage(data_dir: Path, set_name: str, wanted: list[datetime],
             parts: set[str] | None = None) -> dict[str, list[str]]:
    parts = valid_parts(data_dir, set_name) if parts is None else parts
    months, out = {}, {}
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


class Terminated(BaseException):
    """A signal arrived while a custody part was open."""


@contextmanager
def _terminable():
    """SIGTERM, SIGINT and SIGHUP raise inside the block (once), so that ``finally`` closes the file again."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    fired = []

    def stop(signum, frame):
        if not fired:
            fired.append(signum)
            raise Terminated(signum)

    previous = {s: signal.signal(s, stop) for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def lock_custody(data_dir: Path) -> int:
    """Mode 000 on every custody part, whatever a killed run or a power cut left.  Returns how many were open."""
    opened = 0
    for path in output_root(data_dir, "custody").glob("*/part-*"):
        if path.is_file() and not path.is_symlink() and path.stat().st_mode & 0o777:
            path.chmod(0)
            opened += 1
    return opened


def exclude_part(data_dir: Path, set_name: str, name: str, row: dict | None) -> None:
    """A manifest row that supersedes the part's own with an impossible size, so that it never counts again and its
    slots are extracted again.  Same keys as any manifest row; an ``OSError`` here is left to the caller."""
    slots = list(row["slots"]) if row else []
    _append_lines(manifest_root(data_dir, set_name) / f"{name.split('/')[0]}.jsonl",
                  [{"part": name, "sha256": "", "size": -1, "slots": slots}])


def verify_hashes(data_dir: Path, set_name: str, parts: set[str] | None = None) -> tuple[list[str], list[str]]:
    """Blind check of ``parts`` (those that count now, unless given) against their SHA-256: bytes are hashed, nothing is
    decoded.  Returns ``(bad, unreadable)``.  ``bad``: every part that no longer counts, because it is gone, has another
    size or differs (renamed to ``.bad``), or could not be read.  ``unreadable`` (part of ``bad``): an I/O error left
    the answer open, so the part is excluded through the manifest before anything is extracted again; the caller must
    not report success.  A closed file is opened only for the hashing, and only under the lock."""
    out, bad, unreadable = output_root(data_dir, set_name), [], []
    with _terminable():
        entries = manifest_entries(data_dir, set_name)
        for name in sorted(valid_parts(data_dir, set_name) if parts is None else parts):
            path, row = out / name, entries.get(name)
            try:
                same = row is not None and path.stat().st_size == row["size"]
                if same:
                    mode = 0 if set_name == "custody" else path.stat().st_mode & 0o777
                    try:
                        path.chmod(0o400)
                        same = hashlib.sha256(path.read_bytes()).hexdigest() == row["sha256"]
                    finally:
                        path.chmod(mode)
                if not same and path.exists():
                    path.rename(path.with_suffix(".bad"))
            except FileNotFoundError:
                same = False
            except OSError:
                same = False
                unreadable.append(name)
                exclude_part(data_dir, set_name, name, row)
            if not same:
                bad.append(name)
    return bad, unreadable


def descriptor(coords: dict) -> dict:
    """What the parts of a checkpoint are bound to."""
    return {"schema": SCHEMA, "airports": list(coords),
            "coords": [[round(float(lat), 6), round(float(lon), 6)] for lat, lon in coords.values()],
            "clm_radius": CLM_RADIUS, "cth_radius": CTH_RADIUS, "grids": GRIDS}


def checkpoint_path(data_dir: Path, set_name: str) -> Path:
    return state_root(data_dir) / "checkpoint" / f"{set_name}.json"


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def bind(data_dir: Path, set_name: str, coords: dict) -> int:
    """Write the descriptor of a checkpoint, or refuse to add to one made for something else.  Parts that were there
    without a descriptor are set aside unopened, never attributed to it.  Returns how many."""
    path = checkpoint_path(data_dir, set_name)
    if path.exists():
        if json.loads(path.read_text()) != descriptor(coords):
            raise ValueError("this checkpoint is bound to other airports, grids or schema")
        return 0
    unbound = [output_root(data_dir, set_name) / name for name in manifest_entries(data_dir, set_name)]
    unbound = [part for part in unbound if part.is_file()]
    for part in unbound:
        part.rename(part.with_name(f"{part.name}.unbound"))
        _fsync_dir(part.parent)
    _write_atomic(path, (json.dumps(descriptor(coords), indent=1) + "\n").encode())
    return len(unbound)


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


def _check_part(path: Path, airports: list[str], keys: list[str]) -> dict[str, str]:
    """The state every slot of a part supports, after checking airports, shapes and that crops and products agree."""
    names, metas, arrays = _load_part(path)
    n, a = len(keys), len(airports)
    shapes = {"clm": ((n, a, 2 * CLM_RADIUS + 1, 2 * CLM_RADIUS + 1), np.uint8),
              "cth": ((n, a, 2 * CTH_RADIUS + 1, 2 * CTH_RADIUS + 1), np.float32), "pixel_rc": ((n, a, 2), np.int32)}
    if names != airports or [m.get("slot") for m in metas] != keys:
        raise ValueError("a part holds other airports or slots than declared")
    if any(arrays[k].shape != shape or arrays[k].dtype != kind for k, (shape, kind) in shapes.items()):
        raise ValueError("a part has crops of an unexpected shape or type")
    if not np.isin(arrays["clm"], (0, 1, 2, 3, NO_CLASS)).all():
        raise ValueError("a part has unknown CLM classes")
    states = {}
    for i, meta in enumerate(metas):
        present = meta.get("present")
        if present not in (["CLM"], ["CTH"], ["CLM", "CTH"]) or meta.get("catalogued") != present:
            raise ValueError("a slot does not say which products it saved")
        if ("CLM" not in present and (arrays["clm"][i] != NO_CLASS).any()) or (
                "CTH" not in present and np.isfinite(arrays["cth"][i]).any()):
            raise ValueError("a slot has crops of a product it did not save")
        states[meta["slot"]] = "ok" if len(present) == len(PRODUCTS) else "partial"
    return states


def import_checkpoint(source: Path, data_dir: Path, start: datetime, end: datetime, coords: dict) -> dict:
    """Bring the development parts of another ``phase8`` folder (a Kaggle output).  Only what its manifest declares is
    copied, and everything is checked before the first write: the descriptor (schema, airports, coordinates, grids),
    names, keys inside [start, end], SHA-256, crops and states.  A declared part that is missing or differs is left
    out, with its index rows.  Importing again, also after an interrupted import, adds nothing twice."""
    source = Path(source)
    start, end = window("dev", start, end)
    allowed = {iso(t) for t in slots(start, end)}
    declared = checkpoint_path(source.parent, "dev") if source.name == "phase8" else None
    if declared is None or not declared.is_file() or json.loads(declared.read_text()) != descriptor(coords):
        raise ValueError("the checkpoint is not bound to these airports, grids and schema")

    def files(kind):
        for path in sorted((source / "sat_extract" / kind / "dev").glob("*.jsonl")):
            if not re.fullmatch(r"\d{4}-\d{2}", path.stem):
                raise ValueError("unexpected file name in the checkpoint")
            yield path.stem, _read_lines(path)

    entries, good, states, lost = {}, {}, {}, []
    for month, rows in files("manifest"):
        for row in rows:
            found = _PART.match(str(row.get("part")))
            excluded = row.get("size") == -1  # written by exclude_part: the part does not count any more
            if (set(row) != {"part", "sha256", "size", "slots"} or not found or found[1] != month
                    or not (row["slots"] or excluded) or not all(s in allowed and s[:7] == month for s in row["slots"])):
                raise ValueError("manifest row outside the assigned period or with an unexpected schema")
            entries[row["part"]] = row  # the last row of a part decides, as in manifest_entries
    for name, row in entries.items():
        path = source / "dev" / "sat" / name
        if (row["size"] == -1 or path.is_symlink() or not path.is_file()
                or hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]):
            lost.append(name)  # its index rows are left out below
            continue
        states[name] = _check_part(path, list(coords), row["slots"])
        good[name] = row
    index = {}
    for month, rows in files("index"):
        kept = []
        for row in rows:
            saved = row.get("status") in ("ok", "partial")
            keys = {"id", "slot", "status", "part"} if saved else {"id", "slot", "status"}
            if (set(row) != keys or row["status"] not in STATES or row["slot"] not in allowed
                    or row["slot"][:7] != month):
                raise ValueError("index row outside the assigned period or with an unexpected schema")
            declared = entries.get(row["part"], {}) if saved else {}
            if saved and declared.get("size") != -1 and row["slot"] not in declared.get("slots", []):
                raise ValueError("index row of a slot its part does not declare")
            if saved and row["part"] in good and states[row["part"]][row["slot"]] != row["status"]:
                raise ValueError("index state does not match the products saved")
            if not saved or row["part"] in good:
                kept.append(row)
        index[month] = kept

    bind(data_dir, "dev", coords)
    known = manifest_entries(data_dir, "dev")
    for name, row in good.items():
        data = (source / "dev" / "sat" / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise ValueError("a part changed while it was being imported")
        _write_atomic(output_root(data_dir, "dev") / name, data)
        if name not in known:
            _append_lines(manifest_root(data_dir, "dev") / f"{name[:7]}.jsonl", [row])
    for month, rows in index.items():
        path = index_root(data_dir, "dev") / f"{month}.jsonl"
        published = {r.get("id") for r in _read_lines(path)}
        new = [r for r in rows if r["id"] not in published]
        if new:
            _append_lines(path, new)
    return {"parts": len(good), "lost": len(lost)}


def _resources(path: Path) -> tuple[float, float]:
    try:
        import psutil
    except ImportError:
        return shutil.disk_usage(path).free, float("inf")
    return shutil.disk_usage(path).free, psutil.virtual_memory().available


def run(set_name: str, data_dir: Path, coords: dict, work: Callable[[str, dict], dict], *,
        lister: Callable, start: datetime | None = None, end: datetime | None = None, flows: int = FLOWS,
        shard: int = SHARD, stop: threading.Event | None = None, sleep: Callable[[float], None] | None = None,
        resources: Callable = _resources, log: Callable[[str], None] = print,
        beat: Callable[[], None] = lambda: None, step_down: bool = False) -> int:
    """Extract every pending slot, month by month, in two passes.  0: the period is reconciled (every slot complete or
    confirmed absent or partial, and every part passes its SHA-256); 1: some slots are still due; 2: another extraction holds the lock; 3: nothing due but
    some slots are exhausted; 130: stopped."""
    start, end = window(set_name, start, end)
    stop = stop or threading.Event()
    sleep = sleep or stop.wait
    airports = list(coords)
    with exclusive(state_root(data_dir)) as alone:
        if not alone:
            log("another extraction holds the lock: not started")
            return 2
        if opened := lock_custody(data_dir):  # under the lock: a verification of another process is not cut
            log(f"closed {opened} custody parts found open")
        out = output_root(data_dir, set_name)
        closed = set_name == "custody"
        for folder in (out.parent, out):
            folder.mkdir(mode=0o700 if closed else 0o755, parents=True, exist_ok=True)
        for leftover in out.glob("*/.*.tmp"):  # a part half written by a killed run
            leftover.unlink()
        workdir = out / ".work"
        shutil.rmtree(workdir, ignore_errors=True)
        workdir.mkdir(mode=0o700)

        def one_flow(retry_after=None):
            state_root(data_dir).joinpath("flows").write_text("1")

        backoff = StepDown(data_dir, flows, stop, log) if step_down else None

        try:
            if unbound := bind(data_dir, set_name, coords):
                log(f"{unbound} parts without a descriptor set aside: their slots are due again")
            with sat_store.on_throttle(backoff.throttled if backoff else one_flow):
                _passes(set_name, data_dir, airports, work, slots(start, end), out, closed, lister=lister, flows=flows,
                        shard=shard, stop=stop, sleep=sleep, resources=resources, log=log, beat=beat, backoff=backoff)
        except Exception as e:  # noqa: BLE001 - no traceback: it could quote the token
            log(f"run failed: {describe('run', e)}")
            return 1
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        if stop.is_set():
            log("stopped; run again to resume")
            return 130
        parts = valid_parts(data_dir, set_name)
        found = {k: len(v) for k, v in coverage(data_dir, set_name, slots(start, end), parts).items()}
        log(f"{set_name}: end of run; " + ", ".join(
            f"{name} {found.get(name, 0)}" for name in ("complete", "absent", "partial", "pending", "exhausted")))
        if found.get("pending") or found.get("exhausted"):
            return 1 if found.get("pending") else 3
        try:
            bad, unreadable = verify_hashes(data_dir, set_name, parts)
        except Terminated:
            log("stopped while verifying; run again")
            return 130
        except OSError as e:
            log(f"verification failed: {describe('verify', e)}")
            return 1
        if unreadable:
            log(f"{len(unreadable)} parts could not be read: excluded, their slots are due again")
        if bad:
            log(f"{len(bad)} parts are gone or fail their size or SHA-256: their slots are due again")
            return 1
        log(f"{set_name}: every part passes its SHA-256: reconciled")
        return 0


def _passes(set_name, data_dir, airports, work, wanted, out, closed, *, lister, flows, shard, stop, sleep, resources,
            log, beat, backoff) -> None:
    flows = flows_allowed(data_dir, flows)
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
        if backoff:
            return backoff.call(work, slot, ids)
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
                if result is None:  # a stop came while it waited its turn
                    return
                slot, status = result["slot"], result["status"]
                if status == "failed":
                    failures += 1
                    streak += 1
                    append_index(path, [(slot, "failed_hard" if result.get("hard") else "failed")])
                    log(f"failed {slot}: {result.get('cause', '')}")
                    if result.get("throttled") and backoff:
                        pass  # StepDown took a flow away and holds the next slots when the 429 arrived
                    elif result.get("throttled"):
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
