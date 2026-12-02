"""Descriptive post-test performance of the model the panel SHOWS in each cell: reliability and skill by lead window.

Only the calculation lives here (no I/O).  Descriptive, after the opening of the 2025+ test: not a contrast of the plan, no verdict.

* **Reliability:** ``BINS`` = 10 equal probability bins [0, 0.1), ..., [0.9, 1] (1.0 goes in the last one); per bin the count, the mean
  forecast, the observed frequency and its 95 % Wilson interval.
* **Skill by lead window** (wind: 9-24, 27-48 and 51-72 h): ``BSS = 1 - Brier(arm) / Brier(reference)`` against the climatology C and,
  in wind, against the raw ensemble (``p_A0_nocorr``, fraction of the 82 pooled IFS ENS + GEFS members, no correction); 95 % interval of the
  block bootstrap of ``awr.significance`` (blocks of 7 days by initialisation date, 10 000 resamples, seed 20261201), nominal and
  uncorrected.  The arm C against C is 0 by construction.
"""
from __future__ import annotations

import numpy as np

from awr import significance as sg

BINS = tuple(round(0.1 * i, 1) for i in range(11))
WINDOWS = {"9-24": (9, 24), "27-48": (27, 48), "51-72": (51, 72)}  # inclusive lead hours of the wind runs (every 3 h)
Z95 = 1.959963984540054
MIN_EVENTS = 20


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float] | None:
    """95 % Wilson score interval of a proportion ``k / n``; ``None`` without cases."""
    if n <= 0:
        return None
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, float(centre - half)), min(1.0, float(centre + half))


def reliability(p, o) -> list[dict]:
    """The ten bins of ``p`` against the observed ``o`` (no NaN allowed): ``lo``, ``hi``, ``n``, ``mean_p``, ``obs_freq``, ``ci`` (Wilson)."""
    p, o = np.asarray(p, float), np.asarray(o, float)
    idx = np.minimum((p * 10).astype(int), 9)
    out = []
    for b in range(10):
        m = idx == b
        n = int(m.sum())
        k = int(o[m].sum()) if n else 0
        ci = wilson(k, n)
        out.append({"lo": BINS[b], "hi": BINS[b + 1], "n": n, "mean_p": float(p[m].mean()) if n else None,
                    "obs_freq": k / n if n else None, "ci": None if ci is None else [ci[0], ci[1]]})
    return out


def _bss(boot: sg.BlockBootstrap, s_arm, s_ref, sn) -> dict:
    ref = float(s_ref.sum() / sn.sum())
    arm = float(s_arm.sum() / sn.sum())
    if not ref > 0:
        return {"est": None, "ci": None, "brier_arm": arm, "brier_ref": ref}
    est = 1.0 - arm / ref
    num, den = boot.resample(s_arm), boot.resample(s_ref)
    with np.errstate(invalid="ignore", divide="ignore"):
        draws = 1.0 - np.where(den > 0, num / np.where(den > 0, den, 1.0), np.nan)
    draws = draws[np.isfinite(draws)]
    ci = [float(np.percentile(draws, 100 * (1 - sg.CI) / 2)), float(np.percentile(draws, 100 * (1 + sg.CI) / 2))] if len(draws) else None
    return {"est": float(est), "ci": ci, "brier_arm": arm, "brier_ref": ref}


def skill(init_time, o, p_arm, p_c, p_raw=None) -> dict:
    """BSS of the arm against C (and against the raw ensemble if ``p_raw`` is given) on the common cases, with the block bootstrap."""
    o, p_arm, p_c = (np.asarray(x, float) for x in (o, p_arm, p_c))
    boot = sg.BlockBootstrap(init_time)
    sn = boot.counts()
    s_arm = boot.sums((p_arm - o) ** 2)
    out = {"n_cases": int(len(o)), "n_events": int(np.nansum(o)), "n_blocks": int(boot.nb), "low_events": bool(np.nansum(o) < MIN_EVENTS),
           "vs_c": _bss(boot, s_arm, boot.sums((p_c - o) ** 2), sn), "vs_raw": None}
    if p_raw is not None:
        out["vs_raw"] = _bss(boot, s_arm, boot.sums((np.asarray(p_raw, float) - o) ** 2), sn)
    return out
