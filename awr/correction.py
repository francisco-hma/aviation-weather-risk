"""Minimal walk-forward correction of ensemble wind speeds (phase 1).

A multiplicative factor = mean(observed) / mean(ensemble-mean forecast) over the
forecast/observation pairs of the previous ``window_days`` days, estimated separately
per model x site x lead block by the caller. It is applied to every member before the
events are computed. Serious post-processing (EMOS, logistic, neural) is phase 2.

No look-ahead: for a forecast issued at ``d`` 00 UTC only pairs whose VALID time is
before ``d`` are used, i.e. pairs from inits ``d' < d - lead``: their observation was
already in the archive when the forecast was issued.
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def _days(ts) -> np.ndarray:
    """UTC calendar day number (days since 1970-01-01) of timestamps."""
    t = pd.DatetimeIndex(pd.to_datetime(ts, utc=True))
    return ((t.tz_localize(None).normalize() - pd.Timestamp("1970-01-01")) // pd.Timedelta(days=1)).to_numpy()


def walk_forward_factor(
    valid_time,
    fc,
    obs,
    issue_time,
    window_days: int = 90,
    min_days: int = 20,
    clip: tuple[float, float] = (0.5, 2.0),
) -> pd.DataFrame:
    """Factor for each issue time (00 UTC inits) from pairs with valid time in
    [issue - window_days, issue).

    ``valid_time``, ``fc``, ``obs``: one row per training pair (NaN pairs are ignored).
    Returns a frame indexed like ``issue_time`` with columns ``factor`` (1.0 when fewer
    than ``min_days`` distinct valid days are available), ``n_days``, ``n_pairs``,
    ``raw_ratio`` (unclipped) and ``last_valid_day_used`` (day number, for audits).
    """
    fc = np.asarray(fc, float)
    obs = np.asarray(obs, float)
    ok = np.isfinite(fc) & np.isfinite(obs)
    vday = _days(np.asarray(valid_time)[ok])
    fc, obs = fc[ok], obs[ok]
    iss = pd.DatetimeIndex(pd.to_datetime(issue_time, utc=True))
    if (iss != iss.normalize()).any():
        raise ValueError("issue times must be at 00 UTC")
    iday = _days(iss)
    if len(iday) == 0:
        return pd.DataFrame(columns=["factor", "n_days", "n_pairs", "raw_ratio", "last_valid_day_used"])
    lo = min(iday.min() - window_days - 1, vday.min() if len(vday) else iday.min()) - 1
    hi = max(iday.max(), vday.max() + 1 if len(vday) else iday.max())
    span = hi - lo + 1
    s_obs = np.bincount(vday - lo, weights=obs, minlength=span)
    s_fc = np.bincount(vday - lo, weights=fc, minlength=span)
    n_p = np.bincount(vday - lo, minlength=span).astype(float)
    has = (n_p > 0).astype(float)
    C = [np.concatenate([[0.0], np.cumsum(a)]) for a in (s_obs, s_fc, n_p, has)]
    # Window of valid days [d - window_days, d - 1]: C[b + 1] - C[a] with offsets.
    a = iday - window_days - lo
    b = iday - 1 - lo
    so, sf, npairs, ndays = (c[b + 1] - c[a] for c in C)
    with np.errstate(invalid="ignore", divide="ignore"):
        ratio = np.where(sf > 0, so / sf, np.nan)
    use = (ndays >= min_days) & np.isfinite(ratio)
    factor = np.where(use, np.clip(ratio, *clip), 1.0)
    # Last valid day actually used (audit): last day <= d - 1 with data inside the window.
    has_idx = np.flatnonzero(has)
    pos = np.searchsorted(has_idx, b, side="right") - 1
    last = np.where(pos >= 0, has_idx[np.maximum(pos, 0)] + lo, -10**9)
    last = np.where((pos >= 0) & (last >= iday - window_days), last, -10**9)
    return pd.DataFrame({
        "factor": factor, "n_days": ndays.astype(int), "n_pairs": npairs.astype(int),
        "raw_ratio": ratio, "last_valid_day_used": last.astype(np.int64),
    }, index=iss)
