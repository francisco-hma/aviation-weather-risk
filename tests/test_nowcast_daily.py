import math

import pandas as pd
import pytest

from awr.nowcast.asof import DailyBracket
from awr.nowcast.daily import PROB_FLOOR, interpolate_logit, published_test, rolling_b
from awr.nowcast.tramo import utc


def test_daily_logit_uses_the_run_hours():
    bracket = DailyBracket(utc("2024-01-02 09:00"), utc("2024-01-02 12:00"), 0., 1.)
    assert interpolate_logit(bracket, utc("2024-01-02 10:30")) == pytest.approx(0)
    assert interpolate_logit(bracket, bracket.left_time) == pytest.approx(math.log(PROB_FLOOR / (1 - PROB_FLOOR)))
    with pytest.raises(ValueError, match="cover"):
        interpolate_logit(bracket, utc("2024-01-02 12:01"))


def test_b_uses_the_rid_and_excludes_legacy_fog(tmp_path):
    root = tmp_path / "phase7/m3"
    root.mkdir(parents=True)
    time = utc("2023-01-01")
    pd.DataFrame({
        "icao": ["LEMD", "LEBL"], "run": [time, time], "night": [time + pd.Timedelta(days=1)] * 2,
        "v800": [10, 20],
    }).to_parquet(root / "frame_fog.parquet")
    pd.DataFrame({"rid": [1, 0], "p": [0.2, 0.9], "year": [2023, 2023]}).to_parquet(root / "pred_fog_N7.parquet")
    out = rolling_b("fog", tmp_path)
    assert out["icao"].tolist() == ["LEBL"]
    assert out["p"].tolist() == [0.2]
    assert out["fit_cut"].tolist() == [time]
    assert "v800" not in out.columns
    pd.DataFrame({"rid": [1], "p": [0.2], "year": [2024]}).to_parquet(root / "pred_fog_N7.parquet")
    with pytest.raises(ValueError, match="rolling origin"):
        rolling_b("fog", tmp_path)


def test_published_reader_keeps_only_registered_fog_event_and_night(tmp_path):
    p = tmp_path / "results/phase7/test/test_predictions.parquet"
    p.parent.mkdir(parents=True)
    time = utc("2025-01-01")
    pd.DataFrame({
        "hazard": ["fog"] * 4, "icao": ["LEBL", "LEBL", "LEZL", "LEBL"],
        "event": ["V800", "V1500", "V800", "V800"], "night": [1, 1, 1, 2],
        "init_time": [time] * 4, "valid_time": [time + pd.Timedelta(days=1)] * 4,
        "lead_h": [None] * 4, "p_A0": [0.1] * 4, "p_B": [0.2] * 4,
    }).to_parquet(p)
    out = published_test("fog", p)
    assert out["event"].tolist() == ["v800", "v800"]
    assert out["p"].tolist() == [0.1, 0.2]
    assert out["fit_cut"].tolist() == [utc("2024-07-01"), time]
