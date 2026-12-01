"""Phase 5: clear-air turbulence by flight level, end to end (plan: phase5-plan.md and its 2026-12-01
amendment).

    ~/.venvs/awr/bin/python scripts/phase5_turbulence.py            # features (cached) + validation stage
    ~/.venvs/awr/bin/python scripts/phase5_turbulence.py --final    # the closed test, once
    ~/.venvs/awr/bin/python scripts/phase5_turbulence.py --figures  # redraw test figures, no new score

What the development stage reads (precisely): the feature cache (forecast values at report positions, no
label), and ``WORK/labels.parquet`` (all labelled in-scope reports, 2023-01..2026-11). Right after loading,
every label with a report time on or after 2025-01-01 is dropped in memory, and every case whose init or
valid time is on or after 2025-01-01 is dropped, before anything is fitted or scored (asserted). The stage
trains on 2023, validates on 2024 and writes every choice to ``results/phase5/frozen_choices.json`` with a
timestamp and the hashes of the code. ``--final`` refuses to run without that file or when the code hashes
differ, refuses a second opening, logs the opening in ``results/phase5/test_opened.json`` before reading any
test label, refits the frozen settings on 2023-2024 and measures the test (2025-01..2026-11) once.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import logging
import os
import platform
import resource
import sys
import textwrap
import time
import warnings
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_v, "1")

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import awr.turbulence as T  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402
from awr.physics import thermo  # noqa: E402
from awr.verify import benjamini_hochberg, bootstrap_pvalue, brier, reliability_table  # noqa: E402

RES = REPO / "results" / "phase5"
IMG = REPO / "docs" / "img"
WORK = DATA_DIR / "phase5"
PIREP_DIR = DATA_DIR / "pirep"
POINTS_DIR = DATA_DIR / "upper" / "icing_cat" / "cat_points"
FROZEN = RES / "frozen_choices.json"
OPENED = RES / "test_opened.json"
CODE_FILES = [REPO / "awr" / "turbulence.py", Path(__file__).resolve()]

# ------------------------------------------------------------------ design constants (fixed before any run)
N_BOOT = 2000
N_BOOT_STRATA = 1000
L2_GRID = (1e-4, 1e-3, 1e-2, 1e-1, 1.0)
GBM_GRID = [{"max_depth": d, "min_samples_leaf": m} for d in (2, 3) for m in (20, 50)]
NET_GRID = [(16,), (32, 16)]
COMPLEXITY_MARGIN = 0.005
SUCCESS_MARGIN = 0.02
G_GRID = tuple(np.round(np.arange(0.03, 0.301, 0.01), 2))  # member thresholds on the EDR-equivalent G
TI1_QUANTILES = (0.5, 0.6, 0.7, 0.8, 0.9)  # E0 threshold candidates (training control TI1)
ROUTE_PODN_TARGET = 0.80
ROUTE_F = 0.5
ROUTE_LEAD = 36
PODN_FIXED = (0.7, 0.8, 0.9)
FREQS = (0.05, 0.1, 0.2, 0.3)
ALPHAS = np.round(np.linspace(0.02, 0.98, 49), 2)
MIN_EVENT_TIMES, MIN_BLOCKS = 20, 30
EVENTS = ("mog", "cat", "noconv", "sev")
EVENT_NAME = {"mog": "TURB_MOG", "cat": "TURB_CAT", "noconv": "TURB_NOCONV", "sev": "TURB_SEV"}
POINT_COLS = ["init_time", "lead_h", "valid_time", "member", "ilat", "ilon", "level_hpa", *T.VARS]
VERDICT_RULE = (
    "stop (negative result) if the 95 % interval of L1 - C or of L1 - D1 is not above 0; else success if "
    "the interval of L1 - DL is also above 0 and L1 - max(C, DL) >= 0.02; else partial success"
)

log = logging.getLogger("phase5")
FIG_CHECKS: dict[str, list[str]] = {}


def setup_logging():
    (DATA_DIR / "logs").mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    log.setLevel(logging.INFO)
    for h in (logging.FileHandler(DATA_DIR / "logs" / "phase5.log"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt)
        log.addHandler(h)


def rss_gb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e9


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def code_sha() -> dict:
    return {p.name: sha(p) for p in CODE_FILES}


# =========================================================================================== 1. features
def load_positions(force: bool = False) -> pd.DataFrame:
    """Positions of every in-scope PIREP row, read from position columns only (cached; no label column of
    any month is opened, so a rebuild cannot read a label before the test gate)."""
    pp = WORK / "positions.parquet"
    if pp.is_file() and not force:
        return pd.read_parquet(pp)
    WORK.mkdir(parents=True, exist_ok=True)
    pos = T.scope_positions(PIREP_DIR)
    pos.to_parquet(pp, index=False)
    return pos


def label_months(final: bool) -> list[str]:
    """Monthly PIREP files whose label columns may be read: development months only without ``--final``."""
    months = sorted(p.stem for p in PIREP_DIR.glob("????-??.parquet"))
    return months if final else T.dev_months(months)


def load_labels(final: bool) -> pd.DataFrame:
    """Labels of the development months (cached in ``labels_dev.parquet``); with ``final`` the test months
    are read too (never cached). The date filter is applied to the files before any label is read."""
    lp = WORK / "labels_dev.parquet"
    if lp.is_file():
        dev = pd.read_parquet(lp)
    else:
        dev = T.scope_labels(PIREP_DIR, label_months(final=False))
        dev.to_parquet(lp, index=False)
    if not final:
        return dev
    test_months = [m for m in label_months(final=True) if m > T.DEV_LAST_MONTH]
    return pd.concat([dev, T.scope_labels(PIREP_DIR, test_months)], ignore_index=True)


def route_init(pts: pd.DataFrame, rc: pd.DataFrame) -> pd.DataFrame:
    """Per-member indices at the Spanish route cells, lead ROUTE_LEAD, each product flight level."""
    cells = rc[["ilat", "ilon", "lat"]].drop_duplicates(["ilat", "ilon"])
    runs = pts.loc[pts["lead_h"] == ROUTE_LEAD, ["init_time", "lead_h", "valid_time"]].drop_duplicates()
    if runs.empty:
        return pd.DataFrame()
    keys = runs.merge(cells, how="cross")
    prof = T.cat_profiles(pts, keys)
    out = []
    for fl in T.SPAIN_FLS:
        p = float(thermo.flight_level_to_pressure(fl)) / 100.0
        ind = T.member_cat_indices(prof, np.full(len(keys), p), keys["lat"].to_numpy(float))
        cols = {"fl": fl, "p_hpa": p}
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            cols["ens_speed_mean"] = np.nanmean(ind["speed"], axis=1).astype("float32")
        for name in T.G_INDICES:
            for m in range(T.N_MEMBERS):
                cols[f"m_{name}_{m:02d}"] = ind[name][:, m].astype("float32")
        out.append(pd.concat([keys.reset_index(drop=True), pd.DataFrame(cols)], axis=1))
    return pd.concat(out, ignore_index=True)


def pirep_hashes(final: bool) -> dict:
    """Content hashes of the monthly PIREP files for the input manifest. Hashing reads whole files, label
    columns included, so without ``final`` (behind the test gate) only development months are hashed."""
    return {f"{m}.parquet": sha(PIREP_DIR / f"{m}.parquet") for m in label_months(final)}


def build_features(force: bool = False, final: bool = False) -> tuple[pd.DataFrame, pd.DataFrame]:
    import pyarrow.parquet as pq

    fp, rp = WORK / "features.parquet", WORK / "route_features.parquet"
    if fp.is_file() and rp.is_file() and not force:
        return pd.read_parquet(fp), pd.read_parquet(rp)
    positions = load_positions(force)  # position columns only: the colocation never sees a label
    rc = T.route_cells()
    feats, routes = [], []
    files = sorted(POINTS_DIR.glob("????-??.parquet"))
    for f in files:
        inits = pq.read_table(f, columns=["init_time"]).column(0).unique().to_pylist()
        for it in sorted(inits):
            t0 = time.time()
            it = pd.Timestamp(it)
            pts = pd.read_parquet(f, columns=POINT_COLS, filters=[("init_time", "==", it)])
            runs = pts[["init_time", "lead_h", "valid_time"]].drop_duplicates()
            m = T.match_valid_times(positions, runs, T.TOL_EXTRACT_H)
            m = m.loc[m["init_time"] == it]
            feats.append(T.colocate_init(pts, m))
            routes.append(route_init(pts, rc))
            log.info(
                "features %s init %s: %d reports within +-2 h, %.0f s, max RSS %.2f GB",
                f.stem,
                it.date(),
                len(m),
                time.time() - t0,
                rss_gb(),
            )
            del pts
            gc.collect()
    feat = pd.concat([x for x in feats if len(x)], ignore_index=True)
    feat = feat.merge(
        positions[["rid", "valid", "lat", "lon", "fl_ft", "p_hpa", "aircraft"]], on="rid", how="left"
    )
    route = pd.concat([x for x in routes if len(x)], ignore_index=True)
    feat.to_parquet(fp, compression="zstd", index=False)
    route.to_parquet(rp, compression="zstd", index=False)
    manifest = {
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "points_files": {f.name: f.stat().st_size for f in files},
        "pirep_files": pirep_hashes(final),  # development months only unless the gate has passed
        "pirep_files_scope": "all months (after the test gate)" if final else "development months only",
        "n_reports_in_scope": int(len(positions)),
        "n_feature_rows": int(len(feat)),
        "n_route_rows": int(len(route)),
    }
    (RES / "input_manifest.json").write_text(json.dumps(manifest, indent=1))
    return feat, route


# ============================================================================================== 2. cases
def assemble(feat: pd.DataFrame, final: bool) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    positions = load_positions()
    labels = load_labels(final)  # without --final only development months are read
    lab = labels.merge(positions[["rid", "valid", "lat", "lon", "p_hpa"]], on="rid")
    if not final:
        feat = feat.loc[(feat["init_time"] < T.TEST_START) & (feat["valid_time"] < T.TEST_START)]
    evcols = ["turb_int", "turb_type", "conv", *EVENTS]
    # rows with a TURBULENCE field only (the positions also hold icing-only reports)
    cases = feat.merge(lab[["rid", *evcols]], on="rid", how="inner")
    if not final:
        assert cases["valid_time"].max() < T.TEST_START and lab["valid"].max() < T.TEST_START
    st = T.strata_frame(cases.assign(valid=cases["valid_time"]), "valid")
    cases = pd.concat([cases, st], axis=1)
    cases["season"] = cases["month"].map(T.SEASONS)
    cases["year"] = cases["valid_time"].dt.year
    cases["aircraft_class"] = T.aircraft_class(cases["aircraft"])
    cases["split"] = T.assign_split(cases["init_time"], cases["valid_time"], cases["valid"])
    if not final:
        assert not (cases["split"] == "test").any()
    for ev in EVENTS:
        cases[f"C_{ev}"] = T.walk_forward_climatology(lab, cases, ev)
    info = {"n_labelled_reports_for_C": int(len(lab)), "label_max_time": str(lab["valid"].max())}
    return cases, lab, info


def frame(cases: pd.DataFrame, event: str, ch: dict, tol_min: float = 60.0) -> pd.DataFrame:
    """Rows of one event: label defined, within the time tolerance, all ladder inputs present. The model
    input C is always the TURB_MOG climatology; ``C_ref`` (the reference level) is the event's own."""
    c = cases.loc[cases[event].notna() & (cases["dt_min"].abs() <= tol_min + 1e-9)]
    c = T.add_model_columns(c.assign(C=c["C_mog"]), ch["edr_params"], ch["g_thr"], ch["ti1_thr"])
    c["C_ref"] = c[f"C_{event}"].to_numpy(float)
    ctrl = {k: c[f"ctrl_{k}"].to_numpy(float) for k in T.G_INDICES}
    c["Gw"] = T.gtg(ctrl, ch["edr_params"], ch["gw_weights"])
    need = list(dict.fromkeys(T.L1_COLS + T.DL_COLS + ["ctrl_ti1", "ctrl_ti2", "ctrl_vws", "E0", "ctrl_G"]))
    ok = np.isfinite(c[need].to_numpy(float)).all(axis=1)
    c = c.loc[ok].copy()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        for k in T.G_INDICES:
            c[f"ens_{k}_mean"] = np.nanmean(T.members(c, k), axis=1)
    c["y"] = c[event].astype(float)
    return c.reset_index(drop=True)


# ============================================================================================= 3. models
BASE_LEVELS = {"C": "C_ref", "D1": "ctrl_ti1", "D2_TI2": "ctrl_ti2", "D2_VWS": "ctrl_vws", "E0": "E0"}


def fit_ladder(tr: pd.DataFrame, ch: dict) -> dict:
    m = {
        "DL": T.fit_logistic(tr[T.DL_COLS], tr["y"], ch["DL"]["l2"]),
        "L1": T.fit_logistic(tr[T.L1_COLS], tr["y"], ch["L1"]["l2"]),
        "L1m": T.fit_logistic(tr[T.L1M_COLS], tr["y"], ch["L1m"]["l2"]),
    }
    g = ch["L2"]
    m["L2"] = T.GBM(
        backend=g["backend"], max_depth=g["max_depth"], min_samples_leaf=g["min_samples_leaf"]
    ).fit(tr[T.L1_COLS], tr["y"], n_iter=g["n_iter"])
    n = ch["L3"]
    m["L3"] = T.NetClassifier(hidden=tuple(n["hidden"])).fit(
        tr[T.L1_COLS], tr["region_code"], tr["y"], epochs=n["epochs"]
    )
    return m


def predict_ladder(models: dict, df: pd.DataFrame, ch: dict) -> pd.DataFrame:
    out = pd.DataFrame({k: df[c].to_numpy(float) for k, c in BASE_LEVELS.items()})
    out["G"] = df["ctrl_G"].to_numpy(float)
    out["Gw"] = df["Gw"].to_numpy(float)
    out["DL"] = models["DL"].predict_proba(df[T.DL_COLS])
    out["L1"] = models["L1"].predict_proba(df[T.L1_COLS])
    out["L1m"] = models["L1m"].predict_proba(df[T.L1M_COLS])
    if "L2" in models:
        out["L2"] = models["L2"].predict_proba(df[T.L1_COLS])
    if "L3" in models:
        p, ps = models["L3"].predict_proba(df[T.L1_COLS], df["region_code"], per_seed=True)
        out["L3"] = p
        for k in range(ps.shape[0]):
            out[f"L3_seed{k}"] = ps[k]
    if "L4" in ch and all(k in out for k in ("L1", "L2", "L3")):
        w = np.asarray(ch["L4"]["weights"], float)
        out["L4"] = w[0] * out["L1"] + w[1] * out["L2"] + w[2] * out["L3"]
    return out


def choose_index_settings(cases: pd.DataFrame, exps: list) -> dict:
    """EDR mapping (lognormal fit), G member threshold, E0 threshold and the AUC weights of the G variant,
    all from the 2023 training split only."""
    tr = cases.loc[(cases["split"] == "train") & (cases["dt_min"].abs() <= 60)]
    params = T.fit_lognormal({k: T.members(tr, k) for k in T.G_INDICES})
    lab = tr.loc[tr["mog"].notna()]
    y = lab["mog"].to_numpy(float)
    gm = T.member_gtg(lab, params)
    best = None
    for u in G_GRID:
        f = T.frac_ge(gm, u)
        ok = np.isfinite(f)
        a = T.weighted_auc(f[ok], y[ok])
        exps.append({"event": "mog", "level": "ens_f_G threshold", "setting": f"u={u:g}", "train_auc": a})
        if best is None or a > best[0] + 1e-12:
            best = (a, float(u))
    g_thr = best[1]
    ti1 = lab["ctrl_ti1"].to_numpy(float)
    best = None
    for q in TI1_QUANTILES:
        t = float(np.nanquantile(ti1, q))
        f = T.frac_ge(T.members(lab, "ti1"), t)
        ok = np.isfinite(f)
        a = T.weighted_auc(f[ok], y[ok])
        exps.append(
            {"event": "mog", "level": "E0 threshold", "setting": f"q={q} TI1={t:.3e}", "train_auc": a}
        )
        if best is None or a > best[0] + 1e-12:
            best = (a, t, q)
    w = {}
    for k in T.G_INDICES:
        v = lab[f"ctrl_{k}"].to_numpy(float)
        ok = np.isfinite(v)
        a = T.weighted_auc(v[ok], y[ok])
        w[k] = max(a - 0.5, 0.0)
        exps.append({"event": "mog", "level": "index AUC (G weights)", "setting": k, "train_auc": a})
    if sum(w.values()) <= 0:
        w = {k: 1.0 for k in T.G_INDICES}
    return {
        "edr_params": params,
        "edr_source": T.EDR_SOURCE,
        "g_thr": g_thr,
        "ti1_thr": best[1],
        "ti1_quantile": best[2],
        "gw_weights": w,
        "n_train_rows_for_mapping": int(len(tr)),
    }


def validation_stage(feat: pd.DataFrame, route: pd.DataFrame) -> dict:
    cases, lab, info = assemble(feat, final=False)
    exps = []
    ch = {"gbm_backend": T.gbm_backend()}
    ch.update(choose_index_settings(cases, exps))
    df = frame(cases, "mog", ch)
    tr = df.loc[df["split"] == "train"].reset_index(drop=True)
    va = df.loc[df["split"] == "val"].reset_index(drop=True)
    log.info(
        "mog: train %d (%d yes), val %d (%d yes)", len(tr), int(tr["y"].sum()), len(va), int(va["y"].sum())
    )
    for lev, cols in (("DL", T.DL_COLS), ("L1", T.L1_COLS), ("L1m", T.L1M_COLS)):
        best = None
        for l2 in L2_GRID:
            p = T.fit_logistic(tr[cols], tr["y"], l2).predict_proba(va[cols])
            rec = {
                "event": "mog",
                "level": lev,
                "setting": f"l2={l2:g}",
                "val_logloss": T.log_loss(p, va["y"]),
                "val_auc": T.weighted_auc(p, va["y"]),
            }
            exps.append(rec)
            if best is None or rec["val_logloss"] < best[0]:
                best = (rec["val_logloss"], l2)
        ch[lev] = {"l2": best[1], "columns": cols}
    best = None
    for g in GBM_GRID:
        gb = T.GBM(backend=ch["gbm_backend"], **g).fit(tr[T.L1_COLS], tr["y"], va[T.L1_COLS], va["y"])
        p = gb.predict_proba(va[T.L1_COLS])
        rec = {
            "event": "mog",
            "level": "L2",
            "setting": f"{g} n_iter={gb.best_iter}",
            "val_logloss": T.log_loss(p, va["y"]),
            "val_auc": T.weighted_auc(p, va["y"]),
        }
        exps.append(rec)
        if best is None or rec["val_logloss"] < best[0]:
            best = (rec["val_logloss"], {**g, "n_iter": gb.best_iter, "backend": ch["gbm_backend"]})
    ch["L2"] = best[1]
    best = None
    for h in NET_GRID:
        net = T.NetClassifier(hidden=h).fit(
            tr[T.L1_COLS], tr["region_code"], tr["y"], va[T.L1_COLS], va["region_code"], va["y"]
        )
        p = net.predict_proba(va[T.L1_COLS], va["region_code"])
        rec = {
            "event": "mog",
            "level": "L3",
            "setting": f"hidden={h} best_epochs={net.best_epochs}",
            "val_logloss": T.log_loss(p, va["y"]),
            "val_auc": T.weighted_auc(p, va["y"]),
        }
        exps.append(rec)
        if best is None or rec["val_logloss"] < best[0]:
            best = (
                rec["val_logloss"],
                {
                    "hidden": list(h),
                    "epochs": int(np.median(net.best_epochs)),
                    "best_epochs_val": net.best_epochs,
                },
            )
    ch["L3"] = best[1]
    models = fit_ladder(tr, ch)
    pv = predict_ladder(models, va, {})
    ch["L4"] = choose_combination(pv, va, exps)
    pv = predict_ladder(models, va, ch)
    ch["delivered"] = choose_delivered(pv, va)
    canaries = run_canaries(tr, va, ch)
    canaries.to_csv(RES / "validation" / "canaries.csv", index=False)
    pd.DataFrame(exps).to_csv(RES / "experiments.csv", index=False)
    dev = df.loc[df["split"].isin(["train", "embargo_train", "val"])]
    ch["route"] = choose_route_threshold(dev, ch)
    domain_check(dev, route, ch).to_csv(RES / "validation" / "domain_check.csv", index=False)
    preds = {"_cases": cases, "mog": (va, pv)}
    for ev in EVENTS[1:]:
        d = frame(cases, ev, ch)
        d = d.loc[d["split"] == "val"].reset_index(drop=True)
        preds[ev] = (d, predict_ladder(models, d, ch))
    ch["_models"] = models
    ch["_route_rule"] = route_rule_scores(va, ch)
    vs = evaluate(preds, ch, RES / "validation", WORK / "validation_img", route, final=False)
    readme_tables(vs, RES / "validation")
    counts(cases).to_csv(RES / "validation" / "counts_development.csv", index=False)
    ch.pop("_models")
    ch.update(
        {
            "frozen_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "code_sha": code_sha(),
            "assemble_info": info,
            "protocol": {
                "primary": "AUC TURB_MOG vs NEG/SMOOTH, 400-150 hPa, CONUS, leads 24-48 h of 00 UTC, "
                "test cases with init, valid and report time in 2025-01-01..2026-11-30; L1 vs C and L1 vs DL",
                "verdict_rule": VERDICT_RULE,
                "success_margin": SUCCESS_MARGIN,
                "n_boot": N_BOOT,
                "blocks": "forecast run (init)",
                "tolerance_min": 60,
                "complexity_margin": COMPLEXITY_MARGIN,
                "split": "init, valid and report time in the same period; otherwise embargoed",
                "refit": "DL, L1, L2, L3 refit on 2023-2024 with the frozen settings; EDR mapping, "
                "thresholds, G weights and L4 weights frozen from 2023 / 2024",
                "secondary_events": "TURB_CAT, TURB_NOCONV, TURB_SEV scored with the TURB_MOG models "
                "(no refit); their C is their own walk-forward climatology",
            },
        }
    )
    target = FROZEN if not OPENED.is_file() else RECHECK
    target.write_text(json.dumps(ch, indent=1, default=str))
    log.info("choices -> %s", target)
    if target == RECHECK:  # once the test was opened: compare what the test consumes, field by field
        old, new = consumed(json.loads(FROZEN.read_text())), consumed(ch)
        same = {k: old[k] == new[k] for k in CONSUMED}
        chk = {
            "checked_utc": datetime.now(UTC).isoformat(timespec="seconds"),
            "recheck_frozen_at": ch["frozen_at"],
            # the exact re-frozen record, as the gate will read it back from disk
            "recheck_choices_sha": choices_sha(json.loads(RECHECK.read_text())),
            "consumed_fields": list(CONSUMED),
            "same": same,
            "matches_frozen": all(same.values()),
            "differences": {k: {"frozen": old[k], "rerun": new[k]} for k, v in same.items() if not v},
        }
        RERUN_CHECK.write_text(json.dumps(chk, indent=1, default=str))
        log.info("dev rerun check: matches_frozen=%s", chk["matches_frozen"])
    return ch


def choose_combination(pv: pd.DataFrame, va: pd.DataFrame, exps: list) -> dict:
    """L4 weights checked by a two-fold split of the 2024 runs (alternate inits): weights fitted on one half
    (simplex grid, minimum log loss) are kept only if they beat the simple mean in AUC on the other half,
    both ways; otherwise the simple mean. The base models were tuned on all of 2024, so this only decides
    between weights and the mean (as in phase 4)."""
    grid = T.simplex_grid(3, 0.1)
    P = pv[["L1", "L2", "L3"]].to_numpy()
    y = va["y"].to_numpy()
    inits = np.sort(va["init_time"].unique())
    half = va["init_time"].isin(inits[::2]).to_numpy()
    wins = []
    for fit_mask in (half, ~half):
        w = grid[int(np.argmin([T.log_loss(P[fit_mask] @ w, y[fit_mask]) for w in grid]))]
        ev = ~fit_mask
        a_w, a_m = T.weighted_auc(P[ev] @ w, y[ev]), T.weighted_auc(P[ev].mean(axis=1), y[ev])
        wins.append(bool(a_w > a_m))
        exps.append(
            {
                "event": "mog",
                "level": "L4",
                "setting": f"half-fit weights {np.round(w, 2).tolist()} vs mean",
                "val_logloss": T.log_loss(P[ev] @ w, y[ev]),
                "val_auc": a_w,
                "val_auc_mean": a_m,
            }
        )
    if all(wins):
        w = grid[int(np.argmin([T.log_loss(P @ w, y) for w in grid]))]
        return {"rule": "weights", "weights": w.tolist(), "nested_wins": wins}
    return {"rule": "simple mean", "weights": [1 / 3, 1 / 3, 1 / 3], "nested_wins": wins}


def choose_delivered(pv: pd.DataFrame, va: pd.DataFrame) -> dict:
    auc = {k: T.weighted_auc(pv[k], va["y"]) for k in ("L1", "L2", "L3", "L4")}
    best = "L1"
    for k in ("L2", "L3", "L4"):
        if auc[k] >= auc[best] + COMPLEXITY_MARGIN:
            best = k
    return {
        "level": best,
        "val_auc": auc,
        "rule": f"simplest level unless a later one is >= {COMPLEXITY_MARGIN} higher",
    }


def route_rule_scores(df: pd.DataFrame, ch: dict) -> dict:
    """PODy / PODn of the route rule 'fraction of members with G >= u is >= ROUTE_F' on these reports."""
    gm = T.member_gtg(df, ch["edr_params"])
    yes = T.frac_ge(gm, ch["route"]["u"]) >= ROUTE_F
    y = df["y"].to_numpy(bool)
    return {"pody": float(yes[y].mean()), "podn": float((~yes[~y]).mean()), "n": int(len(df))}


def choose_route_threshold(dev: pd.DataFrame, ch: dict) -> dict:
    gm = T.member_gtg(dev, ch["edr_params"])
    y = dev["y"].to_numpy(bool)
    rows = []
    for u in G_GRID:
        yes = T.frac_ge(gm, u) >= ROUTE_F
        rows.append({"u": float(u), "pody": float(yes[y].mean()), "podn": float((~yes[~y]).mean())})
    t = pd.DataFrame(rows)
    ok = t.loc[t["podn"] >= ROUTE_PODN_TARGET]
    u = float(ok["u"].min()) if len(ok) else float(t["u"].max())
    t.to_csv(RES / "validation" / "route_threshold.csv", index=False)
    return {"u": u, "f": ROUTE_F, "podn_target": ROUTE_PODN_TARGET, "chosen_on": "2023-2024 TURB_MOG cases"}


def run_canaries(tr: pd.DataFrame, va: pd.DataFrame, ch: dict) -> pd.DataFrame:
    """Leakage / validity canaries on development data (plan section 8)."""
    rng = np.random.default_rng(42)
    rows = []
    l1 = T.fit_logistic(tr[T.L1_COLS], tr["y"], ch["L1"]["l2"])
    base = T.weighted_auc(l1.predict_proba(va[T.L1_COLS]), va["y"])
    c_auc = T.weighted_auc(va["C_ref"], va["y"])
    rows.append({"canary": "reference: L1 and C on validation", "auc": base, "auc_C": c_auc, "n": len(va)})
    n_draws = 20  # one draw of a fit on random labels points in a random direction: average 20
    for name, cols in (
        ("global", []),
        ("C stratum (band x region x month x hour)", ["band", "region", "month", "hslot"]),
        ("band x region x season", ["band", "region", "season"]),
    ):
        key = tr[cols].astype(str).agg("|".join, axis=1) if cols else pd.Series("all", index=tr.index)
        single = float((key.map(key.value_counts()) == 1).mean()) if cols else 0.0
        aucs = []
        for _ in range(n_draws):
            trs = tr.copy()
            trs["y"] = trs.groupby(key)["y"].transform(lambda s: rng.permutation(s.to_numpy()))
            fit = T.fit_logistic(trs[T.L1_COLS], trs["y"], ch["L1"]["l2"])
            aucs.append(T.weighted_auc(fit.predict_proba(va[T.L1_COLS]), va["y"]))
        rows.append(
            {
                "canary": f"training labels shuffled, {name} ({n_draws} draws: mean, min, max)",
                "auc": float(np.mean(aucs)),
                "auc_min": float(np.min(aucs)),
                "auc_max": float(np.max(aucs)),
                "auc_C": c_auc,
                "n": len(va),
                "share_single_report_strata": single,
                "expect": "mean about 0.5" if not cols else "falls towards C",
            }
        )
    vb = va.copy()
    fc = [c for c in T.L1_COLS if c not in T.C_COVS]
    for _, idx in vb.groupby("valid_time").groups.items():
        idx = np.asarray(list(idx))
        vb.loc[idx, fc] = vb.loc[rng.permutation(idx), fc].to_numpy()
    rows.append(
        {
            "canary": "forecast features permuted within valid time",
            "auc": T.weighted_auc(l1.predict_proba(vb[T.L1_COLS]), vb["y"]),
            "auc_C": c_auc,
            "n": len(va),
            "expect": "falls towards C",
        }
    )
    ok = np.isfinite(va["up_ctrl_ti1"].to_numpy(float))
    rows.append(
        {
            "canary": "D1 (control TI1) taken one stored layer higher",
            "auc": T.weighted_auc(va.loc[ok, "up_ctrl_ti1"], va.loc[ok, "y"]),
            "auc_true_subset": T.weighted_auc(va.loc[ok, "ctrl_ti1"], va.loc[ok, "y"]),
            "n": int(ok.sum()),
            "expect": "falls",
        }
    )
    other = va.set_index(["init_time", "lead_h", "ilat", "ilon"])[fc]
    other = other[~other.index.duplicated()]
    q = pd.MultiIndex.from_arrays(
        [va["init_time"], va["lead_h"].map({24: 48, 48: 24}).fillna(-1).astype(int), va["ilat"], va["ilon"]]
    )
    k = other.index.get_indexer(q)
    sub = va.loc[k >= 0].copy()
    if len(sub) > 50 and sub["y"].nunique() == 2:
        true = T.weighted_auc(l1.predict_proba(sub[T.L1_COLS]), sub["y"])
        sub[fc] = other.iloc[k[k >= 0]].to_numpy()
        rows.append(
            {
                "canary": "features shifted 24 h (same cell, other lead)",
                "auc": T.weighted_auc(l1.predict_proba(sub[T.L1_COLS]), sub["y"]),
                "auc_true_subset": true,
                "n": len(sub),
                "expect": "falls",
            }
        )
    else:
        rows.append(
            {
                "canary": "features shifted 24 h (same cell, other lead)",
                "auc": np.nan,
                "n": len(sub),
                "expect": "n/r: too few cells extracted at both leads",
            }
        )
    rows.append(
        {
            "canary": "10 deg longitude shift",
            "auc": np.nan,
            "n": 0,
            "expect": "n/r: only cells within one cell of a report were extracted",
        }
    )
    return pd.DataFrame(rows)


# ========================================================================================= 4. verification
def auc_table(df, preds, levels, pairs, n_boot, seed=0, subset="all", event="mog"):
    y = df["y"].to_numpy()
    b = T.bootstrap_auc(
        {k: preds[k].to_numpy() for k in levels},
        y,
        pd.factorize(df["init_time"])[0],
        pairs=pairs,
        n_boot=n_boot,
        seed=seed,
    )
    et, nb = T.event_times(df["valid_time"], y), b["n_blocks"]
    nr = et < MIN_EVENT_TIMES or nb < MIN_BLOCKS
    m = [
        {
            "event": EVENT_NAME[event],
            "subset": subset,
            "level": k,
            "auc": v["auc"],
            "lo": v["lo"],
            "hi": v["hi"],
            "n": len(df),
            "n_yes": int(y.sum()),
            "n_no": int((1 - y).sum()),
            "event_times": et,
            "n_blocks": nb,
            "nr": nr,
        }
        for k, v in b["ci"].items()
    ]
    d = [
        {
            "event": EVENT_NAME[event],
            "subset": subset,
            "pair": k,
            **v,
            "n": len(df),
            "event_times": et,
            "n_blocks": nb,
            "nr": nr,
            "p_boot": float(bootstrap_pvalue(v["frac_a_better"], n_boot)),
        }
        for k, v in b["diff"].items()
    ]
    return pd.DataFrame(m), pd.DataFrame(d), b


def roc_band(score, y, blocks, n_boot=300, seed=1, grid=None):
    grid = np.linspace(0, 1, 101) if grid is None else grid
    y = np.asarray(y, bool)
    W, inv, nb = T.boot_weights(blocks, n_boot, seed)
    s = np.asarray(score, float)
    order = np.argsort(-s, kind="stable")
    yy, ii, ss = y[order], inv[order], s[order]
    last = np.r_[np.flatnonzero(np.diff(ss) != 0), len(ss) - 1]
    curves = []
    for w in W:
        ww = w[ii]
        tp, fp = np.cumsum(ww * yy)[last], np.cumsum(ww * ~yy)[last]
        curves.append(np.interp(grid, np.r_[0, fp / fp[-1]], np.r_[0, tp / tp[-1]]))
    c = np.array(curves)
    return grid, np.quantile(c, 0.025, axis=0), np.quantile(c, 0.975, axis=0)


PRIMARY_PAIRS = [("L1", "C"), ("L1", "DL")]


def verdict(prim: pd.DataFrame, aucs: pd.Series) -> tuple[str, float]:
    adv = float(aucs["L1"] - max(aucs["C"], aucs["DL"]))
    if prim.loc["L1-C", "lo"] <= 0 or prim.loc["L1-D1", "lo"] <= 0:
        which = [k for k in ("L1-C", "L1-D1") if prim.loc[k, "lo"] <= 0]
        return f"stop: negative result (interval of {' and '.join(which)} not above 0)", adv
    if prim.loc["L1-DL", "lo"] > 0 and adv >= SUCCESS_MARGIN:
        return "success", adv
    return "partial success (beats C and D1; not DL, or not by the 0.02 margin)", adv


def evaluate(preds_by_event: dict, ch: dict, outdir: Path, imgdir: Path, route, final: bool) -> dict:
    outdir.mkdir(parents=True, exist_ok=True)
    imgdir.mkdir(parents=True, exist_ok=True)
    n_boot = N_BOOT if final else 1000
    df, pr = preds_by_event["mog"]
    df, pr = df.reset_index(drop=True), pr.reset_index(drop=True)
    deliv = ch["delivered"]["level"]
    have = [
        k
        for k in ("C", "D1", "D2_TI2", "D2_VWS", "E0", "G", "Gw", "DL", "L1m", "L1", "L2", "L3", "L4")
        if k in pr
    ]
    rule_pairs = [("L1", "D1")]
    sec_pairs = [("G", "D1"), ("E0", "D1"), ("Gw", "G"), ("L1m", "DL"), ("L1", "L1m")]
    sec_pairs += [(k, "L1") for k in ("L2", "L3", "L4") if k in pr]
    met, dif, boot = auc_table(df, pr, have, PRIMARY_PAIRS + rule_pairs + sec_pairs, n_boot)
    dif["role"] = [
        "primary"
        if tuple(p.split("-", 1)) in PRIMARY_PAIRS
        else "secondary (stop rule)"
        if tuple(p.split("-", 1)) in rule_pairs
        else "secondary"
        for p in dif["pair"]
    ]
    # single indices: control and ensemble mean (table by index)
    idx_scores = pd.DataFrame(
        {
            **{f"ctrl {k}": df[f"ctrl_{k}"].to_numpy(float) for k in T.G_INDICES},
            **{f"ens-mean {k}": df[f"ens_{k}_mean"].to_numpy(float) for k in T.G_INDICES},
        }
    )
    mi, _, _ = auc_table(df, idx_scores, list(idx_scores.columns), [], n_boot, subset="single index")
    met = pd.concat([met, mi], ignore_index=True)
    # secondary events, models of TURB_MOG
    for ev in EVENTS[1:]:
        if ev not in preds_by_event:
            continue
        d, p = (x.reset_index(drop=True) for x in preds_by_event[ev])
        if d["y"].nunique() < 2:
            continue
        m3, d3, _ = auc_table(
            d,
            p,
            list(dict.fromkeys(["C", "D1", "G", "DL", "L1", deliv])),
            [("L1", "C"), ("L1", "DL"), ("L1", "D1")],
            n_boot,
            event=ev,
        )
        d3["role"] = "secondary"
        met, dif = pd.concat([met, m3], ignore_index=True), pd.concat([dif, d3], ignore_index=True)
    # strata
    df2 = df.assign(
        hslot=df["hslot"].astype(str) + " UTC",
        convective=np.where(df["conv"].astype(bool), "TS/CB mentioned", "no TS/CB mention"),
    )
    strata_rows, strata_diffs = [], []
    for var in ("region", "band", "hslot", "season", "year", "aircraft_class", "convective", "lead_h"):
        for val, idx in df2.groupby(var).groups.items():
            idx = np.asarray(list(idx))
            d, p = df2.loc[idx].reset_index(drop=True), pr.loc[idx].reset_index(drop=True)
            if d["y"].nunique() < 2:
                continue
            levels = list(dict.fromkeys(["C", "D1", "DL", "L1", deliv]))
            mm, dd, _ = auc_table(
                d, p, levels, [("L1", "C"), ("L1", "DL")], N_BOOT_STRATA, subset=f"{var}={val}"
            )
            mm["stratum_var"], mm["stratum"] = var, str(val)
            dd["stratum_var"], dd["stratum"], dd["role"] = var, str(val), "secondary"
            strata_rows.append(mm)
            strata_diffs.append(dd)
    by_stratum = pd.concat(strata_rows, ignore_index=True)
    sdiff = pd.concat(strata_diffs, ignore_index=True)
    reg = by_stratum.loc[(by_stratum["stratum_var"] == "region") & ~by_stratum["nr"]]
    mean_strata = reg.groupby("level")["auc"].mean().rename("mean_of_region_aucs").reset_index()
    alld = pd.concat([dif, sdiff], ignore_index=True)
    secm = alld["role"].str.startswith("secondary") & ~alld["nr"].astype(bool)
    alld["bh_reject_q05"] = False
    alld.loc[secm, "bh_reject_q05"] = benjamini_hochberg(alld.loc[secm, "p_boot"].to_numpy(), 0.05)
    lv = list(dict.fromkeys(["C", "D1", "G", "DL", "L1", deliv]))
    pod_rows, val_rows, rel, bri = [], [], [], []
    for k in lv:
        for t in PODN_FIXED:
            pod_rows.append({"level": k, "podn": t, "pody": T.pody_at_podn(pr[k], df["y"], t)})
        for s in FREQS:
            v = T.value_envelope(pr[k], df["y"], s, ALPHAS)
            val_rows += [
                {"level": k, "assumed_frequency": s, "alpha": a, "value_envelope": x}
                for a, x in zip(ALPHAS, v)
            ]
        if k in ("C", "DL", "L1", deliv):
            rel.append(reliability_table(pr[k].to_numpy(), df["y"].to_numpy()).assign(level=k))
            bri.append(
                {
                    "level": k,
                    "brier_in_pirep_sample": brier(pr[k].to_numpy(), df["y"].to_numpy()),
                    "mean_forecast": float(pr[k].mean()),
                    "yes_fraction_in_sample": float(df["y"].mean()),
                }
            )
    pod, val = pd.DataFrame(pod_rows), pd.DataFrame(val_rows)
    sens = sensitivities(preds_by_event["_cases"], df, pr, ch)
    roc = pd.concat(
        [T.roc_points(pr[k], df["y"]).assign(level=k) for k in lv], ignore_index=True
    ).drop_duplicates()
    seeds = None
    if "L3_seed0" in pr:
        seeds = pd.DataFrame(
            {"seed": range(5), "auc": [T.weighted_auc(pr[f"L3_seed{k}"], df["y"]) for k in range(5)]}
        )
    met.to_csv(outdir / "metrics.csv", index=False)
    alld.to_csv(outdir / "paired_differences.csv", index=False)
    by_stratum.to_csv(outdir / "by_stratum.csv", index=False)
    mean_strata.to_csv(outdir / "mean_of_strata.csv", index=False)
    pod.to_csv(outdir / "pody_at_podn.csv", index=False)
    val.to_csv(outdir / "economic_value.csv", index=False)
    pd.concat(rel, ignore_index=True).to_csv(outdir / "reliability_in_sample.csv", index=False)
    pd.DataFrame(bri).to_csv(outdir / "brier_in_sample.csv", index=False)
    roc.to_csv(outdir / "roc.csv", index=False)
    met.loc[met["subset"] == "single index"].to_csv(outdir / "by_index.csv", index=False)
    sens.to_csv(outdir / "sensitivities.csv", index=False)
    if seeds is not None:
        seeds.to_csv(outdir / "seed_spread.csv", index=False)
    prim = dif.loc[(dif["event"] == "TURB_MOG") & (dif["subset"] == "all")].set_index("pair")
    aucs = met.loc[(met["subset"] == "all") & (met["event"] == "TURB_MOG")].set_index("level")["auc"]
    v, adv = verdict(prim, aucs)
    summary = {
        "stage": "test" if final else "validation (2024)",
        "n_cases": int(len(df)),
        "n_yes": int(df["y"].sum()),
        "n_no": int((1 - df["y"]).sum()),
        "n_runs": int(df["init_time"].nunique()),
        "event_times": T.event_times(df["valid_time"], df["y"]),
        "first_init": str(df["init_time"].min()),
        "last_init": str(df["init_time"].max()),
        "auc": {k: float(x) for k, x in aucs.items()},
        "primary": {
            k: {kk: float(prim.loc[k, kk]) for kk in ("d", "lo", "hi", "frac_a_better")}
            for k in ("L1-C", "L1-DL", "L1-D1")
        },
        "advantage_over_best_reference": adv,
        "success_margin": SUCCESS_MARGIN,
        "verdict_rule": VERDICT_RULE,
        "verdict": v,
        "delivered_level": deliv,
        "route_rule": ch.get("_route_rule"),
    }
    (outdir / "summary.json").write_text(json.dumps(summary, indent=1, default=float))
    try:
        figures(df, pr, met, by_stratum, val, ch, route, imgdir, final)
    except Exception as exc:  # noqa: BLE001  (tables are written first)
        log.exception("figures failed: %s", exc)
    (outdir / "figure_checks.json").write_text(json.dumps(FIG_CHECKS, indent=1))
    return summary


def sensitivities(cases_all, df, pr, ch):
    rows = []
    split = df["split"].iloc[0]
    m = ch.get("_models")
    for tol in (30, 60, 120):
        d = frame(cases_all, "mog", ch, tol_min=tol)
        d = d.loc[d["split"] == split].reset_index(drop=True)
        sc = {"C": d["C_ref"], "D1": d["ctrl_ti1"], "E0": d["E0"]}
        if m is not None:
            sc["L1 (frozen)"] = m["L1"].predict_proba(d[T.L1_COLS])
        for k, s in sc.items():
            rows.append(
                {
                    "sensitivity": f"time tolerance +-{tol} min",
                    "score": k,
                    "auc": T.weighted_auc(s, d["y"]),
                    "n": len(d),
                    "n_yes": int(d["y"].sum()),
                }
            )
    y = df["y"]
    for name, col in (
        ("nearest cell", "ctrl_ti1"),
        ("maximum over 3 x 3 cells", "nb_max_ctrl_ti1"),
        ("one stored layer higher", "up_ctrl_ti1"),
    ):
        ok = np.isfinite(df[col].to_numpy(float))
        rows.append(
            {
                "sensitivity": name,
                "score": "D1 control TI1",
                "auc": T.weighted_auc(df.loc[ok, col], y[ok]),
                "n": int(ok.sum()),
                "n_yes": int(y[ok].sum()),
            }
        )
    for name, col in (("nearest cell", "ens_ti1_mean"), ("maximum over 3 x 3 cells", "nb_max_ens_ti1_mean")):
        rows.append(
            {
                "sensitivity": name,
                "score": "ensemble-mean TI1",
                "auc": T.weighted_auc(df[col], y),
                "n": len(df),
                "n_yes": int(y.sum()),
            }
        )
    # one case per aircraft type, report hour and cell (no tail number in the IEM archive)
    ac = df["aircraft"].astype("string").fillna("rid" + df["rid"].astype(str))
    key = pd.DataFrame(
        {"a": ac, "h": pd.to_datetime(df["valid"], utc=True).dt.floor("h"), "i": df["ilat"], "j": df["ilon"]}
    )
    keep = ~key.duplicated().to_numpy()
    for k in list(dict.fromkeys(["C", "D1", "DL", "L1", ch["delivered"]["level"]])):
        rows.append(
            {
                "sensitivity": "one case per aircraft type, hour and cell",
                "score": k,
                "auc": T.weighted_auc(pr.loc[keep, k], y[keep]),
                "n": int(keep.sum()),
                "n_yes": int(y[keep].sum()),
            }
        )
    jet = (df["aircraft_class"] == "jet").to_numpy()
    for k in ("C", "D1", "DL", "L1"):
        rows.append(
            {
                "sensitivity": "jets only",
                "score": k,
                "auc": T.weighted_auc(pr.loc[jet, k], y[jet]),
                "n": int(jet.sum()),
                "n_yes": int(y[jet].sum()),
            }
        )
    return pd.DataFrame(rows)


def counts(cases: pd.DataFrame) -> pd.DataFrame:
    c = cases.loc[cases["dt_min"].abs() <= 60].copy()
    c["mog_class"] = np.where(
        c["mog"] == 1, "MOD+", np.where(c["mog"] == 0, "NEG/SMOOTH", "outside (LGT/UNK)")
    )
    c["typed"] = c["turb_type"].astype("string").fillna("none")
    c["conv"] = c["conv"].fillna(False).astype(bool)
    keys = ["split", "year", "band", "region", "hslot", "aircraft_class", "mog_class", "typed", "conv"]
    return c.groupby(keys, dropna=False).size().rename("reports").reset_index()


# ================================================================================================ figures
def _style():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update(
        {
            "figure.dpi": 110,
            "savefig.dpi": 130,
            "font.size": 9,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": True,
            "grid.alpha": 0.25,
        }
    )
    return plt


COL = {
    "C": "#8c8c8c",
    "D1": "#c7a76c",
    "D2_TI2": "#e6ab02",
    "D2_VWS": "#a6761d",
    "E0": "#7570b3",
    "G": "#1f78b4",
    "Gw": "#a6cee3",
    "DL": "#1b9e77",
    "L1m": "#fdb863",
    "L1": "#d95f02",
    "L2": "#e7298a",
    "L3": "#66a61e",
    "L4": "#386cb0",
}


def _save(fig, path: Path, plt):
    probs = T.layout_problems(fig)
    FIG_CHECKS[path.name] = probs
    if probs:
        log.warning("layout %s: %s", path.name, probs)
    fig.savefig(path)
    plt.close(fig)


def figures(df, pr, met, by_stratum, val, ch, route, imgdir, final):
    plt = _style()
    pre = "phase5_" if final else "val_"
    deliv = ch["delivered"]["level"]
    headline_figure(df, pr, met, ch, route, imgdir / f"{pre}headline.png", final, plt)
    # ladder
    rows = met.loc[(met["event"] == "TURB_MOG") & (met["subset"] == "all")].set_index("level")
    order = [
        k
        for k in ("C", "D1", "D2_TI2", "D2_VWS", "E0", "G", "Gw", "DL", "L1m", "L1", "L2", "L3", "L4")
        if k in rows.index
    ]
    fig = plt.figure(figsize=(9, 3.8))
    ax = fig.add_axes([0.08, 0.14, 0.9, 0.72])
    for x, lev in enumerate(order):
        r = rows.loc[lev]
        ax.errorbar(
            x,
            r["auc"],
            yerr=[[r["auc"] - r["lo"]], [r["hi"] - r["auc"]]],
            fmt="o",
            color=COL.get(lev, "k"),
            capsize=3,
        )
        ax.text(x, r["hi"] + 0.004, f"{r['auc']:.3f}", ha="center", fontsize=7)
    ax.set_xticks(range(len(order)))
    ax.set_xticklabels([k + ("*" if k == deliv else "") for k in order], fontsize=8)
    ax.set_ylabel("AUC (95 % block bootstrap)")
    lo = min(rows.loc[order, "lo"].min(), 0.5) - 0.01
    ax.set_ylim(lo, rows.loc[order, "hi"].max() + 0.03)
    ax.set_title(
        f"Ladder, TURB_MOG vs NEG/SMOOTH, 400-150 hPa (* = delivered level {deliv})", loc="left", fontsize=9
    )
    _save(fig, imgdir / f"{pre}ladder.png", plt)
    # by index
    bi = met.loc[met["subset"] == "single index"].copy()
    bi["kind"] = bi["level"].str.split(" ").str[0]
    bi["index"] = bi["level"].str.split(" ").str[1]
    fig = plt.figure(figsize=(9, 4.4))
    ax = fig.add_axes([0.1, 0.24, 0.87, 0.66])
    for j, (kind, c) in enumerate((("ctrl", "#c7a76c"), ("ens-mean", "#d95f02"))):
        b = bi.loc[bi["kind"] == kind].set_index("index").reindex(list(T.G_INDICES))
        x = np.arange(len(T.G_INDICES)) + (j - 0.5) * 0.3
        ax.errorbar(
            x,
            b["auc"],
            yerr=[b["auc"] - b["lo"], b["hi"] - b["auc"]],
            fmt="o",
            color=c,
            capsize=2,
            label="control member" if kind == "ctrl" else "ensemble mean",
        )
    for name, c in (("G", COL["G"]), ("C", COL["C"])):
        ax.axhline(
            rows.loc[name, "auc"],
            color=c,
            lw=1,
            ls="--",
            label=f"{name} (control G / climatology) {rows.loc[name, 'auc']:.3f}",
        )
    ax.axhline(0.5, color="k", lw=0.6, ls=":")
    ax.set_xticks(range(len(T.G_INDICES)))
    ax.set_xticklabels(["VWS", "TI1", "TI2", "1/Ri", "Brown", "Dutton", "V x DEF", "|grad T|"], fontsize=8)
    ax.set_ylim(0.45, max(bi["hi"].max(), rows.loc["G", "auc"]) + 0.03)
    ax.set_ylabel("AUC (95 % block bootstrap)")
    ax.set_title("Single indices against TURB_MOG (same reports)", loc="left", fontsize=9)
    fig.legend(*ax.get_legend_handles_labels(), fontsize=7.5, loc="lower center", ncol=4, frameon=False)
    _save(fig, imgdir / f"{pre}by_index.png", plt)
    # by stratum
    vars_ = ["region", "band", "hslot", "season", "aircraft_class", "convective"]
    fig = plt.figure(figsize=(15, 4.4))
    axes = [fig.add_axes([0.045 + i * 0.16, 0.30, 0.135, 0.56]) for i in range(len(vars_))]
    for ax, v in zip(axes, vars_):
        b = by_stratum.loc[by_stratum["stratum_var"] == v]
        strata = list(dict.fromkeys(b["stratum"]))
        for j, lev in enumerate(["C", "D1", "L1"]):
            r = b.loc[b["level"] == lev].set_index("stratum").reindex(strata)
            x = np.arange(len(strata)) + (j - 1) * 0.22
            ok = ~r["nr"].fillna(True).astype(bool).to_numpy()
            ax.errorbar(
                x[ok],
                r["auc"][ok],
                yerr=[(r["auc"] - r["lo"])[ok], (r["hi"] - r["auc"])[ok]],
                fmt="o",
                ms=3,
                color=COL[lev],
                capsize=2,
                label=lev if v == vars_[0] else None,
            )
            ax.scatter(x[~ok], r["auc"][~ok], marker="x", color=COL[lev], s=12)
        ax.set_xticks(range(len(strata)))
        ax.set_xticklabels(
            [s.replace("TS/CB mentioned", "TS/CB").replace("no TS/CB mention", "no TS/CB") for s in strata],
            rotation=45,
            ha="right",
            fontsize=7,
        )
        good = b.loc[~b["nr"].astype(bool)]
        ax.set_ylim(min(0.4, good["lo"].min() - 0.02), max(0.9, good["hi"].max() + 0.02))
        ax.set_title(v, fontsize=9)
        if ax is not axes[0]:
            ax.set_yticklabels([])
    axes[0].set_ylabel("AUC (x = n/r)")
    fig.legend(*axes[0].get_legend_handles_labels(), fontsize=8, loc="upper right", ncol=3, frameon=False)
    fig.text(
        0.045, 0.02, "x = n/r: fewer than 20 valid times with an event or fewer than 30 runs", fontsize=7.5
    )
    _save(fig, imgdir / f"{pre}by_stratum.png", plt)
    # economic value
    fig = plt.figure(figsize=(13, 3.6))
    axes = [fig.add_axes([0.05 + i * 0.235, 0.18, 0.2, 0.6]) for i in range(len(FREQS))]
    for ax, s in zip(axes, FREQS):
        for lev in val["level"].unique():
            r = val.loc[(val["level"] == lev) & (val["assumed_frequency"] == s)]
            ax.plot(r["alpha"], r["value_envelope"], color=COL.get(lev, "k"), label=lev)
        ax.set_ylim(-0.05, 1)
        ax.set_xscale("log")
        ax.set_title(f"assumed frequency s = {s}", fontsize=9)
        ax.set_xlabel("cost/loss ratio")
    axes[0].set_ylabel("relative value (envelope)")
    fig.legend(*axes[0].get_legend_handles_labels(), fontsize=8, loc="upper right", ncol=6, frameon=False)
    fig.text(
        0.05,
        0.94,
        "Economic value from (PODy, PODn) at assumed frequencies: the real frequency of turbulence "
        "along a route is unknown",
        fontsize=9,
    )
    _save(fig, imgdir / f"{pre}value.png", plt)
    try:
        _cases_figure(df, pr, imgdir / f"{pre}cases.png", plt)
    except Exception as exc:  # noqa: BLE001
        log.warning("cases figure failed: %s", exc)


def headline_figure(df, pr, met, ch, route, path, final, plt):
    deliv = ch["delivered"]["level"]
    blocks = pd.factorize(df["init_time"])[0]
    fig = plt.figure(figsize=(13.5, 7.0))
    ax = fig.add_axes([0.06, 0.24, 0.36, 0.56])
    m = met.loc[(met["subset"] == "all") & (met["event"] == "TURB_MOG")].set_index("level")
    for k in dict.fromkeys(["C", "D1", "G", "L1", deliv]):
        g, lo, hi = roc_band(pr[k], df["y"], blocks)
        r = T.roc_points(pr[k], df["y"])
        ax.fill_between(g, lo, hi, color=COL[k], alpha=0.15, lw=0)
        ax.plot(
            1 - r["podn"],
            r["pody"],
            color=COL[k],
            lw=1.6,
            label=f"{k}  AUC {m.loc[k, 'auc']:.3f} [{m.loc[k, 'lo']:.3f}, {m.loc[k, 'hi']:.3f}]",
        )
    ax.plot([0, 1], [0, 1], color="k", lw=0.6, ls=":")
    ax.set_xlabel("1 - PODn (share of NEG/SMOOTH reports flagged)")
    ax.set_ylabel("PODy (share of MOD+ reports flagged)")
    period = "test 2025-01..2026-11" if final else "validation 2024"
    ax.set_title(
        f"TURB_MOG vs NEG/SMOOTH: CONUS PIREPs, 400-150 hPa, leads 24-48 h\n{period}: {len(df)} reports "
        f"({int(df['y'].sum())} MOD+), {df['init_time'].nunique()} runs; shaded: 95 % block-bootstrap bands",
        fontsize=9,
        loc="left",
    )
    ax.legend(loc="lower right", fontsize=7.5)
    footer = _route_panels(fig, route, ch) if route is not None and len(route) else []
    lines = []
    for t in footer:
        lines += textwrap.wrap(t, 170)
    for i, t in enumerate(lines):
        fig.text(0.02, 0.10 - 0.03 * i, t, ha="left", va="bottom", fontsize=7.5, style="italic")
    _save(fig, path, plt)


def _route_panels(fig, route, ch) -> list[str]:
    """Three route sections (member fraction of G >= u, ensemble-mean wind speed contours = the jet)."""
    u = ch["route"]["u"]
    gm = T.member_gtg(route, ch["edr_params"])
    route = route.assign(frac=T.frac_ge(gm, u))
    last = route["init_time"].max()
    recent = route.loc[route["init_time"] > last - pd.Timedelta(days=365)]
    init = recent.groupby("init_time")["frac"].mean().idxmax()  # forecast only, no label involved
    r = route.loc[route["init_time"] == init]
    rc = T.route_cells()
    x0, w, h, gap, top = 0.53, 0.36, 0.15, 0.085, 0.80
    im = None
    for j, name in enumerate(["LEMD-LEBL", "LEMD-LEMG", "LEMD-GCLP"]):
        ax = fig.add_axes([x0, top - (j + 1) * h - j * gap, w, h], label=f"route {name}")
        pts = rc.loc[rc["route"] == name].sort_values("k")
        z = np.full((len(T.SPAIN_FLS), len(pts)), np.nan)
        sp = np.full_like(z, np.nan)
        for i, fl in enumerate(T.SPAIN_FLS):
            rr = r.loc[r["fl"] == fl].drop_duplicates(["ilat", "ilon"]).set_index(["ilat", "ilon"])
            ix = pd.MultiIndex.from_frame(pts[["ilat", "ilon"]])
            z[i] = rr["frac"].reindex(ix).to_numpy()
            sp[i] = rr["ens_speed_mean"].reindex(ix).to_numpy()
        x = pts["dist_km"].to_numpy()
        im = ax.pcolormesh(
            x, np.arange(len(T.SPAIN_FLS)), z, vmin=0, vmax=1, cmap="Oranges", shading="nearest"
        )
        if np.nanmax(sp) - np.nanmin(sp) > 1:
            cs = ax.contour(
                x, np.arange(len(T.SPAIN_FLS)), sp, levels=np.arange(20, 90, 10), colors="k", linewidths=0.7
            )
            ax.clabel(cs, fmt="%d", fontsize=6)
        ax.set_yticks(range(len(T.SPAIN_FLS)))
        ax.set_yticklabels([f"FL{fl:03d}" for fl in T.SPAIN_FLS], fontsize=7)
        ax.tick_params(axis="x", labelsize=7)
        ax.set_title(f"{name} (great circle, not an ATS route)", fontsize=8, loc="left")
        ax.grid(False)
        if j == 2:
            ax.set_xlabel("distance from LEMD (km)", fontsize=8)
    bottom = top - 3 * h - 2 * gap
    cax = fig.add_axes([x0 + w + 0.015, bottom, 0.012, top - bottom], label="colorbar")
    cb = fig.colorbar(im, cax=cax)
    cb.set_label(f"fraction of members with G >= {u:.2f} (EDR equivalent)", fontsize=8)
    rr = ch.get("_route_rule") or {}
    where = "US test" if ch.get("_final") else "US validation (2024)"
    return [
        f"Right: GEFS 00 UTC {pd.Timestamp(init):%Y-%m-%d} + {ROUTE_LEAD} h, the run of the last year with "
        f"the most forecast turbulence on these routes (an illustration). Contours: ensemble-mean wind speed "
        f"(m/s), the jet. Rule 'fraction >= {ROUTE_F}': PODy {rr.get('pody', np.nan):.3f}, "
        f"PODn {rr.get('podn', np.nan):.3f} on {where} PIREPs. G is an EDR equivalent, not validated against "
        f"in situ EDR.",
        f"{T.SPAIN_SENTENCE}.",
    ]


def _cases_figure(df, pr, path, plt):
    """Two MOD+ reports: the one L1 ranked highest and the one it ranked lowest, with member wind-speed
    profiles at the report's cell."""
    from matplotlib.ticker import NullFormatter

    yes = df.loc[df["y"] == 1].assign(p=pr.loc[df["y"] == 1, "L1"].to_numpy())
    picks = [
        ("highest L1 probability among MOD+ reports", yes.sort_values("p").iloc[-1]),
        ("lowest L1 probability among MOD+ reports", yes.sort_values("p").iloc[0]),
    ]
    fig = plt.figure(figsize=(11, 4.8))
    axes = [fig.add_axes([0.07 + i * 0.48, 0.13, 0.4, 0.62]) for i in range(2)]
    for ax, (title, c) in zip(axes, picks):
        f = POINTS_DIR / f"{pd.Timestamp(c['init_time']):%Y-%m}.parquet"
        pts = pd.read_parquet(
            f,
            columns=POINT_COLS,
            filters=[
                ("ilat", "==", int(c["ilat"])),
                ("ilon", "==", int(c["ilon"])),
                ("lead_h", "==", int(c["lead_h"])),
            ],
        )
        pts = pts.loc[pts["init_time"] == c["init_time"]].assign(speed=lambda d: np.hypot(d["u"], d["v"]))
        for _, g in pts.groupby("member"):
            g = g.sort_values("level_hpa")
            ax.plot(g["speed"], g["level_hpa"], color="#1f78b4", alpha=0.3, lw=0.8)
        ax.axhline(c["p_hpa"], color="k", lw=1, ls="--")
        ax.set_yscale("log")
        ax.set_yticks(list(T.LEVELS_HPA))
        ax.set_yticklabels([str(v) for v in T.LEVELS_HPA])
        ax.yaxis.set_minor_formatter(NullFormatter())
        ax.set_ylim(420, 95)
        ax.set_xlabel("wind speed (m/s), 31 members; dashed: report level")
        ax.set_title(
            f"{title}\n{pd.Timestamp(c['valid']):%Y-%m-%d %H:%M} UTC, {c['lat']:.1f}N {abs(c['lon']):.1f}W, "
            f"FL{int(c['fl_ft'] / 100):03d} ({c['aircraft']})\nL1 p = {c['p']:.3f}, C = {c['C_ref']:.3f}, "
            f"control TI1 = {c['ctrl_ti1'] * 1e7:.3f} e-7 s-2",
            fontsize=8,
            loc="left",
        )
    axes[0].set_ylabel("pressure (hPa)")
    _save(fig, path, plt)


# ================================================================================================= final
CONSUMED = ("edr_params", "g_thr", "ti1_thr", "gw_weights", "DL", "L1", "L1m", "L2", "L3", "L4", "delivered",
            "route")  # fmt: skip
RECHECK = RES / "frozen_choices_recheck.json"
RERUN_CHECK = RES / "dev_rerun_check.json"
RERUN_DECISION = RES / "rerun_decision.json"


def choices_sha(ch: dict) -> str:
    """Hash of the canonical JSON of a frozen-choices record (sorted keys, compact separators; in-memory
    keys starting with ``_`` excluded). Binds an approval to the exact choices it approved."""
    c = {k: v for k, v in ch.items() if not str(k).startswith("_")}
    canon = json.dumps(c, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canon.encode()).hexdigest()[:16]


def rerun_allowed(chk: dict, decision: dict, chk_sha: str, recheck_frozen_at: str, recheck_sha: str) -> bool:
    """The second opening may use the re-frozen choices when no consumed choice changed, or when a recorded
    decision accepts exactly the differences listed in this very ``dev_rerun_check.json`` (same file hash,
    same re-freeze timestamp). Both the evidence and the decision are bound to the hash of the exact
    re-frozen record (:func:`choices_sha`), so a choice edited after the check is refused."""
    if chk.get("recheck_frozen_at") != recheck_frozen_at or chk.get("recheck_choices_sha") != recheck_sha:
        return False
    if chk.get("matches_frozen"):
        return True
    return bool(
        decision.get("accept_rerun_choices")
        and decision.get("dev_rerun_check_sha") == chk_sha
        and decision.get("choices_sha") == recheck_sha
        and decision.get("recheck_frozen_at") == recheck_frozen_at
        and sorted(decision.get("accepted_fields", [])) == sorted(chk.get("differences", {}))
    )


def consumed(ch: dict) -> dict:
    """The parts of the frozen choices that the test run uses (JSON round trip for exact comparison)."""
    c = json.loads(json.dumps({k: ch.get(k) for k in CONSUMED}, default=str))
    c["L3"] = {k: c["L3"][k] for k in ("hidden", "epochs")} if c.get("L3") else None
    c["delivered"] = c["delivered"]["level"] if c.get("delivered") else None
    c["L4"] = c["L4"]["weights"] if c.get("L4") else None
    c["route"] = c["route"]["u"] if c.get("route") else None
    return c


def refit_rows(df: pd.DataFrame) -> pd.DataFrame:
    """Rows of the 2023-2024 refit before the test: train and validation only (embargoed cases purged)."""
    return df.loc[df["split"].isin(["train", "val"])].reset_index(drop=True)


def test_gate(rerun: bool) -> dict:
    """Everything that must hold before the test may be opened; runs before logging, feature building or
    any label read. First opening: ``frozen_choices.json``. Second (``--rerun-final``, once): the re-frozen
    ``frozen_choices_recheck.json`` and a ``dev_rerun_check.json`` showing that no consumed choice changed.
    The opening is logged in ``test_opened.json`` before returning."""
    src = RECHECK if rerun else FROZEN
    if not src.is_file():
        raise SystemExit(f"no results/phase5/{src.name}: run the validation stage first")
    ch = json.loads(src.read_text())
    if not ch.get("frozen_at") or not ch.get("code_sha"):
        raise SystemExit(f"{src.name} lacks frozen_at / code_sha: refusing")
    now = code_sha()
    if now != ch["code_sha"]:
        raise SystemExit(f"code changed since {src.name} was frozen ({now} vs {ch['code_sha']})")
    opened = json.loads(OPENED.read_text()) if OPENED.is_file() else {"runs": []}
    if rerun:
        if len(opened["runs"]) != 1:
            raise SystemExit("--rerun-final is allowed only as the second opening (test_opened.json)")
        chk = json.loads(RERUN_CHECK.read_text()) if RERUN_CHECK.is_file() else {}
        dec = json.loads(RERUN_DECISION.read_text()) if RERUN_DECISION.is_file() else {}
        chk_sha = sha(RERUN_CHECK) if RERUN_CHECK.is_file() else ""
        if not rerun_allowed(chk, dec, chk_sha, ch["frozen_at"], choices_sha(ch)):
            raise SystemExit(
                "dev_rerun_check.json missing or stale, or consumed choices changed without a matching "
                "rerun_decision.json: refusing"
            )
    elif opened["runs"]:
        raise SystemExit("the test was already opened (results/phase5/test_opened.json): refusing")
    opened["runs"].append(
        {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "choices_file": src.name,
            "frozen_at": ch["frozen_at"],
            "code_sha": now,
            "reason": "first opening"
            if not rerun
            else "G3 protocol fixes: sealed label reads, gate before feature building, embargoed cases "
            "purged from the refit, climatology cut at GEFS availability; re-frozen development choices "
            "(rerun_decision.json)",
            "choices_sha": choices_sha(ch),
        }
    )
    OPENED.parent.mkdir(parents=True, exist_ok=True)
    OPENED.write_text(json.dumps(opened, indent=1))
    ch["_gate_sha"] = choices_sha(ch)
    return ch


def check_gate_choices(ch: dict) -> None:
    """Refuse choices that differ from those the gate approved (an in-memory change after the gate)."""
    if not ch.get("_gate_sha") or choices_sha(ch) != ch["_gate_sha"]:
        raise SystemExit("choices differ from those approved by the test gate: refusing")


def final_stage(feat: pd.DataFrame, route: pd.DataFrame, ch: dict) -> dict:
    """The closed test, after :func:`test_gate` has passed and logged the opening."""
    check_gate_choices(ch)
    cases, lab, info = assemble(feat, final=True)
    preds = {"_cases": cases}
    df = frame(cases, "mog", ch)
    dev = refit_rows(df)  # boundary-crossing (embargoed) cases purged from the refit (G3 fix)
    te = df.loc[df["split"] == "test"].reset_index(drop=True)
    models = fit_ladder(dev, ch)
    pr = predict_ladder(models, te, ch)
    preds["mog"] = (te, pr)
    for ev in EVENTS[1:]:
        d = frame(cases, ev, ch)
        d = d.loc[d["split"] == "test"].reset_index(drop=True)
        preds[ev] = (d, predict_ladder(models, d, ch))
    ch["_models"] = models
    ch["_final"] = True
    ch["_route_rule"] = route_rule_scores(te, ch)
    keep = ["rid", "init_time", "lead_h", "valid_time", "p_hpa", "band", "region", "y"]
    te.assign(**{f"pred_{k}": pr[k].to_numpy() for k in pr.columns if not k.startswith("L3_seed")})[
        keep + [f"pred_{k}" for k in pr.columns if not k.startswith("L3_seed")]
    ].to_parquet(WORK / "test_predictions.parquet", index=False)
    domain_check(dev, route, ch).to_csv(RES / "domain_check.csv", index=False)
    summary = evaluate(preds, ch, RES, IMG, route, final=True)
    counts(cases).to_csv(RES / "counts.csv", index=False)
    summary["assemble_info"] = info
    (RES / "summary.json").write_text(json.dumps(summary, indent=1, default=float))
    readme_tables(summary)
    return summary


def domain_check(dev: pd.DataFrame, route: pd.DataFrame, ch: dict) -> pd.DataFrame:
    """Share of Iberian route cases whose ensemble predictors fall inside the 1-99 % range of the
    development rows. A domain check, not skill."""
    gm = T.member_gtg(route, ch["edr_params"])
    with np.errstate(invalid="ignore", divide="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        lg = np.log(gm)
        r = route.assign(
            ens_lnG_mean=np.nanmean(lg, axis=1),
            ens_lnG_sd=np.nanstd(lg, axis=1),
            ens_f_G=T.frac_ge(gm, ch["g_thr"]),
        )
    cols = ["ens_lnG_mean", "ens_lnG_sd", "ens_speed_mean"]
    q = dev[cols].quantile([0.01, 0.99])
    rows = []
    rc = T.route_cells()
    for name, g in rc.groupby("route"):
        rr0 = r.merge(g[["ilat", "ilon"]].drop_duplicates(), on=["ilat", "ilon"])
        for fl, rr in rr0.groupby("fl"):
            rec = {"route": name, "fl": int(fl), "n": len(rr)}
            inside = np.ones(len(rr), bool)
            for c in cols:
                v = rr[c].to_numpy(float)
                ins = (v >= q.loc[0.01, c]) & (v <= q.loc[0.99, c])
                rec[f"inside_{c}"] = float(np.mean(ins))
                inside &= ins
            rec["inside_all"] = float(np.mean(inside))
            rows.append(rec)
    return pd.DataFrame(rows)


def readme_tables(summary: dict, outdir: Path = RES):
    met = pd.read_csv(outdir / "metrics.csv")
    dif = pd.read_csv(outdir / "paired_differences.csv")
    lines = [f"# Phase 5 tables (generated by scripts/phase5_turbulence.py; {summary['stage']})", ""]
    m = met.loc[met["subset"].isin(["all", "single index"])]
    lines += ["| event | level | subset | AUC | 95 % CI | n (yes/no) |", "|---|---|---|---|---|---|"]
    for _, r in m.iterrows():
        lines.append(
            f"| {r['event']} | {r['level']} | {r['subset']} | {r['auc']:.3f} | "
            f"[{r['lo']:.3f}, {r['hi']:.3f}] | {r['n_yes']}/{r['n_no']} |"
        )
    lines += ["", "| pair | role | dAUC | 95 % CI | BH (q=0.05) |", "|---|---|---|---|---|"]
    for _, r in dif.loc[dif["stratum_var"].isna()].iterrows():
        bh = "reject" if r["bh_reject_q05"] else "-" if str(r["role"]).startswith("secondary") else "n/a"
        lines.append(
            f"| {r['event']} {r['pair']} ({r['subset']}) | {r['role']} | {r['d']:+.3f} | "
            f"[{r['lo']:+.3f}, {r['hi']:+.3f}] | {bh} |"
        )
    lines += ["", f"Verdict: **{summary['verdict']}**; delivered level: {summary['delivered_level']}."]
    (outdir / "readme_tables.md").write_text("\n".join(lines) + "\n")


def figures_from_results(feat: pd.DataFrame, route: pd.DataFrame) -> None:
    """Redraw the test figures from the saved test predictions and tables (no refit, no new score)."""
    ch = json.loads((RECHECK if RECHECK.is_file() else FROZEN).read_text())
    summ = json.loads((RES / "summary.json").read_text())
    ch["_route_rule"], ch["_final"] = summ["route_rule"], True
    tp = pd.read_parquet(WORK / "test_predictions.parquet")
    cols = ["rid", "valid", "lat", "lon", "fl_ft", "aircraft", "ilat", "ilon", "ctrl_ti1"]
    df = tp.merge(feat[cols], on="rid", how="left").reset_index(drop=True)
    pr = pd.DataFrame({c[5:]: df[c].to_numpy() for c in df.columns if c.startswith("pred_")})
    df["C_ref"] = pr["C"]
    met = pd.read_csv(RES / "metrics.csv")
    by_stratum = pd.read_csv(RES / "by_stratum.csv")
    val = pd.read_csv(RES / "economic_value.csv")
    figures(df, pr, met, by_stratum, val, ch, route, IMG, final=True)
    (RES / "figure_checks.json").write_text(json.dumps(FIG_CHECKS, indent=1))


# ================================================================================================== main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--final", action="store_true", help="open the closed test with the frozen choices (once)"
    )
    ap.add_argument("--rebuild-features", action="store_true")
    ap.add_argument("--features-only", action="store_true")
    ap.add_argument("--figures", action="store_true", help="redraw test figures from saved predictions")
    ap.add_argument("--rerun-final", action="store_true", help="the second, logged opening (once)")
    a = ap.parse_args(argv)
    if a.rerun_final and not a.final:  # never fall through to development
        ap.error("--rerun-final is only valid together with --final")
    ch = test_gate(a.rerun_final) if a.final else None  # before logging, features or any label read
    setup_logging()
    try:
        os.nice(10)
    except OSError:
        pass
    (RES / "validation").mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    feat, route = build_features(a.rebuild_features, final=a.final)
    log.info(
        "features: %d rows, route %d rows (%.0f s, RSS %.2f GB)",
        len(feat),
        len(route),
        time.time() - t0,
        rss_gb(),
    )
    if a.features_only:
        return None
    if a.figures:
        figures_from_results(feat, route)
        return None
    s = final_stage(feat, route, ch) if a.final else validation_stage(feat, route)
    run = {
        "finished": datetime.now(UTC).isoformat(timespec="seconds"),
        "stage": "final" if a.final else "validation",
        "seconds": round(time.time() - t0),
        "max_rss_gb": round(rss_gb(), 2),
        "python": platform.python_version(),
    }
    (RES / ("run_final.json" if a.final else "validation" + os.sep + "run.json")).write_text(
        json.dumps(run, indent=1)
    )
    log.info("done: %s", json.dumps(run))
    return s


if __name__ == "__main__":
    main()
