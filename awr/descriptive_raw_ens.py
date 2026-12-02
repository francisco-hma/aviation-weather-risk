"""Descriptive post-test comparison of the model the panel shows against the RAW ensemble (no post-processing).

The raw reference of wind is the fraction of the pooled IFS ENS + GEFS members (82 at most) that meet the event, with no speed
correction: ``p_A0_nocorr`` of ``results/phase7/test/test_predictions.parquet`` (83 distinct values: k / 82).  The quantity is

    pct_less_error = 100 * (1 - Brier(arm) / Brier(raw))

on the cases where the arm, the raw fraction and the observed label all exist (paired), with the 95 % interval of a block
bootstrap (blocks of 7 days by initialisation date, 10 000 resamples, seed 20261201: ``awr.significance``).  Positive = less error
than the raw ensemble; negative = more error.  Descriptive, after the opening of the 2025+ test: it is not a contrast of the plan and
no verdict is drawn from it.  Only the calculation lives here (no I/O).
"""
from __future__ import annotations

import numpy as np

from awr import significance as sg

LABEL = {"en": "descriptive, post-test (not a contrast of the plan)", "es": "descriptivo, post-test (no es un contraste del plan)"}
MIN_EVENTS = 20  # fewer events than this: the figure is given but flagged ``low_events``


def brier(p, o) -> float:
    return float(np.mean((np.asarray(p, float) - np.asarray(o, float)) ** 2))


def pct_less_error(init_time, o, p_raw, arms: dict) -> dict:
    """``{arm: {pct_less_error, ci, brier_arm, brier_raw, n_cases, n_events, n_blocks}}`` on the common cases of ``o``, ``p_raw`` and
    every arm (no NaN is allowed in any input: the caller filters).  ``ci`` is ``[lo, hi]`` of the 95 % interval, ``None`` if undefined."""
    o, p_raw = np.asarray(o, float), np.asarray(p_raw, float)
    boot = sg.BlockBootstrap(init_time)
    sn = boot.counts()
    s_raw = boot.sums((p_raw - o) ** 2)
    bs_raw = float(s_raw.sum() / sn.sum())
    out = {}
    for arm, p in arms.items():
        p = np.asarray(p, float)
        s_arm = boot.sums((p - o) ** 2)
        bs_arm = float(s_arm.sum() / sn.sum())
        est = 100.0 * (1.0 - bs_arm / bs_raw) if bs_raw > 0 else None
        ci = None
        if bs_raw > 0 and boot.nb:
            num, den = boot.resample(s_arm), boot.resample(s_raw)
            with np.errstate(invalid="ignore", divide="ignore"):
                draws = 100.0 * (1.0 - np.where(den > 0, num / np.where(den > 0, den, 1.0), np.nan))
            draws = draws[np.isfinite(draws)]
            if len(draws):
                ci = [float(np.percentile(draws, 100 * (1 - sg.CI) / 2)), float(np.percentile(draws, 100 * (1 + sg.CI) / 2))]
        out[arm] = {"pct_less_error": est, "ci": ci, "brier_arm": bs_arm, "brier_raw": bs_raw, "n_cases": int(len(o)),
                    "n_events": int(np.nansum(o)), "n_blocks": int(boot.nb), "low_events": bool(np.nansum(o) < MIN_EVENTS)}
    return out
