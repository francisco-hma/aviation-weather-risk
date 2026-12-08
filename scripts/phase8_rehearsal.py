#!/usr/bin/env python3
"""The rehearsal of the nowcast pipeline (see awr/nowcast/rehearsal.py).  It installs nothing.

    phase8_rehearsal.py init   --name 20261210     # a new attempt on branch ensayo/20261210 (sends nothing)
    phase8_rehearsal.py render --name 20261210 --out DIR   # the two launchd files, to be copied by hand
    phase8_rehearsal.py parity --name 20261210 [--start SLOT]   # downloads IEM for those days (days later)
    phase8_rehearsal.py check  --name 20261210 [--start SLOT]   # fetches the branch and reads the push records

``init`` needs amendment A2 sealed by both authorities and pushed, a clean checkout and OpenSSL 3.  Everything of an
attempt lives under ``$AWR_DATA_DIR/phase8/ensayo/<name>/``; after a fix, a new ``--name``.  ``SLOT`` is the first t0,
``YYYYMMDDTHHMM``.  With amendment A4 sealed, ``parity`` and ``check`` leave out up to 2 slots refused for low RAM.
"""
from __future__ import annotations

import argparse
import importlib
import json
import plistlib
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from awr.config import DATA_DIR  # noqa: E402
from awr.custody import PHASE7_AIRPORTS  # noqa: E402
from awr.nowcast import live  # noqa: E402
from awr.nowcast import receipts_nc as nc  # noqa: E402
from awr.nowcast import rehearsal as rh  # noqa: E402

# The expected slot of protocol 4.4 with LAT_SAT = 20 min: the scans ending at HH:12:30 and HH:42:30.
SAT_ANCHOR = "2026-12-01T00:12:30Z"


def load(spec: str):
    module, _, name = spec.partition(":")
    return getattr(importlib.import_module(module), name)


def download_iem(slots: Sequence[str]) -> dict[str, pd.DataFrame]:
    from awr.sources import metar

    first = (live._t0_of(slots[0]) - pd.Timedelta(days=1)).date()
    last = live._t0_of(slots[-1]).date()
    out = {}
    for icao in PHASE7_AIRPORTS:
        time.sleep(metar.SLEEP_S)
        out[icao] = metar.parse_csv(metar.fetch(icao, first, last))
    return out


def head_commit() -> str:
    """The commit of the checkout the attempt runs from; refuses uncommitted changes."""
    if nc.git(ROOT, "status", "--porcelain", "--", "awr", "scripts", "results/phase8", "docs").stdout.strip():
        raise nc.ReceiptsError("the checkout has uncommitted changes: an attempt starts from a commit")
    return nc.git(ROOT, "rev-parse", "HEAD").stdout.decode().strip()


def main(argv: Sequence[str] | None = None, *, commit=head_commit, now=lambda: pd.Timestamp.now("UTC")) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("init", "render", "parity", "check"))
    parser.add_argument("--name", required=True)
    parser.add_argument("--start", help="first t0 of the stretch judged")
    parser.add_argument("--out", type=Path, help="render: folder for the launchd files")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--config", type=Path, default=nc.CONFIG_PATH, help="init: the one both jobs will use")
    parser.add_argument("--sat-anchor", default=SAT_ANCHOR, help="init")
    args = parser.parse_args(argv)
    root = args.data_dir / "phase8/ensayo" / args.name
    repo, live_root, record = root / "receipts_repo", root / "live", root / "attempt.json"
    receipts = args.data_dir / "phase8/receipts_repo"
    amendment = ROOT / "docs/nowcast_protocol_amendment_02.md"
    amendment4 = ROOT / "docs/nowcast_protocol_amendment_04.md"
    if args.command == "init":
        cfg = nc.Config.load(args.config)
        nc.openssl3()
        rh.amendment_sealed(receipts, cfg, amendment)
        head = commit()
        artifact = "awr.nowcast.provisional:factory"
        rh.init_repo(repo, cfg, branch=f"ensayo/{args.name}", certs=receipts)
        live_root.mkdir(parents=True, exist_ok=True)
        (args.data_dir / "logs").mkdir(parents=True, exist_ok=True)
        attempt = rh.new_attempt(name=args.name, started_at=now(), artifact_spec=artifact,
                                 artefact_sha256=load(artifact)().sha256, sat_anchor=args.sat_anchor,
                                 config_path=args.config.resolve(), seal_script=ROOT / "scripts/phase8_seal.py",
                                 commit=head)
        record.write_text(json.dumps(attempt, indent=1))
        print(root)
        return 0
    attempt = json.loads(record.read_text())
    cfg = nc.Config.load(attempt["config_path"])
    if args.command == "render":
        if args.out is None:
            parser.error("render needs --out")
        values = {"PYTHON": sys.executable, "REPO": str(ROOT), "DATA_DIR": str(args.data_dir),
                  "LIVE_ROOT": str(live_root), "REPO_ROOT": str(repo), "SAT_ANCHOR": attempt["sat_anchor"],
                  "ARTIFACT": attempt["artifact_spec"], "CONFIG": attempt["config_path"], "BRANCH": attempt["branch"]}
        for path in rh.render(args.out, values, ROOT / "scripts/launchd"):
            nc.openssl3(plistlib.loads(path.read_bytes())["EnvironmentVariables"]["PATH"])
            print(path)
        return 0
    if args.command == "parity":
        a4 = rh.amendment_a4(receipts, cfg, amendment4)["applies"]
        slots = rh.window(repo, args.start, attempt["started_at"], low_ram=a4)
        if a4:  # amendment A4.2: only the emitted ones have something to compare
            refused = rh.refused_for_ram(repo, slots)
            slots = [s for s in slots if s not in refused]
        result = rh.parity(repo, slots, download_iem(slots), attempt=rh.attempt_id(attempt))
        (live_root / "parity.json").write_text(json.dumps(result, indent=1))
        print(json.dumps({k: v for k, v in result.items() if k != "slots"}, indent=1))
        return 0 if result["share"] <= rh.PARITY_LIMIT else 1
    nc.load_token(cfg.token_env)
    result = rh.check(repo, live_root, cfg, attempt, receipts=receipts, amendment=amendment, amendment4=amendment4,
                      start=args.start)
    print(json.dumps(result, indent=1))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
