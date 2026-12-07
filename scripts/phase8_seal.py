#!/usr/bin/env python3
"""The seal job of the nowcast window, every 10 min: missing stamps, then the daily index and its push.

    phase8_seal.py [--repo-root DIR] [--live-root DIR]

The GitHub token for the activity record of the push is taken in memory from ``gh auth token`` into the variable
named in the configuration; it is never printed or written.  Exit code: 1 if the push or the index stamp failed.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr.nowcast import live  # noqa: E402
from awr.nowcast import receipts_nc as nc  # noqa: E402

WATCHDOG_S = 900


def load_token(name: str) -> None:
    if os.environ.get(name):
        return
    try:
        result = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return  # the activity record is asked for again by a later run
    if result.returncode == 0 and result.stdout.strip():
        os.environ[name] = result.stdout.strip()


def main(argv: Sequence[str] | None = None, *, token=load_token, post=None, http_get=None) -> int:
    default = live.Paths.default()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live-root", type=Path, default=default.live)
    parser.add_argument("--repo-root", type=Path, default=default.repo)
    parser.add_argument("--config", type=Path, default=nc.CONFIG_PATH)
    args = parser.parse_args(argv)
    cfg = nc.Config.load(args.config)
    if not (args.repo_root / ".git").is_dir():
        raise nc.ReceiptsError(f"{args.repo_root} is not a receipts working copy")
    token(cfg.token_env)
    missing = nc.retry(args.repo_root, cfg, post=post)
    status = nc.seal(args.repo_root, cfg, post=post, http_get=http_get)
    if status == "sealed":  # once a day: it reads the whole table
        nc.write_keys(args.repo_root)
    row = {"at": pd.Timestamp.now("UTC").isoformat(), "status": status, "stamps_missing": missing}
    args.live_root.mkdir(parents=True, exist_ok=True)
    with open(args.live_root / "seal_runs.jsonl", "a") as handle:
        handle.write(json.dumps(row) + "\n")
    print(json.dumps(row))
    return 1 if status in ("push_failed", "unstamped") else 0


if __name__ == "__main__":
    signal.alarm(WATCHDOG_S)  # launchd starts no other run while one hangs
    sys.exit(main())
