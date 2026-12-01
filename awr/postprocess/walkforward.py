"""Yearly walk-forward protocol and the three post-processing levels run under it.

For a test year Y: validation = issue year Y-1, training = everything before it. Hyper-
parameters are chosen on the validation year; the model is then refitted on training +
validation and predicts year Y. Besides the issue year, every training (validation) case
must have its VALID time before the start of the validation (test) year, so that no
observation of a later period is ever used (a run of 31 December verifies on 1-3 January).

EMOS (L1) is refitted daily on a rolling window of past observations; the window, the
calendar terms of the location and the distribution family are hyper-parameters chosen
on the validation year. The networks (L1c linear, L2 MLP, C+ calendar only) share one
runner (``run_net``) with the same selection budget.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass

import numpy as np
import pandas as pd

from awr.postprocess import emos as E
from awr.postprocess import families as FM
from awr.postprocess.features import BIN_EVENTS, CONFIGS, TARGETS, calendar_features, config_inputs, config_pool
from awr.postprocess.logistic import Logistic, predictors

BATCH = 1024  # network mini-batch (drn.DRN default)
SITE_INDEX = {"LEMD": 0, "LEMG": 1}


@dataclass(frozen=True)
class Split:
    test_year: int
    train: np.ndarray  # bool masks over the case table
    val: np.ndarray
    refit: np.ndarray  # train + val
    test: np.ndarray


def yearly_splits(issue_time, valid_time, test_years) -> list[Split]:
    it = pd.DatetimeIndex(pd.to_datetime(issue_time, utc=True))
    vt = pd.DatetimeIndex(pd.to_datetime(valid_time, utc=True))
    iy = it.year.to_numpy()
    out = []
    for y in test_years:
        val_start = pd.Timestamp(f"{y - 1}-01-01", tz="UTC")
        test_start = pd.Timestamp(f"{y}-01-01", tz="UTC")
        train = (iy < y - 1) & (vt < val_start)
        val = (iy == y - 1) & (vt < test_start)
        refit = (iy < y) & (vt < test_start)
        test = iy == y
        out.append(Split(int(y), np.asarray(train), np.asarray(val), np.asarray(refit), np.asarray(test)))
    return out


def _subset_mask(df: pd.DataFrame, site: str, block: str) -> np.ndarray:
    return (df["site"].to_numpy() == site) & (df["block"].to_numpy() == block)


# --------------------------------------------------------------------------- optional models
MIN_OPTIONAL_CASES = 500


def optional_guard(df: pd.DataFrame, config: str, sp: Split, min_cases: int = MIN_OPTIONAL_CASES):
    """An optional model (AIFS) may only be used where the model being evaluated was
    trained with it. Returns ``(df_select, df_final)``: in ``df_select`` (hyper-parameter
    selection: fit on train, score on validation) its presence flag is cleared on the
    validation rows when the training set holds fewer than ``min_cases`` cases with it; in
    ``df_final`` (refit on train + validation, predict the test year) it is cleared on the
    test rows when the refit set holds too few."""
    sel, fin = df, df
    opt = CONFIGS[config]["optional"]
    if opt:
        sel, fin = df.copy(), df.copy()
        for m in opt:
            ok = df[f"{m}_ok"].to_numpy(bool)
            if (ok & sp.train).sum() < min_cases:
                sel[f"{m}_ok"] = ok & ~sp.val
            if (ok & sp.refit).sum() < min_cases:
                fin[f"{m}_ok"] = ok & ~sp.test
    return sel, fin


# --------------------------------------------------------------------------- L1: EMOS
# Location variants: extra regressors besides the ensemble means.
EMOS_VARIANTS = {"plain": (), "diurnal": ("hour",), "seasonal": ("hour", "doy")}
# (window days, variant) grid of stage 1 (truncated normal); None = every past day, which
# is paired with the seasonal variant (annual harmonics replace the moving window).
EMOS_GRID = tuple((n, v) for n in (30, 60, 120, 365, 730) for v in ("plain", "diurnal")) + ((None, "seasonal"),)
EMOS_FAMILIES = ("tn", "tl", "ln", "sqrt_tn")


def emos_design(df: pd.DataFrame, pool: str, target: str, variant: str | bool = "plain"):
    """Location predictors (per-model ensemble means, then the calendar harmonics of the
    variant), pooled member variance and the observed target (NaN if absent)."""
    if variant is True or variant is False:  # backwards compatibility: diurnal flag
        variant = "diurnal" if variant else "plain"
    ycol, _, stat = TARGETS[target]
    models = pool.split("_")
    cols = [df[f"{m}_{stat}_mean"].to_numpy(float) for m in models]
    for term in EMOS_VARIANTS[variant]:
        x = 2 * np.pi * (df["hour"].to_numpy(float) / 24 if term == "hour" else df["doy"].to_numpy(float) / 365.25)
        cols += [np.sin(x), np.cos(x)]
    M = np.column_stack(cols)
    S2 = df[f"pool_{pool}_{stat}_sd"].to_numpy(float) ** 2
    y = df[ycol].to_numpy(float) if ycol in df else np.full(len(df), np.nan)
    return M, S2, y


def refit_days(window_days) -> int:
    """Refit cadence of the rolling EMOS: daily for windows up to 120 days, weekly for the
    365/730-day and all-past windows (their parameters move little in a week)."""
    return 1 if window_days is not None and window_days <= 120 else 7


def _emos_task(args):
    issue, valid, M, S2, y, n, min_days, n_ens, family = args
    return E.rolling_emos(issue, valid, M, S2, y, n, min_days, n_ens=n_ens, family=family, refit_days=refit_days(n))


def _val_crps(family, mu, sig, y, mask):
    ok = mask & np.isfinite(mu) & np.isfinite(y)
    if not ok.sum():
        return np.inf
    c = FM.crps(family, mu[ok], sig[ok], y[ok])
    # a proper score is >= 0; a negative or non-finite value means a numerically broken fit
    return float(np.mean(c)) if np.isfinite(c).all() and c.min() > -1e-9 else np.inf


def run_emos(df: pd.DataFrame, config: str, splits: list[Split], grid=EMOS_GRID, families=EMOS_FAMILIES,
             min_days: int = 20, workers: int = 4, frozen_year: int | None = None, log=print):
    """Daily-refitted EMOS per site x block x target, selected on the validation year in two
    stages: (1) window and location variant with the truncated normal, (2) family for that
    window/variant. Returns a dict with ``pred`` (test-year parameters + family per row),
    ``val`` (validation-year predictions of the chosen setting, last split), ``frozen``
    (parameters frozen at the end of the year before ``frozen_year``), ``choices``,
    ``experiments`` (every candidate's validation CRPS) and ``final`` (last daily fit)."""
    pool = config_pool(config)
    n_ens = len(pool.split("_"))
    keys_sub = [(site, block) for site in df["site"].unique() for block in sorted(df["block"].unique())]
    subs = {k: np.flatnonzero(_subset_mask(df, *k)) for k in keys_sub}

    def tasks_for(combos):
        tasks, keys = [], []
        for (site, block, target, n, var, fam) in combos:
            idx = subs[(site, block)]
            sub = df.iloc[idx]
            M, S2, y = emos_design(sub, pool, target, var)
            tasks.append((sub["init_time"].to_numpy(), sub["valid_time"].to_numpy(), M, S2, y, n, min_days, n_ens, fam))
            keys.append((site, block, target, n, var, fam))
        return tasks, keys

    res = {}
    with ProcessPoolExecutor(max_workers=workers) as ex:
        stage1 = [(s, b, t, n, v, "tn") for (s, b) in keys_sub for t in TARGETS for (n, v) in grid]
        tasks, keys = tasks_for(stage1)
        log(f"EMOS {config}: stage 1, {len(tasks)} rolling fits (site x block x target x window/variant)")
        res.update(zip(keys, ex.map(_emos_task, tasks)))
        # Stage 1 choice per split, then the families for the chosen settings only.
        chosen1 = {}
        for (site, block) in keys_sub:
            idx = subs[(site, block)]
            for t in TARGETS:
                y = df[TARGETS[t][0]].to_numpy(float)[idx]
                for sp in splits:
                    sc = {(n, v): _val_crps("tn", *res[(site, block, t, n, v, "tn")][:2], y, sp.val[idx]) for (n, v) in grid}
                    chosen1[(site, block, t, sp.test_year)] = (min(sc, key=sc.get), sc)
        stage2 = sorted({(s, b, t, nv[0], nv[1], f) for (s, b, t, _), (nv, _) in chosen1.items() for f in families
                         if f != "tn"}, key=str)
        tasks, keys = tasks_for(stage2)
        log(f"EMOS {config}: stage 2, {len(tasks)} rolling fits (families for the chosen windows)")
        res.update(zip(keys, ex.map(_emos_task, tasks)))

    out = pd.DataFrame(index=df.index)
    for t in TARGETS:
        out[f"l1_mu_{t}"], out[f"l1_sigma_{t}"] = np.nan, np.nan
        out[f"l1_family_{t}"] = ""
    val = out.copy()
    frozen = out.copy()
    choices, experiments, final = [], [], {}
    for (site, block) in keys_sub:
        idx = subs[(site, block)]
        rows = df.index[idx]
        for t in TARGETS:
            y = df[TARGETS[t][0]].to_numpy(float)[idx]
            for sp in splits:
                (n, v), sc1 = chosen1[(site, block, t, sp.test_year)]
                sc2 = {f: _val_crps(f, *res[(site, block, t, n, v, f)][:2], y, sp.val[idx]) for f in families}
                fam = min(sc2, key=sc2.get)
                mu, sig, params = res[(site, block, t, n, v, fam)]
                te = sp.test[idx]
                out.loc[rows[te], f"l1_mu_{t}"], out.loc[rows[te], f"l1_sigma_{t}"] = mu[te], sig[te]
                out.loc[rows[te], f"l1_family_{t}"] = fam
                for (nn, vv), score in sc1.items():
                    experiments.append({"level": "L1", "config": config, "site": site, "block": block, "product": t,
                                        "test_year": sp.test_year, "stage": "window/variant (tn)",
                                        "option": f"N={nn or 'all'} {vv}", "val_score": score, "metric": "CRPS",
                                        "chosen": (nn, vv) == (n, v)})
                for f, score in sc2.items():
                    experiments.append({"level": "L1", "config": config, "site": site, "block": block, "product": t,
                                        "test_year": sp.test_year, "stage": "family", "option": f, "val_score": score,
                                        "metric": "CRPS", "chosen": f == fam})
                choices.append({"level": "L1", "config": config, "site": site, "block": block, "target": t,
                                "test_year": sp.test_year, "window_days": n if n is not None else -1, "variant": v,
                                "family": fam, "val_crps": sc2[fam]})
                va = sp.val[idx]  # validation-year predictions of EVERY split (disjoint years)
                val.loc[rows[va], f"l1_mu_{t}"], val.loc[rows[va], f"l1_sigma_{t}"] = mu[va], sig[va]
                val.loc[rows[va], f"l1_family_{t}"] = fam
                if sp is splits[-1]:
                    if params:
                        d = max(params)
                        final[f"{site}|{block}|{t}"] = {"window_days": n, "variant": v, "family": fam,
                                                        "issue_day": int(d), "theta": [float(x) for x in params[d]],
                                                        "models": pool.split("_")}
                if frozen_year is not None and sp.test_year == frozen_year and params:
                    # Parameters of the last daily fit before the frozen test year, never updated.
                    cut = int((pd.Timestamp(f"{frozen_year}-01-01") - pd.Timestamp("1970-01-01")).days)
                    days = [d for d in params if d < cut]
                    if days:
                        th = params[max(days)]
                        sub = df.iloc[idx]
                        M, S2, _ = emos_design(sub, pool, t, v)
                        M, S2 = E.transform_design(M, S2, fam, n_ens)
                        later = sub["issue_year"].to_numpy() >= frozen_year
                        fm, fs = E.predict_params(th, M[later], S2[later])
                        frozen.loc[rows[later], f"l1_mu_{t}"], frozen.loc[rows[later], f"l1_sigma_{t}"] = fm, fs
                        frozen.loc[rows[later], f"l1_family_{t}"] = fam
    return {"pred": out, "val": val, "frozen": frozen, "choices": pd.DataFrame(choices),
            "experiments": pd.DataFrame(experiments), "final": final}


def emos_step_response(df: pd.DataFrame, pool: str, site: str, block: str, target: str, step_date: str,
                       factor: float = 1.2, windows=(30, 60, 120, 365, 730), days_after: int = 400,
                       workers: int = 4) -> pd.DataFrame:
    """Synthetic step: from ``step_date`` every member is ``factor`` times stronger (ensemble
    mean x factor, variance x factor^2). For each window N, the daily mean of
    (mu_step - mu_clean) / (mu_clean at the step) tells how fast the daily refit absorbs it
    (time constant of the learning loop). Plain truncated normal, original scale."""
    m = _subset_mask(df, site, block)
    sub = df[m]
    t0 = pd.Timestamp(step_date, tz="UTC")
    sub = sub[sub["init_time"] < t0 + pd.Timedelta(days=days_after)]
    M, S2, y = emos_design(sub, pool, target, "plain")
    n_ens = len(pool.split("_"))
    after = (sub["init_time"] >= t0).to_numpy()
    Ms, S2s = M.copy(), S2.copy()
    Ms[after, :n_ens] *= factor
    S2s[after] *= factor ** 2
    tasks = []
    for n in windows:
        for MM, SS in ((M, S2), (Ms, S2s)):
            tasks.append((sub["init_time"].to_numpy(), sub["valid_time"].to_numpy(), MM, SS, y, n, 20, n_ens, "tn"))
    with ProcessPoolExecutor(max_workers=workers) as ex:
        res = list(ex.map(_emos_task, tasks))
    day = ((sub["init_time"] - t0).dt.total_seconds() / 86400).round().astype(int).to_numpy()
    rows = []
    for k, n in enumerate(windows):
        mu_c, mu_s = res[2 * k][0], res[2 * k + 1][0]
        ratio = pd.Series((mu_s - mu_c) / np.maximum(np.abs(mu_c), 1.0)).groupby(day).mean()
        for d, r in ratio.items():
            if -10 <= d <= days_after:
                rows.append({"window_days": n, "day": int(d), "rel_location_error": float(r)})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- L1b: logistic
def run_logistic(df: pd.DataFrame, config: str, splits: list[Split], l2_grid=(1e-4, 1e-3, 1e-2, 1e-1),
                 fixed_l2: dict | None = None):
    """Per site x block: nested logistic models, P(E3) and P(E3b | not E3), so that
    p(E3b) = p(E3) + (1 - p(E3)) q >= p(E3). Each penalty is chosen on the validation year
    (Brier score of its own target) or taken from ``fixed_l2``; refit on train + validation,
    predict the test year. Returns pred, val (last split), choices, experiments, final."""
    out = pd.DataFrame(index=df.index, dtype=float)
    for e in BIN_EVENTS:
        out[f"l1_p_{e}"] = np.nan
    val_out = out.copy()
    choices, experiments, final = [], [], {}
    for sp in splits:
        d_sel, d_fin = optional_guard(df, config, sp)
        for site in df["site"].unique():
            for block in sorted(df["block"].unique()):
                m = _subset_mask(df, site, block)
                idx = df.index[m]
                y3 = df.loc[m, "E3"].to_numpy(float)
                y3b = df.loc[m, "E3b"].to_numpy(float)
                # Model 1: E3. Model 2: E3b among the cases without E3.
                specs = {"E3": (y3, np.isfinite(y3)), "E3b|notE3": (y3b, np.isfinite(y3b) & (y3 == 0))}
                p_val, p_fin = {}, {}
                for name, (y, has) in specs.items():
                    ev = "E3" if name == "E3" else "E3b"
                    tr, va, rf = (a[m] & has for a in (sp.train, sp.val, sp.refit))
                    scores = {}
                    key = (site, block, name, sp.test_year)
                    Xs = predictors(d_sel[m], ev, config)
                    if fixed_l2 is not None and key in fixed_l2:
                        best = fixed_l2[key]
                    elif tr.sum() >= 50 and va.sum() >= 50 and len(np.unique(y[tr])) == 2:
                        for l2 in l2_grid:
                            pp = Logistic(l2).fit(Xs[tr], y[tr]).predict_proba(Xs[va])
                            scores[l2] = float(np.mean((pp - y[va]) ** 2))
                            experiments.append({"level": "L1b", "config": config, "site": site, "block": block,
                                                "product": name, "test_year": sp.test_year, "stage": "penalty",
                                                "option": f"l2={l2:g}", "val_score": scores[l2], "metric": "BS"})
                        best = min(scores, key=scores.get)
                    else:
                        best = l2_grid[len(l2_grid) // 2]
                    for ex in experiments[-len(scores):] if scores else []:
                        ex["chosen"] = ex["option"] == f"l2={best:g}"
                    trv = sp.train[m] & has
                    if trv.sum() >= 50 and len(np.unique(y[trv])) == 2:
                        p_val[name] = Logistic(best).fit(Xs[trv], y[trv]).predict_proba(Xs)
                    Xf = predictors(d_fin[m], ev, config)
                    p_fin[name] = Logistic(best).fit(Xf[rf], y[rf]).predict_proba(Xf)
                    choices.append({"level": "L1b", "config": config, "site": site, "block": block, "target": name,
                                    "test_year": sp.test_year, "l2": best, "fixed": not scores})
                    if sp is splits[-1]:
                        final[f"{site}|{block}|{name}"] = best
                te = sp.test[m]
                p3, q = p_fin["E3"], p_fin["E3b|notE3"]
                out.loc[idx[te], "l1_p_E3"] = p3[te]
                out.loc[idx[te], "l1_p_E3b"] = (p3 + (1 - p3) * q)[te]
                if len(p_val) == 2:
                    va = sp.val[m]
                    val_out.loc[idx[va], "l1_p_E3"] = p_val["E3"][va]
                    val_out.loc[idx[va], "l1_p_E3b"] = (p_val["E3"] + (1 - p_val["E3"]) * p_val["E3b|notE3"])[va]
    return {"pred": out, "val": val_out, "choices": pd.DataFrame(choices), "experiments": pd.DataFrame(experiments),
            "final": final}


def fit_logistic_final(df: pd.DataFrame, config: str, l2_by_key: dict) -> dict:
    """Operational nested logistic models refitted on every case (valid time < cut-off)."""
    models = {}
    for key, l2 in l2_by_key.items():
        site, block, name = key.split("|", 2)
        sub = df[_subset_mask(df, site, block)]
        y3 = sub["E3"].to_numpy(float)
        if name == "E3":
            y, has, ev = y3, np.isfinite(y3), "E3"
        else:
            y = sub["E3b"].to_numpy(float)
            has, ev = np.isfinite(y) & (y3 == 0), "E3b"
        models[key] = Logistic(l2).fit(predictors(sub, ev, config)[has], y[has]).to_dict()
    return models


# --------------------------------------------------------------------------- networks (L1c, L2, C+)
CALENDAR_COLUMNS = ("hour_sin", "hour_cos", "doy_sin", "doy_cos", "in_window")
NET_LEVELS = {
    # level: (inputs, hidden grid)
    "L2": ("full", ((64,), (64, 64))),
    "L1c": ("full", ((),)),
    "L1cm": ("full", ((),)),  # linear, family imposed = L2's choice per test year (matched Q2)
    "Cplus": ("calendar", ((64,), (64, 64))),
}
NET_FAMILIES = ("tn", "tl", "ln", "sqrt_tn")


def net_inputs(df: pd.DataFrame, config: str, inputs: str = "full") -> pd.DataFrame:
    """Input matrix of a network level: every configuration input ("full") or only the
    calendar terms ("calendar": hour and day of year sin/cos, scoring-window flag; the site
    enters through the embedding)."""
    if inputs == "calendar":
        return calendar_features(df)[list(CALENDAR_COLUMNS)]
    return config_inputs(df, config)


def drn_arrays(df: pd.DataFrame, config: str, inputs: str = "full"):
    X = net_inputs(df, config, inputs)
    site = df["site"].map(SITE_INDEX).to_numpy()
    Y = np.column_stack([df["y_xw"].to_numpy(float), df["y_gust"].to_numpy(float),
                         df["E3"].to_numpy(float), df["E3b"].to_numpy(float)])
    return X, site, Y


def net_scores(pred: dict, family: str, Y, sd) -> dict:
    """Validation / test scores of a network prediction: CRPS (kt) per head, Brier per
    event, and the selection score = sum of CRPS / training sd + BS (comparable across
    families, all on the original scale)."""
    out = {}
    for i, h in enumerate(("xw", "gust")):
        y = Y[:, i]
        ok = np.isfinite(y)
        out[f"crps_{h}"] = float(np.mean(FM.crps(family, pred[f"mu_{h}"][ok], pred[f"sigma_{h}"][ok], y[ok])))
    for j, e in enumerate(("E3", "E3b")):
        y = Y[:, 2 + j]
        ok = np.isfinite(y)
        out[f"bs_{e}"] = float(np.mean((pred[f"p_{e}"][ok] - y[ok]) ** 2))
    out["select"] = out["crps_xw"] / sd[0] + out["crps_gust"] / sd[1] + out["bs_E3"] + out["bs_E3b"]
    return out


IMPORTANCE_GROUPS = {
    "calendar: hour": ("hour_sin", "hour_cos"),
    "calendar: day of year": ("doy_sin", "doy_cos"),
    "lead": ("lead",),
    "u, v": ("_u_", "_v_"),
    "speed": ("_spd_",),
    "gust speed": ("_gspd_",),
    "best-axis crosswind": ("_xws_", "_xwg_"),
    "preferential-runway components": ("_xwcfg_", "_twcfg_", "_xwcs_", "_twcs_"),
    "member fractions": ("_frac_",),
}


def _group_columns(columns, keys):
    cols = []
    for c in columns:
        cc = f"_{c}_"
        if any(k in cc or k == c for k in keys):
            cols.append(c)
    return cols


def permutation_importance(model, X: pd.DataFrame, site, Y, family, sd, seed: int = 0) -> list[dict]:
    """Increase of the test scores when one group of inputs is permuted across cases
    (Rasp and Lerch 2018): which information the network actually uses."""
    rng = np.random.default_rng(seed)
    base = net_scores(model.predict(X.to_numpy(float), site), family, Y, sd)
    rows = []
    for g, keys in IMPORTANCE_GROUPS.items():
        cols = _group_columns(X.columns, keys)
        if not cols:
            continue
        Xp = X.copy()
        perm = rng.permutation(len(Xp))
        Xp[cols] = Xp[cols].to_numpy()[perm]
        sc = net_scores(model.predict(Xp.to_numpy(float), site), family, Y, sd)
        rows.append({"group": g, "n_columns": len(cols),
                     **{f"d_{k}": sc[k] - base[k] for k in ("crps_xw", "crps_gust", "bs_E3", "bs_E3b")}})
    return rows


def run_net(df: pd.DataFrame, config: str, splits: list[Split], level: str = "L2", families=NET_FAMILIES,
            n_seeds: int = 5, n_seeds_select: int = 2, max_epochs: int = 60, fixed: dict | None = None,
            executor=None, importance: bool = False, keep_models: bool = False, family_by_year: dict | None = None,
            log=print) -> dict:
    """One network level under the yearly walk-forward. Per test year, on the validation
    year: (1) architecture (hidden grid of the level) and epochs by early stopping with the
    truncated normal; (2) distribution family for that architecture (selection score of
    ``net_scores``, original scale). ``fixed[test_year] = (hidden, family, epochs)`` skips
    the selection. ``family_by_year[test_year] = family`` imposes the family (both stages use
    it): the matched comparison of Q2, where the linear level gets the family and loss the
    network chose, so L2 - L1cm isolates the hidden layers. Then ``n_seeds`` nets refitted on train + validation predict the test
    year. Returns pred (mu/sigma/family per head, p_E3, p_E3b), val (validation-year
    predictions of the chosen setting, last split), choices, experiments, seed_scores
    (per-seed test scores), importance, final, models."""
    from awr.postprocess.drn import DRN

    inputs, hidden_grid = NET_LEVELS[level]
    out = pd.DataFrame(index=df.index)
    for h in ("xw", "gust"):
        out[f"mu_{h}"], out[f"sigma_{h}"], out[f"family_{h}"] = np.nan, np.nan, ""
    out["p_E3"], out["p_E3b"] = np.nan, np.nan
    val_out = out.copy()
    choices, experiments, seed_rows, imp_rows, models, final = [], [], [], [], {}, None

    def put(frame, rows, pred, fam):
        for h in ("xw", "gust"):
            frame.loc[rows, f"mu_{h}"], frame.loc[rows, f"sigma_{h}"] = pred[f"mu_{h}"], pred[f"sigma_{h}"]
            frame.loc[rows, f"family_{h}"] = fam
        frame.loc[rows, "p_E3"], frame.loc[rows, "p_E3b"] = pred["p_E3"], pred["p_E3b"]

    for sp in splits:
        tr, va, rf, te = sp.train, sp.val, sp.refit, sp.test
        if tr.sum() < 500 or va.sum() < 500 or te.sum() == 0:
            log(f"{level} {config} {sp.test_year}: too little data (train {tr.sum()}, val {va.sum()}); skipped")
            continue
        d_sel, d_fin = optional_guard(df, config, sp)
        Xs, site_s, Y = drn_arrays(d_sel, config, inputs)
        Xs_a = Xs.to_numpy(float)
        sd = np.array([np.nanstd(Y[tr, 0]), np.nanstd(Y[tr, 1])])
        sel_model = None
        if fixed is not None and sp.test_year in fixed:
            best_h, fam, epochs = fixed[sp.test_year]
            best_h = tuple(best_h)
        else:
            sel = {}
            f0 = family_by_year.get(sp.test_year, "tn") if family_by_year else "tn"
            for h in hidden_grid:
                m = DRN(hidden=h, n_seeds=n_seeds_select, family=f0, max_epochs=max_epochs, seed0=100).fit(
                    Xs_a[tr], site_s[tr], Y[tr], Xs_a[va], site_s[va], Y[va], executor=executor)
                sc = net_scores(m.predict(Xs_a[va], site_s[va]), f0, Y[va], sd)
                sel[h] = (sc["select"], int(np.median(m.best_epochs)), m)
                experiments.append({"level": level, "config": config, "site": "both", "block": "all", "product": "all",
                                    "test_year": sp.test_year, "stage": f"architecture ({f0})", "option": str(h),
                                    "val_score": sc["select"], "metric": "selection score"})
            best_h = min(sel, key=lambda h: sel[h][0])
            for ex in experiments[-len(hidden_grid):]:
                ex["chosen"] = ex["option"] == str(best_h)
            fams = {f0: (sel[best_h][0], sel[best_h][1], sel[best_h][2])}
            for f in (() if family_by_year else families):
                if f == f0:
                    continue
                m = DRN(hidden=best_h, n_seeds=n_seeds_select, family=f, max_epochs=max_epochs, seed0=100).fit(
                    Xs_a[tr], site_s[tr], Y[tr], Xs_a[va], site_s[va], Y[va], executor=executor)
                sc = net_scores(m.predict(Xs_a[va], site_s[va]), f, Y[va], sd)
                fams[f] = (sc["select"], int(np.median(m.best_epochs)), m)
            for f, (score, _, _) in fams.items():
                experiments.append({"level": level, "config": config, "site": "both", "block": "all", "product": "all",
                                    "test_year": sp.test_year, "stage": f"family ({best_h})", "option": f,
                                    "val_score": score, "metric": "selection score"})
            fam = min(fams, key=lambda f: fams[f][0])
            for ex in experiments[-len(fams):]:
                ex["chosen"] = ex["option"] == fam
            epochs = max(fams[fam][1], 1)
            sel_model = fams[fam][2]
        Xf, site_f, Yf = drn_arrays(d_fin, config, inputs)
        Xf_a = Xf.to_numpy(float)
        model = DRN(hidden=best_h, n_seeds=n_seeds, family=fam, seed0=0).fit(
            Xf_a[rf], site_f[rf], Yf[rf], epochs=epochs, columns=Xf.columns, executor=executor)
        pred = model.predict(Xf_a[te], site_f[te], per_seed=True)
        put(out, df.index[te], pred, fam)
        for k, ps in enumerate(pred["seeds"]):
            seed_rows.append({"level": level, "config": config, "test_year": sp.test_year, "seed": k, "family": fam,
                              "rows": np.flatnonzero(te), **{key: ps[key] for key in ps}})
        if sel_model is not None:  # validation-year predictions of every split (disjoint years)
            put(val_out, df.index[va], sel_model.predict(Xs_a[va], site_s[va]), fam)
        if importance:
            for r in permutation_importance(model, Xf.loc[te], site_f[te], Yf[te], fam, sd, seed=sp.test_year):
                imp_rows.append({"level": level, "config": config, "test_year": sp.test_year, **r})
        if keep_models:
            models[sp.test_year] = model
        choices.append({"level": level, "config": config, "test_year": sp.test_year, "hidden": str(best_h),
                        "family": fam, "epochs": epochs, "fixed": sel_model is None, "n_train": int(tr.sum()),
                        "n_val": int(va.sum()), "n_refit": int(rf.sum())})
        log(f"{level} {config} {sp.test_year}: hidden {best_h}, {fam}, {epochs} epochs"
            + (" (fixed)" if sel_model is None else ""))
        final = {"hidden": best_h, "family": fam, "epochs": epochs}
    return {"pred": out, "val": val_out, "choices": pd.DataFrame(choices), "experiments": pd.DataFrame(experiments),
            "seed_preds": seed_rows, "importance": pd.DataFrame(imp_rows), "final": final, "models": models}


def fit_net_final(df: pd.DataFrame, config: str, level: str, hidden, family: str, epochs: int, n_seeds: int = 5,
                  executor=None):
    from awr.postprocess.drn import DRN

    X, site, Y = drn_arrays(df, config, NET_LEVELS[level][0])
    return DRN(hidden=hidden, n_seeds=n_seeds, family=family).fit(X.to_numpy(float), site, Y, epochs=epochs,
                                                                  columns=X.columns, executor=executor)


def run_net_periodic(df: pd.DataFrame, config: str, level: str, settings: dict, start: str, freq: str = "MS",
                     n_seeds: int = 2, executor=None, log=print) -> pd.DataFrame:
    """Refit a network every period (default: monthly) on everything observed before the
    period starts (valid time < start), with the hyper-parameters chosen for that year on
    its validation year (``settings[year] = (hidden, family, epochs)``); predict the
    period's runs. Shows the value of learning more often than yearly."""
    from awr.postprocess.drn import DRN

    inputs = NET_LEVELS[level][0]
    X, site, Y = drn_arrays(df, config, inputs)
    Xa = X.to_numpy(float)
    it = df["init_time"]
    vt = df["valid_time"]
    out = pd.DataFrame(index=df.index, columns=["mu_xw", "sigma_xw", "mu_gust", "sigma_gust", "p_E3", "p_E3b"],
                       dtype=float)
    out["family"] = ""
    end = it.max() + pd.Timedelta(days=1)
    periods = pd.date_range(pd.Timestamp(start, tz="UTC"), end, freq=freq)
    for k, p0 in enumerate(periods):
        p1 = periods[k + 1] if k + 1 < len(periods) else end
        te = ((it >= p0) & (it < p1)).to_numpy()
        if not te.any() or p0.year not in settings:
            continue
        hidden, fam, epochs = settings[p0.year]
        trn = (vt < p0).to_numpy()
        m = DRN(hidden=tuple(hidden), n_seeds=n_seeds, family=fam).fit(Xa[trn], site[trn], Y[trn], epochs=epochs,
                                                                         executor=executor)
        pred = m.predict(Xa[te], site[te])
        for c in ("mu_xw", "sigma_xw", "mu_gust", "sigma_gust", "p_E3", "p_E3b"):
            out.loc[df.index[te], c] = pred[c]
        out.loc[df.index[te], "family"] = fam
    log(f"{level} {config}: periodic refits ({freq}) from {start}: {len(periods)} periods")
    return out


def learning_curve(df: pd.DataFrame, config: str, level: str, setting: tuple, test_year: int,
                   histories_days=(91, 182, 365, 730, 1095, 1461, None), n_seeds: int = 2, executor=None) -> list:
    """Skill in ``test_year`` as a function of the length of history used for training (the
    most recent H days before the year; None = all). The number of gradient steps is kept
    equal to the full-history fit (epochs x batches per epoch, batch ``BATCH``; recorded as
    ``steps``), so short histories are not simply under-trained."""
    from awr.postprocess.drn import DRN

    hidden, fam, epochs = setting
    X, site, Y = drn_arrays(df, config, NET_LEVELS[level][0])
    Xa = X.to_numpy(float)
    t0 = pd.Timestamp(f"{test_year}-01-01", tz="UTC")
    vt, it = df["valid_time"], df["init_time"]
    te = (it.dt.year == test_year).to_numpy()
    full = (vt < t0).to_numpy()
    rows = []
    first = it[full].min()
    for H in histories_days:
        if H and t0 - pd.Timedelta(days=H) <= first:
            continue  # longer than the history available: same fit as "all"
        trn = full & ((it >= t0 - pd.Timedelta(days=H)).to_numpy() if H else True)
        # same number of optimiser steps as the full-history fit (steps = epochs x batches)
        steps = epochs * int(np.ceil(full.sum() / BATCH))
        ep = int(np.ceil(steps / max(int(np.ceil(trn.sum() / BATCH)), 1)))
        steps_h = ep * int(np.ceil(trn.sum() / BATCH))
        m = DRN(hidden=tuple(hidden), n_seeds=n_seeds, family=fam).fit(Xa[trn], site[trn], Y[trn], epochs=ep,
                                                                         executor=executor)
        pred = m.predict(Xa[te], site[te])
        rows.append({"history_days": H if H else int((t0 - it[full].min()).days), "all_history": H is None, "family": fam,
                     "n_train": int(trn.sum()), "epochs": ep, "steps": steps_h, "steps_full": steps,
                     "rows": np.flatnonzero(te), **pred})
    return rows
