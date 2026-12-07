"""Satellite features of plan 2.2 with amendment E8-2, on hand-made slots (phase 8, T6a)."""
import numpy as np
import pytest

from awr.nowcast import sat_features as sf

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
