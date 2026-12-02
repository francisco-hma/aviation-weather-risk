"""Inputs of the IAGOS-targeted GEFS extractions (phase-4 addendum + phase 6), written to one folder.

    python scripts/build_iagos_extraction_inputs.py [OUT_DIR] [--max-pairs N]

* ``iagos_points.parquet``      lat, lon, time of every profile layer (cell centre, layer-centre time)
* ``icing_inits_<k>.txt``       init days of the icing_iagos kernels (whole months, <= N (init, lead) pairs each)
* ``icing_pairs.csv``           the (init, lead) pairs that have a layer within +-3 h (for the run / missing count)
* ``iberia_inits.txt``, ``france_inits.txt``   from results/phase6/iagos/extraction_{cost_iberia,spec_france}.json

Only position / time / pressure of the IAGOS profiles are read.  No secret, no flight identifier leaves the
folder (it is uploaded as the private Kaggle dataset ``awr-iagos-points``).
"""
import argparse
import glob
import json
import os
from pathlib import Path

from awr.upper import iagos_points as ip

REPO = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("AWR_DATA_DIR", "~/data/aviation-weather-risk")).expanduser()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?", type=Path, default=DATA / "iagos" / "extraction_inputs")
    ap.add_argument("--max-pairs", type=int, default=800)
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    layers = ip.build_layers(glob.glob(str(DATA / "iagos" / "profiles" / "*.parquet")))
    pts = ip.dynamic_points(layers)
    pts.to_parquet(a.out / "iagos_points.parquet", index=False)
    pr = ip.pairs(pts["time"])
    pr.assign(init=pr["init"].dt.date.astype(str)).to_csv(a.out / "icing_pairs.csv", index=False)
    days = ip.init_days(pr)
    chunks = ip.chunk_by_month(days, pr, a.max_pairs)
    for k, c in enumerate(chunks, 1):
        ip.write_days(a.out / f"icing_inits_{k}.txt", c)
    spec = REPO / "results" / "phase6" / "iagos"
    (a.out / "iberia_inits.txt").write_text("".join(d + "\n" for d in sorted(json.load(open(spec / "extraction_cost_iberia.json"))["inits"])))
    (a.out / "france_inits.txt").write_text("".join(d + "\n" for d in sorted(json.load(open(spec / "extraction_spec_france.json"))["inits"])))
    print(f"{len(layers)} layers of {layers['profile'].nunique()} profiles; {len(pr)} (init, lead) pairs on {len(days)} init days; "
          f"{len(chunks)} icing chunks: " + ", ".join(f"{c[0]}..{c[-1]} ({len(c)})" for c in chunks))


if __name__ == "__main__":
    main()
