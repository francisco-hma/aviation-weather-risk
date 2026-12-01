"""Phase 4: in-flight icing by flight level (``phase4-plan.md``; method and results in ``docs/icing.md``).

Pieces, all pure functions on pandas/numpy (the end-to-end run is ``scripts/phase4_icing.py``):

* **Reports and labels** (:func:`scope_reports`): IEM PIREPs (``awr.sources.pirep``) inside the CONUS box of
  the audit, ISA pressure of the flight level in 850-400 hPa, not flagged ``dup``. Positions and labels are
  returned as **two tables** joined only by a report id: the colocation never sees an intensity.
  ``ICE_MOG`` = highest intensity MOD or more (yes) vs explicit ``NEG`` (no); ``ICE_ANY`` = TRACE or more vs
  ``NEG``; TRACE / LGT / unparsed are outside ``ICE_MOG``. There is no base rate: the yes/no mix is set by who
  reports, not by the atmosphere.
* **Colocation** (:func:`colocate_month`): each report -> nearest GEFS 0.5 deg cell and the extracted valid
  time within +-2 h (the primary uses +-1 h); member profiles of ``icing_points`` interpolated in ln p
  (``awr.physics.thermo.interp_log_pressure``) to the report's ISA pressure.
* **Indices per member**: Schultz-Politovich (1992) T/RH window (``awr.physics.icing``; thresholds from a
  secondary source, see :data:`SP92_LABEL`), a simplified FIP-like potential ``Tmap(T) x RHmap(RHw)`` with
  the membership functions digitised from McDonough et al. (2004) (:data:`FIP_TMAP`, :data:`FIP_RHMAP`), and
  the native GEFS ``ICIP`` / ``ICSEV``.
* **Walk-forward climatology C** (:func:`walk_forward_climatology`): frequency of yes among earlier reports
  by band x region x month x hour slot, shrunk towards coarser strata.
* **Verification**: tie-aware weighted AUC, block bootstrap by forecast run (init) with paired differences
  (:func:`bootstrap_auc`), PODy at fixed PODn, relative economic value from (PODy, PODn, assumed frequency).
* **Models**: L1 ridge logistic (``awr.postprocess.logistic.Logistic``), L2 gradient boosting (LightGBM if
  it imports, else ``sklearn`` ``HistGradientBoostingClassifier``), L3 binary classifier network built on
  ``awr.postprocess.drn.Net`` (its first event head, region embedding, 5 seeds), L4 combination.
"""

from __future__ import annotations

import copy
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit, logit

from awr.physics import icing as phys_icing
from awr.physics import thermo

# --------------------------------------------------------------------------------------------- constants
P_MAX_HPA, P_MIN_HPA = 850.0, 400.0  # primary vertical scope (plan section 2), inclusive
ICIP_P_MAX_HPA = 800.0  # GEFS ICIP / ICSEV exist only 800-300 hPa (docs/upper_air_schema.md)
CONUS_BOX = {"lat_min": 24.0, "lat_max": 50.0, "lon_min": -125.0, "lon_max": -66.0}  # audit 2.1
TOL_PRIMARY_H = 1.0  # +-1 h around the valid time (plan section 2)
TOL_EXTRACT_H = 2.0  # cells were extracted for +-2 h (schema doc), so +-30 min and +-2 h are sensitivities
TEST_START = pd.Timestamp("2025-01-01", tz="UTC")  # closed test 2025-01..2026-11
TRAIN_END = pd.Timestamp("2024-01-01", tz="UTC")  # train 2023, validate 2024 (plan section 6)
LEVELS_HPA = (850, 800, 700, 600, 500, 400, 300)  # icing_points levels (schema v2)
N_MEMBERS = 31

# Pressure bands of the climatology and of the stratified results (design choice: ~FL050-100, 100-140,
# 140-180, 180-240 in ISA).  A report belongs to the band (lo, hi]; the top band also includes 400 hPa.
BANDS = (
    (700.0, 850.0, "850-700"),
    (600.0, 700.0, "700-600"),
    (500.0, 600.0, "600-500"),
    (400.0, 500.0, "500-400"),
)
# CONUS regions (design choice): west of 114 W, 114-102 W, and north/south of 37 N in 102-90 W and east
# of 90 W.
REGIONS = ("West", "Mountain", "Central-N", "Central-S", "East-N", "East-S")
SEASONS = {
    12: "DJF",
    1: "DJF",
    2: "DJF",
    3: "MAM",
    4: "MAM",
    5: "MAM",
    6: "JJA",
    7: "JJA",
    8: "JJA",
    9: "SON",
    10: "SON",
    11: "SON",
}

SP92_LABEL = (
    "Schultz and Politovich (1992) thresholds as quoted by a secondary source (Rodrigues 2022, MSc thesis, "
    "IST Lisbon, sect. 2.1); NOT verified against the primary paper (AMS PDF not readable on 2026-12-01)"
)

# FIP membership functions, digitised on 2026-12-01 from the vector graphics of Figs. 2 and 4 of
# McDonough, F., B. C. Bernstein, M. K. Politovich and C. A. Wolff (2004), "The Forecast Icing Potential
# (FIP) algorithm", AMS conference preprint, paper 3.2, https://ams.confex.com/ams/pdfpapers/70666.pdf
# (the text confirms the RH map: "interest beginning at 30%, growing slowly to 0.1 at 60%, and then ramping
# up quickly to a value of 1.0 at 95%", and the sharp drop of the T map from -4 to 0 degC).  The paper's RH
# is with respect to liquid water, so RHw is computed here from GEFS SPFH (GEFS RH is a blended phase).
# Tmap: 0 at -25 degC, linear to 1 at -8 degC, 1 to -4 degC, then 0.866 / 0.707 / 0.5 at -3 / -2 / -1, 0 at 0.
FIP_TMAP = ((-25.0, -8.0, -4.0, -3.0, -2.0, -1.0, 0.0), (0.0, 1.0, 1.0, 0.866, 0.707, 0.5, 0.0))
FIP_RHMAP = (
    (30.0, 60.0, 65.0, 70.0, 75.0, 80.0, 85.0, 90.0, 95.0),
    (0.0, 0.1, 0.156, 0.233, 0.332, 0.455, 0.606, 0.787, 1.0),
)
FIP_SOURCE = (
    "McDonough et al. (2004), The Forecast Icing Potential (FIP) algorithm, AMS preprint 3.2, "
    "https://ams.confex.com/ams/pdfpapers/70666.pdf, Figs. 2 and 4 (digitised 2026-12-01)"
)

# Aircraft class from the ICAO type designator (Doc 8643 designators; the class of these common types is
# general knowledge, not read from Doc 8643; design choice: only frequent types are classed, the rest
# "other").
_JET = """A19N A20N A21N A306 A319 A320 A321 A332 A333 A339 A359 B37M B38M B39M B712 B732 B733 B734 B735 B736
B737 B738 B739 B744 B748 B752 B753 B762 B763 B764 B772 B77L B77W B788 B789 B78X BCS1 BCS3 CRJ1 CRJ2 CRJ7 CRJ9
CRJX E135 E145 E170 E175 E190 E195 E290 E295 E35L E45X E50P E545 E550 E55P E75 E75L E75S MD11 MD82 MD83 MD88
MD90 BE40 C25A C25B C25C C25M C500 C501 C510 C525 C550 C55B C560 C56X C650 C680 C68A C700 C750 CL30 CL35 CL60
F2TH F900 FA50 FA7X G150 G280 GALX GL5T GL7T GLEX GLF4 GLF5 GLF6 H25B HA4T HDJT LJ31 LJ35 LJ40 LJ45 LJ55 LJ60
LJ75 PC24 PRM1 SF50""".split()
_TURBOPROP = """AT43 AT45 AT72 AT75 AT76 B190 B350 BE20 BE30 BE9L BE9T BE99 C208 C425 C441 C130 C30J DH8A DH8B
DH8C DH8D DHC6 E120 JS31 JS32 JS41 M600 P46T PA42 PAY1 PAY2 PAY3 PAY4 PC12 PC6T SF34 SW3 SW4 TBM7 TBM8 TBM9
L410 AC90 AC95 MU2""".split()
_PISTON = """BE33 BE35 BE36 BE55 BE58 BE76 C150 C152 C170 C172 C175 C177 C180 C182 C185 C206 C210 C310 C320
C335
C340 C402 C404 C414 C421 COL3 COL4 DA40 DA42 DA62 M20C M20J M20P M20T P210 P212 P28A P28B P28R P32R PA23 PA24
PA27 PA28 PA30 PA31 PA32 PA34 PA44 PA46 SR20 SR22 S22T""".split()
AIRCRAFT_CLASS = {
    **{k: "jet" for k in _JET},
    **{k: "turboprop" for k in _TURBOPROP},
    **{k: "piston" for k in _PISTON},
}


# ----------------------------------------------------------------------------------------- small helpers
def band_of(p_hpa) -> np.ndarray:
    """Band label of each pressure (hPa); outside 850-400 -> None."""
    p = np.asarray(p_hpa, float)
    out = np.full(p.shape, None, dtype=object)
    for lo, hi, name in BANDS:
        sel = (p > lo) & (p <= hi) if lo > P_MIN_HPA else (p >= lo) & (p <= hi)
        out[sel] = name
    return out


def region_of(lat, lon) -> np.ndarray:
    """CONUS region label (:data:`REGIONS`) of each position (lon in degrees east, negative west)."""
    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    out = np.where(
        lon < -114,
        "West",
        np.where(
            lon < -102,
            "Mountain",
            np.where(
                lon < -90,
                np.where(lat >= 37, "Central-N", "Central-S"),
                np.where(lat >= 37, "East-N", "East-S"),
            ),
        ),
    )
    return out.astype(object)


def hour_slot(times) -> np.ndarray:
    """Nearest synoptic hour (0, 6, 12, 18 UTC) of each time."""
    t = pd.to_datetime(pd.Series(np.asarray(times)), utc=True)
    h = t.dt.hour + t.dt.minute / 60.0
    return ((np.round(h.to_numpy() / 6.0) % 4) * 6).astype(int)


def aircraft_class(types) -> np.ndarray:
    s = pd.Series(np.asarray(types, dtype=object)).astype("string").str.upper().str.strip()
    return s.map(AIRCRAFT_CLASS).fillna("other").to_numpy(dtype=object)


def tmap(t_c):
    return phys_icing.membership(t_c, *FIP_TMAP)


def rhmap(rhw_pct):
    return phys_icing.membership(rhw_pct, *FIP_RHMAP)


def fip_potential(t_c, rhw_pct):
    """Simplified FIP-like icing potential Tmap(T) x RHmap(RHw) in [0, 1] (NaN in, NaN out)."""
    return phys_icing.icing_potential_tr(t_c, rhw_pct, FIP_TMAP, FIP_RHMAP)


def sp_score(t_c, rhw_pct):
    """Schultz-Politovich ordinal: 0 none, 1 class 1 only, 2 class 2 (class 2 lies inside class 1).

    NaN in -> NaN."""
    t, r = np.asarray(t_c, float), np.asarray(rhw_pct, float)
    s = phys_icing.schultz_politovich(t, r, 1).astype(float) + phys_icing.schultz_politovich(t, r, 2).astype(
        float
    )
    return np.where(np.isnan(t) | np.isnan(r), np.nan, s)


# ------------------------------------------------------------------------------------- reports and labels
PIREP_POS_COLS = ["valid", "lat", "lon", "fl_ft", "dup", "aircraft"]
PIREP_LABEL_COLS = ["ice_int", "ice_rank"]


def scope_reports(pirep_dir: Path, months: list[str] | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(positions, labels) of every in-scope report with a filled ICING field (monthly files on disk).

    positions: ``rid, valid, lat, lon, fl_ft, p_hpa, aircraft`` (no intensity); labels: ``rid, ice_int,
    ice_rank, mog, any`` where ``mog`` / ``any`` are 1 (yes), 0 (explicit NEG) or NaN (outside the event).
    ``rid`` = (12 year + month) x 10^7 + row number in the monthly file (stable while the file is unchanged).
    """
    paths = sorted(Path(pirep_dir).glob("????-??.parquet"))
    if months is not None:
        paths = [p for p in paths if p.stem in set(months)]
    return scope_from_frames(
        {p.stem: pd.read_parquet(p, columns=PIREP_POS_COLS + PIREP_LABEL_COLS) for p in paths}
    )


def scope_from_frames(frames: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """:func:`scope_reports` on in-memory monthly frames ``{"YYYY-MM": frame}``."""
    pos, lab = [], []
    for label, df in frames.items():
        y, m = map(int, label.split("-"))
        df = df[PIREP_POS_COLS + PIREP_LABEL_COLS].copy()
        df["rid"] = (y * 12 + m) * 10_000_000 + np.arange(len(df), dtype=np.int64)
        keep = (
            ~df["dup"].fillna(False).astype(bool)
            & df["ice_int"].notna()
            & df[["valid", "lat", "lon", "fl_ft"]].notna().all(axis=1)
        )
        df = df.loc[keep]
        p_hpa = thermo.flight_level_to_pressure(df["fl_ft"].to_numpy(float) / 100.0) / 100.0
        keep = (
            (p_hpa >= P_MIN_HPA)
            & (p_hpa <= P_MAX_HPA)
            & df["lat"].between(CONUS_BOX["lat_min"], CONUS_BOX["lat_max"]).to_numpy()
            & df["lon"].between(CONUS_BOX["lon_min"], CONUS_BOX["lon_max"]).to_numpy()
        )
        df = df.loc[keep].assign(p_hpa=p_hpa[keep])
        pos.append(df[["rid", "valid", "lat", "lon", "fl_ft", "p_hpa", "aircraft"]])
        lab.append(df[["rid", "ice_int", "ice_rank"]])
    positions = pd.concat(pos, ignore_index=True)
    positions["valid"] = pd.to_datetime(positions["valid"], utc=True)
    positions["aircraft"] = positions["aircraft"].astype("string")
    positions["lat"] = positions["lat"].astype(float)
    positions["lon"] = positions["lon"].astype(float)
    labels = pd.concat(lab, ignore_index=True)
    labels["ice_int"] = labels["ice_int"].astype("string")
    labels = add_event_labels(labels)
    return positions.reset_index(drop=True), labels.reset_index(drop=True)


PARSE_CHECK_SEED = 20261201


def parse_check_sample(pirep_dir: Path, n: int = 200, seed: int = PARSE_CHECK_SEED) -> pd.DataFrame:
    """Random in-scope reports with a filled ICING field (raw text and parsed intensity) for the hand check
    of the intensity parser (plan section 8); the manual labels live in ``results/phase4/parse_check.csv``."""
    paths = sorted(Path(pirep_dir).glob("????-??.parquet"))
    cols = ["valid", "lat", "lon", "fl_ft", "dup", "ice_raw", "ice_int"]
    d = pd.concat([pd.read_parquet(p, columns=cols).assign(month=p.stem) for p in paths], ignore_index=True)
    d = d[~d["dup"].fillna(False).astype(bool) & d["ice_int"].notna()].dropna(subset=["lat", "lon", "fl_ft"])
    p = thermo.flight_level_to_pressure(d["fl_ft"].to_numpy(float) / 100.0) / 100.0
    d = d[
        (p >= P_MIN_HPA)
        & (p <= P_MAX_HPA)
        & d["lat"].between(CONUS_BOX["lat_min"], CONUS_BOX["lat_max"]).to_numpy()
        & d["lon"].between(CONUS_BOX["lon_min"], CONUS_BOX["lon_max"]).to_numpy()
    ]
    return d.sample(n, random_state=seed).reset_index(drop=True)[["month", "valid", "ice_raw", "ice_int"]]


def add_event_labels(labels: pd.DataFrame) -> pd.DataFrame:
    """``mog`` and ``any`` columns from ``ice_int`` / ``ice_rank`` (see :func:`scope_reports`)."""
    neg = labels["ice_int"].astype("string").eq("NEG").fillna(False).to_numpy(bool)
    rank = labels["ice_rank"].to_numpy(float)
    out = labels.copy()
    out["mog"] = np.where(rank >= 3, 1.0, np.where(neg, 0.0, np.nan))
    out["any"] = np.where(rank >= 1, 1.0, np.where(neg, 0.0, np.nan))
    return out


def match_valid_times(
    positions: pd.DataFrame, runs: pd.DataFrame, tol_h: float = TOL_EXTRACT_H
) -> pd.DataFrame:
    """Attach the nearest extracted valid time within ``tol_h`` (``runs``: init_time, lead_h, valid_time).

    Returns the matched subset with ``init_time``, ``lead_h``, ``valid_time`` and ``dt_min`` (report - valid).
    """
    r = runs.drop_duplicates("valid_time").sort_values("valid_time").reset_index(drop=True)
    vt = r["valid_time"].dt.tz_convert("UTC").dt.tz_localize(None).to_numpy("datetime64[ns]").astype("int64")
    t = (
        positions["valid"]
        .dt.tz_convert("UTC")
        .dt.tz_localize(None)
        .to_numpy("datetime64[ns]")
        .astype("int64")
    )
    if len(vt) == 1:
        best = np.zeros(len(t), int)
    else:
        k = np.clip(np.searchsorted(vt, t), 1, len(vt) - 1)
        best = np.where(np.abs(t - vt[k - 1]) <= np.abs(vt[k] - t), k - 1, k)
    dt = (t - vt[best]) / 6e10
    ok = np.abs(dt) <= tol_h * 60 + 1e-9
    out = positions.loc[ok].reset_index(drop=True)
    sel = r.iloc[best[ok]].reset_index(drop=True)
    out[["init_time", "lead_h", "valid_time"]] = sel[["init_time", "lead_h", "valid_time"]]
    out["dt_min"] = dt[ok]
    return out


def assign_split(init_time, valid_time, report_time=None) -> np.ndarray:
    """Split by forecast run (init), with an embargo at both boundaries (G3 fix, 2026-12-01).

    A run belongs to train (init in 2023), val (2024) or test (2025-). Its reports whose valid time falls
    in the next period are embargoed: ``embargo_train`` (a 2023 run verifying in 2024: used neither to fit
    on 2023 nor to score 2024; kept in the 2023-2024 refit before the test, which is all before 2025) and
    ``embargo_test`` (a 2024 run verifying in 2025: used nowhere; none exist with this run calendar).
    With ``report_time`` a case is also embargoed when the pilot report itself (up to +-2 h from the valid
    time) falls in the next period: a pure guard, since valid times are 00/06/12/18 UTC and no report
    within the tolerance crosses a boundary that its valid time does not (asserted in the script).
    """
    it = pd.to_datetime(pd.Series(np.asarray(init_time)), utc=True)
    vt = pd.to_datetime(pd.Series(np.asarray(valid_time)), utc=True)
    split = np.where(it < TRAIN_END, "train", np.where(it < TEST_START, "val", "test")).astype(object)
    late = (
        vt
        if report_time is None
        else np.maximum(vt, pd.to_datetime(pd.Series(np.asarray(report_time)), utc=True))
    )
    split[(split == "train") & (late >= TRAIN_END).to_numpy()] = "embargo_train"
    split[(split == "val") & (late >= TEST_START).to_numpy()] = "embargo_test"
    return split


# ------------------------------------------------------------------------------------------- colocation
_VARS = ("t", "rh", "q", "icip", "icsev")


def nearest_cell_regular(lat, lon) -> tuple[np.ndarray, np.ndarray]:
    """Chunked ``awr.upper.points.nearest_cell`` (same result, bounded memory)."""
    from awr.upper.points import nearest_cell

    lat, lon = np.asarray(lat, float), np.asarray(lon, float)
    ii, jj = np.empty(lat.size, int), np.empty(lat.size, int)
    for s in range(0, lat.size, 4000):
        a, b = nearest_cell(lat[s : s + 4000], lon[s : s + 4000])
        ii[s : s + 4000], jj[s : s + 4000] = a, b
    return ii, jj


def member_profiles(points: pd.DataFrame, keys: pd.DataFrame) -> np.ndarray:
    """Array (len(keys), 31, 7, 5) of t, rh, q, icip, icsev for each (init_time, lead_h, ilat, ilon) key.

    Missing cells / members / levels stay NaN.  ``points`` is (a subset of) an ``icing_points`` table.
    """
    kk = keys[["init_time", "lead_h", "ilat", "ilon"]].reset_index(drop=True).copy()
    kk["k"] = np.arange(len(kk))
    pts = points.astype({"lead_h": "int64", "ilat": "int64", "ilon": "int64"})
    kk = kk.astype({"lead_h": "int64", "ilat": "int64", "ilon": "int64"})
    sub = pts.merge(kk, on=["init_time", "lead_h", "ilat", "ilon"], how="inner")
    arr = np.full((len(kk), N_MEMBERS, len(LEVELS_HPA), len(_VARS)), np.nan, dtype="float32")
    lev_idx = pd.Series(np.arange(len(LEVELS_HPA), dtype=float), index=LEVELS_HPA)
    li = lev_idx.reindex(sub["level_hpa"].to_numpy()).to_numpy()
    ok = ~np.isnan(li)
    m = sub["member"].to_numpy()[ok].astype(int)
    arr[sub["k"].to_numpy()[ok], m, li[ok].astype(int), :] = sub.loc[ok, list(_VARS)].to_numpy("float32")
    return arr


def member_indices(prof: np.ndarray, p_hpa: np.ndarray) -> dict[str, np.ndarray]:
    """Per member values at the report pressure: T (degC), RH (GEFS, %), RHw (%, from SPFH), FIP-like
    potential, SP score, ICIP (ln p interpolation, NaN below 800 hPa) and ICSEV rank (bracket max).

    ``prof``: (n, 31, 7, 5) from :func:`member_profiles`; ``p_hpa``: (n,).  Returns (n, 31) arrays.
    RHw is computed on the levels (Murphy and Koop 2005, from T, q, p) and then interpolated.
    """
    lev_pa = np.asarray(LEVELS_HPA, float) * 100.0
    pt = np.broadcast_to(np.asarray(p_hpa, float)[:, None] * 100.0, prof.shape[:2])
    t_k, rh, q = (prof[..., i].astype(float) for i in range(3))
    with np.errstate(invalid="ignore", divide="ignore"):
        rhw_lev = 100.0 * thermo.rh_liquid_from_q(t_k, q, lev_pa)
    t = thermo.interp_log_pressure(t_k, lev_pa, pt) - 273.15
    rhg = thermo.interp_log_pressure(rh, lev_pa, pt)
    rhw = thermo.interp_log_pressure(rhw_lev, lev_pa, pt)
    icip = thermo.interp_log_pressure(prof[..., 3].astype(float), lev_pa, pt)
    icsev = phys_icing.bracket_max(phys_icing.icsev_rank(prof[..., 4]), lev_pa, pt)
    return {
        "t": t,
        "rhg": rhg,
        "rhw": rhw,
        "pot": fip_potential(t, rhw),
        "sp": sp_score(t, rhw),
        "icip": icip,
        "icsev": icsev,
    }


def _frac(cond, valid):
    n = valid.sum(axis=1)
    return np.where(n > 0, (cond & valid).sum(axis=1) / np.maximum(n, 1), np.nan)


POT_THRESHOLDS = tuple(round(0.1 * k, 1) for k in range(1, 10))  # member thresholds of the route product


def pot_frac_col(u: float) -> str:
    """Column with the fraction of members whose FIP-like potential is >= u."""
    return f"ens_f_pot{int(round(u * 100)):02d}"


def summarise(ind: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Control (member 0) and ensemble summaries of :func:`member_indices`."""
    out = {}
    with warnings.catch_warnings(), np.errstate(invalid="ignore"):
        warnings.simplefilter("ignore", RuntimeWarning)
        out["n_members"] = np.isfinite(ind["t"]).sum(axis=1).astype(float)
        for k in ("t", "rhg", "rhw", "pot", "sp", "icip", "icsev"):
            out[f"ctrl_{k}"] = ind[k][:, 0]
        for k in ("t", "rhw", "pot", "icip"):
            out[f"ens_{k}_mean"] = np.nanmean(ind[k], axis=1)
            out[f"ens_{k}_sd"] = np.nanstd(ind[k], axis=1)
        sp, ok = ind["sp"], np.isfinite(ind["sp"])
        out["ens_f_sp1"] = _frac(np.nan_to_num(sp) >= 1, ok)
        out["ens_f_sp2"] = _frac(np.nan_to_num(sp) >= 2, ok)
        out["ens_f_icsev_mod"] = _frac(np.nan_to_num(ind["icsev"]) >= 3, np.isfinite(ind["icsev"]))
        for u in POT_THRESHOLDS:
            out[pot_frac_col(u)] = _frac(np.nan_to_num(ind["pot"]) >= u, np.isfinite(ind["pot"]))
    return out


NEIGH_COLS = ("ens_pot_mean", "ens_f_sp1", "ens_icip_mean", "ctrl_pot")


def colocate_month(points: pd.DataFrame, reports: pd.DataFrame) -> pd.DataFrame:
    """Features of the reports matched to one month of ``icing_points`` (see module docstring).

    ``reports``: output of :func:`match_valid_times` restricted to the inits present in ``points``.
    Returns one row per report: rid, cell, all :func:`summarise` columns at the nearest cell and the 3 x 3
    maxima ``nb_max_<col>`` for :data:`NEIGH_COLS`.
    """
    if reports.empty:
        return pd.DataFrame()
    ii, jj = nearest_cell_regular(reports["lat"], reports["lon"])
    rep = reports.reset_index(drop=True).assign(ilat=ii, ilon=jj)
    offsets = [(di, dj) for di in (-1, 0, 1) for dj in (-1, 0, 1)]
    keys = (
        pd.concat(
            [
                pd.DataFrame(
                    {
                        "init_time": rep["init_time"],
                        "lead_h": rep["lead_h"],
                        "ilat": rep["ilat"] + di,
                        "ilon": (rep["ilon"] + dj) % 720,
                    }
                )
                for di, dj in offsets
            ],
            ignore_index=True,
        )
        .drop_duplicates()
        .reset_index(drop=True)
    )
    prof = member_profiles(points, keys)
    kidx = pd.MultiIndex.from_frame(
        keys[["init_time", "lead_h", "ilat", "ilon"]].astype(
            {"lead_h": "int64", "ilat": "int64", "ilon": "int64"}
        )
    )
    p = rep["p_hpa"].to_numpy(float)
    res = {}
    nb = {c: [] for c in NEIGH_COLS}
    for di, dj in offsets:
        q = pd.MultiIndex.from_arrays(
            [
                rep["init_time"],
                rep["lead_h"].astype("int64"),
                (rep["ilat"] + di).astype("int64"),
                ((rep["ilon"] + dj) % 720).astype("int64"),
            ]
        )
        k = kidx.get_indexer(q)
        s = summarise(member_indices(prof[k], p))
        if (di, dj) == (0, 0):
            res = s
        for c in NEIGH_COLS:
            nb[c].append(s[c])
    out = rep[["rid", "init_time", "lead_h", "valid_time", "dt_min", "ilat", "ilon"]].copy()
    for c, v in res.items():
        out[c] = v.astype("float32")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for c in NEIGH_COLS:
            out[f"nb_max_{c}"] = np.nanmax(np.stack(nb[c]), axis=0).astype("float32")
    return out


# ------------------------------------------------------------------------------- walk-forward climatology
C_LEVELS = (("band",), ("band", "region"), ("band", "region", "month"), ("band", "region", "month", "hslot"))
C_PRIOR = 10.0  # design choice: shrinkage strength (pseudo-reports) towards the coarser stratum


def strata_frame(df: pd.DataFrame, time_col: str) -> pd.DataFrame:
    """band, region, month, hslot of reports/cases (``time_col``: the report time or the valid time)."""
    t = pd.to_datetime(df[time_col], utc=True)
    return pd.DataFrame(
        {
            "band": band_of(df["p_hpa"]),
            "region": region_of(df["lat"], df["lon"]),
            "month": t.dt.month.to_numpy(),
            "hslot": hour_slot(t),
        },
        index=df.index,
    )


def walk_forward_climatology(
    hist: pd.DataFrame, cases: pd.DataFrame, event: str = "mog", prior: float = C_PRIOR
) -> np.ndarray:
    """Probability of yes for each case from reports strictly before the case's init time.

    ``hist``: in-scope reports with ``valid`` (report time), p_hpa, lat, lon and the 0/1 ``event`` column
    (NaN rows ignored).  ``cases``: init_time, valid_time, p_hpa, lat, lon.  Hierarchical shrinkage:
    p_0 = global frequency (shrunk to 0.5 when empty), p_l = (k_l + prior p_{l-1}) / (n_l + prior) along
    :data:`C_LEVELS`.
    """
    h = hist.loc[hist[event].notna()]
    h = pd.concat([h[["valid", event]], strata_frame(h, "valid")], axis=1)
    cs = strata_frame(cases.assign(valid=cases["valid_time"]), "valid")
    out = np.full(len(cases), np.nan)
    inits = pd.to_datetime(cases["init_time"], utc=True)
    for t0 in inits.unique():
        sel = np.flatnonzero((inits == t0).to_numpy())
        past = h.loc[h["valid"] < t0]
        n0, k0 = len(past), past[event].sum()
        p = np.full(len(sel), (k0 + 0.5 * prior) / (n0 + prior))
        cc = cs.iloc[sel]
        for cols in C_LEVELS:
            g = past.groupby(list(cols), observed=True)[event].agg(["sum", "count"])
            idx = pd.MultiIndex.from_frame(cc[list(cols)]) if len(cols) > 1 else pd.Index(cc[cols[0]])
            gg = g.reindex(idx)
            k = gg["sum"].fillna(0).to_numpy(float)
            n = gg["count"].fillna(0).to_numpy(float)
            p = (k + prior * p) / (n + prior)
        out[sel] = p
    return out


# ----------------------------------------------------------------------------------------- verification
def roc_points(score, y) -> pd.DataFrame:
    """PODy and PODn at every distinct threshold (forecast yes when score >= threshold), high to low."""
    s, o = np.asarray(score, float), np.asarray(y, float).astype(bool)
    order = np.argsort(-s, kind="stable")
    s, o = s[order], o[order]
    last = np.r_[np.flatnonzero(np.diff(s) != 0), len(s) - 1]
    tp, fp = np.cumsum(o)[last], np.cumsum(~o)[last]
    n1, n0 = o.sum(), (~o).sum()
    pts = pd.DataFrame({"threshold": s[last], "pody": tp / n1, "podn": 1 - fp / n0})
    top = pd.DataFrame({"threshold": [np.inf], "pody": [0.0], "podn": [1.0]})
    return pd.concat([top, pts], ignore_index=True)


def pody_at_podn(score, y, podn_target: float) -> float:
    """Largest PODy among thresholds whose PODn >= target (step ROC, no interpolation)."""
    r = roc_points(score, y)
    ok = r["podn"] >= podn_target - 1e-12
    return float(r.loc[ok, "pody"].max()) if ok.any() else np.nan


def value_from_rates(H, F, s, alpha) -> np.ndarray:
    """Relative economic value of a yes/no rule with hit rate H = PODy, false-alarm rate F = 1 - PODn, at
    event frequency s and cost/loss ratio alpha (Richardson 2000; same model as
    ``awr.verify.economic_value``):
    V = (min(a, s) - a (H s + F (1 - s)) - s (1 - H)) / (min(a, s) - a s)."""
    H, F, s, a = (np.asarray(x, float) for x in (H, F, s, alpha))
    e_fc = a * (H * s + F * (1 - s)) + s * (1 - H)
    e_cl = np.minimum(a, s)
    e_pf = a * s
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(e_cl - e_pf > 0, (e_cl - e_fc) / (e_cl - e_pf), np.nan)


def value_envelope(score, y, s, alphas) -> np.ndarray:
    """max over thresholds of :func:`value_from_rates` (hindsight envelope) at assumed frequency ``s``."""
    r = roc_points(score, y)
    H, F = r["pody"].to_numpy(), 1 - r["podn"].to_numpy()
    return np.array([np.nanmax(value_from_rates(H, F, s, a)) for a in np.asarray(alphas, float)])


def _tie_groups(score):
    u, g = np.unique(np.asarray(score, float), return_inverse=True)
    return g, len(u)


def weighted_auc(score, y, w=None) -> float:
    """Tie-aware AUC with case weights (Mann-Whitney); equals ``awr.verify.roc_auc`` when w = 1."""
    y = np.asarray(y, float).astype(bool)
    w = np.ones(y.size) if w is None else np.asarray(w, float)
    g, G = _tie_groups(score)
    pos = np.bincount(g, weights=w * y, minlength=G)
    neg = np.bincount(g, weights=w * ~y, minlength=G)
    below = np.cumsum(neg) - neg
    den = pos.sum() * neg.sum()
    return float((pos * (below + 0.5 * neg)).sum() / den) if den > 0 else np.nan


def boot_weights(blocks, n_boot: int, seed: int):
    """(n_boot, n_blocks) multinomial block multiplicities, block index of each case, n_blocks."""
    uniq, inv = np.unique(np.asarray(blocks), return_inverse=True)
    rng = np.random.default_rng(seed)
    W = rng.multinomial(len(uniq), np.full(len(uniq), 1.0 / len(uniq)), size=n_boot).astype(float)
    return W, inv, len(uniq)


def auc_draws(score, y, W, inv, nb, chunk: int = 200) -> np.ndarray:
    """AUC on every bootstrap resample (rows of W: block multiplicities)."""
    y = np.asarray(y, float).astype(bool)
    g, G = _tie_groups(score)
    P = np.zeros((G, nb))
    N = np.zeros((G, nb))
    np.add.at(P, (g[y], inv[y]), 1.0)
    np.add.at(N, (g[~y], inv[~y]), 1.0)
    out = np.empty(len(W))
    for s in range(0, len(W), chunk):
        Wc = W[s : s + chunk]
        pos, neg = Wc @ P.T, Wc @ N.T
        below = np.cumsum(neg, axis=1) - neg
        den = pos.sum(axis=1) * neg.sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            out[s : s + chunk] = (pos * (below + 0.5 * neg)).sum(axis=1) / den
    return out


def bootstrap_auc(
    scores: dict[str, np.ndarray], y, blocks, pairs=(), n_boot: int = 2000, seed: int = 0, ci: float = 0.95
) -> dict:
    """Block bootstrap (whole blocks, e.g. forecast runs, resampled with replacement) of the AUC of several
    systems on the SAME cases, with paired differences A - B on identical resamples.

    Returns {"ci": {name: {auc, lo, hi}}, "diff": {"A-B": {d, lo, hi, frac_a_better}}, "draws": {...},
    "n_blocks": int}.  ``frac_a_better`` = share of resamples where AUC_A > AUC_B (positive favours A).
    """
    W, inv, nb = boot_weights(blocks, n_boot, seed)
    lo_q, hi_q = (1 - ci) / 2, 1 - (1 - ci) / 2
    draws = {k: auc_draws(v, y, W, inv, nb) for k, v in scores.items()}
    res = {"ci": {}, "diff": {}, "draws": draws, "n_blocks": nb}
    for name, sc in scores.items():
        d = draws[name]
        res["ci"][name] = {
            "auc": weighted_auc(sc, y),
            "lo": float(np.nanquantile(d, lo_q)),
            "hi": float(np.nanquantile(d, hi_q)),
        }
    for a, b in pairs:
        dd = draws[a] - draws[b]
        res["diff"][f"{a}-{b}"] = {
            "d": res["ci"][a]["auc"] - res["ci"][b]["auc"],
            "lo": float(np.nanquantile(dd, lo_q)),
            "hi": float(np.nanquantile(dd, hi_q)),
            "frac_a_better": float(np.nanmean(dd > 0)),
        }
    return res


def event_times(valid_time, y) -> int:
    """Number of distinct valid times with at least one yes (the 'times with event' of the plan)."""
    v = pd.Series(np.asarray(valid_time))
    return int(v[np.asarray(y, float) == 1].nunique())


# ------------------------------------------------------------------------------------------------ models
C_COVS = ["logit_C", "p_hpa", "lead_h"]
DL_COLS = ["ctrl_pot", "ctrl_sp", "ctrl_icip0", "icip_missing"] + C_COVS
L1_COLS = ["ens_pot_mean", "ens_pot_sd", "ens_f_sp1", "ens_f_sp2", "ens_icip_mean0", "icip_missing"] + C_COVS


def model_frame(cases: pd.DataFrame) -> pd.DataFrame:
    """Derived model columns: logit of C (clipped), ICIP filled with 0 plus a missing flag (p > 800 hPa or
    terrain), region code."""
    out = cases.copy()
    c = np.clip(out["C"].to_numpy(float), 1e-3, 1 - 1e-3)
    out["logit_C"] = logit(c)
    miss = ~np.isfinite(out["ens_icip_mean"].to_numpy(float))
    out["icip_missing"] = miss.astype(float)
    out["ens_icip_mean0"] = np.where(miss, 0.0, out["ens_icip_mean"].to_numpy(float))
    cm = ~np.isfinite(out["ctrl_icip"].to_numpy(float))
    out["ctrl_icip0"] = np.where(cm, 0.0, out["ctrl_icip"].to_numpy(float))
    out["region_code"] = pd.Categorical(out["region"], categories=list(REGIONS)).codes.astype(int)
    return out


def log_loss(p, y) -> float:
    p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    y = np.asarray(y, float)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def fit_logistic(X: pd.DataFrame, y, l2: float):
    """Ridge logistic of ``awr.postprocess.logistic`` (standardised inputs, L2 penalty on the slopes)."""
    from awr.postprocess.logistic import Logistic

    return Logistic(l2=l2).fit(X, y)


def gbm_backend() -> str:
    """'lightgbm' if it imports (needs libomp on macOS), else 'sklearn_hgb'."""
    try:
        import lightgbm  # noqa: F401

        return "lightgbm"
    except Exception:  # noqa: BLE001  (a missing libomp raises OSError inside the import)
        return "sklearn_hgb"


@dataclass
class GBM:
    """Gradient boosting with low depth; number of trees by early stopping on a validation set."""

    backend: str
    max_depth: int = 3
    learning_rate: float = 0.05
    max_iter: int = 600
    min_samples_leaf: int = 40
    l2_regularization: float = 1.0
    seed: int = 0
    model: object = None
    best_iter: int | None = None
    val_curve: list = field(default_factory=list)

    def _new(self, n_iter):
        if self.backend == "lightgbm":
            import lightgbm as lgb

            return lgb.LGBMClassifier(
                n_estimators=n_iter,
                max_depth=self.max_depth,
                num_leaves=2**self.max_depth,
                learning_rate=self.learning_rate,
                min_child_samples=self.min_samples_leaf,
                reg_lambda=self.l2_regularization,
                random_state=self.seed,
                verbose=-1,
                n_jobs=2,
            )
        from sklearn.ensemble import HistGradientBoostingClassifier

        return HistGradientBoostingClassifier(
            max_depth=self.max_depth,
            learning_rate=self.learning_rate,
            max_iter=n_iter,
            min_samples_leaf=self.min_samples_leaf,
            l2_regularization=self.l2_regularization,
            early_stopping=False,
            random_state=self.seed,
        )

    def fit(self, X, y, X_val=None, y_val=None, n_iter: int | None = None):
        X = np.asarray(X, float)
        if n_iter is None:
            m = self._new(self.max_iter).fit(X, y)
            self.val_curve = [log_loss(p, y_val) for p in self._staged(m, np.asarray(X_val, float))]
            self.best_iter = int(np.argmin(self.val_curve)) + 1
            self.model = self._new(self.best_iter).fit(X, y)
        else:
            self.best_iter = int(n_iter)
            self.model = self._new(self.best_iter).fit(X, y)
        return self

    def _staged(self, m, X):
        if self.backend == "lightgbm":
            for k in range(1, self.max_iter + 1):
                yield m.predict_proba(X, num_iteration=k)[:, 1]
        else:
            for p in m.staged_predict_proba(X):
                yield p[:, 1]

    def predict_proba(self, X):
        return self.model.predict_proba(np.asarray(X, float))[:, 1]


EVENT_HEAD = 4  # index of the first event logit (z1, "E3") in the output of awr.postprocess.drn.Net


class NetClassifier:
    """Binary classifier built on ``awr.postprocess.drn.Net`` (MLP + learned embedding of a categorical
    input, here the CONUS region): only the first event head is trained, with binary cross-entropy; the
    distribution heads of the original network are left untrained and unused.  Inputs standardised with
    training constants; ``n_seeds`` nets averaged (probabilities); early stopping on a validation set, or a
    fixed number of epochs."""

    def __init__(
        self,
        hidden=(32,),
        n_seeds: int = 5,
        lr: float = 1e-3,
        batch: int = 256,
        weight_decay: float = 1e-4,
        max_epochs: int = 200,
        patience: int = 15,
        emb: int = 2,
        seed0: int = 0,
    ):
        self.hidden, self.n_seeds, self.lr, self.batch = tuple(hidden), n_seeds, lr, batch
        self.weight_decay, self.max_epochs, self.patience, self.emb, self.seed0 = (
            weight_decay,
            max_epochs,
            patience,
            emb,
            seed0,
        )
        self.nets, self.best_epochs = [], []

    def _x(self, X):
        X = np.asarray(X, float)
        return np.nan_to_num((X - self.mean_) / self.scale_).astype(np.float32)

    def fit(self, X, site, y, X_val=None, site_val=None, y_val=None, epochs: int | None = None):
        import torch
        from torch import nn

        from awr.postprocess.drn import Net

        torch.set_num_threads(1)
        X = np.asarray(X, float)
        self.mean_, self.scale_ = np.nanmean(X, axis=0), np.nanstd(X, axis=0)
        self.scale_[self.scale_ < 1e-9] = 1.0
        xt, st = torch.tensor(self._x(X)), torch.tensor(np.asarray(site, int))
        yt = torch.tensor(np.asarray(y, np.float32))
        va = None
        if X_val is not None and epochs is None:
            va = (
                torch.tensor(self._x(X_val)),
                torch.tensor(np.asarray(site_val, int)),
                torch.tensor(np.asarray(y_val, np.float32)),
            )
        bce = nn.BCEWithLogitsLoss()
        self.nets, self.best_epochs = [], []
        n = len(yt)
        for k in range(self.n_seeds):
            torch.manual_seed(self.seed0 + k)
            rng = np.random.default_rng(self.seed0 + k)
            net = Net(X.shape[1], n_sites=len(REGIONS), emb=self.emb, hidden=self.hidden)
            opt = torch.optim.Adam(net.parameters(), lr=self.lr, weight_decay=self.weight_decay)
            best, best_state, best_ep, bad = np.inf, None, 0, 0
            n_ep = epochs if epochs is not None else self.max_epochs
            for ep in range(1, n_ep + 1):
                net.train()
                perm = torch.from_numpy(rng.permutation(n))
                for b in range(0, n, self.batch):
                    idx = perm[b : b + self.batch]
                    opt.zero_grad()
                    loss = bce(net(xt[idx], st[idx])[:, EVENT_HEAD], yt[idx])
                    loss.backward()
                    opt.step()
                if va is not None:
                    net.eval()
                    with torch.no_grad():
                        vl = float(bce(net(va[0], va[1])[:, EVENT_HEAD], va[2]))
                    if vl < best - 1e-5:
                        best, best_state, best_ep, bad = vl, copy.deepcopy(net.state_dict()), ep, 0
                    else:
                        bad += 1
                        if bad >= self.patience:
                            break
            if best_state is not None:
                net.load_state_dict(best_state)
            self.best_epochs.append(best_ep if best_state is not None else n_ep)
            self.nets.append(net.eval())
        return self

    def predict_proba(self, X, site, per_seed: bool = False):
        import torch

        xt, st = torch.tensor(self._x(X)), torch.tensor(np.asarray(site, int))
        with torch.no_grad():
            ps = np.stack([expit(n(xt, st)[:, EVENT_HEAD].numpy().astype(float)) for n in self.nets])
        return (ps.mean(axis=0), ps) if per_seed else ps.mean(axis=0)


def simplex_grid(k: int, step: float = 0.1) -> np.ndarray:
    """All weight vectors of length k on a grid of ``step`` summing to 1."""
    n = int(round(1 / step))
    out = []

    def rec(prefix, left, depth):
        if depth == k - 1:
            out.append(prefix + [left])
            return
        for i in range(left + 1):
            rec(prefix + [i], left - i, depth + 1)

    rec([], n, 0)
    return np.array(out, float) / n


# ------------------------------------------------------------------------------------- Spain route product
SPAIN_FLS = (50, 100, 140, 180, 240)
SPAIN_SENTENCE = "skill measured over the US against PIREPs; not verified over Spain"


def route_cells() -> pd.DataFrame:
    """Route sample points of the plan (``awr.upper.points.route_fixed_points``) with route name, index
    along the route and distance from the origin (km, great circle between consecutive samples)."""
    from awr.physics.kinematics import EARTH_RADIUS
    from awr.upper.points import route_fixed_points

    rp = route_fixed_points()
    rp["route"] = rp["point_id"].str.split("#").str[0]
    rp["k"] = rp["point_id"].str.split("#").str[1].astype(int)
    rows = []
    for _, g in rp.groupby("route"):
        g = g.sort_values("k")
        la, lo = np.deg2rad(g["lat"].to_numpy(float)), np.deg2rad(g["lon"].to_numpy(float))
        hav = np.sin(np.diff(la) / 2) ** 2 + np.cos(la[:-1]) * np.cos(la[1:]) * np.sin(np.diff(lo) / 2) ** 2
        rows.append(
            g.assign(dist_km=np.r_[0.0, np.cumsum(2 * np.arcsin(np.sqrt(hav)))] * EARTH_RADIUS / 1000.0)
        )
    return pd.concat(rows, ignore_index=True)
