"""Hourly capture of the official TAF of the 12 airports (amendment E-7; see awr/taf_capture.py).

    ~/.venvs/awr/bin/python scripts/taf_capture.py --once                 # capture this UTC hour (what launchd runs)
    ~/.venvs/awr/bin/python scripts/taf_capture.py --verify [--day 2026-12-03]   # re-hash the archive

``--once`` makes ONE request to the AWC public API (all the ids together), writes
``$AWR_DATA_DIR/taf/YYYY/MM/DD/HH.json`` and the day's manifest, and is idempotent: an hour already captured, or
already registered as lost, does nothing.  A failure is registered as lost with its cause and never filled in later.
Exit code: 0 captured or nothing to do, 1 hour lost, 2 ``--verify`` found problems.
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr import taf_capture as tc  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402

log = logging.getLogger("awr.taf")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data-dir", type=Path, default=DATA_DIR)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--once", action="store_true", help="capture the current UTC hour")
    g.add_argument("--verify", action="store_true", help="check the files against the manifests")
    p.add_argument("--day", help="with --verify: only this day, YYYY-MM-DD")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    root = tc.taf_root(a.data_dir)
    if a.verify:
        problems = tc.verify(root, a.day)
        for line in problems:
            log.error(line)
        log.info("verify: %s", "OK" if not problems else f"{len(problems)} problem(s)")
        return 2 if problems else 0
    r = tc.capture_once(root)
    if r.gaps:
        log.warning("%d past hour(s) registered as lost (no_run)", r.gaps)
    if r.status == "lost":
        log.error("hour %s lost: %s", r.slot, r.cause)
        return 1
    log.info("%s %s%s", r.status, r.slot, f" -> {r.path}" if r.path else "")
    if r.missing_ids:
        log.info("no TAF in force for: %s", ",".join(r.missing_ids))
    return 0


if __name__ == "__main__":
    sys.exit(main())
