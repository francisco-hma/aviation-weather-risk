"""Writes the private Kaggle dataset of rung (d) from the base table: data of 2012-2024 only.

    ~/.venvs/awr/bin/python kaggle/gru/build.py
    ~/.venvs/awr/bin/python kaggle/gru/build.py --check     # again, just before uploading
    kaggle datasets create -p "$AWR_DATA_DIR/phase8/dev/gru_upload"     # private unless -u is given

It refuses, before reading or writing anything, unless the guard of every official fit passes
(``phase8_refs.check_fit``) and the base table is the one of the G0 annex.  Nothing is uploaded here; no credential
is read or written.  The training kernel is not written yet: see the T9 report.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import phase8_features as base_table  # noqa: E402
import phase8_refs as seal  # noqa: E402

from awr.config import DATA_DIR  # noqa: E402
from awr.custody import PHASE7_AIRPORTS  # noqa: E402
from awr.nowcast import gru_data, ladder  # noqa: E402

OUT = DATA_DIR / "phase8/dev/gru_upload"


def main(argv: Sequence[str] | None = None, verify: Callable | None = None, amendment: Path | None = None,
         canonical: tuple[Path, Path] | None = None) -> None:
    """``verify``, ``amendment`` and ``canonical`` are for tests only (see ``phase8_refs.check_fit``)."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="verify an upload folder already written")
    parser.add_argument("--user", default="franciscoheras")
    parser.add_argument("--table-dir", type=Path, default=base_table.OUT)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--receipts-config", type=Path, default=seal.RECEIPTS_CONFIG)
    parser.add_argument("--receipts-repo", type=Path, default=None)
    parser.add_argument("--protocol", type=Path, default=seal.PROTOCOL)
    parser.add_argument("--g0-annex", type=Path, default=seal.G0_ANNEX)
    args = parser.parse_args(argv)
    if args.check:
        gru_data.check_export(args.out)
        print("upload folder: nothing of 2025 or later")
        return
    lat, digest, annex = seal.check_fit(args.protocol, args.receipts_config, args.receipts_repo, args.g0_annex,
                                        verify, amendment, canonical)  # before anything is read or written
    verified = base_table.check_manifest(args.table_dir, annex)
    tables = {site: args.table_dir / f"{site}.parquet" for site in PHASE7_AIRPORTS}
    months = base_table.month_chunks()
    ladder.check_tables(tables, months[0].append(months[1:]))
    gru_data.export(tables, args.out, verified=verified, record={
        "protocol_sha256": digest, "lat_metar_min": lat.total_seconds() / 60,
        "satellite_branch": annex["satellite_branch"], "base_table_sha256": verified})
    (args.out / gru_data.METADATA).write_text(json.dumps({
        "title": "awr-gru-dev", "id": f"{args.user}/awr-gru-dev", "licenses": [{"name": "other"}]}, indent=1) + "\n")
    size = sum(path.stat().st_size for path in args.out.iterdir())
    print(f"{args.out}: {size / 1e9:.2f} GB, nothing of 2025 or later")


if __name__ == "__main__":
    main()
