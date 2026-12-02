import numpy as np
import pandas as pd
import pytest
from scipy.integrate import quad
from scipy.stats import truncnorm

from awr import pipeline as P
from awr.postprocess import emos as E
from awr.postprocess.features import model_case_stats
from awr.postprocess.logistic import Logistic
from awr.postprocess.walkforward import yearly_splits
from awr.verify import (
    bootstrap_brier,
    bootstrap_scores,
    crps_ensemble,
    pit_ensemble,
    walk_forward_crps_climatology,
)

CASES = [(5.0, 2.0, 3.0), (1.0, 3.0, 0.5), (-2.0, 1.5, 0.2), (10.0, 4.0, 25.0), (0.3, 0.2, 0.0), (15.0, 1.0, 14.0)]


def _crps_numeric(mu, s, y):
    f = lambda x: (E.cdf_tn(x, mu, s) - (x >= y)) ** 2  # noqa: E731
    hi = max(mu, y) + 30 * s + 50
    return quad(f, 0, y, limit=400)[0] + quad(f, y, hi, limit=400)[0]


@pytest.mark.parametrize("mu,s,y", CASES)
def test_crps_truncated_normal_vs_numerical_integration(mu, s, y):
    assert E.crps_tn(mu, s, y) == pytest.approx(_crps_numeric(mu, s, y), rel=1e-6, abs=1e-8)


@pytest.mark.parametrize("mu,s,y", CASES)
def test_crps_truncated_normal_gradient(mu, s, y):
    _, gmu, gs = E.crps_tn_grad(mu, s, y)
    h = 1e-6
    assert gmu == pytest.approx((E.crps_tn(mu + h, s, y) - E.crps_tn(mu - h, s, y)) / (2 * h), rel=1e-5, abs=1e-7)
    assert gs == pytest.approx((E.crps_tn(mu, s + h, y) - E.crps_tn(mu, s - h, y)) / (2 * h), rel=1e-5, abs=1e-7)


def test_crps_torch_matches_numpy():
    torch = pytest.importorskip("torch")
    from awr.postprocess.drn import crps_tn_torch

    mu, s, y = (np.array(a, float) for a in zip(*CASES))
    t = crps_tn_torch(*(torch.tensor(a, dtype=torch.float64) for a in (mu, s, y))).numpy()
    np.testing.assert_allclose(t, E.crps_tn(mu, s, y), rtol=1e-10)


def test_truncated_normal_probabilities():
    mu, s = 4.0, 3.0
    d = truncnorm(-mu / s, np.inf, loc=mu, scale=s)
    for t in (0.0, 2.0, 10.0, 20.0):
        assert E.prob_exceed_tn(t, mu, s) == pytest.approx(d.sf(t), rel=1e-6)
        assert E.cdf_tn(t, mu, s) == pytest.approx(d.cdf(t), abs=1e-12)
    assert E.quantile_tn(0.9, mu, s) == pytest.approx(d.ppf(0.9), rel=1e-8)


def test_emos_recovers_known_parameters():
    rng = np.random.default_rng(0)
    n = 30000
    M = rng.gamma(3.0, 3.0, (n, 2))
    S2 = rng.gamma(2.0, 1.5, n)
    a, b, c, d = 1.0, np.array([0.7, 0.4]), 1.5, 0.8
    mu = a + M @ b
    sig = np.sqrt(c**2 + d**2 * S2)
    y = truncnorm.rvs(-mu / sig, np.inf, loc=mu, scale=sig, random_state=1)
    th = E.fit_emos(M, S2, y)
    assert th[0] == pytest.approx(a, abs=0.15)
    np.testing.assert_allclose(th[1:3], b, atol=0.03)
    assert abs(th[3]) == pytest.approx(c, abs=0.15)
    assert abs(th[4]) == pytest.approx(d, abs=0.1)


def _synthetic_daily(n_days=120, seed=0):
    rng = np.random.default_rng(seed)
    issue = pd.date_range("2022-01-01", periods=n_days, freq="D", tz="UTC")
    it = np.repeat(issue, 8)
    vt = it + pd.to_timedelta(np.tile(np.arange(1, 9) * 3, n_days), unit="h")
    m = rng.gamma(3, 3, len(it))
    s2 = rng.gamma(2, 1, len(it))
    y = np.maximum(0.5 + 0.9 * m + rng.normal(0, 2, len(it)), 0)
    return it, vt, m, s2, y


def test_rolling_emos_has_no_lookahead():
    it, vt, m, s2, y = _synthetic_daily()
    mu, sig, params = E.rolling_emos(it, vt, m[:, None], s2, y, window_days=30, min_days=10)
    d = pd.Timestamp("2022-03-15", tz="UTC")
    rows = np.flatnonzero(it == d)
    # Corrupt every observation whose valid time is on or after the issue day: the forecast
    # for that day must not change.
    y2 = y.copy()
    y2[vt >= d] = 1000.0
    mu2, sig2, _ = E.rolling_emos(it, vt, m[:, None], s2, y2, window_days=30, min_days=10)
    np.testing.assert_allclose(mu2[rows], mu[rows], rtol=1e-6)
    np.testing.assert_allclose(sig2[rows], sig[rows], rtol=1e-6)
    # ...whereas corrupting the day before does change it.
    y3 = y.copy()
    y3[(vt >= d - pd.Timedelta(days=1)) & (vt < d)] = 1000.0
    mu3, _, _ = E.rolling_emos(it, vt, m[:, None], s2, y3, window_days=30, min_days=10)
    assert not np.allclose(mu3[rows], mu[rows])
    assert np.isnan(mu[:8]).all()  # first day: no history


def test_yearly_splits_no_leakage():
    it = pd.date_range("2020-10-01", "2026-11-29", freq="D", tz="UTC").repeat(3)
    lead = np.tile([24, 48, 72], len(it) // 3)
    vt = it + pd.to_timedelta(lead, unit="h")
    for sp in yearly_splits(it, vt, range(2022, 2027)):
        y = sp.test_year
        val_start, test_start = pd.Timestamp(f"{y - 1}-01-01", tz="UTC"), pd.Timestamp(f"{y}-01-01", tz="UTC")
        assert (it[sp.train].year < y - 1).all() and (vt[sp.train] < val_start).all()
        assert (it[sp.val].year == y - 1).all() and (vt[sp.val] < test_start).all()
        assert (vt[sp.refit] < test_start).all() and (it[sp.refit].year < y).all()
        assert (it[sp.test].year == y).all()
        assert not (sp.train & sp.val).any() and not (sp.refit & sp.test).any()
        # Runs of 31 Dec whose valid time falls in the next year are excluded from training.
        late = (it.year == y - 1) & (vt >= test_start)
        assert late.any() and not (sp.refit & late).any()


def test_drn_overfits_tiny_batch():
    torch = pytest.importorskip("torch")
    from awr.postprocess.drn import DRN

    rng = np.random.default_rng(0)
    n = 64
    X = rng.normal(size=(n, 5))
    yx = np.abs(3 + 2 * X[:, 0] + rng.normal(0, 0.1, n))
    yg = np.abs(8 + 3 * X[:, 1])
    e3 = (X[:, 2] > 0).astype(float)
    e3b = np.maximum(e3, X[:, 3] > 0).astype(float)  # nested: E3 implies E3b
    e3[:5] = np.nan  # masked targets are allowed
    Y = np.column_stack([yx, yg, e3, e3b])
    site = np.zeros(n, int)
    m = DRN(hidden=(64,), n_seeds=1, lr=1e-2, batch=64).fit(X, site, Y, epochs=1)
    first = m.validation_loss(X, site, Y)
    m = DRN(hidden=(64,), n_seeds=1, lr=1e-2, batch=64).fit(X, site, Y, epochs=600)
    last = m.validation_loss(X, site, Y)
    p = m.predict(X, site)
    assert last < 0.3 * first
    ok = np.isfinite(e3)
    assert np.mean((p["p_E3"][ok] > 0.5) == (e3[ok] == 1)) == 1.0
    assert np.mean(np.abs(p["mu_xw"] - yx)) < 0.5


def test_crps_ensemble_matches_brute_force_and_handles_nan():
    rng = np.random.default_rng(1)
    x = rng.normal(5, 2, (50, 7))
    x[3, 4:] = np.nan
    y = rng.normal(5, 2, 50)
    c = crps_ensemble(x, y)
    for i in (0, 3, 10):
        xi = x[i][np.isfinite(x[i])]
        bf = np.mean(np.abs(xi - y[i])) - 0.5 * np.mean(np.abs(xi[:, None] - xi[None, :]))
        assert c[i] == pytest.approx(bf, rel=1e-10)
    # one member: CRPS = absolute error
    assert crps_ensemble(np.array([[2.0]]), np.array([5.0]))[0] == pytest.approx(3.0)
    pit = pit_ensemble(rng.normal(size=(20000, 10)), rng.normal(size=20000))
    h, _ = np.histogram(pit, bins=10, range=(0, 1))
    assert h.min() > 0.9 * 2000 and h.max() < 1.1 * 2000


def test_walk_forward_crps_climatology_uses_only_past_years():
    t = pd.date_range("2015-01-01", "2023-12-31 21:00", freq="3h", tz="UTC")
    v = np.where(t.year >= 2022, 100.0, 1.0)  # values from 2022 on would show up immediately
    case_t = pd.DatetimeIndex([pd.Timestamp("2022-06-01 12:00", tz="UTC")])
    c = walk_forward_crps_climatology(t, v, case_t, [2022], [1.0], years_back=5)
    assert c[0] == pytest.approx(0.0)
    c2 = walk_forward_crps_climatology(t, v, case_t, [2023], [1.0], years_back=5)
    assert c2[0] > 1.0  # 2022 is in the window of an issue year 2023


def test_bootstrap_brier_is_bootstrap_scores_on_squared_errors():
    rng = np.random.default_rng(2)
    o = (rng.uniform(size=300) < 0.3).astype(float)
    p1, p2, pr = rng.uniform(size=300), rng.uniform(size=300), np.full(300, 0.3)
    blocks = np.repeat(np.arange(30), 10)
    a = bootstrap_brier({"a": p1, "b": p2}, o, blocks, p_ref=pr, n_boot=200, seed=3, pairs=[("a", "b")])
    b = bootstrap_scores({"a": (p1 - o) ** 2, "b": (p2 - o) ** 2}, blocks, ref=(pr - o) ** 2, n_boot=200, seed=3,
                         pairs=[("a", "b")])
    assert a["ci"]["a"]["bss"] == pytest.approx(b["ci"]["a"]["skill"])
    assert a["diff"]["a-b"]["dbs_lo"] == pytest.approx(b["diff"]["a-b"]["d_lo"])


@pytest.mark.parametrize("site", ["LEMD", "LEMG"])
def test_feature_counts_equal_phase1_counts(site):
    rng = np.random.default_rng(4)
    n, nm = 40, 9
    vt = pd.date_range("2024-03-30", periods=n, freq="3h", tz="UTC")
    arrs = {"u10": rng.normal(0, 8, (n, nm)).astype(np.float32), "v10": rng.normal(0, 8, (n, nm)).astype(np.float32),
            "gust": np.abs(rng.normal(10, 6, (n, nm))).astype(np.float32)}
    arrs["gust"][0, :3] = np.nan
    st, mem = model_case_stats(vt.to_numpy(), arrs, site, "gefs")
    ref = P.case_counts(pd.DataFrame({"valid_time": vt}), arrs, site)
    for e in ("E2_15", "E2_20", "E3", "E3b"):
        np.testing.assert_array_equal(st[f"k_{e}"].to_numpy(), ref[f"k_{e}"].to_numpy())
        np.testing.assert_array_equal(st[f"n_{e}"].to_numpy(), ref[f"n_{e}"].to_numpy())
    assert mem["xw_g"].shape == (n, nm)


def test_logistic_recovers_coefficients():
    rng = np.random.default_rng(5)
    X = pd.DataFrame({"a": rng.normal(size=20000), "b": rng.normal(size=20000)})
    z = -1.0 + 2.0 * X["a"] - 0.5 * X["b"]
    y = (rng.uniform(size=20000) < 1 / (1 + np.exp(-z))).astype(float)
    m = Logistic(l2=1e-6).fit(X, y)
    w = m.w_[1:] / m.scale_  # back to raw units
    np.testing.assert_allclose(w, [2.0, -0.5], atol=0.1)
    assert Logistic.from_dict(m.to_dict()).predict_proba(X) == pytest.approx(m.predict_proba(X))


def test_drn_state_roundtrip_weights_only(tmp_path):
    torch = pytest.importorskip("torch")
    from awr.postprocess.drn import DRN

    rng = np.random.default_rng(6)
    X = rng.normal(size=(50, 4))
    Y = np.column_stack([np.abs(rng.normal(5, 2, 50)), np.abs(rng.normal(9, 3, 50)), rng.integers(0, 2, 50),
                         rng.integers(0, 2, 50)]).astype(float)
    m = DRN(hidden=(8,), n_seeds=2).fit(X, np.zeros(50, int), Y, epochs=2, columns=list("abcd"))
    torch.save(m.state(), tmp_path / "drn.pt")
    m2 = DRN.from_state(torch.load(tmp_path / "drn.pt", weights_only=True))
    a, b = m.predict(X, np.zeros(50, int)), m2.predict(X, np.zeros(50, int))
    for k in a:
        np.testing.assert_allclose(a[k], b[k], rtol=1e-6)


def test_predict_api_on_live_like_features(tmp_path):
    """ensemble_features on synthetic members -> saved toy models -> predict()."""
    torch = pytest.importorskip("torch")
    import json

    from awr.postprocess import api
    from awr.postprocess.drn import DRN
    from awr.postprocess.features import ensemble_features
    from awr.postprocess.logistic import predictors
    from awr.postprocess.walkforward import net_inputs

    rng = np.random.default_rng(7)
    n, nm = 16, 6
    init = pd.Timestamp("2026-11-30", tz="UTC")
    lead = np.arange(1, n + 1) * 3
    cases = pd.DataFrame({"init_time": init, "lead_h": lead, "valid_time": init + pd.to_timedelta(lead, unit="h")})
    arrs = {"u10": rng.normal(0, 6, (n, nm)), "v10": rng.normal(0, 6, (n, nm)), "gust": np.abs(rng.normal(12, 4, (n, nm)))}
    feats, _ = ensemble_features({"gefs": (cases, arrs)}, "LEMD")
    feats = feats[feats["block"] == "0-24"].reset_index(drop=True)
    d = tmp_path / "gefs"
    d.mkdir()
    emos = {f"LEMD|0-24|{t}": {"theta": [0.5, 1.0, 1.0, 0.5], "models": ["gefs"]} for t in ("xw", "gust")}
    (d / "emos.json").write_text(json.dumps(emos))
    logm = {"LEMD|0-24|E3": Logistic(1e-2).fit(predictors(feats, "E3", "gefs"),
                                               (rng.uniform(size=len(feats)) < 0.4).astype(float)).to_dict(),
            "LEMD|0-24|E3b|notE3": Logistic(1e-2).fit(predictors(feats, "E3b", "gefs"),
                                                      (rng.uniform(size=len(feats)) < 0.3).astype(float)).to_dict()}
    (d / "logistic.json").write_text(json.dumps(logm))
    Xd = net_inputs(feats, "gefs", "full")
    e3 = rng.integers(0, 2, len(Xd))
    Y = np.column_stack([np.abs(rng.normal(5, 2, len(Xd))), np.abs(rng.normal(9, 3, len(Xd))), e3,
                         np.maximum(e3, rng.integers(0, 2, len(Xd)))]).astype(float)
    m = DRN(hidden=(8,), n_seeds=1).fit(Xd.to_numpy(float), np.zeros(len(Xd), int), Y, epochs=2, columns=Xd.columns)
    torch.save(m.state(), d / "net_L2.pt")
    meta = {"best_level": {"LEMD": {"xw": "L1", "gust": "L2", "E3": "L1", "E3b": "L2"}}}
    (d / "meta.json").write_text(json.dumps(meta))
    (tmp_path / "default.json").write_text(json.dumps({"config": "gefs"}))
    out = api.predict(feats, "LEMD", "0-24", models_dir=tmp_path)
    assert len(out) == len(feats)
    mu, sig = E.predict_params([0.5, 1.0, 1.0, 0.5], feats[["gefs_xwg_mean"]].to_numpy(), feats["pool_gefs_xwg_sd"] ** 2)
    np.testing.assert_allclose(out["mu_xw"], mu)
    assert (out["p_E2_15"] >= out["p_E2_20"]).all() and (out["p_E2_20"] >= out["p_E2_25"]).all()
    assert out.loc[~feats["in_window"], "p_E3"].isna().all()
    assert out.loc[feats["in_window"], "p_E3b"].between(0, 1).all()
    assert set(out["level_gust"]) == {"L2"}
    w = feats["in_window"].to_numpy(bool)
    assert (out.loc[w, "p_E3b"] >= out.loc[w, "p_E3"] - 1e-12).all()  # nested events
    for lv in ("L1", "L2"):  # explicit level override
        o = api.predict(feats, "LEMD", "0-24", level=lv, models_dir=tmp_path)
        assert set(o["level_xw"]) == {lv} and (o.loc[w, "p_E3b"] >= o.loc[w, "p_E3"] - 1e-12).all()
    api._load.cache_clear()


def test_optional_guard_keeps_validation_rows_in_refit():
    """AIFS rows of the validation year must stay available to the refit (bug guard):
    hidden only from the selection stage when the training years lack AIFS."""
    from awr.postprocess.walkforward import optional_guard

    it = pd.date_range("2022-01-01", "2026-06-30", freq="D", tz="UTC").repeat(4)
    vt = it + pd.Timedelta(hours=24)
    df = pd.DataFrame({"init_time": it, "valid_time": vt, "aifs_ok": it >= pd.Timestamp("2025-07-01", tz="UTC")})
    sp = yearly_splits(it, vt, [2026])[0]
    sel, fin = optional_guard(df, "gefs+aifs", sp, min_cases=100)
    assert not (sel["aifs_ok"].to_numpy() & sp.val).any()  # training (< 2025) has no AIFS
    assert (fin["aifs_ok"].to_numpy() & sp.refit).sum() == (df["aifs_ok"].to_numpy() & sp.refit).sum()
    assert (fin["aifs_ok"].to_numpy() & sp.test).all() == (df["aifs_ok"].to_numpy() & sp.test).all()
    sp25 = yearly_splits(it, vt, [2025])[0]
    _, fin25 = optional_guard(df, "gefs+aifs", sp25, min_cases=100)
    assert not (fin25["aifs_ok"].to_numpy() & sp25.test).any()  # refit (< 2025) has no AIFS
    s0, f0 = optional_guard(df, "gefs", sp)
    assert s0 is df and f0 is df


# --------------------------------------------------------------------------- phase-2 v2
FAM_CASES = [(5.0, 2.0, 3.0), (1.0, 3.0, 0.5), (-2.0, 1.5, 0.2), (10.0, 4.0, 25.0), (15.0, 1.0, 14.0)]


@pytest.mark.parametrize("family", ["tl", "ln", "sqrt_tn"])
@pytest.mark.parametrize("mu,s,y", FAM_CASES)
def test_family_crps_matches_integration_of_cdf(family, mu, s, y):
    from awr.postprocess import families as FM

    if family == "sqrt_tn":
        mu, s, y = np.sqrt(abs(mu)) + 0.5, s / 4, y
    f = lambda x: (FM.cdf(family, x, mu, s) - (x >= y)) ** 2  # noqa: E731
    hi = float(FM.quantile(family, 1 - 1e-10, mu, s)) + y + 50
    ref = quad(f, 0, y, limit=400)[0] + quad(f, y, hi, limit=400)[0]
    assert float(FM.crps(family, np.array([mu]), np.array([s]), np.array([y]))[0]) == pytest.approx(ref, rel=2e-3, abs=2e-4)
    for q in (0.1, 0.5, 0.9):  # quantile inverts the cdf
        assert float(FM.cdf(family, FM.quantile(family, q, mu, s), mu, s)) == pytest.approx(q, abs=1e-6)


@pytest.mark.parametrize("family", ["tl", "ln"])
def test_family_torch_loss_matches_numpy(family):
    torch = pytest.importorskip("torch")
    from awr.postprocess import families as FM

    mu, s, y = (np.array(a, float) for a in zip(*FAM_CASES))
    t = FM.crps_torch(family, *(torch.tensor(a, dtype=torch.float64) for a in (mu, s, y))).numpy()
    np.testing.assert_allclose(t, FM.crps(family, mu, s, y), rtol=1e-6, atol=1e-9)


def test_threshold_weighted_crps():
    from awr.postprocess import families as FM

    rng = np.random.default_rng(8)
    mu, s, y = rng.uniform(2, 15, 30), rng.uniform(1, 5, 30), rng.uniform(0, 30, 30)
    np.testing.assert_allclose(FM.tw_crps("tn", mu, s, y, 0.0), FM.crps("tn", mu, s, y), rtol=5e-3, atol=1e-3)
    assert (FM.tw_crps("tn", mu, s, y, 20.0) <= FM.crps("tn", mu, s, y) + 1e-6).all()
    x = rng.normal(10, 4, (30, 11))
    tw = FM.tw_crps_ensemble(x, y, 15.0)
    bf = [np.mean(np.abs(np.maximum(xi, 15) - max(yi, 15))) - 0.5 * np.mean(
        np.abs(np.maximum(xi, 15)[:, None] - np.maximum(xi, 15)[None, :])) for xi, yi in zip(x, y)]
    np.testing.assert_allclose(tw, bf, rtol=1e-10)


def test_emos_warm_and_cold_start_reach_same_optimum_and_nonneg():
    rng = np.random.default_rng(9)
    n = 8000
    M = rng.gamma(3.0, 3.0, (n, 2))
    S2 = rng.gamma(2.0, 1.5, n)
    mu = 1.0 + M @ np.array([0.7, 0.4])
    sig = np.sqrt(1.5**2 + 0.8**2 * S2)
    y = truncnorm.rvs(-mu / sig, np.inf, loc=mu, scale=sig, random_state=2)
    cold = E.fit_emos(M, S2, y)
    raw = E.fit_emos(M[:2000], S2[:2000], y[:2000], return_raw=True)[1]  # warm start from a fit on fewer days
    warm = E.fit_emos(M, S2, y, theta0=raw)
    def score(th):
        m, s = E.predict_params(th, M, S2)
        return E.crps_tn(m, s, y).mean()
    assert score(warm) == pytest.approx(score(cold), rel=1e-4)
    # a strongly negative true weight is clipped to >= 0 under nonneg
    y2 = np.maximum(5 + 0.8 * M[:, 0] - 0.6 * M[:, 1] + rng.normal(0, 1, n), 0)
    th = E.fit_emos(M, S2, y2, nonneg=True)
    assert (np.asarray(th[1:3]) >= 0).all()


def test_linear_network_and_nested_event_probabilities():
    pytest.importorskip("torch")
    from awr.postprocess.drn import DRN

    rng = np.random.default_rng(10)
    n = 400
    X = rng.normal(size=(n, 3))
    e3 = (X[:, 0] > 0.5).astype(float)
    Y = np.column_stack([np.abs(4 + 2 * X[:, 0] + rng.normal(0, 1, n)), np.abs(9 + X[:, 1]), e3,
                         np.maximum(e3, X[:, 1] > 0)]).astype(float)
    for hidden in ((), (16,)):
        for fam in ("tn", "tl", "ln", "sqrt_tn"):
            m = DRN(hidden=hidden, n_seeds=1, family=fam, lr=1e-2).fit(X, np.zeros(n, int), Y, epochs=30)
            p = m.predict(X, np.zeros(n, int))
            assert np.isfinite(p["mu_xw"]).all() and (p["sigma_xw"] > 0).all()
            assert (p["p_E3b"] >= p["p_E3"] - 1e-9).all()


def test_diebold_mariano_and_benjamini_hochberg():
    from awr.postprocess.evaluation import bh_qvalues, diebold_mariano

    rng = np.random.default_rng(11)
    dates = np.repeat(pd.date_range("2024-01-01", periods=300, freq="D"), 8)
    a = rng.normal(1, 1, len(dates))
    assert diebold_mariano(a, a + rng.normal(0, 1e-3, len(a)), dates)["dm_p"] > 0.01
    assert diebold_mariano(a, a + 0.5 + rng.normal(0, 1, len(a)), dates)["dm_p"] < 1e-6
    assert diebold_mariano(a, a + 0.5, dates)["dm_stat"] < 0  # a better: negative statistic
    q = bh_qvalues([0.01, 0.04, 0.03, np.nan, 0.5])
    np.testing.assert_allclose(q[[0, 1, 2, 4]], [0.04, 0.04 * 4 / 3, 0.04 * 4 / 3, 0.5])  # step-up monotone
    assert np.isnan(q[3])


def test_pav_and_corp_identity():
    from awr.postprocess.evaluation import corp_decomposition, crps_threshold_decomposition, pav

    np.testing.assert_allclose(pav([0.1, 0.2, 0.3], [1, 0, 1]), [0.5, 0.5, 1.0])
    np.testing.assert_allclose(pav([0.2, 0.2, 0.1], [1, 0, 0]), [0.5, 0.5, 0.0])  # ties pooled
    rng = np.random.default_rng(12)
    p = rng.uniform(size=3000)
    o = (rng.uniform(size=3000) < p**1.5).astype(float)
    d = corp_decomposition(p, o)
    assert d["bs"] == pytest.approx(d["mcb"] - d["dsc"] + d["unc"])
    assert d["mcb"] >= 0 and d["dsc"] >= 0
    assert corp_decomposition(pav(p, o), o)["mcb"] == pytest.approx(0, abs=1e-12)  # PAV is calibrated
    mu, s = rng.uniform(3, 12, 3000), rng.uniform(1, 4, 3000)
    y = np.round(np.maximum(mu + s * rng.normal(size=3000), 0))
    th = np.arange(0.5, 40.5, 1.0)
    ex = np.column_stack([E.prob_exceed_tn(t, mu, s) for t in th])
    dec = crps_threshold_decomposition(ex, y, th)
    assert dec["score"] == pytest.approx(dec["mcb"] - dec["dsc"] + dec["unc"], rel=1e-9)
    assert dec["score"] == pytest.approx(E.crps_tn(mu, s, y).mean(), rel=0.03)


def test_leakage_canary_shuffled_targets_give_no_skill():
    """A network fitted on targets shuffled within the training years must not beat a
    network that only sees an intercept on held-out data (no information path from X)."""
    pytest.importorskip("torch")
    from awr.postprocess.drn import DRN

    rng = np.random.default_rng(14)
    n = 3000
    X = rng.normal(size=(n, 4))
    e3 = (X[:, 0] + rng.normal(0, 0.5, n) > 1).astype(float)
    Y = np.column_stack([np.abs(5 + 3 * X[:, 0] + rng.normal(0, 1, n)), np.abs(9 + 2 * X[:, 1] + rng.normal(0, 1, n)),
                         e3, np.maximum(e3, X[:, 2] > 0)]).astype(float)
    tr, te = np.arange(n) < 2000, np.arange(n) >= 2000
    site = np.zeros(n, int)
    Ys = Y[tr][rng.permutation(tr.sum())]
    shuffled = DRN(hidden=(32,), n_seeds=1, lr=3e-3).fit(X[tr], site[tr], Ys, epochs=20)
    real = DRN(hidden=(32,), n_seeds=1, lr=3e-3).fit(X[tr], site[tr], Y[tr], epochs=20)
    Xn = rng.normal(size=X.shape)  # pure-noise inputs: the no-information reference
    noise = DRN(hidden=(32,), n_seeds=1, lr=3e-3).fit(Xn[tr], site[tr], Y[tr], epochs=20)
    l_sh, l_re = shuffled.validation_loss(X[te], site[te], Y[te]), real.validation_loss(X[te], site[te], Y[te])
    l_n = noise.validation_loss(Xn[te], site[te], Y[te])
    assert l_re < 0.8 * l_n and l_sh > 0.97 * l_n


def test_network_ignores_test_period_observations():
    """Corrupting the observations of the test year leaves the test forecasts unchanged."""
    pytest.importorskip("torch")
    from awr.postprocess.drn import DRN

    rng = np.random.default_rng(15)
    it = pd.date_range("2022-01-01", "2024-12-31", freq="D", tz="UTC").repeat(2)
    vt = it + pd.Timedelta(hours=24)
    n = len(it)
    X = rng.normal(size=(n, 3))
    e3 = (X[:, 0] > 1).astype(float)
    Y = np.column_stack([np.abs(5 + 2 * X[:, 0]), np.abs(9 + X[:, 1]), e3, np.maximum(e3, X[:, 1] > 0)]).astype(float)
    sp = yearly_splits(it, vt, [2024])[0]
    Y2 = Y.copy()
    Y2[sp.test] = 999.0
    Y2[sp.test, 2:] = 1.0
    site = np.zeros(n, int)
    a = DRN(hidden=(8,), n_seeds=1, seed0=3).fit(X[sp.refit], site[sp.refit], Y[sp.refit], epochs=3).predict(X[sp.test], site[sp.test])
    b = DRN(hidden=(8,), n_seeds=1, seed0=3).fit(X[sp.refit], site[sp.refit], Y2[sp.refit], epochs=3).predict(X[sp.test], site[sp.test])
    for k in a:
        np.testing.assert_array_equal(a[k], b[k])


def test_truncated_logistic_gradient_and_weekly_refit_no_lookahead():
    from awr.postprocess import families as FM

    rng = np.random.default_rng(16)
    mu, s, y = rng.uniform(-3, 15, 100), rng.uniform(0.3, 5, 100), rng.uniform(0, 25, 100)
    _, gm, gs = FM.crps_and_grad("tl", mu, s, y)
    h = 1e-6
    np.testing.assert_allclose(gm, (FM.crps("tl", mu + h, s, y) - FM.crps("tl", mu - h, s, y)) / (2 * h), atol=1e-5)
    np.testing.assert_allclose(gs, (FM.crps("tl", mu, s + h, y) - FM.crps("tl", mu, s - h, y)) / (2 * h), atol=1e-5)
    it, vt, m, s2, yy = _synthetic_daily()
    d = pd.Timestamp("2022-03-15", tz="UTC")
    rows = np.flatnonzero(it == d)
    a = E.rolling_emos(it, vt, m[:, None], s2, yy, window_days=None, min_days=10, refit_days=7)
    y2 = yy.copy()
    y2[vt >= d] = 1000.0
    b = E.rolling_emos(it, vt, m[:, None], s2, y2, window_days=None, min_days=10, refit_days=7)
    np.testing.assert_allclose(a[0][rows], b[0][rows], rtol=1e-6)


def test_truncated_logistic_has_no_degenerate_direction():
    """Regression: EMOS fits drifted to mu -> -inf, where the closed form lost precision and
    went negative. With the location floor the CRPS stays >= 0 and is flat in mu there."""
    from awr.postprocess import families as FM

    mu = -np.logspace(0, 19, 40)
    s = np.full(40, 4.0)
    y = np.full(40, 2.0)
    c = FM.crps("tl", mu, s, y)
    assert np.isfinite(c).all() and (c >= 0).all()
    assert c[-1] == pytest.approx(FM.crps("tl", np.array([-FM.TL_A_MAX * 4.0]), s[:1], y[:1])[0])


# --------------------------------------------------------------------------- review round (2026-12-01)
# Reference CRPS values: mpmath quadrature (40 digits) of the survival-function form,
# scratch script kept out of the suite for speed; (family, mu, sigma, y) -> CRPS.
TAIL_REF = {("tn", -8, 1, 0.5): 0.3218720065486007, ("tn", -6, 1, 0): 0.08018159370088572,
            ("tn", -30, 1, 0.01): 0.009363217110023272, ("tn", 5, 0.001, 5.0005): 0.00033140353125474964,
            ("tn", 5, 0.001, 7): 1.9994358104164522, ("tl", -0.005, 0.001, 70): 69.9984955193447,
            ("tl", -8, 1, 0.5): 0.21426553125361267, ("tl", 5, 0.001, 5.0005): 0.0004481539683601455,
            ("sqrt_tn", -9, 1, 1): 0.9593669382723048, ("sqrt_tn", 3, 0.5, 9): 0.7010849310337884,
            ("sqrt_tn", 2, 0.001, 4.001): 0.0010339951733822764, ("ln", 10, 0.01, 10.005): 0.0032984715719789315,
            ("ln", 5, 4, 0.5): 2.6010478825338454}
TW15_REF = {("sqrt_tn", 3, 0.5, 9): 0.0013938382893435625, ("ln", 5, 4, 0.5): 0.0019145598239719958,
            ("tl", -0.005, 0.001, 70): 55.0}


@pytest.mark.parametrize("case", list(TAIL_REF))
def test_crps_far_tail_and_narrow_scale_vs_quadrature(case):
    from awr.postprocess import families as FM

    fam, mu, s, y = case
    a = (np.array([mu], float), np.array([s], float), np.array([y], float))
    assert FM.crps(fam, *a)[0] == pytest.approx(TAIL_REF[case], rel=1e-6)
    assert FM.crps_quantile(fam, *a)[0] == pytest.approx(TAIL_REF[case], rel=1e-5)
    if case in TW15_REF:
        assert FM.tw_crps(fam, *a, 15.0)[0] == pytest.approx(TW15_REF[case], rel=1e-4, abs=1e-12)


def test_truncated_normal_tail_cdf_quantile_and_gradient():
    for mu, s in ((-8.0, 1.0), (-30.0, 1.0), (4.0, 0.001)):
        for q in (0.1, 0.5, 0.9, 0.999):
            x = E.quantile_tn(q, mu, s)
            assert E.cdf_tn(x, mu, s) == pytest.approx(q, abs=1e-9)
    for mu, s, y in ((-8.0, 1.0, 0.5), (-6.0, 1.0, 0.0), (5.0, 0.01, 5.02)):
        _, gm, gs = E.crps_tn_grad(mu, s, y)
        h = 1e-6 * max(s, 1e-3)
        assert gm == pytest.approx((E.crps_tn(mu + h, s, y) - E.crps_tn(mu - h, s, y)) / (2 * h), rel=1e-4, abs=1e-8)
        assert gs == pytest.approx((E.crps_tn(mu, s + h, y) - E.crps_tn(mu, s - h, y)) / (2 * h), rel=1e-4, abs=1e-8)


def test_float32_training_losses_in_the_tail():
    torch = pytest.importorskip("torch")
    from awr.postprocess import families as FM

    for fam in ("tn", "tl", "ln"):
        cases = [c for c in TAIL_REF if c[0] == fam]
        mu, s, y = (np.array(v, float) for v in zip(*[c[1:] for c in cases]))
        t = FM.crps_torch(fam, *(torch.tensor(v, dtype=torch.float32) for v in (mu, s, y)))
        assert t.dtype == torch.float32 and torch.isfinite(t).all()
        np.testing.assert_allclose(t.numpy(), [TAIL_REF[c] for c in cases], rtol=2e-3, atol=1e-5)


def test_placebo_donors_are_earlier_runs_never_self():
    from awr.postprocess.aifs import Z_COLUMNS, placebo_z

    rng = np.random.default_rng(20)
    it = pd.date_range("2025-07-01", "2026-06-30", freq="D", tz="UTC")
    rows = [(s, t, h, l) for s in ("LEMD", "LEMG") for t in it for h, l in ((12, 12), (18, 18))]
    df = pd.DataFrame(rows, columns=["site", "init_time", "hour", "lead_h"])
    df["valid_time"] = df["init_time"] + pd.to_timedelta(df["lead_h"], unit="h")
    for c in Z_COLUMNS:
        df[c] = rng.normal(size=len(df))
    # tag each row's statistics with its run date to trace the donor
    df[Z_COLUMNS[0]] = (df["init_time"] - it[0]).dt.days.astype(float) + 1000 * (df["site"] == "LEMG")
    z = placebo_z(df, seed=3)
    donor_day = z[Z_COLUMNS[0]].to_numpy() - 1000 * (df["site"] == "LEMG").to_numpy()
    own_day = (df["init_time"] - it[0]).dt.days.to_numpy()
    ok = np.isfinite(donor_day)
    assert ok.mean() > 0.95 and not ok[own_day == 0].any()  # first run has no earlier donor
    assert (donor_day[ok] < own_day[ok]).all() and (own_day[ok] - donor_day[ok] <= 60).all()
    assert ((z.loc[ok, Z_COLUMNS[0]].to_numpy() >= 1000) == (df.loc[ok, "site"] == "LEMG").to_numpy()).all()  # same site


def test_aifs_stacking_keeps_nesting():
    from awr.postprocess.aifs import Z_COLUMNS, stacking

    rng = np.random.default_rng(21)
    it = pd.date_range("2025-07-01", "2026-03-31", freq="D", tz="UTC")
    df = pd.DataFrame([(s, t, h) for s in ("LEMD", "LEMG") for t in it for h in (12, 18)],
                      columns=["site", "init_time", "lead_h"])
    df["hour"] = df["lead_h"]
    df["valid_time"] = df["init_time"] + pd.to_timedelta(df["lead_h"], unit="h")
    for c in Z_COLUMNS:
        df[c] = rng.normal(size=len(df))
    x = rng.normal(size=len(df)) + 0.8 * df[Z_COLUMNS[0]].to_numpy()
    e3 = (x > 1.0).astype(float)
    df["E3"], df["E3b"] = e3, np.maximum(e3, (x > 0.2)).astype(float)
    p3 = 1 / (1 + np.exp(-(x - 1.0)))
    p3b = np.maximum(p3, 1 / (1 + np.exp(-(x - 0.2))))
    out = stacking(df, p3, p3b, first="2025-10-01", n_placebo=3)
    a, b = out["E3"], out["E3b"]
    for arm in ("A", "R", "B", "C0", "C2"):
        ok = a[f"p_{arm}"].notna() & b[f"p_{arm}"].notna()
        assert ok.sum() > 500
        assert (b.loc[ok, f"p_{arm}"] >= a.loc[ok, f"p_{arm}"] - 1e-12).all()


def test_event_probabilities_bounded_by_gust_distribution():
    from awr.postprocess.coherence import bound_events, gust_bounds

    assert gust_bounds("LEMD")["E3"] == 10 and gust_bounds("LEMG")["E3b"] == 7
    mu, sg = np.array([5.0, 25.0]), np.array([2.0, 3.0])
    capped, binding = bound_events({"E3": np.array([0.806, 0.5]), "E3b": np.array([0.9, 0.6])}, "tn", mu, sg, "LEMD")
    p10 = E.prob_exceed_tn(10.0, mu, sg)
    assert capped["E3"][0] == pytest.approx(p10[0]) and capped["E3"][1] == 0.5
    assert (capped["E3b"] >= capped["E3"]).all() and binding["E3"] == 0.5


def test_verify_scores_custom_lead_bins_for_every_site():
    """Regression: the bootstrap block ids overwrote the lead-bin labels after the first
    site, so the second site only got the 'all' row."""
    from awr.postprocess.assess import case_scores, verify

    rng = np.random.default_rng(22)
    it = pd.date_range("2024-01-01", periods=300, freq="D", tz="UTC")
    rows = []
    for site in ("LEMD", "LEMG"):
        for t in it:
            for lead in (12, 36, 60):
                rows.append((site, t, lead))
    d = pd.DataFrame(rows, columns=["site", "init_time", "lead_h"])
    n = len(d)
    d["valid_time"] = d["init_time"] + pd.to_timedelta(d["lead_h"], unit="h")
    d["init_date"], d["issue_year"], d["hour"] = d["init_time"].dt.date, 2024, d["valid_time"].dt.hour
    d["block"] = np.where(d["lead_h"] < 24, "a", np.where(d["lead_h"] < 48, "b", "c"))
    d["y_xw"], d["y_gust"] = rng.gamma(3, 2, n), rng.gamma(4, 3, n)
    for t in ("xw", "gust"):
        d[f"clim_crps_{t}"] = 2.0
        for k in ("crps", "pit", "tw15", "tw20", "q10", "q90", "q95", "q99"):
            d[f"L0_{k}_{t}"] = rng.uniform(1, 3, n) if k != "pit" else rng.uniform(size=n)
        d[f"L2_mu_{t}"], d[f"L2_sigma_{t}"], d[f"L2_family_{t}"] = d[f"y_{t}"] + rng.normal(0, 1, n), 2.0, "tn"
    for e in ("E2_15", "E2_20", "E2_25", "E3", "E3b"):
        d[e] = (rng.uniform(size=n) < 0.3).astype(float)
        d[f"wclim_{e}"], d[f"L0_p_{e}"] = 0.3, rng.uniform(size=n)
    d["L2_p_E3"], d["L2_p_E3b"] = rng.uniform(size=n), rng.uniform(size=n)
    for k in range(1, 41):
        d[f"L0_ex{k}_xw"] = np.clip(1 - k / 30, 0, 1)
    v = verify(case_scores(d, levels=("L0", "L2")), "gefs", 1, levels=("L0", "L2"), blocks=["a", "b", "c"])
    sc = v["scores"]
    for site in ("LEMD", "LEMG"):
        assert set(sc.loc[sc["site"] == site, "block"]) == {"a", "b", "c", "all"}


def test_bh_family_excludes_primary_and_unreportable():
    from awr.postprocess.assess import bh_family

    d = pd.DataFrame({"primary": [True, False, False, False], "reportable": [True, True, False, True],
                      "dm_p": [0.001, 0.01, 0.02, 0.04]})
    q = bh_family(d)
    assert np.isnan(q[0]) and np.isnan(q[2])
    np.testing.assert_allclose(q[[1, 3]], [0.02, 0.04])


def test_diebold_mariano_uses_calendar_lags():
    from awr.postprocess.evaluation import diebold_mariano

    rng = np.random.default_rng(23)
    days = pd.date_range("2024-01-01", periods=400, freq="D")
    x = rng.normal(0.1, 1, 400)
    full = diebold_mariano(x, np.zeros(400), days)
    keep = np.arange(400) % 10 != 0  # 10 % of the dates missing
    gap = diebold_mariano(x[keep], np.zeros(keep.sum()), days[keep])
    # the same series with gaps: lags are not shifted across the holes (no artificial
    # autocorrelation): the statistic stays close to the i.i.d. value
    se_iid = np.std(x[keep]) / np.sqrt(keep.sum())
    assert gap["dm_stat"] == pytest.approx(x[keep].mean() / se_iid, rel=0.2)
    assert full["n_days"] == 400 and gap["n_days"] == keep.sum()


def test_persistence_anchor_strictly_before_availability():
    from awr import pipeline as Pp
    from awr.postprocess.features import persistence_anchor

    assert persistence_anchor(Pp.LATENCY_H["gefs"]) == 3  # GEFS at 06:00: the 06 UTC METAR is not in hand
    assert persistence_anchor(Pp.LATENCY_H["ifs"]) == 6  # IFS/AIFS at 07:40


# --------------------------------------------------------------------------- secondary levels
def test_secondary_cdf_grid_and_pinball_match_exact_crps():
    from awr.postprocess import families as FM
    from awr.postprocess import secondary as SEC

    rng = np.random.default_rng(30)
    mu, s = rng.uniform(2, 20, 300), rng.uniform(0.5, 5, 300)
    y = np.maximum(mu + s * rng.normal(size=300), 0)
    exact = FM.crps("tn", mu, s, y)
    g = SEC.cdf_grid_columns("x", "xw", SEC.param_cdf_grid(np.full(300, "tn", object), mu, s), y)
    np.testing.assert_allclose(g["x_crps_xw"], exact, rtol=2e-3, atol=2e-4)
    np.testing.assert_allclose(g["x_tw15_xw"], FM.tw_crps("tn", mu, s, y, 15.0), rtol=5e-3, atol=5e-4)
    np.testing.assert_allclose(g["x_pit_xw"], FM.cdf("tn", y, mu, s), atol=2e-3)
    q = FM.quantile("tn", SEC.QGB_LEVELS[None, :], mu[:, None], s[:, None])
    pin = SEC.quantile_columns("x", "xw", q, y)["x_crps_xw"]
    assert pin.mean() == pytest.approx(exact.mean(), rel=0.03)  # 20-level approximation


def test_bma_recovers_bias_and_spread():
    from awr.postprocess import secondary as SEC

    rng = np.random.default_rng(31)
    n, m = 4000, 20
    truth = rng.gamma(4, 3, n)
    x = (truth[:, None] - 2.0) / 0.8 + rng.normal(0, 0.5, (n, m))  # biased members
    y = truth + rng.normal(0, 2.0, n)
    (coef,), w, s = SEC._bma_fit(y, [x])
    assert coef[1] == pytest.approx(0.8, abs=0.05) and coef[0] == pytest.approx(2.0, abs=0.4)
    assert 1.5 < s < 2.6 and w[0] == pytest.approx(1.0)


def test_iso_is_monotone_nested_and_fitted_on_validation_only():
    from awr.postprocess import secondary as SEC

    rng = np.random.default_rng(32)
    def frame(year, n=3000):
        p = rng.uniform(size=n)
        o = (rng.uniform(size=n) < p ** 2).astype(float)  # miscalibrated: true prob p^2
        d = pd.DataFrame({"site": "LEMD", "issue_year": year, "E3": o, "E3b": np.maximum(o, rng.uniform(size=n) < 0.3)})
        for lv in ("L1", "L1c", "L2"):
            d[f"{lv}_p_E3"], d[f"{lv}_p_E3b"] = p, np.maximum(p, 0.3)
            d[f"{lv}_family_gust"], d[f"{lv}_mu_gust"], d[f"{lv}_sigma_gust"] = "tn", 20.0, 3.0
        return d
    val = frame(2023).assign(val_for_test_year=2024)
    test = frame(2024)
    out = SEC.iso(val, test, [2024])["cols"]
    p = test["L2_p_E3"].to_numpy()
    r = out["ISO_p_E3"].to_numpy()
    order = np.argsort(p)
    assert (np.diff(r[order]) >= -1e-12).all()
    assert np.mean((r - p ** 2) ** 2) < np.mean((p - p ** 2) ** 2) / 5  # recalibrated towards p^2
    assert (out["ISO_p_E3b"] >= out["ISO_p_E3"] - 1e-12).all()


def _phase2_script():
    import importlib.util
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "scripts"
    sys.path.insert(0, str(root))
    spec = importlib.util.spec_from_file_location("phase2_postprocess", root / "phase2_postprocess.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_selection_audit_passes_walk_forward_and_catches_leaks():
    M = _phase2_script()
    it = pd.date_range("2020-01-01", "2023-12-31", freq="D", tz="UTC")
    df = pd.DataFrame({"init_time": it, "valid_time": it + pd.Timedelta(hours=60), "site": "LEMD", "lead_h": 60})
    splits = yearly_splits(df["init_time"], df["valid_time"], [2022, 2023])
    choices = pd.DataFrame({"level": ["L1", "L1"], "test_year": [2022, 2023], "family": ["tn", "tl"]})
    a = M.selection_audit(df, splits, choices, "gefs")
    assert a[["train_before_val", "val_before_test", "refit_before_test", "no_overlap"]].all().all()
    assert list(a["n_choices"]) == [1, 1] and a["choices"].iloc[1] == "L1/tl"
    # the embargo purge: runs issued late in December whose valid time crosses into the test year are out
    assert a["refit_valid_max"].iloc[0] < pd.Timestamp("2022-01-01", tz="UTC")
    leaky = [s._replace(refit=s.refit | s.test) if hasattr(s, "_replace") else s for s in splits]
    import dataclasses

    if dataclasses.is_dataclass(splits[0]):
        leaky = [dataclasses.replace(s, refit=s.refit | s.test) for s in splits]
    with pytest.raises(SystemExit):
        M.selection_audit(df, leaky, choices, "gefs")


def test_df_fingerprint_changes_with_labels():
    M = _phase2_script()
    it = pd.date_range("2024-01-01", periods=50, freq="D", tz="UTC")
    df = pd.DataFrame({"site": "LEMG", "init_time": it, "valid_time": it, "lead_h": 9, "xw": np.arange(50.0)})
    f0 = M.df_fingerprint(df)
    df.loc[3, "xw"] = 99.0
    assert M.df_fingerprint(df) != f0
