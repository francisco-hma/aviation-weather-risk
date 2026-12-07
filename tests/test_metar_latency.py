"""The phase-8 METAR latency logger: times only, idempotent, failures logged, and a LAT_METAR no measurement changes."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from awr import metar_latency as ml
from awr.nowcast.asof import LAT_METAR

OBS = 1796250600  # 2026-12-02T22:30:00Z


def body(*reports: dict) -> bytes:
    return json.dumps(list(reports)).encode()


def rep(icao="LEMD", obs=OBS, receipt="2026-12-02T22:36:07.933Z", typ="METAR", raw="METAR LEMD 022230Z 00000KT CAVOK 05/M01 Q1030"):
    return {"icaoId": icao, "obsTime": obs, "reportTime": "2026-12-02T22:30:00.000Z", "receiptTime": receipt,
            "metarType": typ, "rawOb": raw, "temp": 5, "visib": "6+", "wspd": 0}


def at(h, m):
    return lambda: datetime(2026, 12, 2, h, m, tzinfo=UTC)


def test_only_times_are_written_and_a_report_is_logged_once(tmp_path):
    root = ml.latency_root(tmp_path)
    r1 = ml.log_once(root, fetch=lambda: (200, body(rep())), now=at(22, 40))
    r2 = ml.log_once(root, fetch=lambda: (200, body(rep())), now=at(22, 50))
    assert (r1["new"], r2["new"]) == (1, 0)
    lines = (root / "2026-12-02.jsonl").read_text().splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert set(row) == {"icao", "obs_time", "report_time", "receipt_time", "metar_type", "cor", "first_seen"}
    assert row["obs_time"] == "2026-12-02T22:30:00Z" and row["first_seen"] == "2026-12-02T22:40:00Z"
    text = (root / "2026-12-02.jsonl").read_text()
    for weather in ("CAVOK", "Q1030", "visib", "temp", "rawOb"):
        assert weather not in text


def test_a_correction_is_flagged_and_left_out_of_the_report(tmp_path):
    root = ml.latency_root(tmp_path)
    ml.log_once(root, fetch=lambda: (200, body(rep(), rep(receipt="2026-12-02T23:30:00Z", raw="METAR COR LEMD 022230Z"))), now=at(23, 35))
    rows = [json.loads(x) for x in (root / "2026-12-02.jsonl").read_text().splitlines()]
    assert sorted(r["cor"] for r in rows) == [False, True]
    assert ml.report(root)["receipt_minus_obs_min"]["n"] == 1


def test_a_failure_is_logged_with_its_cause_and_writes_no_report(tmp_path):
    root = ml.latency_root(tmp_path)
    run = ml.log_once(root, fetch=lambda: (429, b""), now=at(22, 40))
    assert run["status"] == "failed" and "429" in run["cause"]
    assert not list(root.glob("????-??-??.jsonl"))
    assert ml.report(root)["runs_failed"] == 1


def test_report_publishes_what_was_measured_and_the_value_stays_fixed(tmp_path):
    """Amendment A1.1: receipts 6 and 23 min after the observation are reported; LAT_METAR stays at 10 min."""
    assert timedelta(minutes=ml.LAT_METAR_MIN) == LAT_METAR
    root = ml.latency_root(tmp_path)
    ml.log_once(root, fetch=lambda: (200, body(rep(), rep(icao="GCXO", receipt="2026-12-02T22:53:00Z"))), now=at(23, 0))
    r = ml.report(root)
    assert r["lat_metar_min"] == 10 and r["days"] == 1 and r["receipt_minus_obs_min"]["p99"] == 23.0
    assert r["by_airport"]["GCXO"]["p99"] == 23.0
    assert not {k for k in r if "rule" in k or k == "enough_days"}
