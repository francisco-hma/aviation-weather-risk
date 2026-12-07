#!/usr/bin/env python3
"""The seal job of the nowcast window, every 10 min: the daily index and its push, then the missing stamps.

The index goes first so that its inventory, at 00:30 UTC, holds nothing the retries of the same run bring.

    phase8_seal.py [--repo-root DIR] [--live-root DIR] [--config FILE] [--branch NAME]

Nothing is sent unless the remote is the repository of the configuration and the working copy is on ``--branch``
(default, the branch of the configuration; a rehearsal passes its ``ensayo/`` branch).  The GitHub token for the activity record of the push is taken in memory from ``gh auth token`` into the variable
named in the configuration; it is never printed or written.  Exit code: 1 if the push failed, the index still lacks a stamp or something
under custody does not verify.
"""
from __future__ import annotations

import argparse
import json
import signal
import sys
from collections.abc import Sequence
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr.nowcast import live  # noqa: E402
from awr.nowcast import receipts_nc as nc  # noqa: E402

WATCHDOG_S = 900


def main(argv: Sequence[str] | None = None, *, token=nc.load_token, post=None, http_get=None, now=nc._now) -> int:
    default = live.Paths.default()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live-root", type=Path, default=default.live)
    parser.add_argument("--repo-root", type=Path, default=default.repo)
    parser.add_argument("--config", type=Path, default=nc.CONFIG_PATH)
    parser.add_argument("--branch")
    args = parser.parse_args(argv)
    cfg = nc.Config.load(args.config)
    nc.openssl3()
    if not (args.repo_root / ".git").is_dir():
        raise nc.ReceiptsError(f"{args.repo_root} is not a receipts working copy")
    branch = args.branch or cfg.branch
    nc.destination(args.repo_root, cfg, branch)  # before anything leaves the machine
    token(cfg.token_env)
    errors, missing = [], None
    try:
        status = nc.seal(args.repo_root, cfg, branch=branch, now=now, post=post, http_get=http_get)
    except nc.ReceiptsError as error:  # the emissions still get their retries
        status = "error"
        errors.append(str(error))
    try:
        missing = nc.retry(args.repo_root, cfg, now=now, post=post)
    except nc.ReceiptsError as error:
        errors.append(str(error))
    if status == "sealed":  # once a day: it reads the whole table
        nc.write_keys(args.repo_root)
    row = {"at": pd.Timestamp.now("UTC").isoformat(), "status": status, "stamps_missing": missing, "branch": branch,
           "errors": errors,
           "code": live.code_sha256(), "seal_code": nc.file_sha256(__file__),
           "config_sha256": nc.file_sha256(args.config)}
    args.live_root.mkdir(parents=True, exist_ok=True)
    with open(args.live_root / "seal_runs.jsonl", "a") as handle:
        handle.write(json.dumps(row) + "\n")
    print(json.dumps(row))
    return 1 if errors or status in ("push_failed", "unstamped") else 0


if __name__ == "__main__":
    signal.alarm(WATCHDOG_S)  # launchd starts no other run while one hangs
    sys.exit(main())
