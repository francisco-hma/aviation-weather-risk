"""Phase 7, block M1: custody of the closed 2025+ test of the ten new airports and the development allow-list.

    ~/.venvs/awr/bin/python scripts/phase7_custody.py run      # custody pass + allow-list (idempotent)
    ~/.venvs/awr/bin/python scripts/phase7_custody.py verify   # re-hash custody, development parts, pinned files
    ~/.venvs/awr/bin/python scripts/phase7_custody.py status   # custody file and byte counts
    ~/.venvs/awr/bin/python scripts/phase7_custody.py allow PATH --reason "why development needs it"

``run`` is the command to repeat after every pull of the IFS/GEFS/AIFS extractions of the new airports
(``scripts/kaggle_spain.sh pull``): months with inits from 2025-01 go to the custody, earlier months enter
the allow-list, a re-pulled copy of a file already in custody is dropped if identical and refused otherwise.
Only bytes are moved and hashed; the closed side is split on one time column and never read for values.
See ``awr/custody.py`` and plan v4, sections 2.2-2.3.
"""
from __future__ import annotations

import argparse
import logging
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from awr import custody as cu  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402

log = logging.getLogger("awr.phase7.custody")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data-dir", type=Path, default=DATA_DIR)
    p.add_argument("--manifest", type=Path, default=cu.MANIFEST_PATH)
    p.add_argument("--allowlist", type=Path, default=cu.ALLOWLIST_PATH)
    p.add_argument("--results-root", type=Path, default=cu.REPO_ROOT / "results", help="manifests of the other phases")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    sub.add_parser("verify")
    sub.add_parser("status")
    a = sub.add_parser("allow")
    a.add_argument("path", help="path relative to AWR_DATA_DIR")
    a.add_argument("--reason", required=True)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    kw = {"data_dir": args.data_dir, "manifest_path": args.manifest}
    roots = {"results_root": args.results_root}
    if args.cmd == "run":
        actions = cu.run_custody(**kw, **roots)
        for what, n in sorted(Counter(actions.values()).items()):
            log.info("%-24s %d files", what, n)
        al = cu.build_allowlist(**kw, **roots, allowlist_path=args.allowlist)
        log.info("allow-list: %d files", al["n_files"])
    elif args.cmd == "allow":
        al = cu.build_allowlist(**kw, **roots, allowlist_path=args.allowlist, extra={args.path: args.reason})
        log.info("allow-list: %d files", al["n_files"])
    if args.cmd in ("run", "verify", "status"):
        if args.cmd == "status":
            tot = cu._totals(cu._read_json(args.manifest, cu._empty_manifest()))
        else:
            tot = cu.verify_custody(**kw)
        log.info("custody: %d files, %d bytes", tot["custody_files"], tot["custody_bytes"])


if __name__ == "__main__":
    main()
