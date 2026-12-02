"""Amendment E-6 (plan v4, section 20): descriptive evaluation of the frozen surface B at LEMD and LEMG.

Only the calculation and the decision rule live here (no I/O), so the rule is fixed in one place:

* the paired Brier difference (B - current model) on the common cases, with the 95 % interval of a block
  bootstrap (blocks of 7 days by initialisation date, 10 000 resamples, seed 20261201: ``awr.significance``);
* the Brier skill score of B against the frozen climatology C on the same cases;
* **rule**: the panel shows B by default in a cell only if the 95 % interval of the difference lies entirely
  below 0 AND the BSS of B against C is above 0.  Otherwise everything stays as it is.  Nothing else is compared.
"""
from __future__ import annotations

import numpy as np

from awr import significance as sg

LABEL = "fuera de muestra para el modelo, no ciego (etiquetas vistas en las fases 2/3)"
B_DEFAULT = "B por defecto"
UNCHANGED = "todo sigue igual"
NOT_EVALUABLE = "no evaluable (todo sigue igual)"


def decide(ci_hi: float, bss_vs_c: float) -> str:
    """The E-6 rule.  NaN anywhere means the rule is not met."""
    ok = bool(np.isfinite(ci_hi) and np.isfinite(bss_vs_c) and ci_hi < 0.0 and bss_vs_c > 0.0)
    return B_DEFAULT if ok else UNCHANGED


def brier(p, o) -> float:
    return float(np.mean((np.asarray(p, float) - np.asarray(o, float)) ** 2))


def evaluate_cell(init_time, o, p_b, p_current, p_c) -> dict:
    """One cell on its common cases (no NaN allowed in any input): the E-6 statistics and the decision."""
    o, p_b, p_cur, p_c = (np.asarray(x, float) for x in (o, p_b, p_current, p_c))
    boot = sg.BlockBootstrap(init_time)  # anchor, 7-day blocks, 10 000 resamples and seed of the plan
    d = boot.brier_diff(p_b, p_cur, o)
    s = boot.mean_bss({"all": np.ones(len(o), bool)}, o, p_b, p_c)
    bs_b, bs_cur, bs_c = brier(p_b, o), brier(p_cur, o), brier(p_c, o)
    bss = 1.0 - bs_b / bs_c if bs_c > 0 else float("nan")
    return {
        "n_cases": int(len(o)), "n_events": int(np.nansum(o)), "n_blocks": int(boot.nb),
        "brier_B": bs_b, "brier_current": bs_cur, "brier_C": bs_c,
        "dbrier_B_minus_current": float(d.estimate), "dbrier_ci_lo": float(d.ci_lo), "dbrier_ci_hi": float(d.ci_hi),
        "bss_B_vs_C": bss, "bss_ci_lo": float(s.ci_lo), "bss_ci_hi": float(s.ci_hi),
        "n_boot": int(d.n_boot), "decision": decide(d.ci_hi, bss),
    }
