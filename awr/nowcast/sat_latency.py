"""Live latency logger of MSG CLM and CTH (phase-8 plan, T3 and §2.5: «LAT_SAT = max(20 min; measured p99)»).

One run per minute.  A slot (every 15 min: all four quarters, because which quarter the §2.5 rule picks depends on the
LAT_SAT being measured) is looked for from 12 min after its nominal time; after the 10-minute window a missing one is
asked again every 10 minutes and closed as ``not_seen`` after 3 h.

Files under ``$AWR_DATA_DIR/phase8/latency/sat/``:

* ``slots/YYYY-MM-DD.jsonl`` (UTC day of the slot): one row per slot and product, written once: nominal time, estimated
  scan end, first time this logger saw it, the previous poll that did not (so first_seen is only trusted when the two
  are close), and the publication time of the catalogue;
* ``downloads.jsonl`` and ``live/YYYYMMDDTHHMM.npz``: for one slot in seven (rotates over day and night) the pair is
  downloaded while fresh, timed, and the CLM/CTH windows of the 12 airports are kept for the archive comparison.
  Features are computed only to time them and are never written;
* ``runs.jsonl``: one line per run that asked the catalogue or failed.
"""
from __future__ import annotations

import fcntl
import json
import math
import shutil
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

from awr.config import DATA_DIR

SCHEMA = "awr-sat-latency-v1"
PRODUCTS = ("CLM", "CTH")
SLOT = timedelta(minutes=15)
SCAN = timedelta(minutes=12, seconds=30)  # estimated end of the full-disk scan after the nominal time
POLL_FROM = timedelta(minutes=12)
POLL_TO = timedelta(minutes=23)  # expected publication is about +13.5 min: 10 minutes after it
LATE_EVERY = timedelta(minutes=10)
GIVE_UP = timedelta(hours=3)
MAX_BRACKET = timedelta(seconds=150)
PAIR_EVERY = 7
MAX_PAIRS = 120
FRESH = timedelta(minutes=20)
MIN_FREE_BYTES = 2 * 1024**3
DEFAULT_LAT_MIN = 20
MIN_DAYS = 7
PAIRS_TARGET = 48


def latency_root(data_dir: Path = DATA_DIR) -> Path:
    return Path(data_dir) / "phase8" / "latency" / "sat"


def iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(UTC)


def floor_slot(t: datetime) -> datetime:
    return datetime.fromtimestamp(t.timestamp() // SLOT.total_seconds() * SLOT.total_seconds(), UTC)


def scan_end(slot: datetime) -> datetime:
    return slot + SCAN


def selected(slot: datetime) -> bool:
    return int(slot.timestamp() // SLOT.total_seconds()) % PAIR_EVERY == 0


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")


def append_row(root: Path, row: dict) -> None:
    append_jsonl(root / "slots" / f"{row['slot'][:10]}.jsonl", {"schema": SCHEMA, **row})


def slot_rows(root: Path, since: datetime | None = None) -> list[dict]:
    first = f"{since:%Y-%m-%d}" if since else ""
    return [r for p in sorted((root / "slots").glob("*.jsonl")) if p.stem >= first for r in read_jsonl(p)]


def downloads(root: Path) -> list[dict]:
    return read_jsonl(root / "downloads.jsonl")


def pending_slots(now: datetime, seen: set[tuple[datetime, str]]) -> list[tuple[datetime, str]]:
    """The (slot, product) pairs that should be published by now (or soon) and are not recorded yet."""
    out = []
    slot = floor_slot(now - POLL_FROM)
    while now - slot <= GIVE_UP:
        out += [(slot, p) for p in PRODUCTS if (slot, p) not in seen]
        slot -= SLOT
    return out


def _poll(root: Path, store, now: datetime, rows: list[dict], state: dict, clock) -> int | None:
    """Ask the catalogue if anything is due.  Returns the number of new rows, or None when it did not ask."""
    seen = {(parse(r["slot"]), r["product"]) for r in rows}
    misses: dict[str, str] = state.setdefault("misses", {})
    new = 0

    def record(slot, product, **fields):
        nonlocal new
        row = {"slot": iso(slot), "product": product, "scan_end_est": iso(scan_end(slot)), **fields}
        append_row(root, row)
        rows.append(row)
        seen.add((slot, product))
        new += 1

    for key in list(misses):
        slot_s, product = key.split("|")
        slot = parse(slot_s)
        if (slot, product) in seen:
            del misses[key]
        elif now - slot > GIVE_UP:
            record(slot, product, status="not_seen", first_seen=None, published=None, prior_miss_at=misses.pop(key))
    pending = pending_slots(now, seen)
    last = state.get("last_query")
    in_window = any(now - slot <= POLL_TO for slot, _ in pending)
    if not (in_window or (pending and (last is None or now - parse(last) >= LATE_EVERY))):
        return new or None
    found = {}
    client = store()
    for product in PRODUCTS:
        slots = [s for s, p in pending if p == product]
        if slots:
            found.update({(i.nominal, product): i for i in client.search(product, min(slots), max(slots))})
    state["last_query"] = iso(now)
    seen_at = clock()  # a slow answer counts: a sighting is when it arrives, a miss when it was asked
    for slot, product in pending:
        key = f"{iso(slot)}|{product}"
        item = found.get((slot, product))
        if item is None:
            misses[key] = iso(now)
        else:
            record(slot, product, status="ok", first_seen=iso(seen_at), prior_miss_at=misses.pop(key, None),
                   published=iso(item.published) if item.published else None, product_id=item.id)
    return new


def _download(root: Path, store, now: datetime, rows: list[dict], fetch_pair) -> int:
    done = {d["slot"] for d in downloads(root)}
    pairs: dict[str, dict[str, dict]] = {}
    for r in rows:
        if r.get("status") == "ok" and r.get("published") and r.get("product_id"):
            pairs.setdefault(r["slot"], {})[r["product"]] = r
    count = 0
    for slot_s, pair in sorted(pairs.items()):
        slot = parse(slot_s)
        if len(done) >= MAX_PAIRS or slot_s in done or len(pair) < len(PRODUCTS) or not selected(slot):
            continue
        published = max(parse(r["published"]) for r in pair.values())
        if now - published > FRESH or shutil.disk_usage(root).free < MIN_FREE_BYTES:
            continue
        windows, timing = fetch_pair(store(), {p: r["product_id"] for p, r in pair.items()})
        path = root / "live" / f"{slot:%Y%m%dT%H%M}.npz"
        path.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(path, **windows)
        append_jsonl(root / "downloads.jsonl", {"slot": slot_s, "downloaded_at": iso(now),
                                                "published": iso(published), **timing})
        done.add(slot_s)
        count += 1
    return count


def poll_once(root: Path, store: Callable, now: Callable[[], datetime] = lambda: datetime.now(UTC),
              fetch_pair: Callable | None = None) -> dict:
    """One run.  ``store`` builds the Data Store client, only when it is needed."""
    root.mkdir(parents=True, exist_ok=True)
    with open(root / ".lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"status": "busy"}
        t = now()
        client: list = []

        def lazy():
            if not client:
                client.append(store())
            return client[0]

        state_path = root / "state.json"
        try:
            state = json.loads(state_path.read_text()) if state_path.exists() else {}
        except json.JSONDecodeError:
            state = {}
        try:
            rows = slot_rows(root, since=t - GIVE_UP - timedelta(days=1))
            new = _poll(root, lazy, t, rows, state, now)
            got = _download(root, lazy, t, rows, fetch_pair) if fetch_pair else 0
        except Exception as e:  # noqa: BLE001 - logged with its cause; the next minute retries
            out = {"schema": SCHEMA, "at": iso(t), "status": "failed", "cause": f"{type(e).__name__}: {e}"[:300]}
            append_jsonl(root / "runs.jsonl", out)
            return out
        finally:
            tmp = state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state))
            tmp.replace(state_path)
        if new is None and not got:
            return {"status": "idle"}
        out = {"schema": SCHEMA, "at": iso(t), "status": "ok", "new": new or 0, "pairs_downloaded": got}
        append_jsonl(root / "runs.jsonl", out)
        return out


def _pct(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, max(0, math.ceil(q * len(s)) - 1))]


def _stats(xs: list[float]) -> dict:
    if not xs:
        return {"n": 0}
    return {"n": len(xs), "p50": round(_pct(xs, 0.5), 2), "p95": round(_pct(xs, 0.95), 2),
            "p99": round(_pct(xs, 0.99), 2), "max": round(max(xs), 2)}


def lat_rule(p99_min: float) -> int:
    return max(DEFAULT_LAT_MIN, 5 * math.ceil(p99_min / 5))


def latency_min(row: dict) -> float | None:
    """Minutes from the scan end to availability: the first sighting when a poll just before missed it, else the
    publication time of the catalogue (the Mac was asleep, offline or the logger had not started)."""
    seen, miss = row.get("first_seen"), row.get("prior_miss_at")
    when = seen if seen and miss and parse(seen) - parse(miss) <= MAX_BRACKET else row.get("published")
    if not when:
        return None
    return (parse(when) - parse(row["scan_end_est"])).total_seconds() / 60


def report(root: Path) -> dict:
    rows = slot_rows(root)
    ok = [r for r in rows if r["status"] == "ok" and "scan_end_est" in r]
    pairs: dict[str, dict[str, float]] = {}
    for r in ok:
        lat = latency_min(r)
        if lat is not None:
            pairs.setdefault(r["slot"], {})[r["product"]] = lat
    both = [max(v.values()) for v in pairs.values() if len(v) == len(PRODUCTS)]

    def of(product, field):
        return _stats([(parse(r[field]) - parse(r["scan_end_est"])).total_seconds() / 60
                       for r in ok if r["product"] == product and r.get(field)])

    def bracketed(product):
        return _stats([latency_min(r) for r in ok if r["product"] == product and r.get("prior_miss_at")
                       and parse(r["first_seen"]) - parse(r["prior_miss_at"]) <= MAX_BRACKET])

    got = downloads(root)
    day = sum(1 for d in got if 7 <= parse(d["slot"]).hour < 19)
    runs = read_jsonl(root / "runs.jsonl")
    live_days = sorted({r["slot"][:10] for r in ok if r.get("prior_miss_at")})
    out = {
        "schema": SCHEMA,
        "days_polled": len(live_days), "first_day": live_days[0] if live_days else None,
        "last_day": live_days[-1] if live_days else None, "enough_days": len(live_days) >= MIN_DAYS,
        "pairs": len(both), "not_seen": sum(1 for r in rows if r["status"] == "not_seen"),
        "pair_latency_min": _stats(both),
        "published_minus_scan_end_min": {p: of(p, "published") for p in PRODUCTS},
        "first_seen_bracketed_minus_scan_end_min": {p: bracketed(p) for p in PRODUCTS},
        "downloads": {"n": len(got), "target": PAIRS_TARGET, "day_07_19_utc": day, "night": len(got) - day,
                      "total_s": _stats([d["total_s"] for d in got]),
                      "max_rss_mb": max((d.get("rss_mb", 0) for d in got), default=None)},
        "runs_ok": sum(1 for r in runs if r["status"] == "ok"),
        "runs_failed": sum(1 for r in runs if r["status"] == "failed"),
    }
    if both:
        out["lat_sat_rule_min"] = lat_rule(_pct(both, 0.99))
    return out
