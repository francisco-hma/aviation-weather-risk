"""Live latency logger of MSG CLM/CTH for phase 8 (see awr/nowcast/sat_latency.py).

    ~/.venvs/awr/bin/python scripts/phase8_sat_latency.py --warm     # once: locate the airports on both grids
    ~/.venvs/awr/bin/python scripts/phase8_sat_latency.py --once     # one run; what launchd does every minute
    ~/.venvs/awr/bin/python scripts/phase8_sat_latency.py --report   # percentiles and the LAT_SAT of the plan's rule

Needs the ``satellite`` extra (ecCodes) and EUMETSAT credentials already set for eumdac.  Exit code: 0 ok, 1 the run
failed (logged in runs.jsonl).
"""
from __future__ import annotations

import argparse
import functools
import json
import signal
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr.config import DATA_DIR  # noqa: E402
from awr.nowcast import sat_latency as sl  # noqa: E402
from awr.nowcast.sat_store import Store  # noqa: E402

TIMEOUT_S = 20  # an answer that has not started by then rarely comes; eumdac retries three times


def site_inputs() -> tuple[dict, dict]:
    from awr.panel import inputs, terrain

    coords = inputs.airport_coordinates()
    elevations = terrain.airport_elevations(inputs.read_runways(None)["airports"], coords)
    return coords, {icao: v["m"] for icao, v in elevations.items()}


def fetcher(root: Path):
    def fetch(store, ids):
        from awr.nowcast.satellite import fetch_pair

        coords, elevations = site_inputs()
        return fetch_pair(store, ids, coords, elevations, cache_dir=root / "pixels")

    return fetch


def warm(root: Path) -> dict:
    store = Store()
    end = datetime.now(UTC) - timedelta(minutes=30)
    items = {p: {i.nominal: i.id for i in store.search(p, end - timedelta(hours=1), end)} for p in sl.PRODUCTS}
    slot = max(items["CLM"].keys() & items["CTH"].keys())
    return fetcher(root)(store, {p: items[p][slot] for p in sl.PRODUCTS})[1]


def watchdog(seconds: int = sl.WATCHDOG_S) -> None:
    """A hung connection must not block the next minute for ever.  The first alarm raises, so that the attempt or the
    run is recorded as failed; if that does not end the process, the second one kills it."""
    def expire(*_):
        signal.signal(signal.SIGALRM, signal.SIG_DFL)
        signal.alarm(60)
        raise sl.Watchdog(f"run exceeded {seconds} s")

    signal.signal(signal.SIGALRM, expire)
    signal.alarm(seconds)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data-dir", type=Path, default=DATA_DIR)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--once", action="store_true")
    g.add_argument("--report", action="store_true")
    g.add_argument("--warm", action="store_true")
    a = p.parse_args(argv)
    root = sl.latency_root(a.data_dir)
    if a.report:
        print(json.dumps(sl.report(root), indent=2))
        return 0
    if a.warm:
        print(json.dumps(warm(root)))
        return 0
    watchdog()
    out = sl.poll_once(root, functools.partial(Store, TIMEOUT_S), fetch_pair=fetcher(root))
    if out["status"] != "idle":
        print(json.dumps(out))
    return 1 if out["status"] == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
