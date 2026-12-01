"""Phase 6, step 1: ice-supersaturated regions (ISSR) and persistent-contrail potential.

Truth is the IGRA2 radiosonde (Madrid 08221 for the primary result); forecasts are the GEFS v12 members
extracted by the ``contrails`` job of :mod:`awr.upper` (docs/upper_air_schema.md). Everything here is pure
pandas/numpy/torch (no network); ``scripts/phase6_contrails.py`` runs the protocol.

Radiosonde humidity
-------------------
The RH column of IGRA2 is empty for the Spanish stations in 2020+ (``awr.sources.igra``); the humidity is the
dewpoint depression ``dpdp_c`` of the TEMP/BUFR message. The dewpoint is taken **over liquid water at every
temperature** (the usual radiosonde reporting convention; an assumption, IGRA2 does not state it):
``e = e_w(T - DPDP)`` and ``RHi = e / e_i(T)`` (Murphy and Koop 2005, :mod:`awr.physics.thermo`). The whole
truth rests on it: were the dewpoint a frost point, ``RHi = e_i(T - DPDP) / e_i(T) <= 1`` by construction
(DPDP >= 0), so no ice supersaturation could ever be reported and every ISSR label would vanish. Under the
water convention RHi is bounded by water saturation (``e_w(T)/e_i(T)``: 141 % at -35 C, 160 % at -50 C,
183 % at -70 C); the 2020-2022 maxima (``humidity_checks``: 143-159 %) stay below that bound in every
temperature band. That is consistent with the convention, not a proof of it. Known limits, kept visible
in the outputs:

* resolution: in the TEMP code (table 0777) depressions up to 5.0 C come in tenths and above 5 C in whole
  degrees. RHi = 100 % is a DPDP of 3.4-4.1 C between -35 and -70 C, in the tenths region, but labels
  near the threshold are still sensitive to the rounding: a +-0.05 C shift of every DPDP flips a few
  percent of the ISSR labels (``resolution_sensitivity.csv``). RHi between about 78 % and 85-89 % cannot be
  represented at all (5.0 C jumps to 6 C), so the 90 % threshold is coarse;
* missing humidity: levels without DPDP are wind-only levels (no temperature either); at the standard
  levels 300/250/200 hPa DPDP is present in more than 99.8 % of the 2020-2022 soundings;
* sensor: the sonde model in 2020-2026 is not in the IGRA2 station history (last entries 1992-2004).
  Capacitive sensors read dry and with a time lag at cold temperatures, and a sensor can come out of a
  cloud iced (reading too moist); a sonde ISSR flag is a weak truth. Results are also given by
  temperature band and for the 90/95/105 % thresholds.

Events (unit = sounding x target level L in 300/250/200 hPa): ISSR if any level of the sounding with
humidity within L +- 25 hPa has RHi >= 1 (ISSR090/095/105 for the other thresholds); PC if, at one such
level, RHi >= 1 and T is below the Schmidt-Appleman threshold (Schumann 1996, efficiency ``ETA_PC``).
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from awr.config import DATA_DIR
from awr.physics import contrails as sac
from awr.physics.thermo import e_sat_ice, e_sat_liquid
from awr.upper.derive import box_summary
from awr.upper.schema import CONTRAIL_LEVELS

LEVELS = (300, 250, 200)  # target levels, hPa (about FL300/FL340/FL390 in the ISA)
LEADS = (24, 36)  # h from the 00 UTC run: valid 00 and 12 UTC of the next day
WINDOW_HPA = 25.0
THRESHOLDS = (0.90, 0.95, 1.00, 1.05)
ETA_PC = 0.30  # propulsion efficiency of the PC event (design choice; 0.40 is the stored sensitivity)
MADRID = "SPM00008221"
STATIONS = ("SPM00008221", "SPM00008190", "SPM00008383", "SPM00008430", "SPM00060018")
TEST_START = pd.Timestamp("2023-01-01", tz="UTC")  # closed test: 2023-2026 humidity is read only with --final
MATCH_TOL = pd.Timedelta(hours=2)  # nominal sounding time vs GEFS valid time
EVENTS = ("ISSR", "ISSR090", "ISSR095", "ISSR105", "PC")


def event_name(thr: float) -> str:
    return "ISSR" if abs(thr - 1.0) < 1e-9 else f"ISSR{int(round(thr * 100)):03d}"


# ------------------------------------------------------------------------------------------ radiosondes
def sonde_humidity(t_c, dpdp_c) -> tuple[np.ndarray, np.ndarray]:
    """(RHw, RHi) as fractions from temperature and dewpoint depression (C), dewpoint over liquid water."""
    t = np.asarray(t_c, dtype="float64") + 273.15
    e = e_sat_liquid(t - np.asarray(dpdp_c, dtype="float64"))
    return e / e_sat_liquid(t), e / e_sat_ice(t)


PART_DIR = "phase6/igra_parts"  # under DATA_DIR: the IGRA2 levels split at TEST_START


def sonde_part_paths(station: str, data_dir: Path = DATA_DIR) -> dict:
    """Paths of the two partitions of a station's levels: ``pre`` (before TEST_START) and ``test``."""
    d = Path(data_dir) / PART_DIR
    sid = station[-5:]
    return {"pre": d / f"{sid}_levels_pre_test.parquet", "test": d / f"{sid}_levels_test.parquet"}


def partition_levels(station: str, data_dir: Path = DATA_DIR) -> dict:
    """Data preparation, run once outside development (``phase6_contrails.py --partition-sondes``): split
    the IGRA2 levels file of a station into a pre-test file and a test file, so that development opens
    only the first. This step decodes the whole file (it is one row group) but computes nothing from it;
    it checks that the two parts add up to the original rows. Returns the partition paths."""
    src = Path(data_dir) / "igra" / f"{station[-5:]}_levels.parquet"
    lev = pd.read_parquet(src)
    t = pd.to_datetime(lev["time"], utc=True)
    paths = sonde_part_paths(station, data_dir)
    paths["pre"].parent.mkdir(parents=True, exist_ok=True)
    pre, test = lev[t < TEST_START], lev[t >= TEST_START]
    if len(pre) + len(test) != len(lev):
        raise RuntimeError("partition lost rows")
    pre.to_parquet(paths["pre"], index=False)
    test.to_parquet(paths["test"], index=False)
    return paths


def load_levels(
    station: str, final: bool = False, data_dir: Path = DATA_DIR, source=None, dpdp_shift: float = 0.0
) -> pd.DataFrame:
    """IGRA2 levels of a station (125-375 hPa) with RHw/RHi.

    Without ``final`` only the pre-test partition is opened (:func:`partition_levels`); the test
    partition is not read at all, so no test dewpoint depression is decoded (the closed test). The date
    filter is still pushed into the reader as a second guard. ``source`` overrides the files: a dict
    ``{"pre": .., "test": ..}`` of paths or file-likes (for tests); ``dpdp_shift`` (C) perturbs every
    reported depression (resolution sensitivity)."""
    parts = source if source is not None else sonde_part_paths(station, data_dir)
    if isinstance(parts["pre"], Path) and not parts["pre"].is_file():
        raise FileNotFoundError(f"{parts['pre']} missing: run phase6_contrails.py --partition-sondes")
    srcs = [parts["pre"], parts["test"]] if final else [parts["pre"]]
    filters = None if final else [("time", "<", TEST_START)]
    lev = pd.concat([pd.read_parquet(s, filters=filters) for s in srcs], ignore_index=True)
    lo, hi = min(LEVELS) - 2 * WINDOW_HPA - 25, max(LEVELS) + 2 * WINDOW_HPA + 25
    lev = lev[(lev["p_hpa"] >= lo) & (lev["p_hpa"] <= hi)].copy()
    lev["time"] = pd.to_datetime(lev["time"], utc=True)
    if not final and (lev["time"] >= TEST_START).any():  # guard: the partition must hold no test row
        raise RuntimeError("test-period soundings read in development mode")
    if dpdp_shift:
        lev["dpdp_c"] = (lev["dpdp_c"].astype("float64") + dpdp_shift).clip(lower=0.0)
    rhw, rhi = sonde_humidity(lev["t_c"], lev["dpdp_c"])
    lev["rhw"], lev["rhi"] = rhw, rhi
    return lev.reset_index(drop=True)


def sounding_events(
    lev: pd.DataFrame,
    levels: Iterable[int] = LEVELS,
    window: float = WINDOW_HPA,
    thresholds: Iterable[float] = THRESHOLDS,
    eta: float = ETA_PC,
) -> pd.DataFrame:
    """One row per (sounding, target level): counts, window maximum of RHi, event flags.

    ``n_t``: levels with temperature in L +- window; ``n_h``: of those, levels with humidity. Events are NaN
    when ``n_h`` is 0. ``t_c``/``rhi_std`` come from the level closest to L (the standard level if present).
    """
    out = []
    lev = lev[lev["t_c"].notna()]
    for L in levels:
        w = lev[(lev["p_hpa"] >= L - window) & (lev["p_hpa"] <= L + window)].copy()
        if w.empty:
            continue
        w["dist"] = (w["p_hpa"] - L).abs()
        hum = w["rhi"].notna().to_numpy()
        forms = sac.sac_forms(
            w["t_c"].to_numpy(float) + 273.15,
            100.0 * w["p_hpa"].to_numpy(float),
            np.nan_to_num(w["rhw"].to_numpy(float)),
            eta,
        )
        w["pc"] = np.where(hum, forms & (np.nan_to_num(w["rhi"].to_numpy(float)) >= 1.0), np.nan)
        g = w.groupby(["station", "time"], sort=True)
        rec = pd.DataFrame(
            {
                "launch": g["launch"].first(),
                "n_t": g["t_c"].size(),
                "n_h": g["rhi"].count(),
                "rhi_max": g["rhi"].max(),
                "pc_any": g["pc"].max(),
            }
        )
        near = w.sort_values("dist").groupby(["station", "time"], sort=True).first()
        rec["t_c"] = near["t_c"]
        rec["rhi_std"] = near["rhi"]
        rec["level_hpa"] = L
        for thr in thresholds:
            rec[event_name(thr)] = np.where(rec["n_h"] > 0, (rec["rhi_max"] >= thr).astype(float), np.nan)
        rec["PC"] = np.where(rec["n_h"] > 0, rec["pc_any"], np.nan)
        out.append(rec.drop(columns="pc_any").reset_index())
    ev = pd.concat(out, ignore_index=True)
    ev["level_hpa"] = ev["level_hpa"].astype(int)
    return ev


def match_valid(ev: pd.DataFrame, tol: pd.Timedelta = MATCH_TOL) -> pd.DataFrame:
    """Nominal sounding time -> the 00/12 UTC valid time it verifies (nearest synoptic hour, ``tol``)."""
    t = pd.to_datetime(ev["time"], utc=True)
    syn = t.dt.round("12h")
    ev = ev.assign(valid_time=syn.where((t - syn).abs() <= tol))
    ev = ev[ev["valid_time"].notna()].copy()
    ev["_d"] = (pd.to_datetime(ev["time"], utc=True) - ev["valid_time"]).abs()
    ev = ev.sort_values("_d").drop_duplicates(["station", "valid_time", "level_hpa"]).drop(columns="_d")
    return ev.sort_values(["station", "valid_time", "level_hpa"]).reset_index(drop=True)


def humidity_checks(lev: pd.DataFrame) -> pd.DataFrame:
    """Plausibility of the dewpoint convention by temperature band (call with development data only)."""
    v = lev[lev["rhi"].notna()]
    bands = pd.cut(v["t_c"], [-90, -70, -60, -50, -40, -30, 0]).astype(str)
    g = v.groupby(bands)["rhi"]
    return pd.DataFrame(
        {
            "n": g.size(),
            "p50": g.median(),
            "p99": g.quantile(0.99),
            "p999": g.quantile(0.999),
            "max": g.max(),
            "f_ge100": g.apply(lambda x: float((x >= 1).mean())),
        }
    ).reset_index(names="t_band")


# ------------------------------------------------------------------------------------------------- GEFS
def load_members(job_dir: Path, cells: pd.DataFrame, columns=("t", "q", "rh", "rhi")) -> pd.DataFrame:
    """Member rows of ``contrail_points`` at the given (ilat, ilon) cells, month by month (low memory)."""
    want = cells[["ilat", "ilon"]].drop_duplicates().astype("int16")
    cols = ["init_time", "lead_h", "valid_time", "member", "ilat", "ilon", "level_hpa", *columns]
    parts = []
    for f in sorted((Path(job_dir) / "contrail_points").glob("*.parquet")):
        d = pq.read_table(
            f, columns=cols, filters=[("ilat", "in", sorted(set(want["ilat"].tolist())))]
        ).to_pandas()
        parts.append(d.merge(want, on=["ilat", "ilon"], how="inner"))
    return pd.concat(parts, ignore_index=True)


def light_summary(t: np.ndarray, q: np.ndarray, levels=CONTRAIL_LEVELS) -> dict[str, np.ndarray]:
    """The non-Schmidt-Appleman columns of :func:`awr.upper.derive.box_summary` (same definitions: nanmean,
    nanstd with ddof 1, linear nanquantile, member fractions over valid members) for member arrays of shape
    (members, cells, levels). ``tests/test_contrails.py`` checks it equals ``box_summary`` column by column;
    it exists because the exact Schmidt-Appleman bisection makes ``box_summary`` ~100x slower."""
    import warnings

    from awr.physics.thermo import rh_ice_from_q
    from awr.upper.schema import RHI_QUANTILES, RHI_THRESHOLDS

    p = 100.0 * np.asarray(levels, dtype="float64")[None, None, :]
    cols: dict[str, np.ndarray] = {}
    with np.errstate(invalid="ignore", divide="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        rhi = rh_ice_from_q(t, q, p)
        valid = np.isfinite(rhi) & np.isfinite(t)
        n = valid.sum(axis=0)
        cols["n_members"] = n
        cols["rhi_mean"] = np.nanmean(rhi, axis=0)
        cols["rhi_sd"] = np.nanstd(rhi, axis=0, ddof=1)
        cols["rhi_min"] = np.nanmin(rhi, axis=0)
        cols["rhi_max"] = np.nanmax(rhi, axis=0)
        for qv, arr in zip(RHI_QUANTILES, np.nanquantile(rhi, RHI_QUANTILES, axis=0)):
            cols[f"rhi_q{int(round(qv * 100)):02d}"] = arr
        for thr in RHI_THRESHOLDS:
            cols[f"f_rhi_ge{int(round(thr * 100)):03d}"] = np.where(valid, rhi >= thr, False).sum(axis=0) / n
        cols["t_mean"] = np.nanmean(t, axis=0)
        cols["t_sd"] = np.nanstd(t, axis=0, ddof=1)
        cols["q_mean"] = np.nanmean(q, axis=0)
    return cols


def summaries_from_members(mem: pd.DataFrame, sac_cells: pd.DataFrame | None = None) -> pd.DataFrame:
    """Per (init, lead, cell, level): the ``contrail_box`` summaries recomputed from the members, plus the
    control member (``ctrl_rhi``, ``ctrl_t``). All (init, lead, cell) combinations are processed in one
    vectorised pass. The Schmidt-Appleman columns (``f_sac_*``, ``f_pc_*``) come from the extractor's own
    :func:`awr.upper.derive.box_summary` and are computed only at ``sac_cells`` (NaN elsewhere)."""
    levels = np.asarray(CONTRAIL_LEVELS)
    m = mem.copy()
    m["init_time"] = pd.to_datetime(m["init_time"], utc=True)
    combos = (
        m[["init_time", "lead_h", "ilat", "ilon"]]
        .drop_duplicates()
        .sort_values(["init_time", "lead_h", "ilat", "ilon"])
        .reset_index(drop=True)
    )
    combos["_k"] = np.arange(len(combos))
    m = m.merge(combos, on=["init_time", "lead_h", "ilat", "ilon"])
    lidx = {int(lv): k for k, lv in enumerate(levels)}
    nm = int(m["member"].max()) + 1
    t = np.full((nm, len(combos), len(levels)), np.nan)
    q = np.full_like(t, np.nan)
    li = np.array([lidx[int(v)] for v in m["level_hpa"].to_numpy()])
    t[m["member"].to_numpy().astype(int), m["_k"].to_numpy(), li] = m["t"].to_numpy(float)
    q[m["member"].to_numpy().astype(int), m["_k"].to_numpy(), li] = m["q"].to_numpy(float)
    cols = light_summary(t, q, levels)
    n_c, n_l = len(combos), len(levels)
    rep = np.repeat(np.arange(n_c), n_l)
    df = combos.iloc[rep][["init_time", "lead_h", "ilat", "ilon"]].reset_index(drop=True)
    df["valid_time"] = df["init_time"] + pd.to_timedelta(df["lead_h"].astype(int), unit="h")
    df["grid_lat"] = (90.0 - 0.5 * df["ilat"].astype(float)).astype("float32")
    df["grid_lon"] = (0.5 * df["ilon"].astype(float)).astype("float32")
    df["level_hpa"] = np.tile(levels.astype("int16"), n_c)
    for c, arr in cols.items():
        df[c] = (
            np.asarray(arr, dtype="float64").reshape(-1).astype("float32" if c != "n_members" else "int16")
        )
    for eta_tag in ("30", "40"):
        df[f"f_sac_eta{eta_tag}"] = np.nan
        df[f"f_pc_eta{eta_tag}"] = np.nan
    if sac_cells is not None and len(sac_cells):
        want = combos.merge(
            sac_cells[["ilat", "ilon"]].drop_duplicates().astype(combos["ilat"].dtype), on=["ilat", "ilon"]
        )["_k"].to_numpy()
        if len(want):
            lat = 90.0 - 0.5 * np.arange(361)
            lon = 0.5 * np.arange(720)
            cells = combos.loc[want, ["ilat", "ilon"]].to_numpy().astype(int)
            s = box_summary(t[:, want], q[:, want], cells, lat, lon, pd.Timestamp("2000-01-01", tz="UTC"), 0)
            # box_summary drops rows without members; rebuild its positional index to map back
            ok = (np.isfinite(rh_ice_from_q_(t[:, want], q[:, want], levels)) & np.isfinite(t[:, want])).sum(
                axis=0
            ) > 0
            pos = (want[:, None] * n_l + np.arange(n_l)[None, :])[ok]
            for c in ("f_sac_eta30", "f_sac_eta40", "f_pc_eta30", "f_pc_eta40"):
                df.loc[pos, c] = s[c].to_numpy()
    df = df[df["n_members"] > 0]
    ctrl = m[m["member"] == 0][["init_time", "lead_h", "ilat", "ilon", "level_hpa", "rhi", "t"]].rename(
        columns={"rhi": "ctrl_rhi", "t": "ctrl_t"}
    )
    ctrl["level_hpa"] = ctrl["level_hpa"].astype("int16")
    return df.merge(ctrl, on=["init_time", "lead_h", "ilat", "ilon", "level_hpa"], how="left").reset_index(
        drop=True
    )


def rh_ice_from_q_(t, q, levels):
    from awr.physics.thermo import rh_ice_from_q

    with np.errstate(invalid="ignore", divide="ignore"):
        return rh_ice_from_q(t, q, 100.0 * np.asarray(levels, dtype="float64")[None, None, :])


def member_matrix(
    mem: pd.DataFrame, cases: pd.DataFrame, n_members: int = 31, col: str = "rhi"
) -> np.ndarray:
    """(n_cases, n_members) member values at each case's (init, lead, cell, level); NaN where absent."""
    key = ["init_time", "lead_h", "ilat", "ilon", "level_hpa"]
    c = cases[key].reset_index(drop=True).copy()
    for k in ("lead_h", "ilat", "ilon", "level_hpa"):
        c[k] = c[k].astype(int)
    c["_row"] = np.arange(len(c))
    m = mem[key + ["member", col]].copy()
    for k in ("lead_h", "ilat", "ilon", "level_hpa"):
        m[k] = m[k].astype(int)
    m = m.merge(c, on=key, how="inner")
    out = np.full((len(c), n_members), np.nan)
    out[m["_row"].to_numpy(), m["member"].to_numpy().astype(int)] = m[col].to_numpy(float)
    return out


# --------------------------------------------------------------------------------------------- features
L1_BASE = [
    "rhi_mean",
    "rhi_sd",
    "rhi_q10",
    "rhi_q25",
    "rhi_q50",
    "rhi_q75",
    "rhi_q90",
    "logit_f100",
    "t_mean",
    "lev250",
    "lev200",
    "doy_sin",
    "doy_cos",
    "lead36",
]
NEIGHBOUR = ["up_rhi_q50", "up_rhi_q90", "dn_rhi_q50", "dn_rhi_q90"]
FEATURE_SETS = {"base": L1_BASE, "base+neighbours": L1_BASE + NEIGHBOUR}
DL_COLS = ["ctrl_rhi", "ctrl_t", "lev250", "lev200", "doy_sin", "doy_cos", "lead36"]
EPS_F = 0.5 / 31  # smoothing of the member fraction before the logit


def model_frame(summ: pd.DataFrame, levels: Iterable[int] = LEVELS) -> pd.DataFrame:
    """Rows at the target levels with every predictor. Works on station summaries and on ``contrail_box``
    rows alike (only functions of the stored box summaries, plus ``ctrl_*`` where present)."""
    key = ["init_time", "lead_h", "ilat", "ilon"]
    s = summ.copy()
    s["level_hpa"] = s["level_hpa"].astype(int)
    base = s[s["level_hpa"].isin(list(levels))].copy()
    for tag, dl in (("up", -50), ("dn", 50)):  # up = the stored level above (lower pressure)
        nb = s[key + ["level_hpa", "rhi_q50", "rhi_q90"]].copy()
        nb["level_hpa"] = nb["level_hpa"] - dl
        nb = nb.rename(columns={"rhi_q50": f"{tag}_rhi_q50", "rhi_q90": f"{tag}_rhi_q90"})
        base = base.merge(nb, on=key + ["level_hpa"], how="left")
    f = base["f_rhi_ge100"].astype(float).clip(0, 1)
    fs = (f + EPS_F) / (1 + 2 * EPS_F)
    base["logit_f100"] = np.log(fs / (1 - fs))
    base["lev250"] = (base["level_hpa"] == 250).astype(float)
    base["lev200"] = (base["level_hpa"] == 200).astype(float)
    vt = pd.to_datetime(base["valid_time"], utc=True)
    doy = vt.dt.day_of_year.to_numpy(float)
    base["doy_sin"], base["doy_cos"] = np.sin(2 * math.pi * doy / 365.25), np.cos(2 * math.pi * doy / 365.25)
    base["lead36"] = (base["lead_h"].astype(int) == 36).astype(float)
    base["month"] = vt.dt.month
    return base.reset_index(drop=True)


# ------------------------------------------------------------------------------------------- references
ISSUE_LAG_H = 6  # issue time of the 00 UTC GEFS run (h after init): the project convention of phases 1-2
SONDE_LAG_H = 2  # a sounding is usable this many hours after its nominal time (assumption, see below)
STATE_FALLBACK_H = (0, -12, -24, -36, -48)  # nominal times tried for the state, relative to init 00 UTC


def issue_time(init) -> pd.Series:
    return pd.to_datetime(pd.Series(init), utc=True).reset_index(drop=True) + pd.Timedelta(hours=ISSUE_LAG_H)


def climatology_wf(obs: pd.DataFrame, cases: pd.DataFrame, event: str) -> np.ndarray:
    """C: frequency by calendar month x level from the station's soundings of all calendar years before
    the **issue** year of the case (expanding window from 2020; both synoptic hours pooled). Every sounding
    used is earlier than 1 January of the issue year, hence earlier than the issue time."""
    o = obs[obs[event].notna()]
    vt = pd.to_datetime(o["valid_time"], utc=True)
    agg = (
        pd.DataFrame(
            {
                "year": vt.dt.year.to_numpy(),
                "month": vt.dt.month.to_numpy(),
                "level_hpa": o["level_hpa"].astype(int).to_numpy(),
                "k": o[event].astype(float).to_numpy(),
            }
        )
        .groupby(["year", "month", "level_hpa"])["k"]
        .agg(["sum", "count"])
    )
    cvt = pd.to_datetime(cases["valid_time"], utc=True)
    yrs = issue_time(cases["init_time"]).dt.year.to_numpy()
    out = np.full(len(cases), np.nan)
    for yr in sorted(set(yrs.tolist())):
        rows = np.flatnonzero(yrs == yr)
        win = agg[agg.index.get_level_values("year") < yr].groupby(level=["month", "level_hpa"]).sum()
        key = pd.MultiIndex.from_arrays(
            [cvt.dt.month.to_numpy()[rows], cases["level_hpa"].astype(int).to_numpy()[rows]]
        )
        k, n = win["sum"].reindex(key).to_numpy(), win["count"].reindex(key).to_numpy()
        with np.errstate(all="ignore"):
            out[rows] = k / n
    return out


def _obs_series(obs: pd.DataFrame, event: str) -> pd.Series:
    o = obs[obs[event].notna()]
    s = pd.Series(
        o[event].astype(float).to_numpy(),
        index=pd.MultiIndex.from_arrays(
            [pd.to_datetime(o["valid_time"], utc=True), o["level_hpa"].astype(int)]
        ),
    )
    return s[~s.index.duplicated()]


def latest_state(o: pd.Series, init, level) -> tuple[np.ndarray, np.ndarray]:
    """(state, age_h): the event in the latest sounding usable at the issue time of a 00 UTC run, same
    level. Usable = nominal time <= issue time - SONDE_LAG_H; with ISSUE_LAG_H = 6 that is the 00 UTC
    sounding of the init day, else the previous 12 UTC one, and so on back 48 h (``STATE_FALLBACK_H``).
    NaN when none of them has humidity at that level."""
    init = pd.DatetimeIndex(pd.to_datetime(init, utc=True))
    lv = np.asarray(level, dtype=int)
    state = np.full(len(init), np.nan)
    age = np.full(len(init), np.nan)
    for off in STATE_FALLBACK_H:
        if off > ISSUE_LAG_H - SONDE_LAG_H:
            continue
        v = o.reindex(pd.MultiIndex.from_arrays([init + pd.Timedelta(hours=off), lv])).to_numpy()
        take = np.isnan(state) & np.isfinite(v)
        state[take] = v[take]
        age[take] = ISSUE_LAG_H - off
    return state, age


def persistence_state(obs: pd.DataFrame, cases: pd.DataFrame, event: str) -> np.ndarray:
    return latest_state(_obs_series(obs, event), cases["init_time"], cases["level_hpa"])[0]


def persistence_pairs(o: pd.Series, levels, leads) -> pd.DataFrame:
    """History pairs (state, outcome) for P: one per past 00 UTC run, level and lead. The runs are every
    calendar day of the record, whether or not that day has a sounding: a day without one can still have
    a state (an older sounding) and an outcome (a later one)."""
    t = o.index.get_level_values(0)
    days = pd.date_range(t.min().normalize(), t.max().normalize(), freq="D")
    rows = []
    for L in levels:
        lv = np.full(len(days), int(L))
        s, _ = latest_state(o, days, lv)
        for lead in leads:
            y = o.reindex(pd.MultiIndex.from_arrays([days + pd.Timedelta(hours=int(lead)), lv])).to_numpy()
            rows.append(
                pd.DataFrame(
                    {
                        "day": days,
                        "year": days.year,
                        "oyear": (days + pd.Timedelta(hours=int(lead))).year,
                        "month": days.month,
                        "level_hpa": int(L),
                        "lead_h": int(lead),
                        "s": s,
                        "y": y,
                    }
                )
            )
    return pd.concat(rows, ignore_index=True).dropna()


def persistence_wf(obs: pd.DataFrame, cases: pd.DataFrame, event: str, min_n: int = 10) -> np.ndarray:
    """P: P(event at the valid time | event in the latest sounding usable at the issue time, month, level,
    lead), counted over the days of all calendar years before the issue year whose outcome is also before
    it; the state of those past days follows the same rule (:func:`latest_state`). With no state, or fewer
    than ``min_n`` past pairs in that state, it falls back to C."""
    o = _obs_series(obs, event)
    h = persistence_pairs(
        o, sorted(set(cases["level_hpa"].astype(int))), sorted(set(cases["lead_h"].astype(int)))
    )
    clim = climatology_wf(obs, cases, event)
    init = pd.to_datetime(cases["init_time"], utc=True).reset_index(drop=True)
    state = persistence_state(obs, cases, event)
    out = clim.copy()
    yrs = issue_time(cases["init_time"]).dt.year.to_numpy()
    for yr in sorted(set(yrs.tolist())):
        hy = (
            h[(h["year"] < yr) & (h["oyear"] < yr)]
            .groupby(["month", "level_hpa", "lead_h", "s"])["y"]
            .agg(["sum", "count"])
        )
        r = np.flatnonzero(yrs == yr)
        key = pd.MultiIndex.from_arrays(
            [
                init.dt.month.to_numpy()[r],
                cases["level_hpa"].astype(int).to_numpy()[r],
                cases["lead_h"].astype(int).to_numpy()[r],
                np.nan_to_num(state[r], nan=-1.0),
            ]
        )
        k, n = hy["sum"].reindex(key).to_numpy(), hy["count"].reindex(key).to_numpy()
        use = np.isfinite(state[r]) & (np.nan_to_num(n) >= min_n)
        with np.errstate(all="ignore"):
            out[r] = np.where(use, k / n, clim[r])
    return out


# ----------------------------------------------------------------------------------------- simple levels
D_GRID = np.round(np.arange(0.60, 1.081, 0.02), 2)


def d_threshold(ctrl_rhi, y, grid=D_GRID) -> float:
    """D: the control-member RHi threshold with the lowest Brier score (= error rate) on training rows."""
    x, y = np.asarray(ctrl_rhi, float), np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    errs = [np.mean((x[ok] >= g) != (y[ok] > 0.5)) for g in grid]
    return float(grid[int(np.argmin(errs))])


class QuantileMap:
    """Q: per-level quantile mapping of the model RHi (all members pooled) onto the sonde window-maximum RHi;
    P = fraction of mapped members >= the event threshold."""

    def __init__(self, n_q: int = 99):
        self.qs = np.linspace(0.005, 0.995, n_q)
        self.maps: dict[int, tuple[np.ndarray, np.ndarray]] = {}

    def fit(self, member_rhi: dict[int, np.ndarray], obs_rhi: dict[int, np.ndarray]) -> QuantileMap:
        for L in member_rhi:
            m, o = np.asarray(member_rhi[L], float).ravel(), np.asarray(obs_rhi[L], float).ravel()
            m, o = m[np.isfinite(m)], o[np.isfinite(o)]
            qm = np.quantile(m, self.qs)
            qm = qm + 1e-9 * np.arange(len(qm))  # strictly increasing for np.interp
            self.maps[int(L)] = (qm, np.quantile(o, self.qs))
        return self

    def transform(self, L: int, x) -> np.ndarray:
        qm, qo = self.maps[int(L)]
        return np.interp(np.asarray(x, float), qm, qo)

    def prob(self, L: int, members: np.ndarray, thr: float = 1.0) -> np.ndarray:
        """``members``: (n_cases, n_members) model RHi -> fraction of mapped members >= thr."""
        members = np.asarray(members, float)
        ok = np.isfinite(members)
        mapped = self.transform(L, np.nan_to_num(members))
        return np.where(ok, mapped >= thr, False).sum(axis=1) / np.maximum(ok.sum(axis=1), 1)


# ------------------------------------------------------------------------------------- learned levels
def fit_hgb(
    X: np.ndarray,
    y: np.ndarray,
    max_iter: int,
    max_depth: int,
    lr: float = 0.05,
    seed: int = 0,
    warm_start: bool = False,
):
    """L2: gradient boosting (sklearn HistGradientBoosting; LightGBM's OpenMP runtime is missing on the
    build machine), shallow trees, number of iterations chosen on the validation year by the caller."""
    from sklearn.ensemble import HistGradientBoostingClassifier

    m = HistGradientBoostingClassifier(
        max_iter=int(max_iter),
        max_depth=int(max_depth),
        learning_rate=lr,
        min_samples_leaf=30,
        l2_regularization=1.0,
        early_stopping=False,
        random_state=seed,
        warm_start=warm_start,
    )
    return m.fit(np.asarray(X, float), np.asarray(y, float).astype(int))


class ClassifierNet:
    """L3: small MLP classifier with a learned embedding of the group (target level, or level x station
    when stations are pooled), binary cross-entropy, full-batch Adam with weight decay (the data are a
    few thousand rows), ``n_seeds``
    networks averaged.
    Same design as ``awr.postprocess.drn`` (standardised inputs from training rows, embedding, seeds averaged,
    early stopping on a validation year); that module's output layer is hard-wired to the wind heads, so the
    network is rebuilt here with a single binary head."""

    def __init__(
        self,
        hidden: int = 16,
        emb: int = 2,
        n_seeds: int = 5,
        lr: float = 1e-2,
        wd: float = 1e-3,
        max_epochs: int = 400,
        patience: int = 40,
        batch: int = 0,
    ):
        self.hidden, self.emb, self.n_seeds, self.lr, self.wd = hidden, emb, n_seeds, lr, wd
        self.max_epochs, self.patience, self.batch = max_epochs, patience, batch
        self.nets: list = []
        self.epochs_: list[int] = []
        self.mean_ = self.scale_ = None
        self.n_groups = 1

    def _build(self, n_in: int):
        import torch
        from torch import nn

        hidden, emb, n_groups = self.hidden, self.emb, self.n_groups

        class _Net(nn.Module):
            def __init__(s):
                super().__init__()
                s.emb = nn.Embedding(n_groups, emb)
                s.body = nn.Sequential(nn.Linear(n_in + emb, hidden), nn.ReLU(), nn.Linear(hidden, 1))

            def forward(s, x, g):
                return s.body(torch.cat([x, s.emb(g)], dim=1))[:, 0]

        return _Net()

    def fit(
        self, X, g, y, Xv=None, gv=None, yv=None, epochs: list[int] | None = None, n_groups: int | None = None
    ):
        """With a validation set: early stopping per seed (the best epoch is kept in ``epochs_``). Without:
        each seed trains for the given ``epochs`` (taken from an earlier validated fit)."""
        import torch

        torch.set_num_threads(1)  # tiny network: threads only add OpenMP spin on a shared machine
        X = np.asarray(X, float)
        self.mean_ = X.mean(axis=0)
        self.scale_ = X.std(axis=0)
        self.scale_[self.scale_ < 1e-9] = 1.0
        self.n_groups = int(n_groups or (int(np.max(g)) + 1))
        Xt = torch.tensor((X - self.mean_) / self.scale_, dtype=torch.float32)
        gt = torch.tensor(np.asarray(g), dtype=torch.long)
        yt = torch.tensor(np.asarray(y, float), dtype=torch.float32)
        if Xv is not None:
            Xvt = torch.tensor((np.asarray(Xv, float) - self.mean_) / self.scale_, dtype=torch.float32)
            gvt = torch.tensor(np.asarray(gv), dtype=torch.long)
            yvt = torch.tensor(np.asarray(yv, float), dtype=torch.float32)
        lossf = torch.nn.BCEWithLogitsLoss()
        self.nets, self.epochs_ = [], []
        for s in range(self.n_seeds):
            torch.manual_seed(1000 + s)
            rng = np.random.default_rng(1000 + s)
            net = self._build(X.shape[1])
            opt = torch.optim.Adam(net.parameters(), lr=self.lr, weight_decay=self.wd)
            n_ep = self.max_epochs if epochs is None else max(1, int(epochs[s]))
            best, best_ep, best_state, bad = np.inf, n_ep, None, 0
            for ep in range(1, n_ep + 1):
                net.train()
                perm = rng.permutation(len(Xt)) if self.batch else np.arange(len(Xt))
                step = self.batch or len(perm)  # batch 0 = full batch (one Adam step per epoch)
                for i in range(0, len(perm), step):
                    b = perm[i : i + step]
                    opt.zero_grad()
                    lossf(net(Xt[b], gt[b]), yt[b]).backward()
                    opt.step()
                if Xv is not None:
                    net.eval()
                    with torch.no_grad():
                        vl = float(lossf(net(Xvt, gvt), yvt))
                    if vl < best - 1e-6:
                        best, best_ep, bad = vl, ep, 0
                        best_state = {k: v.clone() for k, v in net.state_dict().items()}
                    else:
                        bad += 1
                        if bad >= self.patience:
                            break
            if best_state is not None:
                net.load_state_dict(best_state)
            self.nets.append(net)
            self.epochs_.append(int(best_ep))
        return self

    def predict_proba(self, X, g, per_seed: bool = False) -> np.ndarray:
        import torch

        Xt = torch.tensor((np.asarray(X, float) - self.mean_) / self.scale_, dtype=torch.float32)
        gt = torch.tensor(np.asarray(g), dtype=torch.long)
        with torch.no_grad():
            ps = np.stack([torch.sigmoid(n.eval()(Xt, gt)).numpy() for n in self.nets])
        return ps if per_seed else ps.mean(axis=0)


# ------------------------------------------------------------------------------------- step 2 / 3 hooks
def iagos_hook(*_args, **_kwargs):
    """Step 2 (v0.6.1): IAGOS in-situ humidity as a second truth for the FROZEN step-1 model (same hash of
    ``results/phase6/frozen_choices.json``). Pending data access; ``phase6_iagos_addendum.md`` must be frozen
    before any IAGOS humidity is crossed with the forecasts."""
    raise NotImplementedError(
        "IAGOS access pending (phase-6 step 2): no numbers until the addendum is frozen"
    )


def opensky_hook(*_args, **_kwargs):
    """Step 3 (v0.6.2): modelled exposure of OpenSky Trino trajectories (at most 40 valid hours, one
    partition per query, in series) to the forecast ISSR. Labelled 'modelled exposure, not observed
    contrails'; never a verification. Pending data access."""
    raise NotImplementedError("OpenSky Trino access pending (phase-6 step 3): no numbers until access")
