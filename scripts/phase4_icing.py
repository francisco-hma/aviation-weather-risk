"""Phase 4: in-flight icing by flight level, end to end (plan: phase4-plan.md and its 2026-12-01 amendment).

    ~/.venvs/awr/bin/python scripts/phase4_icing.py            # features (cached) + validation stage
    ~/.venvs/awr/bin/python scripts/phase4_icing.py --final    # the closed test, once, with frozen choices

Without ``--final`` no label with a valid time on or after 2025-01-01 is ever read into a score: the labels
of the test period are dropped right after loading (and the cases of test inits are not assembled).  The
validation stage trains on 2023, validates on 2024 and writes every choice (penalties, boosting and network
settings, combination rule, delivered level, route threshold) to ``results/phase4/frozen_choices.json``.
``--final`` refuses to run without that file, refits the frozen settings on 2023-2024 and measures the
test (2025-01..2026-11) once; a second ``--final`` needs ``--rerun-final`` and is logged.

Steps
  1. Features (DATA_DIR/phase4/features.parquet, route_features.parquet): PIREP positions -> GEFS cell and
     valid time (+-2 h kept, +-1 h primary) -> member indices -> control / ensemble summaries.  The
     colocation receives only positions; labels are joined afterwards by report id.
  2. Cases: labels (ICE_MOG, ICE_ANY), strata, walk-forward climatology C.
  3. Ladder C -> D -> N -> E0 -> DL -> L1 -> L2 -> L3 -> L4 on identical rows.
  4. Verification: AUC with block bootstrap by forecast run, paired differences, strata, PODy at fixed
     PODn, economic value at assumed frequencies, sensitivities, canaries, domain check, Spain route product.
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
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

# Small data: one OpenMP thread (HistGradientBoosting spin-waits badly on a loaded 8-core Mac).
for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_v, "1")

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import awr.icing as I  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402
from awr.physics import thermo  # noqa: E402
from awr.verify import benjamini_hochberg, bootstrap_pvalue, brier, reliability_table  # noqa: E402

RES = REPO / "results" / "phase4"
IMG = REPO / "docs" / "img"
WORK = DATA_DIR / "phase4"
PIREP_DIR = DATA_DIR / "pirep"
POINTS_DIR = DATA_DIR / "upper" / "icing_cat" / "icing_points"
FROZEN = RES / "frozen_choices.json"
OPENED = RES / "test_opened.json"
CODE_FILES = [REPO / "awr" / "icing.py", Path(__file__).resolve()]

# ------------------------------------------------------------------ design constants (fixed before any run)
N_BOOT = 2000
N_BOOT_STRATA = 1000
L2_GRID = (1e-4, 1e-3, 1e-2, 1e-1, 1.0)
GBM_GRID = [{"max_depth": d, "min_samples_leaf": m} for d in (2, 3) for m in (20, 50)]
NET_GRID = [(16,), (32, 16)]
COMPLEXITY_MARGIN = 0.005  # a more complex level is delivered only if its validation AUC is >= this higher
SUCCESS_MARGIN = 0.02  # plan section 3 (design choice, to be validated by Francisco in G1)
ROUTE_PODN_TARGET = 0.80  # route product: member threshold u chosen on development for this PODn at f >= 0.5
ROUTE_F = 0.5
PODN_FIXED = (0.7, 0.8, 0.9)
FREQS = (0.05, 0.1, 0.2, 0.3)  # assumed event frequencies for the economic value (the real one is unknown)
ALPHAS = np.round(np.linspace(0.02, 0.98, 49), 2)
MIN_EVENT_TIMES, MIN_BLOCKS = 20, 30  # "n/r" below these (plan section 7)
POS_FIX = pd.Timestamp("2025-02-01", tz="UTC")  # IEM navaid position fix (audit 2.1)
POINT_COLS = [
    "init_time",
    "lead_h",
    "valid_time",
    "member",
    "ilat",
    "ilon",
    "level_hpa",
    "t",
    "rh",
    "q",
    "icip",
    "icsev",
]

log = logging.getLogger("phase4")


def setup_logging():
    (DATA_DIR / "logs").mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    log.setLevel(logging.INFO)
    for h in (logging.FileHandler(DATA_DIR / "logs" / "phase4.log"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt)
        log.addHandler(h)


def rss_gb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e9  # bytes on macOS


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


# =========================================================================================== 1. features
def route_month(pts: pd.DataFrame, rc: pd.DataFrame) -> pd.DataFrame:
    cells = rc[["ilat", "ilon"]].drop_duplicates()
    runs = pts[["init_time", "lead_h", "valid_time"]].drop_duplicates()
    keys = runs.merge(cells, how="cross")
    prof = I.member_profiles(pts, keys)
    out = []
    for fl in I.SPAIN_FLS:
        p = float(thermo.flight_level_to_pressure(fl)) / 100.0
        s = I.summarise(I.member_indices(prof, np.full(len(keys), p)))
        out.append(keys.assign(fl=fl, p_hpa=p, **{k: v.astype("float32") for k, v in s.items()}))
    return pd.concat(out, ignore_index=True)


def build_features(force: bool = False) -> tuple[pd.DataFrame, pd.DataFrame]:
    fp, rp = WORK / "features.parquet", WORK / "route_features.parquet"
    if fp.is_file() and rp.is_file() and not force:
        return pd.read_parquet(fp), pd.read_parquet(rp)
    WORK.mkdir(parents=True, exist_ok=True)
    positions, _labels = I.scope_reports(PIREP_DIR)
    del _labels  # the colocation below receives positions only
    rc = I.route_cells()
    feats, routes = [], []
    files = sorted(POINTS_DIR.glob("????-??.parquet"))
    for f in files:
        t0 = time.time()
        pts = pd.read_parquet(f, columns=POINT_COLS)
        runs = pts[["init_time", "lead_h", "valid_time"]].drop_duplicates()
        m = I.match_valid_times(positions, runs, I.TOL_EXTRACT_H)
        m = m.loc[m["init_time"].isin(runs["init_time"].unique())]
        feats.append(I.colocate_month(pts, m))
        routes.append(route_month(pts, rc))
        log.info(
            "features %s: %d reports within +-2 h, %.0f s, max RSS %.2f GB",
            f.stem,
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
    route = pd.concat(routes, ignore_index=True)
    feat.to_parquet(fp, compression="zstd", index=False)
    route.to_parquet(rp, compression="zstd", index=False)
    manifest = {
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "points_files": {f.name: f.stat().st_size for f in files},
        "pirep_files": {p.name: sha(p) for p in sorted(PIREP_DIR.glob("????-??.parquet"))},
        "n_reports_in_scope": int(len(positions)),
        "n_feature_rows": int(len(feat)),
    }
    (RES / "input_manifest.json").write_text(json.dumps(manifest, indent=1))
    return feat, route


# ============================================================================================== 2. cases
def assemble(feat: pd.DataFrame, final: bool) -> tuple[pd.DataFrame, dict]:
    positions, labels = I.scope_reports(PIREP_DIR)
    lab = labels.merge(positions[["rid", "valid", "lat", "lon", "p_hpa"]], on="rid")
    if not final:  # test labels never reach a score without --final
        lab = lab.loc[lab["valid"] < I.TEST_START]
        feat = feat.loc[(feat["init_time"] < I.TEST_START) & (feat["valid_time"] < I.TEST_START)]
    cases = feat.merge(lab[["rid", "ice_int", "mog", "any"]], on="rid", how="left")
    assert final or cases["valid_time"].max() < I.TEST_START
    st = I.strata_frame(cases.assign(valid=cases["valid_time"]), "valid")
    cases = pd.concat([cases, st], axis=1)
    cases["season"] = cases["month"].map(I.SEASONS)
    cases["year"] = cases["valid_time"].dt.year
    cases["aircraft_class"] = I.aircraft_class(cases["aircraft"])
    cases["split"] = I.assign_split(cases["init_time"], cases["valid_time"], cases["valid"])
    # the report-time check is a pure guard: it must not move any case relative to the valid-time split
    assert (cases["split"].to_numpy() == I.assign_split(cases["init_time"], cases["valid_time"])).all()
    for ev in ("mog", "any"):
        cases[f"C_{ev}"] = I.walk_forward_climatology(lab, cases, ev)
    info = {"n_labelled_reports_for_C": int(len(lab)), "label_max_valid": str(lab["valid"].max())}
    return cases, info


def frame(cases: pd.DataFrame, event: str, tol_min: float = 60.0) -> pd.DataFrame:
    """Rows of one event: label defined, within the time tolerance, all ladder inputs present."""
    c = cases.loc[cases[event].notna() & (cases["dt_min"].abs() <= tol_min + 1e-9)]
    c = I.model_frame(c.assign(C=c[f"C_{event}"]))
    need = list(dict.fromkeys(I.L1_COLS + I.DL_COLS + ["ctrl_sp", "ens_f_sp1", "ens_f_sp2", "ctrl_pot"]))
    ok = np.isfinite(c[need].to_numpy(float)).all(axis=1)
    c = c.loc[ok].copy()
    c["y"] = c[event].astype(float)
    c["D"] = c["ctrl_sp"]
    c["E0"] = c["ens_f_sp1"] + c["ens_f_sp2"]
    c["N_mean"] = c["ens_icip_mean"]
    c["N_ctrl"] = c["ctrl_icip"]
    return c.reset_index(drop=True)


# ============================================================================================= 3. models
def fit_ladder(tr: pd.DataFrame, choices: dict, va: pd.DataFrame | None = None) -> dict:
    """Fit DL, L1, L2, L3 with frozen settings on ``tr``; returns fitted objects."""
    m = {
        "DL": I.fit_logistic(tr[I.DL_COLS], tr["y"], choices["DL"]["l2"]),
        "L1": I.fit_logistic(tr[I.L1_COLS], tr["y"], choices["L1"]["l2"]),
    }
    if "L2" in choices:
        g = choices["L2"]
        m["L2"] = I.GBM(
            backend=g["backend"], max_depth=g["max_depth"], min_samples_leaf=g["min_samples_leaf"]
        ).fit(tr[I.L1_COLS], tr["y"], n_iter=g["n_iter"])
    if "L3" in choices:
        n = choices["L3"]
        m["L3"] = I.NetClassifier(hidden=tuple(n["hidden"])).fit(
            tr[I.L1_COLS], tr["region_code"], tr["y"], epochs=n["epochs"]
        )
    return m


def predict_ladder(models: dict, df: pd.DataFrame, choices: dict) -> pd.DataFrame:
    out = pd.DataFrame(
        {
            "C": df["C"].to_numpy(),
            "D": df["D"].to_numpy(),
            "E0": df["E0"].to_numpy(),
            "N_mean": df["N_mean"].to_numpy(),
            "N_ctrl": df["N_ctrl"].to_numpy(),
        }
    )
    out["DL"] = models["DL"].predict_proba(df[I.DL_COLS])
    out["L1"] = models["L1"].predict_proba(df[I.L1_COLS])
    if "L2" in models:
        out["L2"] = models["L2"].predict_proba(df[I.L1_COLS])
    if "L3" in models:
        p, ps = models["L3"].predict_proba(df[I.L1_COLS], df["region_code"], per_seed=True)
        out["L3"] = p
        for k in range(ps.shape[0]):
            out[f"L3_seed{k}"] = ps[k]
    if "L4" in choices and all(k in out for k in ("L1", "L2", "L3")):
        w = np.asarray(choices["L4"]["weights"], float)
        out["L4"] = w[0] * out["L1"] + w[1] * out["L2"] + w[2] * out["L3"]
    return out


def validation_stage(feat: pd.DataFrame, route: pd.DataFrame) -> dict:
    cases, info = assemble(feat, final=False)
    exps, choices = [], {"gbm_backend": I.gbm_backend()}
    preds_val = {"_cases": cases}
    for event in ("mog", "any"):
        df = frame(cases, event)
        tr = df.loc[df["split"] == "train"].reset_index(drop=True)
        va = df.loc[df["split"] == "val"].reset_index(drop=True)
        log.info(
            "%s: train %d (%d yes), val %d (%d yes)",
            event,
            len(tr),
            int(tr["y"].sum()),
            len(va),
            int(va["y"].sum()),
        )
        ch = {}
        for lev, cols in (("DL", I.DL_COLS), ("L1", I.L1_COLS)):
            best = None
            for l2 in L2_GRID:
                p = I.fit_logistic(tr[cols], tr["y"], l2).predict_proba(va[cols])
                rec = {
                    "event": event,
                    "level": lev,
                    "setting": f"l2={l2:g}",
                    "val_logloss": I.log_loss(p, va["y"]),
                    "val_auc": I.weighted_auc(p, va["y"]),
                }
                exps.append(rec)
                if best is None or rec["val_logloss"] < best[0]:
                    best = (rec["val_logloss"], l2)
            ch[lev] = {"l2": best[1], "columns": cols}
        if event == "mog":
            best = None
            for g in GBM_GRID:
                gb = I.GBM(backend=choices["gbm_backend"], **g).fit(
                    tr[I.L1_COLS], tr["y"], va[I.L1_COLS], va["y"]
                )
                p = gb.predict_proba(va[I.L1_COLS])
                rec = {
                    "event": event,
                    "level": "L2",
                    "setting": f"{g} n_iter={gb.best_iter}",
                    "val_logloss": I.log_loss(p, va["y"]),
                    "val_auc": I.weighted_auc(p, va["y"]),
                }
                exps.append(rec)
                if best is None or rec["val_logloss"] < best[0]:
                    best = (
                        rec["val_logloss"],
                        {**g, "n_iter": gb.best_iter, "backend": choices["gbm_backend"]},
                    )
            ch["L2"] = best[1]
            best = None
            for h in NET_GRID:
                net = I.NetClassifier(hidden=h).fit(
                    tr[I.L1_COLS], tr["region_code"], tr["y"], va[I.L1_COLS], va["region_code"], va["y"]
                )
                p = net.predict_proba(va[I.L1_COLS], va["region_code"])
                rec = {
                    "event": event,
                    "level": "L3",
                    "setting": f"hidden={h} best_epochs={net.best_epochs}",
                    "val_logloss": I.log_loss(p, va["y"]),
                    "val_auc": I.weighted_auc(p, va["y"]),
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
            # validation predictions of the chosen settings, trained on 2023 only (early-stopped L2 / L3)
            g = ch["L2"]
            m = {
                "DL": I.fit_logistic(tr[I.DL_COLS], tr["y"], ch["DL"]["l2"]),
                "L1": I.fit_logistic(tr[I.L1_COLS], tr["y"], ch["L1"]["l2"]),
                "L2": I.GBM(
                    backend=g["backend"], max_depth=g["max_depth"], min_samples_leaf=g["min_samples_leaf"]
                ).fit(tr[I.L1_COLS], tr["y"], n_iter=g["n_iter"]),
                "L3": I.NetClassifier(hidden=tuple(ch["L3"]["hidden"])).fit(
                    tr[I.L1_COLS], tr["region_code"], tr["y"], epochs=ch["L3"]["epochs"]
                ),
            }
            pv = predict_ladder(m, va, {})
            ch["L4"] = choose_combination(pv, va, exps)
            pv = predict_ladder(m, va, ch)
            ch["delivered"] = choose_delivered(pv, va)
            preds_val["mog"] = (va, pv)
            canaries = run_canaries(tr, va, ch)
            canaries.to_csv(RES / "validation" / "canaries.csv", index=False)
        else:
            m = {
                "DL": I.fit_logistic(tr[I.DL_COLS], tr["y"], ch["DL"]["l2"]),
                "L1": I.fit_logistic(tr[I.L1_COLS], tr["y"], ch["L1"]["l2"]),
            }
            preds_val["any"] = (va, predict_ladder(m, va, {}))
        choices[event] = ch
    pd.DataFrame(exps).to_csv(RES / "experiments.csv", index=False)
    # route product threshold on development (2023-2024) cases
    dev = frame(cases, "mog")
    choices["route"] = choose_route_threshold(dev)
    # validation report with the same code path as the test (2024 only; figures to a scratch folder)
    evaluate(preds_val, choices, RES / "validation", WORK / "validation_img", route=None, final=False)
    counts(cases).to_csv(RES / "validation" / "counts_development.csv", index=False)
    choices.update(
        {
            "frozen_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "code_sha": {p.name: sha(p) for p in CODE_FILES},
            "assemble_info": info,
            "protocol": {
                "primary": "AUC ICE_MOG vs NEG, 850-400 hPa, CONUS, leads 24-48 h of 00 UTC, "
                "test inits 2025-01-01..2026-11-30; L1 vs C and L1 vs DL",
                "success": f"both paired AUC differences with 95% block-bootstrap interval > 0 "
                f"and L1 - max(C, DL) >= {SUCCESS_MARGIN}",
                "n_boot": N_BOOT,
                "blocks": "forecast run (init)",
                "tolerance_min": 60,
                "complexity_margin": COMPLEXITY_MARGIN,
                "refit": "frozen settings refit on 2023-2024 "
                "(train + validation) before the test; no refit during the test",
            },
        }
    )
    # Once the test has been opened the frozen record is never rewritten: a development rerun (e.g. after a
    # bug fix) writes its choices next to it, to be compared with the frozen ones.
    target = FROZEN if not OPENED.is_file() else RES / "frozen_choices_recheck.json"
    target.write_text(json.dumps(choices, indent=1, default=str))
    log.info("choices -> %s", target)
    return choices


def choose_combination(pv: pd.DataFrame, va: pd.DataFrame, exps: list) -> dict:
    """L4 weights: nested validation on the 2024 runs (two halves by alternating init).  Weights fitted on
    one half (simplex grid, minimum log loss) are scored on the other; they are kept only if they beat the
    simple mean in AUC on both halves, else the simple mean is used."""
    grid = I.simplex_grid(3, 0.1)
    P = pv[["L1", "L2", "L3"]].to_numpy()
    y = va["y"].to_numpy()
    inits = np.sort(va["init_time"].unique())
    half = va["init_time"].isin(inits[::2]).to_numpy()
    wins = []
    for fit_mask in (half, ~half):
        ll = [I.log_loss(P[fit_mask] @ w, y[fit_mask]) for w in grid]
        w = grid[int(np.argmin(ll))]
        ev = ~fit_mask
        a_w, a_m = I.weighted_auc(P[ev] @ w, y[ev]), I.weighted_auc(P[ev].mean(axis=1), y[ev])
        wins.append(a_w > a_m)
        exps.append(
            {
                "event": "mog",
                "level": "L4",
                "setting": f"nested weights {w.tolist()} vs mean",
                "val_logloss": I.log_loss(P[ev] @ w, y[ev]),
                "val_auc": a_w,
                "val_auc_mean": a_m,
            }
        )
    if all(wins):
        w = grid[int(np.argmin([I.log_loss(P @ w, y) for w in grid]))]
        return {"rule": "weights", "weights": w.tolist(), "nested_wins": wins}
    return {"rule": "simple mean", "weights": [1 / 3, 1 / 3, 1 / 3], "nested_wins": wins}


def choose_delivered(pv: pd.DataFrame, va: pd.DataFrame) -> dict:
    auc = {k: I.weighted_auc(pv[k], va["y"]) for k in ("L1", "L2", "L3", "L4")}
    best = "L1"
    for k in ("L2", "L3", "L4"):
        if auc[k] >= auc[best] + COMPLEXITY_MARGIN:
            best = k
    return {
        "level": best,
        "val_auc": auc,
        "rule": f"simplest level unless a later one is >= {COMPLEXITY_MARGIN} higher",
    }


def choose_route_threshold(dev: pd.DataFrame) -> dict:
    rows = []
    for u in I.POT_THRESHOLDS:
        f = dev[I.pot_frac_col(u)].to_numpy(float)
        yes = f >= ROUTE_F
        y = dev["y"].to_numpy(bool)
        rows.append({"u": u, "pody": float(yes[y].mean()), "podn": float((~yes[~y]).mean())})
    t = pd.DataFrame(rows)
    ok = t.loc[t["podn"] >= ROUTE_PODN_TARGET]
    u = float(ok["u"].min()) if len(ok) else float(t["u"].max())
    t.to_csv(RES / "validation" / "route_threshold.csv", index=False)
    return {"u": u, "f": ROUTE_F, "podn_target": ROUTE_PODN_TARGET, "dev_table": rows}


def run_canaries(tr: pd.DataFrame, va: pd.DataFrame, ch: dict) -> pd.DataFrame:
    """Leakage / validity canaries on development data (plan section 8)."""
    rng = np.random.default_rng(42)
    rows = []
    l1 = I.fit_logistic(tr[I.L1_COLS], tr["y"], ch["L1"]["l2"])
    base = I.weighted_auc(l1.predict_proba(va[I.L1_COLS]), va["y"])
    c_auc = I.weighted_auc(va["C"], va["y"])
    rows.append({"canary": "reference: L1 and C on validation", "auc": base, "auc_C": c_auc, "n": len(va)})
    # (a) training labels shuffled: globally (-> about 0.5: nothing leaks from the validation labels) and
    # within strata (-> only between-stratum information is left, so L1 should fall towards C).  The full C
    # stratum is tiny in 2023 (most strata hold one or two reports, so a shuffle there is nearly a no-op);
    # band x region x season is used as well and the share of reports in single-report strata is given.
    for name, cols in (
        ("global", []),
        ("C stratum (band x region x month x hour)", ["band", "region", "month", "hslot"]),
        ("band x region x season", ["band", "region", "season"]),
    ):
        trs = tr.copy()
        if cols:
            key = trs[cols].astype(str).agg("|".join, axis=1)
            single = float((key.map(key.value_counts()) == 1).mean())
            trs["y"] = trs.groupby(key)["y"].transform(lambda s: rng.permutation(s.to_numpy()))
        else:
            single = 0.0
            trs["y"] = rng.permutation(trs["y"].to_numpy())
        a = I.weighted_auc(
            I.fit_logistic(trs[I.L1_COLS], trs["y"], ch["L1"]["l2"]).predict_proba(va[I.L1_COLS]), va["y"]
        )
        rows.append(
            {
                "canary": f"training labels shuffled, {name}",
                "auc": a,
                "auc_C": c_auc,
                "n": len(va),
                "share_single_report_strata": single,
                "expect": "about 0.5" if not cols else "falls towards C (weak if strata are tiny)",
            }
        )
    # (b) forecast features permuted among reports of the same valid time (wrong place, right time)
    vb = va.copy()
    fc = [c for c in I.L1_COLS if c not in I.C_COVS]
    for _, idx in vb.groupby("valid_time").groups.items():
        idx = np.asarray(list(idx))
        vb.loc[idx, fc] = vb.loc[rng.permutation(idx), fc].to_numpy()
    b = I.weighted_auc(l1.predict_proba(vb[I.L1_COLS]), vb["y"])
    rows.append(
        {
            "canary": "forecast features permuted within valid time",
            "auc": b,
            "auc_C": c_auc,
            "n": len(va),
            "expect": "falls towards C",
        }
    )
    # (c) features from the run's other day (lead 24 <-> 48, same cell) where that cell was extracted
    other = va.set_index(["init_time", "lead_h", "ilat", "ilon"])[fc]
    other = other[~other.index.duplicated()]
    q = pd.MultiIndex.from_arrays(
        [va["init_time"], va["lead_h"].map({24: 48, 48: 24}).fillna(-1).astype(int), va["ilat"], va["ilon"]]
    )
    k = other.index.get_indexer(q)
    sub = va.loc[k >= 0].copy()
    if len(sub) > 50 and sub["y"].nunique() == 2:
        sub_true = I.weighted_auc(l1.predict_proba(sub[I.L1_COLS]), sub["y"])
        sub[fc] = other.iloc[k[k >= 0]].to_numpy()
        c24 = I.weighted_auc(l1.predict_proba(sub[I.L1_COLS]), sub["y"])
        rows.append(
            {
                "canary": "features shifted 24 h (same cell, other lead)",
                "auc": c24,
                "auc_true_subset": sub_true,
                "auc_C": I.weighted_auc(sub["C"], sub["y"]),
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
def auc_table(
    df: pd.DataFrame, preds: pd.DataFrame, levels, pairs, n_boot, seed=0, subset="all", event="mog"
):
    y = df["y"].to_numpy()
    b = I.bootstrap_auc(
        {k: preds[k].to_numpy() for k in levels},
        y,
        pd.factorize(df["init_time"])[0],
        pairs=pairs,
        n_boot=n_boot,
        seed=seed,
    )
    et, nb = I.event_times(df["valid_time"], y), b["n_blocks"]
    nr = et < MIN_EVENT_TIMES or nb < MIN_BLOCKS
    m = [
        {
            "event": event,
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
            "event": event,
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
    """Pointwise 95 % band of PODy as a function of 1 - PODn over block-bootstrap resamples."""
    grid = np.linspace(0, 1, 101) if grid is None else grid
    y = np.asarray(y, bool)
    W, inv, nb = I.boot_weights(blocks, n_boot, seed)
    s = np.asarray(score, float)
    order = np.argsort(-s, kind="stable")
    yy, ii = y[order], inv[order]
    ss = s[order]
    last = np.r_[np.flatnonzero(np.diff(ss) != 0), len(ss) - 1]
    curves = []
    for w in W:
        ww = w[ii]
        tp = np.cumsum(ww * yy)[last]
        fp = np.cumsum(ww * ~yy)[last]
        H, F = np.r_[0, tp / tp[-1]], np.r_[0, fp / fp[-1]]
        curves.append(np.interp(grid, F, H))
    c = np.array(curves)
    return grid, np.quantile(c, 0.025, axis=0), np.quantile(c, 0.975, axis=0)


def evaluate(preds_by_event: dict, choices: dict, outdir: Path, imgdir: Path, route, final: bool) -> dict:
    """All tables (and figures) for one evaluation set (2024 validation or the 2025-2026 test)."""
    outdir.mkdir(parents=True, exist_ok=True)
    imgdir.mkdir(parents=True, exist_ok=True)
    n_boot = N_BOOT if final else 1000
    preds_by_event = {
        k: (v if k == "_cases" else (v[0].reset_index(drop=True), v[1].reset_index(drop=True)))
        for k, v in preds_by_event.items()
    }
    df, pr = preds_by_event["mog"]
    deliv = choices["mog"]["delivered"]["level"]
    have = [k for k in ("C", "D", "E0", "DL", "L1", "L2", "L3", "L4") if k in pr]
    primary_pairs = [("L1", "C"), ("L1", "DL")]
    sec_pairs = [("E0", "D")] + [(k, "L1") for k in ("L2", "L3", "L4") if k in pr]
    met, dif, boot = auc_table(df, pr, have, primary_pairs + sec_pairs, n_boot)
    dif["role"] = [
        "primary" if (a, b) in primary_pairs else "secondary" for a, b in (p.split("-") for p in dif["pair"])
    ]
    # N only where ICIP exists (p <= 800 hPa): L1 and N on the same rows
    sub = (
        (df["p_hpa"] <= I.ICIP_P_MAX_HPA).to_numpy()
        & np.isfinite(pr["N_mean"].to_numpy())
        & np.isfinite(pr["N_ctrl"].to_numpy())
    )
    m2, d2, _ = auc_table(
        df.loc[sub].reset_index(drop=True),
        pr.loc[sub].reset_index(drop=True),
        ["N_ctrl", "N_mean", "L1", "C"],
        [("L1", "N_mean"), ("N_mean", "N_ctrl")],
        n_boot,
        subset="p<=800 hPa (ICIP domain)",
    )
    d2["role"] = "secondary"
    met, dif = pd.concat([met, m2]), pd.concat([dif, d2])
    # ICE_ANY
    if "any" in preds_by_event:
        dfa, pra = preds_by_event["any"]
        m3, d3, _ = auc_table(
            dfa, pra, ["C", "D", "E0", "DL", "L1"], [("L1", "C"), ("L1", "DL")], n_boot, event="any"
        )
        d3["role"] = "secondary"
        met, dif = pd.concat([met, m3]), pd.concat([dif, d3])
    # strata
    strata_rows, strata_diffs = [], []
    df2 = df.assign(
        pos_period=np.where(df["valid_time"] < POS_FIX, "before 2025-02", "from 2025-02"),
        envelope=np.where((df["ctrl_t"] > -20) & (df["ctrl_t"] < 0), "-20<T<0 (control)", "outside"),
        hslot=df["hslot"].astype(str) + " UTC",
    )
    for var in (
        "region",
        "band",
        "hslot",
        "season",
        "year",
        "aircraft_class",
        "envelope",
        "lead_h",
        "pos_period",
    ):
        for val, idx in df2.groupby(var).groups.items():
            idx = np.asarray(list(idx))
            d, p = df2.loc[idx].reset_index(drop=True), pr.loc[idx].reset_index(drop=True)
            if d["y"].nunique() < 2:
                continue
            levels = ["C", "DL", "L1"] + ([deliv] if deliv != "L1" else [])
            mm, dd, _ = auc_table(
                d, p, levels, [("L1", "C"), ("L1", "DL")], N_BOOT_STRATA, subset=f"{var}={val}"
            )
            mm["stratum_var"], mm["stratum"] = var, str(val)
            dd["stratum_var"], dd["stratum"], dd["role"] = var, str(val), "secondary"
            strata_rows.append(mm)
            strata_diffs.append(dd)
    by_stratum = pd.concat(strata_rows, ignore_index=True)
    sdiff = pd.concat(strata_diffs, ignore_index=True)
    # mean of region strata (reporting bias check)
    reg = by_stratum.loc[(by_stratum["stratum_var"] == "region") & ~by_stratum["nr"]]
    mean_strata = reg.groupby("level")["auc"].mean().rename("mean_of_region_aucs").reset_index()
    alld = pd.concat([dif, sdiff], ignore_index=True)
    secm = (alld["role"] == "secondary") & ~alld["nr"].astype(bool)
    alld["bh_reject_q05"] = False
    alld.loc[secm, "bh_reject_q05"] = benjamini_hochberg(alld.loc[secm, "p_boot"].to_numpy(), 0.05)
    # PODy at fixed PODn, economic value
    pod_rows, val_rows = [], []
    for k in ["C", "DL", "L1"] + ([deliv] if deliv != "L1" else []):
        for t in PODN_FIXED:
            pod_rows.append({"level": k, "podn": t, "pody": I.pody_at_podn(pr[k], df["y"], t)})
        for s in FREQS:
            v = I.value_envelope(pr[k], df["y"], s, ALPHAS)
            val_rows += [
                {"level": k, "assumed_frequency": s, "alpha": a, "value_envelope": x}
                for a, x in zip(ALPHAS, v)
            ]
    pod, val = pd.DataFrame(pod_rows), pd.DataFrame(val_rows)
    # Brier / reliability (inside the PIREP sample only)
    rel = []
    bri = []
    for k in ["C", "DL", "L1"] + ([deliv] if deliv != "L1" else []):
        t = reliability_table(pr[k].to_numpy(), df["y"].to_numpy())
        rel.append(t.assign(level=k))
        bri.append(
            {
                "level": k,
                "brier_in_pirep_sample": brier(pr[k].to_numpy(), df["y"].to_numpy()),
                "mean_forecast": float(pr[k].mean()),
                "yes_fraction_in_sample": float(df["y"].mean()),
            }
        )
    rel = pd.concat(rel, ignore_index=True)
    # sensitivities: time tolerance and 3 x 3 maximum (raw ensemble scores, no refit)
    sens = sensitivities(preds_by_event.get("_cases"), df, pr, choices)
    # ROC points
    roc = pd.concat(
        [
            I.roc_points(pr[k], df["y"]).assign(level=k)
            for k in ["C", "D", "E0", "DL", "L1", deliv]
            if k in pr
        ],
        ignore_index=True,
    ).drop_duplicates()
    seeds = None
    if "L3_seed0" in pr:
        sa = [I.weighted_auc(pr[f"L3_seed{k}"], df["y"]) for k in range(5)]
        seeds = pd.DataFrame({"seed": range(5), "auc": sa})
    # write
    met.to_csv(outdir / "metrics.csv", index=False)
    alld.to_csv(outdir / "paired_differences.csv", index=False)
    by_stratum.to_csv(outdir / "by_stratum.csv", index=False)
    mean_strata.to_csv(outdir / "mean_of_strata.csv", index=False)
    pod.to_csv(outdir / "pody_at_podn.csv", index=False)
    val.to_csv(outdir / "economic_value.csv", index=False)
    rel.to_csv(outdir / "reliability_in_sample.csv", index=False)
    pd.DataFrame(bri).to_csv(outdir / "brier_in_sample.csv", index=False)
    roc.to_csv(outdir / "roc.csv", index=False)
    if sens is not None:
        sens.to_csv(outdir / "sensitivities.csv", index=False)
    if seeds is not None:
        seeds.to_csv(outdir / "seed_spread.csv", index=False)
    prim = dif.loc[dif["role"] == "primary"].set_index("pair")
    aucs = met.loc[(met["subset"] == "all") & (met["event"] == "mog")].set_index("level")["auc"]
    adv = aucs["L1"] - max(aucs["C"], aucs["DL"])
    success = bool((prim["lo"] > 0).all() and adv >= SUCCESS_MARGIN)
    partial = bool(prim.loc["L1-C", "lo"] > 0 and not success)
    verdict = (
        "success"
        if success
        else "partial success (beats C, not DL or not by the margin)"
        if partial
        else "stop: negative result (does not beat C)"
        if prim.loc["L1-C", "lo"] <= 0 and prim.loc["L1-C", "d"] <= 0
        else "not established (interval of L1 - C includes 0)"
    )
    summary = {
        "stage": "test" if final else "validation (2024)",
        "n_cases": int(len(df)),
        "n_yes": int(df["y"].sum()),
        "n_no": int((1 - df["y"]).sum()),
        "n_runs": int(df["init_time"].nunique()),
        "event_times": I.event_times(df["valid_time"], df["y"]),
        "auc": {k: float(v) for k, v in aucs.items()},
        "primary": {
            k: {kk: float(prim.loc[k, kk]) for kk in ("d", "lo", "hi", "frac_a_better")} for k in prim.index
        },
        "advantage_over_best_reference": float(adv),
        "success_margin": SUCCESS_MARGIN,
        "verdict": verdict,
        "delivered_level": deliv,
    }
    (outdir / "summary.json").write_text(json.dumps(summary, indent=1, default=float))
    try:
        figures(df, pr, met, by_stratum, val, roc, choices, route, imgdir, boot, final)
    except Exception as exc:  # noqa: BLE001  (tables are written first; a figure bug must not lose them)
        log.exception("figures failed: %s", exc)
    return summary


def sensitivities(cases_all, df, pr, choices):
    if cases_all is None:
        return None
    rows = []
    for tol in (30, 60, 120):
        d = frame(cases_all, "mog", tol_min=tol)
        d = d.loc[d["split"] == df["split"].iloc[0]]
        for k in ("E0", "ens_pot_mean", "C"):
            sc = d[k] if k != "C" else d["C"]
            rows.append(
                {
                    "sensitivity": f"time tolerance +-{tol} min",
                    "score": k,
                    "auc": I.weighted_auc(sc, d["y"]),
                    "n": len(d),
                    "n_yes": int(d["y"].sum()),
                }
            )
        m = choices.get("_models")
        if m is not None:
            rows.append(
                {
                    "sensitivity": f"time tolerance +-{tol} min",
                    "score": "L1 (frozen)",
                    "auc": I.weighted_auc(m["L1"].predict_proba(d[I.L1_COLS]), d["y"]),
                    "n": len(d),
                    "n_yes": int(d["y"].sum()),
                }
            )
    for k in ("ens_pot_mean", "ens_f_sp1", "ctrl_pot"):
        rows.append(
            {
                "sensitivity": "nearest cell",
                "score": k,
                "auc": I.weighted_auc(df[k], df["y"]),
                "n": len(df),
                "n_yes": int(df["y"].sum()),
            }
        )
        rows.append(
            {
                "sensitivity": "maximum over 3 x 3 cells",
                "score": k,
                "auc": I.weighted_auc(df[f"nb_max_{k}"], df["y"]),
                "n": len(df),
                "n_yes": int(df["y"].sum()),
            }
        )
    return pd.DataFrame(rows)


def counts(cases: pd.DataFrame) -> pd.DataFrame:
    c = cases.loc[cases["dt_min"].abs() <= 60].copy()
    c["label"] = c["ice_int"].astype("string").fillna("none")
    c["mog_class"] = np.where(
        c["mog"] == 1, "MOD+", np.where(c["mog"] == 0, "NEG", "outside (TRACE/LGT/UNK)")
    )
    return c.groupby(["split", "year", "band", "hslot", "mog_class"]).size().rename("reports").reset_index()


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
    "D": "#c7a76c",
    "E0": "#a6761d",
    "N_mean": "#7570b3",
    "N_ctrl": "#b3b0d9",
    "DL": "#1b9e77",
    "L1": "#d95f02",
    "L2": "#e7298a",
    "L3": "#66a61e",
    "L4": "#386cb0",
}


def figures(df, pr, met, by_stratum, val, roc, choices, route, imgdir, boot, final):
    plt = _style()
    pre = "phase4_" if final else "val_"
    # headline: ROC with bands + Spain route section
    headline_figure(df, pr, met, choices, route, imgdir / f"{pre}headline.png", final, plt)
    # ladder
    fig, ax = plt.subplots(figsize=(8, 3.6))
    rows = met.loc[met["event"] == "mog"].copy()
    rows["name"] = rows["level"] + np.where(rows["subset"] == "all", "", " (p<=800)")
    order = [
        ("C", "all"),
        ("D", "all"),
        ("N_ctrl", "p<=800 hPa (ICIP domain)"),
        ("N_mean", "p<=800 hPa (ICIP domain)"),
        ("E0", "all"),
        ("DL", "all"),
        ("L1", "all"),
        ("L2", "all"),
        ("L3", "all"),
        ("L4", "all"),
    ]
    xs = 0
    for lev, sub in order:
        r = rows.loc[(rows["level"] == lev) & (rows["subset"] == sub)]
        if r.empty:
            continue
        r = r.iloc[0]
        ax.errorbar(
            xs,
            r["auc"],
            yerr=[[r["auc"] - r["lo"]], [r["hi"] - r["auc"]]],
            fmt="o",
            color=COL.get(lev, "k"),
            capsize=3,
        )
        ax.text(xs, r["hi"] + 0.005, f"{r['auc']:.3f}", ha="center", fontsize=7)
        xs += 1
    names = [
        lev + ("*" if "p<=800" in sub else "")
        for lev, sub in order
        if not rows.loc[(rows["level"] == lev) & (rows["subset"] == sub)].empty
    ]
    ax.set_xticks(range(len(names)))
    ax.set_xticklabels(names)
    ax.set_ylabel("AUC (95 % block bootstrap)")
    ax.set_title("Ladder, ICE_MOG vs NEG (* = only reports at p <= 800 hPa, where GEFS ICIP exists)")
    fig.tight_layout()
    fig.savefig(imgdir / f"{pre}ladder.png")
    plt.close(fig)
    # by stratum
    vars_ = ["region", "band", "hslot", "season", "aircraft_class"]
    fig, axes = plt.subplots(1, len(vars_), figsize=(14, 3.6), sharey=True)
    for ax, v in zip(axes, vars_):
        b = by_stratum.loc[by_stratum["stratum_var"] == v]
        strata = list(dict.fromkeys(b["stratum"]))
        for j, lev in enumerate(["C", "DL", "L1"]):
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
        ax.set_xticklabels(strata, rotation=45, ha="right", fontsize=7)
        ax.set_title(v)
    axes[0].set_ylabel("AUC (x = n/r: < 20 event times or < 30 runs)")
    axes[0].legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(imgdir / f"{pre}by_stratum.png")
    plt.close(fig)
    # economic value
    fig, axes = plt.subplots(1, len(FREQS), figsize=(13, 3.2), sharey=True)
    for ax, s in zip(axes, FREQS):
        for lev in val["level"].unique():
            r = val.loc[(val["level"] == lev) & (val["assumed_frequency"] == s)]
            ax.plot(r["alpha"], r["value_envelope"], color=COL.get(lev, "k"), label=lev)
        ax.set_ylim(-0.05, 1)
        ax.set_xscale("log")
        ax.set_title(f"assumed frequency s = {s}")
        ax.set_xlabel("cost/loss ratio")
    axes[0].set_ylabel("relative value (envelope)")
    axes[0].legend(fontsize=7)
    fig.suptitle(
        "Economic value from (PODy, PODn) at assumed frequencies: the real frequency of icing is unknown",
        fontsize=9,
    )
    fig.tight_layout()
    fig.savefig(imgdir / f"{pre}value.png")
    plt.close(fig)
    # report map
    fig, ax = plt.subplots(figsize=(8, 4.2))
    for yv, c, lab in ((0, "#7f7f7f", "NEG"), (1, "#d95f02", "MOD+")):
        d = df.loc[df["y"] == yv]
        ax.scatter(d["lon"], d["lat"], s=3, color=c, alpha=0.5, label=f"{lab} ({len(d)})")
    for x in (-114, -102, -90):
        ax.axvline(x, color="k", lw=0.5, ls="--")
    ax.plot([-102, -66], [37, 37], color="k", lw=0.5, ls="--")
    ax.set_xlim(-125, -66)
    ax.set_ylim(24, 50)
    ax.set_xlabel("longitude")
    ax.set_ylabel("latitude")
    ax.set_title(
        "Where the verifying reports are (dashed: the six regions); reports follow traffic, not weather"
    )
    ax.legend(markerscale=4, fontsize=8)
    fig.tight_layout()
    fig.savefig(imgdir / f"{pre}reports_map.png")
    plt.close(fig)
    # two cases
    try:
        _cases_figure(df, pr, imgdir / f"{pre}cases.png", plt)
    except Exception as exc:  # noqa: BLE001
        log.warning("cases figure failed: %s", exc)


def headline_figure(df, pr, met, choices, route, path, final, plt):
    """ROC curves with bands (left) and the Spanish route section (right), laid out with explicit axes
    positions (no tight_layout) and checked for clipped or overlapping text (:func:`layout_problems`)."""
    import textwrap

    deliv = choices["mog"]["delivered"]["level"]
    blocks = pd.factorize(df["init_time"])[0]
    fig = plt.figure(figsize=(13, 6.6))
    ax = fig.add_axes([0.06, 0.20, 0.36, 0.62])
    m = met.loc[(met["subset"] == "all") & (met["event"] == "mog")].set_index("level")
    for k in dict.fromkeys(["C", "DL", "L1", deliv]):
        g, lo, hi = roc_band(pr[k], df["y"], blocks)
        r = I.roc_points(pr[k], df["y"])
        ax.fill_between(g, lo, hi, color=COL[k], alpha=0.15, lw=0)
        ax.plot(
            1 - r["podn"],
            r["pody"],
            color=COL[k],
            lw=1.6,
            label=f"{k}  AUC {m.loc[k, 'auc']:.3f} [{m.loc[k, 'lo']:.3f}, {m.loc[k, 'hi']:.3f}]",
        )
    ax.plot([0, 1], [0, 1], color="k", lw=0.6, ls=":")
    ax.set_xlabel("1 - PODn (share of NEG reports flagged)")
    ax.set_ylabel("PODy (share of MOD+ reports flagged)")
    period = "test 2025-01..2026-11" if final else "validation 2024"
    ax.set_title(
        f"ICE_MOG vs NEG: CONUS PIREPs, 850-400 hPa, leads 24-48 h\n{period}: {len(df)} reports "
        f"({int(df['y'].sum())} MOD+), {df['init_time'].nunique()} runs\n"
        f"shaded: 95 % block-bootstrap bands",
        fontsize=9,
        loc="left",
    )
    ax.legend(loc="lower right", fontsize=8)
    footer = []
    if route is not None:
        footer = _route_panels(fig, route, choices)
    else:
        a2 = fig.add_axes([0.50, 0.20, 0.38, 0.62])
        a2.text(0.5, 0.5, "Spain route section: test figure only", ha="center", va="center")
        a2.set_axis_off()
    lines = []
    for t in footer:
        lines += textwrap.wrap(t, 150)
    for i, t in enumerate(lines):
        fig.text(0.02, 0.075 - 0.028 * i, t, ha="left", va="bottom", fontsize=7.5, style="italic")
    probs = layout_problems(fig)
    if probs:
        log.warning("headline layout: %s", probs)
    fig.savefig(path)
    plt.close(fig)
    return probs


def layout_problems(fig) -> list[str]:
    """Clipped texts and overlaps (rendered extents, pixels): text over text, text over an axes it does
    not belong to, and axes over axes (the colorbar included)."""
    fig.canvas.draw()
    rend = fig.canvas.get_renderer()
    W, H = fig.bbox.width, fig.bbox.height
    texts, boxes = [], []
    for k, ax in enumerate(fig.axes):
        boxes.append((k, f"axes {ax.get_label() or k}", ax.get_window_extent(rend)))
        for t in (ax.title, ax._left_title, ax._right_title, ax.xaxis.label, ax.yaxis.label):
            if t.get_text():
                texts.append((k, f"'{t.get_text()[:40]}'", t.get_window_extent(rend)))
    for t in fig.texts:
        if t.get_text():
            texts.append((-1, f"'{t.get_text()[:40]}'", t.get_window_extent(rend)))

    def ov(a, b):
        return min(a.x1, b.x1) - max(a.x0, b.x0) > 1 and min(a.y1, b.y1) - max(a.y0, b.y0) > 1

    out = [f"{n} clipped" for _, n, bb in texts if bb.x0 < 0 or bb.y0 < 0 or bb.x1 > W or bb.y1 > H]
    for i, (_, n1, b1) in enumerate(texts):
        out += [f"{n1} overlaps {n2}" for _, n2, b2 in texts[i + 1 :] if ov(b1, b2)]
        out += [f"{n1} overlaps {n2}" for k2, n2, b2 in boxes if k2 != texts[i][0] and ov(b1, b2)]
    for i, (_, n1, b1) in enumerate(boxes):
        out += [f"{n1} overlaps {n2}" for _, n2, b2 in boxes[i + 1 :] if ov(b1, b2)]
    return out


def _route_panels(fig, route, choices) -> list[str]:
    """Three route sections in the right column plus a colorbar in its own axes; returns footer lines."""
    u = choices["route"]["u"]
    col = I.pot_frac_col(u)
    # Illustration only (Spain is not verified): the run, among the last year's, with the largest mean
    # member fraction along the three routes at lead 36 h. Chosen from the forecast alone, no label involved.
    lead = 36
    last = route["init_time"].max()
    recent = route.loc[(route["lead_h"] == lead) & (route["init_time"] > last - pd.Timedelta(days=365))]
    init = recent.groupby("init_time")[col].mean().idxmax()
    r = route.loc[(route["init_time"] == init) & (route["lead_h"] == lead)]
    rc = I.route_cells()
    x0, w, h, gap, top = 0.52, 0.36, 0.155, 0.08, 0.82
    im = None
    for j, name in enumerate(["LEMD-LEBL", "LEMD-LEMG", "LEMD-GCLP"]):
        ax = fig.add_axes([x0, top - (j + 1) * h - j * gap, w, h], label=f"route {name}")
        pts = rc.loc[rc["route"] == name].sort_values("k")
        z = np.full((len(I.SPAIN_FLS), len(pts)), np.nan)
        for i, fl in enumerate(I.SPAIN_FLS):
            rr = r.loc[r["fl"] == fl].set_index(["ilat", "ilon"])[col]
            z[i] = rr.reindex(pd.MultiIndex.from_frame(pts[["ilat", "ilon"]])).to_numpy()
        im = ax.pcolormesh(
            pts["dist_km"].to_numpy(),
            np.arange(len(I.SPAIN_FLS)),
            z,
            vmin=0,
            vmax=1,
            cmap="Blues",
            shading="nearest",
        )
        ax.set_yticks(range(len(I.SPAIN_FLS)))
        ax.set_yticklabels([f"FL{fl:03d}" for fl in I.SPAIN_FLS], fontsize=7)
        ax.tick_params(axis="x", labelsize=7)
        ax.set_title(f"{name} (great circle, not an ATS route)", fontsize=8, loc="left")
        ax.grid(False)
        if j == 2:
            ax.set_xlabel("distance from LEMD (km)", fontsize=8)
    bottom = top - 3 * h - 2 * gap
    cax = fig.add_axes([x0 + w + 0.015, bottom, 0.012, top - bottom], label="colorbar")
    cb = fig.colorbar(im, cax=cax)
    cb.set_label(f"fraction of members with FIP-like potential >= {u:g}", fontsize=8)
    pody = choices.get("_route_test", {}).get("pody", np.nan)
    podn = choices.get("_route_test", {}).get("podn", np.nan)
    return [
        f"Right: GEFS 00 UTC {pd.Timestamp(init):%Y-%m-%d} + {lead} h, the run of the last year with "
        f"the most "
        f"forecast icing on these routes (an illustration). Rule 'fraction >= {ROUTE_F}': PODy {pody:.2f}, "
        f"PODn {podn:.2f} on US test PIREPs.",
        f"{I.SPAIN_SENTENCE}.",
    ]


def _cases_figure(df, pr, path, plt):
    """Two MOD+ cases: the one the frozen L1 ranked highest and the one it ranked lowest (a hit and a miss),
    with the member profiles of T and RHw at the report's cell."""
    yes = df.loc[df["y"] == 1].assign(p=pr.loc[df["y"] == 1, "L1"].to_numpy())
    picks = [
        ("highest L1 probability among MOD+ reports", yes.sort_values("p").iloc[-1]),
        ("lowest L1 probability among MOD+ reports", yes.sort_values("p").iloc[0]),
    ]
    fig, axes = plt.subplots(1, 2, figsize=(10, 4.2), sharey=True)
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
        pts = pts.loc[pts["init_time"] == c["init_time"]]
        lev_pa = pts["level_hpa"].to_numpy(float) * 100
        rhw = 100 * thermo.rh_liquid_from_q(pts["t"].to_numpy(float), pts["q"].to_numpy(float), lev_pa)
        pts = pts.assign(tc=pts["t"] - 273.15, rhw=rhw)
        ax2 = ax.twiny()
        for _, g in pts.groupby("member"):
            g = g.sort_values("level_hpa")
            ax.plot(g["tc"], g["level_hpa"], color="#d95f02", alpha=0.25, lw=0.8)
            ax2.plot(g["rhw"], g["level_hpa"], color="#1f78b4", alpha=0.25, lw=0.8)
        ax.axhline(c["p_hpa"], color="k", lw=1, ls="--")
        ax.axvspan(-20, 0, color="#d95f02", alpha=0.06)
        ax.set_xlabel("T (degC), orange; shaded: -20..0 degC", color="#d95f02")
        ax2.set_xlabel("RH over water (%), blue", color="#1f78b4")
        ax2.set_xlim(0, 105)
        ax.set_title(
            f"{title}\n{pd.Timestamp(c['valid'] if 'valid' in c else c['valid_time']):%Y-%m-%d %H:%M} UTC, "
            f"{c['lat']:.1f}N {abs(c['lon']):.1f}W, FL{int(c['fl_ft'] / 100):03d} ({c['aircraft']}); "
            f"L1 p = {c['p']:.3f}, C = {c['C']:.3f}",
            fontsize=8,
        )
    axes[0].set_ylabel("pressure (hPa)")
    axes[0].invert_yaxis()
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


# ================================================================================================= final
def final_guard(rerun: bool) -> tuple[Path, dict]:
    """Check that the test may be opened (and with which choices file) before anything is loaded."""
    opened = json.loads(OPENED.read_text()) if OPENED.is_file() else {"runs": []}
    if opened["runs"] and not rerun:
        raise SystemExit(
            "the test was already opened (results/phase4/test_opened.json); use --rerun-final (once, "
            "with frozen_choices_recheck.json)"
        )
    if rerun:
        if len(opened["runs"]) >= 2:
            raise SystemExit(
                "--rerun-final was already used once (test_opened.json): refusing a third opening"
            )
        src = RES / "frozen_choices_recheck.json"
        rec = json.loads(src.read_text()) if src.is_file() else {}
        if not rec.get("frozen_at") or not rec.get("code_sha"):
            raise SystemExit(
                "--rerun-final needs results/phase4/frozen_choices_recheck.json with frozen_at and code_sha"
            )
    else:
        src = FROZEN
        if not src.is_file():
            raise SystemExit("no frozen_choices.json: run the validation stage first")
    return src, opened


def final_stage(feat: pd.DataFrame, route: pd.DataFrame, rerun: bool) -> dict:
    """The closed test. First opening: choices from ``frozen_choices.json``. ``--rerun-final`` (allowed once):
    choices from ``frozen_choices_recheck.json``, which must carry ``frozen_at`` and ``code_sha`` (the
    development rerun after the G3 boundary fix, frozen before any test number was seen for its choices)."""
    src, opened = final_guard(rerun)
    ch = json.loads(src.read_text())
    now = {p.name: sha(p) for p in CODE_FILES}
    if now != ch["code_sha"]:
        log.warning("code changed since the choices were frozen: %s vs %s", now, ch["code_sha"])
    opened["runs"].append(
        {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "choices_file": src.name,
            "code_sha": now,
            "frozen_code_sha": ch["code_sha"],
            "reason": "first opening"
            if not rerun
            else "G3 fix: train/validation boundary embargo changed the "
            "L2 / L3 settings and the delivered level (L1, DL, C unchanged)",
        }
    )
    OPENED.write_text(json.dumps(opened, indent=1))
    cases, info = assemble(feat, final=True)
    preds = {"_cases": cases}
    for event in ("mog", "any"):
        df = frame(cases, event)
        dev = df.loc[df["split"].isin(["train", "embargo_train", "val"])]
        te = df.loc[df["split"] == "test"].reset_index(drop=True)
        c = ch[event]
        models = fit_ladder(dev, c)
        pr = predict_ladder(models, te, c)
        preds[event] = (te, pr)
        if event == "mog":
            ch["_models"] = models
            te_pred = te.assign(
                **{f"pred_{k}": pr[k].to_numpy() for k in pr.columns if not k.startswith("L3_seed")}
            )
            keep = ["rid", "init_time", "lead_h", "valid_time", "p_hpa", "band", "region", "y"] + [
                k for k in te_pred if k.startswith("pred_")
            ]
            te_pred[keep].to_parquet(WORK / "test_predictions.parquet", index=False)
            ru = ch["route"]["u"]
            yes = te[I.pot_frac_col(ru)].to_numpy(float) >= ROUTE_F
            y = te["y"].to_numpy(bool)
            ch["_route_test"] = {"pody": float(yes[y].mean()), "podn": float((~yes[~y]).mean())}
            # domain check of the route product and of L1's ensemble predictors
            domain_check(dev, route).to_csv(RES / "domain_check.csv", index=False)
    summary = evaluate(preds, ch, RES, IMG, route=route, final=True)
    counts(cases).to_csv(RES / "counts.csv", index=False)
    summary["route_rule_test"] = ch["_route_test"]
    summary["assemble_info"] = info
    (RES / "summary.json").write_text(json.dumps(summary, indent=1, default=float))
    readme_tables(summary)
    return summary


def figures_from_results(feat: pd.DataFrame, route: pd.DataFrame) -> None:
    """Redraw the test figures from the saved test predictions and tables (no refit, no new score)."""
    ch = json.loads(FROZEN.read_text())
    summ = json.loads((RES / "summary.json").read_text())
    ch["_route_test"] = summ["route_rule_test"]
    tp = pd.read_parquet(WORK / "test_predictions.parquet")
    cols = ["rid", "valid", "lat", "lon", "fl_ft", "aircraft", "ilat", "ilon"]
    df = tp.merge(feat[cols], on="rid", how="left").reset_index(drop=True)
    pr = pd.DataFrame({c[5:]: df[c].to_numpy() for c in df.columns if c.startswith("pred_")})
    df["C"] = pr["C"]
    met = pd.read_csv(RES / "metrics.csv")
    by_stratum = pd.read_csv(RES / "by_stratum.csv")
    val = pd.read_csv(RES / "economic_value.csv")
    roc = pd.read_csv(RES / "roc.csv")
    figures(df, pr, met, by_stratum, val, roc, ch, route, IMG, None, final=True)


def domain_check(dev: pd.DataFrame, route: pd.DataFrame) -> pd.DataFrame:
    """Share of Iberian route cases whose ensemble predictors fall inside the 1-99 % range of the training
    (development) rows.  A domain check, not skill."""
    cols = [
        "ens_pot_mean",
        "ens_pot_sd",
        "ens_f_sp1",
        "ens_f_sp2",
        "ens_icip_mean",
        "ens_t_mean",
        "ens_rhw_mean",
    ]
    q = dev[cols].quantile([0.01, 0.99])
    rows = []
    rc = I.route_cells()
    for name, g in rc.groupby("route"):
        cells = g[["ilat", "ilon"]].drop_duplicates()
        r = route.merge(cells, on=["ilat", "ilon"])
        for fl, rr in r.groupby("fl"):
            rec = {"route": name, "fl": int(fl), "n": len(rr)}
            inside_all = np.ones(len(rr), bool)
            for c in cols:
                v = rr[c].to_numpy(float)
                ins = (v >= q.loc[0.01, c]) & (v <= q.loc[0.99, c]) | (
                    ~np.isfinite(v) & (c == "ens_icip_mean")
                )
                rec[f"inside_{c}"] = float(np.mean(ins))
                inside_all &= ins
            rec["inside_all"] = float(np.mean(inside_all))
            rows.append(rec)
    return pd.DataFrame(rows)


def readme_tables(summary: dict):
    met = pd.read_csv(RES / "metrics.csv")
    dif = pd.read_csv(RES / "paired_differences.csv")
    lines = ["# Phase 4 tables (generated by scripts/phase4_icing.py --final; test 2025-01..2026-11)", ""]
    m = met.loc[met["event"] == "mog"]
    lines += ["| level | subset | AUC | 95 % CI | n (MOD+/NEG) |", "|---|---|---|---|---|"]
    for _, r in m.iterrows():
        lines.append(
            f"| {r['level']} | {r['subset']} | {r['auc']:.3f} | [{r['lo']:.3f}, {r['hi']:.3f}] | "
            f"{r['n_yes']}/{r['n_no']} |"
        )
    lines += ["", "| pair | role | dAUC | 95 % CI | BH (q=0.05) |", "|---|---|---|---|---|"]
    for _, r in dif.loc[dif["stratum_var"].isna() if "stratum_var" in dif else slice(None)].iterrows():
        lines.append(
            f"| {r['event']} {r['pair']} ({r['subset']}) | {r['role']} | {r['d']:+.3f} | "
            f"[{r['lo']:+.3f}, {r['hi']:+.3f}] | "
            f"{'reject' if r.get('bh_reject_q05', False) else '-' if r['role'] == 'secondary' else 'n/a'} |"
        )
    lines += ["", f"Verdict: **{summary['verdict']}**; delivered level: {summary['delivered_level']}."]
    (RES / "readme_tables.md").write_text("\n".join(lines) + "\n")


# ================================================================================================== main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--final", action="store_true", help="open the closed test with the frozen choices")
    ap.add_argument(
        "--rerun-final", action="store_true", help="allow a second --final (reproduction, logged)"
    )
    ap.add_argument("--rebuild-features", action="store_true")
    ap.add_argument("--features-only", action="store_true", help="stop after building the feature cache")
    ap.add_argument(
        "--figures",
        action="store_true",
        help="redraw the test figures from results/phase4 and the saved test predictions",
    )
    a = ap.parse_args(argv)
    setup_logging()
    try:
        os.nice(10)
    except OSError:
        pass
    (RES / "validation").mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    if a.final:
        final_guard(a.rerun_final)  # refuse early, before any feature or label is loaded
    feat, route = build_features(a.rebuild_features)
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
    if a.final:
        s = final_stage(feat, route, a.rerun_final)
    else:
        s = validation_stage(feat, route)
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
