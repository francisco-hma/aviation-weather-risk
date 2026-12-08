"""Protocol section 7 references: C, P, P0, D_B and D_A0 on synthetic data only."""
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr.nowcast import refs, solar
from awr.nowcast.asof import AsofReader
from awr.nowcast.daily import interpolate_logit
from awr.nowcast.live_daily import series_run
from awr.nowcast.metar_text import Report
from awr.nowcast.tramo import Case

LAT = pd.Timedelta(minutes=10)
SITES = ("LEBL", "GCXO", "LEZL")
T = lambda value: pd.Timestamp(value, tz="UTC")  # noqa: E731


def _cases(rows) -> pd.DataFrame:
    """rows: (icao, event, t0, lead, label, state)."""
    frame = pd.DataFrame(rows, columns=["icao", "event", "t0", "lead", "label", "state"])
    frame["t0"] = pd.to_datetime(frame["t0"], utc=True)
    frame["cutoff"] = frame["t0"] - pd.Timedelta(minutes=8)
    frame["valid"] = frame["t0"] + pd.to_timedelta(frame["lead"], unit="h")
    return frame.astype({"label": float, "state": float})


def _labels_of(cases: pd.DataFrame) -> pd.DataFrame:
    cases = cases.assign(valid=refs.valid_of(cases))
    return cases[["icao", "event", "valid", "label"]].drop_duplicates(["icao", "event", "valid"]).reset_index(drop=True)


def _world(seed=0, start="2017-01-01", stop="2025-04-01"):
    """Cases every 8 h on three airports, labels shared by window end, and B / A0 daily rows of both risks."""
    rng = np.random.default_rng(seed)
    t0 = pd.date_range(T(start) + pd.Timedelta("20min"), T(stop), freq="8h")
    valid = pd.DatetimeIndex(sorted({t + pd.Timedelta(hours=k) for t in t0 for k in refs.LEADS}))
    truth = {(s, e): pd.Series(rng.random(len(valid)) < 0.3, index=valid).astype(float)
             for s in SITES for e in refs.EVENTS}
    state = {s: pd.Series((rng.random(len(t0)) < 0.3).astype(float), index=t0) for s in SITES}
    rows = []
    for s in SITES:
        for e in refs.EVENTS:
            for k in refs.LEADS:
                v = t0 + pd.Timedelta(hours=k)
                rows.append(pd.DataFrame({"icao": s, "event": e, "t0": t0, "lead": k,
                                          "label": truth[(s, e)].reindex(v).to_numpy(), "state": state[s].to_numpy()}))
    cases = pd.concat(rows, ignore_index=True)
    cases["cutoff"] = cases["t0"] - pd.Timedelta(minutes=8)
    cases["valid"] = cases["t0"] + pd.to_timedelta(cases["lead"], unit="h")
    runs = pd.date_range(T(start) - pd.Timedelta(days=2), T(stop), freq="D")
    daily = []
    for s in SITES:
        for series, first in (("B", T("2022-01-01")), ("A0", T("2020-10-15"))):
            r = runs[runs >= first]
            grid = pd.MultiIndex.from_product([r, np.arange(9, 73, 3)], names=["init_time", "lead_h"]).to_frame(index=False)
            grid["valid_time"] = grid["init_time"] + pd.to_timedelta(grid["lead_h"], unit="h")
            fit_cut = (pd.to_datetime(grid["init_time"].dt.year.astype(str), format="%Y", utc=True)
                       if series == "B" else grid["init_time"])
            daily.append(grid.drop(columns="lead_h").assign(icao=s, risk="wind", series=series,
                                                            p=rng.uniform(0.02, 0.6, len(grid)), fit_cut=fit_cut))
            fog = pd.DataFrame({"init_time": r, "valid_time": r + pd.Timedelta(days=1)})
            fog_cut = (pd.to_datetime(fog["init_time"].dt.year.astype(str), format="%Y", utc=True)
                       if series == "B" else fog["init_time"])
            daily.append(fog.assign(icao=s, risk="fog", series=series, p=rng.uniform(0.02, 0.6, len(fog)),
                                    fit_cut=fog_cut))
    daily = pd.concat(daily, ignore_index=True).assign(source="synthetic.parquet", source_sha256="0" * 64)
    # Informative B: where B exists, the label of t_k follows it.
    for risk, event in (("wind", "wind"), ("fog", "v800")):
        sub = cases[cases["event"].eq(event)]
        x = refs.daily_at_cases(sub, daily[daily["risk"].eq(risk)], risk, "B")["x"]
        lift = pd.Series(np.where(np.isfinite(x), rng.random(len(sub)) < 1 / (1 + np.exp(-x)), np.nan), index=sub.index)
        first = pd.DataFrame({"icao": sub["icao"], "valid": sub["valid"], "lift": lift}).dropna()
        first = first.drop_duplicates(["icao", "valid"]).set_index(["icao", "valid"])["lift"]
        new = first.reindex(pd.MultiIndex.from_frame(sub[["icao", "valid"]])).to_numpy()
        cases.loc[sub.index, "label"] = np.where(np.isfinite(new), new, sub["label"].to_numpy())
    return _labels_of(cases), cases, daily


@pytest.fixture(scope="module")
def world():
    return _world()


def _all_refs(labels, cases, daily, cut):
    return refs.build_refs(labels, cases, daily, cut, LAT)


def _same(a: refs.Refs, b: refs.Refs):
    pd.testing.assert_frame_equal(a.climatology, b.climatology)
    pd.testing.assert_frame_equal(a.persistence, b.persistence)
    pd.testing.assert_frame_equal(a.levels, b.levels)
    assert a.maps == b.maps


# --------------------------------------------------------------------------- solar
def test_solar_elevation_is_noaa_without_refraction():
    lat, lon = solar.airport_point("LEMD")
    times = pd.date_range(T("2024-06-21 10:00"), T("2024-06-21 14:00"), freq="1min")
    elev = solar.solar_elevation(lat, lon, times)
    assert elev.max() == pytest.approx(90 - lat + 23.44, abs=0.05)  # noon at the solstice
    noon = times[elev.argmax()]
    assert T("2024-06-21 12:12") <= noon <= T("2024-06-21 12:17")  # longitude -3.56° and equation of time -1.6 min
    # The equation of time moves solar noon: about 11:58 UTC on 3 November, about 12:28 UTC on 10 February.
    for day, expected in (("2024-11-03", "11:58"), ("2024-02-10", "12:28")):
        minutes = pd.date_range(T(f"{day} 10:00"), T(f"{day} 14:00"), freq="1min")
        noon_day = minutes[solar.solar_elevation(lat, lon, minutes).argmax()]
        assert abs(noon_day - T(f"{day} {expected}")) <= pd.Timedelta(minutes=2)
    assert refs.noleap_doy(pd.DatetimeIndex([T("2024-02-29"), T("2024-02-28"), T("2024-12-31")])).tolist() == [59, 59, 365]


def test_night_is_decided_at_the_exact_t0():
    lat, lon = solar.airport_point("LEBL")
    minutes = pd.date_range(T("2024-03-01 05:00"), T("2024-03-01 08:00"), freq="1min")
    rise = minutes[np.argmax(solar.solar_elevation(lat, lon, minutes) >= 0)]
    cal = refs.calendar(_cases([("LEBL", "v800", rise - pd.Timedelta(minutes=1), 1, 0, 0),
                                ("LEBL", "v800", rise + pd.Timedelta(minutes=1), 1, 0, 0)]))
    assert cal["night"].tolist() == [1, 0]


def test_one_month_hour_cell_splits_into_two_level_two_cells():
    a, b = T("2024-03-02 06:20"), T("2024-03-30 06:20")  # LEBL sunrise: ~06:20 UTC early March, ~05:40 late March
    cal = refs.calendar(_cases([("LEBL", "v800", a, 1, 0, 0), ("LEBL", "v800", b, 1, 0, 0)]))
    assert cal[["month", "hour", "season"]].drop_duplicates().shape[0] == 1  # one level-1 cell
    assert cal["night"].tolist() == [1, 0]  # two level-2 cells


# --------------------------------------------------------------------------- end of year
def test_climatology_window_wraps_around_the_end_of_the_year():
    rows = [("LEBL", "v800", f"{y}-01-0{d} 11:20", 1, 1, 0) for y in range(2013, 2023) for d in (2, 3)]
    table, _ = refs.climatology_table(_labels_of(_cases(rows)), "2023-01-01", events=("v800",))
    c = lambda m, d, h: table.query(f"doy == {refs.noleap_doy(pd.DatetimeIndex([T(f'2021-{m}-{d}')]))[0]} and hour == {h}")["c"].item()  # noqa: E731
    assert c(12, 20, 12) == 1 and c(12, 20, 11) == 1 and c(12, 20, 13) == 1  # 13 days back over New Year, +-1 h
    assert np.isnan(c(12, 16, 12)) and np.isnan(c(12, 20, 14))  # 17 days away; 2 h away


def test_membership_by_t_k_without_latency_at_the_end_of_the_year():
    cases = _cases([
        ("LEBL", "v800", "2022-12-31 22:50", 1, 1, 1),  # window ends 23:50: in, whatever LAT_METAR
        ("LEBL", "v800", "2022-12-31 23:20", 1, 1, 1),  # ends 00:20 of the new year: out
        ("LEBL", "v800", "2022-12-31 23:50", 6, 1, 1),  # issued in the old year, label in the new: out
    ])
    kept = refs.select_cases(cases, "v800", "2023-01-01")
    assert kept["t0"].tolist() == [T("2022-12-31 22:50")]
    assert len(refs.select_labels(_labels_of(cases), "v800", "2023-01-01")) == 1
    assert refs.calendar(kept)[["month", "hour", "season"]].values.tolist() == [[12, 22, "DJF"]]


def test_climatology_refuses_two_labels_for_one_window_end():
    labels = pd.DataFrame({"icao": "LEBL", "event": "v800", "valid": [T("2020-05-01 10:20")] * 2, "label": [0.0, 1.0]})
    with pytest.raises(ValueError, match="two labels"):
        refs.climatology_table(labels, "2023-01-01", events=("v800",))


def test_c_takes_the_first_window_end_of_its_years_and_p_purges_its_pair():
    # Wind, cut 2023: t_k = 2018-01-01 00:50 is in C (window_start <= t_k), but its case issued on 2017-12-31 is
    # not a pair of P (t_cut before the years).
    cases = _cases([("LEBL", "wind", "2017-12-31 23:50", 1, 1, 0)])
    assert len(refs.select_labels(_labels_of(cases), "wind", "2023-01-01")) == 1
    assert refs.select_cases(cases, "wind", "2023-01-01").empty


def test_wind_years_are_the_five_calendar_years_before_the_cut():
    cases = _cases([("LEBL", "wind", "2017-12-31 20:20", 1, 1, 1), ("LEBL", "wind", "2018-01-01 00:20", 1, 1, 1),
                    ("LEBL", "v800", "2017-12-31 20:20", 1, 1, 1)])
    assert refs.select_cases(cases, "wind", "2023-01-01")["t0"].tolist() == [T("2018-01-01 00:20")]
    assert len(refs.select_cases(cases, "v800", "2023-01-01")) == 1  # fog: from 2012
    with pytest.raises(ValueError):
        refs.check_cut("2022-01-01")


# --------------------------------------------------------------------------- invariance and 2025
@pytest.mark.parametrize("cut", refs.CUTS)
def test_tables_and_maps_ignore_every_label_after_the_cut(world, cut):
    labels, cases, daily = world
    base = _all_refs(labels, cases, daily, cut)
    late_l, late_c = labels["valid"] >= cut, cases["valid"] >= cut
    labels2, cases2, daily2 = labels.copy(), cases.copy(), daily.copy()
    labels2.loc[late_l, "label"] = 1 - labels2.loc[late_l, "label"]
    cases2.loc[late_c, "label"] = 1 - cases2.loc[late_c, "label"]
    cases2.loc[late_c, "state"] = 1 - cases2.loc[late_c, "state"]
    daily2.loc[daily["init_time"] >= cut, "p"] = 0.99  # runs that no case before the cut can use
    _same(base, _all_refs(labels2, cases2, daily2, cut))
    for part in ("climatology", "persistence", "maps"):
        for span in base.meta[part].values():
            assert span["last"] is None or pd.Timestamp(span["last"]) < cut
    for fitted in base.maps.values():
        assert pd.Timestamp(fitted["run_last"]) < cut


def test_no_input_row_from_2025_reaches_any_cut(world, tmp_path):
    labels, cases, daily = world
    assert labels["valid"].max() >= T("2025-02-01")  # the synthetic world does reach into 2025
    first = refs.write_refs(_all_refs(labels, cases, daily, "2025-01-01"), tmp_path / "a")
    keep = cases["valid"] < T("2025-01-01")
    second = refs.write_refs(_all_refs(labels[labels["valid"] < T("2025-01-01")], cases[keep],
                                       daily[daily["init_time"] < T("2025-01-01")], "2025-01-01"), tmp_path / "b")
    assert first["files"] == second["files"]  # same bytes, so nothing from 2025 was used
    for part in ("climatology", "persistence", "maps"):
        for span in first[part].values():
            assert span["last"] is None or span["last"] < "2025-01-01"
    assert set(first["maps"]) == {"D_B_wind", "D_A0_wind", "D_B_fog", "D_A0_fog"} and not first["map_failures"]
    assert set(first["code_sha256"]) == set(refs.CODE_FILES) and first["lat_metar_min"] == 10
    again = refs.write_refs(_all_refs(labels, cases, daily, "2025-01-01"), tmp_path / "c")
    assert again["files"] == first["files"]  # deterministic artefacts


def test_compact_frame_gives_the_same_references(world):
    labels, cases, daily = world
    full = _all_refs(labels, cases, daily, "2024-01-01")
    small = _all_refs(labels, refs.compact(cases), daily, "2024-01-01")
    _same(full, small)


# --------------------------------------------------------------------------- P
def _p_world():
    """State 1 has 40 pairs at lead 1 and 10 at lead 2 (all airports together); state 0 is plentiful."""
    rows = []
    t0 = pd.date_range(T("2015-01-01 00:20"), periods=400, freq="1D")
    for i, t in enumerate(t0):
        rows += [("LEBL", "v800", t, k, 0 if i % 5 else 1, 0) for k in (1, 2)]
        rows += [("GCXO", "v800", t + pd.Timedelta(hours=1), k, 0, 0) for k in (1, 2)]
    rows += [("GCXO", "v800", t + pd.Timedelta("30min"), 1, 1, 1) for t in t0[:40]]
    rows += [("GCXO", "v800", t + pd.Timedelta("30min"), 2, 1, 1) for t in t0[:10]]
    return _cases(rows)


def test_with_state_one_p_is_c_only_at_level_five():
    cases = _p_world()
    clim, _ = refs.climatology_table(_labels_of(cases), "2023-01-01", events=("v800",))
    pers, _ = refs.persistence_table(cases, "2023-01-01", events=("v800",))
    got = refs.persistence_at(pers, clim, cases)
    c = refs.climatology_at(clim, cases)
    one = cases["state"].eq(1).to_numpy()
    assert 5 in set(got.loc[one, "level"]) and set(got.loc[one, "level"]) - {5}
    assert (c[one] < 1).all()
    assert np.all((got["level"].to_numpy() == 5)[one] == np.isclose(got["p"].to_numpy(), c)[one])
    assert np.all(got.loc[one & (got["level"] < 5).to_numpy(), "p"] == 1.0)
    assert got.loc[cases["lead"].eq(2).to_numpy() & one, "level"].eq(5).all()


def test_back_off_is_resolved_per_case_and_counted_by_unit():
    # LEBL, state 0, lead 1, t0 at 06:20 every day of 2016: March splits into night (early) and day (late) at t0.
    t0 = pd.date_range(T("2016-01-01 06:20"), T("2016-12-31 06:20"), freq="1D")
    cases = _cases([("LEBL", "v800", t, 1, int(t.day % 3 == 0), 0) for t in t0])
    pers, _ = refs.persistence_table(cases, "2023-01-01", events=("v800",))
    keys = refs.calendar(cases)
    got = refs.resolve(pers, keys, "v800")
    march = keys["month"].eq(3).to_numpy()
    assert set(keys.loc[march, "night"]) == {0, 1}
    assert (got.loc[march, "level"] == 1).all()  # 31 pairs in March at 06 UTC: level 1 for both
    may = keys["month"].eq(5).to_numpy()
    rows = cases.copy()
    rows = rows[~(keys["month"].eq(4) & (rows["t0"].dt.day > 10)).to_numpy()]  # April has 10 pairs only
    pers2, _ = refs.persistence_table(rows, "2023-01-01", events=("v800",))
    k2 = refs.calendar(rows)
    g2 = refs.resolve(pers2, k2, "v800")
    april = k2["month"].eq(4).to_numpy()
    assert (g2.loc[april, "level"] == 2).all()  # its own MAM x day cell (> 30 pairs with May)
    spring_day = k2["season"].eq("MAM") & k2["night"].eq(0)
    assert (g2.loc[april, "n"] == spring_day.sum()).all()
    assert may.any()
    counts = refs.level_counts(pers2, rows, "2023-01-01")
    assert counts["cases"].sum() == len(rows)
    units = k2.drop_duplicates(refs.ALL_KEYS)
    assert counts["units"].sum() == len(units)
    assert set(counts["level"]) <= {1, 2, 3, 4, 5}


def test_p0_is_the_state():
    cases = _cases([("LEBL", "v800", "2020-01-01 00:20", 1, 0, 1), ("LEBL", "v800", "2020-01-01 00:50", 1, 1, 0)])
    assert refs.p0(cases).tolist() == [1.0, 0.0]


# --------------------------------------------------------------------------- D
def test_daily_value_matches_the_asof_reader(world):
    _, cases, daily = world
    sub = cases[cases["event"].eq("wind") & cases["t0"].between(T("2023-03-01"), T("2023-03-04"))].copy()
    gap = daily.index[daily["risk"].eq("wind") & daily["series"].eq("B") & daily["icao"].eq("LEBL")
                      & daily["valid_time"].eq(T("2023-03-02 12:00"))]
    daily = daily.copy()
    daily.loc[gap, "p"] = np.nan  # a scheduled hour without value is never bridged
    got = refs.daily_at_cases(sub, daily[daily["risk"].eq("wind")], "wind", "B")
    rows = daily[daily["risk"].eq("wind")].assign(event="E")
    reader = AsofReader(lat_metar=LAT, lat_sat=pd.Timedelta(minutes=20), live=False)
    absent = 0
    for index, case in sub.iterrows():
        c = Case(case["t0"], int(case["lead"]))
        run = (c.cutoff - pd.Timedelta(hours=8)).normalize()
        inputs = reader.select(c, station=case["icao"], risk="wind", event="E", series="B",
                               daily_run=series_run(rows[rows["series"].eq("B")], "wind", run))
        if inputs.daily is None:
            absent += 1
            assert np.isnan(got.loc[index, "x"])
        else:
            assert got.loc[index, "x"] == pytest.approx(interpolate_logit(inputs.daily, c.valid))
            assert got.loc[index, "left_valid"] == inputs.daily.left_time
            assert got.loc[index, "right_valid"] == inputs.daily.right_time
    assert absent > 0


def test_daily_rows_off_the_grid_are_refused(world):
    _, cases, daily = world
    bad = daily[daily["risk"].eq("wind")].copy()
    bad.loc[bad.index[0], "valid_time"] += pd.Timedelta(hours=1)
    with pytest.raises(ValueError, match="grid"):
        refs.daily_at_cases(cases.head(5), bad, "wind", "B")
    fog = daily[daily["risk"].eq("fog")].copy()
    fog.loc[fog.index[0], "valid_time"] += pd.Timedelta(days=2)
    with pytest.raises(ValueError, match="grid"):
        refs.daily_at_cases(cases.head(5), fog, "fog", "B")


def test_fog_daily_value_is_the_night_probability_up_to_noon(world):
    _, cases, daily = world
    sub = cases[cases["event"].eq("v800") & cases["t0"].between(T("2023-03-01"), T("2023-03-03"))]
    x = refs.daily_at_cases(sub, daily[daily["risk"].eq("fog")], "fog", "B")
    run = (sub["cutoff"] - pd.Timedelta(hours=8)).dt.normalize()
    night_offset = (sub["valid"] - run - pd.Timedelta(days=1)) / pd.Timedelta(hours=1)
    inside = night_offset.between(0, 12).to_numpy()
    assert np.isfinite(x["x"].to_numpy()[inside]).all() and np.isnan(x["x"].to_numpy()[~inside]).all()


@pytest.mark.parametrize("risk,event", [("wind", "wind"), ("fog", "v800")])
def test_an_airport_without_the_series_gives_no_rows_and_no_error(world, risk, event):
    """LEMD and LEMG have no B at all: their daily columns must keep the time zone, not fail the whole mapping."""
    _, cases, daily = world
    sub = cases[cases["event"].eq(event) & cases["t0"].between(T("2023-03-01"), T("2023-03-05"))]
    sub = sub[sub["icao"].eq(sub["icao"].iloc[0])]
    none = daily[daily["risk"].eq(risk) & daily["icao"].eq("none")]
    x = refs.daily_at_cases(sub, none, risk, "B")
    assert x["x"].isna().all()
    for column in ("left_fit_cut", "right_fit_cut"):
        assert str(x[column].dt.tz) == "UTC" and x[column].isna().all()
    assert len(refs.map_rows(sub, x, risk, "B", "2024-01-01")) == 0


def test_absent_d_is_never_filled(world):
    labels, cases, daily = world
    built = _all_refs(labels, cases, daily, "2024-01-01")
    sub = cases[cases["event"].eq("wind") & cases["t0"].between(T("2021-06-01"), T("2022-02-01"))]
    x = refs.daily_at_cases(sub, daily[daily["risk"].eq("wind")], "wind", "B")
    d = refs.apply_map(built.maps["D_B_wind"], sub, x)
    before_b = (sub["cutoff"] < T("2022-01-01 08:00")).to_numpy()
    assert np.isnan(d[before_b]).all() and np.isfinite(d[~before_b]).all()
    assert np.isnan(refs.raw_d(x)[before_b]).all()
    assert np.isnan(refs.apply_map(built.maps["D_B_wind"], sub.assign(icao="LEMD"), x)).all()  # absent, not C
    fog = cases[cases["event"].eq("v800") & cases["t0"].between(T("2023-03-01"), T("2023-03-05"))]
    fx = refs.daily_at_cases(fog, daily[daily["risk"].eq("fog")], "fog", "B")
    fd = refs.apply_map(built.maps["D_B_fog"], fog, fx)
    afternoon = pd.DatetimeIndex(fog["valid"]).hour >= 12
    assert np.isnan(fd[afternoon]).all() and np.isfinite(fd[~afternoon & np.isfinite(fx["x"].to_numpy())]).all()
    lezl = fog["icao"].eq("LEZL").to_numpy() & ~afternoon & np.isfinite(fx["x"].to_numpy())
    assert lezl.any() and np.isfinite(fd[lezl]).all()  # applied to LEZL descriptively


@pytest.mark.parametrize("cut", refs.CUTS)
def test_maps_use_only_out_of_sample_rows_before_the_cut(world, cut):
    labels, cases, daily = world
    full = _all_refs(labels, cases, daily, cut).maps
    b = full["D_B_wind"]
    assert pd.Timestamp(b["valid_first"]).year == 2022 and pd.Timestamp(b["valid_last"]) < cut
    assert pd.Timestamp(b["fit_cut_last"]) <= pd.Timestamp(b["run_last"])
    assert pd.Timestamp(full["D_A0_wind"]["valid_first"]) < T("2021-01-01")  # A0 from its first causal year
    assert set(full["D_B_fog"]["intercepts"]) <= {str(h) for h in range(12)}
    assert "LEZL" in full["D_B_wind"]["intercepts"]  # LEZL is only left out of the fog fits
    assert full["D_B_wind"]["b"] > 0.3 and full["D_B_wind"]["estimator"] == "firth"


def _fit_rows(world, cut, mutate):
    labels, cases, daily = world
    sub = cases[cases["event"].eq("wind")]
    x = refs.daily_at_cases(sub, daily[daily["risk"].eq("wind")], "wind", "B")
    x = mutate(x.copy())
    return refs.map_rows(sub, x, "wind", "B", cut)


def test_a_map_row_needs_both_ends_out_of_sample_and_the_case_before_the_cut(world):
    cut = T("2024-01-01")
    base = _fit_rows(world, cut, lambda x: x)
    victim = base.index[100]

    def late_fit(x):  # only the right end was fitted after the run
        x.loc[victim, "right_fit_cut"] = x.loc[victim, "run"] + pd.Timedelta(hours=1)
        return x

    assert victim not in _fit_rows(world, cut, late_fit).index
    _, cases, daily = world
    last = cases[cases["event"].eq("wind") & cases["valid"].between(T("2023-12-31 21:01"), T("2024-01-01 02:00"))]
    x = refs.daily_at_cases(last, daily[daily["risk"].eq("wind")], "wind", "B")
    crossing = (x["right_valid"] >= cut) & (last["valid"] < cut)
    assert crossing.any()  # t_k 23:50 bracketed by 21:00 and 00:00 of the same run
    rows = refs.map_rows(last, x, "wind", "B", cut)
    assert set(x.index[crossing & np.isfinite(x["x"])]) <= set(rows.index)  # kept: the end comes from that run
    assert (rows["valid"] < cut).all() and not set(rows.index) & set(last.index[last["valid"] >= cut])


def test_fog_a0_rows_fitted_after_their_run_never_reach_d_a0(world):
    labels, cases, daily = world
    base = _all_refs(labels, cases, daily, "2024-01-01").maps["D_A0_fog"]
    mixed = daily.copy()
    late = mixed["risk"].eq("fog") & mixed["series"].eq("A0") & mixed["init_time"].dt.month.le(6)
    mixed.loc[late, "fit_cut"] = mixed.loc[late, "init_time"] + pd.Timedelta(hours=7)  # inside (run, run + 8 h]
    got = _all_refs(labels, cases, mixed, "2024-01-01").maps["D_A0_fog"]
    assert got["rows"] < base["rows"]
    assert pd.Timestamp(got["fit_cut_last"]) <= pd.Timestamp(got["run_last"])
    removed = mixed.copy()
    removed = removed[~late]
    assert _all_refs(labels, cases, removed, "2024-01-01").maps["D_A0_fog"] == got


def test_lezl_never_enters_a_fog_fit(world):
    labels, cases, daily = world
    base = _all_refs(labels, cases, daily, "2024-01-01").maps
    changed = cases.copy()
    lezl = changed["icao"].eq("LEZL") & changed["event"].eq("v800")
    changed.loc[lezl, "label"] = 1.0
    got = _all_refs(_labels_of(changed), changed, daily, "2024-01-01").maps
    assert got["D_B_fog"] == base["D_B_fog"] and got["D_A0_fog"] == base["D_A0_fog"]
    assert got["D_B_wind"] == base["D_B_wind"]


def test_firth_keeps_a_one_outcome_group_finite_and_a_failure_stays_in_its_map(world, monkeypatch):
    rng = np.random.default_rng(3)
    n = 400
    rows = pd.DataFrame({
        "icao": np.where(np.arange(n) < 300, "LEBL", "GCXO"), "x": rng.normal(-1, 1, n),
        "valid": pd.date_range(T("2022-02-01 10:20"), periods=n, freq="3h"),
        "run": T("2022-02-01"), "left_valid": T("2022-02-01"), "right_valid": T("2022-02-01"),
        "left_fit_cut": T("2022-01-01"), "right_fit_cut": T("2022-01-01"),
        "left_source": "s", "right_source": "s", "left_source_sha256": "h", "right_source_sha256": "h",
    })
    rows["label"] = np.where(rows["icao"].eq("LEBL"), (rng.random(n) < 0.3).astype(float), 0.0)  # GCXO: no event
    fitted = refs.fit_map(rows, "wind", "B", "2023-01-01")
    assert np.isfinite(fitted["intercepts"]["GCXO"]) and fitted["intercepts"]["GCXO"] < fitted["intercepts"]["LEBL"]
    labels, cases, daily = world
    real = refs._firth

    def flaky(groups, x, y, n_groups, **kw):
        if n_groups != 3:  # the fog maps (one group per hour) fail; the wind maps (3 airports) do not
            raise ValueError("the Firth fit did not converge")
        return real(groups, x, y, n_groups, **kw)

    monkeypatch.setattr(refs, "_firth", flaky)
    built = _all_refs(labels, cases, daily, "2024-01-01")
    assert set(built.maps) == {"D_B_wind", "D_A0_wind"}
    assert set(built.meta["map_failures"]) == {"D_B_fog", "D_A0_fog"}
    assert len(built.climatology) and len(built.persistence)


def test_design_rank_is_numpy_matrix_rank():
    rng = np.random.default_rng(1)
    for n, groups_n, x in ((50, 3, rng.normal(size=50)), (10, 1, np.full(10, 0.1)), (40, 4, np.zeros(40)),
                           (1_200_001, 2, rng.normal(size=1_200_001))):
        groups = rng.integers(0, groups_n, n)
        groups[:groups_n] = np.arange(groups_n)
        X = np.column_stack([np.eye(groups_n)[groups], x])
        assert refs.design_rank(groups, x, groups_n) == np.linalg.matrix_rank(X)


def test_firth_refuses_a_rank_deficient_design_and_stops_by_the_protocol(monkeypatch):
    y = np.tile([0.0, 1.0], 5)
    with pytest.raises(ValueError, match="rank"):  # constant x with one intercept: the slope is not identifiable
        refs._firth(np.zeros(10, int), np.full(10, 0.1), y, 1)
    x = np.array([-1.0, -1, 1, 1] * 2)
    assert np.all(refs._firth(np.zeros(8, int), x, np.array([0.0, 1, 1, 0] * 2), 1) == 0)  # zero score at beta 0
    rng = np.random.default_rng(2)
    groups, x = rng.integers(0, 2, 300), rng.normal(size=300)
    y = (rng.random(300) < 0.4).astype(float)
    monkeypatch.setattr(refs, "FIRTH_MAX_ITER", 1)
    with pytest.raises(ValueError, match="100 iterations"):
        refs._firth(groups, x, y, 2)
    monkeypatch.setattr(refs, "FIRTH_MAX_ITER", 100)
    monkeypatch.setattr(refs, "_firth_gain", lambda *a: 0.0)  # strict increase: an equal value is not a gain
    with pytest.raises(ValueError, match="halvings"):
        refs._firth(groups, x, y, 2)


def test_firth_solves_the_330_row_case_in_closed_form():
    """One airport, 30 rows x = -1 without event and 300 rows x = +1 with event: the model is saturated, so Firth
    is the half-count correction per cell, logit = log(0.5 / 30.5) at x = -1 and log(300.5 / 0.5) at x = +1."""
    x = np.r_[np.full(30, -1.0), np.full(300, 1.0)]
    y = np.r_[np.zeros(30), np.ones(300)]
    low, high = np.log(0.5 / 30.5), np.log(300.5 / 0.5)
    got = refs._firth(np.zeros(330, int), x, y, 1)
    np.testing.assert_allclose(got, [(low + high) / 2, (high - low) / 2], atol=1e-8)


def test_firth_steps_on_the_jacobian_of_the_modified_score():
    rng = np.random.default_rng(0)
    groups, x = rng.integers(0, 3, 200), rng.normal(size=200)
    y = (rng.random(200) < 0.4).astype(float)
    beta = rng.normal(size=4) * 0.5
    _, jacobian = refs._modified_score(groups, x, y, 3, beta)
    h = 1e-6
    numeric = np.column_stack([(refs._modified_score(groups, x, y, 3, beta + e)[0]
                                - refs._modified_score(groups, x, y, 3, beta - e)[0]) / (2 * h) for e in np.eye(4) * h])
    np.testing.assert_allclose(jacobian, numeric, atol=1e-6)


def test_firth_gain_keeps_the_sign_of_a_tiny_increase():
    """The double-precision difference agrees with 50-digit arithmetic, also for a step of 1e-9."""
    rng = np.random.default_rng(4)
    groups, x = rng.integers(0, 2, 150), rng.normal(size=150)
    y = (rng.random(150) < 0.3).astype(float)
    beta = np.array([-0.8, -0.6, 0.4])
    score, jacobian = refs._modified_score(groups, x, y, 2, beta)
    step = -np.linalg.solve(jacobian, score)
    for t in (1.0, 1e-9):
        fast = refs._firth_gain(groups, x, y, 2, beta, beta + t * step)
        precise = refs._firth_gain_precise(groups, x, y, 2, beta, beta + t * step)
        assert np.sign(fast) == np.sign(precise) and fast == pytest.approx(precise, rel=1e-6)


def test_firth_fit_through_the_precise_sign_check_needs_no_mpmath(monkeypatch):
    """A fit whose step gain falls inside its rounding bound (ill-conditioned x) settles the sign with the standard
    library: ``mpmath`` is not a dependency, and the fit converges with it unimportable."""
    monkeypatch.setitem(sys.modules, "mpmath", None)  # import mpmath -> ModuleNotFoundError
    rng = np.random.default_rng(0)
    groups = rng.integers(0, 2, 150)
    groups[:2] = [0, 1]
    x = 5 + 0.01 * rng.normal(size=150)
    y = (rng.random(150) < 0.3).astype(float)
    real, calls = refs._firth_gain_precise, []
    monkeypatch.setattr(refs, "_firth_gain_precise", lambda *a: calls.append(1) or real(*a))
    beta = refs._firth(groups, x, y, 2)
    assert calls  # the branch was reached
    score, _ = refs._modified_score(groups, x, y, 2, beta)
    assert np.max(np.abs(score)) < 1e-6
    np.testing.assert_allclose(beta, [98.47389962, 97.89133215, -19.85657768], rtol=1e-8)


def test_firth_gain_precise_is_exact_for_a_tiny_step():
    """50-digit value of a step of 1e-12 on a well-conditioned problem: equals the double result to 1e-6."""
    rng = np.random.default_rng(4)
    groups, x = rng.integers(0, 2, 150), rng.normal(size=150)
    y = (rng.random(150) < 0.3).astype(float)
    beta = np.array([-0.8, -0.6, 0.4])
    score, jacobian = refs._modified_score(groups, x, y, 2, beta)
    new = beta - 1e-12 * np.linalg.solve(jacobian, score)
    precise = refs._firth_gain_precise(groups, x, y, 2, beta, new)
    assert precise > 0 and precise == pytest.approx(refs._firth_gain(groups, x, y, 2, beta, new), rel=1e-6)
    assert refs._firth_gain_precise(groups, x, y, 2, beta, beta) == 0.0


def test_an_unexpected_error_in_one_map_leaves_the_others(world, monkeypatch):
    """Protocol 7: a failure affects only its own mapping, never C, P or the other mappings of the cut."""
    labels, cases, daily = world
    real = refs._firth

    def broken(groups, x, y, n_groups, **kw):
        if n_groups != 3:
            raise ModuleNotFoundError("No module named 'mpmath'")
        return real(groups, x, y, n_groups, **kw)

    monkeypatch.setattr(refs, "_firth", broken)
    built = _all_refs(labels, cases, daily, "2024-01-01")
    assert set(built.maps) == {"D_B_wind", "D_A0_wind"}
    assert set(built.meta["map_failures"]) == {"D_B_fog", "D_A0_fog"}
    assert "ModuleNotFoundError" in built.meta["map_failures"]["D_B_fog"]
    assert len(built.climatology) and len(built.persistence)


def test_a_bad_daily_row_of_one_map_leaves_c_p_and_the_other_maps(world):
    """Protocol 7: one daily valid time off the grid, only in the B fog series, makes D_B_fog absent in every cut
    with its reason; C, P and the other three maps are those of the clean input."""
    labels, cases, daily = world
    base = _all_refs(labels, cases, daily, "2024-01-01")
    bad = daily.copy()
    row = bad.index[bad["risk"].eq("fog") & bad["series"].eq("B")][0]
    bad.loc[row, "valid_time"] = bad.loc[row, "valid_time"] + pd.Timedelta(hours=1)
    fitted = refs.fit_maps(cases, bad)
    for cut in refs.CUTS:
        assert "D_B_fog" not in fitted[refs.check_cut(cut)]["maps"]
        assert "outside the grid" in fitted[refs.check_cut(cut)]["failures"]["D_B_fog"]
    got = _all_refs(labels, cases, bad, "2024-01-01")
    pd.testing.assert_frame_equal(got.climatology, base.climatology)
    pd.testing.assert_frame_equal(got.persistence, base.persistence)
    pd.testing.assert_frame_equal(got.levels, base.levels)
    assert set(got.maps) == set(base.maps) - {"D_B_fog"}
    assert all(got.maps[name] == base.maps[name] for name in got.maps)
    assert "outside the grid" in got.meta["map_failures"]["D_B_fog"]


def test_firth_matches_a_dense_reference():
    """The O(n) Firth equals the textbook matrix form on a small problem."""
    rng = np.random.default_rng(5)
    groups = rng.integers(0, 3, 200)
    x = rng.normal(size=200)
    y = (rng.random(200) < 1 / (1 + np.exp(-(0.3 * groups - 0.5 + 0.8 * x)))).astype(float)
    got = refs._firth(groups, x, y, 3)
    X = np.column_stack([np.eye(3)[groups], x])
    beta = np.zeros(4)
    for _ in range(100):
        p = 1 / (1 + np.exp(-X @ beta))
        W = p * (1 - p)
        inv = np.linalg.inv(X.T @ (X * W[:, None]))
        h = W * np.einsum("ij,jk,ik->i", X, inv, X)
        beta = beta + inv @ (X.T @ (y - p + h * (0.5 - p)))
    np.testing.assert_allclose(got, beta, atol=1e-7)


# --------------------------------------------------------------------------- from METAR text
def _metar(site, times, wind=lambda t: "27003KT", vis=lambda t: "9999", cor=()):
    out = []
    for t in times:
        raw = f"{site} {t:%d%H%M}Z {wind(t)} {vis(t)} 08/07 Q1020"
        out.append(Report(site, t, ("COR " if t in cor else "") + raw))
    return out


def test_state_uses_the_last_two_usable_reports_of_the_closed_two_hour_interval():
    times = pd.date_range(T("2024-03-01 00:00"), periods=12, freq="30min")
    vis = {times[3]: "0300 FG", times[4]: "////", times[5]: "////"}
    reports = _metar("LEBL", times, vis=lambda t: vis.get(t, "9999"), wind=lambda t: "/////KT" if t == times[5] else "27003KT",
                     cor={times[7]})
    cut = pd.DatetimeIndex([T("2024-03-01 02:52"), T("2024-03-01 03:52"), T("2024-03-01 09:00")])
    got = refs.metar_state("LEBL", reports, cut, LAT)
    # 02:52: [00:52, 02:52]; 02:00 and 02:30 carry no visibility; usable 01:00 and 01:30 (fog)
    assert got.loc[0, "v800"] == 1 and got.loc[0, "v800_usable"]
    # 03:52: [01:52, 03:52]; 03:30 is only a COR (never a predictor); the one usable report is 03:00 (no fog)
    assert got.loc[1, "v800"] == 0 and got.loc[1, "v800_usable"]
    assert not got.loc[2, "v800_usable"] and np.isnan(got.loc[2, "v800"])  # nothing in the 2 h before 09:00
    assert got.loc[0, "wind_usable"]


def test_a_usable_wind_report_needs_a_direction_or_vrb_and_a_speed():
    """Protocol 2.1: ``///40KT`` has a speed but no direction, so it is not usable even though the indicator alone
    would read it as an event; ``VRB40KT`` is usable; ``/////KT`` and ``VRB//KT`` carry no speed."""
    t0, t1 = T("2024-03-01 10:00"), T("2024-03-01 10:30")
    cut = [T("2024-03-01 10:52")]

    def state(second, first="27003KT"):
        winds = {t0: first, t1: second}
        got = refs.metar_state("LEBL", _metar("LEBL", [t0, t1], wind=lambda t: winds[t]), cut, LAT)
        return got.loc[0, "wind_usable"], got.loc[0, "wind"]

    assert state("///40KT") == (True, 0.0)  # only 10:00 counts: no event
    assert state("VRB40KT") == (True, 1.0)
    assert state("18040KT") == (True, 1.0)
    for missing in ("///40KT", "/////KT", "VRB//KT"):
        usable, value = state(missing, first=missing)
        assert not usable and np.isnan(value)


def test_state_example_of_the_protocol_and_the_closed_lower_end():
    t = lambda hm: T(f"2024-03-01 {hm}")  # noqa: E731
    fog = {t("08:00"), t("08:12")}
    base = [t("10:00"), t("09:30")]
    vis = lambda x: "0300 FG" if x in fog else "9999"  # noqa: E731
    cut = [t("10:12")]
    state = lambda times: refs.metar_state("LEBL", _metar("LEBL", times, vis=vis), cut, LAT).loc[0, "v800"]  # noqa: E731
    assert state([t("08:00"), *base]) == 0  # 08:00 is before 08:12: ignored
    assert state([t("08:00"), t("10:00")]) == 0  # only 10:00 inside: its own state
    assert state([t("08:00"), t("08:12"), t("10:00")]) == 1  # 08:12 is the closed lower end: it counts
    assert state([t("10:00")]) == state([t("07:00"), t("08:00"), t("10:00")])  # history kept never matters


def test_one_predictor_per_observation_time_whatever_the_type():
    at = T("2024-03-01 10:00")
    reports = [Report("LEBL", at, "METAR LEBL 011000Z 27003KT 0300 FG"),
               Report("LEBL", at, "SPECI LEBL 011000Z 27003KT 9999"),
               Report("LEBL", at, "COR LEBL 011000Z 27003KT 0200 FG")]
    chosen = refs.predictor_versions("LEBL", reports)
    assert len(chosen) == 1 and chosen[0].report_type == "SPECI"  # the last non-COR row of the archive
    assert refs.metar_state("LEBL", reports, [T("2024-03-01 10:12")], LAT).loc[0, "v800"] == 0
    # The magnitude is looked at after the choice: a last version without visibility leaves no usable fog report.
    blind = [Report("LEBL", at, "LEBL 011000Z 27003KT 0300 FG"), Report("LEBL", at, "SPECI LEBL 011000Z 27003KT")]
    got = refs.metar_state("LEBL", blind, [T("2024-03-01 10:12")], LAT)
    assert not got.loc[0, "v800_usable"] and got.loc[0, "wind_usable"]


def test_live_state_takes_the_last_version_received_by_t_cut():
    at, cut = T("2024-03-01 10:00"), T("2024-03-01 10:12")
    first = Report("LEBL", at, "METAR LEBL 011000Z 27003KT 0300 FG", received_at=at + pd.Timedelta("3min"))
    later = Report("LEBL", at, "SPECI LEBL 011000Z 27003KT 9999", received_at=at + pd.Timedelta("5min"))
    late = Report("LEBL", at, "SPECI LEBL 011000Z 27003KT 0100 FG", received_at=cut + pd.Timedelta("1min"))
    got = refs.metar_state("LEBL", [later, late, first], [cut], LAT, live=True)
    assert got.loc[0, "v800"] == 0  # ``later`` wins; ``late`` arrived after t_cut


def test_site_frames_count_the_keys_left_out_and_never_keep_a_case_without_state():
    times = pd.date_range(T("2024-03-01 00:00"), periods=30, freq="30min")
    gap = set(times[14:20])  # three hours without reports
    vis = lambda t: "0400 FG" if t.hour == 4 else ("////" if t.hour in (10, 11) else "9999")  # noqa: E731
    reports = _metar("GCXO", [t for t in times if t not in gap], vis=vis)
    labels, cases, excluded = refs.site_frames("GCXO", reports, T("2024-03-01 02:00"), T("2024-03-01 13:00"), LAT)
    assert set(labels["event"]) == set(refs.EVENTS) and labels["label"].notna().all()
    v = labels.query("event == 'v800'").set_index("valid")["label"]
    assert v[T("2024-03-01 04:20")] == 1 and v[T("2024-03-01 06:20")] == 0
    assert cases["label"].notna().all() and cases["state"].notna().all()
    issued = set(cases.loc[cases["event"].eq("v800"), "t0"])
    assert not issued & {T("2024-03-01 08:50"), T("2024-03-01 09:20"), T("2024-03-01 09:50")}
    wind_issued = set(cases.loc[cases["event"].eq("wind"), "t0"])
    assert T("2024-03-01 08:20") in issued and T("2024-03-01 12:50") in issued
    # 10:00-11:30 carry no visibility: from t0 10:20 to 11:50 the last usable fog report (06:30) is too old,
    # while wind still has usable reports
    for t0 in ("10:20", "10:50", "11:20", "11:50"):
        assert T(f"2024-03-01 {t0}") not in issued and T(f"2024-03-01 {t0}") in wind_issued
    reasons = excluded.groupby(["event", "reason"])["n"].sum()
    assert reasons[("v800", "sin_parte_utilizable")] > reasons[("wind", "sin_parte_utilizable")] > 0
    assert reasons[("v800", "sin_etiqueta")] > 0  # the last leads run past the reports


# --------------------------------------------------------------------------- the script
def _script():
    spec = importlib.util.spec_from_file_location("phase8_refs", Path(__file__).parents[1] / "scripts/phase8_refs.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sha(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


def _annex():
    """A closed G0 annex with every field the official fit requires."""
    return {"closed_utc": "2026-01-20T12:00:00Z", "LAT_METAR_min": 10, "LAT_SAT_min": 20, "satellite_branch": "mac",
            "slot_grid": {"scan_end_anchor": "2020-10-15T00:12:30Z", "step_min": 30},
            "latency_logs": {
                "metar": {"days": 6, "reports": 10, "on_time": 8, "late": 1, "undetermined": 1,
                          "captures_run": 700, "captures_scheduled": 720},
                "satellite": {"days": 6, "due": 10, "on_time": 7, "late": 0, "undetermined": 3}}}


def _receipts(tmp_path):
    """A synthetic receipts repository and configuration laid out as the real ones."""
    repo = tmp_path / "receipts"
    for folder in ("preregistration", "amendments/A1", "stamps/digicert", "stamps/sectigo", "tsa"):
        (repo / folder).mkdir(parents=True, exist_ok=True)
    protocol = tmp_path / "nowcast_protocol.md"
    protocol.write_text("sealed protocol\n")
    chains = {"digicert-cacert.pem": b"dc-ca", "digicert-chain.pem": b"dc-chain",
              "sectigo-cacert.pem": b"sg-ca", "sectigo-chain.pem": b"sg-crt"}
    for name, data in chains.items():
        (repo / "tsa" / name).write_bytes(data)
    manifest = {"files": {"nowcast_protocol.md": _sha(protocol.read_bytes())},
                "tsa_certificates": {name: _sha(data) for name, data in chains.items()}}
    manifest_bytes = json.dumps(manifest, indent=1).encode()
    (repo / "preregistration/manifest.json").write_bytes(manifest_bytes)
    (repo / "stamps/digicert/preregistration.tsr").write_bytes(b"stamp-digicert")
    (repo / "stamps/sectigo/preregistration.tsr").write_bytes(b"stamp-sectigo")
    amendment = tmp_path / "nowcast_protocol_amendment_01.md"
    amendment.write_text("sealed amendment\n")
    a1 = {"files": {"nowcast_protocol_amendment_01.md": _sha(amendment.read_bytes())},
          "preregistration_manifest_sha256": _sha(manifest_bytes)}
    a1_bytes = json.dumps(a1, indent=1).encode()
    (repo / "amendments/A1/manifest.json").write_bytes(a1_bytes)
    (repo / "stamps/digicert/amendment_A1.tsr").write_bytes(b"stamp-a1")
    config = {"local_path": str(repo), "preregistration": {"manifest_sha256": _sha(manifest_bytes)},
              "amendment_A1": {"manifest_sha256": _sha(a1_bytes)}, "tsas": [
        {"name": "sectigo", "ca_file": "tsa/sectigo-cacert.pem", "untrusted": "tsa/sectigo-chain.pem",
         "ca_sha256": _sha(b"sg-ca"), "untrusted_sha256": _sha(b"sg-crt")},
        {"name": "digicert", "ca_file": "tsa/digicert-cacert.pem", "untrusted": "tsa/digicert-chain.pem",
         "ca_sha256": _sha(b"dc-ca"), "untrusted_sha256": _sha(b"dc-chain")}]}
    config_path = tmp_path / "receipts_config.json"
    config_path.write_text(json.dumps(config))
    annex = tmp_path / "annex.json"
    annex.write_text(json.dumps(_annex()))
    return protocol, config_path, repo, annex, (_sha(manifest_bytes), _sha(a1_bytes))


def _verifier(sealed, trusted=(b"dc-ca", b"sg-ca"), bad=()):
    """Accepts a stamp only over its own manifest SHA-256, with a trusted CA file, and not named in ``bad``."""
    seen = []
    preregistration, amendment = sealed

    def verify(response, sha, ca, untrusted):
        seen.append(response)
        own = amendment if response.endswith(b"-a1") else preregistration
        return sha == own and Path(ca).read_bytes() in trusted and response not in bad

    return verify, seen


def _run(script, protocol, config, annex, verify):
    calls = []
    script.main(["--fit", "--protocol", str(protocol), "--receipts-config", str(config), "--g0-annex", str(annex)],
                verify=verify, run_fit=lambda lat, digest: calls.append((lat, digest)),
                amendment=protocol.parent / "nowcast_protocol_amendment_01.md", canonical=(protocol, config))
    return calls


def test_fit_runs_with_both_digicert_seals_and_the_fixed_latencies(tmp_path):
    script = _script()
    protocol, config, repo, annex, sealed = _receipts(tmp_path)
    verify, seen = _verifier(sealed)
    assert _run(script, protocol, config, annex, verify) == [(pd.Timedelta(minutes=10), _sha(protocol.read_bytes()))]
    assert set(seen) == {b"stamp-digicert", b"stamp-sectigo", b"stamp-a1"}  # sectigo is verified when it is there


def test_fit_does_not_need_sectigo(tmp_path):
    script = _script()
    protocol, config, repo, annex, sealed = _receipts(tmp_path)
    (repo / "stamps/sectigo/preregistration.tsr").unlink()
    verify, seen = _verifier(sealed)
    assert len(_run(script, protocol, config, annex, verify)) == 1
    assert set(seen) == {b"stamp-digicert", b"stamp-a1"}


def test_a_late_sectigo_stamp_of_the_amendment_is_verified(tmp_path):
    script = _script()
    protocol, config, repo, annex, sealed = _receipts(tmp_path)
    (repo / "stamps/sectigo/amendment_A1.tsr").write_bytes(b"sectigo-a1")
    verify, seen = _verifier(sealed)
    assert len(_run(script, protocol, config, annex, verify)) == 1 and b"sectigo-a1" in seen
    verify, _ = _verifier(sealed, bad=(b"sectigo-a1",))
    with pytest.raises(SystemExit, match="sectigo"):
        _run(script, protocol, config, annex, verify)


def test_the_committed_configuration_pins_the_amendment_receipt():
    root = Path(__file__).parents[1]
    pinned = json.loads((root / "results/phase8/receipts_config.json").read_text())["amendment_A1"]
    assert pinned == {"commit": "6ece42754bcb578f1866b04a21b8d2099e6a5252",
                      "manifest_sha256": "3bf92ed80547f1678a90005b0cef551a04cb061ca5247db5e3796b360bfb32b8",
                      "activity_id": 53572644042, "digicert_gentime_utc": "2026-12-07T16:45:46Z"}
    script = _script()
    assert script.AMENDMENT == root / "docs/nowcast_protocol_amendment_01.md" and script.AMENDMENT.is_file()


_LATENCIES = {"lat_metar_15": (15, 20), "lat_metar_5": (5, 20), "lat_metar_doubled": (20, 20), "lat_sat_25": (10, 25),
              "lat_sat_doubled": (10, 40), "lat_both_doubled": (20, 40), "lat_float": (10.0, 20),
              "lat_metar_missing": (None, 20), "lat_sat_missing": (10, None)}


@pytest.mark.parametrize("damage", ["no_manifest", "manifest_edited", "pin_differs", "protocol_edited", "no_digicert",
                                    "digicert_unpinned", "sectigo_unpinned", "wrong_chain", "chain_swapped",
                                    "bad_digicert", "bad_sectigo", "no_config", "no_annex", "no_a1_manifest",
                                    "a1_manifest_edited", "a1_unpinned", "amendment_edited", "a1_other_prereg",
                                    "no_a1_stamp", "bad_a1_stamp", *_LATENCIES])
def test_fit_refuses_before_reading_anything(tmp_path, damage):
    script = _script()
    protocol, config, repo, annex, sealed = _receipts(tmp_path)
    trusted, bad = (b"dc-ca", b"sg-ca"), ()
    settings = json.loads(config.read_text())
    a1_path = repo / "amendments/A1/manifest.json"
    if damage == "no_manifest":
        (repo / "preregistration/manifest.json").unlink()
    if damage == "manifest_edited":
        (repo / "preregistration/manifest.json").write_text("{}")
    if damage == "pin_differs":
        settings["preregistration"]["manifest_sha256"] = "0" * 64
    if damage == "protocol_edited":
        protocol.write_text("edited after the seal\n")
    if damage == "no_digicert":
        (repo / "stamps/digicert/preregistration.tsr").unlink()
    if damage in ("digicert_unpinned", "sectigo_unpinned"):  # a stamp whose chain the configuration drops
        settings["tsas"] = [tsa for tsa in settings["tsas"] if tsa["name"] != damage.split("_")[0]]
    if damage == "wrong_chain":  # another CA that would verify the stamp, but not the pinned one
        (repo / "tsa/digicert-cacert.pem").write_bytes(b"other-ca")
        trusted = (b"other-ca", b"sg-ca")
    if damage == "chain_swapped":  # the configuration points the DigiCert chain at the sectigo files
        settings["tsas"][1].update(ca_file="tsa/sectigo-cacert.pem", untrusted="tsa/sectigo-chain.pem")
    if damage == "bad_digicert":
        bad = (b"stamp-digicert",)
    if damage == "bad_sectigo":
        bad = (b"stamp-sectigo",)
    if damage == "no_a1_manifest":
        a1_path.unlink()
    if damage in ("a1_manifest_edited", "a1_other_prereg"):
        a1 = json.loads(a1_path.read_text())
        if damage == "a1_manifest_edited":
            a1["sealed"] = "later"
        else:  # pinned and stamped, but bound to another pre-registration
            a1["preregistration_manifest_sha256"] = "0" * 64
        a1_path.write_text(json.dumps(a1))
        if damage == "a1_other_prereg":
            settings["amendment_A1"]["manifest_sha256"] = _sha(a1_path.read_bytes())
            sealed = (sealed[0], _sha(a1_path.read_bytes()))
    if damage == "a1_unpinned":
        del settings["amendment_A1"]
    if damage == "amendment_edited":
        (tmp_path / "nowcast_protocol_amendment_01.md").write_text("edited after the seal\n")
    if damage == "no_a1_stamp":
        (repo / "stamps/digicert/amendment_A1.tsr").unlink()
    if damage == "bad_a1_stamp":
        bad = (b"stamp-a1",)
    config.write_text(json.dumps(settings))
    if damage == "no_config":
        config.unlink()
    if damage == "no_annex":
        annex.unlink()
    if damage in _LATENCIES:
        stated = _annex()
        for key, value in zip(("LAT_METAR_min", "LAT_SAT_min"), _LATENCIES[damage]):
            stated[key] = value
            if value is None:
                del stated[key]
        annex.write_text(json.dumps(stated))
    verify, _ = _verifier(sealed, trusted, bad)
    with pytest.raises(SystemExit):
        _run(script, protocol, config, annex, verify)


def test_fit_always_checks_the_amendment_of_the_tree(tmp_path, monkeypatch):
    """A sealed copy elsewhere does not vouch for an altered docs/nowcast_protocol_amendment_01.md."""
    script = _script()
    protocol, config, repo, annex, sealed = _receipts(tmp_path)
    copy = protocol.parent / "nowcast_protocol_amendment_01.md"  # byte for byte the sealed one
    tree = tmp_path / "tree_amendment.md"
    tree.write_text("edited after the seal\n")
    monkeypatch.setattr(script, "AMENDMENT", tree)
    argv = ["--fit", "--protocol", str(protocol), "--receipts-config", str(config), "--g0-annex", str(annex)]
    verify, _ = _verifier(sealed)
    calls = []
    for extra in ([], ["--amendment", str(copy)]):
        with pytest.raises(SystemExit):
            script.main([*argv, *extra], verify=verify, run_fit=lambda *args: calls.append(args),
                        canonical=(protocol, config))
    assert not calls
    tree.write_bytes(copy.read_bytes())
    script.main(argv, verify=verify, run_fit=lambda *args: calls.append(args), canonical=(protocol, config))
    assert len(calls) == 1


def test_two_latencies_are_not_a_closed_g0_annex(tmp_path):
    script = _script()
    protocol, config, repo, annex, sealed = _receipts(tmp_path)
    annex.write_text(json.dumps({"LAT_METAR_min": 10, "LAT_SAT_min": 20}))
    verify, _ = _verifier(sealed)
    with pytest.raises(SystemExit, match="closed_utc"):
        _run(script, protocol, config, annex, verify)


@pytest.mark.parametrize("branch", ["mac", "mixed", "kaggle", "none"])
def test_every_branch_of_section_17_can_close_g0(tmp_path, branch):
    annex = tmp_path / "annex.json"
    annex.write_text(json.dumps(_annex() | {"satellite_branch": branch}))
    assert _script().lat_metar_from_annex(annex) == pd.Timedelta(minutes=10)


_FIELDS_OF_ANNEX = [
    ("closed_utc",), ("satellite_branch",), ("slot_grid",), ("slot_grid", "scan_end_anchor"),
    ("slot_grid", "step_min"), ("latency_logs",), ("latency_logs", "metar"), ("latency_logs", "satellite"),
    *(("latency_logs", "metar", k) for k in ("days", "reports", "on_time", "late", "undetermined", "captures_run",
                                             "captures_scheduled")),
    *(("latency_logs", "satellite", k) for k in ("days", "due", "on_time", "late", "undetermined")),
]


def _changed(path, value=None):
    stated = _annex()
    *parents, last = path
    node = stated
    for key in parents:
        node = node[key]
    if value is None:
        del node[last]
    else:
        node[last] = value
    return stated


@pytest.mark.parametrize("stated", [
    *(_changed(path) for path in _FIELDS_OF_ANNEX),
    _changed(("closed_utc",), "pending"),
    _changed(("closed_utc",), "2999-01-01T00:00:00Z"),
    _changed(("satellite_branch",), "undecided"),
    _changed(("slot_grid", "step_min"), 15),
    _changed(("slot_grid", "scan_end_anchor"), "2020-10-15T00:12:00Z"),
    _changed(("latency_logs", "metar", "on_time"), -1),
    _changed(("latency_logs", "metar", "late"), "1"),
    _changed(("latency_logs", "metar", "reports"), 11),  # the three counts do not add up to the denominator
    _changed(("latency_logs", "satellite", "undetermined"), 2),
    _changed(("latency_logs", "metar", "captures_scheduled"), 0),
    [],
])
def test_an_incomplete_or_inconsistent_g0_annex_is_refused(tmp_path, stated):
    annex = tmp_path / "annex.json"
    annex.write_text(json.dumps(stated))
    script = _script()
    with pytest.raises(script.Refused):
        script.lat_metar_from_annex(annex)


def test_a_fit_takes_only_the_canonical_protocol_and_configuration(tmp_path):
    """A sealed copy with its own pins would vouch for itself; the receipts repository may be anywhere."""
    script = _script()
    protocol, config, repo, annex, sealed = _receipts(tmp_path)
    moved = tmp_path / "moved"
    repo.rename(moved)
    verify, _ = _verifier(sealed)
    amendment = protocol.parent / "nowcast_protocol_amendment_01.md"
    argv = ["--fit", "--protocol", str(protocol), "--receipts-config", str(config), "--g0-annex", str(annex),
            "--receipts-repo", str(moved)]
    calls = []

    def run(**kw):
        script.main(argv, verify=verify, amendment=amendment, run_fit=lambda *a: calls.append(a), **kw)

    for kw in ({}, {"canonical": (script.PROTOCOL, config)}, {"canonical": (protocol, script.RECEIPTS_CONFIG)}):
        with pytest.raises(SystemExit, match="canonical"):
            run(**kw)
    assert not calls
    run(canonical=(protocol, config))
    assert len(calls) == 1


def _with_early_hours(daily):
    """The archive A0 also holds +3 and +6 h."""
    mine = daily.loc[daily["risk"].eq("wind") & daily["series"].eq("A0")]
    first = mine.drop_duplicates(["icao", "init_time"])
    early = [first.assign(valid_time=first["init_time"] + pd.Timedelta(hours=h)) for h in (3, 6)]
    return pd.concat([daily, *early], ignore_index=True)


def test_the_official_fit_keeps_the_wind_a0_map_despite_its_early_hours(world):
    script = _script()
    _, cases, daily = world
    archive = _with_early_hours(daily)
    unfiltered = refs.fit_maps(cases, archive)
    assert all("outside the grid" in entry["failures"]["D_A0_wind"] for entry in unfiltered.values())
    with pytest.raises(SystemExit, match="D_A0_wind"):
        script.check_maps(unfiltered)
    wind = archive["risk"].eq("wind")
    filtered = refs.fit_maps(cases, pd.concat([script.wind_hours_in_use(archive.loc[wind]), archive.loc[~wind]]))
    clean = refs.fit_maps(cases, daily)
    for cut in refs.CUTS:
        assert filtered[cut]["maps"]["D_A0_wind"] == clean[cut]["maps"]["D_A0_wind"]
    script.check_maps(filtered)


def test_only_a_failure_of_the_estimator_lets_the_fit_go_on():
    script = _script()
    names = ("D_B_wind", "D_B_fog", "D_A0_wind", "D_A0_fog")

    def maps(**failures):
        return {refs.CUTS[0]: {"maps": {n: {} for n in names if n not in failures}, "failures": failures}}

    for reason in ("the design matrix does not have full column rank", "Firth: no convergence in 100 iterations",
                   "Singular matrix"):
        script.check_maps(maps(D_B_fog=reason))
    for reason in ("sin filas fuera de muestra", "preparaci\u00f3n: ValueError: two daily probabilities",
                   "ModuleNotFoundError: No module named 'x'"):
        with pytest.raises(SystemExit, match="D_B_fog 2023-01-01"):
            script.check_maps(maps(D_B_fog=reason))
    with pytest.raises(SystemExit, match="not attempted"):
        script.check_maps({refs.CUTS[0]: {"maps": {}, "failures": {}}})


def test_the_official_fit_stops_before_writing_when_a_map_is_broken(tmp_path, monkeypatch):
    from awr.nowcast import daily as daily_module

    script = _script()
    empty = pd.DataFrame({"icao": ["LEBL"], "init_time": [pd.Timestamp("2023-01-01", tz="UTC")],
                          "valid_time": [pd.Timestamp("2023-01-01 09:00", tz="UTC")], "source": ["s"],
                          "source_sha256": ["h"]})

    class Metar:
        files = {"m": {"sha256": "h"}}

        def metar_path(self, site):
            return "m"

        def metar(self, site, columns):
            return pd.DataFrame({"valid": pd.DatetimeIndex([], tz="UTC"), "metar": []})

    cases = _cases([("LEBL", "wind", "2023-06-01 00:20", 1, 0, 0)])
    monkeypatch.setattr(script, "PHASE7_AIRPORTS", ("LEBL",))
    monkeypatch.setattr(script, "DevelopmentMetar", Metar)
    monkeypatch.setattr(script.refs, "site_frames", lambda *a: (_labels_of(cases), cases, pd.DataFrame()))
    monkeypatch.setattr(daily_module, "wind_a0", lambda site: empty)
    monkeypatch.setattr(daily_module, "rolling_b", lambda risk: empty)
    monkeypatch.setattr(daily_module, "fog_a0_dev", lambda: empty)
    broken = {"maps": {}, "failures": {"D_A0_wind": "preparaci\u00f3n: ValueError: outside the grid"}, "meta": {}}
    monkeypatch.setattr(script.refs, "fit_maps", lambda *a: {cut: broken for cut in refs.CUTS})
    with pytest.raises(SystemExit, match="should exist"):
        script.fit(pd.Timedelta(minutes=10), "digest", tmp_path / "refs")
    assert not (tmp_path / "refs").exists()


@pytest.mark.parametrize("bad", [None, "plus_8h", "no_valid_time", "no_run_time"])
def test_the_official_fit_drops_only_plus_3_and_6_h(world, tmp_path, monkeypatch, bad):
    """The whole fit over a synthetic archive: with the early hours it writes; any other row off the grid stops it
    before writing."""
    from awr.nowcast import daily as daily_module

    script = _script()
    labels, cases, daily = world
    sites = tuple(sorted(set(cases["icao"])))
    daily = _with_early_hours(daily)
    if bad:
        row = daily.loc[daily["risk"].eq("wind") & daily["series"].eq("A0")].iloc[[0]].copy()
        if bad == "plus_8h":
            row["valid_time"] = row["init_time"] + pd.Timedelta(hours=8)
        else:
            column = "valid_time" if bad == "no_valid_time" else "init_time"
            row[column] = row[column].mask(row[column].notna())  # missing, with the dtype of the source
        kinds = daily[["init_time", "valid_time"]].dtypes.tolist()
        daily = pd.concat([daily, row], ignore_index=True)
        assert daily[["init_time", "valid_time"]].dtypes.tolist() == kinds

    class Metar:
        files = {"m": {"sha256": "h"}}

        def metar_path(self, site):
            return "m"

        def metar(self, site, columns):
            return pd.DataFrame({"valid": pd.DatetimeIndex([], tz="UTC"), "metar": []})

    def of(risk, series, site=None):
        keep = daily["risk"].eq(risk) & daily["series"].eq(series)
        return daily.loc[keep if site is None else keep & daily["icao"].eq(site)]

    monkeypatch.setattr(script, "PHASE7_AIRPORTS", sites)
    monkeypatch.setattr(script, "DevelopmentMetar", Metar)
    monkeypatch.setattr(script.refs, "site_frames", lambda site, *a: (
        labels.loc[labels["icao"].eq(site)], cases.loc[cases["icao"].eq(site)], pd.DataFrame()))
    monkeypatch.setattr(daily_module, "wind_a0", lambda site: of("wind", "A0", site))
    monkeypatch.setattr(daily_module, "rolling_b", lambda risk: of(risk, "B"))
    monkeypatch.setattr(daily_module, "fog_a0_dev", lambda: of("fog", "A0"))
    out = tmp_path / "refs"
    if bad is None:
        script.fit(pd.Timedelta(minutes=10), "digest", out)
        assert (out / "cut_2025-01-01/maps.json").is_file()
        return
    with pytest.raises(SystemExit, match="D_A0_wind .*outside the grid"):
        script.fit(pd.Timedelta(minutes=10), "digest", out)
    assert not out.exists()
