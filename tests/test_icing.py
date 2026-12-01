"""Tests of awr.icing (phase 4): membership functions, labels, colocation, climatology, AUC and bootstrap.

No disk fixture is used and every numerical library runs on one thread (fast and sandbox-safe)."""

import os

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_v, "1")

from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402

import awr.icing as I  # noqa: E402
from awr.physics import thermo  # noqa: E402
from awr.verify import economic_value, roc_auc  # noqa: E402


# ------------------------------------------------------------------------------------- physics / indices
def test_fip_membership_knots():
    np.testing.assert_allclose(
        I.tmap([-30, -25, -16.5, -8, -6, -4, -1, 0, 5]), [0, 0, 0.5, 1, 1, 1, 0.5, 0, 0], atol=1e-12
    )
    np.testing.assert_allclose(I.rhmap([0, 30, 45, 60, 95, 100]), [0, 0, 0.05, 0.1, 1, 1], atol=1e-12)
    assert np.isnan(I.fip_potential(np.nan, 90))
    assert I.fip_potential(-6, 100) == pytest.approx(1.0)
    assert I.fip_potential(-10, 90) == pytest.approx((15 / 17) * 0.787)


def test_sp_score_is_ordinal_and_nested():
    t = np.array([-25, -18, -10, -10, -1, 1, np.nan])
    rh = np.array([90, 60, 60, 70, 90, 90, 90])
    np.testing.assert_array_equal(I.sp_score(t, rh)[:6], [0, 1, 1, 2, 1, 0])
    assert np.isnan(I.sp_score(t, rh)[6])


def test_flight_level_pressure_against_isa_table():
    # ICAO standard atmosphere: 5 000 ft 843.1 hPa, 10 000 ft 696.8 hPa, 24 000 ft 392.7 hPa
    p = thermo.flight_level_to_pressure(np.array([50, 100, 240])) / 100
    np.testing.assert_allclose(p, [843.1, 696.8, 392.7], atol=0.15)


def test_strata_helpers():
    assert list(I.band_of([850, 800, 700, 650, 600, 500, 450, 400, 399, 851])) == [
        "850-700",
        "850-700",
        "700-600",
        "700-600",
        "600-500",
        "500-400",
        "500-400",
        "500-400",
        None,
        None,
    ]
    assert list(I.region_of([40, 40, 40, 30, 40, 30], [-120, -110, -95, -95, -80, -80])) == list(I.REGIONS)
    hs = I.hour_slot(pd.to_datetime(["2024-01-01 23:10", "2024-01-01 05:01", "2024-01-01 13:00"], utc=True))
    assert list(hs) == [0, 6, 12]
    assert list(I.aircraft_class(["B738", "PC12", "C172", "ZZZZ", None])) == [
        "jet",
        "turboprop",
        "piston",
        "other",
        "other",
    ]


def test_event_labels():
    lab = pd.DataFrame(
        {"ice_int": ["NEG", "TRACE", "LGT", "MOD", "SEV", "UNK"], "ice_rank": [0, 1, 2, 3, 4, np.nan]}
    )
    out = I.add_event_labels(lab)
    np.testing.assert_array_equal(out["mog"].to_numpy(), [0, np.nan, np.nan, 1, 1, np.nan])
    np.testing.assert_array_equal(out["any"].to_numpy(), [0, 1, 1, 1, 1, np.nan])


# ------------------------------------------------------------------------------------------- colocation
def _points(t_profile_k, rh=95.0, init="2024-01-01"):
    rows = []
    it = pd.Timestamp(init, tz="UTC")
    for m in range(31):
        for lev, t in zip(I.LEVELS_HPA, t_profile_k):
            q = float(thermo.q_from_vapour_pressure(thermo.e_sat_liquid(t) * rh / 100, lev * 100))
            rows.append(
                {
                    "init_time": it,
                    "lead_h": 24,
                    "valid_time": it + pd.Timedelta(hours=24),
                    "member": m,
                    "ilat": 100,
                    "ilon": 520,
                    "level_hpa": lev,
                    "t": t + 0.1 * m,
                    "rh": rh,
                    "q": q,
                    "icip": np.nan if lev == 850 else 0.5,
                    "icsev": np.nan if lev == 850 else 2.0,
                }
            )
    return pd.DataFrame(rows)


def test_colocate_month_interpolates_and_never_needs_labels():
    t_prof = np.array([270.0, 268.0, 263.0, 258.0, 250.0, 242.0, 230.0])
    pts = _points(t_prof)
    pos = pd.DataFrame(
        {
            "rid": [1, 2, 3],
            "valid": pd.to_datetime(["2024-01-02 00:30", "2024-01-02 01:30", "2024-01-02 03:00"], utc=True),
            "lat": [40.1, 40.0, 40.0],
            "lon": [-100.1, -100.0, -100.0],
            "fl_ft": [10000.0, 5000.0, 10000.0],
            "p_hpa": [700.0, 830.0, 700.0],
            "aircraft": ["B738", "PC12", "C172"],
        }
    )
    m = I.match_valid_times(pos, pts[["init_time", "lead_h", "valid_time"]].drop_duplicates())
    assert list(m["rid"]) == [1, 2]  # 3 h away is outside the +-2 h of the extraction
    assert set(m.columns).isdisjoint({"ice_int", "ice_rank", "mog", "any"})
    f = I.colocate_month(pts, m).set_index("rid")
    assert f.loc[1, "ctrl_t"] == pytest.approx(263.0 - 273.15, abs=1e-4)  # on the 700 hPa level
    assert f.loc[1, "ens_t_mean"] == pytest.approx(263.0 + 1.5 - 273.15, abs=1e-4)
    assert f.loc[1, "ctrl_rhw"] == pytest.approx(95.0, abs=0.01)
    assert f.loc[1, "ctrl_icip"] == pytest.approx(0.5)
    assert np.isnan(f.loc[2, "ctrl_icip"])  # 830 hPa: below the lowest ICIP level (800)
    assert f.loc[1, "n_members"] == 31
    # neighbours were not extracted: the 3 x 3 maximum equals the centre
    assert f.loc[1, "nb_max_ens_pot_mean"] == pytest.approx(f.loc[1, "ens_pot_mean"])


def test_scope_positions_have_no_intensity():
    df = pd.DataFrame(
        {
            "valid": pd.to_datetime(["2024-01-01 00:00"] * 3, utc=True),
            "lat": [40.0, 40.0, 60.0],
            "lon": [-100.0, -100.0, -100.0],
            "fl_ft": [10000.0, 30000.0, 10000.0],
            "dup": [False] * 3,
            "aircraft": ["B738"] * 3,
            "ice_int": ["MOD", "NEG", "NEG"],
            "ice_rank": [3.0, 0.0, 0.0],
        }
    )
    pos, lab = I.scope_from_frames({"2024-01": df})
    assert len(pos) == 1 and lab["mog"].tolist() == [1.0]  # FL300 and 60 N are out of scope
    assert not {"ice_int", "ice_rank", "mog", "any"} & set(pos.columns)


# ------------------------------------------------------------------------------------------ climatology
def test_walk_forward_climatology_uses_only_the_past():
    rng = np.random.default_rng(0)
    n = 400
    t = pd.Timestamp("2024-01-01", tz="UTC") + pd.to_timedelta(rng.uniform(0, 60, n), unit="D")
    hist = pd.DataFrame(
        {"valid": t, "p_hpa": 700.0, "lat": 40.0, "lon": -100.0, "mog": rng.integers(0, 2, n).astype(float)}
    )
    cases = pd.DataFrame(
        {
            "init_time": [pd.Timestamp("2024-01-01", tz="UTC"), pd.Timestamp("2024-02-01", tz="UTC")],
            "valid_time": [pd.Timestamp("2024-01-02", tz="UTC"), pd.Timestamp("2024-02-02", tz="UTC")],
            "p_hpa": 700.0,
            "lat": 40.0,
            "lon": -100.0,
        }
    )
    c1 = I.walk_forward_climatology(hist, cases)
    assert c1[0] == pytest.approx(0.5)  # nothing before the first init
    future = hist["valid"] >= pd.Timestamp("2024-02-01", tz="UTC")
    h2 = hist.copy()
    h2.loc[future, "mog"] = 1 - h2.loc[future, "mog"]
    np.testing.assert_allclose(I.walk_forward_climatology(h2, cases), c1)


# ----------------------------------------------------------------------------------------- verification
def test_weighted_auc_matches_verify_and_weights():
    rng = np.random.default_rng(1)
    s = np.round(rng.normal(size=300), 1)  # ties
    y = (rng.uniform(size=300) < 1 / (1 + np.exp(-s))).astype(float)
    assert I.weighted_auc(s, y) == pytest.approx(roc_auc(s, y))
    w = rng.integers(0, 3, 300)
    rep = np.repeat(np.arange(300), w)
    assert I.weighted_auc(s, y, w) == pytest.approx(roc_auc(s[rep], y[rep]))


def test_bootstrap_auc_draws_and_pairs():
    rng = np.random.default_rng(2)
    n = 600
    blocks = np.repeat(np.arange(30), 20)
    y = rng.integers(0, 2, n).astype(float)
    a = y + rng.normal(0, 1, n)
    b = rng.normal(0, 1, n)
    W, inv, nb = I.boot_weights(blocks, 50, 0)
    d = I.auc_draws(a, y, W, inv, nb)
    for k in range(3):
        assert d[k] == pytest.approx(I.weighted_auc(a, y, W[k][inv]))
    res = I.bootstrap_auc(
        {"a": a, "a2": a.copy(), "b": b}, y, blocks, pairs=[("a", "b"), ("a", "a2")], n_boot=300
    )
    assert res["diff"]["a-a2"]["d"] == 0 and res["diff"]["a-a2"]["lo"] == 0
    assert (
        res["diff"]["a-b"]["lo"] > 0 and res["ci"]["a"]["lo"] < res["ci"]["a"]["auc"] < res["ci"]["a"]["hi"]
    )


def test_roc_and_value_helpers():
    s = np.array([0.9, 0.8, 0.7, 0.2, 0.1])
    y = np.array([1, 0, 1, 0, 0])
    assert I.pody_at_podn(s, y, 1.0) == pytest.approx(0.5)
    assert I.pody_at_podn(s, y, 2 / 3) == pytest.approx(1.0)
    assert I.value_from_rates(1.0, 0.0, 0.1, 0.3) == pytest.approx(1.0)
    rng = np.random.default_rng(3)
    p = rng.uniform(size=400)
    o = (rng.uniform(size=400) < p).astype(float)
    alphas = np.array([0.1, 0.3, 0.5, 0.7])
    ref = economic_value(p, o, alphas)["v_envelope"].to_numpy()
    np.testing.assert_allclose(I.value_envelope(p, o, o.mean(), alphas), ref, atol=1e-12)


def test_simplex_grid():
    g = I.simplex_grid(3, 0.1)
    assert len(g) == 66 and np.allclose(g.sum(axis=1), 1)


# ---------------------------------------------------------------------------------------------- models
def test_models_learn_a_simple_signal():
    pytest.importorskip("torch")
    pytest.importorskip("sklearn")
    import torch
    from threadpoolctl import threadpool_limits

    torch.set_num_threads(1)
    rng = np.random.default_rng(4)
    n = 900
    X = pd.DataFrame({"a": rng.normal(size=n), "b": rng.normal(size=n)})
    # deterministic, strong signal: the sign of a, blurred by a little of b (AUC of the truth about 0.97)
    y = (X["a"] + 0.25 * X["b"] > 0).astype(float).to_numpy()
    site = rng.integers(0, len(I.REGIONS), n)
    tr, va = slice(0, 600), slice(600, None)
    with threadpool_limits(1):
        lg = I.fit_logistic(X.iloc[tr], y[tr], 1e-3)
        assert I.weighted_auc(lg.predict_proba(X.iloc[va]), y[va]) > 0.75
        gb = I.GBM(backend=I.gbm_backend(), max_iter=30).fit(X.iloc[tr], y[tr], X.iloc[va], y[va])
        assert 1 <= gb.best_iter <= 30 and I.weighted_auc(gb.predict_proba(X.iloc[va]), y[va]) > 0.7
        net = I.NetClassifier(hidden=(8,), n_seeds=2, max_epochs=8, patience=3, batch=128, lr=1e-2).fit(
            X.iloc[tr], site[tr], y[tr], X.iloc[va], site[va], y[va]
        )
        p, ps = net.predict_proba(X.iloc[va], site[va], per_seed=True)
    assert ps.shape == (2, 300) and I.weighted_auc(p, y[va]) > 0.7


# ------------------------------------------------------------------------------------------ product text
def test_spain_figure_carries_the_fixed_sentence():
    assert I.SPAIN_SENTENCE == "skill measured over the US against PIREPs; not verified over Spain"
    src = (Path(__file__).resolve().parent.parent / "scripts" / "phase4_icing.py").read_text()
    body = src.split("def _route_panels")[1].split("\ndef ")[0]
    assert "I.SPAIN_SENTENCE" in body


def test_sp92_label_stays_honest():
    from awr.physics import icing as phys

    assert phys.SP92_VERIFIED_AGAINST_PRIMARY is False and "NOT verified" in I.SP92_LABEL


def test_split_embargo_at_the_boundaries():
    it = pd.to_datetime(
        ["2023-12-31", "2023-12-31", "2024-06-01", "2024-12-31", "2025-01-11"], format="%Y-%m-%d", utc=True
    )
    vt = pd.to_datetime(
        ["2023-12-31 18:00", "2024-01-01 00:00", "2024-06-02 00:00", "2025-01-01 00:00", "2025-01-12 00:00"],
        format="%Y-%m-%d %H:%M",
        utc=True,
    )
    assert list(I.assign_split(it, vt)) == ["train", "embargo_train", "val", "embargo_test", "test"]


def test_layout_checker_flags_clipping_and_overlap():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "phase4_icing", Path(__file__).resolve().parent.parent / "scripts" / "phase4_icing.py"
    )
    S = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(S)
    plt = S._style()
    fig = plt.figure(figsize=(6, 4))
    fig.add_axes([0.1, 0.1, 0.5, 0.8]).set_title("a title " * 12)
    fig.add_axes([0.4, 0.1, 0.5, 0.8])
    probs = S.layout_problems(fig)
    assert any("clipped" in p for p in probs) and any("axes 0 overlaps axes 1" in p for p in probs)
    plt.close(fig)


def test_report_time_embargo_is_a_guard():
    it = pd.to_datetime(["2023-12-30", "2024-12-30", "2024-06-01"], format="%Y-%m-%d", utc=True)
    vt = pd.to_datetime(
        ["2023-12-31 18:00", "2024-12-31 18:00", "2024-06-02 00:00"], format="%Y-%m-%d %H:%M", utc=True
    )
    # reports within the +-2 h tolerance of an 18 UTC valid time cannot cross midnight: no change
    rt = vt + pd.Timedelta(hours=2)
    assert list(I.assign_split(it, vt, rt)) == list(I.assign_split(it, vt)) == ["train", "val", "val"]
    # a (hypothetical) report after the boundary is embargoed even if its valid time is not
    rt2 = vt + pd.Timedelta(hours=7)
    assert list(I.assign_split(it, vt, rt2)) == ["embargo_train", "embargo_test", "val"]
