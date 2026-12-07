"""Logic of the satellite pilot of the phase-8 plan, §9.3 (T3): the fixed sample and the continuous week, a resumable
and cancellable batch with two flows, sustained throughput and its projection, the branch rule, the product checks and
the archive-against-live comparison (§2.2, C1)."""
from __future__ import annotations

import fcntl
import math
import signal
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, wait
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

from awr.nowcast.sat_latency import iso
from awr.taf_capture import AIRPORTS

TOTAL_SLOTS = 107424  # 2238 days at 2 slots an hour (plan §2.2)
MARGIN = 1.2
BLOCK = 48  # slots of one archive day: the stretch over which "sustained" throughput is measured
MAC_LIMIT_H = 72
LIVE_TARGET = 48
FLOWS = 2
WEEK_START = datetime(2023, 11, 6, 0, 15, tzinfo=UTC)  # a Monday of the training years
COASTAL = ("LEMG", "LEBL", "LEPA", "LEAL", "GCLP", "GCTS", "GCXO", "LEIB")  # sea inside the 7x7 CLM window
INLAND = ("LEMD", "LEZL")  # no sea inside it


def fixed_slots() -> list[datetime]:
    return [datetime(year, month, 15, hour, minute, tzinfo=UTC)
            for year in (2023, 2024) for month in (1, 3, 5, 7, 9, 11) for hour, minute in ((3, 45), (14, 15))]


def week_slots() -> list[datetime]:
    return [WEEK_START + timedelta(minutes=30 * i) for i in range(7 * 48)]


def pending(slots: list[datetime], rows: list[dict]) -> list[datetime]:
    done = {r["slot"] for r in rows if r["status"] in ("ok", "missing")}
    return [t for t in slots if iso(t) not in done]


@contextmanager
def exclusive(root: Path):
    """True when this process holds the only lock of the pilot: two runs would delete each other's work files."""
    root.mkdir(parents=True, exist_ok=True)
    with open(root / ".lock", "a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True  # the lock goes when the file is closed


def with_retries(fn: Callable, attempts: int = 3, sleep: Callable[[float], None] = time.sleep):
    """``(result, attempts used)``; the last error is raised."""
    for attempt in range(1, attempts + 1):
        try:
            return fn(), attempt
        except Exception:
            if attempt == attempts:
                raise
            sleep(5 * attempt)


def run_batch(tasks: list, work: Callable, record: Callable, pool, stop: threading.Event, flows: int = FLOWS,
              before_submit: Callable[[], None] = lambda: None) -> int:
    """Run ``work`` on every task with at most ``flows`` in flight, so a stop leaves at most that many to finish and
    nothing queued.  Returns the number submitted."""
    waiting, running, submitted = iter(tasks), set(), 0
    while True:
        while not stop.is_set() and len(running) < flows:
            before_submit()  # may wait for resources or set the stop
            task = None if stop.is_set() else next(waiting, None)
            if task is None:
                break
            running.add(pool.submit(work, task))
            submitted += 1
        if not running:
            return submitted
        finished, running = wait(running, return_when=FIRST_COMPLETED)
        for future in finished:
            record(future.result())


_STORE: list = []


def init_worker() -> None:
    """Workers ignore Ctrl-C: the parent stops submitting and lets the slot in flight finish and clean up."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)


def process_slot(task: dict) -> dict:
    """One slot from download to features, in a worker process.  The files are deleted by ``fetch_pair``."""
    from awr.nowcast.sat_store import Store
    from awr.nowcast.satellite import CLM_LAND, CLM_WATER, fetch_pair

    row = {"slot": task["slot"], "set": task["set"], "session": task["session"], "started": time.time()}

    def attempt():
        try:
            if not _STORE:
                _STORE.append(Store())
            return fetch_pair(_STORE[0], task["ids"], task["coords"], task["elevations"],
                              cache_dir=Path(task["cache_dir"]), workdir=Path(task["work_dir"]))
        except Exception:
            _STORE.clear()
            raise

    try:
        (windows, timing), used = with_retries(attempt)
    except Exception as e:  # noqa: BLE001 - recorded; a later run retries the slot
        return {**row, "status": "failed", "finished": time.time(), "cause": f"{type(e).__name__}: {e}"[:300]}
    geo = {}
    for k, site in enumerate(windows["airports"].tolist()):
        window = windows["CLM"][k]
        mid = window.shape[0] // 2
        geo[site] = [int(window[mid, mid]), int((window == CLM_LAND).sum()), int((window == CLM_WATER).sum())]
    return {**row, "status": "ok", "finished": time.time(), "attempts": used, "geo": geo, **timing}


def throughput(rows: list[dict], block: int = BLOCK) -> dict:
    """Slots per second, inside each session (a stop and a restart is not throughput): the mean and the worst stretch
    of ``block`` consecutive completions."""
    sessions: dict[str, list[float]] = {}
    for r in rows:
        if r["status"] == "ok":
            sessions.setdefault(r["session"], []).append(r["finished"])
    worst, count, seconds = None, 0, 0.0
    for times in sessions.values():
        times.sort()
        if len(times) < 2:
            continue
        count += len(times) - 1
        seconds += times[-1] - times[0]
        for i in range(len(times) - block):
            rate = block / (times[i + block] - times[i])
            worst = rate if worst is None else min(worst, rate)
    return {"block_slots": block, "worst_slots_per_s": worst, "mean_slots_per_s": count / seconds if seconds else None}


def stalls(rows: list[dict], listing_s_per_slot: float, over_s: float = 30) -> dict:
    """How much of the result is server stalls (a read that times out after 60 s and is retried inside eumdac): the
    mean-based projection if the stalled slots had gone like the rest.  A diagnostic, not the rule of §9.3."""
    quick = [r["total_s"] for r in rows if r["total_s"] < over_s]
    if not quick:
        return {"slots_over_s": over_s, "stalled": len(rows)}
    mean = sum(quick) / len(quick)
    return {"slots_over_s": over_s, "stalled": len(rows) - len(quick), "slots": len(rows),
            "share_of_slot_seconds": round(1 - sum(quick) / sum(r["total_s"] for r in rows), 3),
            "hours_mean_without_stalls": round(projection_hours(FLOWS / mean, listing_s_per_slot), 1)}


def projection_hours(worst_slots_per_s: float, listing_s_per_slot: float) -> float:
    return TOTAL_SLOTS * (1 / worst_slots_per_s + listing_s_per_slot) * MARGIN / 3600


def branch(hours: float, meets_90s: bool | None, live_n: int) -> dict:
    """Table of §9.3 with amendment E8-1: past 72 h the branch is mixed and is not decided here."""
    if hours > MAC_LIMIT_H:
        name = "mixta (E8-1): el Mac supera 72 h; pendiente de decisión, no se elige aquí"
    elif meets_90s is False:
        name = "L2 en el Mac no cumple el p95 en vivo; Kaggle (solo P1 = B) o sin satélite"
    else:
        name = "L2 en el Mac"
    final = meets_90s is not None and live_n >= LIVE_TARGET
    return {"branch": name, "status": "cumple la regla" if final else "provisional"}


def geolocation(rows: list[dict]) -> dict:
    """§9.3: with the CLM itself, every airport pixel is clear land at some slot and never water; the coastal and Canary
    windows hold water and the inland ones none."""
    seen = {a: {"clear_land": 0, "water_centre": 0, "max_water": 0} for a in AIRPORTS}
    for r in rows:
        if r["status"] != "ok":
            continue
        for site, (centre, _land, water) in r["geo"].items():
            s = seen[site]
            s["clear_land"] += centre == 1
            s["water_centre"] += centre == 0
            s["max_water"] = max(s["max_water"], water)
    failed = [a for a, s in seen.items()
              if not s["clear_land"] or s["water_centre"] or (a in COASTAL and not s["max_water"])
              or (a in INLAND and s["max_water"])]
    return {"pass": not failed, "failed": failed, "airports": seen}


def cadence(times: list[datetime]) -> dict:
    ordered = sorted(set(times))
    steps = Counter(round((b - a).total_seconds() / 60) for a, b in zip(ordered, ordered[1:], strict=False))
    return {"n": len(ordered), "steps_min": {str(k): v for k, v in sorted(steps.items())}}


def compare_windows(live: dict, archive: dict) -> dict:
    out = {}
    for name in ("CLM", "CTH"):
        a, b = np.asarray(live[name], float), np.asarray(archive[name], float)
        if a.shape != b.shape:
            raise ValueError(f"{name}: the live and archive windows differ in shape")
        same = (a == b) | (np.isnan(a) & np.isnan(b))
        out[name] = {"pixels": int(a.size), "different": int((~same).sum())}
    return out


def compare_summary(rows: list[dict]) -> dict:
    pixels = sum(p["pixels"] for r in rows for p in r["products"].values())
    different = sum(p["different"] for r in rows for p in r["products"].values())
    fraction = different / pixels if pixels else math.nan
    return {"pairs_compared": len(rows), "target": LIVE_TARGET, "lag_days": 3,
            "different_fraction": fraction if pixels else None,
            "above_1_percent": bool(fraction > 0.01) if pixels else None}
