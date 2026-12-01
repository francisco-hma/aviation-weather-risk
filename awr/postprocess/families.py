"""Predictive distribution families for non-negative wind quantities (kt).

Every family is parameterised by two numbers ``(mu, sigma)`` that the statistical model
(EMOS or network) outputs; what they mean depends on the family:

* ``tn``: normal left-truncated at 0, location mu and scale sigma (Thorarinsdottir and
  Gneiting 2010). Closed-form CRPS.
* ``tl``: logistic left-truncated at 0, location mu and scale sigma (common for gusts,
  e.g. Schulz and Lerch 2022). Closed-form CRPS (derived below).
* ``ln``: log-normal with MEAN softplus(mu) and standard deviation sigma (Baran and Lerch
  2015 parameterise the log-normal EMOS by its mean and variance). Closed-form CRPS.
* ``sqrt_tn``: sqrt(Y) ~ N0(mu, sigma^2), i.e. a truncated normal on the square-root
  scale. Fitted by CRPS on the transformed scale (``fit_space``); scored on the original
  scale by integrating the quantile score over probability levels (``crps_quantile``), so
  that every family is compared with the same proper score in kt.

Threshold-weighted CRPS (``tw_crps``) uses the same quantile integral on the chained
variable max(Y, t). Every distribution function is evaluated with log survival functions
where it matters, so far tails (location many scales below 0) and narrow scales stay
accurate (tests compare against high-precision quadrature).

All functions are vectorised numpy; ``crps_torch`` gives the training loss of the network.
"""
from __future__ import annotations

import numpy as np
from scipy.special import expit, ndtr, ndtri

from awr.postprocess import emos as _tn

FAMILIES = ("tn", "tl", "ln", "sqrt_tn")
P_MIN = 1e-12
TL_A_MAX = 5.0  # truncated logistic: location floored at -5 sigma (see _tl_loc)


def _softplus(x):
    x = np.asarray(x, float)
    return np.where(x > 30, x, np.log1p(np.exp(np.minimum(x, 30))))


# --------------------------------------------------------------------------- truncated logistic
def _tl_loc(mu, sigma):
    """Location floored at -TL_A_MAX sigma. Below it the truncated logistic is already an
    exponential of scale sigma to within 1 %, and the closed-form CRPS loses all precision
    (O(1) terms cancelling to O(exp(-2a))); minimum-CRPS fits were found drifting to
    mu -> -inf and exploiting that rounding error. The floor removes the degenerate direction."""
    mu, sigma = np.asarray(mu, float), np.asarray(sigma, float)
    return np.maximum(mu, -TL_A_MAX * sigma)


def _crps_tl(mu, sigma, y):
    """CRPS of the logistic(mu, sigma) truncated to [0, inf).

    In standard units z = (y - mu)/sigma, a = -mu/sigma, L = logistic CDF, sp = softplus,
    D = 1 - L(a): CRPS/sigma = [sp(z) + sp(-z) - 1 - sp(a) + L(a) - 2 L(a) (sp(z) - sp(a))
    + L(a)^2 (z - a)] / D^2, from the integrals of L^2 and (1 - L)^2 (both elementary).
    Without truncation (a -> -inf) it reduces to z + 2 sp(-z) - 1, the logistic CRPS.
    """
    mu, sigma, y = (np.asarray(v, float) for v in (mu, sigma, y))
    mu = _tl_loc(mu, sigma)
    z = (y - mu) / sigma
    a = -mu / sigma
    La = expit(a)
    D = np.maximum(1.0 - La, P_MIN)
    spz, spmz, spa = _softplus(z), _softplus(-z), _softplus(a)
    num = spz + spmz - 1.0 - spa + La - 2.0 * La * (spz - spa) + La * La * (z - a)
    return sigma * num / (D * D)


def _crps_tl_grad(mu, sigma, y):
    """CRPS of the truncated logistic and its analytic derivatives (d/dmu, d/dsigma).
    With h = num / D^2 (CRPS = sigma h): dCRPS/dmu = -(h_z + h_a), dCRPS/dsigma =
    h - z h_z - a h_a, using sp' = L and L' = L (1 - L)."""
    mu, sigma, y = (np.asarray(v, float) for v in (mu, sigma, y))
    floored = mu < -TL_A_MAX * sigma
    mu = _tl_loc(mu, sigma)
    z = (y - mu) / sigma
    a = -mu / sigma
    La, Lz, Lmz = expit(a), expit(z), expit(-z)
    dLa = La * (1.0 - La)
    D = np.maximum(1.0 - La, P_MIN)
    spz, spmz, spa = _softplus(z), _softplus(-z), _softplus(a)
    g = spz + spmz - 1.0 - spa + La - 2.0 * La * (spz - spa) + La * La * (z - a)
    g_z = Lz - Lmz - 2.0 * La * Lz + La * La
    g_a = -La + dLa - 2.0 * dLa * (spz - spa) + 2.0 * La * La + 2.0 * La * dLa * (z - a) - La * La
    h = g / (D * D)
    h_z = g_z / (D * D)
    h_a = g_a / (D * D) + 2.0 * g * dLa / (D * D * D)
    gmu, gs = -(h_z + h_a), h - z * h_z - a * h_a
    # on the floor mu_eff = -A sigma: no dependence on mu, and d mu_eff / d sigma = -A
    gs = np.where(floored, gs - TL_A_MAX * gmu, gs)
    return sigma * h, np.where(floored, 0.0, gmu), gs


def _cdf_tl(x, mu, sigma):
    """Upper tail as 1 - L(-w)/L(-a) (survival form), lower part directly."""
    mu, sigma = _tl_loc(mu, sigma), np.asarray(sigma, float)
    w = (np.asarray(x, float) - mu) / sigma
    a = expit(-mu / sigma)
    sa = expit(mu / sigma)  # 1 - a, without cancellation
    return np.clip(np.where(w > 0, 1.0 - expit(-w) / sa, (expit(w) - a) / sa), 0, 1)


def _q_tl(q, mu, sigma):
    """logit(p) with p = a + q (1 - a) and 1 - p = (1 - q)(1 - a) taken exactly."""
    mu, sigma = _tl_loc(mu, sigma), np.asarray(sigma, float)
    q = np.clip(np.asarray(q, float), 0.0, 1.0 - 1e-16)
    a = expit(-mu / sigma)
    sa = expit(mu / sigma)
    with np.errstate(divide="ignore"):
        return np.maximum(mu + sigma * (np.log(a + q * sa) - np.log1p(-q) - np.log(sa)), 0.0)


# --------------------------------------------------------------------------- log-normal (mean, sd)
def _ln_params(mu, sigma):
    m = np.maximum(_softplus(mu), 1e-3)
    s2 = np.asarray(sigma, float) ** 2
    sl2 = np.log1p(s2 / (m * m))
    return np.log(m) - 0.5 * sl2, np.sqrt(sl2)


def _crps_ln(mu, sigma, y):
    """Baran and Lerch (2015): y (2 Phi(w) - 1) - 2 exp(m + s^2/2) [Phi(w - s) + Phi(s/sqrt2) - 1],
    w = (log y - m)/s, with m, s the log-scale parameters."""
    lm, ls = _ln_params(mu, sigma)
    y = np.asarray(y, float)
    with np.errstate(divide="ignore"):
        w = (np.log(np.maximum(y, 0)) - lm) / ls
    return y * (2 * ndtr(w) - 1) - 2 * np.exp(lm + ls * ls / 2) * (ndtr(w - ls) + ndtr(ls / np.sqrt(2)) - 1)


def _cdf_ln(x, mu, sigma):
    lm, ls = _ln_params(mu, sigma)
    with np.errstate(divide="ignore"):
        return ndtr((np.log(np.maximum(np.asarray(x, float), 0)) - lm) / ls)


def _q_ln(q, mu, sigma):
    lm, ls = _ln_params(mu, sigma)
    return np.exp(lm + ls * ndtri(np.clip(np.asarray(q, float), 1e-12, 1 - 1e-12)))


# --------------------------------------------------------------------------- sqrt-scale truncated normal
def _cdf_sqrt(x, mu, sigma):
    return _tn.cdf_tn(np.sqrt(np.maximum(np.asarray(x, float), 0)), mu, sigma)


def _q_sqrt(q, mu, sigma):
    return _tn.quantile_tn(q, mu, sigma) ** 2


# --------------------------------------------------------------------------- generic interface
def cdf(family: str, x, mu, sigma):
    if family == "tn":
        return _tn.cdf_tn(x, mu, sigma)
    if family == "tl":
        return _cdf_tl(x, mu, sigma)
    if family == "ln":
        return _cdf_ln(x, mu, sigma)
    if family == "sqrt_tn":
        return _cdf_sqrt(x, mu, sigma)
    raise ValueError(family)


def quantile(family: str, q, mu, sigma):
    if family == "tn":
        return _tn.quantile_tn(q, mu, sigma)
    if family == "tl":
        return _q_tl(q, mu, sigma)
    if family == "ln":
        return _q_ln(q, mu, sigma)
    if family == "sqrt_tn":
        return _q_sqrt(q, mu, sigma)
    raise ValueError(family)


def prob_exceed(family: str, t, mu, sigma):
    """P(Y >= t) (continuous families: = P(Y > t))."""
    if family == "tn":
        return _tn.prob_exceed_tn(t, mu, sigma)
    if family == "sqrt_tn":
        return _tn.prob_exceed_tn(np.sqrt(t), mu, sigma)
    return 1.0 - cdf(family, t, mu, sigma)


def crps(family: str, mu, sigma, y):
    """CRPS in kt on the original scale."""
    if family == "tn":
        return _tn.crps_tn(mu, sigma, np.maximum(y, 0))
    if family == "tl":
        return _crps_tl(mu, sigma, np.maximum(y, 0))
    if family == "ln":
        return _crps_ln(mu, sigma, np.maximum(y, 0))
    if family == "sqrt_tn":
        mu, sigma = np.asarray(mu, float), np.asarray(sigma, float)
        return crps_quantile("sqrt_tn", mu, sigma, y)
    raise ValueError(family)


_GL_X, _GL_W = np.polynomial.legendre.leggauss(64)


def crps_quantile(family: str, mu, sigma, y, t: float | None = None, n_chunk: int = 4000):
    """CRPS as twice the integral over levels u of the quantile score,
    CRPS = 2 int_0^1 (1{y < Q(u)} - u) (Q(u) - y) du  (Laio and Tamea 2007),
    or the threshold-weighted CRPS (weight 1{x >= t}) with Q -> max(Q, t), y -> max(y, t).
    The integrand has one kink, at u_s = F(max(y, t)); each side is integrated by 64-point
    Gauss-Legendre after a cubic change of variable that clusters the nodes towards u_s
    (lower side) and towards u = 1 (upper side, where Q grows without bound). Needs only ``cdf`` and ``quantile``, both
    tail-stable, so it is accurate for any scale."""
    mu, sigma, y = (np.atleast_1d(np.asarray(v, float)) for v in (mu, sigma, y))
    mu, sigma, y = np.broadcast_arrays(mu, sigma, y)
    out = np.full(y.shape, np.nan)
    x01 = (_GL_X + 1) / 2  # nodes on (0, 1)
    w01 = _GL_W / 2
    for s0 in range(0, len(y), n_chunk):
        sl = slice(s0, s0 + n_chunk)
        m, sg, yy = mu[sl], sigma[sl], np.maximum(y[sl], 0)
        if t is not None:
            yy = np.maximum(yy, t)
        us = np.clip(cdf(family, yy, m, sg), 0.0, 1.0)[:, None]
        # lower piece u in (0, us): integrand u (v(y) - v(Q)); u = us (1 - (1 - x)^3) clusters
        # the nodes near us (the kink, and the steep part of Q when us is close to 1)
        g = (1 - x01) ** 3
        u1 = us * (1 - g[None, :])
        jac1 = us * 3 * (1 - x01[None, :]) ** 2
        q1 = quantile(family, u1, m[:, None], sg[:, None])
        if t is not None:
            q1 = np.maximum(q1, t)
        lo = (jac1 * (u1 * (yy[:, None] - q1)) * w01[None, :]).sum(axis=1)
        # upper piece u in (us, 1): integrand (1 - u) (v(Q) - v(y)), u = 1 - (1 - us)(1 - x)^3
        g = (1 - x01) ** 3
        u2 = 1 - (1 - us) * g[None, :]
        jac = (1 - us) * 3 * (1 - x01[None, :]) ** 2
        q2 = quantile(family, u2, m[:, None], sg[:, None])
        if t is not None:
            q2 = np.maximum(q2, t)
        hi = (jac * ((1 - u2) * (q2 - yy[:, None])) * w01[None, :]).sum(axis=1)
        out[sl] = 2 * (np.maximum(lo, 0) + np.maximum(hi, 0))
    return out


def crps_grid(cdf_fn, y, lo: float = 0.0, hi=None, n: int = 1500, weight_from: float | None = None):
    """CRPS (or threshold-weighted CRPS with weight 1{x >= weight_from}, Gneiting and Ranjan
    2011) by numerical integration of (F(x) - 1{x >= y})^2 on a grid, for any CDF.

    ``cdf_fn(x)`` takes an (n_cases, n_grid) array; ``hi`` (scalar or per case) is an upper
    bound beyond which F ~ 1 (the tail above it is added as 0). Integration is exact for
    the step at y (the grid is split there)."""
    y = np.asarray(y, float)
    out = np.full(y.shape, np.nan)
    hi = np.full(y.shape, 80.0) if hi is None else np.broadcast_to(np.asarray(hi, float), y.shape)
    start = lo if weight_from is None else weight_from
    for s in range(0, len(y), 2000):
        sl = slice(s, s + 2000)
        yy = y[sl]
        top = np.maximum(np.maximum(hi[sl], yy), start) + 1.0
        u = np.linspace(0, 1, n)[None, :]
        # Two pieces: [start, y] (F^2) and [y, top] ((1 - F)^2); empty piece if y < start.
        a1, b1 = np.full_like(yy, start), np.maximum(yy, start)
        a2, b2 = np.maximum(yy, start), top
        x1 = a1[:, None] + (b1 - a1)[:, None] * u
        x2 = a2[:, None] + (b2 - a2)[:, None] * u
        f1 = cdf_fn_slice(cdf_fn, x1, sl) ** 2
        f2 = (1 - cdf_fn_slice(cdf_fn, x2, sl)) ** 2
        out[sl] = np.trapezoid(f1, x1, axis=1) + np.trapezoid(f2, x2, axis=1)
    return out


def cdf_fn_slice(cdf_fn, x, sl):
    """Call ``cdf_fn`` on the rows ``sl`` (cdf_fn may close over full-length parameter arrays)."""
    try:
        return cdf_fn(x, sl)
    except TypeError:
        return cdf_fn(x)


def make_cdf(family: str, mu, sigma):
    """CDF closure usable by ``crps_grid`` (row slices handled)."""
    mu, sigma = np.asarray(mu, float), np.asarray(sigma, float)

    def f(x, sl=slice(None)):
        return cdf(family, x, mu[sl][:, None], sigma[sl][:, None])
    return f


def tw_crps(family: str, mu, sigma, y, t: float):
    """Threshold-weighted CRPS, weight 1{x >= t}: scores the forecast of the tail above t
    without conditioning on the observation."""
    return crps_quantile(family, mu, sigma, y, t=t)


def tw_crps_ensemble(members, y, t: float):
    """Threshold-weighted CRPS (weight 1{x >= t}) of the empirical distribution of the
    members, exactly: the CRPS of max(X, t) against max(y, t) (chaining function of Allen
    et al. 2023)."""
    from awr.verify import crps_ensemble

    x = np.asarray(members, float)
    return crps_ensemble(np.where(np.isfinite(x), np.maximum(x, t), np.nan), np.maximum(np.asarray(y, float), t))


def crps_ensemble_fair(members, y) -> np.ndarray:
    """'Fair' ensemble CRPS (Ferro et al. 2008): E|X - y| - sum|x_i - x_j| / (2 m (m - 1)),
    unbiased for the CRPS of the distribution the m members are drawn from."""
    x = np.sort(np.asarray(members, float), axis=1)
    y = np.asarray(y, float)
    m = np.isfinite(x).sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        e1 = np.nansum(np.abs(x - y[:, None]), axis=1) / np.maximum(m, 1)
        i = np.arange(1, x.shape[1] + 1)[None, :]
        w = np.where(i <= m[:, None], 2 * i - m[:, None] - 1, 0.0)
        pair_sum = 2.0 * np.sum(w * np.nan_to_num(x), axis=1)  # sum_i sum_j |x_i - x_j|
        out = e1 - pair_sum / (2.0 * m * np.maximum(m - 1, 1))
    return np.where((m > 1) & np.isfinite(y), out, np.nan)


# --------------------------------------------------------------------------- fitting support
def fit_space(family: str):
    """(transform of y, transform of (ensemble mean, ensemble variance)) for fitting.

    Only ``sqrt_tn`` fits on a transformed scale: y -> sqrt(y), mean -> sqrt(mean),
    variance -> variance / (4 mean) (delta method)."""
    if family != "sqrt_tn":
        return None
    return (lambda y: np.sqrt(np.maximum(y, 0)),
            lambda m: np.sqrt(np.maximum(m, 0)),
            lambda v, m: v / (4 * np.maximum(m, 0.25)))


def crps_and_grad(family: str, mu, sigma, y):
    """CRPS and d/dmu, d/dsigma on the scale the family is fitted on. ``tn`` (and ``sqrt_tn``
    on the sqrt scale) analytic; ``tl``/``ln`` by central differences of the closed forms."""
    if family in ("tn", "sqrt_tn"):
        return _tn.crps_tn_grad(mu, sigma, np.maximum(y, 0))
    y = np.maximum(y, 0)
    if family == "tl":
        return _crps_tl_grad(mu, sigma, y)
    f = _crps_ln
    c = f(mu, sigma, y)
    h_mu = 1e-5 * np.maximum(np.abs(mu), 1.0)
    h_s = 1e-5 * np.maximum(sigma, 1e-3)
    gmu = (f(mu + h_mu, sigma, y) - f(mu - h_mu, sigma, y)) / (2 * h_mu)
    gs = (f(mu, sigma + h_s, y) - f(mu, sigma - h_s, y)) / (2 * h_s)
    return c, gmu, gs


# --------------------------------------------------------------------------- torch losses
def crps_torch(family: str, mu, sigma, y):
    """Training loss (torch). ``sqrt_tn``: TN CRPS on the sqrt scale (y must be sqrt(y))."""
    import math

    import torch

    if family in ("tn", "sqrt_tn"):
        from awr.postprocess.drn import crps_tn_torch

        return crps_tn_torch(mu, sigma, y)
    if family == "tl":
        mu = torch.maximum(mu, -TL_A_MAX * sigma)
        z = (y - mu) / sigma
        a = -mu / sigma
        La = torch.sigmoid(a)
        D = (1 - La).clamp_min(1e-12)
        sp = torch.nn.functional.softplus
        num = sp(z) + sp(-z) - 1 - sp(a) + La - 2 * La * (sp(z) - sp(a)) + La * La * (z - a)
        return sigma * num / (D * D)
    if family == "ln":
        m = torch.nn.functional.softplus(mu).clamp_min(1e-3)
        sl2 = torch.log1p(sigma * sigma / (m * m))
        ls = torch.sqrt(sl2)
        lm = torch.log(m) - 0.5 * sl2
        w = (torch.log(y.clamp_min(1e-6)) - lm) / ls
        Phi = torch.special.ndtr
        return y * (2 * Phi(w) - 1) - 2 * torch.exp(lm + ls * ls / 2) * (Phi(w - ls) + Phi(ls / math.sqrt(2)) - 1)
    raise ValueError(family)

