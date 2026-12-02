"""Live METAR latency logger for the phase-8 plan (T3: «LAT_METAR = max(10 min; measured 99th percentile)», measured for
at least 7 days before G0).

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
SCHEMA = "awr-metar-latency-v1"
DEFAULT_LAT_MIN = 10  # plan §2.5: LAT_METAR = max(10 min; p99 measured), rounded up to 5 min
MIN_DAYS = 7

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
    overall, and the LAT_METAR the plan's rule would give.  Corrections (COR) are left out, as in the plan."""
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
        "days": len(days), "first_day": days[0] if days else None, "last_day": days[-1] if days else None,
        "enough_days": len(days) >= MIN_DAYS,
        "runs_ok": sum(1 for r in runs if r["status"] == "ok"), "runs_failed": sum(1 for r in runs if r["status"] == "failed"),
        "receipt_minus_obs_min": stats(rec),
        "first_seen_minus_obs_min": stats([lat(r, "first_seen") for r in rows]),
        "by_airport": {a: stats([lat(r, "receipt_time") for r in rows if r["icao"] == a]) for a in AIRPORTS},
    }
    if rec:
        out["lat_metar_rule_min"] = max(DEFAULT_LAT_MIN, 5 * math.ceil(_pct(rec, 0.99) / 5))
    return out
