"""Level 1: EMOS with a normal distribution left-truncated at 0 (Thorarinsdottir and
Gneiting 2010), fitted by minimum CRPS on a rolling window and refitted every day.

Predictive distribution for a non-negative wind quantity Y (kt):

    Y ~ N0(mu, sigma^2),  mu = a + sum_k b_k * m_k,  sigma^2 = c^2 + d^2 * S^2

``m_k`` = ensemble mean of model k (one coefficient per model: the classic multi-model
EMOS of Gneiting et al. 2005, which lets the fit weight each model by its skill), ``S^2``
= variance of the POOLED members (one spread term: with a rolling window of a few hundred
pairs, per-model spread coefficients are poorly identified). ``c``, ``d`` enter squared,
so sigma > 0 without constraints.

No look-ahead (same rule as ``awr.correction``): for a run issued on day D (00 UTC) the
window holds the forecast/observation pairs whose VALID time is in [D - N days, D), i.e.
observations already archived when the forecast was issued.
"""
from __future__ import annotations

import numpy as np
from scipy.optimize import minimize
from scipy.special import log_ndtr, ndtr

SQRT_PI = np.sqrt(np.pi)
P_MIN = 1e-12


def _phi(x):
    return np.exp(-0.5 * x * x) / np.sqrt(2 * np.pi)


# --------------------------------------------------------------------------- truncated normal
def crps_tn(mu, sigma, y):
    """CRPS of N0(mu, sigma^2) (normal left-truncated at 0) for observations y >= 0
    (Thorarinsdottir and Gneiting 2010, eq. 5)."""
    return crps_tn_grad(mu, sigma, y)[0]


def _log_phi(x):
    return -0.5 * x * x - 0.5 * np.log(2 * np.pi)


def crps_tn_grad(mu, sigma, y):
    """CRPS and its derivatives with respect to mu and sigma.

    CRPS = sigma * G(w, z), w = (y - mu)/sigma, z = mu/sigma, p = Phi(z):
    G = w (2 Phi(w) + p - 2)/p + 2 phi(w)/p - Phi(sqrt(2) z) / (sqrt(pi) p^2).
    dCRPS/dmu = G_z - G_w,  dCRPS/dsigma = G - w G_w - z G_z.

    Every ratio is evaluated in log space (log_ndtr), so the far tail (mu << 0, where p
    underflows) and narrow scales stay accurate:
    r = (1 - Phi(w))/p, B = phi(w)/p, C = Phi(sqrt2 z)/p^2, M = phi(z)/p;
    G = w (1 - 2 r) + 2 B - C/sqrt(pi), G_w = 1 - 2 r,
    G_z = 2 w r M - 2 B M - exp(-z^2)/(pi p^2) + 2 C M / sqrt(pi).
    """
    mu = np.asarray(mu, float)
    sigma = np.asarray(sigma, float)
    y = np.asarray(y, float)
    w = (y - mu) / sigma
    z = mu / sigma
    lp = log_ndtr(z)
    r = np.exp(log_ndtr(-w) - lp)
    B = np.exp(_log_phi(w) - lp)
    C = np.exp(log_ndtr(np.sqrt(2.0) * z) - 2 * lp)
    Mz = np.exp(_log_phi(z) - lp)
    G = w * (1 - 2 * r) + 2 * B - C / SQRT_PI
    Gw = 1 - 2 * r
    Gz = 2 * w * r * Mz - 2 * B * Mz - np.exp(-z * z - 2 * lp) / np.pi + 2 * C * Mz / SQRT_PI
    return sigma * G, Gz - Gw, G - w * Gw - z * Gz


def cdf_tn(x, mu, sigma):
    """P(Y <= x) for x >= 0; the upper tail as 1 - S(x)/S(0) with log survival functions,
    so mu << 0 (p underflowing) stays exact."""
    mu, sigma, x = (np.asarray(a, float) for a in (mu, sigma, x))
    z, w = mu / sigma, (x - mu) / sigma
    with np.errstate(all="ignore"):
        direct = (ndtr(w) - ndtr(-z)) / ndtr(z)
        tail = 1.0 - np.exp(log_ndtr(-w) - log_ndtr(z))
    return np.clip(np.where(z > 0, direct, tail), 0.0, 1.0)


def prob_exceed_tn(t, mu, sigma):
    """P(Y >= t), computed in log space for stability in the tail."""
    mu, sigma = np.asarray(mu, float), np.asarray(sigma, float)
    return np.clip(np.exp(log_ndtr((mu - t) / sigma) - log_ndtr(mu / sigma)), 0.0, 1.0)


def pit_tn(y, mu, sigma):
    return cdf_tn(y, mu, sigma)


def quantile_tn(q, mu, sigma):
    """Quantile function: solves S(w) = (1 - q) p in log space (exact for mu << 0)."""
    from scipy.special import ndtri_exp

    mu, sigma = np.asarray(mu, float), np.asarray(sigma, float)
    q = np.clip(np.asarray(q, float), 0.0, 1.0 - 1e-16)
    with np.errstate(divide="ignore"):
        w = -ndtri_exp(np.log1p(-q) + log_ndtr(mu / sigma))
    return np.maximum(mu + sigma * w, 0.0)


# --------------------------------------------------------------------------- fit
def _unpack(theta, k):
    return theta[0], theta[1:1 + k], theta[1 + k], theta[2 + k]


def predict_params(theta, M, S2):
    """(mu, sigma) from parameters ``theta = [a, b_1..b_k, c, d]``, means ``M`` (n, k) and
    pooled variance ``S2`` (n,)."""
    M = np.atleast_2d(np.asarray(M, float))
    a, b, c, d = _unpack(np.asarray(theta, float), M.shape[1])
    return a + M @ b, np.sqrt(c * c + d * d * np.asarray(S2, float) + 1e-6)


def _effective(theta, k, n_ens, nonneg):
    """Raw parameters -> effective ones (b_k = beta_k^2 on the ensemble means if nonneg)."""
    th = np.asarray(theta, float).copy()
    if nonneg:
        th[1:1 + n_ens] = th[1:1 + n_ens] ** 2
    return th


def _objective(theta, M, S2, y, family="tn", n_ens=None, nonneg=False):
    from awr.postprocess.families import crps_and_grad

    k = M.shape[1]
    n_ens = k if n_ens is None else n_ens
    a, b, c, d = _unpack(_effective(theta, k, n_ens, nonneg), k)
    mu = a + M @ b
    sig = np.sqrt(c * c + d * d * S2 + 1e-6)
    crps, gmu, gsig = crps_and_grad(family, mu, sig, y)
    n = len(y)
    g = np.empty_like(theta)
    g[0] = gmu.sum() / n
    g[1:1 + k] = (M * gmu[:, None]).sum(axis=0) / n
    if nonneg:
        g[1:1 + n_ens] *= 2 * theta[1:1 + n_ens]
    g[1 + k] = (gsig * c / sig).sum() / n
    g[2 + k] = (gsig * d * S2 / sig).sum() / n
    return crps.mean(), g


def initial_theta(k: int, n_ens: int | None = None, nonneg: bool = False) -> np.ndarray:
    """a = 0, b = 1/n_ens on the first ``n_ens`` columns (ensemble means), 0 on the others
    (e.g. diurnal terms), c = d = 1 (raw parameters: sqrt(1/n_ens) if nonneg)."""
    n_ens = k if n_ens is None else n_ens
    b0 = np.sqrt(1.0 / n_ens) if nonneg else 1.0 / n_ens
    return np.concatenate([[0.0], np.full(n_ens, b0), np.zeros(k - n_ens), [1.0, 1.0]])


def transform_design(M, S2, family: str, n_ens: int):
    """Predictors on the scale the family is fitted on (sqrt_tn: sqrt of the ensemble means,
    variance / (4 mean)); other columns (calendar terms) unchanged."""
    from awr.postprocess.families import fit_space

    fs = fit_space(family)
    if fs is None:
        return M, S2
    _, tm, tv = fs
    M = np.array(M, float, copy=True)
    mean_all = np.nanmean(M[:, :n_ens], axis=1)
    M[:, :n_ens] = tm(M[:, :n_ens])
    return M, tv(np.asarray(S2, float), mean_all)


def transform_target(y, family: str):
    from awr.postprocess.families import fit_space

    fs = fit_space(family)
    return np.asarray(y, float) if fs is None else fs[0](y)


def fit_emos(M, S2, y, theta0=None, maxiter: int = 200, n_ens: int | None = None, family: str = "tn",
             nonneg: bool = False, return_raw: bool = False):
    """Minimum-CRPS parameters on the training pairs (rows with any NaN are dropped).

    ``M``, ``S2``, ``y`` must already be on the family's fitting scale (``transform_design``,
    ``transform_target``). Returns the EFFECTIVE parameters (usable by ``predict_params``);
    with ``return_raw`` also the raw ones (for warm starts)."""
    M = np.atleast_2d(np.asarray(M, float))
    if M.shape[0] != len(y):
        M = M.T
    S2, y = np.asarray(S2, float), np.asarray(y, float)
    ok = np.isfinite(M).all(axis=1) & np.isfinite(S2) & np.isfinite(y)
    M, S2, y = M[ok], S2[ok], np.maximum(y[ok], 0.0)
    k = M.shape[1]
    n_ens = k if n_ens is None else n_ens
    theta0 = initial_theta(k, n_ens, nonneg) if theta0 is None else np.asarray(theta0, float)
    res = minimize(_objective, theta0, args=(M, S2, y, family, n_ens, nonneg), jac=True, method="L-BFGS-B",
                   options={"maxiter": maxiter, "gtol": 1e-7})
    eff = _effective(res.x, k, n_ens, nonneg)
    return (eff, res.x) if return_raw else eff


def _days(ts) -> np.ndarray:
    from awr.correction import _days as days

    return days(ts)


def rolling_emos(issue_time, valid_time, M, S2, y, window_days: int | None, min_days: int = 20,
                 n_ens: int | None = None, family: str = "tn", nonneg: bool | None = None, warm: bool = True,
                 refit_days: int = 1):
    """Daily-refitted EMOS: for every issue day D, fit on the pairs with valid day in
    [D - window_days, D - 1] (``window_days=None``: every past day; at least ``min_days``
    distinct valid days), predict the cases issued on D.

    ``n_ens``: number of leading columns of ``M`` that are ensemble means (the rest, e.g.
    calendar terms, start at 0). ``nonneg`` (default: when there are several ensemble
    means): b_k >= 0 on them (EMOS+, Gneiting et al. 2005), so that they read as weights.
    ``M``, ``S2``, ``y`` are on the original scale; the family's fitting scale is applied
    here, and (mu, sigma) are returned in the family's parameterisation.
    Returns ``(mu, sigma, params)``, ``params`` = {issue day number: effective theta}
    (cases without enough history get NaN). The fit of day D starts from day D-1's
    parameters (warm start; ``tests`` check that the optimum does not depend on it).
    ``refit_days`` > 1: refit only every that many days and keep the last parameters in
    between (still fitted on data before their own fit day, so no look-ahead); used for
    long windows, whose parameters move little from one day to the next.
    """
    M = np.atleast_2d(np.asarray(M, float))
    if M.shape[0] != len(y):
        M = M.T
    k = M.shape[1]
    n_ens = k if n_ens is None else n_ens
    nonneg = (n_ens > 1) if nonneg is None else nonneg
    M, S2 = transform_design(M, np.asarray(S2, float), family, n_ens)
    y = transform_target(y, family)
    iday = _days(issue_time)
    vday = _days(valid_time)
    n = len(y)
    mu, sigma = np.full(n, np.nan), np.full(n, np.nan)
    train_ok = np.isfinite(M).all(axis=1) & np.isfinite(S2) & np.isfinite(y)
    tr_idx = np.flatnonzero(train_ok)
    tr_idx = tr_idx[np.argsort(vday[tr_idx], kind="stable")]
    tr_v = vday[tr_idx]
    order = np.argsort(iday, kind="stable")
    bounds = np.searchsorted(iday[order], np.unique(iday))
    bounds = np.append(bounds, n)
    params, raw, eff, last = {}, None, None, None
    for j, d in enumerate(np.unique(iday)):
        rows = order[bounds[j]:bounds[j + 1]]
        if eff is not None and d - last < refit_days:
            params[int(d)] = eff
            mu[rows], sigma[rows] = predict_params(eff, M[rows], S2[rows])
            continue
        lo = 0 if window_days is None else np.searchsorted(tr_v, d - window_days, side="left")
        hi = np.searchsorted(tr_v, d, side="left")  # valid day < d
        win = tr_idx[lo:hi]
        if win.size == 0 or np.unique(tr_v[lo:hi]).size < min_days:
            continue
        eff, raw = fit_emos(M[win], S2[win], y[win], theta0=raw if warm else None, n_ens=n_ens, family=family,
                            nonneg=nonneg, return_raw=True)
        params[int(d)] = eff
        last = d
        mu[rows], sigma[rows] = predict_params(eff, M[rows], S2[rows])
    return mu, sigma, params
