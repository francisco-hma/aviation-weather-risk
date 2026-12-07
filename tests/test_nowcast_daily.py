import json
import math

import pandas as pd
import pytest

from awr.custody import CustodyError
from awr.nowcast.asof import DailyBracket
from awr.nowcast.custody import (
    TEST_PREDICTIONS,
    DailySources,
    DevelopmentMetar,
    daily_columns,
    pin_daily_sources,
)
from awr.nowcast.daily import PROB_FLOOR, interpolate_logit, published_test, rolling_b, wind_a0
from awr.nowcast.labels import wind_event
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


def _daily_sources(tmp_path, published):
    """Synthetic daily sources, each with an observation column ``y``, pinned in an allow-list."""
    time = utc("2025-01-01")
    path = tmp_path / TEST_PREDICTIONS
    path.parent.mkdir(parents=True)
    published.assign(y=1).to_parquet(path)
    for site in ("LEMD", "LEMG"):
        verif = tmp_path / f"phase1/verif_{site}.parquet"
        verif.parent.mkdir(exist_ok=True)
        pd.DataFrame({
            "init_time": [time], "valid_time": [time], "lead_h": [0],
            f"p_pool_cor_{wind_event(site).event_id}": [0.3], "y": [1],
        }).to_parquet(verif)
    allowlist = tmp_path / "dev_inputs_allowlist.json"
    allowlist.write_text(json.dumps({"files": {}}))
    pin_daily_sources(tmp_path, allowlist, tmp_path)
    return DailySources(tmp_path, allowlist, tmp_path), allowlist


def test_daily_sources_only_give_whitelisted_columns_of_pinned_files(tmp_path):
    sources, allowlist = _daily_sources(tmp_path, pd.DataFrame({"icao": ["LEBL"]}))
    assert set(daily_columns()) == {TEST_PREDICTIONS, "phase1/verif_LEMD.parquet", "phase1/verif_LEMG.parquet"}
    assert sources.read(TEST_PREDICTIONS, ["icao"]).columns.tolist() == ["icao"]
    for rel in daily_columns():
        for columns in (["y"], ["init_time", "y"], None, []):
            with pytest.raises(CustodyError, match="column"):
                sources.read(rel, columns)
    with pytest.raises(CustodyError, match="daily source"):
        sources.read("metar/LEMD.parquet", ["valid"])
    assert wind_a0("LEMD", tmp_path, allowlist)["p"].tolist() == [0.3]
    # The METAR reader, which does not filter columns, cannot open them.
    assert not set(daily_columns()) & set(json.loads(allowlist.read_text())["files"])
    with pytest.raises(CustodyError):
        DevelopmentMetar(tmp_path, allowlist)
    (tmp_path / "phase1/verif_LEMD.parquet").write_bytes(b"changed")
    with pytest.raises(CustodyError, match="SHA-256"):
        wind_a0("LEMD", tmp_path, allowlist)
    with pytest.raises(CustodyError, match="SHA-256"):
        pin_daily_sources(tmp_path, allowlist, tmp_path)


def test_rolling_b_bounds_the_input_dates_and_drops_lezl_fog(tmp_path):
    root = tmp_path / "phase7/m3"
    root.mkdir(parents=True)
    times = [utc("2024-12-31"), utc("2025-01-01"), utc("2024-12-30")]
    pd.DataFrame({"icao": ["LEBL", "LEBL", "LEZL"], "run": times, "night": times}).to_parquet(root / "frame_fog.parquet")
    pd.DataFrame({"rid": [0, 1, 2], "p": [0.1, 0.2, 0.3], "year": [2024, 2025, 2024]}).to_parquet(
        root / "pred_fog_N7.parquet"
    )
    out = rolling_b("fog", tmp_path)
    assert out["icao"].tolist() == ["LEBL"] and out["init_time"].max() < utc("2025-01-01")


def test_published_reader_keeps_only_registered_fog_event_and_night(tmp_path):
    time = utc("2025-01-01")
    published = pd.DataFrame({
        "hazard": ["fog"] * 4, "icao": ["LEBL", "LEBL", "LEZL", "LEBL"],
        "event": ["V800", "V1500", "V800", "V800"], "night": [1, 1, 1, 2],
        "init_time": [time] * 4, "valid_time": [time + pd.Timedelta(days=1)] * 4,
        "lead_h": [None] * 4, "p_A0": [0.1] * 4, "p_B": [0.2] * 4,
    })
    out = published_test("fog", _daily_sources(tmp_path, published)[0])
    assert out["event"].tolist() == ["v800", "v800"]
    assert out["p"].tolist() == [0.1, 0.2]
    assert out["fit_cut"].tolist() == [utc("2024-07-01"), time]
