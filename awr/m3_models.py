"""Phase 7, block M3: the learners of the candidates V1 to V6 (wind) and N1 to N6 (fog), plan v4, section 7.

A model has ``fit(train, split)`` and ``predict(df)``; ``split`` is ``(sub_train, validation)`` for the learners
that need an early-stopping year (boosting and nets: the number of trees or epochs is searched on the LAST
calendar year of the training window and the model is refitted with all rows and that number, as ``FogNet`` and
``HGBStage`` do) and is ignored by the logistic learners.  ``trainings`` counts the trainings of the plan's
inventory (E7: one per logistic or boosting fit, one per stage in fog, one per seed in nets) and ``aux_fits``
the early-stopping searches, which the inventory does not count.

Everything re-uses the phase-2/3 code: ``awr.postprocess.logistic.Logistic``, ``awr.fog_models`` (``Design``,
``Nested``, ``HGBStage``, ``FogNet``, ``GRIDS``) and the deviation coding of ``awr.deviation_design``.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from awr import fog
from awr import fog_models as fm
from awr import fog_pipeline as fp
from awr.deviation_design import DeviationDesign, site_indicators
from awr.postprocess.logistic import Logistic

DEFAULTS = {  # plan 6.1 (†): the configuration of the 2022 origin, which has no past to choose with
    "logit": {"l2": 1e-2},
    "hgb": {"max_depth": 2, "learning_rate": 0.1, "l2_regularization": 1.0, "min_samples_leaf": 40},
    "mlp": {"hidden": (16,), "weight_decay": 1e-3},
}
SEEDS = tuple(range(fm.N_SEEDS))

# ------------------------------------------------------------------------- the columns of 7.1 and 7.2 (E2)
V1_BASE = ("ifs_f", "gefs_f", "xw_mean", "xw_sd", "tw_mean", "tw_sd", "lead_h")
V1_SLOPES = {"ifs_f": "icao", "gefs_f": "icao"}
SEC = tuple(f"sec{s}_{b}" for s in range(8) for b in ("noche", "manana", "tarde"))
V3_EXTRA = ("ifs_inv850", "gefs_tcc", "gefs_lw")
V4_EXTRA = ("obs_spd", "obs_spd_x", "obs_xw", "obs_xw_x", "obs_tw", "obs_tw_x", "obs_missing")
WIND_COLUMNS = {
    "V1": V1_BASE,
    "V2": (*V1_BASE, *SEC),
    "V3": (*V1_BASE, *SEC, *V3_EXTRA),
    "V4": (*V1_BASE, *SEC, *V3_EXTRA, *V4_EXTRA),
}
V_MONOTONE = ("ifs_f", "gefs_f", "xw_mean", "tw_mean")  # V5: increasing

N1_BASE = (*fp.CAL, *fp.CORE)
N3_EXTRA = ("onshore", "ifs_tddmin", "gefs_tddmin", "onshore_x_tddmin")
N4_EXTRA = ("rain24", "rain24_x_cloud", "rain_missing")
FOG_COLUMNS = {
    "N2": N1_BASE,
    "N3": (*N1_BASE, *N3_EXTRA),
    "N4": (*N1_BASE, *N3_EXTRA, *N4_EXTRA),
}
N_SLOPES = {"ifs_l0": "tipo", "gefs_l0": "tipo"}
N_MONOTONE = {"ifs_rhmax": 1, "gefs_rhmax": 1, "ifs_tddmin": -1, "gefs_tddmin": -1}
TYPE_COLUMNS = ("tipo_costa", "tipo_isla_relieve")


def monotone_vector(names, increasing=(), decreasing=()) -> list[int]:
    inc, dec = set(increasing), set(decreasing)
    return [1 if n in inc else (-1 if n in dec else 0) for n in names]


# =========================================================================== network with one binary head
class BinaryNet(fm.FogNet):
    """``awr.fog_models.FogNet`` with ONE binary head (V6): the same MLP, airport embedding of dimension 2,
    full-batch Adam, parada temprana and average of the seeds; the target is the column ``o`` of ``Y``."""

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
                s.out = nn.Linear(d, 1)

            def forward(s, x, site):
                return torch.nn.functional.logsigmoid(s.out(s.body(torch.cat([x, s.emb(site)], dim=1))))

        return Net()

    def _tensors(self, X, Y, sites):
        import torch

        Z = (X.to_numpy(float) - self.mean_) / self.scale_
        x = torch.tensor(np.nan_to_num(Z), dtype=torch.float32)
        s = torch.tensor(np.array([self.site_index_.get(v, 0) for v in sites]), dtype=torch.long)
        if Y is None:
            return x, s, None, None
        y = Y[["o"]].to_numpy(float)
        return x, s, torch.tensor(np.nan_to_num(y), dtype=torch.float32), torch.tensor(np.isfinite(y), dtype=torch.float32)

    def predict_seeds(self, X, sites) -> list[pd.DataFrame]:
        import torch

        x, s, _, _ = self._tensors(X, None, sites)
        out = []
        for net in self.nets_:
            net.eval()
            with torch.no_grad():
                p = np.clip(np.exp(net(x, s).numpy().astype(float)), fm.P_CLIP, 1 - fm.P_CLIP)
            out.append(pd.DataFrame(p, columns=["o"], index=X.index))
        return out


def search_epochs(net: fm.FogNet, X, Y, sites, Xv, Yv, sites_v) -> int:
    """The number of epochs of the first seed by early stopping on the validation rows (the first half of
    ``FogNet.fit``, without the seeds that ``fit`` trains afterwards)."""
    Xa = X.to_numpy(float)
    net.mean_, net.scale_ = np.nanmean(Xa, axis=0), np.nanstd(Xa, axis=0)
    net.scale_[~np.isfinite(net.scale_) | (net.scale_ < 1e-9)] = 1.0
    net.mean_[~np.isfinite(net.mean_)] = 0.0
    net.site_index_ = {v: i for i, v in enumerate(sorted(set(sites) | set(sites_v)))}
    x, s, y, m = net._tensors(X, Y, sites)
    xv, sv, yv, mv = net._tensors(Xv, Yv, sites_v)
    _, ep = net._train(x, s, y, m, net.seeds[0], net.max_epochs, xv, sv, yv, mv)
    return max(int(ep), 1)


# =========================================================================== wind models
class WindLogit:
    """V1 to V4: ridge logistic with the deviation coding (airport intercept and airport slopes of ``ifs_f`` and
    ``gefs_f``).  ``deviation=False`` gives the plain logistic of the S option (one airport)."""

    kind = "logit"

    def __init__(self, columns, config, deviation: bool = True):
        self.columns, self.l2, self.deviation = list(columns), float(config["l2"]), deviation
        self.trainings, self.aux_fits = 1, 0

    def _design(self):
        if self.deviation:
            return DeviationDesign(self.columns, intercept_groups={"icao": ""}, slope_groups=V1_SLOPES)
        return fm.Design(self.columns)

    def fit(self, train: pd.DataFrame, split=None):
        self.design = self._design().fit(train)
        self.model = Logistic(self.l2).fit(self.design(train), train["o"].to_numpy(float))
        return self

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        return self.model.predict_proba(self.design(df))


class WindHGB:
    """V5: boosting (scikit-learn) on the columns of V4 with the airports as indicators; monotone increasing in
    ``ifs_f``, ``gefs_f``, ``xw_mean`` and ``tw_mean``."""

    kind = "hgb"

    def __init__(self, columns, config, sites):
        self.columns, self.config, self.sites = list(columns), dict(config), list(sites)
        self.trainings, self.aux_fits = 1, 1

    def _X(self, df):
        return pd.concat([self.design(df), site_indicators(df, self.sites, "icao")], axis=1)

    def fit(self, train: pd.DataFrame, split):
        sub, val = split
        self.design = fm.Design(self.columns).fit(train)
        names = list(self._X(train.iloc[:1]).columns)
        params = {**self.config, "monotonic_cst": monotone_vector(names, V_MONOTONE)}
        d_sub = fm.Design(self.columns).fit(sub)  # constants of the search from its own rows
        Xs = pd.concat([d_sub(sub), site_indicators(sub, self.sites, "icao")], axis=1)
        Xv = pd.concat([d_sub(val), site_indicators(val, self.sites, "icao")], axis=1)
        n_iter = fm.HGBStage(None, **params).fit(Xs, sub["o"].to_numpy(float), Xv, val["o"].to_numpy(float)).n_iter
        self.n_iter = int(n_iter)
        self.stage = fm.HGBStage(self.n_iter, **params).fit(self._X(train), train["o"].to_numpy(float))
        return self

    def predict(self, df):
        return np.clip(self.stage.predict(self._X(df)), fm.P_CLIP, 1 - fm.P_CLIP)


class WindNet:
    """V6: ``FogNet`` with one binary head and the airport embedding, on the columns of V4 (no indicators)."""

    kind = "net"

    def __init__(self, columns, config):
        self.columns, self.config = list(columns), dict(config)
        self.trainings, self.aux_fits = len(SEEDS), 1

    def _net(self, epochs=None):
        return BinaryNet(self.config["hidden"], self.config["weight_decay"], epochs=epochs, seeds=list(SEEDS))

    def fit(self, train, split):
        sub, val = split
        d_sub = fm.Design(self.columns).fit(sub)
        ep = search_epochs(self._net(), d_sub(sub), sub[["o"]], sub["icao"].to_numpy(), d_sub(val), val[["o"]],
                           val["icao"].to_numpy())
        self.epochs = ep
        self.design = fm.Design(self.columns).fit(train)
        self.net = self._net(ep).fit(self.design(train), train[["o"]], train["icao"].to_numpy())
        return self

    def predict(self, df):
        return self.net.predict(self.design(df), df["icao"].to_numpy())["o"].to_numpy()


# =========================================================================== fog models
def fog_design(cid: str, sites=None):
    """The design of N1 (``Design`` of phase 3 with the 17 airports) or of N2 to N4/N5/N6 (deviation coding)."""
    if cid == "N1":
        return fm.Design(list(N1_BASE), list(sites))
    return DeviationDesign(FOG_COLUMNS["N4" if cid in ("N5", "N6") else cid],
                           intercept_groups={"site": "", "tipo": "tipo_"}, slope_groups=N_SLOPES)


def fog_labels(df: pd.DataFrame) -> pd.DataFrame:
    return df[list(fog.EVENTS_V)]


class FogLogit:
    """N1 to N4: three nested logistic stages (``Nested('logit')``).  ``single`` = the S option (one airport)."""

    kind = "logit"

    def __init__(self, cid, config, sites=None):
        self.cid, self.l2, self.sites = cid, float(config["l2"]), sites
        self.trainings, self.aux_fits = 3, 0

    def fit(self, train, split=None):
        self.design = fog_design(self.cid, self.sites).fit(train)
        self.nested = fm.Nested("logit", {"l2": self.l2}).fit(self.design(train), fog_labels(train))
        return self

    def predict(self, df):
        return self.nested.predict(self.design(df))["v800"].to_numpy()


class FogHGB:
    """N5: three nested boosting stages on the columns of N4, monotone increasing in the relative humidity and
    decreasing in the dew-point depression."""

    kind = "hgb"

    def __init__(self, config):
        self.config = dict(config)
        self.trainings, self.aux_fits = 3, 3

    def fit(self, train, split):
        sub, val = split
        d_sub = fog_design("N5").fit(sub)
        names = d_sub.column_names()
        params = {**self.config, "monotonic_cst": monotone_vector(
            names, [c for c, s in N_MONOTONE.items() if s > 0], [c for c, s in N_MONOTONE.items() if s < 0])}
        search = fm.Nested("hgb", params).fit(d_sub(sub), fog_labels(sub), d_sub(val), fog_labels(val))
        self.design = fog_design("N5").fit(train)
        self.n_iter = dict(search.n_iter)
        self.nested = fm.Nested("hgb", params, n_iter=dict(self.n_iter)).fit(self.design(train), fog_labels(train))
        return self

    def predict(self, df):
        return self.nested.predict(self.design(df))["v800"].to_numpy()


class FogNetModel:
    """N6: ``FogNet`` (three nested heads, airport embedding) on the columns of N4 plus the two type indicators."""

    kind = "net"

    def __init__(self, config):
        self.config = dict(config)
        self.trainings, self.aux_fits = len(SEEDS), 1

    def _net(self, epochs=None):
        return fm.FogNet(self.config["hidden"], self.config["weight_decay"], epochs=epochs, seeds=list(SEEDS))

    @staticmethod
    def _X(design, df):
        return pd.concat([design(df), df[list(TYPE_COLUMNS)].astype(float)], axis=1)

    def fit(self, train, split):
        sub, val = split
        d_sub = fog_design("N6").fit(sub)
        self.epochs = search_epochs(self._net(), self._X(d_sub, sub), fog_labels(sub), sub["site"].to_numpy(),
                                    self._X(d_sub, val), fog_labels(val), val["site"].to_numpy())
        self.design = fog_design("N6").fit(train)
        self.net = self._net(self.epochs).fit(self._X(self.design, train), fog_labels(train), train["site"].to_numpy())
        return self

    def predict(self, df):
        return self.net.predict(self._X(self.design, df), df["site"].to_numpy())["v800"].to_numpy()


class FogS:
    """Option S of fog: N1 (``Design`` of phase 3, one airport) fitted with the airport's own nights."""

    def __init__(self, icao, l2):
        self.m = FogLogit("N1", {"l2": l2}, sites=[icao])
        self.trainings = 3

    def fit(self, train, split=None):
        self.m.fit(train)
        return self

    def predict(self, df):
        return self.m.predict(df)
