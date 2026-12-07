#!/usr/bin/env python3
"""One run of the phase 8 live emission (see awr/nowcast/live.py): reconcile lost slots, emit the current one.

    phase8_emit.py --artifact module:factory --sources module:factory --lat-metar-min N --lat-sat-min N

``--artifact`` and ``--sources`` name zero-argument factories of ``awr.nowcast.live.Artifact`` (T10) and
``awr.nowcast.live.Sources`` (T12b).  ``--after module:function`` is called with the ``Result`` once the lock is
released (T12b: stamps, daily index, push).  It processes ``Result.handoff``; only if it returns are those records
acknowledged, otherwise the next run offers them again.  The latencies are those of amendment A1.1 (any other value is
refused); ``--sat-anchor`` is the scan end of one satellite slot (without it there is no satellite).

Exit code: 0 emitted, already closed or another run holds the lock; 1 the slot was lost or could not be emitted.
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr.nowcast import live  # noqa: E402
from awr.nowcast.asof import AsofReader, SlotCalendar  # noqa: E402
from awr.nowcast.tramo import utc  # noqa: E402


def load(spec: str) -> Callable:
    module, _, name = spec.partition(":")
    return getattr(importlib.import_module(module), name)


def main(argv: Sequence[str] | None = None, now: Callable[[], pd.Timestamp] | None = None) -> int:
    default = live.Paths.default()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--artifact", required=True, metavar="MODULE:FACTORY")
    parser.add_argument("--sources", required=True, metavar="MODULE:FACTORY")
    parser.add_argument("--after", metavar="MODULE:FUNCTION")
    parser.add_argument("--lat-metar-min", type=int, required=True)
    parser.add_argument("--lat-sat-min", type=int, required=True)
    parser.add_argument("--sat-anchor", help="scan end (UTC) of one slot of the 30 min grid")
    parser.add_argument("--live-root", type=Path, default=default.live)
    parser.add_argument("--repo-root", type=Path, default=default.repo)
    args = parser.parse_args(argv)
    calendar = SlotCalendar(utc(args.sat_anchor), live.STEP) if args.sat_anchor else None
    reader = AsofReader(live=True, lat_metar=pd.Timedelta(minutes=args.lat_metar_min),
                        lat_sat=pd.Timedelta(minutes=args.lat_sat_min), slot_calendar=calendar)
    emitter = live.Emitter(
        paths=live.Paths(args.live_root, args.repo_root), reader=reader,
        artifact=lambda: load(args.artifact)(), sources=lambda: load(args.sources)(),
        **({"now": now} if now else {}),
    )
    after = load(args.after) if args.after else None
    result = live.run_once(emitter)
    print(json.dumps({"status": result.status, "slot": result.slot, "cause": result.cause,
                      "records": [str(path) for path in result.records], "unacknowledged": len(result.handoff)}))
    if after:
        after(result)
        live.acknowledge(emitter.paths.repo, result.handoff)
    return 1 if result.status in ("missed", "failed") else 0


if __name__ == "__main__":
    sys.exit(main())
