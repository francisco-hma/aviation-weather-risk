"""ERA5 at the IAGOS case layers with several CDS requests in flight (reference A of the phase-4 IAGOS addendum).

    ~/.venvs/awr/bin/python scripts/phase4_iagos_era5.py [--workers 4]

Same requests, reduction and outputs as ``scripts/phase4_iagos.py --era5`` (``awr.sources.era5_points``:
``plan_requests``, ``request_body``, ``reduce_points``, ``check_final``; files ``era5_layers.parquet`` and
``era5_manifest.json`` under ``$AWR_DATA_DIR/era5_iagos``), but up to ``--workers`` downloads at once (the CDS
queues them per user).  Reduction and writing are serial behind a lock; finished requests are skipped, so it
resumes.  Credentials: ``~/.cdsapirc``, read by ``cdsapi`` alone.  The builder receives position, time and
pressure of the layers only.  Kept outside the hashed analysis script.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from phase4_iagos import ERA5_DIR, load_layers  # noqa: E402

import awr.icing_iagos as E  # noqa: E402
from awr.sources import era5_points as A  # noqa: E402

LOCK = threading.Lock()


def log(msg: str) -> None:
    print(f"{pd.Timestamp.now(tz='UTC'):%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def fetch(r: dict) -> tuple[dict, Path, Path, float]:
    import cdsapi

    client = cdsapi.Client(quiet=True, progress=False)  # one client per download (thread safety)
    t0 = time.time()
    nc_pl, nc_sl = ERA5_DIR / f"{r['key']}_pl.nc", ERA5_DIR / f"{r['key']}_sl.nc"
    client.retrieve(A.DATASET_PL, A.request_body(r), str(nc_pl))
    client.retrieve(A.DATASET_SL, A.request_body(r, single=True), str(nc_sl))
    return r, nc_pl, nc_sl, time.time() - t0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    ERA5_DIR.mkdir(parents=True, exist_ok=True)
    c = E.make_cases(load_layers(), 2.0)
    lay = c[A.INPUT_COLUMNS].drop_duplicates("layer_id")
    man = ERA5_DIR / "era5_manifest.json"
    reqs = json.loads(man.read_text())["requests"] if man.is_file() else {}
    rows = pd.read_parquet(ERA5_DIR / "era5_layers.parquet") if (ERA5_DIR / "era5_layers.parquet").is_file() else None
    finished = {k for k, e in reqs.items() if A.entry_complete(e) and rows is not None
                and A.rows_sha256(rows.loc[rows["request"] == k]) == e["rows_sha256"]}
    todo = [r for r in A.plan_requests(lay) if r["key"] not in finished]
    log(f"{len(todo)} requests to go, {a.workers} at a time")
    failed = []
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(fetch, r): r["key"] for r in todo}
        for f in as_completed(futs):
            try:
                r, nc_pl, nc_sl, secs = f.result()
                A.store_request(r, nc_pl, nc_sl, secs, lay, ERA5_DIR, log=log, lock=LOCK)
            except Exception as exc:  # noqa: BLE001  (CDS refusal or network: logged, the rest goes on)
                failed.append(futs[f])
                log(f"ERA5 {futs[f]} failed: {type(exc).__name__}: {str(exc)[:200]}")
    log(f"done; failed: {failed}")


if __name__ == "__main__":
    main()
