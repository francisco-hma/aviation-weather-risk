"""Offline tests of the upper-air extraction layer (fake GEFS reader, temporary data directory)."""
import re
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from awr.physics import thermo as th
from awr.upper import derive, gefs, ifs
from awr.upper import extract as ex
from awr.upper import points as pts
from awr.upper.schema import JOBS, SCHEMA_VERSION, TABLES, Field, coerce, empty_frame, validate

REPO = Path(__file__).resolve().parent.parent

IDX = """1:0:d=2024100100:HGT:200 mb:24 hour fcst:ENS=+1
2:100:d=2024100100:TMP:200 mb:24 hour fcst:ENS=+1
3:250:d=2024100100:RH:200 mb:24 hour fcst:ENS=+1
4:400:d=2024100100:UGRD:200 mb:24 hour fcst:ENS=+1
5:1000:d=2024100100:TMP:250 mb:24 hour fcst:ENS=+1
6:1100:d=2024100100:PRMSL:mean sea level:24 hour fcst:ENS=+1
"""


# ---------------------------------------------------------------------------------- gefs access
def test_parse_idx_and_ranges():
    recs = gefs.parse_idx(IDX)
    assert [(r.var, r.level, r.offset, r.end) for r in recs[:2]] == [("HGT", "200 mb", 0, 100), ("TMP", "200 mb", 100, 250)]
    assert recs[-1].end is None
    want = [Field("TMP", 200), Field("RH", 200), Field("TMP", 250)]
    r0 = gefs.plan_ranges(recs, want, max_gap=0)
    assert [(b.start, b.end) for b in r0] == [(100, 400), (1000, 1100)]
    assert r0[0].header == "bytes=100-399"
    assert [(f.var, f.level, s, e) for f, s, e in r0[0].fields] == [("TMP", 200, 0, 150), ("RH", 200, 150, 300)]
    r1 = gefs.plan_ranges(recs, want, max_gap=600)
    assert [(b.start, b.end) for b in r1] == [(100, 1100)]
    assert [(f.var, s, e) for f, s, e in r1[0].fields][-1] == ("TMP", 900, 1000)
    last = gefs.plan_ranges(recs, [Field("PRMSL", 0)] if False else [], 0)
    assert last == []
    with pytest.raises(KeyError):
        gefs.plan_ranges(recs, [Field("SPFH", 200)])


def test_file_keys():
    k = gefs.file_key(datetime(2024, 10, 1), 0, 24, "b")
    assert k == "gefs.20241001/00/atmos/pgrb2bp5/gec00.t00z.pgrb2b.0p50.f024"
    assert gefs.file_key(datetime(2024, 10, 1), 30, 6, "a").endswith("pgrb2ap5/gep30.t00z.pgrb2a.0p50.f006")
    with pytest.raises(ValueError):
        gefs.file_key(datetime(2020, 9, 1), 0, 24, "a")
    with pytest.raises(ValueError):
        gefs.member_name(31)
    assert gefs.LAT[0] == 90 and gefs.LAT[-1] == -90 and gefs.LON[-1] == 359.5


# ----------------------------------------------------------------------------------------- points
def test_nearest_cell_wraps_longitude():
    ilat, ilon = pts.nearest_cell(np.array([40.4667, 0.0]), np.array([-3.5556, 359.9]))
    assert gefs.LAT[ilat[0]] == 40.5 and gefs.LON[ilon[0]] == 356.5
    assert ilon[1] == 0  # 359.9 E is nearest to 0.0


def test_neighbourhood_and_box():
    cells = pts.expand_neighbourhood(np.array([[100, 0]]), 1)
    assert len(cells) == 9 and {719, 0, 1} == set(cells[:, 1])
    assert len(pts.expand_neighbourhood(np.array([[0, 5]]), 1)) == 6  # clipped at the north pole row
    assert len(pts.expand_neighbourhood(np.array([[10, 5], [10, 5]]), 0)) == 1
    box = pts.box_cells()
    lat = gefs.LAT[box[:, 0]]
    lon = (gefs.LON[box[:, 1]] + 180) % 360 - 180
    assert lat.min() == 35.0 and lat.max() == 44.5 and lon.min() == -10.0 and lon.max() == 4.5
    assert len(box) == 20 * 30


def test_igra_points_and_dynamic_points(tmp_path):
    f = pts.fixed_cells(pts.IGRA_SPAIN)
    assert len(f) == 8 and f["point_id"].is_unique
    assert (np.abs(f["grid_lat"] - f["lat"]) <= 0.25).all()
    mad = f.set_index("point_id").loc["SPM00008221"]
    assert (mad.grid_lat, mad.grid_lon) == (40.5, 356.5)
    # dynamic points: only lat/lon/time are read; an intensity column in the file is never loaded
    t0 = pd.Timestamp("2024-01-02 00:00", tz="UTC")
    df = pd.DataFrame({"lat": [40.0, 41.0, 30.0], "lon": [-100.0, -100.0, -90.0],
                       "time": [t0, t0 + pd.Timedelta(hours=1.5), t0 + pd.Timedelta(hours=3)],
                       "ice_int": ["MOD", "NEG", "SEV"]})
    p = tmp_path / "p.parquet"
    df.to_parquet(p)
    dyn = pts.load_dynamic_points(p)
    assert list(dyn.columns) == ["lat", "lon", "time"]
    assert len(pts.dynamic_cells(dyn, t0, tol_h=2.0, radius=0)) == 2
    assert len(pts.dynamic_cells(dyn, t0, tol_h=1.0, radius=0)) == 1
    assert len(pts.dynamic_cells(dyn, t0, tol_h=1.0, radius=1)) == 9


# ---------------------------------------------------------------------------------------- schema
def test_schema_doc_in_sync():
    doc = (REPO / "docs" / "upper_air_schema.md").read_text()
    assert f"(version {SCHEMA_VERSION})" in doc
    for table, cols in TABLES.items():
        assert f"`{table}`" in doc
        for c in cols:
            if re.fullmatch(r"(rhi_q\d\d|f_rhi_ge\d{3}|f_sac_eta\d\d|f_pc_eta\d\d)", c):
                continue  # documented as families (rhi_q10/25/..., f_rhi_ge090/095/...)
            assert c in doc, (table, c)
    assert len(JOBS["icing_cat"].fields) == 55 and len(set(JOBS["icing_cat"].fields)) == 55
    assert len(JOBS["contrails"].fields) == 15


def test_validate_rejects_bad_frames():
    df = coerce(empty_frame("contrail_points"), "contrail_points")
    validate(df, "contrail_points")
    with pytest.raises(ValueError):
        validate(df.assign(extra=1.0), "contrail_points")
    with pytest.raises(ValueError):
        validate(df.astype({"t": "float64"}), "contrail_points")


# ---------------------------------------------------------------------------------------- derive
def _fake_grids(fields, member=0, lead=24):
    lat2 = np.broadcast_to(gefs.LAT[:, None], gefs.GRID_SHAPE)
    lon2 = np.broadcast_to(gefs.LON[None, :], gefs.GRID_SHAPE)
    phi = np.deg2rad(lat2)
    out = {}
    for f in fields:
        if f.var == "TMP":
            g = 288.15 - 60.0 * (1000 - f.level) / 850 + 0.01 * member
        elif f.var == "SPFH":
            g = 0.9 * th.q_from_vapour_pressure(th.e_sat_ice(288.15 - 60.0 * (1000 - f.level) / 850 + 0.01 * member), 100.0 * f.level)
        elif f.var == "RH":
            g = 50.0 + 0 * lat2
        elif f.var == "UGRD":
            g = 30.0 * np.cos(phi)  # solid-body rotation: no deformation
        elif f.var == "VGRD":
            g = 0 * lat2
        elif f.var == "HGT":
            g = 10_000.0 + 0 * lat2 + 5 * lead
        elif f.var == "ICIP":
            g = 0.25 + 0 * lat2
        elif f.var == "ICSEV":
            g = 2.0 + 0 * lat2
        else:
            raise KeyError(f.var)
        out[f] = np.asarray(np.broadcast_to(g, gefs.GRID_SHAPE), dtype="float32")
    return out


def test_derive_values():
    cells = np.array([[99, 200], [100, 201]])
    g = _fake_grids(JOBS["icing_cat"].fields)
    ice = derive.icing_values(g, cells)
    assert ice["t"].shape == (2, 7) and set(ice) == {"t", "rh", "q", "icip", "icsev"}
    assert np.isfinite(ice["t"]).all() and np.isfinite(ice["q"]).all()  # T, RH, q at 850-300
    assert np.isnan(ice["icip"][:, 0]).all() and np.isnan(ice["icsev"][:, 0]).all()  # no ICIP/ICSEV at 850
    assert np.isfinite(ice["icsev"][:, 1:]).all()
    catv = derive.cat_values(g, cells, gefs.LAT, gefs.LON)
    scale = 30.0 / 6.371e6
    dst = catv["dudx"] - catv["dvdy"]
    dsh = catv["dvdx"] + catv["dudy"]
    assert np.max(np.abs(dst)) < 1e-4 * scale and np.max(np.abs(dsh)) < 1e-4 * scale
    assert np.max(np.abs(catv["dtdx"])) == 0
    con = derive.contrail_values(_fake_grids(JOBS["contrails"].fields), cells)
    np.testing.assert_allclose(con["rhi"], 0.9, rtol=1e-4)  # float32 grids
    frame = derive.long_frame(ice, cells, (850, 800, 700, 600, 500, 400, 300), gefs.LAT, gefs.LON,
                              pd.Timestamp("2024-10-01", tz="UTC"), 24, 3)
    assert len(frame) == 14 and set(frame["member"]) == {3}
    validate(coerce(frame, "icing_points"), "icing_points")


def test_box_summary():
    rng = np.random.default_rng(0)
    cells = np.array([[100, 10], [100, 11]])
    T = np.full((31, 2, 5), 215.0)
    rhi_target = rng.uniform(0.7, 1.2, (31, 2, 5))
    p = 100.0 * np.array([350.0, 300.0, 250.0, 200.0, 150.0])[None, None, :]
    q = th.q_from_vapour_pressure(rhi_target * th.e_sat_ice(T), p)
    q[0, 0, 0] = np.nan  # one missing member
    df = derive.box_summary(T, q, cells, gefs.LAT, gefs.LON, pd.Timestamp("2024-10-01", tz="UTC"), 24)
    validate(coerce(df, "contrail_box"), "contrail_box")
    r0 = df.iloc[0]
    ok = rhi_target[1:, 0, 0]
    assert r0["n_members"] == 30
    assert r0["f_rhi_ge100"] == pytest.approx((ok >= 1.0).mean())
    assert r0["rhi_q50"] == pytest.approx(np.median(ok), rel=1e-5)
    assert (df["f_pc_eta30"] <= df["f_sac_eta30"] + 1e-7).all()
    assert (df["f_pc_eta30"] <= df["f_rhi_ge100"] + 1e-7).all()


# ---------------------------------------------------------------------------------------- runner
def _fake_source(missing=()):
    def fetch(init, member, lead, fields, max_gap=0, stats=None):
        if (lead, member) in missing:
            raise FileNotFoundError(f"{lead}/{member}")
        return _fake_grids(fields, member, lead)

    return ex.Source("gefs", gefs.LAT, gefs.LON, 4, fetch)


def test_run_contrails_resumable(tmp_path):
    fixed = pts.contrail_fixed_points()
    inits = ex.init_schedule(date(2024, 10, 1), date(2024, 10, 31), 13)
    assert [i.day for i in inits] == [1, 14, 27]
    src = _fake_source(missing={(36, 2)})
    c = ex.run("contrails", inits[:2], fixed=fixed, data_dir=tmp_path, workers=2, min_free_gb=0.0, source=src)
    assert c["extracted"] == 2
    root = ex.job_root("contrails", tmp_path)
    month = root / "contrail_points" / "2024-10.parquet"
    assert month.is_file() and not list((root / "_parts").glob("*"))
    meta = ex.read_meta(month)
    assert meta["schema_version"] == SCHEMA_VERSION and len(meta["inits"]) == 2
    pts_df = pd.read_parquet(month)
    validate(pts_df, "contrail_points")
    # station + route cells, 5 levels, 4 members, 2 leads, 2 inits, minus one missing member-lead
    n_cells = len(fixed[["ilat", "ilon"]].drop_duplicates())
    assert len(pts_df) == n_cells * 5 * (4 * 2 - 1) * 2
    box = pd.read_parquet(root / "contrail_box" / "2024-10.parquet")
    validate(box, "contrail_box")
    assert set(box["n_members"]) == {3, 4}
    assert (root / "points.csv").is_file()
    # rerun: nothing extracted again; densify: the third init is added to the same month file
    man = ex.read_manifest(root, "2024-10")
    assert man[inits[0].isoformat()] == {"missing": [[36, 2]], "attempts": 1}
    # rerun with the gap now on the server: only lead 36 of the gapped inits is re-extracted
    c = ex.run("contrails", inits[:2], fixed=fixed, data_dir=tmp_path, min_free_gb=0.0, source=_fake_source())
    assert c == {"done_before": 0, "extracted": 0, "retried": 2, "failed": 0, "empty": 0}
    man = ex.read_manifest(root, "2024-10")
    assert man[inits[0].isoformat()] == {"missing": [], "attempts": 2}
    pts_df = pd.read_parquet(month)
    assert len(pts_df) == n_cells * 5 * (4 * 2) * 2
    assert set(pd.read_parquet(root / "contrail_box" / "2024-10.parquet")["n_members"]) == {4}
    c = ex.run("contrails", inits[:2], fixed=fixed, data_dir=tmp_path, min_free_gb=0.0, source=src)
    assert c == {"done_before": 2, "extracted": 0, "retried": 0, "failed": 0, "empty": 0}
    c = ex.run("contrails", inits, fixed=fixed, data_dir=tmp_path, min_free_gb=0.0, source=src)
    assert c["extracted"] == 1 and len(ex.read_meta(month)["inits"]) == 3
    assert pd.read_parquet(month)["init_time"].nunique() == 3


def test_run_icing_cat_and_disk_guard(tmp_path):
    t0 = pd.Timestamp("2024-10-02 00:00", tz="UTC")
    dyn = pd.DataFrame({"lat": [40.0, 35.0], "lon": [-100.0, -90.0], "time": [t0, t0 + pd.Timedelta(hours=6)]})
    inits = [datetime(2024, 10, 1)]
    with pytest.raises(ex.LowDisk):
        ex.run("icing_cat", inits, dynamic=dyn, data_dir=tmp_path, min_free_gb=1e9, source=_fake_source())
    c = ex.run("icing_cat", inits, dynamic=dyn, data_dir=tmp_path, workers=3, min_free_gb=0.0, source=_fake_source())
    assert c["extracted"] == 1
    root = ex.job_root("icing_cat", tmp_path)
    cat = pd.read_parquet(root / "cat_points" / "2024-10.parquet")
    validate(cat, "cat_points")
    # leads 24 and 30 each see one report (tol 2 h), the other leads none
    assert sorted(cat["lead_h"].unique()) == [24, 30]
    assert cat.groupby("lead_h")[["ilat", "ilon"]].nunique().max().max() == 1
    ice = pd.read_parquet(root / "icing_points" / "2024-10.parquet")
    assert set(ice["level_hpa"]) == {850, 800, 700, 600, 500, 400, 300}
    assert set(cat["level_hpa"]) == {400, 300, 250, 200, 150, 100}
    # with the Spanish route cells every lead has rows, and the PIREP cells add to them
    routes = pts.route_fixed_points()
    c = ex.run("icing_cat", [datetime(2024, 11, 1)], fixed=routes, dynamic=dyn, data_dir=tmp_path,
               min_free_gb=0.0, source=_fake_source())
    cat11 = pd.read_parquet(root / "cat_points" / "2024-11.parquet")
    assert sorted(cat11["lead_h"].unique()) == [24, 30, 36, 42, 48]
    n_route = len(routes[["ilat", "ilon"]].drop_duplicates())
    assert cat11.groupby("lead_h")[["ilat", "ilon"]].apply(lambda d: len(d.drop_duplicates())).min() == n_route
    assert ex.read_meta(root / "icing_points" / "2024-10.parquet")["tol_h"] == 2.0


def test_run_without_points_is_empty(tmp_path):
    dyn = pd.DataFrame({"lat": [40.0], "lon": [-100.0], "time": [pd.Timestamp("2025-01-01", tz="UTC")]})
    c = ex.run("icing_cat", [datetime(2024, 10, 1)], dynamic=dyn, data_dir=tmp_path, min_free_gb=0.0,
               source=_fake_source())
    assert c["empty"] == 1 and c["extracted"] == 0


# ------------------------------------------------------------------------------------------- ifs
def test_ifs_reader_offline():
    import xarray as xr

    inits = np.array(["2025-01-14T00", "2025-01-14T12"], dtype="datetime64[ns]")
    leads = np.array([24, 36], dtype="timedelta64[h]").astype("timedelta64[ns]")
    levels = np.array([150.0, 250.0, 400.0])
    data = np.zeros((2, 2, 2, 3, 721, 1440), dtype="float32") - 50.0
    ds = xr.Dataset(
        {"temperature": (("init_time", "lead_time", "ensemble_member", "pressure_level", "latitude", "longitude"),
                         data, {"units": "degree_Celsius"})},
        coords={"init_time": inits, "lead_time": leads, "ensemble_member": [0, 1], "pressure_level": levels,
                "latitude": ifs.LAT, "longitude": ifs.LON},
    )
    reader = ifs.IfsReader(ds)
    out = reader(datetime(2025, 1, 14, 12), 1, 24, [Field("TMP", 400), Field("TMP", 250)])
    assert out[Field("TMP", 400)].shape == (721, 1440)
    assert float(out[Field("TMP", 400)][0, 0]) == pytest.approx(223.15)
    with pytest.raises(KeyError):  # 400 hPa does not exist before 2025-01-14 12 UTC
        reader(datetime(2025, 1, 14, 0), 0, 24, [Field("TMP", 400)])
    with pytest.raises(KeyError):
        reader(datetime(2025, 1, 14, 12), 0, 24, [Field("ICIP", 400)])
    assert ifs.level_available(datetime(2024, 6, 1), 250) and not ifs.level_available(datetime(2024, 6, 1), 150)


def test_pirep_points(tmp_path):
    t = pd.Timestamp("2024-10-02 00:00", tz="UTC")
    df = pd.DataFrame({
        "valid": [t] * 6,
        "lat": [40.0, 40.0, 40.0, 60.0, 40.0, np.nan],
        "lon": [-100.0, -100.0, -100.0, -100.0, -100.0, -100.0],
        "fl_ft": [10_000.0, 1_000.0, 47_000.0, 10_000.0, 30_000.0, 10_000.0],  # 1 000 ft > 850 hPa; 47 000 ft < 150 hPa
        "dup": [False, False, False, False, True, False],
        "ice_int": ["MOD", "NEG", "SEV", "LGT", "MOD", "NEG"],
    })
    df.to_parquet(tmp_path / "2024-10.parquet")
    out = pts.pirep_points([tmp_path / "2024-10.parquet"])
    assert list(out.columns) == ["lat", "lon", "time"] and len(out) == 1


def test_routes():
    lat, lon = pts.great_circle(*pts.AIRPORTS["LEMD"], *pts.AIRPORTS["GCLP"])
    assert (lat[0], lon[0]) == pytest.approx(pts.AIRPORTS["LEMD"]) and (lat[-1], lon[-1]) == pytest.approx(pts.AIRPORTS["GCLP"])
    step = np.hypot(np.diff(lat), np.diff(lon) * np.cos(np.deg2rad(lat[1:])))  # deg of arc, approx.
    assert step.max() * 111.2 <= pts.ROUTE_STEP_KM * 1.01
    r = pts.route_fixed_points()
    assert set(r["point_id"].str.split("#").str[0]) == {"LEMD-LEBL", "LEMD-LEMG", "LEMD-GCLP"}
    gc = r[r["point_id"].str.startswith("LEMD-GCLP")]
    assert gc["grid_lat"].min() == 28.0  # the Canary corridor leaves the Iberian box (south of 35 N)
    c = pts.contrail_fixed_points()
    assert set(c["kind"]) == {"station", "route"} and (c["kind"] == "station").sum() == 8
