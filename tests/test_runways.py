import numpy as np
import pytest

from awr.runways import LIMITS, RUNWAYS, _dms, best_runway_crosswind, wind_components


def test_dms_parsing():
    assert _dms("402941.71N") == pytest.approx(40 + 29 / 60 + 41.71 / 3600)
    assert _dms("0033328.33W") == pytest.approx(-(3 + 33 / 60 + 28.33 / 3600))


def test_wind_along_runway_is_pure_headwind():
    hw, xw = wind_components(20, 140, 140)
    assert hw == pytest.approx(20)
    assert xw == pytest.approx(0, abs=1e-9)


def test_wind_from_behind_is_tailwind_negative():
    hw, xw = wind_components(20, 320, 140)
    assert hw == pytest.approx(-20)
    assert xw == pytest.approx(0, abs=1e-9)


def test_ninety_degrees_is_full_crosswind_either_side():
    for d in (230, 50):
        hw, xw = wind_components(20, d, 140)
        assert xw == pytest.approx(20)
        assert hw == pytest.approx(0, abs=1e-9)


def test_thirty_degrees_offset():
    # 20 kt at 30 deg: head = 20*cos30 = 17.3205, cross = 20*sin30 = 10 (symmetric in sign)
    for d in (170, 110):
        hw, xw = wind_components(20, d, 140)
        assert hw == pytest.approx(17.3205, abs=1e-4)
        assert xw == pytest.approx(10.0)


def test_wraparound_across_north():
    hw, xw = wind_components(10, 350, 10)  # 20 deg offset across 360/0
    assert hw == pytest.approx(10 * np.cos(np.radians(20)))
    assert xw == pytest.approx(10 * np.sin(np.radians(20)))


def test_vectorised_input():
    speed = np.array([10.0, 20.0, 30.0])
    dirs = np.array([140.0, 230.0, 320.0])
    hw, xw = wind_components(speed, dirs, 140.0)
    np.testing.assert_allclose(hw, [10, 0, -30], atol=1e-9)
    np.testing.assert_allclose(xw, [0, 20, 0], atol=1e-9)


def test_nan_propagates():
    hw, xw = wind_components(np.nan, 270, 140)
    assert np.isnan(hw) and np.isnan(xw)


def test_runway_table_matches_aip_values():
    byid = {e.designator: e for e in RUNWAYS["LEMD"]}
    assert set(byid) == {"14L", "32R", "14R", "32L", "18L", "36R", "18R", "36L"}
    assert byid["14L"].true_bearing_deg == 142.21
    assert byid["36L"].mag_bearing_deg == 360
    assert byid["18R"].length_m == 4179
    g = {e.designator: e for e in RUNWAYS["LEMG"]}
    assert (g["12"].true_bearing_deg, g["31"].true_bearing_deg) == (117.57, 311.58)
    assert g["13"].length_m == 3198


def test_opposite_ends_are_reciprocal_within_a_tenth_of_degree():
    for ends in RUNWAYS.values():
        for e in ends:
            opp = [o for o in ends if o is not e
                   and abs(((o.true_bearing_deg - e.true_bearing_deg) % 360) - 180) < 0.1
                   and abs(o.lat - e.lat) < 0.05]
            assert opp, f"no reciprocal end found for {e.designator}"


def test_best_runway_lemd_270_20kt():
    xw, rwy = best_runway_crosswind(20, 270, "LEMD")
    # Closest to 270 are 32L/32R (angle ~52.2 deg): cross = 20*sin(52.2) = 15.80, headwind 12.25
    assert rwy in ("32L", "32R")
    assert xw == pytest.approx(15.80, abs=0.02)
    # The 14x ends have the same crosswind but a 12 kt tailwind: the tie goes to headwind.
    bearing = next(e.true_bearing_deg for e in RUNWAYS["LEMD"] if e.designator == rwy)
    assert wind_components(20, 270, bearing)[0] == pytest.approx(12.25, abs=0.02)


def test_best_runway_lemd_090_20kt_picks_14_family():
    xw, rwy = best_runway_crosswind(20, 90, "LEMD")
    assert rwy in ("14L", "14R")
    assert xw == pytest.approx(20 * np.sin(np.radians(142.2 - 90)), abs=0.02)


def test_best_runway_max_tailwind_excludes_tailwind_ends():
    # LEMG departures-only ends are 30, 13, 31. Wind 120/15: end 30 has ~0.6 kt crosswind
    # but 15 kt tailwind; excluding tailwind > 10 kt leaves 13 (3.0 kt crosswind).
    xw0, r0 = best_runway_crosswind(15, 120, "LEMG", role="D")
    assert r0 == "30" and xw0 == pytest.approx(0.63, abs=0.02)
    xw1, r1 = best_runway_crosswind(15, 120, "LEMG", role="D", max_tailwind=10)
    assert r1 == "13" and xw1 == pytest.approx(15 * np.sin(np.radians(131.56 - 120)), abs=0.01)


def test_best_runway_vectorised_and_nan():
    speed = np.array([20.0, 20.0, np.nan, 20.0])
    dirs = np.array([270.0, 90.0, 270.0, np.nan])
    xw, rwy = best_runway_crosswind(speed, dirs, "LEMD")
    assert xw.shape == (4,) and rwy.shape == (4,)
    assert rwy[0] in ("32L", "32R") and rwy[1] in ("14L", "14R")
    assert np.isnan(xw[2]) and rwy[2] == ""
    assert np.isnan(xw[3]) and rwy[3] == ""


def test_calm_wind_has_zero_crosswind():
    xw, _ = best_runway_crosswind(0, 0, "LEMG")
    assert xw == 0.0


def test_limits_all_have_sources():
    assert LIMITS
    for k, v in LIMITS.items():
        assert v.get("source") and v.get("accessed") and v.get("type"), k
