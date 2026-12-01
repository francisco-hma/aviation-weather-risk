"""Offline tests for the fog extractor (no network; scratch directories from ``tempfile``)."""

import tempfile
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from awr.sources import dynamical
from awr.sources import dynamical_fog as fog


@pytest.fixture
def scratch():
    with tempfile.TemporaryDirectory(prefix="awr-dynfog-") as d:
        yield Path(d)


# Regular 0.25 deg grid of the archives: latitude 90 -> -90, longitude -180 -> 179.75.
LAT = 90.0 - 0.25 * np.arange(721)
LON = -180.0 + 0.25 * np.arange(1440)


def _idx(sites):
    return {
        s: (dynamical.nearest_index(LAT, la), dynamical.nearest_index(LON, lo))
        for s, (la, lo) in sites.items()
    }


def _groups(model, sites):
    g = fog.group_sites_by_chunk(_idx({s: fog.FOG_SITES[s] for s in sites}), *fog.SPATIAL_CHUNKS[model])
    return sorted(sorted(v) for v in g.values())


# ------------------------------------------------------------------ site registry
def test_site_registry_sanity():
    assert set(fog.SITES) <= set(fog.FOG_SITES)  # LEMD/LEMG identical to the wind extraction
    for s, (la, lo) in fog.FOG_SITES.items():
        assert s.startswith("LE") and len(s) == 4
        assert 36.0 < la < 43.5 and -9.5 < lo < 3.5, s  # mainland Spain
    assert len(fog.FOG_SITES) == 11


def test_chunks_match_plan():
    # phase3-plan.md section 3: IFS chunks A (LEMD) and B (LEMG); GEFS chunks a..e.
    ifs = _groups("ifs", fog._IFS_SITES)
    assert ifs == [sorted(["LEMD", "LEZG", "LEDA", "LEGR", "LETO"]), sorted(["LEMG", "LEVD", "LEJR", "LEZL"])]
    gefs = _groups("gefs", fog.JOBS["J5"].sites)
    assert gefs == sorted(
        [
            sorted(["LEMD", "LEZG", "LETO", "LEPP", "LEVT"]),
            sorted(["LEMG", "LEJR", "LEZL"]),
            ["LEVD"],
            ["LEDA"],
            ["LEGR"],
        ]
    )


def test_group_sites_by_chunk():
    idx = {"a": (0, 0), "b": (31, 31), "c": (32, 0), "d": (5, 33)}
    g = fog.group_sites_by_chunk(idx, 32, 32)
    assert g == {(0, 0): ["a", "b"], (1, 0): ["c"], (0, 1): ["d"]}


# ------------------------------------------------------------------ job table
def test_job_table():
    assert sorted(fog.JOBS) == [f"J{i}" for i in range(1, 10)]
    for name, j in fog.JOBS.items():
        assert j.model in dynamical.MODELS, name
        assert set(j.sites) <= set(fog.FOG_SITES), name
        assert len(set(j.variables)) == len(j.variables) and j.variables, name
    assert fog.JOBS["J1"].model == "gefs" and "geopotential_height_cloud_ceiling" in fog.JOBS["J1"].variables
    assert fog.JOBS["J2"].variables == ("temperature_2m", "dew_point_temperature_2m")
    assert fog.JOBS["J3"].sites == ("LEVD", "LEDA", "LEGR")
    assert fog.JOBS["J7"].model == "aifs" and fog.JOBS["J7"].sites == ("LEMD", "LEMG")
    assert fog.JOBS["J7"].start == date(2025, 7, 2)
    # GEFS lanes must not share a (site, variable) between J1/J3 (they only differ in sites)
    assert not set(fog.JOBS["J1"].sites) & set(fog.JOBS["J3"].sites)


# ------------------------------------------------------------------ resume / merge
def _frame(site, variables, n=3):
    d = {
        "site": site,
        "init_time": pd.date_range("2025-12-01", periods=n, tz="UTC"),
        "lead_h": np.int16(0),
        "valid_time": pd.date_range("2025-12-01", periods=n, tz="UTC"),
        "member": np.int16(0),
        "grid_lat": np.float32(40.5),
        "grid_lon": np.float32(-3.5),
    }
    df = pd.DataFrame(d)
    for k, v in enumerate(variables):
        df[v] = np.arange(n, dtype="float32") + k
    return df


def test_resume_and_merge(scratch):
    first, last = date(2025, 12, 1), date(2025, 12, 31)
    p = fog.fog_month_path("gefs", "LEMD", "2025-12", scratch)
    assert p == scratch / "ens_fog" / "gefs" / "LEMD" / "2025-12.parquet"
    today = date(2026, 11, 30)
    assert not fog.is_fog_month_complete(p, ["a"], first, last, today)
    fog.write_fog_month(_frame("LEMD", ["a", "b"]), p, ["a", "b"], first, last)
    assert fog.is_fog_month_complete(p, ["a", "b"], first, last, today)
    assert fog.is_fog_month_complete(p, ["a"], first, last, today)
    assert not fog.is_fog_month_complete(p, ["a", "c"], first, last, today)  # variable missing
    assert not fog.is_fog_month_complete(p, ["a"], date(2025, 11, 1), date(2025, 12, 31), today)  # window
    assert not fog.is_fog_month_complete(p, ["a"], first, last, date(2025, 12, 20))  # month not finished
    # written the same month it ends -> not complete
    meta = fog.read_fog_meta(p)
    assert meta["a"][:2] == ["2025-12-01", "2025-12-31"]
    # second job adds a variable; the first job's columns survive, replaced ones are updated
    fog.write_fog_month(_frame("LEMD", ["c", "a"]).assign(a=9.0), p, ["c", "a"], first, last)
    df = pd.read_parquet(p)
    assert {"a", "b", "c"} <= set(df.columns) and len(df) == 3
    assert (df["a"] == 9.0).all() and df["b"].tolist() == [1.0, 2.0, 3.0]
    assert fog.is_fog_month_complete(p, ["a", "b", "c"], first, last, today)


def test_unreadable_meta_is_incomplete(scratch):
    p = scratch / "x.parquet"
    _frame("LEMD", ["a"]).to_parquet(p)  # no awr_fog metadata
    assert not fog.is_fog_month_complete(p, ["a"], date(2025, 12, 1), date(2025, 12, 31), date(2026, 11, 30))


# ------------------------------------------------------------------ extraction on a synthetic archive
def _fake_ds(nlat=40, nlon=40, chunk=(8, 8)):
    inits = pd.date_range("2025-12-01", periods=3, freq="D")
    leads = pd.to_timedelta(np.arange(0, 100, 3), unit="h")
    rng = np.random.default_rng(0)
    lat = 90.0 - 0.25 * np.arange(nlat)
    lon = -180.0 + 0.25 * np.arange(nlon)
    shape = (len(inits), len(leads), 2, nlat, nlon)
    dims = ("init_time", "lead_time", "ensemble_member", "latitude", "longitude")
    ds = xr.Dataset(
        {v: (dims, rng.normal(size=shape).astype("float32")) for v in ("t", "td")},
        coords={
            "init_time": inits,
            "lead_time": leads,
            "ensemble_member": [0, 1],
            "latitude": lat,
            "longitude": lon,
        },
    )
    return ds


def test_extract_matches_pointwise_and_counts_reads(monkeypatch):
    ds = _fake_ds()
    monkeypatch.setitem(fog.SPATIAL_CHUNKS, "ifs", (8, 8))
    # three sites: two share chunk (0,0)->lat idx 1..2 / lon idx 1..2 ; one elsewhere
    sites = {"S1": (89.6, -179.6), "S2": (89.4, -179.4), "S3": (85.0, -175.0)}
    stats = {}
    df = fog.extract_fog_points(
        "ifs", ["t", "td"], sites, "2025-12-01", "2025-12-03", ds=ds, workers=2, stats=stats
    )
    assert stats["reads"] == 2 * 2 * 3 and stats["naive_reads"] == 3 * 2 * 3
    assert df["site"].nunique() == 3 and set(df["lead_h"]) <= set(range(0, 79))
    for s, (la, lo) in sites.items():
        i, j = (
            dynamical.nearest_index(ds.latitude.values, la),
            dynamical.nearest_index(ds.longitude.values, lo),
        )
        sub = df[
            (df.site == s)
            & (df.init_time == pd.Timestamp("2025-12-02", tz="UTC"))
            & (df.lead_h == 6)
            & (df.member == 1)
        ]
        assert len(sub) == 1
        want = ds["t"].isel(latitude=i, longitude=j, init_time=1, lead_time=2, ensemble_member=1).item()
        assert sub["t"].iloc[0] == pytest.approx(want)
        assert sub["grid_lat"].iloc[0] == pytest.approx(ds.latitude.values[i])


def test_missing_variable_raises():
    with pytest.raises(KeyError):
        fog.extract_fog_points(
            "ifs", ["nope"], {"S1": (89.6, -179.6)}, "2025-12-01", "2025-12-02", ds=_fake_ds()
        )
