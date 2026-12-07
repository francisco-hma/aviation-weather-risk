"""Live latency logger of MSG CLM and CTH (phase-8 plan, T3).  LAT_SAT is fixed at 20 min by amendment A1.1: what is
measured here is reported in the G0 annex and changes no value.

One run per minute.  A slot (every 15 min, all four quarters) is looked for from 12 min after its nominal time; after the 10-minute window a missing one is
asked again every 10 minutes and closed as ``not_seen`` by a search made more than 3 h after it.

The report gives every slot that was asked for a lower and an upper bound of its latency: OBSERVED (a poll missed it
and one at most 150 s later saw it), PRESENT AT THE FIRST POLL (that instant is the upper bound), and, with no upper
bound, CENSORED (missed, then seen without a bracket), UNAVAILABLE (not there when last asked), INCOMPLETE (only one
product) and UNRESOLVED (missed and never asked again).  A slot we did not ask for in its window because of our own gap
(asleep, offline, failed run) is lost data: counted and published, never a latency.  Only a slot nothing is known
about is left out: one still being looked for already counts, with no upper bound.  The catalogue publication times
never stand in for an observation.

Files under ``$AWR_DATA_DIR/phase8/latency/sat/``:

* ``slots/YYYY-MM-DD.jsonl`` (UTC day of the slot): one row per slot and product, written once: nominal time, estimated
  scan end, when the query that found it was started (``asked_at``) and when its answer came (``first_seen``), the
  previous poll that did not see it (so first_seen is only trusted when the two are close) and the publication time of
  the catalogue;
* ``downloads.jsonl`` and ``live/YYYYMMDDTHHMM.npz``: for one slot in seven (rotates over day and night) the pair is
  downloaded while fresh, timed, and the CLM/CTH windows of the 12 airports are kept for the archive comparison.
  Features are computed only to time them and are never written;
* ``attempts.jsonl``: every download attempt (a ``started`` line before it and its result after, so one killed half way
  still shows) and the selected pairs skipped for being stale or for lack of disk;
* ``runs.jsonl``: one line per run that asked the catalogue or failed.
"""
from __future__ import annotations

import fcntl
import json
import math
import shutil
import time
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
LAT_SAT_MIN = 20  # amendment A1.1; the same value as asof.LAT_SAT
PAIRS_TARGET = 48
LIVE_LIMIT_S = 90  # plan 9.3: p95 of download and features
WATCHDOG_S = 300
DAY_MIN_FRACTION = 0.5  # (†) a day counts towards the 7 when at least half of its 96 slots were determined
HOLE = timedelta(minutes=20)  # an awake logger asks at least every 15 minutes


class Watchdog(Exception):
    """A run took too long.  Not an OSError, so that urllib3 does not take it for a socket timeout and retry."""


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

    overdue = []  # missed before and older than GIVE_UP: asked once more, so that sleep is not read as absence
    for key in list(misses):
        slot_s, product = key.split("|")
        slot = parse(slot_s)
        if (slot, product) in seen:
            del misses[key]
        elif now - slot > GIVE_UP:
            overdue.append((slot, product))
    pending = pending_slots(now, seen)
    last = state.get("last_query")
    in_window = any(now - slot <= POLL_TO for slot, _ in pending)
    if not (overdue or in_window or (pending and (last is None or now - parse(last) >= LATE_EVERY))):
        return None
    pending += overdue
    client = store()
    for product in PRODUCTS:  # one at a time: if the second search fails, what the first one said is kept
        slots = [s for s, p in pending if p == product]
        if not slots:
            continue
        asked_at = clock()
        found = {i.nominal: i for i in client.search(product, min(slots), max(slots))}
        seen_at = clock()  # a slow answer counts: a sighting is when it arrives, a miss when the run was started
        for slot in slots:
            key = f"{iso(slot)}|{product}"
            item = found.get(slot)
            if item is None and now - slot > GIVE_UP:
                record(slot, product, status="not_seen", first_seen=None, published=None,
                       prior_miss_at=misses.pop(key), looked_until=iso(now))
            elif item is None:
                misses[key] = iso(now)
            else:
                record(slot, product, status="ok", asked_at=iso(asked_at), first_seen=iso(seen_at),
                       prior_miss_at=misses.pop(key, None),
                       published=iso(item.published) if item.published else None, product_id=item.id)
    state["last_query"] = iso(now)
    return new


def attempts(root: Path) -> list[dict]:
    return read_jsonl(root / "attempts.jsonl")


def _download(root: Path, store, now: datetime, rows: list[dict], fetch_pair) -> tuple[int, int]:
    """``(downloaded, failed)``.  A failed pair is tried again the next minute while it is still fresh."""
    done = {d["slot"] for d in downloads(root)}
    logged = attempts(root)
    tried = {a["slot"] for a in logged if a["status"] != "skipped"}
    skipped = {(a["slot"], a["reason"]) for a in logged if a["status"] == "skipped"}
    pairs: dict[str, dict[str, dict]] = {}
    for r in rows:
        if r.get("status") == "ok" and r.get("published") and r.get("product_id"):
            pairs.setdefault(r["slot"], {})[r["product"]] = r
    count = failures = 0

    def skip(slot_s: str, reason: str) -> None:
        if (slot_s, reason) not in skipped:
            append_jsonl(root / "attempts.jsonl", {"slot": slot_s, "status": "skipped", "reason": reason,
                                                   "at": iso(now)})

    for slot_s, pair in sorted(pairs.items()):
        slot = parse(slot_s)
        if len(done) >= MAX_PAIRS or slot_s in done or len(pair) < len(PRODUCTS) or not selected(slot):
            continue
        published = max(parse(r["published"]) for r in pair.values())
        if now - published > FRESH:
            if slot_s not in tried:
                skip(slot_s, "stale")
            continue
        if shutil.disk_usage(root).free < MIN_FREE_BYTES:
            skip(slot_s, "low_disk")
            continue
        attempt = {"slot": slot_s, "attempt": f"{slot_s}#{time.time_ns()}", "at": iso(now)}
        append_jsonl(root / "attempts.jsonl", {**attempt, "status": "started"})
        started = time.monotonic()
        try:
            windows, timing = fetch_pair(store(), {p: r["product_id"] for p, r in pair.items()})
            path = root / "live" / f"{slot:%Y%m%dT%H%M}.npz"
            path.parent.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(path, **windows)
        except Exception as e:  # noqa: BLE001 - a failed attempt is a result of the measurement
            append_jsonl(root / "attempts.jsonl", {**attempt, "status": "failed",
                                                   "total_s": round(time.monotonic() - started, 3),
                                                   "cause": f"{type(e).__name__}: {e}"[:300]})
            failures += 1
            continue
        append_jsonl(root / "downloads.jsonl", {"slot": slot_s, "downloaded_at": iso(now),
                                                "published": iso(published), **timing})
        append_jsonl(root / "attempts.jsonl", {**attempt, "status": "ok", "total_s": timing["total_s"]})
        done.add(slot_s)
        count += 1
    return count, failures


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
        def save():
            tmp = state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state))
            tmp.replace(state_path)

        try:
            rows = slot_rows(root, since=t - GIVE_UP - timedelta(days=1))
            new = _poll(root, lazy, t, rows, state, now)
            save()  # before a download that may be killed half way
            got, lost = _download(root, lazy, t, rows, fetch_pair) if fetch_pair else (0, 0)
        except Exception as e:  # noqa: BLE001 - logged with its cause; the next minute retries
            out = {"schema": SCHEMA, "at": iso(t), "status": "failed", "cause": f"{type(e).__name__}: {e}"[:300]}
            append_jsonl(root / "runs.jsonl", out)
            return out
        finally:
            save()
        if new is None and not got and not lost:
            return {"status": "idle"}
        out = {"schema": SCHEMA, "at": iso(t), "status": "ok", "new": new or 0, "pairs_downloaded": got,
               "pairs_failed": lost}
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


def _after_scan(row: dict, field: str) -> float:
    return (parse(row[field]) - parse(row["scan_end_est"])).total_seconds() / 60


def _bracketed(row: dict) -> bool:
    seen, miss = row.get("first_seen"), row.get("prior_miss_at")
    return bool(seen and miss) and parse(seen) - parse(miss) <= MAX_BRACKET


def _started_at(root: Path) -> datetime | None:
    runs = read_jsonl(root / "runs.jsonl")
    return min(parse(r["at"]) for r in runs) if runs else None


def _bounds(row: dict | None, miss: str | None, slot: datetime) -> tuple[str, float, float] | None:
    """``(kind, lower, upper)`` in minutes after the scan end for one product; None when it was never asked for."""
    def after(t: str) -> float:
        return (parse(t) - scan_end(slot)).total_seconds() / 60

    if row is None:
        return ("unresolved", after(miss), math.inf) if miss else None
    if row["status"] == "not_seen":
        return "unavailable", after(row.get("looked_until") or row["prior_miss_at"]), math.inf
    if row.get("prior_miss_at"):
        if _bracketed(row):
            return "observed", after(row["prior_miss_at"]), after(row["first_seen"])
        return "censored", after(row["prior_miss_at"]), math.inf
    # on time or not is a matter of when we asked (rows from before asked_at: when the answer came)
    late = parse(row.get("asked_at") or row["first_seen"]) - slot > POLL_TO
    return "lost" if late else "first_poll", 0.0, after(row["first_seen"])


def classify(rows: list[dict], started: datetime, now: datetime, misses: dict[str, str] | None = None) -> dict:
    """One class per slot whose window was still open when the logger started, plus any earlier one it asked for and
    missed.  ``bounds`` holds ``(lower, upper)`` of the pair for every slot that gives information; the rest is pending
    (nothing known yet) or lost to our gaps."""
    misses = misses or {}
    by_slot: dict[datetime, dict[str, dict]] = {}
    for r in rows:
        by_slot.setdefault(parse(r["slot"]), {})[r["product"]] = r
    missed = ({parse(k.split("|")[0]) for k in misses}
              | {parse(r["slot"]) for r in rows if r.get("prior_miss_at")})
    first = floor_slot(started - POLL_TO - timedelta(microseconds=1)) + SLOT
    last = max([floor_slot(now - GIVE_UP), *by_slot, *missed])
    slots = {first + i * SLOT for i in range((last - first) // SLOT + 1)} | missed
    out = {"bounds": {}, "kind": {}, "backlog": [s for s in by_slot if s not in slots], "one_product": 0}
    for slot in sorted(slots):
        pair = by_slot.get(slot, {})
        got = [g for p in PRODUCTS if (g := _bounds(pair.get(p), misses.get(f"{iso(slot)}|{p}"), slot))]
        kinds = {g[0] for g in got}
        if not kinds:
            kind = "pending" if now - slot <= GIVE_UP else "never_polled"
        elif "unavailable" in kinds:
            kind = "unavailable"
            out["one_product"] += any(r["status"] == "ok" for r in pair.values())
        elif not pair:
            kind = "unresolved"
        elif len(pair) < len(PRODUCTS):
            kind = "lost" if kinds == {"lost"} else "incomplete"
        else:  # lost only when both products were asked late and were already there
            kind = next(k for k in ("censored", "first_poll", "observed", "lost") if k in kinds)
        out["kind"][slot] = kind
        if kind not in ("pending", "never_polled", "lost"):
            upper = math.inf if kind == "incomplete" else max(g[2] for g in got)
            out["bounds"][slot] = (max(g[1] for g in got), upper)
    return out


def download_report(root: Path, now: datetime) -> dict:
    """Plan 9.3: p95 of download and features at most 90 s.  A failed or unfinished attempt never meets it."""
    logged = attempts(root)
    started = {a["attempt"]: a for a in logged if a["status"] == "started"}
    ended = {a["attempt"]: a for a in logged if a["status"] in ("ok", "failed")}
    good = {d["slot"]: d for d in downloads(root)}
    # successes written before attempts were logged
    legacy = [d for s, d in good.items() if s not in {a["slot"] for a in ended.values() if a["status"] == "ok"}]
    unfinished = [a for k, a in started.items()
                  if k not in ended and now - parse(a["at"]) > timedelta(seconds=2 * WATCHDOG_S)]
    ok = [a["total_s"] for a in ended.values() if a["status"] == "ok"] + [d["total_s"] for d in legacy]
    failed = sum(a["status"] == "failed" for a in ended.values())
    samples = ok + [math.inf] * (failed + len(unfinished))
    p95 = _pct(samples, 0.95) if samples else None
    tried = {a["slot"] for a in [*unfinished, *ended.values(), *legacy]}
    broke = {a["slot"] for a in [*unfinished, *(e for e in ended.values() if e["status"] == "failed")]}
    since = _started_at(root)
    skips = [a for a in logged if a["status"] == "skipped" and a["slot"] not in tried
             and (since is None or scan_end(parse(a["slot"])) >= since)]
    day = sum(1 for s in good if 7 <= parse(s).hour < 19)
    return {
        "attempts": len(samples), "ok": len(ok), "failed": failed, "unfinished": len(unfinished),
        "slots_attempted": len(tried), "slots_recovered": len(broke & set(good)),
        "slots_lost": len(broke - set(good)),
        "skipped_stale": len({a["slot"] for a in skips if a["reason"] == "stale"}),
        "skipped_low_disk": len({a["slot"] for a in skips if a["reason"] == "low_disk"}),
        "pairs": len(good), "target": PAIRS_TARGET, "day_07_19_utc": day, "night": len(good) - day,
        "total_s_ok": _stats(ok),
        "share_within_90s": round(sum(x <= LIVE_LIMIT_S for x in samples) / len(samples), 4) if samples else None,
        "p95_s": round(p95, 3) if p95 is not None and math.isfinite(p95) else None,
        "meets_90s": None if p95 is None else p95 <= LIVE_LIMIT_S,
        "max_rss_mb": max((d.get("rss_mb", 0) for d in good.values()), default=None),
    }


def _holes(runs: list[dict], now: datetime) -> dict:
    times = sorted(parse(r["at"]) for r in runs if r["status"] == "ok")
    gaps = [b - a for a, b in zip(times, [*times[1:], now] if times else [], strict=False) if b - a > HOLE]
    return {"over_min": int(HOLE.total_seconds() // 60), "n": len(gaps),
            "hours": round(sum(g.total_seconds() for g in gaps) / 3600, 2),
            "failed_runs": sum(r["status"] == "failed" for r in runs)}


def report(root: Path, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    rows = slot_rows(root)
    runs = read_jsonl(root / "runs.jsonl")
    started = _started_at(root) or now
    try:
        misses = json.loads((root / "state.json").read_text()).get("misses", {})
    except (FileNotFoundError, json.JSONDecodeError):
        misses = {}
    got = classify(rows, started, now, misses)
    kinds = list(got["kind"].values())
    of = {kind: [got["bounds"][s] for s, k in got["kind"].items() if k == kind and s in got["bounds"]]
          for kind in ("observed", "first_poll", "censored", "unavailable")}
    per_day: dict[str, int] = {}
    for slot, kind in got["kind"].items():
        if kind in ("observed", "first_poll", "unavailable"):
            per_day[f"{slot:%Y-%m-%d}"] = per_day.get(f"{slot:%Y-%m-%d}", 0) + 1
    days = sum(n >= DAY_MIN_FRACTION * 96 for n in per_day.values())
    pairs = list(got["bounds"].values())
    low = round(_pct([b[0] for b in pairs], 0.99), 2) if pairs else None
    high = _pct([b[1] for b in pairs], 0.99) if pairs else math.inf
    return {
        "schema": SCHEMA, "started_at": iso(started),
        "coverage": {"day_min_fraction": DAY_MIN_FRACTION, "days_counted": days,
                     "determined_slots_per_day": dict(sorted(per_day.items()))},
        "pairs": {"observed": kinds.count("observed"), "present_at_first_poll": kinds.count("first_poll"),
                  "censored": kinds.count("censored"), "unavailable": kinds.count("unavailable"),
                  "unavailable_with_one_product": got["one_product"], "incomplete": kinds.count("incomplete"),
                  "unresolved": kinds.count("unresolved"), "lost_to_our_gaps": kinds.count("lost"),
                  "never_polled": kinds.count("never_polled"), "pending": kinds.count("pending"),
                  "backlog_before_start": len(got["backlog"])},
        "pair_latency_observed_min": _stats([b[1] for b in of["observed"] + of["first_poll"]]),
        "censored_lower_bound_min": _stats([b[0] for b in of["censored"]]),
        "unavailable_looked_until_min": _stats([b[0] for b in of["unavailable"]]),
        "catalogue_published_minus_scan_end_min": {
            p: _stats([_after_scan(r, "published") for r in rows if r["product"] == p and r.get("published")])
            for p in PRODUCTS},
        "holes": _holes(runs, now),
        "downloads": download_report(root, now),
        "runs_ok": sum(r["status"] == "ok" for r in runs),
        "pair_latency_p99_min": {"lower_bounds": low,
                                 "upper_bounds": round(high, 2) if math.isfinite(high) else None},
        "lat_sat_min": LAT_SAT_MIN,
    }


def annex_counts(root: Path, cut: datetime) -> dict:
    """The satellite counts of the G0 annex (amendment A1.1), from what was logged up to ``cut``.

    ``due``: every 15 min slot of the logger, from the first one still open when it started to the last one whose scan
    end + LAT_SAT is at or before ``cut``.  ``on_time``: both products seen within LAT_SAT of the scan end; ``late``:
    one was asked for after that and was not there; ``undetermined``: the rest (not polled, or not yet resolved).
    """
    counts = dict.fromkeys(("on_time", "late", "undetermined"), 0)
    days: set[str] = set()
    started = _started_at(root)
    if started is not None and started <= cut:
        rows = {(r["slot"], r["product"]): r for r in slot_rows(root)}
        try:
            misses = json.loads((root / "state.json").read_text()).get("misses", {})
        except (FileNotFoundError, json.JSONDecodeError):
            misses = {}
        slot = floor_slot(started - POLL_TO - timedelta(microseconds=1)) + SLOT
        while scan_end(slot) + timedelta(minutes=LAT_SAT_MIN) <= cut:
            limit = scan_end(slot) + timedelta(minutes=LAT_SAT_MIN)
            seen, missed = [], []
            for product in PRODUCTS:
                row = rows.get((iso(slot), product), {})
                first = row.get("first_seen")
                seen.append(row.get("status") == "ok" and bool(first) and parse(first) <= limit)
                asked = (row.get("prior_miss_at"), row.get("looked_until"), misses.get(f"{iso(slot)}|{product}"))
                missed.append(any(t and limit < parse(t) <= cut for t in asked))
            kind = "on_time" if all(seen) else "late" if any(missed) else "undetermined"
            counts[kind] += 1
            if kind != "undetermined":
                days.add(f"{slot:%Y-%m-%d}")
            slot += SLOT
    return {"days": len(days), "due": sum(counts.values()), **counts}
