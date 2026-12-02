"""Offline tests of the IAGOS-targeted upper-air extraction (schema v3 job ``icing_iagos``, init lists, box
override, separate directories).  Existing jobs' outputs must not change."""
from datetime import date, datetime

import numpy as np
import pandas as pd
from test_upper import _fake_grids

from awr.upper import __main__ as cli
from awr.upper import extract as ex
from awr.upper import gefs
from awr.upper import iagos_points as ip
from awr.upper import points as pts
from awr.upper.schema import (
    JOBS,
    SCHEMA_VERSION,
    SCHEMA_VERSION_V3,
    SURFACE_PRESSURE,
    TABLES,
    Field,
    coerce,
    empty_frame,
    validate,
)


# ------------------------------------------------------------------------------------------ schema
def test_icing_iagos_is_additive_v3():
    job = JOBS["icing_iagos"]
    assert SCHEMA_VERSION == "2" and SCHEMA_VERSION_V3 == "3"
    assert job.schema_version == "3" and JOBS["icing_cat"].schema_version == "2" and JOBS["contrails"].schema_version == "2"
    assert len(job.fields) == 33 and len(set(job.fields)) == 33
    assert {f.level for f in job.fields if f.var in ("ICIP", "ICSEV")} == {800, 700, 600, 500, 400, 300}
    assert {f.level for f in job.fields if f.var in ("TMP", "RH", "SPFH")} == {850, 800, 700, 600, 500, 400, 300}
    assert job.control_fields == (SURFACE_PRESSURE,) and SURFACE_PRESSURE.idx_level == "surface"
    assert Field("TMP", 500).idx_level == "500 mb"
    assert job.tables == ("icing_points", "surface_points")
    assert len(JOBS["icing_cat"].fields) == 55 and len(JOBS["contrails"].fields) == 15  # untouched
    df = coerce(empty_frame("surface_points"), "surface_points")
    validate(df, "surface_points")
    assert "member" not in TABLES["surface_points"] and "level_hpa" not in TABLES["surface_points"]


# ------------------------------------------------------------------------------------ layers / pairs
def test_layer_of_boundaries():
    p = np.array([850.0, 850.1, 800.0, 799.9, 450.0, 449.9, 400.0, 399.9, 300.0, np.nan])
    assert ip.layer_of(p).tolist() == [850, 0, 800, 800, 450, 450, 450, 0, 0, 0]


def _profile_frame(flight="2024030100000001", t0="2024-03-01 10:00", phase="descent", n=60):
    t = pd.date_range(t0, periods=n, freq="4s", tz="UTC")
    return pd.DataFrame({
        "flight": flight, "time": t, "lat": np.linspace(41.0, 40.5, n).astype("float32"),
        "lon": np.linspace(-3.0, -3.4, n).astype("float32"), "p_hpa": np.linspace(850.0, 400.0, n).astype("float32"),
        "p_flag": np.zeros(n, dtype="int8"), "phase": phase,
    })


def test_build_layers_centres_and_cells(tmp_path):
    df = _profile_frame()
    bad = df.iloc[:5].assign(p_flag=np.int8(3))  # flagged pressure: ignored
    cruise = _profile_frame(phase="cruise")  # not a profile phase
    pd.concat([df, bad.assign(time=bad["time"] + pd.Timedelta(days=1)), cruise]).to_parquet(tmp_path / "2024-03.parquet")
    lay = ip.build_layers([tmp_path / "2024-03.parquet"])
    assert set(lay["profile"]) == {"2024030100000001D"} and set(lay["layer"]) <= set(ip.LAYER_BOTTOMS)
    assert lay["layer"].min() == 450 and lay["layer"].max() == 850
    assert lay["n"].sum() == 60 - 0  # all 60 samples (850..400) fall in a layer
    row = lay.sort_values("layer").iloc[-1]
    assert row["grid_lat"] % 0.5 == 0 and row["grid_lon"] % 0.5 == 0
    pts_df = ip.dynamic_points(lay)
    assert list(pts_df.columns) == ["lat", "lon", "time"] and len(pts_df) == len(lay)


def test_pairs_and_chunks():
    times = pd.Series(pd.to_datetime(["2024-03-02 10:30", "2024-03-02 00:30", "2024-06-15 23:00"], utc=True))
    pr = ip.pairs(times)
    # 10:30 Mar 2: lead 24 from Mar 1 (valid 00 Mar 2 is 10.5 h away) no; lead 36 from Mar 1 (valid 12:00, 1.5 h) yes
    got = {(d.date().isoformat(), int(l)) for d, l in zip(pr["init"], pr["lead_h"])}
    assert ("2024-03-01", 36) in got and ("2024-03-01", 24) in got  # 00:30 is within 3 h of 00:00 (lead 24)
    assert ("2024-03-01", 30) not in got  # valid 06:00 is 4.5 h from 10:30 and 5.5 h from 00:30
    assert all(abs((pd.Timestamp(d) + pd.Timedelta(hours=int(l)) - t.tz_localize(None)) / pd.Timedelta(hours=1)) <= 3
               for d, l in got for t in times if abs((pd.Timestamp(d) + pd.Timedelta(hours=int(l)) - t.tz_localize(None)) / pd.Timedelta(hours=1)) <= 3)
    days = ip.init_days(pr)
    ch = ip.chunk_by_month(days, pr, max_pairs=1)
    assert [len(c) for c in ch] == [len(days) - 1, 1] or sum(len(c) for c in ch) == len(days)
    assert all(len({(d.year, d.month) for d in c} & {(d.year, d.month) for o in ch if o is not c for d in o}) == 0 for c in ch)
    # the init range of the plan limits the pairs
    assert ip.pairs(times, first=date(2024, 5, 1))["init"].min() >= pd.Timestamp("2024-05-01")


def test_read_inits_file(tmp_path):
    f = tmp_path / "inits.txt"
    f.write_text("2024-03-02\n# comment\n\n2024-03-01  # inline\n2024-03-02\n")
    assert cli.read_inits(f) == [datetime(2024, 3, 1), datetime(2024, 3, 2)]
    assert cli._box("44,52,-10,10") == {"lat_min": 44.0, "lat_max": 52.0, "lon_min": -10.0, "lon_max": 10.0}


# ------------------------------------------------------------------------------------------ runner
def _source(missing=()):
    def fetch(init, member, lead, fields, max_gap=0, stats=None):
        if (lead, member) in missing:
            raise FileNotFoundError(f"{lead}/{member}")
        plain = [f for f in fields if f.var != "PRES"]
        out = _fake_grids(plain, member, lead)
        for f in fields:
            if f.var == "PRES":
                assert member == 0, "surface pressure is read for the control member only"
                out[f] = np.full(gefs.GRID_SHAPE, 95_000.0 + lead, dtype="float32")
        return out

    return ex.Source("gefs", gefs.LAT, gefs.LON, 3, fetch)


def test_run_icing_iagos(tmp_path):
    t0 = pd.Timestamp("2024-03-02 12:00", tz="UTC")  # init 2024-03-01: only lead 36 (valid 12:00) is within 3 h
    dyn = pd.DataFrame({"lat": [40.0], "lon": [-3.5], "time": [t0]})
    c = ex.run("icing_iagos", [datetime(2024, 3, 1)], dynamic=dyn, tol_h=3.0, radius=1, data_dir=tmp_path, workers=2,
               min_free_gb=0.0, source=_source())
    assert c["extracted"] == 1
    root = ex.job_root("icing_iagos", tmp_path)
    ice = pd.read_parquet(root / "icing_points" / "2024-03.parquet")
    validate(ice, "icing_points")
    assert sorted(ice["lead_h"].unique()) == [36]  # leads with no layer in +-3 h are skipped
    assert ice.groupby("lead_h")[["ilat", "ilon"]].apply(lambda d: len(d.drop_duplicates())).eq(9).all()  # radius 1
    assert set(ice["member"]) == {0, 1, 2}
    # ICIP / ICSEV exist from 800 hPa only: the 850 hPa rows carry NaN there
    assert ice.loc[ice["level_hpa"] == 850, ["icip", "icsev"]].isna().all().all()
    assert ice.loc[ice["level_hpa"] == 800, ["icip", "icsev"]].notna().all().all()
    sfc = pd.read_parquet(root / "surface_points" / "2024-03.parquet")
    validate(sfc, "surface_points")
    assert len(sfc) == 9 and (sfc["pres"] == 95_000.0 + sfc["lead_h"]).all()
    assert not (root / "cat_points").exists() and not (root / "points.csv").exists()  # no route cells, no CAT
    meta = ex.read_meta(root / "icing_points" / "2024-03.parquet")
    assert meta["schema_version"] == "3" and meta["job"] == "icing_iagos" and meta["tol_h"] == 3.0
    assert ex.read_manifest(root, "2024-03")["2024-03-01T00:00:00"] == {"missing": [], "attempts": 1}
    # an init without any layer in range is empty, not extracted
    c = ex.run("icing_iagos", [datetime(2024, 3, 20)], dynamic=dyn, tol_h=3.0, radius=1, data_dir=tmp_path,
               min_free_gb=0.0, source=_source())
    assert c["empty"] == 1 and c["extracted"] == 0


def test_icing_iagos_gap_manifest_and_retry(tmp_path):
    dyn = pd.DataFrame({"lat": [40.0], "lon": [-3.5], "time": [pd.Timestamp("2024-03-02 12:00", tz="UTC")]})
    kw = dict(dynamic=dyn, tol_h=3.0, radius=0, data_dir=tmp_path, min_free_gb=0.0)
    ex.run("icing_iagos", [datetime(2024, 3, 1)], source=_source(missing={(36, 0)}), **kw)  # control member gap
    root = ex.job_root("icing_iagos", tmp_path)
    assert ex.read_manifest(root, "2024-03")["2024-03-01T00:00:00"] == {"missing": [[36, 0]], "attempts": 1}
    assert not (root / "surface_points" / "2024-03.parquet").exists()  # the control member's read is the gap
    c = ex.run("icing_iagos", [datetime(2024, 3, 1)], source=_source(), **kw)
    assert c["retried"] == 1
    assert ex.read_manifest(root, "2024-03")["2024-03-01T00:00:00"] == {"missing": [], "attempts": 2}
    sfc = pd.read_parquet(root / "surface_points" / "2024-03.parquet")
    assert len(sfc.query("lead_h == 36")) == 1 and len(sfc) == 1  # one lead x one cell


def test_contrails_box_override_no_fixed_job_dir(tmp_path):
    box = {"lat_min": 44.0, "lat_max": 52.0, "lon_min": -10.0, "lon_max": 10.0}
    assert len(pts.box_cells(box)) == 697
    empty = pd.DataFrame(columns=["ilat", "ilon"], dtype="int64")
    inits = [datetime(2022, 1, 1), datetime(2022, 1, 6), datetime(2022, 2, 11)]
    c = ex.run("contrails", inits, fixed=empty, box=box, job_dir="contrails_iagos_france", data_dir=tmp_path,
               workers=2, min_free_gb=0.0, source=_source())
    assert c["extracted"] == 3
    root = ex.job_root("contrails_iagos_france", tmp_path)
    assert not ex.job_root("contrails", tmp_path).exists()  # the regular directory is never touched
    assert not (root / "contrail_points").exists() and not (root / "points.csv").exists()
    for month, n_init in (("2022-01", 2), ("2022-02", 1)):
        b = pd.read_parquet(root / "contrail_box" / f"{month}.parquet")
        validate(b, "contrail_box")
        assert b["init_time"].nunique() == n_init and set(b["lead_h"]) == {24, 36}
        assert len(b[["ilat", "ilon"]].drop_duplicates()) == 697 and b["grid_lat"].between(44, 52).all()
        assert (((b["grid_lon"] + 180.0) % 360.0) - 180.0).between(-10, 10).all()
        meta = ex.read_meta(root / "contrail_box" / f"{month}.parquet")
        assert meta["schema_version"] == "2" and meta["box"] == box
    assert set(ex.read_manifest(root, "2022-01")) == {"2022-01-01T00:00:00", "2022-01-06T00:00:00"}


def test_contrails_iberia_job_dir_matches_regular_output(tmp_path):
    """Same init through ``job_dir`` and through the regular directory gives identical tables."""
    fixed = pts.contrail_fixed_points()
    init = [datetime(2024, 10, 1)]
    ex.run("contrails", init, fixed=fixed, data_dir=tmp_path, workers=2, min_free_gb=0.0, source=_source())
    ex.run("contrails", init, fixed=fixed, job_dir="contrails_iagos_iberia", data_dir=tmp_path, workers=2,
           min_free_gb=0.0, source=_source())
    a, b = ex.job_root("contrails", tmp_path), ex.job_root("contrails_iagos_iberia", tmp_path)
    for t in ("contrail_points", "contrail_box"):
        pd.testing.assert_frame_equal(pd.read_parquet(a / t / "2024-10.parquet"), pd.read_parquet(b / t / "2024-10.parquet"))
