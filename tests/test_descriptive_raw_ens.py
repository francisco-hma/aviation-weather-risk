"""The statistic of the descriptive comparison against the raw ensemble (``awr.descriptive_raw_ens``), on hand and synthetic cases."""
import numpy as np
import pandas as pd
import pytest

from awr import descriptive_raw_ens as dre


def _cases(n=4000, seed=3):
    rng = np.random.default_rng(seed)
    init = pd.Timestamp("2025-01-01", tz="UTC") + pd.to_timedelta(rng.integers(0, 600, n), unit="D")
    p_true = rng.beta(1, 8, n)
    o = (rng.random(n) < p_true).astype(float)
    return init, o, p_true


def test_hand_values_without_noise():
    init = pd.Timestamp("2025-01-01", tz="UTC") + pd.to_timedelta(np.arange(8) * 7, unit="D")
    o = np.array([1, 0, 0, 0, 1, 0, 0, 0], float)
    raw = np.full(8, 0.5)  # Brier 0.25
    arm = np.full(8, 0.25)  # Brier (0.5625*2 + 0.0625*6)/8 = 0.1875
    r = dre.pct_less_error(init, o, raw, {"X": arm, "same": raw})["X"]
    assert r["pct_less_error"] == pytest.approx(100 * (1 - 0.1875 / 0.25))
    assert r["n_cases"] == 8 and r["n_events"] == 2 and r["n_blocks"] == 8 and r["low_events"] is True
    assert dre.pct_less_error(init, o, raw, {"same": raw})["same"]["pct_less_error"] == 0.0  # the raw against itself: exactly 0


def test_a_better_arm_has_a_positive_figure_and_an_interval_that_holds_the_estimate_and_is_reproducible():
    init, o, p = _cases()
    rng = np.random.default_rng(9)
    raw = np.clip(p + rng.normal(0, 0.15, len(p)), 0, 1)
    arm = np.clip(p + rng.normal(0, 0.02, len(p)), 0, 1)
    r1 = dre.pct_less_error(init, o, raw, {"arm": arm, "worse": np.clip(raw + 0.2, 0, 1)})
    a = r1["arm"]
    assert a["pct_less_error"] > 5 and a["ci"][0] < a["pct_less_error"] < a["ci"][1] and a["ci"][0] > 0
    assert r1["worse"]["pct_less_error"] < 0  # more error than the raw ensemble reads negative
    assert dre.pct_less_error(init, o, raw, {"arm": arm})["arm"] == a  # fixed seed: the same bytes every time
    assert a["low_events"] is False and a["brier_raw"] > a["brier_arm"]
