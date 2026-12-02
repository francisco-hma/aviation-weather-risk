"""Phase 7, block M4 (plan v4, 6.1, 6.2 and 8.5): the one-standard-error choice of G, the G/L/S filter with
favourable delta-Brier and fixed-size BH, the clipped-logit recalibration and the served model.  Synthetic
predictions only (the real ones come from M3)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from awr import contrasts as ct
from awr import selection as sel


def _validation(n_days=730, sites=("A", "B", "C"), seed=0):
    """2023-2024 cases: one per airport and day; latent probability q; candidates are noisy views of q."""
    rng = np.random.default_rng(seed)
    t = pd.date_range("2023-01-01", periods=n_days, freq="D", tz="UTC")
    df = pd.DataFrame([(s, d) for d in t for s in sites], columns=["icao", "init_time"])
    z = -1.5 + rng.normal(0, 1.5, len(df))
    q = 1 / (1 + np.exp(-z))
    df["o"] = (rng.random(len(df)) < q).astype(float)
    df["year"] = df["init_time"].dt.year
    df["_z"] = z
    return df, rng


def _view(df, rng, noise):
    return 1 / (1 + np.exp(-(df["_z"] + rng.normal(0, noise, len(df)))))


# --------------------------------------------------------------------------- G: one-SE rule
def test_simplest_within_one_se_is_chosen():
    df, rng = _validation()
    df["V1"] = _view(df, rng, 0.40)
    df["V2"] = _view(df, rng, 0.39)  # a hair better, well inside one SE
    df["V3"] = _view(df, rng, 1.50)  # clearly worse
    r = sel.choose_global(df, ["V1", "V2", "V3"])
    t = r["table"].set_index("candidate")
    assert r["chosen"] == "V1"
    assert t.loc["V3", "diff_vs_best"] > t.loc["V3", "se"]
    assert r["n_blocks"] == 105 and r["n_boot"] == 2000


def test_clearly_better_complex_candidate_wins():
    df, rng = _validation()
    df["V1"] = _view(df, rng, 2.0)
    df["V2"] = _view(df, rng, 0.2)
    r = sel.choose_global(df, ["V1", "V2"])
    assert r["best"] == "V2" and r["chosen"] == "V2"


def test_ties_go_to_the_simplest_and_common_cases():
    df, rng = _validation(n_days=200)
    df["N1"] = _view(df, rng, 0.5)
    df["N2"] = df["N1"]
    df.loc[df.index[:10], "N2"] = np.nan  # N2 lacks 10 cases: N1 loses them too
    r = sel.choose_global(df, ["N1", "N2"])
    assert r["best"] == "N1" and r["chosen"] == "N1"
    assert r["n_cases"] == len(df) - 10
    assert r["table"].set_index("candidate").loc["N1", "cases_lost"] == 10


def test_every_airport_weighs_the_same():
    df = pd.DataFrame({"icao": ["A"] * 9 + ["B"], "o": [0.0] * 10, "m": [0.1] * 9 + [0.5]})
    assert sel.paired_loss(df, ["m"])["m"] == pytest.approx((0.01 + 0.25) / 2)


# --------------------------------------------------------------------------- L: recalibration
def test_recalibration_recovers_parameters():
    rng = np.random.default_rng(1)
    p_g = rng.uniform(0.02, 0.98, 20000)
    lg = np.log(p_g / (1 - p_g))
    o = (rng.random(p_g.size) < 1 / (1 + np.exp(-(0.4 + 0.7 * lg)))).astype(float)
    f = sel.fit_recalibration(p_g, o)
    assert f.ok and f.a == pytest.approx(0.4, abs=0.06) and f.b == pytest.approx(0.7, abs=0.05)
    assert np.all((f.predict(p_g) > 0) & (f.predict(p_g) < 1))


def test_recalibration_degenerate_goes_back_to_g():
    rng = np.random.default_rng(2)
    p = rng.random(100)
    few = np.zeros(100)
    few[:4] = 1
    f = sel.fit_recalibration(p, few)
    assert not f.ok and "fewer than 5" in f.reason
    assert np.array_equal(f.predict(p), p)  # degenerate -> G itself
    inv = (rng.random(400) < 1 - p.repeat(4)).astype(float)  # anti-calibrated: slope <= 0
    f = sel.fit_recalibration(p.repeat(4), inv)
    assert not f.ok and "slope" in f.reason
    sep = (p > 0.5).astype(float)  # perfectly separated: no maximum, no convergence
    f = sel.fit_recalibration(p, sep)
    assert not f.ok


def test_logit_is_clipped():
    p = np.array([0.0, 1e-9, 0.5, 1.0])
    x = sel._logit(p)
    assert np.all(np.isfinite(x)) and x[0] == x[1] == pytest.approx(np.log(1e-5 / (1 - 1e-5)))


def test_rolling_recalibration_uses_only_the_past():
    rng = np.random.default_rng(3)
    years = np.repeat([2022, 2023, 2024], 600)
    p_g = rng.uniform(0.05, 0.95, years.size)
    o = (rng.random(years.size) < p_g ** 1.3).astype(float)
    g = pd.DataFrame({"year": years, "p_G": p_g, "o": o})
    r1 = sel.rolling_recalibration(g)
    g2 = g.copy()
    g2.loc[g2.year >= 2023, "o"] = 1 - g2.loc[g2.year >= 2023, "o"]  # change every label of 2023-2024
    r2 = sel.rolling_recalibration(g2)
    y23 = g.year == 2023
    assert np.array_equal(r1["p_L"][y23], r2["p_L"][y23])  # 2023 is fitted on 2022 only
    assert r1["p_L"][g.year == 2022].isna().all() and r1["eligible"]
    assert set(r1["fits"]) == {2023, 2024, "final"}


# --------------------------------------------------------------------------- S eligibility
def test_s_eligibility_thresholds():
    t = pd.date_range("2021-01-04", periods=400, freq="D", tz="UTC")
    o = np.zeros(400)
    o[::7] = 1  # one event per week: 58 events in 58 weeks
    r = sel.s_eligible(o, np.arange(400), t)
    assert r == {"eligible": True, "n_pos": 58, "n_neg": 342, "weeks_with_event": 58}
    assert not sel.s_eligible(o, np.arange(400) // 14, t)["eligible"]  # 29 distinct cases with event
    o2 = np.zeros(400)
    o2[:60] = 1  # 60 events packed in 9 weeks
    assert sel.s_eligible(o2, np.arange(400), t)["weeks_with_event"] == 9


# --------------------------------------------------------------------------- the G / L / S filter
def _filter_frame(seed=4):
    df, rng = _validation(sites=ct.FOG_AIRPORTS, seed=seed)
    df["p_G"] = np.clip(_view(df, rng, 0.8) * 1.8, 0, 1)  # G miscalibrated everywhere
    df["p_L"] = df["p_G"]
    df["p_S"] = df["p_G"]
    a = df["icao"] == "LEBL"
    df.loc[a, "p_L"] = _view(df[a], rng, 0.8)  # L fixes LEBL
    b = df["icao"] == "LEPA"
    df.loc[b, "p_L"] = _view(df[b], rng, 0.8)  # both fix LEPA: L wins
    df.loc[b, "p_S"] = _view(df[b], rng, 0.8)
    c = df["icao"] == "LEAL"
    df.loc[c, "p_S"] = _view(df[c], rng, 0.8)  # S fixes LEAL ...
    d = df["icao"] == "GCLP"
    df.loc[d, "p_S"] = _view(df[d], rng, 0.8)  # ... and GCLP, but S is not eligible there
    e = df["icao"] == "GCTS"
    df.loc[e, "p_L"] = np.clip(df.loc[e, "p_G"] * 1.6, 0, 1)  # L clearly worse: tiny p, unfavourable
    return df


def test_site_filter_options():
    df = _filter_frame()
    elig = {(a, alt): True for a in ct.FOG_AIRPORTS for alt in ("L", "S")}
    elig[("GCLP", "S")] = False
    r = sel.site_filter(df, "fog", elig)
    opt = r["option"]
    assert opt["LEBL"] == "L" and opt["LEPA"] == "L" and opt["LEAL"] == "S"
    assert opt["GCLP"] == "G" and opt["GCTS"] == "G"
    tab = r["table"].set_index("contrast_id")
    assert len(tab) == 18 and r["n_boot"] == 10_000
    g = tab.loc["filter.fog.GCLP.S"]
    assert not g["eligible"] and g["p_raw"] == 1.0
    bad = tab.loc["filter.fog.GCTS.L"]
    assert bad["rejected"] and not bad["favourable"] and not bad["passes"]  # significant but the wrong way
    same = tab.loc["filter.fog.GCXO.L"]  # L identical to G: every difference 0 -> p = 1
    assert same["p_raw"] == 1.0 and not same["passes"]


def test_site_filter_missing_key_is_not_eligible():
    df = _filter_frame()
    r = sel.site_filter(df, "fog", {})
    assert set(r["option"].values()) == {"G"} and (r["table"]["p_raw"] == 1.0).all()


# --------------------------------------------------------------------------- what is served (8.5)
def test_serve_decision():
    d = sel.serve_decision("demostrado", "demostrado", 0.12, 0.10)
    assert d["served"] == "B" and d["candidate"] is None and not d["reasons"]
    assert sel.serve_decision("demostrado", "demostrado", 0.11, 0.10)["served"] == "B"  # gap 0.01 exactly
    edge = sel.serve_decision("demostrado", "demostrado", 0.105, 0.10)  # skill vs C but no margin over A0
    assert edge["served"] == "A0" and edge["candidate"] == "B" and "margin" in edge["reasons"][0]
    assert sel.serve_decision("no demostrado", "demostrado", 0.3, 0.1)["served"] == "A0"
    assert sel.serve_decision("demostrado", "n/r", 0.3, 0.1)["served"] == "A0"
    assert sel.serve_decision("demostrado", "demostrado", np.nan, 0.1)["served"] == "A0"
    auc = sel.serve_decision("demostrado", "demostrado", 0.78, 0.765, margin=sel.SERVE_MARGIN_AUC)
    assert auc["served"] == "A0"
