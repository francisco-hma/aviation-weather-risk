"""IAGOS in-situ humidity (phase 6, step 2, ``v0.6.1``): reader and cruise segments.

Data: IAGOS-CORE L2 time series (``IAGOS_timeseries_<flight>_L2_<version>.nc4``, NetCDF4/HDF5, 4-s samples;
DOI 10.25326/06; CC BY 4.0) and the matching L4 ancillary file (``IAGOS_ECMWF_<flight>_L4_*.nc4``: ECMWF
dynamics interpolated along the track -- potential vorticity and the pressure of PV surfaces; it holds
**no humidity**). Downloaded by hand from the IAGOS portal into ``$AWR_DATA_DIR/iagos_raw/<order id>/``;
nothing from these files is redistributed (only aggregate tables leave this module's callers).

Variables used (names and units as read from the files, 2026-12-01):

* ``UTC_time`` (s since the date in its ``units``), ``lat``, ``lon`` (deg), ``air_press_AC`` (Pa, aircraft
  static pressure) with ``air_press_AC_validity_flag``;
* ``RHI_P1`` (relative humidity over ice, units ``1`` = fraction) from the package-1 capacitive hygrometer
  (ICH) with ``RHI_P1_validity_flag`` and ``RHI_P1_process_flag``; ``RHI_P1_error`` (fraction);
* ``air_temp_P1`` (K, package-1 temperature, the one RHI is computed with) and its validity flag.

Flags (CF ``flag_values`` / ``flag_meanings`` of the files): validity 0 good, 2 limited, 3 erroneous,
4 not_validated, 7 missing; process 0 raw, 1 preliminary, 2 final. **A humidity sample is used only if its
validity flag is 0 (good) and its process flag is 2 (final)**; pressure only with validity 0.

Two layers: :func:`read_flight` (file -> DataFrame, needs ``h5py``) and the pure-numpy segmentation
(:func:`cut_segments`, :func:`segment_humidity`), testable on synthetic arrays. :func:`read_flight` reads the
humidity *values* only when ``humidity=True``: the inventory of the protocol addendum
(``docs/phase6_iagos_addendum.md``) is built with ``humidity=False`` and so cannot see any outcome.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

import numpy as np
import pandas as pd

GOOD = 0  # validity flag "good"
FINAL = 2  # process flag "final_data"
FILL = -9999.0
EARTH_RADIUS_KM = 6371.0

# Areas (lat_min, lat_max, lon_min, lon_max), checked in this order (first match wins, so a shared edge
# belongs to the first): the verification areas of step 2, then the France strip (training only, addendum).
AREAS: dict[str, tuple[float, float, float, float]] = {
    "iberia": (35.5, 44.0, -10.0, 4.0),
    "canaries": (27.5, 35.5, -18.5, -5.0),
    "france": (44.0, 52.0, -10.0, 10.0),
}
VERIFY_AREAS = ("iberia", "canaries")

LEVELS = (300, 250, 200)  # GEFS target levels of the frozen step-1 model (hPa)
WINDOW_HPA = 25.0  # the sonde window of the frozen step-1 event: L +- 25 hPa
P_MIN, P_MAX = 150.0, 350.0  # cruise pressures kept (hPa)
SEG_KM = 55.0  # segment length (one 0.5 deg GEFS cell)
MIN_SEG_KM = 27.5  # a shorter remainder at the end of a run is dropped
MAX_GAP_S = 60.0  # a longer gap between two kept samples ends a run
TOL_H = 1.5  # +- hours around a GEFS valid time
MIN_GOOD_FRAC = 0.5  # humidity coverage needed for a segment to carry a label
MIN_GOOD_N = 10
THRESHOLDS = (0.90, 0.95, 1.00, 1.05)

_TS = re.compile(r"IAGOS_timeseries_(\d{16})_L2_([\d.]+)\.nc4$")
_EC = re.compile(r"IAGOS_ECMWF_(\d{16})_L4_([\d.]+)\.nc4$")


# ----------------------------------------------------------------------------------------------- files
def list_flights(root) -> pd.DataFrame:
    """One row per flight: ``flight`` (16-digit IAGOS flight name), ``ts_path``, ``l4_path`` (may be NaN).

    ``root`` is a directory (searched recursively) or a list of them. If a flight has more than one L2
    version, the highest version is kept."""
    roots = [Path(root)] if isinstance(root, (str, Path)) else [Path(r) for r in root]
    ts: dict = {}
    l4: dict = {}
    for r in roots:
        for p in sorted(r.rglob("IAGOS_*.nc4")):
            for rx, dst in ((_TS, ts), (_EC, l4)):
                m = rx.search(p.name)
                if m:
                    ver = tuple(int(x) for x in m.group(2).split("."))
                    if m.group(1) not in dst or ver > dst[m.group(1)][0]:
                        dst[m.group(1)] = (ver, p)
    rows = [
        {"flight": f, "ts_path": str(v[1]), "l4_path": str(l4[f][1]) if f in l4 else np.nan}
        for f, v in sorted(ts.items())
    ]
    return pd.DataFrame(rows, columns=["flight", "ts_path", "l4_path"])


def _attr(v) -> str:
    v = np.atleast_1d(v)[0]
    return v.decode() if isinstance(v, bytes) else str(v)


def _time_origin(units: str) -> pd.Timestamp:
    m = re.match(r"seconds since (\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})", units)
    if not m:
        raise ValueError(f"unexpected time units: {units!r}")
    return pd.Timestamp(m.group(1).replace(" ", "T"), tz="UTC")


def _arr(f, name: str, dtype="float64") -> np.ndarray:
    a = np.asarray(f[name][()], dtype=dtype)
    if np.issubdtype(a.dtype, np.floating):
        a[a <= FILL + 0.5] = np.nan
    return a


def read_flight(path, humidity: bool = False) -> tuple[pd.DataFrame, dict]:
    """(samples, attributes) of one L2 time-series file.

    Columns: ``time`` (UTC), ``lat``, ``lon`` (-180..180), ``p_hpa`` (NaN unless the pressure flag is good),
    ``rhi_ok`` (humidity flags good and final; the flags alone). With ``humidity``: ``rhi`` (fraction, NaN
    unless ``rhi_ok``), ``rhi_err``, ``rhi_flag`` and ``t_k`` (package-1 temperature, NaN unless good).
    Without ``humidity`` the humidity values are never read, so coverage can be counted blind."""
    import h5py

    with h5py.File(path, "r") as f:
        t0 = _time_origin(_attr(f["UTC_time"].attrs["units"]))
        df = pd.DataFrame(
            {
                "time": t0 + pd.to_timedelta(np.asarray(f["UTC_time"][()], float), unit="s"),
                "lat": _arr(f, "lat"),
                "lon": _arr(f, "lon"),
            }
        )
        p = _arr(f, "air_press_AC") / 100.0
        df["p_hpa"] = np.where(_arr(f, "air_press_AC_validity_flag", "int64") == GOOD, p, np.nan)
        has_rhi = "RHI_P1" in f
        if has_rhi:
            ok = (_arr(f, "RHI_P1_validity_flag", "int64") == GOOD) & (
                _arr(f, "RHI_P1_process_flag", "int64") == FINAL
            )
        else:
            ok = np.zeros(len(df), bool)
        df["rhi_ok"] = ok
        if humidity and has_rhi:
            df["rhi"] = np.where(ok, _arr(f, "RHI_P1"), np.nan)
            df["rhi_err"] = np.where(ok, _arr(f, "RHI_P1_error"), np.nan)
            df["rhi_flag"] = _arr(f, "RHI_P1_validity_flag", "int64")
            tk = _arr(f, "air_temp_P1")
            df["t_k"] = np.where(_arr(f, "air_temp_P1_validity_flag", "int64") == GOOD, tk, np.nan)
        elif humidity:
            df["rhi"] = df["rhi_err"] = df["t_k"] = np.nan
            df["rhi_flag"] = 7
        attrs = {
            k: _attr(f.attrs[k])
            for k in (
                "flight_name",
                "program",
                "platform",
                "departure_airport",
                "arrival_airport",
                "file_version",
            )
            if k in f.attrs
        }
    df["lat"] = df["lat"].where(df["lat"].abs() <= 90)
    df["lon"] = ((df["lon"] + 180.0) % 360.0) - 180.0
    return df, attrs


def read_l4(path) -> pd.DataFrame:
    """ECMWF L4 along-track ancillary data: ``time``, ``pv`` (PVU: the values are PVU although the attribute
    says K m2 kg-1 s-1) and ``p_pv2_hpa`` (pressure of the 2-PVU surface, the dynamical tropopause). These
    files hold no humidity and no temperature."""
    import h5py

    with h5py.File(path, "r") as f:
        t0 = _time_origin(_attr(f["UTC_time"].attrs["units"]))
        return pd.DataFrame(
            {
                "time": t0 + pd.to_timedelta(np.asarray(f["UTC_time"][()], float), unit="s"),
                "pv": _arr(f, "PV"),  # stored in PVU (5-95 % range 0-7) despite its SI "units" attribute
                "p_pv2_hpa": _arr(f, "press_PV2_0") / 100.0,
            }
        )


# ------------------------------------------------------------------------------------------- geometry
def area_of(lat, lon, areas: dict = AREAS) -> np.ndarray:
    """Area name per sample ('' outside every area); the first matching area wins."""
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    out = np.full(lat.shape, "", dtype=object)
    for name, (a0, a1, o0, o1) in areas.items():
        m = (out == "") & (lat >= a0) & (lat <= a1) & (lon >= o0) & (lon <= o1)
        out[m] = name
    return out


def step_km(lat, lon) -> np.ndarray:
    """Great-circle distance (km) from each sample to the next (last element 0)."""
    p, lam = np.deg2rad(np.asarray(lat, float)), np.deg2rad(np.asarray(lon, float))
    if len(p) < 2:
        return np.zeros(len(p))
    dp, dl = np.diff(p), np.diff(lam)
    a = np.sin(dp / 2) ** 2 + np.cos(p[:-1]) * np.cos(p[1:]) * np.sin(dl / 2) ** 2
    return np.append(2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(np.clip(a, 0, 1))), 0.0)


def nearest_level(p_hpa, levels: Iterable[int] = LEVELS) -> np.ndarray:
    lv = np.asarray(tuple(levels), float)
    p = np.atleast_1d(np.asarray(p_hpa, float))
    return lv[np.abs(p[:, None] - lv[None, :]).argmin(axis=1)].astype(int)


def grid_cell(lat, lon) -> tuple[np.ndarray, np.ndarray]:
    """Nearest GEFS 0.5 deg grid point (``ilat`` 0..360 from 90 N, ``ilon`` 0..719 from 0 E), the convention
    of :mod:`awr.upper.points`."""
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    return np.rint((90.0 - lat) / 0.5).astype(int), (np.rint((lon % 360.0) / 0.5).astype(int) % 720)


# ------------------------------------------------------------------------------------------- segments
SEGMENT_COLUMNS = [
    "flight",
    "valid_time",
    "area",
    "level_hpa",
    "seg",
    "t_start",
    "t_end",
    "t_mid",
    "lat_mid",
    "lon_mid",
    "ilat",
    "ilon",
    "p_mean",
    "p_min",
    "p_max",
    "in_window",
    "length_km",
    "n",
    "n_good",
    "good_frac",
    "labelled",
]


def cut_segments(
    df: pd.DataFrame,
    valid_times,
    flight: str = "",
    areas: dict = AREAS,
    tol_h: float = TOL_H,
    seg_km: float = SEG_KM,
    min_km: float = MIN_SEG_KM,
    max_gap_s: float = MAX_GAP_S,
    p_min: float = P_MIN,
    p_max: float = P_MAX,
    levels: Iterable[int] = LEVELS,
    window: float = WINDOW_HPA,
) -> tuple[pd.DataFrame, np.ndarray]:
    """Cruise segments of one flight around GEFS valid times (addendum section 2).

    A sample is kept if its position and pressure are valid, ``p_min <= p <= p_max``, it lies in one of
    ``areas`` and within ``tol_h`` hours of a valid time (the nearest one if two overlap). A **run** is a
    maximal sequence of consecutive kept samples with the same valid time, area and nearest target level and
    no gap longer than ``max_gap_s``. Each run is cut every ``seg_km`` of along-track distance; a piece
    shorter than ``min_km`` (the remainder at the end of a run) is dropped. ``in_window``: every sample within
    L +- ``window`` (the window of the frozen step-1 event); ``labelled``: at least ``MIN_GOOD_FRAC`` and
    ``MIN_GOOD_N`` samples with good humidity flags (``rhi_ok``). The sample at half the along-track length
    gives the GEFS cell.

    Returns (segments, per-sample segment number or -1), so humidity can be attached later without
    re-cutting."""
    n = len(df)
    seg_of = np.full(n, -1, dtype=int)
    vts = pd.DatetimeIndex(sorted(set(pd.to_datetime(list(valid_times), utc=True))))
    empty = pd.DataFrame(columns=SEGMENT_COLUMNS)
    if n == 0 or len(vts) == 0:
        return empty, seg_of
    t = pd.to_datetime(df["time"], utc=True).reset_index(drop=True)
    tn = t.to_numpy("datetime64[ns]").astype("int64")
    vn = vts.to_numpy("datetime64[ns]").astype("int64")
    if len(vn) > 1:
        k = np.clip(np.searchsorted(vn, tn), 1, len(vn) - 1)
        k = np.where(np.abs(tn - vn[k - 1]) <= np.abs(tn - vn[k]), k - 1, k)
    else:
        k = np.zeros(n, int)
    dt_h = np.abs(tn - vn[k]) / 3.6e12
    lat, lon, p = (df[c].to_numpy(float) for c in ("lat", "lon", "p_hpa"))
    area = area_of(lat, lon, areas)
    keep = np.isfinite(lat) & np.isfinite(lon) & np.isfinite(p) & (p >= p_min) & (p <= p_max)
    keep &= (area != "") & (dt_h <= tol_h)
    lev = nearest_level(np.where(np.isfinite(p), p, 999.0), levels)
    ok_h = df["rhi_ok"].to_numpy(bool) if "rhi_ok" in df else np.zeros(n, bool)
    idx = np.flatnonzero(keep)
    if len(idx) == 0:
        return empty, seg_of
    tsec = tn / 1e9
    brk = np.ones(len(idx), bool)
    a, b = idx[:-1], idx[1:]
    brk[1:] = (k[b] != k[a]) | (area[b] != area[a]) | (lev[b] != lev[a]) | (tsec[b] - tsec[a] > max_gap_s)
    run_id = np.cumsum(brk) - 1
    rows = []
    seg_no = 0
    for r in range(run_id[-1] + 1):
        ii = idx[run_id == r]
        d = np.concatenate([[0.0], np.cumsum(step_km(lat[ii], lon[ii])[:-1])])
        piece = np.floor(d / seg_km).astype(int)
        for pc in np.unique(piece):
            sel = piece == pc
            jj, dd = ii[sel], d[sel]
            nxt = np.flatnonzero(piece == pc + 1)
            length = (d[nxt[0]] if len(nxt) else dd[-1]) - dd[0]  # up to the next piece's first sample
            if length < min_km:
                continue
            mid = jj[np.argmin(np.abs(dd - (dd[0] + length / 2)))]
            il, io = grid_cell(lat[mid], lon[mid])
            pp = p[jj]
            ng = int(ok_h[jj].sum())
            rows.append(
                {
                    "flight": flight,
                    "valid_time": vts[k[jj[0]]],
                    "area": area[jj[0]],
                    "level_hpa": int(lev[jj[0]]),
                    "seg": seg_no,
                    "t_start": t.iloc[jj[0]],
                    "t_end": t.iloc[jj[-1]],
                    "t_mid": t.iloc[mid],
                    "lat_mid": lat[mid],
                    "lon_mid": lon[mid],
                    "ilat": int(il),
                    "ilon": int(io),
                    "p_mean": float(pp.mean()),
                    "p_min": float(pp.min()),
                    "p_max": float(pp.max()),
                    "in_window": bool(np.all(np.abs(pp - lev[jj[0]]) <= window)),
                    "length_km": float(length),
                    "n": len(jj),
                    "n_good": ng,
                    "good_frac": ng / len(jj),
                    "labelled": bool(ng >= MIN_GOOD_N and ng / len(jj) >= MIN_GOOD_FRAC),
                }
            )
            seg_of[jj] = seg_no
            seg_no += 1
    return pd.DataFrame(rows, columns=SEGMENT_COLUMNS), seg_of


def segment_humidity(
    df: pd.DataFrame, seg_of: np.ndarray, thresholds: Iterable[float] = THRESHOLDS
) -> pd.DataFrame:
    """Humidity summaries per segment number (good samples only): ``rhi_mean``, ``rhi_max``, ``rhi_p90``,
    ``rhi_err_mean``, ``t_mean_k``, ``f_ge100`` (fraction of good samples with RHi >= 1) and, per threshold,
    ``any_ge###`` (any good sample >= thr; at 1.00 the declared primary event) and ``mean_ge###`` (segment
    mean >= thr)."""
    d = pd.DataFrame(
        {
            "seg": np.asarray(seg_of),
            "rhi": df["rhi"].to_numpy(float),
            "err": df["rhi_err"].to_numpy(float),
            "t": df["t_k"].to_numpy(float),
        }
    )
    d = d[(d["seg"] >= 0) & np.isfinite(d["rhi"])]
    d["ge"] = (d["rhi"] >= 1.0).astype(float)
    g = d.groupby("seg")
    out = pd.DataFrame(
        {
            "rhi_mean": g["rhi"].mean(),
            "rhi_max": g["rhi"].max(),
            "rhi_p90": g["rhi"].quantile(0.9),
            "rhi_err_mean": g["err"].mean(),
            "t_mean_k": g["t"].mean(),
            "f_ge100": g["ge"].mean(),
        }
    )
    for thr in thresholds:
        tag = f"{int(round(thr * 100)):03d}"
        out[f"any_ge{tag}"] = (out["rhi_max"] >= thr).astype(float)
        out[f"mean_ge{tag}"] = (out["rhi_mean"] >= thr).astype(float)
    return out.reset_index()


# ------------------------------------------------------------------------------------- compact tables
# The raw NetCDF files are large (1.6 GB for Iberia, 5.5 GB for France); everything the project needs is
# copied, unchanged and with its flags, into two compact tables under $AWR_DATA_DIR/iagos/ (never the repo):
#   cruise/   samples with 150 <= p <= 350 hPa inside the union of AREAS (contrails, step 2);
#   profiles/ samples with 400 <= p <= 850 hPa inside the union of AREAS (ascent/descent layers, icing).
# Values are copied as stored (fill values -> NaN), flags as int8; no flag is applied here.
UNION_BOX = (27.5, 52.0, -18.5, 10.0)
PROFILE_P = (400.0, 850.0)
_COPY = {  # output column -> (variable, its validity flag, its process flag)
    "t_k": ("air_temp_P1", "air_temp_P1_validity_flag", "air_temp_P1_process_flag"),
    "rhi": ("RHI_P1", "RHI_P1_validity_flag", "RHI_P1_process_flag"),
    "rhi_err": ("RHI_P1_error", None, None),
    "rhl": ("RHL_P1", "RHL_P1_validity_flag", "RHL_P1_process_flag"),
    "h2o_ppm": ("H2O_gas_P1", "H2O_gas_P1_validity_flag", "H2O_gas_P1_process_flag"),
    "u_ms": ("zon_wind_AC", "zon_wind_AC_validity_flag", None),
    "v_ms": ("mer_wind_AC", "mer_wind_AC_validity_flag", None),
}
CLOUD_HINTS = ("cloud", "bcp")  # a cloud-probe variable is copied as `bcp` if a file has one


def _phase(n: int, attrs) -> np.ndarray:
    """'ascent' before ``index_ascent``, 'descent' after ``index_descent``, else 'cruise' (file
    attributes)."""
    out = np.full(n, "cruise", dtype=object)
    try:
        ia = int(_attr(attrs["index_ascent"]).split()[0])
        idn = int(_attr(attrs["index_descent"]).split()[0])
        out[: max(ia, 0)] = "ascent"
        out[max(idn, 0) :] = "descent"
    except (KeyError, ValueError, IndexError):
        out[:] = "unknown"
    return out


def compact_flight(ts_path, l4_path=None) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """(cruise rows, profile rows, flight metadata) of one flight; see the comment above."""
    import h5py

    with h5py.File(ts_path, "r") as f:
        t0 = _time_origin(_attr(f["UTC_time"].attrs["units"]))
        sec = np.asarray(f["UTC_time"][()], float)
        lat, lon = _arr(f, "lat"), (_arr(f, "lon") + 180.0) % 360.0 - 180.0
        p = _arr(f, "air_press_AC") / 100.0
        a0, a1, o0, o1 = UNION_BOX
        inbox = (lat >= a0) & (lat <= a1) & (lon >= o0) & (lon <= o1)
        mc = inbox & (p >= P_MIN) & (p <= P_MAX)
        mp = inbox & (p >= PROFILE_P[0]) & (p <= PROFILE_P[1])
        keep = mc | mp
        name = _attr(f.attrs["flight_name"]) if "flight_name" in f.attrs else Path(ts_path).name[17:33]
        meta = {
            "flight": name,
            "program": _attr(f.attrs.get("program", "")),
            "platform": _attr(f.attrs.get("platform", "")),
            "departure": _attr(f.attrs.get("departure_airport", "")),
            "arrival": _attr(f.attrs.get("arrival_airport", "")),
            "file_version": _attr(f.attrs.get("file_version", "")),
            "n_samples": len(sec),
            "n_cruise_box": int(mc.sum()),
            "n_profile_box": int(mp.sum()),
            "has_l4": l4_path is not None,
            "cloud_vars": ",".join(k for k in f.keys() if any(h in k.lower() for h in CLOUD_HINTS)),
        }
        if not keep.any():
            return pd.DataFrame(), pd.DataFrame(), meta
        ix = np.flatnonzero(keep)
        d = {
            "flight": name,
            "time": t0 + pd.to_timedelta(sec[ix], unit="s"),
            "lat": lat[ix].astype("float32"),
            "lon": lon[ix].astype("float32"),
            "p_hpa": p[ix].astype("float32"),
            "p_flag": _arr(f, "air_press_AC_validity_flag", "int64")[ix].astype("int8"),
            "phase": _phase(len(sec), f.attrs)[ix],
        }
        for col, (v, vf, pf) in _COPY.items():
            d[col] = _arr(f, v)[ix].astype("float32") if v in f else np.full(len(ix), np.nan, "float32")
            if vf:
                d[f"{col}_flag"] = (_arr(f, vf, "int64")[ix] if vf in f else np.full(len(ix), 7)).astype(
                    "int8"
                )
            if pf:
                d[f"{col}_proc"] = (_arr(f, pf, "int64")[ix] if pf in f else np.full(len(ix), 0)).astype(
                    "int8"
                )
        cloud = [k for k in f.keys() if any(h in k.lower() for h in CLOUD_HINTS) and not k.endswith("_flag")]
        d["bcp"] = _arr(f, cloud[0])[ix].astype("float32") if cloud else np.full(len(ix), np.nan, "float32")
        d["bcp_flag"] = (
            _arr(f, cloud[0] + "_validity_flag", "int64")[ix]
            if cloud and cloud[0] + "_validity_flag" in f
            else np.full(len(ix), 7)
        ).astype("int8")
    df = pd.DataFrame(d)
    df["pv"] = np.float32(np.nan)
    df["p_pv2_hpa"] = np.float32(np.nan)
    if l4_path is not None:
        l4 = read_l4(l4_path)
        m = df[["time"]].merge(l4, on="time", how="left")
        df["pv"] = m["pv"].to_numpy("float32")
        df["p_pv2_hpa"] = m["p_pv2_hpa"].to_numpy("float32")
    is_c = mc[ix]
    return df[is_c].reset_index(drop=True), df[~is_c].reset_index(drop=True), meta


def frame_from_table(tab: pd.DataFrame, humidity: bool = False) -> pd.DataFrame:
    """The :func:`read_flight` frame rebuilt from compact-table rows of one flight (same flag rules)."""
    df = pd.DataFrame(
        {
            "time": pd.to_datetime(tab["time"], utc=True).to_numpy(),
            "lat": tab["lat"].to_numpy(float),
            "lon": tab["lon"].to_numpy(float),
        }
    )
    df["time"] = pd.to_datetime(df["time"], utc=True)
    df["p_hpa"] = np.where(tab["p_flag"].to_numpy() == GOOD, tab["p_hpa"].to_numpy(float), np.nan)
    ok = (tab["rhi_flag"].to_numpy() == GOOD) & (tab["rhi_proc"].to_numpy() == FINAL)
    df["rhi_ok"] = ok
    if humidity:
        df["rhi"] = np.where(ok, tab["rhi"].to_numpy(float), np.nan)
        df["rhi_err"] = np.where(ok, tab["rhi_err"].to_numpy(float), np.nan)
        df["rhi_flag"] = tab["rhi_flag"].to_numpy(int)
        df["t_k"] = np.where(tab["t_k_flag"].to_numpy() == GOOD, tab["t_k"].to_numpy(float), np.nan)
        df["pv"] = tab["pv"].to_numpy(float)
    return df.sort_values("time", kind="stable").reset_index(drop=True)


def read_winds(ts_path) -> pd.DataFrame:
    """``time``, ``u_ms``, ``v_ms`` and their validity flags (aircraft winds, zon/mer_wind_AC)."""
    import h5py

    with h5py.File(ts_path, "r") as f:
        t0 = _time_origin(_attr(f["UTC_time"].attrs["units"]))
        out = {"time": t0 + pd.to_timedelta(np.asarray(f["UTC_time"][()], float), unit="s")}
        for col, (v, vf, _) in (("u_ms", _COPY["u_ms"]), ("v_ms", _COPY["v_ms"])):
            out[col] = _arr(f, v).astype("float32")
            out[f"{col}_flag"] = _arr(f, vf, "int64").astype("int8")
    return pd.DataFrame(out)
