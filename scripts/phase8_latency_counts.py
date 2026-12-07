#!/usr/bin/env python3
"""The latency logger counts of the G0 annex (amendment A1.1), from both loggers' times up to a cut.

    ~/.venvs/awr/bin/python scripts/phase8_latency_counts.py [--cut 2026-12-20T12:00:00Z]

Prints ``{"latency_logs": ...}``, the block the annex carries.  Reads only logged times, writes nothing; the figures
change no latency.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr import metar_latency as ml  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402
from awr.nowcast import sat_latency as sl  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data-dir", type=Path, default=DATA_DIR)
    p.add_argument("--cut", help="UTC instant of the cut (default: now)")
    a = p.parse_args(argv)
    cut = sl.parse(a.cut) if a.cut else datetime.now(UTC).replace(microsecond=0)
    print(json.dumps({"latency_logs": {
        "cut_utc": sl.iso(cut),
        "metar": ml.annex_counts(ml.latency_root(a.data_dir), cut),
        "satellite": sl.annex_counts(sl.latency_root(a.data_dir), cut),
    }}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
