"""Bulk extraction of the MSG CLM/CTH airport crops (phase 8, T6b; see awr/nowcast/sat_extract.py).

    ~/.venvs/awr/bin/python scripts/phase8_sat_extract.py --validate          # crops against the classes of the pilot
    ~/.venvs/awr/bin/python scripts/phase8_sat_extract.py --set custody       # 2025-01-01 .. 2026-11-30, closed files
    ~/.venvs/awr/bin/python scripts/phase8_sat_extract.py --set dev           # 2020-10-15 .. 2024-12-31
    ... --set custody --reopen exhausted        # ask again: exhausted, partial, absent or slot keys; never complete ones
    ... --set custody --verify                  # blind SHA-256 of every part; a bad one is set aside and redone; 1 if one could not be read
    ... --import <folder>/phase8                # bring a Kaggle output into the development side

Resumable: run it again and only what is missing is done.  Ctrl-C or SIGTERM stops cleanly.  Exit code: 0 the period
is reconciled, 1 some slots are still due, 2 another extraction is running, 3 only exhausted slots left (reopen them),
130 stopped.  It prints slot keys, states and error types, never values nor error messages.  Under launchd: scripts/launchd/com.francisco.awr-sat-extract.plist.
"""
from __future__ import annotations

import argparse
import json
import shutil
import signal
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

from phase8_sat_latency import site_inputs  # noqa: E402

from awr.config import DATA_DIR  # noqa: E402
from awr.nowcast import sat_extract as sx  # noqa: E402
from awr.nowcast import sat_latency as sl  # noqa: E402
from awr.nowcast.sat_pilot import exclusive  # noqa: E402
from awr.nowcast.sat_store import Store  # noqa: E402

TIMEOUT_S = 20  # as in the latency logger: an answer that has not started by then rarely comes
STALL_S = 900  # no sign of life for this long: SIGALRM kills the process and launchd starts it again
VALIDATION = REPO / "results" / "phase8" / "g0" / "sat_crop_validation.json"


def log(message: str) -> None:
    print(message, flush=True)


def pixel_cache(data_dir: Path) -> Path:
    cache = sx.state_root(data_dir) / "pixels"
    cache.mkdir(parents=True, exist_ok=True)
    for known in (sl.latency_root(data_dir) / "pixels").glob("CLM_*.json"):  # saves 1.2 GB of navigation
        if not (cache / known.name).exists():
            shutil.copy(known, cache / known.name)
    return cache


def validate(data_dir: Path) -> int:
    """The 24 fixed slots of the pilot (2023 and 2024): the centre 7x7 of every crop must give the pilot's centre class,
    clear-land and water counts, and every CTH segment with a height must have at least 4 cloudy CLM pixels."""
    coords, _ = site_inputs()
    pilot = data_dir / "phase8" / "pilot" / "sat"
    ids = json.loads((pilot / "listing.json").read_text())["ids"]
    rows = {r["slot"]: r for r in sl.read_jsonl(pilot / "rows.jsonl") if r["set"] == "fixed" and r["status"] == "ok"}
    cache = pixel_cache(data_dir)
    checks = {"slots": 0, "airport_slots": 0, "class_mismatches": 0, "cth_segments": 0, "cth_without_cloud": 0}
    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(2) as pool:
        work, _ = sx.store_workers(lambda: Store(TIMEOUT_S), coords, cache, Path(tmp))
        for out in pool.map(lambda slot: work(slot, ids[slot]), sorted(rows)):
            slot, row = out["slot"], rows[out["slot"]]
            if out["status"] != "ok":
                log(f"{slot}: {out['status']} {out.get('cause', '')}")
                continue
            rec = out["record"]
            checks["slots"] += 1
            for k, site in enumerate(coords):
                seven = rec["clm"][k][4:11, 4:11]
                got = [int(seven[3, 3]), int((seven == 1).sum()), int((seven == 0).sum())]
                checks["airport_slots"] += 1
                checks["class_mismatches"] += got != row["geo"][site]
                r, c = (int(v) for v in rec["pixel_rc"][k])
                for si in range(-3, 4):
                    for sj in range(-3, 4):
                        i, j = 3 * (r // 3 + si) - (r - 7), 3 * (c // 3 + sj) - (c - 7)
                        if 0 <= i <= 12 and 0 <= j <= 12 and np.isfinite(rec["cth"][k][3 + si, 3 + sj]):
                            checks["cth_segments"] += 1
                            checks["cth_without_cloud"] += int((rec["clm"][k][i:i+3, j:j+3] == 2).sum()) < 4
            log(f"{slot}: checked")
    passed = checks["slots"] == 24 and not checks["class_mismatches"] and not checks["cth_without_cloud"]
    result = {"date": datetime.now(UTC).strftime("%Y-%m-%d"), "pass": passed, "airports": len(coords), **checks,
              "what": "24 slots fijos del piloto (2023-2024): clases CLM 7x7 y alineación CLM-CTH del recorte"}
    VALIDATION.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    log(json.dumps(result, ensure_ascii=False))
    return 0 if passed else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data-dir", type=Path, default=DATA_DIR)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--set", choices=tuple(sx.SETS))
    g.add_argument("--validate", action="store_true")
    g.add_argument("--import", dest="source", type=Path)
    p.add_argument("--reopen", nargs="+", metavar="WHAT")
    p.add_argument("--verify", action="store_true")
    p.add_argument("--start", type=lambda s: sl.parse(s if "T" in s else s + "T00:00:00Z"), help="date or UTC time")
    p.add_argument("--end", type=lambda s: sl.parse(s if "T" in s else s + "T23:30:00Z"), help="a date includes it")
    a = p.parse_args(argv)
    try:
        return dispatch(a)
    except sx.Terminated:
        return 130
    except Exception as e:  # noqa: BLE001 - no traceback: it could quote the token
        log(f"failed: {sx.describe('main', e)}")
        return 1


def dispatch(a: argparse.Namespace) -> int:
    if a.validate:
        return validate(a.data_dir)
    if a.source or a.reopen or a.verify:
        with exclusive(sx.state_root(a.data_dir)) as alone:
            if not alone:
                log("an extraction is running: stop it first")
                return 2
            if opened := sx.lock_custody(a.data_dir):
                log(f"closed {opened} custody parts found open")
            if a.source:
                log(json.dumps(sx.import_checkpoint(a.source, a.data_dir, *sx.window("dev"), site_inputs()[0])))
            elif a.reopen:
                log(f"reopened {sx.reopen(a.data_dir, a.set, a.reopen)} slots")
            else:
                bad, unreadable = sx.verify_hashes(a.data_dir, a.set)
                log(f"parts set aside: {sorted(set(bad) - set(unreadable))}")
                if unreadable:  # excluded from coverage, but the I/O error itself is not resolved
                    log(f"parts that could not be read (excluded, slots due again): {unreadable}")
                    return 1
        return 0
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    coords, _ = site_inputs()
    work, lister = sx.store_workers(lambda: Store(TIMEOUT_S), coords, pixel_cache(a.data_dir),
                                    sx.output_root(a.data_dir, a.set) / ".work")
    signal.alarm(STALL_S)
    log(f"{sl.iso(datetime.now(UTC))} {a.set}: start")
    code = sx.run(a.set, a.data_dir, coords, work, lister=lister, start=a.start, end=a.end, stop=stop, log=log,
                  beat=lambda: signal.alarm(STALL_S))
    if code == 3:  # launchd would start it again at once; there is nothing to do until someone reopens the slots
        signal.alarm(0)
        stop.wait(3600)
    return code


if __name__ == "__main__":
    sys.exit(main())
