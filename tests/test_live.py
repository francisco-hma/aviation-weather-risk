"""Tests of awr.live on a canned Open-Meteo payload (no network)."""
import numpy as np
import pandas as pd
import pytest

from awr import live
from awr.crosswind import PREFERENTIAL, best_crosswind

# 2026-07-01 (CEST = UTC+2): 05, 06, 09, 12 UTC -> local 07, 08, 11, 14, all inside 07-23,
# plus 02 UTC (local 04) outside the LEMD configuration window.
TIMES = ["2026-07-01T02:00", "2026-07-01T06:00", "2026-07-01T09:00", "2026-07-01T12:00"]


def payload(with_gust=True):
    """Control + 3 members. Wind from 270 deg (crosswind on the north-south axis)."""
    h = {"time": TIMES}
    speed = {"": [10, 10, 10, 10], "_member01": [30, 30, 30, 30], "_member02": [10, 30, 10, 10],
             "_member03": [10, 10, 10, 10]}
    for suf, s in speed.items():
        h["wind_speed_10m" + suf] = s
        h["wind_direction_10m" + suf] = [270, 270, 270, 270]
        if with_gust:
            h["wind_gusts_10m" + suf] = [x + 5 for x in s]
    h["hourly_ignored"] = [1, 2, 3, 4]
    return {"hourly": h}


def test_parse_payload_members_and_shapes():
    p = live.parse_payload(payload())
    assert p["speed"].shape == (4, 4) and p["dir"].shape == (4, 4) and p["gust"].shape == (4, 4)
    assert str(p["time"].tz) == "UTC" and p["time"][0] == pd.Timestamp("2026-07-01T02:00", tz="UTC")
    assert p["speed"][1, 0] == 30 and p["gust"][3, 3] == 15  # member 1 / member 3 order kept


def test_parse_payload_without_gust_and_nulls():
    p = live.parse_payload(payload(with_gust=False))
    assert p["gust"] is None
    pl = payload()
    pl["hourly"]["wind_gusts_10m_member01"] = [None] * 4  # one member null, others fine
    p = live.parse_payload(pl)
    assert np.isnan(p["gust"][1]).all() and np.isfinite(p["gust"][0]).all()


def test_parse_payload_empty_raises():
    with pytest.raises(ValueError):
        live.parse_payload({"hourly": {"time": TIMES}})


def test_speed_dir_roundtrip_through_uv():
    from awr.crosswind import uv_to_speed_dir
    s, d = np.array([12.0, 25.0, 3.0]), np.array([10.0, 270.0, 181.0])
    s2, d2 = uv_to_speed_dir(*live.speed_dir_to_uv(s, d))
    assert np.allclose(s2, s) and np.allclose(d2, d)


def test_model_events_match_study_definitions_lemd():
    p = live.parse_payload(payload())
    res = live.model_events(p, "LEMD")
    xw_g = res["q"]["xw_g"]
    # Control gust 15 kt from 270: same as the study function applied directly.
    exp = best_crosswind(np.array([15.0]), np.array([270.0]), "LEMD")[0]
    assert xw_g[0, 1] == pytest.approx(exp, abs=1e-6)
    ev = res["events"]
    # member 1: gust 35 kt from 270 -> crosswind on the north config >> 20 kt -> E3 at 06 UTC.
    assert ev["E3"][1, 1] == 1.0 and ev["E3b"][1, 1] == 1.0
    assert ev["E3"][0, 1] == 0.0  # control: gust 15 kt
    # 02 UTC = 04 local: outside the LEMD window -> NaN for E3/E3b but not for E2.
    assert np.isnan(ev["E3"][:, 0]).all() and np.isnan(ev["E3b"][:, 0]).all()
    assert np.isfinite(ev["E2_20"][:, 0]).all()
    assert res["best_rwy"].shape == xw_g.shape


def test_model_without_gust_has_no_gust_events():
    res = live.model_events(live.parse_payload(payload(with_gust=False)), "LEMD")
    assert "E3" not in res["events"] and "E2_20" not in res["events"] and "best_rwy" not in res
    assert "E1_15" in res["events"]


def test_build_table_pools_members_and_excludes_gustless_models():
    now = pd.Timestamp("2026-07-01T05:10", tz="UTC")
    models = {"a": live.parse_payload(payload()), "nogust": live.parse_payload(payload(with_gust=False))}
    t = live.build_table(models, "LEMD", now=now, hours=9)
    # 3-hourly steps from ceil(05:10 -> 3 h grid) = 06:00 to 14:00 UTC; only 06, 09, 12 are in the payload.
    assert list(t["valid_utc"].dt.hour) == [6, 9, 12]
    assert (t["n_models"] == 1).all() and (t["n_members"] == 4).all()  # AIFS-like model not counted
    r06 = t.iloc[0]
    # members at 06 UTC gust: 15, 35, 35, 15 kt; E3 for the two 35 kt gusts only.
    assert r06["P_E3"] == pytest.approx(0.5)
    assert r06["axis_P25"] == pytest.approx(0.5)
    assert r06["axis_p10"] <= r06["axis_p50"] <= r06["axis_p90"]
    assert r06["axis_rwy"] != "" and r06["arr_rwy"] != "" and r06["dep_rwy"] != ""
    r09 = t.iloc[1]  # gusts 15, 35, 15, 15
    assert r09["P_E3"] == pytest.approx(0.25)


def test_build_table_lemd_outside_window_is_nan_but_lemg_not():
    pl = payload()
    pl["hourly"]["time"] = ["2026-07-01T03:00", "2026-07-01T06:00", "2026-07-01T09:00", "2026-07-01T12:00"]
    models = {"a": live.parse_payload(pl)}
    now = pd.Timestamp("2026-07-01T02:10", tz="UTC")
    t = live.build_table(models, "LEMD", now=now, hours=4)  # steps 03:00 (local 05, outside) and 06:00
    assert list(t["valid_utc"].dt.hour) == [3, 6]
    assert np.isnan(t.iloc[0]["P_E3"]) and np.isnan(t.iloc[0]["P_E3b"])
    assert np.isfinite(t.iloc[0]["axis_P20"]) and np.isfinite(t.iloc[1]["P_E3"])
    t2 = live.build_table(models, "LEMG", now=now, hours=4)
    assert PREFERENTIAL["LEMG"].local_window is None and np.isfinite(t2.iloc[0]["P_E3"])
    assert "n/a" in live.format_table(t, "LEMD")


class _Resp:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class _Session:
    def __init__(self, statuses):
        self.statuses, self.calls = list(statuses), 0

    def get(self, url, params=None, timeout=None):
        self.calls += 1
        code = self.statuses.pop(0)
        return _Resp(code, payload() if code == 200 else None)


def test_fetch_retries_on_429_then_succeeds():
    sleeps = []
    s = _Session([429, 200])
    out = live.fetch_model("LEMD", "gfs025", session=s, sleep=sleeps.append)
    assert s.calls == 2 and sleeps == [live.RETRY_429_S] and "hourly" in out


def test_fetch_params():
    p = live.build_params("LEMD", "ecmwf_ifs025")
    assert p["wind_speed_unit"] == "kn" and p["models"] == "ecmwf_ifs025" and p["cell_selection"] == "nearest"
    assert p["latitude"] == pytest.approx(40.4719) and p["hourly"].count(",") == 2


def test_run_skips_failed_model_and_reports(capsys):
    now = pd.Timestamp("2026-07-01T05:10", tz="UTC")
    # first model OK, second fails with 500, the rest 200
    s = _Session([200, 500] + [200] * (len(live.MODELS) - 2))
    rc = live.run("LEMD", 9, None, session=s, sleep=lambda _: None, now=now)
    out = capsys.readouterr().out
    assert rc == 0 and "SKIPPED" in out and live.MODELS[1] in out
    assert "NOT CALIBRATED" in out and "docs/crosswind.md" in out


def one_member(speed, direction, gust, t="2026-07-01T09:00"):
    return {"hourly": {"time": [t], "wind_speed_10m": [speed], "wind_direction_10m": [direction],
                       "wind_gusts_10m": [gust]}}


def test_role_columns_respect_role_and_tailwind_cap():
    """LEMD 270 deg / 28 kt: axis minimum is arrival-only 32 (22 kt) but the best eligible
    departure end with tailwind <= 10 kt is 36 (28 kt); 14L/R (tailwind 17 kt) are excluded."""
    p = live.parse_payload(one_member(28, 270, 28))
    res = live.model_events(p, "LEMD")
    assert res["best_rwy"][0, 0] in {"32L", "32R", "14L", "14R"}
    assert res["q"]["xw_g"][0, 0] == pytest.approx(22.1, abs=0.1)
    assert res["xw_role"]["A"][0, 0] == pytest.approx(22.1, abs=0.1)
    assert res["rwy_role"]["A"][0, 0] in {"32L", "32R"}
    assert res["xw_role"]["D"][0, 0] == pytest.approx(28.0, abs=0.1)
    assert res["rwy_role"]["D"][0, 0] in {"36L", "36R"}
    t = live.build_table({"a": p}, "LEMD", now=pd.Timestamp("2026-07-01T08:30", tz="UTC"), hours=2)
    r = t.iloc[0]
    assert r["axis_P20"] == 1 and r["arr_P20"] == 1 and r["arr_P25"] == 0
    assert r["dep_P25"] == 1 and r["dep_p50"] == pytest.approx(28.0, abs=0.1)
    assert r["arr_noelig"] == 0 and r["dep_noelig"] == 0


def test_role_with_no_eligible_end_is_flagged():
    """LEMD wind from 70 deg at 40 kt: every arrival end (32L/R, 18L/R) has a 12-14 kt tailwind."""
    p = live.parse_payload(one_member(40, 70, 40))
    res = live.model_events(p, "LEMD")
    assert res["noelig"]["A"][0, 0] and np.isnan(res["xw_role"]["A"][0, 0])
    assert not res["noelig"]["D"][0, 0] and np.isfinite(res["xw_role"]["D"][0, 0])
    t = live.build_table({"a": p}, "LEMD", now=pd.Timestamp("2026-07-01T08:30", tz="UTC"), hours=2)
    r = t.iloc[0]
    assert r["arr_noelig"] == 1.0 and np.isnan(r["arr_p50"]) and r["dep_noelig"] == 0.0
    out = live.format_table(t, "LEMD")
    assert "no eligible end" in out and "A100%" in out


def test_member_with_missing_speed_or_direction_but_finite_gust_is_excluded():
    pl = {"hourly": {"time": ["2026-07-01T09:00"],
                     "wind_speed_10m": [10, None, 10], "wind_direction_10m": [270, 270, None],
                     "wind_gusts_10m": [40, 40, 40]}}
    # members as separate columns
    h = {"time": ["2026-07-01T09:00"], "wind_speed_10m": [10], "wind_direction_10m": [270], "wind_gusts_10m": [40],
         "wind_speed_10m_member01": [None], "wind_direction_10m_member01": [270], "wind_gusts_10m_member01": [40],
         "wind_speed_10m_member02": [10], "wind_direction_10m_member02": [None], "wind_gusts_10m_member02": [40]}
    p = live.parse_payload({"hourly": h})
    res = live.model_events(p, "LEMD")
    assert np.isfinite(res["q"]["xw_g"][0, 0]) and np.isnan(res["q"]["xw_g"][1:, 0]).all()
    for e in ("E2_20", "E2_25", "E3", "E3b"):
        assert np.isnan(res["events"][e][1:, 0]).all()
    for r in live.ROLES:
        assert np.isnan(res["xw_role"][r][1:, 0]).all() and not res["noelig"][r][1:, 0].any()
    t = live.build_table({"a": p}, "LEMD", now=pd.Timestamp("2026-07-01T08:30", tz="UTC"), hours=2)
    assert t.iloc[0]["n_members"] == 1 and t.iloc[0]["P_E3"] == 1.0 and t.iloc[0]["axis_P25"] == 1.0
    assert pl  # payload shape documented above


def test_header_mentions_unverified_models_and_labels():
    for site in ("LEMD", "LEMG"):
        h = live.header(site)
        assert "NOT CALIBRATED" in h and "ICON-EU-EPS" in h and "UKMO" in h and "NO verification history" in h
        assert "AIP wind criterion for the preferential configuration exceeded" in h
        assert "best-axis crosswind" in h and "geometric minimum" in h
    assert "36L/36R" in live.header("LEMD")


def test_header_skill_numbers_match_phase1_results():
    """The verification lines of the banner are copied from results/phase1: keep them in step."""
    from pathlib import Path

    res = Path(__file__).resolve().parent.parent / "results" / "phase1"
    if not (res / "metrics.csv").is_file():
        pytest.skip("no phase-1 results")
    m = pd.read_csv(res / "metrics.csv")
    oc = pd.read_csv(res / "observed_event_counts.csv").set_index(["site", "event"])

    def ci(site, event, sample, system):
        r = m[(m["site"] == site) & (m["event"] == event) & (m["sample"] == sample) & (m["system"] == system)
              & (m["block"] == "all")].iloc[0]
        return f"{r['bss']:+.2f} [{r['bss_lo']:+.2f}, {r['bss_hi']:+.2f}]", r

    for site in ("LEMD", "LEMG"):
        h = " ".join(live.header(site).split())
        for site2, event, sample, system in (("LEMG", "E3", "gefs_long", "gefs_raw"), ("LEMG", "E3", "common", "pool_raw"),
                                             ("LEMD", "E3", "gefs_long", "gefs_raw"), ("LEMD", "E3", "common", "pool_raw"),
                                             ("LEMD", "E2_20", "common", "pool_raw")):
            assert ci(site2, event, sample, system)[0] in h, (site2, event, sample, system)
        assert f"AUC {ci('LEMD', 'E3', 'gefs_long', 'gefs_raw')[1]['auc']:.2f}" in h
        rates = [f"{oc.loc[('LEMG', e), 'verif_period_rate']:.1%}".replace("%", " %") for e in ("E2_20", "E2_25")]
        assert f"({rates[0].replace(' %', '')} % / {rates[1]})" in h
        assert "provisional" not in h
