"""Verification of probability forecasts of binary events (reusable across phases).

All functions take numpy arrays ``p`` (forecast probability in [0, 1]) and ``o``
(outcome 0/1) of the same length; callers drop missing cases first.

* Brier score, Brier skill score against a reference forecast (e.g. climatology).
* Murphy (1973) decomposition on probability bins: BS = REL - RES + UNC + residual,
  where the residual is the within-bin variance/covariance term (Stephenson et al.
  2008); it is exactly 0 when every forecast equals its bin's mean forecast value.
* Reliability-diagram data with per-bin counts.
* ROC area (Mann-Whitney, ties counted as 1/2).
* Relative economic value for the cost/loss model (Richardson 2000).
* Block bootstrap over dates, including paired differences between systems
  (any per-case score: Brier terms, CRPS).
* CRPS of an ensemble, randomised PIT, walk-forward climatological CRPS.
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from scipy.stats import rankdata

DEFAULT_BINS = np.linspace(0.0, 1.0, 11)


def _nq(x, q) -> float:
    """Quantile ignoring NaN; NaN (without a warning) when nothing is finite."""
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    return float(np.quantile(x, q)) if x.size else np.nan


def brier(p, o) -> float:
    p, o = np.asarray(p, float), np.asarray(o, float)
    return float(np.mean((p - o) ** 2)) if p.size else np.nan


def bss(p, o, p_ref) -> float:
    """Brier skill score 1 - BS / BS_ref (BS_ref of ``p_ref`` on the same cases)."""
    ref = brier(p_ref, o)
    return float(1.0 - brier(p, o) / ref) if ref > 0 else np.nan


def bin_index(p, bins=DEFAULT_BINS) -> np.ndarray:
    """Bin of each probability; bins are [b0, b1), ..., [b_{k-1}, b_k] (last one closed)."""
    p = np.asarray(p, float)
    return np.clip(np.searchsorted(bins, p, side="right") - 1, 0, len(bins) - 2)


def reliability_table(p, o, bins=DEFAULT_BINS) -> pd.DataFrame:
    """Per bin: lower/upper edge, count, mean forecast, observed frequency."""
    p, o = np.asarray(p, float), np.asarray(o, float)
    k = bin_index(p, bins)
    nb = len(bins) - 1
    n = np.bincount(k, minlength=nb).astype(float)
    sp = np.bincount(k, weights=p, minlength=nb)
    so = np.bincount(k, weights=o, minlength=nb)
    with np.errstate(invalid="ignore", divide="ignore"):
        return pd.DataFrame({
            "bin_lo": bins[:-1], "bin_hi": bins[1:], "n": n.astype(int),
            "p_mean": np.where(n > 0, sp / n, np.nan), "o_freq": np.where(n > 0, so / n, np.nan),
        })


def murphy_decomposition(p, o, bins=DEFAULT_BINS) -> dict[str, float]:
    """Reliability, resolution, uncertainty and the binning residual of the Brier score."""
    p, o = np.asarray(p, float), np.asarray(o, float)
    N = p.size
    if N == 0:
        return {"bs": np.nan, "rel": np.nan, "res": np.nan, "unc": np.nan, "residual": np.nan}
    t = reliability_table(p, o, bins)
    t = t[t["n"] > 0]
    obar = o.mean()
    rel = float(np.sum(t["n"] * (t["p_mean"] - t["o_freq"]) ** 2) / N)
    res = float(np.sum(t["n"] * (t["o_freq"] - obar) ** 2) / N)
    unc = float(obar * (1 - obar))
    bs = brier(p, o)
    return {"bs": bs, "rel": rel, "res": res, "unc": unc, "residual": bs - (rel - res + unc)}


def roc_auc(p, o) -> float:
    """Area under the ROC curve; NaN if only one class is present."""
    p, o = np.asarray(p, float), np.asarray(o, float).astype(bool)
    n1, n0 = int(o.sum()), int((~o).sum())
    if n1 == 0 or n0 == 0:
        return np.nan
    r = rankdata(p)
    return float((r[o].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def economic_value(p, o, alphas, thresholds=None) -> pd.DataFrame:
    """Relative economic value V(alpha) for the cost/loss decision model.

    A user protects (cost C) when the forecast says so, else risks a loss L if the
    event happens; alpha = C/L. Expense per case in units of L: alpha*(hits + false
    alarms) + misses. V = (E_clim - E_fc) / (E_clim - E_perfect), with E_clim =
    min(alpha, s) and E_perfect = alpha*s (s = base rate). V = 1 perfect, 0 no better
    than climatology, negative worse.

    Two decision rules are returned:
    * ``v_at_alpha``: protect when p >= alpha (what a user does if p is calibrated);
    * ``v_envelope``: best value over all probability thresholds (Richardson's curve;
      an upper bound that picks the threshold with hindsight).
    """
    p, o = np.asarray(p, float), np.asarray(o, float)
    N = p.size
    s = o.mean() if N else np.nan
    alphas = np.asarray(alphas, float)
    if thresholds is None:
        thresholds = np.unique(np.concatenate([np.unique(p), [np.inf]]))
    thresholds = np.asarray(thresholds, float)

    def rates(thr):
        act = p[None, :] >= np.asarray(thr)[:, None]
        h = (act & (o[None, :] == 1)).mean(axis=1)
        f = (act & (o[None, :] == 0)).mean(axis=1)
        return h, f

    def value(h, f, a):
        m = s - h
        e_fc = a * (h + f) + m
        e_cl = np.minimum(a, s)
        e_pf = a * s
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(e_cl - e_pf > 0, (e_cl - e_fc) / (e_cl - e_pf), np.nan)

    h_t, f_t = rates(thresholds)
    h_a, f_a = rates(alphas)
    env = np.array([np.nanmax(value(h_t, f_t, a)) if N else np.nan for a in alphas])
    at = np.array([value(h_a[i], f_a[i], a) for i, a in enumerate(alphas)], dtype=float)
    return pd.DataFrame({"alpha": alphas, "v_at_alpha": at, "v_envelope": env})


# --------------------------------------------------------------------------- bootstrap
def date_blocks(dates, block_days: int = 1) -> np.ndarray:
    """Integer block id per case: consecutive ``block_days``-day blocks of the date."""
    d = pd.to_datetime(pd.Series(dates)).dt.tz_localize(None).dt.normalize()
    day = (d - pd.Timestamp("1970-01-01")).dt.days.to_numpy()
    return day // block_days


def bootstrap_scores(
    scores: dict[str, np.ndarray],
    blocks,
    ref=None,
    n_boot: int = 1000,
    seed: int = 0,
    pairs: list[tuple[str, str]] | None = None,
    ci: float = 0.95,
) -> dict:
    """Block bootstrap of the MEAN of per-case scores (negatively oriented: Brier
    terms, CRPS, ...) for several systems verified on the SAME cases, resampling whole
    blocks (e.g. 7-day blocks of run dates) with replacement.

    ``ref`` (optional): per-case scores of a reference forecast; skill = 1 - S / S_ref,
    computed on every resample. Returns ``{"draws": {name: (n_boot,) mean score},
    "skill_draws": {...}, "ci": {name: {score, score_lo, score_hi[, skill, skill_lo,
    skill_hi]}}, "diff": {"A-B": {d, d_lo, d_hi, frac_a_better[, dskill, dskill_lo,
    dskill_hi]}}, "n_blocks": int}``. ``diff`` holds paired differences S_A - S_B on
    identical resamples (negative favours A).
    """
    blocks = np.asarray(blocks)
    uniq, inv = np.unique(blocks, return_inverse=True)
    nb = len(uniq)
    rng = np.random.default_rng(seed)
    # Multinomial block weights (n_boot x n_blocks): one draw = blocks sampled with replacement.
    W = rng.multinomial(nb, np.full(nb, 1.0 / nb), size=n_boot).astype(float)
    n_per = np.bincount(inv, minlength=nb).astype(float)
    denom = W @ n_per
    lo_q, hi_q = (1 - ci) / 2, 1 - (1 - ci) / 2

    def per_block(x):
        return np.bincount(inv, weights=np.asarray(x, float), minlength=nb)

    draws, point = {}, {}
    for name, x in scores.items():
        s = per_block(x)
        draws[name] = (W @ s) / denom
        point[name] = s.sum() / n_per.sum()
    out = {"draws": draws, "skill_draws": {}, "ci": {}, "diff": {}, "n_blocks": nb}
    ref_draw = ref_point = None
    if ref is not None:
        r = per_block(ref)
        ref_draw = (W @ r) / denom
        ref_point = r.sum() / n_per.sum()
    for name in scores:
        d = draws[name]
        rec = {"score": point[name], "score_lo": np.quantile(d, lo_q), "score_hi": np.quantile(d, hi_q)}
        if ref_draw is not None:
            with np.errstate(invalid="ignore", divide="ignore"):
                b = 1 - d / ref_draw
                out["skill_draws"][name] = b
                rec.update(skill=1 - point[name] / ref_point if ref_point > 0 else np.nan,
                           skill_lo=_nq(b, lo_q), skill_hi=_nq(b, hi_q))
        out["ci"][name] = rec
    for a, b in pairs or []:
        dd = draws[a] - draws[b]
        rec = {"d": point[a] - point[b], "d_lo": np.quantile(dd, lo_q), "d_hi": np.quantile(dd, hi_q),
               "frac_a_better": float(np.mean(dd < 0))}
        if ref_draw is not None:
            with np.errstate(invalid="ignore"):
                db = out["skill_draws"][a] - out["skill_draws"][b]
            rec.update(dskill=out["ci"][a]["skill"] - out["ci"][b]["skill"],
                       dskill_lo=_nq(db, lo_q), dskill_hi=_nq(db, hi_q))
        out["diff"][f"{a}-{b}"] = rec
    return out


_BRIER_KEYS = {"score": "bs", "score_lo": "bs_lo", "score_hi": "bs_hi", "skill": "bss", "skill_lo": "bss_lo",
               "skill_hi": "bss_hi", "d": "dbs", "d_lo": "dbs_lo", "d_hi": "dbs_hi", "dskill": "dbss",
               "dskill_lo": "dbss_lo", "dskill_hi": "dbss_hi", "frac_a_better": "frac_a_better"}


def bootstrap_brier(
    p_systems: dict[str, np.ndarray],
    o,
    blocks,
    p_ref=None,
    n_boot: int = 1000,
    seed: int = 0,
    pairs: list[tuple[str, str]] | None = None,
    ci: float = 0.95,
) -> dict:
    """Block bootstrap of the Brier score (and BSS vs ``p_ref``): ``bootstrap_scores`` on
    the per-case squared errors, with Brier key names.

    Returns ``{"draws": {name: (n_boot,) BS}, "bss_draws": {...}, "ci": {...},
    "diff": {"A-B": {...}}}``. ``diff`` holds paired differences BS_A - BS_B (negative
    favours A) and BSS_A - BSS_B, each with point value and percentile interval.
    """
    o = np.asarray(o, float)
    sq = {k: (np.asarray(p, float) - o) ** 2 for k, p in p_systems.items()}
    ref = None if p_ref is None else (np.asarray(p_ref, float) - o) ** 2
    r = bootstrap_scores(sq, blocks, ref=ref, n_boot=n_boot, seed=seed, pairs=pairs, ci=ci)
    return {"draws": r["draws"], "bss_draws": r["skill_draws"], "n_blocks": r["n_blocks"],
            "ci": {k: {_BRIER_KEYS[a]: v for a, v in d.items()} for k, d in r["ci"].items()},
            "diff": {k: {_BRIER_KEYS[a]: v for a, v in d.items()} for k, d in r["diff"].items()}}


# --------------------------------------------------------------------------- continuous forecasts
def crps_ensemble(members, y) -> np.ndarray:
    """CRPS of the empirical distribution of the members (each member weighs the same),
    per case: E|X - y| - E|X - X'| / 2 (Gneiting and Raftery 2007). ``members`` is
    (n_cases, n_members) with NaN for missing members; NaN where y or all members are NaN.
    """
    x = np.sort(np.asarray(members, float), axis=1)  # NaN sorted last
    y = np.asarray(y, float)
    m = np.isfinite(x).sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)  # rows without members -> NaN
        e1 = np.nanmean(np.abs(x - y[:, None]), axis=1) if x.shape[1] else np.full(len(y), np.nan)
        i = np.arange(1, x.shape[1] + 1)[None, :]
        w = np.where(i <= m[:, None], 2 * i - m[:, None] - 1, 0.0)
        e2 = 2.0 * np.sum(w * np.nan_to_num(x), axis=1) / np.maximum(m, 1) ** 2  # E|X - X'|
        out = e1 - 0.5 * e2
    return np.where((m > 0) & np.isfinite(y), out, np.nan)


def pit_ensemble(members, y, rng=None) -> np.ndarray:
    """Randomised PIT of y within the ensemble: (#{x < y} + U * (#{x == y} + 1)) / (m + 1),
    U ~ uniform(0, 1), so a calibrated ensemble gives a uniform histogram even with ties."""
    rng = np.random.default_rng(0) if rng is None else rng
    x = np.asarray(members, float)
    y = np.asarray(y, float)
    m = np.isfinite(x).sum(axis=1)
    below = np.sum(x < y[:, None], axis=1)
    ties = np.sum(x == y[:, None], axis=1)
    u = rng.uniform(size=len(y))
    out = (below + u * (ties + 1)) / (m + 1)
    return np.where((m > 0) & np.isfinite(y), out, np.nan)


def walk_forward_crps_climatology(obs_time, obs_value, case_valid_time, case_issue_year, y,
                                  years_back: int = 5) -> np.ndarray:
    """Per-case CRPS of a walk-forward climatological distribution: the empirical
    distribution of the observed values with the same calendar month and UTC hour in the
    ``years_back`` calendar years strictly before the case's issue year (the continuous
    counterpart of ``walk_forward_climatology``; no information from the issue year on)."""
    t = pd.DatetimeIndex(pd.to_datetime(obs_time, utc=True))
    v = np.asarray(obs_value, float)
    ok = np.isfinite(v)
    hist = pd.DataFrame({"year": t.year[ok], "month": t.month[ok], "hour": t.hour[ok], "v": v[ok]})
    by = {k: g for k, g in hist.groupby(["month", "hour"])}
    vt = pd.DatetimeIndex(pd.to_datetime(case_valid_time, utc=True))
    cases = pd.DataFrame({"iy": np.asarray(case_issue_year, int), "month": vt.month, "hour": vt.hour,
                          "y": np.asarray(y, float)})
    out = np.full(len(cases), np.nan)
    for (iy, mo, hr), g in cases.groupby(["iy", "month", "hour"]):
        h = by.get((mo, hr))
        if h is None:
            continue
        sample = h["v"].to_numpy()[(h["year"].to_numpy() >= iy - years_back) & (h["year"].to_numpy() < iy)]
        if sample.size == 0:
            continue
        idx = g.index.to_numpy()
        out[idx] = crps_ensemble(np.broadcast_to(sample, (len(idx), sample.size)), g["y"].to_numpy())
    return out


# --------------------------------------------------------------------------- reference climatology
def walk_forward_climatology(times, events: pd.DataFrame, issue_years, years_back: int = 5) -> pd.DataFrame:
    """Event frequency by calendar month x UTC hour from the ``years_back`` calendar years
    strictly before each issue year (no information from the issue year or later).

    ``times``: UTC valid times of the observed record; ``events``: 0/1/NaN columns aligned
    with ``times``. Returns a frame indexed by (issue_year, month, hour) with one column per
    event (frequency) plus ``n_<event>`` (number of observations used).
    """
    t = pd.DatetimeIndex(pd.to_datetime(times, utc=True))
    ev = events.reset_index(drop=True)
    key = pd.DataFrame({"year": t.year, "month": t.month, "hour": t.hour})
    s = pd.concat([key, ev.notna().astype(float).mul(1.0).rename(columns=lambda c: f"n_{c}"),
                   ev.fillna(0.0).rename(columns=lambda c: f"k_{c}")], axis=1)
    agg = s.groupby(["year", "month", "hour"]).sum()
    out = []
    for y in sorted(set(int(v) for v in issue_years)):
        win = agg[(agg.index.get_level_values("year") >= y - years_back) & (agg.index.get_level_values("year") < y)]
        g = win.groupby(level=["month", "hour"]).sum()
        res = pd.DataFrame(index=g.index)
        for c in ev.columns:
            n = g[f"n_{c}"]
            res[c] = np.where(n > 0, g[f"k_{c}"] / n.where(n > 0, 1), np.nan)
            res[f"n_{c}"] = n.astype(int)
        res["issue_year"] = y
        out.append(res.reset_index())
    return pd.concat(out, ignore_index=True).set_index(["issue_year", "month", "hour"])


def walk_forward_persistence(times, events: pd.DataFrame, case_init, case_lead, anchor_h: int = 6,
                             years_back: int = 5, min_n: int = 10) -> pd.DataFrame:
    """Persistence reference for binary events: climatology CONDITIONED on the latest
    observed state, estimated walk-forward.

    For a run issued at day D 00 UTC, the state is the observed event (0/1) at
    D + ``anchor_h`` h (the last observation in hand when the forecast arrives). The
    forecast for lead L is P(event at D + L h | state, run month, L), counted over the
    days of the ``years_back`` calendar years strictly before D's year. With a missing
    state, or fewer than ``min_n`` past days in that state, it falls back to the
    unconditional frequency for (run month, L) from the same years (what a forecaster
    without the observation would use).

    ``times``/``events``: the observed record (3-hourly UTC valid times; 0/1/NaN columns).
    ``case_init``/``case_lead``: the cases to forecast. Returns one column per event,
    aligned with the cases (NaN only when no past data exist at all).
    """
    t = pd.DatetimeIndex(pd.to_datetime(times, utc=True))
    ev = events.reset_index(drop=True).astype(float)
    ev.index = t
    ev = ev[~ev.index.duplicated()]
    init = pd.DatetimeIndex(pd.to_datetime(case_init, utc=True))
    lead = np.asarray(case_lead, float).astype(int)
    leads = np.unique(lead)
    days = pd.DatetimeIndex(t.normalize().unique())
    anchor = pd.Timedelta(hours=anchor_h)
    hist_state = ev.reindex(days + anchor).to_numpy()
    case_state = ev.reindex(init + anchor).to_numpy()
    issue_years = sorted(set(int(y) for y in init.year))
    out = np.full((len(init), ev.shape[1]), np.nan)
    for li in leads:
        y_out = ev.reindex(days + pd.Timedelta(hours=int(li))).to_numpy()
        sel = np.flatnonzero(lead == li)
        for j in range(ev.shape[1]):
            h = pd.DataFrame({"year": days.year, "month": days.month, "s": hist_state[:, j], "y": y_out[:, j]})
            h = h[h["y"].notna()]
            cond = h.dropna(subset=["s"]).groupby(["year", "month", "s"])["y"].agg(["sum", "count"])
            unc = h.groupby(["year", "month"])["y"].agg(["sum", "count"])
            for yr in issue_years:
                rows = sel[init.year[sel] == yr]
                if rows.size == 0:
                    continue
                win_c = cond[(cond.index.get_level_values("year") >= yr - years_back)
                             & (cond.index.get_level_values("year") < yr)].groupby(level=["month", "s"]).sum()
                win_u = unc[(unc.index.get_level_values("year") >= yr - years_back)
                            & (unc.index.get_level_values("year") < yr)].groupby(level="month").sum()
                m = init.month[rows].to_numpy()
                s = case_state[rows, j]
                pu = win_u["sum"].reindex(m).to_numpy() / win_u["count"].reindex(m).to_numpy()
                key = pd.MultiIndex.from_arrays([m, np.nan_to_num(s, nan=-1.0)], names=["month", "s"])
                kc = win_c["sum"].reindex(key).to_numpy()
                nc = win_c["count"].reindex(key).to_numpy()
                use_c = np.isfinite(s) & (np.nan_to_num(nc) >= min_n)
                with np.errstate(all="ignore"):
                    out[rows, j] = np.where(use_c, kc / nc, pu)
    return pd.DataFrame(out, columns=ev.columns)


def bootstrap_pvalue(frac_a_better, n_boot: int) -> np.ndarray:
    """Two-sided bootstrap p-value of a paired difference from the fraction of resamples
    in which A beats B: (2 min(k, B - k) + 1) / (B + 1), capped at 1."""
    f = np.asarray(frac_a_better, float)
    k = np.round(f * n_boot)
    return np.minimum(1.0, (2 * np.minimum(k, n_boot - k) + 1) / (n_boot + 1))


def benjamini_hochberg(pvalues, q: float = 0.05) -> np.ndarray:
    """Benjamini-Hochberg (1995) step-up: True where the hypothesis is rejected with the
    false discovery rate controlled at ``q``. NaN p-values are not tested (False) and do
    not count in the family size."""
    p = np.asarray(pvalues, float)
    ok = np.isfinite(p)
    out = np.zeros(p.shape, bool)
    m = int(ok.sum())
    if m == 0:
        return out
    idx = np.flatnonzero(ok)
    order = idx[np.argsort(p[idx], kind="stable")]
    below = p[order] <= q * np.arange(1, m + 1) / m
    if below.any():
        kmax = int(np.flatnonzero(below).max())
        out[order[: kmax + 1]] = True
    return out
