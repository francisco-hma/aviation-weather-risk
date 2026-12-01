"""OpenSky Trino historical state vectors (phase 6, step 3, ``v0.6.2``): modelled traffic exposure.

Protocol: ``docs/phase6_opensky_addendum.md`` (frozen before the first query). At most 40 valid hours at
12 UTC in the test years, chosen by a rule on the forecasts only (season x tercile of forecast ISSR area);
one query per hour, in series, always filtering the ``hour`` partition, over the Iberian box and the cruise
altitude, one point per aircraft and minute aggregated in SQL. Output: km flown per model level and class
of P(ISSR), and the km that would be avoided by moving to the adjacent model level.

Everything computed here is **modelled exposure, not observed contrails**: P(ISSR) is the frozen step-1 L1
forecast, traffic is what the aircraft flew, and nothing is scored against an observation. No OpenSky data
are redistributed; only aggregates and figures leave ``$AWR_DATA_DIR``.

This module has no network code except :func:`run_query`, which imports ``pyopensky`` lazily. Credentials
are never read here: ``pyopensky`` finds its own configuration.

Data: OpenSky Network, https://opensky-network.org ; Schafer, M., Strohmeier, M., Lenders, V., Martinovic,
I., Wilhelm, M. "Bringing Up OpenSky: A Large-scale ADS-B Sensor Network for Research", IPSN 2014.
"""

from __future__ import annotations

import hashlib
import math
import time
from collections.abc import Sequence

import numpy as np
import pandas as pd

BOX = (
    35.0,
    44.5,
    -10.0,
    4.5,
)  # lat_min, lat_max, lon_min, lon_max: the extraction box of step 1 (0.5 deg cells)
LEVELS = (300, 250, 200)  # model levels, hPa
WINDOW_HPA = (
    25.0  # a point belongs to level L when its pressure is within L +- 25 hPa (the frozen event window)
)
P_CRUISE_HPA = (175.0, 325.0)  # union of the three windows
ALT_QUERY_M = (
    8400.0,
    12900.0,
)  # generous SQL filter on barometric altitude; the exact window is applied here
MIN_POINTS = 3000  # a valid hour has at least this many aircraft-minute points in the box at cruise
ADJACENT = {300: (250,), 250: (300, 200), 200: (250,)}  # adjacent model levels (50 hPa, about 1.8 km)
CLASS_EDGES = (
    0.10,
    0.25,
    0.50,
)  # P(ISSR) classes: <0.10, 0.10-0.25, 0.25-0.50, >=0.50 (L1 never exceeds 0.85)
CLASS_LABELS = ("<0.10", "0.10-0.25", "0.25-0.50", ">=0.50")
THR_MAIN = 0.50  # "likely ISSR" for the avoidable-km count
THR_SENS = (0.25, 0.40)
SEASONS = {12: "DJF", 1: "DJF", 2: "DJF", 3: "MAM", 4: "MAM", 5: "MAM", 6: "JJA", 7: "JJA", 8: "JJA",
           9: "SON", 10: "SON", 11: "SON"}  # fmt: skip
SELECTION_SALT = "awr-opensky-20261201"
LABEL = "modelled exposure, not observed contrails"
ATTRIBUTION = (
    "Traffic: OpenSky Network (https://opensky-network.org), Trino historical database; "
    "Schafer, Strohmeier, Lenders, Martinovic, Wilhelm, IPSN 2014."
)


# ------------------------------------------------------------------------------------------ geometry
def isa_pressure_hpa(h_m) -> np.ndarray:
    """ICAO standard-atmosphere pressure (hPa) at geopotential altitude ``h_m`` (m), up to 20 km."""
    h = np.asarray(h_m, dtype="float64")
    tropo = 1013.25 * (1.0 - 2.25577e-5 * h) ** 5.25588
    strat = 226.3206 * np.exp(-(h - 11000.0) / 6341.62)
    return np.where(h <= 11000.0, tropo, strat)


def level_of_pressure(p_hpa) -> np.ndarray:
    """Model level (300/250/200) whose window contains the pressure, else 0."""
    p = np.asarray(p_hpa, dtype="float64")
    out = np.zeros(p.shape, dtype="int16")
    for lv in LEVELS:
        out[(p >= lv - WINDOW_HPA) & (p < lv + WINDOW_HPA)] = lv
    return out


def grid_index(lat, lon) -> tuple[np.ndarray, np.ndarray]:
    """GEFS 0.5 degree cell of a point: (ilat, ilon) with lat = 90 - 0.5 ilat and lon = 0.5 ilon (0-360)."""
    ilat = np.rint((90.0 - np.asarray(lat, dtype="float64")) / 0.5).astype("int64")
    ilon = np.rint((np.asarray(lon, dtype="float64") % 360.0) / 0.5).astype("int64") % 720
    return ilat, ilon


def p_class(p) -> np.ndarray:
    """Class index 0..3 of P(ISSR); -1 where P is not finite."""
    p = np.asarray(p, dtype="float64")
    c = np.searchsorted(np.asarray(CLASS_EDGES), p, side="right")
    return np.where(np.isfinite(p), c, -1)


# ------------------------------------------------------------------------------------------ the query
def hour_unix(hour) -> int:
    return int(pd.Timestamp(hour).tz_convert("UTC").timestamp())


def _literal(ts: pd.Timestamp, kind: str) -> str:
    if kind == "int":
        return str(hour_unix(ts))
    t = pd.Timestamp(ts).tz_convert("UTC")
    return (
        f"TIMESTAMP '{t:%Y-%m-%d %H:%M:%S} UTC'"
        if kind == "timestamptz"
        else f"TIMESTAMP '{t:%Y-%m-%d %H:%M:%S}'"
    )


def build_query(hour, hour_kind: str = "int", time_kind: str = "int", box=BOX, alt_m=ALT_QUERY_M) -> str:
    """One query for one valid hour: partition filter on ``hour`` first, Iberian box, barometric altitude,
    airborne, one row per aircraft and minute (the identifier is only a grouping key and is not selected).

    ``hour_kind`` / ``time_kind`` are ``int`` (unix seconds) or ``timestamp`` / ``timestamptz``, read from
    ``DESCRIBE state_vectors_data4`` by :func:`run_query`."""
    la0, la1, lo0, lo1 = box
    hr = _literal(pd.Timestamp(hour), hour_kind)
    minute = "floor(time / 60) * 60" if time_kind == "int" else "date_trunc('minute', time)"
    return (
        f"SELECT {minute} AS minute, avg(lat) AS lat, avg(lon) AS lon, avg(baroaltitude) AS baroalt, "
        f"avg(velocity) AS gs, count(*) AS n\n"
        f"FROM state_vectors_data4\n"
        f"WHERE hour = {hr}\n"
        f"  AND lat BETWEEN {la0} AND {la1} AND lon BETWEEN {lo0} AND {lo1}\n"
        f"  AND baroaltitude BETWEEN {alt_m[0]:.0f} AND {alt_m[1]:.0f}\n"
        f"  AND onground = false AND velocity IS NOT NULL\n"
        f"GROUP BY icao24, {minute}"
    )


def column_kinds(describe: pd.DataFrame) -> dict[str, str]:
    """``hour`` and ``time`` types of ``DESCRIBE state_vectors_data4`` as ``int`` / ``timestamp`` / ``timestamptz``."""
    d = describe.copy()
    d.columns = [str(c).lower() for c in d.columns]
    name, typ = d.columns[0], d.columns[1]
    out = {}
    for col in ("hour", "time"):
        t = str(d.loc[d[name].astype(str).str.lower() == col, typ].iloc[0]).lower()
        out[col] = "timestamptz" if "with time zone" in t else "timestamp" if "timestamp" in t else "int"
    return out


def run_query(hour, trino=None, kinds: dict | None = None) -> tuple[pd.DataFrame, dict]:
    """Run the single query of one hour (serial use only). Returns (aggregated points, log row).

    Never more than one query at a time: the caller loops in series. ``pyopensky`` is imported here, so the
    module (and its tests) need no network or credentials. ``DESCRIBE`` is a metadata call (no table scan);
    pass its result as ``kinds`` to make it once per run."""
    if trino is None:
        from pyopensky.trino import Trino

        trino = Trino()
    if kinds is None:
        kinds = column_kinds(trino.query("DESCRIBE state_vectors_data4", cached=False))
    sql = build_query(hour, kinds["hour"], kinds["time"])
    t0 = time.monotonic()
    df = trino.query(sql, cached=False)
    secs = time.monotonic() - t0
    return tidy(df), {"seconds": round(secs, 1), "rows": int(len(df)), "kinds": kinds}


def tidy(df: pd.DataFrame) -> pd.DataFrame:
    """Plain float64 / int64 columns (``pyopensky`` returns pyarrow-backed dtypes); ``minute`` in unix s."""
    d = df.copy()
    if not len(d):
        return pd.DataFrame(
            {c: pd.Series(dtype="float64") for c in ("minute", "lat", "lon", "baroalt", "gs", "n")}
        )
    m = d["minute"]
    if pd.api.types.is_datetime64_any_dtype(m) or "timestamp" in str(m.dtype).lower():
        m = (pd.to_datetime(m, utc=True) - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds()
    d["minute"] = m.astype("float64").astype("int64")
    for c in ("lat", "lon", "baroalt", "gs", "n"):
        d[c] = d[c].astype("float64")
    return d[["minute", "lat", "lon", "baroalt", "gs", "n"]].reset_index(drop=True)


# --------------------------------------------------------------------------------------- aggregation
def cruise_points(df: pd.DataFrame) -> pd.DataFrame:
    """Aircraft-minute points inside the cruise window with the model level and the km flown in the minute
    (ground speed x 60 s). Points outside 175-325 hPa (ISA pressure of the barometric altitude) are dropped."""
    if not len(df):
        return df.assign(p_hpa=[], level_hpa=[], km=[]).iloc[0:0]
    d = df.copy()
    d["p_hpa"] = isa_pressure_hpa(d["baroalt"].to_numpy(float))
    d["level_hpa"] = level_of_pressure(d["p_hpa"].to_numpy(float))
    d = d[d["level_hpa"] > 0].copy()
    d["km"] = d["gs"].to_numpy(float) * 60.0 / 1000.0
    d = d[np.isfinite(d["km"]) & (d["km"] > 0)]
    return d.reset_index(drop=True)


def pgrid_lookup(pg: pd.DataFrame):
    """(ilat0, ilon0, array P[ilat-ilat0, ilon, level index]) from rows (ilat, ilon, level_hpa, p)."""
    lat0 = int(pg["ilat"].min())
    nlat = int(pg["ilat"].max()) - lat0 + 1
    arr = np.full((nlat, 720, len(LEVELS)), np.nan)
    li = pg["level_hpa"].map({lv: k for k, lv in enumerate(LEVELS)}).to_numpy()
    arr[pg["ilat"].to_numpy() - lat0, pg["ilon"].to_numpy() % 720, li] = pg["p"].to_numpy(float)
    return lat0, arr


def attach_forecast(pts: pd.DataFrame, pg: pd.DataFrame) -> pd.DataFrame:
    """Add to each point the P(ISSR) of its own level (``p_own``) and of the adjacent levels (``p_up`` the
    next level of lower pressure, ``p_dn`` the next of higher pressure; NaN beyond 300/200), and the
    lowest adjacent P (``p_adj_min``) with its direction. Points whose cell has no forecast keep NaN."""
    lat0, arr = pgrid_lookup(pg)
    ilat, ilon = grid_index(pts["lat"].to_numpy(float), pts["lon"].to_numpy(float))
    ok = (ilat >= lat0) & (ilat < lat0 + arr.shape[0])
    p3 = np.full((len(pts), len(LEVELS)), np.nan)
    p3[ok] = arr[ilat[ok] - lat0, ilon[ok]]
    k = pts["level_hpa"].map({lv: i for i, lv in enumerate(LEVELS)}).to_numpy()
    r = np.arange(len(pts))
    out = pts.copy()
    out["p_own"] = p3[r, k]
    # LEVELS is ordered 300, 250, 200 hPa: index k+1 is the level of lower pressure (higher altitude)
    up = np.where(k < len(LEVELS) - 1, p3[r, np.minimum(k + 1, len(LEVELS) - 1)], np.nan)
    dn = np.where(k > 0, p3[r, np.maximum(k - 1, 0)], np.nan)
    out["p_up"], out["p_dn"] = up, dn
    both = np.stack([up, dn], axis=1)
    with np.errstate(all="ignore"):
        out["p_adj_min"] = np.where(
            np.isnan(both).all(axis=1), np.nan, np.nanmin(np.where(np.isnan(both), np.inf, both), axis=1)
        )
    out.loc[~np.isfinite(out["p_adj_min"]), "p_adj_min"] = np.nan
    out["class"] = p_class(out["p_own"].to_numpy())
    return out


def exposure_tables(pts: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Aggregates of one hour (or of many hours concatenated, with an ``hour`` column):

    * ``km``: km and points by level x P class (class -1 = no forecast for the cell);
    * ``avoid``: for each threshold, km flown at P >= thr at the own level, and of those the km for which at
      least one adjacent model level has P < thr (``km_avoidable``), split by direction (the adjacent level
      of lower pressure, ``up``, or of higher pressure, ``dn``; both-available counted once in the total);
    * ``expected``: expected-ISSR km = sum of km x P at the own level, and the reduction if every point
      moved to its lowest-P adjacent level when that is lower (``km_x_p_own``, ``km_x_p_best``)."""
    p = pts.copy()
    if "hour" not in p:
        p["hour"] = 0
    km = p.groupby(["hour", "level_hpa", "class"]).agg(km=("km", "sum"), points=("km", "size")).reset_index()
    rows = []
    for thr in (THR_MAIN, *THR_SENS):
        hi = p[p["p_own"] >= thr]
        has_adj = hi["p_adj_min"].notna()
        low_up = hi["p_up"] < thr
        low_dn = hi["p_dn"] < thr
        low_any = hi["p_adj_min"] < thr
        tmp = pd.DataFrame(
            {"hour": hi["hour"], "level_hpa": hi["level_hpa"], "km_high": hi["km"],
             "km_avoidable": hi["km"].where(low_any, 0.0),
             "km_avoidable_up": hi["km"].where(low_up, 0.0),
             "km_avoidable_dn": hi["km"].where(low_dn, 0.0),
             "km_with_adjacent": hi["km"].where(has_adj, 0.0)}
        )  # fmt: skip
        g = tmp.groupby(["hour", "level_hpa"]).sum().reset_index()
        g.insert(2, "threshold", thr)
        rows.append(g)
    avoid = pd.concat(rows, ignore_index=True)
    ok = p["p_own"].notna()
    best = np.fmin(p["p_own"], p["p_adj_min"].fillna(np.inf))
    pe = p[ok].assign(km_x_p_own=p.loc[ok, "km"] * p.loc[ok, "p_own"], km_x_p_best=p.loc[ok, "km"] * best[ok])
    expected = (
        pe.groupby(["hour", "level_hpa"]).agg(km=("km", "sum"), km_x_p_own=("km_x_p_own", "sum"),
                                              km_x_p_best=("km_x_p_best", "sum")).reset_index()
    )  # fmt: skip
    return {"km": km, "avoid": avoid, "expected": expected}


def bootstrap_ratio(num: Sequence[float], den: Sequence[float], n: int = 2000, seed: int = 20261201):
    """Ratio of sums over hours with a percentile bootstrap over hours (the hour is the sampling unit):
    (estimate, low, high) at 95 %. A description of how much hours differ, not a test."""
    a, b = np.asarray(num, float), np.asarray(den, float)
    if len(a) == 0 or b.sum() == 0:
        return float("nan"), float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(a), size=(n, len(a)))
    with np.errstate(all="ignore"):
        r = a[idx].sum(axis=1) / b[idx].sum(axis=1)
    return float(a.sum() / b.sum()), float(np.nanpercentile(r, 2.5)), float(np.nanpercentile(r, 97.5))


# ------------------------------------------------------------------------------------ hour selection
def season_of(valid_time) -> pd.Series:
    return pd.to_datetime(pd.Series(valid_time), utc=True).dt.month.map(SEASONS).reset_index(drop=True)


def selection_hash(valid_time) -> str:
    """Fixed pseudo-random order inside a stratum: sha256 of the salt and the valid time (no traffic info)."""
    return hashlib.sha256(f"{SELECTION_SALT}|{pd.Timestamp(valid_time).isoformat()}".encode()).hexdigest()


def forecast_area(pg: pd.DataFrame, level: int = 250, thr: float = THR_MAIN) -> float:
    """Share of the box (cos-latitude weights) with P(ISSR) >= thr at ``level``: the forecast ISSR area."""
    g = pg[pg["level_hpa"] == level]
    lat = 90.0 - 0.5 * g["ilat"].to_numpy(float)
    w = np.cos(np.radians(lat))
    ok = g["p"].notna().to_numpy()
    return float((w[ok] * (g["p"].to_numpy()[ok] >= thr)).sum() / w[ok].sum()) if ok.any() else float("nan")


def select_hours(cand: pd.DataFrame, per_cell: int = 3, n_spare: int = 3) -> pd.DataFrame:
    """The frozen selection rule. ``cand`` has ``valid_time`` and ``area`` (forecast ISSR area) only.

    Season (DJF/MAM/JJA/SON of the valid month) x tercile of area within the season (rank by area, ties by
    :func:`selection_hash`; the lowest third is ``low``). Inside each of the 12 cells the candidates are
    ordered by :func:`selection_hash`; the first ``per_cell`` are ``selected`` and the next ``n_spare`` are
    ``spare``, used in that order when a selected hour has no valid OpenSky data."""
    c = cand.copy()
    c["valid_time"] = pd.to_datetime(c["valid_time"], utc=True)
    c["season"] = season_of(c["valid_time"]).to_numpy()
    c["hash"] = [selection_hash(v) for v in c["valid_time"]]
    parts = []
    for s, g in c.groupby("season"):
        g = g.sort_values(["area", "hash"]).reset_index(drop=True)
        n = len(g)
        g["tercile"] = np.where(
            np.arange(n) < n / 3, "low", np.where(np.arange(n) < 2 * n / 3, "mid", "high")
        )
        parts.append(g)
    c = pd.concat(parts, ignore_index=True).sort_values(["season", "tercile", "hash"])
    c["order"] = c.groupby(["season", "tercile"]).cumcount()
    c["role"] = np.where(
        c["order"] < per_cell, "selected", np.where(c["order"] < per_cell + n_spare, "spare", "")
    )
    c = c[c["role"] != ""].copy()
    return c.reset_index(drop=True)[["valid_time", "season", "tercile", "area", "order", "role", "hash"]]


def km_haversine(lat1, lon1, lat2, lon2) -> float:
    """Great-circle distance (km), used by tests."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (
        math.sin((p2 - p1) / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371.0 * math.asin(math.sqrt(a))
