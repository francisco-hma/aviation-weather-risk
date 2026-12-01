import numpy as np
import pandas as pd
import pytest

from awr.verify import (
    bootstrap_brier,
    brier,
    bss,
    date_blocks,
    economic_value,
    murphy_decomposition,
    reliability_table,
    roc_auc,
)

# Toy data, computed by hand:
#   p = [0.1, 0.1, 0.1, 0.1, 0.5, 0.5, 0.9, 0.9, 0.9, 0.9]
#   o = [0,   0,   0,   1,   1,   0,   1,   1,   1,   0  ]
P = np.array([0.1, 0.1, 0.1, 0.1, 0.5, 0.5, 0.9, 0.9, 0.9, 0.9])
O = np.array([0, 0, 0, 1, 1, 0, 1, 1, 1, 0], float)


def test_brier_by_hand():
    # (3*0.01 + 0.81) + (0.25 + 0.25) + (3*0.01 + 0.81) = 2.18 -> /10
    assert brier(P, O) == pytest.approx(0.218)


def test_bss_by_hand():
    clim = np.full(10, 0.5)  # BS_ref = 0.25
    assert bss(P, O, clim) == pytest.approx(1 - 0.218 / 0.25)
    assert bss(O, O, clim) == pytest.approx(1.0)


def test_murphy_decomposition_by_hand():
    # Bins (deciles): 0.1 -> bin 1, 0.5 -> bin 5, 0.9 -> bin 9; forecasts equal within a bin.
    # o-bar = 0.5, UNC = 0.25
    # REL = [4*(0.1-0.25)^2 + 2*(0.5-0.5)^2 + 4*(0.9-0.75)^2]/10 = (0.09+0+0.09)/10 = 0.018
    # RES = [4*(0.25-0.5)^2 + 2*0 + 4*(0.75-0.5)^2]/10 = 0.5/10 = 0.05
    d = murphy_decomposition(P, O)
    assert d["unc"] == pytest.approx(0.25)
    assert d["rel"] == pytest.approx(0.018)
    assert d["res"] == pytest.approx(0.05)
    assert d["bs"] == pytest.approx(0.018 - 0.05 + 0.25)
    assert d["residual"] == pytest.approx(0.0, abs=1e-12)


def test_murphy_residual_nonzero_when_bins_mix_values():
    p = np.array([0.0, 0.09, 0.5, 1.0])
    o = np.array([0, 1, 1, 1], float)
    d = murphy_decomposition(p, o)
    assert d["bs"] == pytest.approx(d["rel"] - d["res"] + d["unc"] + d["residual"])
    assert abs(d["residual"]) > 1e-6


def test_reliability_table_counts_and_edges():
    t = reliability_table(np.array([0.0, 0.05, 0.1, 0.95, 1.0]), np.array([0, 0, 1, 1, 1], float))
    assert t["n"].sum() == 5
    assert t["n"].tolist() == [2, 1, 0, 0, 0, 0, 0, 0, 0, 2]  # 1.0 falls in the last (closed) bin
    assert t.loc[0, "o_freq"] == 0.0 and t.loc[9, "p_mean"] == pytest.approx(0.975)


def test_roc_auc_by_hand():
    # events: scores 0.1, 0.5, 0.9, 0.9, 0.9 ; non-events: 0.1,0.1,0.1,0.5,0.9
    # pairs (25): event 0.1 vs {0.1 x3 ties, 0.5, 0.9} -> 1.5 ; event 0.5 -> 3 + 0.5 = 3.5 ;
    # each event 0.9 -> 4 + 0.5 = 4.5 (x3 = 13.5) ; total 18.5/25
    assert roc_auc(P, O) == pytest.approx(18.5 / 25)
    assert roc_auc(O, O) == 1.0
    assert np.isnan(roc_auc(P, np.zeros(10)))


def test_economic_value_perfect_and_climatology():
    o = np.array([1, 0, 0, 0], float)
    v = economic_value(o, o, alphas=[0.1, 0.25, 0.5])
    assert np.allclose(v["v_at_alpha"], 1.0) and np.allclose(v["v_envelope"], 1.0)
    clim = np.full(4, 0.25)
    v = economic_value(clim, o, alphas=[0.1, 0.5])
    # alpha 0.1 < s: protecting always = climatological action -> V 0; alpha 0.5: never protect -> 0
    assert np.allclose(v["v_at_alpha"], 0.0)


def test_economic_value_by_hand():
    # p >= 0.5: protect cases 0,1 ; o = [1,0,1,0]; s=0.5, alpha=0.5
    # h=0.25, f=0.25, m=0.25 -> E_fc = 0.5*0.5+0.25 = 0.5 ; E_clim = 0.5 ; E_perf = 0.25 -> V = 0
    p = np.array([0.9, 0.6, 0.2, 0.1])
    o = np.array([1, 0, 1, 0], float)
    v = economic_value(p, o, alphas=[0.5])
    assert v["v_at_alpha"].iloc[0] == pytest.approx(0.0)
    # envelope: threshold 0.9 -> h=.25,f=0,m=.25 -> E=0.125+0.25=0.375 -> V=(0.5-0.375)/0.25=0.5
    assert v["v_envelope"].iloc[0] == pytest.approx(0.5)


def test_date_blocks():
    d = pd.to_datetime(["1970-01-01", "1970-01-07", "1970-01-08"], utc=True)
    assert date_blocks(d, 7).tolist() == [0, 0, 1]
    assert date_blocks(d, 1).tolist() == [0, 6, 7]


def test_bootstrap_shape_and_pairing():
    rng = np.random.default_rng(1)
    n = 300
    o = (rng.random(n) < 0.3).astype(float)
    good = np.clip(o * 0.6 + 0.2 + rng.normal(0, 0.05, n), 0, 1)
    bad = np.full(n, 0.3)
    blocks = np.repeat(np.arange(30), 10)
    out = bootstrap_brier({"good": good, "bad": bad}, o, blocks, p_ref=np.full(n, 0.3), n_boot=1000,
                          pairs=[("good", "bad")])
    assert out["draws"]["good"].shape == (1000,)
    assert out["bss_draws"]["bad"].shape == (1000,)
    assert out["n_blocks"] == 30
    ci = out["ci"]["good"]
    assert ci["bs_lo"] <= ci["bs"] <= ci["bs_hi"]
    assert ci["bs"] == pytest.approx(brier(good, o))
    d = out["diff"]["good-bad"]
    assert d["dbs"] == pytest.approx(brier(good, o) - brier(bad, o))
    assert d["dbs_hi"] < 0 and d["frac_a_better"] == 1.0
    # reference identical to "bad": its BSS is exactly 0 in every draw
    assert np.allclose(out["bss_draws"]["bad"], 0.0)


def test_bootstrap_resamples_whole_blocks():
    # Two blocks with constant, different squared errors: every draw is one of 3 mixtures.
    o = np.zeros(4)
    p = np.array([0.0, 0.0, 1.0, 1.0])
    out = bootstrap_brier({"x": p}, o, np.array([0, 0, 1, 1]), n_boot=1000)
    assert set(np.round(out["draws"]["x"], 9)) <= {0.0, 0.5, 1.0}


def test_walk_forward_climatology_uses_only_previous_years():
    from awr.verify import walk_forward_climatology
    t = pd.date_range("2010-01-01", "2020-12-31 21:00", freq="3h", tz="UTC")
    # event = 1 only in 2019 and 2020 -> the 2020 reference (2015-2019) is 1/5 everywhere,
    # the 2019 reference (2014-2018) is 0, and changing 2020 data cannot move either.
    ev = pd.DataFrame({"E": (t.year >= 2019).astype(float)})
    c = walk_forward_climatology(t, ev, [2019, 2020], years_back=5)
    assert np.allclose(c.loc[2019, "E"], 0.0)
    assert np.allclose(c.loc[2020, "E"], 0.2, atol=0.002)  # leap-year day counts shift it slightly
    ev2 = ev.copy()
    ev2.loc[t.year == 2020, "E"] = np.nan
    c2 = walk_forward_climatology(t, ev2, [2019, 2020], years_back=5)
    assert np.allclose(c2.loc[2020, "E"], c.loc[2020, "E"])
    assert (c.loc[2020, "n_E"] > 0).all()


def test_walk_forward_persistence_conditions_on_state_and_ignores_issue_year():
    from awr.verify import walk_forward_persistence
    t = pd.date_range("2014-01-01", "2020-12-31 21:00", freq="3h", tz="UTC")
    # The event is "on" for whole days, alternating day by day: the state at 06 UTC
    # equals the outcome at 12 UTC the same day and is the opposite on the next day.
    day = (t.normalize() - t[0].normalize()).days
    e = (day % 2 == 0).astype(float)
    ev = pd.DataFrame({"E": e})
    inits = pd.DatetimeIndex(["2020-03-10", "2020-03-11"], tz="UTC")
    cases_init = np.repeat(inits, 2)
    cases_lead = np.tile([12, 36], 2)
    p = walk_forward_persistence(t, ev, cases_init, cases_lead, anchor_h=6, years_back=5)
    s0 = float(ev["E"].to_numpy()[t.get_loc(inits[0] + pd.Timedelta(hours=6))])
    # lead 12 h: same day -> P = state; lead 36 h: next day -> P = 1 - state.
    assert np.allclose(p["E"].to_numpy(), [s0, 1 - s0, 1 - s0, s0])
    # Changing the issue year's data (except the anchor observations) cannot move the forecast.
    ev2 = ev.copy()
    later = (t.year == 2020) & (t.hour != 6)
    ev2.loc[later, "E"] = 0.5
    p2 = walk_forward_persistence(t, ev2, cases_init, cases_lead, anchor_h=6, years_back=5)
    assert np.allclose(p2["E"].to_numpy(), p["E"].to_numpy())


def test_walk_forward_persistence_falls_back_without_state():
    from awr.verify import walk_forward_persistence
    t = pd.date_range("2015-01-01", "2020-12-31 21:00", freq="3h", tz="UTC")
    rng = np.random.default_rng(0)
    ev = pd.DataFrame({"E": rng.integers(0, 2, len(t)).astype(float)})
    init = pd.Timestamp("2020-06-01", tz="UTC")
    ev.loc[t == init + pd.Timedelta(hours=6), "E"] = np.nan  # no state at the anchor
    p = walk_forward_persistence(t, ev, [init], [24], anchor_h=6, years_back=5)
    run_day = t - pd.Timedelta(hours=24)  # outcome at t belongs to the run of the day before
    past = (run_day.year >= 2015) & (run_day.year < 2020) & (run_day.month == 6) & (t.hour == 0)
    assert np.isclose(p["E"].iloc[0], ev.loc[past, "E"].mean())


def test_benjamini_hochberg_by_hand():
    from awr.verify import benjamini_hochberg, bootstrap_pvalue
    p = np.array([0.01, 0.04, 0.03, 0.20, np.nan])
    # m = 4: sorted 0.01 <= 0.0125, 0.03 <= 0.025? no, 0.04 <= 0.0375? no -> only the first.
    assert benjamini_hochberg(p, q=0.05).tolist() == [True, False, False, False, False]
    # q = 0.20: thresholds 0.05, 0.10, 0.15, 0.20 -> all four finite ones rejected.
    assert benjamini_hochberg(p, q=0.20).tolist() == [True, True, True, True, False]
    assert np.allclose(bootstrap_pvalue([1.0, 0.5, 0.0], 1000), [1 / 1001, 1.0, 1 / 1001])
