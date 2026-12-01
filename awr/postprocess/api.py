"""Calibrated forecasts from the saved phase-2 models (for ``awr.live`` and notebooks).

    from awr.postprocess import predict
    out = predict(features_df, "LEMG", "24-48")

``features_df`` = rows of ``awr.postprocess.features.ensemble_features`` (per-model
ensemble statistics, raw member counts, pooled sd, calendar columns) for one site and one
lead block. The models are those written by ``scripts/phase2_postprocess.py`` under
``DATA_DIR/phase2/models/<config>/``; by default the configuration in ``default.json`` and,
per product, the level chosen on the VALIDATION year (``meta.json``; never on test scores).
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from awr.config import DATA_DIR
from awr.postprocess import emos as E
from awr.postprocess import families as FM
from awr.postprocess.coherence import bound_events
from awr.postprocess.features import E2_THRESHOLDS, TARGETS
from awr.postprocess.logistic import Logistic, predictors
from awr.postprocess.walkforward import NET_LEVELS, SITE_INDEX, emos_design, net_inputs

MODELS_DIR = DATA_DIR / "phase2" / "models"
QUANTILES = (0.1, 0.5, 0.9)


@lru_cache(maxsize=8)
def _load(models_dir: str, config: str) -> dict:
    d = Path(models_dir) / config
    if not (d / "meta.json").is_file():
        raise FileNotFoundError(f"no phase-2 models in {d}; run scripts/phase2_postprocess.py first")
    out = {"meta": json.loads((d / "meta.json").read_text()), "emos": json.loads((d / "emos.json").read_text()),
           "logistic": json.loads((d / "logistic.json").read_text()) if (d / "logistic.json").is_file() else {},
           "nets": {}}
    for lv in ("L2", "L1c"):
        f = d / f"net_{lv}.pt"
        if f.is_file():
            import torch

            from awr.postprocess.drn import DRN

            out["nets"][lv] = DRN.from_state(torch.load(f, weights_only=True))
    return out


def default_config(models_dir: Path = MODELS_DIR) -> str:
    return json.loads((Path(models_dir) / "default.json").read_text())["config"]


def predict(features_df: pd.DataFrame, site: str, lead_block: str, config: str | None = None,
            level: str | None = None, models_dir: Path = MODELS_DIR) -> pd.DataFrame:
    """Predictive distributions and event probabilities, one row per input row.

    Columns: ``family_<t>``, ``mu_<t>``, ``sigma_<t>`` (parameters of the family, see
    ``awr.postprocess.families``) and the 10/50/90 % quantiles ``q10_<t>`` ... (kt) for
    t = xw (best-axis gust crosswind) and gust (gust speed); ``p_E2_15/20/25`` (from the xw
    distribution); ``p_E3``, ``p_E3b`` (nested: p_E3b >= p_E3; NaN where the event is not
    scored, e.g. LEMD outside 07-23 LT); ``level_<product>``. ``level`` ("L1", "L1c" or
    "L2") overrides the per-product level chosen on validation.
    """
    config = config or default_config(models_dir)
    mdl = _load(str(models_dir), config)
    best = mdl["meta"]["best_level"].get(site, {})
    df = features_df.reset_index(drop=True)
    out = pd.DataFrame(index=df.index)
    net_pred = {}

    def lv_for(product):
        return level or best.get(product, "L1")

    def net(lv):
        if lv not in net_pred:
            if lv not in mdl["nets"]:
                raise KeyError(f"no {lv} network saved for {config}")
            m = mdl["nets"][lv]
            X = net_inputs(df, config, NET_LEVELS[lv][0])[m.columns]
            net_pred[lv] = m.predict(X.to_numpy(float), np.full(len(df), SITE_INDEX[site]))
            net_pred[lv]["family"] = m.family
        return net_pred[lv]

    for t in TARGETS:
        lv = lv_for(t)
        if lv in ("L2", "L1c"):
            p = net(lv)
            fam, mu, sig = p["family"], p[f"mu_{t}"], p[f"sigma_{t}"]
        else:
            par = mdl["emos"][f"{site}|{lead_block}|{t}"]
            fam = par.get("family", "tn")
            M, S2, _ = emos_design(df, "_".join(par["models"]), t, par.get("variant", "plain"))
            M, S2 = E.transform_design(M, S2, fam, len(par["models"]))
            mu, sig = E.predict_params(par["theta"], M, S2)
        out[f"family_{t}"], out[f"mu_{t}"], out[f"sigma_{t}"], out[f"level_{t}"] = fam, mu, sig, lv
        for q in QUANTILES:
            out[f"q{int(q * 100)}_{t}"] = FM.quantile(fam, q, mu, sig)
    for e, thr in E2_THRESHOLDS.items():
        out[f"p_{e}"] = FM.prob_exceed(out["family_xw"].iloc[0] if len(out) else "tn", thr, out["mu_xw"].to_numpy(),
                                       out["sigma_xw"].to_numpy())
    win = df["in_window"].to_numpy(bool)
    lv3, lv3b = lv_for("E3"), lv_for("E3b")
    p3 = _event_prob(mdl, df, site, lead_block, config, lv3, "E3", net)
    if lv3b == "L1":
        q = Logistic.from_dict(mdl["logistic"][f"{site}|{lead_block}|E3b|notE3"]).predict_proba(predictors(df, "E3b", config))
        p3_for_b = p3 if lv3 == "L1" else _event_prob(mdl, df, site, lead_block, config, "L1", "E3", net)
        p3b = p3_for_b + (1 - p3_for_b) * q
    else:
        p3b = net(lv3b)["p_E3b"]
    p3b = np.maximum(p3b, p3)  # nested events: keep P(E3b) >= P(E3) when the two come from different levels
    # physical coherence with the delivered gust distribution: P(E) <= P(gust >= g_E)
    capped, _ = bound_events({"E3": p3, "E3b": p3b, **{e: out[f"p_{e}"].to_numpy() for e in E2_THRESHOLDS}},
                             out["family_gust"].to_numpy(object), out["mu_gust"].to_numpy(float),
                             out["sigma_gust"].to_numpy(float), site)
    p3, p3b = capped["E3"], capped["E3b"]
    for e in E2_THRESHOLDS:
        out[f"p_{e}"] = capped[e]
    out["p_E3"] = np.where(win, p3, np.nan)
    out["p_E3b"] = np.where(win, p3b, np.nan)
    out["level_E3"], out["level_E3b"] = lv3, lv3b
    return out


def _event_prob(mdl, df, site, lead_block, config, lv, event, net):
    if lv in ("L2", "L1c"):
        return net(lv)[f"p_{event}"]
    return Logistic.from_dict(mdl["logistic"][f"{site}|{lead_block}|{event}"]).predict_proba(predictors(df, event, config))
