"""Phase 7, block M3 (wind): the case frame of the ten new airports for the candidates V1 to V6 (plan v4, 7.1).

One row per case (airport, 00 UTC run, lead 9..72 h every 3 h) of the learning period with its label (the
EFFECTIVE event of the airport, E4) and every column of the table of 7.1, built exactly as ``results/phase7/g0/
feature_matrix.csv`` (E2) says and read ONLY through ``awr.custody.DevReader``:

* ``ifs_k/ifs_n`` ... ``gefs_f``: member counts of the event indicator with NO 90-day correction, and the
  smoothed logit ``ifs_f = logit((k + 0.5)/(n + 1))`` (``awr.fog_models.frac_logit`` with the actual n);
* ``xw_mean, xw_sd, tw_mean, tw_sd``: mean and standard deviation over ALL members of IFS and GEFS (ddof = 1)
  of the per-member XW and TW of plan 4.2: type A (AIP criterion): the maximum over the ends of the
  configuration of the cross-wind and of the tail-wind; type B (common indicator): the smallest cross-wind over
  the usable ends and the tail-wind of that end;
* ``sec<s>_<band>``: 24 indicators: sector of the direction of the ensemble-mean wind (8 sectors of 45 degrees
  from north: ``floor(dir / 45)``) x band of the valid hour (night 21-06, morning 06-12, afternoon 12-21 UTC);
* ``ifs_inv850`` (IFS mean of T850 - T2m), ``gefs_tcc`` and ``gefs_lw`` (GEFS means of total cloud cover and
  downward long-wave) at the valid hour, from ``ens_fog``;
* ``obs_spd, obs_xw, obs_tw`` of the last METAR with observation time <= 07:00 UTC of the run day (gust speed
  and the formulas of 4.2; variable wind: both equal to the speed), ``obs_*_x`` = each x (1 - lead/72) and
  ``obs_missing`` (no report in the 72 hours before 07:00).  ``obs_time_max`` / ``avail_assumed`` keep the real
  time of the report consumed and ``+ LAT_METAR`` (2.3): always <= the availability of the case.

``lo`` and ``hi`` are the earliest and latest of the four times of the case (``awr.custody.wind_times``).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from awr import a0_surface as a0
from awr import crosswind_spain as cs
from awr import custody as cu

LEADS = tuple(range(9, 73, 3))
END = pd.Timestamp("2025-01-01", tz="UTC")  # members_from_parts keeps valid < END
BANDS = ("noche", "manana", "tarde")
SECTORS = tuple(range(8))
SEC_COLUMNS = tuple(f"sec{s}_{b}" for s in SECTORS for b in BANDS)
OBS_MAX_AGE = pd.Timedelta(hours=72)
OBS_CUT_H = 7.0  # the last METAR with observation time <= 07:00 UTC of the run day
FRAME_COLUMNS = (
    "icao", "init_time", "lead_h", "valid_time", "lo", "hi", "o", "ifs_k", "ifs_n", "gefs_k", "gefs_n", "ifs_f",
    "gefs_f", "xw_mean", "xw_sd", "tw_mean", "tw_sd", *SEC_COLUMNS, "ifs_inv850", "gefs_tcc", "gefs_lw", "obs_spd",
    "obs_spd_x", "obs_xw", "obs_xw_x", "obs_tw", "obs_tw_x", "obs_missing", "obs_time_max", "avail_assumed",
)


# =========================================================================== per member / per report
def ends_xw_tw(spec: cs.WindEventSpec, g, d, vrb=None):
    """``(XW, TW)`` of speed ``g`` (kt) from direction ``d`` for the event ``spec`` (plan 4.2): type A (``aip``)
    the maximum over the ends of the cross-wind and of the tail-wind; type B (``common``) the smallest
    cross-wind over the usable ends and the tail-wind of that end (the first end on ties)."""
    xw_e, tw_e = cs._components(g, d, spec.bearings, vrb)
    if spec.kind == "aip":
        return xw_e.max(axis=0), tw_e.max(axis=0)
    idx = np.where(np.isfinite(xw_e), xw_e, np.inf).argmin(axis=0)
    xw = np.take_along_axis(xw_e, idx[None, ...], axis=0)[0]
    tw = np.take_along_axis(tw_e, idx[None, ...], axis=0)[0]
    return xw, tw


def _sums(x: np.ndarray, axis: int = 1):
    ok = np.isfinite(x)
    xs = np.where(ok, x, 0.0)
    return ok.sum(axis=axis), xs.sum(axis=axis), (xs * xs).sum(axis=axis)


def member_pass(spec: cs.WindEventSpec, cases: pd.DataFrame, arrs: dict, chunk: int = 3000) -> pd.DataFrame:
    """Per case of one model: event counts ``k, n`` (no correction; ``awr.crosswind_spain.case_counts``
    semantics), the sums of XW and TW over the finite members and of u and v (for the ensemble-mean direction)."""
    nc = len(cases)
    mask = cs.in_local_window(cases["valid_time"].to_numpy(), spec)
    cols = {c: np.full(nc, np.nan) for c in ("k", "n", "nxw", "sxw", "sxw2", "ntw", "stw", "stw2", "nuv", "su", "sv")}
    gust = arrs.get("gust")
    for s in range(0, nc, chunk):
        sl = slice(s, min(s + chunk, nc))
        speed, gspd, direction = cs.member_speed_dir(arrs["u10"][sl], arrs["v10"][sl], None if gust is None else gust[sl])
        sp = speed if spec.use_mean_speed else gspd
        ev = np.where(mask[sl, None], cs.indicator(spec, sp, direction), np.nan)
        cols["k"][sl], cols["n"][sl] = np.nansum(ev, axis=1), np.isfinite(ev).sum(axis=1)
        xw, tw = ends_xw_tw(spec, sp, direction)
        xw, tw = np.where(mask[sl, None], xw, np.nan), np.where(mask[sl, None], tw, np.nan)
        cols["nxw"][sl], cols["sxw"][sl], cols["sxw2"][sl] = _sums(xw)
        cols["ntw"][sl], cols["stw"][sl], cols["stw2"][sl] = _sums(tw)
        u, v = arrs["u10"][sl].astype(float), arrs["v10"][sl].astype(float)
        uv = np.isfinite(u) & np.isfinite(v)
        cols["nuv"][sl] = uv.sum(axis=1)
        cols["su"][sl], cols["sv"][sl] = np.where(uv, u, 0.0).sum(axis=1), np.where(uv, v, 0.0).sum(axis=1)
    out = cases[["init_time", "lead_h", "valid_time"]].copy().reset_index(drop=True)
    for c, a in cols.items():
        out[c] = a
    return out


def _mean_sd(n, s, s2):
    n = np.asarray(n, float)
    with np.errstate(all="ignore"):
        mean = s / n
        var = (s2 - s * s / n) / (n - 1.0)
    return np.where(n >= 1, mean, np.nan), np.where(n >= 2, np.sqrt(np.maximum(var, 0.0)), np.nan)


def sector_band(u_mean, v_mean, valid_time) -> tuple[np.ndarray, np.ndarray]:
    """``(sector 0..7, band 0..2)``: sector of the direction (deg, from north, 45-degree sectors starting at
    north) of the ensemble-mean wind and band of the UTC valid hour (night 21-06, morning 06-12, afternoon 12-21)."""
    from awr.crosswind import uv_to_speed_dir

    _, d = uv_to_speed_dir(np.asarray(u_mean, float), np.asarray(v_mean, float))
    sec = np.where(np.isfinite(d), np.floor(np.mod(d, 360.0) / 45.0), -1).astype(int)
    h = pd.DatetimeIndex(pd.to_datetime(np.asarray(valid_time), utc=True)).hour.to_numpy()
    band = np.where((h >= 21) | (h < 6), 0, np.where(h < 12, 1, 2))
    return sec, band


def add_sector_columns(df: pd.DataFrame, sec: np.ndarray, band: np.ndarray) -> pd.DataFrame:
    new = {f"sec{s}_{b}": ((sec == s) & (band == i)).astype(np.int8) for s in SECTORS for i, b in enumerate(BANDS)}
    return pd.concat([df, pd.DataFrame(new, index=df.index)], axis=1)


# =========================================================================== observations (V4)
def last_report_features(metar: pd.DataFrame, spec: cs.WindEventSpec, days) -> pd.DataFrame:
    """For every run day D (00 UTC): the last report with observation time <= D + 07:00 and no more than 72 h
    old: ``obs_spd`` (gust speed, or mean speed for a mean-speed event), ``obs_xw``, ``obs_tw`` and the
    observation time ``obs_time_max``.  ``obs_missing`` = 1 when there is none."""
    rep = cs.clean_reports(metar)
    sp = rep["s"] if spec.use_mean_speed else rep["g"]
    xw, tw = ends_xw_tw(spec, sp.to_numpy(float), rep["drct"].to_numpy(float), rep["vrb"].to_numpy(bool))
    r = pd.DataFrame({"obs_time_max": rep["valid"].astype("datetime64[ns, UTC]"), "obs_spd": sp.to_numpy(float),
                      "obs_xw": xw, "obs_tw": tw}).sort_values("obs_time_max")
    days = pd.DatetimeIndex(pd.to_datetime(days, utc=True)).unique().sort_values().as_unit("ns")
    q = pd.DataFrame({"day": days, "cut": days + pd.Timedelta(hours=OBS_CUT_H)})
    m = pd.merge_asof(q, r, left_on="cut", right_on="obs_time_max", direction="backward", tolerance=OBS_MAX_AGE)
    m["obs_missing"] = m["obs_time_max"].isna().astype(float)
    return m.drop(columns="cut").rename(columns={"day": "init_time"})


# =========================================================================== ens_fog means (V3)
def _fog_means(reader, icao: str, model: str, months) -> pd.DataFrame:
    want = {"ifs": {"temperature_850hpa": "t850", "temperature_2m": "t2"},
            "gefs": {"total_cloud_cover_atmosphere": "tcc", "downward_long_wave_radiation_flux_surface": "lw"}}[model]
    parts = []
    for mo in months:
        d = reader.ens(model, icao, mo, root="ens_fog")
        d = d[["init_time", "lead_h"] + list(want)].rename(columns=want)
        if model == "ifs":
            d["inv850"] = d["t850"].astype(float) - d["t2"].astype(float)
            d = d[["init_time", "lead_h", "inv850"]]
        parts.append(d.groupby(["init_time", "lead_h"], as_index=False).mean())
    out = pd.concat(parts, ignore_index=True).drop_duplicates(["init_time", "lead_h"], keep="last")
    out["lead_h"] = out["lead_h"].astype(int)
    return out.rename(columns={c: f"{model}_{c}" for c in out.columns if c not in ("init_time", "lead_h")})


# =========================================================================== the frame of one airport
def build_airport_frame(icao: str, reader, log=print) -> pd.DataFrame:
    """The frame of ``icao`` (see the module docstring), cases with a label and both models present."""
    spec = cs.effective_event(icao)
    if spec is None:
        raise ValueError(f"{icao}: no effective event (n/r)")
    metar = reader.metar(icao)
    obs = cs.observed_table(metar, [spec], a0.wind_times(metar))
    label = obs.set_index("valid_time")[spec.event_id]
    tabs = {}
    for m in a0.WIND_MODELS:
        months = a0.available_months(reader, m, icao)
        if not months:
            raise FileNotFoundError(f"{icao}: no {m} ensemble month in the development allow-list")
        parts = [reader.ens(m, icao, mo) for mo in months]
        cases, arrs = a0.members_from_parts(parts, m, END)
        tabs[m] = member_pass(spec, cases, arrs)
        log(f"{icao} {m}: {len(cases)} cases")
        del arrs, parts
    keys = ["init_time", "lead_h", "valid_time"]
    t = tabs["ifs"].merge(tabs["gefs"], on=keys, suffixes=("_i", "_g"))
    df = t[keys].copy()
    df.insert(0, "icao", icao)
    df["o"] = label.reindex(pd.DatetimeIndex(df["valid_time"])).to_numpy(float)
    for m, sfx in (("ifs", "_i"), ("gefs", "_g")):
        df[f"{m}_k"], df[f"{m}_n"] = t[f"k{sfx}"].to_numpy(float), t[f"n{sfx}"].to_numpy(float)
        with np.errstate(all="ignore"):
            df[f"{m}_f"] = np.where(df[f"{m}_n"] > 0, _logit((df[f"{m}_k"] + 0.5) / (df[f"{m}_n"] + 1.0)), np.nan)
    both = lambda c: t[f"{c}_i"].to_numpy(float) + t[f"{c}_g"].to_numpy(float)
    df["xw_mean"], df["xw_sd"] = _mean_sd(both("nxw"), both("sxw"), both("sxw2"))
    df["tw_mean"], df["tw_sd"] = _mean_sd(both("ntw"), both("stw"), both("stw2"))
    nuv = both("nuv")
    with np.errstate(all="ignore"):
        um, vm = both("su") / nuv, both("sv") / nuv
    sec, band = sector_band(um, vm, df["valid_time"])
    df = add_sector_columns(df, sec, band)
    months_f = {m: a0.available_months(reader, m, icao, root="ens_fog") for m in a0.WIND_MODELS}
    for m in a0.WIND_MODELS:
        fm_ = _fog_means(reader, icao, m, months_f[m])
        df = df.merge(fm_, on=["init_time", "lead_h"], how="left")
    df["init_time"] = pd.DatetimeIndex(df["init_time"]).as_unit("ns")
    ob = last_report_features(metar, spec, df["init_time"].unique())
    df = df.merge(ob, on="init_time", how="left")
    for c in ("obs_spd", "obs_xw", "obs_tw"):
        df[f"{c}_x"] = df[c] * (1.0 - df["lead_h"] / 72.0)
    df["avail_assumed"] = df["obs_time_max"] + cu.LAT_METAR
    df["lo"] = df["init_time"]
    df["hi"] = pd.DatetimeIndex(df["valid_time"]).as_unit("ns")
    keep = df["o"].notna() & (df["ifs_n"] > 0) & (df["gefs_n"] > 0) & df["lead_h"].isin(LEADS)
    df = df.loc[keep, list(FRAME_COLUMNS)].reset_index(drop=True)
    log(f"{icao}: {len(df)} cases with label and both models")
    return df


def _logit(p):
    p = np.asarray(p, float)
    return np.log(p) - np.log1p(-p)
