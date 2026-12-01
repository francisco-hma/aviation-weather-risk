"""Contribution of AIFS (machine-learning ensemble, u/v only, from 2025-07), v2 design.

Inside the AIFS era, a MONTHLY expanding walk-forward: for every test month from
``FIRST_TEST_MONTH`` the stacking models are fitted on all AIFS-era cases whose valid time
is before the month starts. Only cases where AIFS exists (6-hourly valid times).

Arms (primary result: Brier score of E3, both airports pooled, contrast B - R; see the
protocol amendment of 2026-12-01):
* A = the best model without AIFS (the network's out-of-sample yearly walk-forward
  forecast, trained on the whole history before its test year);
* R = A recalibrated on the AIFS era: logit p = w0 + w1 logit p_A (no AIFS information;
  shows how much of any gain is just recent recalibration);
* B = R + beta . z_AIFS (a few standardised AIFS statistics), ridge penalty on beta;
* C_s = placebo: B with z_AIFS taken from a random EARLIER run (already available at
  forecast time) of the same site, valid hour and lead within the previous 60 days, never
  the case itself; repeated over ``N_PLACEBO`` seeds.
Every arm is fitted for P(E3) and for P(E3b | not E3) and recombined, so P(E3b) >= P(E3).
Reading: AIFS adds information beyond recalibration if the interval of B - R lies entirely
below 0 (lower Brier score) and B beats the placebo distribution (placebo p-value =
(1 + #{s: BS(C_s) - BS(R) <= BS(B) - BS(R)}) / (1 + N_PLACEBO)). B - A is the value over the
original forecast (recalibration plus AIFS). The penalty is fixed in advance (``RIDGE``).

Second question: single-model post-processing with sustained-wind predictors only (AIFS has
no gust), same cases and the same monthly walk-forward: AIFS alone vs GEFS alone (vs IFS
alone when its extraction covers the AIFS era).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit, logit

from awr.postprocess.features import calendar_features

FIRST_TEST_MONTH = "2025-10-01"
RIDGE = 1.0  # on standardised AIFS coefficients (fixed in the protocol)
Z_COLUMNS = ("aifs_twcs_mean", "aifs_xwcs_mean", "aifs_spd_mean", "aifs_twcs_sd")
SUSTAINED = ("xwcs_mean", "xwcs_sd", "twcs_mean", "twcs_sd", "spd_mean")
EPS = 1e-4


def _fit_logit(X, y, penalty_mask, ridge, w0=None):
    def f(w):
        p = expit(X @ w)
        nll = -np.mean(y * np.log(p + 1e-12) + (1 - y) * np.log(1 - p + 1e-12))
        g = X.T @ (p - y) / len(y) + 2 * ridge * penalty_mask * w
        return nll + ridge * np.sum(penalty_mask * w * w), g
    w0 = np.zeros(X.shape[1]) if w0 is None else w0
    return minimize(f, w0, jac=True, method="L-BFGS-B").x


PLACEBO_WINDOW_DAYS = 60
N_PLACEBO = 20


def placebo_z(df: pd.DataFrame, cols=Z_COLUMNS, seed: int = 20261130, window_days: int = PLACEBO_WINDOW_DAYS) -> pd.DataFrame:
    """AIFS statistics of ANOTHER, EARLIER run: for each case, a random donor with the same
    site, valid hour and lead, issued in the ``window_days`` before the case's run (strictly
    earlier, so already available when the case is forecast; never the case itself). Same
    season and marginal distribution, no information about the case. Rows without any donor
    get NaN (and drop out of every arm)."""
    rng = np.random.default_rng(seed)
    z = pd.DataFrame(np.nan, index=df.index, columns=list(cols))
    vals = df[list(cols)].to_numpy(float)
    it = df["init_time"].to_numpy("datetime64[ns]")
    win = np.timedelta64(window_days, "D")
    out = np.full(vals.shape, np.nan)
    for _, idx in df.groupby([df["site"], df["hour"], df["lead_h"]]).indices.items():
        idx = idx[np.argsort(it[idx], kind="stable")]
        t = it[idx]
        lo = np.searchsorted(t, t - win, side="left")
        hi = np.searchsorted(t, t, side="left")  # strictly earlier runs only
        n = hi - lo
        ok = n > 0
        pick = lo[ok] + np.floor(rng.uniform(size=ok.sum()) * n[ok]).astype(int)
        out[idx[ok]] = vals[idx[pick]]
    z[:] = out
    return z


def monthly_months(df: pd.DataFrame, first: str = FIRST_TEST_MONTH):
    end = df["init_time"].max() + pd.Timedelta(days=1)
    return pd.date_range(pd.Timestamp(first, tz="UTC"), end, freq="MS")


def _monthly_arm(df, y, base_logit, zz, ridge, months, end, rows_ok):
    """Monthly expanding walk-forward logit(p) = w0 + w1 base_logit [+ beta . z_std]; fitted
    on the rows of ``rows_ok`` whose valid time is before the month."""
    it, vt = df["init_time"], df["valid_time"]
    out = np.full(len(df), np.nan)
    for k, m0 in enumerate(months):
        m1 = months[k + 1] if k + 1 < len(months) else end
        te = ((it >= m0) & (it < m1)).to_numpy()
        ok_z = np.isfinite(zz).all(axis=1) if zz is not None else np.ones(len(df), bool)
        tr = (vt < m0).to_numpy() & rows_ok & np.isfinite(y) & np.isfinite(base_logit) & ok_z
        if not te.any() or tr.sum() < 100 or len(np.unique(y[tr])) < 2:
            continue
        cols = [np.ones(len(df)), base_logit]
        if zz is not None:
            mu, sd = zz[tr].mean(axis=0), zz[tr].std(axis=0)
            sd[sd < 1e-9] = 1.0
            cols += list(((zz - mu) / sd).T)
        X = np.column_stack(cols)
        pen = np.r_[0.0, 0.0, np.ones(X.shape[1] - 2)]
        w = _fit_logit(X[tr], y[tr], pen, ridge, w0=np.r_[0.0, 1.0, np.zeros(X.shape[1] - 2)])
        with np.errstate(invalid="ignore"):
            out[te] = expit(X[te] @ w)
    return out


def stacking(df: pd.DataFrame, p3: np.ndarray, p3b: np.ndarray, ridge: float = RIDGE, first: str = FIRST_TEST_MONTH,
             n_placebo: int = N_PLACEBO, seed: int = 20261130) -> dict:
    """Monthly walk-forward stacking on the AIFS-era cases of ``df`` (rows with AIFS), for
    the nested pair E3 and E3b: arms are fitted for P(E3) and for P(E3b | not E3) (on the
    rows without E3) and recombined as P(E3b) = P(E3) + (1 - P(E3)) P(E3b | not E3), so every
    arm keeps P(E3b) >= P(E3).

    Arms: A = the original forecast; R = A recalibrated on the AIFS era (no AIFS); B = R +
    standardised AIFS statistics; C_s = B with the AIFS statistics of a placebo donor
    (``placebo_z``, seeds s = 0 .. n_placebo - 1). Returns {"E3": frame, "E3b": frame} with
    columns p_A, p_R, p_B, p_C0 ... (NaN before the first test month or without a donor)."""
    y3 = df["E3"].to_numpy(float)
    y3b = df["E3b"].to_numpy(float)
    p3 = np.clip(np.asarray(p3, float), EPS, 1 - EPS)
    q = np.clip((np.asarray(p3b, float) - p3) / (1 - p3), EPS, 1 - EPS)  # P(E3b | not E3) of A
    l3, lq = logit(p3), logit(q)
    not3 = (y3 == 0)
    z = df[list(Z_COLUMNS)].to_numpy(float)
    months = monthly_months(df, first)
    end = df["init_time"].max() + pd.Timedelta(days=1)
    all_rows = np.ones(len(df), bool)
    zs = {"R": None, "B": z}
    for s in range(n_placebo):
        zs[f"C{s}"] = placebo_z(df, seed=seed + s).to_numpy(float)
    have_donor = np.isfinite(zs["C0"]).all(axis=1)
    out3 = pd.DataFrame({"p_A": p3}, index=df.index)
    out3b = pd.DataFrame({"p_A": np.asarray(p3b, float)}, index=df.index)
    for arm, zz in zs.items():
        a3 = _monthly_arm(df, y3, l3, zz, ridge, months, end, all_rows)
        aq = _monthly_arm(df, y3b, lq, zz, ridge, months, end, not3)
        out3[f"p_{arm}"] = a3
        out3b[f"p_{arm}"] = a3 + (1 - a3) * aq
    # every arm on the same rows: those with a placebo donor and all arms defined
    for o in (out3, out3b):
        bad = ~have_donor | o.isna().any(axis=1).to_numpy()
        o.loc[bad, :] = np.nan
    return {"E3": out3, "E3b": out3b}


def single_model_sustained(df: pd.DataFrame, model: str, event: str = "E3", ridge: float = 1e-2,
                           first: str = FIRST_TEST_MONTH) -> np.ndarray:
    """Monthly walk-forward logistic regression of ``event`` on ONE model's sustained-wind
    predictors (+ hour and day of year), fitted on the AIFS era only, per site."""
    y = df[event].to_numpy(float)
    cal = calendar_features(df)[["hour_sin", "hour_cos", "doy_sin", "doy_cos", "lead"]].to_numpy(float)
    X0 = np.column_stack([df[f"{model}_{c}"].to_numpy(float) for c in SUSTAINED] + [cal])
    out = np.full(len(df), np.nan)
    it, vt = df["init_time"], df["valid_time"]
    months = monthly_months(df, first)
    end = it.max() + pd.Timedelta(days=1)
    for site in df["site"].unique():
        s = (df["site"] == site).to_numpy()
        for k, m0 in enumerate(months):
            m1 = months[k + 1] if k + 1 < len(months) else end
            te = s & ((it >= m0) & (it < m1)).to_numpy()
            tr = s & (vt < m0).to_numpy() & np.isfinite(y) & np.isfinite(X0).all(axis=1)
            if not te.any() or tr.sum() < 100 or len(np.unique(y[tr])) < 2:
                continue
            mu, sd = X0[tr].mean(axis=0), X0[tr].std(axis=0)
            sd[sd < 1e-9] = 1.0
            X = np.column_stack([np.ones(len(y)), (X0 - mu) / sd])
            pen = np.r_[0.0, np.ones(X.shape[1] - 1)]
            w = _fit_logit(X[tr], y[tr], pen, ridge)
            out[te] = expit(np.nan_to_num(X[te]) @ w)
    return out
