"""Phase 4.1: European proxy verification of the frozen icing models with IAGOS profiles (``v0.4.1``).

Plan: ``phase4-iagos-plan.md`` (pre-registered, outside the repo); protocol frozen in
``results/phase4/iagos/frozen_iagos_protocol.json``; method and results in ``docs/icing_europe.md``.

**The truth is a supercooled-saturation proxy, not icing.**  A 50 hPa layer of an IAGOS ascent or descent
is "yes" when the capacitive hygrometer measures air saturated with respect to liquid water
(``RHL_P1 >= 0.95``) at -20 < T < 0 degC, and "no" when every valid sample is dry (``RHL_P1 < 0.80``) and the
layer's median temperature is below 0 degC.  It measures neither cloud nor ice accretion, and it is partly
circular with a forecast built from GEFS temperature and humidity (hence the references H and W).

Pieces, pure functions on pandas / numpy (the end-to-end run is ``scripts/phase4_iagos.py``):

* **Reader** (:func:`read_l2`): one IAGOS L2 file -> profile samples (ascent before ``index_ascent``,
  descent after ``index_descent``, 400-850 hPa, inside the union box).  With ``truth=False`` it opens only
  ``UTC_time``, ``lat``, ``lon``, ``air_press_AC`` (+ flag) and the file attributes: the geometry and the
  GEFS / ERA5 colocation never see a temperature or a humidity (tested).
* **Layers and truth** (:func:`layer_geometry`, :func:`classify_layers`): rules 1-5 of the plan, events SAT
  (primary), SAT_dura, SAT_todo; every threshold is a parameter so that the declared sensitivities reuse
  the same code.
* **Cases, times and groups** (:func:`make_cases`, :func:`indivisible_groups`): one forecast per layer
  (00 UTC run; 06/12/18 UTC valid -> 30/36/42 h; 00 UTC -> 24 h on even, 48 h on odd day of year),
  issue = run + 6 h, indivisible groups joined by flight, UTC day of observation or run; bootstrap blocks
  are ISO weeks of each group's earliest issue.
* **Colocation** (:func:`colocate`): GEFS member profiles at the layer's nearest cell, levels below the
  control member's surface pressure removed, ln p interpolation to the layer's nominal pressure with the
  phase-4 functions (``awr.icing.member_indices`` / ``summarise``), plus H, W and the 3 x 3 maxima.
* **References** (:func:`climatology_eu`, :func:`pirep_band_climatology`): the retrospective walk-forward
  IAGOS climatology C_EU (labels cut at the issue time) and the logit_C covariate of the frozen US models
  (region "EU" does not exist in the PIREP history, so only the band level carries information).
* **Embargo and purge** (:func:`purge_groups`, :func:`fit_ok`), **learning-curve subsets**
  (:func:`nested_group_subsets`) and the **minimum-sample rule** (:func:`minimum_sample`).
"""

from __future__ import annotations

import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import logit

import awr.icing as I
from awr.physics import thermo
from awr.upper.iagos_points import LAYER_BOTTOMS, layer_of
from awr.upper.schema import IBERIAN_BOX

# ------------------------------------------------------------------------------------- constants (plan)
PROXY_NAME = "supercooled-saturation proxy"
# The thresholds are a design decision of the plan, not derived from an instrument uncertainty: none is
# established for the warm sensor temperatures of these profiles (docs/phase4_iagos_protocol.md, T2).
SAT_HI = 0.95  # saturated: RHL >= 0.95 (design decision)
DRY_LO = 0.80  # dry: RHL < 0.80 (design decision)
T_WIN = (-20.0, 0.0)  # Schultz-Politovich class-1 window (degC), open interval
MIN_VALID = 5  # rule 1
MIN_SAT = 3  # rule 2
FILL = -9999.0
GOOD = 0

# Boxes (lat_min, lat_max, lon_min, lon_max); the first match wins.  Iberia = IBERIAN_BOX of the upper-air
# schema; France = the strip of the phase-6 download; Canaries = the phase-6 area, kept only if it has profiles.
BOXES: dict[str, tuple[float, float, float, float]] = {
    "iberia": (IBERIAN_BOX["lat_min"], IBERIAN_BOX["lat_max"], IBERIAN_BOX["lon_min"], IBERIAN_BOX["lon_max"]),
    "france": (44.0, 52.0, -10.0, 10.0),
    "canaries": (27.5, 35.5, -18.5, -5.0),
}
UNION_BOX = (27.5, 52.0, -18.5, 10.0)  # samples kept by the reader (the same box as the compact tables)
PROFILE_P = (400.0, 850.0)
AIRPORT_GROUPS = ("MAD", "BCN", "LIS", "CDG", "FRA")  # others -> "other" (design choice from the audit table)

LEADS_BY_HOUR = {6: 30, 12: 36, 18: 42}
ISSUE_DELAY = pd.Timedelta(hours=6)  # GEFS 00 UTC available at 06 UTC (awr/pipeline.py)
EMBARGO = pd.Timedelta(days=3)
FIRST_INIT, LAST_INIT = pd.Timestamp("2022-04-04", tz="UTC"), pd.Timestamp("2024-12-31", tz="UTC")
PRIMARY_START = pd.Timestamp("2023-02-01", tz="UTC")  # valid times 2023-02-01 .. 2024-12-31
PRIMARY_END = pd.Timestamp("2025-01-01", tz="UTC")
ORIGINS = tuple(pd.Timestamp(d, tz="UTC") for d in ("2024-03-01", "2024-05-01", "2024-07-01", "2024-09-01", "2024-11-01"))
ROLLING_END = pd.Timestamp("2025-01-01", tz="UTC")
VAL_DAYS = 61  # validation = the 61 days before each origin (design choice, not validated)
MIN_YES_BEFORE_FIRST_ORIGIN = 200
# single partition if the rolling origin is not possible (plan section 6.2)
SINGLE_SPLIT = {
    "train": (pd.Timestamp("2022-04-01", tz="UTC"), pd.Timestamp("2024-05-01", tz="UTC")),
    "val": (pd.Timestamp("2024-05-01", tz="UTC"), pd.Timestamp("2024-09-01", tz="UTC")),
    "test": (pd.Timestamp("2024-09-01", tz="UTC"), pd.Timestamp("2025-01-01", tz="UTC")),
}
# minimum sample for a verdict (plan section 7)
MIN_RULE = {
    "event_times": 20,
    "weeks": 30,
    "yes": 100,
    "no": 100,
    "profiles": 50,
    "class_profiles": 30,
    "class_weeks": 20,
}
LC_SEED0, LC_REPS, LC_SIZES = 20261201, 10, (0.25, 0.5, 0.75, 1.0)
LC_MARGIN = 0.005


# ============================================================================================ reader
def _attr(v) -> str:
    v = np.atleast_1d(v)[0]
    return v.decode() if isinstance(v, bytes) else str(v)


def _arr(f, name: str, dtype="float64") -> np.ndarray:
    ds = f[name]
    sf = ds.attrs.get("scale_factor", None)
    if sf is not None and float(np.atleast_1d(sf)[0]) != 1.0:
        raise ValueError(f"{name}: unexpected scale_factor {sf}")
    a = np.asarray(ds[()], dtype=dtype)
    if np.issubdtype(a.dtype, np.floating):
        a[a <= FILL + 0.5] = np.nan
    return a


def _index(v) -> int:
    return int(_attr(v).split()[0])


def _coord(v) -> tuple[float, float]:
    """``"lon lat"`` attribute -> (lat, lon)."""
    lo, la = (float(x) for x in _attr(v).split()[:2])
    return la, lo


GEOMETRY_VARS = ("UTC_time", "lat", "lon", "air_press_AC", "air_press_AC_validity_flag")
TRUTH_VARS = {  # column -> (variable, validity flag, process flag)
    "t_ac": ("air_temp_AC", "air_temp_AC_validity_flag", None),
    "t_p1": ("air_temp_P1", "air_temp_P1_validity_flag", "air_temp_P1_process_flag"),
    "rhl": ("RHL_P1", "RHL_P1_validity_flag", "RHL_P1_process_flag"),
    "t_stag": ("air_stag_temp_P1", "air_stag_temp_P1_validity_flag", None),  # sensor-temperature proxy (T2)
}
META_ATTRS = (
    "flight_name",
    "file_version",
    "platform",
    "departure_airport",
    "arrival_airport",
    "departure_coord",
    "arrival_coord",
    "index_ascent",
    "index_descent",
    "date_created",
    "date_modified",
    "date_issued",
    "time_coverage_start",
)


class _TruthAccess:
    """Permission to read humidity / temperature from given L2 files (no public constructor, no free dict).
    Granted by :func:`_grant_truth` for the development files, and by ``scripts/phase4_iagos.py:reserve``
    for the reserved files only after the opening is reserved."""

    __slots__ = ("scope", "_paths")

    def __init__(self, scope: str, paths, _key=None):
        if _key is not _GRANT_KEY:
            raise PermissionError("truth access is granted only by _grant_truth")
        self.scope = scope
        self._paths = frozenset(str(p) for p in paths)

    def allows(self, path) -> bool:
        return str(path) in self._paths


_GRANT_KEY = object()


def _grant_truth(scope: str, paths) -> _TruthAccess:
    return _TruthAccess(scope, paths, _key=_GRANT_KEY)


def read_l2(path, truth: bool = False, access: _TruthAccess | None = None, data: bytes | None = None
            ) -> tuple[pd.DataFrame, dict]:
    """(profile samples, flight metadata) of one IAGOS L2 time-series file.

    Samples: ascent (index < ``index_ascent``) and descent (index >= ``index_descent``) samples with raw
    pressure 400-850 hPa inside :data:`UNION_BOX`; columns ``flight, phase ('A'/'D'), time, lat, lon,
    p_hpa, p_flag`` and, only with ``truth=True``, ``t_ac, t_ac_flag, t_p1, t_p1_flag, t_p1_proc, rhl,
    rhl_flag, rhl_proc`` (values as stored, fill -> NaN, flags as integers; no flag applied here).
    With ``truth=False`` only :data:`GEOMETRY_VARS` and the attributes are opened.  ``truth=True`` needs an
    ``access`` granted for ``path`` (checked before the file is opened).  ``data``: the file's bytes, already
    read and hash-checked by the caller (then ``path`` only names it).  The metadata include ``time_first``
    / ``time_last``: the extremes of the whole, unfiltered time vector (NaT if none)."""
    import io

    import h5py

    if truth and not (isinstance(access, _TruthAccess) and access.allows(path)):
        raise PermissionError(f"no truth access for {Path(str(path)).name}")
    with h5py.File(io.BytesIO(data) if data is not None else path, "r") as f:
        meta = {k: _attr(f.attrs[k]) for k in META_ATTRS if k in f.attrs}
        units = _attr(f["UTC_time"].attrs["units"])
        t0 = pd.Timestamp(units.replace("seconds since ", "").replace(" UTC", "").strip(), tz="UTC")
        sec = np.asarray(f["UTC_time"][()], float)
        lat, lon = _arr(f, "lat"), _arr(f, "lon")
        lon = (lon + 180.0) % 360.0 - 180.0
        p = _arr(f, "air_press_AC") / 100.0
        pf = _arr(f, "air_press_AC_validity_flag", "int64")
        n = len(sec)
        ia, idn = _index(meta["index_ascent"]), _index(meta["index_descent"])
        phase = np.full(n, "", dtype=object)
        phase[: max(ia, 0)] = "A"
        phase[max(idn, 0) :] = "D"
        a0, a1, o0, o1 = UNION_BOX
        with np.errstate(invalid="ignore"):
            keep = (
                (phase != "")
                & (lat >= a0)
                & (lat <= a1)
                & (lon >= o0)
                & (lon <= o1)
                & (p >= PROFILE_P[0])
                & (p <= PROFILE_P[1])
            )
        ix = np.flatnonzero(keep)
        flight = meta.get("flight_name", Path(path).name[17:33])
        d = {
            "flight": flight,
            "phase": phase[ix],
            "time": t0 + pd.to_timedelta(sec[ix], unit="s"),
            "lat": lat[ix],
            "lon": lon[ix],
            "p_hpa": p[ix],
            "p_flag": pf[ix].astype("int8"),
        }
        meta.update(
            {
                "path": str(path),
                "n_samples": n,
                "index_ascent_i": ia,
                "index_descent_i": idn,
                "time_first": t0 + pd.Timedelta(seconds=float(np.nanmin(sec))) if np.isfinite(sec).any() else pd.NaT,
                "time_last": t0 + pd.Timedelta(seconds=float(np.nanmax(sec))) if np.isfinite(sec).any() else pd.NaT,
                "p_at_start": float(p[np.isfinite(p)][0]) if np.isfinite(p).any() else np.nan,
                "p_at_index_ascent": float(p[min(max(ia, 0), n - 1)]) if n else np.nan,
                "p_at_index_descent": float(p[min(max(idn, 0), n - 1)]) if n else np.nan,
                "p_at_end": float(p[np.isfinite(p)][-1]) if np.isfinite(p).any() else np.nan,
                "n_cruise_400_850": int(((phase == "") & (p >= 400) & (p <= 850)).sum()),
                "has_t_ac": "air_temp_AC" in f,
                "has_rhl": "RHL_P1" in f,
            }
        )
        if truth:
            for col, (v, vf, pr) in TRUTH_VARS.items():
                d[col] = _arr(f, v)[ix] if v in f else np.full(len(ix), np.nan)
                d[f"{col}_flag"] = (_arr(f, vf, "int64")[ix] if vf in f else np.full(len(ix), 7)).astype("int8")
                if pr:
                    d[f"{col}_proc"] = (_arr(f, pr, "int64")[ix] if pr in f else np.full(len(ix), 0)).astype(
                        "int8"
                    )
    return pd.DataFrame(d), meta


def flight_files(roots) -> pd.DataFrame:
    """All L2 files under ``roots`` with the attributes needed to pick one file per flight."""
    import h5py

    roots = [Path(roots)] if isinstance(roots, (str, Path)) else [Path(r) for r in roots]
    rows = []
    for r in roots:
        for p in sorted(r.rglob("IAGOS_timeseries_*_L2_*.nc4")):
            with h5py.File(p, "r") as f:
                rows.append(
                    {
                        "path": str(p),
                        "flight": _attr(f.attrs["flight_name"]) if "flight_name" in f.attrs else p.name[17:33],
                        "name_flight": p.name[17:33],
                        "file_version": _attr(f.attrs.get("file_version", "0")),
                        "date_modified": _attr(f.attrs.get("date_modified", "")),
                    }
                )
    return pd.DataFrame(rows)


def _ver(v: str) -> tuple:
    try:
        return tuple(int(x) for x in str(v).split("."))
    except ValueError:
        return (0,)


def pick_files(files: pd.DataFrame) -> pd.DataFrame:
    """One file per ``flight_name``: highest ``file_version``, then the latest ``date_modified`` (plan 9.1).

    Adds ``dup_count`` (files seen for that flight)."""
    f = files.copy()
    f["_v"] = f["file_version"].map(_ver)
    f["_m"] = pd.to_datetime(f["date_modified"], utc=True, errors="coerce")
    f = f.sort_values(["flight", "_v", "_m", "path"], ascending=[True, False, False, True], kind="stable")
    f["dup_count"] = f.groupby("flight")["path"].transform("size")
    return f.drop_duplicates("flight").drop(columns=["_v", "_m"]).reset_index(drop=True)


# ========================================================================================= geography
def box_of(lat, lon, boxes: dict = BOXES) -> np.ndarray:
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    out = np.full(lat.shape, "", dtype=object)
    for name, (a0, a1, o0, o1) in boxes.items():
        m = (out == "") & (lat >= a0) & (lat <= a1) & (lon >= o0) & (lon <= o1)
        out[m] = name
    return out


def airport_code(s) -> str:
    """``"MAD, Madrid, Spain"`` -> ``"MAD"``."""
    return str(s).split(",")[0].strip() if isinstance(s, str) and s else ""


def airport_group(code) -> np.ndarray:
    c = np.asarray(code, dtype=object)
    return np.where(np.isin(c, AIRPORT_GROUPS), c, "other").astype(object)


def case_region(lat, lon) -> np.ndarray:
    """Region label of IAGOS cases for the frozen models: always ``"EU"``.

    ``awr.icing.region_of`` is written for the CONUS box and would call any longitude east of 90 W "East";
    it must never be used here.  "EU" does not exist in the PIREP history, so the walk-forward climatology
    falls back to the band level (:func:`pirep_band_climatology`)."""
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    if np.any((lon >= I.CONUS_BOX["lon_min"]) & (lon <= I.CONUS_BOX["lon_max"]) & (lat >= I.CONUS_BOX["lat_min"])
              & (lat <= I.CONUS_BOX["lat_max"])):
        raise ValueError("a CONUS position reached the IAGOS case builder")
    return np.full(lat.shape, "EU", dtype=object)


# ============================================================================================ layers
def layer_id(profile, bottom) -> np.ndarray:
    return (pd.Series(np.asarray(profile, dtype=object)).astype(str) + "-" + pd.Series(np.asarray(bottom)).astype(int).astype(str)).to_numpy(object)


def layer_geometry(samples: pd.DataFrame, meta: pd.DataFrame) -> pd.DataFrame:
    """One row per (profile, layer) from position / time / pressure only (no T, no humidity).

    ``samples``: :func:`read_l2` output (``truth=False`` is enough); ``meta``: flight metadata (one row per
    flight).  Centre = mean latitude, longitude and time of the samples with a valid pressure flag and a
    position; case pressure = nominal layer centre (825 ... 425 hPa); airport = departure (ascent) or
    arrival (descent); ``box`` from the centre; ``airport_box`` from the airport coordinate."""
    d = samples.loc[(samples["p_flag"] == GOOD) & samples[["lat", "lon", "p_hpa"]].notna().all(axis=1)]
    d = d.assign(layer=layer_of(d["p_hpa"].to_numpy()))
    d = d.loc[d["layer"] > 0]
    d = d.assign(
        profile=d["flight"].astype(str) + "-" + d["phase"].astype(str),
        t_ns=d["time"].dt.tz_convert("UTC").dt.tz_localize(None).astype("datetime64[ns]").astype("int64"),
    )
    g = (
        d.groupby(["profile", "flight", "phase", "layer"], sort=True)
        .agg(lat=("lat", "mean"), lon=("lon", "mean"), t_ns=("t_ns", "mean"), t_first=("t_ns", "min"),
             t_last=("t_ns", "max"), n_pos=("lat", "size"))
        .reset_index()
    )
    g["time"] = pd.to_datetime(g["t_ns"].round().astype("int64"), utc=True)
    g["duration_s"] = (g["t_last"] - g["t_first"]) / 1e9
    g = g.drop(columns=["t_ns", "t_first", "t_last"])
    g["layer_id"] = layer_id(g["profile"], g["layer"])
    g["p_case"] = g["layer"] - 25.0
    m = meta.set_index("flight")
    dep = m.reindex(g["flight"])
    is_a = (g["phase"] == "A").to_numpy()
    g["airport"] = np.where(is_a, dep["departure_airport"].map(airport_code).to_numpy(),
                            dep["arrival_airport"].map(airport_code).to_numpy())
    g["airport_group"] = airport_group(g["airport"])
    alat = np.where(is_a, dep["dep_lat"].to_numpy(float), dep["arr_lat"].to_numpy(float))
    alon = np.where(is_a, dep["dep_lon"].to_numpy(float), dep["arr_lon"].to_numpy(float))
    g["airport_box"] = box_of(alat, alon)
    g["box"] = box_of(g["lat"], g["lon"])
    g["aircraft"] = dep["registration"].to_numpy(object)
    g["band"] = I.band_of(g["p_case"])
    return g


def registration(platform: str) -> str:
    """``"Aircraft, IAGOS-13, MSN-1835, EC-MSY, Iberia"`` -> ``"EC-MSY"``."""
    parts = [x.strip() for x in str(platform).split(",")]
    return parts[3] if len(parts) > 3 else str(platform)


def meta_frame(metas: list[dict]) -> pd.DataFrame:
    m = pd.DataFrame(metas)
    dep = m["departure_coord"].map(_coord)
    arr = m["arrival_coord"].map(_coord)
    m["dep_lat"], m["dep_lon"] = dep.str[0], dep.str[1]
    m["arr_lat"], m["arr_lon"] = arr.str[0], arr.str[1]
    m["flight"] = m["flight_name"]
    m["registration"] = m["platform"].map(registration)
    return m


def _max_run(flags: np.ndarray, groups: np.ndarray) -> np.ndarray:
    """Longest run of consecutive True per group (rows sorted by group then time)."""
    out = np.zeros(groups.max() + 1 if len(groups) else 0, int)
    run = 0
    prev = -1
    for g, f in zip(groups, flags):
        if g != prev:
            run, prev = 0, g
        run = run + 1 if f else 0
        if run > out[g]:
            out[g] = run
    return out


def classify_layers(
    samples: pd.DataFrame,
    hi: float = SAT_HI,
    lo: float = DRY_LO,
    t_win: tuple[float, float] = T_WIN,
    t_col: str = "t_ac",
    min_sat: int = MIN_SAT,
    consecutive: bool = False,
    min_valid: int = MIN_VALID,
) -> pd.DataFrame:
    """Truth of every (profile, layer) by the ordered rules of the plan (section 2); the first that applies
    decides.  Valid sample: flag 0 for RHL_P1, the temperature ``t_col`` and air_press_AC, all finite.

    1. fewer than ``min_valid`` valid samples -> out (``insufficient``);
    2. >= ``min_sat`` saturated samples (RHL >= hi) with t_win[0] < T < t_win[1] (consecutive in time order
       when ``consecutive``) -> **yes**;
    3. some saturated sample in the window (fewer than rule 2), or a saturated sample outside it -> out
       (``ambiguous``);
    4. every valid sample dry (RHL < lo) and median T < 0 degC -> **no**;
    5. the rest (mixed dry / intermediate, intermediate, median T >= 0) -> out (``mixed_or_warm``).

    Returns per layer: counts, ``t_med`` (degC), ``rule`` (1-5), ``cls`` and the three events
    ``sat`` / ``sat_dura`` / ``sat_todo`` (1 yes, 0 no, NaN outside)."""
    d = samples.loc[samples["p_flag"] == GOOD].copy()
    d["layer"] = layer_of(d["p_hpa"].to_numpy())
    d = d.loc[d["layer"] > 0]
    d["profile"] = d["flight"].astype(str) + "-" + d["phase"].astype(str)
    d = d.sort_values(["profile", "layer", "time"], kind="stable")
    t_c = d[t_col].to_numpy(float) - 273.15
    rh = d["rhl"].to_numpy(float)
    valid = (
        (d["rhl_flag"].to_numpy() == GOOD)
        & (d[f"{t_col}_flag"].to_numpy() == GOOD)
        & np.isfinite(t_c)
        & np.isfinite(rh)
        & np.isfinite(d["p_hpa"].to_numpy(float))
    )
    with np.errstate(invalid="ignore"):
        sat = valid & (rh >= hi)
        dry = valid & (rh < lo)
        inwin = (t_c > t_win[0]) & (t_c < t_win[1])
    key = pd.MultiIndex.from_frame(d[["profile", "layer"]])
    codes, uniq = pd.factorize(key)
    n = len(uniq)
    cnt = lambda m: np.bincount(codes, weights=m.astype(float), minlength=n)  # noqa: E731
    n_valid = cnt(valid)
    n_sat_win = cnt(sat & inwin)
    n_sat_out = cnt(sat & ~inwin)
    n_dry = cnt(dry)
    run = _max_run(sat & inwin, codes) if consecutive else None
    tv = pd.Series(np.where(valid, t_c, np.nan))
    t_med = tv.groupby(codes).median().reindex(range(n)).to_numpy()
    with np.errstate(invalid="ignore"):
        yes_ok = (run >= min_sat) if consecutive else (n_sat_win >= min_sat)
        rule = np.where(
            n_valid < min_valid,
            1,
            np.where(
                yes_ok,
                2,
                np.where((n_sat_win >= 1) | (n_sat_out >= 1), 3, np.where((n_dry == n_valid) & (t_med < 0), 4, 5)),
            ),
        )
    out = pd.DataFrame(
        {
            "profile": uniq.get_level_values(0),
            "layer": uniq.get_level_values(1).astype(int),
            "n_samples": np.bincount(codes, minlength=n),
            "n_valid": n_valid.astype(int),
            "n_sat_win": n_sat_win.astype(int),
            "n_sat_out": n_sat_out.astype(int),
            "n_dry": n_dry.astype(int),
            "t_med": t_med,
            "rule": rule,
        }
    )
    out["cls"] = np.select(
        [rule == 2, rule == 4, rule == 1, rule == 3], ["yes", "no", "insufficient", "ambiguous"], "mixed_or_warm"
    )
    with np.errstate(invalid="ignore"):
        hard = (out["t_med"] > t_win[0]) & (out["t_med"] < t_win[1])
        todo_no = (out["n_valid"] >= min_valid) & (out["t_med"] < 0) & (rule != 2)
    out["sat"] = np.where(rule == 2, 1.0, np.where(rule == 4, 0.0, np.nan))
    out["sat_dura"] = np.where(rule == 2, 1.0, np.where((rule == 4) & hard, 0.0, np.nan))
    out["sat_todo"] = np.where(rule == 2, 1.0, np.where(todo_no, 0.0, np.nan))
    out["layer_id"] = layer_id(out["profile"], out["layer"])
    return out


EVENTS = ("sat", "sat_dura", "sat_todo")


# ============================================================================================= cases
def make_cases(geom: pd.DataFrame, tol_h: float = 1.0) -> pd.DataFrame:
    """One forecast case per layer whose centre time lies within ``tol_h`` of a 00/06/12/18 UTC valid time.

    Valid 06 / 12 / 18 UTC -> lead 30 / 36 / 42 h of the 00 UTC run; valid 00 UTC -> 24 h on an even and
    48 h on an odd day of the year of the valid date (a rule blind to the truth).  Ties (exactly 3 h) take the
    earlier valid time.  Adds ``init_time``, ``lead_h``, ``valid_time``, ``issue_time`` (run + 6 h),
    ``dt_min`` and keeps runs inside the extraction range."""
    t = pd.to_datetime(geom["time"], utc=True)
    ns = t.dt.tz_convert("UTC").dt.tz_localize(None).astype("datetime64[ns]").astype("int64").to_numpy()
    six = 6 * 3600 * 10**9
    lo = (ns // six) * six
    hi = lo + six
    pick_hi = (hi - ns) < (ns - lo)  # strictly closer to the later one; a tie keeps the earlier
    v = np.where(pick_hi, hi, lo)
    dt_min = (ns - v) / 6e10
    ok = np.abs(dt_min) <= tol_h * 60 + 1e-9
    out = geom.loc[ok].copy()
    vt = pd.to_datetime(v[ok], utc=True)
    out["valid_time"] = vt
    out["dt_min"] = dt_min[ok]
    hour = vt.hour.to_numpy()
    doy = vt.day_of_year.to_numpy()
    lead = np.where(hour == 0, np.where(doy % 2 == 0, 24, 48), pd.Series(hour).map(LEADS_BY_HOUR).to_numpy())
    out["lead_h"] = lead.astype(int)
    out["init_time"] = out["valid_time"] - pd.to_timedelta(out["lead_h"], unit="h")
    out["issue_time"] = out["init_time"] + ISSUE_DELAY
    out = out.loc[(out["init_time"] >= FIRST_INIT) & (out["init_time"] <= LAST_INIT)]
    return out.reset_index(drop=True)


def indivisible_groups(cases: pd.DataFrame) -> np.ndarray:
    """Group id of each case: cases joined by the same flight, the same UTC day of observation or the same
    run, closing the chain (union-find)."""
    n = len(cases)
    parent = np.arange(n)

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    keys = [
        cases["flight"].astype(str).to_numpy(),
        pd.to_datetime(cases["time"], utc=True).dt.strftime("%Y-%m-%d").to_numpy(),
        pd.to_datetime(cases["init_time"], utc=True).dt.strftime("%Y-%m-%d").to_numpy(),
    ]
    for k, key in enumerate(keys):
        first = {}
        for i, v in enumerate(key):
            v = (k, v)
            if v in first:
                a, b = find(i), find(first[v])
                if a != b:
                    parent[a] = b
            else:
                first[v] = i
    roots = np.array([find(i) for i in range(n)])
    return pd.factorize(roots)[0]


def group_blocks(cases: pd.DataFrame, group: np.ndarray) -> np.ndarray:
    """Bootstrap block of each case: ISO week (Monday start) of its group's earliest issue time."""
    issue = pd.to_datetime(cases["issue_time"], utc=True)
    first = pd.Series(issue.to_numpy()).groupby(group).transform("min")
    wk = pd.to_datetime(first, utc=True).dt.tz_localize(None).dt.to_period("W-SUN").dt.start_time
    return wk.dt.strftime("%Y-%m-%d").to_numpy(object)


def case_times(cases: pd.DataFrame, tol_h: float) -> tuple[pd.Series, pd.Series, pd.Series]:
    """(earliest, latest) of the three times of every case (issue, valid +- tolerance, observation)."""
    tol = pd.Timedelta(hours=tol_h)
    iss = pd.to_datetime(cases["issue_time"], utc=True)
    vt = pd.to_datetime(cases["valid_time"], utc=True)
    ob = pd.to_datetime(cases["time"], utc=True)
    lo = pd.concat([iss, vt - tol, ob], axis=1).min(axis=1)
    hi = pd.concat([iss, vt + tol, ob], axis=1).max(axis=1)
    return lo, hi, iss


def purge_groups(cases: pd.DataFrame, group: np.ndarray, boundaries, tol_h: float) -> np.ndarray:
    """Boolean mask of the cases to purge: every group that touches a boundary or its 3-day embargo strip.

    A group touches boundary B when one of its cases has a time (issue, valid +- tolerance, observation) in
    [B - 3 d, B), or the group has times on both sides of B."""
    lo, hi, _ = case_times(cases, tol_h)
    lo, hi = lo.reset_index(drop=True), hi.reset_index(drop=True)
    group = np.asarray(group)
    glo = lo.groupby(group).transform("min")
    ghi = hi.groupby(group).transform("max")
    bad = np.zeros(len(cases), bool)
    for b in boundaries:
        b = pd.Timestamp(b)
        strip = ((hi >= b - EMBARGO) & (lo < b)).to_numpy()
        span = ((glo < b) & (ghi >= b - EMBARGO)).to_numpy()
        hit_groups = np.unique(np.asarray(group)[strip | span])
        bad |= np.isin(group, hit_groups)
    return bad


def fit_ok(cases: pd.DataFrame, boundary, tol_h: float) -> np.ndarray:
    """A fitting case has its three times more than 3 days before ``boundary``."""
    _, hi, _ = case_times(cases, tol_h)
    return (hi < pd.Timestamp(boundary) - EMBARGO).to_numpy()


# ===================================================================================== climatologies
C_EU_LEVELS = (("band",), ("band", "airport_group"), ("band", "airport_group", "month"))


def climatology_eu(hist: pd.DataFrame, cases: pd.DataFrame, event: str, prior: float = I.C_PRIOR) -> np.ndarray:
    """Retrospective walk-forward IAGOS climatology C_EU: frequency of yes among layers **observed before the
    case's issue time**, by band x airport group x month (of the valid time), shrunk towards coarser strata
    exactly as ``awr.icing.walk_forward_climatology`` (global -> band -> band x group -> band x group x month).

    ``hist``: layers with ``time`` (observation), ``band``, ``airport_group``, ``event`` (0/1/NaN).
    ``cases``: ``issue_time``, ``valid_time``, ``band``, ``airport_group``.  Uses final L2 labels that did not
    exist at the issue time: retrospective."""
    h = hist.loc[hist[event].notna(), ["time", "band", "airport_group", event]].copy()
    h["month"] = pd.to_datetime(h["time"], utc=True).dt.month.to_numpy()
    h = h.sort_values("time", kind="stable")
    cs = pd.DataFrame(
        {
            "band": np.asarray(cases["band"], dtype=object),
            "airport_group": np.asarray(cases["airport_group"], dtype=object),
            "month": pd.to_datetime(cases["valid_time"], utc=True).dt.month.to_numpy(),
        }
    )
    out = np.full(len(cases), np.nan)
    iss = pd.to_datetime(cases["issue_time"], utc=True)
    ht = pd.to_datetime(h["time"], utc=True)
    for t0 in iss.unique():
        sel = np.flatnonzero((iss == t0).to_numpy())
        past = h.loc[(ht < t0).to_numpy()]
        n0, k0 = len(past), past[event].sum()
        p = np.full(len(sel), (k0 + 0.5 * prior) / (n0 + prior))
        cc = cs.iloc[sel]
        for cols in C_EU_LEVELS:
            g = past.groupby(list(cols), observed=True)[event].agg(["sum", "count"])
            idx = pd.MultiIndex.from_frame(cc[list(cols)]) if len(cols) > 1 else pd.Index(cc[cols[0]])
            gg = g.reindex(idx)
            k = gg["sum"].fillna(0).to_numpy(float)
            nn = gg["count"].fillna(0).to_numpy(float)
            p = (k + prior * p) / (nn + prior)
        out[sel] = p
    return out


def pirep_band_climatology(hist: pd.DataFrame, cases: pd.DataFrame, event: str = "mog",
                           prior: float = I.C_PRIOR) -> np.ndarray:
    """``awr.icing.walk_forward_climatology`` for IAGOS cases, with the region forced to ``"EU"``.

    Same algorithm and the same strata (band, region, month, hour slot of the valid time; reports strictly
    before the run).  "EU" never occurs in the PIREP history, so every level below the band adds nothing and
    the result is the walk-forward PIREP frequency of the band, shrunk to the global one: no European
    information enters the frozen models' covariate."""
    h = hist.loc[hist[event].notna()]
    h = pd.concat([h[["valid", event]], I.strata_frame(h, "valid")], axis=1)
    t = pd.to_datetime(cases["valid_time"], utc=True)
    cs = pd.DataFrame(
        {
            "band": I.band_of(cases["p_case"]),
            "region": case_region(cases["lat"], cases["lon"]),
            "month": t.dt.month.to_numpy(),
            "hslot": I.hour_slot(t),
        }
    )
    out = np.full(len(cases), np.nan)
    inits = pd.to_datetime(cases["init_time"], utc=True)
    for t0 in inits.unique():
        sel = np.flatnonzero((inits == t0).to_numpy())
        past = h.loc[h["valid"] < t0]
        n0, k0 = len(past), past[event].sum()
        p = np.full(len(sel), (k0 + 0.5 * prior) / (n0 + prior))
        cc = cs.iloc[sel]
        for cols in I.C_LEVELS:
            g = past.groupby(list(cols), observed=True)[event].agg(["sum", "count"])
            idx = pd.MultiIndex.from_frame(cc[list(cols)]) if len(cols) > 1 else pd.Index(cc[cols[0]])
            gg = g.reindex(idx)
            k = gg["sum"].fillna(0).to_numpy(float)
            nn = gg["count"].fillna(0).to_numpy(float)
            p = (k + prior * p) / (nn + prior)
        out[sel] = p
    return out


# ======================================================================================= colocation
W_RHW = 95.0  # W: fraction of members with -20 < T < 0 degC and RHw >= 95 %


def mask_terrain(prof: np.ndarray, psfc_pa: np.ndarray) -> np.ndarray:
    """Set to NaN every level whose pressure exceeds the control member's surface pressure (per case)."""
    lev = np.asarray(I.LEVELS_HPA, float) * 100.0
    below = lev[None, :] > np.asarray(psfc_pa, float)[:, None]  # (n, 7); NaN psfc -> False (unchecked)
    out = prof.copy()
    out[np.broadcast_to(below[:, None, :, None], out.shape)] = np.nan
    return out


def extra_summaries(ind: dict) -> dict:
    """H (ensemble-mean RHw), W (member fraction in the proxy window, and the control's indicator)."""
    t, r = ind["t"], ind["rhw"]
    ok = np.isfinite(t) & np.isfinite(r)
    with np.errstate(invalid="ignore"):
        w = (t > T_WIN[0]) & (t < T_WIN[1]) & (r >= W_RHW)
    n = ok.sum(axis=1)
    return {
        "W": np.where(n > 0, (w & ok).sum(axis=1) / np.maximum(n, 1), np.nan),
        "W_ctrl": np.where(ok[:, 0], w[:, 0].astype(float), np.nan),
        "n_rhw": n.astype(float),
    }


NB_COLS = ("ens_pot_mean", "ens_f_sp1", "ens_rhw_mean", "W")


def colocate(points: pd.DataFrame, surface: pd.DataFrame, cases: pd.DataFrame) -> pd.DataFrame:
    """Forecast features of IAGOS cases from one block of ``icing_points`` (+ ``surface_points``).

    ``cases``: ``layer_id, init_time, lead_h, lat, lon, p_case`` only (no truth).  Nearest GEFS cell
    (``awr.upper.points.nearest_cell``), levels below the control's surface pressure removed, ln p
    interpolation to ``p_case``; the phase-4 summaries plus H / W, ``psfc_hpa`` and the 3 x 3 maxima
    ``nb_max_<col>`` of :data:`NB_COLS`."""
    if cases.empty:
        return pd.DataFrame()
    ii, jj = I.nearest_cell_regular(cases["lat"], cases["lon"])
    rep = cases[["layer_id", "init_time", "lead_h", "p_case"]].reset_index(drop=True).assign(ilat=ii, ilon=jj)
    offsets = [(di, dj) for di in (-1, 0, 1) for dj in (-1, 0, 1)]
    keys = (
        pd.concat(
            [
                pd.DataFrame({"init_time": rep["init_time"], "lead_h": rep["lead_h"], "ilat": rep["ilat"] + di,
                              "ilon": (rep["ilon"] + dj) % 720})
                for di, dj in offsets
            ],
            ignore_index=True,
        )
        .drop_duplicates()
        .reset_index(drop=True)
    )
    prof = I.member_profiles(points, keys)
    sf = surface.astype({"lead_h": "int64", "ilat": "int64", "ilon": "int64"}).drop_duplicates(
        ["init_time", "lead_h", "ilat", "ilon"])
    kk = keys.astype({"lead_h": "int64", "ilat": "int64", "ilon": "int64"})
    psfc = kk.merge(sf[["init_time", "lead_h", "ilat", "ilon", "pres"]], how="left",
                    on=["init_time", "lead_h", "ilat", "ilon"])["pres"].to_numpy(float)
    prof = mask_terrain(prof, psfc)
    kidx = pd.MultiIndex.from_frame(kk[["init_time", "lead_h", "ilat", "ilon"]])
    p = rep["p_case"].to_numpy(float)
    res, nb = {}, {c: [] for c in NB_COLS}
    for di, dj in offsets:
        q = pd.MultiIndex.from_arrays([rep["init_time"], rep["lead_h"].astype("int64"),
                                       (rep["ilat"] + di).astype("int64"), ((rep["ilon"] + dj) % 720).astype("int64")])
        k = kidx.get_indexer(q)
        sub = prof[k]
        sub[k < 0] = np.nan
        ind = I.member_indices(sub, p)
        s = I.summarise(ind)
        s.update(extra_summaries(ind))
        if (di, dj) == (0, 0):
            res = s
            res["psfc_hpa"] = np.where(k >= 0, psfc[np.maximum(k, 0)] / 100.0, np.nan)
            res["cell_found"] = (k >= 0).astype(float)
        for c in NB_COLS:
            nb[c].append(s[c])
    out = rep[["layer_id", "init_time", "lead_h", "ilat", "ilon"]].copy()
    for c, v in res.items():
        out[c] = np.asarray(v, float).astype("float32")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for c in NB_COLS:
            out[f"nb_max_{c}"] = np.nanmax(np.stack(nb[c]), axis=0).astype("float32")
    return out


def model_columns(df: pd.DataFrame, c_col: str) -> pd.DataFrame:
    """``awr.icing.model_frame`` on IAGOS cases: ``C`` <- ``c_col``, region "EU" (its code, -1, is used by no
    frozen level: L1 and L2 have no region input)."""
    return I.model_frame(df.assign(C=df[c_col].to_numpy(float), region=case_region(df["lat"], df["lon"])))


def logit_clip(p) -> np.ndarray:
    return logit(np.clip(np.asarray(p, float), 1e-3, 1 - 1e-3))


# ================================================================================= sample rules
def minimum_sample(df: pd.DataFrame, y_col: str = "y", block_col: str = "block") -> dict:
    """Counts of the minimum-sample rule (plan section 7) on final rows, and whether it is met."""
    y = df[y_col].to_numpy(float)
    yes, no = df.loc[y == 1], df.loc[y == 0]
    c = {
        "event_times": int(pd.Series(yes["valid_time"]).nunique()),
        "weeks": int(df[block_col].nunique()),
        "yes": int(len(yes)),
        "no": int(len(no)),
        "profiles": int(df["profile"].nunique()),
        "yes_profiles": int(yes["profile"].nunique()),
        "no_profiles": int(no["profile"].nunique()),
        "yes_weeks": int(yes[block_col].nunique()),
        "no_weeks": int(no[block_col].nunique()),
    }
    r = MIN_RULE
    c["met"] = bool(
        c["event_times"] >= r["event_times"]
        and c["weeks"] >= r["weeks"]
        and c["yes"] >= r["yes"]
        and c["no"] >= r["no"]
        and c["profiles"] >= r["profiles"]
        and min(c["yes_profiles"], c["no_profiles"]) >= r["class_profiles"]
        and min(c["yes_weeks"], c["no_weeks"]) >= r["class_weeks"]
    )
    c["nr_basic"] = bool(c["event_times"] < r["event_times"] or c["weeks"] < r["weeks"])
    return c


def nested_group_subsets(groups, seed: int, sizes=LC_SIZES) -> dict[float, np.ndarray]:
    """Nested subsets of whole groups: a seeded permutation of the unique groups, the first ceil(s x G)
    groups for each size s (so 25 % is inside 50 %, and so on).  Returns {size: array of group ids}."""
    u = np.unique(np.asarray(groups))
    perm = np.random.default_rng(seed).permutation(u)
    return {s: perm[: int(np.ceil(s * len(u)))] for s in sizes}


def verdict_word(lo: float, hi: float, other: str) -> str:
    """Pre-registered wording of one paired difference (plan section 3)."""
    if lo > 0:
        return f"advantage demonstrated over {other}"
    if hi < 0:
        return f"worse than {other}"
    return f"advantage not demonstrated over {other}"


def era5_hour(times) -> pd.Series:
    """Nearest whole hour; exactly hh:30:00 goes to the earlier hour (plan section 9.3)."""
    t = pd.to_datetime(pd.Series(np.asarray(times)), utc=True)
    fl = t.dt.floor("h")
    rem = (t - fl).dt.total_seconds()
    return fl + pd.to_timedelta(np.where(rem > 1800, 1, 0), unit="h")


def era5_cell(lat, lon, res: float = 0.25) -> tuple[np.ndarray, np.ndarray]:
    """Nearest 0.25 deg ERA5 grid point; ties go to the lower latitude, then the lower longitude."""
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)

    def near(x):
        k = x / res
        f = np.floor(k)
        return np.where(k - f > 0.5, f + 1, f) * res  # exactly half-way -> the lower one

    return np.round(near(lat), 4), np.round(near(lon), 4)


def rhw_from_q(t_k, q, p_pa) -> np.ndarray:
    with np.errstate(invalid="ignore", divide="ignore"):
        return 100.0 * thermo.rh_liquid_from_q(t_k, q, p_pa)


__all__ = [n for n in dir() if not n.startswith("_")] + ["LAYER_BOTTOMS"]
