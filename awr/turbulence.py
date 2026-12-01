"""Phase 5: clear-air turbulence by flight level (``phase5-plan.md``; method and results in
``docs/turbulence.md``).

Pieces, all pure functions on pandas/numpy (the end-to-end run is ``scripts/phase5_turbulence.py``). The
shared phase-4 layer is imported, not copied: valid-time matching, nearest cell, regions, aircraft classes,
AUC and block bootstrap, ROC / value helpers and the L1-L4 model classes come from :mod:`awr.icing`; the
derivative operators and Ellrod / Richardson from :mod:`awr.physics.kinematics` and :mod:`awr.physics.cat`.

* **Reports and labels** (:func:`scope_reports`): IEM PIREPs inside the CONUS box, ISA pressure of the
  flight level in 400-150 hPa (about FL240-FL450), not flagged ``dup``, with a filled TURBULENCE field.
  Positions and labels are two tables joined only by a report id. ``mog`` (primary TURB_MOG) = highest
  intensity MOD or more vs ``NEG`` / ``SMOOTH``; LGT and unparsed are outside. Secondary events: ``cat``
  (MOG typed ``CAT`` vs NEG), ``noconv`` (MOG without TS/CB mention, not typed CHOP, outside June-August,
  vs NEG outside June-August), ``sev`` (SEV or EXTRM vs NEG).
* **Split** (:func:`assign_split`): by the period of the init, the valid time AND the report time; a case
  whose three times are not in one period is embargoed (lesson of the phase-4 G3 review).
* **Indices per member** (:func:`member_cat_indices`) on the stored layer that brackets the report:
  vertical wind shear, Ellrod TI1 / TI2, inverse bulk Richardson number, Brown (1973) dissipation form,
  Dutton (1980), wind speed x deformation, horizontal temperature gradient.
* **GTG-type combination** (:func:`edr_map`, :func:`gtg`): each index mapped to an "EDR equivalent" with
  the lognormal remapping of Sharman and Pearson (2017), ln EDR = a + b ln D, b = C2 / sd(ln D),
  a = C1 - b mean(ln D), with the 20-45 kft climatological constants (:data:`EDR_C1`, :data:`EDR_C2`) and
  the index distribution fitted on development reports only; G = mean of the mapped indices. Called an
  **EDR equivalent, not validated against in situ EDR**.
* **Walk-forward climatology C** (:func:`walk_forward_climatology`): yes-frequency among reports strictly
  before the run was available (init + 6 h), band x region x month x hour, shrunk towards coarser strata.
* **Sealed holdout**: positions come from position columns only (:func:`scope_positions`); labels are read
  per month (:func:`scope_labels`), so the development stage never opens a test-period label column.
"""

from __future__ import annotations

import re
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import logit

from awr.icing import (  # noqa: F401  (re-exported shared layer)
    CONUS_BOX,
    GBM,
    REGIONS,
    SEASONS,
    NetClassifier,
    aircraft_class,
    boot_weights,
    bootstrap_auc,
    event_times,
    fit_logistic,
    gbm_backend,
    hour_slot,
    log_loss,
    match_valid_times,
    nearest_cell_regular,
    pody_at_podn,
    region_of,
    roc_points,
    route_cells,
    simplex_grid,
    value_envelope,
    value_from_rates,
    weighted_auc,
)
from awr.physics import cat as phys_cat
from awr.physics import thermo
from awr.physics.kinematics import coriolis_parameter, total_deformation

# --------------------------------------------------------------------------------------------- constants
P_MAX_HPA, P_MIN_HPA = 400.0, 150.0  # vertical scope (plan section 2), inclusive
TOL_PRIMARY_H = 1.0
# GEFS 00 UTC availability, hours after the nominal init: the convention of awr.pipeline.LATENCY_H["gefs"]
# (NCEP SCN 20-74, arrival window 03-06 UTC; the latest time is used). C's history is cut there (G3 fix).
GEFS_LATENCY_H = 6.0
TOL_EXTRACT_H = 2.0
TRAIN_END = pd.Timestamp("2024-01-01", tz="UTC")
TEST_START = pd.Timestamp("2025-01-01", tz="UTC")
LEVELS_HPA = (400, 300, 250, 200, 150, 100)  # cat_points levels (schema v2), high to low pressure
N_MEMBERS = 31
VARS = ("u", "v", "t", "gh", "dudx", "dudy", "dvdx", "dvdy", "dtdx", "dtdy")

# Pressure bands of C and of the strata (design choice; ISA about FL240-300, 300-340, 340-390, 390-450).
BANDS = (
    (300.0, 400.0, "400-300"),
    (250.0, 300.0, "300-250"),
    (200.0, 250.0, "250-200"),
    (150.0, 200.0, "200-150"),
)

# Sharman and Pearson (2017) lognormal remapping constants: climatological mean and s.d. of ln(EDR) from
# in situ EDR, 20-45 kft. Read on 2026-12-01 in a SECONDARY source (Kim et al. 2020, Atmos. Meas. Tech. 13,
# 1373-1385, sect. 3.1, Eqs. 4-6; confirmed by Kim et al. 2022, AMT 15, 2277, Eq. 11); the primary paper
# (J. Appl. Meteor. Climatol. 56) was not readable.
EDR_C1, EDR_C2 = -2.953, 0.602
EDR_SOURCE = (
    "Sharman and Pearson (2017) constants for 20-45 kft (C1 = -2.953, C2 = 0.602) as quoted by Kim et al. "
    "(2020, AMT 13, sect. 3.1); NOT verified against the primary paper"
)
EDR_VALIDATED = False  # the EDR equivalent is never compared with in situ EDR (none is public)

# Indices combined in G (plan section 6). All oriented so that larger = more turbulent.
G_INDICES = ("vws", "ti1", "ti2", "inv_ri", "brown", "dutton", "wdef", "gradt")
RI_FLOOR = 0.01  # design choice: Ri below this (including negative) is treated as 0.01 in 1 / Ri
CONV_RE = re.compile(r"\b(?:TS|TSRA|TSGR|TSTM|TSTMS|CB|CBS|TCU|CONVECTIVE|CNVCTV|LTG|EMBD)\b")

SPAIN_FLS = (240, 300, 340, 390, 450)
SPAIN_SENTENCE = "skill measured over the US against PIREPs; not verified over Spain"


# ----------------------------------------------------------------------------------------- small helpers
def band_of(p_hpa) -> np.ndarray:
    """Band label of each pressure (hPa): (lo, hi], the top band also includes 400; outside -> None."""
    p = np.asarray(p_hpa, float)
    out = np.full(p.shape, None, dtype=object)
    for lo, hi, name in BANDS:
        sel = (p > lo) & (p <= hi) if lo > P_MIN_HPA else (p >= lo) & (p <= hi)
        out[sel] = name
    return out


def period_of(times) -> np.ndarray:
    t = pd.to_datetime(pd.Series(np.asarray(times)), utc=True)
    return np.where(t < TRAIN_END, "train", np.where(t < TEST_START, "val", "test")).astype(object)


def assign_split(init_time, valid_time, report_time) -> np.ndarray:
    """train / val / test when the init, the valid time and the report time all fall in that period
    (train 2023, val 2024, test 2025-); otherwise ``embargo_<period of the init>``.

    So no training case verifies inside validation and no validation case inside the test. The embargoed
    2023-init cases that verify in 2024 are used only in the 2023-2024 refit before the test (all before
    2025); a 2024-init case verifying in 2025 is used nowhere.
    """
    a, b, c = period_of(init_time), period_of(valid_time), period_of(report_time)
    same = (a == b) & (b == c)
    return np.where(same, a, "embargo_" + a.astype(str)).astype(object)


def convective_mention(raw_turb, report) -> np.ndarray:
    """True when the TURBULENCE field or the raw report names thunderstorms / CB / convection."""
    t = pd.Series(np.asarray(raw_turb, dtype=object)).fillna("").astype(str)
    r = pd.Series(np.asarray(report, dtype=object)).fillna("").astype(str)
    s = (t + " " + r).str.upper()
    return s.str.contains(CONV_RE).to_numpy(bool)


# ------------------------------------------------------------------------------------- reports and labels
POS_COLS = ["valid", "lat", "lon", "fl_ft", "dup", "aircraft"]
LAB_COLS = ["turb_raw", "turb_int", "turb_rank", "turb_type", "report"]


DEV_LAST_MONTH = "2024-12"  # monthly PIREP files are cut by report time: <= this month is development


def dev_months(months) -> list[str]:
    """The development months (report time before :data:`TEST_START`) among ``YYYY-MM`` labels."""
    return [m for m in months if m <= DEV_LAST_MONTH]


def _scope_mask(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """In-scope mask from position columns only (not dup, position and level known, CONUS, 400-150 hPa)."""
    ok = (
        ~df["dup"].fillna(False).astype(bool).to_numpy()
        & df[["valid", "lat", "lon", "fl_ft"]].notna().all(axis=1).to_numpy()
    )
    p_hpa = thermo.flight_level_to_pressure(df["fl_ft"].to_numpy(float) / 100.0) / 100.0
    with np.errstate(invalid="ignore"):
        ok &= (
            (p_hpa >= P_MIN_HPA)
            & (p_hpa <= P_MAX_HPA)
            & df["lat"].between(CONUS_BOX["lat_min"], CONUS_BOX["lat_max"]).to_numpy()
            & df["lon"].between(CONUS_BOX["lon_min"], CONUS_BOX["lon_max"]).to_numpy()
        )
    return ok, p_hpa


def _with_rid(label: str, df: pd.DataFrame) -> pd.DataFrame:
    y, m = map(int, label.split("-"))
    return df.assign(rid=(y * 12 + m) * 10_000_000 + np.arange(len(df), dtype=np.int64))


def positions_from_frames(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Positions of every in-scope PIREP row (any ICING or TURBULENCE field) from position columns only:
    no intensity, type or raw-text column is needed or read, so the holdout stays sealed."""
    out = []
    for label, df in frames.items():
        df = _with_rid(label, df[POS_COLS].copy())
        ok, p_hpa = _scope_mask(df)
        out.append(df.loc[ok, ["rid", "valid", "lat", "lon", "fl_ft", "aircraft"]].assign(p_hpa=p_hpa[ok]))
    pos = pd.concat(out, ignore_index=True)
    pos["valid"] = pd.to_datetime(pos["valid"], utc=True)
    pos["aircraft"] = pos["aircraft"].astype("string")
    pos[["lat", "lon"]] = pos[["lat", "lon"]].astype(float)
    return pos[["rid", "valid", "lat", "lon", "fl_ft", "p_hpa", "aircraft"]].reset_index(drop=True)


def labels_from_frames(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Labels of the in-scope rows with a filled TURBULENCE field (``rid`` as in
    :func:`positions_from_frames`)."""
    out = []
    for label, df in frames.items():
        df = _with_rid(label, df[POS_COLS + LAB_COLS].copy())
        ok, _ = _scope_mask(df)
        df = df.loc[ok & df["turb_int"].notna().to_numpy()]
        out.append(
            df[["rid", "valid", "turb_int", "turb_rank", "turb_type"]].assign(
                conv=convective_mention(df["turb_raw"], df["report"])
            )
        )
    lab = pd.concat(out, ignore_index=True)
    for c in ("turb_int", "turb_type"):
        lab[c] = lab[c].astype("string")
    return add_event_labels(lab).drop(columns="valid").reset_index(drop=True)


def scope_positions(pirep_dir: Path) -> pd.DataFrame:
    """:func:`positions_from_frames` on every monthly file; reads only :data:`POS_COLS`."""
    paths = sorted(Path(pirep_dir).glob("????-??.parquet"))
    return positions_from_frames({p.stem: pd.read_parquet(p, columns=POS_COLS) for p in paths})


def scope_labels(pirep_dir: Path, months: list[str]) -> pd.DataFrame:
    """:func:`labels_from_frames` reading the label columns of the listed months only."""
    paths = [p for p in sorted(Path(pirep_dir).glob("????-??.parquet")) if p.stem in set(months)]
    return labels_from_frames({p.stem: pd.read_parquet(p, columns=POS_COLS + LAB_COLS) for p in paths})


def scope_from_frames(frames: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(positions of the rows with a TURBULENCE field, labels): convenience for tests."""
    lab = labels_from_frames(frames)
    pos = positions_from_frames(frames)
    return pos.loc[pos["rid"].isin(lab["rid"])].reset_index(drop=True), lab


def add_event_labels(labels: pd.DataFrame) -> pd.DataFrame:
    """``mog``, ``cat``, ``noconv``, ``sev`` from intensity, type, convective mention and month."""
    rank = labels["turb_rank"].to_numpy(float)
    ti = labels["turb_int"].astype("string")
    neg = ti.eq("NEG").fillna(False).to_numpy(bool)
    negsm = neg | ti.eq("SMOOTH").fillna(False).to_numpy(bool)
    typ = labels["turb_type"].astype("string")
    is_cat = typ.eq("CAT").fillna(False).to_numpy(bool)
    is_chop = typ.eq("CHOP").fillna(False).to_numpy(bool)
    conv = labels["conv"].to_numpy(bool)
    month = pd.to_datetime(labels["valid"], utc=True).dt.month.to_numpy()
    summer = np.isin(month, (6, 7, 8))
    mog = rank >= 3
    out = labels.copy()
    out["mog"] = np.where(mog, 1.0, np.where(negsm, 0.0, np.nan))
    out["cat"] = np.where(mog & is_cat, 1.0, np.where(neg, 0.0, np.nan))
    out["noconv"] = np.where(
        summer, np.nan, np.where(mog & ~conv & ~is_chop, 1.0, np.where(neg, 0.0, np.nan))
    )
    out["sev"] = np.where(rank >= 4, 1.0, np.where(neg, 0.0, np.nan))
    return out


PARSE_CHECK_SEED = 20261201


def parse_check_sample(
    pirep_dir: Path, n: int = 200, seed: int = PARSE_CHECK_SEED, dev_only: bool = True
) -> pd.DataFrame:
    """Random in-scope reports with a filled TURBULENCE field (raw text, parsed intensity and type) for the
    hand check of the parser (plan section 8). ``dev_only`` (default) draws from development months only;
    the first sample (run 1, ``dev_only=False``) also drew test-period reports (disclosed in the docs)."""
    paths = sorted(Path(pirep_dir).glob("????-??.parquet"))
    if dev_only:
        paths = [p for p in paths if p.stem <= DEV_LAST_MONTH]
    cols = ["valid", "lat", "lon", "fl_ft", "dup", "turb_raw", "turb_int", "turb_type"]
    d = pd.concat([pd.read_parquet(p, columns=cols).assign(month=p.stem) for p in paths], ignore_index=True)
    d = d[~d["dup"].fillna(False).astype(bool) & d["turb_int"].notna()].dropna(subset=["lat", "lon", "fl_ft"])
    p = thermo.flight_level_to_pressure(d["fl_ft"].to_numpy(float) / 100.0) / 100.0
    d = d[
        (p >= P_MIN_HPA)
        & (p <= P_MAX_HPA)
        & d["lat"].between(CONUS_BOX["lat_min"], CONUS_BOX["lat_max"]).to_numpy()
        & d["lon"].between(CONUS_BOX["lon_min"], CONUS_BOX["lon_max"]).to_numpy()
    ]
    out = d.sample(n, random_state=seed).reset_index(drop=True)
    return out[["month", "valid", "turb_raw", "turb_int", "turb_type"]]


# ------------------------------------------------------------------------------------------- colocation
def cat_profiles(points: pd.DataFrame, keys: pd.DataFrame) -> np.ndarray:
    """Array (len(keys), 31, 6, 10) of :data:`VARS` for each (init_time, lead_h, ilat, ilon) key; missing
    cells / members / levels stay NaN. ``points``: (a subset of) a ``cat_points`` table."""
    kk = keys[["init_time", "lead_h", "ilat", "ilon"]].reset_index(drop=True).copy()
    kk["k"] = np.arange(len(kk))
    kk = kk.astype({"lead_h": "int64", "ilat": "int64", "ilon": "int64"})
    pts = points.astype({"lead_h": "int64", "ilat": "int64", "ilon": "int64"})
    sub = pts.merge(kk, on=["init_time", "lead_h", "ilat", "ilon"], how="inner")
    arr = np.full((len(kk), N_MEMBERS, len(LEVELS_HPA), len(VARS)), np.nan, dtype="float32")
    li = pd.Series(np.arange(len(LEVELS_HPA), dtype=float), index=LEVELS_HPA)
    li = li.reindex(sub["level_hpa"].to_numpy()).to_numpy()
    ok = ~np.isnan(li)
    rows = sub["k"].to_numpy()[ok]
    mem = sub["member"].to_numpy()[ok].astype(int)
    arr[rows, mem, li[ok].astype(int), :] = sub.loc[ok, list(VARS)].to_numpy("float32")
    return arr


def bracket(p_hpa) -> np.ndarray:
    """Index k of the stored layer (LEVELS_HPA[k], LEVELS_HPA[k+1]) that contains p (inclusive)."""
    lev = np.asarray(LEVELS_HPA, float)
    p = np.atleast_1d(np.asarray(p_hpa, float))
    return np.clip((lev[None, :] > p[:, None]).sum(axis=1) - 1, 0, len(lev) - 2)


def dutton_index(u, v, dudx, dudy, dvdx, dvdy, vws):
    """Dutton (1980) E = 1.25 S_H + 0.25 S_V^2 + 10.5 (Sharman et al. 2006, Eqs. A26-A27), with
    S_H = (u/s) ds/dy - (v/s) ds/dx in m/s per 100 km and S_V the vertical shear in m/s per km."""
    u, v = np.asarray(u, float), np.asarray(v, float)
    s = np.hypot(u, v)
    with np.errstate(invalid="ignore", divide="ignore"):
        dsdx = (u * dudx + v * dvdx) / s
        dsdy = (u * dudy + v * dvdy) / s
        sh = (u * dsdy - v * dsdx) / s * 1e5
    return 1.25 * sh + 0.25 * (np.asarray(vws, float) * 1e3) ** 2 + 10.5


def brown_index(vort, lat, dst, dsh, vws):
    """Brown (1973) as in Sharman et al. (2006, Eqs. A13-A14): Phi = sqrt(0.3 zeta_a^2 + DSH^2 + DST^2),
    dissipation form Phi S_V^2 / 24 (zeta_a = relative vorticity + f)."""
    za = np.asarray(vort, float) + coriolis_parameter(lat)
    phi = np.sqrt(0.3 * za**2 + np.asarray(dsh, float) ** 2 + np.asarray(dst, float) ** 2)
    return phi * np.asarray(vws, float) ** 2 / 24.0


def member_cat_indices(prof: np.ndarray, p_hpa, lat, shift: int = 0) -> dict[str, np.ndarray]:
    """Per member indices (n, 31) at the report pressure from :func:`cat_profiles` output.

    Vertical derivatives use the bracketing stored layer (``shift`` = +1 takes the layer above, for the
    adjacent-level sensitivity; NaN when it does not exist); level quantities (wind, deformation, vorticity,
    |grad T|) are interpolated linearly in ln p inside the layer (clamped to the layer when shifted). Ellrod
    uses the layer-mean deformation and divergence (``awr.physics.cat.layer_ellrod``)."""
    n = prof.shape[0]
    p = np.asarray(p_hpa, float)
    k = bracket(p) + shift
    bad = (k < 0) | (k > len(LEVELS_HPA) - 2)
    k = np.clip(k, 0, len(LEVELS_HPA) - 2)
    lev = np.asarray(LEVELS_HPA, float)
    p_lo, p_up = lev[k], lev[k + 1]
    w = np.clip((np.log(p_lo) - np.log(p)) / (np.log(p_lo) - np.log(p_up)), 0.0, 1.0)[:, None]
    idx = np.arange(n)
    lo = prof[idx, :, k, :].astype(float)  # (n, 31, V)
    up = prof[idx, :, k + 1, :].astype(float)
    V = {name: i for i, name in enumerate(VARS)}

    def g(a, name):
        return a[..., V[name]]

    def at_p(name):
        return (1 - w) * g(lo, name) + w * g(up, name)

    def lvl(a):
        dst = g(a, "dudx") - g(a, "dvdy")
        dsh = g(a, "dvdx") + g(a, "dudy")
        return dst, dsh, g(a, "dudx") + g(a, "dvdy")

    with np.errstate(invalid="ignore", divide="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        vws = phys_cat.vertical_wind_shear(
            g(up, "u"), g(up, "v"), g(up, "gh"), g(lo, "u"), g(lo, "v"), g(lo, "gh")
        )
        dst_l, dsh_l, div_l = lvl(lo)
        dst_u, dsh_u, div_u = lvl(up)
        ti1, ti2 = phys_cat.layer_ellrod(
            g(up, "u"), g(up, "v"), g(up, "gh"), dst_u, dsh_u, div_u,
            g(lo, "u"), g(lo, "v"), g(lo, "gh"), dst_l, dsh_l, div_l,
        )  # fmt: skip
        ri = phys_cat.layer_richardson(
            g(up, "t"), p_up[:, None] * 100.0, g(up, "gh"), g(up, "u"), g(up, "v"),
            g(lo, "t"), p_lo[:, None] * 100.0, g(lo, "gh"), g(lo, "u"), g(lo, "v"),
        )  # fmt: skip
        u, v = at_p("u"), at_p("v")
        dudx, dudy, dvdx, dvdy = at_p("dudx"), at_p("dudy"), at_p("dvdx"), at_p("dvdy")
        dst, dsh = dudx - dvdy, dvdx + dudy
        vort = dvdx - dudy
        deform = total_deformation(dst, dsh)
        speed = np.hypot(u, v)
        latb = np.broadcast_to(np.asarray(lat, float)[:, None], u.shape)
        out = {
            "vws": vws,
            "ti1": ti1,
            "ti2": ti2,
            "ri": ri,
            "inv_ri": 1.0 / np.where(np.isnan(ri), np.nan, np.maximum(ri, RI_FLOOR)),
            "brown": brown_index(vort, latb, dst, dsh, vws),
            "dutton": dutton_index(u, v, dudx, dudy, dvdx, dvdy, vws),
            "wdef": speed * deform,
            "gradt": np.hypot(at_p("dtdx"), at_p("dtdy")),
            "speed": speed,
        }
    out = {k2: np.array(v2, dtype=float) for k2, v2 in out.items()}
    if bad.any():
        for a in out.values():
            a[bad] = np.nan
    return out


SUMMARY_INDICES = G_INDICES + ("speed", "ri")


def colocate_init(points: pd.DataFrame, reports: pd.DataFrame) -> pd.DataFrame:
    """Features of the reports matched to one init of ``cat_points`` (positions only, never labels).

    One row per report: rid, init_time, lead_h, valid_time, dt_min, ilat, ilon, the control value
    ``ctrl_<idx>`` and per-member values ``m_<idx>_<mm>`` of :data:`G_INDICES` (for the G mapping, fitted
    later on development data), ensemble-mean speed, and for sensitivities the control / ensemble-mean TI1
    maximum over the 3 x 3 cells (``nb_max_*``) and on the layer above (``up_*``)."""
    if reports.empty:
        return pd.DataFrame()
    ii, jj = nearest_cell_regular(reports["lat"], reports["lon"])
    rep = reports.reset_index(drop=True).assign(ilat=ii, ilon=jj)
    offsets = [(di, dj) for di in (-1, 0, 1) for dj in (-1, 0, 1)]

    def keyframe(di, dj):
        return pd.DataFrame(
            {
                "init_time": rep["init_time"],
                "lead_h": rep["lead_h"].astype("int64"),
                "ilat": (rep["ilat"] + di).astype("int64"),
                "ilon": ((rep["ilon"] + dj) % 720).astype("int64"),
            }
        )

    keys = pd.concat([keyframe(*o) for o in offsets], ignore_index=True).drop_duplicates()
    keys = keys.reset_index(drop=True)
    prof = cat_profiles(points, keys)
    kidx = pd.MultiIndex.from_frame(keys)
    p = rep["p_hpa"].to_numpy(float)
    lat = rep["lat"].to_numpy(float)
    out = rep[["rid", "init_time", "lead_h", "valid_time", "dt_min", "ilat", "ilon"]].copy()
    nb = {"ctrl_ti1": [], "ens_ti1_mean": []}
    cols = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for di, dj in offsets:
            pk = prof[kidx.get_indexer(pd.MultiIndex.from_frame(keyframe(di, dj)))]
            ind = member_cat_indices(pk, p, lat)
            nb["ctrl_ti1"].append(ind["ti1"][:, 0])
            nb["ens_ti1_mean"].append(np.nanmean(ind["ti1"], axis=1))
            if (di, dj) != (0, 0):
                continue
            cols["n_members"] = np.isfinite(ind["ti1"]).sum(axis=1).astype(float)
            for name in SUMMARY_INDICES:
                cols[f"ctrl_{name}"] = ind[name][:, 0]
            cols["ens_speed_mean"] = np.nanmean(ind["speed"], axis=1)
            for name in G_INDICES:
                for m in range(N_MEMBERS):
                    cols[f"m_{name}_{m:02d}"] = ind[name][:, m]
            up = member_cat_indices(pk, p, lat, shift=1)
            cols["up_ctrl_ti1"] = up["ti1"][:, 0]
            cols["up_ens_ti1_mean"] = np.nanmean(up["ti1"], axis=1)
        for c, v in nb.items():
            cols[f"nb_max_{c}"] = np.nanmax(np.stack(v), axis=0)
    feat = pd.DataFrame({c: np.asarray(v, dtype="float32") for c, v in cols.items()})
    return pd.concat([out, feat], axis=1)


def members(df: pd.DataFrame, name: str) -> np.ndarray:
    """(n, 31) per-member values of one index from the ``m_<idx>_<mm>`` columns."""
    return df[[f"m_{name}_{m:02d}" for m in range(N_MEMBERS)]].to_numpy(float)


# ---------------------------------------------------------------------------- EDR mapping and combination
def fit_lognormal(values: dict[str, np.ndarray]) -> dict[str, dict]:
    """Per index: floor (1st percentile of the positive values), mean and s.d. of ln(max(D, floor))."""
    out = {}
    for name, v in values.items():
        v = np.asarray(v, float).ravel()
        v = v[np.isfinite(v)]
        floor = float(np.quantile(v[v > 0], 0.01))
        lv = np.log(np.maximum(v, floor))
        out[name] = {"floor": floor, "mu": float(lv.mean()), "sd": float(lv.std())}
    return out


def edr_map(values, par: dict) -> np.ndarray:
    """EDR equivalent exp(a + b ln D) (Sharman and Pearson 2017 remapping); NaN in -> NaN out."""
    b = EDR_C2 / par["sd"]
    a = EDR_C1 - b * par["mu"]
    v = np.asarray(values, float)
    with np.errstate(invalid="ignore"):
        return np.where(np.isnan(v), np.nan, np.exp(a + b * np.log(np.maximum(v, par["floor"]))))


def gtg(index_values: dict[str, np.ndarray], params: dict, weights: dict | None = None) -> np.ndarray:
    """G = weighted mean of the EDR-mapped indices (equal weights by default); NaN if any index is NaN."""
    names = list(params)
    w = np.array([1.0 if weights is None else weights[k] for k in names], float)
    w = w / w.sum()
    acc = 0.0
    for wk, k in zip(w, names):
        acc = acc + wk * edr_map(index_values[k], params[k])
    return acc


def member_gtg(df: pd.DataFrame, params: dict, weights: dict | None = None) -> np.ndarray:
    """(n, 31) G per member from the stored per-member indices."""
    return gtg({k: members(df, k) for k in params}, params, weights)


def frac_ge(x: np.ndarray, thr: float) -> np.ndarray:
    """Fraction of finite members with x >= thr (NaN when no member is finite)."""
    ok = np.isfinite(x)
    n = ok.sum(axis=1)
    hit = ((np.where(ok, x, -np.inf) >= thr) & ok).sum(axis=1)
    return np.where(n > 0, hit / np.maximum(n, 1), np.nan)


# ------------------------------------------------------------------------------- walk-forward climatology
C_LEVELS = (("band",), ("band", "region"), ("band", "region", "month"), ("band", "region", "month", "hslot"))
C_PRIOR = 10.0  # design choice (as phase 4): pseudo-reports of shrinkage towards the coarser stratum


def strata_frame(df: pd.DataFrame, time_col: str) -> pd.DataFrame:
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
    """Probability of yes for each case from reports with time strictly before the run's availability
    (init + :data:`GEFS_LATENCY_H`), the moment the forecast could be issued.

    ``hist``: in-scope reports (``valid`` = report time, p_hpa, lat, lon, 0/1 ``event``; NaN ignored);
    ``cases``: init_time, valid_time, p_hpa, lat, lon. Hierarchical shrinkage along :data:`C_LEVELS`."""
    h = hist.loc[hist[event].notna()]
    h = pd.concat([h[["valid", event]], strata_frame(h, "valid")], axis=1)
    cs = strata_frame(cases.assign(valid=cases["valid_time"]), "valid")
    out = np.full(len(cases), np.nan)
    inits = pd.to_datetime(cases["init_time"], utc=True)
    for t0 in inits.unique():
        sel = np.flatnonzero((inits == t0).to_numpy())
        past = h.loc[h["valid"] < t0 + pd.Timedelta(hours=GEFS_LATENCY_H)]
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


# ------------------------------------------------------------------------------------------------ models
C_COVS = ["logit_C", "p_hpa", "lead_h"]
DL_COLS = ["ctrl_lnG"] + C_COVS
L1_COLS = ["ens_lnG_mean", "ens_lnG_sd", "ens_f_G"] + C_COVS
L1M_COLS = ["ens_lnG_mean"] + C_COVS  # ablation: member mean only (attribution of the ensemble gain)


def add_model_columns(cases: pd.DataFrame, params: dict, g_thr: float, ti1_thr: float) -> pd.DataFrame:
    """G of the control and of every member, the L1 / DL inputs, E0 and logit C (``C`` column needed)."""
    out = cases.copy()
    gm = member_gtg(out, params)
    with np.errstate(invalid="ignore", divide="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        lg = np.log(gm)
        out["ctrl_G"] = gm[:, 0]
        out["ctrl_lnG"] = lg[:, 0]
        out["ens_lnG_mean"] = np.nanmean(lg, axis=1)
        out["ens_lnG_sd"] = np.nanstd(lg, axis=1)
    out["ens_f_G"] = frac_ge(gm, g_thr)
    out["E0"] = frac_ge(members(out, "ti1"), ti1_thr)
    out["logit_C"] = logit(np.clip(out["C"].to_numpy(float), 1e-3, 1 - 1e-3))
    out["region_code"] = pd.Categorical(out["region"], categories=list(REGIONS)).codes.astype(int)
    return out


# ------------------------------------------------------------------------------------------- figure check
def layout_problems(fig) -> list[str]:
    """Clipped texts and overlaps in rendered pixels: text over text, text (tick labels and legends
    included) over a foreign axes, axes over axes (the phase-4 headline check, extended; kept here so phase 5
    does not import a script)."""
    fig.canvas.draw()
    rend = fig.canvas.get_renderer()
    W, H = fig.bbox.width, fig.bbox.height
    texts, boxes = [], []
    for k, ax in enumerate(fig.axes):
        boxes.append((k, f"axes {ax.get_label() or k}", ax.get_window_extent(rend)))
        for t in (ax.title, ax._left_title, ax._right_title, ax.xaxis.label, ax.yaxis.label):
            if t.get_text():
                texts.append((k, f"'{t.get_text()[:40]}'", t.get_window_extent(rend)))
        for axis, j, lim in ((ax.xaxis, 0, ax.get_xlim()), (ax.yaxis, 1, ax.get_ylim())):
            lo, hi = min(lim), max(lim)
            for t in axis.get_ticklabels():
                pos = t.get_position()[j]
                inside = lo - 1e-9 * abs(hi - lo) <= pos <= hi + 1e-9 * abs(hi - lo)
                if t.get_text() and t.get_visible() and inside:  # matplotlib also returns off-view ticks
                    texts.append((k, f"tick '{t.get_text()[:20]}'", t.get_window_extent(rend)))
        leg = ax.get_legend()
        if leg is not None:
            texts.append((k, f"legend of axes {k}", leg.get_window_extent(rend)))
    for t in fig.texts:
        if t.get_text():
            texts.append((-1, f"'{t.get_text()[:40]}'", t.get_window_extent(rend)))
    for i, leg in enumerate(fig.legends):
        texts.append((-1, f"figure legend {i}", leg.get_window_extent(rend)))

    def ov(a, b):
        return min(a.x1, b.x1) - max(a.x0, b.x0) > 1 and min(a.y1, b.y1) - max(a.y0, b.y0) > 1

    out = [f"{n} clipped" for _, n, bb in texts if bb.x0 < 0 or bb.y0 < 0 or bb.x1 > W or bb.y1 > H]
    for i, (k1, n1, b1) in enumerate(texts):
        out += [
            f"{n1} overlaps {n2}"
            for k2, n2, b2 in texts[i + 1 :]
            if ov(b1, b2) and not (k1 == k2 and n1.startswith("tick") and n2.startswith("tick"))
        ]
        out += [f"{n1} overlaps {n2}" for k2, n2, b2 in boxes if k2 != k1 and ov(b1, b2)]
    for i, (_, n1, b1) in enumerate(boxes):
        out += [f"{n1} overlaps {n2}" for _, n2, b2 in boxes[i + 1 :] if ov(b1, b2)]
    out += [f"axes {k}: legend covers {n} data points" for k, n in _legend_over_data(fig, rend)]
    # ink touching the border of the rendered canvas = something is cut off
    buf = np.asarray(fig.canvas.buffer_rgba())[..., :3]
    for side, edge in (("top", buf[:2]), ("bottom", buf[-2:]), ("left", buf[:, :2]), ("right", buf[:, -2:])):
        if (edge < 150).any(axis=-1).any():
            out.append(f"ink at the {side} border (clipped)")
    return out


def _legend_over_data(fig, rend) -> list[tuple[int, int]]:
    """(axes index, number of plotted points) for axes whose legend box covers data points (lines,
    markers, error bars, scatter); filled bands are not counted."""
    from matplotlib.collections import LineCollection, PathCollection

    res = []
    for k, ax in enumerate(fig.axes):
        leg = ax.get_legend()
        if leg is None:
            continue
        bb = leg.get_window_extent(rend)
        pts = [ax.transData.transform(ln.get_xydata()) for ln in ax.lines if len(ln.get_xydata())]
        for c in ax.collections:
            if isinstance(c, LineCollection):
                segs = [np.asarray(sg) for sg in c.get_segments() if len(sg)]
                if segs:
                    pts.append(ax.transData.transform(np.vstack(segs)))
            elif isinstance(c, PathCollection) and len(c.get_offsets()):
                pts.append(c.get_offset_transform().transform(np.asarray(c.get_offsets())))
        if not pts:
            continue
        p = np.vstack(pts)
        p = p[np.isfinite(p).all(axis=1)]
        inside = (p[:, 0] > bb.x0) & (p[:, 0] < bb.x1) & (p[:, 1] > bb.y0) & (p[:, 1] < bb.y1)
        if inside.any():
            res.append((k, int(inside.sum())))
    return res
