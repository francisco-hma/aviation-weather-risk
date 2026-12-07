#!/usr/bin/env python3
"""The freeze (``--write``) and the live reproduction on 3 days of 2024 (``--reproduce``); protocol 11.

Both pass the guard of every official fit before reading or writing anything.  ``--write`` goes after the refit of
the chosen rung and refuses once G3 has been recorded.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import phase8_select as select_cli  # noqa: E402

from awr.nowcast import freeze, opening, replay  # noqa: E402


def main(argv: Sequence[str] | None = None, verify: Callable | None = None, amendment: Path | None = None,
         canonical: tuple[Path, Path] | None = None, paths: opening.Paths = opening.REAL, hooks=None) -> None:
    """``verify``, ``amendment``, ``canonical``, ``paths`` and ``hooks`` are for tests only."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--reproduce", action="store_true")
    select_cli.add_guard_arguments(parser)
    args = parser.parse_args(argv)
    select_cli.guard(args, paths, verify, amendment, canonical)  # before anything is read or written
    if args.write:
        frozen = freeze.write(paths)
        print(json.dumps({"n_star_rung": frozen["n_star_rung"], "frozen_sha256": opening.sha(paths.frozen),
                          "gru_live_history": frozen["gru_live_history"]}))
        return
    result = replay.reproduce(paths, hooks)
    print(json.dumps({key: result[key] for key in ("days", "pass", "max_abs_diff", "key_mismatches",
                                                   "nan_mismatches")}))
    if not result["pass"]:
        raise SystemExit("the live pipeline does not reproduce the historical one: see reproduction.json")


if __name__ == "__main__":
    main()
