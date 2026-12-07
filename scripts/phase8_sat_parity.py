#!/usr/bin/env python3
"""Kaggle <-> Mac extraction parity on the 24 fixed pilot slots (protocol 17).

    ~/.venvs/awr/bin/python scripts/phase8_sat_parity.py --extract <empty folder>      # the Mac side (network)
    ~/.venvs/awr/bin/python scripts/phase8_sat_parity.py --mac <that folder> --kaggle <parity kernel output>

The Mac side uses the slots, product ids and extraction of ``phase8_sat_extract.py --validate``, keeping the crops.
The Kaggle side is the ``parity`` kernel (``kaggle/sat_extract/build.py --parity``).  Required: CLM classes and airport
pixels identical, CTH within 1e-6 and the same gaps, and the features computed here from both within 1e-6.  Writes
``results/phase8/g0/sat_parity.json``; exit 1 if parity fails.  Only slots of 2023 and 2024.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import numpy as np  # noqa: E402

from awr.config import DATA_DIR  # noqa: E402
from awr.custody import PHASE7_AIRPORTS  # noqa: E402
from awr.nowcast import features, sat_features, sat_pilot  # noqa: E402
from awr.nowcast import sat_extract as sx  # noqa: E402
from awr.nowcast import sat_latency as sl  # noqa: E402

OUT = REPO / "results" / "phase8" / "g0" / "sat_parity.json"
TOLERANCE = 1e-6


class Refused(SystemExit):
    pass


def fixed_keys() -> list[str]:
    return [sl.iso(t) for t in sat_pilot.fixed_slots()]


def load_side(folder: Path) -> tuple[list[str], dict[str, dict], dict, str]:
    """``(airports, {slot: record}, info, sha256 of the crops)`` of one side."""
    parts = sorted(Path(folder).glob("parity/part-*.npz"))
    if len(parts) != 1:
        raise Refused(f"{folder}: expected one file of crops under parity/, found {len(parts)}")
    airports, metas, arrays = sx._load_part(parts[0])
    records = {meta["slot"]: {"airports": airports, "meta": meta, **{k: v[i] for k, v in arrays.items()}}
               for i, meta in enumerate(metas)}
    info = json.loads((parts[0].parent / "info.json").read_text())
    return airports, records, info, hashlib.sha256(parts[0].read_bytes()).hexdigest()


def _gap(a: np.ndarray, b: np.ndarray) -> tuple[int, float]:
    """``(places where only one side has a value, largest |difference| where both have one)``."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    both = np.isfinite(a) & np.isfinite(b)
    return int((np.isfinite(a) != np.isfinite(b)).sum()), float(np.abs(a[both] - b[both]).max(initial=0.0))


def compare(mac: Path, kaggle: Path, elevations: Mapping[str, float]) -> dict:
    airports, ours, our_info, our_sha = load_side(mac)
    their_airports, theirs, their_info, their_sha = load_side(kaggle)
    if airports != their_airports or sorted(airports) != sorted(PHASE7_AIRPORTS):
        raise Refused("the two sides do not hold the same 12 airports in the same order")
    if our_info["descriptor"] != their_info["descriptor"]:
        raise Refused("the two sides were extracted for other coordinates, grids or schema")
    wanted = fixed_keys()
    for name, side in (("Mac", ours), ("Kaggle", theirs)):
        if sorted(side) != wanted:
            raise Refused(f"the {name} side does not hold exactly the 24 fixed slots")
        if any(set(side[slot]["meta"]["present"]) != {"CLM", "CTH"} for slot in wanted):
            raise Refused(f"the {name} side has a slot without both products")
    clm = pixels = cth_gaps = feature_gaps = 0
    cth_max = feature_max = 0.0
    for slot in wanted:
        a, b = ours[slot], theirs[slot]
        clm += int((a["clm"] != b["clm"]).sum())
        pixels += int((a["pixel_rc"] != b["pixel_rc"]).sum())
        gaps, worst = _gap(a["cth"], b["cth"])
        cth_gaps, cth_max = cth_gaps + gaps, max(cth_max, worst)
        fa = sat_features.slot_features(a, elevations, airports)
        fb = sat_features.slot_features(b, elevations, airports)
        names = list(fa[airports[0]])
        gaps, worst = _gap([[fa[s][n] for n in names] for s in airports], [[fb[s][n] for n in names] for s in airports])
        feature_gaps, feature_max = feature_gaps + gaps, max(feature_max, worst)
    passed = not (clm or pixels or cth_gaps or feature_gaps) and max(cth_max, feature_max) <= TOLERANCE
    return {"pass": passed, "slots": len(wanted), "airports": len(airports), "clm_mismatches": clm,
            "pixel_mismatches": pixels, "cth_gap_mismatches": cth_gaps, "cth_max_abs_diff": cth_max,
            "feature_gap_mismatches": feature_gaps, "feature_max_abs_diff": feature_max, "tolerance": TOLERANCE,
            "versions": {"mac": our_info["versions"], "kaggle": their_info["versions"]},
            "crops_sha256": {"mac": our_sha, "kaggle": their_sha}}


def extract(out: Path, data_dir: Path) -> int:
    from phase8_sat_extract import TIMEOUT_S, pixel_cache, site_inputs

    from awr.nowcast.sat_store import Store

    coords, _ = site_inputs()
    listing = json.loads((data_dir / "phase8" / "pilot" / "sat" / "listing.json").read_text())["ids"]
    with tempfile.TemporaryDirectory() as tmp:
        work, _lister = sx.store_workers(lambda: Store(TIMEOUT_S), coords, pixel_cache(data_dir), Path(tmp))
        return sx.extract_slots(out, {slot: listing[slot] for slot in fixed_keys()}, coords, work)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--extract", type=Path)
    p.add_argument("--mac", type=Path)
    p.add_argument("--kaggle", type=Path)
    p.add_argument("--data-dir", type=Path, default=DATA_DIR)
    p.add_argument("--out", type=Path, default=OUT)
    a = p.parse_args(argv)
    if a.extract:
        return extract(a.extract, a.data_dir)
    if not a.mac or not a.kaggle:
        p.error("compare needs --mac and --kaggle")
    result = {"date": datetime.now(UTC).strftime("%Y-%m-%d"),
              **compare(a.mac, a.kaggle, features.airport_elevations())}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result, indent=1))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
