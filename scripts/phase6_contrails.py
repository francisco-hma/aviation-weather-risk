"""Phase 6, step 1 (v0.6.0): ISSR forecasts from GEFS verified against IGRA2 radiosondes.

    ~/.venvs/awr/bin/python scripts/phase6_contrails.py            # development: 2020-10..2022-12 only
    ~/.venvs/awr/bin/python scripts/phase6_contrails.py --final    # opens the test (needs the freeze)
    ~/.venvs/awr/bin/python scripts/phase6_contrails.py --adsb     # adsb.lol overlay (3 days, deleted after)
    ~/.venvs/awr/bin/python scripts/phase6_contrails.py --figures  # figures from results/phase6 only

Protocol (phase6-plan.md and its 2026-12-01 amendment):
* development: train 2020-10..2021-12, validate 2022 (Madrid). Every choice (feature set, station pooling,
  hyper-parameter grids, D threshold rule, block length, delivered level) is made here and written to
  ``results/phase6/frozen_choices.json``. Without ``--final`` the 2023+ radiosonde humidity is blanked at
  load time (``awr.contrails.load_levels``), so no test label can be seen;
* test: for each year Y in 2023..2026, hyper-parameters are re-selected (frozen grids) on train < Y-1 /
  validation Y-1, the level is refitted on everything before Y and Y is predicted; C and P use only earlier
  years. ``--final`` refuses to run without the freeze, and records the freeze hash in the outputs;
* primary (pre-registered): Brier of ISSR (RHi >= 100 %) at Madrid 08221, levels 300/250/200 hPa pooled,
  leads 24 and 36 h of the 00 UTC run, test 2023-2026, L1 vs C and vs P: success = both paired differences
  with 95 % block-bootstrap interval below 0 and BSS >= 0.05 against the better reference.
"""

from __future__ import annotations

import os

os.environ.setdefault(
    "OMP_NUM_THREADS", "2"
)  # sklearn and torch each bring an OpenMP runtime; avoid oversubscription

import argparse  # noqa: E402
import hashlib  # noqa: E402
import json
import logging
import resource
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from awr import contrails as C  # noqa: E402
from awr import verify as V  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402
from awr.postprocess.evaluation import (  # noqa: E402
    bh_qvalues,
    corp_decomposition,
    corp_reliability,
    diebold_mariano,
)
from awr.postprocess.logistic import Logistic  # noqa: E402

OUT = REPO / "results" / "phase6"
IMG = REPO / "docs" / "img"
JOB = DATA_DIR / "upper" / "contrails"
CACHE = DATA_DIR / "phase6"
FROZEN = OUT / "frozen_choices.json"
TEST_YEARS = (2023, 2024, 2025, 2026)
DEV_TRAIN_END, DEV_VAL_YEAR = 2021, 2022
N_BOOT = 2000
SEED = 20261201
MIN_EVENTS, MIN_BLOCKS = 20, 30
L2_GRID = {"l2": [1e-4, 1e-3, 1e-2, 1e-1]}
HGB_GRID = {"max_depth": [2, 3], "max_iter": [50, 100, 200, 400]}
NET_GRID = {"hidden": [8, 16], "wd": [1e-3, 1e-2]}
L3_FIXED = {"emb": 2, "n_seeds": 5, "lr": 1e-2, "max_epochs": 400, "patience": 40, "batch": "full"}


def current_grids() -> dict:
    """The grids of this code, in the form stored in the freeze (``frozen["grids"]``)."""
    return {"L1/DL l2": L2_GRID["l2"], "L2": HGB_GRID, "L3": NET_GRID, "L3 fixed": L3_FIXED}


SIMPLER = ["L1", "L2", "L3", "L4"]  # order of simplicity for the delivered-level rule
log = logging.getLogger("phase6")


# =============================================================================================== inputs
def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def gefs_inputs() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(summaries at every station/route cell, member RHi/T/RH at the five IGRA cells, points). Cached in
    DATA_DIR/phase6 (forecasts only, no labels)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    fs, fm = CACHE / "summaries.parquet", CACHE / "station_members.parquet"
    pts = pd.read_csv(JOB / "points.csv")
    if fs.is_file() and fm.is_file():
        return pd.read_parquet(fs), pd.read_parquet(fm), pts
    cells = pts[["ilat", "ilon"]].drop_duplicates()
    st_cells = pts[pts["point_id"].isin(C.STATIONS)][["ilat", "ilon"]].drop_duplicates().astype("int16")
    summ, mems = [], []
    import pyarrow.parquet as pq

    cols = ["init_time", "lead_h", "valid_time", "member", "ilat", "ilon", "level_hpa", "t", "q", "rh", "rhi"]
    for f in sorted((JOB / "contrail_points").glob("*.parquet")):
        d = pq.read_table(f, columns=cols).to_pandas()
        d = d.merge(cells.astype("int16"), on=["ilat", "ilon"], how="inner")
        summ.append(C.summaries_from_members(d, sac_cells=st_cells))
        mems.append(
            d.merge(st_cells, on=["ilat", "ilon"], how="inner")[
                ["init_time", "lead_h", "member", "ilat", "ilon", "level_hpa", "t", "rh", "rhi"]
            ]
        )
        log.info("summaries %s: %d rows", f.stem, len(summ[-1]))
    s, m = pd.concat(summ, ignore_index=True), pd.concat(mems, ignore_index=True)
    s.to_parquet(fs, compression="zstd", index=False)
    m.to_parquet(fm, compression="zstd", index=False)
    return s, m, pts


def sonde_inputs(final: bool, dpdp_shift: float = 0.0) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(events per station x valid time x level, raw levels). Test soundings not read unless ``final``."""
    evs, levs = [], []
    for st in C.STATIONS:
        lev = C.load_levels(st, final=final, dpdp_shift=dpdp_shift)
        evs.append(C.match_valid(C.sounding_events(lev)))
        levs.append(lev)
    ev = pd.concat(evs, ignore_index=True)
    if not final:  # belt and braces: nothing at or after the test start may carry a label
        for e in C.EVENTS:
            assert ev.loc[ev["valid_time"] >= C.TEST_START, e].isna().all()
    return ev, pd.concat(levs, ignore_index=True)


def case_table(summ: pd.DataFrame, pts: pd.DataFrame, ev: pd.DataFrame) -> pd.DataFrame:
    """Model rows at the five IGRA stations joined with their soundings (per init, lead, station, level)."""
    st = pts[pts["point_id"].isin(C.STATIONS)][["point_id", "ilat", "ilon"]].rename(
        columns={"point_id": "station"}
    )
    cells = st[["ilat", "ilon"]].astype(int)
    s = summ.copy()
    s[["ilat", "ilon"]] = s[["ilat", "ilon"]].astype(int)
    s = s.merge(cells.drop_duplicates(), on=["ilat", "ilon"], how="inner")
    mf = C.model_frame(s)
    st[["ilat", "ilon"]] = st[["ilat", "ilon"]].astype(int)
    mf = mf.merge(st, on=["ilat", "ilon"], how="inner")
    mf["valid_time"] = pd.to_datetime(mf["valid_time"], utc=True)
    mf["init_time"] = pd.to_datetime(mf["init_time"], utc=True)
    e = ev.drop(columns=["time"]).copy()
    e["valid_time"] = pd.to_datetime(e["valid_time"], utc=True)
    mf = mf.merge(
        e.rename(columns={"t_c": "sonde_t_c", "rhi_max": "sonde_rhi_max"}),
        on=["station", "valid_time", "level_hpa"],
        how="left",
    )
    mf["year"] = mf["valid_time"].dt.year
    mf["init_year"] = mf["init_time"].dt.year
    mf["season"] = mf["valid_time"].dt.month.map(
        {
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
    )
    return mf.sort_values(["station", "init_time", "lead_h", "level_hpa"]).reset_index(drop=True)


# ============================================================================================ the ladder
def _xy(df: pd.DataFrame, cols: list[str], event: str):
    ok = df[cols].notna().all(axis=1) & df[event].notna()
    return df.loc[ok, cols], df.loc[ok, event].to_numpy(float)


def _group(df: pd.DataFrame) -> np.ndarray:
    return df["level_hpa"].map({300: 0, 250: 1, 200: 2}).to_numpy()


def train_rows(cases: pd.DataFrame, mask: np.ndarray, pooling: str) -> pd.DataFrame:
    d = cases[mask]
    return d if pooling == "all5" else d[d["station"] == C.MADRID]


def fit_level(level: str, params: dict, tr: pd.DataFrame, event: str, val: pd.DataFrame | None = None):
    """Fit one learned level; returns (model, info). With ``val`` (L3) the epochs are early-stopped."""
    cols = C.FEATURE_SETS[params["features"]] if level != "DL" else C.DL_COLS
    X, y = _xy(tr, cols, event)
    if level in ("L1", "DL"):
        return Logistic(l2=params["l2"]).fit(X, y), {}
    if level == "L2":
        return C.fit_hgb(X.to_numpy(float), y, params["max_iter"], params["max_depth"]), {}
    if level == "L3":
        net = C.ClassifierNet(hidden=params["hidden"], wd=params["wd"])
        g = _group(tr.loc[X.index])
        if val is not None:
            Xv, yv = _xy(val, cols, event)
            net.fit(X.to_numpy(float), g, y, Xv.to_numpy(float), _group(val.loc[Xv.index]), yv, n_groups=3)
        else:
            net.fit(X.to_numpy(float), g, y, epochs=params["epochs"], n_groups=3)
        return net, {"epochs": net.epochs_}
    raise ValueError(level)


def predict_level(level: str, model, params: dict, df: pd.DataFrame, per_seed: bool = False) -> np.ndarray:
    cols = C.FEATURE_SETS[params["features"]] if level != "DL" else C.DL_COLS
    X = df[cols]
    ok = X.notna().all(axis=1).to_numpy()
    out = np.full(len(df), np.nan) if not per_seed else np.full((len(model.nets), len(df)), np.nan)
    if not ok.any():
        return out
    Xo = X[ok]
    if level in ("L1", "DL"):
        out[ok] = model.predict_proba(Xo)
    elif level == "L2":
        out[ok] = model.predict_proba(Xo.to_numpy(float))[:, 1]
    elif level == "L3":
        p = model.predict_proba(Xo.to_numpy(float), _group(df[ok]), per_seed=per_seed)
        if per_seed:
            out[:, ok] = p
        else:
            out[ok] = p
    return out


def _brier(p, y) -> float:
    ok = np.isfinite(p) & np.isfinite(y)
    return float(np.mean((p[ok] - y[ok]) ** 2)) if ok.any() else np.nan


def grid_for(level: str, fixed: dict | None, grids: dict | None = None) -> list[dict]:
    """Candidate parameter sets. ``fixed`` (from the freeze) pins features and pooling; ``grids`` (the
    frozen grids, in the test) replaces the grids of this code (development)."""
    g = json.loads(json.dumps(grids if grids is not None else current_grids()))
    l2s, hgb, net = g["L1/DL l2"], g["L2"], g["L3"]
    feats = [fixed["features"]] if fixed else list(C.FEATURE_SETS)
    pools = [fixed["pooling"]] if fixed else ["madrid", "all5"]
    out = []
    for fe in feats:
        for po in pools:
            if level in ("L1",):
                out += [{"features": fe, "pooling": po, "l2": l2} for l2 in l2s]
            elif level == "L2":
                out += [
                    {"features": fe, "pooling": po, "max_depth": d, "max_iter": n}
                    for d in hgb["max_depth"]
                    for n in hgb["max_iter"]
                ]
            elif level == "L3":
                out += [
                    {"features": fe, "pooling": po, "hidden": h, "wd": w}
                    for h in net["hidden"]
                    for w in net["wd"]
                ]
    if level == "DL":
        pools = [fixed["pooling"]] if fixed else ["madrid", "all5"]
        out = [{"features": "dl", "pooling": po, "l2": l2} for po in pools for l2 in l2s]
    return out


def select_level(
    level: str,
    cases: pd.DataFrame,
    tr_mask,
    val_mask,
    event: str,
    fixed: dict | None,
    tag: str,
    records: list,
    grids: dict | None = None,
) -> dict:
    """Grid search on the validation rows (Madrid); returns the best params (with epochs for L3)."""
    val = cases[val_mask & (cases["station"] == C.MADRID).to_numpy()]
    yv = val[event].to_numpy(float)
    best, best_bs = None, np.inf
    warm: dict = {}
    for params in grid_for(level, fixed, grids):
        tr = train_rows(cases, tr_mask, params["pooling"])
        if level == "L2":  # grow one boosted model per (features, pooling, depth): same result, less work
            key = (params["features"], params["pooling"], params["max_depth"])
            X, y = _xy(tr, C.FEATURE_SETS[params["features"]], event)
            if key not in warm:
                warm[key] = C.fit_hgb(
                    X.to_numpy(float), y, params["max_iter"], params["max_depth"], warm_start=True
                )
            else:
                warm[key].set_params(max_iter=int(params["max_iter"]))
                warm[key].fit(X.to_numpy(float), y.astype(int))
            model, info = warm[key], {}
        else:
            model, info = fit_level(level, params, tr, event, val=val if level == "L3" else None)
        p = predict_level(level, model, params, val)
        bs = _brier(p, yv)
        rec = {
            "split": tag,
            "event": event,
            "level": level,
            **{k: str(v) for k, v in params.items()},
            "val_brier": bs,
            "n_train": int(tr[event].notna().sum()),
            "n_val": int(np.isfinite(yv).sum()),
        }
        if info:
            rec["epochs"] = str(info["epochs"])
        records.append(rec)
        if bs < best_bs - 1e-12:
            best, best_bs = {**params, **info}, bs
    log.info("%s %s %s: best %s (validation Brier %.4f)", tag, event, level, best, best_bs)
    return best


def run_split(
    cases: pd.DataFrame,
    obs: pd.DataFrame,
    mem: pd.DataFrame,
    tr_years,
    val_year: int,
    pred_years,
    event: str,
    fixed: dict | None,
    tag: str,
    records: list,
    levels=("L1", "L2", "L3", "DL"),
    refit: bool = True,
    grids: dict | None = None,
) -> tuple[pd.DataFrame, dict]:
    """One walk-forward fold. Cases are assigned to years by their **issue** year (00 UTC run + 6 h);
    a case is used for fitting only if its valid time (its label) is before 1 January of the year it is
    fitted for, so every label used is older than every issue time it serves:

    * selection: train = valid time < 1 Jan of ``val_year``; validation = issued in ``val_year`` and valid
      before 1 Jan of the next year;
    * refit (``refit``): valid time < 1 Jan of the predicted year (train + validation, earlier test years
      included: walk-forward on past data);
    * prediction: Madrid cases issued in ``pred_years``.
    Returns (predictions, chosen params)."""
    iy = C.issue_time(cases["init_time"]).dt.year.to_numpy()
    vt = pd.to_datetime(cases["valid_time"], utc=True)

    def before(year: int) -> np.ndarray:
        return (vt < pd.Timestamp(f"{year}-01-01", tz="UTC")).to_numpy()

    first_pred = min(pred_years)
    tr_mask = before(val_year) & np.isin(cases["year"].to_numpy(), list(tr_years))
    val_mask = (iy == val_year) & before(val_year + 1)
    fit_mask = before(first_pred) if refit else tr_mask
    pm = np.isin(iy, list(pred_years)) & (cases["station"] == C.MADRID).to_numpy()
    pred = cases[pm].copy()
    chosen = {}
    for lv in levels:
        params = select_level(lv, cases, tr_mask, val_mask, event, (fixed or {}).get(lv), tag, records, grids)
        chosen[lv] = params
        tr = train_rows(cases, fit_mask, params["pooling"])
        if lv == "L3":
            model, _ = fit_level(lv, params, tr, event)
            pred[lv] = predict_level(lv, model, params, pred)
            pred[[f"L3_seed{i}" for i in range(len(model.nets))]] = predict_level(
                lv, model, params, pred, per_seed=True
            ).T
        else:
            model, _ = fit_level(lv, params, tr, event)
            pred[lv] = predict_level(lv, model, params, pred)
    if all(k in pred for k in ("L1", "L2", "L3")):
        pred["L4"] = pred[["L1", "L2", "L3"]].mean(axis=1)
    # simple levels and references (Madrid only)
    mad_fit = cases[fit_mask & (cases["station"] == C.MADRID).to_numpy()]
    thr = {"ISSR": 1.0, "ISSR090": 0.90, "ISSR095": 0.95, "ISSR105": 1.05, "PC": 1.0}[event]
    fcol = {
        "ISSR": "f_rhi_ge100",
        "ISSR090": "f_rhi_ge090",
        "ISSR095": "f_rhi_ge095",
        "ISSR105": "f_rhi_ge105",
        "PC": f"f_pc_eta{int(C.ETA_PC * 100):02d}",
    }[event]
    pred["E0"] = pred[fcol].astype(float)
    tau = C.d_threshold(mad_fit["ctrl_rhi"], mad_fit[event])
    pred["D"] = (pred["ctrl_rhi"] >= tau + (thr - 1.0)).astype(float).where(pred["ctrl_rhi"].notna())
    chosen["D"] = {"tau": tau}
    if event != "PC":
        mm_fit = C.member_matrix(mem, mad_fit)
        mm_pred = C.member_matrix(mem, pred)
        q = C.QuantileMap().fit(
            {L: mm_fit[(mad_fit["level_hpa"] == L).to_numpy()] for L in C.LEVELS},
            {L: mad_fit.loc[mad_fit["level_hpa"] == L, "sonde_rhi_max"].to_numpy() for L in C.LEVELS},
        )
        pq_ = np.full(len(pred), np.nan)
        for L in C.LEVELS:
            r = (pred["level_hpa"] == L).to_numpy()
            pq_[r] = q.prob(L, mm_pred[r], thr)
        pred["Q"] = pq_
    pred["C"] = C.climatology_wf(obs, pred, event)
    pred["P"] = C.persistence_wf(obs, pred, event)
    pred["event"] = event
    return pred, chosen


# ======================================================================================== verification
def score_table(
    pred: pd.DataFrame, systems: list[str], event: str, subset: str, block_days: int
) -> tuple[list, list]:
    """Brier/BSS with block-bootstrap intervals for ``systems`` on the rows where all are finite."""
    y = pred[event].to_numpy(float)
    ok = np.isfinite(y)
    for s in systems + ["C", "P"]:
        ok &= np.isfinite(pred[s].to_numpy(float))
    d = pred[ok]
    yy = d[event].to_numpy(float)
    blocks = V.date_blocks(d["init_time"], block_days)
    n_ev, n_bl = int(yy.sum()), len(np.unique(blocks))
    reportable = n_ev >= MIN_EVENTS and n_bl >= MIN_BLOCKS
    ps = {s: d[s].to_numpy(float) for s in dict.fromkeys(systems + ["C", "P"])}
    rows, pairs_out = [], []
    if len(d) == 0:
        return rows, pairs_out
    best_ref = "C" if V.brier(ps["C"], yy) <= V.brier(ps["P"], yy) else "P"
    pairs = [(s, r) for s in systems for r in ("C", "P") if s not in ("C", "P")]
    bc = V.bootstrap_brier(ps, yy, blocks, p_ref=ps["C"], n_boot=N_BOOT, seed=SEED, pairs=pairs)
    bp = V.bootstrap_brier(ps, yy, blocks, p_ref=ps["P"], n_boot=N_BOOT, seed=SEED)
    bb = bp if best_ref == "P" else bc
    for s in ps:
        rows.append(
            {
                "event": event,
                "subset": subset,
                "system": s,
                "n": len(d),
                "events": n_ev,
                "base_rate": yy.mean(),
                "n_blocks": n_bl,
                "reportable": reportable,
                "brier": bc["ci"][s]["bs"],
                "brier_lo": bc["ci"][s]["bs_lo"],
                "brier_hi": bc["ci"][s]["bs_hi"],
                "bss_C": bc["ci"][s]["bss"],
                "bss_C_lo": bc["ci"][s]["bss_lo"],
                "bss_C_hi": bc["ci"][s]["bss_hi"],
                "bss_P": bp["ci"][s]["bss"],
                "bss_P_lo": bp["ci"][s]["bss_lo"],
                "bss_P_hi": bp["ci"][s]["bss_hi"],
                "best_ref": best_ref,
                "bss_best": bb["ci"][s]["bss"],
                "bss_best_lo": bb["ci"][s]["bss_lo"],
                "bss_best_hi": bb["ci"][s]["bss_hi"],
                "auc": V.roc_auc(ps[s], yy) if 0 < n_ev < len(yy) else np.nan,
            }
        )
    for k, v in bc["diff"].items():
        a, b = k.split("-")
        dm = diebold_mariano((ps[a] - yy) ** 2, (ps[b] - yy) ** 2, d["init_time"].dt.tz_localize(None))
        pairs_out.append(
            {
                "event": event,
                "subset": subset,
                "a": a,
                "b": b,
                "n": len(d),
                "events": n_ev,
                "n_blocks": n_bl,
                "reportable": reportable,
                "d_brier": v["dbs"],
                "d_lo": v["dbs_lo"],
                "d_hi": v["dbs_hi"],
                "frac_a_better": v["frac_a_better"],
                "p_boot": float(V.bootstrap_pvalue(v["frac_a_better"], N_BOOT)),
                "dm_stat": dm["dm_stat"],
                "dm_p": dm["dm_p"],
            }
        )
    return rows, pairs_out


def paired(pred: pd.DataFrame, a: str, b: str, event: str, subset: str, block_days: int) -> dict:
    y = pred[event].to_numpy(float)
    ok = np.isfinite(y) & np.isfinite(pred[a].to_numpy(float)) & np.isfinite(pred[b].to_numpy(float))
    d = pred[ok]
    yy = d[event].to_numpy(float)
    blocks = V.date_blocks(d["init_time"], block_days)
    r = V.bootstrap_brier(
        {a: d[a].to_numpy(float), b: d[b].to_numpy(float)},
        yy,
        blocks,
        n_boot=N_BOOT,
        seed=SEED,
        pairs=[(a, b)],
    )["diff"][f"{a}-{b}"]
    dm = diebold_mariano(
        (d[a].to_numpy(float) - yy) ** 2,
        (d[b].to_numpy(float) - yy) ** 2,
        d["init_time"].dt.tz_localize(None),
    )
    n_ev, n_bl = int(yy.sum()), len(np.unique(blocks))
    return {
        "event": event,
        "subset": subset,
        "a": a,
        "b": b,
        "n": len(d),
        "events": n_ev,
        "n_blocks": n_bl,
        "reportable": n_ev >= MIN_EVENTS and n_bl >= MIN_BLOCKS,
        "d_brier": r["dbs"],
        "d_lo": r["dbs_lo"],
        "d_hi": r["dbs_hi"],
        "frac_a_better": r["frac_a_better"],
        "p_boot": float(V.bootstrap_pvalue(r["frac_a_better"], N_BOOT)),
        "dm_stat": dm["dm_stat"],
        "dm_p": dm["dm_p"],
    }


def acf_block_rule(pred: pd.DataFrame, a: str, b: str, event: str) -> dict:
    """Autocorrelation of the per-init Brier difference (development); 14-day blocks if the lag-9-day
    autocorrelation exceeds 2/sqrt(n), else 7 (plan section 7)."""
    y = pred[event].to_numpy(float)
    d = (
        pd.Series((pred[a] - y) ** 2 - (pred[b] - y) ** 2)
        .groupby(pred["init_time"].to_numpy())
        .mean()
        .dropna()
    )
    x = d - d.mean()
    days = ((d.index - d.index[0]) / pd.Timedelta(days=1)).astype(int)
    full = pd.Series(np.nan, index=range(days.max() + 1))
    full[days] = x.to_numpy()
    out = {"n_inits": len(d)}
    for lag in (3, 6, 9, 12):
        pr = (full.shift(lag) * full).dropna()
        out[f"acf_{lag}d"] = float(pr.mean() / np.mean(x**2)) if len(pr) else np.nan
    out["threshold"] = 2 / np.sqrt(len(d))
    out["block_days"] = 14 if out["acf_9d"] > out["threshold"] else 7
    return out


# =========================================================================================== stages
def counts_table(ev: pd.DataFrame, final: bool) -> pd.DataFrame:
    e = ev.copy()
    e["year"] = pd.to_datetime(e["valid_time"], utc=True).dt.year
    e["hour"] = pd.to_datetime(e["valid_time"], utc=True).dt.hour
    g = e.groupby(["station", "year", "hour", "level_hpa"])
    out = pd.DataFrame(
        {
            "soundings": g.size(),
            "with_t": g["n_t"].apply(lambda x: int((x > 0).sum())),
            "with_humidity": g["n_h"].apply(lambda x: int((x > 0).sum())),
            "levels_in_window_mean": g["n_t"].mean(),
        }
    )
    for ev_name in C.EVENTS:
        out[f"n_{ev_name}"] = g[ev_name].sum(min_count=1)
    out = out.reset_index()
    if not final:
        test = out["year"] >= C.TEST_START.year
        out.loc[test, ["with_humidity"] + [f"n_{x}" for x in C.EVENTS]] = np.nan  # closed
    return out


def humidity_bias(cases: pd.DataFrame, mem: pd.DataFrame, summ: pd.DataFrame) -> pd.DataFrame:
    """GEFS vs sonde humidity at the standard levels, development years only (plan section 6, first step)."""
    d = cases[(cases["valid_time"] < C.TEST_START) & cases["rhi_std"].notna()]
    rows = []
    for (st, L), g in d.groupby(["station", "level_hpa"]):
        mm = C.member_matrix(mem, g)
        rows.append(
            {
                "station": st,
                "level_hpa": L,
                "n": len(g),
                "sonde_rhi_mean": g["rhi_std"].mean(),
                "gefs_rhi_mean": g["rhi_mean"].mean(),
                "bias_mean": (g["rhi_mean"] - g["rhi_std"]).mean(),
                "bias_median": (g["rhi_mean"] - g["rhi_std"]).median(),
                "corr": np.corrcoef(g["rhi_mean"], g["rhi_std"])[0, 1],
                "sonde_f_ge100_std": (g["rhi_std"] >= 1).mean(),
                "sonde_f_ge100_window": g["ISSR"].mean(),
                "gefs_member_f_ge100": np.nanmean(mm >= 1),
                "gefs_ctrl_f_ge100": (g["ctrl_rhi"] >= 1).mean(),
                "gefs_member_p99": np.nanquantile(mm, 0.99),
                "gefs_member_p999": np.nanquantile(mm, 0.999),
                "gefs_member_max": np.nanmax(mm),
                "sonde_p99": g["rhi_std"].quantile(0.99),
                "sonde_max": g["rhi_std"].max(),
                "sonde_t_mean_c": g["sonde_t_c"].mean(),
            }
        )
    return pd.DataFrame(rows)


def humidity_hist(cases: pd.DataFrame, mem: pd.DataFrame) -> pd.DataFrame:
    """Histogram data of RHi (development years, Madrid): sonde at the standard level, sonde window maximum,
    GEFS members and control, all on the same cases."""
    d = cases[
        (cases["valid_time"] < C.TEST_START) & (cases["station"] == C.MADRID) & cases["rhi_std"].notna()
    ]
    edges = np.round(np.arange(0.0, 1.651, 0.05), 2)
    rows = []
    for L, g in d.groupby("level_hpa"):
        mm = C.member_matrix(mem, g).ravel()
        cnt = {
            k: np.histogram(np.clip(np.asarray(v, float)[np.isfinite(v)], 0, 1.6499), edges)[0]
            for k, v in (
                ("sonde_std", g["rhi_std"]),
                ("sonde_window_max", g["sonde_rhi_max"]),
                ("gefs_members", mm),
                ("gefs_ctrl", g["ctrl_rhi"]),
            )
        }
        for i in range(len(edges) - 1):
            rows.append(
                {
                    "level_hpa": int(L),
                    "bin_lo": edges[i],
                    "bin_hi": edges[i + 1],
                    **{k: int(v[i]) for k, v in cnt.items()},
                }
            )
    return pd.DataFrame(rows)


def rh_field_check(mem: pd.DataFrame) -> pd.DataFrame:
    """GEFS ``RH`` field vs RHi from SPFH (Murphy and Koop 2005) where T < -20 C, over the members at the
    five station cells, all years 2020-2026 (forecasts only, no labels), in two bands of the RH field:
    5-95 % and >= 95 %. The upper band is where supersaturation can show but is mostly sub-saturated;
    ``f_rhi_gt_100`` is the fraction of its values with RHi > 100 %."""
    m = mem[(mem["t"] < 253.15) & (mem["rh"] > 5)]
    rows = []
    for band, mb in (("5-95", m[m["rh"] < 95]), (">=95", m[m["rh"] >= 95])):
        for L, g in mb.groupby("level_hpa"):
            dd = np.abs(g["rh"] / 100 - g["rhi"])
            rows.append(
                {
                    "rh_band": band,
                    "level_hpa": int(L),
                    "n": len(g),
                    "median_abs_rh_minus_rhi": float(dd.median()),
                    "p95_abs": float(dd.quantile(0.95)),
                    "gefs_rh_max": float(g["rh"].max()),
                    "rhi_max": float(g["rhi"].max()),
                    "f_rhi_gt_100": float((g["rhi"] > 1).mean()),
                }
            )
    return pd.DataFrame(rows)


def canaries(pred: pd.DataFrame, obs: pd.DataFrame, event: str) -> pd.DataFrame:
    """Development canaries: the L1 validation forecasts scored against corrupted truths."""
    rng = np.random.default_rng(SEED)
    o = obs[obs["station"] == C.MADRID].set_index(["valid_time", "level_hpa"])[event]
    o = o[~o.index.duplicated()]
    vt, lv = pred["valid_time"], pred["level_hpa"].astype(int)
    truths = {
        "real": pred[event].to_numpy(float),
        "shuffled": rng.permutation(pred[event].to_numpy(float)),
        "year_before": o.reindex(pd.MultiIndex.from_arrays([vt - pd.Timedelta(days=364), lv])).to_numpy(),
        "shift_12h": o.reindex(pd.MultiIndex.from_arrays([vt + pd.Timedelta(hours=12), lv])).to_numpy(),
        "shift_level": o.reindex(
            pd.MultiIndex.from_arrays([vt, lv.map({300: 250, 250: 200, 200: 250})])
        ).to_numpy(),
    }
    rows = []
    for k, y in truths.items():
        ok = np.isfinite(y) & np.isfinite(pred["L1"]) & np.isfinite(pred["C"])
        rows.append(
            {
                "canary": k,
                "n": int(ok.sum()),
                "events": int(np.nansum(y[ok])),
                "brier_L1": V.brier(pred["L1"][ok], y[ok]),
                "brier_C": V.brier(pred["C"][ok], y[ok]),
                "bss_L1_vs_C": V.bss(pred["L1"][ok], y[ok], pred["C"][ok]),
                "auc_L1": V.roc_auc(pred["L1"][ok], y[ok]),
            }
        )
    return pd.DataFrame(rows)


def delivered_rule(pred: pd.DataFrame, event: str, block_days: int) -> tuple[str, pd.DataFrame]:
    """The simplest of L1..L4 whose validation Brier is not significantly worse (95 % paired interval)
    than the best one's."""
    y = pred[event].to_numpy(float)
    bs = {lv: _brier(pred[lv].to_numpy(float), y) for lv in SIMPLER}
    best = min(bs, key=bs.get)
    rows = []
    chosen = None
    for lv in SIMPLER:
        r = (
            paired(pred, lv, best, event, "dev_val_2022", block_days)
            if lv != best
            else {"a": lv, "b": best, "d_brier": 0.0, "d_lo": 0.0, "d_hi": 0.0}
        )
        r["val_brier"] = bs[lv]
        rows.append(r)
        if chosen is None and (lv == best or r["d_lo"] <= 0):
            chosen = lv
    return chosen, pd.DataFrame(rows)


def stage_dev(cases, obs, mem, summ, ev, levs) -> dict:
    t0 = time.time()
    records: list = []
    dev_cases = cases[cases["year"] <= DEV_VAL_YEAR]
    pred, chosen = run_split(
        dev_cases,
        obs,
        mem,
        tr_years=range(2020, DEV_TRAIN_END + 1),
        val_year=DEV_VAL_YEAR,
        pred_years=[DEV_VAL_YEAR],
        event="ISSR",
        fixed=None,
        tag="dev",
        records=records,
        refit=False,
    )
    exp = pd.DataFrame(records)
    block = acf_block_rule(pred.dropna(subset=["ISSR", "L1", "C"]), "L1", "C", "ISSR")
    val = pred.dropna(subset=["ISSR"])
    delivered, deliv_tab = delivered_rule(val, "ISSR", block["block_days"])
    rows, pairs_ = score_table(
        val, ["E0", "D", "Q", "DL", "L1", "L2", "L3", "L4"], "ISSR", "dev_val_2022", block["block_days"]
    )
    dev_scores = pd.DataFrame(rows)
    can = canaries(val, obs, "ISSR")
    seeds = [c for c in val if c.startswith("L3_seed")]
    seed_bs = [_brier(val[c].to_numpy(float), val["ISSR"].to_numpy(float)) for c in seeds]
    frozen = {
        "frozen_at_utc": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
        "protocol": "phase6-plan.md + amendment 2026-12-01; development train 2020-10..2021-12, "
        "validation 2022",
        "primary": {
            "event": "ISSR (RHi >= 1.00, any sonde level within L +- 25 hPa)",
            "station": C.MADRID,
            "levels_hpa": list(C.LEVELS),
            "leads_h": list(C.LEADS),
            "test_years": list(TEST_YEARS),
            "system": "L1",
            "references": ["C", "P"],
            "success": "L1-C and L1-P 95% intervals < 0 and BSS(L1 vs better of C,P) >= 0.05",
        },
        "humidity": {
            "truth": "dewpoint depression, dewpoint over liquid water (WMO convention, assumed); "
            "RHi = e_w(Td)/e_i(T), Murphy and Koop 2005",
            "window_hpa": C.WINDOW_HPA,
            "eta_pc": C.ETA_PC,
        },
        "levels": {
            lv: {k: v for k, v in chosen[lv].items() if k in ("features", "pooling")}
            for lv in ("L1", "L2", "L3", "DL")
        },
        "dev_hyperparameters": {
            lv: {
                k: (v if not isinstance(v, (np.floating, np.integer)) else v.item())
                for k, v in chosen[lv].items()
            }
            for lv in chosen
        },
        "grids": current_grids(),
        "test_hyperparameters": "re-selected per test year on train < Y-1 / validation Y-1 with the grids "
        "above, "
        "features and pooling fixed as frozen; refit on all years < Y",
        "L4": "simple mean of L1, L2, L3 (validation years too short to fit weights without re-using them)",
        "D": "control-member RHi threshold minimising the training Brier, grid 0.60..1.08",
        "Q": "per-level quantile mapping of member RHi onto sonde window-max RHi, Madrid training years",
        "block_days": block["block_days"],
        "block_rule": block,
        "delivered_level": delivered,
        "delivered_rule": "simplest of L1<L2<L3<L4 whose 2022 Brier is not significantly worse than the best "
        "(paired 95% block-bootstrap interval includes 0)",
        "n_boot": N_BOOT,
        "seed": SEED,
        "reportable": f">= {MIN_EVENTS} events and >= {MIN_BLOCKS} blocks",
        "l3_seed_brier_2022": seed_bs,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    exp.to_csv(OUT / "experiments.csv", index=False)
    dev_scores.to_csv(OUT / "dev_metrics.csv", index=False)
    pd.DataFrame(pairs_).to_csv(OUT / "dev_paired_differences.csv", index=False)
    deliv_tab.to_csv(OUT / "dev_delivered_rule.csv", index=False)
    can.to_csv(OUT / "canaries.csv", index=False)
    if FROZEN.is_file():
        old = json.loads(FROZEN.read_text())
        same, dev_only = compare_freeze(old, frozen)
        chk = {
            "checked_utc": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
            "consumed_fields": list(CONSUMED_FIELDS),
            "matches_frozen": all(same.values()),
            "code_sha256": code_hashes(),
            "same": same,
            "dev_only_differences": dev_only,
            "rerun": frozen,
        }
        (OUT / "dev_rerun_check.json").write_text(json.dumps(chk, indent=1, default=str))
        log.warning(
            "frozen_choices.json exists (frozen %s): NOT overwritten; rerun matches it: %s",
            old.get("frozen_at_utc"),
            same,
        )
    else:
        frozen["code_sha256"] = code_hashes()
        FROZEN.write_text(json.dumps(frozen, indent=1, default=str))
    log.info(
        "development done in %.0f s; delivered level %s; block %d d",
        time.time() - t0,
        delivered,
        block["block_days"],
    )
    return frozen


FROZEN_KEYS = (
    "frozen_at_utc",
    "primary",
    "levels",
    "dev_hyperparameters",
    "block_days",
    "delivered_level",
    "code_sha256",
)
CODE_FILES = (
    "awr/contrails.py",
    "scripts/phase6_contrails.py",
    "awr/physics/contrails.py",
    "awr/upper/derive.py",
    "awr/verify.py",
    "awr/postprocess/logistic.py",
    "awr/postprocess/evaluation.py",
)
OPENED = OUT / "test_opened.json"


def code_hashes() -> dict:
    return {f: sha256(REPO / f) for f in CODE_FILES}


def check_freeze(path: Path = FROZEN, opened: Path = OPENED, allow_reopen: bool = False) -> tuple[dict, str]:
    """Validate the freeze BEFORE any test label is read: it exists, has every key, the code that will run
    is the code it records (sha256), and the test has not been opened already under this freeze."""
    if not path.is_file():
        raise SystemExit(f"--final needs {path.name} (run the development stage and --refreeze first)")
    frozen = json.loads(path.read_text())
    missing = [k for k in FROZEN_KEYS if k not in frozen]
    if missing:
        raise SystemExit(f"{path.name} lacks {missing}: re-freeze with --refreeze")
    changed = [f for f, h in code_hashes().items() if frozen["code_sha256"].get(f) != h]
    if changed:
        raise SystemExit(f"code changed since the freeze: {changed}")
    fhash = sha256(path)
    if (
        not allow_reopen
        and opened.is_file()
        and any(o["frozen_sha256"] == fhash for o in json.loads(opened.read_text()))
    ):
        raise SystemExit("the test was already opened under this freeze")
    return frozen, fhash


def register_opening(fhash: str, note: str, kind: str = "opening") -> None:
    """Log every access to the test labels: ``opening`` (fit and score), ``rescore`` (tables from the saved
    predictions, which hold the labels) or ``reference-rescore`` (a reference recomputed from the raw
    soundings, the delivered models untouched)."""
    runs = json.loads(OPENED.read_text()) if OPENED.is_file() else []
    runs.append(
        {
            "opened_utc": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
            "kind": kind,
            "frozen_sha256": fhash,
            "code_sha256": code_hashes(),
            "note": note,
        }
    )
    OPENED.write_text(json.dumps(runs, indent=1))


# Fields of the freeze that the test procedure consumes (stage_final / run_split): the level set with its
# features and pooling, the grids it re-selects from each walk-forward year, the L1/L2/DL/D hyper-parameters,
# the delivered level and the bootstrap block length. A rerun may re-freeze only if all of these are equal.
CONSUMED_FIELDS = (
    "levels",
    "grids",
    "dev_hyperparameters.L1",
    "dev_hyperparameters.L2",
    "dev_hyperparameters.DL",
    "dev_hyperparameters.D",
    "delivered_level",
    "block_days",
)
_BOOKKEEPING = {
    "frozen_at_utc",
    "code_sha256",
    "refrozen_at_utc",
    "previous_freeze_sha256",
    "previous_frozen_at_utc",
    "refreeze_reason",
    "dev_rerun_check",
    "dev_only_differences",
    "consumed_fields",
    "dev_rerun_checked_utc",
}


def _flat(d: dict) -> dict:
    """Top-level fields, with dev_hyperparameters split per level (JSON-normalised)."""
    d = json.loads(json.dumps(d, default=str))
    out = {k: v for k, v in d.items() if k != "dev_hyperparameters" and k not in _BOOKKEEPING}
    out.update({f"dev_hyperparameters.{k}": v for k, v in d.get("dev_hyperparameters", {}).items()})
    return out


def compare_freeze(old: dict, rerun: dict) -> tuple[dict, dict]:
    """(consumed field -> equal?, {other differing field: {"frozen": .., "rerun": ..}})."""
    fo, fr = _flat(old), _flat(rerun)
    same = {f: fo.get(f) == fr.get(f) for f in CONSUMED_FIELDS}
    other = sorted((set(fo) | set(fr)) - set(CONSUMED_FIELDS))
    dev_only = {f: {"frozen": fo.get(f), "rerun": fr.get(f)} for f in other if fo.get(f) != fr.get(f)}
    return same, dev_only


def refrozen(old: dict, rerun: dict, reason: str, previous_sha256: str) -> dict:
    """The new freeze: the SAME choices as ``old``; refuses (SystemExit) if a consumed field differs in the
    development rerun; any other difference is recorded under ``dev_only_differences``."""
    same, dev_only = compare_freeze(old, rerun)
    bad = [f for f, ok in same.items() if not ok]
    if bad:
        raise SystemExit(f"the development rerun changed choices the test consumes {bad}: stop and report")
    new = dict(old)
    new.update(
        {
            "refrozen_at_utc": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
            "previous_freeze_sha256": previous_sha256,
            "previous_frozen_at_utc": old.get("refrozen_at_utc", old["frozen_at_utc"]),
            "refreeze_reason": reason,
            "consumed_fields": list(CONSUMED_FIELDS),
            "dev_only_differences": dev_only,
            "code_sha256": code_hashes(),
        }
    )
    return new


def rerun_code_matches(chk: dict, current: dict) -> None:
    """The rerun evidence must come from the code that is being frozen (same sha256 of every file)."""
    if chk.get("code_sha256") != current:
        raise SystemExit("dev_rerun_check.json was produced by other code: rerun the development stage")


def refreeze(reason: str) -> None:
    """Freeze again with the SAME choices after a development rerun (dev_rerun_check.json)."""
    old = json.loads(FROZEN.read_text())
    chk = json.loads((OUT / "dev_rerun_check.json").read_text())
    rerun_code_matches(chk, code_hashes())
    new = refrozen(old, chk["rerun"], reason, sha256(FROZEN))
    new["dev_rerun_checked_utc"] = chk["checked_utc"]
    FROZEN.write_text(json.dumps(new, indent=1, default=str))
    log.info(
        "re-frozen: %s; development-only differences: %s", sha256(FROZEN), list(new["dev_only_differences"])
    )


def stage_final(cases, obs, mem, frozen: dict, fhash: str, tables_only: bool = False, alt=None) -> None:
    block = int(frozen["block_days"])
    if tables_only:  # re-score saved test predictions (no refit)
        write_test_tables(pd.read_parquet(OUT / "predictions.parquet"), frozen, fhash, block, alt=alt)
        return
    fixed = frozen["levels"]
    grids = frozen["grids"]  # the test searches the FROZEN grids
    if json.loads(json.dumps(grids)) != json.loads(json.dumps(current_grids())):
        raise SystemExit("frozen grids differ from the grids of this code")
    records: list = []
    preds = []
    for ev_name in C.EVENTS:
        levels = ("L1", "L2", "L3", "DL") if ev_name == "ISSR" else ("L1",)
        for Y in TEST_YEARS:
            p, ch = run_split(
                cases,
                obs,
                mem,
                tr_years=range(2020, Y - 1),
                val_year=Y - 1,
                pred_years=[Y],
                event=ev_name,
                fixed=fixed,
                tag=f"test{Y}",
                records=records,
                levels=levels,
                grids=grids,
            )
            p["test_year"] = Y
            preds.append(p)
            log.info("%s %d: %s", ev_name, Y, {k: v for k, v in ch.items()})
    pred = pd.concat(preds, ignore_index=True)
    keep = [
        "init_time",
        "lead_h",
        "valid_time",
        "level_hpa",
        "station",
        "event",
        "test_year",
        "season",
        "sonde_t_c",
        "n_h",
        "sonde_rhi_max",
        *C.EVENTS,
        "E0",
        "D",
        "Q",
        "DL",
        "L1",
        "L2",
        "L3",
        "L4",
        "C",
        "P",
        *[c for c in pred if c.startswith("L3_seed")],
        "rhi_mean",
        "f_rhi_ge100",
    ]
    pred[[c for c in keep if c in pred]].to_parquet(OUT / "predictions.parquet", index=False)
    pd.DataFrame(records).to_csv(OUT / "experiments_test_selection.csv", index=False)
    write_test_tables(pred, frozen, fhash, block, alt=alt)


def rescore_reference(ref: str, frozen: dict, fhash: str) -> None:
    """Recompute reference ``ref`` (only P) for the saved test predictions from the Madrid soundings, with
    the code of this freeze; every other column is kept byte for byte (asserted), nothing is refitted."""
    if ref != "P":
        raise ValueError(ref)
    pred = pd.read_parquet(OUT / "predictions.parquet")
    ev, _ = sonde_inputs(True)
    obs = ev[ev["station"] == C.MADRID].copy()
    obs["valid_time"] = pd.to_datetime(obs["valid_time"], utc=True)
    new = pred.copy()
    for e in C.EVENTS:
        r = (new["event"] == e).to_numpy()
        new.loc[r, "P"] = C.persistence_wf(obs, new[r].reset_index(drop=True), e)
    other = [c for c in pred if c != "P"]
    pd.testing.assert_frame_equal(new[other], pred[other])  # models, labels and C untouched
    (OUT / "predictions_before_P_rescore.parquet").write_bytes((OUT / "predictions.parquet").read_bytes())
    new.to_parquet(OUT / "predictions.parquet", index=False)
    write_test_tables(new, frozen, fhash, int(frozen["block_days"]))  # resolution table kept (L1, C only)


def resolution_table(iss: pd.DataFrame, alt: dict | None) -> pd.DataFrame:
    """Primary sample scored against truths recomputed with every DPDP shifted by +-0.05 C (half the
    reporting resolution): how many ISSR labels flip, and the Brier/BSS of L1 against each truth."""
    rows = []
    if not alt:
        return pd.DataFrame()
    y0 = iss["ISSR"].to_numpy(float)
    for name, ev in alt.items():
        e = ev[ev["station"] == C.MADRID].set_index(["valid_time", "level_hpa"])["ISSR"]
        e = e[~e.index.duplicated()]
        y = e.reindex(
            pd.MultiIndex.from_arrays(
                [pd.to_datetime(iss["valid_time"], utc=True), iss["level_hpa"].astype(int)]
            )
        ).to_numpy()
        ok = np.isfinite(y) & np.isfinite(y0)
        rows.append(
            {
                "truth": name,
                "n": int(ok.sum()),
                "events": int(y[ok].sum()),
                "events_original": int(y0[ok].sum()),
                "flips_0_to_1": int(((y0 == 0) & (y == 1))[ok].sum()),
                "flips_1_to_0": int(((y0 == 1) & (y == 0))[ok].sum()),
                "brier_L1": V.brier(iss["L1"].to_numpy(float)[ok], y[ok]),
                "brier_C": V.brier(iss["C"].to_numpy(float)[ok], y[ok]),
                "bss_L1_vs_C": V.bss(iss["L1"].to_numpy(float)[ok], y[ok], iss["C"].to_numpy(float)[ok]),
            }
        )
    return pd.DataFrame(rows)


def write_test_tables(
    pred: pd.DataFrame, frozen: dict, fhash: str, block: int, alt: dict | None = None
) -> None:
    delivered = frozen["delivered_level"]
    metrics, pairs = [], []
    iss = pred[(pred["event"] == "ISSR") & pred["ISSR"].notna()].copy()
    ladder = ["E0", "D", "Q", "DL", "L1", "L2", "L3", "L4"]
    subsets = {"all": np.ones(len(iss), bool)}
    for L in C.LEVELS:
        subsets[f"level={L}"] = (iss["level_hpa"] == L).to_numpy()
    for ld in C.LEADS:
        subsets[f"lead={ld}"] = (iss["lead_h"] == ld).to_numpy()
    for L in C.LEVELS:
        for ld in C.LEADS:
            subsets[f"level={L},lead={ld}"] = ((iss["level_hpa"] == L) & (iss["lead_h"] == ld)).to_numpy()
    for s in ("DJF", "MAM", "JJA", "SON"):
        subsets[f"season={s}"] = (iss["season"] == s).to_numpy()
    for Y in TEST_YEARS:
        subsets[f"year={Y}"] = (iss["test_year"] == Y).to_numpy()
    tb = pd.cut(iss["sonde_t_c"], [-90, -60, -50, -40, 0], labels=["T<-60", "-60..-50", "-50..-40", "T>-40"])
    for b in tb.cat.categories:
        subsets[f"sonde_T={b}"] = (tb == b).to_numpy()
    for name, m in subsets.items():
        r, p = score_table(iss[m], ladder, "ISSR", name, block)
        metrics += r
        if name == "all":
            pairs += p
    for ev_name in ("ISSR090", "ISSR095", "ISSR105", "PC"):
        d = pred[(pred["event"] == ev_name) & pred[ev_name].notna()]
        r, p = score_table(d, ["E0", "L1"], ev_name, "all", block)
        metrics += r
        pairs += p
    # declared comparisons (secondaries, FDR)
    sec = [("L1", "E0"), ("L1", "DL"), ("L2", "L1"), ("L3", "L1"), ("L4", "L1"), ("L1", "Q"), ("L1", "D")]
    if delivered != "L1":
        sec += [(delivered, "C"), (delivered, "P")]
    for a, b in sec:
        pairs.append(paired(iss, a, b, "ISSR", "all", block))
    for L in C.LEVELS:
        for ld in C.LEADS:
            m = (iss["level_hpa"] == L) & (iss["lead_h"] == ld)
            for b in ("C", "P"):
                pairs.append(paired(iss[m], "L1", b, "ISSR", f"level={L},lead={ld}", block))
    pt = pd.DataFrame(pairs).drop_duplicates(["event", "subset", "a", "b"])
    pt["primary"] = (
        (pt["event"] == "ISSR") & (pt["subset"] == "all") & (pt["a"] == "L1") & pt["b"].isin(["C", "P"])
    )
    sec_mask = ~pt["primary"]
    pt["q_bh"] = np.nan
    pt.loc[sec_mask, "q_bh"] = bh_qvalues(pt.loc[sec_mask, "p_boot"].to_numpy())
    pt["frozen_sha256"] = fhash
    mt = pd.DataFrame(metrics)
    mt["frozen_sha256"] = fhash
    mt.to_csv(OUT / "metrics.csv", index=False)
    pt.to_csv(OUT / "paired_differences.csv", index=False)
    mt[
        mt["subset"].str.startswith("level=") & mt["system"].isin(["C", "P", "E0", "Q", "L1", delivered])
    ].to_csv(OUT / "by_level.csv", index=False)
    # reliability (binned) and CORP
    rel, corp = [], []
    y = iss["ISSR"].to_numpy(float)
    for s in ["C", "P", "E0", "Q", "L1", "L2", "L3", "L4"]:
        p = iss[s].to_numpy(float)
        ok = np.isfinite(p) & np.isfinite(y)
        t = V.reliability_table(p[ok], y[ok])
        t.insert(0, "system", s)
        rel.append(t)
        cr = corp_reliability(p[ok], y[ok], n_points=60)
        cr.insert(0, "system", s)
        corp.append(cr)
        dec = corp_decomposition(p[ok], y[ok])
        corp[-1].attrs = dec
    pd.concat(rel).to_csv(OUT / "reliability.csv", index=False)
    pd.concat(corp).to_csv(OUT / "corp_reliability.csv", index=False)
    dec = pd.DataFrame(
        [
            {
                "system": s,
                **corp_decomposition(
                    iss[s].to_numpy(float)[np.isfinite(iss[s].to_numpy(float))],
                    y[np.isfinite(iss[s].to_numpy(float))],
                ),
            }
            for s in ["C", "P", "E0", "Q", "L1", "L2", "L3", "L4"]
        ]
    )
    dec.to_csv(OUT / "corp_decomposition.csv", index=False)
    # economic value (cost/loss)
    alphas = np.round(np.arange(0.05, 0.96, 0.05), 2)
    ev_rows = []
    for s in ["C", "E0", "Q", "L1", delivered]:
        p = iss[s].to_numpy(float)
        ok = np.isfinite(p)
        t = V.economic_value(p[ok], y[ok], alphas)
        t.insert(0, "system", s)
        ev_rows.append(t)
    pd.concat(ev_rows).drop_duplicates().to_csv(OUT / "economic_value.csv", index=False)
    seeds = [c for c in iss if c.startswith("L3_seed")]
    pd.DataFrame(
        [{"seed": c, "brier": _brier(iss[c].to_numpy(float), y)} for c in seeds]
        + [
            {"seed": "mean of seeds (L3)", "brier": _brier(iss["L3"].to_numpy(float), y)},
            {"seed": "L1", "brier": _brier(iss["L1"].to_numpy(float), y)},
        ]
    ).to_csv(OUT / "seed_spread.csv", index=False)
    if alt:  # needs the shifted raw truths; a re-score from saved predictions keeps the existing table
        resolution_table(iss, alt).to_csv(OUT / "resolution_sensitivity.csv", index=False)
    summary = primary_summary(mt, pt, delivered, fhash, frozen)
    readme_tables(mt, pt, summary)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
    log.info("PRIMARY: %s", summary["verdict"])


def _fmt(v, lo, hi, d=3) -> str:
    return f"{v:+.{d}f} [{lo:+.{d}f}, {hi:+.{d}f}]"


def readme_tables(mt: pd.DataFrame, pt: pd.DataFrame, summary: dict) -> None:
    """Markdown tables quoted by docs/contrails.md (test 2023-2026, Madrid)."""
    lines = [
        "# Phase 6 tables (generated by scripts/phase6_contrails.py --final; do not edit)",
        "",
        f"Freeze: `frozen_choices.json` sha256 `{summary['frozen_sha256'][:16]}`, "
        f"frozen {summary['frozen_at_utc']}.",
        "",
        f"**Primary verdict: {summary['verdict']}.**",
        "",
        "## Ladder, ISSR, all levels and leads",
        "",
        "| System | Brier [95 %] | BSS vs C | BSS vs P | AUC | reportable |",
        "|---|---|---|---|---|---|",
    ]
    a = mt[(mt["event"] == "ISSR") & (mt["subset"] == "all")]
    for _, r in a.iterrows():
        lines.append(
            f"| {r['system']} | {r['brier']:.4f} [{r['brier_lo']:.4f}, {r['brier_hi']:.4f}] | "
            f"{_fmt(r['bss_C'], r['bss_C_lo'], r['bss_C_hi'])} | "
            f"{_fmt(r['bss_P'], r['bss_P_lo'], r['bss_P_hi'])} | "
            f"{r['auc']:.3f} | {r['reportable']} |"
        )
    r0 = a.iloc[0]
    lines += [
        "",
        f"n = {int(r0['n'])} cases, {int(r0['events'])} events (base rate {r0['base_rate']:.3f}), "
        f"{int(r0['n_blocks'])} blocks.",
        "",
        "## Paired Brier differences (negative favours a)",
        "",
        "| Event | Subset | a - b | d [95 %] | p (bootstrap) | DM p | BH q (secondaries) | reportable |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for _, r in pt.iterrows():
        q = "primary" if r["primary"] else f"{r['q_bh']:.3f}"
        lines.append(
            f"| {r['event']} | {r['subset']} | {r['a']} - {r['b']} | "
            f"{_fmt(r['d_brier'], r['d_lo'], r['d_hi'], 4)} | "
            f"{r['p_boot']:.3f} | {r['dm_p']:.3f} | {q} | {r['reportable']} |"
        )
    lines += [
        "",
        "## By subset (L1, BSS vs C and vs P)",
        "",
        "| Event | Subset | n | events | BSS L1 vs C | BSS L1 vs P | AUC | reportable |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for _, r in mt[mt["system"] == "L1"].iterrows():
        rep = r["reportable"]
        bc = _fmt(r["bss_C"], r["bss_C_lo"], r["bss_C_hi"]) if rep else "n/r"
        bp = _fmt(r["bss_P"], r["bss_P_lo"], r["bss_P_hi"]) if rep else "n/r"
        lines.append(
            f"| {r['event']} | {r['subset']} | {int(r['n'])} | {int(r['events'])} | {bc} | {bp} | "
            f"{r['auc']:.3f} | {rep} |"
        )
    (OUT / "readme_tables.md").write_text("\n".join(lines) + "\n")


def primary_summary(mt: pd.DataFrame, pt: pd.DataFrame, delivered: str, fhash: str, frozen: dict) -> dict:
    a = mt[(mt["event"] == "ISSR") & (mt["subset"] == "all")].set_index("system")
    pc = pt[(pt["event"] == "ISSR") & (pt["subset"] == "all") & (pt["a"] == "L1") & (pt["b"] == "C")].iloc[0]
    pp = pt[(pt["event"] == "ISSR") & (pt["subset"] == "all") & (pt["a"] == "L1") & (pt["b"] == "P")].iloc[0]
    l1 = a.loc["L1"]
    beats_c, beats_p = bool(pc["d_hi"] < 0), bool(pp["d_hi"] < 0)
    bss_ok = bool(l1["bss_best"] >= 0.05)
    if beats_c and beats_p and bss_ok:
        verdict = "success: L1 beats C and P with 95 % intervals and BSS >= 0.05 vs the better reference"
    elif beats_c and beats_p:
        verdict = "partial: L1 beats C and P, but BSS vs the better reference is below 0.05"
    elif beats_c:
        verdict = "partial: L1 beats C but not P"
    elif l1["auc"] > a.loc["C", "auc"]:
        verdict = "stop (negative result): L1 does not beat C on the Brier score, though its AUC is higher"
    else:
        verdict = "stop (negative result): L1 does not beat C"
    return {
        "frozen_sha256": fhash,
        "frozen_at_utc": frozen["frozen_at_utc"],
        "n": int(l1["n"]),
        "events": int(l1["events"]),
        "base_rate": float(l1["base_rate"]),
        "n_blocks": int(l1["n_blocks"]),
        "brier": {s: float(a.loc[s, "brier"]) for s in a.index},
        "L1_minus_C": {k: float(pc[k]) for k in ("d_brier", "d_lo", "d_hi", "dm_p")},
        "L1_minus_P": {k: float(pp[k]) for k in ("d_brier", "d_lo", "d_hi", "dm_p")},
        "bss_L1_vs_C": [float(l1["bss_C"]), float(l1["bss_C_lo"]), float(l1["bss_C_hi"])],
        "bss_L1_vs_P": [float(l1["bss_P"]), float(l1["bss_P_lo"]), float(l1["bss_P_hi"])],
        "best_reference": l1["best_ref"],
        "bss_L1_vs_best": [float(l1["bss_best"]), float(l1["bss_best_lo"]), float(l1["bss_best_hi"])],
        "auc_L1": float(l1["auc"]),
        "delivered_level": delivered,
        "bss_delivered_vs_best": [
            float(a.loc[delivered, k]) for k in ("bss_best", "bss_best_lo", "bss_best_hi")
        ],
        "verdict": verdict,
    }


def manifest(final: bool) -> None:
    files = sorted((JOB / "contrail_points").glob("*.parquet")) + sorted(
        (JOB / "contrail_box").glob("*.parquet")
    )
    parts = [C.sonde_part_paths(s) for s in C.STATIONS]
    files += [p["pre"] for p in parts]  # development opens and hashes only the pre-test partitions
    if final:
        files += [p["test"] for p in parts]
        files += [DATA_DIR / "igra" / f"{s[-5:]}_levels.parquet" for s in C.STATIONS]
    files += [DATA_DIR / "igra" / f"{s[-5:]}_soundings.parquet" for s in C.STATIONS]
    man = {
        "generated_utc": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
        "final": final,
        "inputs": {
            str(f.relative_to(DATA_DIR)): {"bytes": f.stat().st_size, "sha256": sha256(f)} for f in files
        },
        "code": {
            p: sha256(REPO / p)
            for p in (
                "awr/contrails.py",
                "scripts/phase6_contrails.py",
                "awr/physics/contrails.py",
                "awr/upper/derive.py",
            )
        },
    }
    (OUT / ("input_manifest_final.json" if final else "input_manifest_dev.json")).write_text(
        json.dumps(man, indent=1)
    )


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--final", action="store_true", help="open the 2023-2026 test (needs the freeze)")
    ap.add_argument(
        "--adsb", action="store_true", help="adsb.lol overlay (3 days, one at a time, parts deleted)"
    )
    ap.add_argument("--figures", action="store_true", help="only redraw the figures")
    ap.add_argument("--tables-only", action="store_true", help="with --final: re-score saved predictions")
    ap.add_argument(
        "--refreeze", metavar="REASON", help="freeze again with the same choices (after a dev rerun)"
    )
    ap.add_argument("--note", default="", help="with --final: note stored in test_opened.json")
    ap.add_argument(
        "--rescore-reference",
        choices=["P"],
        help="with --final: recompute one reference from the soundings, models untouched (logged)",
    )
    ap.add_argument(
        "--partition-sondes",
        action="store_true",
        help="data preparation: split IGRA2 levels at the test start",
    )
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    OUT.mkdir(parents=True, exist_ok=True)
    import phase6_figures as F  # noqa: E402  (scripts/ is on sys.path when run as a script)

    if args.figures:
        F.main()
        return
    if args.refreeze:
        refreeze(args.refreeze)
        return
    if args.partition_sondes:
        for st in C.STATIONS:
            log.info("partitioned %s: %s", st, C.partition_levels(st))
        return
    frozen = fhash = None
    if args.final:  # validated before any test label is read
        rescoring = args.tables_only or bool(args.rescore_reference)
        frozen, fhash = check_freeze(allow_reopen=rescoring)
        if args.tables_only:
            register_opening(fhash, args.note, kind="rescore")
            pred = pd.read_parquet(OUT / "predictions.parquet")
            write_test_tables(pred, frozen, fhash, int(frozen["block_days"]))
            F.main()
            return
        if args.rescore_reference:
            register_opening(fhash, args.note, kind=f"reference-rescore ({args.rescore_reference})")
            rescore_reference(args.rescore_reference, frozen, fhash)
            F.main()
            return
        register_opening(fhash, args.note)
    summ, mem, pts = gefs_inputs()
    log.info("GEFS: %d summary rows, %d member rows", len(summ), len(mem))
    ev, levs = sonde_inputs(args.final)
    cases = case_table(summ, pts, ev)
    obs = ev[ev["station"] == C.MADRID].copy()
    obs["valid_time"] = pd.to_datetime(obs["valid_time"], utc=True)
    import phase6_products as PR  # noqa: E402

    if args.adsb:
        if not (OUT / "case_days.csv").is_file():
            PR.run(cases, summ)
        PR.adsb()
        F.main()
        return
    counts_table(ev, args.final).to_csv(OUT / "sounding_counts.csv", index=False)
    lv = levs[(levs["time"] < C.TEST_START)]
    hc = C.humidity_checks(lv[lv["station"] == C.MADRID])
    hc.to_csv(OUT / "humidity_checks.csv", index=False)
    humidity_bias(cases, mem, summ).to_csv(OUT / "humidity_bias.csv", index=False)
    humidity_hist(cases, mem).to_csv(OUT / "humidity_hist.csv", index=False)
    rh_field_check(mem).to_csv(OUT / "rh_field_check.csv", index=False)
    if args.final:
        alt = {f"dpdp{d:+.2f}": sonde_inputs(True, dpdp_shift=d)[0] for d in (-0.05, 0.05)}
        for a in alt.values():
            a["valid_time"] = pd.to_datetime(a["valid_time"], utc=True)
        stage_final(cases, obs, mem, frozen, fhash, tables_only=args.tables_only, alt=alt)
    else:
        stage_dev(cases, obs, mem, summ, ev, levs)
    PR.run(cases, summ)
    manifest(args.final)
    F.main()
    log.info("peak RSS %.0f MB", resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6)


if __name__ == "__main__":
    main()
