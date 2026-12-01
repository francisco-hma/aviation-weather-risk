"""Feature / training table for phase 2 (post-processing).

One row per case = (site, init_time, lead_h), 00 UTC runs, 0 < lead <= 72 h, the SAME
cases, observation matching, raw member counts and walk-forward climatology as phase 1
(``awr.pipeline``). Columns:

* ``<model>_<stat>``: per-model ensemble statistics (kt): mean/sd over members of u, v,
  speed, best-axis sustained crosswind (``xws``), the max crosswind / tailwind on the
  preferential-configuration ends with the SUSTAINED speed (``xwcs``, ``twcs``; the only
  configuration predictors AIFS can give), and, for the gust models (IFS, GEFS), gust
  speed (``gspd``), best-axis gust crosswind (``xwg``), crosswind / tailwind on the E3
  ends with the gust (``xwcfg``, ``twcfg``), and the member fractions exceeding each event
  (``frac_E2_15`` ... ``frac_E3b``). ``<model>_ok`` = 1 where the model has the case.
* ``k_/n_<model>_<event>``: phase-1 raw member counts (``awr.pipeline.case_counts``).
* ``l0_*``: level 0 = the raw pooled ensemble exactly as in phase 1, per pool of models:
  probabilities ``l0_p_<pool>_<event>``, ensemble CRPS ``l0_crps_<target>_<pool>``,
  randomised PIT ``l0_pit_<target>_<pool>`` and the pooled member sd
  ``pool_<pool>_<target>_sd`` (EMOS variance predictor).
* Targets: ``y_xw`` (observed best-axis gust crosswind, kt), ``y_gust`` (observed gust
  speed, kt; 3 h window max as in phase 1), events ``E2_15/20/25``, ``E3``, ``E3b``.
* References: ``wclim_<event>`` (walk-forward 5-year climatological probability) and
  ``clim_crps_<target>`` (CRPS of the walk-forward climatological distribution).
* Calendar: ``hour``, ``doy``, ``issue_year``, ``block``, ``in_window`` (E3 scored).

Missing models are explicit (``<model>_ok``); configurations choose which models are
required and which are optional (``CONFIGS``).
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd

from awr import pipeline as P
from awr import verify as V
from awr.crosswind import (
    MS_TO_KT,
    config_components,
    events_from_quantities,
    exceed_fraction,
    in_config_window,
    member_quantities,
    pooled_probability,
)

TARGETS = {"xw": ("y_xw", "xw_g", "xwg"), "gust": ("y_gust", "gspd", "gspd")}  # name: (obs col, member qty, stat)
PERSIST_ANCHORS_H = (3, 6)  # observation hours (UTC, run day) usable as persistence state


def persistence_anchor(latency_h: float) -> int:
    """Latest 3-hourly observation strictly before the forecasts are available (GEFS 06:00
    -> 03 UTC; IFS/AIFS 07:40 -> 06 UTC). The METAR of hour H is issued a few minutes
    after H, so an observation AT the availability time is not counted as in hand."""
    return int(max(a for a in PERSIST_ANCHORS_H if a < latency_h))


PROB_EVENTS = ("E2_15", "E2_20", "E2_25", "E3", "E3b")
E2_THRESHOLDS = {"E2_15": 15.0, "E2_20": 20.0, "E2_25": 25.0}
BIN_EVENTS = ("E3", "E3b")  # binary targets of L1b and of the classification heads of the networks
EXCEED_KT = tuple(range(1, 41))  # thresholds (kt) of the CRPS threshold decomposition
POOLS = {"gefs": ("gefs",), "ifs": ("ifs",), "ifs_gefs": ("ifs", "gefs")}

# Configurations: required models define the case sample and the raw pool (L0); optional
# models enter L1b/L2 as features with a presence flag (AIFS has no gust: never in L0/EMOS).
CONFIGS = {
    "gefs": {"required": ("gefs",), "optional": ()},
    "gefs+aifs": {"required": ("gefs",), "optional": ("aifs",)},
    "ifs_gefs": {"required": ("ifs", "gefs"), "optional": ()},
    "ifs_gefs+aifs": {"required": ("ifs", "gefs"), "optional": ("aifs",)},
}

BASE_STATS = ("u", "v", "spd", "xws", "xwcs", "twcs")
GUST_STATS = ("gspd", "xwg", "xwcfg", "twcfg")


def stat_columns(model: str) -> list[str]:
    """Per-model feature columns (without the model prefix)."""
    stats = BASE_STATS + (GUST_STATS if model in P.GUST_MODELS else ())
    cols = [f"{s}_{k}" for s in stats for k in ("mean", "sd")]
    if model in P.GUST_MODELS:
        cols += [f"frac_{e}" for e in PROB_EVENTS]
    return cols


def pool_name(models) -> str:
    gm = tuple(m for m in ("ifs", "gefs") if m in models)
    return "_".join(gm)


def config_pool(config: str) -> str:
    return pool_name(CONFIGS[config]["required"])


# --------------------------------------------------------------------------- per-model statistics
def _mean_sd(x):
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)  # all-NaN rows -> NaN
        return np.nanmean(x, axis=1), np.nanstd(x, axis=1)


def model_case_stats(valid_time, arrs: dict, site: str, model: str, chunk: int = P.CHUNK):
    """Ensemble statistics per case from member arrays (case x member, m/s).

    ``arrs``: ``u10``, ``v10`` and, for gust models, ``gust``. Usable on live members too.
    Returns ``(stats DataFrame, members dict)``; for gust models the stats include the
    member counts ``k_<event>`` / ``n_<event>`` (identical to ``awr.pipeline.case_counts``)
    and ``members`` holds the per-member target quantities (kt, float32) needed for the
    raw-ensemble CRPS: ``xw_g``, ``gspd``.
    """
    vt = np.asarray(valid_time)
    nc = len(vt)
    gust = arrs.get("gust") if model in P.GUST_MODELS else None
    cols = stat_columns(model)
    if gust is not None:
        cols = cols + [f"{p}_{e}" for e in PROB_EVENTS for p in ("k", "n")]
    out = {c: np.full(nc, np.nan) for c in cols}
    members = {}
    if gust is not None:
        nm = arrs["u10"].shape[1]
        members = {"xw_g": np.full((nc, nm), np.nan, np.float32), "gspd": np.full((nc, nm), np.nan, np.float32)}
    mask = in_config_window(vt, site)
    for s in range(0, nc, chunk):
        sl = slice(s, min(s + chunk, nc))
        u = np.asarray(arrs["u10"][sl], float)
        v = np.asarray(arrs["v10"][sl], float)
        q = member_quantities(u, v, None if gust is None else gust[sl], site)
        q["xwcs"], q["twcs"] = config_components(q["speed"], q["dir"], site)
        q["u"], q["v"], q["spd"], q["xws"] = u * MS_TO_KT, v * MS_TO_KT, q["speed"], q["xw_s"]
        if gust is not None:
            q["xwg"], q["xwcfg"], q["twcfg"] = q["xw_g"], q["xw_cfg"], q["tw_cfg"]
            members["xw_g"][sl] = q["xw_g"]
            members["gspd"][sl] = q["gspd"]
        stats = BASE_STATS + (GUST_STATS if gust is not None else ())
        for st in stats:
            out[f"{st}_mean"][sl], out[f"{st}_sd"][sl] = _mean_sd(q[st])
        if gust is not None:
            ev = events_from_quantities(q, site, cfg_mask=mask[sl, None])
            for e in PROB_EVENTS:
                out[f"frac_{e}"][sl], out[f"n_{e}"][sl] = exceed_fraction(ev[e], axis=1)
                out[f"k_{e}"][sl] = np.nansum(ev[e], axis=1)
    return pd.DataFrame(out), members


# --------------------------------------------------------------------------- feature table
KEYS = ["init_time", "lead_h", "valid_time"]


def ensemble_features(per_model: dict, site: str):
    """Feature table WITHOUT observations (usable live): ``per_model`` maps a model name to
    ``(cases, arrays)`` as returned by ``awr.pipeline.load_members`` (cases: init_time,
    lead_h, valid_time; arrays: u10, v10[, gust] in m/s, case x member).

    Returns ``(table, members)``: the table holds the per-model statistics, presence flags,
    raw member counts, the level-0 pooled probabilities, the pooled member sd per pool and
    the calendar columns; ``members[model]`` holds the per-member targets and ``<model>_row``
    in the table points into them.
    """
    per, mem = {}, {}
    for m, (cases, arrs) in per_model.items():
        st, members = model_case_stats(cases["valid_time"].to_numpy(), arrs, site, m)
        cols = {f"{m}_{c}": st[c].to_numpy() for c in stat_columns(m)}
        if m in P.GUST_MODELS:
            for e in PROB_EVENTS:
                cols[f"k_{m}_{e}"], cols[f"n_{m}_{e}"] = st[f"k_{e}"].to_numpy(), st[f"n_{e}"].to_numpy()
        cols[f"{m}_row"] = np.arange(len(cases))
        per[m] = pd.concat([cases[KEYS].reset_index(drop=True), pd.DataFrame(cols)], axis=1)
        mem[m] = members
    tab = None
    for m, d in per.items():
        tab = d if tab is None else tab.merge(d, on=KEYS, how="outer")
    tab = tab.sort_values(KEYS).reset_index(drop=True)
    extra = {}
    for m in P.MODELS:
        if m in per:
            extra[f"{m}_ok"] = (tab[f"{m}_row"].notna() & tab[f"{m}_xws_mean"].notna()).to_numpy()
        else:
            extra[f"{m}_ok"] = np.zeros(len(tab), bool)
            for c in stat_columns(m):
                extra[f"{m}_{c}"] = np.full(len(tab), np.nan)
    vt = tab["valid_time"]
    extra.update({"site": site, "block": P.lead_block(tab["lead_h"].to_numpy()),
                  "issue_year": tab["init_time"].dt.year.to_numpy(),
                  "init_date": tab["init_time"].dt.tz_convert("UTC").dt.normalize().to_numpy(),
                  "hour": vt.dt.hour.to_numpy(), "doy": vt.dt.day_of_year.to_numpy(),
                  "in_window": in_config_window(vt.to_numpy(), site)})
    # Level 0: raw pooled ensemble per pool (phase 1: every member counts the same; the
    # pool exists only where every model of the pool has the case).
    for pool, models in POOLS.items():
        if not all(m in per for m in models):
            continue
        both = np.ones(len(tab), bool)
        for m in models:
            both &= extra[f"{m}_ok"]
            for e in PROB_EVENTS:
                both &= np.isfinite(tab[f"{m}_frac_{e}"].to_numpy()) | (e.startswith("E3") & ~extra["in_window"])
        for e in PROB_EVENTS:
            p = pooled_probability([tab[f"k_{m}_{e}"].to_numpy(float) for m in models],
                                   [tab[f"n_{m}_{e}"].to_numpy(float) for m in models])
            extra[f"l0_p_{pool}_{e}"] = np.where(both, p, np.nan)
        extra[f"l0_ok_{pool}"] = both
        for t, (_, qty, stat) in TARGETS.items():
            sd = np.full(len(tab), np.nan)
            for ii, x in _pooled_members(tab, mem, models, qty, both):
                sd[ii] = _mean_sd(x)[1]
            extra[f"pool_{pool}_{stat}_sd"] = sd
    tab = pd.concat([tab, pd.DataFrame(extra, index=tab.index)], axis=1)
    tab["init_date"] = pd.to_datetime(tab["init_date"], utc=True)
    return tab, mem


def _pooled_members(tab, mem, models, qty, rows_mask):
    """Chunks of (row indices, pooled member matrix) over the rows of ``rows_mask``."""
    idx = np.flatnonzero(rows_mask)
    for s in range(0, len(idx), P.CHUNK):
        ii = idx[s:s + P.CHUNK]
        x = np.concatenate([mem[m][qty][tab[f"{m}_row"].to_numpy()[ii].astype(int)] for m in models], axis=1)
        yield ii, x


def build_site_table(site: str, end: pd.Timestamp, obs: pd.DataFrame, wf: pd.DataFrame, log=print,
                     members_path=None) -> pd.DataFrame:
    """The phase-2 table for one site (see module docstring)."""
    per_model = {}
    for m in P.MODELS:
        loaded = P.load_members(m, site, end)
        if loaded is None:
            log(f"{site}: {m} no data")
            continue
        per_model[m] = loaded
        log(f"{site}: {m} {len(loaded[0]):,} cases, {loaded[1]['u10'].shape[1]} members")
    tab, mem = ensemble_features(per_model, site)
    del per_model

    # Observations and references.
    ocols = ["valid_time", "obs_speed", "obs_gust", "xw_g"] + list(PROB_EVENTS)
    tab = tab.merge(obs[ocols].rename(columns={"xw_g": "y_xw", "obs_gust": "y_gust"}), on="valid_time", how="left")
    new = {}
    key = pd.DataFrame({"issue_year": tab["issue_year"], "month": tab["valid_time"].dt.month, "hour": tab["hour"]})
    wcl = key.merge(wf[list(PROB_EVENTS)].add_prefix("wclim_"), left_on=["issue_year", "month", "hour"],
                    right_index=True, how="left")
    for e in PROB_EVENTS:
        new[f"wclim_{e}"] = wcl[f"wclim_{e}"].to_numpy()
    # Conditional persistence (phase-1 function in awr.verify), one column set per anchor
    # (PERSIST_ANCHORS_H): the state is the observed event at run day + anchor, and a
    # configuration uses the latest anchor STRICTLY before its forecasts are available
    # (persistence_anchor). The scored leads (>= pipeline.MIN_LEAD_H) are all after it.
    for anc in PERSIST_ANCHORS_H:
        pers = V.walk_forward_persistence(obs["valid_time"], obs[list(PROB_EVENTS)], tab["init_time"], tab["lead_h"],
                                          anchor_h=anc, years_back=P.WF_CLIM_YEARS)
        early = tab["lead_h"].to_numpy() <= anc
        for e in PROB_EVENTS:
            new[f"pers{anc}_{e}"] = np.where(early, new[f"wclim_{e}"], pers[e].to_numpy(float))
    for t, (ycol, _, _) in TARGETS.items():
        src = "xw_g" if t == "xw" else "obs_gust"
        new[f"clim_crps_{t}"] = V.walk_forward_crps_climatology(
            obs["valid_time"], obs[src], tab["valid_time"], tab["issue_year"], tab[ycol], P.WF_CLIM_YEARS)
    # Level-0 scores of the pooled members: CRPS (and the 'fair' CRPS), randomised PIT,
    # threshold-weighted CRPS (>= 15 / 20 kt), quantiles for coverage / tail exceedance,
    # and for xw the exceedance fractions at 1..40 kt (CRPS threshold decomposition).
    from awr.postprocess.evaluation import ensemble_quantiles
    from awr.postprocess.families import crps_ensemble_fair, tw_crps_ensemble

    for pool, models in POOLS.items():
        if f"l0_ok_{pool}" not in tab:
            continue
        for t, (ycol, qty, _) in TARGETS.items():
            cols = {c: np.full(len(tab), np.nan) for c in ("crps", "fcrps", "pit", "tw15", "tw20", "q10", "q90", "q95", "q99")}
            if t == "xw":
                cols.update({f"ex{k}": np.full(len(tab), np.nan, dtype=np.float32) for k in EXCEED_KT})
            y_all = tab[ycol].to_numpy(float)
            for k, (ii, x) in enumerate(_pooled_members(tab, mem, models, qty, tab[f"l0_ok_{pool}"].to_numpy())):
                yy = y_all[ii]
                cols["crps"][ii] = V.crps_ensemble(x, yy)
                cols["fcrps"][ii] = crps_ensemble_fair(x, yy)
                cols["pit"][ii] = V.pit_ensemble(x, yy, rng=np.random.default_rng(1000 + k))
                cols["tw15"][ii] = tw_crps_ensemble(x, yy, 15.0)
                cols["tw20"][ii] = tw_crps_ensemble(x, yy, 20.0)
                q = ensemble_quantiles(x)
                cols["q10"][ii], cols["q90"][ii], cols["q95"][ii], cols["q99"][ii] = q.T
                if t == "xw":
                    nn = np.isfinite(x).sum(axis=1)
                    for kt in EXCEED_KT:
                        cols[f"ex{kt}"][ii] = (np.nansum(x > kt, axis=1) / np.maximum(nn, 1)).astype(np.float32)
            for c, v in cols.items():
                new[f"l0_{c}_{t}_{pool}"] = v
    tab = pd.concat([tab, pd.DataFrame(new, index=tab.index)], axis=1)
    if members_path is not None:
        # Gust-model members of the two continuous targets, aligned with the rows of the
        # table (NaN where the model is missing), for the member-based secondary levels (BMA).
        arrs = {}
        for m in ("gefs", "ifs"):
            if m not in mem or f"{m}_row" not in tab:
                continue
            r = tab[f"{m}_row"].to_numpy()
            has = np.isfinite(r)
            for t, (_, qty, _) in TARGETS.items():
                src = mem[m][qty]
                a_ = np.full((len(tab), src.shape[1]), np.nan, dtype=np.float32)
                a_[has] = src[r[has].astype(int)]
                arrs[f"{m}_{t}"] = a_.astype(np.float16)
        np.savez(members_path, **arrs)
    return tab.drop(columns=[c for c in tab.columns if c.endswith("_row")])


def coverage_summary(tab: pd.DataFrame) -> pd.DataFrame:
    """Cases per site x model x issue year (presence flags)."""
    rows = []
    for (site, y), g in tab.groupby(["site", "issue_year"]):
        rows.append({"site": site, "issue_year": int(y), "cases": len(g),
                     **{f"{m}_cases": int(g[f"{m}_ok"].sum()) for m in P.MODELS}})
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- model inputs
def calendar_features(df: pd.DataFrame) -> pd.DataFrame:
    h = df["hour"].to_numpy(float)
    d = df["doy"].to_numpy(float)
    return pd.DataFrame({"lead": df["lead_h"].to_numpy(float) / 72.0,
                         "hour_sin": np.sin(2 * np.pi * h / 24), "hour_cos": np.cos(2 * np.pi * h / 24),
                         "doy_sin": np.sin(2 * np.pi * d / 365.25), "doy_cos": np.cos(2 * np.pi * d / 365.25),
                         "in_window": df["in_window"].to_numpy(float)}, index=df.index)


def config_inputs(df: pd.DataFrame, config: str) -> pd.DataFrame:
    """Numeric input matrix (unscaled) of a configuration: per-model statistics of the
    required models, the optional models' statistics multiplied by their presence flag
    plus the flag itself (0 everywhere the model is missing), and calendar terms."""
    cfg = CONFIGS[config]
    parts = {}
    for m in cfg["required"]:
        for c in stat_columns(m):
            parts[f"{m}_{c}"] = df[f"{m}_{c}"].to_numpy(float)
    for m in cfg["optional"]:
        ok = df[f"{m}_ok"].to_numpy(bool)
        parts[f"{m}_present"] = ok.astype(float)
        for c in stat_columns(m):
            parts[f"{m}_{c}"] = np.where(ok, df[f"{m}_{c}"].to_numpy(float), 0.0)
    X = pd.DataFrame(parts, index=df.index)
    # Event fractions of E3/E3b are NaN outside the LEMD scoring window: 0 there (in_window flags it).
    return pd.concat([X, calendar_features(df)], axis=1).fillna(0.0)


def config_sample(df: pd.DataFrame, config: str) -> np.ndarray:
    """Cases the configuration can forecast: every required model present and its raw pool defined."""
    cfg = CONFIGS[config]
    ok = np.ones(len(df), bool)
    for m in cfg["required"]:
        ok &= df[f"{m}_ok"].to_numpy(bool)
    pool = config_pool(config)
    col = f"l0_p_{pool}_E2_20"
    ok &= df[col].notna().to_numpy() if col in df else False
    return ok & (df["block"].to_numpy() != "")
