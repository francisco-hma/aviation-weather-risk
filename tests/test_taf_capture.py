"""Tests of awr.taf_capture on a saved real response (tests/data/taf_sample_20261202.json); NO network request."""
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import requests

from awr import taf_capture as tc

SAMPLE = Path(__file__).parent / "data" / "taf_sample_20261202.json"
BODY = SAMPLE.read_bytes()
T0 = datetime(2026, 12, 2, 15, 7, 38, tzinfo=UTC)


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


class Fetch:
    """A scripted fetcher: each call pops the next (status, body) or raises it if it is an exception."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        o = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(o, Exception):
            raise o
        return o


def run(root, fetch, t=T0):
    return tc.capture_once(root, fetch=fetch, now=Clock(t), sleep=lambda s: None)


# --------------------------------------------------------------------------- parser
def test_parse_real_sample():
    reports = tc.parse_response(BODY)
    assert [r.icao for r in reports] == sorted(tc.AIRPORTS)
    assert tc.missing_ids(reports) == ()
    lemd = next(r for r in reports if r.icao == "LEMD")
    assert lemd.raw.startswith("TAF AMD LEMD 021213Z 0212/0318 VRB03KT 9999")
    assert lemd.issue_time == "2026-12-02T12:13:00.000Z"
    assert (lemd.valid_to - lemd.valid_from) == 30 * 3600


def test_missing_ids_reports_airports_without_taf():
    data = json.loads(BODY)
    data = [d for d in data if d["icaoId"] != "GCTS"]
    reports = tc.parse_response(json.dumps(data))
    assert tc.missing_ids(reports) == ("GCTS",)


@pytest.mark.parametrize("bad", [b"", b"<html>", b"[]", b'{"status":"error"}', b"[1]",
                                 b'[{"icaoId":"LEMD","issueTime":"x","validTimeFrom":1,"validTimeTo":2}]',
                                 b'[{"icaoId":"LEMD","issueTime":"x","validTimeFrom":1,"validTimeTo":2,"rawTAF":"METAR"}]'])
def test_parse_rejects_bad_payloads(bad):
    with pytest.raises(tc.TafCaptureError):
        tc.parse_response(bad)


def test_request_is_generic_and_single():
    assert tc.PARAMS["ids"] == ",".join(tc.AIRPORTS) and len(tc.AIRPORTS) == 12
    assert tc.PARAMS["format"] == "json"
    ua = tc.USER_AGENT.lower()
    assert "@" not in ua and "francisco" not in ua and "heras" not in ua
    assert not any(k in tc.PARAMS for k in ("key", "apikey", "token"))


# --------------------------------------------------------------------------- storage
def test_capture_stores_raw_body_and_manifest(tmp_path):
    f = Fetch((200, BODY))
    r = run(tmp_path, f)
    assert r.status == "captured" and f.calls == 1
    assert r.path == tmp_path / "2026" / "12" / "02" / "15.json"
    doc = json.loads(r.path.read_text())
    assert doc["body"].encode() == BODY and doc["body_sha256"] == tc.sha256_bytes(BODY)
    assert doc["retrieved_utc"] == "2026-12-02T15:07:38Z" and doc["slot_utc"] == "2026-12-02T15:00:00Z"
    assert doc["missing_ids"] == [] and len(doc["tafs"]) == 12
    assert doc["request"]["user_agent"] == tc.USER_AGENT
    man = json.loads((r.path.parent / "manifest.json").read_text())
    assert man["files"] == {"15.json": tc.sha256_file(r.path)} and man["lost"] == []
    assert tc.verify(tmp_path) == []


def test_idempotent_same_hour(tmp_path):
    f = Fetch((200, BODY))
    run(tmp_path, f)
    before = (tmp_path / "2026/12/02/15.json").read_bytes()
    r = run(tmp_path, f, T0 + timedelta(minutes=40))
    assert r.status == "already_captured" and f.calls == 1
    assert (tmp_path / "2026/12/02/15.json").read_bytes() == before


def test_write_new_never_replaces(tmp_path):
    p = tmp_path / "a" / "x.json"
    tc.write_new(p, b"1")
    with pytest.raises(tc.TafCaptureError):
        tc.write_new(p, b"2")
    assert p.read_bytes() == b"1" and not list(p.parent.glob(".*tmp"))


def test_missing_airport_is_recorded_in_the_file(tmp_path):
    data = [d for d in json.loads(BODY) if d["icaoId"] != "GCTS"]
    r = run(tmp_path, Fetch((200, json.dumps(data).encode())))
    assert r.status == "captured" and r.missing_ids == ("GCTS",)


# --------------------------------------------------------------------------- failures: lost, never filled
def test_failure_is_lost_with_cause_and_never_filled(tmp_path):
    f = Fetch((503, b"down"))
    r = run(tmp_path, f)
    assert r.status == "lost" and r.cause == "http_503" and f.calls == 3  # discreet retries, then give up
    lost = (tmp_path / "2026/12/02/lost.jsonl").read_text().splitlines()
    assert len(lost) == 1 and json.loads(lost[0])["cause"] == "http_503"
    assert not (tmp_path / "2026/12/02/15.json").exists()
    # the API is back later in the same hour: the slot stays closed, no second request
    g = Fetch((200, BODY))
    r2 = run(tmp_path, g, T0 + timedelta(minutes=30))
    assert r2.status == "slot_closed" and g.calls == 0 and not (tmp_path / "2026/12/02/15.json").exists()
    man = json.loads((tmp_path / "2026/12/02/manifest.json").read_text())
    assert man["lost"][0]["slot_utc"] == "2026-12-02T15:00:00Z" and man["lost_jsonl_sha256"]
    assert tc.verify(tmp_path) == []


def test_429_and_4xx_are_not_retried(tmp_path):
    for status in (429, 403, 204):
        root = tmp_path / str(status)
        f = Fetch((status, b""))
        r = run(root, f)
        assert r.status == "lost" and r.cause == f"http_{status}" and f.calls == 1


def test_network_error_then_success_retries(tmp_path):
    f = Fetch(requests.ConnectionError("boom"), (200, BODY))
    r = run(tmp_path, f)
    assert r.status == "captured" and f.calls == 2
    assert json.loads(r.path.read_text())["attempts"] == 2


def test_bad_payload_is_lost_with_cause(tmp_path):
    r = run(tmp_path, Fetch((200, b'{"status":"error"}')))
    assert r.status == "lost" and r.cause.startswith("bad_payload:")


def test_hours_without_run_are_registered_as_lost(tmp_path):
    run(tmp_path, Fetch((200, BODY)))  # 15 UTC
    r = run(tmp_path, Fetch((200, BODY)), T0 + timedelta(hours=3, minutes=1))  # 18 UTC: 16 and 17 never ran
    assert r.status == "captured" and r.gaps == 2
    lost = [json.loads(line) for line in (tmp_path / "2026/12/02/lost.jsonl").read_text().splitlines()]
    assert [e["slot_utc"] for e in lost] == ["2026-12-02T16:00:00Z", "2026-12-02T17:00:00Z"]
    assert all(e["cause"].startswith("no_run") for e in lost)
    # a later run with the API up does not fill them, and does not duplicate them
    r = run(tmp_path, Fetch((200, BODY)), T0 + timedelta(hours=4))
    assert r.gaps == 0 and not (tmp_path / "2026/12/02/16.json").exists()
    assert len((tmp_path / "2026/12/02/lost.jsonl").read_text().splitlines()) == 2
    assert tc.verify(tmp_path) == []


def test_gap_across_midnight_goes_to_each_day(tmp_path):
    run(tmp_path, Fetch((200, BODY)), datetime(2026, 12, 2, 23, 5, tzinfo=UTC))
    r = run(tmp_path, Fetch((200, BODY)), datetime(2026, 12, 3, 2, 5, tzinfo=UTC))
    assert r.gaps == 2
    assert (tmp_path / "2026/12/03/lost.jsonl").is_file() and (tmp_path / "2026/12/03/manifest.json").is_file()


# --------------------------------------------------------------------------- integrity
def test_verify_detects_modification(tmp_path):
    r = run(tmp_path, Fetch((200, BODY)))
    r.path.write_text(r.path.read_text().replace("TAF AMD LEMD", "TAF AMD LEXX"))
    problems = tc.verify(tmp_path)
    assert len(problems) == 1 and "modified" in problems[0]
    # the manifest keeps the original hash even if a later run updates it
    run(tmp_path, Fetch((200, BODY)), T0 + timedelta(hours=1))
    assert any("modified" in p for p in tc.verify(tmp_path))


def test_verify_detects_extra_file_and_lost_tampering(tmp_path):
    run(tmp_path, Fetch((503, b"")))
    (tmp_path / "2026/12/02/lost.jsonl").write_text("")
    (tmp_path / "2026/12/02/09.json").write_text("{}")
    problems = tc.verify(tmp_path)
    assert any("not in the manifest" in p for p in problems) and any("lost.jsonl" in p for p in problems)


def test_lock_held_means_no_request(tmp_path):
    with tc._lock(tmp_path) as got:
        assert got
        f = Fetch((200, BODY))
        r = run(tmp_path, f)
    assert r.status == "locked" and f.calls == 0
