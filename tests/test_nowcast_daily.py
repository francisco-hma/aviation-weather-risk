import json
import math
from dataclasses import replace

import pandas as pd
import pyarrow.parquet as pq
import pytest

from awr.custody import NEW_AIRPORTS, CustodyError, sha256_file
from awr.nowcast import daily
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


def _daily_sources(tmp_path, frames=None):
    """Every daily source, synthetic and with an observation column ``y``, pinned in an allow-list."""
    frames = frames or {}
    for rel, columns in daily_columns().items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        frame = frames.get(rel)
        if frame is None:
            frame = pd.DataFrame({name: pd.Series(dtype=float) for name in sorted(columns)})
        frame.assign(y=1).to_parquet(path)
    allowlist = tmp_path / "dev_inputs_allowlist.json"
    allowlist.write_text(json.dumps({"files": {}}))
    pin_daily_sources(tmp_path, allowlist, tmp_path)
    return DailySources(tmp_path, allowlist, tmp_path), allowlist


def _a0(site):
    time = utc("2024-01-01")
    return pd.DataFrame({
        "init_time": [time], "valid_time": [time], "lead_h": [0], f"p_pool_cor_{wind_event(site).event_id}": [0.3],
    })


def _a0_path(site):
    return f"phase1/verif_{site}.parquet" if site == "LEMD" else f"phase7/a0/predictions_wind_{site}.parquet"


def _fog_b(icao, times, years):
    n = len(icao)
    return {
        "phase7/m3/frame_fog.parquet": pd.DataFrame({"icao": icao, "run": times, "night": times}),
        "phase7/m3/pred_fog_N7.parquet": pd.DataFrame(
            {"rid": range(n), "p": [0.1 * (i + 1) for i in range(n)], "year": years}
        ),
    }


def _no_decoding(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a rejected source was decoded")

    monkeypatch.setattr(pq, "read_table", refuse)
    monkeypatch.setattr(pd, "read_parquet", refuse)


def test_every_daily_source_is_pinned_and_gives_only_whitelisted_columns(tmp_path):
    sources, allowlist = _daily_sources(tmp_path)
    expected = {TEST_PREDICTIONS, "phase1/verif_LEMD.parquet", "phase1/verif_LEMG.parquet"}
    expected |= {f"phase7/a0/predictions_wind_{site}.parquet" for site in NEW_AIRPORTS}
    expected |= {f"phase7/m3/{name}.parquet" for name in ("frame_wind", "frame_fog", "pred_wind_V5", "pred_fog_N7")}
    assert set(daily_columns()) == expected == set(json.loads(allowlist.read_text())["daily"])
    for rel, columns in daily_columns().items():
        assert "y" not in columns
        for asked in (["y"], [min(columns), "y"], None, []):
            with pytest.raises(CustodyError, match="column"):
                sources.read(rel, asked)
    with pytest.raises(CustodyError, match="daily source"):
        sources.read("metar/LEMD.parquet", ["valid"])
    # The METAR reader, which does not filter columns, cannot open them.
    assert not expected & set(json.loads(allowlist.read_text())["files"])
    with pytest.raises(CustodyError):
        DevelopmentMetar(tmp_path, allowlist)


@pytest.mark.parametrize("site", ["LEMD", "LEBL"])
def test_wind_a0_rejects_changed_files_and_observation_columns_before_decoding(tmp_path, monkeypatch, site):
    rel = _a0_path(site)
    _, allowlist = _daily_sources(tmp_path, {rel: _a0(site)})
    out = wind_a0(site, tmp_path, allowlist)
    assert out["p"].tolist() == [0.3] and "y" not in out.columns

    _no_decoding(monkeypatch)
    with monkeypatch.context() as patch:
        spec = replace(wind_event(site), event_id="observed")  # makes wind_a0 ask for p_pool_cor_observed
        patch.setattr(daily, "wind_event", lambda _: spec)
        with pytest.raises(CustodyError, match="column"):
            wind_a0(site, tmp_path, allowlist)
    (tmp_path / rel).write_bytes(b"changed")
    with pytest.raises(CustodyError, match="SHA-256"):
        wind_a0(site, tmp_path, allowlist)
    with pytest.raises(CustodyError, match="SHA-256"):
        pin_daily_sources(tmp_path, allowlist, tmp_path)


@pytest.mark.parametrize("name", ["frame_fog", "pred_fog_N7"])
def test_rolling_b_rejects_changed_files_before_decoding(tmp_path, monkeypatch, name):
    time = utc("2023-01-01")
    _, allowlist = _daily_sources(tmp_path, _fog_b(["LEBL"], [time], [2023]))
    assert rolling_b("fog", tmp_path, allowlist)["p"].tolist() == [0.1]
    changed = tmp_path / f"phase7/m3/{name}.parquet"
    changed.write_bytes(b"changed")
    real = pq.read_table

    def only_intact(source, *args, **kwargs):
        assert source.read(4) == b"PAR1", "the changed file was decoded"
        source.seek(0)
        return real(source, *args, **kwargs)

    monkeypatch.setattr(pq, "read_table", only_intact)
    with pytest.raises(CustodyError, match="SHA-256"):
        rolling_b("fog", tmp_path, allowlist)


@pytest.mark.parametrize("constant", ["FRAME_COLUMNS", "PRED_COLUMNS"])
def test_rolling_b_cannot_ask_for_an_observation_column(tmp_path, monkeypatch, constant):
    _, allowlist = _daily_sources(tmp_path, _fog_b(["LEBL"], [utc("2023-01-01")], [2023]))
    value = getattr(daily, constant)
    changed = {**value, "fog": [*value["fog"], "y"]} if isinstance(value, dict) else [*value, "y"]
    monkeypatch.setattr(daily, constant, changed)
    decoded = []
    real = pq.read_table
    monkeypatch.setattr(pq, "read_table", lambda *a, **k: decoded.append(k["columns"]) or real(*a, **k))
    with pytest.raises(CustodyError, match="column"):
        rolling_b("fog", tmp_path, allowlist)
    assert all("y" not in columns for columns in decoded)


def test_b_uses_the_rid_and_excludes_legacy_fog(tmp_path):
    time = utc("2023-01-01")
    frames = _fog_b(["LEMD", "LEBL"], [time, time], [2023, 2023])
    frames["phase7/m3/pred_fog_N7.parquet"] = pd.DataFrame({"rid": [1, 0], "p": [0.2, 0.9], "year": [2023, 2023]})
    _, allowlist = _daily_sources(tmp_path, frames)
    out = rolling_b("fog", tmp_path, allowlist)
    assert out["icao"].tolist() == ["LEBL"]
    assert out["p"].tolist() == [0.2]
    assert out["fit_cut"].tolist() == [time]
    assert "y" not in out.columns
    frames["phase7/m3/pred_fog_N7.parquet"] = pd.DataFrame({"rid": [1], "p": [0.2], "year": [2024]})
    _, allowlist = _daily_sources(tmp_path, frames)
    with pytest.raises(ValueError, match="rolling origin"):
        rolling_b("fog", tmp_path, allowlist)


def test_rolling_b_bounds_the_input_dates_and_drops_lezl_fog(tmp_path):
    times = [utc("2024-12-31"), utc("2025-01-01"), utc("2024-12-30")]
    _, allowlist = _daily_sources(tmp_path, _fog_b(["LEBL", "LEBL", "LEZL"], times, [2024, 2025, 2024]))
    out = rolling_b("fog", tmp_path, allowlist)
    assert out["icao"].tolist() == ["LEBL"] and out["init_time"].max() < utc("2025-01-01")


def test_published_reader_keeps_only_registered_fog_event_and_night(tmp_path):
    time = utc("2025-01-01")
    published = pd.DataFrame({
        "hazard": ["fog"] * 4, "icao": ["LEBL", "LEBL", "LEZL", "LEBL"],
        "event": ["V800", "V1500", "V800", "V800"], "night": [1, 1, 1, 2],
        "init_time": [time] * 4, "valid_time": [time + pd.Timedelta(days=1)] * 4,
        "lead_h": [None] * 4, "p_A0": [0.1] * 4, "p_B": [0.2] * 4,
    })
    out = published_test("fog", _daily_sources(tmp_path, {TEST_PREDICTIONS: published})[0])
    assert out["event"].tolist() == ["v800", "v800"]
    assert out["p"].tolist() == [0.1, 0.2]
    assert out["fit_cut"].tolist() == [utc("2024-07-01"), time]


def test_fog_a0_reader_checks_the_recorded_digest_and_the_causal_cut(tmp_path):
    path = tmp_path / "phase8/daily/a0_fog.parquet"
    path.parent.mkdir(parents=True)
    frame = pd.DataFrame({"icao": ["LEBL"], "init_time": [utc("2022-07-01")], "valid_time": [utc("2022-07-02")],
                          "p": [0.1], "fit_cut": [utc("2022-07-01")], "descriptive": [False]})
    frame.to_parquet(path)
    record = tmp_path / "fog_a0.json"
    record.write_text(json.dumps({"output_sha256": sha256_file(path)}))
    out = daily.fog_a0_dev(tmp_path, record)
    assert out[["event", "series", "p"]].values.tolist() == [["v800", "A0", 0.1]]
    frame.assign(fit_cut=utc("2023-07-01")).to_parquet(path)
    with pytest.raises(CustodyError, match="SHA-256"):
        daily.fog_a0_dev(tmp_path, record)
    record.write_text(json.dumps({"output_sha256": sha256_file(path)}))
    with pytest.raises(ValueError, match="after its emission"):
        daily.fog_a0_dev(tmp_path, record)


def test_coverage_counts_scheduled_cases_and_explains_structural_absences():
    run = utc("2024-01-01")
    data = pd.DataFrame({
        "icao": "LEBL", "risk": "wind", "event": "aip_lebl_dia", "series": "A0", "init_time": run,
        "lead_h": [9, 12, 3], "p": [0.1, float("nan"), 0.5], "source": "s", "source_sha256": "h", "fit_cut": run,
    })
    table = daily.coverage_table(data).set_index(["aeropuerto", "riesgo", "serie", "periodo"])
    row = table.loc[("LEBL", "wind", "A0", "2024")]
    # 366 runs x 22 leads, only those ending in the 07-23 local window; lead 3 is not a scheduled hour
    assert 366 * 22 * 0.6 < row["casos"] < 366 * 22 * 0.72 and row["presentes"] == 1
    assert row["cobertura"] == pytest.approx(1 / row["casos"], abs=1e-4)
    absent = table[table["presentes"] == 0]
    assert absent["fuente"].eq("ausente").all() and absent["hash"].eq("").all()
    assert "vio sus etiquetas" in table.loc[("LEMD", "fog", "B", "2023"), "motivo"]
    assert "E-6" in table.loc[("LEMG", "wind", "B", "2025"), "motivo"]
    assert "descriptivo" in table.loc[("LEZL", "fog", "A0", "2023"), "motivo"]
    assert len(table) == 12 * 2 * 2 * 7
