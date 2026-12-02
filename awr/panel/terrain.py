"""Phase 7 panel, task T11: the terrain under the vertical section of the Route screen.

Source: ETOPO 2022 Global Relief Model, 60 arc-second grid (bedrock elevation), NOAA National Centers for Environmental Information, public
domain (DOI 10.25921/fd45-gt74).  ``scripts/phase7_panel_terrain.py fetch`` downloads the panel's domain (26-45 N, 20 W-6 E, about 2 million
cells, 3 MB) from the NCEI THREDDS server by OPeNDAP into ``$AWR_DATA_DIR/static/etopo/`` and records source, date, licence and SHA-256.

For the site the grid is made coarser, **taking the highest cell** of every 0.05 degree box (3 x 3 cells of the source), so that the profile
never hides a summit (a mean would lower the Teide from 3 718 m to about 2 900 m); the sea is 0 (bathymetry is not terrain).  It is written
as ``static/terrain`` (int16 metres, row 0 the northern row, like the upper-air grids) and sampled in the browser along the great circle.
Read only; nothing else of the repository is touched.  Python here is the reference that ``tests/test_panel_terrain.py`` compares with
``web/js/route.js``.
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import numpy as np

from awr.config import DATA_DIR

ETOPO_DIR = DATA_DIR / "static" / "etopo"
NPZ_NAME = "etopo2022_60s_panel_domain.npz"
SOURCE_NAME = "SOURCE.json"
DOMAIN = {"lat_min": 26.0, "lat_max": 45.0, "lon_min": -20.0, "lon_max": 6.0}  # the panel's display domain (upper_display.DOMAIN)
STEP_SRC = 1.0 / 60.0  # the source grid: 60 arc-seconds, cell centres at (k + 0.5) / 60 degrees
STEP = 0.05  # the grid of the site
M_TO_FL = 3.28084 / 100.0  # metres to flight levels (hundreds of feet)


def source_indices() -> tuple[int, int, int, int]:
    """Row and column index ranges (inclusive) of the domain in the global 10800 x 21600 grid (rows from 90 S, columns from 180 W)."""
    i0 = int(np.floor((DOMAIN["lat_min"] + 90.0) * 60.0))
    i1 = int(np.floor((DOMAIN["lat_max"] + 90.0) * 60.0))
    j0 = int(np.floor((DOMAIN["lon_min"] + 180.0) * 60.0))
    j1 = int(np.floor((DOMAIN["lon_max"] + 180.0) * 60.0))
    return i0, i1, j0, j1


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_etopo(folder: Path | None = None) -> dict | None:
    """The downloaded subset: ``{z (int16 m, south to north), lat, lon (cell centres), source}``; ``None`` if it is not there."""
    folder = Path(folder) if folder else ETOPO_DIR
    path = folder / NPZ_NAME
    if not path.is_file():
        return None
    with np.load(path) as f:
        out = {"z": f["z"], "lat": f["lat"], "lon": f["lon"]}
    src = folder / SOURCE_NAME
    out["source"] = json.loads(src.read_text()) if src.is_file() else {}
    return out


def etopo_at(etopo: dict, lat: float, lon: float) -> float:
    """Bilinear elevation (m) of the 60-arc-second grid at (lat, lon): the unsmoothed source (used for the two airports without AIP elevation)."""
    la, lo, z = etopo["lat"], etopo["lon"], etopo["z"].astype(float)
    gi = (lat - la[0]) / STEP_SRC
    gj = (lon - lo[0]) / STEP_SRC
    i0, j0 = int(np.clip(np.floor(gi), 0, len(la) - 2)), int(np.clip(np.floor(gj), 0, len(lo) - 2))
    fi, fj = float(np.clip(gi - i0, 0, 1)), float(np.clip(gj - j0, 0, 1))
    return float((1 - fi) * (1 - fj) * z[i0, j0] + (1 - fi) * fj * z[i0, j0 + 1] + fi * (1 - fj) * z[i0 + 1, j0] + fi * fj * z[i0 + 1, j0 + 1])


def panel_grid(etopo: dict) -> dict:
    """The grid of the site: the highest cell of every 0.05 degree box, sea at 0.  ``{domain, z}``; row 0 is 45.0 N, column 0 is 20.0 W."""
    nlat = int(round((DOMAIN["lat_max"] - DOMAIN["lat_min"]) / STEP)) + 1
    nlon = int(round((DOMAIN["lon_max"] - DOMAIN["lon_min"]) / STEP)) + 1
    z = np.maximum(etopo["z"], 0).astype(np.int16)
    la, lo = etopo["lat"], etopo["lon"]
    out = np.zeros((nlat, nlon), dtype=np.int16)
    # nearest source cell of each node, plus its eight neighbours (the 0.05 box is 3 cells wide)
    ci = np.rint((DOMAIN["lat_max"] - STEP * np.arange(nlat) - la[0]) / STEP_SRC).astype(int)
    cj = np.rint((DOMAIN["lon_min"] + STEP * np.arange(nlon) - lo[0]) / STEP_SRC).astype(int)
    for di in (-1, 0, 1):
        ii = np.clip(ci + di, 0, len(la) - 1)
        for dj in (-1, 0, 1):
            jj = np.clip(cj + dj, 0, len(lo) - 1)
            out = np.maximum(out, z[np.ix_(ii, jj)])
    return {"domain": {**DOMAIN, "step": STEP, "nlat": nlat, "nlon": nlon}, "z": out}


def sample_m(grid: dict, lat: float, lon: float) -> float:
    """Bilinear elevation (m) of the site grid at (lat, lon): the reference of ``AWR.terrain.elevationAt`` in ``route.js``; 0 outside it."""
    d, z = grid["domain"], grid["z"].astype(float)
    gi, gj = (d["lat_max"] - lat) / d["step"], (lon - d["lon_min"]) / d["step"]
    if not (0 <= gi <= d["nlat"] - 1 and 0 <= gj <= d["nlon"] - 1):
        return 0.0
    i0, j0 = min(d["nlat"] - 2, int(np.floor(gi))), min(d["nlon"] - 2, int(np.floor(gj)))
    fi, fj = gi - i0, gj - j0
    return float((1 - fi) * (1 - fj) * z[i0, j0] + (1 - fi) * fj * z[i0, j0 + 1] + fi * (1 - fj) * z[i0 + 1, j0] + fi * fj * z[i0 + 1, j0 + 1])


def terrain_static(folder: Path | None = None) -> dict | None:
    """The file ``static/terrain`` of the site (``None`` if the subset was not downloaded: the section then has no terrain)."""
    et = load_etopo(folder)
    if et is None:
        return None
    g = panel_grid(et)
    src = et["source"]
    return {"schema": 1, "kind": "terrain", "domain": g["domain"], "unit": "m", "order": "north to south, west to east, int16 little endian",
            "z": base64.b64encode(np.ascontiguousarray(g["z"].astype("<i2")).tobytes()).decode("ascii"),
            "source": {"name": "ETOPO 2022 Global Relief Model, 60 arc-second (bedrock elevation)", "publisher": "NOAA National Centers for Environmental Information",
                       "doi": "10.25921/fd45-gt74", "licence": "public domain (U.S. Government work)", "fetched": src.get("fetched"),
                       "sha256": src.get("npz_sha256"), "resample": "highest cell of each 0.05 degree box; sea = 0"}}


def airport_elevations(runways: dict, coords: dict[str, tuple[float, float]], folder: Path | None = None) -> dict[str, dict]:
    """``{icao: {"m": elevation, "src": "AIP" | "ETOPO"}}``: the highest threshold or touchdown-zone elevation of the AIP runway table (the
    aerodrome elevation is the highest point of the landing area); for LEMD and LEMG, which the AIP file of the repository does not carry, the
    unsmoothed ETOPO elevation at the reference point."""
    et = load_etopo(folder)
    out: dict[str, dict] = {}
    for icao, (lat, lon) in coords.items():
        ends = (runways.get(icao) or {}).get("ad_2_12", {}).get("ends", [])
        vals = [x for e in ends for x in (e.get("thr_elev_m"), e.get("tdz_elev_m")) if x is not None]
        if vals:
            out[icao] = {"m": round(float(max(vals)), 1), "src": "AIP"}
        elif et is not None:
            out[icao] = {"m": round(max(0.0, etopo_at(et, lat, lon)), 1), "src": "ETOPO"}
    return out
