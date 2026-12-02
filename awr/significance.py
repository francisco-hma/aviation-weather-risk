"""Phase 7, block M4: the block bootstrap, the p-value and the minimum detectable effect, as fixed by plan v4,
section 8.2 (and 9.1 for the power check).

A new module: :func:`awr.verify.bootstrap_scores`, :func:`awr.verify.bootstrap_pvalue` and
:func:`awr.verify.benjamini_hochberg` are pinned by the closed phases and are not touched.  The weights are
drawn exactly as there (one multinomial matrix over the blocks, ``rng.multinomial(nb, 1/nb, size=B)``), so a
draw here and a draw there with the same blocks and seed resample the same blocks.

* **Blocks**: 7 days by initialisation date, anchored at 00 UTC of a fixed day (the block of a case is the
  integer number of days since the anchor, floor-divided by 7).  Common to every airport: ONE weight matrix
  is applied to all of them.  14 days is the mandatory sensitivity, same anchor.
* **Resamples**: 10 000, ``np.random.default_rng(20261201)``.
* **Fixed population**: the cases of a contrast and the airports of a mean are fixed on the full sample before
  the bootstrap; per-block sums of every per-case term are precomputed once, so a resample is a matrix product.
* **Undefined resample** (an airport without cases, a reference Brier of 0, one class for the AUC): counted as
  a tie, and the count is published.
* **p-value**: with n-, n+ and n0 the resamples with the statistic below, above and equal to 0 (ties and
  undefined resamples in n0), ``p = min(1, (2 min(n- + n0, n+ + n0) + 1) / (B + 1))``: ties count in BOTH
  tails.  ``p = 1`` when the contrast itself is not defined (cell n/r, arm missing, alternative not eligible).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd
from scipy.stats import norm

# --------------------------------------------------------------------------- fixed recipe (plan v4, 8.2)
N_BOOT = 10_000  # (†) resamples of every confirmatory contrast and of the development filter (6.2)
N_BOOT_SE = 2_000  # the one-standard-error rule of the choice of G (6.1)
SEED = 20261201  # (†) np.random.default_rng(SEED)
BLOCK_DAYS = 7
BLOCK_DAYS_SENSITIVITY = 14
TEST_ANCHOR = pd.Timestamp("2025-01-01", tz="UTC")  # the closed 2025+ test
VALIDATION_ANCHOR = pd.Timestamp("2023-01-01", tz="UTC")  # surface validation (2023-2024): G choice and filter
CI = 0.95  # published as "nominal, uncorrected"; never gives the verdict
PROSPECTIVE_BLOCKS = 46  # the prospective window: 46 calendar weeks (9.1)
POWER = 0.80  # (†, this module) power of the minimum detectable effect; the plan does not fix it


def recipe() -> dict:
    """The fixed recipe, as it goes to ``frozen_choices.json`` and is checked at the opening."""
    return {"n_boot": N_BOOT, "n_boot_se": N_BOOT_SE, "seed": SEED, "block_days": BLOCK_DAYS,
            "block_days_sensitivity": BLOCK_DAYS_SENSITIVITY, "test_anchor": TEST_ANCHOR.isoformat(),
            "validation_anchor": VALIDATION_ANCHOR.isoformat(), "ci": CI, "power": POWER,
            "prospective_blocks": PROSPECTIVE_BLOCKS}


# --------------------------------------------------------------------------- blocks and weights
def _utc(t) -> pd.DatetimeIndex:
    d = pd.DatetimeIndex(pd.to_datetime(t))
    return (d.tz_localize("UTC") if d.tz is None else d.tz_convert("UTC")).as_unit("ns")


def block_ids(init_time, anchor=TEST_ANCHOR, block_days: int = BLOCK_DAYS) -> np.ndarray:
    """Block of each case: floor(whole days since ``anchor`` / ``block_days``); cases before the anchor get
    negative blocks (floor division), so the anchoring is the same on both sides."""
    anchor = _utc([anchor])[0]
    days = (_utc(init_time) - anchor) // pd.Timedelta(days=1)
    return np.floor_divide(np.asarray(days, dtype=np.int64), int(block_days))


def weights(n_blocks: int, n_boot: int = N_BOOT, seed: int = SEED) -> np.ndarray:
    """``(n_boot, n_blocks)`` multinomial block weights: each row is one resample of the blocks with
    replacement.  The same draw as :func:`awr.verify.bootstrap_scores`."""
    rng = np.random.default_rng(seed)
    return rng.multinomial(n_blocks, np.full(n_blocks, 1.0 / n_blocks), size=n_boot).astype(float)


# --------------------------------------------------------------------------- p-value and summaries
@dataclass
class ContrastResult:
    """One contrast: point estimate on the full sample, bootstrap counts, p-value and nominal interval."""

    estimate: float = np.nan
    p: float = 1.0
    n_boot: int = 0
    n_neg: int = 0
    n_pos: int = 0
    n_zero: int = 0  # ties, undefined resamples included
    n_undefined: int = 0
    ci_lo: float = np.nan
    ci_hi: float = np.nan
    se: float = np.nan  # standard deviation of the defined draws
    block_days: int = BLOCK_DAYS
    defined: bool = True
    reason: str = ""
    n_cases: int = 0
    units: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


def pvalue_counts(n_neg: int, n_pos: int, n_zero: int) -> float:
    """``min(1, (2 min(n- + n0, n+ + n0) + 1) / (B + 1))``, with B = n- + n+ + n0: ties in both tails."""
    b = n_neg + n_pos + n_zero
    return float(min(1.0, (2 * min(n_neg + n_zero, n_pos + n_zero) + 1) / (b + 1)))


def summarize(draws, estimate: float, block_days: int = BLOCK_DAYS, ci: float = CI, **extra) -> ContrastResult:
    """Counts, p-value, nominal percentile interval and SD of the bootstrap draws of a statistic.  A NaN draw
    is an undefined resample and counts as a tie (n0)."""
    d = np.asarray(draws, float)
    ok = np.isfinite(d)
    n_undef = int((~ok).sum())
    n_neg, n_pos = int((d[ok] < 0).sum()), int((d[ok] > 0).sum())
    n_zero = int((d[ok] == 0).sum()) + n_undef
    lo_q, hi_q = (1 - ci) / 2, 1 - (1 - ci) / 2
    dd = d[ok]
    p = pvalue_counts(n_neg, n_pos, n_zero) if np.isfinite(estimate) else 1.0  # not defined -> p = 1
    return ContrastResult(
        estimate=float(estimate), p=p, n_boot=int(d.size), n_neg=n_neg,
        n_pos=n_pos, n_zero=n_zero, n_undefined=n_undef,
        ci_lo=float(np.quantile(dd, lo_q)) if dd.size else np.nan,
        ci_hi=float(np.quantile(dd, hi_q)) if dd.size else np.nan,
        se=float(dd.std(ddof=1)) if dd.size > 1 else np.nan, block_days=block_days,
        defined=bool(np.isfinite(estimate)), **extra)


def undefined(reason: str, block_days: int = BLOCK_DAYS) -> ContrastResult:
    """A contrast that is not defined (cell n/r, arm missing, alternative not eligible): p = 1."""
    return ContrastResult(p=1.0, defined=False, reason=reason, block_days=block_days)


# --------------------------------------------------------------------------- the bootstrap
class BlockBootstrap:
    """Common block bootstrap over one fixed population of cases.

    ``init_time`` (one per case) fixes the blocks; every airport of every contrast built from this object is
    resampled with the SAME weight matrix.  Per-case terms are reduced once to per-block sums (precomputed),
    and every resampled mean is ``(W @ sums) / (W @ counts)``."""

    def __init__(self, init_time, anchor=TEST_ANCHOR, block_days: int = BLOCK_DAYS, n_boot: int = N_BOOT,
                 seed: int = SEED):
        self.block_days, self.n_boot, self.seed = int(block_days), int(n_boot), int(seed)
        b = block_ids(init_time, anchor, block_days)
        self.uniq, self.inv = np.unique(b, return_inverse=True)
        self.nb = len(self.uniq)
        self.n = len(b)
        self.W = weights(self.nb, n_boot, seed) if self.nb else np.zeros((n_boot, 0))

    # -- precomputed sums
    def sums(self, x, mask=None) -> np.ndarray:
        """Per-block sums of a per-case term (``mask``: the cases of the contrast)."""
        x = np.asarray(x, float)
        w = x if mask is None else np.where(mask, x, 0.0)
        return np.bincount(self.inv, weights=w, minlength=self.nb)

    def counts(self, mask=None) -> np.ndarray:
        return self.sums(np.ones(self.n), mask)

    def resample(self, s: np.ndarray) -> np.ndarray:
        return self.W @ s

    def _ratio(self, num: np.ndarray, den: np.ndarray) -> np.ndarray:
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(den > 0, num / np.where(den > 0, den, 1.0), np.nan)

    # -- statistics
    def mean_diff(self, a, b, mask=None, **extra) -> ContrastResult:
        """Paired difference of the mean of two per-case scores, mean(a) - mean(b), on the cases of ``mask``
        (for Brier terms, negative favours ``a``).  The difference is summed per case before the blocks, so
        two identical arms give exactly 0 in every resample."""
        mask = np.ones(self.n, bool) if mask is None else np.asarray(mask, bool)
        a, b = np.asarray(a, float), np.asarray(b, float)
        if not mask.any():
            return undefined("no cases", self.block_days)
        sd, sn = self.sums(a - b, mask), self.counts(mask)
        draws = self._ratio(self.resample(sd), self.resample(sn))
        est = float(sd.sum() / sn.sum())
        return summarize(draws, est, self.block_days, n_cases=int(mask.sum()), **extra)

    def brier_diff(self, p_model, p_comp, o, mask=None, **extra) -> ContrastResult:
        """Per-airport contrast: Brier(model) - Brier(comparator) on the same cases; negative is favourable."""
        o = np.asarray(o, float)
        return self.mean_diff((np.asarray(p_model, float) - o) ** 2, (np.asarray(p_comp, float) - o) ** 2,
                              mask, **extra)

    def _unit_sums(self, terms: Mapping[str, np.ndarray], unit_mask: np.ndarray) -> dict[str, np.ndarray]:
        out = {k: self.sums(v, unit_mask) for k, v in terms.items()}
        out["_n"] = self.counts(unit_mask)
        return out

    def mean_bss(self, units: Mapping[str, np.ndarray], o, p_model, p_ref, **extra) -> ContrastResult:
        """Mean over the (fixed) airports of BSS(model vs ref) = 1 - BS_model / BS_ref (transfer: A0 vs C).
        ``units`` maps each airport to its boolean case mask.  A resample where an airport has no case or
        BS_ref = 0 is undefined (a tie).  Positive is favourable."""
        return self._mean_over_units(units, o, {"m": p_model, "r": p_ref},
                                     lambda s: 1.0 - s["m"] / s["r"], **extra)

    def mean_dbss(self, units: Mapping[str, np.ndarray], o, p_model, p_base, p_ref, **extra) -> ContrastResult:
        """Mean over the airports of BSS(model) - BSS(base), both vs ``p_ref`` (improvement: B - A0, vs C),
        i.e. (BS_base - BS_model) / BS_ref.  Positive is favourable."""
        return self._mean_over_units(units, o, {"m": p_model, "b": p_base, "r": p_ref},
                                     lambda s: (s["b"] - s["m"]) / s["r"], **extra)

    def _mean_over_units(self, units, o, probs, fn, **extra) -> ContrastResult:
        o = np.asarray(o, float)
        names = [u for u, m in units.items() if np.asarray(m, bool).any()]
        if not names or len(names) != len(units):
            return undefined("an airport of the mean has no cases", self.block_days)
        sq = {k: (np.asarray(p, float) - o) ** 2 for k, p in probs.items()}
        draws = np.zeros(self.n_boot)
        point = []
        for u in names:
            m = np.asarray(units[u], bool)
            s = self._unit_sums(sq, m)
            n_rs = self.resample(s["_n"])
            ok = n_rs > 0
            rs = {k: self._ratio(self.resample(v), n_rs) for k, v in s.items() if k != "_n"}
            full = {k: v.sum() / s["_n"].sum() for k, v in s.items() if k != "_n"}
            with np.errstate(invalid="ignore", divide="ignore"):
                val = np.where(ok & (rs["r"] > 0), fn(rs), np.nan)
            draws += val
            point.append(fn(full) if full["r"] > 0 else np.nan)
        draws /= len(names)
        est = float(np.mean(point))
        n_cases = int(np.any([np.asarray(units[u], bool) for u in names], axis=0).sum())
        return summarize(draws, est, self.block_days, n_cases=n_cases, units=names, **extra)

    def generic(self, stat, *arrays, mask=None, **extra) -> ContrastResult:
        """Any statistic ``stat(case_weights, *arrays)`` (e.g. a weighted AUC difference) on the resampled
        case weights; NaN means undefined.  Slower (one call per resample): for the altitude contrasts."""
        mask = np.ones(self.n, bool) if mask is None else np.asarray(mask, bool)
        arrs = [np.asarray(a)[mask] for a in arrays]
        inv = self.inv[mask]
        est = float(stat(np.ones(inv.size), *arrs))
        draws = np.array([stat(self.W[i, inv], *arrs) for i in range(self.n_boot)], float)
        return summarize(draws, est, self.block_days, n_cases=int(mask.sum()), **extra)


def weighted_auc(w, p, o) -> float:
    """ROC area with case weights (Mann-Whitney, ties 1/2); NaN with one class.  ``w = 1`` gives
    :func:`awr.verify.roc_auc`."""
    w, p, o = np.asarray(w, float), np.asarray(p, float), np.asarray(o, float).astype(bool)
    wp, wn = w * o, w * ~o
    tp, tn = wp.sum(), wn.sum()
    if tp <= 0 or tn <= 0:
        return np.nan
    uniq, g = np.unique(p, return_inverse=True)
    pos = np.bincount(g, weights=wp, minlength=uniq.size)
    neg = np.bincount(g, weights=wn, minlength=uniq.size)
    below = np.concatenate([[0.0], np.cumsum(neg)[:-1]])
    return float((pos * (below + 0.5 * neg)).sum() / (tp * tn))


def auc_diff(w, p_model, p_comp, o) -> float:
    """AUC(model) - AUC(comparator) with case weights; positive is favourable."""
    return weighted_auc(w, p_model, o) - weighted_auc(w, p_comp, o)


# --------------------------------------------------------------------------- reading and sensitivity
def favourable(estimate: float, sign: str) -> bool:
    """``sign`` = "negative" (Brier differences) or "positive" (BSS, AUC)."""
    if sign not in ("negative", "positive"):
        raise ValueError(sign)
    return bool(estimate < 0) if sign == "negative" else bool(estimate > 0)


def verdict(rejected: bool, estimate: float, sign: str, reportable: bool = True) -> str:
    """Plan 8.2: "demostrado" (corrected p <= 0.05, estimate on the good side), "peor" (on the bad side),
    otherwise "no demostrado"; "n/r" for a cell below the minimum sample."""
    if not reportable:
        return "n/r"
    if rejected and np.isfinite(estimate) and estimate != 0:
        return "demostrado" if favourable(estimate, sign) else "peor"
    return "no demostrado"


def block_sensitivity_note(verdict_7: str, verdict_14: str) -> str:
    """The seal follows the 7-day block; a different verdict with 14 days only adds the note."""
    return "" if verdict_7 == verdict_14 else "sensible a la longitud de bloque"


# --------------------------------------------------------------------------- minimum detectable effect
def minimum_detectable_effect(se_validation: float, n_blocks_validation: int, n_blocks: int = PROSPECTIVE_BLOCKS,
                              family_size: int = 1, alpha: float = 0.05, power: float = POWER) -> dict:
    """Minimum detectable effect of a paired contrast with ``n_blocks`` 7-day blocks (plan 9.1, "Potencia").

    Recipe (this module, (†)): the bootstrap SE of the statistic on the validation data (the same 8.2 recipe,
    anchor 2023-01-01) is scaled to the target number of blocks, ``SE_n = SE_val * sqrt(nb_val / n)`` (block
    means are independent by construction), and ``MDE = (z_{1 - a/2} + z_power) * SE_n`` with ``a`` the most
    stringent Holm step of the family, ``alpha / m``.  The MDE is on the scale of the statistic (Brier
    difference, mean BSS difference or AUC difference) and is non-negative."""
    if not (np.isfinite(se_validation) and n_blocks_validation > 0 and n_blocks > 0):
        return {"mde": np.nan, "se_target": np.nan, "alpha_step": np.nan, "z": np.nan}
    a = alpha / max(int(family_size), 1)
    se_n = float(se_validation) * np.sqrt(n_blocks_validation / n_blocks)
    z = float(norm.ppf(1 - a / 2) + norm.ppf(power))
    return {"mde": float(z * se_n), "se_target": se_n, "alpha_step": a, "z": z, "n_blocks": int(n_blocks),
            "n_blocks_validation": int(n_blocks_validation), "power": power}


def power_label(mde: float, selection_gain: float, sign: str) -> str:
    """"sin potencia" when the MDE exceeds the gain seen in selection (in the favourable direction; a gain on
    the wrong side has no power by definition), else "con potencia"."""
    gain = -selection_gain if sign == "negative" else selection_gain
    if not np.isfinite(mde) or not np.isfinite(gain) or gain <= 0 or mde > gain:
        return "sin potencia"
    return "con potencia"


def mde_for_contrast(boot: BlockBootstrap, result: ContrastResult, selection_gain: float, sign: str,
                     n_blocks: int = PROSPECTIVE_BLOCKS, family_size: int = 1) -> dict:
    """MDE of a contrast computed on validation data with ``boot`` (anchor 2023-01-01), and its label."""
    out = minimum_detectable_effect(result.se, boot.nb, n_blocks, family_size)
    out.update(selection_gain=float(selection_gain), label=power_label(out["mde"], selection_gain, sign))
    return out


def results_frame(results: Mapping[str, ContrastResult] | Sequence[tuple[str, ContrastResult]]) -> pd.DataFrame:
    items = results.items() if isinstance(results, Mapping) else results
    rows = []
    for k, r in items:
        d = r.as_dict()
        d["units"] = ",".join(d["units"])
        rows.append({"contrast_id": k, **d})
    return pd.DataFrame(rows)
