"""Satellite pilot of the phase-8 plan, §9.3: 24 fixed slots and 7 consecutive days of archive (672 files), from the
listing to the features, with two flows.  Resumable: run it again after a stop and only what is missing is done.

    ~/.venvs/awr/bin/python scripts/phase8_sat_pilot.py --run      # Ctrl-C or SIGTERM stops cleanly
    ~/.venvs/awr/bin/python scripts/phase8_sat_pilot.py --report   # rewrites results/phase8/g0/pilot_report.json

Work files and rows live under ``$AWR_DATA_DIR/phase8/pilot/sat/``.  Features are computed to time them and never kept.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import shutil
import signal
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

from phase8_sat_latency import site_inputs  # noqa: E402

from awr.config import DATA_DIR  # noqa: E402
from awr.nowcast import sat_latency as sl  # noqa: E402
from awr.nowcast import sat_pilot as sp  # noqa: E402
from awr.nowcast.sat_store import Store  # noqa: E402

REPORT = REPO / "results" / "phase8" / "g0" / "pilot_report.json"
MIN_RAM_BYTES = 1.5e9


def pilot_root(data_dir: Path) -> Path:
    return Path(data_dir) / "phase8" / "pilot" / "sat"


def listing(root: Path) -> dict:
    """Product ids of every slot of the pilot.  The week is listed in one search per product (several pages)."""
    path = root / "listing.json"
    if path.exists():
        return json.loads(path.read_text())
    store = Store()
    out = {"ids": {}, "cadence": {}}
    week = sp.week_slots()
    started = time.perf_counter()
    for product in sl.PRODUCTS:
        items = store.search(product, week[0] - timedelta(minutes=15), week[-1])
        out["cadence"][product] = sp.cadence([i.nominal for i in items])
        wanted = {sl.iso(t) for t in week}
        for i in items:
            if sl.iso(i.nominal) in wanted:
                out["ids"].setdefault(sl.iso(i.nominal), {})[product] = i.id
    out["week_listing_s"] = round(time.perf_counter() - started, 2)
    for slot in sp.fixed_slots():
        for product in sl.PRODUCTS:
            for i in store.search(product, slot, slot):
                out["ids"].setdefault(sl.iso(slot), {})[product] = i.id
    root.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out))
    return out


def run(data_dir: Path) -> int:
    root = pilot_root(data_dir)
    with sp.exclusive(root) as alone:
        if not alone:
            print("another pilot run holds the lock: not started", file=sys.stderr)
            return 2
        return _run(data_dir, root)


def _run(data_dir: Path, root: Path) -> int:
    rows_path, work_dir = root / "rows.jsonl", root / "work"
    shutil.rmtree(work_dir, ignore_errors=True)  # leftovers of a killed run
    work_dir.mkdir(parents=True)
    catalogue = listing(root)
    coords, elevations = site_inputs()
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    session = [sl.iso(datetime.now(UTC))]
    peak = {"disk_bytes": 0, "min_free_disk_gb": 1e9, "min_ram_available_gb": 1e9}

    def guard() -> None:
        """At least 1.5 GB of RAM and 2 GB of disk free (§9.1).  A wait starts a new throughput session."""
        try:
            import psutil
        except ImportError:
            psutil = None
        waited = 0
        while not stop.is_set():
            free = shutil.disk_usage(root).free
            ram = psutil.virtual_memory().available if psutil else float("inf")
            peak["min_free_disk_gb"] = min(peak["min_free_disk_gb"], round(free / 1e9, 2))
            peak["min_ram_available_gb"] = min(peak["min_ram_available_gb"], round(ram / 1e9, 2))
            if free >= sl.MIN_FREE_BYTES and ram >= MIN_RAM_BYTES:
                break
            if waited >= 1800:
                stop.set()
                break
            time.sleep(15)
            waited += 15
        if waited:
            session[0] = sl.iso(datetime.now(UTC))
            print(f"waited {waited} s for RAM or disk", flush=True)

    def record(row: dict) -> None:
        in_transit = sum(p.stat().st_size for p in work_dir.rglob("*") if p.is_file())
        peak["disk_bytes"] = max(peak["disk_bytes"], in_transit)
        sl.append_jsonl(rows_path, row)
        print(row["set"], row["slot"], row["status"], row.get("total_s", row.get("cause", "")), flush=True)

    context = multiprocessing.get_context("spawn")
    for name, slots in (("fixed", sp.fixed_slots()), ("week", sp.week_slots())):
        tasks = []
        for slot in sp.pending(slots, [r for r in sl.read_jsonl(rows_path) if r["set"] == name]):
            ids = catalogue["ids"].get(sl.iso(slot), {})
            if len(ids) < len(sl.PRODUCTS):
                sl.append_jsonl(rows_path, {"slot": sl.iso(slot), "set": name, "status": "missing",
                                            "have": sorted(ids)})
                continue
            tasks.append({"slot": sl.iso(slot), "set": name, "ids": ids, "coords": coords,
                          "elevations": elevations, "work_dir": str(work_dir),
                          "cache_dir": str(sl.latency_root(data_dir) / "pixels")})
        if not tasks or stop.is_set():
            continue

        # the session is stamped when the task is taken, after any wait for RAM or disk
        stamped = ({**t, "session": f"{session[0]}-{name}"} for t in tasks)
        with ProcessPoolExecutor(sp.FLOWS, mp_context=context, initializer=sp.init_worker) as pool:
            sp.run_batch(stamped, sp.process_slot, record, pool, stop, before_submit=guard)
    shutil.rmtree(work_dir, ignore_errors=True)
    sl.append_jsonl(root / "sessions.jsonl", {"session": session[0], "ended": sl.iso(datetime.now(UTC)),
                                              "stopped": stop.is_set(), **peak})
    return 130 if stop.is_set() else 0


def build_report(data_dir: Path, previous: dict) -> dict:
    import eccodes

    root = pilot_root(data_dir)
    rows = sl.read_jsonl(root / "rows.jsonl")
    latest = {(r["set"], r["slot"]): r for r in rows}
    final = list(latest.values())
    ok = [r for r in final if r["status"] == "ok"]
    catalogue = json.loads((root / "listing.json").read_text())
    sessions = sl.read_jsonl(root / "sessions.jsonl")
    live = sl.report(sl.latency_root(data_dir))
    compared = sl.read_jsonl(sl.latency_root(data_dir) / "compare.jsonl")
    counts = {name: {s: sum(1 for r in final if r["set"] == name and r["status"] == s)
                     for s in ("ok", "missing", "failed")} for name in ("fixed", "week")}
    out = dict(previous)
    out.update({"date": datetime.now(UTC).strftime("%Y-%m-%d"), "status": "provisional",
                "scope": "T3: piloto de 9.3 antes de G0"})
    rate = sp.throughput([r for r in rows if r["set"] == "week"])
    batch = {
        "week_start": sl.iso(sp.WEEK_START), "slots": counts, "flows": sp.FLOWS,
        "bytes_downloaded": sum(sum(r["bytes"].values()) for r in rows if r["status"] == "ok"),
        "failed_attempts_rows": sum(1 for r in rows if r["status"] == "failed"),
        "slots_needing_retry": sum(1 for r in ok if r.get("attempts", 1) > 1),
        "slot_total_s": sl._stats([r["total_s"] for r in ok]),
        "slot_download_s": sl._stats([r["download_s"] for r in ok]),
        "throughput": rate, "week_listing_s": catalogue["week_listing_s"],
        "worker_max_rss_mb": max((r["rss_mb"] for r in ok), default=None),
        "max_bytes_in_transit_seen": max((s["disk_bytes"] for s in sessions), default=None),
        "min_free_disk_gb": min((s["min_free_disk_gb"] for s in sessions), default=None),
        "min_ram_available_gb": min((s["min_ram_available_gb"] for s in sessions), default=None),
    }
    out["batch"] = batch
    got = live["downloads"]
    if rate["worst_slots_per_s"]:
        listing_per_slot = catalogue["week_listing_s"] / len(sp.week_slots())
        hours = sp.projection_hours(rate["worst_slots_per_s"], listing_per_slot)
        mean_hours = sp.projection_hours(rate["mean_slots_per_s"], listing_per_slot)
        out["projection"] = {"slots": sp.TOTAL_SLOTS, "margin": sp.MARGIN, "hours_worst": round(hours, 1),
                             "hours_mean": round(mean_hours, 1), "limit_h": sp.MAC_LIMIT_H}
        out["projection"]["server_stalls"] = sp.stalls([r for r in ok if r["set"] == "week"], listing_per_slot)
        out["branch_proposal"] = {**sp.branch(hours, got["meets_90s"], got["pairs"]), "live_p95_s": got["p95_s"],
                                  "live_meets_90s": got["meets_90s"], "live_attempts": got["attempts"],
                                  "live_pairs": got["pairs"]}
        out["branch"] = None  # fixed in frozen_choices.json, not here
    shapes = {n: sorted({tuple(r["shapes"][n]) for r in ok}) for n in sl.PRODUCTS}
    out["products_check"] = {
        "grid_shapes": {n: [list(s) for s in v] for n, v in shapes.items()},
        "cadence_week_listing": catalogue["cadence"],
        "eccodes_c_library": eccodes.codes_get_api_version(), "eccodes_python": eccodes.__version__,
    }
    out["geolocation"] = {**previous.get("geolocation", {}), "batch": sp.geolocation(ok),
                          "independent_test": "tests/test_nowcast_satellite.py: navegación CGMS y recorte real de CLM"}
    out["latency"] = {**previous.get("latency", {}), "sat_minutes": live["pair_latency_observed_min"],
                      "sat_polling_days": live["coverage"]["days_counted"], "sat_logger": live}
    out["lat_sat_provisional_min"] = live["lat_sat_rule_min"]
    out["lat_sat_status"] = live["lat_sat_status"]
    out["archive_vs_live"] = {**sp.compare_summary(compared), "slots": [r["slot"] for r in compared]}
    pending = []
    days = live["coverage"]["days_counted"]
    if days < sl.MIN_DAYS:
        pending.append(f"latencia en vivo: {days} de {sl.MIN_DAYS} días cubiertos")
    if got["pairs"] < sp.LIVE_TARGET:
        pending.append(f"pares en vivo cronometrados: {got['pairs']} de {sp.LIVE_TARGET}")
    if len(compared) < sp.LIVE_TARGET:
        pending.append(f"comparación archivo ↔ vivo (a los 3 días): {len(compared)} de {sp.LIVE_TARGET}")
    out["pending_by_clock"] = pending
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data-dir", type=Path, default=DATA_DIR)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--run", action="store_true")
    g.add_argument("--report", action="store_true")
    a = p.parse_args(argv)
    if a.run:
        return run(a.data_dir)
    out = build_report(a.data_dir, json.loads(REPORT.read_text()))
    REPORT.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({k: out.get(k) for k in ("batch", "projection", "branch_proposal", "lat_sat_provisional_min",
                                              "pending_by_clock", "products_check")}, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
