"""Per-case scores of every level and the verification tables of phase 2.

``case_scores`` turns the predictions of a configuration (one row per test case; for every
level the family and the two parameters per continuous target, and the event
probabilities) into per-case quantities: CRPS, PIT, threshold-weighted CRPS, central-80 %
coverage and p95/p99 exceedance indicators, E2 probabilities. ``verify`` scores them on
identical cases per product with the 7-day block bootstrap (paired differences), the
Diebold-Mariano contrast and Benjamini-Hochberg q-values for the secondary results.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from awr import pipeline as P
from awr import verify as V
from awr.postprocess import evaluation as EV
from awr.postprocess import families as FM
from awr.postprocess.coherence import bound_events
from awr.postprocess.features import E2_THRESHOLDS, EXCEED_KT, PROB_EVENTS, TARGETS

LEVELS = ("L0", "L1", "L1c", "L1cm", "L2", "Cplus")
PARAMETRIC = ("L1", "L1c", "L1cm", "L2", "Cplus")
PAIRS = (("L1", "L0"), ("L1c", "L1"), ("L2", "L1cm"), ("L1cm", "L1c"), ("L2", "L1c"), ("L2", "L1"), ("L2", "L0"),
         ("L2", "Cplus"), ("L1c", "Cplus"))
# Primary contrasts (protocol, amendment of 2026-12-01): Q1 = L1 - L0 and L2 - L0; Q2 = L2 - L1cm
# (same inputs, family and loss; only the hidden layers differ). Only on the primary
# products and lead 9-72 h ("all"); every other reportable contrast is secondary (BH).
PRIMARY_PAIRS = {("L1", "L0"), ("L2", "L0"), ("L2", "L1cm")}
EVENT_PAIRS = (("L0", "P"), ("L1", "P"), ("L2", "P"))  # conditional persistence: binary events only
PRIMARY = {("xw", "CRPS"), ("E3", "BS")}
MIN_BLOCKS = 30
TW_THRESHOLDS = (15.0, 20.0)
ALL_BLOCKS = list(P.BLOCKS) + ["all"]


def _by_family(fam_col, fn):
    """Apply ``fn(family, mask)`` to every family present in ``fam_col``; returns the
    concatenated per-row result."""
    fam_col = np.asarray(fam_col, object)
    out = None
    for f in pd.unique(fam_col):
        if not isinstance(f, str) or not f:
            continue
        m = fam_col == f
        r = fn(f, m)
        if out is None:
            out = np.full((len(fam_col),) + np.shape(r)[1:], np.nan)
        out[m] = r
    return np.full(len(fam_col), np.nan) if out is None else out


def case_scores(pred: pd.DataFrame, levels=LEVELS) -> pd.DataFrame:
    """Adds, per level, ``<lv>_crps_<t>``, ``<lv>_pit_<t>``, ``<lv>_tw15_<t>``,
    ``<lv>_tw20_<t>``, ``<lv>_cover80_<t>``, ``<lv>_exceed95_<t>``, ``<lv>_exceed99_<t>``
    and ``<lv>_p_E2_*`` (from the xw distribution) to ``pred``. L0 columns come from the
    feature table (ensemble)."""
    new = {}
    for t, (ycol, _, _) in TARGETS.items():
        y = pred[ycol].to_numpy(float)
        for lv in levels:
            if f"{lv}_mu_{t}" not in pred and f"{lv}_q10_{t}" not in pred:
                continue  # level without this product (e.g. ISO: events only)
            if f"{lv}_mu_{t}" not in pred:
                # member-like levels (L0 raw ensemble, AnEn, QGB, BMA, POOL): per-case
                # scores precomputed from their members / quantiles
                q = {k: pred[f"{lv}_{k}_{t}"].to_numpy(float) for k in ("q10", "q90", "q95", "q99")}
                for k in ("crps", "pit", "tw15", "tw20"):
                    new[f"{lv}_{k}_{t}"] = pred[f"{lv}_{k}_{t}"].to_numpy(float)
            else:
                mu, sig = pred[f"{lv}_mu_{t}"].to_numpy(float), pred[f"{lv}_sigma_{t}"].to_numpy(float)
                fam = pred[f"{lv}_family_{t}"].to_numpy(object)
                ok = np.isfinite(mu) & np.isfinite(y)
                fam_ok = np.where(ok, fam, "")
                new[f"{lv}_crps_{t}"] = _by_family(fam_ok, lambda f, m: FM.crps(f, mu[m], sig[m], y[m]))
                new[f"{lv}_pit_{t}"] = _by_family(fam_ok, lambda f, m: FM.cdf(f, y[m], mu[m], sig[m]))
                for thr in TW_THRESHOLDS:
                    new[f"{lv}_tw{int(thr)}_{t}"] = _by_family(fam_ok, lambda f, m: FM.tw_crps(f, mu[m], sig[m], y[m], thr))
                q = {f"q{int(100 * a)}": _by_family(fam_ok, lambda f, m, a=a: FM.quantile(f, a, mu[m], sig[m]))
                     for a in (0.1, 0.9, 0.95, 0.99)}
                if t == "xw":
                    fam_all = np.where(np.isfinite(mu), fam, "")
                    for e, thr in E2_THRESHOLDS.items():
                        new[f"{lv}_p_{e}"] = _by_family(fam_all, lambda f, m: FM.prob_exceed(f, thr, mu[m], sig[m]))
            ind = EV.interval_and_tail_indicators(q["q10"], q["q90"], q["q95"], q["q99"], y)
            valid = np.isfinite(y) & np.isfinite(q["q10"])
            for k, v in ind.items():
                new[f"{lv}_{k}_{t}"] = np.where(valid, v, np.nan)
    # Physical coherence (awr.postprocess.coherence): P(E) <= P(gust >= g_E) under the same
    # level's gust distribution, for E3, E3b and the E2 probabilities.
    coh = []
    for lv in levels:
        if lv not in PARAMETRIC or f"{lv}_mu_gust" not in pred:
            continue
        probs = {e: (new[f"{lv}_p_{e}"] if f"{lv}_p_{e}" in new else pred[f"{lv}_p_{e}"].to_numpy(float))
                 for e in ("E3", "E3b", *E2_THRESHOLDS) if f"{lv}_p_{e}" in new or f"{lv}_p_{e}" in pred}
        capped, binding = bound_events(probs, pred[f"{lv}_family_gust"].to_numpy(object),
                                       pred[f"{lv}_mu_gust"].to_numpy(float), pred[f"{lv}_sigma_gust"].to_numpy(float),
                                       pred["site"].to_numpy(object))
        for e, p in capped.items():
            new[f"{lv}_p_{e}"] = p
            coh.append({"level": lv, "event": e, "frac_capped": binding[e]})
    keep = pred.drop(columns=[c for c in new if c in pred])
    out = pd.concat([keep, pd.DataFrame(new, index=pred.index)], axis=1)
    out.attrs["coherence"] = coh
    return out


def exceed_matrix(pred: pd.DataFrame, lv: str, kts=EXCEED_KT) -> np.ndarray:
    """Forecast P(xw > t) at 1..40 kt (n_cases x thresholds) for the threshold decomposition."""
    if f"{lv}_mu_xw" not in pred:
        return pred[[f"{lv}_ex{k}_xw" for k in kts]].to_numpy(float)
    mu, sig = pred[f"{lv}_mu_xw"].to_numpy(float), pred[f"{lv}_sigma_xw"].to_numpy(float)
    fam = pred[f"{lv}_family_xw"].to_numpy(object)
    th = np.asarray(kts, float)
    return _by_family(fam, lambda f, m: 1 - FM.cdf(f, th[None, :], mu[m][:, None], sig[m][:, None]))


def _reportable(sub, o, blocks):
    ev_t, nonev_t = P.event_time_counts(sub["valid_time"].to_numpy(), o)
    nb = int(np.unique(blocks).size)
    return ev_t, nonev_t, bool(ev_t >= P.MIN_EVENTS and nonev_t >= P.MIN_EVENTS and nb >= MIN_BLOCKS)


def verify(pred: pd.DataFrame, config: str, seed: int, levels=LEVELS, years_label: str = "all", blocks=None,
           extra_pairs=(), allow_primary: bool = True) -> dict:
    """Score tables for one configuration (all levels on identical cases per product).
    ``blocks``: values of the ``block`` column to score separately (default: the lead
    blocks), plus "all"."""
    rows = {k: [] for k in ("scores", "diffs", "tails", "pit", "corp", "reliability", "yearly", "by_hour")}
    levels = [lv for lv in levels if f"{lv}_crps_xw" in pred or f"{lv}_p_E3" in pred]
    pairs = [p for p in (*PAIRS, *extra_pairs) if p[0] in levels and p[1] in levels]
    prim_pairs = PRIMARY_PAIRS if allow_primary else set()
    lead_blocks = list(blocks) if blocks is not None else list(P.BLOCKS)
    for si, site in enumerate(sorted(pred["site"].unique())):
        ps = pred[pred["site"] == site]
        for b in lead_blocks + ["all"]:
            sub_b = ps if b == "all" else ps[ps["block"] == b]
            # ---------------- continuous targets
            for t, (ycol, _, _) in TARGETS.items():
                lv_t = [lv for lv in levels if f"{lv}_crps_{t}" in pred]
                pairs_t = [p for p in pairs if p[0] in lv_t and p[1] in lv_t]
                if "L0" not in lv_t:
                    continue
                ok = sub_b[ycol].notna() & sub_b[f"clim_crps_{t}"].notna()
                for lv in lv_t:
                    ok &= sub_b[f"{lv}_crps_{t}"].notna()
                sub = sub_b[ok]
                if sub.empty:
                    continue
                bblocks = V.date_blocks(sub["init_date"], P.BLOCK_DAYS)
                sc = {lv: sub[f"{lv}_crps_{t}"].to_numpy(float) for lv in lv_t}
                sc["clim"] = sub[f"clim_crps_{t}"].to_numpy(float)
                bc = V.bootstrap_scores(sc, bblocks, ref=sc["clim"], n_boot=P.N_BOOT, seed=seed + si, pairs=pairs_t)
                b0 = V.bootstrap_scores(sc, bblocks, ref=sc["L0"], n_boot=P.N_BOOT, seed=seed + si)
                bcp = V.bootstrap_scores(sc, bblocks, ref=sc["Cplus"], n_boot=P.N_BOOT, seed=seed + si) if "Cplus" in sc else None
                base = dict(config=config, site=site, product=t, metric="CRPS", block=b, n=len(sub),
                            n_init_dates=int(sub["init_date"].nunique()), n_boot_blocks=bc["n_blocks"],
                            years=years_label, reportable=bc["n_blocks"] >= MIN_BLOCKS)
                for name in sc:
                    r, r0 = bc["ci"][name], b0["ci"][name]
                    rec = {**base, "level": name, "score": r["score"], "score_lo": r["score_lo"], "score_hi": r["score_hi"],
                           "skill_clim": r["skill"], "skill_clim_lo": r["skill_lo"], "skill_clim_hi": r["skill_hi"],
                           "skill_l0": r0["skill"], "skill_l0_lo": r0["skill_lo"], "skill_l0_hi": r0["skill_hi"]}
                    if bcp is not None:
                        rc = bcp["ci"][name]
                        rec.update(skill_cplus=rc["skill"], skill_cplus_lo=rc["skill_lo"], skill_cplus_hi=rc["skill_hi"])
                    rows["scores"].append(rec)
                for key, d in bc["diff"].items():
                    a, bb = key.split("-")
                    dm = EV.diebold_mariano(sc[a], sc[bb], sub["init_date"])
                    rows["diffs"].append({**base, "a": a, "b": bb, "d": d["d"], "d_lo": d["d_lo"], "d_hi": d["d_hi"],
                                          "frac_a_better": d["frac_a_better"], **dm,
                                          "primary": (t, "CRPS") in PRIMARY and b == "all" and (a, bb) in prim_pairs})
                if b == "all":
                    # tails: indicators and threshold-weighted CRPS, bootstrap on the same blocks
                    for lv in lv_t:
                        ind = {k: sub[f"{lv}_{k}_{t}"].to_numpy(float) for k in ("cover80", "exceed95", "exceed99")}
                        tw = {f"tw{int(x)}": sub[f"{lv}_tw{int(x)}_{t}"].to_numpy(float) for x in TW_THRESHOLDS}
                        bt = V.bootstrap_scores({**ind, **tw}, bblocks, n_boot=P.N_BOOT, seed=seed + si)
                        rec = {**base, "level": lv}
                        for k in list(ind) + list(tw):
                            ci = bt["ci"][k]
                            rec.update({k: ci["score"], f"{k}_lo": ci["score_lo"], f"{k}_hi": ci["score_hi"]})
                        rows["tails"].append(rec)
                    for lv in lv_t:
                        h, _ = np.histogram(sub[f"{lv}_pit_{t}"].to_numpy(float), bins=np.linspace(0, 1, 11))
                        rows["pit"].append({**base, "level": lv, **{f"bin{i}": int(c) for i, c in enumerate(h)}})
                    if t == "xw":
                        y = sub[ycol].to_numpy(float)
                        for lv in lv_t:
                            dec = EV.crps_threshold_decomposition(exceed_matrix(sub, lv), y, EXCEED_KT)
                            rows["corp"].append({**base, "level": lv, "product": "xw (CRPS, 1-40 kt)", **dec})
                    for y_, g in sub.groupby("issue_year"):
                        cl = g[f"clim_crps_{t}"].mean()
                        rows["yearly"].append({"config": config, "site": site, "product": t, "test_year": int(y_),
                                               "n": len(g), **{f"{lv}_skill_clim": 1 - g[f"{lv}_crps_{t}"].mean() / cl
                                                               for lv in lv_t}})
                    for h_, g in sub.groupby("hour"):
                        rows["by_hour"].append({"config": config, "site": site, "product": t, "hour_utc": int(h_),
                                                "n": len(g), **{f"{lv}_score": g[f"{lv}_crps_{t}"].mean() for lv in lv_t},
                                                "clim_score": g[f"clim_crps_{t}"].mean()})
            # ---------------- binary events
            for e in PROB_EVENTS:
                lv_e = [lv for lv in levels if f"{lv}_p_{e}" in pred]
                ok = sub_b[e].notna() & sub_b[f"wclim_{e}"].notna()
                has_p = f"pers_{e}" in sub_b
                if has_p:
                    ok &= sub_b[f"pers_{e}"].notna()
                for lv in lv_e:
                    ok &= sub_b[f"{lv}_p_{e}"].notna()
                sub = sub_b[ok]
                if sub.empty:
                    continue
                o = sub[e].to_numpy(float)
                psys = {lv: sub[f"{lv}_p_{e}"].to_numpy(float) for lv in lv_e}
                psys["clim"] = sub[f"wclim_{e}"].to_numpy(float)
                if has_p:
                    psys["P"] = sub[f"pers_{e}"].to_numpy(float)
                bblocks = V.date_blocks(sub["init_date"], P.BLOCK_DAYS)
                epairs = [p for p in pairs if p[0] in lv_e and p[1] in lv_e] + ([p for p in EVENT_PAIRS if p[0] in psys] if has_p else [])
                bt = V.bootstrap_brier(psys, o, bblocks, p_ref=psys["clim"], n_boot=P.N_BOOT, seed=seed + si, pairs=epairs)
                ev_t, nonev_t, rep = _reportable(sub, o, bblocks)
                base = dict(config=config, site=site, product=e, metric="BS", block=b, n=len(o), n_events=int(o.sum()),
                            n_event_times=ev_t, n_nonevent_times=nonev_t, base_rate=float(o.mean()),
                            n_boot_blocks=bt["n_blocks"], n_boot_blocks_with_events=int(np.unique(bblocks[o == 1]).size),
                            years=years_label, reportable=rep)
                sq = {k: (p - o) ** 2 for k, p in psys.items()}
                for name, p in psys.items():
                    ci = bt["ci"][name]
                    rows["scores"].append({**base, "level": name, "score": ci["bs"], "score_lo": ci["bs_lo"],
                                           "score_hi": ci["bs_hi"], "skill_clim": ci["bss"], "skill_clim_lo": ci["bss_lo"],
                                           "skill_clim_hi": ci["bss_hi"], "auc": V.roc_auc(p, o)})
                for key, d in bt["diff"].items():
                    a, bb = key.split("-")
                    dm = EV.diebold_mariano(sq[a], sq[bb], sub["init_date"])
                    rows["diffs"].append({**base, "a": a, "b": bb, "d": d["dbs"], "d_lo": d["dbs_lo"], "d_hi": d["dbs_hi"],
                                          "frac_a_better": d["frac_a_better"], **dm,
                                          "primary": (e, "BS") in PRIMARY and b == "all" and (a, bb) in prim_pairs})
                if b == "all":
                    for lv in list(lv_e) + ["clim"] + (["P"] if has_p else []):
                        rows["corp"].append({**base, "level": lv, **{k: v for k, v in EV.corp_decomposition(psys[lv], o).items()}})
                        if lv != "clim":
                            rows["reliability"].append(EV.corp_reliability(psys[lv], o).assign(
                                config=config, site=site, event=e, level=lv))
                    for y_, g in sub.groupby("issue_year"):
                        oo = g[e].to_numpy(float)
                        ref = np.mean((g[f"wclim_{e}"].to_numpy(float) - oo) ** 2)
                        rows["yearly"].append({"config": config, "site": site, "product": e, "test_year": int(y_),
                                               "n": len(g), "n_events": int(oo.sum()),
                                               **{f"{lv}_skill_clim": 1 - np.mean((g[f"{lv}_p_{e}"].to_numpy(float) - oo) ** 2) / ref
                                                  if ref > 0 else np.nan for lv in lv_e}})
    out = {k: (pd.concat(v, ignore_index=True) if k == "reliability" and v else pd.DataFrame(v)) for k, v in rows.items()}
    d = out["diffs"]
    if len(d):
        d["q_bh"] = bh_family(d)
    return out


def bh_family(d: pd.DataFrame) -> np.ndarray:
    """Benjamini-Hochberg q-values over the SECONDARY family, fixed before looking at the
    p-values: every protocol contrast (all pairs, all products, every lead block and "all")
    that is not primary and is reportable (>= 20 event / non-event times and >= 30
    bootstrap blocks). Primary and non-reportable rows get no q-value (NaN)."""
    elig = (~d["primary"].astype(bool)) & d["reportable"].astype(bool) & np.isfinite(d["dm_p"].to_numpy(float))
    q = np.full(len(d), np.nan)
    q[elig.to_numpy()] = EV.bh_qvalues(d.loc[elig, "dm_p"].to_numpy(float))
    return q


def seed_spread(seed_preds: list[dict], table: pd.DataFrame, levels=("L2", "L1c", "Cplus")) -> pd.DataFrame:
    """Standard deviation across the individual seeds of the test scores (CRPS of xw, BS of
    E3), per level and site: the noise floor against which L2 - L1c is read. ``rows`` of
    each seed prediction are labels of ``table`` (the configuration's case table)."""
    acc = {}
    for r in seed_preds:
        if r["level"] not in levels:
            continue
        sub = table.loc[r["rows"]]
        for site in sub["site"].unique():
            m = (sub["site"] == site).to_numpy()
            y = sub["y_xw"].to_numpy(float)[m]
            ok = np.isfinite(y)
            c = FM.crps(r["family"], r["mu_xw"][m][ok], r["sigma_xw"][m][ok], y[ok])
            o = sub["E3"].to_numpy(float)[m]
            ok3 = np.isfinite(o)
            b = (r["p_E3"][m][ok3] - o[ok3]) ** 2
            a = acc.setdefault((r["level"], r["seed"], site), [[], []])
            a[0].append(c)
            a[1].append(b)
    rows = [{"level": lv, "seed": k, "site": site, "crps_xw": float(np.concatenate(v[0]).mean()),
             "bs_E3": float(np.concatenate(v[1]).mean())} for (lv, k, site), v in acc.items()]
    t = pd.DataFrame(rows)
    if t.empty:
        return t
    return t.groupby(["level", "site"]).agg(n_seeds=("seed", "nunique"), crps_xw_mean=("crps_xw", "mean"),
                                            crps_xw_sd=("crps_xw", "std"), bs_E3_mean=("bs_E3", "mean"),
                                            bs_E3_sd=("bs_E3", "std")).reset_index()
