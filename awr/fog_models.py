"""Phase 3 models (levels L1 ... L4 of docs/phase3_protocol.md).

Common structure: the nested visibility events V1500 >= V800 >= V550 are modelled as three
conditional binary stages,

    p(V1500) = s0(x),  p(V800) = p(V1500) * s1(x),  p(V550) = p(V800) * s2(x),

where s0 is fitted on every night, s1 on the V1500 nights and s2 on the V800 nights (the
likelihood of the ordinal outcome factorises into these three terms), so the probabilities
are coherent by construction: p(V1500) >= p(V800) >= p(V550) always.

Stage learners:

* ``logit``: ridge-penalised logistic regression (``awr.postprocess.logistic.Logistic``,
  standardisation constants from the training rows only); L1, L1-local, L1+obs, L1c, C+, P+.
* ``hgb``: gradient boosting (scikit-learn ``HistGradientBoostingClassifier``; LightGBM does
  not load on this machine: its ``libomp`` is missing), depth <= 3, number of trees chosen by
  early stopping on the validation season; L2.
* ``FogNet``: small multilayer perceptron with an airport embedding and the three nested
  binary heads (the architecture of ``awr.postprocess.drn.Net`` with binary heads only),
  averaged over seeds; L3.

The approximate LVP of a target airport comes from a three-parameter local layer on top of
any level: logit p(LVP) = a + b logit p(V800) + c g, with g the GEFS member fraction with
ceiling < 300 ft (smoothed logit) for levels that see the ensemble, fitted on out-of-fold
predictions at that airport only (``LocalLayer``).
"""

from __future__ import annotations

import copy
import itertools
import warnings

import numpy as np
import pandas as pd
from scipy.special import expit, logit

from awr.fog import EVENTS_V, FRACTION_FEATURES, N_MEMBERS, log_score
from awr.postprocess.logistic import Logistic

N_THREADS = 2  # OpenMP / torch threads (the machine is shared; oversubscription is very slow)


def _limit():
    from threadpoolctl import threadpool_limits

    return threadpool_limits(N_THREADS)


STAGES = (("v1500", None), ("v800", "v1500"), ("v550", "v800"))
P_CLIP = 1e-5

GRIDS = {  # at most 12 configurations per learner (plan, section 6)
    "logit": [{"l2": v} for v in (1e-4, 3e-4, 1e-3, 3e-3, 1e-2, 3e-2, 0.1, 0.3, 1.0)],
    "hgb": [
        {"max_depth": d, "learning_rate": lr, "l2_regularization": l2, "min_samples_leaf": 40}
        for d, lr, l2 in itertools.product((2, 3), (0.03, 0.1), (0.0, 1.0))
    ],
    "mlp": [
        {"hidden": h, "weight_decay": wd}
        for h, wd in itertools.product(((8,), (16,), (32,)), (1e-4, 1e-3, 1e-2))
    ],
}
HGB_MAX_ITER = 400
N_SEEDS = 5


# --------------------------------------------------------------------------- design matrices
def frac_logit(f, n_members: int):
    """Smoothed logit of a member fraction: logit((k + 0.5) / (n + 1)), k = f n."""
    f = np.asarray(f, float)
    return logit((f * n_members + 0.5) / (n_members + 1.0))


class Design:
    """Column selection, fraction -> smoothed logit, site one-hot (optional) and mean
    imputation of missing values, all with constants from the training rows only."""

    def __init__(self, columns: list[str], sites: list[str] | None = None):
        self.columns, self.sites = list(columns), list(sites) if sites else []
        self.fill_: dict[str, float] = {}

    @staticmethod
    def _transform(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
        out = {}
        for c in columns:
            x = df[c].to_numpy(float)
            model, _, base = c.partition("_")
            if base in FRACTION_FEATURES and model in N_MEMBERS:
                x = frac_logit(x, N_MEMBERS[model])
            elif c == "l0_pool":
                x = frac_logit(x, N_MEMBERS["ifs"] + N_MEMBERS["gefs"])
            out[c] = x
        return pd.DataFrame(out, index=df.index)

    def fit(self, df: pd.DataFrame) -> Design:
        X = self._transform(df, self.columns)
        self.fill_ = {c: float(np.nanmean(X[c])) if np.isfinite(X[c]).any() else 0.0 for c in self.columns}
        return self

    def __call__(self, df: pd.DataFrame) -> pd.DataFrame:
        X = self._transform(df, self.columns).fillna(self.fill_)
        for s in self.sites[1:]:  # first site is the reference level
            X[f"site_{s}"] = (df["site"] == s).to_numpy(float)
        return X


# --------------------------------------------------------------------------- stage learners
class Constant:
    def __init__(self, y):
        y = np.asarray(y, float)
        self.p = (y.sum() + 0.5) / (len(y) + 1.0)

    def predict(self, X):
        return np.full(len(X), self.p)


class LogitStage:
    def __init__(self, l2: float):
        self.l2 = l2

    def fit(self, X, y, Xv=None, yv=None):
        self.m = Logistic(self.l2).fit(X, y)
        return self

    def predict(self, X):
        return self.m.predict_proba(X)


class HGBStage:
    def __init__(self, n_iter: int | None = None, **params):
        self.params, self.n_iter = params, n_iter

    def fit(self, X, y, Xv=None, yv=None):
        from sklearn.ensemble import HistGradientBoostingClassifier

        kw = dict(
            max_iter=self.n_iter or HGB_MAX_ITER,
            early_stopping=False,
            random_state=0,
            max_leaf_nodes=2 ** self.params["max_depth"],
            **self.params,
        )
        with _limit():
            self.m = HistGradientBoostingClassifier(**kw).fit(X.to_numpy(float), np.asarray(y, int))
        if self.n_iter is None:  # choose the number of trees on the validation rows
            if Xv is not None and len(Xv) and len(np.unique(yv)) >= 1:
                with _limit():
                    staged = list(self.m.staged_predict_proba(Xv.to_numpy(float)))
                losses = [log_score(p[:, 1], yv).mean() for p in staged]
                self.n_iter = int(np.argmin(losses)) + 1
            else:
                self.n_iter = 100
        return self

    def predict(self, X):
        with _limit():
            return self.m.predict_proba(X.to_numpy(float))[:, 1]


def _make(kind: str, params: dict, n_iter=None):
    if kind == "logit":
        return LogitStage(params["l2"])
    if kind == "hgb":
        return HGBStage(n_iter=n_iter, **params)
    raise ValueError(kind)


class Nested:
    """Three conditional stages with a common learner (``logit`` or ``hgb``)."""

    def __init__(self, kind: str, params: dict, n_iter: dict | None = None):
        self.kind, self.params, self.n_iter = kind, params, n_iter or {}
        self.stages = {}

    def fit(self, X: pd.DataFrame, Y: pd.DataFrame, Xv=None, Yv=None) -> Nested:
        for ev, cond in STAGES:
            rows = Y[ev].notna().to_numpy().copy()
            if cond is not None:
                rows &= (Y[cond] == 1).to_numpy()
            y = Y[ev].to_numpy(float)[rows]
            vr = None
            if Xv is not None:
                vr = Yv[ev].notna().to_numpy().copy()
                if cond is not None:
                    vr &= (Yv[cond] == 1).to_numpy()
            if len(y) < 10 or y.min() == y.max():
                self.stages[ev] = Constant(y)
                continue
            m = _make(self.kind, self.params, self.n_iter.get(ev))
            m.fit(
                X[rows], y, None if vr is None else Xv[vr], None if vr is None else Yv[ev].to_numpy(float)[vr]
            )
            if self.kind == "hgb":
                self.n_iter[ev] = m.n_iter
            self.stages[ev] = m
        return self

    def predict(self, X: pd.DataFrame) -> pd.DataFrame:
        s = {ev: np.clip(self.stages[ev].predict(X), P_CLIP, 1 - P_CLIP) for ev, _ in STAGES}
        p1 = s["v1500"]
        p2 = p1 * s["v800"]
        p3 = p2 * s["v550"]
        return pd.DataFrame({"v1500": p1, "v800": p2, "v550": p3}, index=X.index)


def val_loss(P: pd.DataFrame, Y: pd.DataFrame) -> float:
    """Selection criterion: sum over the three V events of the mean logarithmic score."""
    if P.index.equals(Y.index) is False and set(Y.index) <= set(P.index):
        P = P.loc[Y.index]
    tot = 0.0
    for ev in EVENTS_V:
        ok = Y[ev].notna().to_numpy()
        if ok.any():
            tot += float(log_score(P[ev].to_numpy()[ok], Y[ev].to_numpy()[ok]).mean())
    return tot


# --------------------------------------------------------------------------- network (L3)
class FogNet:
    """MLP with airport embedding (dim 2) and three nested binary heads; full-batch Adam,
    early stopping on the validation rows (patience 30, at most 400 epochs), average of
    ``N_SEEDS`` seeds refitted on train + validation for the chosen number of epochs."""

    def __init__(
        self,
        hidden=(16,),
        weight_decay=1e-3,
        epochs: int | None = None,
        seeds=None,
        lr: float = 0.01,
        max_epochs: int = 400,
        patience: int = 30,
    ):
        self.hidden, self.wd, self.epochs, self.seeds = (
            tuple(hidden),
            weight_decay,
            epochs,
            list(range(N_SEEDS) if seeds is None else seeds),
        )
        self.lr, self.max_epochs, self.patience = lr, max_epochs, patience

    def _net(self, n_in, n_sites, seed):
        import torch
        from torch import nn

        torch.manual_seed(seed)

        class Net(nn.Module):
            def __init__(s):
                super().__init__()
                s.emb = nn.Embedding(n_sites, 2)
                layers, d = [], n_in + 2
                for h in self.hidden:
                    layers += [nn.Linear(d, h), nn.ReLU()]
                    d = h
                s.body = nn.Sequential(*layers)
                s.out = nn.Linear(d, 3)

            def forward(s, x, site):
                z = s.out(s.body(torch.cat([x, s.emb(site)], dim=1)))
                ls = torch.nn.functional.logsigmoid(z)
                return torch.cumsum(ls, dim=1)  # log p1500, log p800, log p550

        return Net()

    @staticmethod
    def _loss(logp, Y, M):
        import torch

        logq = torch.log1p(-torch.exp(logp).clamp(max=1 - 1e-6))
        ll = Y * logp + (1 - Y) * logq
        return -(ll * M).sum() / M.sum().clamp(min=1)

    def _tensors(self, X, Y, sites):
        import torch

        Z = (X.to_numpy(float) - self.mean_) / self.scale_
        x = torch.tensor(np.nan_to_num(Z), dtype=torch.float32)
        s = torch.tensor(np.array([self.site_index_.get(v, 0) for v in sites]), dtype=torch.long)
        if Y is None:
            return x, s, None, None
        y = Y[list(EVENTS_V)].to_numpy(float)
        m = np.isfinite(y)
        return x, s, torch.tensor(np.nan_to_num(y), dtype=torch.float32), torch.tensor(m, dtype=torch.float32)

    def _train(self, x, s, y, m, seed, epochs, xv=None, sv=None, yv=None, mv=None):
        import torch

        torch.set_num_threads(N_THREADS)
        net = self._net(x.shape[1], len(self.site_index_), seed)
        opt = torch.optim.Adam(net.parameters(), lr=self.lr, weight_decay=self.wd)
        best, best_ep, best_state, bad = np.inf, 0, None, 0
        for ep in range(1, epochs + 1):
            net.train()
            opt.zero_grad()
            loss = self._loss(net(x, s), y, m)
            loss.backward()
            opt.step()
            if xv is not None:
                net.eval()
                with torch.no_grad():
                    vl = float(self._loss(net(xv, sv), yv, mv))
                if vl < best - 1e-6:
                    best, best_ep, best_state, bad = vl, ep, copy.deepcopy(net.state_dict()), 0
                else:
                    bad += 1
                    if bad >= self.patience:
                        break
        if best_state is not None:
            net.load_state_dict(best_state)
        return net, best_ep

    def fit(self, X, Y, sites, Xv=None, Yv=None, sites_v=None) -> FogNet:
        Xa = X.to_numpy(float)
        self.mean_, self.scale_ = np.nanmean(Xa, axis=0), np.nanstd(Xa, axis=0)
        self.scale_[~np.isfinite(self.scale_) | (self.scale_ < 1e-9)] = 1.0
        self.mean_[~np.isfinite(self.mean_)] = 0.0
        self.site_index_ = {
            v: i for i, v in enumerate(sorted(set(sites) | set(sites_v if sites_v is not None else [])))
        }
        x, s, y, m = self._tensors(X, Y, sites)
        if self.epochs is None:  # choose the number of epochs with seed 0 on the validation rows
            xv, sv, yv, mv = self._tensors(Xv, Yv, sites_v)
            _, self.epochs = self._train(x, s, y, m, self.seeds[0], self.max_epochs, xv, sv, yv, mv)
            self.epochs = max(self.epochs, 1)
        self.nets_ = [self._train(x, s, y, m, sd, self.epochs)[0] for sd in self.seeds]
        return self

    def predict_seeds(self, X, sites) -> list[pd.DataFrame]:
        import torch

        x, s, _, _ = self._tensors(X, None, sites)
        out = []
        for net in self.nets_:
            net.eval()
            with torch.no_grad():
                p = np.exp(net(x, s).numpy().astype(float))
            p = np.clip(p, P_CLIP, 1 - P_CLIP)
            out.append(pd.DataFrame(p, columns=list(EVENTS_V), index=X.index))
        return out

    def predict(self, X, sites) -> pd.DataFrame:
        ps = self.predict_seeds(X, sites)
        return sum(ps) / len(ps)


# --------------------------------------------------------------------------- combination (L4)
def simplex_weights(preds: list[pd.DataFrame], Y: pd.DataFrame, step: float = 0.05) -> np.ndarray:
    """Weights of a linear pool of the members' probabilities that minimise ``val_loss`` on
    the validation rows (grid on the simplex). A linear pool keeps the nesting."""
    k = len(preds)
    grid = np.arange(0, 1 + 1e-9, step)
    best, best_w = np.inf, np.full(k, 1.0 / k)
    for w in itertools.product(grid, repeat=k - 1):
        if sum(w) > 1 + 1e-9:
            continue
        ww = np.array(list(w) + [1 - sum(w)])
        P = sum(wi * p for wi, p in zip(ww, preds))
        v = val_loss(P, Y)
        if v < best - 1e-12:
            best, best_w = v, ww
    return best_w


def pool(preds: list[pd.DataFrame], w) -> pd.DataFrame:
    return sum(wi * p for wi, p in zip(w, preds))


# --------------------------------------------------------------------------- local LVP layer
class LocalLayer:
    """logit p(LVP) = a + b logit p(V800) [+ c g]; fitted with a negligible ridge (1e-3, on
    standardised inputs) on out-of-fold predictions at one airport. Falls back to the
    airport's training frequency when there are fewer than 5 LVP nights."""

    def __init__(self, use_ceiling: bool):
        self.use_ceiling = use_ceiling

    def _X(self, p800, g):
        d = {"lp800": logit(np.clip(np.asarray(p800, float), P_CLIP, 1 - P_CLIP))}
        if self.use_ceiling:
            d["gceil"] = np.nan_to_num(np.asarray(g, float), nan=float(self.gfill_))
        return pd.DataFrame(d)

    def fit(self, p800, g, y) -> LocalLayer:
        y = np.asarray(y, float)
        ok = np.isfinite(y) & np.isfinite(np.asarray(p800, float))
        self.gfill_ = float(np.nanmean(g)) if self.use_ceiling and np.isfinite(g).any() else 0.0
        self.const_ = None
        if y[ok].sum() < 5:
            self.const_ = (y[ok].sum() + 0.5) / (ok.sum() + 1.0)
            return self
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.m = Logistic(1e-3).fit(
                self._X(np.asarray(p800)[ok], np.asarray(g)[ok] if self.use_ceiling else None), y[ok]
            )
        return self

    def predict(self, p800, g) -> np.ndarray:
        if self.const_ is not None:
            return np.full(len(p800), self.const_)
        return np.clip(self.m.predict_proba(self._X(p800, g)), P_CLIP, 1 - P_CLIP)


def expit_safe(z):
    return expit(np.asarray(z, float))
