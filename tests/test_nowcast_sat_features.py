"""Satellite features of plan 2.2 with amendment E8-2, on hand-made slots (phase 8, T6a)."""
import numpy as np
import pandas as pd
import pytest

from awr.nowcast import features
from awr.nowcast import sat_features as sf
from awr.nowcast.asof import LAT_METAR, LAT_SAT, AsofReader, SlotCalendar
from awr.nowcast.tramo import utc

CLOUD, LAND = 2, 1
# Pixel (301, 301) sits in the middle of segment 100: window rows 294..308, CTH rows 97..103.
RC = np.array([[301, 301]], np.int32)


def slot_record(cloud=(), cth=(), present=("CLM", "CTH"), rc=RC):
    """``cloud``: (row, col) offsets from the airport pixel; ``cth``: (segment row, segment col, height) offsets."""
    clm = np.full((1, 15, 15), LAND, np.uint8)
    for i, j in cloud:
        clm[0, 7 + i, 7 + j] = CLOUD
    heights = np.full((1, 7, 7), np.nan, np.float32)
    for i, j, h in cth:
        heights[0, 3 + i, 3 + j] = h
    return {"airports": ["LEMD"], "clm": clm, "cth": heights, "pixel_rc": rc, "meta": {"present": list(present)}}


ELEV = {"LEMD": 600.0}


def one(record):
    return sf.slot_features(record, ELEV, ["LEMD"])["LEMD"]


def test_fractions_and_minimum_by_hand():
    # 3x3 window = segment 100 exactly.  Two cloudy pixels in it, one more only in the 7x7 (next segment, east).
    out = one(slot_record(cloud=[(0, 0), (1, 1), (0, 2)], cth=[(0, 0, 1599.0), (0, 1, 1600.0)]))
    assert out["clm_px"] == CLOUD and out["sat_missing"] == 0
    assert out["cloud_frac_r1"] == pytest.approx(2 / 9) and out["cloud_frac_r3"] == pytest.approx(3 / 49)
    assert out["low_frac_r1"] == pytest.approx(2 / 9)  # 1599 - 600 < 1000
    assert out["low_frac_r3"] == pytest.approx(2 / 49)  # 1600 - 600 is not below 1000
    assert out["cth_min_r1"] == 1599.0  # segment 101 does not touch the 3x3 window


def test_cth_min_looks_at_the_segments_of_the_cloudy_pixels():
    # Airport pixel (300, 300): first of segment 100, so the 3x3 window also touches segments 99.
    rc = np.array([[300, 300]], np.int32)
    heights = [(0, 0, 3000.0), (-1, -1, 900.0), (1, 1, 100.0)]
    out = one(slot_record(cloud=[(0, 0), (-1, -1)], cth=heights, rc=rc))
    assert out["cth_min_r1"] == 900.0
    only_centre = one(slot_record(cloud=[(0, 0)], cth=heights, rc=rc))
    assert only_centre["cth_min_r1"] == 3000.0  # 900 is over a segment that is clear in the CLM
    assert only_centre["low_frac_r1"] == 0


def test_a_height_over_a_clear_window_gives_no_minimum():
    out = one(slot_record(cth=[(0, 0, 900.0)]))
    assert out["cloud_frac_r1"] == 0 and np.isnan(out["cth_min_r1"])


def test_no_cloud_and_cloud_without_height():
    clear = one(slot_record())
    assert clear["cloud_frac_r3"] == 0 and clear["low_frac_r3"] == 0 and np.isnan(clear["cth_min_r1"])
    blind = one(slot_record(cloud=[(0, 0)]))
    assert blind["cloud_frac_r1"] == pytest.approx(1 / 9) and blind["low_frac_r1"] == 0


@pytest.mark.parametrize("record", [None, slot_record(cloud=[(0, 0)], present=("CLM",))])
def test_missing_slot_or_half_pair(record):
    out = one(record)
    assert out["sat_missing"] == 1 and all(np.isnan(out[name]) for name in sf.FEATURES)


def test_trends_use_only_the_exact_slots():
    now = slot_record(cloud=[(0, 0), (0, 1)], cth=[(0, 0, 1000.0)])
    before30 = slot_record(cloud=[(0, 0)], cth=[(0, 0, 1500.0)])
    records = {"2024-01-01T01:00:00Z": now, "2024-01-01T00:30:00Z": before30,
               "2023-12-31T23:30:00Z": slot_record()}  # -90 min: never a substitute for -60
    out = sf.features_at(records, "2024-01-01T01:00:00Z", ELEV, ["LEMD"])["LEMD"]
    assert out["d30_cloud_frac_r1"] == pytest.approx(1 / 9) and out["d30_cth_min_r1"] == -500.0
    assert out["d30_clm_px"] == 0
    assert all(np.isnan(out[f"d60_{name}"]) for name in sf.FEATURES)
    assert out["cloud_frac_r1"] == pytest.approx(2 / 9) and out["sat_missing"] == 0
    absent = sf.features_at(records, "2024-01-01T02:00:00Z", ELEV, ["LEMD"])["LEMD"]
    assert absent["sat_missing"] == 1 and np.isnan(absent["d30_cloud_frac_r1"])
    assert set(absent) == set(out) == set(sf.COLUMNS)


# --------------------------------------------------------------------------- the adapter to features.SatelliteSource
T0 = utc("2024-06-12 06:20Z")  # t_cut 06:12; expected slot: nominal 05:30, scan end 05:42:30
CALENDAR = SlotCalendar(utc("2020-10-15 00:12:30Z"), pd.Timedelta(minutes=30))
EXPECTED, MINUS30, MINUS60 = "2024-06-12T05:30:00Z", "2024-06-12T05:00:00Z", "2024-06-12T04:30:00Z"


def crop(slot, cloud, height, present=("CLM", "CTH"), live=False):
    record = slot_record(cloud=cloud, cth=[(0, 0, height)], present=present)
    record["meta"] |= {"slot": slot}
    if live:
        end = pd.Timestamp(slot) + pd.Timedelta(minutes=12, seconds=30)
        record["meta"] |= {"published_at": {name: str(end + pd.Timedelta(minutes=1)) for name in present},
                           "downloaded_at": str(end + pd.Timedelta(minutes=2))}
    return record


def crops(live=False):
    """Expected slot, its two lags, an older slot and a later one that no emission at T0 may read."""
    made = [crop(EXPECTED, [(0, 0), (0, 1)], 1000.0, live=live), crop(MINUS30, [(0, 0)], 1500.0, live=live),
            crop(MINUS60, [], 1500.0, live=live), crop("2024-06-12T04:00:00Z", [(0, 0)], 700.0, live=live),
            crop("2024-06-12T06:00:00Z", [(1, 1)], 600.0, live=live)]
    return {record["meta"]["slot"]: record for record in made}


def emit(records, *, live=False):
    reader = AsofReader(live=live, lat_metar=LAT_METAR, lat_sat=LAT_SAT, slot_calendar=CALENDAR)
    out = features.emission_features("LEMD", T0, reader, versions=[], daily={}, elevation_m=ELEV["LEMD"],
                                     satellite=sf.CropSource(records, ELEV))
    return {name: out.features[name] for name in features.SATELLITE_COLUMNS}, out.certificate


def same(a, b):
    assert list(a) == list(b)
    np.testing.assert_array_equal(np.array(list(a.values())), np.array(list(b.values())))


def test_both_modules_name_the_columns_of_protocol_section_9():
    assert set(sf.COLUMNS) == set(features.SATELLITE_COLUMNS) and len(sf.COLUMNS) == len(features.SATELLITE_COLUMNS)
    assert {"d30_clm_px", "d60_clm_px"} <= set(features.SATELLITE_COLUMNS)  # d30_* and d60_* of every feature


def test_history_and_live_give_the_same_satellite_features():
    history, certificate = emit(crops())
    realtime, live_certificate = emit(crops(live=True), live=True)
    same(history, realtime)
    assert certificate["sat_slot_end"] == live_certificate["sat_slot_end"] == utc("2024-06-12 05:42:30Z")
    assert history["sat_missing"] == 0 and history["clm_px"] == CLOUD
    assert history["cloud_frac_r1"] == pytest.approx(2 / 9) and history["cth_min_r1"] == 1000.0
    assert history["d30_cloud_frac_r1"] == pytest.approx(1 / 9) and history["d60_cloud_frac_r1"] == pytest.approx(2 / 9)
    assert history["d30_cth_min_r1"] == -500.0 and history["d30_clm_px"] == 0 and history["d60_clm_px"] == CLOUD - LAND


@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("defect", ["absent", "half"])
def test_only_the_expected_slot_and_its_own_lags(live, defect):
    def broken(slot):
        records = crops(live)
        if defect == "absent":
            del records[slot]
        else:
            records[slot] = crop(slot, [(0, 0)], 900.0, present=("CLM",), live=live)
        return emit(records, live=live)[0]

    lost = broken(EXPECTED)  # older complete crops are there; none replaces it
    assert lost["sat_missing"] == 1 and all(np.isnan(v) for k, v in lost.items() if k != "sat_missing")
    gap = broken(MINUS30)
    assert gap["sat_missing"] == 0 and np.isnan(gap["d30_cloud_frac_r1"]) and np.isnan(gap["d30_clm_px"])
    assert gap["d60_cloud_frac_r1"] == pytest.approx(2 / 9)


@pytest.mark.parametrize("late", ["published", "downloaded", "untimed"])
def test_live_a_late_lag_gives_no_trend_and_a_late_pair_no_satellite(late):
    def delayed(slot):
        records = crops(live=True)
        meta = records[slot]["meta"]
        if late == "published":
            meta["published_at"]["CTH"] = "2024-06-12T06:13:00Z"  # after t_cut
        elif late == "downloaded":
            meta["downloaded_at"] = "2024-06-12T06:20:00Z"  # not before t0
        else:
            del meta["downloaded_at"]
        return emit(records, live=True)[0]

    assert delayed(EXPECTED)["sat_missing"] == 1
    lag = delayed(MINUS60)
    assert lag["sat_missing"] == 0 and np.isnan(lag["d60_cloud_frac_r1"]) and lag["d30_cloud_frac_r1"] > 0


def test_a_calendar_off_the_slot_grid_is_an_error_not_a_missing_satellite():
    with pytest.raises(ValueError, match="grid"):
        sf.CropSource(crops(), ELEV).pairs("LEMD", [utc("2024-06-12 05:42:00Z")])


def test_the_development_source_reads_only_the_development_crops(monkeypatch):
    asked = []

    def read_parts(data_dir, set_name):
        asked.append(set_name)
        return crops()

    monkeypatch.setattr(sf.sat_extract, "read_parts", read_parts)
    monkeypatch.setattr(features, "airport_elevations", lambda: ELEV)
    source = sf.dev_source()
    assert asked == ["dev"]
    pair = source.pairs("LEMD", [utc("2024-06-12 05:42:30Z")])[0]
    assert source.features("LEMD", pair, None, None)["cth_min_r1"] == 1000.0


_BAD_TIMES = {
    "downloaded_nat": ("downloaded_at", "NaT"), "downloaded_null": ("downloaded_at", None),
    "downloaded_text": ("downloaded_at", "soon"), "downloaded_number": ("downloaded_at", 5),
    "published_null": ("published_at", None), "published_list": ("published_at", ["CLM", "CTH"]),
    "product_null": ("published_at", {"CLM": None, "CTH": "2024-06-12T05:00:00Z"}),
    "product_text": ("published_at", {"CLM": "2024-06-12T04:00:00Z", "CTH": "2024-13-40"}),
}


@pytest.mark.parametrize("bad", _BAD_TIMES)
@pytest.mark.parametrize("slot", [EXPECTED, MINUS30, MINUS60])
def test_an_unreadable_time_only_makes_that_pair_unavailable(slot, bad):
    key, value = _BAD_TIMES[bad]
    records = crops(live=True)
    records[slot]["meta"][key] = value
    got, certificate = emit(records, live=True)  # the emission goes on
    whole, _ = emit(crops(live=True), live=True)
    if slot == EXPECTED:
        assert got["sat_missing"] == 1 and certificate["sat_slot_end"] is None
        assert all(np.isnan(v) for k, v in got.items() if k != "sat_missing")
    else:
        lost = "d30_" if slot == MINUS30 else "d60_"
        assert got["sat_missing"] == 0
        assert all(np.isnan(v) for k, v in got.items() if k.startswith(lost))
        same({k: v for k, v in got.items() if not k.startswith(lost)},
             {k: v for k, v in whole.items() if not k.startswith(lost)})
