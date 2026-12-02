"""Hourly capture of the official TAF of the 12 airports of the prospective window (amendment E-7).

One run = ONE request to the public API of the Aviation Weather Center (all the ids together):

    GET https://aviationweather.gov/api/data/taf?ids=LEMD,LEMG,...&format=json

The JSON already carries the raw TAF text of every report (``rawTAF``), ``issueTime`` and the validity, so a second
request in ``format=raw`` would add nothing and would double the load (the API asks for few and spaced requests; its
limit is 100 per minute and the database keeps only 30 days, hence this archive).  No key, no account, a generic
User-Agent with no name and no e-mail.

What is stored, under ``$AWR_DATA_DIR/taf/YYYY/MM/DD/``:

* ``HH.json``: one file per UTC hour of retrieval.  It keeps the response body EXACTLY as received (``body``, a text
  string whose SHA-256 is ``body_sha256``), the UTC retrieval time, and, for convenience, ``tafs``: ``icao``,
  ``issue_time``, ``valid_from``, ``valid_to`` and ``raw`` (the text) of each report.  Nothing is decoded or fixed.
  A file is written once and never replaced.
* ``lost.jsonl``: the registry of lost hours, one line each, with the cause.  A lost hour is NEVER rebuilt later: a TAF
  retrieved afterwards would not prove what was available at that time.  Hours in which no run happened (machine
  asleep or off) are written down as ``no_run`` by the next run.
* ``manifest.json``: SHA-256 of every file of the day and the lost hours.  A hash already written is never recomputed:
  a file that no longer matches is reported by ``verify`` as modified.

The run is idempotent: an hour with a file, or with a lost entry, is closed.  The retries are few and spaced
(``RETRY_WAITS_S``); a 429 or any 4xx is not retried.

This module decodes NOTHING of the TAF groups: the decoding and the comparison are fixed in
``docs/taf_comparison_protocol.md`` and run only at the opening of the window.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import time
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import requests

import awr  # noqa: F401  (sets SSL_CERT_FILE)
from awr.config import DATA_DIR

AIRPORTS = ("LEMD", "LEMG", "LEBL", "LEPA", "LEAL", "GCLP", "GCTS", "GCXO", "LEVC", "LEZL", "LEBB", "LEIB")
API_URL = "https://aviationweather.gov/api/data/taf"
USER_AGENT = "taf-archive-client/1.0"
PARAMS = {"ids": ",".join(AIRPORTS), "format": "json"}
TIMEOUT_S = 30
RETRY_WAITS_S = (30, 120)  # 3 attempts at most per hour
SCHEMA = "awr-taf-capture-v1"
TAF_DIR_NAME = "taf"
REQUIRED_KEYS = ("icaoId", "issueTime", "rawTAF", "validTimeFrom", "validTimeTo")

Fetcher = Callable[[], tuple[int, bytes]]


class TafCaptureError(RuntimeError):
    """The response or the archive does not hold what the capture needs."""


class _Retry(Exception):  # noqa: N818
    """Internal: this attempt failed in a way worth one more try."""


@dataclass(frozen=True)
class TafReport:
    """One TAF as the API returned it (text and times untouched)."""

    icao: str
    issue_time: str
    valid_from: int
    valid_to: int
    raw: str
    db_pop_time: str | None = None
    bulletin_time: str | None = None

    def as_dict(self) -> dict:
        return {
            "icao": self.icao, "issue_time": self.issue_time, "valid_from": self.valid_from,
            "valid_to": self.valid_to, "raw": self.raw, "db_pop_time": self.db_pop_time,
            "bulletin_time": self.bulletin_time,
        }


@dataclass(frozen=True)
class CaptureResult:
    status: str  # captured | already_captured | slot_closed | lost | locked
    slot: str
    path: Path | None = None
    cause: str | None = None
    missing_ids: tuple[str, ...] = ()
    gaps: int = 0


# --------------------------------------------------------------------------- helpers
def iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def slot_of(t: datetime) -> datetime:
    """The UTC hour a retrieval belongs to."""
    return t.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def taf_root(data_dir: Path | str = DATA_DIR) -> Path:
    return Path(data_dir) / TAF_DIR_NAME


def day_dir(root: Path, slot: datetime) -> Path:
    return root / f"{slot:%Y}" / f"{slot:%m}" / f"{slot:%d}"


def slot_path(root: Path, slot: datetime) -> Path:
    return day_dir(root, slot) / f"{slot:%H}.json"


def _slot_from_file(path: Path) -> datetime:
    return datetime(int(path.parent.parent.parent.name), int(path.parent.parent.name), int(path.parent.name),
                    int(path.stem), tzinfo=UTC)


def write_new(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` ONLY if it does not exist (hard link: atomic and never replaces)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    try:
        os.link(tmp, path)
    except FileExistsError as e:
        raise TafCaptureError(f"{path} already exists; captures are never replaced") from e
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def _lock(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    with open(root / ".lock", "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


# --------------------------------------------------------------------------- parser
def parse_response(body: str | bytes) -> list[TafReport]:
    """Validate the API JSON and return its reports, in the order received.

    Raises ``TafCaptureError`` if it is not a JSON list of reports with the keys the comparison needs.  An empty list
    is a failure (a valid request that returned nothing is not a capture).
    """
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError) as e:
        raise TafCaptureError(f"not JSON: {type(e).__name__}") from e
    if not isinstance(data, list) or not data:
        raise TafCaptureError("the JSON is not a non-empty list")
    out = []
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            raise TafCaptureError(f"entry {i} is not an object")
        missing = [k for k in REQUIRED_KEYS if item.get(k) in (None, "")]
        if missing:
            raise TafCaptureError(f"entry {i} lacks {missing}")
        if not isinstance(item["rawTAF"], str) or not item["rawTAF"].startswith("TAF"):
            raise TafCaptureError(f"entry {i}: rawTAF does not start with TAF")
        out.append(TafReport(
            icao=str(item["icaoId"]), issue_time=str(item["issueTime"]), valid_from=int(item["validTimeFrom"]),
            valid_to=int(item["validTimeTo"]), raw=item["rawTAF"], db_pop_time=item.get("dbPopTime"),
            bulletin_time=item.get("bulletinTime"),
        ))
    return out


def missing_ids(reports: Iterable[TafReport], expected: Iterable[str] = AIRPORTS) -> tuple[str, ...]:
    got = {r.icao for r in reports}
    return tuple(a for a in expected if a not in got)


# --------------------------------------------------------------------------- network
def http_fetch() -> tuple[int, bytes]:
    """The ONE real request: status and body.  Network errors propagate as ``requests.RequestException``."""
    r = requests.get(API_URL, params=PARAMS, headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
                     timeout=TIMEOUT_S)
    return r.status_code, r.content


def _attempt(fetch: Fetcher) -> tuple[bytes, list[TafReport]]:
    """One attempt.  Returns (body, reports) or raises ``_Retry`` (worth another try) / ``TafCaptureError`` (final)."""
    try:
        status, body = fetch()
    except requests.RequestException as e:
        raise _Retry(f"network:{type(e).__name__}") from e
    if status == 200:
        try:
            return body, parse_response(body)
        except TafCaptureError as e:
            raise _Retry(f"bad_payload:{e}") from e
    if status >= 500:
        raise _Retry(f"http_{status}")
    # 204 (valid request, nothing returned), 400/403/404 (ours to fix) and 429 (must not insist): final.
    raise TafCaptureError(f"http_{status}")


# --------------------------------------------------------------------------- registry and manifest
def _lost_path(root: Path, slot: datetime) -> Path:
    return day_dir(root, slot) / "lost.jsonl"


def read_lost(root: Path, slot: datetime) -> list[dict]:
    p = _lost_path(root, slot)
    if not p.is_file():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


def record_lost(root: Path, slot: datetime, cause: str, attempts: int, now: datetime) -> None:
    """Write down a lost hour.  Never rewrites: an hour already registered keeps its first cause."""
    if any(e["slot_utc"] == iso(slot) for e in read_lost(root, slot)) or slot_path(root, slot).exists():
        return
    p = _lost_path(root, slot)
    p.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"slot_utc": iso(slot), "cause": cause, "attempts": attempts, "recorded_utc": iso(now)},
                      sort_keys=True)
    with open(p, "a") as fh:
        fh.write(line + "\n")
    update_manifest(root, slot, now)


def update_manifest(root: Path, slot: datetime, now: datetime) -> dict:
    """(Re)write ``manifest.json`` of the slot's day: the hashes already written are kept, new files are added."""
    d = day_dir(root, slot)
    mpath = d / "manifest.json"
    old = json.loads(mpath.read_text()) if mpath.is_file() else {"files": {}}
    files = dict(old["files"])
    for f in sorted(d.glob("[0-2][0-9].json")):
        files.setdefault(f.name, sha256_file(f))  # a recorded hash is never replaced
    lost = read_lost(root, slot)
    lp = _lost_path(root, slot)
    man = {
        "schema": SCHEMA, "date": f"{slot:%Y-%m-%d}", "files": dict(sorted(files.items())), "lost": lost,
        "lost_jsonl_sha256": sha256_file(lp) if lp.is_file() else None, "updated_utc": iso(now),
    }
    tmp = mpath.with_name(f".manifest.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(man, indent=1, sort_keys=True) + "\n")
    os.replace(tmp, mpath)
    return man


def _existing_slots(root: Path) -> set[datetime]:
    slots = {_slot_from_file(p) for p in root.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9]/[0-9][0-9]/[0-2][0-9].json")}
    for p in root.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9]/[0-9][0-9]/lost.jsonl"):
        slots |= {datetime.strptime(json.loads(line)["slot_utc"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
                  for line in p.read_text().splitlines() if line.strip()}
    return slots


def register_gaps(root: Path, upto: datetime, now: datetime) -> int:
    """Write ``no_run`` for every hour between the first archived hour and ``upto`` (exclusive) with no file and no
    entry.  They are never filled: nobody asked for the TAF at that hour, so it cannot be proven afterwards."""
    slots = _existing_slots(root)
    if not slots:
        return 0
    n = 0
    t = min(slots)
    while t < upto:
        if t not in slots:
            record_lost(root, t, "no_run: no capture was attempted in this hour (machine off or asleep)", 0, now)
            n += 1
        t += timedelta(hours=1)
    return n


# --------------------------------------------------------------------------- the capture
def capture_once(
    root: Path | None = None,
    fetch: Fetcher = http_fetch,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> CaptureResult:
    """Capture the TAF of this UTC hour, once.  See the module docstring for the rules."""
    root = taf_root() if root is None else Path(root)
    t0 = now()
    slot = slot_of(t0)
    with _lock(root) as got:
        if not got:
            return CaptureResult("locked", iso(slot))
        gaps = register_gaps(root, slot, t0)
        path = slot_path(root, slot)
        if path.exists():
            return CaptureResult("already_captured", iso(slot), path, gaps=gaps)
        if any(e["slot_utc"] == iso(slot) for e in read_lost(root, slot)):
            return CaptureResult("slot_closed", iso(slot), gaps=gaps)
        cause = "unknown"
        attempts = 0
        for wait in (*RETRY_WAITS_S, None):
            attempts += 1
            try:
                body, reports = _attempt(fetch)
            except _Retry as e:
                cause = str(e)
                if wait is None:
                    break
                sleep(wait)
                continue
            except TafCaptureError as e:
                cause = str(e)
                break
            retrieved = now()
            doc = {
                "schema": SCHEMA, "slot_utc": iso(slot), "requested_utc": iso(t0), "retrieved_utc": iso(retrieved),
                "request": {"url": API_URL, "params": PARAMS, "user_agent": USER_AGENT},
                "http_status": 200, "attempts": attempts, "body_sha256": sha256_bytes(body),
                "missing_ids": list(missing_ids(reports)), "tafs": [r.as_dict() for r in reports],
                "body": body.decode("utf-8"),
            }
            write_new(path, (json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode())
            update_manifest(root, slot, retrieved)
            return CaptureResult("captured", iso(slot), path, missing_ids=tuple(doc["missing_ids"]), gaps=gaps)
        record_lost(root, slot, cause, attempts, now())
        return CaptureResult("lost", iso(slot), cause=cause, gaps=gaps)


# --------------------------------------------------------------------------- verification
def verify(root: Path | None = None, day: str | None = None) -> list[str]:
    """Problems found (empty list = all fine): files that no longer match the manifest, files missing from it,
    bodies that no longer match their own SHA-256, and a ``lost.jsonl`` that does not match its manifest."""
    root = taf_root() if root is None else Path(root)
    problems: list[str] = []
    for mpath in sorted(root.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9]/[0-9][0-9]/manifest.json")):
        d = mpath.parent
        if day and f"{d.parent.parent.name}-{d.parent.name}-{d.name}" != day:
            continue
        man = json.loads(mpath.read_text())
        on_disk = {f.name for f in d.glob("[0-2][0-9].json")}
        for name, h in man["files"].items():
            f = d / name
            if not f.is_file():
                problems.append(f"{f}: missing")
                continue
            if sha256_file(f) != h:
                problems.append(f"{f}: modified (SHA-256 differs from the manifest)")
                continue
            doc = json.loads(f.read_text())
            if sha256_bytes(doc["body"].encode("utf-8")) != doc["body_sha256"]:
                problems.append(f"{f}: body does not match body_sha256")
        for name in sorted(on_disk - set(man["files"])):
            problems.append(f"{d / name}: not in the manifest")
        lp = d / "lost.jsonl"
        if (sha256_file(lp) if lp.is_file() else None) != man["lost_jsonl_sha256"]:
            problems.append(f"{lp}: does not match the manifest")
    return problems
