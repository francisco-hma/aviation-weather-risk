"""Phase 7, block M0 (plan v4, 13.2): the audit deliverables of gate G0.  Synthetic data; the tests marked
``data`` read the real development files through the allow-list (never the custody)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr import custody as cu
from awr import g0_audit as g0
from awr import g0_features as gf

UTC = "UTC"


def _reports(start, end, spd, drct, gust=np.nan, vrb=False, freq="30min") -> pd.DataFrame:
    t = pd.date_range(pd.Timestamp(start, tz=UTC), pd.Timestamp(end, tz=UTC), freq=freq, inclusive="left").as_unit("us")
    n = len(t)
    return pd.DataFrame({
        "valid": t, "drct": np.broadcast_to(np.asarray(drct, float), n).copy(), "sknt": np.broadcast_to(np.asarray(spd, float), n).copy(),
        "gust": np.broadcast_to(np.asarray(gust, float), n).copy(), "is_vrb": np.broadcast_to(np.asarray(vrb, bool), n).copy(),
    })


# --------------------------------------------------------------------------- formulas of plan 4.2
def test_variable_wind_uses_gust_as_both_components():
    # plan 4.2: variable wind with g = 10 kt: common indicator 1 (no end has tw < 10), LEPA's AIP criterion 0 (10 > 10 is false)
    ends = np.array([238.58, 238.6])
    g = np.array([10.0]); d = np.array([np.nan]); v = np.array([True])
    assert report_common(g, d, v, ends, 20.0)[0]
    assert not g0.report_indicator_aip(g, d, v, ends, None, 10.0)[0]
    assert g0.report_indicator_aip(np.array([12.0]), d, v, ends, None, 10.0)[0]


def report_common(g, d, v, ends, limit):
    return g0.report_indicator_common(g, d, v, ends, limit)


def test_ties_at_the_limit():
    # a wind exactly perpendicular with speed 20: xw = 20 -> not below 20, so the common indicator is 1 for a single axis;
    # the AIP rule uses ">" so 10 kt tailwind exactly is no event
    ends = np.array([90.0, 270.0])
    assert report_common(np.array([20.0]), np.array([0.0]), np.array([False]), ends, 20.0)[0]
    assert not report_common(np.array([19.0]), np.array([0.0]), np.array([False]), ends, 20.0)[0]
    # tailwind on the end of bearing 90: the wind comes from 270 (from behind the aircraft)
    assert not g0.report_indicator_aip(np.array([10.0]), np.array([270.0]), np.array([False]), np.array([90.0]), None, 10.0)[0]
    assert g0.report_indicator_aip(np.array([10.5]), np.array([270.0]), np.array([False]), np.array([90.0]), None, 10.0)[0]


def test_common_indicator_equals_crosswind_on_a_single_axis():
    rng = np.random.default_rng(1)
    g = rng.uniform(0, 45, 400)
    d = rng.integers(0, 36, 400) * 10.0
    ends = np.array([60.0, 240.0])  # one axis, both directions
    ev = report_common(g, d, np.zeros(400, bool), ends, 20.0)
    xw = np.abs(g * np.sin(np.radians(d - 60.0)))
    xw = np.where(xw < 1e-12, 0.0, xw)
    assert (ev == (xw >= 20.0)).all()


def test_the_same_end_must_meet_both_limits():
    # two crossing axes: a wind that is a small crosswind on one axis but a large tailwind there, and the reverse
    # on the other axis -> no single end has xw < 20 and tw < 10
    ends = np.array([0.0, 90.0])  # runway ends heading north and east
    g, d = np.array([25.0]), np.array([45.0])  # from the NE: tw on neither?  headwind on both -> tw = 0, xw = 17.7
    assert not report_common(g, d, np.array([False]), ends, 20.0)[0]
    g, d = np.array([25.0]), np.array([225.0])  # from the SW: tailwind 17.7 on both ends, xw 17.7
    assert report_common(g, d, np.array([False]), ends, 20.0)[0]


# --------------------------------------------------------------------------- observed label of plan 4.2
def test_window_needs_four_reports_and_is_open_at_the_start():
    t0 = pd.Timestamp("2022-03-01 12:00", tz=UTC)
    times = [t0 - pd.Timedelta(hours=3), t0 - pd.Timedelta(minutes=90), t0 - pd.Timedelta(minutes=60), t0 - pd.Timedelta(minutes=30), t0]
    rep = pd.DataFrame({"valid": pd.DatetimeIndex(times).as_unit("us"), "g": 5.0})
    # the report at t0 - 3 h belongs to the previous window (t - 3 h, t]: only 4 reports remain in (t0 - 3 h, t0]
    ind = np.array([1.0, 0, 0, 0, 0])
    lab = g0.window_labels(rep, ind)
    assert lab.loc[t0, "n_reports"] == 4 and lab.loc[t0, "label"] == 0.0  # the event at t0 - 3 h is outside
    # drop one report: 3 reports -> missing label
    lab3 = g0.window_labels(rep.iloc[1:4], np.array([0.0, 0.0, 1.0]))
    assert np.isnan(lab3.loc[t0, "label"])
    # an event inside the window makes it 1
    ind2 = np.array([0.0, 0, 0, 1.0, 0])
    assert g0.window_labels(rep, ind2).loc[t0, "label"] == 1.0


def test_clean_reports_follows_the_frozen_rules():
    m = pd.DataFrame({
        "valid": pd.DatetimeIndex(["2022-01-01 00:00", "2022-01-01 00:00", "2022-01-01 00:30", "2022-01-01 01:00"], tz=UTC).as_unit("us"),
        "drct": [100.0, 110.0, np.nan, 90.0], "sknt": [5.0, 6.0, 8.0, np.nan], "gust": [np.nan, 12.0, np.nan, np.nan],
        "is_vrb": [False, False, False, False],
    })
    r = g0.clean_reports(m)
    assert len(r) == 2  # duplicate instant keeps the last, the report without a mean wind is dropped
    assert list(r["g"]) == [12.0, 8.0]  # g = max(gust, mean wind)
    assert list(r["vrb"]) == [False, True]  # missing direction = variable


# --------------------------------------------------------------------------- the reserve chain of plan 4.3
def _chain_world(spd, drct, days=240, start="2021-01-01"):
    valid = pd.date_range(pd.Timestamp(start, tz=UTC) + pd.Timedelta(hours=9), periods=days * 8, freq="3h")
    rep = _reports(start, pd.Timestamp(start) + pd.Timedelta(days=days + 3), spd, drct)
    return valid, rep


def test_chain_stops_at_the_first_step_that_meets_the_reserve():
    # LEIB, tailwind limit 5 kt on runway 24 (242.1): wind from 62 deg, 12 kt is a tailwind every report -> AIP step passes
    # (every window has events, so no week or hour without event: the reserve needs 20 hours without one -> add calm spells)
    valid, rep = _chain_world(0.0, 0.0)
    rng = np.random.default_rng(3)
    windy = rng.random(len(rep)) < 0.3
    rep["sknt"] = np.where(windy, 12.0, 2.0)
    rep["drct"] = 62.1
    ev, det = g0.assign_events(airports=("LEIB",), valid=valid, reports_by_airport={"LEIB": rep})
    row = ev.iloc[0]
    assert (row["escalón"], row["evento_efectivo"], row["tipo_aip"]) == ("aip", "aip_leib_cola", "A_cola")
    assert row["horas_con"] >= 20 and row["horas_sin"] >= 20 and row["semanas_con"] >= 10
    assert len(det) == 1


def test_chain_falls_back_to_the_common_indicator_and_then_to_nr():
    valid, rep = _chain_world(2.0, 62.1)  # LEIB, calm: no AIP events and no common events
    rng = np.random.default_rng(4)
    # make the common 20/10 event exist in a few places (crosswind 25 kt), still short of the AIP step (no tailwind)
    hit = rng.random(len(rep)) < 0.08
    rep["sknt"] = np.where(hit, 25.0, 2.0)
    rep["drct"] = np.where(hit, 152.1, 62.1)  # from 152.1: perpendicular to runway 24 -> xw 25 kt, no tailwind
    ev, det = g0.assign_events(airports=("LEIB",), valid=valid, reports_by_airport={"LEIB": rep})
    assert ev.iloc[0]["escalón"] == "20_10" and ev.iloc[0]["evento_efectivo"] == "comun_20_10"
    assert list(det["escalón"]) == ["aip", "20_10"]
    # nothing at all: the chain ends in n/r and reports the last step tried (15/10)
    valid2, rep2 = _chain_world(2.0, 62.1)
    ev2, det2 = g0.assign_events(airports=("LEIB",), valid=valid2, reports_by_airport={"LEIB": rep2})
    assert ev2.iloc[0]["escalón"] == "nr" and ev2.iloc[0]["evento_efectivo"] == "nr"
    assert list(det2["escalón"]) == ["aip", "20_10", "15_10"]


def test_type_b_airports_start_at_the_common_indicator():
    valid, rep = _chain_world(3.0, 280.0)
    rng = np.random.default_rng(5)
    hit = rng.random(len(rep)) < 0.2
    rep["sknt"] = np.where(hit, 30.0, 3.0)
    rep["drct"] = np.where(hit, 190.0, 280.0)  # LEAL runway 10/28 (100/280): from 190 = perpendicular
    ev, det = g0.assign_events(airports=("LEAL",), valid=valid, reports_by_airport={"LEAL": rep})
    assert ev.iloc[0]["tipo_aip"] == "B" and ev.iloc[0]["escalón"] == "20_10"
    assert list(det["escalón"]) == ["20_10"]


def test_lebl_day_event_only_counts_the_local_day_window():
    valid, rep = _chain_world(3.0, 65.0, days=120)
    hour = rep["valid"].dt.tz_convert("Europe/Madrid").dt.hour
    strong = (np.arange(len(rep)) % 7 == 0)
    rep["sknt"] = np.where(strong, 15.0, 3.0)
    rep["drct"] = np.where(strong, 65.6, 245.6)  # from 65.6 onto bearing 245.6: a 15 kt tailwind on 24L/24R
    ends = g0.runway_ends("LEBL")
    assert not ends.set_index("designator").loc["20", "usable"]
    step = g0.chain_steps("LEBL")[0]
    lab = g0.event_label_series("LEBL", "aip", g0.clean_reports(rep), step[2], valid)
    h = valid.tz_convert("Europe/Madrid").hour
    assert lab[(h < 7) | (h >= 23)].isna().all() and lab[(h >= 7) & (h < 23)].notna().any()
    assert hour.between(0, 23).all()


def test_reports_from_the_test_period_are_refused():
    valid, rep = _chain_world(3.0, 280.0, days=30, start="2024-12-20")
    with pytest.raises(cu.CustodyError):
        g0.assign_events(airports=("LEAL",), valid=valid, reports_by_airport={"LEAL": rep})


def test_the_plan_bearings_agree_with_the_json_and_a_difference_stops_the_audit():
    assert max(g0.check_plan_bearings().values()) <= g0.BEARING_TOL_DEG
    rw = json.loads(g0.RUNWAYS_JSON.read_text())
    for e in rw["airports"]["LEIB"]["ad_2_12"]["ends"]:
        if e["designator"] == "24":
            e["true_bearing_deg"] = 243.0
    with pytest.raises(ValueError):
        g0.check_plan_bearings(rw)


def test_only_lebl_20_is_unusable_for_landing():
    rw = json.loads(g0.RUNWAYS_JSON.read_text())
    blocked = {(a, r.designator) for a in rw["airports"] for r in g0.runway_ends(a, rw).itertuples() if not r.usable}
    assert blocked == {("LEBL", "20")}


def test_event_counts_blocks_of_seven_days():
    idx = pd.date_range("2021-01-04", periods=14, freq="D", tz=UTC)  # two blocks of 7 days anchored at 2020-10-01 (Thursday)
    lab = pd.Series([0.0] * 14, index=idx)
    lab.iloc[0] = 1.0
    c = g0.event_counts(lab)
    assert c["horas_con"] == 1 and c["horas_sin"] == 13
    assert c["semanas_con"] == 1 and c["semanas_sin"] >= 1
    assert not g0.passes_reserve(c)


# --------------------------------------------------------------------------- E3: the coast
def test_bearing_to_the_sea_on_a_synthetic_coast():
    coast = [np.array([[-10.0, 36.0], [10.0, 36.0]])]  # a parallel to the south of the point
    brg, dist = g0.sea_bearing_deg(37.0, 0.0, coast)
    assert abs(brg - 180.0) < 0.5 and abs(dist - 111.2) < 1.0
    brg, dist = g0.sea_bearing_deg(36.5, 5.0, [np.array([[5.5, 30.0], [5.5, 45.0]])])  # a meridian to the east
    assert abs(brg - 90.0) < 0.5 and abs(dist - 0.5 * 111.195 * np.cos(np.radians(36.5))) < 1.0
    assert abs(g0.initial_bearing(0, 0, 1, 0)) < 1e-9 and abs(g0.initial_bearing(0, 0, 0, 1) - 90) < 1e-9


def test_aip_reference_point_parsing():
    assert g0._dms_to_deg("411749N") == pytest.approx(41 + 17 / 60 + 49 / 3600)
    assert g0._dms_to_deg("0055356W") == pytest.approx(-(5 + 53 / 60 + 56 / 3600))
    lat, lon = g0.aip_arp("LEBL")
    assert lat == pytest.approx(41.2969, abs=1e-3) and lon == pytest.approx(2.0783, abs=1e-3)


@pytest.mark.data
def test_site_descriptors_cover_the_17_airports_with_the_plan_defaults():
    if not g0.NE_COASTLINE.is_file():
        pytest.skip("coastline file not downloaded")
    e3 = g0.build_site_descriptors()
    assert len(e3) == 17 and set(e3["tipo"]) == {"cuenca", "costa", "isla_relieve"}
    assert (e3.loc[e3["tipo"] == "cuenca", "rumbo_mar_deg"] == "").all()
    assert (e3.loc[e3["tipo"] != "cuenca", "rumbo_mar_deg"].astype(int) % 10 == 0).all()
    assert not e3["método"].str.contains("REVISAR").any()


# --------------------------------------------------------------------------- E5: AIP literals
def test_lvp_literal_is_checked_against_the_page():
    page = "<html><body><h3>LOW VISIBILITY PROCEDURES (LVP)</h3><p>RVR is&nbsp;550 m or below, or</p><table><tr><td>24R</td><td>600 m or below</td></tr></table></body></html>"
    assert g0.literal_in_page("LOW VISIBILITY PROCEDURES (LVP) || RVR is 550 m or below, or || 24R | 600 m or below", page)
    assert not g0.literal_in_page("RVR is 450 m or below", page)


@pytest.mark.data
def test_the_saved_aip_pages_contain_every_literal():
    if not g0.AIP_PAGE_DIR.is_dir():
        pytest.skip("saved AIP pages not available")
    e5 = g0.build_aip_lvp()
    assert set(e5["icao"]) == set(g0.LVP_CRITERIA) and set(e5["icao"]).isdisjoint(g0.LVP_ABSENT)
    assert (e5["fecha_de_acceso"] == g0.ACCESS_DATE).all()


# --------------------------------------------------------------------------- E7
def test_fit_inventory_matches_sections_6_1_and_7_3():
    inv = g0.build_fit_inventory()
    tot = g0.inventory_totals(inv)
    assert tot["viento"] == (159, 267) and tot["viento_final"] == (0, 10)
    assert tot["niebla"] == (159, 531) and tot["niebla_final"] == (0, 20)
    cands = [c for c in inv["candidato"] if "[" not in c]
    assert len(cands) == 24 and len(set(cands)) == 24
    row = inv.set_index("candidato")
    assert row.loc["I4", "evaluaciones"] == 6 and row.loc["I4", "entrenamientos"] == 30
    for c in ("I1", "I2", "U1", "U2", "U3", "E1"):
        assert row.loc[c, "evaluaciones"] == 12
    for c in ("I3", "E2"):
        assert row.loc[c, "evaluaciones"] == 24
    assert row.loc["V6", "semillas"] == 5 and row.loc["N6", "entrenamientos"] == 135
    assert "I5" not in row.index


# --------------------------------------------------------------------------- E2: references and rules
def test_code_references_resolve_to_the_line_and_free_text_is_refused():
    ref = gf.code_ref("awr.fog", "ensemble_night_features", 'm["inv850"] =')
    assert gf.check_transformation(ref) and ref.startswith("awr.fog.ensemble_night_features@L")
    assert gf.check_transformation("plan-v4 §7.1 V3 gefs_lw")
    assert not gf.check_transformation("se calcula la media de los miembros")
    assert not gf.check_transformation("awr.fog.ensemble_night_features@L1")  # a line outside the function
    with pytest.raises(KeyError):
        gf.code_ref("awr.fog", "ensemble_night_features", "no_such_token_here")


def test_the_matrix_has_every_obligatory_row_and_valid_transformations(tmp_path):
    rows = gf.build_rows()
    keys = [(r.arm, r.col) for r in rows]
    assert len(keys) == len(set(keys))
    for r in rows:
        assert gf.check_transformation(r.transform), (r.arm, r.col, r.transform)
        assert r.src and r.window and r.field_text
    have = {a: {c for (b, c) in keys if b == a} for a in {k[0] for k in keys}}
    # CAL, CORE and the full IFS / GEFS predictors of phase 3 with the observations of X-I4-hgb
    for arm in ("A0_niebla_L1", "N1"):
        assert set(gf.CAL_COLS) <= have[arm] and {"ifs_rhmax", "gefs_ceil300", "tcc_dusk", "wspd"} <= have[arm]
    x = have["A0_sens_niebla_X-I4-hgb"]
    assert set(gf.OBS_COLS) <= x and {"ifs_cool", "ifs_xover", "gefs_lwdef", "gefs_pw", "gefs_mslp", "gefs_l0g"} <= x
    assert "ifs_tcc_dusk" not in x and "ifs_tcc_night" not in x  # IFS_UNUSED
    # candidates of sections 7.1 and 7.2: every column of the tables
    assert {"ifs_f", "gefs_f", "xw_mean", "xw_sd", "tw_mean", "tw_sd", "lead_h"} <= have["V1"]
    assert sum(c.startswith("sec") for c in have["V2"]) == 24
    assert {"ifs_inv850", "gefs_tcc", "gefs_lw"} <= have["V3"] and "gefs_lw" not in have["V2"]
    assert {"obs_spd", "obs_xw", "obs_tw", "obs_spd_x", "obs_xw_x", "obs_tw_x", "obs_missing"} <= have["V4"]
    assert {"onshore", "ifs_tddmin", "gefs_tddmin", "onshore_x_tddmin"} <= have["N3"]
    assert {"rain24", "rain24_x_cloud", "rain_missing"} <= have["N4"]
    assert {"tipo_costa", "tipo_isla_relieve"} <= have["N6"]
    # the eight indices of U1 (mean and sd), the neighbourhood of U2, the member fields of I1 and I4
    assert {f"{i}_{s}" for i in g0_indices() for s in ("mean", "sd")} <= have["U1"]
    assert {"ens_lnG_mean_nb_max", "ens_f_G_nb_mean"} <= have["U2"]
    assert {"p_miembro_mean", "p_miembro_sd", "f_3x3_umbral"} <= have["I1"]
    assert sum(1 for c in have["I4"] if c.rsplit("_", 1)[-1] in ("nivel", "sup", "inf")) == 12
    assert {"C_viento", "P_viento", "C_niebla", "P_niebla"} <= set(have)


def g0_indices():
    from awr.turbulence import G_INDICES

    return G_INDICES


def _fake_world(tmp_path: Path, airports, gust_gap=None):
    """A data dir with ``ens/ifs`` and ``ens/gefs`` months of the given airports and a matching allow-list."""
    d = tmp_path / "data"
    files = {}
    for a in airports:
        for model in ("ifs", "gefs"):
            for mo in ("2021-03", "2021-04"):
                days = pd.date_range(f"{mo}-01", periods=28, freq="D", tz=UTC)
                df = pd.DataFrame({"site": a, "init_time": np.repeat(days, 2), "lead_h": 9, "member": np.tile([0, 1], len(days))})
                df["valid_time"] = df["init_time"] + pd.Timedelta(hours=9)
                df["u10"], df["v10"], df["gust"] = 1.0, 2.0, 3.0
                if gust_gap and a == gust_gap[0] and model == "ifs":
                    df.loc[(df["init_time"] >= gust_gap[1]) & (df["init_time"] <= gust_gap[2]), "gust"] = np.nan
                p = d / "ens" / model / a / f"{mo}.parquet"
                p.parent.mkdir(parents=True, exist_ok=True)
                df.to_parquet(p)
                files[f"ens/{model}/{a}/{mo}.parquet"] = {"sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
    al = tmp_path / "allow.json"
    al.write_text(json.dumps({"files": files}))
    return d, al


def test_ensemble_rows_are_checked_only_when_every_airport_has_its_files(tmp_path):
    d, al = _fake_world(tmp_path, ["LEMD", "LEMG"])
    cov = gf.Coverage(cu.DevReader(al, d), d)
    c = cov.ens("ens", "ifs", ("u10", "v10", "gust"), g0.WIND_AIRPORTS)
    assert not c.ok and gf.PENDING in c.nota and "LEBL" in c.nota  # the ten airports' files are not there
    assert c.desde == "2021-03-01" and c.hasta == "2021-04-28"  # measured on the reference airports
    d2, al2 = _fake_world(tmp_path / "w2", list(g0.WIND_AIRPORTS), gust_gap=("LEBL", pd.Timestamp("2021-03-10", tz=UTC), pd.Timestamp("2021-03-14", tz=UTC)))
    cov2 = gf.Coverage(cu.DevReader(al2, d2), d2)
    c2 = cov2.ens("ens", "ifs", ("u10", "v10", "gust"), g0.WIND_AIRPORTS)
    assert c2.ok and not c2.nota
    assert "2021-03-10..2021-03-14 (5 d)" in c2.huecos  # a gap of one airport is reported
    absent = cov2.ens("ens", "ifs", ("u10", "no_such_field"), g0.WIND_AIRPORTS)
    assert not absent.ok and "no_such_field" in absent.nota


def test_gap_text():
    days = pd.DatetimeIndex(pd.to_datetime(["2021-01-03", "2021-01-04", "2021-02-01"]))
    assert gf.describe_gaps(days) == "2021-01-03..2021-01-04 (2 d); 2021-02-01..2021-02-01 (1 d)"
    assert gf.describe_gaps(pd.DatetimeIndex([])) == "ninguno"


def test_dev_reader_cannot_open_anything_outside_the_allowlist(tmp_path):
    d, al = _fake_world(tmp_path, ["LEMD"])
    r = cu.DevReader(al, d)
    other = d / "ens" / "ifs" / "LEMD" / "2021-05.parquet"
    pd.DataFrame({"a": [1]}).to_parquet(other)
    with pytest.raises(cu.CustodyError):
        r.read_parquet(other)


# --------------------------------------------------------------------------- E1
def test_download_status_rules(tmp_path):
    d = tmp_path / "data"
    (d / "metar").mkdir(parents=True)
    inplace = d / "ens" / "ifs" / "LEBL" / "2020-10.parquet"
    inplace.parent.mkdir(parents=True)
    inplace.write_bytes(b"abc")
    sha = hashlib.sha256(b"abc").hexdigest()
    # a moved METAR file: in the custody manifest with its original digest and present in the custody folder
    cust = cu.custody_dir(d) / "metar" / "LEPA.parquet"
    cust.parent.mkdir(parents=True)
    cust.write_bytes(b"x")
    man = tmp_path / "custody.json"
    man.write_text(json.dumps({"entries": {"metar/LEPA.parquet": {"original": {"path": "metar/LEPA.parquet", "sha256": "ff" * 32}}}, "exceptions": {}}))
    al = tmp_path / "allow.json"
    al.write_text(json.dumps({"files": {"ens/ifs/LEBL/2020-10.parquet": {"sha256": sha}}}))
    st = gf.build_download_status(d, man, al).set_index("ruta")
    assert list(st.columns) == gf.E1_COLUMNS[1:]
    assert st.loc["metar/LEPA.parquet", ["presente", "sha256_coincide"]].tolist() == ["sí", "sí"]  # hash from original.sha256
    assert st.loc["metar/LEBL.parquet", ["presente", "sha256_coincide"]].tolist() == ["no", "no"]
    # in place but no recorded digest to compare with (no spain manifest yet): present, not matching
    assert st.loc["ens/ifs/LEBL/2020-10.parquet", ["presente", "sha256_coincide"]].tolist() == ["sí", "no"]
    # with the manifest of the download: a matching digest closes the row, a different one does not
    (d / "spain_airports_manifest.json").write_text(json.dumps({"files": [{"path": "ens/ifs/LEBL/2020-10.parquet", "sha256": sha}]}))
    assert gf.build_download_status(d, man, al).set_index("ruta").loc["ens/ifs/LEBL/2020-10.parquet", "sha256_coincide"] == "sí"
    (d / "spain_airports_manifest.json").write_text(json.dumps({"files": [{"path": "ens/ifs/LEBL/2020-10.parquet", "sha256": "00" * 32}]}))
    assert gf.build_download_status(d, man, al).set_index("ruta").loc["ens/ifs/LEBL/2020-10.parquet", "sha256_coincide"] == "no"


def test_expected_files_are_ifs_and_gefs_months_of_the_ten_airports():
    e = pd.DataFrame(gf.expected_files())
    assert len(e[e["clase"] == "ens"]) == 10 * 2 * 74 and len(e[e["clase"] == "ens_fog"]) == 10 * 2 * 74
    assert set(e["modelo"]) == {"", "ifs", "gefs"}
    assert (e["clase"] == "pistas").sum() == 10 and (e["clase"] == "metar").sum() == 11


# --------------------------------------------------------------------------- real development files
@pytest.mark.data
def test_the_calendar_of_cases_is_before_2025_and_has_the_ifs_gap():
    if not cu.ALLOWLIST_PATH.is_file():
        pytest.skip("no allow-list")
    r = cu.DevReader()
    v = g0.paired_wind_valid_times(r)
    assert v.max() < g0.LEARN_END and v.min() >= pd.Timestamp("2020-10-15", tz=UTC)
    # runs of 2024-04-01..2024-11-12 do not exist (no IFS gust); the last run before the gap reaches valid times to 2024-04-03 00 UTC
    gap = (v >= pd.Timestamp("2024-04-03 03:00", tz=UTC)) & (v < pd.Timestamp("2024-11-13 09:00", tz=UTC))
    assert not gap.any()
    assert pd.Timestamp("2024-04-03 00:00", tz=UTC) in v and pd.Timestamp("2024-11-13 09:00", tz=UTC) in v


@pytest.mark.data
def test_event_assignment_on_the_real_learning_set_uses_ten_airports_and_the_chain():
    if not cu.ALLOWLIST_PATH.is_file():
        pytest.skip("no allow-list")
    ev, det = g0.assign_events(cu.DevReader())
    assert list(ev["icao"]) == list(g0.WIND_AIRPORTS) and ev["escalón"].isin(["aip", "20_10", "15_10", "nr"]).all()
    assert set(ev.loc[ev["icao"].isin(["LEBL", "LEPA", "LEIB"]), "tipo_aip"]) <= {"A", "A_cola"}
    assert (ev.loc[ev["escalón"] != "nr", "horas_con"] >= 20).all()
