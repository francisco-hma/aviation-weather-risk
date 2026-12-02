"""Phase 2: statistical post-processing that learns from past errors (walk-forward).

One command, re-runnable whenever new ensemble months land on disk; the design is frozen
in docs/phase2_protocol.md (the IFS run is a single confirmatory run of this script):

    ~/.venvs/awr/bin/python scripts/phase2_postprocess.py

Steps:
  1. Feature / training table per site (awr/postprocess/features.py) on the phase-1 cases,
     observations and climatology (awr/pipeline.py) -> DATA_DIR/phase2/features_<site>.parquet.
  2. For every configuration with enough data (GEFS; IFS+GEFS), yearly walk-forward over the
     test years 2022..cut-off year, levels on identical cases:
       L0 raw pooled ensemble (phase 1) | L1 EMOS (daily refit; window, calendar terms and
       family chosen on validation) + L1b nested logistic for E3/E3b | L1c linear
       distributional regression with the network's inputs | L2 network | C+ network on
       calendar and site only.
  3. Verification (awr/postprocess/assess.py): CRPS/CRPSS, Brier/BSS, tails (coverage,
     p95/p99 exceedance, threshold-weighted CRPS), CORP decompositions, PIT, 7-day block
     bootstrap with paired differences, Diebold-Mariano, Benjamini-Hochberg q-values for
     the secondary results, seed spread, permutation importance.
  4. "Learns from its errors": frozen vs yearly vs monthly refits, learning curve, EMOS
     step response; leakage canaries.
  5. AIFS contribution, v2 (monthly walk-forward stacking with placebo, awr/postprocess/aifs.py).
  6. Operational models (level per product chosen on the VALIDATION year) ->
     DATA_DIR/phase2/models/<config>/, used by ``awr.postprocess.predict``.
  7. Small summaries -> results/phase2/, figures -> docs/img/phase2_*.png.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import multiprocessing as mp
import platform
import resource
import shutil
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import torch  # noqa: E402

from awr import pipeline as P  # noqa: E402
from awr import verify as V  # noqa: E402
from awr.config import DATA_DIR, SITES  # noqa: E402
from awr.postprocess import aifs as A  # noqa: E402
from awr.postprocess import assess as S  # noqa: E402
from awr.postprocess import evaluation as EV  # noqa: E402
from awr.postprocess import families as FM  # noqa: E402
from awr.postprocess import features as F  # noqa: E402
from awr.postprocess import secondary as SEC  # noqa: E402
from awr.postprocess import walkforward as W  # noqa: E402

torch.set_num_threads(4)

OUT = REPO / "results" / "phase2"
IMG = REPO / "docs" / "img"
WORK = DATA_DIR / "phase2"
MODELS_DIR = WORK / "models"
CACHE_DIR = WORK
MANIFEST = OUT / "input_manifest.json"
LOG_FILE: Path | None = None

PROTOCOL_VERSION = "phase2-protocol-v1 (2026-11-30) + amendments 1-2 (2026-12-01)"
FIRST_TEST_YEAR = 2022
MIN_SPLIT_CASES = 1000
CONFIGS = ("gefs", "ifs_gefs")
L2_GRID = (1e-4, 1e-3, 1e-2, 1e-1)
NET_SEEDS, NET_SEEDS_SELECT, NET_MAX_EPOCHS = 5, 2, 200  # cap high enough not to bind (early stopping decides)
WORKERS = 4  # processes x 1 torch thread each (<= 4 CPU threads)
SEED = 20261130
STEP = {"site": "LEMG", "block": "0-24", "target": "xw", "date": "2024-03-01", "factor": 1.2}
# Assumed availability latency (h after the 00 UTC run) -- NOT measured; see the protocol.


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    if LOG_FILE is not None:
        with open(LOG_FILE, "a") as fh:
            fh.write(line + "\n")


# --------------------------------------------------------------------------- freeze
# Everything that defines the confirmatory run: protocol, code, settings and inputs. Written
# once before the run (--write-freeze) and validated (--confirmatory) before fitting AND again
# before any final scoring; a mismatch aborts the run.
FREEZE_FILES = ("docs/phase2_protocol.md", "awr/config.py", "awr/pipeline.py", "awr/verify.py", "awr/crosswind.py",
                "scripts/phase2_postprocess.py", "scripts/phase2_figures.py", "scripts/phase2_tables.py")


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def frozen_settings(args) -> dict:
    return {"protocol": PROTOCOL_VERSION, "until": args.until, "sites": sorted(args.sites),
            "configs": list(CONFIGS), "quick": bool(args.quick), "first_test_year": FIRST_TEST_YEAR,
            "min_split_cases": MIN_SPLIT_CASES, "l2_grid": list(L2_GRID), "net_seeds": NET_SEEDS,
            "net_seeds_select": NET_SEEDS_SELECT, "net_max_epochs": NET_MAX_EPOCHS, "seed": SEED, "step": STEP,
            "n_boot": P.N_BOOT, "latency_h": P.LATENCY_H, "min_lead_h": P.MIN_LEAD_H,
            "emos_grid": [list(map(str, g)) for g in W.EMOS_GRID]}


def freeze_record(args, end) -> dict:
    files = sorted({*FREEZE_FILES, *(str(p.relative_to(REPO)) for p in (REPO / "awr" / "postprocess").glob("*.py"))})
    # list of {file, sha256} records (one field per line in the JSON: keeps secret scanners quiet)
    code = [{"file": p, "sha256": _sha((REPO / p).read_bytes())} for p in files]
    man = P.build_manifest(args.until, end, args.sites)
    inputs = _sha(json.dumps(sorted((r["path"], r["sha256"]) for r in man["files"])).encode())
    return {"code_sha256": code, "settings": frozen_settings(args), "inputs_sha256": inputs,
            "n_input_files": man["n_files"]}


def check_freeze(path: Path, args, end, stage: str) -> None:
    if not set(args.configs) <= set(CONFIGS):
        raise SystemExit(f"confirmatory run: configurations {args.configs} outside the frozen {CONFIGS}")
    if path is None or not path.is_file():
        raise SystemExit(f"confirmatory run: no freeze file at {path}")
    old = json.loads(path.read_text())
    new = freeze_record(args, end)
    bad = [k for k in ("settings", "inputs_sha256") if old.get(k) != new[k]]
    a = {r["file"]: r["sha256"] for r in old["code_sha256"]}
    b = {r["file"]: r["sha256"] for r in new["code_sha256"]}
    bad += [f"code {p}" for p in sorted(set(a) | set(b)) if a.get(p) != b.get(p)]
    if bad:
        raise SystemExit(f"freeze check FAILED before {stage}: " + "; ".join(bad))
    log(f"freeze check passed before {stage} ({len(new['code_sha256'])} code files, {new['n_input_files']} inputs)")


def df_fingerprint(df: pd.DataFrame) -> str:
    cols = [c for c in ("site", "init_time", "valid_time", "lead_h", "xw", "gust", "E3", "E3b") if c in df]
    return _sha(pd.util.hash_pandas_object(df[cols], index=False).to_numpy().tobytes())


def selection_audit(df: pd.DataFrame, splits, choices: pd.DataFrame, config: str) -> pd.DataFrame:
    """Per test year: the data each choice may use (train / validation / refit) must end
    before the test year starts; logs the counts, the last valid times and the choices made."""
    vt = pd.to_datetime(df["valid_time"], utc=True)
    it = pd.to_datetime(df["init_time"], utc=True)
    rows = []
    for sp in splits:
        t0 = pd.Timestamp(f"{sp.test_year}-01-01", tz="UTC")
        v0 = pd.Timestamp(f"{sp.test_year - 1}-01-01", tz="UTC")
        ch = choices[choices.get("test_year", pd.Series(dtype=float)).eq(sp.test_year)] if len(choices) else choices
        rec = {"config": config, "test_year": sp.test_year, "n_train": int(sp.train.sum()), "n_val": int(sp.val.sum()),
               "n_refit": int(sp.refit.sum()), "n_test": int(sp.test.sum()),
               "train_valid_max": vt[sp.train].max(), "val_valid_max": vt[sp.val].max(),
               "refit_valid_max": vt[sp.refit].max(), "refit_issue_max": it[sp.refit].max(),
               "test_issue_min": it[sp.test].min(), "n_choices": len(ch)}
        rec["train_before_val"] = bool(rec["train_valid_max"] < v0)
        rec["val_before_test"] = bool(rec["val_valid_max"] < t0)
        rec["refit_before_test"] = bool(rec["refit_valid_max"] < t0 and rec["refit_issue_max"] < t0)
        rec["no_overlap"] = not bool((sp.test & (sp.train | sp.val | sp.refit)).any())
        if len(ch):
            keep = [c for c in ("level", "site", "block", "target", "window_days", "variant", "family", "l2", "hidden",
                                "epochs") if c in ch]
            rec["choices"] = "; ".join("/".join(str(v) for v in r if pd.notna(v)) for r in ch[keep].itertuples(index=False))
        rows.append(rec)
    out = pd.DataFrame(rows)
    flags = ["train_before_val", "val_before_test", "refit_before_test", "no_overlap"]
    if not out[flags].all().all():
        raise SystemExit(f"selection audit FAILED for {config}:\n{out[['test_year', *flags]]}")
    return out


def test_years_for(df: pd.DataFrame, end: pd.Timestamp) -> list[int]:
    years = []
    for y in range(FIRST_TEST_YEAR, end.year + 1):
        sp = W.yearly_splits(df["init_time"], df["valid_time"], [y])[0]
        if min(sp.train.sum(), sp.val.sum()) >= MIN_SPLIT_CASES and sp.test.sum() > 0:
            years.append(y)
    return years


# --------------------------------------------------------------------------- one configuration
L0_COLS = ("crps", "fcrps", "pit", "tw15", "tw20", "q10", "q90", "q95", "q99")


def base_frame(df: pd.DataFrame, rows, pool: str) -> pd.DataFrame:
    keep = ["site", "init_time", "lead_h", "valid_time", "block", "issue_year", "init_date", "hour", "doy",
            "in_window", "y_xw", "y_gust", *F.PROB_EVENTS, *[f"wclim_{e}" for e in F.PROB_EVENTS], *[f"pers{a}_{e}" for a in F.PERSIST_ANCHORS_H for e in F.PROB_EVENTS],
            "clim_crps_xw", "clim_crps_gust", "aifs_ok", "ifs_ok", "gefs_ok", *A.Z_COLUMNS,
            *[f"{m}_{c}" for m in ("gefs", "ifs", "aifs") for c in A.SUSTAINED]]
    keep = list(dict.fromkeys(c for c in keep if c in df))
    out = df.loc[rows, keep].copy()
    anchor = F.persistence_anchor(max(P.LATENCY_H[m] for m in pool.split("_")))
    for e in F.PROB_EVENTS:
        out[f"L0_p_{e}"] = df.loc[rows, f"l0_p_{pool}_{e}"]
        out[f"pers_{e}"] = df.loc[rows, f"pers{anchor}_{e}"]
    out["pers_anchor_h"] = anchor
    for t in F.TARGETS:
        for c in L0_COLS:
            out[f"L0_{c}_{t}"] = df.loc[rows, f"l0_{c}_{t}_{pool}"]
    for k in F.EXCEED_KT:
        out[f"L0_ex{k}_xw"] = df.loc[rows, f"l0_ex{k}_xw_{pool}"]
    return out


def put_level(frame: pd.DataFrame, lv: str, src: pd.DataFrame, prefix: str = "") -> None:
    """Copy a level's parameters / probabilities from a runner output into ``frame``."""
    idx = frame.index
    for t in F.TARGETS:
        frame[f"{lv}_mu_{t}"] = src.loc[idx, f"{prefix}mu_{t}"].to_numpy(float)
        frame[f"{lv}_sigma_{t}"] = src.loc[idx, f"{prefix}sigma_{t}"].to_numpy(float)
        frame[f"{lv}_family_{t}"] = src.loc[idx, f"{prefix}family_{t}"].to_numpy(object)
    for e in F.BIN_EVENTS:
        if f"{prefix}p_{e}" in src:
            frame[f"{lv}_p_{e}"] = src.loc[idx, f"{prefix}p_{e}"].to_numpy(float)


def add_iso_pool(pred: pd.DataFrame, r: dict) -> pd.DataFrame:
    """ISO and POOL (secondary) from the scored, coherence-capped L1/L1c/L2 predictions of
    the test years and of every validation year; then the secondary per-case scores."""
    from awr.postprocess.coherence import bound_events

    r["coherence"] = pd.DataFrame(pred.attrs.get("coherence", [])).assign(config=pred["config"].iloc[0])
    vsc = S.case_scores(r["val"], levels=("L1", "L1c", "L2"))
    years = sorted(int(y) for y in pred["issue_year"].unique())
    iso = SEC.iso(vsc, pred, years)
    ic = iso["cols"]
    ok = ic["ISO_mu_gust_src"].notna().to_numpy() if "ISO_mu_gust_src" in ic else np.zeros(len(ic), bool)
    if ok.any():
        capped, _ = bound_events({"E3": ic["ISO_p_E3"].to_numpy(float)[ok], "E3b": ic["ISO_p_E3b"].to_numpy(float)[ok]},
                                 ic["ISO_family_gust_src"].to_numpy(object)[ok], ic["ISO_mu_gust_src"].to_numpy(float)[ok],
                                 ic["ISO_sigma_gust_src"].to_numpy(float)[ok], pred["site"].to_numpy(object)[ok])
        ic.loc[ok, "ISO_p_E3"], ic.loc[ok, "ISO_p_E3b"] = capped["E3"], capped["E3b"]
    pl = SEC.pool(vsc, pred, years)
    r["choices"] = pd.concat([r["choices"], iso["choices"].assign(config=pred["config"].iloc[0]),
                              pl["choices"].assign(config=pred["config"].iloc[0])], ignore_index=True)
    r["experiments"] = pd.concat([r["experiments"], pl["experiments"].assign(config=pred["config"].iloc[0])],
                                 ignore_index=True)
    out = pred.join(ic[["ISO_p_E3", "ISO_p_E3b"]]).join(pl["cols"])
    return S.case_scores(out, levels=SEC.SECONDARY)


def approximation_check(pred: pd.DataFrame, config: str) -> pd.DataFrame:
    """How much the representations of the secondary levels move a CRPS: L2's exact CRPS
    against (a) the 20-level pinball approximation used by QGB and (b) the CDF grid
    used by BMA / POOL (0.05 kt), on the same rows."""
    rows = []
    for t, (ycol, _, _) in F.TARGETS.items():
        ok = pred[f"L2_mu_{t}"].notna() & pred[ycol].notna()
        p = pred[ok]
        if p.empty:
            continue
        fam, mu, sg, y = (p[f"L2_family_{t}"].to_numpy(object), p[f"L2_mu_{t}"].to_numpy(float),
                          p[f"L2_sigma_{t}"].to_numpy(float), p[ycol].to_numpy(float))
        q = S._by_family(fam, lambda f, m: FM.quantile(f, SEC.QGB_LEVELS[None, :], mu[m][:, None], sg[m][:, None]))
        pin = SEC.quantile_columns("x", t, q, y)[f"x_crps_{t}"]
        grid = np.concatenate([SEC.cdf_grid_columns("x", t, SEC.param_cdf_grid(fam[i:i + 2000], mu[i:i + 2000], sg[i:i + 2000]),
                                                    y[i:i + 2000])[f"x_crps_{t}"] for i in range(0, len(y), 2000)])
        exact = p[f"L2_crps_{t}"].to_numpy(float)
        rows.append({"config": config, "product": t, "n": len(p), "L2_exact": exact.mean(),
                     "L2_pinball20": pin.mean(), "L2_cdf_grid": grid.mean(),
                     "rel_bias_pinball20": pin.mean() / exact.mean() - 1, "rel_bias_cdf_grid": grid.mean() / exact.mean() - 1})
    return pd.DataFrame(rows)


def load_members(df: pd.DataFrame, config: str) -> dict:
    """Gust-model members of the configuration aligned with the rows of ``df``."""
    out = {}
    for m in ("ifs", "gefs"):
        if m not in F.CONFIGS[config]["required"]:
            continue
        for t in F.TARGETS:
            arr = None
            for site in df["site"].unique():
                z = np.load(WORK / f"members_{site}.npz")
                if f"{m}_{t}" not in z:
                    continue
                rows = (df["site"] == site).to_numpy()
                src = z[f"{m}_{t}"][df.loc[rows, "site_row"].to_numpy()].astype(np.float32)
                if arr is None:
                    arr = np.full((len(df), src.shape[1]), np.nan, dtype=np.float32)
                arr[rows] = src
            out[(m, t)] = arr
    return out


def run_config(df: pd.DataFrame, config: str, splits, executor):
    pool = F.config_pool(config)
    test_any = np.any([s.test for s in splits], axis=0)
    first = splits[0].test_year
    pred = base_frame(df, df.index[test_any], pool)
    pred["eff_lead_h"] = pred["lead_h"] - max(P.LATENCY_H[m] for m in F.CONFIGS[config]["required"])

    em = W.run_emos(df, config, splits, frozen_year=first, workers=WORKERS, log=log)
    lg = W.run_logistic(df, config, splits, l2_grid=L2_GRID)
    put_level(pred, "L1", em["pred"], prefix="l1_")
    for e in F.BIN_EVENTS:
        pred[f"L1_p_{e}"] = lg["pred"].loc[pred.index, f"l1_p_{e}"].to_numpy(float)
    nets = {}
    for lv in ("L2", "L1c", "L1cm", "Cplus"):
        fby = ({int(r.test_year): r.family for r in nets["L2"]["choices"].itertuples()} if lv == "L1cm" else None)
        nets[lv] = W.run_net(df, config, splits, level=lv, n_seeds=NET_SEEDS, n_seeds_select=NET_SEEDS_SELECT,
                             max_epochs=NET_MAX_EPOCHS, executor=executor, importance=(lv == "L2"),
                             keep_models=(lv == "L2"), family_by_year=fby, log=log)
        put_level(pred, lv, nets[lv]["pred"])
    pred["config"] = config

    # Secondary levels (protocol amendment 2): AnEn, QGB, BMA on the same rows and splits.
    secondary = {"AnEn": SEC.anen(df, config, splits, log=log), "QGB": SEC.qgb(df, config, splits, log=log),
                 "BMA": SEC.bma(df, config, splits, load_members(df, config), log=log)}
    for name, res in secondary.items():
        pred = pred.join(res["cols"].loc[pred.index])

    # Validation-year predictions (last split) -> level per product for the operational model.
    va_rows = df.index[np.any([sp.val for sp in splits], axis=0)]  # every split's validation year
    val = base_frame(df, va_rows, pool)
    val["val_for_test_year"] = val["issue_year"] + 1
    put_level(val, "L1", em["val"], prefix="l1_")
    for e in F.BIN_EVENTS:
        val[f"L1_p_{e}"] = lg["val"].loc[val.index, f"l1_p_{e}"].to_numpy(float)
    for lv in ("L2", "L1c", "L1cm"):
        put_level(val, lv, nets[lv]["val"])

    choices = pd.concat([em["choices"], lg["choices"], *[n["choices"] for n in nets.values()],
                         *[r["choices"].assign(config=config) for r in secondary.values()]], ignore_index=True)
    experiments = pd.concat([em["experiments"], lg["experiments"], *[n["experiments"] for n in nets.values()],
                             *[r["experiments"] for r in secondary.values() if "experiments" in r]],
                            ignore_index=True).assign(config=config)
    seed_preds = [r for n in nets.values() for r in n["seed_preds"]]
    learning = learning_outputs(df, config, splits, pred, em, nets, executor)
    final = {"emos": em["final"], "logistic_l2": lg["final"],
             "nets": {lv: nets[lv]["final"] for lv in ("L2", "L1c")}}
    return {"pred": pred, "val": val, "choices": choices, "experiments": experiments, "seed_preds": seed_preds,
            "importance": nets["L2"]["importance"], "learning": learning, "final": final,
            "net_choices": {lv: nets[lv]["choices"] for lv in nets}}


def learning_outputs(df, config, splits, pred, em, nets, executor) -> dict:
    """Frozen vs refitted models, monthly refits, learning curve, canaries."""
    first, last = splits[0].test_year, splits[-1].test_year
    ch = nets["L2"]["choices"]
    settings = {int(r.test_year): (eval_hidden(r.hidden), r.family, int(r.epochs)) for r in ch.itertuples()}
    out = {}
    idx = pred.index
    # Frozen network: the model of the first test year (trained up to the year before), never refitted.
    models = nets["L2"]["models"]
    if first in models:
        X, site, _ = W.drn_arrays(df.loc[idx], config, "full")
        fz = models[first].predict(X.to_numpy(float), site)
        out["frozen_L2"] = pd.DataFrame({**{k: fz[k] for k in ("mu_xw", "sigma_xw", "p_E3")},
                                         "family_xw": models[first].family}, index=idx)
    out["frozen_L1"] = em["frozen"].loc[idx]
    log(f"{config}: monthly refits of L2 (2 seeds)")
    out["monthly_L2"] = W.run_net_periodic(df, config, "L2", settings, f"{first}-01-01", executor=executor, log=log).loc[idx]
    log(f"{config}: learning curve on {last}")
    out["curve"] = W.learning_curve(df, config, "L2", settings[last], last, executor=executor)
    # Canaries: training targets shuffled (within site) / observations of one year earlier.
    log(f"{config}: leakage canaries on {last}")
    sp = [s for s in splits if s.test_year == last]
    can = {}
    rng = np.random.default_rng(SEED)
    for kind in ("shuffled", "year_lag"):
        d = df.copy()
        tr = sp[0].refit
        cols = ["y_xw", "y_gust", "E3", "E3b"]
        if kind == "shuffled":
            for site in d["site"].unique():
                m = np.flatnonzero(tr & (d["site"] == site).to_numpy())
                d.loc[d.index[m], cols] = d.loc[d.index[rng.permutation(m)], cols].to_numpy()
        else:
            key = d[["site", "lead_h"]].assign(vt=d["valid_time"] - pd.Timedelta(days=364))
            look = d[["site", "lead_h", "valid_time", *cols]].rename(columns={"valid_time": "vt"})
            lag = key.merge(look, on=["site", "lead_h", "vt"], how="left")
            m = np.flatnonzero(tr)
            d.loc[d.index[m], cols] = lag.loc[m, cols].to_numpy()
        r = W.run_net(d, config, sp, level="L2", n_seeds=2, fixed={last: settings[last]}, executor=executor, log=log)
        can[kind] = r["pred"].loc[idx[pred["issue_year"] == last]]
    out["canaries"] = can
    return out


def eval_hidden(h):
    import ast

    return ast.literal_eval(h) if isinstance(h, str) else tuple(h)


# --------------------------------------------------------------------------- learning tables
def learning_tables(pred: pd.DataFrame, learn: dict, config: str) -> dict:
    """Monthly CRPSS vs L0 for frozen / yearly / monthly networks and frozen / daily EMOS;
    differences refit - frozen with block-bootstrap intervals; learning curve; canaries."""
    rows, diff_rows = [], []
    y = pred["y_xw"].to_numpy(float)
    l0 = pred["L0_crps_xw"].to_numpy(float)
    crps = {"L2 yearly refit": pred["L2_crps_xw"].to_numpy(float), "L1 EMOS daily refit": pred["L1_crps_xw"].to_numpy(float)}
    for name, key in (("L2 frozen (trained to the year before the first test year)", "frozen_L2"),
                      ("L2 monthly refit", "monthly_L2"), ("L1 EMOS frozen", "frozen_L1")):
        fr = learn.get(key)
        if fr is None:
            continue
        fam_col = "family_xw" if "family_xw" in fr else ("family" if "family" in fr else "l1_family_xw")
        mu_col = "mu_xw" if "mu_xw" in fr else "l1_mu_xw"
        sg_col = "sigma_xw" if "sigma_xw" in fr else "l1_sigma_xw"
        mu, sg = fr[mu_col].to_numpy(float), fr[sg_col].to_numpy(float)
        fam = np.asarray(fr[fam_col] if fam_col in fr else "tn", object)
        fam = np.where(np.isfinite(mu) & np.isfinite(y), np.broadcast_to(fam, mu.shape), "")
        crps[name] = S._by_family(fam, lambda f, m: FM.crps(f, mu[m], sg[m], y[m]))
    ok = np.isfinite(y) & np.isfinite(l0)
    for v in crps.values():
        ok &= np.isfinite(v)
    sub = pred[ok]
    month = sub["init_time"].dt.tz_convert("UTC").dt.strftime("%Y-%m")
    for site in sub["site"].unique():
        ms = (sub["site"] == site).to_numpy()
        for mth, g in pd.Series(np.arange(ms.sum()), index=month[ms].to_numpy()).groupby(level=0):
            ii = np.flatnonzero(ms)[g.to_numpy()]
            r = {"config": config, "site": site, "month": mth, "n": len(ii)}
            for name, v in crps.items():
                r[name] = 1 - v[ok][ii].mean() / l0[ok][ii].mean()
            rows.append(r)
        blocks = V.date_blocks(sub.loc[ms, "init_date"], P.BLOCK_DAYS)
        sc = {k: v[ok][ms] for k, v in crps.items()}
        prs = [(a, b) for a, b in (("L2 yearly refit", "L2 frozen (trained to the year before the first test year)"),
                                   ("L2 monthly refit", "L2 yearly refit"), ("L1 EMOS daily refit", "L1 EMOS frozen"))
               if a in sc and b in sc]
        # Q4: CRPSS contrast with the L0 denominator recomputed on every bootstrap draw
        # (dskill = CRPSS_a - CRPSS_b; matched cases: every version scored on the same rows)
        bt = V.bootstrap_scores(sc, blocks, ref=l0[ok][ms], n_boot=P.N_BOOT, seed=SEED, pairs=prs)
        for k, d in bt["diff"].items():
            a, b = k.split("-", 1)
            diff_rows.append({"config": config, "site": site, "period": "all test years", "a": a, "b": b, **d,
                              "primary": a == "L2 yearly refit" and b.startswith("L2 frozen")})
        for yr in sorted(sub.loc[ms, "issue_year"].unique()):
            my = ms & (sub["issue_year"] == yr).to_numpy()
            bl = V.date_blocks(sub.loc[my, "init_date"], P.BLOCK_DAYS)
            bt = V.bootstrap_scores({k: v[ok][my] for k, v in crps.items()}, bl, ref=l0[ok][my], n_boot=P.N_BOOT,
                                    seed=SEED, pairs=prs)
            for k, d in bt["diff"].items():
                a, b = k.split("-", 1)
                diff_rows.append({"config": config, "site": site, "period": str(yr), "a": a, "b": b, **d,
                                  "primary": False})
    # Learning curve
    curve = []
    for r in learn.get("curve", []):
        sub_c = pred.loc[r["rows"]] if np.all(np.isin(r["rows"], pred.index)) else None
        if sub_c is None:
            continue
        for site in sub_c["site"].unique():
            m = (sub_c["site"] == site).to_numpy()
            yy = sub_c["y_xw"].to_numpy(float)[m]
            base_ok = np.isfinite(yy) & sub_c["L0_crps_xw"].notna().to_numpy()[m]
            c_all = np.full(m.sum(), np.nan)
            fin = base_ok & np.isfinite(r["mu_xw"][m]) & np.isfinite(r["sigma_xw"][m])
            c_all[fin] = FM.crps(r["family"], r["mu_xw"][m][fin], r["sigma_xw"][m][fin], yy[fin])
            okc = base_ok & np.isfinite(c_all)
            n_bad = int(base_ok.sum() - okc.sum())  # cases the model could not score (non-finite output)
            o = sub_c["E3"].to_numpy(float)[m]
            o3 = np.isfinite(o) & np.isfinite(r["p_E3"][m])
            curve.append({"config": config, "site": site, "history_days": r["history_days"], "all_history": r["all_history"],
                          "n_train": r["n_train"], "epochs": r["epochs"], "steps": r.get("steps"),
                          "steps_full": r.get("steps_full"), "n_scored": int(okc.sum()), "n_invalid": n_bad,
                          "valid": n_bad == 0,
                          "crpss_xw_vs_L0": (1 - c_all[okc].mean() / sub_c["L0_crps_xw"].to_numpy(float)[m][okc].mean()
                                             if n_bad == 0 else np.nan),
                          "bss_E3_vs_clim": 1 - np.mean((r["p_E3"][m][o3] - o[o3]) ** 2)
                          / np.mean((sub_c["wclim_E3"].to_numpy(float)[m][o3] - o[o3]) ** 2)})
    # Canaries vs C+
    can_rows = []
    for kind, fr in learn.get("canaries", {}).items():
        sub_c = pred.loc[fr.index]
        for site in sub_c["site"].unique():
            m = (sub_c["site"] == site).to_numpy()
            yy = sub_c["y_xw"].to_numpy(float)[m]
            okc = np.isfinite(yy) & sub_c["Cplus_crps_xw"].notna().to_numpy()[m]
            c = FM.crps(fr["family_xw"].iloc[0], fr["mu_xw"].to_numpy(float)[m][okc], fr["sigma_xw"].to_numpy(float)[m][okc], yy[okc])
            can_rows.append({"config": config, "site": site, "canary": kind,
                             "crps_xw_canary": c.mean(), "crps_xw_Cplus": sub_c["Cplus_crps_xw"].to_numpy(float)[m][okc].mean(),
                             "crps_xw_L2": sub_c["L2_crps_xw"].to_numpy(float)[m][okc].mean(),
                             "expected": "canary >= C+ (no information beyond the calendar)"})
    return {"monthly": pd.DataFrame(rows), "diffs": pd.DataFrame(diff_rows), "curve": pd.DataFrame(curve),
            "canaries": pd.DataFrame(can_rows)}


def config_compare(results: dict) -> pd.DataFrame:
    """IFS+GEFS vs GEFS on MATCHED cases (same site, run and lead in both), per level, for
    the primary measures: paired differences ifs_gefs - gefs with block-bootstrap intervals."""
    if not {"gefs", "ifs_gefs"} <= set(results):
        return pd.DataFrame()
    key = ["site", "init_time", "lead_h"]
    a, b = results["ifs_gefs"]["pred"], results["gefs"]["pred"]
    m = a.merge(b, on=key, suffixes=("_i", "_g"))
    rows = []
    for site in sorted(m["site"].unique()):
        ms = m[m["site"] == site]
        for lv in ("L0", "L1", "L2"):
            for prod, col, ycol in (("xw", f"{lv}_crps_xw", None), ("E3", f"{lv}_p_E3", "E3")):
                if f"{col}_i" not in ms or f"{col}_g" not in ms:
                    continue
                if ycol is None:
                    si, sg = ms[f"{col}_i"].to_numpy(float), ms[f"{col}_g"].to_numpy(float)
                else:
                    o = ms[f"{ycol}_i"].to_numpy(float)
                    si, sg = (ms[f"{col}_i"].to_numpy(float) - o) ** 2, (ms[f"{col}_g"].to_numpy(float) - o) ** 2
                ok = np.isfinite(si) & np.isfinite(sg)
                if ok.sum() < 100:
                    continue
                bl = V.date_blocks(ms.loc[ok, "init_date_i"], P.BLOCK_DAYS)
                bt = V.bootstrap_scores({"ifs_gefs": si[ok], "gefs": sg[ok]}, bl, n_boot=P.N_BOOT, seed=SEED,
                                        pairs=[("ifs_gefs", "gefs")])
                d = bt["diff"]["ifs_gefs-gefs"]
                rows.append({"config": "ifs_gefs vs gefs", "site": site, "level": lv, "product": prod,
                             "metric": "CRPS" if ycol is None else "BS", "n_matched": int(ok.sum()),
                             "n_boot_blocks": bt["n_blocks"], "score_ifs_gefs": bt["ci"]["ifs_gefs"]["score"],
                             "score_gefs": bt["ci"]["gefs"]["score"], **d})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- AIFS v2
def aifs_tables(pred: pd.DataFrame, config: str) -> dict:
    """Nested stacking with placebo on the AIFS cases (protocol amendment 2026-12-01):
    primary = B - R on E3, both airports pooled (AIFS beyond recalibration; interval
    entirely below 0); B - A = value over the original forecast; placebo distribution over
    ``A.N_PLACEBO`` donor seeds."""
    sub = pred[pred["aifs_ok"].astype(bool) & pred["L2_p_E3"].notna() & pred["L2_p_E3b"].notna()].copy()
    if sub.empty or sub["init_time"].max() < pd.Timestamp(A.FIRST_TEST_MONTH, tz="UTC"):
        return {"stack": pd.DataFrame(), "single": pd.DataFrame(), "placebo": pd.DataFrame()}
    sub = sub.sort_values(["init_time", "site", "lead_h"])
    st_all = A.stacking(sub, sub["L2_p_E3"].to_numpy(float), sub["L2_p_E3b"].to_numpy(float))
    rows, single_rows, plac_rows = [], [], []
    arms_c = [f"C{k}" for k in range(A.N_PLACEBO)]
    for e in ("E3", "E3b"):
        st = st_all[e]
        o = sub[e].to_numpy(float)
        ok = np.isfinite(o) & st.notna().all(axis=1).to_numpy()
        for site in ("both", *sorted(sub["site"].unique())):
            m = ok & ((sub["site"] == site).to_numpy() if site != "both" else True)
            if m.sum() == 0:
                continue
            sq = {k: (st[f"p_{k}"].to_numpy(float)[m] - o[m]) ** 2 for k in ("A", "R", "B", *arms_c)}
            blocks = V.date_blocks(sub.loc[m, "init_date"], P.BLOCK_DAYS)
            prs = [("B", "R"), ("B", "A"), ("R", "A"), ("C0", "R"), ("B", "C0")]
            bt = V.bootstrap_scores({k: sq[k] for k in ("A", "R", "B", "C0")}, blocks, n_boot=P.N_BOOT, seed=SEED,
                                    pairs=prs)
            ev_t, nonev_t = P.event_time_counts(sub.loc[m, "valid_time"].to_numpy(), o[m])
            for k, d in bt["diff"].items():
                a, b = k.split("-")
                dm = EV.diebold_mariano(sq[a], sq[b], sub.loc[m, "init_date"])
                se = np.std(bt["draws"][a] - bt["draws"][b])
                rows.append({"config": config, "event": e, "site": site, "a": a, "b": b, "n": int(m.sum()),
                             "n_event_times": ev_t, "n_nonevent_times": nonev_t, "n_boot_blocks": bt["n_blocks"],
                             "months": f"{sub.loc[m, 'init_time'].min():%Y-%m}..{sub.loc[m, 'init_time'].max():%Y-%m}",
                             "bs_a": bt["ci"][a]["score"], "bs_b": bt["ci"][b]["score"], **d, **dm,
                             "interval_below_zero": bool(d["d_hi"] < 0), "mde_80pct_power": 2.8 * se,
                             "primary": e == "E3" and site == "both" and (a, b) == ("B", "R")})
            d_br = sq["B"].mean() - sq["R"].mean()
            d_cr = np.array([sq[c].mean() - sq["R"].mean() for c in arms_c])
            plac_rows.append({"config": config, "event": e, "site": site, "n": int(m.sum()), "d_B_R": d_br,
                              "placebo_d_C_R_mean": d_cr.mean(), "placebo_d_C_R_min": d_cr.min(),
                              "placebo_d_C_R_max": d_cr.max(), "n_placebo": len(arms_c),
                              "placebo_p": (1 + np.sum(d_cr <= d_br)) / (1 + len(arms_c))})
        # Single-model, sustained-wind predictors only.
        models = [m for m in ("gefs", "aifs", "ifs") if sub[f"{m}_ok"].astype(bool).all()]
        if e == "E3":
            preds = {m: A.single_model_sustained(sub, m, event=e) for m in models}
            ok2 = np.isfinite(o) & np.all([np.isfinite(v) for v in preds.values()], axis=0)
            for site in ("both", *sorted(sub["site"].unique())):
                m = ok2 & ((sub["site"] == site).to_numpy() if site != "both" else True)
                if m.sum() == 0 or len(models) < 2:
                    continue
                sq = {k: (v[m] - o[m]) ** 2 for k, v in preds.items()}
                blocks = V.date_blocks(sub.loc[m, "init_date"], P.BLOCK_DAYS)
                prs = [("aifs", "gefs")] + ([("aifs", "ifs"), ("ifs", "gefs")] if "ifs" in sq else [])
                bt = V.bootstrap_scores(sq, blocks, n_boot=P.N_BOOT, seed=SEED, pairs=prs)
                for k, d in bt["diff"].items():
                    a, b = k.split("-")
                    single_rows.append({"config": config, "event": e, "site": site, "a": f"{a} alone", "b": f"{b} alone",
                                        "n": int(m.sum()), "bs_a": bt["ci"][a]["score"], "bs_b": bt["ci"][b]["score"], **d,
                                        "note": "IFS alone pending: extraction does not cover the AIFS era" if "ifs" not in sq else ""})
    t = pd.DataFrame(rows)
    if len(t):
        t["reportable"] = (t["n_event_times"] >= P.MIN_EVENTS) & (t["n_nonevent_times"] >= P.MIN_EVENTS) & (
            t["n_boot_blocks"] >= S.MIN_BLOCKS)
        t["q_bh"] = S.bh_family(t)
    return {"stack": t, "single": pd.DataFrame(single_rows), "placebo": pd.DataFrame(plac_rows)}


# --------------------------------------------------------------------------- operational models
def best_levels_validation(val: pd.DataFrame) -> dict:
    """Level per site and product from the VALIDATION year of the last split (never from
    test scores): lowest CRPS (xw, gust) or Brier score (E3, E3b) among L1, L1c, L2."""
    last = int(val["val_for_test_year"].max())
    v = S.case_scores(val[val["val_for_test_year"] == last], levels=("L1", "L1c", "L2"))
    best = {}
    for site in v["site"].unique():
        vs = v[v["site"] == site]
        best[site] = {}
        for prod in ("xw", "gust", "E3", "E3b"):
            if prod in F.TARGETS:
                cols = {lv: vs[f"{lv}_crps_{prod}"] for lv in ("L1", "L1c", "L2")}
            else:
                cols = {lv: (vs[f"{lv}_p_{prod}"] - vs[prod]) ** 2 for lv in ("L1", "L1c", "L2")}
            ok = np.all([c.notna().to_numpy() for c in cols.values()], axis=0)
            if prod not in F.TARGETS:
                ok &= vs[prod].notna().to_numpy()
            if ok.sum():
                best[site][prod] = min(cols, key=lambda lv: float(cols[lv][ok].mean()))
    return best


def save_operational(df: pd.DataFrame, config: str, final: dict, best: dict, until: str, executor) -> None:
    d = MODELS_DIR / config
    d.mkdir(parents=True, exist_ok=True)
    (d / "emos.json").write_text(json.dumps(final["emos"], indent=1, default=str))
    if final["logistic_l2"]:
        (d / "logistic.json").write_text(json.dumps(W.fit_logistic_final(df, config, final["logistic_l2"])))
    for lv, fin in final["nets"].items():
        if fin:
            m = W.fit_net_final(df, config, lv, fin["hidden"], fin["family"], fin["epochs"], n_seeds=NET_SEEDS,
                                executor=executor)
            torch.save(m.state(), d / f"net_{lv}.pt")
    meta = {"config": config, "required": F.CONFIGS[config]["required"], "until": until, "best_level": best,
            "best_level_chosen_on": "validation year of the last walk-forward split (never on test scores)",
            "nets": {lv: {k: (list(v) if isinstance(v, tuple) else v) for k, v in (fin or {}).items()}
                     for lv, fin in final["nets"].items()},
            "note": "EMOS parameters are the daily fit at the cut-off; refit daily in operation."}
    (d / "meta.json").write_text(json.dumps(meta, indent=1))


# --------------------------------------------------------------------------- manifest extras
def environment() -> dict:
    def git(*a):
        try:
            return subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True, timeout=10).stdout.strip()
        except Exception:  # noqa: BLE001
            return ""
    import scipy

    dirty = bool(git("status", "--porcelain"))
    return {"git_head": git("rev-parse", "--short", "HEAD"), "uncommitted_changes": dirty,
            "python": platform.python_version(), "numpy": np.__version__, "pandas": pd.__version__,
            "scipy": scipy.__version__, "torch": torch.__version__, "platform": platform.platform(),
            "torch_threads_per_process": 1, "worker_processes": WORKERS, "seed": SEED,
            "net_seeds_refit": list(range(NET_SEEDS)), "net_seeds_select": [100 + k for k in range(NET_SEEDS_SELECT)],
            "protocol": PROTOCOL_VERSION}


def publish(run_dir: Path) -> None:
    """Copy a finished run's tables to results/phase2 and figures to docs/img."""
    src, img = run_dir / "results", run_dir / "img"
    if not (src / "summary.json").is_file():
        raise SystemExit(f"{src} holds no finished run (summary.json missing)")
    dst = REPO / "results" / "phase2"
    dst.mkdir(parents=True, exist_ok=True)
    for f in src.iterdir():
        if f.is_file():
            shutil.copy2(f, dst / f.name)
    for f in sorted(img.glob("phase2_*.png")):
        shutil.copy2(f, REPO / "docs" / "img" / f.name)
    if (run_dir / "models").is_dir():  # operational models used by awr.postprocess.api
        shutil.copytree(run_dir / "models", MODELS_DIR, dirs_exist_ok=True)
    log(f"published {src} -> {dst}, {img} -> docs/img, models -> {MODELS_DIR}")


# --------------------------------------------------------------------------- main
def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sites", nargs="*", default=list(SITES))
    ap.add_argument("--configs", nargs="*", default=list(CONFIGS), help="configurations to try (run if data allow)")
    ap.add_argument("--until", default=P.DEFAULT_UNTIL, help="data cut-off (UTC date, inclusive)")
    ap.add_argument("--no-figures", action="store_true")
    ap.add_argument("--reuse", action="store_true",
                    help="development: reuse the fitted predictions cached in DATA_DIR/phase2 by the last run")
    ap.add_argument("--no-save-models", action="store_true")
    ap.add_argument("--check-manifest", action="store_true",
                    help="only compare the inputs with results/phase2/input_manifest.json; exit 1 on drift")
    ap.add_argument("--quick", action="store_true",
                    help="DEVELOPMENT ONLY: last two test years, 2 seeds, 200 bootstrap draws; outputs to a scratch dir")
    ap.add_argument("--out", default=None, help="results directory (default results/phase2)")
    ap.add_argument("--run-dir", default=None,
                    help="run directory: results/, img/, cache/, models/, logs/ (confirmatory runs)")
    ap.add_argument("--fit-only", action="store_true", help="fit, cache and save models; no scoring")
    ap.add_argument("--freeze", default=None, help="freeze file (default <run-dir>/freeze.json)")
    ap.add_argument("--write-freeze", action="store_true", help="write the freeze file and exit")
    ap.add_argument("--confirmatory", action="store_true",
                    help="validate the freeze before fitting and before final scoring; abort on mismatch")
    ap.add_argument("--cache-from", nargs="*", default=[],
                    help="extra directories searched for cached run_<config>.pkl (with --reuse)")
    ap.add_argument("--publish", default=None, metavar="RUN_DIR",
                    help="copy RUN_DIR/results to results/phase2 and RUN_DIR/img/phase2_* to docs/img; exit")
    args = ap.parse_args(argv)
    global OUT, MANIFEST, NET_SEEDS, IMG, CACHE_DIR, MODELS_DIR, LOG_FILE
    if args.publish:
        publish(Path(args.publish))
        return
    if args.out:
        OUT = Path(args.out)
        MANIFEST = OUT / "input_manifest.json"
        IMG = OUT / "img"
    run_dir = Path(args.run_dir) if args.run_dir else None
    if run_dir is not None:
        OUT, IMG, CACHE_DIR, MODELS_DIR = (run_dir / "results", run_dir / "img", run_dir / "cache",
                                           run_dir / "models")
        MANIFEST = OUT / "input_manifest.json"
        (run_dir / "logs").mkdir(parents=True, exist_ok=True)
        LOG_FILE = run_dir / "logs" / f"phase2_{'_'.join(args.configs)}{'_fit' if args.fit_only else ''}.log"
    if args.quick:
        NET_SEEDS = 2
        P.N_BOOT = 200
    end = P.end_from_until(args.until)
    freeze = Path(args.freeze) if args.freeze else (run_dir / "freeze.json" if run_dir else None)
    if args.write_freeze:
        if freeze is None:
            raise SystemExit("--write-freeze needs --freeze or --run-dir")
        freeze.parent.mkdir(parents=True, exist_ok=True)
        rec = freeze_record(args, end)
        rec["written"] = pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds")
        freeze.write_text(json.dumps(rec, indent=1))
        log(f"freeze written to {freeze}")
        return
    if args.check_manifest:
        sys.exit(P.check_manifest(MANIFEST, args.until, end, SITES))
    if args.confirmatory:
        if args.quick:
            raise SystemExit("--confirmatory and --quick are incompatible")
        check_freeze(freeze, args, end, "fitting")
    log(f"argv: {' '.join(sys.argv[1:] if argv is None else argv)}")
    t_start = time.time()
    for d in (OUT, IMG, WORK, MODELS_DIR, CACHE_DIR):
        d.mkdir(parents=True, exist_ok=True)
    for old in ("phase2_bss.png", "phase2_crps.png"):  # v1 figures, superseded
        (IMG / old).unlink(missing_ok=True)
    man = P.build_manifest(args.until, end, SITES)
    man["environment"] = environment()
    MANIFEST.write_text(json.dumps(man, indent=1))
    cov = {f"{m}/{s}": P.months_compact([f.stem for f in P.month_files(m, s, end)]) for m in P.MODELS for s in SITES}
    log("coverage: " + "; ".join(f"{k}: {v}" for k, v in cov.items()))

    tabs = []
    for site in args.sites:
        log(f"{site}: observations and features")
        obs, _, _, wf = P.build_observations(site, end)
        t = F.build_site_table(site, end, obs, wf, log=log, members_path=WORK / f"members_{site}.npz")
        t["site_row"] = np.arange(len(t))  # row of members_<site>.npz
        t.to_parquet(WORK / f"features_{site}.parquet", index=False)
        tabs.append(t)
    tab = pd.concat(tabs, ignore_index=True)
    del tabs
    # Same lead range as phase 1: only leads after every system is in hand (pipeline.MIN_LEAD_H).
    tab = tab[tab["lead_h"] >= P.MIN_LEAD_H].reset_index(drop=True)
    F.coverage_summary(tab).to_csv(OUT / "coverage.csv", index=False)

    results, run, skipped, audits = {}, {}, {}, []
    ctx = mp.get_context("spawn")
    with ProcessPoolExecutor(max_workers=WORKERS, mp_context=ctx) as executor:
        for config in args.configs:
            df = tab[F.config_sample(tab, config)].reset_index(drop=True)
            years = test_years_for(df, end) if len(df) else []
            if args.quick:
                years = years[-2:]
            if not years:
                skipped[config] = (f"too few cases ({len(df):,} in total; need {MIN_SPLIT_CASES} training and "
                                   "validation cases for a test year)")
                log(f"{config}: skipped ({skipped[config]})")
                continue
            log(f"{config}: {len(df):,} cases, test years {years}")
            splits = W.yearly_splits(df["init_time"], df["valid_time"], years)
            name = f"run_{config}{'_quick' if args.quick else ''}.pkl"
            fp = df_fingerprint(df)
            cands = [CACHE_DIR / name, *(Path(d) / name for d in args.cache_from)]
            cache = next((c for c in cands if c.is_file()), CACHE_DIR / name) if args.reuse else CACHE_DIR / name
            if args.reuse and cache.is_file():  # skip the fitting (e.g. fitted in another job), redo the scoring
                log(f"{config}: reusing {cache}")
                r = pd.read_pickle(cache)
                if r.get("fingerprint") != fp or r.get("test_years") != list(years):
                    raise SystemExit(f"{config}: cached fit {cache} does not match the data/test years of this run")
            else:
                r = run_config(df, config, splits, executor)
                r["fingerprint"], r["test_years"] = fp, list(years)
                pd.to_pickle(r, CACHE_DIR / name)
            audit = selection_audit(df, splits, r["choices"], config)
            audit.to_csv(OUT / f"selection_audit_{config}.csv", index=False)
            audits.append(audit)
            log(f"{config}: selection audit passed (train/val/refit end before each test year {years})")
            best = best_levels_validation(r["val"])
            r["best"] = best
            if not args.no_save_models:
                log(f"{config}: operational models (levels chosen on validation: {best})")
                save_operational(df, config, r["final"], best, args.until, executor)
            run[config] = years
            if args.fit_only:
                del r
                continue
            r["pred"] = add_iso_pool(S.case_scores(r["pred"]), r)
            r["df"] = df
            r["pred"].drop(columns=[c for c in r["pred"] if c.startswith("L0_ex")]).to_parquet(
                CACHE_DIR / f"predictions_{config}.parquet", index=False)
            results[config] = r

        if run and not args.no_save_models:
            default = next(c for c in ("ifs_gefs", "gefs", *run) if c in run)
            (MODELS_DIR / "default.json").write_text(json.dumps({"config": default, "until": args.until}))
        if args.fit_only:
            log(f"fit-only: done in {time.time() - t_start:.0f} s (configs {list(run)}; skipped {skipped})")
            return
        if args.confirmatory:
            check_freeze(freeze, args, end, "final scoring")
        log("verification")
        tables = {k: [] for k in ("scores", "diffs", "tails", "pit", "corp", "reliability", "yearly", "by_hour")}
        extra = {k: [] for k in ("seed", "importance", "experiments", "choices", "monthly", "learn_diffs", "curve",
                                 "canaries", "aifs", "aifs_single", "aifs_placebo", "step", "no2022",
                                 "by_efflead", "config_compare", "sec_scores", "sec_diffs", "sec_tails",
                                 "sec_approx", "coherence")}
        for config, r in results.items():
            v = S.verify(r["pred"], config, SEED)
            for k in tables:
                tables[k].append(v[k])
            p23 = r["pred"][r["pred"]["issue_year"] > FIRST_TEST_YEAR]
            if len(p23):
                v2 = S.verify(p23, config, SEED, years_label=f"{FIRST_TEST_YEAR + 1}-")
                prim = v2["scores"][v2["scores"]["block"].eq("all") & v2["scores"]["product"].isin(["xw", "E3"])]
                extra["no2022"].append(prim)
                extra["no2022"].append(v2["diffs"][v2["diffs"]["primary"]].assign(table="diff"))
            eff = r["pred"].assign(block=pd.cut(r["pred"]["eff_lead_h"], [0, 24, 48, 72],
                                                labels=["0-24", "24-48", "48-72"]).astype(str))
            ve = S.verify(eff, config, SEED, blocks=["0-24", "24-48", "48-72"])
            extra["by_efflead"].append(ve["scores"][ve["scores"]["product"].isin(["xw", "E3"])])
            extra["seed"].append(S.seed_spread(r["seed_preds"], r["df"]).assign(config=config))
            # secondary levels: own tables, their own BH family, never primary
            sec_pairs = [(lv, "L2") for lv in SEC.SECONDARY] + [(lv, "L0") for lv in SEC.SECONDARY]
            vs = S.verify(r["pred"], config, SEED, levels=(*S.LEVELS, *SEC.SECONDARY), extra_pairs=sec_pairs,
                          allow_primary=False)
            extra["sec_scores"].append(vs["scores"])
            extra["sec_diffs"].append(vs["diffs"])
            extra["sec_tails"].append(vs["tails"])
            extra["sec_approx"].append(approximation_check(r["pred"], config))
            extra["coherence"].append(r.get("coherence"))
            extra["importance"].append(r["importance"])
            extra["experiments"].append(r["experiments"])
            extra["choices"].append(r["choices"])
            lt = learning_tables(r["pred"], r["learning"], config)
            extra["monthly"].append(lt["monthly"])
            extra["learn_diffs"].append(lt["diffs"])
            extra["curve"].append(lt["curve"])
            extra["canaries"].append(lt["canaries"])
        # AIFS v2 on the best configuration that ran.
        # (the configuration with IFS only counts once its test years reach the AIFS era)
        aifs_start = pd.Timestamp(A.FIRST_TEST_MONTH, tz="UTC")
        base = next((c for c in ("ifs_gefs", "gefs") if c in results
                     and results[c]["pred"]["init_time"].max() >= aifs_start), None)
        if base is not None:
            at = aifs_tables(results[base]["pred"], base)
            extra["aifs"].append(at["stack"])
            extra["aifs_single"].append(at["single"])
            extra["aifs_placebo"].append(at["placebo"])
            log(f"EMOS step response ({STEP})")
            extra["step"].append(W.emos_step_response(results[base]["df"], F.config_pool(base), STEP["site"],
                                                      STEP["block"], STEP["target"], STEP["date"], STEP["factor"],
                                                      workers=WORKERS))

    def cat(lst):
        lst = [x for x in lst if x is not None and len(x)]
        return pd.concat(lst, ignore_index=True) if lst else pd.DataFrame()

    if len(results) > 1:
        X_cmp = config_compare(results)
        extra["config_compare"].append(X_cmp)
    T = {k: cat(v) for k, v in tables.items()}
    X = {k: cat(v) for k, v in extra.items()}
    # Interim flag: a configuration with IFS is provisional until the IFS extraction covers
    # every month GEFS covers (the confirmatory run).
    ifs_months = {f.stem for s_ in SITES for f in P.month_files("ifs", s_, end)}
    gefs_months = {f.stem for s_ in SITES for f in P.month_files("gefs", s_, end)}
    ifs_complete = bool(gefs_months) and gefs_months <= ifs_months
    for D in (T, X):
        for k, t in D.items():
            if len(t) and "config" in t:
                t["status"] = np.where(t["config"].astype(str).str.contains("ifs") & (not ifs_complete),
                                       "interim: IFS extraction incomplete", "final")
    fmt = dict(index=False, float_format="%.5g")
    T["scores"].to_csv(OUT / "scores.csv", **fmt)
    T["diffs"].to_csv(OUT / "paired_differences.csv", **fmt)
    T["tails"].to_csv(OUT / "tails.csv", **fmt)
    T["pit"].to_csv(OUT / "pit.csv", **fmt)
    T["corp"].to_csv(OUT / "corp.csv", **fmt)
    T["reliability"].to_csv(OUT / "reliability.csv", **fmt)
    T["yearly"].to_csv(OUT / "yearly.csv", **fmt)
    T["by_hour"].to_csv(OUT / "by_hour.csv", **fmt)
    X["no2022"].to_csv(OUT / "primary_without_2022.csv", **fmt)
    X["by_efflead"].to_csv(OUT / "by_effective_lead.csv", **fmt)
    X["seed"].to_csv(OUT / "seed_spread.csv", **fmt)
    X["importance"].to_csv(OUT / "permutation_importance.csv", **fmt)
    X["experiments"].to_csv(OUT / "experiments.csv", **fmt)
    X["choices"].to_csv(OUT / "hyperparameters.csv", **fmt)
    pd.concat([X["monthly"].assign(table="monthly CRPSS vs L0 (xw)")], ignore_index=True).to_csv(OUT / "learning_monthly.csv", **fmt)
    X["learn_diffs"].to_csv(OUT / "learning_differences.csv", **fmt)
    X["curve"].to_csv(OUT / "learning_curve.csv", **fmt)
    X["canaries"].to_csv(OUT / "canaries.csv", **fmt)
    X["aifs"].to_csv(OUT / "aifs_contribution.csv", **fmt)
    X["aifs_single"].to_csv(OUT / "aifs_single_model.csv", **fmt)
    X["aifs_placebo"].to_csv(OUT / "aifs_placebo.csv", **fmt)
    X["config_compare"].to_csv(OUT / "config_comparison.csv", **fmt)
    X["sec_scores"].to_csv(OUT / "secondary_scores.csv", **fmt)
    X["sec_diffs"].to_csv(OUT / "secondary_differences.csv", **fmt)
    X["sec_tails"].to_csv(OUT / "secondary_tails.csv", **fmt)
    X["sec_approx"].to_csv(OUT / "secondary_approximation.csv", **fmt)
    X["coherence"].to_csv(OUT / "coherence.csv", **fmt)
    X["step"].to_csv(OUT / "emos_step_response.csv", **fmt)
    pd.concat(audits, ignore_index=True).to_csv(OUT / "selection_audit.csv", **fmt)
    for c in run:
        (OUT / f"selection_audit_{c}.csv").unlink(missing_ok=True)
    for old in ("crps.csv", "brier.csv"):  # superseded by scores.csv
        (OUT / old).unlink(missing_ok=True)

    if not args.no_figures:
        import phase2_figures as FIG  # local module next to this script

        FIG.make_all(OUT, IMG)

    peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024 if sys.platform == "darwin" else 1024)
    peak_children = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / (1024 * 1024 if sys.platform == "darwin" else 1024)
    summary = {
        "generated": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
        "protocol": PROTOCOL_VERSION, "coverage": cov, "configs_run": run, "configs_skipped": skipped,
        "best_level_validation": {c: r.get("best") for c, r in results.items()},
        "settings": {"until": args.until, "first_test_year": FIRST_TEST_YEAR, "emos_grid": [list(g) for g in W.EMOS_GRID],
                     "emos_families": W.EMOS_FAMILIES, "logistic_l2_grid": L2_GRID,
                     "net_levels": {k: [v[0], [list(h) for h in v[1]]] for k, v in W.NET_LEVELS.items()},
                     "net_families": W.NET_FAMILIES, "net_seeds": NET_SEEDS, "net_seeds_select": NET_SEEDS_SELECT,
                     "net_max_epochs": NET_MAX_EPOCHS, "n_boot": P.N_BOOT, "bootstrap_block_days": P.BLOCK_DAYS,
                     "min_events": P.MIN_EVENTS, "min_blocks": S.MIN_BLOCKS, "dm_lag_days": EV.DM_LAG_DAYS,
                     "latency_h": P.LATENCY_H, "min_lead_h": P.MIN_LEAD_H, "aifs_first_test_month": A.FIRST_TEST_MONTH,
                     "aifs_ridge": A.RIDGE, "step_response": STEP, "seed": SEED},
        "confirmatory": bool(args.confirmatory), "freeze": str(freeze) if args.confirmatory else None,
        "runtime_s": round(time.time() - t_start, 1),
        "peak_rss_mb_main": round(peak_mb, 1), "peak_rss_mb_largest_worker": round(peak_children, 1),
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    import phase2_tables as TB  # local module next to this script

    TB.write_readme_tables(OUT, summary)
    log(f"done in {summary['runtime_s']} s; peak RSS main {summary['peak_rss_mb_main']} MB, "
        f"largest worker {summary['peak_rss_mb_largest_worker']} MB")


if __name__ == "__main__":
    main()
