"""Phase 3 (fog / LVP): parser, nights, observation cut-off, ensemble features, references,
nested models, scores, the closed test labels, the split embargo, the freeze checks and the
walk-forward canaries.

No pytest ``tmp_path``: scratch directories come from ``tempfile`` (set ``TMPDIR`` to choose
where); every numerical library runs on one thread and ``MPLCONFIGDIR`` is set before
matplotlib can load."""

import os
import tempfile

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_v, "1")
os.environ.setdefault("MPLCONFIGDIR", os.path.join(tempfile.gettempdir(), "awr-mplconfig"))

import importlib.util  # noqa: E402
import json  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402
from threadpoolctl import threadpool_limits  # noqa: E402

from awr import fog  # noqa: E402
from awr import fog_models as fm  # noqa: E402
from awr import fog_pipeline as fp  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
threadpool_limits(1)


@pytest.fixture
def scratch():
    with tempfile.TemporaryDirectory(prefix="awr-fog-") as d:
        yield Path(d)


def _script(name="phase3_fog"):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def small_grids(monkeypatch):
    """Small hyper-parameter grids keep the synthetic model tests fast."""
    monkeypatch.setitem(fm.GRIDS, "logit", [{"l2": 1e-3}, {"l2": 0.1}])
    monkeypatch.setitem(fm.GRIDS, "hgb", [fm.GRIDS["hgb"][0]])
    monkeypatch.setitem(fm.GRIDS, "mlp", [{"hidden": (8,), "weight_decay": 1e-3}])
    monkeypatch.setattr(fm, "HGB_MAX_ITER", 40)
    monkeypatch.setattr(fm, "N_THREADS", 1)


def _audit():
    spec = importlib.util.spec_from_file_location("audit_phase3", ROOT / "scripts" / "audit_phase3.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["audit_phase3"] = mod
    spec.loader.exec_module(mod)
    return mod


METARS = [
    "LEMD 010600Z 00000KT 0150 R32L/0200N R18R/P2000 FG VV001 03/03 Q1030 NOSIG",
    "LEMD 010630Z VRB02KT 0600 R32L/0550V0800U BCFG BKN002 03/02 Q1030 BECMG 2000",
    "LEMD 010700Z 36003KT 2000 BR OVC004 M01/M02 Q1031",
    "LEMG 010700Z 29004KT 250V330 0700 FG SCT001 12/12 Q1020",
    "LEMD 011200Z 27010KT CAVOK 12/M03 Q1020 NOSIG",
    "LEDA 010600Z AUTO 00000KT 0100NDV R31/0125 FG VV/// 01/01 Q1033",
    "LEMD 010600Z 27005MPS 9999 FEW020 10/05 Q1015 TEMPO 0800 FG",
    "LEMD 010600Z 27005KT 4000 BR SCT010 10/09 Q1015 RMK OVC001",
]


# --------------------------------------------------------------------------- parser
def test_parse_reports_fields():
    p = fog.parse_reports(METARS)
    assert p.vis_m.tolist()[:5] == [150, 600, 2000, 700, 9999]
    assert p.rvr_n.tolist()[:2] == [2, 1] and p.rvr_min.tolist()[:2] == [200, 550]
    assert p.ceil_ft.tolist()[:3] == [100, 200, 400] and np.isnan(p.ceil_ft[3])
    assert p.fg.tolist()[:4] == [True, True, False, True] and p.br[2]
    assert (p.temp_c[2], p.dewp_c[2]) == (-1, -2)
    assert p.wspd_kt[0] == 0 and p.wspd_kt[2] == 3
    assert p.auto[5] and not p.auto[0]
    assert p.vis_m[5] == 100 and np.isnan(p.ceil_ft[5])  # VV/// has no height
    assert p.vis_m[6] == 9999 and not p.fg[6]  # the TREND is cut
    assert p.wspd_kt[6] == pytest.approx(5 * 1.943844)
    assert np.isnan(p.ceil_ft[7])  # RMK is cut


def test_parser_agrees_with_audit_parser():
    audit = _audit()
    new = fog.parse_reports(METARS)
    for i, t in enumerate(METARS):
        old = audit.parse_report(t, False)
        for c in ("vis_m", "rvr_n", "rvr_min", "ceil_ft", "fg", "br"):
            a, b = old[c], new[c][i]
            assert (a == b) or (pd.isna(a) and pd.isna(b)), (t, c, a, b)


def test_report_events_aip_rules():
    rep = pd.DataFrame(
        {
            "vis_m": [700, 1000, 2000, 800, 9999],
            "rvr_n": [0, 1, 0, 0, 1],
            "rvr_min": [np.nan, 700, np.nan, np.nan, 600],
            "ceil_ft": [np.nan, np.nan, 200, np.nan, 300],
        }
    )
    md = fog.report_events(rep, "LEMD")
    assert md.lvp.tolist() == [True, True, True, False, True]
    mg = fog.report_events(rep, "LEMG")
    assert mg.lvp.tolist() == [True, False, False, True, False]  # LEMG: vis <= 800 without RVR, RVR <= 550
    assert md.v1500.tolist() == [True, True, False, True, False]
    assert "lvp" not in fog.report_events(rep, "LEDA")


# --------------------------------------------------------------------------- nights
def _reports(times, vis, site="LEDA", ceil=None):
    t = pd.to_datetime(times, utc=True)
    rep = pd.DataFrame(
        {
            "valid": t,
            "vis_m": np.asarray(vis, float),
            "rvr_n": 0,
            "rvr_min": np.nan,
            "ceil_ft": np.nan if ceil is None else ceil,
            "temp_c": 5.0,
            "dewp_c": 4.0,
            "wspd_kt": 2.0,
        }
    )
    return pd.concat([rep, fog.report_events(rep, site)], axis=1)


def _half_hourly(day, n_hours=12, vis=9999.0):
    return [pd.Timestamp(day) + pd.Timedelta(minutes=30 * i) for i in range(2 * n_hours)], [vis] * (
        2 * n_hours
    )


def test_night_table_events_and_completeness():
    t1, v1 = _half_hourly("2021-01-10")
    v1[10] = 500.0  # one report < 550 at 05:00
    t2, v2 = _half_hourly("2021-01-11", n_hours=9)  # only 9 hours: not usable
    v2[3] = v2[4] = 1200.0  # two consecutive reports < 1500
    t3 = [pd.Timestamp("2021-01-12 13:00")]  # after the window: ignored
    rep = _reports(t1 + t2 + t3, v1 + v2 + [100.0])
    nt = fog.night_table(rep, "LEDA", "2021-01-10", "2021-01-12")
    assert nt.loc["2021-01-10", ["v1500", "v800", "v550"]].tolist() == [1, 1, 1]
    assert nt.loc["2021-01-10", "v550_2"] == 0
    assert nt.loc["2021-01-11", "v1500_2"] == 1 and not nt.loc["2021-01-11", "ok"]
    assert (
        nt.loc["2021-01-10", "ok"] and nt.loc["2021-01-12", "v1500"] == 0 and not nt.loc["2021-01-12", "ok"]
    )


# --------------------------------------------------------------------------- observation cut-off
def test_obs_state_ignores_reports_after_cutoff():
    t, v = [], []
    for d in pd.date_range("2021-01-01", "2021-01-05"):
        tt, vv = _half_hourly(d, n_hours=24)
        t += tt
        v += vv
    rep = _reports(t, v)
    days = pd.date_range("2021-01-02", "2021-01-04")
    cols = ["valid", "vis_m", "rvr_n", "rvr_min", "ceil_ft", "temp_c", "dewp_c", "wspd_kt"]

    def rebuild(r):
        return pd.concat([r[cols], fog.report_events(r, "LEDA")], axis=1)

    for issue, cut in (("morning", 7.0), ("evening", 17.5)):
        base = fog.obs_state(rep, "LEDA", days, issue)
        for d in days:
            c = pd.Timestamp(d, tz="UTC") + pd.Timedelta(hours=cut)
            bad = rep.copy()
            bad.loc[bad.valid > c, ["vis_m", "temp_c", "dewp_c", "wspd_kt", "ceil_ft"]] = [
                100.0,
                1.0,
                1.0,
                0.0,
                100.0,
            ]
            new = fog.obs_state(rebuild(bad), "LEDA", [d], issue)
            pd.testing.assert_frame_equal(base.loc[[d]], new)
            # corrupting the report AT the cut-off does change it (the test has power)
            bad2 = rep.copy()
            bad2.loc[bad2.valid == c, "vis_m"] = 100.0
            assert not fog.obs_state(rebuild(bad2), "LEDA", [d], issue).equals(base.loc[[d]])


def test_obs_state_partial_night_and_hours_since_fog():
    rep = _reports(
        ["2021-01-02 05:00", "2021-01-02 06:30", "2021-01-02 08:00", "2021-01-02 17:00"],
        [400, 9999, 300, 9999],
    )
    m = fog.obs_state(rep, "LEDA", ["2021-01-02"], "morning").iloc[0]
    e = fog.obs_state(rep, "LEDA", ["2021-01-02"], "evening").iloc[0]
    assert m.state_v550 == 1 and m.obs_hsince_fog == pytest.approx(2.0)
    assert e.state_v550 == 1 and e.obs_hsince_fog == pytest.approx(9.5)
    assert m.obs_logvis12 == pytest.approx(np.log10(400))


# --------------------------------------------------------------------------- ensemble features
def _ens(model, n_init=2, n_mem=4, rh=None, wind=1.0, ceil=None):
    rows = []
    for i in range(n_init):
        for L in range(0, 79, 3):
            for m in range(n_mem):
                r = {
                    "init_time": pd.Timestamp("2021-01-01", tz="UTC") + pd.Timedelta(days=i),
                    "lead_h": L,
                    "member": m,
                    "temperature_2m": 5.0,
                    "wind_u_10m": wind,
                    "wind_v_10m": 0.0,
                    "total_cloud_cover_atmosphere": 10.0,
                }
                if model == "ifs":
                    r["dew_point_temperature_2m"] = 5.0 if (m == 0 and 24 <= L <= 36) else 0.0
                    r["temperature_850hpa"] = 8.0
                else:
                    r["relative_humidity_2m"] = 100.0 if (m < 2 and 24 <= L <= 36) else 70.0
                    r["geopotential_height_cloud_ceiling"] = 650.0 if (m == 0 and L == 30) else 20000.0
                    r["pressure_surface"] = 94000.0
                    r["pressure_reduced_to_mean_sea_level"] = 101500.0
                    r["downward_long_wave_radiation_flux_surface"] = 250.0
                    r["precipitable_water_atmosphere"] = 10.0
                rows.append(r)
    return pd.DataFrame(rows)


def test_ensemble_night_features(monkeypatch):
    monkeypatch.setitem(fog.N_MEMBERS, "ifs", 4)
    monkeypatch.setitem(fog.N_MEMBERS, "gefs", 4)
    f = fog.ensemble_night_features(_ens("ifs"), "ifs")
    n1 = f[f.night_k == 1].iloc[0]
    assert n1.ifs_l0 == pytest.approx(0.25)  # one member of four saturated with 1 m/s wind
    assert n1.ifs_rhmax == pytest.approx((100 + 3 * fog.rh_from_t_td(5.0, 0.0)) / 4)
    assert n1.ifs_inv850 == pytest.approx(3.0) and n1.ifs_wspd == pytest.approx(1.0)
    assert f[f.night_k == 2].iloc[0].ifs_l0 == 0  # the saturation is only in N1's window
    g = fog.ensemble_night_features(_ens("gefs", wind=5.0), "gefs")
    g1 = g[g.night_k == 1].iloc[0]
    zs = fog.model_surface_height(94000.0, 101500.0, 5.0)
    assert 600 < zs < 700  # ceiling 650 m ASL is < 300 ft above this ground
    assert g1.gefs_ceil300 == pytest.approx(0.25) and g1.gefs_l0 == 0  # 5 m/s: no L0
    assert g1.gefs_l0g == pytest.approx(0.25) and g1.gefs_rh95 == pytest.approx(0.5)


def test_magnus_roundtrip():
    t, td = np.array([-5.0, 5.0, 20.0]), np.array([-8.0, 2.0, 10.0])
    np.testing.assert_allclose(fog.td_from_t_rh(t, fog.rh_from_t_td(t, td)), td, atol=1e-9)


# --------------------------------------------------------------------------- references
def _nights(seed=0):
    idx = pd.date_range("2012-01-01", "2024-06-30", freq="D", name="night")
    rng = np.random.default_rng(seed)
    y = (rng.random(len(idx)) < np.where(idx.month.isin([11, 12, 1]), 0.2, 0.02)).astype(float)
    return pd.DataFrame({"ok": True, "v800": y}, index=idx)


def test_climatology_is_walk_forward():
    nt = _nights()
    tn = pd.date_range("2022-10-01", "2023-03-31")
    base = fog.walk_forward_climatology(nt, "v800", tn)
    bad = nt.copy()
    bad.loc[bad.index >= "2022-07-01", "v800"] = 1.0  # corrupt the test season and later
    np.testing.assert_array_equal(base, fog.walk_forward_climatology(bad, "v800", tn))
    dec = nt[(nt.index < "2022-07-01") & (nt.index.month == 12)].v800.mean()
    assert base[tn.get_loc(pd.Timestamp("2022-12-05"))] == pytest.approx(dec)


def test_persistence_is_walk_forward_and_falls_back():
    nt = _nights()
    state = nt["v800"].copy()
    runs = pd.date_range("2022-10-01", "2023-03-30")
    base = fog.walk_forward_persistence(nt, state, "v800", runs, 1)
    bad, bs = nt.copy(), state.copy()
    bad.loc[bad.index >= "2022-07-01", "v800"] = 1.0
    bs.loc[bs.index >= "2022-07-01"] = state.loc[
        bs.index >= "2022-07-01"
    ]  # the state of the case itself stays
    np.testing.assert_array_equal(base, fog.walk_forward_persistence(bad, bs, "v800", runs, 1))
    big = fog.walk_forward_persistence(nt, state, "v800", runs, 1, min_n=10**6)  # always falls back
    np.testing.assert_array_equal(big, fog.walk_forward_climatology(nt, "v800", runs + pd.Timedelta(days=1)))


def test_references_use_only_nights_complete_at_issue_time():
    """Near 1 July the growing window would include nights not yet observed at the issue time:
    the morning issue of run R knows the nights before R, the evening issue also night R."""
    nt = _nights()
    state = nt["v800"].copy()
    for k in (1, 2):
        runs = pd.DatetimeIndex([pd.Timestamp("2022-07-01") - pd.Timedelta(days=k)])
        tn = runs + pd.Timedelta(days=k)
        for issue in ("morning", "evening"):
            avail = fog.available_until(runs, issue)
            base_c = fog.walk_forward_climatology(nt, "v800", tn, avail)
            base_p = fog.walk_forward_persistence(nt, state, "v800", runs, k, min_n=1, avail=avail)
            bad = nt.copy()
            bad.loc[bad.index >= avail[0], "v800"] = 1.0  # nights not complete at the issue time
            np.testing.assert_array_equal(base_c, fog.walk_forward_climatology(bad, "v800", tn, avail))
            np.testing.assert_array_equal(
                base_p, fog.walk_forward_persistence(bad, state, "v800", runs, k, min_n=1, avail=avail)
            )
    run = pd.DatetimeIndex(["2022-06-30"])
    assert fog.available_until(run, "morning")[0] == pd.Timestamp("2022-06-30")
    assert fog.available_until(run, "evening")[0] == pd.Timestamp("2022-07-01")
    # with the calendar-month history the limit cannot bind for N1/N2 (the incomplete nights are in
    # June, the boundary targets in July); an earlier availability shows the argument is honoured
    tn, early = pd.DatetimeIndex(["2023-01-15"]), pd.DatetimeIndex(["2022-01-10"])
    bad = nt.copy()
    bad.loc["2022-01-10":"2022-01-31", "v800"] = 1.0
    np.testing.assert_array_equal(
        fog.walk_forward_climatology(bad, "v800", tn, early),
        fog.walk_forward_climatology(nt, "v800", tn, early),
    )
    assert fog.walk_forward_climatology(bad, "v800", tn) != fog.walk_forward_climatology(nt, "v800", tn)


# --------------------------------------------------------------------------- scores
def test_scores_match_sklearn():
    from sklearn.metrics import average_precision_score, roc_auc_score

    from awr.verify import roc_auc

    rng = np.random.default_rng(1)
    p = np.round(rng.random(400), 2)
    o = (rng.random(400) < p).astype(float)
    assert fog.pr_auc(p, o) == pytest.approx(average_precision_score(o, p))
    assert roc_auc(p, o) == pytest.approx(roc_auc_score(o, p))
    rc = fog.roc_curve(p, o)
    assert np.trapezoid(rc.hr, rc.far) == pytest.approx(roc_auc_score(o, p))
    assert fog.log_score([1.0], [0.0])[0] == pytest.approx(-np.log(fog.LOG_CLIP))


def test_corp_isotonic_matches_sklearn():
    from sklearn.isotonic import IsotonicRegression

    from awr.postprocess.evaluation import pav

    rng = np.random.default_rng(2)
    p = rng.random(300)
    o = (rng.random(300) < p).astype(float)
    np.testing.assert_allclose(pav(p, o), IsotonicRegression().fit(p, o).predict(p), atol=1e-12)


# --------------------------------------------------------------------------- synthetic case table
SITES = ("LEMD", "LEDA")


def synthetic_cases(seasons=(2020, 2021, 2022, 2023, 2024), seed=0, sites=SITES):
    rng = np.random.default_rng(seed)
    rows = []
    for s in sites:
        for season in seasons:
            nights = pd.date_range(f"{season}-07-01", f"{season + 1}-06-30")
            for k in (1, 2):
                for iss in ("morning", "evening"):
                    n = len(nights)
                    x = rng.normal(size=(n, len(fp.I3)))
                    z = 1.5 * x[:, 0] - 2.5
                    p1 = 1 / (1 + np.exp(-z))
                    y1 = rng.random(n) < p1
                    y2 = y1 & (rng.random(n) < 0.6)
                    y3 = y2 & (rng.random(n) < 0.7)
                    d = pd.DataFrame(x, columns=fp.I3)
                    d["site"], d["night"], d["night_k"], d["issue"] = s, nights, k, iss
                    d["run"] = nights - pd.Timedelta(days=k)
                    d["season"], d["month"] = season, nights.month
                    d["v1500"], d["v800"], d["v550"] = y1.astype(float), y2.astype(float), y3.astype(float)
                    d["lvp"] = (y2 | (rng.random(n) < 0.01)).astype(float) if s in fog.TARGETS else np.nan
                    for e in fog.EVENTS_V + ("lvp",):
                        d[f"{e}_2"] = d[e]
                        d[f"prev_{e}"] = 0.0
                        d[f"p_C_{e}"] = 0.05
                        d[f"p_P_{e}"] = 0.05
                    for c in fp.CAL + fog.OBS_FEATURES:
                        d[c] = rng.normal(size=n)
                    for c in ("ifs_l0", "gefs_l0", "gefs_ceil300", "gefs_l0g", "ifs_rh95", "gefs_rh95"):
                        d[c] = rng.random(n)
                    d["wspd"], d["tcc_dusk"] = rng.normal(size=n), rng.normal(size=n)
                    d["l0_pool"] = rng.random(n)
                    rows.append(d)
    return pd.concat(rows, ignore_index=True)


def test_nested_models_are_coherent():
    c = synthetic_cases(range(2020, 2022))
    c = c[(c.night_k == 1) & (c.issue == "morning")].iloc[:800]
    des = fm.Design(fp.CAL + fp.I3, list(SITES)).fit(c)
    for kind, params in (("logit", {"l2": 1e-3}), ("hgb", fm.GRIDS["hgb"][0])):
        P = (
            fm.Nested(kind, params, n_iter={"v1500": 30, "v800": 30, "v550": 30})
            .fit(des(c), c)
            .predict(des(c))
        )
        assert (P.v1500 >= P.v800).all() and (P.v800 >= P.v550).all()
    net = fm.FogNet((8,), 1e-3, epochs=20, seeds=[0, 1]).fit(des(c), c, c.site.to_numpy())
    P = net.predict(des(c), c.site.to_numpy())
    assert (P.v1500 >= P.v800 - 1e-12).all() and (P.v800 >= P.v550 - 1e-12).all()
    w = fm.simplex_weights([P, P * 0.5, P * 0.9], c)
    assert w.sum() == pytest.approx(1.0)


def test_folds_never_train_on_the_test_season():
    for f in fp.make_folds("final") + fp.make_folds("devA"):
        fp.check_fold(f)
        assert max(f.train + f.val) < min(f.test)
    for f in fp.make_folds("devB"):
        fp.check_fold(f)
        assert not f.walk_forward and set(f.score_sites) == set(fog.TARGETS)
    bad = fp.Fold("x", "final", (2020, 2022), (2021,), (2022,), fog.TARGETS)
    with pytest.raises(AssertionError):
        fp.check_fold(bad)


@pytest.mark.parametrize("level", ["L1", "L2"])
def test_walk_forward_canary_test_season_corruption(level):
    """Corrupting every row of the test season and later, at every airport, leaves the
    test-season predictions unchanged: no training row comes from the test season."""
    c = synthetic_cases()
    fold = fp.Fold("S2023", "final", (2020, 2021), (2022,), (2023,), SITES)
    base, _ = fp.run_fold(c, fold, [level], sites=SITES, lvp=True)
    bad = c.copy()
    later = bad.season >= 2023
    bad.loc[later, ["v1500", "v800", "v550", "lvp"]] = 1.0 - bad.loc[
        later, ["v1500", "v800", "v550", "lvp"]
    ].fillna(0)
    bad.loc[~bad.site.eq("LEMD"), "lvp"] = np.nan
    new, _ = fp.run_fold(bad, fold, [level], sites=SITES, lvp=True)
    for e in ("v1500", "v800", "v550", "lvp"):
        np.testing.assert_allclose(base[f"{level}_{e}"].to_numpy(float), new[f"{level}_{e}"].to_numpy(float))
    # and the corruption of a training season does change them (the canary has power)
    bad2 = c.copy()
    bad2.loc[bad2.season == 2021, "v1500"] = 1.0
    new2, _ = fp.run_fold(bad2, fold, [level], sites=SITES, lvp=True)
    assert not np.allclose(base[f"{level}_v1500"], new2[f"{level}_v1500"])


def test_shuffled_training_labels_kill_the_skill():
    from awr.verify import brier

    c = synthetic_cases()
    fold = fp.Fold("S2024", "final", (2020, 2021, 2022), (2023,), (2024,), SITES)
    base, _ = fp.run_fold(c, fold, ["L1c"], sites=SITES, lvp=False)
    rng = np.random.default_rng(0)

    def shuffle(rows):
        r = rows.copy()
        r[list(fog.EVENTS_V)] = r[list(fog.EVENTS_V)].to_numpy()[rng.permutation(len(r))]
        return r

    sh, _ = fp.run_fold(c, fold, ["L1c"], sites=SITES, lvp=False, transform=shuffle)
    o = base.y_v1500.to_numpy()
    clim = np.full(len(o), c[c.season < 2024].v1500.mean())
    assert brier(base.L1c_v1500, o) < 0.9 * brier(clim, o)
    assert brier(sh.L1c_v1500, o) > 0.97 * brier(clim, o)


# --------------------------------------------------------------------------- split embargo
def test_purge_drops_cases_next_to_a_held_season():
    nights = pd.to_datetime(["2023-06-20", "2023-06-29", "2023-07-02", "2023-07-05", "2023-06-27"])
    rows = pd.DataFrame(
        {"night": nights, "run": nights - pd.Timedelta(days=1), "season": fog.season_of(nights)}
    )
    rows.loc[4, "run"] = pd.Timestamp("2023-06-25")  # N2 case
    kept = fp.purge(rows, (2023,))
    # 06-29 is within 3 days of the held season, 07-xx are in it; 06-27 is 4 days away
    assert list(kept.night) == [pd.Timestamp("2023-06-20"), pd.Timestamp("2023-06-27")]
    after = fp.purge(rows, (2022,))  # held season before: cases in its first days are purged
    assert pd.Timestamp("2023-07-02") not in set(after.night) and pd.Timestamp("2023-07-05") in set(
        after.night
    )


@pytest.mark.parametrize("level", ["L1", "L2"])
def test_embargo_canary(level):
    """Corrupting the fitting cases within the embargo of the test season leaves the test
    predictions unchanged: they are purged from every fit, the final refit included."""
    c = synthetic_cases()
    fold = fp.Fold("S2023", "final", (2020, 2021), (2022,), (2023,), SITES)
    base, _ = fp.run_fold(c, fold, [level], sites=SITES, lvp=True)
    bad = c.copy()
    edge = (bad.night >= "2023-06-28") & (bad.night < "2023-07-01")
    cols = ["v1500", "v800", "v550"]
    bad.loc[edge, cols] = 1.0
    bad.loc[edge, fp.I3] = 50.0
    new, _ = fp.run_fold(bad, fold, [level], sites=SITES, lvp=True)
    for e in ("v1500", "v800", "v550", "lvp"):
        np.testing.assert_allclose(base[f"{level}_{e}"].to_numpy(float), new[f"{level}_{e}"].to_numpy(float))


# --------------------------------------------------------------------------- closed labels
def _write_metar(root, station, times):
    d = root / "metar"
    d.mkdir(exist_ok=True)
    df = pd.DataFrame(
        {
            "valid": pd.to_datetime(times, utc=True),
            "metar": [f"{station} 010600Z 00000KT 0100 FG VV001 01/01 Q1030"] * len(times),
        }
    )
    df.to_parquet(d / f"{station}.parquet", index=False)


def _g4(scratch) -> "fog.G4Authorization":
    """A G4 authorization for tests: a frozen file and the record naming it."""
    frozen, opened = scratch / "g4_frozen.json", scratch / "g4_opened.json"
    frozen.write_text("{}")
    opened.write_text(json.dumps({"frozen_sha256": fog.file_sha256(frozen)}))
    return fog.authorize_g4(frozen, opened)


def test_development_never_opens_the_closed_target_labels(scratch, monkeypatch):
    """After ``--partition`` the source files and the closed partitions of LEMD/LEMG are made
    unreadable: development reading, parsing, caching and hashing still work, so they never
    open those files; the final mode does open them."""
    times = pd.date_range("2021-06-01", "2023-01-01", freq="6h", tz="UTC")
    for st in ("LEMD", "LEMG", "LEDA"):
        _write_metar(scratch, st, times)
    with pytest.raises(fog.ClosedLabelError):  # no partition yet
        fog.read_metar("LEMD", final=False, data_dir=scratch)
    locked = []
    for st in fog.TARGETS:
        r = fog.partition_metar(st, scratch)
        assert r["open"]["rows"] + r["closed"]["rows"] == len(times)
        src, closed = fog.metar_source(st, scratch), fog.split_paths(st, scratch)[1]
        locked += [src, closed]
    mod = _script()
    monkeypatch.setattr(mod, "DATA_DIR", scratch)
    try:
        for p in locked:
            p.chmod(0)
        for st in fog.TARGETS:
            dev = fog.read_metar(st, final=False, data_dir=scratch)
            assert len(dev) and dev.valid.max() < fog.CLOSED_FROM
            rep = fog.load_reports(st, final=False, data_dir=scratch, cache_dir=scratch / "c")
            assert rep.valid.max() < fog.CLOSED_FROM
            with pytest.raises(fog.ClosedLabelError):  # no G4 authorization: refused before opening
                fog.read_metar(st, final=True, data_dir=scratch)
            with pytest.raises(PermissionError):  # authorized: it does try to open the locked file
                fog.read_metar(st, final=True, data_dir=scratch, auth=_g4(scratch))
        man = mod.input_manifest(["LEMD", "LEMG", "LEDA"])
        assert "phase3/metar_split/LEMD_open.parquet" in man and "metar/LEMD.parquet" not in man
    finally:
        for p in locked:
            p.chmod(0o644)
    auth = _g4(scratch)
    assert fog.read_metar("LEMD", final=True, data_dir=scratch, auth=auth).valid.max() >= fog.CLOSED_FROM
    assert fog.read_metar("LEDA", final=False, data_dir=scratch).valid.max() >= fog.CLOSED_FROM
    # a final-mode cache is never read in development mode
    fog.load_reports("LEMD", final=True, data_dir=scratch, cache_dir=scratch / "c", auth=auth)
    assert (
        fog.load_reports("LEMD", final=False, data_dir=scratch, cache_dir=scratch / "c").valid.max()
        < fog.CLOSED_FROM
    )
    # a changed source makes the partition stale
    _write_metar(scratch, "LEMD", times[:-4])
    with pytest.raises(fog.ClosedLabelError):
        fog.read_metar("LEMD", final=False, data_dir=scratch)


def _partitioned(scratch):
    times = pd.date_range("2021-06-01", "2023-01-01", freq="6h", tz="UTC")
    for st in ("LEMD", "LEMG", "LEDA"):
        _write_metar(scratch, st, times)
    for st in fog.TARGETS:
        fog.partition_metar(st, scratch)
    return [fog.metar_source(st, scratch) for st in fog.TARGETS] + [
        fog.split_paths(st, scratch)[1] for st in fog.TARGETS
    ]


def test_partition_is_done_once_and_a_repeat_needs_custody(scratch, monkeypatch):
    """MUST B: a repeat of the split is refused while any trace of the first one exists (record,
    either partition, custody log), and before the mixed source is read; only an explicit custody
    reason allows it, and it is logged."""
    _partitioned(scratch)
    op, cp, rec = fog.split_paths("LEMD", scratch)
    read = []
    real = fog.pq.read_table
    monkeypatch.setattr(fog.pq, "read_table", lambda *a, **k: read.append(a[0]) or real(*a, **k))
    for remove in ([], [rec], [rec, op, cp]):
        for f in remove:
            f.unlink(missing_ok=True)
        with pytest.raises(fog.ClosedLabelError):
            fog.partition_metar("LEMD", scratch)
        with pytest.raises(fog.ClosedLabelError):  # a reason made of blanks is no reason
            fog.partition_metar("LEMD", scratch, custody="          ")
    assert read == []  # refused before the mixed file was decoded
    fog.partition_metar("LEMD", scratch, custody="source file re-downloaded by the coordinator")
    log = [json.loads(x) for x in fog.custody_log(scratch).read_text().splitlines()]
    assert [(r["station"], r["repeat"]) for r in log if r["station"] == "LEMD"] == [
        ("LEMD", False),
        ("LEMD", True),
    ]


def test_open_partition_digest_is_checked_before_reading(scratch, monkeypatch):
    """MUST B: an open partition with the right row count but other content (or bytes) is refused
    before it is read: its SHA-256 is checked against the custody record."""
    _partitioned(scratch)
    op = fog.split_paths("LEMD", scratch)[0]
    df = pd.read_parquet(op)
    df["metar"] = df["metar"].str.replace("0100 FG", "9999", regex=False)  # same rows, other labels
    df.to_parquet(op, index=False)
    opened = []
    real = pd.read_parquet
    monkeypatch.setattr(pd, "read_parquet", lambda p, *a, **k: opened.append(Path(p)) or real(p, *a, **k))
    for call in (
        lambda: fog.read_metar("LEMD", final=False, data_dir=scratch),
        lambda: fog.load_reports("LEMD", final=False, data_dir=scratch, cache_dir=scratch / "c"),
        lambda: fog.metar_path("LEMD", final=False, data_dir=scratch),
    ):
        with pytest.raises(fog.ClosedLabelError):
            call()
    assert op not in opened


def test_closed_period_readers_need_the_g4_authorization(scratch, monkeypatch):
    """MUST A: every reader of the closed period goes through the single guard ``require_g4``:
    without a valid G4 authorization (none, forged, or naming another freeze) it raises before
    any file is opened; the candidate audit never asks IEM for a target airport and cuts before
    it parses."""
    locked = _partitioned(scratch)
    opened = []
    real_pd, real_pq = pd.read_parquet, fog.pq.read_table
    monkeypatch.setattr(pd, "read_parquet", lambda p, *a, **k: opened.append(Path(p)) or real_pd(p, *a, **k))
    monkeypatch.setattr(
        fog.pq, "read_table", lambda p, *a, **k: opened.append(Path(p)) or real_pq(p, *a, **k)
    )
    auth_other = _g4(scratch)
    auth_other.frozen.write_text('{"another": "freeze"}')  # the record no longer names this freeze

    class Forged:
        frozen, opened, frozen_sha256 = scratch / "f", scratch / "o", "0"

    calls = {
        "read_metar": lambda a: fog.read_metar("LEMD", final=True, data_dir=scratch, auth=a),
        "load_reports": lambda a: fog.load_reports("LEMD", final=True, data_dir=scratch, auth=a),
        "metar_path": lambda a: fog.metar_path("LEMG", final=True, data_dir=scratch, auth=a),
        "ensemble_files": lambda a: fog.ensemble_files("ifs", "LEMD", True, scratch, auth=a),
        "ensemble_features": lambda a: fog.build_ensemble_features(
            "gefs", ["LEMD"], scratch, final=True, auth=a
        ),
        "case_table": lambda a: fp.build_case_table(
            final=True, sites=["LEMD"], data_dir=scratch, ens={}, reports={}, log=lambda m: None, auth=a
        ),
    }
    for name, call in calls.items():
        for a in (None, Forged(), auth_other):
            with pytest.raises(fog.ClosedLabelError):
                call(a)
    with pytest.raises(fog.ClosedLabelError):  # the authorization cannot be built by hand
        fog.G4Authorization(scratch / "f", scratch / "o", "0")
    assert opened == [], name
    assert not any(p.parent.name == "metar_split" and "closed" in p.name for p in opened)
    # the candidate audit: targets come from the verified open partition, never from IEM
    audit = _audit()
    monkeypatch.setattr(audit, "DATA_DIR", scratch)
    monkeypatch.setattr(audit, "OUT3", scratch / "out3")
    monkeypatch.setattr(audit, "CANDIDATES", ["LEMD", "LEMG"])
    monkeypatch.setattr(audit, "_iem_one_request", lambda *a: (_ for _ in ()).throw(AssertionError("IEM")))
    leaky = fog.read_metar("LEDA", final=False, data_dir=scratch)  # includes dates after the cut
    monkeypatch.setattr(fog, "read_metar", lambda *a, **k: leaky)
    parsed = []
    real_parse = fog.parse_reports
    monkeypatch.setattr(fog, "parse_reports", lambda t: parsed.append(len(t)) or real_parse(t))
    audit.part_candidates()
    n_open = int(
        ((leaky.valid >= pd.Timestamp("2020-10-16", tz="UTC")) & (leaky.valid < fog.CLOSED_FROM)).sum()
    )
    assert parsed == [n_open, n_open]  # cut at CLOSED_FROM before parsing
    for st in fog.TARGETS:
        assert (audit.iem_params(st)["year2"], audit.iem_params(st)["month2"]) == (2022, 7)
    del locked


def test_audit_reads_only_the_open_partition_and_needs_g4_for_more(scratch, monkeypatch):
    """The audit opens the open partition by default; asking for the closed seasons stops before
    any file is opened unless the freeze of G4 validates (here: it does not exist)."""
    locked = _partitioned(scratch)
    audit = _audit()
    monkeypatch.setattr(audit, "DATA_DIR", scratch)
    try:
        for p in locked:
            p.chmod(0)
        df = audit.load_station("LEMD")
        assert len(df) and df.valid.max() < fog.CLOSED_FROM
        if not _script().FROZEN.is_file():
            with pytest.raises(SystemExit):  # not PermissionError: refused before reading
                audit.load_station("LEMD", include_closed=True)
            with pytest.raises(SystemExit):
                audit.part_nights(include_closed=True)
    finally:
        for p in locked:
            p.chmod(0o644)
    # MUST B: the metar audit applies the date cut itself (even if handed a mixed file)
    monkeypatch.setattr(fog, "metar_path", lambda st, *a, **k: fog.metar_source(st, scratch))
    assert audit.load_station("LEMD").valid.max() < fog.CLOSED_FROM


def test_report_cache_provenance_is_checked_before_reading(scratch, monkeypatch):
    _partitioned(scratch)
    fog.load_reports("LEMD", final=False, data_dir=scratch, cache_dir=scratch / "c")
    cpath, mpath = fog._reports_cache("LEMD", False, scratch / "c")
    meta = json.loads(mpath.read_text())
    mpath.write_text(json.dumps({**meta, "max_valid": "2023-01-01T00:00:00+00:00"}))
    opened = []
    real = pd.read_parquet
    monkeypatch.setattr(pd, "read_parquet", lambda p, *a, **k: opened.append(Path(p)) or real(p, *a, **k))
    with pytest.raises(fog.ClosedLabelError):
        fog.load_reports("LEMD", final=False, data_dir=scratch, cache_dir=scratch / "c")
    assert cpath not in opened
    # a final-mode cache lives in another directory and is never a development cache
    assert fog._reports_cache("LEMD", True, scratch / "c")[0].parent != cpath.parent


def test_fold_cache_checks_provenance_before_unpickling(scratch, monkeypatch):
    import pickle

    mod = _script()
    monkeypatch.setattr(mod, "CACHE", scratch / "fc")
    dev = fp.Fold("A2023", "devA", (2020, 2021), (2022,), (2023,), SITES)
    fin = fp.Fold("A2023", "final", (2020, 2021), (2022,), (2023,), SITES)
    mod.save_fold_cache("k1", ({"x": 1}, {}), dev, ["L1"])
    assert mod.load_fold_cache("k1", dev) == ({"x": 1}, {})
    assert mod.load_fold_cache("k1", fin) is None  # a development result is never read by --final
    pkl, rec = mod._cache_paths("k1", dev)
    pkl.write_bytes(pkl.read_bytes() + b"tampered")
    monkeypatch.setattr(pickle, "load", lambda *a, **k: (_ for _ in ()).throw(AssertionError("unpickled")))
    assert mod.load_fold_cache("k1", dev) is None  # checksum fails before pickle.load
    rec.unlink()
    assert mod.load_fold_cache("k1", dev) is None


def test_import_fold_checks_its_manifest_before_unpickling(scratch, monkeypatch):
    """MUST C: a fold result computed elsewhere is opened only when its manifest is a development
    manifest of this very fold, case table and code with the pickle's SHA-256; after loading it
    must hold only the fold's test seasons and airports. Host, environment and digests are kept."""
    import pickle

    mod = _script()
    monkeypatch.setattr(mod, "CACHE", scratch / "fc")
    monkeypatch.setattr(mod, "PROVENANCE", [])
    sites = ("LEDA", "LEVD")
    d = synthetic_cases(seasons=(2020, 2021, 2022), sites=sites)
    d = d[d.night_k == 1]
    f = fp.Fold("A2022", "devA", (2020,), (2021,), (2022,), sites)
    args = (["L1"], 1, ("morning",), list(sites), False)
    test = d[(d.season == 2022) & (d.issue == "morning")][["site", "run", "issue", "night", "season"]]
    pkl = scratch / "fold.pkl"
    pkl.write_bytes(pickle.dumps((test.copy(), {"fold": "A2022"})))
    code = {n: h for n, h in mod.code_hashes().items() if n != "scripts/phase3_fog.py"}
    good = {
        "mode": "dev",
        "key": mod.fold_key(d, f, *args),
        "fold": "A2022",
        "train": [2020],
        "val": [2021],
        "test": [2022],
        "levels": ["L1"],
        "k": 1,
        "issues": ["morning"],
        "sites": list(sites),
        "lvp": False,
        "code_sha256": code,
        "host": "kaggle",
        "environment": {"python": "3.13"},
        "sha256": mod.sha256(pkl),
    }
    man = scratch / "fold.json"
    real_load = pickle.load
    monkeypatch.setattr(pickle, "load", lambda *a, **k: (_ for _ in ()).throw(AssertionError("unpickled")))
    for bad in (
        {"sha256": "0" * 64},
        {"mode": "final"},
        {"key": "other"},
        {"test": [2023]},
        {"code_sha256": {**code, "awr/fog.py": "old"}},
        {"host": "drop"},
    ):
        m = {**good, **bad}
        man.write_text(json.dumps({k: v for k, v in m.items() if v != "drop"}))
        with pytest.raises(ValueError):
            mod.import_fold(pkl, man, d, f, *args)
    monkeypatch.setattr(pickle, "load", real_load)
    outside = test.copy()
    outside.loc[outside.index[0], "night"] = pd.Timestamp("2021-01-05")  # a validation-season night
    pkl.write_bytes(pickle.dumps((outside, {})))
    man.write_text(json.dumps({**good, "sha256": mod.sha256(pkl)}))
    with pytest.raises(ValueError):
        mod.import_fold(pkl, man, d, f, *args)
    pkl.write_bytes(pickle.dumps((test.copy(), {"fold": "A2022"})))
    man.write_text(json.dumps({**good, "sha256": mod.sha256(pkl)}))
    key = mod.import_fold(pkl, man, d, f, *args)
    meta = json.loads(mod._cache_paths(key, f)[1].read_text())
    assert meta["host"] == "kaggle" and meta["source_sha256"] == mod.sha256(pkl) and meta["sha256"]
    assert mod.PROVENANCE[-1]["host"] == "kaggle" and mod.PROVENANCE[-1]["sha256"] == meta["sha256"]
    assert mod.load_fold_cache(key, f)[1] == {"fold": "A2022"}


def test_development_never_opens_target_forecasts_of_closed_months(scratch, monkeypatch):
    monkeypatch.setitem(fog.N_MEMBERS, "ifs", 4)
    d = scratch / "ens_fog" / "ifs" / "LEMD"
    d.mkdir(parents=True)
    e = _ens("ifs")
    for label, start in (("2022-06", "2022-06-29"), ("2022-07", "2022-07-10")):
        f = e.copy()
        f["init_time"] = f["init_time"] - f["init_time"].min() + pd.Timestamp(start, tz="UTC")
        f.to_parquet(d / f"{label}.parquet", index=False)
    assert [p.stem for p in fog.ensemble_files("ifs", "LEMD", False, scratch)] == ["2022-06"]
    (d / "2022-07.parquet").chmod(0)
    try:
        dev = fog.build_ensemble_features("ifs", ["LEMD"], scratch, scratch / "c", final=False)
        night = pd.to_datetime(dev.run) + pd.to_timedelta(dev.night_k, unit="D")
        assert len(dev) and (night < fog.CLOSED_FROM.tz_localize(None)).all()  # 06-30 run, N2 = 07-02 dropped
        with pytest.raises(fog.ClosedLabelError):  # no G4: refused before any file
            fog.build_ensemble_features("ifs", ["LEMD"], scratch, scratch / "c", final=True)
        with pytest.raises(PermissionError):
            fog.build_ensemble_features(
                "ifs", ["LEMD"], scratch, scratch / "c", final=True, auth=_g4(scratch)
            )
    finally:
        (d / "2022-07.parquet").chmod(0o644)


def test_feature_cache_is_checked_before_reading(scratch, monkeypatch):
    """MUST C: the ensemble-feature cache is opened only when its record (mode, model,
    transformation digest, SHA-256) matches; a tampered or foreign cache is rebuilt, unread."""
    monkeypatch.setitem(fog.N_MEMBERS, "ifs", 4)
    d = scratch / "ens_fog" / "ifs" / "LEDA"
    d.mkdir(parents=True)
    _ens("ifs").to_parquet(d / "2021-01.parquet", index=False)
    first = fog.build_ensemble_features("ifs", ["LEDA"], scratch, scratch / "c")
    cpath = scratch / "c" / "ens_features_ifs_dev.parquet"
    meta = json.loads(cpath.with_suffix(".json").read_text())
    assert meta["mode"] == "dev" and meta["sha256"] == fog.file_sha256(cpath) and meta["transform"]
    opened = []
    real = pd.read_parquet
    monkeypatch.setattr(pd, "read_parquet", lambda p, *a, **k: opened.append(Path(p)) or real(p, *a, **k))
    for tamper in (
        lambda: cpath.write_bytes(cpath.read_bytes() + b"x"),
        lambda: cpath.with_suffix(".json").write_text(json.dumps({**meta, "transform": "other"})),
        lambda: cpath.with_suffix(".json").write_text(json.dumps({**meta, "mode": "final"})),
    ):
        fog.build_ensemble_features("ifs", ["LEDA"], scratch, scratch / "c")  # rewrites a good cache
        meta = json.loads(cpath.with_suffix(".json").read_text())
        tamper()
        opened.clear()
        again = fog.build_ensemble_features("ifs", ["LEDA"], scratch, scratch / "c")
        assert cpath not in opened
        pd.testing.assert_frame_equal(first, again)


def test_late_ensemble_publication_removes_the_case():
    """Nominal publication (IFS 07:40, GEFS 06:00 UTC) serves the 07:40 issue; a run published
    later than the issue is not used: the case loses that ensemble and leaves the usable set."""
    assert fog.ensemble_available("ifs", "morning") and fog.ensemble_available("gefs", "morning")
    assert not fog.ensemble_available("ifs", "morning", {"ifs": 8.5})
    assert fog.ensemble_available("ifs", "evening", {"ifs": 8.5})
    days = pd.date_range("2021-01-01", "2021-01-06")
    rep = _reports([t for d0 in days for t in _half_hourly(d0, 24)[0]], [9999.0] * (48 * len(days)))
    runs = days - pd.Timedelta(days=1)
    ens = {}
    for m, cols in (
        ("ifs", [c for c in fp.I3 if c.startswith("ifs_")] + ["ifs_l0", "ifs_rhmax", "ifs_inv850"]),
        ("gefs", [c for c in fp.I3 if c.startswith("gefs_")]),
    ):
        rows = [
            {"site": "LEDA", "run": r, "night_k": k, **{c: 0.5 for c in dict.fromkeys(cols)}}
            for r in runs
            for k in (1, 2)
        ]
        ens[m] = pd.DataFrame(rows)
    kw = dict(final=False, sites=["LEDA"], ens=ens, reports={"LEDA": rep}, log=lambda m: None)
    base, _ = fp.build_case_table(**kw)
    late, _ = fp.build_case_table(**kw, available_h={"ifs": 8.5})
    on = base.night.isin(days[1:5])
    assert base[on].ifs_available.all() and base[on].ifs_rhmax.notna().all()
    lm = late[on & (late.issue == "morning")]
    assert not lm.ifs_available.any() and lm.ifs_rhmax.isna().all() and not lm.has_ens.any()
    le = late[on & (late.issue == "evening")]
    assert le.ifs_available.all() and le.ifs_rhmax.notna().all()


def test_assert_closed_and_case_table_guard():
    ok = pd.DataFrame({"site": ["LEMD", "LEDA"], "night": pd.to_datetime(["2022-06-30", "2023-01-01"])})
    fog.assert_closed(ok, final=False)
    bad = pd.DataFrame({"site": ["LEMG"], "night": pd.to_datetime(["2022-07-01"])})
    with pytest.raises(fog.ClosedLabelError):
        fog.assert_closed(bad, final=False)
    fog.assert_closed(bad, final=True)
    rep = _reports(["2022-07-02 05:00"], [100.0], site="LEMD")
    with pytest.raises(fog.ClosedLabelError):
        fp.build_case_table(
            final=False,
            sites=["LEMD"],
            ens={"ifs": pd.DataFrame(), "gefs": pd.DataFrame()},
            reports={"LEMD": rep},
            log=lambda m: None,
        )


# --------------------------------------------------------------------------- freeze and --final
def _evidence(mod, scratch, monkeypatch, delivered="L1c", freeze=True, **over) -> Path:
    """Sealed development evidence in a scratch results directory, consistent with the declared
    rules (``delivered`` has the lowest validation score, L4m beats L4w, no refit evidence), then
    ``--freeze`` unless ``freeze`` is False. ``over`` overrides choices after the rules."""
    proto = scratch / "protocol.md"
    if not proto.exists():
        proto.write_text("frozen")
    out = scratch / "out"
    out.mkdir(exist_ok=True)
    monkeypatch.setattr(mod, "PROTOCOL", proto)
    monkeypatch.setattr(mod, "OUT", out)
    monkeypatch.setattr(mod, "DEV_CHOICES", out / "dev_choices.json")
    monkeypatch.setattr(mod, "FROZEN", out / "frozen_choices.json")
    monkeypatch.setattr(mod, "OPENED", out / "test_opened.json")
    monkeypatch.setattr(mod, "SEALED", {})
    code = mod.code_hashes()
    cand = list(dict.fromkeys(mod.CANDIDATES + [delivered]))
    loss = {c: 0.5 for c in cand} | {"L4w": 0.3, "L4m": 0.2, delivered: 0.1}
    vl = pd.DataFrame(
        [{"fold": f, "level": c, "val_loss": loss[c]} for f in ("A2023", "A2024") for c in cand]
    )
    vl.to_csv(out / "dev_validation_losses.csv", index=False)
    for f in mod.EVIDENCE[3:]:
        (out / f).write_text("x\n")
    dev = {
        "candidates": cand,
        "validation_folds": ["A2023", "A2024"],
        "delivered_level": delivered,
        "l4_method": "L4w" if delivered == "L4w" else "L4m",
        "block_days": 7,
        "refit_variant": "all-seasons",
        "primary": mod.PRIMARY,
        **over,
        "protocol_sha256": mod.protocol_hash(),
        "code_sha256": code,
    }
    (out / "dev_choices.json").write_text(json.dumps(dev))
    (out / "dev_run_manifest.json").write_text(json.dumps({"code_sha256": code}))
    for f in mod.EVIDENCE:
        mod._seal(out / f)
    mod.write_seal()
    if freeze:
        mod.main(["--freeze"])
    return out / "frozen_choices.json"


def _freeze(mod, scratch, monkeypatch, **over) -> Path:
    return _evidence(mod, scratch, monkeypatch, **over)


def test_final_cli_refuses_before_reading_anything(scratch):
    """CLI level: ``phase3_fog.py --final`` without a frozen file exits non-zero with the
    refusal and touches nothing (its data directory is an empty scratch directory)."""
    mod = _script()
    if mod.FROZEN.is_file():
        pytest.skip("the design is frozen in this checkout")
    env = {**os.environ, "AWR_DATA_DIR": str(scratch), "OMP_NUM_THREADS": "1"}
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "phase3_fog.py"), "--final"],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(scratch),
        timeout=300,
    )
    assert r.returncode != 0 and "refusing to run --final" in r.stderr
    assert list(scratch.iterdir()) == []


CHANGES = [
    "missing",
    "no-key",
    "future",
    "naive",
    "offset",
    "code",
    "protocol",
    "level",
    "blocks",
    "evidence",
    "dev-choices",
    "environment",
    "threshold",
    "direct-call",
]


@pytest.mark.parametrize("change", CHANGES)
def test_final_validates_frozen_choices_first(scratch, monkeypatch, change):
    """Every defect of the freeze stops --final before any feature is built or label read,
    including a direct call of ``final`` (the check is inside it)."""
    mod = _script()
    frozen = _freeze(mod, scratch, monkeypatch)
    called = []
    monkeypatch.setattr(mod.fp, "build_case_table", lambda *a, **k: called.append("cases"))
    monkeypatch.setattr(mod.fog, "load_reports", lambda *a, **k: called.append("labels"))
    monkeypatch.setattr(mod.fog, "build_ensemble_features", lambda *a, **k: called.append("features"))
    ch = json.loads(frozen.read_text())
    if change == "missing":
        frozen.unlink()
    elif change == "no-key":
        ch.pop("evidence_sha256")
    elif change == "future":
        ch["frozen_utc"] = "2999-01-01T00:00:00+00:00"
    elif change == "naive":
        ch["frozen_utc"] = "2026-12-01T00:00:00"
    elif change == "offset":
        ch["frozen_utc"] = "2026-12-01T00:00:00+01:00"
    elif change == "code":
        ch["code_sha256"] = {**ch["code_sha256"], "awr/postprocess/logistic.py": "0" * 64}
    elif change == "protocol":
        (scratch / "protocol.md").write_text("changed after the freeze")
    elif change == "level":
        ch["delivered_level"] = "L9"
    elif change == "evidence":
        (scratch / "out" / "dev_paired.csv").write_text("changed\n")
    elif change == "dev-choices":
        ch["refit_variant"] = "post48r1"
    elif change == "environment":
        ch["environment"] = {**ch["environment"], "sklearn": "0.0"}
    elif change == "blocks":
        ch["block_days"] = 28
    elif change == "threshold":
        ch["primary"] = {**ch["primary"], "bss_threshold": 0.0}
    if change not in ("missing", "protocol", "evidence", "direct-call"):
        frozen.write_text(json.dumps(ch))
    if change == "direct-call":
        frozen.unlink()
    with pytest.raises(SystemExit) as e:
        if change == "direct-call":
            mod.final(mod.argparse.Namespace(n_boot=10))
        else:
            mod.main(["--final"])
    assert "refusing to run --final" in str(e.value)
    assert not called  # no feature built, no label read


def test_code_hashes_cover_every_dependency():
    mod = _script()
    files = mod.code_files()
    for f in (
        "awr/postprocess/logistic.py",
        "awr/postprocess/features.py",
        "awr/fog.py",
        "awr/__init__.py",
        "awr/config.py",
        "scripts/phase3_fog.py",
    ):
        assert f in files, f


def test_freeze_is_bound_to_the_code_that_made_the_evidence(scratch, monkeypatch):
    mod = _script()
    frozen = _freeze(mod, scratch, monkeypatch)
    assert mod.validate_frozen(frozen)["delivered_level"] == "L1c"
    out = scratch / "out"
    with pytest.raises(SystemExit):  # no silent overwrite
        mod.main(["--freeze"])
    for blank in ("          ", "  short  "):  # a reason made of blanks, or too short
        with pytest.raises(SystemExit):
            mod.main(["--refreeze", blank])
    mod.main(["--refreeze", "reviewer asked for it"])
    log_rows = [json.loads(x) for x in (out / "freeze_log.jsonl").read_text().splitlines()]
    assert [r["reason"] for r in log_rows] == ["first freeze", "reviewer asked for it"]
    assert log_rows[1]["replaces"] == log_rows[0]["sha256"]
    dev = json.loads((out / "dev_choices.json").read_text())
    (out / "dev_choices.json").write_text(json.dumps({**dev, "code_sha256": {"awr/fog.py": "old"}}))
    with pytest.raises(SystemExit):  # evidence changed after it was written (and made by other code)
        mod.main(["--refreeze", "again, for another reason"])


def test_evidence_is_sealed_when_written(scratch, monkeypatch):
    """MUST D: a development result replaced after it was written (before the freeze) is caught
    by its seal; the freeze is refused."""
    mod = _script()
    _evidence(mod, scratch, monkeypatch, freeze=False)
    (scratch / "out" / "dev_paired.csv").write_text("a better-looking table\n")
    with pytest.raises(SystemExit) as e:
        mod.main(["--freeze"])
    assert "changed since they were written" in str(e.value)
    assert not (scratch / "out" / "frozen_choices.json").exists()


@pytest.mark.parametrize(
    "over",
    [
        {"primary": {**_script().PRIMARY, "bss_threshold": 0.0}},
        {"delivered_level": "L2"},
        {"l4_method": "L4w"},
        {"refit_variant": "post48r1"},
        {"block_days": 28},
        {"candidates": ["L1", "L1c"]},
    ],
)
def test_choices_must_follow_from_the_evidence_by_their_rules(scratch, monkeypatch, over):
    """MUST D: a choice edited in dev_choices.json and sealed again (the seal alone cannot catch
    it) is refused by the freeze, because it no longer follows from the evidence by its rule."""
    mod = _script()
    _evidence(mod, scratch, monkeypatch, freeze=False, **over)
    with pytest.raises(SystemExit) as e:
        mod.main(["--freeze"])
    assert "rules" in str(e.value)


def test_g4_is_recorded_before_the_first_read_and_cannot_be_repeated(scratch, monkeypatch):
    """MUST D: --final uses 1000 bootstrap draws (no other value is accepted); it writes
    test_opened.json before the first read (the reader is handed a valid authorization); after
    that the design cannot be refrozen and G4 cannot run again, except --recover of the same
    freeze."""
    mod = _script()
    _freeze(mod, scratch, monkeypatch)
    out = scratch / "out"
    seen = []

    class Stop(Exception):
        pass

    def first_read(**k):
        seen.append((out / "test_opened.json").is_file())
        fog.require_g4(k.get("auth"), "test")
        raise Stop

    monkeypatch.setattr(mod.fp, "build_case_table", first_read)
    with pytest.raises(SystemExit) as e:
        mod.main(["--final", "--n-boot", "1"])
    assert "fixed at 1000" in str(e.value) and not seen and not (out / "test_opened.json").exists()
    with pytest.raises(Stop):
        mod.main(["--final"])
    assert seen == [True]
    rec = json.loads((out / "test_opened.json").read_text())
    assert rec["frozen_sha256"] == mod.sha256(out / "frozen_choices.json") and rec["n_boot"] == 1000
    for argv in (["--final"], ["--freeze"], ["--refreeze", "a reason that is long enough"]):
        with pytest.raises(SystemExit):
            mod.main(argv)
    assert seen == [True]
    with pytest.raises(Stop):  # recovery of the same freeze
        mod.main(["--final", "--recover"])
    assert len(json.loads((out / "test_opened.json").read_text())["recoveries"]) == 1


@pytest.mark.parametrize("delivered", ["L1c", "X-I2+xover", "M(L1c+L2)", "L1+iso", "L1[south]"])
def test_final_mode_end_to_end_on_synthetic_cases(scratch, monkeypatch, delivered):
    """The --final code path (never run on real data before G4) runs end to end on a
    synthetic case table for every kind of delivered system (protocol level, explored level,
    mean, isotonic recalibration, airport subset) and writes the declared outputs; it refuses a
    changed protocol."""
    mod = _script()
    sites = ("LEMD", "LEMG", "LEDA")
    cases = synthetic_cases(seasons=(2020, 2021, 2022, 2023), sites=sites)
    cases["ok"], cases["has_ens"] = True, True
    _freeze(mod, scratch, monkeypatch, delivered=delivered)
    proto = scratch / "protocol.md"
    monkeypatch.setattr(mod, "input_manifest", lambda *a, **k: {})
    monkeypatch.setattr(mod, "N_BOOT_FINAL", 50)
    monkeypatch.setattr(mod.fog, "SITES_IFS", sites)
    monkeypatch.setattr(mod.fp, "build_case_table", lambda **k: (cases, {}))
    monkeypatch.setattr(
        mod.fp, "make_folds", lambda mode: [fp.Fold("S2023", "final", (2020, 2021), (2022,), (2023,), sites)]
    )
    monkeypatch.setattr(mod, "N_JOBS", 1)
    monkeypatch.setattr(mod, "load_fold_cache", lambda *a, **k: None)
    monkeypatch.setattr(mod, "save_fold_cache", lambda *a, **k: None)
    monkeypatch.setattr(fm, "N_SEEDS", 2)
    mod.main(["--final"])
    out = scratch / "out"
    for f in (
        "metrics.csv",
        "paired_differences.csv",
        "reliability.csv",
        "roc_pr.csv",
        "economic_value.csv",
        "by_season.csv",
        "summary.json",
        "readme_tables.md",
        "predictions.parquet",
    ):
        assert (out / f).is_file(), f
    summ = json.loads((out / "summary.json").read_text())
    assert summ["primary"]["n_events"] > 0 and summ["code_sha256"] == mod.code_hashes()
    # one test winter of 7-day blocks is < 30 blocks: the n/r rule decides the verdict
    assert not summ["primary"]["reportable"] and summ["verdict"].startswith("not reportable")
    assert summ["primary"]["block_days"] == 7 and set(summ["sensitivity_28d_blocks"]) == {"L1-C", "L1-P"}
    bh = pd.read_csv(out / "bh_family.csv")
    assert {"scope", "event", "truth", "night", "issue", "experiment", "a", "b", "dm_p", "q_bh"} <= set(bh)
    met = pd.read_csv(out / "metrics.csv")
    assert {"C", "P", "L1", delivered} <= set(met[met.scope.str.startswith("PRIMARY")].system)
    assert summ["primary"]["n"] == int(
        met[met.scope.str.startswith("PRIMARY") & (met.system == "L1")].n.iloc[0]
    )
    proto.write_text("changed after the freeze")
    with pytest.raises(SystemExit):
        mod.main(["--final"])


# --------------------------------------------------------------------------- exploration
def test_subset_transform_keeps_every_validation_airport():
    mod = _script()
    fold = fp.Fold("S2023", "final", (2020, 2021), (2022,), (2023,), SITES)
    rows = pd.DataFrame({"site": ["LEDA", "LEMD", "LEDA", "LEMD"], "season": [2021, 2021, 2022, 2022]})
    out = mod.subset_transform(("LEMD",), fold)(rows)
    assert list(zip(out.site, out.season)) == [("LEMD", 2021), ("LEDA", 2022), ("LEMD", 2022)]


def test_isotonic_posthoc_is_nested_and_honest():
    """The validation loss of an isotonic recalibration uses the previous fold's calibrator;
    the first fold has none; recalibrated probabilities stay nested."""
    mod = _script()
    rng = np.random.default_rng(1)
    infos, val_rows, preds = [], {}, []
    for f in ("A1", "A2"):
        idx = pd.RangeIndex(0, 400) + (0 if f == "A1" else 1000)
        p1 = rng.random(400) * 0.5
        vp = pd.DataFrame({"v1500": p1, "v800": p1 * 0.6, "v550": p1 * 0.3}, index=idx)
        y = pd.DataFrame({e: (rng.random(400) < vp[e] * 1.5).astype(float) for e in fog.EVENTS_V}, index=idx)
        infos.append({"fold": f, "val_pred": {"L1": vp}})
        val_rows[f] = y
        preds.append(pd.DataFrame({"fold": f, **{f"L1_{e}": vp[e].to_numpy() for e in fog.EVENTS_V}}))
    pred, rows = mod.posthoc_columns(pd.concat(preds, ignore_index=True), infos, val_rows, ["L1+iso"])
    assert [r["fold"] for r in rows] == ["A2"]
    cal1 = mod.iso_fit(infos[0]["val_pred"]["L1"], val_rows["A1"])
    expect = fm.val_loss(mod.iso_apply(cal1, infos[1]["val_pred"]["L1"]), val_rows["A2"])
    assert rows[0]["val_loss"] == pytest.approx(expect)
    assert (pred["L1+iso_v1500"] >= pred["L1+iso_v800"]).all() and (
        pred["L1+iso_v800"] >= pred["L1+iso_v550"]
    ).all()


# --------------------------------------------------------------------------- figures
def test_figure_layout_check_finds_clipped_and_overlapping_text():
    figs = _script("phase3_figures")
    plt = figs.plt
    fig, ax = plt.subplots(figsize=(4, 3), layout="constrained")
    ax.plot([0, 1], [0, 1])
    ax.set_title("clean")
    assert figs.layout_problems(fig) == []
    ax.text(0.5, 0.5, "first label", transform=ax.transAxes)
    ax.text(0.52, 0.5, "second label", transform=ax.transAxes)
    ax.text(1.4, 0.5, "outside", transform=ax.transAxes)
    probs = figs.layout_problems(fig)
    plt.close(fig)
    assert any("overlap" in p for p in probs) and any("clipped" in p for p in probs)
