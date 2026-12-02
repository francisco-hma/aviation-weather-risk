"""Tests of ``awr.panel.observed`` (phase 7 panel, T5): the observed labels are the verification's own."""
import ast
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr import crosswind as cw
from awr import crosswind_spain as cs
from awr import fog
from awr import frozen_refs as fr
from awr.panel import observed as ob

MONTH = "2026-12"
T0 = pd.Timestamp("2026-12-01", tz="UTC")


# --------------------------------------------------------------------------- synthetic METAR
def make_metar(seed=0, days=40, start="2026-11-20", drop=0.15, fog_nights=True):
    """Half-hourly METAR with wind (as ``awr.sources.metar`` leaves it) and text with visibility."""
    rng = np.random.default_rng(seed)
    t = pd.date_range(start, periods=days * 48, freq="30min", tz="UTC")
    t = t[rng.random(len(t)) > drop]
    n = len(t)
    spd = rng.integers(0, 36, n).astype(float)
    gust = np.where(rng.random(n) < 0.4, spd + rng.integers(-3, 16, n), np.nan)
    drct = rng.integers(1, 37, n) * 10.0
    vrb = rng.random(n) < 0.05
    drct = np.where(vrb, np.nan, drct)
    drct = np.where(rng.random(n) < 0.02, np.nan, drct)
    foggy = pd.Series(rng.random(days + 1) < 0.3, index=pd.date_range(start, periods=days + 1, freq="D", tz="UTC"))
    in_fog = foggy.reindex(t.floor("D")).to_numpy() & (t.hour < 12) & (rng.random(n) < 0.4)
    vis = np.where(in_fog if fog_nights else False, 600, 9999)
    vis = np.where(rng.random(n) < 0.02, 1200, vis)
    text = [f"LEBL {x:%d%H%M}Z {int(d) if np.isfinite(d) else 0:03d}{int(s):02d}KT {v:04d} FEW020 10/09 Q1015"
            for x, d, s, v in zip(t, drct, spd, vis)]
    return pd.DataFrame({"valid": t, "drct": drct, "sknt": spd, "gust": gust, "is_vrb": vrb, "metar": text})


def _vrb_reports(times, speed=40.0):
    """Reports with variable wind: the conservative rule makes the crosswind and the tailwind equal to the speed."""
    t = pd.DatetimeIndex(times, tz="UTC") if pd.DatetimeIndex(times).tz is None else pd.DatetimeIndex(times)
    return pd.DataFrame({"valid": t, "drct": np.nan, "sknt": speed, "gust": np.nan, "is_vrb": True,
                         "metar": [f"LEBL {x:%d%H%M}Z VRB{int(speed):02d}KT 9999 NSC 10/09 Q1015" for x in t]})


@pytest.fixture(scope="module")
def metar():
    return make_metar()


# --------------------------------------------------------------------------- grids
def test_month_grid():
    t = ob.month_valid_times("2026-12")
    assert len(t) == 31 * 8 and t[0] == T0 and t[-1] == pd.Timestamp("2026-12-31 21:00", tz="UTC")
    assert len(ob.month_valid_times("2028-02")) == 29 * 8  # leap year
    n = ob.month_nights("2026-12")
    assert len(n) == 31 and n.tz is None and n[0] == pd.Timestamp("2026-12-01")


# --------------------------------------------------------------------------- wind: the labels of the verification
@pytest.mark.parametrize("icao", ["LEBL", "LEPA", "LEAL", "LEIB", "GCXO"])
def test_wind_labels_equal_observed_table(metar, icao):
    """The wind frame is ``crosswind_spain.observed_table`` for the effective event, bit by bit."""
    times = ob.month_valid_times(MONTH)
    eid = ob.wind_event_ids(icao)
    assert len(eid) == 1
    got = ob.wind_observed(icao, metar, times)
    ref = cs.observed_table(metar[["valid", "drct", "sknt", "gust", "is_vrb"]], [cs.event_spec(icao, eid[0])], times)
    np.testing.assert_array_equal(got[eid[0]].to_numpy(float), ref[eid[0]].to_numpy(float))
    np.testing.assert_array_equal(got["obs_speed"].to_numpy(float), ref["obs_speed"].to_numpy(float))
    np.testing.assert_array_equal(got["obs_gust"].to_numpy(float), ref["obs_gust"].to_numpy(float))
    np.testing.assert_array_equal(got["n_reports"].to_numpy(), ref["n_reports"].to_numpy())
    assert np.isfinite(got[eid[0]]).any() and (got[eid[0]] == 1).any() and (got[eid[0]] == 0).any()


def test_secondary_events(metar):
    times = ob.month_valid_times(MONTH)
    got = ob.wind_observed("LEBL", metar, times, ("aip_lebl_noche", "comun_15_10"))
    ref = cs.observed_table(metar, [cs.event_spec("LEBL", e) for e in ("aip_lebl_noche", "comun_15_10")], times)
    for e in ("aip_lebl_noche", "comun_15_10"):
        np.testing.assert_array_equal(got[e].to_numpy(float), ref[e].to_numpy(float))


@pytest.mark.parametrize("icao", ["LEMD", "LEMG"])
def test_wind_frozen_airports_equal_observed_series(metar, icao):
    """LEMD and LEMG: ``awr.crosswind.observed_series`` (E3), including the 07-23 local window of LEMD."""
    times = ob.month_valid_times(MONTH)
    got = ob.wind_observed(icao, metar, times)
    ref = cw.observed_series(metar[["valid", "drct", "sknt", "gust", "is_vrb"]], icao, times)
    np.testing.assert_array_equal(got["E3"].to_numpy(float), ref["E3"].to_numpy(float))
    np.testing.assert_array_equal(got["obs_speed"].to_numpy(float), ref["obs_speed"].to_numpy(float))
    np.testing.assert_array_equal(got["obs_gust"].to_numpy(float), ref["obs_gust"].to_numpy(float))
    assert (got["E3"] == 1).any() and (got["E3"] == 0).any()
    if icao == "LEMD":  # 23-07 local is outside the criterion: no label
        local = got["valid_time"].dt.tz_convert("Europe/Madrid").dt.hour
        assert got.loc[(local >= 23) | (local < 7), "E3"].isna().all()


def test_wind_window_and_minimum_reports():
    """Window (t - 3 h, t]: a report at exactly t - 3 h is out, one at t is in; fewer than 4 reports: no label."""
    t = pd.Timestamp("2026-12-01 12:00", tz="UTC")
    calm = pd.Timestamp("2026-12-01 09:00", tz="UTC")
    base = _vrb_reports([calm + pd.Timedelta(minutes=m) for m in (30, 60, 90, 120, 150)], speed=3.0)  # 09:30..11:30
    ev = "comun_20_10"
    times = pd.DatetimeIndex([t])

    def label(extra):
        rep = pd.concat([base, extra], ignore_index=True)
        return ob.wind_observed("LEAL", rep, times, (ev,)).iloc[0]

    # strong wind exactly at t - 3 h (09:00): outside the window
    assert label(_vrb_reports([t - pd.Timedelta(hours=3)]))[ev] == 0
    # strong wind at 09:01 and at t itself: inside
    assert label(_vrb_reports([t - pd.Timedelta(minutes=179)]))[ev] == 1
    assert label(_vrb_reports([t]))[ev] == 1
    # strong wind just after t: outside
    assert label(_vrb_reports([t + pd.Timedelta(minutes=1)]))[ev] == 0
    # exactly 3 reports in the window: no label; with 4: label
    three = _vrb_reports([t - pd.Timedelta(minutes=m) for m in (30, 60, 90)], speed=40.0)
    r = ob.wind_observed("LEAL", three, times, (ev,)).iloc[0]
    assert r["n_reports"] == 3 and np.isnan(r[ev]) and np.isnan(r["obs_gust"])
    four = _vrb_reports([t - pd.Timedelta(minutes=m) for m in (30, 60, 90, 120)], speed=40.0)
    r = ob.wind_observed("LEAL", four, times, (ev,)).iloc[0]
    assert r["n_reports"] == 4 and r[ev] == 1 and r["obs_gust"] == 40.0


def test_wind_speed_nearest_within_ten_minutes():
    t = pd.Timestamp("2026-12-01 12:00", tz="UTC")
    rep = _vrb_reports([t - pd.Timedelta(minutes=9)], speed=7.0)
    assert ob.wind_observed("LEAL", rep, pd.DatetimeIndex([t]), ("comun_20_10",)).iloc[0]["obs_speed"] == 7.0
    rep = _vrb_reports([t - pd.Timedelta(minutes=11)], speed=7.0)
    assert np.isnan(ob.wind_observed("LEAL", rep, pd.DatetimeIndex([t]), ("comun_20_10",)).iloc[0]["obs_speed"])


def test_no_reports_at_all():
    rep = _vrb_reports([pd.Timestamp("2026-11-01", tz="UTC")])
    w = ob.wind_observed("LEAL", rep, ob.month_valid_times(MONTH))
    assert w["comun_20_10"].isna().all() and (w["n_reports"] == 0).all()


# --------------------------------------------------------------------------- fog: the parser of the phase 3
@pytest.mark.parametrize("icao", ["LEBL", "LEMD"])
def test_fog_labels_equal_the_night_table_of_the_labeler(metar, icao):
    """Same recipe as ``awr.m4_entry.labels``: ``fog_parse`` -> ``night_table`` -> event where ``ok``, else NaN."""
    nights = ob.month_nights(MONTH)
    got = ob.fog_observed(icao, metar, nights)
    rep = fr.fog_parse(icao)(metar[["valid", "metar"]])
    nt = fog.night_table(rep, icao, nights.min(), nights.max()).reindex(nights)
    for e in ob.fog_event_ids(icao):
        want = np.where(nt["ok"].fillna(False).to_numpy(bool), nt[e].to_numpy(float), np.nan)
        np.testing.assert_array_equal(got[e].to_numpy(float), want)
    assert set(ob.fog_event_ids(icao)) == ({"v800", "v1500", "lvp"} if icao == "LEMD" else {"v800", "v1500"})
    assert got["ok"].any() and np.isfinite(got["v800"]).any() and (got["v800"] == 1).any() and (got["v800"] == 0).any()


def test_fog_by_hand():
    """A night with 10 hourly visibilities, one report below 800 m: label 1; with 9 hours: no label."""
    def reports(hours, fog_hour=None):
        t = [pd.Timestamp("2026-12-02", tz="UTC") + pd.Timedelta(hours=h) for h in hours]
        txt = [f"LEBL 02{h:02d}00Z 00000KT {500 if h == fog_hour else 9999:04d} FEW020 05/04 Q1015" for h in hours]
        return pd.DataFrame({"valid": t, "metar": txt})

    nights = pd.DatetimeIndex(["2026-12-02"])
    g = ob.fog_observed("LEBL", reports(range(10), fog_hour=4), nights).iloc[0]
    assert g["ok"] and g["n_hours"] == 10 and g["n_reports"] == 10 and g["v800"] == 1 and g["v1500"] == 1
    g = ob.fog_observed("LEBL", reports(range(10)), nights).iloc[0]
    assert g["v800"] == 0
    g = ob.fog_observed("LEBL", reports(range(9), fog_hour=4), nights).iloc[0]  # 9 hours < 10: unusable night
    assert not g["ok"] and np.isnan(g["v800"]) and np.isnan(g["v1500"])
    g = ob.fog_observed("LEBL", reports(range(10), fog_hour=13), nights).iloc[0]  # outside [00, 12) UTC: not counted
    assert g["v800"] == 0
    # the reconstructed ISD reports are dropped as in ``awr.fog.read_metar``
    r = reports(range(10), fog_hour=4)
    r["metar"] = r["metar"] + " IEM_DS3505"
    assert not ob.fog_observed("LEBL", r, nights).iloc[0]["ok"]


# --------------------------------------------------------------------------- the as-of guard
def test_asof_leaves_incomplete_labels_empty(metar):
    asof = pd.Timestamp("2026-12-10 07:00", tz="UTC")
    times, nights = ob.month_valid_times(MONTH), ob.month_nights(MONTH)
    full_w, cut_w = ob.wind_observed("LEBL", metar, times), ob.wind_observed("LEBL", metar, times, asof=asof)
    done = cut_w["complete"].to_numpy()
    assert done.sum() == int((times + pd.Timedelta(minutes=10) <= asof).sum()) and 0 < done.sum() < len(times)
    # complete rows are identical to the uncut ones, the others are empty
    cols = ["obs_speed", "obs_gust", "comun_20_10" if "comun_20_10" in cut_w else cut_w.columns[-2]]
    for c in cols:
        np.testing.assert_array_equal(cut_w.loc[done, c].to_numpy(float), full_w.loc[done, c].to_numpy(float))
        assert cut_w.loc[~done, c].isna().all()
    full_f, cut_f = ob.fog_observed("LEBL", metar, nights), ob.fog_observed("LEBL", metar, nights, asof=asof)
    fdone = cut_f["complete"].to_numpy()
    assert fdone.sum() == 9  # nights of 1 to 9 December end at 12 UTC before 10 December 07:00
    np.testing.assert_array_equal(cut_f.loc[fdone, "v800"].to_numpy(float), full_f.loc[fdone, "v800"].to_numpy(float))
    assert cut_f.loc[~fdone, "v800"].isna().all()


def test_reports_after_asof_are_never_read(metar):
    """Changing every report after ``asof`` changes nothing."""
    asof = pd.Timestamp("2026-12-10 07:00", tz="UTC")
    other = metar.copy()
    late = other["valid"] > asof
    other.loc[late, "sknt"] = 99.0
    other.loc[late, "metar"] = "LEBL 101200Z 00000KT 0100 FG VV001 01/01 Q1030"
    a = ob.build_month("LEBL", MONTH, metar, asof=asof, generated_at=asof)
    b = ob.build_month("LEBL", MONTH, other, asof=asof, generated_at=asof)
    assert a == b


# --------------------------------------------------------------------------- the site file
def test_build_month_is_valid_for_the_schema(metar):
    schema = pytest.importorskip("awr.panel.schema")
    for icao in ("LEBL", "LEMD", "GCXO", "LEZL", "LEIB"):
        rec = ob.build_month(icao, MONTH, metar, asof="2026-12-20T00:00:00Z", generated_at="2026-12-20T00:05:00Z")
        schema.validate("obs", rec)
        json.dumps(rec, allow_nan=False)  # nothing but finite numbers and null
        assert rec["wind"]["valid_times"][0] == "2026-12-01T00:00:00Z" and len(rec["fog"]["nights"]) == 31
        assert rec["fog"]["event_id"] == "v800"
    rec = ob.build_month("LEMD", MONTH, metar, generated_at="2026-12-31T23:59:00Z")
    assert rec["wind"]["event_id"] == "E3"
    assert ob.build_month("LEBL", MONTH, metar, fog_event=None)["wind"]["event_id"] == "aip_lebl_dia"
    assert "fog" not in ob.build_month("LEBL", MONTH, metar.drop(columns="metar"))
    assert [k for k in ob.build_month("LEBL", MONTH, metar, fog_event=None)] == \
        ["schema", "kind", "icao", "month", "generated_at", "wind"]


def test_build_month_values(metar):
    rec = ob.build_month("LEBL", MONTH, metar, generated_at="2026-12-31T23:59:00Z")
    w = ob.wind_observed("LEBL", metar, ob.month_valid_times(MONTH))
    lab = rec["wind"]["label"]
    assert [None if np.isnan(v) else int(v) for v in w["aip_lebl_dia"]] == lab
    assert rec["wind"]["n_reports"] == [int(n) for n in w["n_reports"]]
    assert rec["wind"]["speed_kt"] == [None if np.isnan(v) else round(float(v), 1) for v in w["obs_speed"]]


def test_airport_without_event_keeps_the_observed_wind(metar, tmp_path):
    """An airport whose reserve chain ended in ``n/r``: no label, but the observed speed and gust stay."""
    csv = tmp_path / "e4.csv"
    pd.read_csv(cs.E4_PATH).assign(evento_efectivo=lambda d: d["evento_efectivo"].where(d["icao"] != "LEAL", "nr")) \
        .to_csv(csv, index=False)
    assert ob.wind_event_ids("LEAL", csv) == ()
    rec = ob.build_month("LEAL", MONTH, metar, generated_at="2026-12-31T23:59:00Z", assignment=csv)
    assert rec["wind"]["event_id"] is None and set(rec["wind"]["label"]) == {None}
    assert any(v is not None for v in rec["wind"]["speed_kt"]) and any(v is not None for v in rec["wind"]["gust_kt"])
    schema = pytest.importorskip("awr.panel.schema")
    schema.validate("obs", rec)


# --------------------------------------------------------------------------- isolation (plan 5.4, tests 1 and 2)
FORBIDDEN = {"awr.prospective_eval", "awr.prospective_blind", "awr.m4_entry", "awr.custody", "awr.config"}


def test_the_module_opens_nothing():
    path = Path(ob.__file__)
    tree = ast.parse(path.read_text())
    mods = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            mods.add(n.module)
            mods |= {f"{n.module}.{a.name}" for a in n.names}
    assert not (mods & FORBIDDEN), mods & FORBIDDEN
    src = path.read_text()
    for token in ("open(", "read_parquet", "read_csv", "write_text", "requests", "urlopen", "DevReader"):
        assert token not in src.replace("``", ""), token
    assert not any("test_predictions" in line for line in src.splitlines())


# --------------------------------------------------------------------------- real 2024 data (development part only)
@pytest.mark.data
def test_real_2024_metar_through_the_dev_reader():
    from awr import custody as cu

    m = cu.DevReader().metar("LEBL")
    m = m[(m["valid"] >= "2024-01-01") & (m["valid"] < "2024-04-01")].reset_index(drop=True)
    times = ob.month_valid_times("2024-02")
    got = ob.wind_observed("LEBL", m, times)
    ref = cs.observed_table(m, [cs.event_spec("LEBL", "aip_lebl_dia")], times)
    np.testing.assert_array_equal(got["aip_lebl_dia"].to_numpy(float), ref["aip_lebl_dia"].to_numpy(float))
    assert np.isfinite(got["aip_lebl_dia"]).sum() > 100
    f = ob.fog_observed("LEBL", m, ob.month_nights("2024-02"))
    nt = fog.night_table(fr.fog_parse("LEBL")(m[["valid", "metar"]]), "LEBL", "2024-02-01", "2024-02-29")
    ok = nt["ok"].to_numpy(bool)
    np.testing.assert_array_equal(f["v800"].to_numpy(float), np.where(ok, nt["v800"].to_numpy(float), np.nan))
    assert f["ok"].sum() > 20
