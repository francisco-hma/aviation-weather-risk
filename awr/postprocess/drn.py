"""Level 2: distributional regression network (Rasp and Lerch 2018 style), CPU only.

A small MLP maps per-model ensemble statistics, lead, hour and day of year (sin/cos)
and a learned site embedding to:

* the two parameters of a predictive distribution (``awr.postprocess.families``: truncated
  normal, truncated logistic, log-normal or sqrt-scale truncated normal) for the observed
  best-axis gust crosswind and for the observed gust speed (loss: closed-form CRPS divided
  by the training standard deviation of each target, so that both weigh alike);
* the probabilities of the nested binary events E3 and E3b (E3 implies E3b):
  p(E3) = sigmoid(z1), p(E3b) = p(E3) + (1 - p(E3)) sigmoid(z2), so p(E3b) >= p(E3) always;
  loss: binary cross-entropy, masked where the event is undefined (LEMD outside 07-23 LT).

``hidden=()`` gives the same model without hidden layer: a LINEAR distributional
regression on the same inputs (level L1c). Inputs are standardised with training-set
constants only. Several seeds are trained (optionally in parallel processes, one torch
thread each) and averaged (distribution parameters averaged, as in Rasp and Lerch 2018;
probabilities averaged). Early stopping uses a validation set that the caller takes from
BEFORE the test period.
"""
from __future__ import annotations

import copy
import math

import numpy as np
import torch
from torch import nn

from awr.postprocess.families import crps_torch

torch.set_num_threads(4)

HEADS = ("xw", "gust")
EVENTS = ("E3", "E3b")
SQRT_PI = math.sqrt(math.pi)


def crps_tn_torch(mu, sigma, y):
    """CRPS of N0(mu, sigma^2) (normal left-truncated at 0) for y >= 0 (torch). Same
    log-space form as ``emos.crps_tn_grad``, evaluated in float64 (the loss of a float32
    network is cast back), so the far tail and narrow scales do not blow up."""
    dt = mu.dtype
    mu, sigma, y = mu.double(), sigma.double(), y.double()
    w = (y - mu) / sigma
    z = mu / sigma
    lp = torch.special.log_ndtr(z)
    log_phi = lambda x: -0.5 * x * x - 0.5 * math.log(2 * math.pi)  # noqa: E731
    r = torch.exp(torch.special.log_ndtr(-w) - lp)
    B = torch.exp(log_phi(w) - lp)
    C = torch.exp(torch.special.log_ndtr(math.sqrt(2.0) * z) - 2 * lp)
    return (sigma * (w * (1 - 2 * r) + 2 * B - C / SQRT_PI)).to(dt)


class Net(nn.Module):
    def __init__(self, n_in: int, n_sites: int = 2, emb: int = 2, hidden: tuple[int, ...] = (64,)):
        super().__init__()
        self.emb = nn.Embedding(n_sites, emb)
        layers, d = [], n_in + emb
        for h in hidden:
            layers += [nn.Linear(d, h), nn.ReLU()]
            d = h
        self.body = nn.Sequential(*layers)
        self.out = nn.Linear(d, 2 * len(HEADS) + len(EVENTS))

    def forward(self, x, site):
        return self.out(self.body(torch.cat([x, self.emb(site)], dim=1)))


def target_transform(family: str, Y):
    """Continuous targets on the family's fitting scale (sqrt for sqrt_tn)."""
    Y = np.array(Y, float, copy=True)
    if family == "sqrt_tn":
        Y[:, :len(HEADS)] = np.sqrt(np.maximum(Y[:, :len(HEADS)], 0))
    return Y


def _split(out, ym, ys):
    """Network output -> (mu, sigma) per head on the family's scale, probabilities and the
    log-probabilities of the nested events."""
    params = {}
    for i, h in enumerate(HEADS):
        mu = out[:, 2 * i] * ys[i] + ym[i]
        sig = nn.functional.softplus(out[:, 2 * i + 1]) * ys[i] + 1e-3
        params[h] = (mu, sig)
    z1, z2 = out[:, 2 * len(HEADS)], out[:, 2 * len(HEADS) + 1]
    ls = nn.functional.logsigmoid
    logq = {"E3": ls(-z1), "E3b": ls(-z1) + ls(-z2)}  # log P(no event)
    return params, logq


def _log1mexp(x):
    """log(1 - exp(x)) for x < 0, stable."""
    return torch.where(x > -0.693, torch.log(-torch.expm1(x)), torch.log1p(-torch.exp(x)))


def _loss(out, Y, ym, ys, family):
    """Y columns: xw, gust (already on the family's scale), E3, E3b (NaN = missing, masked)."""
    params, logq = _split(out, ym, ys)
    total = out.new_zeros(())
    for i, h in enumerate(HEADS):
        y = Y[:, i]
        m = torch.isfinite(y)
        if m.any():
            mu, sig = params[h]
            total = total + crps_torch(family, mu[m], sig[m], y[m].clamp_min(0)).mean() / ys[i]
    for j, e in enumerate(EVENTS):
        y = Y[:, len(HEADS) + j]
        m = torch.isfinite(y)
        if m.any():
            lq = logq[e][m].clamp(max=-1e-7)
            lp = _log1mexp(lq)
            total = total - (y[m] * lp + (1 - y[m]) * lq).mean()
    return total


def train_net(job: dict) -> dict:
    """Train one network (module-level so that it can run in a worker process).

    ``job``: X, site, Y (standardised inputs, targets on the family's scale), optional Xv,
    sv, Yv (validation, for early stopping), hidden, family, seed, epochs (fixed) or
    max_epochs + patience, lr, batch, weight_decay, ym, ys, threads."""
    torch.set_num_threads(job.get("threads", 1))
    torch.manual_seed(job["seed"])
    rng = np.random.default_rng(job["seed"])
    xt = torch.tensor(job["X"], dtype=torch.float32)
    st = torch.tensor(job["site"], dtype=torch.long)
    yt = torch.tensor(job["Y"], dtype=torch.float32)
    ym = torch.tensor(job["ym"], dtype=torch.float32)
    ys = torch.tensor(job["ys"], dtype=torch.float32)
    va = None
    if job.get("Xv") is not None:
        va = (torch.tensor(job["Xv"], dtype=torch.float32), torch.tensor(job["sv"], dtype=torch.long),
              torch.tensor(job["Yv"], dtype=torch.float32))
    net = Net(xt.shape[1], hidden=tuple(job["hidden"]))
    opt = torch.optim.Adam(net.parameters(), lr=job["lr"], weight_decay=job["weight_decay"])
    n = xt.shape[0]
    fam = job["family"]
    n_ep = job["epochs"] if job.get("epochs") is not None else job["max_epochs"]
    best, best_state, best_ep, bad = np.inf, None, 0, 0
    for ep in range(1, n_ep + 1):
        net.train()
        perm = torch.from_numpy(rng.permutation(n))
        for b in range(0, n, job["batch"]):
            idx = perm[b:b + job["batch"]]
            opt.zero_grad()
            loss = _loss(net(xt[idx], st[idx]), yt[idx], ym, ys, fam)
            loss.backward()
            opt.step()
        if va is not None and job.get("epochs") is None:
            net.eval()
            with torch.no_grad():
                vl = float(_loss(net(va[0], va[1]), va[2], ym, ys, fam))
            if vl < best - 1e-5:
                best, best_state, best_ep, bad = vl, copy.deepcopy(net.state_dict()), ep, 0
            else:
                bad += 1
                if bad >= job["patience"]:
                    break
    if best_state is not None:
        net.load_state_dict(best_state)
    if va is not None and not np.isfinite(best):
        net.eval()
        with torch.no_grad():
            best = float(_loss(net(va[0], va[1]), va[2], ym, ys, fam))
    return {"state": net.state_dict(), "best_epoch": best_ep if best_state is not None else n_ep, "val_loss": best}


class DRN:
    """Seed ensemble of ``Net`` with its own input/target scaling and distribution family."""

    def __init__(self, hidden=(64,), n_seeds: int = 5, family: str = "tn", lr: float = 1e-3, batch: int = 1024,
                 weight_decay: float = 0.0, max_epochs: int = 60, patience: int = 6, seed0: int = 0):
        self.hidden, self.n_seeds, self.family, self.lr, self.batch = tuple(hidden), n_seeds, family, lr, batch
        self.weight_decay, self.max_epochs, self.patience, self.seed0 = weight_decay, max_epochs, patience, seed0
        self.nets: list[Net] = []
        self.columns: list[str] = []
        self.best_epochs: list[int] = []
        self.val_losses: list[float] = []

    # ------------------------------------------------------------------ scaling
    def _set_scaling(self, X, Yt):
        self.x_mean = X.mean(axis=0)
        self.x_scale = X.std(axis=0)
        self.x_scale[self.x_scale < 1e-9] = 1.0
        self.y_mean = np.array([np.nanmean(Yt[:, i]) for i in range(len(HEADS))])
        self.y_scale = np.array([np.nanstd(Yt[:, i]) for i in range(len(HEADS))])

    def _x(self, X):
        return ((np.asarray(X, float) - self.x_mean) / self.x_scale).astype(np.float32)

    # ------------------------------------------------------------------ training
    def fit(self, X, site, Y, X_val=None, site_val=None, Y_val=None, epochs: int | None = None, columns=None,
            executor=None):
        """Train ``n_seeds`` nets (in ``executor`` if given). With a validation set and no
        ``epochs``: early stopping, best epoch per seed in ``best_epochs``. Otherwise exactly
        ``epochs`` epochs."""
        X = np.asarray(X, float)
        Yt = target_transform(self.family, Y)
        self.columns = list(columns) if columns is not None else []
        self._set_scaling(X, Yt)
        base = {"X": self._x(X), "site": np.asarray(site, int), "Y": Yt.astype(np.float32), "hidden": self.hidden,
                "family": self.family, "epochs": epochs, "max_epochs": self.max_epochs, "patience": self.patience,
                "lr": self.lr, "batch": self.batch, "weight_decay": self.weight_decay,
                "ym": self.y_mean, "ys": self.y_scale, "threads": 1 if executor is not None else torch.get_num_threads()}
        if X_val is not None:
            base.update(Xv=self._x(X_val), sv=np.asarray(site_val, int),
                        Yv=target_transform(self.family, Y_val).astype(np.float32))
        jobs = [{**base, "seed": self.seed0 + k} for k in range(self.n_seeds)]
        res = list(executor.map(train_net, jobs)) if executor is not None else [train_net(j) for j in jobs]
        self.nets = []
        for r in res:
            net = Net(X.shape[1], hidden=self.hidden)
            net.load_state_dict(r["state"])
            self.nets.append(net.eval())
        self.best_epochs = [r["best_epoch"] for r in res]
        self.val_losses = [r["val_loss"] for r in res]
        return self

    def validation_loss(self, X, site, Y) -> float:
        """Mean per-seed loss (to compare options on validation)."""
        xt = torch.tensor(self._x(X))
        st = torch.tensor(np.asarray(site, int), dtype=torch.long)
        yt = torch.tensor(target_transform(self.family, Y), dtype=torch.float32)
        ym, ys = torch.tensor(self.y_mean, dtype=torch.float32), torch.tensor(self.y_scale, dtype=torch.float32)
        with torch.no_grad():
            return float(np.mean([float(_loss(n.eval()(xt, st), yt, ym, ys, self.family)) for n in self.nets]))

    # ------------------------------------------------------------------ prediction
    def predict(self, X, site, per_seed: bool = False) -> dict:
        """Seed-averaged ``mu_<head>``, ``sigma_<head>`` (family parameters) and ``p_E3``,
        ``p_E3b``; with ``per_seed`` also ``seeds``: the same dict for every seed."""
        xt = torch.tensor(self._x(X))
        st = torch.tensor(np.asarray(site, int), dtype=torch.long)
        ym, ys = torch.tensor(self.y_mean, dtype=torch.float32), torch.tensor(self.y_scale, dtype=torch.float32)
        acc = []
        with torch.no_grad():
            for net in self.nets:
                params, logq = _split(net.eval()(xt, st), ym, ys)
                d = {}
                for h in HEADS:
                    d[f"mu_{h}"] = params[h][0].numpy().astype(float)
                    d[f"sigma_{h}"] = params[h][1].numpy().astype(float)
                for e in EVENTS:
                    d[f"p_{e}"] = (1 - torch.exp(logq[e])).numpy().astype(float)
                acc.append(d)
        out = {k: np.mean([d[k] for d in acc], axis=0) for k in acc[0]}
        if per_seed:
            out["seeds"] = acc
        return out

    # ------------------------------------------------------------------ persistence
    def state(self) -> dict:
        """Plain lists and tensors only, so that ``torch.load(..., weights_only=True)`` works."""
        return {"hidden": list(self.hidden), "family": self.family, "columns": list(self.columns),
                **{k: [float(v) for v in getattr(self, k)] for k in ("x_mean", "x_scale", "y_mean", "y_scale")},
                "best_epochs": [int(e) for e in self.best_epochs], "nets": [n.state_dict() for n in self.nets]}

    @classmethod
    def from_state(cls, s: dict) -> "DRN":
        m = cls(hidden=tuple(s["hidden"]), n_seeds=len(s["nets"]), family=s.get("family", "tn"))
        m.columns = list(s["columns"])
        m.x_mean, m.x_scale, m.y_mean, m.y_scale = (np.asarray(s[k]) for k in ("x_mean", "x_scale", "y_mean", "y_scale"))
        m.best_epochs = list(s["best_epochs"])
        m.nets = []
        for sd in s["nets"]:
            net = Net(len(m.columns), hidden=m.hidden)
            net.load_state_dict(sd)
            m.nets.append(net.eval())
        return m
