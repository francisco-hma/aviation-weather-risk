"""Phase 1: crosswind, gust and preferential-configuration events at LEMD and LEMG.

One command, re-runnable whenever new ensemble months land on disk:

    ~/.venvs/awr/bin/python scripts/phase1_crosswind.py

Steps (site by site, model by model, to keep memory low):
  1. METAR -> observed quantities at every 3-hourly UTC time 2005 -> today; event
     climatology by calendar month x UTC hour from 2005-2019 (out of sample).
  2. Ensemble members -> per-case (init, lead) exceedance counts, raw.
  3. Walk-forward multiplicative speed / gust factors (previous <= 90 days only)
     -> corrected counts.
  4. Probabilities per model and pooled; verification by lead block with date-block
     bootstrap CIs and paired differences.
  5. Small summaries -> results/phase1/, figures -> docs/img/phase1_*.png,
     intermediate tables -> DATA_DIR/phase1/ (outside the repo).
"""
from __future__ import annotations

import argparse
import json
import resource
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from awr import pipeline as P  # noqa: E402
from awr import verify as V  # noqa: E402
from awr.config import DATA_DIR, SITES  # noqa: E402
from awr.correction import walk_forward_factor  # noqa: E402
from awr.crosswind import (  # noqa: E402
    EVENTS,
    GUST_EVENTS,
    member_quantities,
    pooled_probability,
)

# Shared with phase 2 (awr/pipeline.py): models, lead blocks, verification start,
# climatology settings, reportability gate, observed labels, cut-off.
from awr.pipeline import (  # noqa: E402
    BLOCK_DAYS,
    BLOCKS,
    CLIM_YEARS,
    DEFAULT_UNTIL,
    GUST_MODELS,
    LATENCY_H,
    MIN_BLOCKS,
    MIN_EVENTS,
    MIN_LEAD_H,
    MODELS,
    N_BOOT,
    OBS_EVENTS,
    PERSIST_ANCHOR_H,
    VERIF_START,
    WF_CLIM_YEARS,
    lead_block,
    months_compact,
)

WINDOW_DAYS, MIN_DAYS, CLIP = 90, 20, (0.5, 2.0)
SEED = 20261130
MAIN_EVENTS = ("E1_20", "E2_20", "E3")
PRIMARY_EVENT = "E3"  # declared primary result: E3 BSS vs walk-forward climatology, usable leads, per airport
STRATA_EVENTS = ("E2_20", "E3")  # BSS by run year and by valid hour
FDR_Q = 0.05  # Benjamini-Hochberg false-discovery rate for the paired-difference family
BLOCK_LABEL = {b: f"{max(lo, MIN_LEAD_H - 3) + 3 if lo == 0 else lo + 3}-{hi}" for b, (lo, hi) in BLOCKS.items()}
END = P.end_from_until(DEFAULT_UNTIL)  # exclusive; set by --until
ALPHAS = np.round(np.arange(0.01, 1.0, 0.01), 2)

OUT = REPO / "results" / "phase1"
IMG = REPO / "docs" / "img"
WORK = DATA_DIR / "phase1"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


# --------------------------------------------------------------------------- data (awr/pipeline.py)
def build_observations(site: str):
    return P.build_observations(site, END)


def month_files(model: str, site: str) -> list[Path]:
    return P.month_files(model, site, END)


def load_members(model: str, site: str, init: pd.Timestamp | None = None, max_lead: int = 72):
    return P.load_members(model, site, END, init=init, max_lead=max_lead)


case_counts = P.case_counts


def factors_for(cases: pd.DataFrame, raw: pd.DataFrame, obs: pd.DataFrame, has_gust: bool):
    """Walk-forward speed and gust factors per case (per lead block)."""
    o = cases[["valid_time"]].merge(obs[["valid_time", "obs_speed", "obs_gust"]], on="valid_time", how="left")
    blk = lead_block(cases["lead_h"].to_numpy())
    sf = np.ones(len(cases))
    gf = np.ones(len(cases))
    recs = []
    for b in BLOCKS:
        m = blk == b
        issues = pd.DatetimeIndex(cases.loc[m, "init_time"].unique()).sort_values()
        fs = walk_forward_factor(cases.loc[m, "valid_time"], raw.loc[m, "mean_speed"], o.loc[m, "obs_speed"],
                                 issues, WINDOW_DAYS, MIN_DAYS, CLIP)
        sf[m] = fs["factor"].reindex(pd.DatetimeIndex(cases.loc[m, "init_time"])).to_numpy()
        rec = fs.assign(block=b, kind="speed")
        recs.append(rec)
        if has_gust:
            fg = walk_forward_factor(cases.loc[m, "valid_time"], raw.loc[m, "mean_gspd"], o.loc[m, "obs_gust"],
                                     issues, WINDOW_DAYS, MIN_DAYS, CLIP)
            gf[m] = fg["factor"].reindex(pd.DatetimeIndex(cases.loc[m, "init_time"])).to_numpy()
            recs.append(fg.assign(block=b, kind="gust"))
    fac = pd.concat(recs).rename_axis("init_time").reset_index()
    return sf, gf, fac


def process_model_site(model: str, site: str, obs: pd.DataFrame):
    loaded = load_members(model, site)
    if loaded is None:
        return None, None
    cases, arrs = loaded
    raw = case_counts(cases, arrs, site)
    sf, gf, fac = factors_for(cases, raw, obs, model in GUST_MODELS)
    cor = case_counts(cases, arrs, site, sf, gf)
    out = cases.copy()
    out["block"] = lead_block(out["lead_h"].to_numpy())
    out["f_speed"], out["f_gust"] = sf, gf
    for e in EVENTS:
        out[f"k_raw_{e}"], out[f"n_raw_{e}"] = raw[f"k_{e}"], raw[f"n_{e}"]
        out[f"k_cor_{e}"], out[f"n_cor_{e}"] = cor[f"k_{e}"], cor[f"n_{e}"]
    out["mean_speed_raw"], out["mean_gspd_raw"] = raw["mean_speed"], raw["mean_gspd"]
    del arrs
    return out, fac.assign(model=model, site=site)


# --------------------------------------------------------------------------- verification
def assemble(site: str, per_model: dict[str, pd.DataFrame], obs: pd.DataFrame, wf: pd.DataFrame) -> pd.DataFrame:
    keys = ["init_time", "lead_h", "valid_time", "block"]
    wide = None
    for m, df in per_model.items():
        cols = [c for c in df.columns if c.startswith(("k_", "n_"))]
        d = df[keys + cols].rename(columns={c: f"{m}_{c}" for c in cols})
        wide = d if wide is None else wide.merge(d, on=keys, how="outer")
    ocols = (["valid_time"] + OBS_EVENTS + [f"clim_{e}" for e in OBS_EVENTS] + [f"sclim_{e}" for e in OBS_EVENTS]
             + ["E3_opflip", "obs_vrb", "win_vrb"])
    wide = wide.merge(obs[ocols], on="valid_time", how="left")
    key = pd.DataFrame({"issue_year": wide["init_time"].dt.year, "month": wide["valid_time"].dt.month,
                        "hour": wide["valid_time"].dt.hour})
    wcl = key.merge(wf[OBS_EVENTS].add_prefix("wclim_"), left_on=["issue_year", "month", "hour"],
                    right_index=True, how="left")
    wide = pd.concat([wide, wcl[[f"wclim_{e}" for e in OBS_EVENTS]].set_index(wide.index)], axis=1)
    # Persistence: walk-forward climatology conditioned on the observed state at 06 UTC of the run day.
    pers = V.walk_forward_persistence(obs["valid_time"], obs[OBS_EVENTS], wide["init_time"], wide["lead_h"],
                                      anchor_h=PERSIST_ANCHOR_H, years_back=WF_CLIM_YEARS)
    wide = pd.concat([wide, pers.add_prefix("pers_").set_index(wide.index)], axis=1)
    new = {}
    for e in EVENTS:
        models = MODELS if e not in GUST_EVENTS else GUST_MODELS
        for v in ("raw", "cor"):
            ks, ns = [], []
            for m in models:
                k, n = f"{m}_k_{v}_{e}", f"{m}_n_{v}_{e}"
                kk = wide[k].to_numpy(float) if k in wide else np.full(len(wide), np.nan)
                nn = wide[n].to_numpy(float) if n in wide else np.full(len(wide), np.nan)
                with np.errstate(all="ignore"):
                    new[f"p_{m}_{v}_{e}"] = np.where(nn > 0, kk / nn, np.nan)
                ks.append(kk)
                ns.append(nn)
            both = np.isfinite(new[f"p_ifs_{v}_{e}"]) & np.isfinite(new[f"p_gefs_{v}_{e}"])
            new[f"p_pool_{v}_{e}"] = np.where(both, pooled_probability(ks, ns), np.nan)
            if e not in GUST_EVENTS:
                new[f"p_pool2_{v}_{e}"] = np.where(both, pooled_probability(ks[:2], ns[:2]), np.nan)
    new["init_date"] = wide["init_time"].dt.tz_convert("UTC").dt.normalize()
    wide = pd.concat([wide, pd.DataFrame(new, index=wide.index)], axis=1)
    return wide


SAMPLES = {
    # name: (required systems, systems verified, observed-event suffix)
    "common": (("ifs", "gefs", "pool"), ("ifs", "gefs", "pool"), ""),
    "aifs": (("ifs", "gefs", "aifs", "pool"), ("ifs", "gefs", "aifs", "pool", "pool2"), ""),
    "gefs_long": (("gefs",), ("gefs",), ""),
    # VRB sensitivity (gust events only), both on the SHARED cases where the primary and the
    # VRB-excluded labels exist: *_shared = primary labels, *_novrb = VRB reports excluded
    # (labels AND every reference climatology rebuilt from the VRB-excluded labels).
    "common_shared": (("ifs", "gefs", "pool"), ("ifs", "gefs", "pool"), ""),
    "common_novrb": (("ifs", "gefs", "pool"), ("ifs", "gefs", "pool"), "_novrb"),
    "gefs_long_shared": (("gefs",), ("gefs",), ""),
    "gefs_long_novrb": (("gefs",), ("gefs",), "_novrb"),
}
SENSITIVITY = ("common_shared", "common_novrb", "gefs_long_shared", "gefs_long_novrb")
REFS = {"wclim": "walk-forward 5-year", "clim": "2005-2019", "sclim": "in-sample 2020-10+",
        "pers": "persistence (walk-forward, state at 06 UTC)"}
SECONDARY_REFS = ("clim", "sclim", "pers")


def verify_site(site: str, wide: pd.DataFrame, rng_seed: int):
    metric_rows, diff_rows, rel_rows, val_rows, count_rows, strata_rows, blen_rows = [], [], [], [], [], [], []
    for e in EVENTS:
        for sname, (req, systems, suf) in SAMPLES.items():
            if sname == "aifs" and e in GUST_EVENTS:
                continue
            if sname in SENSITIVITY and e not in GUST_EVENTS:
                continue
            ocol = f"{e}{suf}"
            # Only leads after every system is in hand (pipeline.MIN_LEAD_H; leads 3 and 6 h dropped).
            ok = wide[ocol].notna() & (wide["block"] != "") & (wide["lead_h"] >= MIN_LEAD_H)
            for r in REFS:
                ok &= wide[f"{r}_{ocol}"].notna()
            if sname in SENSITIVITY:  # shared cases: both label variants and their references exist
                for lab in (e, f"{e}_novrb"):
                    ok &= wide[lab].notna()
                    for r in REFS:
                        ok &= wide[f"{r}_{lab}"].notna()
            for s in req:
                ok &= wide[f"p_{s}_raw_{e}"].notna() & wide[f"p_{s}_cor_{e}"].notna()
            sub_all = wide[ok]
            for b in list(BLOCKS) + ["all"]:
                sub = sub_all if b == "all" else sub_all[sub_all["block"] == b]
                if sub.empty:
                    continue
                o = sub[ocol].to_numpy(float)
                psys = {f"{s}_{v}": sub[f"p_{s}_{v}_{e}"].to_numpy(float) for s in systems for v in ("raw", "cor")}
                fc_names = list(psys)
                for r in REFS:
                    psys[f"ref_{r}"] = sub[f"{r}_{ocol}"].to_numpy(float)
                blocks = V.date_blocks(sub["init_date"], BLOCK_DAYS)
                pairs, best = [], {}
                if sname.startswith(("common", "aifs")):
                    for v in ("raw", "cor"):
                        singles = [s for s in systems if s in MODELS]
                        best[v] = min(singles, key=lambda s: V.brier(psys[f"{s}_{v}"], o))
                        pairs.append((f"pool_{v}", f"{best[v]}_{v}"))
                    pairs += [("pool_cor", "pool_raw")] + [(f"{s}_cor", f"{s}_raw") for s in systems if s in MODELS]
                    if sname == "aifs":
                        pairs += [("pool_raw", "pool2_raw"), ("pool_cor", "pool2_cor"), ("aifs_raw", "ifs_raw")]
                else:
                    pairs = [("gefs_cor", "gefs_raw")]
                # Primary reference = walk-forward climatology.
                bt = V.bootstrap_brier(psys, o, blocks, p_ref=psys["ref_wclim"], n_boot=N_BOOT, seed=rng_seed, pairs=pairs)
                n_ev = int(o.sum())
                ev_times, nonev_times = P.event_time_counts(sub["valid_time"].to_numpy(), o)
                ev_blocks = int(np.unique(blocks[o == 1]).size)
                lead = sub["lead_h"].to_numpy(float)
                base = dict(site=site, event=e, sample=sname, block=b, n=len(o), n_events=n_ev,
                            lead_min=lead.min(), lead_max=lead.max(),
                            n_event_times=ev_times, n_nonevent_times=nonev_times,
                            base_rate=o.mean(), n_init_dates=int(sub["init_date"].nunique()),
                            n_boot_blocks=bt["n_blocks"], n_boot_blocks_with_events=ev_blocks,
                            **{f"bs_ref_{r}": V.brier(psys[f"ref_{r}"], o) for r in REFS},
                            # Gate on DISTINCT observed valid times (not run x lead rows) and on
                            # the number of bootstrap blocks (fewer than MIN_BLOCKS: no interval).
                            reportable=bool(ev_times >= MIN_EVENTS and nonev_times >= MIN_EVENTS
                                            and bt["n_blocks"] >= MIN_BLOCKS))
                for name in psys:
                    p = psys[name]
                    md = V.murphy_decomposition(p, o)
                    row = {**base, "system": name, **bt["ci"][name]}
                    if not name.startswith("ref_"):
                        eff = P.effective_lead(lead, name.rsplit("_", 1)[0])
                        row.update(eff_lead_min=eff.min(), eff_lead_max=eff.max())
                    for r in SECONDARY_REFS:  # secondary references, same resamples
                        ref_pt = base[f"bs_ref_{r}"]
                        with np.errstate(all="ignore"):
                            d = 1 - bt["draws"][name] / bt["draws"][f"ref_{r}"]
                        row[f"bss_{r}"] = 1 - V.brier(p, o) / ref_pt if ref_pt > 0 else np.nan
                        row[f"bss_{r}_lo"], row[f"bss_{r}_hi"] = V._nq(d, 0.025), V._nq(d, 0.975)
                    row.update(rel=md["rel"], res=md["res"], unc=md["unc"], residual=md["residual"],
                               auc=V.roc_auc(p, o))
                    metric_rows.append(row)
                for key, d in bt["diff"].items():
                    a, bb = key.split("-")
                    diff_rows.append({**base, "a": a, "b": bb, "b_is_best_single": bb in {f"{x}_{v}" for v, x in best.items()}, **d})
                if (b == "all" or e in MAIN_EVENTS) and (sname == "common" or (sname == "gefs_long" and b == "all")):
                    for name in fc_names:
                        rel_rows.append(V.reliability_table(psys[name], o).assign(site=site, event=e, sample=sname, block=b, system=name))
                if e in ("E3", "E3b") and sname in ("common", "gefs_long") and b == "all":
                    for name in fc_names:
                        val_rows.append(V.economic_value(psys[name], o, ALPHAS).assign(site=site, event=e, block=b, system=name, sample=sname))
                if b == "all" and sname in ("common", "gefs_long") and e in STRATA_EVENTS:
                    sysl = [s for s in systems if s != "pool2"]
                    for key, name in ((sub["init_time"].dt.year, "year"), (sub["valid_time"].dt.hour, "valid_hour_utc")):
                        for k, g in sub.groupby(key.to_numpy()):
                            strata_rows += _score_rows(g, e, ocol, sysl, rng_seed,
                                                       dict(site=site, event=e, sample=sname, stratum=name, value=int(k)))
                    if e == PRIMARY_EVENT:
                        blen_rows += _block_length_rows(sub, e, ocol, sysl, rng_seed, dict(site=site, event=e, sample=sname))
                if sname == "common":
                    vrb_dep = int(((sub[e] == 1) & ~(sub[f"{e}_novrb"] == 1)).sum()) if f"{e}_novrb" in sub else 0
                    op_flip = int((sub["E3"] != sub["E3_opflip"]).sum()) if e == "E3" else 0
                    count_rows.append({**base, "ref_wclim_mean": float(psys["ref_wclim"].mean()),
                                       "events_only_with_vrb_rule": vrb_dep, "operator_flips": op_flip})
    return (pd.DataFrame(metric_rows), pd.DataFrame(diff_rows),
            pd.concat(rel_rows, ignore_index=True) if rel_rows else pd.DataFrame(),
            pd.concat(val_rows, ignore_index=True) if val_rows else pd.DataFrame(), pd.DataFrame(count_rows),
            pd.DataFrame(strata_rows), pd.DataFrame(blen_rows))


def _score_rows(g: pd.DataFrame, e: str, ocol: str, systems, seed: int, extra: dict) -> list[dict]:
    """BS/BSS vs walk-forward climatology with block-bootstrap intervals on a subset of
    cases (one run year, one valid hour, ...), same reportability gate as the main tables."""
    o = g[ocol].to_numpy(float)
    ps = {f"{s}_{v}": g[f"p_{s}_{v}_{e}"].to_numpy(float) for s in systems for v in ("raw", "cor")}
    ps["ref_pers"] = g[f"pers_{ocol}"].to_numpy(float)
    blocks = V.date_blocks(g["init_date"], BLOCK_DAYS)
    bt = V.bootstrap_brier(ps, o, blocks, p_ref=g[f"wclim_{ocol}"].to_numpy(float), n_boot=N_BOOT, seed=seed)
    ev, nonev = P.event_time_counts(g["valid_time"].to_numpy(), o)
    rep = bool(ev >= MIN_EVENTS and nonev >= MIN_EVENTS and bt["n_blocks"] >= MIN_BLOCKS)
    return [{**extra, "system": k, "n": len(o), "n_events": int(o.sum()), "n_event_times": ev,
             "n_nonevent_times": nonev, "n_boot_blocks": bt["n_blocks"], "reportable": rep, **bt["ci"][k]} for k in ps]


def _block_length_rows(sub: pd.DataFrame, e: str, ocol: str, systems, seed: int, extra: dict) -> list[dict]:
    """Bootstrap block length check: autocorrelation (lags 1-14 days) of the daily mean
    Brier-score difference system - walk-forward climatology, and the BSS interval with
    7- and 14-day blocks."""
    o = sub[ocol].to_numpy(float)
    ref = (sub[f"wclim_{ocol}"].to_numpy(float) - o) ** 2
    rows = []
    for s in systems:
        for v in ("raw", "cor"):
            name = f"{s}_{v}"
            p = sub[f"p_{s}_{v}_{e}"].to_numpy(float)
            daily = pd.Series((p - o) ** 2 - ref).groupby(sub["init_date"].to_numpy()).mean()
            daily = daily.reindex(pd.date_range(daily.index.min(), daily.index.max(), freq="D"))
            x = daily - daily.mean()
            acf = {f"acf_lag{k}": float((x * x.shift(k)).mean() / (x * x).mean()) for k in range(1, 15)}
            for bd in (7, 14):
                bt = V.bootstrap_brier({name: p}, o, V.date_blocks(sub["init_date"], bd), p_ref=sub[f"wclim_{ocol}"].to_numpy(float),
                                       n_boot=N_BOOT, seed=seed)
                rows.append({**extra, "system": name, "block_days": bd, "n_blocks": bt["n_blocks"], "n_days": int(daily.notna().sum()),
                             **{k: bt["ci"][name][k] for k in ("bss", "bss_lo", "bss_hi")}, **acf})
    return rows


# --------------------------------------------------------------------------- case study
def case_study(wide: pd.DataFrame, obs: pd.DataFrame, reports: pd.DataFrame, site: str = "LEMD") -> dict | None:
    """Highest observed best-axis gust crosswind among verified cases (common sample)."""
    ok = wide["p_pool_raw_E2_20"].notna() & wide["E2_20"].notna()
    vt = pd.DatetimeIndex(wide.loc[ok, "valid_time"].unique())
    cand = obs[obs["valid_time"].isin(vt)].dropna(subset=["xw_g"])
    if cand.empty:
        return None
    peak = cand.loc[cand["xw_g"].idxmax()]
    t_peak = peak["valid_time"]
    init = t_peak.normalize() - pd.Timedelta(days=1)
    inits = pd.DatetimeIndex(wide.loc[ok, "init_time"].unique())
    if init not in inits:
        before = inits[inits <= t_peak - pd.Timedelta(hours=24)]
        init = before.max() if len(before) else inits[inits < t_peak].max()
    members = {}
    for m in MODELS:
        loaded = load_members(m, site, init=init, max_lead=78)
        if loaded is None:
            continue
        cases, arrs = loaded
        q = member_quantities(arrs["u10"], arrs["v10"], arrs.get("gust"), site)
        members[m] = (cases, q)
    return {"site": site, "peak_time": t_peak, "peak_xw_g": float(peak["xw_g"]), "peak_obs_gust": float(peak["obs_gust"]),
            "init": init, "members": members,
            "reports": reports[(reports["valid"] > init) & (reports["valid"] <= init + pd.Timedelta(hours=78))],
            "obs": obs[(obs["valid_time"] > init) & (obs["valid_time"] <= init + pd.Timedelta(hours=78))]}


def case_study_by_forecast(wide: pd.DataFrame, obs: pd.DataFrame, reports: pd.DataFrame, site: str = "LEMD",
                           event: str = PRIMARY_EVENT) -> dict | None:
    """Second case, chosen by the FORECAST (highest pooled raw probability of ``event`` among
    scored cases; ties -> earliest), not by what happened: it can show a false alarm
    (Lerch et al. 2017, the forecaster's dilemma)."""
    col = f"p_pool_raw_{event}"
    ok = wide[col].notna() & wide[event].notna() & (wide["lead_h"] >= MIN_LEAD_H)
    if not ok.any():
        return None
    w = wide[ok].sort_values([col, "valid_time"], ascending=[False, True])
    top = w.iloc[0]
    init = top["init_time"]
    members = {}
    for m in MODELS:
        loaded = load_members(m, site, init=init, max_lead=78)
        if loaded is None:
            continue
        cases, arrs = loaded
        members[m] = (cases, member_quantities(arrs["u10"], arrs["v10"], arrs.get("gust"), site))
    return {"site": site, "chosen_by": "forecast", "event": event, "peak_time": top["valid_time"],
            "lead_h": int(top["lead_h"]), "p_max": float(top[col]), "observed": int(top[event]), "init": init,
            "members": members,
            "reports": reports[(reports["valid"] > init) & (reports["valid"] <= init + pd.Timedelta(hours=78))],
            "obs": obs[(obs["valid_time"] > init) & (obs["valid_time"] <= init + pd.Timedelta(hours=78))]}


# --------------------------------------------------------------------------- figures
# --------------------------------------------------------------------------- METAR drift
def metar_yearly(site: str, obs: pd.DataFrame) -> pd.DataFrame:
    """Yearly reporting statistics, to look for instrument / reporting changes."""
    m = pd.read_parquet(DATA_DIR / "metar" / f"{site}.parquet", columns=["valid", "sknt", "gust", "is_vrb", "metar"])
    y = m["valid"].dt.year
    txt = m["metar"].fillna("")
    d = pd.DataFrame({
        "year": y, "sknt": m["sknt"], "le2kt": (m["sknt"] <= 2).where(m["sknt"].notna()),
        "gust_group": m["gust"].notna(), "vrb": m["is_vrb"],
        # IEM marks reports rebuilt from NOAA ISD (not original METAR text) with IEM_DS3505.
        "isd_rebuilt": txt.str.contains("IEM_DS3505", regex=False),
        "auto_real": txt.str.contains(" AUTO ", regex=False) & ~txt.str.contains("IEM_DS3505", regex=False),
    })
    g = d.groupby("year").agg(n_reports=("sknt", "size"), mean_sknt=("sknt", "mean"), share_le2kt=("le2kt", "mean"),
                              share_gust_group=("gust_group", "mean"), share_vrb=("vrb", "mean"),
                              share_isd_rebuilt=("isd_rebuilt", "mean"), share_auto=("auto_real", "mean"))
    oy = obs.groupby(obs["valid_time"].dt.year)[["E2_20", "E3"]].mean().add_prefix("rate_")
    return g.join(oy).reset_index().assign(site=site)


def _fmt_ci(r, col="bss"):
    if not r["reportable"]:
        return "n/r"
    return f"{r[col]:+.2f} [{r[col + '_lo']:+.2f}, {r[col + '_hi']:+.2f}]"


def write_readme_tables(metrics, diffs, obs_counts, val, fac_sum, yearly, summary, path: Path, strata=None, blen=None,
                        diurnal=None) -> None:
    """Every table quoted in docs/crosswind.md, regenerated on each run (scripts/render_readme.py
    copies the sections into the docs; nothing is typed by hand)."""
    lead_txt = f"lead {MIN_LEAD_H}-72 h"
    nr_txt = (f"n/r = not reportable: fewer than {MIN_EVENTS} distinct observed valid times with (or without) the "
              f"event, or fewer than {MIN_BLOCKS} bootstrap blocks")
    L = [f"<!-- generated by scripts/phase1_crosswind.py on {summary['generated']}; do not edit -->",
         "# Phase 1 tables (auto-generated)", "",
         "Coverage: " + "; ".join(f"{k} {v}" for k, v in summary["coverage"].items()), "",
         "## T1. Observed events, every 3 h (observed_event_counts.csv)", "",
         "| Site | Event | Verif. 2020-10+ events / times | rate | 2005-2019 rate | events that exist only with the VRB rule |",
         "|---|---|---|---|---|---|"]
    oc = obs_counts[obs_counts["event"].isin(list(EVENTS)) & (obs_counts["verif_period_n"] > 0)]
    for _, r in oc.iterrows():
        L.append(f"| {r.site} | {r.event} | {int(r.verif_period_events):,} / {int(r.verif_period_n):,} | "
                 f"{r.verif_period_rate:.2%} | {r.clim_period_rate:.2%} | {int(r.events_only_with_vrb_rule_verif_period)} |")
    for title, samp, systems in [
        (f"T2. Common sample (IFS & GEFS present), {lead_txt}", "common", ["ifs_raw", "gefs_raw", "pool_raw", "pool_cor"]),
        (f"T3. GEFS alone, all runs, {lead_txt}", "gefs_long", ["gefs_raw", "gefs_cor"]),
        ("T4. AIFS period (IFS & GEFS & AIFS present), E1 only", "aifs", ["ifs_raw", "gefs_raw", "aifs_raw", "pool2_raw", "pool_raw"]),
        ("T5a. VRB sensitivity, common sample, shared cases: PRIMARY labels (VRB = conservative)", "common_shared", ["ifs_raw", "gefs_raw", "pool_raw", "pool_cor"]),
        ("T5b. VRB sensitivity, common sample, same cases: VRB reports EXCLUDED (labels and references)", "common_novrb", ["ifs_raw", "gefs_raw", "pool_raw", "pool_cor"]),
        ("T6a. VRB sensitivity, GEFS alone, shared cases: PRIMARY labels", "gefs_long_shared", ["gefs_raw", "gefs_cor"]),
        ("T6b. VRB sensitivity, GEFS alone, same cases: VRB reports EXCLUDED", "gefs_long_novrb", ["gefs_raw", "gefs_cor"]),
    ]:
        sub = metrics[(metrics["sample"] == samp) & (metrics["block"] == "all")]
        if sub.empty:
            continue
        key = systems[-1]
        L += ["", f"## {title} (metrics.csv)", "",
              f"BSS vs the walk-forward 5-year climatology [95 % block-bootstrap interval]; {nr_txt}. "
              "'Event times' = distinct valid times with the event; 'blocks' = bootstrap blocks in total / containing "
              "events. 'Persistence' = the persistence reference (climatology conditioned on the 06 UTC observation) "
              f"scored against the walk-forward climatology. Last four columns: {key} scored against persistence, the "
              "fixed 2005-2019 climatology and the in-sample climatology of the verification period, and its ROC area.", "",
              "| Site | Event | Cases | Event cases | Event times | Blocks (with events) | " + " | ".join(systems)
              + f" | Persistence | {key} vs persistence | {key} vs 2005-2019 | {key} vs in-sample | AUC {key} |",
              "|---|---|---|---|---|---|" + "---|" * (len(systems) + 5)]
        for (site, ev), g in sub.groupby(["site", "event"], sort=False):
            g = g.set_index("system")
            k = g.loc[key]
            L.append(f"| {site} | {ev} | {int(k.n):,} | {int(k.n_events):,} | {int(k.n_event_times):,} | "
                     f"{int(k.n_boot_blocks)} ({int(k.n_boot_blocks_with_events)}) | "
                     + " | ".join(_fmt_ci(g.loc[x]) for x in systems)
                     + f" | {_fmt_ci(g.loc['ref_pers'])} | {_fmt_ci(k, 'bss_pers')} | {_fmt_ci(k, 'bss_clim')} | "
                     f"{_fmt_ci(k, 'bss_sclim')} | {k.auc:.2f} |")
    L += ["", "## T7. BSS by lead block, main events (metrics.csv)", "",
          "Nominal lead from 00 UTC; the effective lead (from the time the forecast is in hand) is in T17.", "",
          "| Site | Event | Sample | System | " + " | ".join(f"{BLOCK_LABEL[b]} h" for b in BLOCKS) + " |", "|---|---|---|---|---|---|---|"]
    mb = metrics[metrics["event"].isin(["E2_20", "E3", "E3b"]) & metrics["sample"].isin(["common", "gefs_long"])
                 & (~metrics["system"].str.startswith("ref_") | (metrics["system"] == "ref_pers"))]
    for (site, ev, samp, sy), g in mb.groupby(["site", "event", "sample", "system"], sort=False):
        g = g.set_index("block")
        name = "persistence" if sy == "ref_pers" else sy
        L.append(f"| {site} | {ev} | {samp} | {name} | " + " | ".join(_fmt_ci(g.loc[b]) if b in g.index else "" for b in BLOCKS) + " |")
    L += ["", f"## T8. Brier score and Murphy decomposition, E3 and E2_20, {lead_txt} (metrics.csv)", "",
          "| Site | Event | Sample | System | BS [95 %] | BS walk-fwd clim. | BS persistence | REL | RES | UNC |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for _, r in metrics[metrics["event"].isin(["E2_20", "E3"]) & (metrics["block"] == "all")
                        & metrics["sample"].isin(["common", "gefs_long"]) & ~metrics["system"].str.startswith("ref_")].iterrows():
        L.append(f"| {r.site} | {r.event} | {r['sample']} | {r.system} | {r.bs:.4f} [{r.bs_lo:.4f}, {r.bs_hi:.4f}] | "
                 f"{r.bs_ref_wclim:.4f} | {r.bs_ref_pers:.4f} | {r.rel:.4f} | {r.res:.4f} | {r.unc:.4f} |")
    nfam = int(diffs["bh_family"].sum())
    L += ["", f"## T9. Paired differences, {lead_txt} (paired_differences.csv)", "",
          "BS_a - BS_b (negative favours a) [95 %]; 'best single' is chosen on the same sample. p = two-sided block-"
          f"bootstrap p-value; 'BH' = survives the Benjamini-Hochberg control of the false discovery rate at {FDR_Q:.0%} "
          f"over the {nfam} reportable differences of the main samples (Wilks 2016). Exploratory unless marked BH.", "",
          "| Site | Event | Sample | a - b | dBS [95 %] | p | BH | reportable |", "|---|---|---|---|---|---|---|---|"]
    for _, r in diffs[(diffs["block"] == "all") & diffs["event"].isin(["E2_20", "E3", "E3b", "E1_15"])].iterrows():
        if not r.reportable:
            L.append(f"| {r.site} | {r.event} | {r['sample']} | {r.a} - {r.b} | n/r |  |  | False |")
            continue
        L.append(f"| {r.site} | {r.event} | {r['sample']} | {r.a} - {r.b} | {r.dbs:+.4f} [{r.dbs_lo:+.4f}, {r.dbs_hi:+.4f}] | "
                 f"{r.p_boot:.3f} | {'yes' if r.bh_reject else 'no'} | True |")
    L += ["", f"## T10. Relative economic value, E3, {lead_txt} (economic_value.csv; rule: protect if P >= C/L)", "",
          "| Site | Sample | System | max V | at C/L | C/L range with V > 0 |", "|---|---|---|---|---|---|"]
    for (site, samp, sy), g in val[val["event"] == "E3"].groupby(["site", "sample", "system"]):
        pos = g.loc[g["v_at_alpha"] > 0, "alpha"]
        L.append(f"| {site} | {samp} | {sy} | {g.v_at_alpha.max():.2f} | {g.loc[g.v_at_alpha.idxmax(), 'alpha']:.2f} | "
                 + (f"{pos.min():.2f}-{pos.max():.2f}" if len(pos) else "none") + " |")
    L += ["", "## T11. Walk-forward factors, 5-95 % over runs (factor_summary.csv)", "",
          "| Site | Model | Kind | Block | 5 % | median | 95 % | clipped | runs left uncorrected |", "|---|---|---|---|---|---|---|---|---|"]
    for _, r in fac_sum.iterrows():
        L.append(f"| {r.site} | {r.model} | {r.kind} | {r.block} | {r['5%']:.2f} | {r['50%']:.2f} | {r['95%']:.2f} | {int(r.clipped)} | {int(r.n_issues_uncorrected)} |")
    L += ["", "## T12. METAR reporting by year (metar_yearly.csv)", "",
          "| Site | Year | Reports | Mean kt | <= 2 kt | Gust group | VRB | ISD-rebuilt | AUTO | E3 rate |", "|---|---|---|---|---|---|---|---|---|---|"]
    for _, r in yearly.iterrows():
        L.append(f"| {r.site} | {int(r.year)} | {int(r.n_reports):,} | {r.mean_sknt:.2f} | {r.share_le2kt:.1%} | {r.share_gust_group:.1%} | "
                 f"{r.share_vrb:.1%} | {r.share_isd_rebuilt:.0%} | {r.share_auto:.1%} | {r.rate_E3:.1%} |")
    L += ["", "## T13. Case studies (summary.json)", ""]
    if "case_study" in summary:
        c = summary["case_study"]
        L.append(f"- Chosen by the observation: {c['site']}, highest observed best-axis gust crosswind among scored cases = "
                 f"{c['peak_obs_best_axis_gust_crosswind_kt']:.1f} kt (METAR gust {c['peak_obs_gust_kt']:.0f} kt), "
                 f"window ending {c['peak_time']}; run shown: {c['init']}.")
    if "case_study_forecast" in summary:
        c = summary["case_study_forecast"]
        L.append(f"- Chosen by the forecast: {c['site']}, highest pooled raw P({c['event']}) among scored cases = "
                 f"{c['p_max']:.2f} at {c['peak_time']} (run {c['init']}, lead {c['lead_h']} h); observed: "
                 f"{'yes' if c['observed'] else 'no (false alarm)'}.")
    for tname, stratum, col in (("T14. BSS by run year (bss_by_year.csv)", "year", "Year"),
                                ("T15. BSS by valid hour (bss_by_hour.csv)", "valid_hour_utc", "Hour UTC")):
        if strata is None or strata.empty:
            continue
        st = strata[strata["stratum"] == stratum]
        st = st[~((st["system"] == "ifs_cor") | ((st["system"] == "gefs_cor") & (st["sample"] == "common")))]
        L += ["", f"## {tname}", "", f"BSS vs walk-forward climatology [95 %], {lead_txt}; {nr_txt}.", ""]
        for (site, ev, samp), g in st.groupby(["site", "event", "sample"], sort=False):
            sysl = list(dict.fromkeys(g["system"]))
            L += [f"**{site} · {ev} · {samp}**", "", f"| {col} | Cases | Event times | " + " | ".join(
                "persistence" if x == "ref_pers" else x for x in sysl) + " |", "|---|---|---|" + "---|" * len(sysl)]
            for v, gg in g.groupby("value"):
                gg = gg.set_index("system")
                k = gg.iloc[0]
                L.append(f"| {v} | {int(k.n):,} | {int(k.n_event_times):,} | " + " | ".join(_fmt_ci(gg.loc[x]) for x in sysl) + " |")
            L.append("")
    if blen is not None and not blen.empty:
        L += ["", "## T16. Bootstrap block length (block_length.csv)", "",
              "Autocorrelation of the daily mean Brier-score difference (system - walk-forward climatology) and the BSS "
              "interval with 7- and 14-day blocks, E3, all usable leads.", "",
              "| Site | Sample | System | ACF lag 1 d | lag 3 d | lag 7 d | lag 14 d | 7-day blocks | 14-day blocks |",
              "|---|---|---|---|---|---|---|---|---|"]
        for (site, samp, sy), g in blen.groupby(["site", "sample", "system"], sort=False):
            g = g.set_index("block_days")
            r7, r14 = g.loc[7], g.loc[14]
            ci = lambda r: f"{r.bss:+.2f} [{r.bss_lo:+.2f}, {r.bss_hi:+.2f}] ({int(r.n_blocks)} blocks)"
            L.append(f"| {site} | {samp} | {sy} | {r7.acf_lag1:+.2f} | {r7.acf_lag3:+.2f} | {r7.acf_lag7:+.2f} | "
                     f"{r7.acf_lag14:+.2f} | {ci(r7)} | {ci(r14)} |")
    L += ["", "## T17. Forecast availability and effective lead (lead_latency.csv)", "",
          "Effective lead = nominal lead - latency (GEFS "
          f"{LATENCY_H['gefs']:.2f} h, IFS ENS and AIFS ENS {LATENCY_H['ifs']:.2f} h after 00 UTC; pooled = the later). "
          f"Only leads >= {MIN_LEAD_H} h are scored.", "",
          "| Nominal lead (h) | Valid (UTC) | GEFS | IFS ENS / AIFS ENS | Pooled | Scored |", "|---|---|---|---|---|---|"]
    from_ll = lead_latency()
    for _, r in from_ll.iterrows():
        L.append(f"| {r.lead_h} | {r.valid_utc} | {r.eff_lead_gefs_h:+.2f} | {r.eff_lead_ifs_h:+.2f} | {r.eff_lead_pool_h:+.2f} | "
                 f"{'yes' if r.scored else 'no'} |")
    if diurnal is not None and not diurnal.empty:
        L += ["", "## T18. Diurnal cycle of the gust, raw ensemble mean vs METAR (diurnal_gust.csv)", "",
              f"Mean over scored cases (lead >= {MIN_LEAD_H} h) of the raw ensemble-mean gust speed and of the observed "
              "3-hour maximum gust (kt), by valid hour UTC. Each model on its own cases.", "",
              "| Site | Model | " + " | ".join(f"{h:02d}" for h in range(0, 24, 3)) + " |", "|---|---|" + "---|" * 8]
        for (site, m), g in diurnal.groupby(["site", "model"], sort=False):
            g = g.set_index("valid_hour_utc").reindex(range(0, 24, 3))
            L.append(f"| {site} | {m} model | " + " | ".join(f"{x:.1f}" for x in g["model_gust_kt"]) + " |")
            L.append(f"| {site} | {m} METAR | " + " | ".join(f"{x:.1f}" for x in g["metar_gust_kt"]) + " |")
    L += ["", f"Runtime {summary['runtime_s']} s, peak memory {summary['peak_rss_mb']} MB."]
    path.write_text("\n".join(L) + "\n")


# --------------------------------------------------------------------------- manifest
MANIFEST = OUT / "input_manifest.json"


def input_files() -> list[Path]:
    return P.input_files(END, SITES)


def build_manifest(until: str) -> dict:
    """Every input file with SHA-256, row count and min/max init/valid time."""
    return P.build_manifest(until, END, SITES)


def check_manifest(until: str) -> int:
    """0 if the inputs match results/phase1/input_manifest.json, 1 (with a diff) otherwise."""
    return P.check_manifest(MANIFEST, until, END, SITES)


def coverage() -> dict:
    cov = {}
    for m in MODELS:
        for s in SITES:
            months = [f.stem for f in month_files(m, s)]
            cov[f"{m}/{s}"] = months
    return cov


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sites", nargs="*", default=list(SITES))
    ap.add_argument("--no-figures", action="store_true")
    ap.add_argument("--until", default=DEFAULT_UNTIL,
                    help="data cut-off (UTC date, inclusive): runs, valid times and METAR after it are ignored")
    ap.add_argument("--check-manifest", action="store_true",
                    help="only compare the inputs with results/phase1/input_manifest.json; exit 1 on drift")
    args = ap.parse_args(argv)
    global END
    END = P.end_from_until(args.until)
    if args.check_manifest:
        sys.exit(check_manifest(args.until))
    t_start = time.time()
    for d in (OUT, IMG, WORK):
        d.mkdir(parents=True, exist_ok=True)
    cov = coverage()
    MANIFEST.write_text(json.dumps(build_manifest(args.until), indent=1))
    log("coverage: " + "; ".join(f"{k}: {months_compact(v)}" for k, v in cov.items()))

    all_metrics, all_diffs, all_rel, all_val, all_counts, all_fac, clims, cases_store = [], [], [], [], [], [], {}, {}
    all_strata, all_blen, diurnal = [], [], []
    yearly = []
    obs_store, rep_store, wides = {}, {}, {}
    for si, site in enumerate(args.sites):
        log(f"{site}: observations")
        obs, clim, reports, wf = build_observations(site)
        clims[site] = clim
        wf.reset_index().to_csv(OUT / f"climatology_walkforward_{site}.csv", index=False, float_format="%.5g")
        yearly.append(metar_yearly(site, obs))
        obs_store[site], rep_store[site] = obs, reports
        per_model = {}
        for m in MODELS:
            log(f"{site}: {m} members")
            out, fac = process_model_site(m, site, obs)
            if out is None:
                log(f"{site}: {m} no data")
                continue
            out.to_parquet(WORK / f"cases_{m}_{site}.parquet", index=False)
            per_model[m] = out
            all_fac.append(fac)
        diurnal.append(diurnal_gust(site, per_model, obs))
        if "ifs" not in per_model or "gefs" not in per_model:
            log(f"{site}: need IFS and GEFS; skipped")
            continue
        wide = assemble(site, per_model, obs, wf)
        wide.to_parquet(WORK / f"verif_{site}.parquet", index=False)
        wides[site] = wide
        log(f"{site}: verification ({len(wide)} cases)")
        mtr, dif, rel, val, cnt, strata, blen = verify_site(site, wide, SEED + si)
        all_metrics.append(mtr); all_diffs.append(dif); all_rel.append(rel); all_val.append(val); all_counts.append(cnt)
        all_strata.append(strata); all_blen.append(blen)
        del per_model

    metrics = pd.concat(all_metrics, ignore_index=True)
    diffs = pd.concat(all_diffs, ignore_index=True)
    rel = pd.concat(all_rel, ignore_index=True)
    val = pd.concat(all_val, ignore_index=True)
    counts = pd.concat(all_counts, ignore_index=True)
    fac = pd.concat(all_fac, ignore_index=True)
    fac.to_parquet(WORK / "factors.parquet", index=False)
    strata = pd.concat(all_strata, ignore_index=True)
    blen = pd.concat(all_blen, ignore_index=True)
    # Multiple comparisons: Benjamini-Hochberg over the family of reportable paired
    # differences in the main samples, all usable leads (the large T9 table).
    diffs["p_boot"] = V.bootstrap_pvalue(diffs["frac_a_better"], N_BOOT)
    fam = diffs["reportable"] & (diffs["block"] == "all") & ~diffs["sample"].isin(SENSITIVITY)
    diffs["bh_family"] = fam
    diffs["bh_reject"] = V.benjamini_hochberg(diffs["p_boot"].where(fam), q=FDR_Q)
    primary = primary_result(metrics)

    fmt = dict(index=False, float_format="%.5g")
    metrics.to_csv(OUT / "metrics.csv", **fmt)
    diffs.to_csv(OUT / "paired_differences.csv", **fmt)
    rel.to_csv(OUT / "reliability.csv", **fmt)
    val.to_csv(OUT / "economic_value.csv", **fmt)
    counts.to_csv(OUT / "event_counts.csv", **fmt)
    strata[strata["stratum"] == "year"].to_csv(OUT / "bss_by_year.csv", **fmt)
    strata[strata["stratum"] == "valid_hour_utc"].to_csv(OUT / "bss_by_hour.csv", **fmt)
    blen.to_csv(OUT / "block_length.csv", **fmt)
    lead_latency().to_csv(OUT / "lead_latency.csv", **fmt)
    diurnal = pd.concat(diurnal, ignore_index=True)
    diurnal.to_csv(OUT / "diurnal_gust.csv", **fmt)
    fac_used = fac[fac["n_days"] >= MIN_DAYS]
    fac_sum = fac_used.groupby(["site", "model", "kind", "block"])["raw_ratio"].describe(percentiles=[0.05, 0.5, 0.95])
    fac_sum["clipped"] = fac_used.groupby(["site", "model", "kind", "block"])["raw_ratio"].apply(
        lambda s: int(((s < CLIP[0]) | (s > CLIP[1])).sum()))
    fac_sum["n_issues_uncorrected"] = fac.groupby(["site", "model", "kind", "block"])["n_days"].apply(lambda s: int((s < MIN_DAYS).sum()))
    fac_sum.reset_index().to_csv(OUT / "factor_summary.csv", **fmt)
    for site, c in clims.items():
        c.reset_index().to_csv(OUT / f"climatology_{site}.csv", **fmt)

    # Observed event counts over the whole verification period (not only matched cases).
    obs_counts = []
    for site, obs in obs_store.items():
        vp = obs[obs["valid_time"] >= VERIF_START]
        cp = obs[(obs["valid_time"].dt.year >= CLIM_YEARS[0]) & (obs["valid_time"].dt.year <= CLIM_YEARS[1])]
        for e in EVENTS:
            obs_counts.append({"site": site, "event": e,
                               "verif_period_n": int(vp[e].notna().sum()), "verif_period_events": int(vp[e].sum()),
                               "clim_period_n": int(cp[e].notna().sum()), "clim_period_events": int(cp[e].sum()),
                               "events_only_with_vrb_rule_verif_period": int(((vp[e] == 1) & ~(vp[f"{e}_novrb"] == 1)).sum()),
                               "clim_period_rate": float(cp[e].mean()), "verif_period_rate": float(vp[e].mean())})
        obs_counts.append({"site": site, "event": "_missing_sustained_obs_verif", "verif_period_n": int(len(vp)),
                           "verif_period_events": int(vp["obs_speed"].isna().sum())})
        obs_counts.append({"site": site, "event": "_missing_gust_window_verif", "verif_period_n": int(len(vp)),
                           "verif_period_events": int(vp["obs_gust"].isna().sum())})
    obs_counts = pd.DataFrame(obs_counts)
    obs_counts.to_csv(OUT / "observed_event_counts.csv", **fmt)
    yearly = pd.concat(yearly, ignore_index=True)
    yearly.to_csv(OUT / "metar_yearly.csv", **fmt)

    cs = case_study(wides["LEMD"], obs_store["LEMD"], rep_store["LEMD"]) if "LEMD" in wides else None
    cs2 = case_study_by_forecast(wides["LEMD"], obs_store["LEMD"], rep_store["LEMD"]) if "LEMD" in wides else None
    if not args.no_figures:
        import phase1_figures as F  # local module next to this script
        F.make_all(metrics, rel, val, cs, IMG, BLOCKS, yearly, cs2=cs2, primary=primary, block_label=BLOCK_LABEL)

    peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024 if sys.platform == "darwin" else 1024)
    summary = {
        "generated": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
        "coverage": {k: months_compact(v) for k, v in cov.items()},
        "settings": {"until": args.until, "blocks": BLOCKS, "verif_start": str(VERIF_START.date()), "clim_years": CLIM_YEARS,
                     "factor_window_days": WINDOW_DAYS, "factor_min_days": MIN_DAYS, "factor_clip": CLIP,
                     "n_boot": N_BOOT, "bootstrap_block_days": BLOCK_DAYS, "seed": SEED,
                     "min_event_times": MIN_EVENTS, "min_bootstrap_blocks": MIN_BLOCKS,
                     "latency_h": {k: round(v, 3) for k, v in LATENCY_H.items()}, "min_scored_lead_h": MIN_LEAD_H,
                     "persistence_anchor_utc_h": PERSIST_ANCHOR_H, "fdr_q": FDR_Q, "runs": "00 UTC only"},
        "primary": primary,
        "n_paired_differences_tested": int(diffs["bh_family"].sum()),
        "n_paired_differences_bh_reject": int(diffs["bh_reject"].sum()),
        "runtime_s": round(time.time() - t_start, 1),
        "peak_rss_mb": round(peak_mb, 1),
    }
    if cs:
        summary["case_study"] = {"site": cs["site"], "peak_time": str(cs["peak_time"]), "init": str(cs["init"]),
                                 "peak_obs_best_axis_gust_crosswind_kt": cs["peak_xw_g"], "peak_obs_gust_kt": cs["peak_obs_gust"]}
    if cs2:
        summary["case_study_forecast"] = {k: (str(cs2[k]) if k in ("peak_time", "init") else cs2[k])
                                          for k in ("site", "event", "peak_time", "init", "lead_h", "p_max", "observed")}
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    write_readme_tables(metrics, diffs, obs_counts, val, fac_sum.reset_index(), yearly, summary, OUT / "readme_tables.md",
                        strata=strata, blen=blen, diurnal=diurnal)
    print_summary(metrics, diffs, counts, summary)
    import render_readme  # local module next to this script: README.md and docs/crosswind.md from results/phase1
    render_readme.main([])


def primary_result(metrics: pd.DataFrame) -> dict:
    """The declared primary result: BSS of E3 vs the walk-forward climatology, all usable
    leads, per airport. Multi-model (IFS+GEFS pooled, corrected) when the common sample is
    reportable; otherwise GEFS alone on its long sample and the multi-model result is
    'pending' (no number)."""
    out = {}
    m = metrics[(metrics["event"] == PRIMARY_EVENT) & (metrics["block"] == "all")]
    for site in sorted(m["site"].unique()):
        c = m[(m["site"] == site) & (m["sample"] == "common") & (m["system"] == "pool_cor")]
        multi = bool(len(c) and c["reportable"].iloc[0])
        samp, systems = ("common", ("pool_raw", "pool_cor")) if multi else ("gefs_long", ("gefs_raw", "gefs_cor"))
        rec = {"sample": samp, "multi_model": "reported" if multi else "pending"}
        for sy in systems + ("ref_pers",):
            r = m[(m["site"] == site) & (m["sample"] == samp) & (m["system"] == sy)]
            if r.empty:
                continue
            r = r.iloc[0]
            rec[sy] = {k: (bool(r[k]) if k == "reportable" else float(r[k])) for k in
                       ("bss", "bss_lo", "bss_hi", "bss_pers", "bss_pers_lo", "bss_pers_hi", "auc", "reportable")}
            rec.update(n_cases=int(r["n"]), n_runs=int(r["n_init_dates"]), n_event_times=int(r["n_event_times"]),
                       n_boot_blocks=int(r["n_boot_blocks"]), lead_min=int(r["lead_min"]), lead_max=int(r["lead_max"]),
                       base_rate=float(r["base_rate"]))
        out[site] = rec
    return out


def diurnal_gust(site: str, per_model: dict, obs: pd.DataFrame) -> pd.DataFrame:
    """Mean raw ensemble-mean gust speed vs mean observed 3-hour maximum gust, by valid hour
    (scored leads, verification period), on the cases where both exist."""
    rows = []
    for m, df in per_model.items():
        if m not in GUST_MODELS:
            continue
        d = df.loc[df["lead_h"] >= MIN_LEAD_H, ["valid_time", "mean_gspd_raw"]].merge(
            obs[["valid_time", "obs_gust"]], on="valid_time", how="inner").dropna()
        g = d.groupby(d["valid_time"].dt.hour).agg(model_gust_kt=("mean_gspd_raw", "mean"),
                                                    metar_gust_kt=("obs_gust", "mean"), n=("obs_gust", "size"))
        rows.append(g.rename_axis("valid_hour_utc").reset_index().assign(site=site, model=m))
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def lead_latency() -> pd.DataFrame:
    """Nominal lead, lead from the time each system is in hand, and whether it is scored."""
    leads = np.arange(3, 73, 3)
    d = pd.DataFrame({"lead_h": leads, "valid_utc": [f"D{'+' + str(h // 24) if h >= 24 else ''} {h % 24:02d}" for h in leads]})
    for m in ("gefs", "ifs", "aifs", "pool"):
        d[f"eff_lead_{m}_h"] = P.effective_lead(leads, m).round(2)
    d["scored"] = leads >= MIN_LEAD_H
    return d


def print_summary(metrics, diffs, counts, summary) -> None:
    pd.set_option("display.width", 200)
    print("\n=== Observed events in verified cases (common sample: IFS & GEFS & obs) ===")
    c = counts[counts["event"].isin(list(EVENTS))]
    print(c.pivot_table(index=["site", "event"], columns="block", values="n_events", aggfunc="first").to_string())
    print("\nbase rates:")
    print(c.pivot_table(index=["site", "event"], columns="block", values="base_rate", aggfunc="first").round(4).to_string())
    print("\n=== BS / BSS vs walk-forward 5-year climatology (95% CI), lead 3-72 h; common sample, then GEFS-only long sample ===")
    m = metrics[(metrics["block"] == "all") & metrics["sample"].isin(["common", "gefs_long"])
                & metrics["event"].isin(["E1_15", "E1_20", "E2_20", "E3", "E3b"])]
    for _, r in m.iterrows():
        flag = "" if r.reportable else "  [too few events: not reportable]"
        print(f"{r.site} {r.event:6s} {r.system:10s} n={r.n:6d} ev={r.n_events:5d} BS={r.bs:.4f} [{r.bs_lo:.4f},{r.bs_hi:.4f}] "
              f"BSS={r.bss:+.3f} [{r.bss_lo:+.3f},{r.bss_hi:+.3f}] AUC={r.auc:.3f}{flag}")
    print("\n=== Paired differences (BS_a - BS_b; <0 favours a), block 'all' ===")
    d = diffs[(diffs["block"] == "all") & diffs["event"].isin(["E1_20", "E2_20", "E3"])]
    for _, r in d.iterrows():
        flag = "" if r.reportable else "  [not reportable]"
        print(f"{r.site} {r.event:6s} {r['sample']:9s} {r.a:9s} - {r.b:9s} dBS={r.dbs:+.5f} [{r.dbs_lo:+.5f},{r.dbs_hi:+.5f}]{flag}")
    print(f"\nruntime {summary['runtime_s']} s, peak RSS {summary['peak_rss_mb']} MB")


if __name__ == "__main__":
    main()
