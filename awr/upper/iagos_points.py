"""Cells and init days of the ``icing_iagos`` job: IAGOS profile layers -> GEFS points (phase-4 IAGOS addendum).

Only position, time and pressure of the profile samples are read (never a temperature or a humidity).  A
*layer* is the set of samples of one profile (flight + ascent / descent) with pressure in ``(p - 50, p]``
hPa for ``p = 850, 800 ... 450``; the last layer includes 400.0 hPa.  Its centre is the mean latitude,
longitude and time of its samples with a valid pressure (flag 0) and a position, rounded to the centre of
the GEFS 0.5 deg cell (:func:`awr.upper.points.nearest_cell`).  The points are the dynamic points of the
extractor (``lat``, ``lon``, ``time``); ``tol_h = 3`` and ``radius = 1`` are applied there.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from awr.upper import gefs, points as pts

LAYER_BOTTOMS = (850, 800, 750, 700, 650, 600, 550, 500, 450)  # nominal bottom pressure of each layer (hPa)
COLUMNS = ["flight", "time", "lat", "lon", "p_hpa", "p_flag", "phase"]  # the only columns read
LEADS_H = (24, 30, 36, 42, 48)
TOL_H = 3.0
FIRST_INIT, LAST_INIT = date(2022, 4, 4), date(2024, 12, 31)


def layer_of(p_hpa: np.ndarray) -> np.ndarray:
    """Bottom pressure of the 50 hPa layer of each sample, 0 outside 400-850 hPa (400.0 belongs to 450)."""
    p = np.asarray(p_hpa, dtype="float64")
    bottom = 50.0 * np.ceil(p / 50.0)
    bottom = np.where(p == 400.0, 450.0, bottom)
    ok = np.isfinite(p) & (bottom >= 450.0) & (bottom <= 850.0)
    return np.where(ok, bottom, 0).astype(int)


def build_layers(profile_files: list[Path]) -> pd.DataFrame:
    """One row per (profile, layer): ``profile`` (flight + A/D), ``layer`` (bottom hPa), ``lat``, ``lon``,
    ``time`` (centre), ``n`` samples, ``ilat``, ``ilon``, ``grid_lat``, ``grid_lon``."""
    frames = [pd.read_parquet(f, columns=COLUMNS) for f in sorted(profile_files)]
    d = pd.concat(frames, ignore_index=True)
    d = d.loc[d["phase"].isin(("ascent", "descent")) & (d["p_flag"] == 0)].dropna(subset=["lat", "lon", "p_hpa", "time"])
    d = d.assign(layer=layer_of(d["p_hpa"].to_numpy()))
    d = d.loc[d["layer"] > 0]
    d["profile"] = d["flight"].astype(str) + np.where(d["phase"] == "ascent", "A", "D")
    d["t_ns"] = d["time"].dt.tz_convert("UTC").dt.tz_localize(None).astype("datetime64[ns]").astype("int64")
    g = d.groupby(["profile", "layer"], sort=True).agg(lat=("lat", "mean"), lon=("lon", "mean"), t_ns=("t_ns", "mean"),
                                                         n=("lat", "size")).reset_index()
    g["time"] = pd.to_datetime(g["t_ns"].round().astype("int64"), utc=True).astype("datetime64[ns, UTC]")
    ilat, ilon = pts.nearest_cell(g["lat"].to_numpy(), g["lon"].to_numpy())
    g["ilat"], g["ilon"] = ilat, ilon
    g["grid_lat"] = gefs.LAT[ilat]
    g["grid_lon"] = ((gefs.LON[ilon] + 180.0) % 360.0) - 180.0
    return g.drop(columns="t_ns")


def dynamic_points(layers: pd.DataFrame) -> pd.DataFrame:
    """``lat``, ``lon``, ``time`` (cell centre, layer-centre time), one row per layer, sorted by time."""
    out = layers[["grid_lat", "grid_lon", "time"]].rename(columns={"grid_lat": "lat", "grid_lon": "lon"})
    return out.sort_values(["time", "lat", "lon"], kind="stable").reset_index(drop=True)


def pairs(times: pd.Series, leads=LEADS_H, tol_h: float = TOL_H, first: date = FIRST_INIT,
          last: date = LAST_INIT) -> pd.DataFrame:
    """(init day, lead) pairs for which some layer time lies within ``tol_h`` of init + lead (00 UTC runs)."""
    t = pd.DatetimeIndex(pd.to_datetime(times, utc=True)).tz_convert("UTC").tz_localize(None)
    rows = []
    for lead in leads:
        x = t - pd.Timedelta(hours=lead)
        day = x.floor("D")
        for cand in (day, day + pd.Timedelta(days=1)):
            ok = np.abs((x - cand) / pd.Timedelta(hours=1)) <= tol_h
            rows.append(pd.DataFrame({"init": cand[ok], "lead_h": lead}))
    out = pd.concat(rows, ignore_index=True).drop_duplicates()
    out = out.loc[(out["init"] >= pd.Timestamp(first)) & (out["init"] <= pd.Timestamp(last))]
    return out.sort_values(["init", "lead_h"], ignore_index=True)


def init_days(pairs_df: pd.DataFrame) -> list[date]:
    return sorted({d.date() for d in pairs_df["init"]})


def chunk_by_month(days: list[date], pairs_df: pd.DataFrame, max_pairs: int) -> list[list[date]]:
    """Consecutive whole months of init days, each chunk holding at most ``max_pairs`` (init, lead) pairs
    (a single month above the limit is its own chunk): disjoint month files per kernel."""
    per_month: dict[str, list[date]] = {}
    for d in days:
        per_month.setdefault(f"{d:%Y-%m}", []).append(d)
    n_pairs = pairs_df.groupby(pairs_df["init"].dt.strftime("%Y-%m")).size().to_dict()
    chunks, cur, cur_n = [], [], 0
    for m, ds in per_month.items():
        k = int(n_pairs.get(m, 0))
        if cur and cur_n + k > max_pairs:
            chunks.append(cur)
            cur, cur_n = [], 0
        cur += ds
        cur_n += k
    if cur:
        chunks.append(cur)
    return chunks


def write_days(path: Path, days: list[date]) -> None:
    Path(path).write_text("".join(f"{d.isoformat()}\n" for d in days))
