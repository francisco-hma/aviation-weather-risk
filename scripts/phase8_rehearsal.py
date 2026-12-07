#!/usr/bin/env python3
"""The rehearsal of the nowcast pipeline (see awr/nowcast/rehearsal.py).  It installs nothing.

    phase8_rehearsal.py init   --name 20261210     # working copy on branch ensayo/20261210 (sends nothing)
    phase8_rehearsal.py render --name 20261210 --out DIR   # the two launchd files, to be copied by hand
    phase8_rehearsal.py parity --name 20261210 [--start SLOT]   # downloads IEM for those days (days later)
    phase8_rehearsal.py check  --name 20261210 [--start SLOT]

Everything lives under ``$AWR_DATA_DIR/phase8/ensayo/<name>/``.  ``SLOT`` is the first t0, ``YYYYMMDDTHHMM``.
"""
from __future__ import annotations

import argparse
import json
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


def download_iem(slots: Sequence[str]) -> dict[str, pd.DataFrame]:
    from awr.sources import metar

    first = (live._t0_of(slots[0]) - pd.Timedelta(days=1)).date()
    last = live._t0_of(slots[-1]).date()
    out = {}
    for icao in PHASE7_AIRPORTS:
        time.sleep(metar.SLEEP_S)
        out[icao] = metar.parse_csv(metar.fetch(icao, first, last))
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("init", "render", "parity", "check"))
    parser.add_argument("--name", required=True)
    parser.add_argument("--start", help="first t0 of the stretch judged")
    parser.add_argument("--out", type=Path, help="render: folder for the launchd files")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--config", type=Path, default=nc.CONFIG_PATH)
    parser.add_argument("--remote-url", help="init: default, the repository of the configuration")
    parser.add_argument("--sat-anchor", default=SAT_ANCHOR)
    args = parser.parse_args(argv)
    cfg = nc.Config.load(args.config)
    root = args.data_dir / "phase8/ensayo" / args.name
    repo, live_root = root / "receipts_repo", root / "live"
    if args.command == "init":
        url = args.remote_url or f"https://github.com/{cfg.owner}/{cfg.repo}.git"
        rh.init_repo(repo, cfg, url=url, branch=f"ensayo/{args.name}",
                     certs=args.data_dir / "phase8/receipts_repo")
        live_root.mkdir(parents=True, exist_ok=True)
        (args.data_dir / "logs").mkdir(parents=True, exist_ok=True)
        print(root)
    elif args.command == "render":
        if args.out is None:
            parser.error("render needs --out")
        values = {"PYTHON": sys.executable, "REPO": str(ROOT), "DATA_DIR": str(args.data_dir),
                  "LIVE_ROOT": str(live_root), "REPO_ROOT": str(repo), "SAT_ANCHOR": args.sat_anchor,
                  "ARTIFACT": "awr.nowcast.provisional:factory"}
        for path in rh.render(args.out, values, ROOT / "scripts/launchd"):
            print(path)
    elif args.command == "parity":
        slots = rh.window(repo, args.start)
        result = rh.parity(repo, slots, download_iem(slots))
        (live_root / "parity.json").write_text(json.dumps(result, indent=1))
        print(json.dumps({k: v for k, v in result.items() if k != "slots"}, indent=1))
        return 0 if result["share"] <= rh.PARITY_LIMIT else 1
    else:
        result = rh.check(repo, live_root, cfg, start=args.start)
        print(json.dumps(result, indent=1))
        return 0 if result["passed"] else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
