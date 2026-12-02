"""The phase-8 METAR latency logger: times only, idempotent, failures logged, and the plan's LAT_METAR rule."""
from __future__ import annotations

import json
from datetime import UTC, datetime

from awr import metar_latency as ml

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


def test_report_applies_the_plan_rule(tmp_path):
    root = ml.latency_root(tmp_path)
    # receipts 6 and 23 minutes after the observation: p99 = 23 -> rounded up to 25; a fast set stays at the 10-minute floor
    ml.log_once(root, fetch=lambda: (200, body(rep(), rep(icao="GCXO", receipt="2026-12-02T22:53:00Z"))), now=at(23, 0))
    r = ml.report(root)
    assert r["lat_metar_rule_min"] == 25 and r["days"] == 1 and r["enough_days"] is False
    assert r["by_airport"]["GCXO"]["p99"] == 23.0
    fast = ml.latency_root(tmp_path / "fast")
    ml.log_once(fast, fetch=lambda: (200, body(rep())), now=at(22, 40))
    assert ml.report(fast)["lat_metar_rule_min"] == 10
