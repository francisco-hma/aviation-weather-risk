"""Level 1b: logistic regression for the binary configuration events (E3, E3b).

P(event) = sigmoid(w0 + w . x), x = standardised ensemble predictors (see
``predictor_columns``), with an L2 penalty on w (not on the intercept) whose strength is
chosen on a validation year. Standardisation constants come from the training rows only.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit

from awr.postprocess.features import CONFIGS, calendar_features

EPS_FRAC = 0.5  # (k + 0.5) / (n + 1) before the logit, so 0 and 1 stay finite


def predictor_columns(event: str, config: str) -> list[str]:
    """Names of the predictors built by ``predictors`` (for documentation and saving)."""
    return list(predictors(None, event, config, names_only=True))


def predictors(df: pd.DataFrame | None, event: str, config: str, names_only: bool = False):
    """Ensemble predictors of ``event`` for a configuration.

    Per gust model: logit of the member fraction exceeding (smoothed), mean and sd of the
    crosswind and tailwind on the E3 ends (gust included) and mean gust speed. Per optional
    model (AIFS, u/v only): presence flag and, where present, mean/sd of the crosswind and
    tailwind on the E3 ends with the sustained speed. Plus lead, hour and day of year
    (sin/cos).
    """
    cfg = CONFIGS[config]
    base = ["xwcfg_mean", "xwcfg_sd", "twcfg_mean", "twcfg_sd", "gspd_mean"]
    opt = ["xwcs_mean", "xwcs_sd", "twcs_mean", "twcs_sd"]
    cal = ["lead", "hour_sin", "hour_cos", "doy_sin", "doy_cos"]
    names = []
    for m in cfg["required"]:
        names += [f"{m}_logit_{event}"] + [f"{m}_{c}" for c in base]
    for m in cfg["optional"]:
        names += [f"{m}_present"] + [f"{m}_{c}" for c in opt]
    names += cal
    if names_only:
        return names
    out = {}
    for m in cfg["required"]:
        k, n = df[f"k_{m}_{event}"].to_numpy(float), df[f"n_{m}_{event}"].to_numpy(float)
        with np.errstate(all="ignore"):
            f = (k + EPS_FRAC) / (n + 2 * EPS_FRAC)
        out[f"{m}_logit_{event}"] = np.log(f / (1 - f))
        for c in base:
            out[f"{m}_{c}"] = df[f"{m}_{c}"].to_numpy(float)
    for m in cfg["optional"]:
        ok = df[f"{m}_ok"].to_numpy(bool)
        out[f"{m}_present"] = ok.astype(float)
        for c in opt:
            out[f"{m}_{c}"] = np.where(ok, df[f"{m}_{c}"].to_numpy(float), 0.0)
    calf = calendar_features(df)
    for c in cal:
        out[c] = calf[c].to_numpy()
    return pd.DataFrame(out, index=df.index)[names]


def _loss(w, X, y, l2):
    z = X @ w[1:] + w[0]
    p = expit(z)
    eps = 1e-12
    nll = -np.mean(y * np.log(p + eps) + (1 - y) * np.log(1 - p + eps))
    g = np.empty_like(w)
    r = (p - y) / len(y)
    g[0] = r.sum()
    g[1:] = X.T @ r + 2 * l2 * w[1:]
    return nll + l2 * np.sum(w[1:] ** 2), g


class Logistic:
    """Standardise -> L2-penalised logistic regression (maximum likelihood)."""

    def __init__(self, l2: float = 1e-3):
        self.l2 = l2
        self.mean_ = self.scale_ = self.w_ = None
        self.columns_: list[str] = []

    def fit(self, X: pd.DataFrame, y) -> "Logistic":
        y = np.asarray(y, float)
        ok = np.isfinite(y) & np.isfinite(X.to_numpy(float)).all(axis=1)
        Xa = X.to_numpy(float)[ok]
        self.columns_ = list(X.columns)
        self.mean_ = Xa.mean(axis=0)
        self.scale_ = Xa.std(axis=0)
        self.scale_[self.scale_ < 1e-9] = 1.0
        Z = (Xa - self.mean_) / self.scale_
        yy = y[ok]
        base = np.clip(yy.mean(), 1e-4, 1 - 1e-4)
        w0 = np.concatenate([[np.log(base / (1 - base))], np.zeros(Z.shape[1])])
        res = minimize(_loss, w0, args=(Z, yy, self.l2), jac=True, method="L-BFGS-B",
                       options={"maxiter": 500})
        self.w_ = res.x
        return self

    def predict_proba(self, X: pd.DataFrame) -> np.ndarray:
        Z = (X[self.columns_].to_numpy(float) - self.mean_) / self.scale_
        return expit(np.nan_to_num(Z) @ self.w_[1:] + self.w_[0])

    def to_dict(self) -> dict:
        return {"l2": self.l2, "columns": self.columns_, "mean": self.mean_.tolist(),
                "scale": self.scale_.tolist(), "w": self.w_.tolist()}

    @classmethod
    def from_dict(cls, d: dict) -> "Logistic":
        m = cls(d["l2"])
        m.columns_, m.mean_, m.scale_, m.w_ = d["columns"], np.array(d["mean"]), np.array(d["scale"]), np.array(d["w"])
        return m
