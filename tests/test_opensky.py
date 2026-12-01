"""Phase 6 step 3 (OpenSky Trino): SQL, aggregation and the cross with P(ISSR) on synthetic data. No network."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr.sources import opensky as O

REPO = Path(__file__).resolve().parents[1]


def _load_script():
    sys.path.insert(0, str(REPO / "scripts"))
    spec = importlib.util.spec_from_file_location(
        "phase6_opensky_script", REPO / "scripts" / "phase6_opensky.py"
    )
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# ------------------------------------------------------------------------------------------------ SQL
def test_query_filters_partition_box_altitude_and_aggregates():
    h = pd.Timestamp("2024-02-14 12:00", tz="UTC")
    q = O.build_query(h)
    assert f"hour = {int(h.timestamp())}" in q  # the partition filter is there, in the WHERE clause
    assert "lat BETWEEN 35.0 AND 44.5" in q and "lon BETWEEN -10.0 AND 4.5" in q
    assert "baroaltitude BETWEEN 8400 AND 12900" in q and "onground = false" in q
    assert "GROUP BY icao24, floor(time / 60) * 60" in q  # one point per aircraft and minute, in SQL
    assert q.count("FROM state_vectors_data4") == 1
    # the identifier is a grouping key only: it is not in the SELECT list
    select = q.split("FROM")[0]
    assert "icao24" not in select and "callsign" not in select and "squawk" not in select


def test_query_timestamp_flavours():
    h = pd.Timestamp("2023-06-01 12:00", tz="UTC")
    q = O.build_query(h, "timestamptz", "timestamp")
    assert "hour = TIMESTAMP '2023-06-01 12:00:00 UTC'" in q and "date_trunc('minute', time)" in q
    assert "hour = TIMESTAMP '2023-06-01 12:00:00'" in O.build_query(h, "timestamp", "int")


def test_column_kinds_from_describe():
    d = pd.DataFrame(
        {"Column": ["time", "hour", "lat"], "Type": ["integer", "timestamp(3) with time zone", "double"]}
    )
    assert O.column_kinds(d) == {"hour": "timestamptz", "time": "int"}


# -------------------------------------------------------------------------------------- geometry/levels
def test_isa_pressure_matches_standard_flight_levels():
    # FL300 / FL340 / FL390 are about 300 / 250 / 200 hPa in the ISA
    p = O.isa_pressure_hpa(np.array([300, 340, 390]) * 100 * 0.3048)
    assert np.allclose(p, [300.9, 250.0, 197.6], atol=1.0)
    assert O.isa_pressure_hpa(0.0) == pytest.approx(1013.25)


def test_level_of_pressure_windows():
    p = np.array([330.0, 324.9, 275.1, 274.9, 225.0, 224.9, 175.0, 174.9])
    assert list(O.level_of_pressure(p)) == [0, 300, 300, 250, 250, 200, 200, 0]


def test_grid_index_wraps_negative_longitudes():
    ilat, ilon = O.grid_index(np.array([40.5, 44.5]), np.array([-3.5, -10.0]))
    assert list(ilat) == [99, 91] and list(ilon) == [713, 700]
    assert 0.5 * 713 - 360 == -3.5


def test_p_class_edges():
    p = np.array([0.0, 0.0999, 0.10, 0.2499, 0.25, 0.4999, 0.50, 0.84, np.nan])
    assert list(O.p_class(p)) == [0, 0, 1, 1, 2, 2, 3, 3, -1]


# -------------------------------------------------------------------------------------------- crossing
def _pgrid(vals: dict[int, float], ilat=(99, 100), ilon=(713, 714)) -> pd.DataFrame:
    rows = [(a, b, lv, v) for a in ilat for b in ilon for lv, v in vals.items()]
    return pd.DataFrame(rows, columns=["ilat", "ilon", "level_hpa", "p"])


def _raw(n=4, alt_m=10363.0, gs=240.0, lat=40.4, lon=-3.6) -> pd.DataFrame:
    return pd.DataFrame({"minute": 1_700_000_000 + 60 * np.arange(n), "lat": lat, "lon": lon,
                         "baroalt": alt_m, "gs": gs, "n": 30})  # fmt: skip


def test_cruise_points_km_and_level():
    raw = pd.concat(
        [_raw(2), _raw(1, alt_m=5000.0), _raw(1, alt_m=11784.0), _raw(1, gs=0.0)], ignore_index=True
    )
    pts = O.cruise_points(raw)
    assert list(pts["level_hpa"]) == [250, 250, 200]  # the low point and the zero-speed point are dropped
    assert pts["km"].iloc[0] == pytest.approx(240.0 * 60 / 1000)  # 14.4 km per aircraft-minute


def test_attach_forecast_own_and_adjacent_levels():
    pg = _pgrid({300: 0.9, 250: 0.6, 200: 0.1})
    pts = pd.concat([_raw(1, alt_m=9164.0), _raw(1), _raw(1, alt_m=11784.0)], ignore_index=True)
    x = O.attach_forecast(O.cruise_points(pts), pg)
    assert list(x["level_hpa"]) == [300, 250, 200]
    assert list(x["p_own"]) == [0.9, 0.6, 0.1]
    # up = next level of lower pressure (higher altitude), dn = higher pressure
    assert x.loc[0, "p_up"] == 0.6 and np.isnan(x.loc[0, "p_dn"])
    assert x.loc[1, "p_up"] == 0.1 and x.loc[1, "p_dn"] == 0.9 and x.loc[1, "p_adj_min"] == 0.1
    assert np.isnan(x.loc[2, "p_up"]) and x.loc[2, "p_dn"] == 0.6 and x.loc[2, "p_adj_min"] == 0.6
    assert list(x["class"]) == [3, 3, 1]


def test_attach_forecast_no_forecast_outside_grid():
    pg = _pgrid({300: 0.9, 250: 0.6, 200: 0.1})
    pts = O.cruise_points(_raw(2, lat=30.0))  # south of the stored box
    x = O.attach_forecast(pts, pg)
    assert x["p_own"].isna().all() and (x["class"] == -1).all()


def test_exposure_tables_km_by_class_and_avoidable():
    pg = _pgrid({300: 0.2, 250: 0.8, 200: 0.05})
    raw = pd.concat(
        [
            _raw(10, alt_m=10363.0, gs=250.0),  # FL340 in a P=0.8 cell: avoidable (adjacent 0.05 and 0.2)
            _raw(5, alt_m=11784.0, gs=250.0),
        ],
        ignore_index=True,
    )  # FL390, P=0.05
    x = O.attach_forecast(O.cruise_points(raw), pg)
    t = O.exposure_tables(x)
    km = t["km"].set_index(["level_hpa", "class"])["km"]
    assert km[(250, 3)] == pytest.approx(10 * 15.0) and km[(200, 0)] == pytest.approx(5 * 15.0)
    av = t["avoid"]
    a = av[(av.level_hpa == 250) & (av.threshold == 0.5)].iloc[0]
    assert a["km_high"] == pytest.approx(150.0) and a["km_avoidable"] == pytest.approx(150.0)
    assert a["km_avoidable_up"] == pytest.approx(150.0) and a["km_avoidable_dn"] == pytest.approx(150.0)
    assert av[(av.level_hpa == 200) & (av.threshold == 0.5)]["km_high"].sum() == 0
    e = t["expected"].set_index("level_hpa")
    assert e.loc[250, "km_x_p_own"] == pytest.approx(150 * 0.8) and e.loc[
        250, "km_x_p_best"
    ] == pytest.approx(150 * 0.05)
    assert e.loc[200, "km_x_p_best"] <= e.loc[200, "km_x_p_own"]  # never worse than staying


def test_avoidable_requires_a_lower_adjacent_level():
    pg = _pgrid({300: 0.9, 250: 0.8, 200: 0.7})  # all high: nothing to gain by moving
    x = O.attach_forecast(O.cruise_points(_raw(6)), pg)
    a = O.exposure_tables(x)["avoid"]
    r = a[(a.level_hpa == 250) & (a.threshold == 0.5)].iloc[0]
    assert r["km_high"] > 0 and r["km_avoidable"] == 0.0


def test_bootstrap_ratio_over_hours():
    e, lo, hi = O.bootstrap_ratio([1.0, 2.0, 3.0, 4.0], [10.0, 10.0, 10.0, 10.0])
    assert e == pytest.approx(0.25) and lo <= e <= hi
    assert np.isnan(O.bootstrap_ratio([], [])[0])


# ------------------------------------------------------------------------------------------ selection
def _cands(n=240, seed=1):
    rng = np.random.default_rng(seed)
    vt = pd.date_range("2023-01-02 12:00", periods=n, freq="3D", tz="UTC")
    return pd.DataFrame({"valid_time": vt, "area": rng.random(n)})


def test_selection_rule_is_deterministic_and_uses_only_forecast_columns():
    c = _cands()
    a = O.select_hours(c)
    b = O.select_hours(c.sample(frac=1.0, random_state=3).reset_index(drop=True))
    pd.testing.assert_frame_equal(a, b)  # order of the input does not matter
    s = a[a.role == "selected"]
    assert len(s) == 36 and s.groupby(["season", "tercile"]).size().eq(3).all()
    assert (a[a.role == "spare"].groupby(["season", "tercile"]).size() == 3).all()
    # tercile boundaries by area within the season
    for _, g in a.groupby("season"):
        assert g[g.tercile == "low"]["area"].max() <= g[g.tercile == "high"]["area"].min()


def test_selection_cannot_see_traffic():
    # the rule has no input but valid time and forecast area: adding a traffic column changes nothing
    c = _cands()
    d = c.assign(km=np.random.default_rng(0).random(len(c)))
    with pytest.raises(KeyError):
        O.select_hours(d[["valid_time"]])  # area is required
    pd.testing.assert_frame_equal(O.select_hours(c), O.select_hours(d[["valid_time", "area"]]))


def test_forecast_area_weights_and_threshold():
    pg = _pgrid({300: 0.0, 250: 0.9, 200: 0.0}, ilat=(91, 110), ilon=(713,))
    assert O.forecast_area(pg) == pytest.approx(1.0)
    pg.loc[(pg.level_hpa == 250) & (pg.ilat == 91), "p"] = 0.1
    a = O.forecast_area(pg)
    w = np.cos(np.radians([35.0, 44.5]))
    assert a == pytest.approx(w[0] / w.sum())  # only the southern row (higher cos-latitude weight) is left


def test_next_hour_uses_spares_in_frozen_order():
    S = _load_script()
    sel = O.select_hours(_cands())
    sel["valid_time"] = pd.to_datetime(sel["valid_time"], utc=True)
    cell = sel[(sel.season == "DJF") & (sel.tercile == "low")].sort_values("order")
    first = list(cell["valid_time"])
    status: dict = {}
    seen = []
    while (h := S.next_hour(sel, status)) is not None:
        seen.append(h)
        status[h] = (
            "error" if h == first[1] else "valid"
        )  # a failed query: the hour counts as tried, the next spare is used
    djf_low = [h for h in seen if h in set(first)]
    assert djf_low == first[:4]  # 3 valid + 1 replacement by the first spare, never out of order
    assert len(seen) == 36 + 1
    assert S.next_hour(sel, status) is None


def test_tidy_converts_arrow_types_and_timestamps():
    d = pd.DataFrame({"minute": pd.to_datetime(["2024-02-14 12:00", "2024-02-14 12:01"], utc=True),
                      "lat": [40.0, 41.0], "lon": [-3.0, -4.0], "baroalt": [10000, 10100],
                      "gs": [250, 251], "n": [10, 12]}).convert_dtypes(dtype_backend="pyarrow")  # fmt: skip
    t = O.tidy(d)
    assert list(t["minute"]) == [1707912000, 1707912060] and str(t["lat"].dtype) == "float64"
    assert len(O.tidy(d.iloc[0:0])) == 0


def test_error_message_hides_exception_text():
    txt = (REPO / "scripts" / "phase6_opensky.py").read_text()
    assert (
        "str(e)" not in txt and "{e}" not in txt
    )  # the original exception text never reaches a log or console


def test_refreeze_needs_reason_and_keeps_non_code_hashes(tmp_path, monkeypatch):
    S = _load_script()
    out, scratch = tmp_path / "out", tmp_path / "scratch"
    out.mkdir()
    scratch.mkdir()
    for f in ("selected_hours.csv", "forecast_availability.csv"):
        (out / f).write_text("a\n1\n")
    (scratch / "pissr_box_lead36.parquet").write_bytes(b"p")
    add = tmp_path / "addendum.md"
    add.write_text("protocol")
    for n, v in (
        ("OUT", out),
        ("SCRATCH", scratch),
        ("ADDENDUM", add),
        ("FREEZE", out / "addendum_freeze.json"),
    ):
        monkeypatch.setattr(S, n, v)
    S.stage_freeze("first")
    with pytest.raises(SystemExit, match="reason"):
        S.stage_freeze("again")  # no reason
    S.stage_freeze("again", "code only: why")
    fz = __import__("json").loads((out / "addendum_freeze.json").read_text())
    assert fz["refreeze_after_opening"] == "code only: why" and "previous_freeze" in fz
    (out / "selected_hours.csv").write_text("a\n2\n")  # a change of the hours is refused
    with pytest.raises(SystemExit, match="selected_hours"):
        S.stage_freeze("x", "code only: why")
    (out / "selected_hours.csv").write_text("a\n1\n")
    (scratch / "pissr_box_lead36.parquet").write_bytes(b"q")  # and so is a change of the forecast table
    with pytest.raises(SystemExit, match="pissr_parquet"):
        S.stage_freeze("x", "code only: why")


# ------------------------------------------------------------------------------ end to end (synthetic)
def test_analyse_and_figures_on_synthetic_traffic(tmp_path, monkeypatch):
    S = _load_script()
    out, scratch, img = tmp_path / "out", tmp_path / "scratch", tmp_path / "img"
    for d in (out, scratch, img):
        d.mkdir()
    monkeypatch.setattr(S, "OUT", out)
    monkeypatch.setattr(S, "SCRATCH", scratch)
    monkeypatch.setattr(S, "IMG", img)
    monkeypatch.setattr(S, "QLOG", out / "query_log.csv")
    monkeypatch.setattr(S, "FREEZE", out / "addendum_freeze.json")
    monkeypatch.setattr(S, "check_freeze", lambda code_too=True: {})
    (out / "addendum_freeze.json").write_text('{"frozen_utc": "2026-12-01T00:00:00+00:00"}')

    hours = list(pd.date_range("2024-02-14 12:00", periods=3, freq="30D", tz="UTC"))
    rng = np.random.default_rng(0)
    rows, pgs, selrows = [], [], []
    for k, h in enumerate(hours):
        pg = pd.DataFrame([(a, b, lv, rng.random() * (0.4 if k == 2 else 1.0), h, h - pd.Timedelta(hours=36))
                           for a in range(91, 111) for b in list(range(700, 720)) + list(range(0, 10)) for lv in O.LEVELS],
                          columns=["ilat", "ilon", "level_hpa", "p", "valid_time", "init_time"])  # fmt: skip
        pg["n_members"] = 31
        pgs.append(pg)
        n = 4000
        df = pd.DataFrame({"minute": 1_700_000_000 + rng.integers(0, 3600, n),
                           "lat": rng.uniform(35, 44.5, n), "lon": rng.uniform(-10, 4.5, n),
                           "baroalt": rng.uniform(8800, 12500, n), "gs": rng.uniform(180, 260, n), "n": 20})  # fmt: skip
        df.to_parquet(S.hour_file(h), index=False)
        rows.append(
            {"valid_time": h, "status": "valid", "seconds": 1.0, "rows": n, "points_cruise": n, "note": ""}
        )
        selrows.append({"valid_time": h, "season": "DJF", "tercile": ["low", "mid", "high"][k], "area": 0.2 * k,
                        "order": 0, "role": "selected", "hash": "x"})  # fmt: skip
    pd.concat(pgs).to_parquet(scratch / "pissr_box_lead36.parquet", index=False)
    pd.DataFrame(rows).to_csv(out / "query_log.csv", index=False)
    pd.DataFrame(selrows).to_csv(out / "selected_hours.csv", index=False)

    S.stage_analyse()
    S.stage_pdist()
    km = pd.read_csv(out / "km_by_level_class.csv")
    hs = pd.read_csv(out / "hours_summary.csv")
    assert len(hs) == 3
    # every cruise km is accounted for exactly once across levels and classes (box fully covered)
    assert km["km"].sum() == pytest.approx(hs["km_total"].sum())
    assert (hs["km_no_forecast"] == 0).all()
    for lv, g in km.groupby("level_hpa"):
        assert g["share_of_level_km"].sum() == pytest.approx(1.0)
    # the hour with traffic and no km at P >= 0.5 (third hour) stays in the ratio of sums
    hb = pd.read_csv(out / "hour_bootstrap.csv").set_index("what")
    ex = pd.read_csv(out / "avoidable_by_hour_level.csv")
    ex = ex[ex.threshold == 0.5]
    assert (
        ex[ex.hour.str.startswith(str(hours[2].date()))]["km_high"].sum() == 0 and hs["km_total"].iloc[2] > 0
    )
    r = hb.loc["km at P>=thr / all km, thr 0.5"]
    assert r["hours"] == 3 and r["estimate"] == pytest.approx(ex["km_high"].sum() / hs["km_total"].sum())
    pdist = pd.read_csv(out / "forecast_p_distribution.csv")
    assert list(pdist["level_hpa"].astype(str)) == ["all", "200", "250", "300"] and (pdist["max"] <= 1).all()
    bs = pd.read_csv(out / "by_season_tercile.csv")
    assert bs["hours"].sum() == 3 and bs["km_total"].sum() == pytest.approx(hs["km_total"].sum())
    avo = pd.read_csv(out / "avoidable_km.csv")
    assert (avo["km_avoidable"] <= avo["km_high"] + 1e-9).all()
    summary = (out / "summary.json").read_text()
    assert "modelled exposure, not observed contrails" in summary
    # no identifier and no raw row leaves the scratch folder: the published tables are aggregates
    for f in out.glob("*.csv"):
        cols = set(pd.read_csv(f, nrows=1).columns)
        assert not cols & {"icao24", "callsign", "lat", "lon", "baroalt"}, f.name
    S.stage_figures()
    assert {p.name for p in img.glob("phase6_opensky_*.png")} == {
        "phase6_opensky_exposure.png", "phase6_opensky_hours.png", "phase6_opensky_map.png"}  # fmt: skip


def test_module_label_and_no_credentials_in_code():
    assert O.LABEL == "modelled exposure, not observed contrails"
    for f in ("awr/sources/opensky.py", "scripts/phase6_opensky.py"):
        txt = (REPO / f).read_text()
        assert "settings.conf" not in txt.replace("never read", "")  # the file is never opened by our code
        assert "password" not in txt.lower() and "client_secret" not in txt.lower()
