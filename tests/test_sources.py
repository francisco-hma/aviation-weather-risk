"""Offline unit tests for the data sources (no network)."""
import os
from datetime import UTC, date, datetime

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from awr.sources import dynamical, metar


# ------------------------------------------------------------------ METAR
def test_vrb_detection():
    assert metar.is_vrb("LEMD 010030Z VRB02KT CAVOK M00/M01 Q1030 NOSIG")
    assert metar.is_vrb("LEMD 010030Z VRB03G15KT 9999 SCT040")
    assert not metar.is_vrb("LEMD 010000Z 33001KT CAVOK M01/M02 Q1031 NOSIG")
    assert not metar.is_vrb("LEMG 010000Z 33001KT 280V360 CAVOK")


CSV = (
    "station,valid,drct,sknt,gust,vsby,metar\n"
    "LEMD,2025-01-01 00:00,330.00,1.00,M,6.21,LEMD 010000Z 33001KT CAVOK M01/M02 Q1031 NOSIG\n"
    "LEMD,2025-01-01 00:30,M,2.00,M,6.21,LEMD 010030Z VRB02KT CAVOK M00/M01 Q1030 NOSIG\n"
    "LEMD,2025-01-01 01:00,250.00,18.00,32.00,3.10,LEMD 010100Z 25018G32KT 5000 RA, BKN010\n"
)


def test_parse_csv():
    df = metar.parse_csv(CSV)
    assert len(df) == 3
    assert str(df["valid"].dt.tz) == "UTC"
    assert list(df["is_vrb"]) == [False, True, False]
    assert df["drct"].isna().tolist() == [False, True, False]
    assert np.isnan(df["gust"].iloc[0]) and df["gust"].iloc[2] == 32
    assert df["metar"].iloc[2].endswith("RA, BKN010")  # trailing comma preserved


def test_year_ranges_and_params():
    r = metar.year_ranges(date(2023, 6, 1), date(2025, 2, 10))
    assert [(y, a, b) for y, a, b in r] == [
        (2023, date(2023, 6, 1), date(2023, 12, 31)),
        (2024, date(2024, 1, 1), date(2024, 12, 31)),
        (2025, date(2025, 1, 1), date(2025, 2, 10)),
    ]
    p = metar.build_params("LEMD", date(2024, 1, 1), date(2024, 12, 31))
    assert p["station"] == "LEMD" and p["report_type"] == [3, 4] and p["tz"] == "Etc/UTC"


# ------------------------------------------------------------------ month splitting / resume
def test_month_windows():
    w = dynamical.month_windows(date(2020, 10, 15), date(2021, 1, 10))
    assert w == [
        ("2020-10", date(2020, 10, 15), date(2020, 10, 31)),
        ("2020-11", date(2020, 11, 1), date(2020, 11, 30)),
        ("2020-12", date(2020, 12, 1), date(2020, 12, 31)),
        ("2021-01", date(2021, 1, 1), date(2021, 1, 10)),
    ]
    assert len(dynamical.month_windows(date(2024, 2, 1), date(2024, 2, 29))) == 1


def _write(path, first, last, mtime):
    df = pd.DataFrame({"x": [1.0]})
    dynamical.write_month(df, path, first, last)
    os.utime(path, (mtime.timestamp(), mtime.timestamp()))


def test_resume_logic(tmp_path):
    p = tmp_path / "2025-09.parquet"
    first, last = date(2025, 9, 1), date(2025, 9, 30)
    today = date(2025, 11, 30)
    assert not dynamical.is_month_complete(p, first, last, today)  # missing
    _write(p, first, last, datetime(2025, 10, 2, tzinfo=UTC))
    assert dynamical.is_month_complete(p, first, last, today)
    # written before the month ended: last inits may be missing
    _write(p, first, last, datetime(2025, 9, 20, tzinfo=UTC))
    assert not dynamical.is_month_complete(p, first, last, today)
    # window wider than what was stored
    _write(p, date(2025, 9, 10), last, datetime(2025, 10, 2, tzinfo=UTC))
    assert not dynamical.is_month_complete(p, first, last, today)
    # the current month is always redone
    _write(p, first, last, datetime(2025, 10, 2, tzinfo=UTC))
    assert not dynamical.is_month_complete(p, first, last, date(2025, 9, 15))


# ------------------------------------------------------------------ nearest gridpoint
def test_nearest_index():
    lat = np.arange(90, -90.25, -0.25)
    lon = np.arange(-180, 180, 0.25)
    assert lat[dynamical.nearest_index(lat, 40.4719)] == 40.5
    assert lon[dynamical.nearest_index(lon, -3.5626)] == -3.5
    assert lat[dynamical.nearest_index(lat, 36.6749)] == 36.75
    assert lon[dynamical.nearest_index(lon, -4.4991)] == -4.5


def _synthetic(order=("init_time", "lead_time", "ensemble_member")):
    lat = np.arange(41.0, 36.0, -0.25)
    lon = np.arange(-5.0, -3.0, 0.25)
    inits = pd.to_datetime(["2025-09-01 00:00", "2025-09-01 06:00", "2025-09-02 00:00", "2025-09-03 00:00"])
    leads = pd.to_timedelta([0, 3, 6, 9, 78, 81], unit="h")
    members = np.arange(3, dtype="int16")
    shape = (len(inits), len(leads), len(members), len(lat), len(lon))
    rng = np.random.default_rng(0)
    dims = ("init_time", "lead_time", "ensemble_member", "latitude", "longitude")
    data = {}
    for v in ("wind_u_10m", "wind_v_10m", "wind_gust_10m"):
        data[v] = (dims, rng.normal(size=shape).astype("float32"))
    ds = xr.Dataset(
        data,
        coords={"init_time": inits, "lead_time": leads, "ensemble_member": members, "latitude": lat, "longitude": lon},
    )
    # last init not yet ingested -> all NaN
    ds["wind_u_10m"][-1] = np.nan
    ds["wind_v_10m"][-1] = np.nan
    ds["wind_gust_10m"][-1] = np.nan
    return ds


def test_extract_points_synthetic():
    ds = _synthetic()
    df = dynamical.extract_points("ifs", "2025-09-01", "2025-09-03", ds=ds, workers=2)
    # 00 UTC only, lead <= 78 h (81 h dropped), last init dropped (all NaN)
    assert set(df["site"]) == {"LEMD", "LEMG"}
    assert df["lead_h"].max() == 78 and set(df["lead_h"]) == {0, 3, 6, 9, 78}
    assert df["init_time"].nunique() == 2
    assert len(df) == 2 * 2 * 5 * 3  # sites * inits * leads * members
    assert (df["valid_time"] - df["init_time"]).dt.total_seconds().div(3600).eq(df["lead_h"]).all()
    md = df[df.site == "LEMD"].iloc[0]
    assert (md["grid_lat"], md["grid_lon"]) == (40.5, -3.5)
    mg = df[df.site == "LEMG"].iloc[0]
    assert (mg["grid_lat"], mg["grid_lon"]) == (36.75, -4.5)
    # values come from the selected point
    ilat, ilon = 2, 6  # 40.5 -> index 2 ; -3.5 -> index 6
    expect = ds["wind_u_10m"].isel(latitude=ilat, longitude=ilon).sel(init_time="2025-09-02", lead_time="6h", ensemble_member=1).item()
    got = df[(df.site == "LEMD") & (df.init_time == pd.Timestamp("2025-09-02", tz="UTC")) & (df.lead_h == 6) & (df.member == 1)]["u10"].item()
    assert got == pytest.approx(expect)
    assert df["u10"].dtype == np.float32


def test_extract_points_gefs_dim_order_and_no_gust():
    ds = _synthetic().transpose("init_time", "ensemble_member", "lead_time", "latitude", "longitude")
    ds = ds.rename({"wind_gust_10m": "wind_gust_surface"})
    df = dynamical.extract_points("gefs", "2025-09-01", "2025-09-02", ds=ds, workers=2)
    assert "gust" in df and len(df) == 2 * 2 * 5 * 3
    df = dynamical.extract_points("aifs", "2025-09-01", "2025-09-02", ds=ds, workers=2)
    assert "gust" not in df
    assert df["init_time"].dt.hour.eq(0).all()  # the 06 UTC init is excluded


def test_iem_end_date_is_exclusive():
    p = metar.build_params("LEMD", date(2025, 12, 1), date(2025, 12, 31))
    assert (p["year2"], p["month2"], p["day2"]) == (2026, 1, 1)
