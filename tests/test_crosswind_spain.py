"""Tests of ``awr.crosswind_spain`` (plan v4, 4.1-4.3): the adapter for airports without ``PREFERENTIAL``."""
import numpy as np
import pandas as pd
import pytest

from awr import crosswind as cw
from awr import crosswind_spain as cs
from awr.runways import RUNWAYS


# --------------------------------------------------------------------------- synthetic data
def make_metar(seed=0, days=120, drop=0.15):
    rng = np.random.default_rng(seed)
    t = pd.date_range("2022-01-01", periods=days * 48, freq="30min", tz="UTC")
    t = t[rng.random(len(t)) > drop]
    n = len(t)
    spd = rng.integers(0, 36, n).astype(float)
    gust = np.where(rng.random(n) < 0.4, spd + rng.integers(-3, 16, n), np.nan)  # sometimes below the mean
    drct = rng.integers(1, 37, n) * 10.0
    vrb = rng.random(n) < 0.05
    drct = np.where(vrb, np.nan, drct)
    drct = np.where(rng.random(n) < 0.02, np.nan, drct)  # direction missing without the VRB flag
    return pd.DataFrame({"valid": t, "drct": drct, "sknt": spd, "gust": gust, "is_vrb": vrb})


def frozen_specs(site):
    """The frozen LEMD / LEMG events written as specs (bearings from the frozen RUNWAYS / PREFERENTIAL)."""
    cfg = cw.PREFERENTIAL[site]
    e3 = cs.WindEventSpec(site, "E3", "aip", tuple(float(b) for b in cfg.bearings(site, "core")),
                          cfg.crosswind_kt, cfg.tailwind_kt, cfg.inclusive, False, cfg.local_window)
    e2 = cs.WindEventSpec(site, "E2_20", "axis", tuple(e.true_bearing_deg for e in RUNWAYS[site]), 20.0, None, True)
    return e3, e2


def spec_at(kind, xw, tw=None, inclusive=False, bearings=(0.0, 180.0), mean=False):
    return cs.WindEventSpec("TEST", "t", kind, bearings, xw, tw, inclusive, mean)


# --------------------------------------------------------------------------- 1. bit-by-bit against the frozen code
@pytest.mark.parametrize("site", ["LEMD", "LEMG"])
def test_observed_events_reproduce_frozen_E3_and_E2_20(site):
    metar = make_metar(seed=3)
    times = pd.date_range("2022-01-02", "2022-04-25", freq="3h", tz="UTC")
    ref = cw.observed_series(metar, site, times)
    e3, e2 = frozen_specs(site)
    for spec, col in ((e3, "E3"), (e2, "E2_20")):
        mine = cs.observed_labels(metar, spec, times)["label"].to_numpy()
        np.testing.assert_array_equal(mine, ref[col].to_numpy(), err_msg=col)  # NaN positions included
        assert np.isfinite(mine).sum() > 100 and np.nansum(mine) > 5  # the comparison is not vacuous
    # variable-wind sensitivity: reports without direction excluded, >= 4 reports WITH direction
    for spec, col in ((e3, "E3_novrb"), (e2, "E2_20_novrb")):
        mine = cs.observed_labels(metar, spec, times, novrb=True)["label"].to_numpy()
        np.testing.assert_array_equal(mine, ref[col].to_numpy(), err_msg=col)


@pytest.mark.parametrize("site", ["LEMD", "LEMG"])
def test_member_events_reproduce_frozen_E3_and_E2_20(site):
    rng = np.random.default_rng(7)
    shape = (400, 51)
    u, v = rng.normal(0, 7, shape), rng.normal(0, 7, shape)
    gust = np.abs(rng.normal(9, 4, shape)) + 0.5
    for a in (u, gust):  # missing values and a missing gust with a finite vector wind
        a[rng.random(shape) < 0.03] = np.nan
    u[0], v[0], gust[0] = 0.0, 0.0, 0.0  # calm
    sf, gf = rng.uniform(0.6, 1.5, (shape[0], 1)), rng.uniform(0.6, 1.5, (shape[0], 1))
    q = cw.member_quantities(u, v, gust, site, speed_factor=sf, gust_factor=gf)
    ref = cw.events_from_quantities(q, site)
    e3, e2 = frozen_specs(site)
    for spec, col in ((e3, "E3"), (e2, "E2_20")):
        mine = cs.member_indicator(spec, u, v, gust, sf, gf)
        np.testing.assert_array_equal(mine, ref[col], err_msg=col)
        assert 0 < np.nansum(mine) < np.isfinite(mine).sum()
    # the per-case counts agree with the phase-1 pipeline's (window mask included)
    from awr import pipeline as P

    cases = pd.DataFrame({"valid_time": pd.date_range("2022-06-01", periods=shape[0], freq="3h", tz="UTC")})
    arrs = {"u10": u, "v10": v, "gust": gust}
    old = P.case_counts(cases, arrs, site, sf[:, 0], gf[:, 0])
    new = cs.case_counts(cases, arrs, e3, sf[:, 0], gf[:, 0])
    np.testing.assert_array_equal(new["k_E3"].to_numpy(), old["k_E3"].to_numpy())
    np.testing.assert_array_equal(new["n_E3"].to_numpy(), old["n_E3"].to_numpy())
    np.testing.assert_array_equal(new["mean_speed"].to_numpy(), old["mean_speed"].to_numpy())
    np.testing.assert_array_equal(new["mean_gspd"].to_numpy(), old["mean_gspd"].to_numpy())


def test_member_quantities_fails_without_preferential():
    """The reason this module exists."""
    with pytest.raises(KeyError):
        cw.member_quantities(np.ones((2, 3)), np.ones((2, 3)), np.ones((2, 3)), "LEZL")


# --------------------------------------------------------------------------- 2. equality at the limit
def test_equality_at_the_limit_strict_and_inclusive():
    d = np.array([90.0])  # wind from the east on a north-south strip: pure crosswind, no tail wind
    strict, incl = spec_at("aip", 20.0, None, False), spec_at("aip", 20.0, None, True)
    assert indicator(strict, [20.0], d) == 0.0 and indicator(incl, [20.0], d) == 1.0
    assert indicator(strict, [20.001], d) == 1.0
    # tail wind: wind from 180 on the 0 deg end is a pure tail wind of g
    tw_strict, tw_incl = spec_at("aip", None, 10.0, False), spec_at("aip", None, 10.0, True)
    d = np.array([180.0])
    assert indicator(tw_strict, [10.0], d) == 0.0 and indicator(tw_incl, [10.0], d) == 1.0
    # the common indicator keeps the plan's reading: xw_e >= 20 is an event, xw_e = 19.999 is not
    common = spec_at("common", 20.0, 10.0)
    assert indicator(common, [20.0], np.array([90.0])) == 1.0
    assert indicator(common, [19.999], np.array([90.0])) == 0.0
    assert indicator(spec_at("common", 15.0, 10.0), [15.0], np.array([90.0])) == 1.0
    # a tail wind of exactly 10 kt on the end that has the low crosswind: that end fails the tw limit,
    # the other end (head wind) meets both limits -> no event
    assert indicator(common, [10.0], np.array([0.0])) == 0.0


def indicator(spec, g, d, vrb=None):
    return cs.indicator(spec, np.asarray(g, float), np.asarray(d, float), vrb)


def test_common_indicator_needs_the_same_header_to_meet_both_limits():
    # Ends 0 and 90 deg, wind 25 kt from 168.5 deg: end 0 has the low crosswind but a big tail wind, end 90 has a
    # small tail wind but a big crosswind.  Each limit is met by SOME end; no end meets both -> event.
    spec = spec_at("common", 20.0, 10.0, bearings=(0.0, 90.0))
    xw, tw = cs._components(np.array([25.0]), np.array([168.5]), (0.0, 90.0))
    assert (xw < 20).any() and (tw < 10).any() and not ((xw < 20) & (tw < 10)).any()
    assert indicator(spec, [25.0], [168.5]) == 1.0
    # wind from 45 deg at 25 kt: head wind 17.7 on end 0 and xw 17.7 -> that end meets both -> no event
    assert indicator(spec, [25.0], [45.0]) == 0.0


def test_one_axis_common_is_best_axis_crosswind_with_direction_but_not_with_vrb():
    """Plan 4.2: one axis and a reported direction -> the common indicator equals E2_20; VRB does not."""
    rng = np.random.default_rng(1)
    g = rng.integers(0, 40, 4000).astype(float)
    d = rng.integers(1, 37, 4000) * 10.0
    brg = (89.74, 269.77)  # LEZL
    common = spec_at("common", 20.0, 10.0, bearings=brg)
    axis = spec_at("axis", 20.0, None, True, bearings=brg)
    np.testing.assert_array_equal(indicator(common, g, d), indicator(axis, g, d))
    vrb = np.ones(4000, bool)
    assert indicator(common, [10.0], [0.0], [True]) == 1.0  # xw = tw = 10: tw not < 10 -> event
    assert indicator(axis, [10.0], [0.0], [True]) == 0.0  # crosswind 10 kt < 20
    assert (indicator(common, g, d, vrb) != indicator(axis, g, d, vrb)).any()


# --------------------------------------------------------------------------- 3. variable wind
def test_variable_wind_ten_knots_common_is_event_lepa_is_not():
    lezl = cs.event_spec("LEZL", "comun_20_10")
    lepa = cs.event_spec("LEPA", "aip_lepa_cola")
    for spec, expect in ((lezl, 1.0), (lepa, 0.0)):
        assert indicator(spec, [10.0], [np.nan], [True]) == expect
    # LEPA: 10 kt is the limit (">"), 11 kt is an event
    assert indicator(lepa, [11.0], [np.nan], [True]) == 1.0
    # LEIB (limit 5 kt): variable wind of 6 kt is an event on both the gust and the mean-wind versions
    assert indicator(cs.event_spec("LEIB", "aip_leib_cola"), [6.0], [np.nan], [True]) == 1.0


def test_variable_wind_report_through_the_metar_path():
    t = pd.date_range("2024-01-01 00:30", periods=6, freq="30min", tz="UTC")  # window (00:00, 03:00]
    metar = pd.DataFrame({"valid": t, "drct": np.nan, "sknt": 10.0, "gust": np.nan, "is_vrb": True})
    lab = cs.observed_labels(metar, cs.event_spec("LEZL", "comun_20_10"), pd.DatetimeIndex([t[-1].ceil("3h")]))
    assert lab["label"].iloc[0] == 1.0
    lab = cs.observed_labels(metar, cs.event_spec("LEPA", "aip_lepa_cola"), pd.DatetimeIndex([t[-1].ceil("3h")]))
    assert lab["label"].iloc[0] == 0.0
    # sensitivity: variable reports are left out -> no report with a direction -> label missing
    lab = cs.observed_labels(metar, cs.event_spec("LEZL", "comun_20_10"), pd.DatetimeIndex([t[-1].ceil("3h")]), novrb=True)
    assert np.isnan(lab["label"].iloc[0])


# --------------------------------------------------------------------------- 4. missing gust
def test_missing_gust_uses_the_mean_wind_and_gust_below_mean_is_raised_to_it():
    t = pd.date_range("2024-01-01 00:30", periods=6, freq="30min", tz="UTC")
    lezl = cs.event_spec("LEZL", "comun_20_10")  # strip 09/27: wind from the north is a pure crosswind
    times = pd.DatetimeIndex([pd.Timestamp("2024-01-01 03:00", tz="UTC")])

    def label(sknt, gust):
        m = pd.DataFrame({"valid": t, "drct": 0.0, "is_vrb": False, "sknt": sknt, "gust": gust})
        return cs.clean_reports(m)["g"].iloc[0], cs.observed_labels(m, lezl, times)["label"].iloc[0]

    assert label(22.0, np.nan) == (22.0, 1.0)  # no gust group: g = mean wind (22 kt crosswind >= 20)
    assert label(12.0, np.nan) == (12.0, 0.0)
    assert label(22.0, 8.0) == (22.0, 1.0)  # a gust group below the mean wind does not lower g
    assert label(12.0, 25.0) == (25.0, 1.0)  # the gust group is what makes the event


def test_member_without_gust_is_undefined_for_gust_events():
    u = np.array([[3.0, 3.0]])
    v = np.array([[1.0, 1.0]])
    g = np.array([[np.nan, 8.0]])
    ev = cs.member_indicator(cs.event_spec("LEZL", "comun_20_10"), u, v, g)
    assert np.isnan(ev[0, 0]) and np.isfinite(ev[0, 1])
    assert np.isnan(cs.member_indicator(cs.event_spec("LEZL", "comun_20_10"), u, v, None)).all()
    # the secondary LEIB event with the mean wind needs no gust field
    mean = cs.member_indicator(cs.event_spec("LEIB", "aip_leib_cola_medio"), u, v, None)
    assert np.isfinite(mean).all()


# --------------------------------------------------------------------------- 5. at least 4 reports
def test_window_with_three_reports_has_a_null_label_and_four_defines_it():
    spec = cs.event_spec("LEZL", "comun_20_10")
    times = pd.DatetimeIndex([pd.Timestamp("2024-01-01 03:00", tz="UTC")])
    mk = lambda n: pd.DataFrame({"valid": pd.date_range("2024-01-01 00:30", periods=n, freq="30min", tz="UTC"),
                                 "drct": 0.0, "sknt": 30.0, "gust": 40.0, "is_vrb": False})
    assert np.isnan(cs.observed_labels(mk(3), spec, times)["label"].iloc[0])
    assert cs.observed_labels(mk(4), spec, times)["label"].iloc[0] == 1.0
    assert cs.observed_labels(mk(3), spec, times)["n_reports"].iloc[0] == 3
    # the report at 00:00 belongs to the previous window (t - 3 h, t]; the one at 03:00 to this one
    edge = pd.DataFrame({"valid": pd.to_datetime(["2024-01-01 00:00", "2024-01-01 01:00", "2024-01-01 02:00",
                                                  "2024-01-01 03:00"], utc=True),
                         "drct": 0.0, "sknt": 5.0, "gust": np.nan, "is_vrb": False})
    assert cs.observed_labels(edge, spec, times)["n_reports"].iloc[0] == 3
    # novrb: four reports but only three with a direction -> missing
    m4 = mk(4).assign(drct=[0.0, 0.0, 0.0, np.nan], is_vrb=[False, False, False, True])
    assert cs.observed_labels(m4, spec, times)["label"].iloc[0] == 1.0
    assert np.isnan(cs.observed_labels(m4, spec, times, novrb=True)["label"].iloc[0])


# --------------------------------------------------------------------------- the ten airports
def test_plan_bearings_agree_with_the_json_and_a_mismatch_stops():
    cs.event_spec("LEBL", "aip_lebl_dia")
    cs.event_spec("LEBL", "aip_lebl_noche")
    cs.event_spec("LEPA", "aip_lepa_cola")
    cs.event_spec("LEIB", "aip_leib_cola")
    bad = cs.load_runways()
    import copy

    bad = copy.deepcopy(bad)
    for e in bad["airports"]["LEPA"]["ad_2_12"]["ends"]:
        if e["designator"] == "24L":
            e["true_bearing_deg"] = 241.0
    with pytest.raises(ValueError, match="differ from the plan"):
        cs.event_spec("LEPA", "aip_lepa_cola", runways=bad)


def test_usable_headers_exclude_only_the_end_the_aip_declares_unavailable():
    assert len(cs.usable_bearings("LEBL")) == 5  # 20 is not available for landing; displaced 06L stays
    assert len(cs.usable_bearings("LEBB")) == 4  # displaced thresholds and unusable stretches do not remove ends
    assert len(cs.usable_bearings("LEZL")) == 2


def test_lebl_day_and_night_windows_follow_local_time_with_dst():
    day, night = cs.event_spec("LEBL", "aip_lebl_dia"), cs.event_spec("LEBL", "aip_lebl_noche")
    # 2024-07-01 05:00 UTC = 07:00 CEST (day starts), 21:00 UTC = 23:00 CEST (night starts)
    t = pd.to_datetime(["2024-07-01 04:59", "2024-07-01 05:00", "2024-07-01 20:59", "2024-07-01 21:00",
                        "2024-01-15 05:59", "2024-01-15 06:00", "2024-01-15 21:59", "2024-01-15 22:00"], utc=True)
    np.testing.assert_array_equal(cs.in_local_window(t, day), [0, 1, 1, 0, 0, 1, 1, 0])
    np.testing.assert_array_equal(cs.in_local_window(t, night), ~cs.in_local_window(t, day))
    lab = cs.observed_labels(
        pd.DataFrame({"valid": pd.date_range("2024-07-01 00:30", periods=40, freq="30min", tz="UTC"),
                      "drct": 0.0, "sknt": 5.0, "gust": np.nan, "is_vrb": False}),
        day, pd.DatetimeIndex([pd.Timestamp("2024-07-01 03:00", tz="UTC"), pd.Timestamp("2024-07-01 12:00", tz="UTC")]))
    assert np.isnan(lab["label"].iloc[0]) and lab["label"].iloc[1] == 0.0  # 05:00 CEST is night; noon is day


def test_effective_events_follow_E4():
    e4 = pd.read_csv(cs.E4_PATH).set_index("icao")
    assert set(e4.index) == {"LEBL", "LEPA", "LEAL", "GCLP", "GCTS", "GCXO", "LEVC", "LEZL", "LEBB", "LEIB"}
    for icao, row in e4.iterrows():
        spec = cs.effective_event(icao)
        assert spec.event_id == row["evento_efectivo"] and spec.icao == icao
        assert spec.kind == ("common" if row["escalón"] != "aip" else "aip")
    assert cs.effective_event("LEBL").local_window == (7, 23)


def test_agrees_with_the_audit_formulas_used_for_E4():
    """``awr.g0_audit`` wrote the observation side of these formulas for the reserve chain; they must agree."""
    pytest.importorskip("awr.g0_audit")
    from awr import g0_audit as ga

    rng = np.random.default_rng(5)
    g = rng.integers(0, 45, 6000).astype(float)
    d = np.where(rng.random(6000) < 0.06, np.nan, rng.integers(1, 37, 6000) * 10.0)
    vrb = np.isnan(d) | (rng.random(6000) < 0.05)
    for icao in ("LEBL", "LEPA", "LEIB", "LEBB", "LEAL"):
        for eid in cs.event_ids(icao):
            spec = cs.event_spec(icao, eid)
            if eid == "aip_lebl_noche" or eid == "aip_leib_cola_medio":
                continue  # secondary events: not in the audit
            if spec.kind == "aip":
                mine = indicator(spec, g, d, vrb)
                ref = ga.report_indicator_aip(g, d, vrb, spec.bearings, spec.xw_limit, spec.tw_limit)
            else:
                mine = indicator(spec, g, d, vrb)
                ref = ga.report_indicator_common(g, d, vrb, spec.bearings, spec.xw_limit)
            np.testing.assert_array_equal(mine == 1.0, ref, err_msg=f"{icao} {eid}")


def test_pooled_forecast_needs_both_models_and_weighs_members_equally():
    k = {"ifs": np.array([10.0, 5.0, np.nan]), "gefs": np.array([5.0, np.nan, 5.0])}
    n = {"ifs": np.array([51.0, 51.0, 0.0]), "gefs": np.array([31.0, 0.0, 31.0])}
    p = cs.pooled_forecast(k, n)
    assert p[0] == pytest.approx(15 / 82)
    assert np.isnan(p[1]) and np.isnan(p[2])
