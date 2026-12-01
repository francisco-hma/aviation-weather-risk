import numpy as np
import pandas as pd
import pytest

from awr.correction import walk_forward_factor
from awr.crosswind import (
    MS_TO_KT,
    PREFERENTIAL,
    best_crosswind,
    config_components,
    events_from_quantities,
    exceed_fraction,
    in_config_window,
    member_quantities,
    observed_series,
    pooled_probability,
    preferential_exceedance,
    uv_to_speed_dir,
)


# --------------------------------------------------------------------------- u/v -> speed/dir
@pytest.mark.parametrize(
    "u,v,direction",
    [(0.0, -1.0, 0.0),    # blowing to the south = from the north
     (-1.0, 0.0, 90.0),   # blowing to the west = from the east
     (0.0, 1.0, 180.0),
     (1.0, 0.0, 270.0),
     (1.0, 1.0, 225.0)],
)
def test_uv_to_speed_dir(u, v, direction):
    s, d = uv_to_speed_dir(u, v)
    assert float(d) == pytest.approx(direction)
    assert float(s) == pytest.approx(np.hypot(u, v) * MS_TO_KT)


def test_ms_to_kt():
    assert MS_TO_KT == pytest.approx(1.943844, rel=1e-6)
    s, _ = uv_to_speed_dir(np.array([10.0]), np.array([0.0]))
    assert s[0] == pytest.approx(19.438445, rel=1e-6)


# --------------------------------------------------------------------------- best runway
def test_best_crosswind_lemd_picks_better_axis():
    # Wind from 270 at 20 kt: axis 18/36 (359.76) -> ~20 kt; axis 14/32 (142.2) -> |sin(127.8)|*20.
    xw = best_crosswind(np.array([20.0]), np.array([270.0]), "LEMD")
    assert xw[0] == pytest.approx(20 * abs(np.sin(np.radians(270 - 142.2))), abs=0.06)
    # Aligned with 36: zero crosswind.
    assert best_crosswind(np.array([30.0]), np.array([359.76]), "LEMD")[0] == pytest.approx(0, abs=1e-6)


def test_best_crosswind_vrb_is_speed_and_nan_propagates():
    xw = best_crosswind(np.array([12.0, np.nan]), np.array([0.0, 0.0]), "LEMG", vrb=np.array([True, False]))
    assert xw[0] == 12.0 and np.isnan(xw[1])


# --------------------------------------------------------------------------- preferential configuration
def test_lemd_north_config_tailwind_from_south():
    # Wind from 180 deg: tailwind on 36L/36R ~= speed, on 32L/32R ~ speed*cos(37.8 deg).
    xw, tw = config_components(np.array([10.0]), np.array([180.0]), "LEMD")
    assert tw[0] == pytest.approx(10 * np.cos(np.radians(0.24)), rel=1e-4)
    e3, e3b = preferential_exceedance(xw, tw, "LEMD")
    assert e3[0] == 0.0  # 9.9999 kt < 10 kt
    xw, tw = config_components(np.array([11.0]), np.array([180.0]), "LEMD")
    assert preferential_exceedance(xw, tw, "LEMD")[0][0] == 1.0


def test_lemd_north_config_headwind_no_tailwind():
    xw, tw = config_components(np.array([30.0]), np.array([340.0]), "LEMD")
    assert tw[0] == 0.0
    # crosswind on 36 = 30*sin(19.76) = 10.1, on 32 = 30*sin(17.8) = 9.2 -> no E3
    assert preferential_exceedance(xw, tw, "LEMD")[0][0] == 0.0


def test_lemd_crosswind_trigger_and_considered_level():
    # Wind from 270 at 25 kt: crosswind on 36 ~ 25 kt -> E3.
    xw, tw = config_components(np.array([25.0]), np.array([270.0]), "LEMD")
    assert xw[0] > 20 and preferential_exceedance(xw, tw, "LEMD")[0][0] == 1.0
    # 8 kt tailwind on 36: E3 no, E3b yes.
    xw, tw = config_components(np.array([8.0]), np.array([179.76]), "LEMD")
    e3, e3b = preferential_exceedance(xw, tw, "LEMD")
    assert (e3[0], e3b[0]) == (0.0, 1.0)


def test_operators_follow_aip_wording():
    # LEMD: abandoned when the component reaches the value (>=); LEMG: kept "up to" it (>).
    assert PREFERENTIAL["LEMD"].inclusive and not PREFERENTIAL["LEMG"].inclusive
    assert preferential_exceedance(np.array([20.0]), np.array([0.0]), "LEMD")[0][0] == 1.0
    assert preferential_exceedance(np.array([20.0]), np.array([0.0]), "LEMG")[0][0] == 0.0
    assert preferential_exceedance(np.array([0.0]), np.array([10.0]), "LEMG")[0][0] == 0.0
    assert preferential_exceedance(np.array([0.0]), np.array([10.01]), "LEMG")[0][0] == 1.0
    # "considered from 7 kt" -> >= 7 at both
    for site in ("LEMD", "LEMG"):
        assert preferential_exceedance(np.array([0.0]), np.array([7.0]), site)[1][0] == 1.0


def test_lemg_e3_core_is_runway_13_and_two_runway_variant_separate():
    cfg = PREFERENTIAL["LEMG"]
    assert cfg.core_ends == ("13",) and cfg.ends == ("12", "13") and cfg.has_variants
    assert not PREFERENTIAL["LEMD"].has_variants
    assert PREFERENTIAL["LEMD"].core_ends == ("32L", "32R", "36L", "36R")
    # Wind from 300 (behind 12/13): tailwind on 13 = 12*cos(...) ~ 11.9 > 10 -> E3.
    xw, tw = config_components(np.array([12.0]), np.array([300.0]), "LEMG")
    assert tw[0] == pytest.approx(12 * np.cos(np.radians(300 - 131.56 - 180)), rel=1e-3)
    assert preferential_exceedance(xw, tw, "LEMG")[0][0] == 1.0
    # Wind at 90 deg to runway 12 (from 207.57), 20.3 kt: 12 exceeds 20 kt crosswind, 13
    # (76 deg off) does not -> only the two-runway variant is lost, not the configuration.
    q = member_quantities(*_uv(20.3, 207.57), np.array([0.0]), "LEMG")
    ev = events_from_quantities(q, "LEMG")
    assert ev["E3"][0] == 0.0 and ev["E3_2rwy"][0] == 1.0
    # LEMD has no variant: E3_2rwy undefined
    q = member_quantities(*_uv(20.3, 207.57), np.array([0.0]), "LEMD")
    assert np.isnan(events_from_quantities(q, "LEMD")["E3_2rwy"][0])


def _uv(speed_kt, dir_from):
    s = np.array([speed_kt / MS_TO_KT])
    r = np.radians(dir_from)
    return -s * np.sin(r), -s * np.cos(r)


def test_gust_without_vector_wind_is_dropped():
    u = np.array([[np.nan, -10.0]])
    v = np.array([[np.nan, 0.0]])
    g = np.array([[30.0, 12.0]])  # 58 kt gust on a member with no wind vector
    q = member_quantities(u, v, g, "LEMD")
    assert np.isnan(q["gspd"][0, 0]) and np.isnan(q["xw_g"][0, 0]) and np.isnan(q["xw_cfg"][0, 0])
    ev = events_from_quantities(q, "LEMD")
    for e in ("E2_15", "E2_20", "E2_25", "E3", "E3b"):
        assert np.isnan(ev[e][0, 0])
    p, n = exceed_fraction(ev["E2_20"])
    assert n[0] == 1  # the member drops out of the denominator
    # direct helpers: NaN direction without VRB -> NaN, not 0 deg
    assert np.isnan(best_crosswind(np.array([30.0]), np.array([np.nan]), "LEMD")[0])
    assert np.isnan(config_components(np.array([30.0]), np.array([np.nan]), "LEMD")[0][0])


def test_lemd_local_time_window_dst():
    t = pd.to_datetime([
        "2025-01-15 05:59", "2025-01-15 06:00", "2025-01-15 21:59", "2025-01-15 22:00",  # winter UTC+1
        "2025-07-15 04:59", "2025-07-15 05:00", "2025-07-15 20:59", "2025-07-15 21:00",  # summer UTC+2
    ], utc=True)
    got = in_config_window(t.to_numpy(), "LEMD")
    assert got.tolist() == [False, True, True, False, False, True, True, False]
    assert in_config_window(t.to_numpy(), "LEMG").all()


def test_event_mask_outside_window_is_nan():
    q = {"xw_s": np.array([30.0, 30.0]), "xw_g": np.array([30.0, 30.0]),
         "xw_cfg": np.array([30.0, 30.0]), "tw_cfg": np.array([0.0, 0.0])}
    ev = events_from_quantities(q, "LEMD", cfg_mask=np.array([True, False]))
    assert ev["E3"][0] == 1.0 and np.isnan(ev["E3"][1])
    assert ev["E1_25"].tolist() == [1.0, 1.0]


def test_member_quantities_gust_never_below_speed_and_factor():
    u = np.array([[-10.0, -10.0]])  # from the east, 19.4 kt
    v = np.zeros_like(u)
    g = np.array([[5.0, 15.0]])
    q = member_quantities(u, v, g, "LEMG")
    assert q["gspd"][0, 0] == pytest.approx(q["speed"][0, 0])
    assert q["gspd"][0, 1] == pytest.approx(15 * MS_TO_KT)
    q2 = member_quantities(u, v, g, "LEMG", speed_factor=np.array([[2.0]]), gust_factor=1.0)
    assert q2["speed"][0, 0] == pytest.approx(2 * q["speed"][0, 0])
    assert q2["dir"][0, 0] == pytest.approx(q["dir"][0, 0])
    assert "xw_g" not in member_quantities(u, v, None, "LEMG")


def test_exceed_fraction_and_pooling():
    e = np.array([[1, 0, 1, np.nan], [0, 0, 0, 0]], float)
    p, n = exceed_fraction(e)
    assert p.tolist() == pytest.approx([2 / 3, 0.0]) and n.tolist() == [3, 4]
    # 51 IFS members with 10 exceeding + 31 GEFS with 31 exceeding -> 41/82
    assert pooled_probability([np.array([10.0]), np.array([31.0])], [np.array([51.0]), np.array([31.0])])[0] == pytest.approx(41 / 82)
    # absent model does not contribute
    assert pooled_probability([np.array([10.0]), np.array([np.nan])], [np.array([51.0]), np.array([0.0])])[0] == pytest.approx(10 / 51)


# --------------------------------------------------------------------------- observation matching
def _metar(rows):
    df = pd.DataFrame(rows, columns=["valid", "drct", "sknt", "gust", "is_vrb"])
    df["valid"] = pd.to_datetime(df["valid"], utc=True)
    df["vsby"] = np.nan
    df["metar"] = ""
    return df


def test_observed_series_window_and_nearest():
    m = _metar([
        ("2025-01-10 09:30", 270, 10, np.nan, False),
        ("2025-01-10 10:00", 270, 12, 30, False),   # gust inside window (09:00, 12:00]
        ("2025-01-10 10:30", 270, 10, np.nan, False),
        ("2025-01-10 11:00", 270, 10, np.nan, False),
        ("2025-01-10 11:30", 270, 10, np.nan, False),
        ("2025-01-10 12:00", 270, 14, np.nan, False),
        ("2025-01-10 12:30", 270, 40, 60, False),   # outside window (after valid)
        ("2025-01-10 09:00", 270, 50, 70, False),   # outside window (start excluded)
    ])
    obs = observed_series(m, "LEMD", pd.DatetimeIndex(pd.to_datetime(["2025-01-10 12:00"], utc=True)))
    r = obs.iloc[0]
    assert r["obs_speed"] == 14
    assert r["obs_gust"] == 30
    assert r["n_reports"] == 6
    assert r["xw_g"] == pytest.approx(best_crosswind(np.array([30.0]), np.array([270.0]), "LEMD")[0])


def test_observed_series_vrb_and_missing():
    m = _metar([("2025-01-10 12:00", np.nan, 15, np.nan, True)])
    t = pd.DatetimeIndex(pd.to_datetime(["2025-01-10 12:00", "2025-01-10 15:00"], utc=True))
    obs = observed_series(m, "LEMG", t, min_reports=1)
    assert obs["xw_s"].iloc[0] == 15.0  # VRB: crosswind = speed
    assert obs["E1_15"].iloc[0] == 1.0 and np.isnan(obs["E1_15_novrb"].iloc[0])  # VRB excluded
    assert np.isnan(obs["xw_s"].iloc[1]) and np.isnan(obs["E1_15"].iloc[1])


# --------------------------------------------------------------------------- walk-forward factor
def _pairs(n_days=200, leads=(24, 48, 72), seed=0):
    rng = np.random.default_rng(seed)
    inits = pd.date_range("2024-01-01", periods=n_days, freq="D", tz="UTC")
    rows = [(i, lead, i + pd.Timedelta(hours=lead)) for i in inits for lead in leads]
    df = pd.DataFrame(rows, columns=["init", "lead", "valid"])
    df["fc"] = rng.uniform(5, 15, len(df))
    df["obs"] = df["fc"] * 1.3 + rng.normal(0, 0.5, len(df))
    return df


def test_walk_forward_no_lookahead():
    df = _pairs()
    issue = pd.date_range("2024-04-01", "2024-06-30", freq="D", tz="UTC")
    base = walk_forward_factor(df["valid"], df["fc"], df["obs"], issue)
    assert (base["factor"] != 1.0).all()
    for d in issue[::7]:
        f_d = base.loc[d, "factor"]
        # (1) the factor only uses pairs from inits d' < d - lead (valid < d)
        used = df[(df["valid"] < d) & (df["valid"] >= d - pd.Timedelta(days=90))]
        assert (used["init"] < d - pd.to_timedelta(used["lead"], unit="h")).all()
        expected = np.clip(used["obs"].sum() / used["fc"].sum(), 0.5, 2.0)
        assert f_d == pytest.approx(expected, rel=1e-12)
        # (2) corrupting every pair whose observation is not yet known at d changes nothing
        bad = df.copy()
        future = bad["valid"] >= d
        bad.loc[future, "obs"] *= 100.0
        f_bad = walk_forward_factor(bad["valid"], bad["fc"], bad["obs"], pd.DatetimeIndex([d]))
        assert f_bad["factor"].iloc[0] == pytest.approx(f_d, rel=1e-12)
        assert f_bad["last_valid_day_used"].iloc[0] < (d.tz_localize(None) - pd.Timestamp("1970-01-01")).days


def test_walk_forward_min_days_and_clip():
    df = _pairs(n_days=40)
    issue = pd.date_range("2024-01-05", periods=3, freq="D", tz="UTC")
    f = walk_forward_factor(df["valid"], df["fc"], df["obs"], issue, min_days=20)
    assert (f["factor"] == 1.0).all()  # not enough history yet
    f2 = walk_forward_factor(df["valid"], df["fc"], df["obs"] * 10, pd.DatetimeIndex([pd.Timestamp("2024-02-09", tz="UTC")]))
    assert f2["factor"].iloc[0] == 2.0  # clipped


def test_observed_series_vrb_excluded_in_window():
    m = _metar([
        ("2025-01-10 10:30", np.nan, 12, 30, True),   # VRB12G30KT: conservative -> crosswind 30
        ("2025-01-10 11:00", 0.0, 10, np.nan, False),  # from 000: on 36 crosswind ~0, best ~0
        ("2025-01-10 11:30", 0.0, 10, np.nan, False),
        ("2025-01-10 12:00", 0.0, 10, np.nan, False),
        ("2025-01-10 10:00", 0.0, 10, np.nan, False),
    ])
    obs = observed_series(m, "LEMD", pd.DatetimeIndex(pd.to_datetime(["2025-01-10 12:00"], utc=True)))
    assert obs["xw_g"].iloc[0] == 30.0 and obs["E2_20"].iloc[0] == 1.0
    assert obs["n_reports"].iloc[0] == 5 and obs["n_directional"].iloc[0] == 4
    assert obs["xw_g_novrb"].iloc[0] < 1.0 and obs["E2_20_novrb"].iloc[0] == 0.0


def test_vrb_sensitivity_coverage_counts_directional_reports_only():
    m = _metar([
        ("2025-01-10 10:00", np.nan, 5, np.nan, True),
        ("2025-01-10 10:30", np.nan, 5, np.nan, True),
        ("2025-01-10 11:00", 0.0, 10, np.nan, False),
        ("2025-01-10 11:30", 0.0, 10, np.nan, False),
        ("2025-01-10 12:00", 0.0, 10, np.nan, False),
    ])
    obs = observed_series(m, "LEMD", pd.DatetimeIndex(pd.to_datetime(["2025-01-10 12:00"], utc=True)))
    assert np.isfinite(obs["xw_g"].iloc[0])        # 5 reports >= 4
    assert np.isnan(obs["xw_g_novrb"].iloc[0])     # only 3 directional reports
    assert np.isnan(obs["E2_15_novrb"].iloc[0])
