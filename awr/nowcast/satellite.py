"""Readers of the native MSG CLM and CTH windows for the phase 8 pilot."""
from __future__ import annotations

import hashlib
import json
import os
import resource
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

CLM_WATER, CLM_LAND, CLM_CLOUD, CLM_UNPROCESSED = range(4)
_PRODUCT_KEYS = {"CLM": (3, 0, 7), "CTH": (3, 1, 2)}
_MAX_GRIB_BYTES = 16 * 1024 * 1024


@dataclass(frozen=True)
class AirportPixel:
    row: int
    col: int
    latitude: float
    longitude: float
    distance_km: float


@dataclass(frozen=True)
class ProductWindow:
    pixels: AirportPixel
    values: np.ndarray


@dataclass(frozen=True)
class Sample:
    name: str
    nominal_time: pd.Timestamp
    shape: tuple[int, int]
    windows: dict[str, ProductWindow]


def grib_payload(path: Path) -> bytes:
    """Extract the single GRIB2 message, skipping the EUMETSAT bulletin header."""
    with ZipFile(path) as archive:
        (entry,) = [info for info in archive.infolist() if info.filename.lower().endswith((".grb", ".grib2"))]
        if entry.file_size > _MAX_GRIB_BYTES:
            raise ValueError("MSG GRIB exceeds the single-product size limit")
        bulletin = archive.read(entry)
    start = bulletin.find(b"GRIB")
    if start < 0 or len(bulletin) - start < 16 or bulletin[start + 7] != 2:
        raise ValueError("expected an MSG GRIB2 message")
    length = int.from_bytes(bulletin[start + 8:start + 16], "big")
    payload = bulletin[start:start + length]
    if length < 20 or len(payload) != length or payload[-4:] != b"7777":
        raise ValueError("truncated GRIB2 message")
    return payload


_GEOMETRY_KEYS = ("Nx", "Ny", "Xp", "Yp", "dx", "dy", "Xo", "Yo", "Nr", "latitudeOfSubSatellitePoint",
                  "longitudeOfSubSatellitePoint", "orientationOfTheGrid", "scanningMode")


def _pixels(eccodes, handle, name: str, coords: dict, cache_dir: Path | None) -> dict[str, AirportPixel]:
    """Nearest pixel of every airport.  ecCodes builds the coordinates of the whole disk for this (about 16 s and
    1.2 GB for CLM), so with ``cache_dir`` it is done once per grid geometry and set of coordinates."""
    if not coords:
        return {}
    geometry = [eccodes.codes_get(handle, k) for k in _GEOMETRY_KEYS]
    key = hashlib.sha256(json.dumps([geometry, sorted(coords.items())]).encode()).hexdigest()[:16]
    cache = Path(cache_dir) / f"{name}_{key}.json" if cache_dir else None
    if cache and cache.exists():
        return {site: AirportPixel(**v) for site, v in json.loads(cache.read_text()).items()}
    nx, ny = geometry[0], geometry[1]
    lat, lon = zip(*coords.values(), strict=True)
    nearest = eccodes.codes_grib_find_nearest_multiple(handle, False, list(lat), list(lon))
    out = {}
    for site, point in zip(coords, nearest, strict=True):
        nav_row, nav_col = divmod(point.index, nx)
        # ecCodes navigates template 3.90 north-to-south and west-to-east.
        # The MSG field with scan mode 192 is stored south-to-north and east-to-west.
        out[site] = AirportPixel(ny - 1 - nav_row, nx - 1 - nav_col, point.lat,
                                 (point.lon + 180) % 360 - 180, point.distance)
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps({site: asdict(px) for site, px in out.items()}))
        tmp.replace(cache)
    return out


@dataclass(frozen=True)
class Grid:
    nominal_time: pd.Timestamp | None
    values: np.ndarray  # whole disk in stored order, gaps still as ``missing``
    pixels: dict[str, AirportPixel]
    missing: float
    geometry: dict[str, int] | None = None
    satellite: int | None = None  # GRIB satelliteNumber


def read_grid(path: Path, name: str, coords: dict[str, tuple[float, float]],
              cache_dir: Path | None = None) -> Grid:
    """The whole field of one product, checked, with the nearest pixel of every airport of ``coords``."""
    import eccodes

    if name not in _PRODUCT_KEYS:
        raise ValueError("expected CLM/CTH")
    payload = grib_payload(path)
    handle = eccodes.codes_new_from_message(payload)
    try:
        key = tuple(eccodes.codes_get(handle, k) for k in ("discipline", "parameterCategory", "parameterNumber"))
        if key != _PRODUCT_KEYS[name] or eccodes.codes_get(handle, "gridType") != "space_view":
            raise ValueError(f"{name}: unexpected field or GRIB grid")
        nx, ny = (eccodes.codes_get(handle, field) for field in ("Nx", "Ny"))
        if eccodes.codes_get(handle, "scanningMode") != 192:
            raise ValueError(f"{name}: unexpected MSG scanning mode")
        if eccodes.codes_get(handle, "longitudeOfSubSatellitePoint") != 0:
            raise ValueError(f"{name}: not the 0 degree service")
        date = eccodes.codes_get(handle, "dataDate")
        time = eccodes.codes_get(handle, "dataTime")
        nominal = pd.Timestamp(datetime.strptime(f"{date:08}{time:04}", "%Y%m%d%H%M"), tz="UTC")
        values = eccodes.codes_get_values(handle).reshape(ny, nx)
        missing = eccodes.codes_get(handle, "missingValue")
        geometry = {k: int(eccodes.codes_get(handle, k)) for k in _GEOMETRY_KEYS}
        number = None
        if eccodes.codes_is_defined(handle, "satelliteNumber") and not eccodes.codes_is_missing(
                handle, "satelliteNumber"):
            number = int(eccodes.codes_get(handle, "satelliteNumber"))
            number = None if number in (255, 65535) else number
        return Grid(nominal, values, _pixels(eccodes, handle, name, coords, cache_dir), missing, geometry, number)
    finally:
        eccodes.codes_release(handle)


def crop(values: np.ndarray, row: int, col: int, radius: int, missing: float) -> np.ndarray:
    """Square window of ``2 * radius + 1`` centred on (row, col), gaps as NaN."""
    if min(row, col) < radius or row + radius >= values.shape[0] or col + radius >= values.shape[1]:
        raise ValueError("window extends outside the image")
    window = values[row-radius:row+radius+1, col-radius:col+radius+1].astype(float)
    window[window == missing] = np.nan
    return window


def read_sample(path: Path, name: str, coords: dict[str, tuple[float, float]], radius: int = 3,
                cache_dir: Path | None = None) -> Sample:
    """Return one native-grid window per airport. CTH returns heights in m, with bitmap gaps as NaN."""
    if radius < 0:
        raise ValueError("expected a nonnegative pixel radius")
    grid = read_grid(path, name, coords, cache_dir)
    windows = {site: ProductWindow(px, crop(grid.values, px.row, px.col, radius, grid.missing))
               for site, px in grid.pixels.items()}
    return Sample(name, grid.nominal_time, grid.values.shape, windows)


def pair_features(clm: Sample, cth: Sample, elevations: dict[str, float]) -> dict[str, dict[str, float]]:
    """Features of plan §2.2 for one pair.  PROVISIONAL, for timing only: the low-cloud ones are taken here on the
    native 3x3-segment grid of CTH, and that definition is still to be written before G0 (§2.2, F18)."""
    out = {}
    for site, window in clm.windows.items():
        c, heights = window.values, cth.windows[site].values
        mid, hmid = c.shape[0] // 2, heights.shape[0] // 2
        r1 = c[mid-1:mid+2, mid-1:mid+2]
        near = heights[hmid-1:hmid+2, hmid-1:hmid+2]
        low = np.nan_to_num(heights - elevations[site], nan=np.inf) < 1000
        out[site] = {
            "clm_px": float(c[mid, mid]),
            "cloud_frac_r1": float(np.mean(r1 == CLM_CLOUD)),
            "cloud_frac_r3": float(np.mean(c == CLM_CLOUD)),
            "low_frac_r1": float(np.mean(low[hmid, hmid])),
            "low_frac_r3": float(np.mean(low[hmid-1:hmid+2, hmid-1:hmid+2])),
            "cth_min_r1": float(np.nanmin(near)) if np.isfinite(near).any() else float("nan"),
        }
    return out


def fetch_pair(store, ids: dict[str, str], coords: dict[str, tuple[float, float]], elevations: dict[str, float],
               cache_dir: Path, workdir: Path | None = None) -> tuple[dict[str, np.ndarray], dict]:
    """Download CLM and CTH, read the airport windows, compute the features and delete the files.

    Returns the windows (arrays ready for ``np.savez_compressed``) and the timing; the features are only timed."""
    started = time.perf_counter()
    samples, bytes_, download_s = {}, {}, 0.0
    with tempfile.TemporaryDirectory(dir=workdir) as tmp:
        for name in _PRODUCT_KEYS:
            path = Path(tmp) / f"{name}.zip"
            t = time.perf_counter()
            bytes_[name] = store.download(name, ids[name], path)
            download_s += time.perf_counter() - t
            samples[name] = read_sample(path, name, coords, cache_dir=cache_dir)
    if samples["CLM"].nominal_time != samples["CTH"].nominal_time:
        raise ValueError("CLM and CTH of a pair have different nominal times")
    features = pair_features(samples["CLM"], samples["CTH"], elevations)
    sites = list(coords)
    windows = {"airports": np.array(sites)}
    for name, sample in samples.items():
        windows[name] = np.stack([sample.windows[s].values for s in sites])
        windows[f"{name}_pixel_rc"] = np.array([[sample.windows[s].pixels.row, sample.windows[s].pixels.col]
                                                for s in sites])
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    timing = {
        "total_s": round(time.perf_counter() - started, 3), "download_s": round(download_s, 3),
        "bytes": bytes_, "features": sum(len(v) for v in features.values()),
        "shapes": {n: list(s.shape) for n, s in samples.items()},
        "rss_mb": round(rss / (1024**2 if os.uname().sysname == "Darwin" else 1024), 1),
    }
    return windows, timing
