"""Live METAR latency logger for phase 8 (plan T3).  LAT_METAR is fixed at 10 min by amendment A1.1: what is measured
here is reported in the G0 annex and changes no value.

One run = ONE request to the public API of the Aviation Weather Center (all the ids together, the last 2 hours):

    GET https://aviationweather.gov/api/data/metar?ids=LEMD,LEMG,...&format=json&hours=2

What is stored is TIMES ONLY, never the weather: ``icao``, ``obs_time`` (the observation time), ``report_time``,
``receipt_time`` (when AWC received it), ``metar_type`` (METAR or SPECI), ``cor`` (a correction) and ``first_seen``
(the UTC time this logger first saw the report).  The report text and its decoded fields are not written, so this log
holds no label of any test or window (phase-8 exposure register, item 4: «no-man's land, never scored»).

Files, under ``$AWR_DATA_DIR/phase8/latency/metar/``:

* ``YYYY-MM-DD.jsonl`` (UTC day of the observation): one line per report, appended once (a report already logged,
  same icao, observation time, type, correction and receipt time, is not written again);
* ``runs.jsonl``: one line per run, ``ok`` with the number of new reports, or ``failed`` with its cause.

No key, no account, a generic User-Agent with no name and no e-mail.  Run every 10 minutes: 6 requests an hour.
"""
from __future__ import annotations

import fcntl
import json
import math
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import requests

import awr  # noqa: F401  (sets SSL_CERT_FILE)
from awr.config import DATA_DIR
from awr.taf_capture import AIRPORTS

API_URL = "https://aviationweather.gov/api/data/metar"
USER_AGENT = "metar-latency-client/1.0"
PARAMS = {"ids": ",".join(AIRPORTS), "format": "json", "hours": 2}
TIMEOUT_S = 30
CAPTURE_EVERY_S = 600  # StartInterval of scripts/launchd/com.francisco.awr-metar-latency.plist
SCHEMA = "awr-metar-latency-v1"
LAT_METAR_MIN = 10  # amendment A1.1; the same value as asof.LAT_METAR

Fetcher = Callable[[], tuple[int, bytes]]


def latency_root(data_dir: Path = DATA_DIR) -> Path:
    return Path(data_dir) / "phase8" / "latency" / "metar"


def _fetch() -> tuple[int, bytes]:
    r = requests.get(API_URL, params=PARAMS, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT_S)
    return r.status_code, r.content


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_time(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(UTC)


def records(body: bytes, seen_at: datetime) -> list[dict]:
    """The times of every report in an API response; the weather is dropped here."""
    out = []
    for m in json.loads(body):
        raw = m.get("rawOb") or ""
        out.append({
            "icao": m["icaoId"],
            "obs_time": _iso(datetime.fromtimestamp(int(m["obsTime"]), UTC)),
            "report_time": _iso(_parse_time(m["reportTime"])) if m.get("reportTime") else None,
            "receipt_time": _iso(_parse_time(m["receiptTime"])) if m.get("receiptTime") else None,
            "metar_type": m.get("metarType"),
            "cor": " COR " in f" {raw} ",
            "first_seen": _iso(seen_at),
        })
    return out


def _key(r: dict) -> tuple:
    return (r["icao"], r["obs_time"], r["metar_type"], r["cor"], r["receipt_time"])


@contextmanager
def _locked(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    with open(root / ".lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _append(path: Path, rows: list[dict]) -> None:
    with open(path, "a") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")


def log_once(root: Path, fetch: Fetcher = _fetch, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> dict:
    """One request; appends the reports not logged yet.  Returns the line written to runs.jsonl."""
    with _locked(root):
        t = now()
        try:
            status, body = fetch()
            if status != 200:
                raise RuntimeError(f"HTTP {status}")
            recs = records(body, t)
        except Exception as e:  # noqa: BLE001 - every failure is logged with its cause, never retried here
            run = {"schema": SCHEMA, "at": _iso(t), "status": "failed", "cause": f"{type(e).__name__}: {e}"[:300]}
            _append(root / "runs.jsonl", [run])
            return run
        new = 0
        by_day: dict[str, list[dict]] = {}
        for r in recs:
            by_day.setdefault(r["obs_time"][:10], []).append(r)
        for day, rows in sorted(by_day.items()):
            path = root / f"{day}.jsonl"
            known = {_key(x) for x in _read(path)}
            fresh = [r for r in rows if _key(r) not in known]
            _append(path, fresh)
            new += len(fresh)
        run = {"schema": SCHEMA, "at": _iso(t), "status": "ok", "reports": len(recs), "new": new}
        _append(root / "runs.jsonl", [run])
        return run


def _pct(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, math.ceil(q * len(s)) - 1))]


def report(root: Path) -> dict:
    """Latency in minutes (receipt time minus observation time; first-seen minus observation as a bound), per airport and
    overall, beside the fixed LAT_METAR.  Corrections (COR) are left out, as in the plan."""
    rows = [r for p in sorted(root.glob("????-??-??.jsonl")) for r in _read(p) if not r["cor"] and r["receipt_time"]]
    runs = _read(root / "runs.jsonl")

    def lat(r: dict, field: str) -> float:
        return (_parse_time(r[field]) - _parse_time(r["obs_time"])).total_seconds() / 60

    def stats(xs: list[float]) -> dict:
        return {"n": len(xs), "p50": round(_pct(xs, 0.5), 1), "p95": round(_pct(xs, 0.95), 1), "p99": round(_pct(xs, 0.99), 1),
                "max": round(max(xs), 1)} if xs else {"n": 0}

    rec = [lat(r, "receipt_time") for r in rows]
    days = sorted({r["obs_time"][:10] for r in rows})
    out = {
        "schema": SCHEMA,
        "lat_metar_min": LAT_METAR_MIN,
        "days": len(days), "first_day": days[0] if days else None, "last_day": days[-1] if days else None,
        "runs_ok": sum(1 for r in runs if r["status"] == "ok"), "runs_failed": sum(1 for r in runs if r["status"] == "failed"),
        "receipt_minus_obs_min": stats(rec),
        "first_seen_minus_obs_min": stats([lat(r, "first_seen") for r in rows]),
        "by_airport": {a: stats([lat(r, "receipt_time") for r in rows if r["icao"] == a]) for a in AIRPORTS},
    }
    return out


def annex_counts(root: Path, cut: datetime) -> dict:
    """The METAR counts of the G0 annex (amendment A1.1), from what was logged up to ``cut``.

    ``reports``: non-COR reports observed by the captures, one per airport, observation time and type, at its first
    receipt.  ``on_time`` / ``late``: received within / after LAT_METAR; ``undetermined``: no computable latency.
    ``captures_run`` are the successful ones, ``captures_scheduled`` one every 10 min since the first run.
    """
    received: dict[tuple, list[float]] = {}
    for path in sorted(root.glob("????-??-??.jsonl")):
        for r in _read(path):
            if r["cor"] or _parse_time(r["first_seen"]) > cut:
                continue
            latencies = received.setdefault((r["icao"], r["obs_time"], r["metar_type"]), [])
            if r["receipt_time"]:
                latencies.append((_parse_time(r["receipt_time"]) - _parse_time(r["obs_time"])).total_seconds() / 60)
    first = [min(x) for x in received.values() if x]
    runs = [r for r in _read(root / "runs.jsonl") if _parse_time(r["at"]) <= cut]
    started = min((_parse_time(r["at"]) for r in runs), default=None)
    return {
        "days": len({obs[:10] for _, obs, _ in received}), "reports": len(received),
        "on_time": sum(x <= LAT_METAR_MIN for x in first), "late": sum(x > LAT_METAR_MIN for x in first),
        "undetermined": len(received) - len(first),
        "captures_run": sum(r["status"] == "ok" for r in runs),
        "captures_scheduled": 0 if started is None else int((cut - started).total_seconds() // CAPTURE_EVERY_S) + 1,
    }
