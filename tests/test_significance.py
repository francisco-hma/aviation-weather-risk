"""Phase 7, block M4 (plan v4, 8.2 and 9.1): block bootstrap, p-value with ties in both tails, undefined
contrasts and resamples, compatibility with awr.verify, minimum detectable effect.  Synthetic data only."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from awr import significance as sg
from awr import verify as V


def _cases(n_days=280, per_day=3, seed=0, anchor="2025-01-01"):
    rng = np.random.default_rng(seed)
    t = pd.date_range(anchor, periods=n_days, freq="D", tz="UTC").repeat(per_day)
    o = (rng.random(t.size) < 0.25).astype(float)
    return t, o, rng


# --------------------------------------------------------------------------- recipe and blocks
def test_recipe_is_the_plan():
    r = sg.recipe()
    assert (r["n_boot"], r["seed"], r["block_days"], r["block_days_sensitivity"]) == (10_000, 20261201, 7, 14)
    assert r["test_anchor"].startswith("2025-01-01T00:00:00") and r["n_boot_se"] == 2000


def test_blocks_anchored_and_floor_divided():
    t = pd.to_datetime(["2025-01-01 00:00", "2025-01-07 23:59", "2025-01-08 00:00", "2024-12-31 23:00",
                        "2024-12-25 00:00", "2024-12-24 23:00"], utc=True)
    assert sg.block_ids(t).tolist() == [0, 0, 1, -1, -1, -2]
    assert sg.block_ids(t, block_days=14).tolist() == [0, 0, 0, -1, -1, -1]
    naive = sg.block_ids(t.tz_localize(None))  # naive input is taken as UTC
    assert naive.tolist() == sg.block_ids(t).tolist()
    v = sg.block_ids(pd.to_datetime(["2023-01-01", "2023-01-08"], utc=True), sg.VALIDATION_ANCHOR)
    assert v.tolist() == [0, 1]


def test_weights_are_the_verify_draw():
    """Same blocks and seed -> the same multinomial resamples as awr.verify.bootstrap_scores."""
    t, o, rng = _cases()
    p_a, p_b = rng.random(t.size), rng.random(t.size)
    blocks = sg.block_ids(t)
    boot = sg.BlockBootstrap(t, n_boot=500, seed=11)
    r = boot.brier_diff(p_a, p_b, o)
    v = V.bootstrap_brier({"a": p_a, "b": p_b}, o, blocks, n_boot=500, seed=11, pairs=[("a", "b")])
    dd = v["draws"]["a"] - v["draws"]["b"]
    assert r.estimate == pytest.approx(v["diff"]["a-b"]["dbs"], abs=1e-15)
    assert r.ci_lo == pytest.approx(np.quantile(dd, 0.025), abs=1e-12)
    assert r.ci_hi == pytest.approx(np.quantile(dd, 0.975), abs=1e-12)
    assert r.n_neg == int((dd < -1e-15).sum())


# --------------------------------------------------------------------------- the p-value (mandatory tests)
def test_all_differences_zero_gives_p_one():
    t, o, rng = _cases()
    p = rng.random(t.size)
    r = sg.BlockBootstrap(t).brier_diff(p, p.copy(), o)
    assert r.n_zero == sg.N_BOOT and r.n_neg == r.n_pos == 0
    assert r.p == 1.0
    # the repo's frac-based p-value gives the MINIMUM p here: the reason for the new module
    assert V.bootstrap_pvalue(0.0, sg.N_BOOT) == pytest.approx(1 / (sg.N_BOOT + 1))


def test_ties_count_in_both_tails():
    assert sg.pvalue_counts(0, 100, 0) == pytest.approx(1 / 101)
    assert sg.pvalue_counts(30, 50, 20) == pytest.approx((2 * 50 + 1) / 101)
    assert sg.pvalue_counts(0, 0, 100) == 1.0
    # half of the resamples tied -> p larger than the same split without ties
    assert sg.pvalue_counts(5, 45, 50) > sg.pvalue_counts(10, 90, 0)


def test_half_ties_raise_the_p_value():
    """Half of the blocks identical between arms and the rest slightly better: with a tie-heavy statistic the
    p-value is larger than without ties."""
    t, o, rng = _cases(n_days=56, per_day=1)
    p_b = rng.random(t.size)
    better = np.where(o == 1, np.minimum(p_b + 0.05, 1), np.maximum(p_b - 0.05, 0))
    blocks = sg.block_ids(t)
    only_half = np.where(blocks < 4, better, p_b)  # model differs from comparator only in 4 of 8 blocks
    boot = sg.BlockBootstrap(t)
    full, half = boot.brier_diff(better, p_b, o), boot.brier_diff(only_half, p_b, o)
    assert half.n_zero > 0 and full.n_zero == 0
    assert half.p > full.p


def test_same_seed_same_p_and_other_seed_differs():
    t, o, rng = _cases(n_days=70, per_day=2)
    p_a = np.clip(o * 0.3 + rng.random(t.size) * 0.6, 0, 1)
    p_b = rng.random(t.size)
    r1 = sg.BlockBootstrap(t).brier_diff(p_a, p_b, o)
    r2 = sg.BlockBootstrap(t).brier_diff(p_a, p_b, o)
    assert r1.p == r2.p and r1.ci_lo == r2.ci_lo
    r3 = sg.BlockBootstrap(t, seed=1).brier_diff(p_a, p_b, o)
    assert (r3.n_neg, r3.n_pos) != (r1.n_neg, r1.n_pos) or r3.ci_lo != r1.ci_lo


def test_undefined_contrast_is_p_one():
    r = sg.undefined("n/r")
    assert r.p == 1.0 and not r.defined and r.reason == "n/r"
    t, o, rng = _cases()
    r = sg.BlockBootstrap(t).brier_diff(rng.random(t.size), rng.random(t.size), o, mask=np.zeros(t.size, bool))
    assert r.p == 1.0 and not r.defined


def test_undefined_resample_is_a_tie():
    """An airport with cases in ONE block only is absent from ~37 % of the resamples: those resamples of the
    mean are undefined and are counted in n0."""
    t, o, rng = _cases(n_days=140, per_day=1)
    o = np.where(np.arange(t.size) % 3 == 0, 1.0, 0.0)
    units = {"AAA": np.arange(t.size) >= 7, "BBB": np.arange(t.size) < 7}
    p_c = np.full(t.size, 1 / 3)
    p_m = np.where(o == 1, 0.6, 0.2)
    r = sg.BlockBootstrap(t).mean_bss(units, o, p_m, p_c)
    assert r.n_undefined > 0.3 * sg.N_BOOT
    assert r.n_zero >= r.n_undefined
    assert r.p >= (2 * r.n_undefined + 1) / (sg.N_BOOT + 1) - 1e-12
    # a reference Brier of 0 in an airport makes the contrast itself undefined at the point estimate
    zero_ref = sg.BlockBootstrap(t).mean_bss(units, np.zeros(t.size), p_m, np.zeros(t.size))
    assert not zero_ref.defined and zero_ref.p == 1.0


# --------------------------------------------------------------------------- statistics
def test_mean_bss_and_dbss_point_estimates_match_verify():
    t, o, rng = _cases(n_days=210, per_day=4)
    site = np.repeat(np.array(["A", "B", "C", "D"])[None, :], 210, axis=0).ravel()
    p_c = np.full(t.size, 0.25)
    p_a0 = np.clip(0.25 + 0.3 * (o - 0.25) + rng.normal(0, 0.1, t.size), 0.01, 0.99)
    p_b = np.clip(0.25 + 0.5 * (o - 0.25) + rng.normal(0, 0.1, t.size), 0.01, 0.99)
    units = {s: site == s for s in "ABCD"}
    boot = sg.BlockBootstrap(t)
    tr = boot.mean_bss(units, o, p_a0, p_c)
    im = boot.mean_dbss(units, o, p_b, p_a0, p_c)
    exp_tr = np.mean([V.bss(p_a0[m], o[m], p_c[m]) for m in units.values()])
    exp_im = np.mean([V.bss(p_b[m], o[m], p_c[m]) - V.bss(p_a0[m], o[m], p_c[m]) for m in units.values()])
    assert tr.estimate == pytest.approx(exp_tr, abs=1e-12)
    assert im.estimate == pytest.approx(exp_im, abs=1e-12)
    assert tr.units == list("ABCD") and im.p < 0.01 and im.estimate > 0
    assert tr.ci_lo <= tr.estimate <= tr.ci_hi


def test_population_is_fixed():
    """The cases of the contrast are fixed on the full sample: cases outside the mask never move a draw."""
    t, o, rng = _cases()
    p_a, p_b = rng.random(t.size), rng.random(t.size)
    m = np.arange(t.size) % 2 == 0
    boot = sg.BlockBootstrap(t)
    r1 = boot.brier_diff(p_a, p_b, o, m)
    p_a2 = p_a.copy()
    p_a2[~m] = rng.random((~m).sum())
    r2 = boot.brier_diff(p_a2, p_b, o, m)
    assert (r1.estimate, r1.p, r1.ci_lo) == (r2.estimate, r2.p, r2.ci_lo)


def test_weighted_auc_and_generic():
    rng = np.random.default_rng(3)
    p, o = rng.random(300), (rng.random(300) < 0.3).astype(float)
    p[:20] = 0.5  # ties
    assert sg.weighted_auc(np.ones(300), p, o) == pytest.approx(V.roc_auc(p, o), abs=1e-12)
    w = rng.integers(0, 3, 300).astype(float)
    rep = np.repeat(np.arange(300), w.astype(int))
    assert sg.weighted_auc(w, p, o) == pytest.approx(V.roc_auc(p[rep], o[rep]), abs=1e-12)
    assert np.isnan(sg.weighted_auc(np.ones(5), p[:5], np.zeros(5)))
    t = pd.date_range("2025-01-01", periods=300, freq="D", tz="UTC")
    r = sg.BlockBootstrap(t, n_boot=200).generic(sg.auc_diff, p, rng.random(300), o)
    assert r.n_boot == 200 and np.isfinite(r.estimate)


# --------------------------------------------------------------------------- reading
def test_verdict_and_block_note():
    assert sg.verdict(True, -0.01, "negative") == "demostrado"
    assert sg.verdict(True, 0.01, "negative") == "peor"
    assert sg.verdict(True, 0.02, "positive") == "demostrado"
    assert sg.verdict(False, -0.5, "negative") == "no demostrado"
    assert sg.verdict(True, -0.5, "negative", reportable=False) == "n/r"
    assert sg.block_sensitivity_note("demostrado", "demostrado") == ""
    assert sg.block_sensitivity_note("demostrado", "no demostrado") == "sensible a la longitud de bloque"


# --------------------------------------------------------------------------- minimum detectable effect
def test_mde_scaling_and_label():
    m = sg.minimum_detectable_effect(0.01, 100, 46, family_size=6)
    from scipy.stats import norm
    z = norm.ppf(1 - 0.05 / 6 / 2) + norm.ppf(0.8)
    assert m["mde"] == pytest.approx(z * 0.01 * np.sqrt(100 / 46))
    assert sg.minimum_detectable_effect(0.01, 100, 92)["mde"] < sg.minimum_detectable_effect(0.01, 100, 46)["mde"]
    assert sg.power_label(0.01, -0.02, "negative") == "con potencia"
    assert sg.power_label(0.03, -0.02, "negative") == "sin potencia"
    assert sg.power_label(0.01, 0.02, "negative") == "sin potencia"  # gain on the wrong side
    assert sg.power_label(0.01, 0.02, "positive") == "con potencia"
    assert sg.power_label(np.nan, 0.02, "positive") == "sin potencia"


def test_mde_from_validation_bootstrap():
    t, o, rng = _cases(n_days=730, per_day=2, anchor="2023-01-01")
    p_b = np.clip(0.25 + 0.4 * (o - 0.25) + rng.normal(0, 0.15, t.size), 0, 1)
    p_a = np.clip(0.25 + 0.3 * (o - 0.25) + rng.normal(0, 0.15, t.size), 0, 1)
    boot = sg.BlockBootstrap(t, anchor=sg.VALIDATION_ANCHOR)
    r = boot.brier_diff(p_b, p_a, o)
    out = sg.mde_for_contrast(boot, r, r.estimate, "negative", family_size=6)
    assert boot.nb == 105 and out["mde"] > r.se  # 46 blocks < 105: the MDE scales up
    assert out["label"] == ("con potencia" if out["mde"] < -r.estimate else "sin potencia")
