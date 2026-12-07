#!/usr/bin/env python3
"""Choice of N* on validation 2024 (``--select``) and power of H1-H6 (``--power``); protocol 10 and 14.1.

The real run, after the ladder of T8 and T9: it passes the guard of every official fit (``phase8_refs.check_fit``)
before reading or writing anything.  Outputs in ``results/phase8/selection/``: validation, not evidence.
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import phase8_refs as seal  # noqa: E402

from awr.nowcast import opening, replay, select_rung  # noqa: E402


def add_guard_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--receipts-config", type=Path, default=seal.RECEIPTS_CONFIG)
    parser.add_argument("--receipts-repo", type=Path, default=None, help="default: local_path of the configuration")
    parser.add_argument("--protocol", type=Path, default=seal.PROTOCOL)


def guard(args, paths: opening.Paths, verify, amendment, canonical) -> None:
    seal.check_fit(args.protocol, args.receipts_config, args.receipts_repo, paths.file(opening.ANNEX_KEY), verify,
                   amendment, canonical)


def validation_daily(paths: opening.Paths):
    """A0 and B of validation 2024, on the grid and with the refusals of the opening."""
    ot = replay.open_test()
    daily = ot.on_grid(ot.load_daily(paths, ot.VALIDATION))
    ot.check_daily(daily)
    return daily


def main(argv: Sequence[str] | None = None, verify: Callable | None = None, amendment: Path | None = None,
         canonical: tuple[Path, Path] | None = None, paths: opening.Paths = opening.REAL,
         daily: Callable | None = None) -> None:
    """``verify``, ``amendment``, ``canonical``, ``paths`` and ``daily`` are for tests only."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--select", action="store_true")
    mode.add_argument("--power", action="store_true")
    add_guard_arguments(parser)
    args = parser.parse_args(argv)
    guard(args, paths, verify, amendment, canonical)  # before anything is read or written
    if args.select:
        result = select_rung.write_selection(paths)
        for hazard, found in result["hazards"].items():
            notes = [found[name]["note"] for name in ("with_daily", "equal_airport_weight") if found[name]["note"]]
            print(f"{hazard}: N* = ({found['n_star']}), best ({found['best']}); {'; '.join(notes) or 'no note'}")
        print(f"{select_rung.LABEL}\n{result['order']}")
        return
    table = select_rung.write_power(paths, lambda: (daily or validation_daily)(paths))
    print(table.to_string(index=False))


if __name__ == "__main__":
    main()
