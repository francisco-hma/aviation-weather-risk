"""Offline tests for phase 6 step 2 (awr.sources.iagos and scripts/phase6_iagos.py).

Synthetic NetCDF4/HDF5 files are built in memory (io.BytesIO); no tmp_path, no network, single thread."""

import io
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr.sources import iagos as I

h5py = pytest.importorskip("h5py")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

T0 = pd.Timestamp("2024-03-01 23:00", tz="UTC")


def _track(n=2700, lat0=37.0, lon0=-8.0, dlon=0.0102, p=250.0, dt=4.0):
    """Eastbound straight track at ~250 m/s (0.0102 deg lon per 4 s at 37 N is ~0.9 km)."""
    t = T0 + pd.to_timedelta(np.arange(n) * dt, unit="s")
    return pd.DataFrame(
        {
            "time": t,
            "lat": np.full(n, lat0),
            "lon": lon0 + dlon * np.arange(n),
            "p_hpa": np.full(n, p),
            "rhi_ok": np.ones(n, bool),
        }
    )


def _nc(n=6, rhi=None, rhi_valid=None, rhi_proc=None, p_valid=None, lon=None):
    """In-memory file with the variable layout of an IAGOS L2 time series (flags as in the real files)."""
    b = io.BytesIO()
    with h5py.File(b, "w") as f:
        f.attrs["flight_name"] = np.array([b"2024030123000016"])
        f.attrs["program"] = np.array([b"IAGOS-CORE"])
        tv = f.create_dataset("UTC_time", data=np.arange(n) * 4.0 + 82800.0)
        tv.attrs["units"] = np.array([b"seconds since 2024-03-01 00:00:00 UTC"])
        f.create_dataset("lat", data=np.full(n, 40.0))
        f.create_dataset("lon", data=np.asarray(lon if lon is not None else np.full(n, 357.0), float))
        f.create_dataset("air_press_AC", data=np.full(n, 25000.0))
        f.create_dataset(
            "air_press_AC_validity_flag",
            data=np.asarray(p_valid if p_valid is not None else np.zeros(n), "int32"),
        )
        f.create_dataset("RHI_P1", data=np.asarray(rhi if rhi is not None else np.full(n, 0.8), float))
        f.create_dataset("RHI_P1_error", data=np.full(n, 0.05))
        f.create_dataset(
            "RHI_P1_validity_flag",
            data=np.asarray(rhi_valid if rhi_valid is not None else np.zeros(n), "int32"),
        )
        f.create_dataset(
            "RHI_P1_process_flag",
            data=np.asarray(rhi_proc if rhi_proc is not None else np.full(n, 2), "int32"),
        )
        f.create_dataset("air_temp_P1", data=np.full(n, 220.0))
        f.create_dataset("air_temp_P1_validity_flag", data=np.zeros(n, "int32"))
    b.seek(0)
    return b


# ------------------------------------------------------------------------------------------- reader
def test_read_flight_flags_fill_and_blind_mode():
    rhi = [0.9, 1.1, -9999.0, 1.2, 1.3, 0.7]
    valid = [0, 0, 7, 3, 0, 2]  # good, good, missing, erroneous, good, limited
    proc = [2, 2, 2, 2, 1, 2]  # the 5th is only preliminary
    df, attrs = I.read_flight(
        _nc(rhi=rhi, rhi_valid=valid, rhi_proc=proc, p_valid=[0, 0, 0, 0, 0, 3]), humidity=True
    )
    assert attrs["flight_name"] == "2024030123000016"
    assert df["time"].iloc[0] == pd.Timestamp("2024-03-01 23:00", tz="UTC")
    assert df["lon"].iloc[0] == pytest.approx(-3.0)  # 357 E wrapped to -3
    np.testing.assert_allclose(df["rhi"], [0.9, 1.1, np.nan, np.nan, np.nan, np.nan])
    assert df["rhi_ok"].tolist() == [True, True, False, False, False, False]
    assert np.isnan(df["p_hpa"].iloc[5]) and df["p_hpa"].iloc[0] == pytest.approx(250.0)
    blind, _ = I.read_flight(_nc(rhi=rhi, rhi_valid=valid, rhi_proc=proc), humidity=False)
    assert "rhi" not in blind and "rhi_err" not in blind  # the inventory never sees humidity values
    assert blind["rhi_ok"].tolist() == df["rhi_ok"].tolist()


def test_time_units_are_parsed_not_assumed():
    with pytest.raises(ValueError):
        I._time_origin("hours since 2024-03-01")


# ----------------------------------------------------------------------------------------- geometry
def test_area_priority_and_distance():
    a = I.area_of([44.0, 35.5, 30.0, 50.0, 60.0], [-3.0, -6.0, -15.0, 5.0, 0.0])
    assert a.tolist() == ["iberia", "iberia", "canaries", "france", ""]
    assert I.step_km([40.0, 41.0], [0.0, 0.0])[0] == pytest.approx(111.19, abs=0.05)


def test_grid_cell_matches_upper_points():
    from awr.upper.points import nearest_cell

    lat, lon = np.array([40.47, 28.3, 43.9]), np.array([-3.56, -16.4, 3.9])
    il, io = I.grid_cell(lat, lon)
    jl, jo = nearest_cell(lat, lon)
    assert il.tolist() == jl.tolist() and io.tolist() == jo.tolist()


# ----------------------------------------------------------------------------------------- segments
def test_segments_length_window_and_cells():
    df = _track()
    vt = [pd.Timestamp("2024-03-02 00:00", tz="UTC")]
    seg, seg_of = I.cut_segments(df, vt, flight="f")
    assert len(seg) > 10
    assert seg["length_km"].between(I.MIN_SEG_KM, I.SEG_KM + 2).all()
    assert (seg["valid_time"] == vt[0]).all() and (seg["level_hpa"] == 250).all() and seg["in_window"].all()
    kept = df["time"][seg_of >= 0]
    assert ((kept - vt[0]).abs() <= pd.Timedelta(hours=1.5)).all()
    assert (seg["area"] == "iberia").all() and seg["lon_mid"].max() <= 4.0  # leaves the box at 4 E
    il, io = I.grid_cell(seg["lat_mid"], seg["lon_mid"])
    assert (seg["ilat"].to_numpy() == il).all() and (seg["ilon"].to_numpy() == io).all()
    assert seg["labelled"].all()


def test_segments_break_on_level_gap_and_window():
    df = _track(n=400)
    df.loc[200:, "p_hpa"] = 300.0  # level change after 200 samples
    vt = [pd.Timestamp("2024-03-01 23:30", tz="UTC")]
    seg, _ = I.cut_segments(df, vt)
    assert set(seg["level_hpa"]) == {250, 300}
    assert not ((seg["t_start"] < df["time"][200]) & (seg["t_end"] >= df["time"][200])).any()
    df2 = _track(n=400)
    df2 = df2.drop(index=range(100, 120)).reset_index(drop=True)  # 84 s gap
    seg2, _ = I.cut_segments(df2, vt)
    gap_t = df2["time"][100]
    assert not ((seg2["t_start"] < gap_t) & (seg2["t_end"] >= gap_t)).any()
    df3 = _track(n=400, p=330.0)  # inside 150-350 but outside 300 +- 25
    seg3, _ = I.cut_segments(df3, vt)
    assert (seg3["level_hpa"] == 300).all() and not seg3["in_window"].any()
    seg4, _ = I.cut_segments(_track(n=400, p=360.0), vt)
    assert seg4.empty
    seg5, _ = I.cut_segments(_track(n=400), [pd.Timestamp("2024-03-02 12:00", tz="UTC")])
    assert seg5.empty  # outside +- 1.5 h


def test_labelled_needs_good_humidity_flags():
    df = _track(n=400)
    df["rhi_ok"] = np.arange(len(df)) % 3 == 0  # one third good
    seg, _ = I.cut_segments(df, [pd.Timestamp("2024-03-01 23:30", tz="UTC")])
    assert len(seg) and not seg["labelled"].any()


def test_segment_humidity_any_and_mean():
    df = pd.DataFrame({"rhi": [0.8, 0.9, 1.02, np.nan, 0.95, 0.96], "rhi_err": 0.05, "t_k": 220.0})
    seg_of = np.array([0, 0, 0, 0, 1, -1])
    h = I.segment_humidity(df, seg_of).set_index("seg")
    assert h.loc[0, "any_ge100"] == 1.0 and h.loc[0, "mean_ge100"] == 0.0
    assert h.loc[0, "rhi_mean"] == pytest.approx((0.8 + 0.9 + 1.02) / 3)
    assert h.loc[0, "f_ge100"] == pytest.approx(1 / 3)
    assert h.loc[1, "any_ge095"] == 1.0 and h.loc[1, "any_ge100"] == 0.0
    assert len(h) == 2  # the sample outside every segment is ignored


# ------------------------------------------------------------------------------------------- runner
def test_runner_refuses_to_open_without_matching_freeze():
    import phase6_iagos as R

    with pytest.raises(SystemExit):
        R.check_addendum_freeze(freeze={"addendum_sha256": "0" * 64})


def test_step1_freeze_hash_is_the_opened_one():
    import phase6_iagos as R

    fz = R.step1_frozen()
    opened = json.loads((R.STEP1 / "test_opened.json").read_text())
    assert fz["sha256"] == opened[-1]["frozen_sha256"]


def test_climatology_iagos_walk_forward_uses_only_earlier_years():
    import phase6_iagos as R

    past = pd.DataFrame(
        {
            "valid_time": pd.to_datetime(["2022-01-10", "2022-01-20", "2023-01-05"], utc=True),
            "level_hpa": 250,
            "y": [1.0, 0.0, 1.0],
        }
    )
    cases = pd.DataFrame(
        {
            "init_time": pd.to_datetime(["2023-01-15", "2024-01-15", "2022-06-01"], utc=True),
            "valid_time": pd.to_datetime(["2023-01-16", "2024-01-16", "2022-06-02"], utc=True),
            "level_hpa": 250,
        }
    )
    c = R.climatology_iagos(past, cases, "y", min_n=1)
    assert c[0] == pytest.approx(0.5) and c[1] == pytest.approx(2 / 3) and np.isnan(c[2])


def test_ladder_rows_never_cross_the_split():
    """Issue-year assignment as in step 1: a label valid on 1 January of the next year is unusable."""
    import phase6_iagos as R

    s = pd.DataFrame(
        {
            "valid_time": pd.to_datetime(
                [
                    "2022-12-31 12:00",
                    "2023-01-01 00:00",
                    "2023-12-31 12:00",
                    "2024-01-01 00:00",
                    "2024-01-02 00:00",
                ],
                utc=True,
            )
        }
    )
    s["init_time"] = s["valid_time"].dt.floor("D") - pd.Timedelta(days=1)
    m = R.split_masks(s, val_year=2023, test_year=2024)
    assert m["train"].tolist() == [True, False, False, False, False]
    assert m["val"].tolist() == [False, False, True, False, False]
    assert m["test"].tolist() == [False, False, False, False, True]
    assert m["fit_final"].tolist() == [True, True, True, False, False]  # every label before the test


def test_compact_tables_keep_flags_and_rebuild_the_reader_frame():
    n = 8
    b = _nc(
        n=n,
        rhi=[0.9, 1.1, 0.8, 1.2, 0.7, 0.6, 0.5, 0.95],
        rhi_valid=[0, 0, 3, 0, 0, 0, 2, 0],
        rhi_proc=[2, 2, 2, 1, 2, 2, 2, 2],
        lon=[357.0] * 6 + [30.0, 357.0],  # sample 6 is outside every area
    )
    with h5py.File(b, "a") as f:  # two profile samples at 500 hPa, the rest at cruise
        p = f["air_press_AC"][()]
        p[4:6] = 50000.0
        f["air_press_AC"][...] = p
        f.attrs["index_ascent"] = np.array([b"2 2024-03-01T23:00:08Z"])
        f.attrs["index_descent"] = np.array([b"5 2024-03-01T23:00:20Z"])
    b.seek(0)
    cr, pr, meta = I.compact_flight(b)
    assert meta["n_cruise_box"] == 5 and meta["n_profile_box"] == 2 and meta["cloud_vars"] == ""
    assert len(cr) == 5 and len(pr) == 2
    assert cr["rhi_flag"].tolist() == [0, 0, 3, 0, 0] and cr["rhi_proc"].tolist() == [2, 2, 2, 1, 2]
    assert pr["phase"].tolist() == ["cruise", "descent"]  # index_ascent 2, index_descent 5
    assert cr["bcp"].isna().all() and (cr["bcp_flag"] == 7).all()
    b.seek(0)
    raw, _ = I.read_flight(b, humidity=True)
    keep = raw["lon"].between(-18.5, 10.0) & raw["p_hpa"].between(I.P_MIN, I.P_MAX)
    rebuilt = I.frame_from_table(cr, humidity=True)
    np.testing.assert_allclose(rebuilt["rhi"], raw.loc[keep, "rhi"], equal_nan=True)
    assert rebuilt["rhi_ok"].tolist() == raw.loc[keep, "rhi_ok"].tolist()
    blind = I.frame_from_table(cr.drop(columns=["rhi", "rhi_err"]), humidity=False)  # flags suffice
    assert "rhi" not in blind


def test_expected_event_days_is_blind_and_per_day():
    import phase6_iagos as R

    s = pd.DataFrame(
        {
            "valid_time": pd.to_datetime(["2024-01-02", "2024-01-02", "2024-01-02", "2024-01-05"], utc=True),
            "level_hpa": [250, 250, 200, 300],
        }
    )
    rates = {300: 0.25, 250: 0.2, 200: 0.1}
    e = R.expected_event_days(s, rates)
    assert e == pytest.approx((1 - 0.8 * 0.9) + 0.25)  # duplicates of a level on a day count once
    assert "rhi" not in s  # needs positions and levels only


def test_check_layout_catches_clipping_and_overlap():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import phase6_iagos as R

    fig, ax = plt.subplots(figsize=(3, 2))
    ax.set_title("fine")
    fig.tight_layout()
    R.check_layout(fig)
    ax.text(5.0, 0.5, "outside", transform=ax.transAxes)
    with pytest.raises(AssertionError):
        R.check_layout(fig)
    plt.close(fig)
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.text(0.5, 0.5, "one label", transform=ax.transAxes)
    ax.text(0.52, 0.5, "another label", transform=ax.transAxes)
    with pytest.raises(AssertionError):
        R.check_layout(fig)
    plt.close(fig)


def test_observation_columns_never_share_a_name_with_a_forecast_predictor():
    """First opening: IAGOS 'rhi_mean' collided with the GEFS 'rhi_mean' predictor of L1 (leakage)."""
    import phase6_iagos as R

    from awr import contrails as C

    feats = set(C.FEATURE_SETS["base+neighbours"]) | set(C.DL_COLS)
    assert not feats & set(R.OBS_RENAME.values())
    df = pd.DataFrame({"rhi": [0.9, 1.1], "rhi_err": 0.05, "t_k": 220.0})
    h = I.segment_humidity(df, np.array([0, 0])).rename(columns=R.OBS_RENAME)
    assert not feats & set(h.columns)


def test_leakage_check_catches_a_model_reading_the_observation():
    import phase6_iagos as R

    from awr.postprocess.logistic import Logistic

    rng = np.random.default_rng(0)
    seg = pd.DataFrame({"x": rng.normal(size=60), "obs_rhi_mean": rng.normal(size=60), "issue_year": 2024})
    y = (seg["obs_rhi_mean"] > 0).astype(float)
    good = Logistic(l2=0.01).fit(seg[["x"]], y)
    seg["L1"] = good.predict_proba(seg[["x"]])
    assert R.leakage_check(seg, {2024: (good, 0.01)})["obs_in_predictors"].iloc[0] == 0
    bad = Logistic(l2=0.01).fit(seg[["x", "obs_rhi_mean"]], y)
    seg["L1"] = bad.predict_proba(seg[["x", "obs_rhi_mean"]])
    with pytest.raises(SystemExit):
        R.leakage_check(seg, {2024: (bad, 0.01)})


def test_ladder_gate_counts_a_segment_once_and_needs_gefs():
    import phase6_iagos as R

    vt = pd.Timestamp("2024-03-02 12:00", tz="UTC")
    init = vt - pd.Timedelta(hours=36)
    row = {
        "flight": "F1",
        "valid_time": vt,
        "init_time": init,
        "lead_h": 36,
        "ilat": 80,
        "ilon": 710,
        "level_hpa": 250,
        "t_start": vt,
        "seg": 0,
        "labelled": True,
        "in_window": True,
        "area": "iberia",
    }
    other = dict(row, flight="F2", ilat=81, seg=3, valid_time=vt + pd.Timedelta(days=1))
    other["init_time"] = other["valid_time"] - pd.Timedelta(hours=36)
    inv = pd.DataFrame(
        [dict(row, match="extracted"), dict(row, match="any_00_12", seg=5), dict(other, match="any_00_12")]
    )
    have = pd.DataFrame([{"init_time": init, "lead_h": 36, "ilat": 80, "ilon": 710}])
    g = R.ladder_gate(inv, have).set_index("part")
    assert g.loc["test", "segments"] == 1  # the same segment under both matches counts once; F2 lacks GEFS


# --------------------------------------------------------------------- review 1: integration of `open`
class _Stop(Exception):
    pass


def _inv_rows():
    vt = pd.Timestamp("2024-03-02 12:00", tz="UTC")
    base = {
        "flight": "F1", "valid_time": vt, "init_time": vt - pd.Timedelta(hours=36), "lead_h": 36,
        "ilat": 80, "ilon": 710, "level_hpa": 250, "t_start": vt, "t_end": vt, "seg": 0,
        "labelled": True, "in_window": True, "area": "iberia", "match": "extracted", "cell_stored": True,
    }
    rows = [
        base,
        dict(base, flight="F2", area="france", ilat=82),  # France in the test year: never read
        dict(base, flight="F3", ilat=81),  # no GEFS summaries for this cell: never read
        dict(base, flight="F4", labelled=False),  # not labelled
    ]
    keys = pd.DataFrame(
        [{"init_time": base["init_time"], "lead_h": 36, "ilat": c, "ilon": 710} for c in (80, 82)]
    )
    return pd.DataFrame(rows), keys


def test_label_selection_is_blind_and_drops_france_test_year_and_missing_gefs():
    import phase6_iagos as R

    inv, keys = _inv_rows()
    s = R.label_selection(inv, keys)
    assert s["flight"].tolist() == ["F1"]
    assert not any(c.startswith(("obs_", "any_ge", "mean_ge")) for c in s.columns)


def test_open_runs_the_gate_and_registers_before_reading_any_label(monkeypatch):
    import phase6_iagos as R

    inv, keys = _inv_rows()
    calls = []
    gate = pd.DataFrame([{"part": "test", "passes": True}])
    monkeypatch.setattr(R, "step1_frozen", lambda: {"frozen": {}, "sha256": "s"})
    fz = {"addendum_sha256": "a"}
    monkeypatch.setattr(R, "check_addendum_freeze", lambda: calls.append("freeze") or fz)
    monkeypatch.setattr(R, "load_inventory", lambda: calls.append("inventory") or inv)
    monkeypatch.setattr(R, "gefs_keys", lambda: keys)
    monkeypatch.setattr(R, "ladder_gate", lambda i, k: calls.append("gate") or gate)
    monkeypatch.setattr(R, "read_frozen_gate", lambda: gate.copy())
    monkeypatch.setattr(R, "register_opening", lambda f, n, g: calls.append(("register", len(g))))

    def labels(sel):
        calls.append(("labels", sorted(sel["flight"])))
        raise _Stop

    monkeypatch.setattr(R, "segment_outcomes", labels)
    with pytest.raises(_Stop):
        R.stage_open("test")
    assert calls == ["freeze", "inventory", "gate", ("register", 1), ("labels", ["F1"])]


def test_open_refuses_a_gate_that_differs_from_the_frozen_one(monkeypatch):
    import phase6_iagos as R

    inv, keys = _inv_rows()
    monkeypatch.setattr(R, "step1_frozen", lambda: {"frozen": {}, "sha256": "s"})
    monkeypatch.setattr(R, "check_addendum_freeze", lambda: {"addendum_sha256": "a"})
    monkeypatch.setattr(R, "load_inventory", lambda: inv)
    monkeypatch.setattr(R, "gefs_keys", lambda: keys)
    monkeypatch.setattr(R, "ladder_gate", lambda i, k: pd.DataFrame([{"part": "test", "passes": True}]))
    monkeypatch.setattr(R, "read_frozen_gate", lambda: pd.DataFrame([{"part": "test", "passes": False}]))
    monkeypatch.setattr(R, "register_opening", lambda *a: pytest.fail("registered with a different gate"))
    monkeypatch.setattr(R, "segment_outcomes", lambda s: pytest.fail("labels read"))
    with pytest.raises(SystemExit):
        R.stage_open("test")


def _cruise_buffer(flight="2024030123000016"):
    """A monthly cruise table (written to an in-memory Parquet buffer by the tests): one flight, blind and
    label columns, the label value 9.0 everywhere except where a test overwrites it."""

    tr = _track()
    n = len(tr)
    tab = pd.DataFrame(
        {
            "flight": flight, "time": tr["time"], "lat": tr["lat"], "lon": tr["lon"], "p_hpa": tr["p_hpa"],
            "p_flag": np.int8(0), "rhi_flag": np.int8(0), "rhi_proc": np.int8(2),
            "rhi": np.full(n, 9.0), "rhi_err": 0.05, "t_k": 220.0, "t_k_flag": np.int8(0), "pv": 1.0,
        }
    )
    return tab


def _to_buffer(tab):
    import pyarrow as pa
    import pyarrow.parquet as pq

    s = pa.BufferOutputStream()
    pq.write_table(pa.Table.from_pandas(tab, preserve_index=False), s, row_group_size=500)
    return s.getvalue()


def _selection(tab, keep_segs):
    import phase6_iagos as R

    df = I.frame_from_table(tab, humidity=False)
    init = pd.Timestamp("2024-03-01", tz="UTC")
    s_, seg_of = I.cut_segments(df, [init + pd.Timedelta(hours=24)], flight=tab["flight"].iloc[0])
    g = s_[s_["seg"].isin(keep_segs)].assign(
        match="extracted", in_window=True, area="iberia", cell_stored=True, flight=tab["flight"].iloc[0]
    )
    return g, seg_of, init, R


def test_labels_are_taken_only_for_the_selected_segments_of_a_flight(monkeypatch):
    """Two segments of one flight: one selected, one excluded. The label reader is asked only for the rows
    of the selected segment, and nothing from the excluded one reaches a summary."""
    tab = _cruise_buffer()
    g, seg_of, init, R = _selection(tab, keep_segs=[0])
    assert (seg_of == 1).any()  # the flight has a second, excluded segment
    sel_rows = np.flatnonzero(seg_of == 0)
    tab.loc[sel_rows, "rhi"] = 0.5  # only the selected samples have a plausible label
    buf = _to_buffer(tab)
    asked = []
    real = R.read_month_labels
    monkeypatch.setattr(R, "cruise_months", lambda: [buf])
    monkeypatch.setattr(R, "extracted_inits", lambda: [init])
    monkeypatch.setattr(R, "read_month_labels", lambda f, fl, rows: asked.append(rows) or real(f, fl, rows))
    monkeypatch.setitem(R.DRY, "on", False)
    out, _ = R.segment_outcomes(g)
    assert np.array_equal(np.sort(asked[0]), sel_rows)
    assert out["seg"].tolist() == [0] and out["obs_rhi_max"].iloc[0] == pytest.approx(0.5)


def test_dry_run_reads_no_label_column(monkeypatch):
    tab = _cruise_buffer()
    g, _, init, R = _selection(tab, keep_segs=[0])
    buf = _to_buffer(tab)
    monkeypatch.setattr(R, "cruise_months", lambda: [buf])
    monkeypatch.setattr(R, "extracted_inits", lambda: [init])
    monkeypatch.setattr(R, "read_month_labels", lambda *a: pytest.fail("label columns read in a dry run"))
    monkeypatch.setitem(R.DRY, "on", True)
    out, _ = R.segment_outcomes(g)
    assert out["seg"].tolist() == [0] and out["obs_rhi_max"].iloc[0] < 9.0
    assert not set(R.BLIND_COLS) & set(R.LABEL_COLS)


@pytest.mark.data  # reads segments_inventory.parquet from the local data folder (SCRATCH), absent on CI
def test_freeze_check_requires_every_hash_and_checks_closing_first(monkeypatch):
    import phase6_iagos as R

    real = R.sha256
    fake = {"segments_inventory.parquet": "p" * 64, "ladder_gate.csv": "g" * 64}
    monkeypatch.setattr(R, "sha256", lambda p: fake.get(Path(p).name) or real(p))
    good = {
        "addendum_sha256": real(R.ADDENDUM),
        "code_sha256": R.code_hashes(),
        "step1_frozen_sha256": R.step1_frozen()["sha256"],
        "inventory_sha256": {f: real(R.OUT / f) for f in R.INVENTORY_CSVS},
        "inventory_parquet_sha256": "p" * 64,
        "ladder_gate_sha256": "g" * 64,
    }
    monkeypatch.setattr(R, "opened_runs", lambda: [])
    assert R.check_addendum_freeze(dict(good)) is not None
    for bad, msg in (
        (dict(good, inventory_sha256={}), "must pin exactly"),
        (dict(good, inventory_sha256={"inventory_flights.csv": "1" * 64, "inventory_segments.csv": "1"}),
         "inventory table"),
        (dict(good, inventory_parquet_sha256="2" * 64), "segments_inventory.parquet differs"),
        (dict(good, ladder_gate_sha256="3" * 64), "ladder_gate.csv differs"),  # an altered gate file
        ({k: v for k, v in good.items() if k != "ladder_gate_sha256"}, "does not pin ladder_gate"),
        ({k: v for k, v in good.items() if k != "inventory_parquet_sha256"}, "does not pin segments_inv"),
    ):
        with pytest.raises(SystemExit, match=msg):
            R.check_addendum_freeze(bad)
    monkeypatch.setattr(R, "opened_runs", lambda: [{"kind": "closed"}])
    with pytest.raises(SystemExit, match="closed"):  # first, before any other check
        R.check_addendum_freeze({"addendum_sha256": "x"})
    with pytest.raises(SystemExit, match="closed"):
        R.stage_freeze("note", after_opening="reason")


def test_rescore_checks_the_copy_hash_before_reading(monkeypatch):
    import phase6_iagos as R

    monkeypatch.setattr(R, "sha256", lambda p: "0" * 64)
    monkeypatch.setattr(R.pd, "read_parquet", lambda *a, **k: pytest.fail("copy read before the hash check"))
    with pytest.raises(SystemExit, match="not the opening-3 copy"):
        R.stage_rescore("test")


def test_time_cuts_use_the_last_sample_of_a_segment():
    """A flight shared across the 1 January boundary: its segment whose last sample is in the new year is
    not a training label, and an IAGOS climatology for that year cannot use it."""
    import phase6_iagos as R

    s = pd.DataFrame(
        {
            "flight": ["F", "F"],
            "valid_time": pd.to_datetime(["2022-12-31 22:00", "2022-12-31 23:00"], utc=True),
            "t_end": pd.to_datetime(["2022-12-31 23:10", "2023-01-01 00:20"], utc=True),
            "init_time": pd.to_datetime(["2022-12-30", "2022-12-30"], utc=True),
            "level_hpa": 250,
            "y": [0.0, 1.0],
        }
    )
    m = R.split_masks(s, val_year=2023, test_year=2024)
    assert m["train"].tolist() == [True, False]
    case = pd.DataFrame({"init_time": pd.to_datetime(["2023-03-01"], utc=True),
                         "valid_time": pd.to_datetime(["2023-03-02"], utc=True), "level_hpa": [250]})
    assert R.climatology_iagos(s, case, "y", min_n=1)[0] == pytest.approx(0.0)  # only the first segment


def test_read_l4_keeps_pv_in_pvu():
    b = io.BytesIO()
    with h5py.File(b, "w") as f:
        tv = f.create_dataset("UTC_time", data=np.array([0.0, 4.0]))
        tv.attrs["units"] = np.array([b"seconds since 2024-03-01 00:00:00 UTC"])
        pv = f.create_dataset("PV", data=np.array([2.5, 0.7]))
        pv.attrs["units"] = np.array([b"K m2 kg-1 s-1"])  # the misleading attribute of the real files
        f.create_dataset("press_PV2_0", data=np.array([25000.0, 30000.0]))
    b.seek(0)
    d = I.read_l4(b)
    assert d["pv"].tolist() == pytest.approx([2.5, 0.7]) and d["p_pv2_hpa"].tolist() == [250.0, 300.0]


def test_every_ladder_level_ignores_the_observation_columns():
    """Shuffling every IAGOS-derived column except the label leaves every ladder prediction unchanged."""
    import phase6_iagos as R

    from awr import contrails as C

    rng = np.random.default_rng(0)
    cols = C.FEATURE_SETS["base+neighbours"]

    def frame(n, start, extra):
        vt = pd.Timestamp(start, tz="UTC") + pd.to_timedelta(np.arange(n) * 12, unit="h")
        d = pd.DataFrame(rng.normal(size=(n, len(cols))), columns=cols)
        d["valid_time"], d["init_time"] = vt, vt - pd.Timedelta(hours=36)
        d["level_hpa"] = rng.choice([300, 250, 200], n)
        return d.assign(**extra)

    son = frame(300, "2021-01-01", {"station": C.MADRID})
    son["ISSR"] = (son[cols[0]] + rng.normal(size=len(son)) > 0.5).astype(float)
    iag = pd.concat([frame(n, s_, {"area": "iberia"}) for n, s_ in
                     ((120, "2022-01-01"), (120, "2023-01-01"), (60, "2024-01-01"))], ignore_index=True)
    iag["any_ge100"] = (iag[cols[0]] + rng.normal(size=len(iag)) > 0.5).astype(float)
    obs = ["obs_rhi_mean", "obs_rhi_max", "mean_ge100", "any_ge090", "n_good", "good_frac", "pv_mean"]
    for c in obs:
        iag[c] = iag["any_ge100"] + rng.normal(size=len(iag))
    frozen = {
        "levels": {"L1": {"features": "base+neighbours", "pooling": "madrid"},
                   "L2": {"features": "base+neighbours", "pooling": "madrid"},
                   "L3": {"features": "base+neighbours", "pooling": "all5"}},
        "grids": {"L1/DL l2": [0.01], "L2": {"max_depth": [2], "max_iter": [20]},
                  "L3": {"hidden": [4], "wd": [0.01]},
                  "L3 fixed": {"emb": 2, "n_seeds": 1, "lr": 0.01, "max_epochs": 20, "patience": 5}},
    }
    a = R.ladder(son, iag, frozen)[0]
    sh = iag.copy()
    for c in obs:
        sh[c] = rng.permutation(sh[c].to_numpy())
    b = R.ladder(son, sh, frozen)[0]
    for lv in R.LADDER:
        assert np.allclose(a[lv].to_numpy(float), b[lv].to_numpy(float), equal_nan=True), lv
