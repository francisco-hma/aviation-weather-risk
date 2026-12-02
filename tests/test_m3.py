"""Tests of phase 7, block M3: deviation coding, per-member quantities, the rolling origin and the inventory."""
import json

import numpy as np
import pandas as pd
import pytest

from awr import crosswind_spain as cs
from awr import m3_fog as mf
from awr import m3_models as mm
from awr import m3_origin as mo
from awr import m3_run as run
from awr import m3_wind as mw
from awr.deviation_design import DeviationDesign, site_indicators

UTC = "UTC"


# --------------------------------------------------------------------------- deviation coding
def _toy(n=60, seed=0):
    rng = np.random.default_rng(seed)
    return pd.DataFrame({"icao": rng.choice(["AAA", "BBB", "CCC"], n), "x": rng.normal(size=n), "ifs_l0": rng.uniform(0, 1, n),
                         "tipo": rng.choice(["costa", "cuenca"], n)})


def test_deviation_design_has_no_reference_level_and_a_common_intercept():
    df = _toy()
    d = DeviationDesign(["x"], intercept_groups={"icao": ""}).fit(df)
    X = d(df)
    ind = X[[c for c in X.columns if c.startswith("dev_ordenada_")]]
    assert list(ind.columns) == ["dev_ordenada_AAA", "dev_ordenada_BBB", "dev_ordenada_CCC"]  # every level has a column
    assert (ind.sum(axis=1) == 1).all()  # no reference level: exactly one indicator on per row
    assert "const" not in X.columns and d.column_names() == list(X.columns)


def test_unseen_level_gets_deviation_zero_and_slopes_are_standardised_with_training_constants():
    tr = _toy()
    d = DeviationDesign(["x"], intercept_groups={"icao": ""}, slope_groups={"x": "icao"}).fit(tr)
    new = tr.iloc[:5].assign(icao="ZZZ")
    X = d(new)
    assert (X.filter(like="dev_").to_numpy() == 0).all()
    X_tr = d(tr)
    m, s = tr["x"].mean(), tr["x"].std(ddof=0)
    a = tr["icao"] == "AAA"
    np.testing.assert_allclose(X_tr.loc[a, "dev_pend_AAA_x"], (tr.loc[a, "x"] - m) / s)
    assert (X_tr.loc[~a, "dev_pend_AAA_x"] == 0).all()


def test_two_groupings_airport_and_type_and_fraction_columns_use_the_phase3_transform():
    df = _toy()
    d = DeviationDesign(["ifs_l0"], intercept_groups={"icao": "", "tipo": "tipo_"}, slope_groups={"ifs_l0": "tipo"}).fit(df)
    X = d(df)
    assert {"dev_ordenada_tipo_costa", "dev_ordenada_tipo_cuenca", "dev_pend_tipo_costa_ifs_l0"} <= set(X.columns)
    f = (df["ifs_l0"] * 51 + 0.5) / 52  # smoothed logit of a member fraction (51 members), as awr.fog_models.Design
    np.testing.assert_allclose(X["ifs_l0"], np.log(f / (1 - f)))


def test_site_indicators():
    df = _toy()
    X = site_indicators(df, ["AAA", "BBB"], "icao")
    assert list(X.columns) == ["site_AAA", "site_BBB"] and X.sum(axis=1).max() == 1


# --------------------------------------------------------------------------- per-member quantities (plan 4.2, 7.1)
def _spec_common(bearings=(0.0, 90.0)):
    return cs.WindEventSpec("TEST", "comun_20_10", "common", bearings, 20.0, 10.0)


def test_xw_tw_type_b_is_the_smallest_crosswind_and_the_tailwind_of_that_end():
    spec = _spec_common()
    # wind of 20 kt from 0 deg: end 0 has headwind 20, crosswind 0; end 90 has crosswind 20
    xw, tw = mw.ends_xw_tw(spec, np.array([20.0]), np.array([0.0]))
    assert xw[0] == pytest.approx(0.0, abs=1e-9) and tw[0] == pytest.approx(0.0, abs=1e-9)
    # wind from 180: tailwind 20 on end 0 (crosswind 0), crosswind 20 on end 90 -> the end with the smallest XW is end 0
    xw, tw = mw.ends_xw_tw(spec, np.array([20.0]), np.array([180.0]))
    assert xw[0] == pytest.approx(0.0, abs=1e-9) and tw[0] == pytest.approx(20.0)


def test_xw_tw_type_a_is_the_maximum_over_the_ends_of_the_configuration():
    spec = cs.WindEventSpec("TEST", "aip_x", "aip", (0.0, 90.0), 20.0, 10.0)
    xw, tw = mw.ends_xw_tw(spec, np.array([20.0]), np.array([180.0]))
    assert xw[0] == pytest.approx(20.0) and tw[0] == pytest.approx(20.0)  # max over ends, not min


def test_member_pass_counts_equal_the_frozen_case_counts_and_pooled_sd_uses_ddof_1():
    rng = np.random.default_rng(1)
    nc, nm = 12, 7
    u, v = rng.normal(0, 6, (nc, nm)).astype("float32"), rng.normal(0, 6, (nc, nm)).astype("float32")
    gust = (np.hypot(u, v) * 1.5).astype("float32")
    cases = pd.DataFrame({"init_time": pd.date_range("2022-01-01", periods=nc, freq="D", tz=UTC), "lead_h": 12,
                          "valid_time": pd.date_range("2022-01-01 12:00", periods=nc, freq="D", tz=UTC)})
    arrs = {"u10": u, "v10": v, "gust": gust}
    spec = _spec_common()
    t = mw.member_pass(spec, cases, arrs)
    ref = cs.case_counts(cases, arrs, spec)
    np.testing.assert_array_equal(t["k"], ref["k_comun_20_10"])
    np.testing.assert_array_equal(t["n"], ref["n_comun_20_10"])
    speed, gspd, d = cs.member_speed_dir(u, v, gust)
    xw, _ = mw.ends_xw_tw(spec, gspd, d)
    mean, sd = mw._mean_sd(t["nxw"], t["sxw"], t["sxw2"])
    np.testing.assert_allclose(mean, xw.mean(axis=1), rtol=1e-6)
    np.testing.assert_allclose(sd, xw.std(axis=1, ddof=1), rtol=1e-4)


def test_sector_and_band():
    # wind from the east (u < 0): direction 90 -> sector 2 ([90, 135)); from the north (v < 0): direction 0 -> sector 0
    sec, band = mw.sector_band([-5.0, 0.0, 0.0], [0.0, -5.0, 5.0], pd.to_datetime(["2022-01-01 03:00", "2022-01-01 06:00", "2022-01-01 21:00"], utc=True))
    assert list(sec) == [2, 0, 4]  # the third: from the south, 180 -> sector 4
    assert list(band) == [0, 1, 0]  # 03 night, 06 morning (06-12), 21 night (21-06)
    assert mw.sector_band([12.0], [0.0], pd.to_datetime(["2022-01-01 12:00"], utc=True))[1][0] == 2


def test_last_report_is_the_last_one_before_0700_and_missing_after_72_hours():
    t = pd.to_datetime(["2022-01-01 05:30", "2022-01-01 06:50", "2022-01-01 07:10", "2022-01-04 07:00"], utc=True)
    metar = pd.DataFrame({"valid": t, "drct": 270.0, "sknt": [5.0, 12.0, 30.0, 8.0], "gust": np.nan, "is_vrb": False})
    spec = _spec_common((270.0, 90.0))
    days = pd.to_datetime(["2022-01-01", "2022-01-02", "2022-01-05"], utc=True)
    r = mw.last_report_features(metar, spec, days).set_index("init_time")
    assert r.loc[days[0], "obs_spd"] == 12.0  # the 07:10 report is after the cut
    assert r.loc[days[0], "obs_time_max"] == t[1] and r.loc[days[0], "obs_time_max"] + pd.Timedelta(minutes=10) <= days[0] + pd.Timedelta(hours=7, minutes=40)
    assert r.loc[days[1], "obs_spd"] == 30.0  # the 07:10 report of the day before is the last one before the cut of the 2nd
    assert r.loc[days[2], "obs_missing"] == 0.0 and r.loc[days[2], "obs_spd"] == 8.0  # the 2022-01-04 07:00 one is <= the cut of the 5th
    r2 = mw.last_report_features(metar.iloc[:2], spec, pd.to_datetime(["2022-01-05"], utc=True))
    assert r2["obs_missing"].iloc[0] == 1.0 and np.isnan(r2["obs_spd"].iloc[0])  # 70 h+ without a report


# --------------------------------------------------------------------------- rain of N4
def test_has_rain_looks_at_present_weather_groups_before_tempo():
    assert mf.has_rain("LEBL 011030Z 24008KT 9999 -RA FEW030 12/10 Q1015")
    assert mf.has_rain("LEBL 011030Z 24008KT 4000 +SHRA BKN020 12/10 Q1015")
    assert mf.has_rain("LEBL 011030Z 24008KT 4000 FZDZ BKN020 12/10 Q1015")
    assert not mf.has_rain("LEBL 011030Z 24008KT 9999 FEW030 12/10 Q1015 TEMPO RA")  # the group after TEMPO is a forecast
    assert not mf.has_rain("LEBL 011030Z 24008KT 9999 FEW030 12/10 Q1015 RMK RA")
    assert not mf.has_rain("LEBL 011030Z 24008KT 9999 RERA FEW030 12/10 Q1015")  # recent weather is not present weather
    assert not mf.has_rain("LERA 011030Z 24008KT CAVOK 12/10 Q1015")  # an identifier that contains RA
    assert not mf.has_rain("LEBL 011030Z 24008KT 5000 BR FEW030 12/10 Q1015")


def test_rain_window_needs_20_reports_and_uses_07_to_07():
    run_day = pd.Timestamp("2022-01-02")
    times = pd.date_range("2022-01-01 07:00", "2022-01-02 06:30", freq="30min", tz=UTC)  # 48 reports in [R-1d 07, R 07)
    rain = np.zeros(len(times), bool)
    rain[-1] = True  # 06:30 of the run day
    r, n, last = mf.rain_window(pd.Series(times), rain, [run_day])
    assert r[0] == 1.0 and n[0] == 48 and last[0] == times[-1]
    # a rain report AT 07:00 of the run day belongs to the next window
    t2 = times.append(pd.DatetimeIndex([pd.Timestamp("2022-01-02 07:00", tz=UTC)]))
    rain2 = np.append(np.zeros(len(times), bool), True)
    assert mf.rain_window(pd.Series(t2), rain2, [run_day])[0][0] == 0.0
    r3, n3, _ = mf.rain_window(pd.Series(times[:10]), rain[:10], [run_day])
    assert np.isnan(r3[0]) and n3[0] == 10


# --------------------------------------------------------------------------- the rolling origin
def _synthetic_frame(seed=0):
    """Two airports, 2020-10 .. 2024-12 daily cases of a 3-hour valid time with a weak signal."""
    rng = np.random.default_rng(seed)
    days = pd.date_range("2020-10-01", "2024-12-30", freq="D", tz=UTC).as_unit("ns")
    rows = []
    for a in ("AAA", "BBB"):
        x = rng.normal(size=len(days))
        o = (rng.uniform(size=len(days)) < 1 / (1 + np.exp(-(x - 1.5)))).astype(float)
        rows.append(pd.DataFrame({"icao": a, "init_time": days, "lead_h": 12, "valid_time": days + pd.Timedelta(hours=12),
                                  "x": x, "o": o}))
    f = pd.concat(rows, ignore_index=True)
    f["lo"], f["hi"] = f["init_time"], f["valid_time"]
    return f


class _Logit:
    kind = "logit"

    def __init__(self, cfg):
        self.l2, self.trainings, self.aux_fits = cfg["l2"], 1, 0

    def fit(self, train, split=None):
        from awr.postprocess.logistic import Logistic

        self.m = Logistic(self.l2).fit(train[["x"]], train["o"].to_numpy())
        self.n = len(train)
        return self

    def predict(self, df):
        return self.m.predict_proba(df[["x"]])


def _cand():
    return mo.Candidate("T1", "wind", "logit", mo.candidate_grid("logit"), mm.DEFAULTS["logit"], _Logit, "o", ("AAA", "BBB"))


def test_masks_use_the_four_times_and_the_cases_that_cross_a_cut_are_in_neither_year():
    f = pd.DataFrame({"lo": pd.to_datetime(["2021-12-31 00:00", "2022-01-01 00:00", "2022-12-30 00:00"], utc=True).as_unit("ns"),
                      "hi": pd.to_datetime(["2022-01-01 03:00", "2022-01-01 12:00", "2022-12-31 12:00"], utc=True).as_unit("ns")})
    assert list(mo.score_mask(f, 2022)) == [False, True, True]  # the first one crosses 2022-01-01
    assert list(mo.score_mask(f, 2021)) == [False, False, False]
    assert list(mo.train_mask(f, 2022)) == [False, False, False]
    assert list(mo.train_mask(f, 2023)) == [True, True, True]  # a case that crossed the 2022 cut is back at the 2023 origin


def test_choose_config_ties():
    grid = mo.candidate_grid("logit")
    assert mo.choose_config([0.1] * 9, grid, "logit") == 8  # largest l2
    assert mo.choose_config([0.1] * 9, mo.candidate_grid("hgb")[:8] * 2, "hgb") == 0  # first one
    assert mo.choose_config([0.3, 0.2, np.nan, 0.2 + 1e-14] + [0.5] * 5, grid, "logit") == 3  # tie within 1e-12: larger l2


def test_rolling_origin_inventory_and_chosen_configurations():
    f = _synthetic_frame()
    res = mo.run_candidate(f, _cand(), log=lambda *a: None)
    exp = res["experiments"]
    assert (exp["kind"] == "grid_eval").sum() == 27 and exp["evaluaciones"].sum() == 27  # 3 grids x 9
    assert exp.loc[exp.kind == "grid_eval", "entrenamientos"].sum() == 27 and (exp.kind == "final_fit").sum() == 1
    ch = res["chosen"]
    assert ch[2022] == mo.default_index(_cand().grid, mm.DEFAULTS["logit"])
    for y in (2023, 2024, 2025):  # the configuration of year y is the best of the grid that predicted y - 1
        sub = exp[(exp["kind"] == "grid_eval") & (exp["origin"] == y - 1)].sort_values("config_index")
        assert ch[y] == mo.choose_config(sub["loss"].tolist(), _cand().grid, "logit")
    p = res["predictions"]
    assert set(p["year"]) == {2022, 2023, 2024} and p.index.is_unique
    assert (exp.groupby(["origin"])["used_in_predictions"].sum()[[2022, 2023, 2024]] == 1).all()


def test_no_label_of_the_year_a_grid_predicts_reaches_its_configuration_or_predictions():
    f = _synthetic_frame()
    base = mo.run_candidate(f, _cand(), log=lambda *a: None)
    g = f.copy()
    late = g["lo"] >= mo.year_start(2024)  # shuffle every label of 2024: nothing of 2022, 2023 or 2024 may move
    g.loc[late, "o"] = np.random.default_rng(5).permutation(g.loc[late, "o"].to_numpy())
    alt = mo.run_candidate(g, _cand(), log=lambda *a: None)
    np.testing.assert_array_equal(base["predictions"]["p"].to_numpy(), alt["predictions"]["p"].to_numpy())
    assert base["chosen"][2022] == alt["chosen"][2022] and base["chosen"][2023] == alt["chosen"][2023] and base["chosen"][2024] == alt["chosen"][2024]
    # the final refit's configuration comes from the 2024 grid, which does see the 2024 labels
    assert base["experiments"].query("kind == 'grid_eval' and origin == 2024")["loss"].tolist() != alt["experiments"].query("kind == 'grid_eval' and origin == 2024")["loss"].tolist()


def test_paired_brier_weighs_airports_equally():
    df = pd.DataFrame({"icao": ["A"] * 3 + ["B"], "o": [0.0, 0.0, 0.0, 1.0]})
    assert mo.paired_brier(df, [0.0, 0.0, 0.0, 0.0], "o", ("A", "B")) == pytest.approx(0.5)  # (0 + 1) / 2, not 1 / 4
    assert mo.paired_brier(df, [0.0, 0.0, 0.0, 0.0], "o", ("A",)) == 0.0


# --------------------------------------------------------------------------- learners
def test_binary_net_has_one_head_and_predicts_probabilities():
    rng = np.random.default_rng(2)
    X = pd.DataFrame(rng.normal(size=(80, 3)), columns=list("abc"))
    Y = pd.DataFrame({"o": (X["a"] + rng.normal(size=80) > 0.5).astype(float)})
    sites = np.array(["A", "B"] * 40)
    net = mm.BinaryNet((4,), 1e-3, epochs=5, seeds=[0, 1], max_epochs=5)
    net.fit(X, Y, sites)
    p = net.predict(X, sites)
    assert list(p.columns) == ["o"] and ((p["o"] > 0) & (p["o"] < 1)).all()
    assert len(net.nets_) == 2
    ep = mm.search_epochs(mm.BinaryNet((4,), 1e-3, seeds=[0], max_epochs=6), X[:60], Y[:60], sites[:60], X[60:], Y[60:], sites[60:])
    assert 1 <= ep <= 6


def test_monotone_vector():
    assert mm.monotone_vector(["a", "b", "c"], ["a"], ["c"]) == [1, 0, -1]


# --------------------------------------------------------------------------- the E7 inventory
def test_check_inventory_matches_a_complete_run_and_flags_a_missing_evaluation():
    f = _synthetic_frame()
    res = mo.run_candidate(f, _cand(), log=lambda *a: None)
    exp = res["experiments"].assign(candidate="V1", risk="wind")
    e7 = pd.DataFrame({"candidato": ["V1", "V1[ajuste_final]"], "evaluaciones": [27, 0], "entrenamientos": [27, 1]})
    assert run.check_inventory(exp, e7)["match"].all()
    short = exp.drop(exp.index[exp["kind"] == "grid_eval"][0])
    assert not run.check_inventory(short, e7)["match"].all()


def test_the_real_e7_inventory_agrees_with_the_closed_tables():
    e7 = pd.read_csv(run.E7_PATH).set_index("candidato")
    wind = e7.loc[[c for c in e7.index if c.startswith("V") and "[" not in c]]
    fog = e7.loc[[c for c in e7.index if c.startswith("N") and "[" not in c]]
    assert wind["evaluaciones"].sum() == 159 and wind["entrenamientos"].sum() == 267
    assert fog["evaluaciones"].sum() == 159 and fog["entrenamientos"].sum() == 531
    for risk in ("wind", "fog"):
        reg = run.candidates(risk)
        assert {c: len(v.grid) for c, v in reg.items()} == {c: len(v.grid) for c, v in reg.items()}
        for cid, cand in reg.items():
            assert e7.loc[cid, "evaluaciones"] == 3 * len(cand.grid)


# --------------------------------------------------------------------------- the frame against the A0 predictions
@pytest.mark.data
def test_wind_frame_reproduces_the_a0_counts_and_labels():
    from awr import custody as cu
    from awr.config import DATA_DIR

    path = DATA_DIR / "phase7" / "a0" / "predictions_wind_LEPA.parquet"
    if not path.is_file():
        pytest.skip("no A0 predictions")
    df = mw.build_airport_frame("LEPA", cu.DevReader(), log=lambda *a: None)
    a0 = pd.read_parquet(path).dropna(subset=["p_pool_raw_aip_lepa_cola", "label_aip_lepa_cola"])
    a0 = a0[a0["lead_h"] >= 9]
    m = df.merge(a0, on=["init_time", "lead_h"], how="outer", indicator=True)
    assert (m["_merge"] == "both").all()
    np.testing.assert_array_equal(m["ifs_k"] / m["ifs_n"], m["p_ifs_raw_aip_lepa_cola"])
    np.testing.assert_array_equal(m["o"], m["label_aip_lepa_cola"])
    assert (df["avail_assumed"] <= df["init_time"] + pd.Timedelta(hours=7, minutes=40)).all()  # reader per emission (2.3)
    assert df["valid_time"].max() < pd.Timestamp("2025-01-01", tz=UTC) and df["lead_h"].between(9, 72).all()


def test_json_round_trip_of_configs():
    cfg = mo.candidate_grid("mlp")[0]
    assert json.loads(json.dumps(cfg, sort_keys=True))["weight_decay"] == cfg["weight_decay"]


# --------------------------------------------------------------------------- selection on a synthetic risk (files in a temp dir)
def _synthetic_wind_world(tmp_path, monkeypatch, n_per_year=90):
    from awr import contrasts as ct

    monkeypatch.setattr(run, "M3_DIR", tmp_path)
    rng = np.random.default_rng(3)
    days = pd.date_range("2020-10-01", "2024-12-30", freq="D", tz=UTC).as_unit("ns")
    parts = []
    for a in ct.WIND_AIRPORTS:
        base = rng.normal(size=len(days))
        o = (rng.uniform(size=len(days)) < 1 / (1 + np.exp(-(base * 1.5 - 1.0)))).astype(float)
        d = pd.DataFrame({"icao": a, "init_time": days, "lead_h": 12, "valid_time": days + pd.Timedelta(hours=12), "o": o,
                          "ifs_f": base + rng.normal(0, 0.5, len(days)), "gefs_f": base + rng.normal(0, 0.5, len(days)),
                          "xw_mean": rng.normal(size=len(days)), "xw_sd": rng.normal(size=len(days)), "tw_mean": rng.normal(size=len(days)),
                          "tw_sd": rng.normal(size=len(days)), "base": base})
        parts.append(d)
    f = pd.concat(parts, ignore_index=True)
    f["lead_h"] = 12.0
    f["lo"], f["hi"] = f["init_time"], f["valid_time"]
    f.to_parquet(run.frame_path("wind"), index=False)
    # V1 really fitted on the frame; the other candidates are noisy versions of its probabilities
    v1 = mo.Candidate("V1", "wind", "logit", mo.candidate_grid("logit"), mm.DEFAULTS["logit"],
                      lambda cfg: mm.WindLogit(mm.WIND_COLUMNS["V1"], cfg), "o", tuple(ct.WIND_AIRPORTS))
    res = mo.run_candidate(f, v1, log=lambda *a: None)
    res["experiments"].assign(started_utc="x").to_csv(run.cand_path("wind", "V1", "exp"), index=False)
    res["predictions"].rename_axis("rid").reset_index().to_parquet(run.cand_path("wind", "V1"), index=False)
    for i, cid in enumerate(("V2", "V3", "V4", "V5", "V6"), start=1):
        p = res["predictions"].copy()
        p["p"] = np.clip(p["p"] + rng.normal(0, 0.02 * i, len(p)), 0.001, 0.999)
        p.rename_axis("rid").reset_index().to_parquet(run.cand_path("wind", cid), index=False)
    return f, res


def test_combine_chooses_the_two_best_and_choose_returns_one_option_per_airport(tmp_path, monkeypatch):
    from awr import contrasts as ct
    from awr import m3_select as ms

    f, res = _synthetic_wind_world(tmp_path, monkeypatch)
    rec = ms.combine("wind")
    loss = pd.Series(rec["paired_loss_2023_2024"])
    assert set(rec["members"]) == set(loss.nsmallest(2).index)  # V1 (the exact fit) and the least noisy
    out = ms.choose("wind", log=lambda *a: None, n_boot=300)
    assert out["global"] in ("V1", "V2", "V3", "V4", "V5", "V6", "V8")
    assert set(out["options"]) == set(ct.WIND_AIRPORTS) and set(out["options"].values()) <= {"G", "L", "S"}
    assert len(out["filter"]) == 2 * len(ct.WIND_AIRPORTS) and out["filter_n_boot"] == 300
    # S eligibility is judged on the training of each origin
    el = pd.DataFrame(out["s_eligibility"])
    assert set(el["origin"]) == {2022, 2023, 2024, 2025}
    assert el.loc[el["origin"] == 2025, "n_pos"].ge(el.loc[el["origin"] == 2023, "n_pos"].to_numpy()).all()


def test_collect_experiments_and_the_manifest_of_files(tmp_path, monkeypatch):
    f, res = _synthetic_wind_world(tmp_path, monkeypatch)
    exp = run.collect_experiments()
    assert set(exp["candidate"]) == {"V1"} and (exp["kind"] == "grid_eval").sum() == 27
