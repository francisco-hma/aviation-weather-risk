"""NOAA GEFS v12 pressure-level fields from the AWS Open Data bucket, by HTTP byte ranges.

Source: ``s3://noaa-gefs-pds`` (anonymous HTTPS, ``https://noaa-gefs-pds.s3.amazonaws.com/``), layout
``gefs.YYYYMMDD/HH/atmos/pgrb2{a,b}p5/{gec00|gepNN}.tHHz.pgrb2{a,b}.0p50.fFFF`` from 2020-09-24
(``docs/sources_upper_air.md`` section 1.4).  Each GRIB2 file has a ``.idx`` text index
(``n:offset:d=YYYYMMDDHH:VAR:LEVEL:FCST:ENS``); a field is one message, read with an HTTP ``Range``
request and decoded with ``gribberish``.  Neighbouring messages are fetched in one request when the gap
between them is at most ``max_gap`` bytes (fewer round trips at the cost of some unused bytes).

Grid (checked on every decode): regular 0.5 deg, 361 x 720, latitude 90 -> -90, longitude 0 -> 359.5.
Nothing is written to disk here; callers keep only what they derive.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
import requests

import awr  # noqa: F401  (sets SSL_CERT_FILE)
from awr.upper.schema import Field

BASE_URL = "https://noaa-gefs-pds.s3.amazonaws.com/"
FIRST_V12_INIT = datetime(2020, 9, 24)
N_MEMBERS = 31  # gec00 + gep01..gep30
GRID_SHAPE = (361, 720)
LAT = 90.0 - 0.5 * np.arange(GRID_SHAPE[0])
LON = 0.5 * np.arange(GRID_SHAPE[1])
RETRIES = 5
UNNAMED_BY_DECODER = {"ICIP", "ICSEV"}  # checked 2026-12-01: decoded values 0..1, NaN below ground
TIMEOUT_S = 60

log = logging.getLogger("awr.upper.gefs")


def member_name(member: int) -> str:
    if not 0 <= member < N_MEMBERS:
        raise ValueError(f"member {member} outside 0..{N_MEMBERS - 1}")
    return "gec00" if member == 0 else f"gep{member:02d}"


def file_key(init: datetime, member: int, lead_h: int, part: str) -> str:
    """Object key of the 0.5 deg ``pgrb2a`` (``part='a'``) or ``pgrb2b`` file."""
    if part not in ("a", "b"):
        raise ValueError(part)
    if init < FIRST_V12_INIT:
        raise ValueError(f"{init:%Y-%m-%d}: the v12 layout starts on {FIRST_V12_INIT:%Y-%m-%d}")
    hh = f"{init.hour:02d}"
    return (f"gefs.{init:%Y%m%d}/{hh}/atmos/pgrb2{part}p5/"
            f"{member_name(member)}.t{hh}z.pgrb2{part}.0p50.f{lead_h:03d}")


@dataclass(frozen=True)
class IdxRecord:
    var: str
    level: str
    offset: int
    end: int | None  # exclusive; None for the last message of the file


def parse_idx(text: str) -> list[IdxRecord]:
    """Parse a wgrib2-style ``.idx`` file; ``end`` is the next record's offset."""
    rows = [ln.split(":") for ln in text.strip().splitlines() if ln.strip()]
    out = []
    for i, r in enumerate(rows):
        nxt = int(rows[i + 1][1]) if i + 1 < len(rows) else None
        out.append(IdxRecord(r[3], r[4], int(r[1]), nxt))
    return out


@dataclass
class ByteRange:
    start: int
    end: int | None  # exclusive
    fields: list[tuple[Field, int, int | None]] = field(default_factory=list)  # (field, rel. start, rel. end)

    @property
    def header(self) -> str:
        return f"bytes={self.start}-" + ("" if self.end is None else str(self.end - 1))


def plan_ranges(records: list[IdxRecord], wanted: list[Field], max_gap: int = 0) -> list[ByteRange]:
    """Byte ranges covering ``wanted`` (merged when the gap is <= ``max_gap``). Missing -> KeyError."""
    index = {(r.var, r.level): r for r in records}
    picked = []
    for f in wanted:
        r = index.get((f.var, f.idx_level))
        if r is None:
            raise KeyError(f"{f.var} {f.idx_level} not in .idx")
        picked.append((r, f))
    picked.sort(key=lambda x: x[0].offset)
    ranges: list[ByteRange] = []
    for r, f in picked:
        cur = ranges[-1] if ranges else None
        if cur is not None and cur.end is not None and r.offset - cur.end <= max_gap:
            cur.end = r.end if (r.end is None or cur.end is None) else max(cur.end, r.end)
        else:
            cur = ByteRange(r.offset, r.end)
            ranges.append(cur)
        cur.fields.append((f, r.offset - cur.start, None if r.end is None else r.end - cur.start))
    return ranges


@dataclass
class FetchStats:
    requests: int = 0
    bytes: int = 0
    seconds: float = 0.0
    idx_requests: int = 0
    idx_seconds: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, nbytes: int, secs: float, idx: bool = False) -> None:
        with self.lock:
            if idx:
                self.idx_requests += 1
                self.idx_seconds += secs
            else:
                self.requests += 1
                self.seconds += secs
            self.bytes += nbytes


_local = threading.local()


def session() -> requests.Session:
    """One keep-alive HTTP session per thread (TLS handshakes dominate otherwise)."""
    s = getattr(_local, "session", None)
    if s is None:
        s = requests.Session()
        s.headers["User-Agent"] = "awr-research-client/1.0"
        _local.session = s
    return s


def _get(url: str, headers: dict | None, stats: FetchStats | None, idx: bool) -> bytes:
    for k in range(RETRIES):
        t0 = time.time()
        try:
            r = session().get(url, headers=headers or {}, timeout=TIMEOUT_S)
            if r.status_code == 404:
                raise FileNotFoundError(url)
            r.raise_for_status()
            if stats is not None:
                stats.add(len(r.content), time.time() - t0, idx=idx)
            return r.content
        except FileNotFoundError:
            raise
        except Exception as exc:  # transient network / 5xx
            if k == RETRIES - 1:
                raise
            wait = 2.0 * 2**k
            log.warning("GET %s failed (%s: %s); retry %d in %.0fs", url.rsplit("/", 1)[-1], type(exc).__name__, exc, k + 1, wait)
            time.sleep(wait)
    raise RuntimeError("unreachable")


def read_idx(key: str, stats: FetchStats | None = None) -> list[IdxRecord]:
    return parse_idx(_get(BASE_URL + key + ".idx", None, stats, idx=True).decode())


def decode(message: bytes, f: Field) -> np.ndarray:
    """Decode one GRIB2 message to a float32 (361, 720) array, checking variable, level and grid."""
    import gribberish

    msg = gribberish.parse_grib_message(message, 0)
    md = msg.metadata
    # gribberish has no name for NCEP local parameters such as ICIP and reports "missing"; the .idx record
    # already identified the message, so only the level is checked for those.
    name_ok = md.var_abbrev == f.var or (f.var in UNNAMED_BY_DECODER and md.var_abbrev == "missing")
    if not name_ok or abs(float(md.level_value) - 100.0 * f.level) > 0.5:
        raise ValueError(f"decoded {md.var_abbrev} {md.level_value} Pa, expected {f.var} {f.level} hPa")
    if tuple(md.grid_shape) != GRID_SHAPE or not md.is_regular_grid:
        raise ValueError(f"unexpected grid {md.grid_shape}")
    return np.asarray(msg.data(), dtype="float32").reshape(GRID_SHAPE)


def check_grid_coordinates(message: bytes) -> None:
    """Assert that the message's coordinates are :data:`LAT` x :data:`LON` (used once by the pilot)."""
    import gribberish

    lat, lon = gribberish.parse_grib_message(message, 0).metadata.latlng
    lat, lon = np.asarray(lat), np.asarray(lon)
    lat1 = lat[:, 0] if lat.ndim == 2 else lat
    lon1 = lon[0, :] if lon.ndim == 2 else lon
    if not (np.allclose(lat1, LAT) and np.allclose(lon1, LON)):
        raise ValueError("GEFS grid coordinates differ from LAT/LON")


def fetch_fields(init: datetime, member: int, lead_h: int, fields: list[Field], max_gap: int = 0,
                 stats: FetchStats | None = None, part_of: dict[str, str] | None = None) -> dict[Field, np.ndarray]:
    """Read ``fields`` for one member and lead: both ``.idx`` files, then the merged byte ranges.

    ``part_of`` caches which file (``a``/``b``) holds each (var, level); it is filled on first use and can
    be shared between calls (the layout is identical for every member and lead of a run).
    """
    out: dict[Field, np.ndarray] = {}
    remaining = list(fields)
    for part in ("a", "b"):
        if not remaining:
            break
        key = file_key(init, member, lead_h, part)
        recs = read_idx(key, stats)
        have = {(r.var, r.level) for r in recs}
        here = [f for f in remaining if (f.var, f.idx_level) in have]
        if part_of is not None:
            for f in here:
                part_of.setdefault(f"{f.var}:{f.level}", part)
        for br in plan_ranges(recs, here, max_gap=max_gap):
            blob = _get(BASE_URL + key, {"Range": br.header}, stats, idx=False)
            for f, s, e in br.fields:
                out[f] = decode(blob[s:e] if e is not None else blob[s:], f)
        remaining = [f for f in remaining if f not in out]
    if remaining:
        raise KeyError(f"fields not found in pgrb2a/b: {[(f.var, f.level) for f in remaining]}")
    return out
