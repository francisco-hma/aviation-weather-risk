#!/usr/bin/env python3
"""Kaggle <-> Mac extraction parity on the 24 fixed pilot slots (protocol 17).

    ~/.venvs/awr/bin/python scripts/phase8_sat_parity.py --extract <empty folder>      # the Mac side (network)
    ~/.venvs/awr/bin/python scripts/phase8_sat_parity.py --mac <that folder> --kaggle <parity kernel output>

The Mac side uses the slots, product ids and extraction of ``phase8_sat_extract.py --validate``, keeping the crops.
The Kaggle side is the ``parity`` kernel (``kaggle/sat_extract/build.py --parity``).  Required: CLM classes and airport
pixels identical, CTH within 1e-6 and the same gaps, and the features computed here from both within 1e-6.  Each side
records who ran it, the hash of the extraction code, the product ids and the versions; the two sides must be different
files, one from the kernel and one from the Mac, with the same code, ids and eumdac.  The kernel runs the eccodes of the
extraction sessions, which may differ from that of the Mac; both are recorded.  Writes
``results/phase8/g0/sat_parity.json``; exit 1 if parity fails.  Only slots of 2023 and 2024.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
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
KERNEL = re.compile(r"^[\w-]+/awr-sat-parity$")
COUNTERS = ("clm_mismatches", "pixel_mismatches", "cth_gap_mismatches", "feature_gap_mismatches")
WORST = ("cth_max_abs_diff", "feature_max_abs_diff")


class Refused(SystemExit):
    pass


def fixed_keys() -> list[str]:
    return [sl.iso(t) for t in sat_pilot.fixed_slots()]


def side_files(folder: Path) -> tuple[Path, Path]:
    parts = sorted(Path(folder).glob("parity/part-*.npz"))
    if len(parts) != 1:
        raise Refused(f"{folder}: expected one file of crops under parity/, found {len(parts)}")
    info = parts[0].parent / "info.json"
    if not info.is_file():
        raise Refused(f"{folder}: no parity/info.json")
    return parts[0], info


def load_side(folder: Path) -> tuple[list[str], dict[str, dict], dict, str]:
    """``(airports, {slot: record}, info, sha256 of the crops)`` of one side."""
    part, info = side_files(folder)
    airports, metas, arrays = sx._load_part(part)
    records = {meta["slot"]: {"airports": airports, "meta": meta, **{k: v[i] for k, v in arrays.items()}}
               for i, meta in enumerate(metas)}
    return airports, records, json.loads(info.read_text()), hashlib.sha256(part.read_bytes()).hexdigest()


def check_provenance(mac: dict, kaggle: dict) -> None:
    """Who ran each side, with what.  Raises ``ValueError``."""
    for name, side in (("Mac", mac), ("Kaggle", kaggle)):
        if not isinstance(side, dict) or not {
                "kernel", "code_sha256", "decoding_sha256", "product_ids", "versions"} <= set(side):
            raise ValueError(f"the {name} side has no complete provenance")
        ids = side["product_ids"]
        if sorted(ids) != fixed_keys() or any(set(ids[s]) != {"CLM", "CTH"} or not all(ids[s].values()) for s in ids):
            raise ValueError(f"the {name} side does not name both products of the 24 slots")
        if not all(re.fullmatch(r"[0-9a-f]{64}", str(side[k])) for k in ("code_sha256", "decoding_sha256")):
            raise ValueError(f"the {name} side has no hash of its code")
        if any(side["versions"].get(n) in (None, "", "unknown") for n in ("eccodes", "eumdac")):
            raise ValueError(f"the {name} side does not record its versions")
    if mac["kernel"] != "mac" or not KERNEL.match(str(kaggle["kernel"])):
        raise ValueError("one side must come from the Mac and the other from the parity kernel of Kaggle")
    for key in ("code_sha256", "decoding_sha256", "product_ids"):
        if mac[key] != kaggle[key]:
            raise ValueError(f"the two sides differ in {key}")
    if mac["versions"]["eumdac"] != kaggle["versions"]["eumdac"]:
        raise ValueError("the two sides ran other versions of eumdac")


def check_result(result: dict) -> None:
    """A ``sat_parity.json`` as G0 accepts it: complete, consistent with its own figures and with its provenance."""
    if (result.get("slots"), result.get("airports"), result.get("tolerance")) != (24, 12, TOLERANCE):
        raise ValueError("not 24 slots at 12 airports with the tolerance of the protocol")
    if any(type(result.get(k)) is not int or result[k] < 0 for k in COUNTERS):
        raise ValueError("a count of mismatches is missing")
    if any(type(result.get(k)) not in (int, float) or not result[k] >= 0 for k in WORST):
        raise ValueError("a largest difference is missing")
    passed = not any(result[k] for k in COUNTERS) and max(result[k] for k in WORST) <= TOLERANCE
    if result.get("pass") is not passed:
        raise ValueError("pass does not follow from its figures")
    crops = result.get("crops_sha256") or {}
    if any(not re.fullmatch(r"[0-9a-f]{64}", str(crops.get(side))) for side in ("mac", "kaggle")):
        raise ValueError("the crops compared are not identified")
    check_provenance((result.get("provenance") or {}).get("mac"), (result.get("provenance") or {}).get("kaggle"))


def _gap(a: np.ndarray, b: np.ndarray) -> tuple[int, float]:
    """``(places where only one side has a value, largest |difference| where both have one)``."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    both = np.isfinite(a) & np.isfinite(b)
    return int((np.isfinite(a) != np.isfinite(b)).sum()), float(np.abs(a[both] - b[both]).max(initial=0.0))


def compare(mac: Path, kaggle: Path, elevations: Mapping[str, float]) -> dict:
    for ours_file, theirs_file in zip(side_files(mac), side_files(kaggle), strict=True):
        if os.path.samefile(ours_file, theirs_file):  # also through a link
            raise Refused("both sides are the same file")
    airports, ours, our_info, our_sha = load_side(mac)
    their_airports, theirs, their_info, their_sha = load_side(kaggle)
    if airports != their_airports or sorted(airports) != sorted(PHASE7_AIRPORTS):
        raise Refused("the two sides do not hold the same 12 airports in the same order")
    if our_info["descriptor"] != their_info["descriptor"]:
        raise Refused("the two sides were extracted for other coordinates, grids or schema")
    try:
        check_provenance(our_info.get("provenance"), their_info.get("provenance"))
    except ValueError as error:
        raise Refused(str(error)) from None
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
            "provenance": {"mac": our_info["provenance"], "kaggle": their_info["provenance"]},
            "crops_sha256": {"mac": our_sha, "kaggle": their_sha}}


def extract(out: Path, data_dir: Path) -> int:
    from phase8_sat_extract import TIMEOUT_S, pixel_cache, site_inputs

    from awr.nowcast.sat_store import Store

    coords, _ = site_inputs()
    listing = json.loads((data_dir / "phase8" / "pilot" / "sat" / "listing.json").read_text())["ids"]
    with tempfile.TemporaryDirectory() as tmp:
        work, _lister = sx.store_workers(lambda: Store(TIMEOUT_S), coords, pixel_cache(data_dir), Path(tmp))
        return sx.extract_slots(out, {slot: listing[slot] for slot in fixed_keys()}, coords, work, "mac")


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
