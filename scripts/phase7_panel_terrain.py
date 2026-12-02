"""Phase 7 panel, task T11: download the terrain of the display domain (ETOPO 2022, 60 arc-seconds) from NOAA NCEI.

    python scripts/phase7_panel_terrain.py fetch [--dir DIR]   # a new, empty folder (default $AWR_DATA_DIR/static/etopo)
    python scripts/phase7_panel_terrain.py info                # what is there: source, date, SHA-256, size

Reads one OPeNDAP subset (26-45 N, 20 W-6 E, about 3 MB compressed) of ``ETOPO_2022_v1_60s_N90W180_bed.nc`` by row blocks, writes it as int16
metres and records source, date, licence and SHA-256 in ``SOURCE.json`` (and in ``awr/panel/vendor/LICENSES.md`` by hand).  ETOPO 2022 is in the
public domain.  No credentials are used.  Does nothing to the repository.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np

from awr.panel import terrain as T

SOURCE_URL = "https://www.ngdc.noaa.gov/thredds/dodsC/global/ETOPO2022/60s/60s_bed_elev_netcdf/ETOPO_2022_v1_60s_N90W180_bed.nc"  # the panel package asks the network for nothing: the download lives here


def _fetch_block(i0: int, i1: int, j0: int, j1: int, tries: int = 4) -> np.ndarray:
    q = f"z.z[{i0}:1:{i1}][{j0}:1:{j1}]"
    err = None
    for k in range(tries):
        try:
            raw = urllib.request.urlopen(f"{SOURCE_URL}.dods?{q}", timeout=300).read()
            at = raw.index(b"\nData:\n") + 7
            n1, n2 = np.frombuffer(raw[at:at + 8], ">i4")
            want = (i1 - i0 + 1) * (j1 - j0 + 1)
            if n1 != n2 or n1 != want:
                raise ValueError(f"expected {want} values, the server sent {n1}")
            return np.frombuffer(raw[at + 8:at + 8 + 4 * want], ">f4").reshape(i1 - i0 + 1, j1 - j0 + 1)
        except Exception as e:  # noqa: BLE001 - a network call: retry, then say what happened
            err = e
            time.sleep(2 * (k + 1))
    raise RuntimeError(f"could not read {q}: {err}")


def fetch(folder: Path) -> None:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        sys.exit(f"{folder} is not empty: give a new folder (nothing was downloaded)")
    i0, i1, j0, j1 = T.source_indices()
    rows = []
    h = hashlib.sha256()
    for a in range(i0, i1 + 1, 190):
        blk = _fetch_block(a, min(i1, a + 189), j0, j1)
        h.update(blk.tobytes())
        rows.append(blk)
        print(f"rows {a}-{min(i1, a + 189)} of {i0}-{i1}", file=sys.stderr)
    z = np.vstack(rows)
    lat = -90.0 + (np.arange(i0, i1 + 1) + 0.5) / 60.0
    lon = -180.0 + (np.arange(j0, j1 + 1) + 0.5) / 60.0
    zi = np.rint(z).astype(np.int16)
    npz = folder / T.NPZ_NAME
    np.savez_compressed(npz, z=zi, lat=lat, lon=lon)
    meta = {"dataset": "ETOPO 2022 Global Relief Model, 60 arc-second, bedrock elevation (ETOPO_2022_v1_60s_N90W180_bed.nc)", "doi": "10.25921/fd45-gt74",
            "publisher": "NOAA National Centers for Environmental Information", "licence": "public domain (U.S. Government work)",
            "url": SOURCE_URL, "request": f"z.z[{i0}:1:{i1}][{j0}:1:{j1}] by blocks of 190 rows", "fetched": dt.date.today().isoformat(),
            "domain": T.DOMAIN, "shape": list(zi.shape), "values_sha256_float32_bigendian": h.hexdigest(), "npz": T.NPZ_NAME,
            "npz_sha256": T.sha256_file(npz), "npz_bytes": npz.stat().st_size, "min_m": int(zi.min()), "max_m": int(zi.max())}
    (folder / T.SOURCE_NAME).write_text(json.dumps(meta, indent=1) + "\n")
    print(json.dumps(meta, indent=1))


def info(folder: Path) -> None:
    src = Path(folder) / T.SOURCE_NAME
    print(src.read_text() if src.is_file() else f"nothing in {folder}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("fetch", "info"))
    ap.add_argument("--dir", default=str(T.ETOPO_DIR))
    a = ap.parse_args()
    (fetch if a.command == "fetch" else info)(Path(a.dir))


if __name__ == "__main__":
    main()
