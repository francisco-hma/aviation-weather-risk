"""Where the extractor samples the grid: fixed points, the Iberian box and dynamic (time-stamped) points.

Everything is reduced to **grid cells** (``ilat``, ``ilon`` on the GEFS 0.5 deg grid, nearest point), so
that reports falling in the same cell share one stored row.  The mapping point -> cell is written next to
the output (``points.csv``) and is what the later colocation step joins on.

Dynamic points (phases 4-5: PIREP positions) are read from a parquet/CSV with **only** the columns
``lat``, ``lon`` and ``time`` (UTC): the extractor never opens intensity columns (leakage check of
``phase4-plan.md`` section 8).
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pandas as pd

from awr.config import SITES
from awr.upper import gefs
from awr.upper.schema import IBERIAN_BOX

# Spanish IGRA2 stations reporting in 2020-2026: IGRA2 station list
# (https://www.ncei.noaa.gov/pub/data/igra/igra2-station-list.txt, read 2026-12-01; columns lat, lon,
# first year, last year).  Only stations whose last year is 2026 are kept.
IGRA_SPAIN: dict[str, tuple[float, float]] = {
    "SPM00008001": (43.3658, -8.4214),  # LA CORUNA 1958-2026
    "SPM00008023": (43.4911, -3.8006),  # SANTANDER 1973-2026
    "SPM00008190": (41.3844, 2.1181),  # BARCELONA SERVEI 2007-2026
    "SPM00008221": (40.4667, -3.5556),  # MADRID/BARAJAS 1950-2026
    "SPM00008302": (39.6058, 2.7067),  # MALLORCA-SON BONET 1958-2026
    "SPM00008383": (37.2783, -6.9117),  # HUELVA 2018-2026
    "SPM00008430": (38.0019, -1.1708),  # MURCIA 1984-2026
    "SPM00060018": (28.3183, -16.3822),  # TENERIFE-GUIMAR 2002-2026
}


# Airports of the Spanish route product (phase4-plan.md section 6: LEMD-LEBL, LEMD-LEMG, LEMD-GCLP;
# great circles, not ATS routes).  LEMD / LEMG as in awr.config.SITES; LEBL / GCLP from OurAirports
# airports.csv (https://davidmegginson.github.io/ourairports-data/airports.csv, read 2026-12-01).
AIRPORTS: dict[str, tuple[float, float]] = {
    "LEMD": SITES["LEMD"],
    "LEMG": SITES["LEMG"],
    "LEBL": (41.2971, 2.07846),
    "GCLP": (27.9319, -15.3866),
}
ROUTES: tuple[tuple[str, str], ...] = (("LEMD", "LEBL"), ("LEMD", "LEMG"), ("LEMD", "GCLP"))
ROUTE_STEP_KM = 20.0  # sampling step along the great circle: well below the 0.5 deg (~55 km) cell size


def great_circle(lat1, lon1, lat2, lon2, step_km: float = ROUTE_STEP_KM) -> tuple[np.ndarray, np.ndarray]:
    """Points every <= step_km along the great circle between two points (both ends included).

    Spherical linear interpolation of the unit vectors (mean Earth radius of awr.physics.kinematics).
    """
    from awr.physics.kinematics import EARTH_RADIUS

    p1, l1, p2, l2 = np.deg2rad([lat1, lon1, lat2, lon2])
    a = np.array([np.cos(p1) * np.cos(l1), np.cos(p1) * np.sin(l1), np.sin(p1)])
    b = np.array([np.cos(p2) * np.cos(l2), np.cos(p2) * np.sin(l2), np.sin(p2)])
    omega = np.arccos(np.clip(a @ b, -1.0, 1.0))
    n = max(2, int(np.ceil(omega * EARTH_RADIUS / 1000.0 / step_km)) + 1)
    f = np.linspace(0.0, 1.0, n)[:, None]
    if omega == 0:
        v = np.repeat(a[None, :], n, axis=0)
    else:
        v = (np.sin((1 - f) * omega) * a + np.sin(f * omega) * b) / np.sin(omega)
    return np.rad2deg(np.arcsin(v[:, 2])), np.rad2deg(np.arctan2(v[:, 1], v[:, 0]))


def route_points(routes=ROUTES, airports=AIRPORTS, step_km: float = ROUTE_STEP_KM) -> dict[str, tuple[float, float]]:
    """{"LEMD-GCLP#007": (lat, lon), ...} sample points of every route."""
    out = {}
    for o, d in routes:
        la, lo = great_circle(*airports[o], *airports[d], step_km=step_km)
        for k, (x, y) in enumerate(zip(la, lo)):
            out[f"{o}-{d}#{k:03d}"] = (float(x), float(y))
    return out


def nearest_cell(lat, lon, grid_lat=gefs.LAT, grid_lon=gefs.LON):
    """(ilat, ilon) of the nearest grid point; longitudes in any convention (wrapped to the grid's)."""
    lat = np.asarray(lat, dtype="float64")
    lon = np.asarray(lon, dtype="float64")
    glat = np.asarray(grid_lat, dtype="float64")
    glon = np.asarray(grid_lon, dtype="float64")
    ilat = np.abs(glat[None, :] - lat.reshape(-1, 1)).argmin(axis=1)
    dlon = (glon[None, :] - lon.reshape(-1, 1) + 180.0) % 360.0 - 180.0
    ilon = np.abs(dlon).argmin(axis=1)
    return ilat.reshape(lat.shape), ilon.reshape(lon.shape)


def expand_neighbourhood(cells: np.ndarray, radius: int, n_lat: int = gefs.GRID_SHAPE[0],
                         n_lon: int = gefs.GRID_SHAPE[1]) -> np.ndarray:
    """Unique (ilat, ilon) cells within +-radius of each input cell (longitude periodic, latitude clipped)."""
    cells = np.asarray(cells, dtype="int64").reshape(-1, 2)
    if radius <= 0 or len(cells) == 0:
        return np.unique(cells, axis=0)
    d = np.arange(-radius, radius + 1)
    di, dj = np.meshgrid(d, d, indexing="ij")
    ii = cells[:, :1] + di.ravel()[None, :]
    jj = (cells[:, 1:] + dj.ravel()[None, :]) % n_lon
    keep = (ii >= 0) & (ii < n_lat)
    return np.unique(np.stack([ii[keep], jj[keep]], axis=1), axis=0)


def fixed_cells(points: dict[str, tuple[float, float]], grid_lat=gefs.LAT, grid_lon=gefs.LON) -> pd.DataFrame:
    """point_id, lat, lon, ilat, ilon, grid_lat, grid_lon for a dict of fixed points."""
    ids = list(points)
    if not ids:
        return pd.DataFrame(columns=["point_id", "lat", "lon", "ilat", "ilon", "grid_lat", "grid_lon"])
    lat = np.array([points[k][0] for k in ids])
    lon = np.array([points[k][1] for k in ids])
    ilat, ilon = nearest_cell(lat, lon, grid_lat, grid_lon)
    return pd.DataFrame({"point_id": ids, "lat": lat, "lon": lon, "ilat": ilat, "ilon": ilon,
                         "grid_lat": np.asarray(grid_lat)[ilat], "grid_lon": np.asarray(grid_lon)[ilon]})


def contrail_fixed_points(grid_lat=gefs.LAT, grid_lon=gefs.LON) -> pd.DataFrame:
    """Fixed points of the ``contrails`` job: Spanish IGRA2 stations and route samples, with ``kind``."""
    st = fixed_cells(IGRA_SPAIN, grid_lat, grid_lon).assign(kind="station")
    rt = fixed_cells(route_points(), grid_lat, grid_lon).assign(kind="route")
    return pd.concat([st, rt], ignore_index=True)


def route_fixed_points(grid_lat=gefs.LAT, grid_lon=gefs.LON) -> pd.DataFrame:
    """Fixed points of the ``icing_cat`` job: route samples only (PIREP cells are dynamic)."""
    return fixed_cells(route_points(), grid_lat, grid_lon).assign(kind="route")


def box_cells(box: dict[str, float] = IBERIAN_BOX, grid_lat=gefs.LAT, grid_lon=gefs.LON) -> np.ndarray:
    """(n, 2) array of (ilat, ilon) of every grid point inside the box (inclusive)."""
    glat = np.asarray(grid_lat, dtype="float64")
    glon = (np.asarray(grid_lon, dtype="float64") + 180.0) % 360.0 - 180.0
    ii = np.flatnonzero((glat >= box["lat_min"]) & (glat <= box["lat_max"]))
    jj = np.flatnonzero((glon >= box["lon_min"]) & (glon <= box["lon_max"]))
    return np.stack(np.meshgrid(ii, jj, indexing="ij"), axis=-1).reshape(-1, 2)


def load_dynamic_points(path: Path) -> pd.DataFrame:
    """Read ``lat``, ``lon``, ``time`` only (parquet or CSV); rows with a missing value are dropped."""
    cols = ["lat", "lon", "time"]
    path = Path(path)
    if path.suffix == ".parquet":
        df = pd.read_parquet(path, columns=cols)
    else:
        df = pd.read_csv(path, usecols=cols)
    df["time"] = pd.to_datetime(df["time"], utc=True)
    return df.dropna().reset_index(drop=True)


def dynamic_cells(points: pd.DataFrame, valid_time: pd.Timestamp, tol_h: float, radius: int,
                  grid_lat=gefs.LAT, grid_lon=gefs.LON) -> np.ndarray:
    """Cells of the points within +-tol_h hours of ``valid_time``, expanded by ``radius`` cells."""
    dt = (points["time"] - valid_time).abs() <= pd.Timedelta(hours=tol_h)
    sub = points.loc[dt]
    if sub.empty:
        return np.empty((0, 2), dtype="int64")
    ilat, ilon = nearest_cell(sub["lat"].to_numpy(), sub["lon"].to_numpy(), grid_lat, grid_lon)
    return expand_neighbourhood(np.stack([ilat, ilon], axis=1), radius, len(grid_lat), len(grid_lon))


def frame_sha(df: pd.DataFrame) -> str:
    """Short content hash of a points table (recorded in the output metadata)."""
    h = hashlib.sha256(pd.util.hash_pandas_object(df, index=False).values.tobytes())
    return h.hexdigest()[:16]


# CONUS box of the upper-air audit (docs/sources_upper_air.md section 2.1; scripts/audit_upper_air.py).
CONUS_BOX = {"lat_min": 24.0, "lat_max": 50.0, "lon_min": -125.0, "lon_max": -66.0}
PIREP_COLUMNS = ["valid", "lat", "lon", "fl_ft", "dup"]  # the only columns read from the PIREP files


def pirep_points(pirep_files: list[Path], p_max_hpa: float = 850.0, p_min_hpa: float = 150.0,
                 box: dict[str, float] = CONUS_BOX) -> pd.DataFrame:
    """Dynamic points (lat, lon, time) from the monthly PIREP parquet files of ``awr.sources.pirep``.

    Keeps reports inside ``box`` whose flight level maps (ISA) into [p_min, p_max] hPa, drops rows flagged
    ``dup`` and rows without position or level.  Reads only :data:`PIREP_COLUMNS`: no intensity column is
    opened (phase-4 plan, section 8).  The ISA mapping is :func:`awr.physics.thermo.flight_level_to_pressure`.
    """
    from awr.physics.thermo import flight_level_to_pressure

    frames = [pd.read_parquet(p, columns=PIREP_COLUMNS) for p in sorted(pirep_files)]
    if not frames:
        return pd.DataFrame({"lat": [], "lon": [], "time": pd.Series([], dtype="datetime64[ns, UTC]")})
    df = pd.concat(frames, ignore_index=True)
    df = df.loc[~df["dup"].fillna(False).astype(bool)].dropna(subset=["valid", "lat", "lon", "fl_ft"])
    p = flight_level_to_pressure(df["fl_ft"].to_numpy(dtype="float64") / 100.0) / 100.0
    keep = ((p <= p_max_hpa) & (p >= p_min_hpa)
            & df["lat"].between(box["lat_min"], box["lat_max"]).to_numpy()
            & df["lon"].between(box["lon_min"], box["lon_max"]).to_numpy())
    out = df.loc[keep, ["lat", "lon", "valid"]].rename(columns={"valid": "time"})
    out["time"] = pd.to_datetime(out["time"], utc=True)
    return out.sort_values("time", kind="stable").reset_index(drop=True)
