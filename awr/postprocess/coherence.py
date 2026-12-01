"""Physical coherence between the event probabilities and the gust distribution.

Every wind component is at most the wind speed, gust included, so (phase-1 definitions in
``awr.crosswind``, read only):

* E3 (a component of the gust-included wind at the AIP limit) needs a gust speed of at
  least min(tailwind limit, crosswind limit) = 10 kt;
* E3b (tailwind from 7 kt, or E3) needs at least min(7 kt, the E3 bound) = 7 kt;
* E2_t (best-axis gust crosswind >= t) needs a gust speed of at least t.

The event heads and the gust distribution are fitted separately (and at the API may come
from different levels), so a forecast can say P(E3) = 0.8 while P(gust >= 10 kt) = 0.3.
``bound_events`` caps each probability by the probability of its necessary gust speed
under the SAME forecast's gust distribution: P(E) <= P(G >= g_E). The cap keeps nesting
(P(E3) <= P(E3b)) because g_E3 >= g_E3b. It is applied to every parametric level, to the
validation predictions used to choose the delivered level and in ``predict``.
"""
from __future__ import annotations

import numpy as np

from awr.crosswind import PREFERENTIAL
from awr.postprocess import families as FM


def gust_bounds(site: str) -> dict[str, float]:
    cfg = PREFERENTIAL[site]
    g3 = min(cfg.tailwind_kt, cfg.crosswind_kt)
    return {"E3": g3, "E3b": min(cfg.tailwind_consider_kt, g3), "E2_15": 15.0, "E2_20": 20.0, "E2_25": 25.0}


def bound_events(probs: dict, gust_family, mu_g, sigma_g, site) -> tuple[dict, dict]:
    """``probs``: {event: array}; gust distribution per row (family may vary by row);
    ``site``: scalar or per-row array. Returns (capped probabilities, fraction of finite
    rows where the cap was binding, per event)."""
    n = len(np.asarray(mu_g))
    fam = np.broadcast_to(np.asarray(gust_family, object), (n,))
    sites = np.broadcast_to(np.asarray(site, object), (n,))
    mu_g, sigma_g = np.asarray(mu_g, float), np.asarray(sigma_g, float)
    out, binding = {}, {}
    for e, p in probs.items():
        p = np.asarray(p, float).copy()
        cap = np.full(n, np.nan)
        for s in np.unique(sites):
            g = gust_bounds(s).get(e)
            if g is None:
                continue
            for f in np.unique(fam):
                if not isinstance(f, str) or not f:
                    continue
                m = (sites == s) & (fam == f) & np.isfinite(mu_g)
                if m.any():
                    cap[m] = FM.prob_exceed(f, g, mu_g[m], sigma_g[m])
        ok = np.isfinite(p) & np.isfinite(cap)
        binding[e] = float(np.mean(p[ok] > cap[ok] + 1e-12)) if ok.any() else np.nan
        p[ok] = np.minimum(p[ok], cap[ok])
        out[e] = p
    return out, binding
