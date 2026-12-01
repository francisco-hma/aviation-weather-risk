"""Verification tools of phase 2 that ``awr.verify`` does not provide (kept here so that
the shared module stays owned by phase 1): Diebold-Mariano test, Benjamini-Hochberg
false-discovery control, CORP reliability and score decomposition (isotonic
recalibration), threshold decomposition of the CRPS, interval coverage and tail
exceedance.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import norm

DM_LAG_DAYS = 7  # Newey-West lag of the daily loss-difference series (runs overlap up to 3 days)


# --------------------------------------------------------------------------- significance
def diebold_mariano(loss_a, loss_b, dates, lag: int = DM_LAG_DAYS) -> dict:
    """Diebold and Mariano (1995) test on the DAILY mean loss difference (one value per run
    date), with a Newey-West (Bartlett) long-run variance. Negative mean favours a.

    Lags are CALENDAR lags: the autocovariance at lag k uses only the pairs of days exactly
    k days apart that are both present (missing run dates are not treated as adjacent).
    Weighting: every run date counts equally here, whereas the block bootstrap weights cases
    (a date with more valid cases weighs more); the two can differ when the number of cases
    per date varies (e.g. AIFS 6-hourly cases, scoring windows)."""
    d = pd.Series(np.asarray(loss_a, float) - np.asarray(loss_b, float)).groupby(
        pd.to_datetime(pd.Series(dates)).dt.tz_localize(None).dt.normalize().to_numpy()).mean().sort_index()
    d = d[np.isfinite(d.to_numpy())]
    T = len(d)
    if T < 10:
        return {"dm_stat": np.nan, "dm_p": np.nan, "n_days": T}
    day = ((d.index - d.index[0]) / pd.Timedelta(days=1)).to_numpy().astype(int)
    full = np.full(day[-1] + 1, np.nan)
    xm = d.to_numpy() - d.to_numpy().mean()
    full[day] = xm
    lrv = np.dot(xm, xm) / T
    for k in range(1, lag + 1):
        if k >= len(full):
            break
        prod = full[k:] * full[:-k]
        lrv += 2 * (1 - k / (lag + 1)) * np.nansum(prod) / T
    stat = d.to_numpy().mean() / np.sqrt(lrv / T) if lrv > 0 else np.nan
    return {"dm_stat": float(stat), "dm_p": float(2 * norm.sf(abs(stat))) if np.isfinite(stat) else np.nan,
            "n_days": T}


def bh_qvalues(p) -> np.ndarray:
    """Benjamini-Hochberg adjusted p-values (q-values); NaN stays NaN."""
    p = np.asarray(p, float)
    q = np.full(p.shape, np.nan)
    ok = np.isfinite(p)
    if not ok.any():
        return q
    pv = p[ok]
    n = len(pv)
    order = np.argsort(pv)
    ranked = pv[order] * n / np.arange(1, n + 1)
    ranked = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty(n)
    out[order] = np.minimum(ranked, 1.0)
    q[ok] = out
    return q


# --------------------------------------------------------------------------- CORP
def pav(x, y, w=None) -> np.ndarray:
    """Isotonic (non-decreasing in x) least-squares fit of y by pool-adjacent-violators;
    ties in x are pooled first. Returns the fitted value for every input case."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    w = np.ones_like(y) if w is None else np.asarray(w, float)
    order = np.argsort(x, kind="mergesort")
    xs, ys, ws = x[order], y[order], w[order]
    # pool exact ties
    ux, start = np.unique(xs, return_index=True)
    sums = np.add.reduceat(ys * ws, start)
    wts = np.add.reduceat(ws, start)
    vals, wv, cnt = [], [], []
    for s, wt, c in zip(sums / wts, wts, np.diff(np.append(start, len(xs)))):
        vals.append(s)
        wv.append(wt)
        cnt.append(c)
        while len(vals) > 1 and vals[-2] > vals[-1]:
            v2, w2, c2 = vals.pop(), wv.pop(), cnt.pop()
            v1, w1, c1 = vals.pop(), wv.pop(), cnt.pop()
            vals.append((v1 * w1 + v2 * w2) / (w1 + w2))
            wv.append(w1 + w2)
            cnt.append(c1 + c2)
    fitted_sorted = np.repeat(vals, cnt)
    out = np.empty_like(fitted_sorted)
    out[order] = fitted_sorted
    return out


def corp_decomposition(p, o) -> dict:
    """CORP decomposition of the Brier score (Dimitriadis et al. 2021):
    BS = MCB - DSC + UNC, with the PAV-recalibrated forecast. Exact, no binning."""
    p, o = np.asarray(p, float), np.asarray(o, float)
    r = pav(p, o)
    bs = np.mean((p - o) ** 2)
    bs_r = np.mean((r - o) ** 2)
    unc = np.mean((o.mean() - o) ** 2)
    return {"bs": float(bs), "mcb": float(bs - bs_r), "dsc": float(unc - bs_r), "unc": float(unc)}


def corp_reliability(p, o, n_points: int = 40) -> pd.DataFrame:
    """CORP reliability curve: forecast value vs PAV-recalibrated probability, thinned to
    ``n_points`` quantiles of the forecast distribution for plotting."""
    p, o = np.asarray(p, float), np.asarray(o, float)
    r = pav(p, o)
    order = np.argsort(p)
    idx = np.unique(np.linspace(0, len(p) - 1, n_points).round().astype(int))
    return pd.DataFrame({"p": p[order][idx], "recalibrated": r[order][idx], "quantile": idx / max(len(p) - 1, 1)})


def crps_threshold_decomposition(exceed_prob, y, thresholds) -> dict:
    """CRPS ~ sum over thresholds t (spacing dt) of the Brier score of P(Y > t); each Brier
    term decomposed by CORP and summed: CRPS = MCB - DSC + UNC (Arnold et al. style
    integration; METAR winds are whole knots, so 1-kt thresholds make it nearly exact).

    ``exceed_prob``: (n_cases, n_thresholds) forecast P(Y > t)."""
    y = np.asarray(y, float)
    th = np.asarray(thresholds, float)
    dt = np.gradient(th) if len(th) > 1 else np.ones(1)
    tot = {"score": 0.0, "mcb": 0.0, "dsc": 0.0, "unc": 0.0}
    for j, t in enumerate(th):
        o = (y > t).astype(float)
        if o.min() == o.max():
            tot["score"] += dt[j] * np.mean((exceed_prob[:, j] - o) ** 2)
            tot["mcb"] += dt[j] * np.mean((exceed_prob[:, j] - o) ** 2)
            continue
        d = corp_decomposition(exceed_prob[:, j], o)
        tot["score"] += dt[j] * d["bs"]
        tot["mcb"] += dt[j] * d["mcb"]
        tot["dsc"] += dt[j] * d["dsc"]
        tot["unc"] += dt[j] * d["unc"]
    return tot


# --------------------------------------------------------------------------- tails
def interval_and_tail_indicators(q10, q90, q95, q99, y) -> dict[str, np.ndarray]:
    """Per-case indicators: inside the central 80 % interval, above the 95th and 99th
    predicted percentiles (expected rates 0.80, 0.05, 0.01 for a calibrated forecast)."""
    y = np.asarray(y, float)
    return {"cover80": ((y >= q10) & (y <= q90)).astype(float), "exceed95": (y > q95).astype(float),
            "exceed99": (y > q99).astype(float)}


def ensemble_quantiles(members, qs=(0.1, 0.9, 0.95, 0.99)) -> np.ndarray:
    """Empirical quantiles of the members (linear interpolation), (n_cases, len(qs))."""
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        return np.nanquantile(np.asarray(members, float), qs, axis=1).T
