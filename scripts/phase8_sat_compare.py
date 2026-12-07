"""Archive against live (phase-8 plan §2.2, C1): reads again, at least 3 days later, the slots whose CLM/CTH airport
windows were captured live and counts the pixels that differ.  Idempotent: a slot is compared once.

    ~/.venvs/awr/bin/python scripts/phase8_sat_compare.py
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import numpy as np  # noqa: E402
from phase8_sat_latency import site_inputs  # noqa: E402

from awr.config import DATA_DIR  # noqa: E402
from awr.nowcast import sat_latency as sl  # noqa: E402
from awr.nowcast import sat_pilot as sp  # noqa: E402
from awr.nowcast.sat_store import Store  # noqa: E402
from awr.nowcast.satellite import fetch_pair  # noqa: E402

LAG = timedelta(days=3)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data-dir", type=Path, default=DATA_DIR)
    a = p.parse_args(argv)
    root = sl.latency_root(a.data_dir)
    out_path = root / "compare.jsonl"
    done = {r["slot"] for r in sl.read_jsonl(out_path)}
    captured = {}
    for path in sorted([*root.glob("pilot/*.npz"), *root.glob("live/*.npz")]):
        slot = datetime.strptime(path.stem, "%Y%m%dT%H%M").replace(tzinfo=UTC)
        if sl.iso(slot) not in done and datetime.now(UTC) - slot >= LAG:
            captured[slot] = path
    if captured:
        store = Store()
        coords, elevations = site_inputs()
    for slot, path in captured.items():
        items = {name: store.search(name, slot, slot) for name in sl.PRODUCTS}
        if not all(items.values()):
            print(f"{sl.iso(slot)}: not in the archive yet")
            continue
        with tempfile.TemporaryDirectory() as tmp:
            archive, _ = fetch_pair(store, {n: v[0].id for n, v in items.items()}, coords, elevations,
                                    cache_dir=root / "pixels", workdir=Path(tmp))
        with np.load(path) as live:
            if live["airports"].tolist() != archive["airports"].tolist() or any(
                    not np.array_equal(live[f"{n}_pixel_rc"], archive[f"{n}_pixel_rc"]) for n in sl.PRODUCTS):
                raise ValueError(f"{path.name}: other airports or pixels than the live capture")
            products = sp.compare_windows(live, archive)
        sl.append_jsonl(out_path, {
            "slot": sl.iso(slot), "compared_at": sl.iso(datetime.now(UTC)), "products": products,
            "archive_published": {n: sl.iso(v[0].published) for n, v in items.items() if v[0].published},
            "archive_ids": {n: v[0].id for n, v in items.items()},
        })
        print(sl.iso(slot), json.dumps(products))
    print(json.dumps(sp.compare_summary(sl.read_jsonl(out_path))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
