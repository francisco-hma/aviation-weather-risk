"""Build the small teaching sample in examples/data/ (run once; the output is committed).

Sources (both allow redistribution, see docs/DATA_LICENSES.md):
  * ECMWF IFS ensemble open data (CC BY 4.0): 10 m wind and gust of the 51 members at the grid point nearest to
    Madrid-Barajas (LEMD), runs of 00 UTC, October 2023 to March 2024, every 3 h from +3 h to +48 h.
  * METAR of LEMD from the Iowa Environmental Mesonet (public domain): only the decoded wind (direction, speed, gust,
    variable-wind flag), no raw METAR text.
Reads from AWR_DATA_DIR (the layout of the daily collector); needs no network.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

from awr.config import DATA_DIR

OUT = Path(__file__).resolve().parents[1] / "examples" / "data"
MONTHS = ["2023-10", "2023-11", "2023-12", "2024-01", "2024-02", "2024-03"]
LEADS = list(range(3, 49, 3))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    ens = pd.concat([pd.read_parquet(DATA_DIR / "ens" / "ifs" / "LEMD" / f"{m}.parquet") for m in MONTHS])
    ens = ens[ens["lead_h"].isin(LEADS) & (ens["init_time"].dt.hour == 0)]
    ens = ens.assign(
        init_time=ens["init_time"].dt.strftime("%Y-%m-%dT%H:%M"),
        valid_time=ens["valid_time"].dt.strftime("%Y-%m-%dT%H:%M"),
        u10=ens["u10"].round(1),
        v10=ens["v10"].round(1),
        gust=ens["gust"].round(1),
    )[["init_time", "lead_h", "valid_time", "member", "u10", "v10", "gust"]]
    ens.to_csv(OUT / "lemd_ifs_members.csv.gz", index=False)

    m = pd.read_parquet(DATA_DIR / "metar" / "LEMD.parquet")
    m = m[(m["valid"] >= "2023-10-01") & (m["valid"] < "2024-04-01")]
    m = m.assign(valid=m["valid"].dt.strftime("%Y-%m-%dT%H:%M"))[["valid", "drct", "sknt", "gust", "is_vrb"]]
    m.to_csv(OUT / "lemd_metar_wind.csv.gz", index=False)
    for f in sorted(OUT.glob("*.gz")):
        print(f.name, f.stat().st_size, "bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
