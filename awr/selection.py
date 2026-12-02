"""Phase 7, block M4: selection logic of the surface path (plan v4, section 6) and what is served per airport
(section 8.5).  Pure functions over prediction tables; the real predictions come from M3.

* :func:`choose_global` -- the global method G: the SIMPLEST candidate whose paired Brier loss (mean over
  airports of each airport's mean Brier, every airport weighs the same) is within one standard error of the
  best, on the 2023 + 2024 cases where every candidate has a prediction.  The SE is the SD of the paired
  difference in the 8.2 bootstrap with 2 000 resamples and blocks anchored at 2023-01-01.
* :func:`fit_recalibration` / :func:`rolling_recalibration` -- option L: logit p = a + b logit p_G (2
  parameters, no penalty), p_G clipped to [1e-5, 1 - 1e-5] before the logit, fitted only on predictions G did
  not see (validation 2023 <- 2022; 2024 <- 2022-2023; test <- 2022-2024).  Degenerate (fewer than 5 cases of a
  class, no convergence, slope not finite or <= 0) -> G is used and L enters with p = 1.
* :func:`s_eligible` -- option S: >= 50 distinct cases per class and >= 20 weeks with event in its training.
* :func:`site_filter` -- an airport leaves G only with a favourable delta-Brier on its 2023-2024 cases AND a
  p-value passing BH (q = 0.05) in the fixed family (20 wind, 18 fog); L wins over S when both pass.
* :func:`serve_decision` -- B is served only if B - C and B - A0 are "demostrado" and the skill of B exceeds
  that of A0 by the deployment margin (0.01 of BSS; 0.02 of AUC in altitude).  Otherwise A0.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

from awr import contrasts as ct
from awr import significance as sg
from awr.fog_models import P_CLIP

TIE = 1e-12  # loss ties (6.1)
L_MIN_CLASS = 5  # fewer events or non-events in the L training -> degenerate
S_MIN_CASES = 50  # distinct cases per class in the S training
S_MIN_WEEKS = 20  # weeks with event in the S training
SERVE_MARGIN_BSS = 0.01  # deployment margin of B over A0 (8.5 / 9.1)
SERVE_MARGIN_AUC = 0.02  # altitude (9.1)


# --------------------------------------------------------------------------- the paired loss and G
def common_cases(frame: pd.DataFrame, candidates: Sequence[str]) -> tuple[pd.DataFrame, dict[str, int]]:
    """Only the cases where every candidate has a prediction; and how many cases each candidate loses (cases
    where IT has a prediction but some other does not -- published with the choice)."""
    have = frame[list(candidates)].notna()
    keep = have.all(axis=1)
    lost = {c: int((have[c] & ~keep).sum()) for c in candidates}
    return frame.loc[keep].reset_index(drop=True), lost


def paired_loss(frame: pd.DataFrame, candidates: Sequence[str], icao: str = "icao", o: str = "o") -> pd.Series:
    """Mean over airports of each airport's mean Brier, per candidate (every airport weighs the same)."""
    sq = frame[list(candidates)].sub(frame[o].astype(float), axis=0) ** 2
    return sq.groupby(frame[icao].to_numpy()).mean().mean(axis=0)


def _loss_draws(boot: sg.BlockBootstrap, frame: pd.DataFrame, candidates, icao: str, o: str):
    """Bootstrap draws of the paired loss of each candidate, with one common weight matrix; NaN where an
    airport has no case in the resample (undefined)."""
    y = frame[o].to_numpy(float)
    sites = sorted(frame[icao].unique())
    draws = {c: np.zeros(boot.n_boot) for c in candidates}
    for s in sites:
        m = (frame[icao] == s).to_numpy()
        n_rs = boot.resample(boot.counts(m))
        for c in candidates:
            sq = (frame[c].to_numpy(float) - y) ** 2
            draws[c] += boot._ratio(boot.resample(boot.sums(sq, m)), n_rs)
    return {c: d / len(sites) for c, d in draws.items()}


def choose_global(frame: pd.DataFrame, candidates: Sequence[str], icao: str = "icao", o: str = "o",
                  init: str = "init_time", anchor=sg.VALIDATION_ANCHOR, n_boot: int = sg.N_BOOT_SE,
                  seed: int = sg.SEED, block_days: int = sg.BLOCK_DAYS) -> dict:
    """The one-standard-error rule (6.1).  ``candidates`` is the total order of simplicity (V1 < ... < V8;
    N1 < ... < N7) and names the probability columns of ``frame`` (2023 + 2024 validation cases)."""
    cands = list(candidates)
    df, lost = common_cases(frame, cands)
    if df.empty:
        raise ValueError("no case where every candidate has a prediction")
    loss = paired_loss(df, cands, icao, o)
    best = next(c for c in cands if loss[c] <= loss.min() + TIE)  # ties -> the simplest
    boot = sg.BlockBootstrap(df[init], anchor, block_days, n_boot, seed)
    draws = _loss_draws(boot, df, cands, icao, o)
    rows, chosen = [], None
    for c in cands:
        dd = draws[c] - draws[best]
        ok = np.isfinite(dd)
        se = float(dd[ok].std(ddof=1)) if ok.sum() > 1 else np.nan
        diff = float(loss[c] - loss[best])
        within = diff <= TIE or (np.isfinite(se) and diff <= se)
        if chosen is None and within:
            chosen = c
        rows.append({"candidate": c, "loss": float(loss[c]), "diff_vs_best": diff, "se": se,
                     "within_1se": bool(within), "n_undefined": int((~ok).sum()), "cases_lost": lost[c]})
    return {"chosen": chosen, "best": best, "table": pd.DataFrame(rows), "n_cases": len(df),
            "n_airports": int(df[icao].nunique()), "n_blocks": boot.nb, "n_boot": n_boot, "seed": seed}


# --------------------------------------------------------------------------- option L
def _logit(p) -> np.ndarray:
    p = np.clip(np.asarray(p, float), P_CLIP, 1 - P_CLIP)
    return np.log(p) - np.log1p(-p)


def _expit(z) -> np.ndarray:
    return 0.5 * (1.0 + np.tanh(0.5 * np.asarray(z, float)))


@dataclass(frozen=True)
class Recalibration:
    a: float = np.nan
    b: float = np.nan
    ok: bool = False
    reason: str = ""
    n_pos: int = 0
    n_neg: int = 0

    def predict(self, p_g) -> np.ndarray:
        """L where the fit is usable; otherwise G itself (degenerate -> G)."""
        if not self.ok:
            return np.asarray(p_g, float).copy()
        return _expit(self.a + self.b * _logit(p_g))


def fit_recalibration(p_g, o, max_iter: int = 100, tol: float = 1e-10) -> Recalibration:
    """Unpenalised logistic fit of ``o`` on ``logit(clip(p_g))`` by Newton-Raphson."""
    x, y = _logit(p_g), np.asarray(o, float)
    n_pos, n_neg = int((y == 1).sum()), int((y == 0).sum())
    if n_pos < L_MIN_CLASS or n_neg < L_MIN_CLASS:
        return Recalibration(reason=f"fewer than {L_MIN_CLASS} cases of a class", n_pos=n_pos, n_neg=n_neg)
    X = np.column_stack([np.ones_like(x), x])
    beta = np.zeros(2)
    converged = False
    for _ in range(max_iter):
        mu = _expit(X @ beta)
        w = mu * (1 - mu)
        H = X.T @ (X * w[:, None])
        g = X.T @ (y - mu)
        try:
            step = np.linalg.solve(H, g)
        except np.linalg.LinAlgError:
            break
        beta = beta + step
        if not np.all(np.isfinite(beta)):
            break
        if np.max(np.abs(step)) < tol * (1 + np.max(np.abs(beta))):
            converged = True
            break
    a, b = float(beta[0]), float(beta[1])
    if not converged:
        return Recalibration(a, b, False, "did not converge", n_pos, n_neg)
    if not np.isfinite(b) or b <= 0:
        return Recalibration(a, b, False, "slope not finite or <= 0", n_pos, n_neg)
    return Recalibration(a, b, True, "", n_pos, n_neg)


def rolling_recalibration(g: pd.DataFrame, p: str = "p_G", o: str = "o", year: str = "year",
                          origins: Sequence[int] = (2023, 2024)) -> dict:
    """Option L of ONE airport with G's out-of-sample predictions of 2022-2024 (column ``year``): each
    validation year is predicted by a fit on the years before it (2023 <- 2022; 2024 <- 2022-2023) and the
    final fit uses 2022-2024.  ``eligible`` only if every fit is usable.  Returns the validation predictions
    (``p_L`` aligned with ``g``, NaN outside the validation years) and the fits."""
    fits, out = {}, pd.Series(np.nan, index=g.index)
    for y in origins:
        tr = g[g[year] < y]
        f = fit_recalibration(tr[p], tr[o])
        fits[y] = f
        te = g[year] == y
        out[te] = f.predict(g.loc[te, p])
    final = fit_recalibration(g.loc[g[year] <= max(origins), p], g.loc[g[year] <= max(origins), o])
    fits["final"] = final
    eligible = all(f.ok for f in fits.values())
    return {"p_L": out, "fits": fits, "eligible": eligible,
            "reason": "; ".join(f"{k}: {f.reason}" for k, f in fits.items() if not f.ok)}


# --------------------------------------------------------------------------- option S
def s_eligible(o, case_key, week_time) -> dict:
    """Option S in one origin: >= 50 DISTINCT cases with event and >= 50 without (by ``case_key``), and >= 20
    calendar weeks (Monday-Sunday, of ``week_time``) with an event."""
    o = np.asarray(o, float)
    key = pd.Series(np.asarray(case_key))
    pos, neg = key[o == 1].nunique(), key[o == 0].nunique()
    t = pd.DatetimeIndex(pd.to_datetime(week_time))
    t = t.tz_convert("UTC").tz_localize(None) if t.tz is not None else t
    weeks = pd.Series(t.to_period("W-SUN"))[o == 1].nunique()
    ok = pos >= S_MIN_CASES and neg >= S_MIN_CASES and weeks >= S_MIN_WEEKS
    return {"eligible": bool(ok), "n_pos": int(pos), "n_neg": int(neg), "weeks_with_event": int(weeks)}


# --------------------------------------------------------------------------- the G / L / S filter
def site_filter(frame: pd.DataFrame, hazard: str, eligible: Mapping[tuple[str, str], bool],
                icao: str = "icao", o: str = "o", init: str = "init_time", p_g: str = "p_G",
                alt_cols: Mapping[str, str] | None = None, n_boot: int = sg.N_BOOT, seed: int = sg.SEED,
                anchor=sg.VALIDATION_ANCHOR, inventory: dict | None = None) -> dict:
    """The development filter of 6.2 on the 2023 + 2024 validation cases of every airport of ``hazard``.

    ``eligible[(icao, "L"|"S")]`` says whether the alternative is eligible (L: non-degenerate fits; S: the
    training minimums in every origin); a missing key is not eligible.  Every airport x {L, S} of the fixed
    family gets a p-value (p = 1 when not eligible or without cases), then BH at q = 0.05 with the family
    size 20 (wind) or 18 (fog).  One common weight matrix (10 000 resamples, anchor 2023-01-01)."""
    alt_cols = dict(alt_cols or {"L": "p_L", "S": "p_S"})
    airports = ct.HAZARD_AIRPORTS[hazard]
    boot = sg.BlockBootstrap(frame[init], anchor, sg.BLOCK_DAYS, n_boot, seed)
    y = frame[o].to_numpy(float)
    pv, rows = {}, []
    for a in airports:
        for alt in ("L", "S"):
            cid = f"filter.{hazard}.{a}.{alt}"
            col = alt_cols[alt]
            m = (frame[icao] == a).to_numpy()
            ok = bool(eligible.get((a, alt), False)) and col in frame
            if ok:
                m = m & frame[col].notna().to_numpy() & frame[p_g].notna().to_numpy()
            if not ok or not m.any():
                r = sg.undefined("not eligible" if not ok else "no cases")
            else:
                r = boot.brier_diff(frame[col].to_numpy(float), frame[p_g].to_numpy(float), y, m)
            pv[cid] = r.p
            rows.append({"contrast_id": cid, "icao": a, "alt": alt, "eligible": ok, "dbrier": r.estimate,
                         "p_raw": r.p, "n_cases": r.n_cases, "n_undefined": r.n_undefined})
    corr = ct.apply_corrections(pv, families=[f"filter_{hazard}"], inventory=inventory)
    tab = pd.DataFrame(rows).merge(corr[["contrast_id", "p_adj", "rejected"]], on="contrast_id")
    tab["favourable"] = tab["dbrier"] < 0
    tab["passes"] = tab["eligible"] & tab["favourable"] & tab["rejected"]
    option = {}
    for a in airports:
        t = tab[tab["icao"] == a].set_index("alt")["passes"]
        option[a] = "L" if t.get("L", False) else ("S" if t.get("S", False) else "G")
    return {"option": option, "table": tab, "n_blocks": boot.nb, "n_boot": n_boot, "seed": seed}


# --------------------------------------------------------------------------- what is served (8.5)
def serve_decision(verdict_b_c: str, verdict_b_a0: str, skill_b: float, skill_a0: float,
                   margin: float = SERVE_MARGIN_BSS) -> dict:
    """B is served only if (1) B - C is "demostrado", (2) B - A0 is "demostrado" and (3) the point skill of B
    minus that of A0 is >= ``margin`` (BSS 0.01; AUC 0.02 in altitude).  Otherwise A0 is served and B is
    shown as a candidate.  ``skill_*`` are point estimates (BSS vs C, or AUC)."""
    gap = float(skill_b - skill_a0) if np.isfinite(skill_b) and np.isfinite(skill_a0) else np.nan
    reasons = []
    if verdict_b_c != "demostrado":
        reasons.append(f"B - C: {verdict_b_c}")
    if verdict_b_a0 != "demostrado":
        reasons.append(f"B - A0: {verdict_b_a0}")
    if not (np.isfinite(gap) and gap >= margin - 1e-12):
        reasons.append(f"skill gap {gap:.4f} < margin {margin}")
    served = "B" if not reasons else "A0"
    return {"served": served, "candidate": None if served == "B" else "B", "skill_gap": gap,
            "margin": margin, "reasons": reasons}
