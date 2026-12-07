"""Plan 5.1 references: C, P, P0, D_B and D_A0 on synthetic data only."""
import numpy as np
import pandas as pd
import pytest

from awr.nowcast import refs
from awr.nowcast.asof import AsofReader
from awr.nowcast.daily import interpolate_logit
from awr.nowcast.features import metar_features
from awr.nowcast.live_daily import series_run
from awr.nowcast.metar_text import Report
from awr.nowcast.tramo import Case

LAT = pd.Timedelta(minutes=10)
SITES = ("LEBL", "GCXO")
T = lambda value: pd.Timestamp(value, tz="UTC")  # noqa: E731


def _cases(rows) -> pd.DataFrame:
    """rows: (icao, event, t0, lead, label, state)."""
    frame = pd.DataFrame(rows, columns=["icao", "event", "t0", "lead", "label", "state"])
    frame["t0"] = pd.to_datetime(frame["t0"], utc=True)
    frame["cutoff"] = frame["t0"] - pd.Timedelta(minutes=8)
    frame["valid"] = frame["t0"] + pd.to_timedelta(frame["lead"], unit="h")
    return frame.astype({"label": float, "state": float})


def _labels_of(cases: pd.DataFrame) -> pd.DataFrame:
    return cases[["icao", "event", "valid", "label"]].drop_duplicates(["icao", "event", "valid"]).reset_index(drop=True)


def _world(seed=0, start="2017-01-01", stop="2025-04-01", in_sample=False):
    """Cases every 8 h on two airports, labels shared by window end, and B / A0 daily rows of both risks."""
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
            leads = np.arange(9, 73, 3)
            grid = pd.MultiIndex.from_product([r, leads], names=["init_time", "lead_h"]).to_frame(index=False)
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
    if in_sample:  # a second copy of each B row of the first half of every year, fitted after its run
        extra = daily[daily["series"].eq("B") & daily["init_time"].dt.month.le(6)]
        daily.loc[extra.index, "fit_cut"] = extra["init_time"] + pd.Timedelta(days=400)
    # Make the B and A0 informative, so the maps are not flat: label = 1 more often where p is high.
    for risk, event in (("wind", "wind"), ("fog", "v800")):
        sub = cases[cases["event"].eq(event)]
        x = refs.daily_at_cases(sub, daily[daily["risk"].eq(risk)], risk, "B")["x"]
        lift = pd.Series(np.where(np.isfinite(x), rng.random(len(sub)) < 1 / (1 + np.exp(-x)), np.nan), index=sub.index)
        first = pd.DataFrame({"icao": sub["icao"], "valid": sub["valid"], "lift": lift}).dropna()
        first = first.drop_duplicates(["icao", "valid"]).set_index(["icao", "valid"])["lift"]
        key = pd.MultiIndex.from_frame(sub[["icao", "valid"]])
        new = first.reindex(key).to_numpy()
        cases.loc[sub.index, "label"] = np.where(np.isfinite(new), new, sub["label"].to_numpy())
    return _labels_of(cases), cases, daily


@pytest.fixture(scope="module")
def world():
    return _world()


def _all_refs(labels, cases, daily, cut):
    return refs.build_refs(labels, cases, daily, cut, LAT, airports=SITES)


def _same(a: refs.Refs, b: refs.Refs):
    pd.testing.assert_frame_equal(a.climatology, b.climatology)
    pd.testing.assert_frame_equal(a.persistence, b.persistence)
    assert a.maps == b.maps


# --------------------------------------------------------------------------- end of year
def test_climatology_window_wraps_around_the_end_of_the_year():
    rows = [("LEBL", "v800", f"{y}-01-0{d} 11:20", 1, 1, 0) for y in range(2013, 2023) for d in (2, 3)]
    labels = _labels_of(_cases(rows))
    table, _ = refs.climatology_table(labels, "2023-01-01", LAT, events=("v800",))
    c = lambda m, d, h: table.query(f"doy == {refs.noleap_doy(pd.DatetimeIndex([T(f'2021-{m}-{d}')]))[0]} and hour == {h}")["c"].item()  # noqa: E731
    assert c(12, 20, 12) == 1 and c(12, 20, 11) == 1 and c(12, 20, 13) == 1  # 13 days back over New Year, +-1 h
    assert np.isnan(c(12, 16, 12)) and np.isnan(c(12, 20, 14))  # 17 days away; 2 h away
    assert refs.noleap_doy(pd.DatetimeIndex([T("2024-02-29"), T("2024-02-28"), T("2024-12-31")])).tolist() == [59, 59, 365]


def test_cases_and_labels_that_cross_the_cut_are_left_out():
    cases = _cases([
        ("LEBL", "v800", "2022-12-31 22:50", 1, 1, 1),  # window ends 23:50, available at the cut: in
        ("LEBL", "v800", "2022-12-31 23:20", 1, 1, 1),  # ends 00:20 of the new year: out
        ("LEBL", "v800", "2022-12-31 23:50", 6, 1, 1),  # issued in the old year, label in the new: out
    ])
    kept = refs.select_cases(cases, "v800", "2023-01-01", LAT)
    assert kept["t0"].tolist() == [T("2022-12-31 22:50")]
    assert refs.select_cases(cases, "v800", "2023-01-01", pd.Timedelta(minutes=11)).empty
    assert len(refs.select_labels(_labels_of(cases), "v800", "2023-01-01", LAT)) == 1
    calendar = refs._calendar(kept)
    assert calendar[["month", "hour", "season"]].values.tolist() == [[12, 22, "DEF"]]


def test_wind_years_are_the_five_calendar_years_before_the_cut():
    cases = _cases([("LEBL", "wind", "2017-12-31 20:20", 1, 1, 1), ("LEBL", "wind", "2018-01-01 00:20", 1, 1, 1),
                    ("LEBL", "v800", "2017-12-31 20:20", 1, 1, 1)])
    assert refs.select_cases(cases, "wind", "2023-01-01", LAT)["t0"].tolist() == [T("2018-01-01 00:20")]
    assert len(refs.select_cases(cases, "v800", "2023-01-01", LAT)) == 1  # fog: from 2012
    with pytest.raises(ValueError):
        refs.check_cut("2022-01-01")


# --------------------------------------------------------------------------- invariance and 2025
@pytest.mark.parametrize("cut", refs.CUTS)
def test_tables_and_maps_ignore_every_label_after_the_cut(world, cut):
    labels, cases, daily = world
    base = _all_refs(labels, cases, daily, cut)
    late_l = labels["valid"] + LAT > cut
    late_c = cases["valid"] + LAT > cut
    labels2, cases2, daily2 = labels.copy(), cases.copy(), daily.copy()
    labels2.loc[late_l, "label"] = 1 - labels2.loc[late_l, "label"]
    cases2.loc[late_c, "label"] = 1 - cases2.loc[late_c, "label"]
    cases2.loc[late_c, "state"] = 1 - cases2.loc[late_c, "state"]
    late_d = daily["valid_time"] >= cut + pd.Timedelta(days=1)
    daily2.loc[late_d, "p"] = 0.99
    _same(base, _all_refs(labels2, cases2, daily2, cut))
    for part in ("climatology", "persistence", "maps"):
        for span in base.meta[part].values():
            assert span["last"] is None or pd.Timestamp(span["last"]) < cut


def test_no_input_row_from_2025_reaches_any_cut(world, tmp_path):
    labels, cases, daily = world
    assert labels["valid"].max() >= T("2025-02-01")  # the synthetic world does reach into 2025
    keep_c = cases["valid"] < T("2025-01-01")
    first = refs.write_refs(_all_refs(labels, cases, daily, "2025-01-01"), tmp_path / "a")
    second = refs.write_refs(
        _all_refs(labels[labels["valid"] < T("2025-01-01")], cases[keep_c], daily[daily["init_time"] < T("2025-01-01")],
                  "2025-01-01"), tmp_path / "b")
    assert first["files"] == second["files"]  # same bytes, so nothing from 2025 was used
    for part in ("climatology", "persistence", "maps"):
        for span in first[part].values():
            assert span["last"] is None or span["last"] < "2025-01-01"
    assert set(first["maps"]) == {"D_B_wind", "D_A0_wind", "D_B_fog", "D_A0_fog"}
    again = refs.write_refs(_all_refs(labels, cases, daily, "2025-01-01"), tmp_path / "c")
    assert again["files"] == first["files"]  # deterministic artefacts


# --------------------------------------------------------------------------- P
def _p_world():
    """State 1 has 40 pairs at lead 1 and 10 at lead 2 (all airports together); state 0 is plentiful."""
    rows = []
    t0 = pd.date_range(T("2015-01-01 00:20"), periods=400, freq="1D")
    for i, t in enumerate(t0):
        rows.append(("LEBL", "v800", t, 1, 0 if i % 5 else 1, 0))
        rows.append(("LEBL", "v800", t, 2, 0 if i % 5 else 1, 0))
    for t in t0:  # GCXO without fog at state 0 keeps its C below 1
        rows += [("GCXO", "v800", t + pd.Timedelta(hours=1), k, 0, 0) for k in (1, 2)]
    for t in t0[:40]:
        rows.append(("GCXO", "v800", t + pd.Timedelta("30min"), 1, 1, 1))
    for t in t0[:10]:
        rows.append(("GCXO", "v800", t + pd.Timedelta("30min"), 2, 1, 1))
    return _cases(rows)


def test_with_state_one_p_is_c_only_at_level_five():
    cases = _p_world()
    clim, _ = refs.climatology_table(_labels_of(cases), "2023-01-01", LAT, events=("v800",))
    pers, _ = refs.persistence_table(cases, "2023-01-01", LAT, events=("v800",), airports=SITES)
    got = refs.persistence_at(pers, clim, cases)
    c = refs.climatology_at(clim, cases)
    one = cases["state"].eq(1).to_numpy()
    assert set(got.loc[one, "level"]) == {1, 2, 5}  # January: 31 pairs; February: 9, so DEF night (40)
    assert np.all((got["level"].to_numpy() == 5)[one] == np.isclose(got["p"].to_numpy(), c)[one])
    assert np.all(got.loc[one & (got["level"] < 5).to_numpy(), "p"] == 1.0)
    assert (c[one] < 1).all()
    assert got.loc[cases["lead"].eq(2).to_numpy() & one, "level"].eq(5).all()


def test_p_falls_back_level_by_level_and_counts_cells():
    rows = [("LEBL", "v800", t, 1, 1 if i % 4 == 0 else 0, 0)
            for i, t in enumerate(pd.date_range(T("2016-01-05 03:20"), periods=60, freq="7D"))]
    rows += [("LEBL", "v800", T("2016-01-05 03:20") + pd.Timedelta(days=d), 1, 0, 0) for d in range(1, 31)]
    cases = _cases(rows)
    pers, _ = refs.persistence_table(cases, "2023-01-01", LAT, events=("v800",), airports=("LEBL",))
    cell = lambda m: pers.query(f"icao == 'LEBL' and state == 0 and lead == 1 and month == {m} and hour == 3").iloc[0]  # noqa: E731
    assert cell(1)["level"] == 1 and cell(1)["n"] >= 30  # January at 03 UTC: 9 weekly + 30 daily pairs
    assert cell(4)["level"] == 3 and cell(4)["n"] == 90  # neither April nor spring nights reach 30
    assert pers.query("lead == 2")["level"].eq(5).all()
    counts = refs.level_counts(pers)
    assert counts["cells"].sum() == len(pers) == 2 * 6 * 12 * 24
    assert np.isnan(refs.persistence_at(pers, *refs.climatology_table(_labels_of(cases), "2023-01-01", LAT, events=("v800",))[:1],
                                        cases.assign(state=np.nan))["p"]).all()


def test_p0_is_the_state():
    cases = _cases([("LEBL", "v800", "2020-01-01 00:20", 1, 0, 1), ("LEBL", "v800", "2020-01-01 00:50", 1, 1, 0)])
    assert refs.p0(cases).tolist() == [1.0, 0.0]


def test_daylight_follows_the_sun():
    assert refs.daylight("LEBL", [6, 6, 12, 12], [12, 1, 6, 17]).tolist() == [1, 0, 0, 0]
    assert refs.daylight("GCXO", [6, 6], [19, 20]).tolist() == [1, 0]  # Canary sunset near 20:05 UTC in June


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
    assert absent > 0


def test_fog_daily_value_is_the_night_probability_up_to_noon(world):
    _, cases, daily = world
    sub = cases[cases["event"].eq("v800") & cases["t0"].between(T("2023-03-01"), T("2023-03-03"))]
    x = refs.daily_at_cases(sub, daily[daily["risk"].eq("fog")], "fog", "B")
    run = (sub["cutoff"] - pd.Timedelta(hours=8)).dt.normalize()
    night_offset = (sub["valid"] - run - pd.Timedelta(days=1)) / pd.Timedelta(hours=1)
    inside = night_offset.between(0, 12).to_numpy()
    assert np.isfinite(x["x"].to_numpy()[inside]).all() and np.isnan(x["x"].to_numpy()[~inside]).all()


def test_absent_d_is_never_filled(world):
    labels, cases, daily = world
    built = _all_refs(labels, cases, daily, "2024-01-01")
    sub = cases[cases["event"].eq("wind") & cases["t0"].between(T("2021-06-01"), T("2022-02-01"))]
    x = refs.daily_at_cases(sub, daily[daily["risk"].eq("wind")], "wind", "B")
    d = refs.apply_map(built.maps["D_B_wind"], sub, x)
    before_b = (sub["cutoff"] < T("2022-01-01 08:00")).to_numpy()
    assert np.isnan(d[before_b]).all() and np.isfinite(d[~before_b]).all()
    assert np.isnan(refs.raw_d(x)[before_b]).all()
    other = sub.assign(icao="LEMD")  # no B for this airport: absent, not C
    assert np.isnan(refs.apply_map(built.maps["D_B_wind"], other, x)).all()
    fog = cases[cases["event"].eq("v800") & cases["t0"].between(T("2023-03-01"), T("2023-03-05"))]
    fx = refs.daily_at_cases(fog, daily[daily["risk"].eq("fog")], "fog", "B")
    fd = refs.apply_map(built.maps["D_B_fog"], fog, fx)
    afternoon = pd.DatetimeIndex(fog["valid"]).hour >= 12
    assert np.isnan(fd[afternoon]).all() and np.isfinite(fd[~afternoon & np.isfinite(fx["x"].to_numpy())]).all()


@pytest.mark.parametrize("cut,first_year", [("2023-01-01", 2022), ("2024-01-01", 2022), ("2025-01-01", 2022)])
def test_maps_use_only_out_of_sample_daily_values(world, cut, first_year):
    labels, cases, daily = world
    _, _, mixed = _world(in_sample=True)
    clean = mixed[~(mixed["fit_cut"] > mixed["init_time"])]
    with_in_sample = _all_refs(labels, cases, mixed, cut).maps
    without = _all_refs(labels, cases, clean, cut).maps
    assert with_in_sample == without  # the in-sample rows never reach a map
    full = _all_refs(labels, cases, daily, cut).maps
    assert full["D_B_wind"]["rows"] > without["D_B_wind"]["rows"]  # ... and there were rows to leave out
    b = full["D_B_wind"]
    assert pd.Timestamp(b["valid_first"]).year == first_year and pd.Timestamp(b["valid_last"]) < T(cut)
    assert pd.Timestamp(b["fit_cut_last"]) <= pd.Timestamp(b["run_last"])
    assert pd.Timestamp(full["D_A0_wind"]["valid_first"]) < T("2021-01-01")  # A0 from its first causal year
    assert set(full["D_B_fog"]["intercepts"]) <= {str(h) for h in range(12)}
    assert full["D_B_wind"]["b"] > 0.3  # the informative synthetic B is recovered


def test_maps_grow_with_the_cut(world):
    labels, cases, daily = world
    rows = [_all_refs(labels, cases, daily, cut).maps["D_B_wind"]["rows"] for cut in refs.CUTS]
    assert rows[0] < rows[1] < rows[2]


# --------------------------------------------------------------------------- from METAR text
def _metar(site, times, wind=lambda t: "27003KT", vis=lambda t: "9999", cor=()):
    out = []
    for t in times:
        raw = f"{site} {t:%d%H%M}Z {wind(t)} {vis(t)} 08/07 Q1020"
        out.append(Report(site, t, ("COR " if t in cor else "") + raw))
    return out


def test_state_is_the_feature_of_the_last_two_reports():
    times = pd.date_range(T("2024-03-01 00:00"), periods=24, freq="30min")
    windy = {times[5], times[11], times[12]}
    reports = _metar("LEBL", times, wind=lambda t: "13045G60KT" if t in windy else "27003KT",
                     vis=lambda t: "0300 FG" if t == times[9] else "9999", cor={times[20]})
    t0 = pd.date_range(T("2024-03-01 01:20"), T("2024-03-01 11:00"), freq="30min")
    got = refs.states("LEBL", reports, t0 - pd.Timedelta(minutes=8), LAT)
    reader = AsofReader(lat_metar=LAT, lat_sat=pd.Timedelta(minutes=20), live=False)
    for i, t in enumerate(t0):
        case = Case(t, 1)
        feats = metar_features("LEBL", case, reader.select(case, station="LEBL", risk="wind", event="E",
                                                            versions=reports))
        assert got.loc[i, "recent"] == (feats is not None)
        if feats is not None:
            assert got.loc[i, "wind"] == feats["wind_event_last_two"] or (
                np.isnan(got.loc[i, "wind"]) and np.isnan(feats["wind_event_last_two"]))
    fog_states = got.set_index(t0)["v800"]
    assert fog_states[T("2024-03-01 05:20")] == 1 and fog_states[T("2024-03-01 05:50")] == 0


def test_site_frames_build_labels_and_cases_without_filling():
    times = pd.date_range(T("2024-03-01 00:00"), periods=30, freq="30min")
    gap = set(times[14:20])  # three hours without reports
    reports = _metar("GCXO", [t for t in times if t not in gap], vis=lambda t: "0400 FG" if t.hour == 4 else "9999")
    labels, cases = refs.site_frames("GCXO", reports, T("2024-03-01 02:00"), T("2024-03-01 12:00"), LAT)
    assert set(labels["event"]) == set(refs.EVENTS) and labels["label"].notna().all()
    v = labels.query("event == 'v800'").set_index("valid")["label"]
    assert v[T("2024-03-01 04:20")] == 1 and v[T("2024-03-01 06:20")] == 0
    assert cases["label"].notna().all()
    # t_cut in (08:30, 10:10): the last report available (06:30) is more than 2 h old, so there is no case
    issued = set(cases["t0"])
    assert not issued & {T("2024-03-01 08:50"), T("2024-03-01 09:20"), T("2024-03-01 09:50")}
    assert {T("2024-03-01 08:20"), T("2024-03-01 10:20")} <= issued
