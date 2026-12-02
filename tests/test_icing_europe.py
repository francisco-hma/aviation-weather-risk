"""Tests of the phase-4 IAGOS addendum (awr.icing_iagos, awr.sources.era5_points, scripts/phase4_iagos.py).

Synthetic data only (no IAGOS file is in the repo); one thread."""

import ast
import os
import sys

for _v in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_v, "1")

from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pytest  # noqa: E402

import awr.icing as I  # noqa: E402
import awr.icing_iagos as E  # noqa: E402
from awr.sources import era5_points as A  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import phase4_iagos as S  # noqa: E402

UTC = "UTC"


def ts(s):
    return pd.Timestamp(s, tz=UTC)


# ------------------------------------------------------------------------------------------- reader
def _write_l2(path, n=40):
    import h5py

    with h5py.File(path, "w") as f:
        f.attrs["flight_name"] = "2024010112000001"
        f.attrs["file_version"] = "3.1.1"
        f.attrs["platform"] = "Aircraft, IAGOS-13, MSN-1835, EC-MSY, Iberia"
        f.attrs["departure_airport"] = "MAD, Madrid, Spain"
        f.attrs["arrival_airport"] = "CDG, Paris, France"
        f.attrs["departure_coord"] = "-3.56 40.47"
        f.attrs["arrival_coord"] = "2.55 49.01"
        f.attrs["index_ascent"] = "20 2024-01-01T12:01:20Z"
        f.attrs["index_descent"] = "30 2024-01-01T12:02:00Z"
        f.attrs["date_modified"] = "2024-06-01T00:00:00Z"
        t = f.create_dataset("UTC_time", data=np.arange(n, dtype=float) * 4 + 43200)
        t.attrs["units"] = "seconds since 2024-01-01 00:00:00 UTC"
        f.create_dataset("lat", data=np.full(n, 40.5))
        f.create_dataset("lon", data=np.full(n, -3.5))
        p = np.r_[np.linspace(90000, 41000, 20), np.full(10, 25000.0), np.linspace(41000, 90000, n - 30)]
        f.create_dataset("air_press_AC", data=p)
        f.create_dataset("air_press_AC_validity_flag", data=np.zeros(n, "int32"))
        for v in ("air_temp_AC", "air_temp_P1", "air_stag_temp_P1"):
            f.create_dataset(v, data=np.full(n, 263.15))
            f.create_dataset(v + "_validity_flag", data=np.zeros(n, "int32"))
        f.create_dataset("RHL_P1", data=np.full(n, 0.5))
        f.create_dataset("RHL_P1_validity_flag", data=np.zeros(n, "int32"))
        f.create_dataset("RHL_P1_process_flag", data=np.full(n, 2, "int32"))
        f.create_dataset("air_temp_P1_process_flag", data=np.full(n, 2, "int32"))


def test_geometry_reader_never_opens_temperature_or_humidity(tmp_path, monkeypatch):
    import h5py

    path = tmp_path / "IAGOS_timeseries_2024010112000001_L2_3.1.1.nc4"
    _write_l2(path)
    opened = []
    real = h5py.File

    class Spy:
        def __init__(self, *a, **k):
            self.f = real(*a, **k)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.f.close()

        def __getitem__(self, k):
            opened.append(k)
            return self.f[k]

        def __contains__(self, k):
            return k in self.f

        @property
        def attrs(self):
            return self.f.attrs

    monkeypatch.setattr(h5py, "File", Spy)
    s, meta = E.read_l2(path, truth=False)
    assert set(opened) <= set(E.GEOMETRY_VARS)
    assert not {"t_ac", "rhl", "t_p1"} & set(s.columns)
    assert set(s["phase"]) == {"A", "D"}  # cruise samples (between the indices) are never kept
    opened.clear()
    for bad in (None, {"reserved_at": "x"}, E._grant_truth("development", [str(path) + "x"])):
        with pytest.raises(PermissionError):
            E.read_l2(path, truth=True, access=bad)
    assert not opened  # refused before the file was opened
    with pytest.raises(PermissionError):
        E._TruthAccess("reserved", [str(path)])  # no public constructor
    st, _ = E.read_l2(path, truth=True, access=E._grant_truth("development", [path]))
    assert "RHL_P1" in opened and "air_temp_AC" in opened
    assert meta["time_first"] <= meta["time_last"]
    assert len(st) == len(s)
    geo = E.layer_geometry(s, E.meta_frame([meta]))  # works without any truth column
    assert set(geo["airport"]) == {"MAD", "CDG"} and (geo["p_case"] == geo["layer"] - 25).all()


def test_pick_files_highest_version_then_latest_modification():
    f = pd.DataFrame({"path": ["a", "b", "c", "d"], "flight": ["1", "1", "1", "2"], "name_flight": ["1", "1", "1", "2"],
                      "file_version": ["3.1.0", "3.1.2", "3.1.2", "3.1.0"],
                      "date_modified": ["2026-01-01", "2024-01-01", "2025-01-01", "2024-01-01"]})
    p = E.pick_files(f).set_index("flight")
    assert p.loc["1", "path"] == "c" and p.loc["1", "dup_count"] == 3 and p.loc["2", "path"] == "d"


# ------------------------------------------------------------------------------------------- truth
def _layer(rhl, t_c, flags=None, layer_p=700.0, name="F-A"):
    n = len(rhl)
    flight, phase = name.split("-")
    return pd.DataFrame({
        "flight": flight, "phase": phase, "time": pd.date_range("2024-01-01", periods=n, freq="4s", tz=UTC),
        "p_hpa": np.full(n, layer_p - 10.0), "p_flag": 0, "rhl": rhl, "rhl_flag": 0 if flags is None else flags,
        "t_ac": np.asarray(t_c, float) + 273.15, "t_ac_flag": 0, "t_p1": np.asarray(t_c, float) + 273.15, "t_p1_flag": 0,
    })


def test_layer_rules_in_order():
    cases = {
        "yes": _layer([0.96, 0.97, 0.99, 0.5, 0.85, 0.2], [-5] * 6, name="A-A"),  # rule 2 despite dry / intermediate
        "yes_with_warm_sat": _layer([0.96] * 3 + [0.99, 0.5], [-5, -5, -5, 2, -5], name="B-A"),  # rule 2 precedes rule 3
        "ambiguous_two": _layer([0.96, 0.97, 0.5, 0.5, 0.5], [-5] * 5, name="C-A"),
        "ambiguous_cold": _layer([0.96, 0.5, 0.5, 0.5, 0.5], [-25] * 5, name="D-A"),
        "no": _layer([0.5] * 6, [-30] * 6, name="E-A"),
        "warm_dry": _layer([0.5] * 6, [3] * 6, name="F-A"),
        "mixed": _layer([0.5, 0.85, 0.5, 0.5, 0.5], [-10] * 5, name="G-A"),
        "insufficient": _layer([0.99] * 4 + [0.99], [-5] * 5, flags=[0, 0, 0, 0, 3], name="H-A"),
    }
    out = E.classify_layers(pd.concat(cases.values(), ignore_index=True)).set_index("profile")
    rule = out["rule"]
    assert rule["A-A"] == 2 and rule["B-A"] == 2
    assert rule["C-A"] == 3 and rule["D-A"] == 3
    assert rule["E-A"] == 4 and rule["F-A"] == 5 and rule["G-A"] == 5 and rule["H-A"] == 1
    # events: SAT_dura drops the easy negative (median -30 degC); SAT_todo keeps ambiguous / mixed layers
    assert out.loc["E-A", "sat"] == 0 and np.isnan(out.loc["E-A", "sat_dura"])
    assert out.loc["G-A", "sat_todo"] == 0 and np.isnan(out.loc["G-A", "sat"])
    assert out.loc["C-A", "sat_todo"] == 0 and np.isnan(out.loc["F-A", "sat_todo"])  # warm layers are never "no"
    assert np.isnan(out.loc["H-A", "sat"])  # the minimum of valid samples also applies to the yes


def test_consecutive_and_threshold_variants():
    s = _layer([0.96, 0.5, 0.96, 0.5, 0.96, 0.5], [-5] * 6)
    assert E.classify_layers(s)["rule"].iloc[0] == 2
    assert E.classify_layers(s, consecutive=True)["rule"].iloc[0] == 3
    assert E.classify_layers(s, hi=1.0)["rule"].iloc[0] == 5
    assert E.classify_layers(s, min_sat=1)["rule"].iloc[0] == 2


# ------------------------------------------------------------------------------------- cases and times
def test_one_forecast_per_layer_and_issue_time():
    g = pd.DataFrame({"layer_id": list("abcde"), "time": [ts("2024-01-02 06:50"), ts("2024-01-02 23:30"),
                                                          ts("2024-01-03 00:20"), ts("2024-01-02 09:00"), ts("2024-01-02 13:10")]})
    c = E.make_cases(g, 1.0).set_index("layer_id")
    assert c.loc["a", "lead_h"] == 30 and c.loc["a", "init_time"] == ts("2024-01-01")
    # 2024-01-03 has day of year 3 (odd) -> 48 h; the valid time 00 UTC is shared by b and c
    assert c.loc["b", "lead_h"] == 48 and c.loc["c", "init_time"] == ts("2024-01-01")
    assert "d" not in c.index  # 3 h from 06 and 12 UTC: outside +-1 h
    assert (c["issue_time"] == c["init_time"] + pd.Timedelta(hours=6)).all()
    c3 = E.make_cases(g, 3.0).set_index("layer_id")
    assert c3.loc["d", "valid_time"] == ts("2024-01-02 06:00")  # exactly 3 h: the earlier valid time
    even = E.make_cases(pd.DataFrame({"layer_id": ["x"], "time": [ts("2024-01-04 00:10")]}), 1.0)
    assert even["lead_h"].iloc[0] == 24


def test_groups_close_the_chain_over_midnight_and_runs():
    c = pd.DataFrame({
        "flight": ["f1", "f1", "f2", "f3", "f4"],
        "time": [ts("2024-01-01 23:50"), ts("2024-01-02 00:10"), ts("2024-01-02 15:00"), ts("2024-01-05 12:00"),
                 ts("2024-01-05 18:00")],
        "init_time": [ts("2023-12-31"), ts("2023-12-31"), ts("2024-01-01"), ts("2024-01-04"), ts("2024-01-04")],
    })
    g = E.indivisible_groups(c)
    assert g[0] == g[1] == g[2]  # same flight across midnight, then the same UTC day
    assert g[3] == g[4] and g[3] != g[0]  # same run


def test_purge_and_embargo_on_the_three_times():
    b = ts("2024-05-01")
    c = pd.DataFrame({
        "issue_time": [ts("2024-04-10"), ts("2024-04-29"), ts("2024-04-20"), ts("2024-05-02"), ts("2024-04-25")],
        "valid_time": [ts("2024-04-11"), ts("2024-04-20"), ts("2024-04-21"), ts("2024-05-03"), ts("2024-04-26")],
        "time": [ts("2024-04-11"), ts("2024-04-20"), ts("2024-04-21"), ts("2024-05-03"), ts("2024-04-26")],
    })
    ok = E.fit_ok(c, b, 1.0)
    assert ok[0] and not ok[1]  # the issue time of case 1 falls in the 3-day strip
    corrupt = c.copy()
    corrupt.loc[0, "time"] = ts("2024-04-29")  # observation in the strip
    assert not E.fit_ok(corrupt, b, 1.0)[0]
    corrupt = c.copy()
    corrupt.loc[0, "valid_time"] = ts("2024-04-28 00:00")  # valid time + tolerance in the strip
    assert not E.fit_ok(corrupt, b, 1.0)[0]
    groups = np.array([0, 1, 2, 2, 3])  # group 2 crosses the boundary: purged entirely
    purge = E.purge_groups(c, groups, [b], 1.0)
    assert purge.tolist() == [False, True, True, True, False]


# ------------------------------------------------------------------------------------- climatologies
def test_c_eu_uses_only_labels_observed_before_the_issue():
    hist = pd.DataFrame({"time": [ts("2024-01-01"), ts("2024-01-02"), ts("2024-01-10")], "band": ["700-600"] * 3,
                         "airport_group": ["MAD"] * 3, "sat": [1.0, 0.0, 1.0]})
    cases = pd.DataFrame({"issue_time": [ts("2024-01-05")], "valid_time": [ts("2024-01-06")], "band": ["700-600"],
                          "airport_group": ["MAD"]})
    a = E.climatology_eu(hist, cases, "sat")
    hist2 = hist.copy()
    hist2.loc[2, "sat"] = 0.0  # corrupt the future
    assert E.climatology_eu(hist2, cases, "sat") == pytest.approx(a)
    hist3 = hist.copy()
    hist3.loc[1, "sat"] = 1.0  # the past matters
    assert E.climatology_eu(hist3, cases, "sat")[0] > a[0]


def test_region_eu_falls_back_to_the_band_and_never_to_a_us_region():
    assert I.region_of([40.4], [-3.6])[0] == "East-N"  # why region_of must not be used for Europe
    assert (E.case_region([40.4, 49.0], [-3.6, 2.5]) == "EU").all()
    with pytest.raises(ValueError):
        E.case_region([40.0], [-100.0])
    rng = np.random.default_rng(0)
    n = 400
    hist = pd.DataFrame({"valid": pd.to_datetime("2023-03-01", utc=True) + pd.to_timedelta(rng.integers(0, 60, n), "D"),
                         "lat": rng.uniform(30, 48, n), "lon": rng.uniform(-120, -70, n),
                         "p_hpa": rng.uniform(400, 850, n), "mog": (rng.random(n) < 0.3).astype(float)})
    cases = pd.DataFrame({"init_time": [ts("2023-06-01")] * 2, "valid_time": [ts("2023-06-02 12:00")] * 2,
                          "lat": [40.4, 49.0], "lon": [-3.6, 2.5], "p_case": [625.0, 675.0]})
    got = E.pirep_band_climatology(hist, cases, "mog")
    h = hist.loc[(hist["p_hpa"] > 600) & (hist["p_hpa"] <= 700)]
    p0 = (hist["mog"].sum() + 0.5 * I.C_PRIOR) / (len(hist) + I.C_PRIOR)
    band = (h["mog"].sum() + I.C_PRIOR * p0) / (len(h) + I.C_PRIOR)
    assert got == pytest.approx([band, band])
    us = pd.DataFrame({"init_time": [ts("2023-06-01")], "valid_time": [ts("2023-06-02 12:00")], "lat": [40.0],
                       "lon": [-100.0], "p_hpa": [625.0]})
    # same algorithm as the frozen phase-4 function on a US case (where both may be called)
    hh = hist.assign(region=I.region_of(hist["lat"], hist["lon"]))
    ref = I.walk_forward_climatology(hh, us, "mog")
    with pytest.raises(ValueError):
        E.pirep_band_climatology(hist, us.rename(columns={"p_hpa": "p_case"}), "mog")
    assert np.isfinite(ref).all()


# ------------------------------------------------------------------------------------- learning curve
def test_nested_group_subsets_are_nested_seeded_and_whole_groups():
    groups = np.repeat(np.arange(40), 3)
    a = E.nested_group_subsets(groups, 20261201)
    b = E.nested_group_subsets(groups, 20261201)
    assert all((a[s] == b[s]).all() for s in a)
    assert set(a[0.25]) <= set(a[0.5]) <= set(a[0.75]) <= set(a[1.0]) and len(a[1.0]) == 40
    assert len(a[0.25]) == 10
    c = E.nested_group_subsets(groups, 20261202)
    assert set(c[0.25]) != set(a[0.25])


def test_learning_curve_refuses_test_rows():
    va = pd.DataFrame({"issue_time": [ts("2024-09-02")], "block": ["w"]})
    tr = pd.DataFrame({"issue_time": [ts("2024-01-02")]})
    with pytest.raises(AssertionError):
        S.learning_curve(tr, va, {}, pd.DataFrame())


# ------------------------------------------------------------------------------------- rules and wording
def test_minimum_sample_rule_and_verdict_words():
    rng = np.random.default_rng(1)
    n = 3000
    d = pd.DataFrame({"y": (rng.random(n) < 0.05).astype(float), "valid_time": pd.date_range("2023-02-01", periods=n,
                      freq="6h", tz=UTC), "profile": rng.integers(0, 400, n).astype(str),
                      "block": (np.arange(n) // 40).astype(str)})
    m = E.minimum_sample(d)
    assert m["weeks"] == 75 and m["met"] == (m["yes"] >= 100)
    assert not E.minimum_sample(d.iloc[:500])["met"]
    assert E.verdict_word(0.01, 0.05, "C_EU") == "advantage demonstrated over C_EU"
    assert E.verdict_word(-0.01, 0.05, "P") == "advantage not demonstrated over P"
    assert E.verdict_word(-0.05, -0.01, "H") == "worse than H"
    pos = {"lo": 0.01, "hi": 0.1}
    neg = {"lo": -0.01, "hi": 0.1}
    assert S.headline({"L2-C_EU": pos, "L2-P": pos, "L2-H": pos, "L2-W": pos}, True).startswith("L2 ranks")
    assert "compatible with reflecting only GEFS humidity" in S.headline(
        {"L2-C_EU": pos, "L2-P": pos, "L2-H": neg, "L2-W": pos}, True)
    assert "not demonstrated over the raw GEFS index" in S.headline(
        {"L2-C_EU": pos, "L2-P": neg, "L2-H": pos, "L2-W": pos}, True)
    assert S.headline({"L2-C_EU": pos, "L2-P": pos, "L2-H": pos, "L2-W": pos}, False).startswith("descriptive")


def test_c_eu_and_refit_are_labelled_retrospective():
    rng = np.random.default_rng(2)
    n = 400
    df = pd.DataFrame({"y": (rng.random(n) < 0.3).astype(float), "C_EU": rng.random(n), "L2": rng.random(n),
                       "valid_time": pd.date_range("2024-01-01", periods=n, freq="6h", tz=UTC),
                       "block": (np.arange(n) // 10).astype(str), "profile": (np.arange(n) // 3).astype(str)})
    met, dif, _ = S.auc_table(df, ["C_EU", "L2"], [("L2", "C_EU")], 50)
    assert (met.set_index("level").loc["C_EU", "label"] == "retrospective")
    assert (dif["label"] == "retrospective").all()
    src = (REPO / "scripts" / "phase4_iagos.py").read_text()
    assert src.count("RETRO") >= 6


# ------------------------------------------------------------------------------------- separation of stages
def test_model_and_assembly_code_never_import_the_era5_reader():
    tree = ast.parse((REPO / "scripts" / "phase4_iagos.py").read_text())
    top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert not any("era5" in ast.unparse(n) for n in top)
    funcs = {n.name: ast.unparse(n) for n in tree.body if isinstance(n, ast.FunctionDef)}
    for f in ("select_refit", "fit_refit", "learning_curve", "develop_run", "refit_frame", "split_single"):
        assert "era5" not in funcs[f].lower()
    assert "era5_points" in funcs["era5"]


def test_grids_are_the_phase4_grids():
    import phase4_icing as P4

    assert tuple(S.L2_GRID) == tuple(P4.L2_GRID) and S.GBM_GRID == P4.GBM_GRID and S.NET_GRID == P4.NET_GRID
    assert S.COMPLEXITY_MARGIN == P4.COMPLEXITY_MARGIN == E.LC_MARGIN


def test_terrain_mask_removes_levels_below_the_surface():
    prof = np.ones((2, 31, 7, 5), "float32")
    out = E.mask_terrain(prof, np.array([84000.0, np.nan]))
    assert np.isnan(out[0, :, 0]).all() and np.isfinite(out[0, :, 1:]).all()  # 850 hPa below an 840 hPa surface
    assert np.isfinite(out[1]).all()  # unknown surface: unchecked


# ------------------------------------------------------------------------------------------------ ERA5
def test_era5_time_and_point_rules():
    h = E.era5_hour([ts("2024-01-01 10:30:00"), ts("2024-01-01 10:30:01"), ts("2024-01-01 10:29")])
    assert h.tolist() == [ts("2024-01-01 10:00"), ts("2024-01-01 11:00"), ts("2024-01-01 10:00")]
    la, lo = E.era5_cell([40.125, 40.2], [-3.375, -3.3])
    assert la.tolist() == [40.0, 40.25] and lo.tolist() == [-3.5, -3.25]
    with pytest.raises(ValueError):
        A.check_final(["0001", "0005"])
    A.check_final(["0001"])


def test_era5_reduce_interpolates_and_respects_terrain():
    lev = np.array(A.LEVELS, float)
    t = np.array([ts("2024-01-01 10:00")])
    lat, lon = np.array([40.0]), np.array([-3.5])
    shape = (1, len(lev), 1, 1)
    pl = {"time": pd.DatetimeIndex(t), "lat": lat, "lon": lon, "lev": lev,
          "t": np.broadcast_to((263.15 + (lev - 600) * 0.05)[None, :, None, None], shape).copy(),
          "q": np.full(shape, 1e-3), "clwc": np.full(shape, 1e-5), "ciwc": np.zeros(shape)}
    sl = {"time": pd.DatetimeIndex(t), "lat": lat, "lon": lon, "sp": np.full((1, 1, 1), 84000.0)}
    lay = pd.DataFrame({"layer_id": ["a", "b"], "lat": [40.05, 40.05], "lon": [-3.45, -3.45],
                        "time": [ts("2024-01-01 10:20")] * 2, "p_case": [825.0, 625.0]})
    r = A.reduce_points(pl, sl, lay).set_index("layer_id")
    assert np.isnan(r.loc["a", "era5_t_c"])  # 850 hPa is below the 840 hPa surface: no extrapolation
    assert r.loc["b", "era5_t_c"] == pytest.approx(-8.725, abs=0.005)
    assert r.loc["b", "A_CLW"] == pytest.approx(1e-5) and r.loc["b", "era5_lag_min"] == pytest.approx(20)


def test_era5_requests_stay_small_and_cover_every_layer():
    rng = np.random.default_rng(3)
    n = 3000
    lay = pd.DataFrame({"layer_id": [f"l{i}" for i in range(n)], "lat": rng.uniform(36, 51, n),
                        "lon": rng.uniform(-9, 9, n), "p_case": 625.0,
                        "time": ts("2024-03-01") + pd.to_timedelta(rng.integers(0, 31 * 24 * 60, n), "min")})
    req = A.plan_requests(lay)
    assert sum(len(r["layer_ids"]) for r in req) == n
    assert all(len(r["day"]) * len(r["time"]) * len(A.LEVELS) * len(A.VARIABLES_PL) <= A.MAX_ITEMS for r in req)


# ------------------------------------------------------------------------- gate, separation, dry run (review 1)
def _paths(monkeypatch, tmp_path):
    res, work = tmp_path / "res", tmp_path / "work"
    res.mkdir()
    work.mkdir()
    for k, v in {"RES": res, "WORK": work, "DEV_DIR": work / "dev", "FROZEN": res / "frozen_iagos_protocol.json",
                 "OPENED": res / "test_opened.json", "ERA5_SNAPSHOT": res / "era5_snapshot.json",
                 "DEV_PINS": res / "development_pins.json"}.items():
        monkeypatch.setattr(S, k, v)
    return res, work


def _no_reads(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a data file was read")

    monkeypatch.setattr(pd, "read_parquet", boom)
    monkeypatch.setattr(S, "load_samples", boom)
    monkeypatch.setattr(S, "read_truth", boom)


def test_final_refuses_a_wrong_hash_before_any_label_and_leaves_no_opening(monkeypatch, tmp_path):
    res, work = _paths(monkeypatch, tmp_path)
    (work / "truth_dev.parquet").write_bytes(b"tampered")
    fr = {"version": 2, "settings": S.frozen_settings(), "iberian_box_value": list(E.IBERIAN_BOX),
          "pins": {"code": S.code_pins(), "work": {"truth_dev.parquet": "0" * 64}, "results": {},
                   "phase4_frozen_choices": S.sha(S.FROZEN_P4, 64),
                   "protocol_doc": S.sha(REPO / "docs" / "phase4_iagos_protocol.md", 64),
                   "environment": S.env_pins()}}
    S.FROZEN.write_text(__import__("json").dumps(fr, default=str))
    _no_reads(monkeypatch)
    with pytest.raises(SystemExit, match="truth_dev.parquet"):
        S.final_stage()
    assert not S.OPENED.exists()


def test_final_refuses_a_version_1_freeze_and_a_second_opening(monkeypatch, tmp_path):
    _paths(monkeypatch, tmp_path)
    S.FROZEN.write_text('{"code_sha": {}}')
    _no_reads(monkeypatch)
    with pytest.raises(SystemExit, match="no pins"):
        S.final_stage()
    assert not S.OPENED.exists()
    S.OPENED.write_text("{}")
    with pytest.raises(SystemExit, match="already opened"):
        S.final_stage()


def test_reservation_is_atomic_and_exclusive(monkeypatch, tmp_path):
    _paths(monkeypatch, tmp_path)
    monkeypatch.setattr(S, "_VAULT", {f: b"{}" for f in (S.FROZEN, S.DEV_PINS, S.ERA5_SNAPSHOT)})
    access, tok = S.reserve({"version": 2})
    assert tok["status"] == "reserved" and S.OPENED.exists() and isinstance(access, E._TruthAccess)
    with pytest.raises(SystemExit, match="already opened or reserved"):
        S.reserve({"version": 2})


def test_reserved_truth_needs_the_reservation_token(monkeypatch, tmp_path):
    _, work = _paths(monkeypatch, tmp_path)
    pd.DataFrame({"flight": ["a"], "time": [ts("2024-01-01")]}).to_parquet(work / "truth_dev.parquet")
    calls = []
    monkeypatch.setattr(S, "read_truth", lambda *a, **k: calls.append(1))
    with pytest.raises(SystemExit, match="only inside --final"):
        S.load_samples("final", None)
    with pytest.raises(SystemExit, match="only inside --final"):
        S.load_samples("final", {"reserved_at": "2026-12-01"})  # a free dict is not the access object
    with pytest.raises(SystemExit, match="only inside --final"):
        S.load_samples("final", E._grant_truth("development", []))
    assert not calls
    S.FROZEN.write_text('{"pins": {"work": {"truth_dev.parquet": "%s"}}}' % ("0" * 64))
    monkeypatch.setattr(pd, "read_parquet", lambda *a, **k: (_ for _ in ()).throw(AssertionError("read")))
    with pytest.raises(SystemExit, match="pinned"):
        S.load_samples("dev")


def _dev_folder(tmp_path, frame):
    import json

    d = tmp_path / "dev"
    d.mkdir()
    frame.to_parquet(d / "dev_frame.parquet")
    pd.DataFrame({"time": [ts("2024-01-01")], "layer_id": [1]}).to_parquet(d / "dev_hist.parquet")
    (d / "dev_info.json").write_text("{}")
    fr = json.dumps({"pins": {"code": S.code_pins()}})
    (d / S.FROZEN.name).write_text(fr)
    (d / "dev_manifest.json").write_text(json.dumps({"files": S.file_sha_list(d, S.DEV_FILES),
                                                     "frozen_protocol_sha256": S.sha(d / S.FROZEN.name, 64)}))
    return d


def test_develop_run_checks_hashes_before_reading_and_refuses_reserved_times(monkeypatch, tmp_path):
    late = pd.DataFrame({"issue_time": [ts("2024-08-30")], "time": [ts("2024-08-30")], "dev_flight": [True],
                         "part": ["val"]})
    d = _dev_folder(tmp_path, late)
    with pytest.raises(SystemExit, match="reserved period"):
        S.develop_run(d, tmp_path / "out")
    (d / "dev_frame.parquet").write_bytes(b"x" + (d / "dev_frame.parquet").read_bytes())
    monkeypatch.setattr(pd, "read_parquet", lambda *a, **k: (_ for _ in ()).throw(AssertionError("read")))
    with pytest.raises(SystemExit, match="dev_frame.parquet differs"):
        S.develop_run(d, tmp_path / "out")


def test_learning_curve_c_eu_history_never_holds_validation_layers(monkeypatch):
    rng = np.random.default_rng(3)
    n = 400
    tr = pd.DataFrame({"issue_time": pd.date_range("2023-01-01", periods=n, freq="1D", tz=UTC)[:n] - pd.Timedelta(days=500),
                       "group": np.arange(n) // 4, "layer_id": np.arange(n), "y": (rng.random(n) < 0.2).astype(float)})
    va = pd.DataFrame({"issue_time": pd.date_range("2024-05-10", periods=60, freq="1D", tz=UTC),
                       "group": 10_000 + np.arange(60), "layer_id": 10_000 + np.arange(60),
                       "y": (rng.random(60) < 0.3).astype(float), "block": (np.arange(60) // 7).astype(str)})
    hist = pd.DataFrame({"layer_id": np.r_[tr["layer_id"], va["layer_id"]]})
    seen = []

    def clim(h, d, ev):
        seen.append(set(h["layer_id"]))
        return np.full(len(d), 0.1)

    monkeypatch.setattr(E, "climatology_eu", clim)
    monkeypatch.setattr(E, "LC_REPS", 2)
    monkeypatch.setattr(S, "N_BOOT", 20)
    monkeypatch.setattr(S, "fit_refit", lambda tr_, ch: {})
    monkeypatch.setattr(S, "predict_refit", lambda m, df, ch: pd.DataFrame(
        {k: rng.random(len(df)) for k in ("R1", "R2", "R3", "R4")}))
    S.learning_curve(tr, va, {}, hist)
    assert seen and all(s <= set(tr["layer_id"]) for s in seen)
    assert len(seen[0]) < len(seen[3])  # 25 % history smaller than 100 %


def test_tables_apply_the_minimum_sample_and_era5_gets_no_verdict():
    rng = np.random.default_rng(4)
    n = 300
    df = pd.DataFrame({"y": (rng.random(n) < 0.2).astype(float), "L2": rng.random(n), "A_H": rng.random(n),
                       "C_EU": rng.random(n), "valid_time": pd.date_range("2024-01-01", periods=n, freq="6h", tz=UTC),
                       "block": (np.arange(n) // 10).astype(str), "profile": (np.arange(n) // 3).astype(str)})
    _, dif, _ = S.auc_table(df, ["L2", "C_EU", "A_H"], [("L2", "C_EU"), ("L2", "A_H")], 50,
                            roles={"L2-A_H": S.ANALYSIS_ROLE})
    v = dif.set_index("pair")["verdict"]
    assert v["L2-C_EU"] == S.DESCRIPTIVE  # 60 yes < 100: descriptive whatever the interval
    assert v["L2-A_H"].startswith("no verdict")


def test_split_keeps_reserved_flights_out_of_train_and_validation():
    c = pd.DataFrame({"issue_time": [ts("2024-06-01"), ts("2024-06-01"), ts("2024-10-01")],
                      "valid_time": [ts("2024-06-02")] * 2 + [ts("2024-10-02")],
                      "time": [ts("2024-06-02")] * 2 + [ts("2024-10-02")], "purged_single": False,
                      "dev_flight": [True, False, False]})
    sp = S.split_single(c, 1.0)
    assert len(sp["val"]) == 1 and len(sp["test"]) == 1


def test_stage_options_are_mutually_exclusive():
    with pytest.raises(SystemExit):
        S.main(["--freeze", "--final"])
    with pytest.raises(SystemExit):
        S.main([])


def test_era5_check_final_rejects_missing_or_preliminary():
    A.check_final(["0001", "1"])
    for bad in ([], ["0005"], [""]):
        with pytest.raises(ValueError):
            A.check_final(bad)


def test_refreeze_needs_a_reason_and_keeps_the_previous_freeze(monkeypatch, tmp_path):
    import json

    res, _ = _paths(monkeypatch, tmp_path)
    (res / "reproduction.json").write_text(json.dumps({"passed": True, "frozen_models_sha256": "x",
                                                       "logit_C_train_mean": -1.0}))
    monkeypatch.setattr(S, "check_model_link", lambda fr: [])
    monkeypatch.setattr(S, "PINNED_WORK", ())
    monkeypatch.setattr(S, "PINNED_RES", ())
    S.FROZEN.write_text('{"code_sha": {"a": "b"}}')
    with pytest.raises(SystemExit, match="reason"):
        S.freeze("")
    fr = S.freeze("review 1")
    v1 = res / "frozen_iagos_protocol_v1.json"
    assert fr["version"] == 2 and v1.read_text() == '{"code_sha": {"a": "b"}}'
    assert fr["supersedes"]["sha256"] == S.sha(v1, 64) and fr["reason"] == "review 1"
    S.OPENED.write_text("{}")
    with pytest.raises(SystemExit, match="never re-frozen"):
        S.freeze("again")


def test_dry_run_is_synthetic_and_reads_no_data_file(monkeypatch, tmp_path):
    _paths(monkeypatch, tmp_path)
    _no_reads(monkeypatch)
    monkeypatch.setattr(S, "N_BOOT", 30)
    monkeypatch.setattr(S, "N_BOOT_STRATA", 20)
    s = S.dry_run(tmp_path / "dry")
    assert s["era5"]["status"] == "synthetic" and "refit" in s
    assert (tmp_path / "dry" / "paired_differences.csv").is_file()
    assert not any((tmp_path / "work").iterdir())


# ------------------------------------------------------------------------------------------ review 2
def test_m2_flight_crossing_the_cut_or_undated_is_reserved():
    meta = pd.DataFrame({
        "flight": ["2024082812000001", "2024082823000002", "2024080112000003", "2024080112000004", "2024010112000005"],
        "time_first": [ts("2024-08-28 12:00"), ts("2024-08-28 23:00"), ts("2024-08-01 12:00"), pd.NaT,
                       ts("2024-03-01 10:00")],
        "time_last": [ts("2024-08-28 20:00"), ts("2024-08-29 03:00"), ts("2024-08-01 18:00"), pd.NaT,
                      ts("2024-03-01 12:00")]})
    dev, res = S.split_flights(meta)
    assert dev == ["2024080112000003", "2024082812000001"]
    # crosses the cut; undated; name date two months from its samples (ambiguous)
    assert res == ["2024010112000005", "2024080112000004", "2024082823000002"]


def _gate_world(monkeypatch, tmp_path):
    """A frozen protocol whose pins all hold, with one reserved L2 file in custody."""
    import json

    res, work = _paths(monkeypatch, tmp_path)
    cust = tmp_path / "custody"
    cust.mkdir()
    monkeypatch.setattr(S, "RESERVED_DIR", cust)
    (cust / "f.nc4").write_bytes(b"reserved bytes")
    man = {"flights": {"F1": {"chosen": "f.nc4", "files": {"f.nc4": S.sha(cust / "f.nc4", 64)}}}}
    (work / "reserved_manifest.json").write_text(json.dumps(man))
    (work / "truth_dev.parquet").write_bytes(b"dev")
    S.FROZEN.write_text(json.dumps({"version": 3, "settings": S.frozen_settings(),
                                    "iberian_box_value": list(E.IBERIAN_BOX),
                                    "pins": {"code": S.code_pins(), "results": {},
                                             "work": {n: S.sha(work / n, 64) for n in ("reserved_manifest.json",
                                                                                       "truth_dev.parquet")},
                                             "phase4_frozen_choices": S.sha(S.FROZEN_P4, 64),
                                             "protocol_doc": S.sha(REPO / "docs" / "phase4_iagos_protocol.md", 64),
                                             "environment": S.env_pins()}}, default=str))
    S.DEV_PINS.write_text(json.dumps({"frozen_protocol_sha256": S.sha(S.FROZEN, 64), "results": {}, "dev_files": {}}))
    (work / "era5_snapshot.parquet").write_bytes(b"snap")
    S.ERA5_SNAPSHOT.write_text(json.dumps({"snapshot_sha256": S.sha(work / "era5_snapshot.parquet", 64)}))
    monkeypatch.setattr(S, "check_model_link", lambda fr: [])
    return cust


def test_m3_a_changed_reserved_l2_stops_before_the_reservation(monkeypatch, tmp_path):
    cust = _gate_world(monkeypatch, tmp_path)
    _no_reads(monkeypatch)
    fr = S.final_guard()  # all pins hold: the reserved bytes are in memory, still no reservation
    assert S._VAULT[cust / "f.nc4"] == b"reserved bytes" and not S.OPENED.exists()
    assert (cust / "f.nc4").stat().st_mode & 0o777 == 0
    os.chmod(cust / "f.nc4", 0o600)
    (cust / "f.nc4").write_bytes(b"changed")
    os.chmod(cust / "f.nc4", 0o000)
    assert S._blob(cust / "f.nc4") == b"reserved bytes"  # consumed bytes = verified bytes, never reopened
    access, _ = S.reserve(fr)
    assert access.allows(str(cust / "f.nc4"))
    S.OPENED.unlink()
    with pytest.raises(SystemExit, match="reserved L2 of flight F1"):
        S.final_stage()
    assert not S.OPENED.exists()


def test_m3_a_changed_era5_snapshot_and_a_late_snapshot_are_refused(monkeypatch, tmp_path):
    _gate_world(monkeypatch, tmp_path)
    _no_reads(monkeypatch)
    (S.WORK / "era5_snapshot.parquet").write_bytes(b"other")
    with pytest.raises(SystemExit, match="ERA5 snapshot parquet"):
        S.final_stage()
    assert not S.OPENED.exists()
    S.OPENED.write_text("{}")
    with pytest.raises(SystemExit, match="fixed"):
        S.era5_snapshot()


def test_m3_static_gate_runs_on_the_standard_library_before_the_analysis_imports(tmp_path):
    import json

    fr = tmp_path / "frozen.json"
    pins = {"code": {"awr/icing_iagos.py": "0" * 64}, "environment": {"libraries": {}}}
    fr.write_text(json.dumps({"pins": pins}))
    with pytest.raises(SystemExit, match="before importing"):
        S._static_gate(fr)
    src = (REPO / "scripts" / "phase4_iagos.py").read_text()
    assert src.index("_static_gate(REPO") < src.index("import numpy as np")


def _fake_nc(expver):
    return {"expver": expver}


def test_m4_expver_is_checked_per_dataset_and_rows_are_bound_to_their_request(monkeypatch, tmp_path):
    reads = iter([_fake_nc(["0001"]), _fake_nc([])])
    monkeypatch.setattr(A, "_read_nc", lambda p, names: next(reads))
    with pytest.raises(ValueError, match="missing"):
        A.store_request({"key": "k", "layer_ids": []}, tmp_path / "a", tmp_path / "b", 1, pd.DataFrame(), tmp_path)
    rows = pd.DataFrame({"layer_id": ["a", "b", "c"], "era5_found": [True, True, False],
                         "request": ["r1", "r1", "r2"]})
    good = {"expver_pl": ["0001"], "expver_sl": ["0001"], "n_rows": 2,
            "rows_sha256": A.rows_sha256(rows[rows["request"] == "r1"])}
    req = {"r1": good, "r2": dict(good, n_rows=1), "2022-05_north": good}
    st, keep = S.era5_status({"r1", "r2", "r3"}, req, rows, pd.Series(["a", "b", "c", "d"]))
    assert st["requests_unverified"] == ["r2"] and "2022-05_north" in st["requests_excluded"]
    assert st["requests_missing_or_unverified"] == ["r2", "r3"] and st["coverage_primary_case_layers"] == 0.5
    st0, _ = S.era5_status({"r1"}, {}, rows.iloc[:0], pd.Series(["a"]))
    assert st0["status"] == "n/d" and st0["coverage_primary_case_layers"] == 0.0  # published with no rows


def test_should_development_manifest_names_exactly_and_is_bound_to_the_freeze(monkeypatch, tmp_path):
    import json

    ok = pd.DataFrame({"issue_time": [ts("2024-01-02")], "time": [ts("2024-01-02")], "dev_flight": [True],
                       "part": ["train"]})
    d = _dev_folder(tmp_path, ok)
    monkeypatch.setattr(pd, "read_parquet", lambda *a, **k: (_ for _ in ()).throw(AssertionError("read")))
    man = json.loads((d / "dev_manifest.json").read_text())
    (d / "dev_manifest.json").write_text(json.dumps(dict(man, frozen_protocol_sha256="0" * 64)))
    with pytest.raises(SystemExit, match="frozen protocol copy"):
        S.develop_run(d, tmp_path / "out")
    (d / "dev_manifest.json").write_text(json.dumps(dict(man, files={"dev_frame.parquet": "x"})))
    with pytest.raises(SystemExit, match="exactly"):
        S.develop_run(d, tmp_path / "out")
    (d / "dev_manifest.json").write_text(json.dumps(man))
    (d / "extra.parquet").write_bytes(b"x")
    with pytest.raises(SystemExit, match="unexpected files"):
        S.develop_run(d, tmp_path / "out")


def test_analysis_code_never_reads_the_phase6_compact_tables():
    src = (REPO / "scripts" / "phase4_iagos.py").read_text() + (REPO / "awr" / "icing_iagos.py").read_text()
    assert '"iagos" / "profiles"' not in src and "COMPACT" not in src
