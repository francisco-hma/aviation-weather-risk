"""Secondary levels (protocol amendment 2, 2026-12-01; registered before the confirmatory
run). They are scored on the same rows and under the same yearly walk-forward as the
primary ladder, reported in separate tables with Benjamini-Hochberg q-values, and are NOT
candidates for the delivered level (``predict`` serves L1 / L1c / L2, chosen on validation).

* ``AnEn``: analog ensemble (Delle Monache et al. 2013). For every case, the k past cases
  of the same site and lead whose forecasts are closest (standardised Euclidean distance on
  a few ensemble statistics) give an empirical distribution of the observed values; event
  probabilities are the analogs' event frequencies. k chosen on the validation year.
* ``QGB``: gradient-boosted quantile regression on the network's inputs, 20 quantile levels
  (mid-points (j + 0.5)/20), sorted so that they never cross; CRPS approximated by the
  quantile (pinball) loss, CRPS ~ 2/K sum_k QS_tau_k. Events: gradient-boosted classifiers
  for P(E3) and P(E3b | not E3) (nested). LightGBM could not be loaded on this machine (its
  wheel needs a system libomp that is not installed), so scikit-learn's
  HistGradientBoosting, the same histogram gradient-boosting algorithm, is used. Number of
  trees by early stopping on the validation year; other settings fixed (``GB_PARAMS``).
* ``BMA``: Bayesian model averaging (Raftery et al. 2005) with exchangeable members per
  ensemble model (Fraley et al. 2010): kernel N(a_m + b_m x, s^2) per member, truncated
  at 0 in the predictive distribution, bias terms by least squares, weights per model and
  the common s by EM. Continuous targets only.
* ``ISO``: isotonic recalibration of P(E3) and P(E3b) of the level (L1, L1c or L2) with
  the lowest validation Brier score, fitted on that validation year (per site).
* ``POOL``: linear pool F = w F_L1 + (1 - w) F_L2 of the EMOS and network distributions (and
  P = w P_L1 + (1 - w) P_L2 for events), w on a 0.1 grid chosen on the validation year.

Mixtures (BMA, POOL) are scored from their CDF on a 0.05-kt grid (CRPS and twCRPS by
integrating (F - 1{x >= y})^2 with the step at y placed exactly). The validation
predictions used by ISO and POOL are those whose hyper-parameters were chosen on the same
validation year (slightly optimistic for the weights; the test year is never used).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.special import ndtr

from awr import verify as V
from awr.postprocess import families as FM
from awr.postprocess.evaluation import ensemble_quantiles
from awr.postprocess.features import CONFIGS, E2_THRESHOLDS, EXCEED_KT, TARGETS, config_pool

SECONDARY = ("AnEn", "QGB", "BMA", "ISO", "POOL")
QGB_LEVELS = (np.arange(20) + 0.5) / 20
ANEN_K = (10, 20, 40, 80, 160)  # 40 was the edge on the first development run
ANEN_STATS = ("xwg_mean", "gspd_mean", "u_mean", "v_mean", "xwg_sd")
GB_PARAMS = dict(learning_rate=0.05, max_leaf_nodes=31, min_samples_leaf=100, l2_regularization=1.0, max_bins=255)
GB_MAX_ITER = 1000  # 400 bound for xw on the first development run
POOL_W = np.round(np.arange(0, 1.01, 0.1), 2)
GRID = np.arange(0.0, 100.0001, 0.05)  # kt, CDF grid for mixtures (linear interpolation in between)
TW = (15.0, 20.0)


# --------------------------------------------------------------------------- scoring helpers
def member_columns(lv: str, t: str, x, y, seed: int = 0) -> dict:
    """Per-case columns of a member-like forecast (members x: (n, m), NaN allowed)."""
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    has = np.isfinite(x).any(axis=1)
    out = {f"{lv}_{k}_{t}": np.full(len(y), np.nan) for k in ("crps", "pit", "tw15", "tw20", "q10", "q90", "q95", "q99")}
    if has.any():
        xx, yy = x[has], y[has]
        out[f"{lv}_crps_{t}"][has] = V.crps_ensemble(xx, yy)
        out[f"{lv}_pit_{t}"][has] = V.pit_ensemble(xx, yy, rng=np.random.default_rng(seed))
        for thr in TW:
            out[f"{lv}_tw{int(thr)}_{t}"][has] = FM.tw_crps_ensemble(xx, yy, thr)
        q = ensemble_quantiles(xx)
        for j, k in enumerate(("q10", "q90", "q95", "q99")):
            out[f"{lv}_{k}_{t}"][has] = q[:, j]
    if t == "xw":
        nn = np.maximum(np.isfinite(x).sum(axis=1), 1)
        for kt in EXCEED_KT:
            out[f"{lv}_ex{kt}_xw"] = np.where(has, np.nansum(x > kt, axis=1) / nn, np.nan)
        for e, thr in E2_THRESHOLDS.items():
            out[f"{lv}_p_{e}"] = np.where(has, np.nansum(x >= thr, axis=1) / nn, np.nan)
    return out


def quantile_columns(lv: str, t: str, q, y, seed: int = 0) -> dict:
    """Columns of a forecast given by quantiles at the mid-levels QGB_LEVELS: CRPS and
    twCRPS by the pinball approximation 2/K sum QS (on max(., t) for twCRPS); the other
    columns treat the quantiles as equally weighted members."""
    q = np.sort(np.asarray(q, float), axis=1)
    y = np.asarray(y, float)
    tau = QGB_LEVELS[None, :] if q.shape[1] == len(QGB_LEVELS) else ((np.arange(q.shape[1]) + 0.5) / q.shape[1])[None, :]
    out = member_columns(lv, t, q, y, seed)

    def pin(qq, yy):
        return 2 * np.mean(((yy[:, None] < qq) - tau) * (qq - yy[:, None]), axis=1)

    ok = np.isfinite(q).all(axis=1) & np.isfinite(y)
    out[f"{lv}_crps_{t}"] = np.where(ok, pin(np.nan_to_num(q), np.nan_to_num(y)), np.nan)
    for thr in TW:
        out[f"{lv}_tw{int(thr)}_{t}"] = np.where(ok, pin(np.maximum(np.nan_to_num(q), thr), np.maximum(np.nan_to_num(y), thr)),
                                                 np.nan)
    return out


def cdf_grid_columns(lv: str, t: str, F, y) -> dict:
    """Columns of a forecast given by its CDF on ``GRID`` (F: (n, len(GRID)), non-decreasing,
    F(GRID[-1]) ~ 1)."""
    F = np.clip(np.maximum.accumulate(np.asarray(F, float), axis=1), 0, 1)
    y = np.asarray(y, float)
    n = len(y)
    h = GRID[1] - GRID[0]
    out = {}
    ok = np.isfinite(F).all(axis=1) & np.isfinite(y)
    yy = np.clip(np.nan_to_num(y), GRID[0], GRID[-1])
    j = np.minimum((yy / h).astype(int), len(GRID) - 2)
    frac = (yy - GRID[j]) / h
    rows = np.arange(n)
    Fy = F[rows, j] + frac * (F[rows, j + 1] - F[rows, j])

    def integral(lo_from):
        """int (F - 1{x >= y})^2 dx over [lo_from, GRID[-1]] with the step at max(y, lo_from)."""
        a = np.searchsorted(GRID, lo_from)
        G1 = np.concatenate([np.zeros((n, 1)), np.cumsum((F[:, 1:] ** 2 + F[:, :-1] ** 2) / 2 * h, axis=1)], axis=1)
        G2 = np.concatenate([np.zeros((n, 1)), np.cumsum(((1 - F[:, 1:]) ** 2 + (1 - F[:, :-1]) ** 2) / 2 * h, axis=1)],
                            axis=1)
        ys = np.maximum(yy, lo_from)
        js = np.minimum((ys / h).astype(int), len(GRID) - 2)
        fs = (ys - GRID[js]) / h
        Fs = F[rows, js] + fs * (F[rows, js + 1] - F[rows, js])
        # below the step: F^2 from lo_from to ys; above: (1 - F)^2 from ys to the end
        g1 = G1[rows, js] + (F[rows, js] ** 2 + Fs ** 2) / 2 * (ys - GRID[js]) - G1[:, a]
        g2 = G2[:, -1] - G2[rows, js] - ((1 - F[rows, js]) ** 2 + (1 - Fs) ** 2) / 2 * (ys - GRID[js])
        return g1 + g2

    out[f"{lv}_crps_{t}"] = np.where(ok, integral(0.0), np.nan)
    for thr in TW:
        out[f"{lv}_tw{int(thr)}_{t}"] = np.where(ok, integral(thr), np.nan)
    out[f"{lv}_pit_{t}"] = np.where(ok, Fy, np.nan)
    for k, a in (("q10", 0.1), ("q90", 0.9), ("q95", 0.95), ("q99", 0.99)):
        idx = np.minimum((F < a).sum(axis=1), len(GRID) - 1)
        out[f"{lv}_{k}_{t}"] = np.where(ok, GRID[idx], np.nan)
    if t == "xw":
        for kt in EXCEED_KT:
            out[f"{lv}_ex{kt}_xw"] = np.where(ok, 1 - F[:, int(round(kt / h))], np.nan)
        for e, thr in E2_THRESHOLDS.items():
            out[f"{lv}_p_{e}"] = np.where(ok, 1 - F[:, int(round(thr / h))], np.nan)
    return out


def _tn_cdf_grid(mu, sigma):
    """(n, len(GRID)) CDF of TN(mu, sigma) truncated at 0."""
    mu, sigma = np.asarray(mu, float)[:, None], np.asarray(sigma, float)[:, None]
    p0 = ndtr(-mu / sigma)
    return np.clip((ndtr((GRID[None, :] - mu) / sigma) - p0) / np.maximum(1 - p0, 1e-300), 0, 1)


def param_cdf_grid(family, mu, sigma) -> np.ndarray:
    fam = np.asarray(family, object)
    out = np.full((len(mu), len(GRID)), np.nan)
    for f in pd.unique(fam):
        if not isinstance(f, str) or not f:
            continue
        m = (fam == f) & np.isfinite(mu)
        if m.any():
            out[m] = FM.cdf(f, GRID[None, :], np.asarray(mu)[m][:, None], np.asarray(sigma)[m][:, None])
    return out


# --------------------------------------------------------------------------- AnEn
def _anen_X(df, config):
    cols = [f"{m}_{s}" for m in CONFIGS[config]["required"] for s in ANEN_STATS if f"{m}_{s}" in df]
    return df[cols].to_numpy(float)


def _analogs(Xtr, Xq, k):
    from sklearn.neighbors import NearestNeighbors

    mu, sd = Xtr.mean(axis=0), Xtr.std(axis=0)
    sd[sd < 1e-9] = 1.0
    nn = NearestNeighbors(n_neighbors=min(k, len(Xtr))).fit((Xtr - mu) / sd)
    return nn.kneighbors((Xq - mu) / sd, return_distance=False)


def anen(df: pd.DataFrame, config: str, splits, log=print) -> dict:
    X = _anen_X(df, config)
    fin = np.isfinite(X).all(axis=1)
    y = {t: df[TARGETS[t][0]].to_numpy(float) for t in TARGETS}
    ev = {e: df[e].to_numpy(float) for e in ("E3", "E3b")}
    site, lead = df["site"].to_numpy(), df["lead_h"].to_numpy()
    n = len(df)
    mem = {t: np.full((n, max(ANEN_K)), np.nan) for t in TARGETS}
    pe = {e: np.full(n, np.nan) for e in ev}
    choices, experiments = [], []
    for sp in splits:
        # (1) k on the validation year: analogs from the training years
        val_scores = {}
        for k in ANEN_K:
            tot, cnt = 0.0, 0
            for s in np.unique(site):
                for L in np.unique(lead):
                    g = (site == s) & (lead == L) & fin
                    tr = np.flatnonzero(g & sp.train & np.isfinite(y["xw"]))
                    va = np.flatnonzero(g & sp.val & np.isfinite(y["xw"]))
                    if len(tr) < max(ANEN_K) or not len(va):
                        continue
                    nb = tr[_analogs(X[tr], X[va], k)]
                    c = V.crps_ensemble(y["xw"][nb], y["xw"][va])
                    tot, cnt = tot + np.nansum(c), cnt + np.isfinite(c).sum()
            val_scores[k] = tot / max(cnt, 1)
            experiments.append({"level": "AnEn", "config": config, "site": "both", "block": "all", "product": "xw",
                                "test_year": sp.test_year, "stage": "k", "option": f"k={k}",
                                "val_score": val_scores[k], "metric": "CRPS"})
        kb = min(val_scores, key=val_scores.get)
        for ex in experiments[-len(ANEN_K):]:
            ex["chosen"] = ex["option"] == f"k={kb}"
        choices.append({"level": "AnEn", "config": config, "test_year": sp.test_year, "k": kb})
        # (2) test year: analogs from train + validation (valid time before the test year)
        for s in np.unique(site):
            for L in np.unique(lead):
                g = (site == s) & (lead == L) & fin
                tr = np.flatnonzero(g & sp.refit & np.isfinite(y["xw"]) & np.isfinite(y["gust"]))
                te = np.flatnonzero(g & sp.test)
                if len(tr) < kb or not len(te):
                    continue
                nb = tr[_analogs(X[tr], X[te], kb)]
                for t in TARGETS:
                    mem[t][te, :kb] = y[t][nb]
                for e in ev:
                    with np.errstate(all="ignore"):
                        pe[e][te] = np.nanmean(ev[e][nb], axis=1)
        log(f"AnEn {config} {sp.test_year}: k = {kb}")
    cols = {}
    for t in TARGETS:
        cols.update(member_columns("AnEn", t, mem[t], y[t], seed=11))
    p3 = pe["E3"]
    cols["AnEn_p_E3"], cols["AnEn_p_E3b"] = p3, np.fmax(pe["E3b"], p3)
    return {"cols": pd.DataFrame(cols, index=df.index), "choices": pd.DataFrame(choices),
            "experiments": pd.DataFrame(experiments)}


# --------------------------------------------------------------------------- QGB
def _gb_reg(tau, n_iter=None, early=False):
    from sklearn.ensemble import HistGradientBoostingRegressor

    return HistGradientBoostingRegressor(loss="quantile", quantile=float(tau), max_iter=n_iter or GB_MAX_ITER,
                                         early_stopping=False, random_state=0, **GB_PARAMS)


def _gb_clf(n_iter=None):
    from sklearn.ensemble import HistGradientBoostingClassifier

    return HistGradientBoostingClassifier(max_iter=n_iter or GB_MAX_ITER, early_stopping=False, random_state=0,
                                          **GB_PARAMS)


def _best_iter(model, Xv, score_fn):
    """Number of trees minimising the validation score (staged predictions)."""
    best, best_i = np.inf, 1
    for i, pv in enumerate(model.staged_predict(Xv) if not hasattr(model, "predict_proba") else
                           (p[:, 1] for p in model.staged_predict_proba(Xv)), start=1):
        if i % 10 and i != model.n_iter_:
            continue
        sc = score_fn(pv)
        if sc < best:
            best, best_i = sc, i
    return best_i, best


def qgb(df: pd.DataFrame, config: str, splits, log=print) -> dict:
    from threadpoolctl import threadpool_limits

    from awr.postprocess.walkforward import drn_arrays, optional_guard

    n = len(df)
    qs = {t: np.full((n, len(QGB_LEVELS)), np.nan) for t in TARGETS}
    p3, q3b = np.full(n, np.nan), np.full(n, np.nan)
    choices, experiments = [], []
    with threadpool_limits(4):
        for sp in splits:
            d_sel, d_fin = optional_guard(df, config, sp)
            Xs, site_s, Y = drn_arrays(d_sel, config, "full")
            Xs = np.column_stack([Xs.to_numpy(float), site_s])
            Xf, site_f, Yf = drn_arrays(d_fin, config, "full")
            Xf = np.column_stack([Xf.to_numpy(float), site_f])
            tr, va, rf, te = sp.train, sp.val, sp.refit, sp.test
            rec = {"level": "QGB", "config": config, "test_year": sp.test_year}
            for j, t in enumerate(TARGETS):
                ok_tr, ok_va, ok_rf = (m & np.isfinite(Y[:, j]) for m in (tr, va, rf))
                # number of trees: median model (tau = 0.5) by validation pinball loss
                m = _gb_reg(0.5).fit(Xs[ok_tr], Y[ok_tr, j])
                yv = Y[ok_va, j]
                it, sc = _best_iter(m, Xs[ok_va], lambda pv: np.mean(np.abs(pv - yv)))
                rec[f"trees_{t}"] = it
                experiments.append({"level": "QGB", "config": config, "site": "both", "block": "all", "product": t,
                                    "test_year": sp.test_year, "stage": "trees (median model)", "option": f"{it} trees",
                                    "val_score": sc, "metric": "MAE", "chosen": True})
                for k, tau in enumerate(QGB_LEVELS):
                    mk = _gb_reg(tau, it).fit(Xf[ok_rf], Yf[ok_rf, j])
                    qs[t][te, k] = mk.predict(Xf[te])
            # events: P(E3) and P(E3b | not E3)
            for name, (col, cond) in {"E3": (2, None), "E3b|notE3": (3, 2)}.items():
                has_s = np.isfinite(Y[:, col]) & ((Y[:, cond] == 0) if cond is not None else True)
                has_f = np.isfinite(Yf[:, col]) & ((Yf[:, cond] == 0) if cond is not None else True)
                trm, vam, rfm = tr & has_s, va & has_s, rf & has_f
                if len(np.unique(Y[trm, col])) < 2 or len(np.unique(Yf[rfm, col])) < 2:
                    continue
                c = _gb_clf().fit(Xs[trm], Y[trm, col])
                yv = Y[vam, col]
                it, sc = _best_iter(c, Xs[vam], lambda pv: np.mean((pv - yv) ** 2))
                rec[f"trees_{name}"] = it
                experiments.append({"level": "QGB", "config": config, "site": "both", "block": "all", "product": name,
                                    "test_year": sp.test_year, "stage": "trees", "option": f"{it} trees",
                                    "val_score": sc, "metric": "BS", "chosen": True})
                pc = _gb_clf(it).fit(Xf[rfm], Yf[rfm, col]).predict_proba(Xf[te])[:, 1]
                (p3 if name == "E3" else q3b)[te] = pc
            choices.append(rec)
            log(f"QGB {config} {sp.test_year}: trees {rec}")
    cols = {}
    for t in TARGETS:
        cols.update(quantile_columns("QGB", t, qs[t], df[TARGETS[t][0]].to_numpy(float), seed=12))
    cols["QGB_p_E3"] = p3
    cols["QGB_p_E3b"] = p3 + (1 - p3) * q3b
    return {"cols": pd.DataFrame(cols, index=df.index), "choices": pd.DataFrame(choices),
            "experiments": pd.DataFrame(experiments)}


# --------------------------------------------------------------------------- BMA
def _bma_fit(y, groups, n_iter: int = 60):
    """Exchangeable BMA: groups = list of (n, m_g) member arrays (one per model).
    Returns ([(a_g, b_g)], weights, s)."""
    coefs = []
    for x in groups:
        xm = np.nanmean(x, axis=1)
        A = np.column_stack([np.ones(len(y)), xm])
        coefs.append(np.linalg.lstsq(A, y, rcond=None)[0])
    w = np.full(len(groups), 1.0 / len(groups))
    resid = [y[:, None] - (c[0] + c[1] * x) for c, x in zip(coefs, groups)]
    s = np.sqrt(np.nanmean(np.concatenate(resid, axis=1) ** 2))
    for _ in range(n_iter):
        dens = [w_g / np.isfinite(r).sum(axis=1, keepdims=True) * np.exp(-0.5 * (r / s) ** 2) / s
                for w_g, r in zip(w, resid)]
        tot = np.nansum(np.concatenate(dens, axis=1), axis=1, keepdims=True) + 1e-300
        z = [np.nan_to_num(dd / tot) for dd in dens]
        w = np.array([zz.sum(axis=1).mean() for zz in z])
        s = np.sqrt(sum((zz * np.nan_to_num(r) ** 2).sum() for zz, r in zip(z, resid)) / len(y))
    return coefs, w / w.sum(), s


def _bma_cdf(groups, coefs, w, s, chunk: int = 1500):
    n = groups[0].shape[0]
    F = np.zeros((n, len(GRID)))
    for c0 in range(0, n, chunk):
        sl = slice(c0, c0 + chunk)
        acc = np.zeros((min(chunk, n - c0), len(GRID)))
        for (a, b), w_g, x in zip(coefs, w, groups):
            xs = x[sl]
            cnt = np.maximum(np.isfinite(xs).sum(axis=1), 1)
            for k in range(xs.shape[1]):
                mu = a + b * xs[:, k]
                ok = np.isfinite(mu)
                if ok.any():
                    acc[ok] += (w_g / cnt[ok])[:, None] * _tn_cdf_grid(mu[ok], np.full(ok.sum(), s))
        F[sl] = acc
    return F


def _put(cols: dict, new: dict, rows, n: int):
    for k, v in new.items():
        if k not in cols:
            cols[k] = np.full(n, np.nan)
        cols[k][rows] = v


def bma(df: pd.DataFrame, config: str, splits, members: dict, log=print, chunk: int = 1500) -> dict:
    """``members[(model, target)]``: (n, m) arrays aligned with ``df`` rows."""
    models = [m for m in ("ifs", "gefs") if m in CONFIGS[config]["required"]]
    n = len(df)
    cols = {}
    choices = []
    for t in TARGETS:
        y = df[TARGETS[t][0]].to_numpy(float)
        for sp in splits:
            for s in df["site"].unique():
                for b in df["block"].unique():
                    g = (df["site"] == s).to_numpy() & (df["block"] == b).to_numpy()
                    groups = [members[(m, t)].astype(float) for m in models]
                    fin = np.all([np.isfinite(x).any(axis=1) for x in groups], axis=0)
                    rf = np.flatnonzero(g & sp.refit & fin & np.isfinite(y))
                    te = np.flatnonzero(g & sp.test & fin)
                    if len(rf) < 200 or not len(te):
                        continue
                    coefs, w, sd = _bma_fit(y[rf], [x[rf] for x in groups])
                    for c0 in range(0, len(te), chunk):
                        r = te[c0:c0 + chunk]
                        F = _bma_cdf([x[r] for x in groups], coefs, w, sd, chunk=chunk)
                        _put(cols, cdf_grid_columns("BMA", t, F, y[r]), r, n)
                    choices.append({"level": "BMA", "config": config, "test_year": sp.test_year, "site": s, "block": b,
                                    "target": t, "weights": ",".join(f"{m}:{v:.2f}" for m, v in zip(models, w)),
                                    "sigma": sd, "bias": ";".join(f"{m}:{c[0]:.2f}+{c[1]:.2f}x" for m, c in zip(models, coefs))})
        log(f"BMA {config} {t}: done")
    return {"cols": pd.DataFrame(cols, index=df.index), "choices": pd.DataFrame(choices)}


# --------------------------------------------------------------------------- ISO and POOL
def iso(val: pd.DataFrame, pred: pd.DataFrame, splits_years, levels=("L1", "L1c", "L2")) -> dict:
    """Isotonic recalibration of the best level's P(E3), P(E3b) (validation Brier score),
    per test year and site; nested and capped like the other levels by ``case_scores``."""
    from sklearn.isotonic import IsotonicRegression

    out = pd.DataFrame(np.nan, index=pred.index, columns=["ISO_p_E3", "ISO_p_E3b"])
    choices = []
    for yr in splits_years:
        v = val[val["val_for_test_year"] == yr]
        p = pred[pred["issue_year"] == yr]
        for s in p["site"].unique():
            vs, ps = v[v["site"] == s], p[p["site"] == s]
            bs = {}
            for lv in levels:
                o = vs["E3"].to_numpy(float)
                pp = vs[f"{lv}_p_E3"].to_numpy(float) if f"{lv}_p_E3" in vs else np.full(len(vs), np.nan)
                ok = np.isfinite(o) & np.isfinite(pp)
                if ok.sum() > 100:
                    bs[lv] = np.mean((pp[ok] - o[ok]) ** 2)
            if not bs:
                continue
            lv = min(bs, key=bs.get)
            for e in ("E3", "E3b"):
                o = vs[e].to_numpy(float)
                pp = vs[f"{lv}_p_{e}"].to_numpy(float)
                ok = np.isfinite(o) & np.isfinite(pp)
                ir = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip").fit(pp[ok], o[ok])
                pt = ps[f"{lv}_p_{e}"].to_numpy(float)
                res = np.full(len(pt), np.nan)
                res[np.isfinite(pt)] = ir.predict(pt[np.isfinite(pt)])
                out.loc[ps.index, f"ISO_p_{e}"] = res
            out.loc[ps.index, "ISO_p_E3b"] = np.fmax(out.loc[ps.index, "ISO_p_E3b"], out.loc[ps.index, "ISO_p_E3"])
            # the cap uses the gust distribution of the recalibrated level
            for c in ("family", "mu", "sigma"):
                out.loc[ps.index, f"ISO_{c}_gust_src"] = ps[f"{lv}_{c}_gust"].to_numpy()
            choices.append({"level": "ISO", "test_year": yr, "site": s, "base_level": lv, "val_bs_E3": bs[lv]})
    return {"cols": out, "choices": pd.DataFrame(choices)}


def pool(val: pd.DataFrame, pred: pd.DataFrame, splits_years, a: str = "L1", b: str = "L2", chunk: int = 2000) -> dict:
    """Linear pool w F_a + (1 - w) F_b; w per test year and target (and per event) on the
    validation year."""
    cols, choices, experiments = {}, [], []
    out_cols = {}
    n = len(pred)
    for t, (ycol, _, _) in TARGETS.items():
        for yr in splits_years:
            v = val[val["val_for_test_year"] == yr]
            okv = np.isfinite(v[ycol].to_numpy(float)) & v[f"{a}_mu_{t}"].notna().to_numpy() & v[f"{b}_mu_{t}"].notna().to_numpy()
            v = v[okv]
            if len(v) < 500:
                continue
            if len(v) > 4000:  # subsample for speed and memory (fixed seed)
                v = v.sample(4000, random_state=yr)
            Fa = param_cdf_grid(v[f"{a}_family_{t}"].to_numpy(object), v[f"{a}_mu_{t}"].to_numpy(float), v[f"{a}_sigma_{t}"].to_numpy(float))
            Fb = param_cdf_grid(v[f"{b}_family_{t}"].to_numpy(object), v[f"{b}_mu_{t}"].to_numpy(float), v[f"{b}_sigma_{t}"].to_numpy(float))
            yv = v[ycol].to_numpy(float)
            sc = {w: float(np.mean(cdf_grid_columns("x", t, w * Fa + (1 - w) * Fb, yv)[f"x_crps_{t}"])) for w in POOL_W}
            wb = min(sc, key=sc.get)
            for w, s_ in sc.items():
                experiments.append({"level": "POOL", "config": "", "site": "both", "block": "all", "product": t,
                                    "test_year": yr, "stage": f"weight of {a}", "option": f"w={w:.1f}",
                                    "val_score": s_, "metric": "CRPS", "chosen": w == wb})
            choices.append({"level": "POOL", "test_year": yr, "product": t, f"w_{a}": wb})
            rows = np.flatnonzero((pred["issue_year"] == yr).to_numpy())
            for c0 in range(0, len(rows), chunk):
                r = rows[c0:c0 + chunk]
                pa = param_cdf_grid(pred[f"{a}_family_{t}"].to_numpy(object)[r], pred[f"{a}_mu_{t}"].to_numpy(float)[r],
                                    pred[f"{a}_sigma_{t}"].to_numpy(float)[r])
                pb = param_cdf_grid(pred[f"{b}_family_{t}"].to_numpy(object)[r], pred[f"{b}_mu_{t}"].to_numpy(float)[r],
                                    pred[f"{b}_sigma_{t}"].to_numpy(float)[r])
                _put(out_cols, cdf_grid_columns("POOL", t, wb * pa + (1 - wb) * pb, pred[ycol].to_numpy(float)[r]), r, n)
    for e in ("E3", "E3b"):
        res = np.full(len(pred), np.nan)
        for yr in splits_years:
            v = val[val["val_for_test_year"] == yr]
            o = v[e].to_numpy(float)
            pa, pb = v[f"{a}_p_{e}"].to_numpy(float), v[f"{b}_p_{e}"].to_numpy(float)
            ok = np.isfinite(o) & np.isfinite(pa) & np.isfinite(pb)
            if ok.sum() < 100:
                continue
            sc = {w: float(np.mean((w * pa[ok] + (1 - w) * pb[ok] - o[ok]) ** 2)) for w in POOL_W}
            wb = min(sc, key=sc.get)
            choices.append({"level": "POOL", "test_year": yr, "product": e, f"w_{a}": wb})
            m = (pred["issue_year"] == yr).to_numpy()
            res[m] = wb * pred.loc[m, f"{a}_p_{e}"].to_numpy(float) + (1 - wb) * pred.loc[m, f"{b}_p_{e}"].to_numpy(float)
        out_cols[f"POOL_p_{e}"] = res
    out_cols["POOL_p_E3b"] = np.fmax(out_cols["POOL_p_E3b"], out_cols["POOL_p_E3"])
    out_cols = {k: v for k, v in out_cols.items()}
    return {"cols": pd.DataFrame(out_cols, index=pred.index), "choices": pd.DataFrame(choices),
            "experiments": pd.DataFrame(experiments)}
