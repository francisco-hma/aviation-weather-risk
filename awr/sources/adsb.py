"""adsb.lol ``globe_history`` daily archives: stream one day, keep cruise-level points over a box.

Source: GitHub releases of ``adsblol/globe_history_{YEAR}`` (tag ``v{YYYY.MM.DD}-planes-readsb-prod-0``; the
README inside the tar says the tag date is the data day). One global day is a tar of 1.3-3.2 GB, split in
2 GB parts (``.tar.aa``, ``.tar.ab``) from 2025. Licence: Open Database License (ODbL 1.0), feeders' data
CC0; attribution "adsb.lol contributors". Only filtered aggregates and figures leave this module. Two
modes: ``stream_day`` reads the archive straight from HTTP (nothing on disk); ``day_points`` downloads the
parts first (faster when parsing is the bottleneck) and always deletes them (the plan's "download, filter,
delete").

Trace format (readsb ``trace_full_<icao>.json``, gzip or plain JSON): ``timestamp`` (UNIX s, start of day)
and ``trace`` rows ``[dt_s, lat, lon, alt_baro_ft | "ground", gs_kt, track, flags, vrate, details, source,
...]``.

Phase 6 uses this for an **illustration** only (flights over the forecast ISSR on three days chosen by a rule
on the forecasts): it is modelled exposure, not observed contrails.
"""

from __future__ import annotations

import gzip
import io
import json
import logging
import tarfile
import time
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pandas as pd
import requests

import awr  # noqa: F401  (sets SSL_CERT_FILE)

API = "https://api.github.com/repos/adsblol/globe_history_{year}/releases/tags/{tag}"
USER_AGENT = "awr-research-client/1.0 (academic weather research; polite batch download)"
log = logging.getLogger("awr.adsb")


def tag_for(day: pd.Timestamp, pod: str = "prod-0") -> str:
    return f"v{day:%Y.%m.%d}-planes-readsb-{pod}"


def asset_urls(day: pd.Timestamp, pod: str = "prod-0") -> list[tuple[str, int]]:
    """(download URL, size) of the parts of one day's release, in order. The 2023 days live in the
    2024 repository when published on 1 January; the year of the data day is tried first."""
    tag = tag_for(day, pod)
    for year in (day.year, day.year + 1):
        r = requests.get(API.format(year=year, tag=tag), timeout=60, headers={"User-Agent": USER_AGENT})
        if r.status_code == 200:
            assets = sorted(r.json()["assets"], key=lambda a: a["name"])
            return [(a["browser_download_url"], int(a["size"])) for a in assets if ".tar" in a["name"]]
    raise FileNotFoundError(f"adsb.lol release {tag} not found")


class _Concat(io.RawIOBase):
    """Read-only stream over the concatenation of several HTTP bodies (the split tar parts)."""

    def __init__(self, urls: list[str]):
        self.urls, self.i, self.resp, self.it = list(urls), 0, None, None
        self.buf = b""
        self.nbytes = 0

    def readable(self) -> bool:
        return True

    def _next(self) -> bool:
        if self.resp is not None:
            self.resp.close()
        if self.i >= len(self.urls):
            return False
        self.resp = requests.get(
            self.urls[self.i], stream=True, timeout=300, headers={"User-Agent": USER_AGENT}
        )
        self.resp.raise_for_status()
        self.it = self.resp.iter_content(1 << 20)
        self.i += 1
        return True

    def readinto(self, b) -> int:
        while not self.buf:
            chunk = next(self.it, None) if self.it is not None else None
            if chunk is None:
                if not self._next():
                    return 0
                continue
            self.buf = chunk
        n = min(len(b), len(self.buf))
        b[:n] = self.buf[:n]
        self.buf = self.buf[n:]
        self.nbytes += n
        return n


class _Files(io.RawIOBase):
    """Read-only stream over the concatenation of local files (downloaded tar parts)."""

    def __init__(self, paths: list[Path]):
        self.paths, self.f, self.nbytes = list(paths), None, 0

    def readable(self) -> bool:
        return True

    def readinto(self, b) -> int:
        while True:
            if self.f is None:
                if not self.paths:
                    return 0
                self.f = open(self.paths.pop(0), "rb")
            n = self.f.readinto(b)
            if n:
                self.nbytes += n
                return n
            self.f.close()
            self.f = None


try:  # msgspec decodes several times faster than json (optional)
    from msgspec.json import decode as _decode
except ImportError:  # pragma: no cover
    _decode = json.loads


def parse_trace(raw: bytes) -> dict | None:
    try:
        data = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
        return _decode(data)
    except Exception:  # noqa: BLE001  (corrupt member: skipped)
        return None


def filter_trace(
    tr: dict,
    box: tuple[float, float, float, float],
    min_alt_ft: float,
    t0: float,
    t1: float,
    every_s: float = 60.0,
) -> list[tuple]:
    """Points of one aircraft inside ``box`` = (lat_min, lat_max, lon_min, lon_max), at or above
    ``min_alt_ft`` (barometric), between UNIX times t0 and t1, thinned to one per ``every_s`` seconds."""
    base = float(tr.get("timestamp", 0.0))
    out, last = [], -np.inf
    for row in tr.get("trace", ()):
        if len(row) < 4 or not isinstance(row[3], (int, float)):
            continue
        t = base + float(row[0])
        lat, lon, alt = row[1], row[2], float(row[3])
        if not (t0 <= t <= t1 and alt >= min_alt_ft and box[0] <= lat <= box[1] and box[2] <= lon <= box[3]):
            continue
        if t - last < every_s:
            continue
        last = t
        out.append((tr.get("icao", ""), t, lat, lon, alt))
    return out


def stream_day(
    day: pd.Timestamp,
    box: tuple[float, float, float, float],
    min_alt_ft: float = 29000.0,
    hours: tuple[float, float] = (0.0, 24.0),
    pod: str = "prod-0",
    max_bytes: float = 3.0e9,
    local: list[Path] | None = None,
) -> pd.DataFrame:
    """Stream one day's archive, return cruise points inside the box (icao, time UTC, lat, lon, alt_ft).
    Refuses days larger than ``max_bytes`` (the phase-6 budget). ``local``: the day's tar parts already
    downloaded (to be deleted by the caller), read instead of HTTP."""
    parts = asset_urls(day, pod)
    size = sum(s for _, s in parts)
    if size > max_bytes:
        raise RuntimeError(f"adsb.lol {day:%Y-%m-%d}: {size / 1e9:.2f} GB exceeds the budget")
    t0 = pd.Timestamp(day, tz="UTC").timestamp() + hours[0] * 3600
    t1 = pd.Timestamp(day, tz="UTC").timestamp() + hours[1] * 3600
    src = _Concat([u for u, _ in parts]) if local is None else _Files(local)
    rows, n_tr, start = [], 0, time.time()
    with tarfile.open(fileobj=io.BufferedReader(src, 1 << 20), mode="r|") as tf:
        for m in tf:
            if not (m.isfile() and "trace_full_" in m.name):
                continue
            f = tf.extractfile(m)
            tr = parse_trace(f.read()) if f is not None else None
            if tr is None:
                continue
            n_tr += 1
            rows.extend(filter_trace(tr, box, min_alt_ft, t0, t1))
    log.info(
        "adsb.lol %s: %.2f GB streamed, %d traces, %d points kept, %.0f s",
        f"{day:%Y-%m-%d}",
        src.nbytes / 1e9,
        n_tr,
        len(rows),
        time.time() - start,
    )
    df = pd.DataFrame(rows, columns=["icao", "t", "lat", "lon", "alt_ft"])
    df["time"] = pd.to_datetime(df.pop("t"), unit="s", utc=True)
    df.attrs.update({"bytes": src.nbytes, "traces": n_tr, "size_release": size})
    return df


def iter_days(days) -> Iterator[pd.Timestamp]:
    for d in days:
        yield pd.Timestamp(d).tz_localize(None).normalize()


def save(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path, compression="zstd", index=False)


def day_points(
    day: pd.Timestamp,
    box: tuple[float, float, float, float],
    tmp_dir: Path,
    min_alt_ft: float = 29000.0,
    hours: tuple[float, float] = (0.0, 24.0),
    pod: str = "prod-0",
    max_bytes: float = 3.0e9,
) -> pd.DataFrame:
    """Download one day's parts to ``tmp_dir`` (fast, C-level I/O), filter them, and **delete** them, whatever
    happens. Used when parsing cannot keep up with the network (a busy machine)."""
    parts = asset_urls(day, pod)
    size = sum(s for _, s in parts)
    if size > max_bytes:
        raise RuntimeError(f"adsb.lol {day:%Y-%m-%d}: {size / 1e9:.2f} GB exceeds the budget")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    files = []
    try:
        for i, (url, _) in enumerate(parts):
            f = tmp_dir / f"{day:%Y%m%d}.part{i}"
            with requests.get(url, stream=True, timeout=300, headers={"User-Agent": USER_AGENT}) as r:
                r.raise_for_status()
                with open(f, "wb") as out:
                    for chunk in r.iter_content(1 << 22):
                        out.write(chunk)
            files.append(f)
        return stream_day(day, box, min_alt_ft, hours, pod, max_bytes, local=files)
    finally:
        for f in tmp_dir.glob(f"{day:%Y%m%d}.part*"):
            f.unlink()
