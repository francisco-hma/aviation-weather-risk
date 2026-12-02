"""Live METAR latency logger for phase 8 (see awr/metar_latency.py).

    ~/.venvs/awr/bin/python scripts/metar_latency.py --once     # one request; what launchd runs every 10 minutes
    ~/.venvs/awr/bin/python scripts/metar_latency.py --report   # latency percentiles and the LAT_METAR of the plan's rule

Times only: no report text and no weather is written.  Exit code: 0 ok, 1 the request failed (logged in runs.jsonl).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr import metar_latency as ml  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data-dir", type=Path, default=DATA_DIR)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--once", action="store_true")
    g.add_argument("--report", action="store_true")
    a = p.parse_args(argv)
    root = ml.latency_root(a.data_dir)
    if a.report:
        print(json.dumps(ml.report(root), indent=2))
        return 0
    run = ml.log_once(root)
    print(json.dumps(run))
    return 0 if run["status"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
