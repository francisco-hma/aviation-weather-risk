"""Readers of the native MSG CLM and CTH windows for the phase 8 pilot."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from awr.nowcast.tramo import utc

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


def read_sample(path: Path, name: str, coords: dict[str, tuple[float, float]], radius: int = 3) -> Sample:
    """Return one native-grid window per airport. CTH returns heights in m, with bitmap gaps as NaN."""
    import eccodes

    if name not in _PRODUCT_KEYS or radius < 0:
        raise ValueError("expected CLM/CTH and a nonnegative pixel radius")
    payload = grib_payload(path)
    handle = eccodes.codes_new_from_message(payload)
    try:
        key = tuple(eccodes.codes_get(handle, k) for k in ("discipline", "parameterCategory", "parameterNumber"))
        if key != _PRODUCT_KEYS[name] or eccodes.codes_get(handle, "gridType") != "space_view":
            raise ValueError(f"{name}: unexpected field or GRIB grid")
        nx, ny = (eccodes.codes_get(handle, field) for field in ("Nx", "Ny"))
        if eccodes.codes_get(handle, "scanningMode") != 192:
            raise ValueError(f"{name}: unexpected MSG scanning mode")
        date = eccodes.codes_get(handle, "dataDate")
        time = eccodes.codes_get(handle, "dataTime")
        nominal = utc(datetime.strptime(f"{date:08}{time:04}", "%Y%m%d%H%M"))
        values = eccodes.codes_get_values(handle).reshape(ny, nx)
        missing = eccodes.codes_get(handle, "missingValue")
        windows = {}
        sites = tuple(coords)
        lat, lon = zip(*coords.values()) if coords else ((), ())
        nearest = eccodes.codes_grib_find_nearest_multiple(handle, False, list(lat), list(lon)) if sites else ()
        for site, point in zip(sites, nearest, strict=True):
            nav_row, nav_col = divmod(point.index, nx)
            # ecCodes navigates template 3.90 north-to-south and west-to-east.
            # The MSG field with scan mode 192 is stored south-to-north and east-to-west.
            i, j = ny - 1 - nav_row, nx - 1 - nav_col
            if min(i, j) < radius or i + radius >= ny or j + radius >= nx:
                raise ValueError(f"{name}: window for {site} extends outside the image")
            window = values[i-radius:i+radius+1, j-radius:j+radius+1].copy()
            window[window == missing] = np.nan
            pixel = AirportPixel(i, j, point.lat, (point.lon + 180) % 360 - 180, point.distance)
            windows[site] = ProductWindow(pixel, window)
        return Sample(name, nominal, (ny, nx), windows)
    finally:
        eccodes.codes_release(handle)
