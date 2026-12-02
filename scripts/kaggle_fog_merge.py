"""Merge a pulled Kaggle `ens_fog` tree into the local one, month file by month file.

    python scripts/kaggle_fog_merge.py SRC_ens_fog DEST_ens_fog

Per (model, site, month): file absent in DEST -> copied.  Present -> variables already there are
compared (reported, DEST kept), new variables are outer-merged on the key columns and the
``awr_fog`` metadata of both files is united.  Nothing is overwritten except by the atomic rewrite.
"""
import json
import sys
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

KEY = ["site", "init_time", "lead_h", "valid_time", "member", "grid_lat", "grid_lon"]


def meta(p):
    try:
        return json.loads((pq.read_schema(p).metadata or {})[b"awr_fog"].decode())
    except Exception:
        return {}


def main(src: Path, dest: Path) -> int:
    copied = merged = same = diff = 0
    for f in sorted(src.glob("*/*/*.parquet")):
        d = dest / f.relative_to(src)
        if not d.is_file():
            d.parent.mkdir(parents=True, exist_ok=True)
            tmp = d.with_suffix(".tmp"); tmp.write_bytes(f.read_bytes()); tmp.replace(d); copied += 1
            continue
        a, b = pq.read_table(d).to_pandas(), pq.read_table(f).to_pandas()
        shared = [c for c in b.columns if c not in KEY and c in a.columns]
        new = [c for c in b.columns if c not in KEY and c not in a.columns]
        if shared:
            m = a[KEY + shared].merge(b[KEY + shared], on=KEY, how="outer", suffixes=("", "_k"), indicator=True)
            ok = (m["_merge"] == "both").all()
            for c in shared:
                ok &= np.array_equal(m[c].to_numpy(), m[c + "_k"].to_numpy(), equal_nan=True)
            same, diff = same + int(ok), diff + int(not ok)
            if not ok:
                print("DIFFERS", d.relative_to(dest), shared)
        if new:
            out = a.merge(b[KEY + new], on=KEY, how="outer").sort_values(["init_time", "lead_h", "member"], ignore_index=True)
            mt = {**meta(f), **meta(d)}
            t = pa.Table.from_pandas(out, preserve_index=False)
            t = t.replace_schema_metadata({**(t.schema.metadata or {}), b"awr_fog": json.dumps(mt).encode()})
            tmp = d.with_suffix(".tmp"); pq.write_table(t, tmp, compression="zstd"); tmp.replace(d); merged += 1
    print(f"copied {copied}, merged-new-variables {merged}, shared-variable files identical {same}, different {diff}")
    return 1 if diff else 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))
