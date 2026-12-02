"""Amendment E-6: the paired Brier difference, the BSS against C and the decision rule, on synthetic cases."""
import numpy as np
import pandas as pd
import pytest

from awr import descriptive_e6 as e6


def make_cases(n_days=300, seed=1):
    rng = np.random.default_rng(seed)
    t = pd.date_range("2025-01-01", periods=n_days, freq="D", tz="UTC").repeat(4)
    p_true = rng.uniform(0.05, 0.6, len(t))
    o = (rng.random(len(t)) < p_true).astype(float)
    return t, o, p_true


def test_decide_rule():
    assert e6.decide(-0.001, 0.2) == e6.B_DEFAULT
    assert e6.decide(0.001, 0.2) == e6.UNCHANGED  # interval touches the positive side
    assert e6.decide(-0.001, -0.05) == e6.UNCHANGED  # B worse than C
    assert e6.decide(-0.001, 0.0) == e6.UNCHANGED  # BSS must be strictly above 0
    assert e6.decide(float("nan"), 0.2) == e6.UNCHANGED


def test_good_b_wins_and_matches_hand_computation():
    t, o, p = make_cases()
    c = np.full(len(o), o.mean())
    cur = np.clip(p + 0.25, 0.01, 0.99)  # a badly biased current model
    r = e6.evaluate_cell(t, o, p, cur, c)
    assert r["n_cases"] == len(o) and r["n_boot"] == 10_000
    assert r["dbrier_B_minus_current"] == pytest.approx(np.mean((p - o) ** 2) - np.mean((cur - o) ** 2))
    assert r["bss_B_vs_C"] == pytest.approx(1 - np.mean((p - o) ** 2) / np.mean((c - o) ** 2))
    assert r["dbrier_ci_hi"] < 0 < r["bss_B_vs_C"]
    assert r["decision"] == e6.B_DEFAULT


def test_identical_models_do_not_win():
    t, o, p = make_cases(seed=2)
    c = np.full(len(o), o.mean())
    r = e6.evaluate_cell(t, o, p, p.copy(), c)
    assert r["dbrier_B_minus_current"] == 0 and r["dbrier_ci_lo"] == 0 == r["dbrier_ci_hi"]
    assert r["decision"] == e6.UNCHANGED


def test_b_better_than_current_but_worse_than_climatology_keeps_things():
    t, o, p = make_cases(seed=3)
    c = np.clip(p, 0.01, 0.99)  # C is the true probability: nothing beats it in expectation
    b = np.clip(p + 0.10, 0.01, 0.99)
    cur = np.clip(p + 0.30, 0.01, 0.99)
    r = e6.evaluate_cell(t, o, b, cur, c)
    assert r["dbrier_ci_hi"] < 0 and r["bss_B_vs_C"] < 0
    assert r["decision"] == e6.UNCHANGED
