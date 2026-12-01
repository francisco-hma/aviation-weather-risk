"""Offline unit tests for awr.sources.igra (fixtures are verbatim IGRA2 lines, no network)."""
import zipfile
from datetime import date

import numpy as np
import pandas as pd
import pytest

from awr.sources import igra

# Madrid 2024-11-20 00 UTC nominal, released 23:15 the day before (verbatim header and lines)
MADRID = """\
#SPM00008221 2024 11 20 00 2315   58 ncdc-gts           404667   -35556
21 -9999  94700B-9999   118B-9999    35   295    70 
10 -9999  50000  5740B -141B-9999   160   305   140 
20 -9999  47900 -9999  -161B-9999   170 -9999 -9999 
20 -9999  44800 -9999 -9999 -9999 -9999   305   120 
10 -9999  40000  7390B -263B-9999    70   300    90 
10 -9999  30000  9400B -435B-9999    49   345   140 
20 -9999  25300 -9999  -519B-9999   120 -9999 -9999 
""".splitlines(keepends=True)
# Huelva: elapsed time present, tropopause level, standard 400 hPa, a QA-removed temperature and a non-pressure level
HUELVA = """\
#SPM00008383 2024 11 20 12 1115  105 ncdc-gts           372783   -69117
10  2136  40000  7416B -283B-9999    44   274    56 
10  2719  30000  9407B -455B-9999    25   265    44 
22  3514  20011 11992B -630B-9999    61   240    44 
20  3600  19000 -9999 -8888B-9999    61   240    44 
30  3700  -9999 12000B-9999 -9999 -9999   240    44 
10  8125   2000 26289B -601B-9999   300   272   238 
""".splitlines(keepends=True)
OLD = """\
#SPM00008383 2019 06 01 12 1115   99 ncdc-gts           372783   -69117
10  2136  40000  7416B -283B-9999    44   274    56 
""".splitlines(keepends=True)
NOHOUR = """\
#SPM00008383 2024 11 21 99 1130   99 ncdc-gts           372783   -69117
10  2136  50000  5810B -151B-9999   290   240   123 
""".splitlines(keepends=True)


def test_header_midnight_and_missing():
    h = igra.parse_header(MADRID[0])
    assert h["time"] == pd.Timestamp("2024-11-20 00:00", tz="UTC")
    assert h["launch"] == pd.Timestamp("2024-11-19 23:15", tz="UTC")
    assert h["numlev"] == 58 and h["p_src"] == "ncdc-gts"
    h = igra.parse_header(NOHOUR[0])
    assert h["time"] == pd.Timestamp("2024-11-21 12:00", tz="UTC") and h["launch"] == pd.Timestamp("2024-11-21 11:30", tz="UTC")
    h = igra.parse_header("#SPM00008221 2024 11 20 12 9999   58 ncdc-gts           404667   -35556")
    assert pd.isna(h["launch"]) and h["time"] == pd.Timestamp("2024-11-20 12:00", tz="UTC")
    h = igra.parse_header("#SPM00008221 2024 11 20 12 1199   58 ncdc-gts           404667   -35556")
    assert h["launch"] == pd.Timestamp("2024-11-20 11:00", tz="UTC")  # minutes 99 = hour only


def test_parse_level():
    lv = igra.parse_level(HUELVA[1])
    assert lv["p_hpa"] == 400 and lv["lvl_type"] == 1 and not lv["tropopause"]
    assert lv["etime_s"] == 21 * 60 + 36 and lv["gph_m"] == 7416
    assert lv["t_c"] == pytest.approx(-28.3) and lv["dpdp_c"] == pytest.approx(4.4)
    assert np.isnan(lv["rh_rep"]) and lv["wdir_deg"] == 274 and lv["wspd_ms"] == pytest.approx(5.6)
    assert igra.parse_level(HUELVA[3])["tropopause"] and igra.parse_level(HUELVA[3])["p_hpa"] == 200.11
    assert np.isnan(igra.parse_level(HUELVA[4])["t_c"])  # -8888: removed by QA
    assert np.isnan(igra.parse_level(MADRID[3])["wdir_deg"])  # -9999
    assert igra.parse_level(HUELVA[5]) is None  # non-pressure level
    assert igra.parse_level("10 -9999 -9999  5740B -141B-9999   160   305   140 ") is None  # no pressure


def test_parse_soundings():
    sdf, ldf = igra.parse_soundings(OLD + MADRID + HUELVA[:0], "SPM00008221", 2020)
    assert len(sdf) == 1 and sdf["station"].iloc[0] == "SPM00008221"  # 2019 skipped
    # surface (947 hPa) and 253 hPa kept? range is 100-500: surface out, 253/300/400/448/479/500 in
    assert sorted(ldf["p_hpa"]) == pytest.approx([253, 300, 400, 448, 479, 500])
    assert sdf["n_kept"].iloc[0] == 6 and ldf["time"].nunique() == 1
    assert (ldf["p_hpa"].diff().dropna() < 0).all()  # sorted from low to high levels
    r = ldf[ldf["p_hpa"] == 300].iloc[0]
    assert r["t_c"] == pytest.approx(-43.5) and r["dpdp_c"] == pytest.approx(4.9) and r["wspd_ms"] == pytest.approx(14.0)
    assert r["rh_w_calc"] == pytest.approx(100 * igra.esat_liquid(273.15 - 43.5 - 4.9) / igra.esat_liquid(273.15 - 43.5), rel=1e-4)
    assert ldf["rh_rep"].isna().all() and ldf["t_c"].dtype == np.float32
    # without DPDP nothing is invented
    assert np.isnan(ldf[ldf["p_hpa"] == 448]["rh_w_calc"]).all()


def test_two_soundings_and_pressure_bounds():
    sdf, ldf = igra.parse_soundings(HUELVA + NOHOUR, "SPM00008383", 2020, pmin=150, pmax=450)
    assert len(sdf) == 2 and list(sdf["n_kept"]) == [4, 0]  # 400, 300, 200.11, 190 kept; 500 hPa sounding has none
    assert sdf["time"].tolist() == [pd.Timestamp("2024-11-20 12:00", tz="UTC"), pd.Timestamp("2024-11-21 12:00", tz="UTC")]
    assert sorted(ldf["p_hpa"]) == pytest.approx([190.0, 200.11, 300.0, 400.0])
    assert ldf["tropopause"].sum() == 1
    # level sounding mapping must follow the right header
    assert (ldf["time"] == pd.Timestamp("2024-11-20 12:00", tz="UTC")).all()


def test_humidity_helpers():
    assert igra.esat_liquid(273.16) == pytest.approx(611.2, abs=1.0)
    assert igra.esat_ice(273.16) == pytest.approx(611.2, abs=1.0)
    assert igra.esat_liquid(233.15) / igra.esat_ice(233.15) == pytest.approx(1.47, abs=0.03)  # -40 C
    assert igra.rh_w_from_dpdp(10.0, 0.0) == pytest.approx(100.0)
    assert igra.rh_w_from_dpdp(15.0, 10.0) == pytest.approx(52, abs=3)
    assert igra.rhi_from_dpdp(-50.0, 10.0) > igra.rh_w_from_dpdp(-50.0, 10.0)
    assert np.isnan(igra.rh_w_from_dpdp(np.nan, 3.0))


def test_station_list():
    lines = [
        "SPM00008221  40.4667   -3.5556  609.0    MADRID/BARAJAS                 1950 2026  48022",
        "SPM00008383  37.2783   -6.9117   19.0    HUELVA                         2018 2026   5682",
        "USM00072201  24.5500  -81.7500    2.0 FL KEY WEST                      1948 2026 101000",
    ]
    lst = igra.parse_station_list("\n".join(lines))
    assert lst["SPM00008221"] == {"lat": 40.4667, "lon": -3.5556, "elev": 609.0, "name": "MADRID/BARAJAS",
                                  "first": 1950, "last": 2026, "nobs": 48022}
    igra.verify_stations(lst, {"SPM00008221": "MADRID", "SPM00008383": "HUELVA"})
    with pytest.raises(ValueError):
        igra.verify_stations(lst, {"SPM00008190": "BARCELONA"})
    with pytest.raises(ValueError):
        igra.verify_stations(lst, {"SPM00008221": "BARCELONA"})
    assert set(igra.STATIONS) == {"SPM00008221", "SPM00008190", "SPM00008383", "SPM00008430", "SPM00060018"}


def test_zip_and_build(tmp_path):
    p = igra.raw_path("SPM00008383", tmp_path)
    p.parent.mkdir(parents=True)
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("SPM00008383-data.txt", "".join(OLD + HUELVA + NOHOUR))
    sdf, ldf = igra.build("SPM00008383", date(2020, 1, 1), tmp_path)
    assert len(sdf) == 2 and len(ldf) == 5  # 400, 300, 200.11, 190 hPa and 500 hPa; 20 hPa is out of range
    s2, l2 = igra.load("08383", tmp_path)
    assert len(s2) == len(sdf) and len(l2) == len(ldf)
    # start after the first sounding drops it
    sdf, ldf = igra.build("SPM00008383", date(2024, 11, 21), tmp_path)
    assert len(sdf) == 1
    assert not igra.needs_refresh(p) and igra.needs_refresh(tmp_path / "nope.zip")
    summ = igra.summarize(*igra.build("SPM00008383", date(2020, 1, 1), tmp_path))
    assert summ.loc[2024, "soundings"] == 2
