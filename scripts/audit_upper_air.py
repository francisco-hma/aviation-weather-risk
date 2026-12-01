"""Phases 4-6 data audit (in-flight icing, clear-air turbulence, persistent contrails + ADS-B).

Parts (run one at a time; every probe is light: metadata, listings, a handful of single reads,
no bulk download). Output is printed as Markdown fragments; docs/sources_upper_air.md quotes them.

  ifs      dynamical.org IFS ENS 15-day 0.25 deg *virtual* dataset, group `pressure_level`:
           variables, levels, init range, lead steps, which (level, init) chunks exist, one timed read
  aifs     same for the AIFS ENS virtual dataset
  gefsv    same for the GEFS 16-day 0.5 deg virtual dataset (group `pressure_level`, incl. icing fields)
  gefsaws  NOAA GEFS on AWS (noaa-gefs-pds): layout, history start, members, .idx field sizes, one byte-range read
  wb2      WeatherBench2 (gs://weatherbench2): what ensembles exist, IFS ENS 2016-2024 chunk layout/size/gaps
  cost     message counts, bytes and hours for the sample design (needs the measured seconds, see args)
  pirep    IEM PIREP archive: fields, coding, NEG share, counts for sampled weeks of 2024-2025
  contrails OpenContrails bucket listing (size, licence), IGRA2 Madrid 08221 entry, OpenSky REST probes
  all      everything above in order

Usage:  ~/.venvs/awr/bin/python scripts/audit_upper_air.py PART [--sec-ifs S] [--sec-gefs S]
Needs `gribberish` for the virtual datasets (uv pip install gribberish) and network access.
No credentials are needed: the virtual chunk containers are read anonymously.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import re
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import awr  # noqa: E402,F401  (sets SSL_CERT_FILE)

STAC = "https://stac.dynamical.org/catalog.json"
CID = {
    "ifs": "ecmwf-ifs-ens-forecast-15-day-0-25-degree-virtual",
    "aifs": "ecmwf-aifs-ens-forecast-virtual",
    "gefsv": "noaa-gefs-forecast-16-day-0-5-degree-virtual",
}
# levels requested by each phase (hPa) and the variables of the sample design
PHASE_LEVELS = {
    "icing": [850, 700, 600, 500, 400],
    "cat": [400, 300, 250, 200, 150],
    "contrails": [300, 250, 200, 150],
}
PHASE_VARS = {"icing": ["t", "r"], "cat": ["u", "v", "t", "gh"], "contrails": ["t", "r"]}


def md_table(rows: list[list], header: list[str]) -> None:
    print("| " + " | ".join(header) + " |")
    print("|" + "---|" * len(header))
    for r in rows:
        print("| " + " | ".join(str(x) for x in r) + " |")
    print()


# ============================================================================ dynamical virtual datasets
def open_virtual(cid: str):
    """Open a dynamical.org *virtual* Icechunk repo with anonymous access to all its containers."""
    import gribberish.zarr  # noqa: F401  (registers the GRIB codec)
    import icechunk
    import pystac

    cat = pystac.Catalog.from_file(STAC)
    href = cat.get_child(cid).assets["icechunk-https"].href
    storage = icechunk.http_storage(href)
    cfg = icechunk.Repository.fetch_config(storage)
    creds = {}
    for prefix in (cfg.virtual_chunk_containers or {}):
        creds[prefix] = (
            icechunk.s3_anonymous_credentials() if prefix.startswith("s3://") else icechunk.gcs_credentials(anonymous=True)
        )
    repo = icechunk.Repository.open(
        storage, config=cfg, authorize_virtual_chunk_access=icechunk.containers_credentials(creds)
    )
    return repo.readonly_session("main").store, list(creds)


def chunk_key(group: str, var: str, dims: tuple[str, ...], idx: dict[str, int]) -> str:
    return f"{group}/{var}/c/" + "/".join(str(idx.get(d, 0)) for d in dims)


async def _gather(coros):
    return await asyncio.gather(*coros)


async def _exists_limited(store, keys: list[str], limit: int = 6, tries: int = 4):
    """Manifest lookups with bounded concurrency and retries (a busy network times out otherwise)."""
    sem = asyncio.Semaphore(limit)

    async def one(k):
        async with sem:
            for t in range(tries):
                try:
                    return await store.exists(k)
                except Exception:  # noqa: BLE001
                    if t == tries - 1:
                        raise
                    await asyncio.sleep(5 * 2**t)

    return await asyncio.gather(*[one(k) for k in keys])


def exists_many(store, keys: list[str]) -> list[bool]:
    return asyncio.run(_exists_limited(store, keys))


def size_of(store, key: str):
    try:
        return asyncio.run(_gather([store.getsize(key)]))[0]
    except Exception as exc:  # noqa: BLE001
        return f"n/a ({type(exc).__name__})"


def part_virtual(name: str, want_vars: list[str], t_read: tuple[str, int, int] | None = None) -> dict:
    """Describe the `pressure_level` group of a virtual dataset and time one message read."""
    import xarray as xr

    store, containers = open_virtual(CID[name])
    ds = xr.open_zarr(store, chunks=None, group="pressure_level")
    print(f"\n### {name}: `{CID[name]}` group `pressure_level` (virtual chunk containers: {containers})")
    it = pd.DatetimeIndex(ds["init_time"].values)
    leads = (pd.TimedeltaIndex(ds["lead_time"].values) / pd.Timedelta(hours=1)).to_numpy()
    lev = ds["pressure_level"].values
    print(f"- dims: {dict(ds.sizes)}")
    print(f"- init_time {it.min()} .. {it.max()} ({len(it)} inits; hours present {sorted(set(it.hour))})")
    print(f"- lead steps: {len(leads)}; first {leads[:3].tolist()} ... {leads[-3:].tolist()}; "
          f"step change at {[float(leads[i]) for i in range(1, len(leads)) if i > 1 and leads[i]-leads[i-1] != leads[1]-leads[0]][:1]} h")
    print(f"- members: {ds.sizes['ensemble_member']}; levels in the array ({len(lev)}): {[float(x) for x in lev]}")
    print(f"- variables ({len(ds.data_vars)}): {sorted(ds.data_vars)}")
    for v in want_vars:
        if v in ds:
            a = ds[v]
            print(f"- `{v}`: dims {a.dims}, chunks {dict(zip(a.dims, a.encoding.get('chunks', ())))}, dtype {a.dtype}")

    # which chunks really exist (manifest lookup, no data read)
    mi = int(np.flatnonzero(leads == 24)[0])
    picks = sorted(set([0, 5 * len(it) // 8, len(it) - 12]))
    print("\nChunk existence for lead 24 h, member 0 (levels with a chunk), manifest lookups only:\n")
    rows = []
    for i in picks:
        for v in want_vars:
            if v not in ds:
                continue
            dims = ds[v].dims
            keys = [chunk_key("pressure_level", v, dims, {"init_time": i, "lead_time": mi, "ensemble_member": 0, "pressure_level": k})
                    for k in range(len(lev))]
            ok = exists_many(store, keys)
            rows.append([str(it[i])[:13], v, [int(float(p)) for p, e in zip(lev, ok) if e]])
    md_table(rows, ["init", "variable", "levels with a chunk"])

    # all leads for one level: is the lead axis complete?
    v0 = want_vars[0]
    dims = ds[v0].dims
    k500 = int(np.argmin(np.abs(lev.astype(float) - 500)))
    ok = exists_many(store, [chunk_key("pressure_level", v0, dims, {"init_time": picks[len(picks) // 2], "lead_time": j, "ensemble_member": 0, "pressure_level": k500}) for j in range(len(leads))])
    print(f"Leads with a chunk for `{v0}` 500 hPa member 0 at init {it[picks[len(picks) // 2]]}: {sum(ok)}/{len(leads)}\n")

    # when does each level start to exist? (binary search on the init axis, assumes it is monotone; checked at its two neighbours)
    v1 = want_vars[0]
    d1 = ds[v1].dims

    def has(i: int, p: float, m: int = 0, j: int = mi) -> bool:
        k = int(np.argmin(np.abs(lev.astype(float) - p)))
        return exists_many(store, [chunk_key("pressure_level", v1, d1, {"init_time": i, "lead_time": j, "ensemble_member": m, "pressure_level": k})])[0]

    rows = []
    for p in (150, 400, 600):  # 10 and 100 hPa are not needed by any design
        if p not in set(int(x) for x in lev):
            continue
        if not has(len(it) - 1, p):
            rows.append([p, "not in the last init"])
            continue
        if has(0, p):
            rows.append([p, f"present from the first init {it[0]}"])
            continue
        lo, hi = 0, len(it) - 1  # has(lo) False, has(hi) True
        while hi - lo > 1:
            mid = (lo + hi) // 2
            lo, hi = (lo, mid) if has(mid, p) else (mid, hi)
        rows.append([p, f"first init with a chunk: {it[hi]} (previous init {it[lo]} has none)"])
    print(f"Level start dates (`{v1}`, lead 24 h, member 0):\n")
    md_table(rows, ["level hPa", "result"])
    i_last = len(it) - 12
    nm = sum(exists_many(store, [chunk_key("pressure_level", v1, d1, {"init_time": i_last, "lead_time": mi, "ensemble_member": m, "pressure_level": int(np.argmin(np.abs(lev.astype(float) - 400)))}) for m in range(ds.sizes["ensemble_member"])]))
    print(f"Members with a 400 hPa chunk at init {it[i_last]}: {nm}/{ds.sizes['ensemble_member']}\n")

    out = {"store": store, "ds": ds, "it": it, "leads": leads, "lev": lev}
    if t_read:
        v, lead_h, p = t_read
        i = picks[len(picks) // 2]
        j = int(np.flatnonzero(leads == lead_h)[0])
        k = int(np.argmin(np.abs(lev.astype(float) - p)))
        key = chunk_key("pressure_level", v, ds[v].dims, {"init_time": i, "lead_time": j, "ensemble_member": 0, "pressure_level": k})
        print(f"Timed single-message read: `{v}` {p} hPa, lead {lead_h} h, init {it[i]}, member 0; chunk size from manifest: {size_of(store, key)} bytes")
        secs = []
        for m in (0, 1):
            t = time.time()
            arr = ds[v].isel(init_time=i, lead_time=j, ensemble_member=m, pressure_level=k).values
            secs.append(time.time() - t)
            print(f"  member {m}: {secs[-1]:.1f} s, array {arr.shape}, min {np.nanmin(arr):.1f} max {np.nanmax(arr):.1f}")
        out["sec"] = float(np.median(secs))
    return out


# ============================================================================ GEFS on AWS
B_GEFS = "https://noaa-gefs-pds.s3.amazonaws.com/"


def s3ls(prefix: str, delim: str = "/", max_keys: int = 1000):
    r = requests.get(B_GEFS, params={"list-type": "2", "prefix": prefix, "delimiter": delim, "max-keys": max_keys}, timeout=60)
    r.raise_for_status()
    return re.findall(r"<Key>(.*?)</Key>", r.text), re.findall(r"<Prefix>(.*?)</Prefix>", r.text)


def read_idx(key: str):
    r = requests.get(B_GEFS + key + ".idx", timeout=60)
    r.raise_for_status()
    rows = [ln.split(":") for ln in r.text.strip().split("\n")]
    out = []
    for i, row in enumerate(rows):
        nxt = int(rows[i + 1][1]) if i + 1 < len(rows) else None
        out.append({"var": row[3], "level": row[4], "fcst": row[5], "off": int(row[1]), "end": nxt})
    return out


def part_gefsaws() -> dict:
    print("\n### NOAA GEFS on AWS (`s3://noaa-gefs-pds`, anonymous HTTPS)\n")
    _, p = s3ls("", "/", 5)
    print(f"- first date folder listed: {[x for x in p if x][:2]} (lexicographic order, so the earliest)")
    for d in ("20170101", "20200920", "20200923", "20200924", "20201001"):
        _, p = s3ls(f"gefs.{d}/00/")
        print(f"- gefs.{d}/00/: {[x.split('/')[-2] for x in p if x != f'gefs.{d}/00/']}")
    _, p = s3ls("gefs.20241001/00/atmos/")
    print(f"- gefs.20241001/00/atmos/: {[x.split('/')[-2] for x in p if x != 'gefs.20241001/00/atmos/']}")
    k, _ = s3ls("gefs.20241001/00/atmos/pgrb2ap5/gep30.t00z.pgrb2a.0p50.f0", max_keys=3)
    print(f"- member files named gec00 (control) and gep01..gep30: gep30 present = {bool(k)}")
    k, _ = s3ls("gefs.20241001/00/atmos/pgrb2ap5/gep01.t00z.pgrb2a.0p50.f", max_keys=1000)
    steps = sorted({int(re.search(r"\.f(\d{3})$", x).group(1)) for x in k if re.search(r"\.f\d{3}$", x)})
    print(f"- gep01 00 UTC steps: {len(steps)} (first {steps[:5]}, 3-hourly to {max(s for s in steps if s <= 240)} h, then {steps[steps.index(240)+1:steps.index(240)+4]} ... {steps[-1]} h)")

    rows = {}
    for part, fn in (("pgrb2ap5", "gep01.t00z.pgrb2a.0p50.f024"), ("pgrb2bp5", "gep01.t00z.pgrb2b.0p50.f024")):
        key = f"gefs.20241001/00/atmos/{part}/{fn}"
        rec = read_idx(key)
        h = requests.head(B_GEFS + key, timeout=60)
        print(f"\n`{part}` (gep01 f024, 2024-10-01 00 UTC): {len(rec)} records, file {int(h.headers['Content-Length'])/1e6:.1f} MB")
        pl: dict[str, list[int]] = {}
        for r in rec:
            m = re.fullmatch(r"(\d+) mb", r["level"])
            if m:
                pl.setdefault(r["var"], []).append(int(m.group(1)))
        for v in ("TMP", "RH", "SPFH", "UGRD", "VGRD", "HGT", "ICIP", "ICSEV", "VVEL", "CLWMR", "ABSV"):
            if v in pl:
                print(f"- {v}: {sorted(pl[v])}")
        rows[part] = (key, rec)

    # field sizes needed
    need = {"TMP": [850, 700, 600, 500, 400, 300, 250, 200, 150], "RH": [850, 700, 600, 500, 400, 300, 250, 200, 150],
            "UGRD": [400, 300, 250, 200, 150], "VGRD": [400, 300, 250, 200, 150], "HGT": [400, 300, 250, 200, 150]}
    sz = []
    for v, levs in need.items():
        for lv in levs:
            for part, (key, rec) in rows.items():
                hit = [r for r in rec if r["var"] == v and r["level"] == f"{lv} mb" and r["end"]]
                if hit:
                    sz.append([v, lv, part, hit[0]["end"] - hit[0]["off"]])
    miss = [(v, lv) for v, levs in need.items() for lv in levs if not any(s[0] == v and s[1] == lv for s in sz)]
    print(f"\nField sizes in bytes (compressed GRIB2 message, from .idx offsets), requested v/levels: {len(sz)} found, missing {miss}")
    ser = pd.DataFrame(sz, columns=["var", "level", "file", "bytes"])
    print(f"- min {ser.bytes.min()}, median {int(ser.bytes.median())}, max {ser.bytes.max()} bytes; mean {int(ser.bytes.mean())}")
    print(f"- per variable (mean bytes): {ser.groupby('var').bytes.mean().astype(int).to_dict()}")

    # one byte-range read each
    secs = []
    for part, v, lv in (("pgrb2ap5", "TMP", "500 mb"), ("pgrb2bp5", "RH", "300 mb")):
        key, rec = rows[part]
        r0 = [r for r in rec if r["var"] == v and r["level"] == lv][0]
        t = time.time()
        r = requests.get(B_GEFS + key, headers={"Range": f"bytes={r0['off']}-{r0['end']-1}"}, timeout=60)
        dt = time.time() - t
        secs.append(dt)
        print(f"- range read {part} {v} {lv}: HTTP {r.status_code}, {len(r.content)} bytes, {dt:.2f} s, magic {r.content[:4]!r}")
    # GRIB decode check with gribberish
    try:
        import gribberish

        msg = r.content
        arr = gribberish.parse_grib_array(msg, 0)
        arr = np.asarray(arr)
        print(f"- gribberish decode of the last message: {arr.size} values, min {np.nanmin(arr):.2f}, max {np.nanmax(arr):.2f} (0.5 deg global = {361*720} points)")
    except Exception as exc:  # noqa: BLE001
        print(f"- gribberish decode not verified ({type(exc).__name__}: {exc})")

    # old v11 layout
    print("\nOld GEFS (pre 2020-09-23) layout:")
    k, _ = s3ls("gefs.20190101/00/pgrb2a/gec00.t00z.pgrb2af06", max_keys=4)
    print(f"- gefs.20190101/00/pgrb2a/: {k}")
    try:
        rec = read_idx("gefs.20190101/00/pgrb2a/gec00.t00z.pgrb2af06")
        pl = {}
        for r in rec:
            m = re.fullmatch(r"(\d+) mb", r["level"])
            if m:
                pl.setdefault(r["var"], []).append(int(m.group(1)))
        print(f"- idx records {len(rec)}; pressure-level variables {({k: sorted(v) for k, v in pl.items()})}")
    except Exception as exc:  # noqa: BLE001
        print(f"- old idx not read ({exc})")
    return {"sec": float(np.median(secs)), "bytes_mean": int(ser.bytes.mean())}


# ============================================================================ WeatherBench2
GCS = "https://storage.googleapis.com/storage/v1/b/weatherbench2/o"


def gls(prefix: str, delim: str | None = "/", n: int = 1000):
    p = {"prefix": prefix, "maxResults": n}
    if delim:
        p["delimiter"] = delim
    return requests.get(GCS, params=p, timeout=60).json()


def part_wb2() -> None:
    import numcodecs

    print("\n### WeatherBench2 public bucket (`gs://weatherbench2/datasets/`, anonymous HTTPS)\n")
    j = gls("datasets/")
    print(f"- top-level folders: {[x.split('/')[-2] for x in j.get('prefixes', [])]}")
    j = gls("datasets/ifs_ens/")
    print(f"- ifs_ens zarrs: {[x.split('/')[-2] for x in j.get('prefixes', [])]}")
    base = "https://storage.googleapis.com/weatherbench2/datasets/ifs_ens/2016-2024-1440x721.zarr/"
    md = requests.get(base + ".zmetadata", timeout=60).json()["metadata"]

    def arr(name):
        za = md[name + "/.zarray"]
        raw = requests.get(base + name + "/0", timeout=60).content
        if za["compressor"]:
            raw = numcodecs.get_codec(za["compressor"]).decode(raw)
        return np.frombuffer(raw, dtype=za["dtype"])

    lev, tm, st = arr("level"), arr("time"), arr("prediction_timedelta")
    t0 = pd.Timestamp("2016-01-01") + pd.to_timedelta(int(tm[0]), "h")
    t1 = pd.Timestamp("2016-01-01") + pd.to_timedelta(int(tm[-1]), "h")
    vars_ = {k.split("/")[0]: v for k, v in md.items() if k.endswith(".zarray")}
    pv = {k: v["shape"] for k, v in vars_.items() if len(v["shape"]) == 6}
    print(f"- `2016-2024-1440x721.zarr`: levels {lev.tolist()}; init {t0} .. {t1} ({len(tm)} inits, 00/12 UTC); "
          f"steps {st[:3].tolist()} .. {st[-1]} h ({len(st)}); members {vars_['temperature']['shape'][1]}")
    print(f"- pressure-level variables: {sorted(pv)}; chunk of `temperature` = {vars_['temperature']['chunks']} (init, member, step, level, lat, lon)")
    print("- licence file in the folder: CC BY-NC 4.0, data from the ECMWF TIGGE archive (research and education)")
    # chunk presence and sizes
    for tag, p in (("0.25 deg", "datasets/ifs_ens/2016-2024-1440x721.zarr/temperature/"),
                   ("1.5 deg", "datasets/ifs_ens/2016-2024-240x121_equiangular_with_poles_conservative.zarr/temperature/")):
        counts, sizes = [], []
        for i in (10, 500, 1500, 3000, 4500, 6000, 6500):
            it = gls(p + f"{i}.", None).get("items", [])
            counts.append(len(it))
            sizes += [int(x["size"]) for x in it]
        print(f"- {tag} `temperature`: chunks present for 7 sampled inits {counts} (expected {61 if '0.25' in tag else 8}); "
              f"median chunk {int(np.median(sizes))/1e6:.0f} MB")
    # one timed read of a 1.5 deg chunk (8 steps x 50 members x 3 levels x 121 x 240)
    key = "datasets/ifs_ens/2016-2024-240x121_equiangular_with_poles_conservative.zarr/temperature/3000.0.1.0.0.0"
    t = time.time()
    r = requests.get("https://storage.googleapis.com/weatherbench2/" + key, timeout=600)
    dt = time.time() - t
    a = np.frombuffer(numcodecs.Blosc().decode(r.content), dtype="<f4")
    print(f"- timed read of one 1.5 deg chunk (init #3000, step indices 8-15 = 48-90 h, 50 members, 3 levels): {len(r.content)/1e6:.0f} MB in {dt:.0f} s "
          f"({len(r.content)/1e6/dt:.1f} MB/s); decoded {a.size} floats (expected {8*50*3*121*240}), NaN fraction {float(np.isnan(a).mean()):.3f}")
    for p in ("gencast", "neuralgcm_ens", "fgn", "ifs_extended_range", "metar"):
        j = gls(f"datasets/{p}/")
        print(f"- {p}: {[x.split('/')[-2] for x in j.get('prefixes', [])][:6]}")


# ============================================================================ cost model
def part_cost(sec_ifs: float, sec_gefs: float, bytes_gefs: int, sec_idx: float = 0.43) -> None:
    print("\n### Cost of the sample design (1 init/week x 104 weeks, steps 24-48 h every 6 h = 5, all members)\n")
    n_init, n_step = 104, 5
    avail_old = {50, 200, 250, 300, 500, 700, 850, 925, 1000}  # IFS open-data levels before the expansion (see the `ifs` part)
    rows = []
    for ph in ("icing", "cat", "contrails"):
        nv, req = len(PHASE_VARS[ph]), PHASE_LEVELS[ph]
        old = [lv for lv in req if lv in avail_old]
        for model, mem, levs, per_msg, extra in (
            ("IFS ENS virtual, all levels (only from the expansion date)", 51, req, sec_ifs, 0.0),
            ("IFS ENS virtual, old level set (from 2024-04)", 51, old, sec_ifs, 0.0),
            ("GEFS on AWS 0.5 deg (2020-09 on)", 31, req, sec_gefs, 2 * sec_idx),  # 2 .idx files per member-step (pgrb2a + pgrb2b)
        ):
            nmsg = nv * len(levs) * mem * n_step * n_init
            secs = nmsg * per_msg + (mem * n_step * n_init * extra)
            rows.append([ph, model, f"{nv} vars x {len(levs)} levels {levs}", f"{nmsg:,}", f"{secs/3600:,.0f} h"])
    md_table(rows, ["phase", "source", "fields per member-step", "messages", f"serial time ({sec_ifs:.1f} s/msg IFS, {sec_gefs:.2f} s/range + {sec_idx:.2f} s/.idx GEFS)"])
    print(f"GEFS bytes ({bytes_gefs} B mean per message): icing {10*31*5*104*bytes_gefs/1e9:.1f} GB, CAT {20*31*5*104*bytes_gefs/1e9:.1f} GB, contrails {8*31*5*104*bytes_gefs/1e9:.1f} GB downloaded.")
    print("IFS virtual: each message is a whole global 0.25 deg GRIB field (see the `ifs` part for its size); the cost scales with messages, not points.")
    print("Parallel readers were not tested under load; the figures are serial.")


# ============================================================================ PIREPs
IEM = "https://mesonet.agron.iastate.edu/cgi-bin/request/gis/pireps.py"
NEGRE = re.compile(r"^(NEG|NEGATIVE|NONE|NIL|SMOOTH|NO)\b")


def iem_get(s: str, e: str) -> pd.DataFrame:
    for _ in range(6):
        try:
            r = requests.get(IEM, params={"sts": s + "T00:00:00Z", "ets": e + "T00:00:00Z", "fmt": "csv"}, timeout=240)
            r.raise_for_status()
            lines = r.text.strip().split("\n")
            hdr = lines[0].split(",")
            rows = []
            for ln in lines[1:]:
                f = next(csv.reader([ln])) if '"' in ln else ln.split(",")
                if len(f) > 11:  # unquoted commas inside REPORT
                    f = f[:3] + [",".join(f[3:len(f) - 7])] + f[-7:]
                if len(f) == 11:
                    rows.append(f)
            return pd.DataFrame(rows, columns=hdr)
        except Exception as exc:  # noqa: BLE001
            print(f"  retry {s}: {type(exc).__name__}", file=sys.stderr)
            time.sleep(20)
    raise RuntimeError(s)


def cls_ice(s):
    if s is None or pd.isna(s) or s in ("None", ""):
        return None
    s = s.upper()
    if NEGRE.match(s):
        return "NEG"
    if re.search(r"\b(SEV|HVY|HEAVY)", s):
        return "SEV"
    if re.search(r"\bMOD", s):
        return "MOD"
    if re.search(r"\bTR(ACE|C)?\b", s):
        return "TRACE"
    if re.search(r"\b(LGT|LT|LIGHT)\b", s):
        return "LGT"
    return "OTHER"


def cls_turb(s):
    if s is None or pd.isna(s) or s in ("None", ""):
        return None
    s = s.upper()
    if NEGRE.match(s):
        return "NEG"
    if re.search(r"\b(EXTRM|EXTREME)\b", s):
        return "EXTRM"
    if re.search(r"\bSEV", s):
        return "SEV"
    if re.search(r"\bMOD", s):
        return "MOD"
    if re.search(r"\b(LGT|LT|LIGHT)\b", s):
        return "LGT"
    return "OTHER"


def part_pirep() -> None:
    print("\n### IEM PIREP archive\n")
    print("Archive start probe (rows in 7 days from 03-03 of the year; a CSV request of one week):")
    for y in ("2000", "2001", "2002", "2003", "2006", "2010", "2015", "2020"):
        try:
            print(f"- {y}: {len(iem_get(f'{y}-03-03', f'{y}-03-10'))} rows")
        except Exception as exc:  # noqa: BLE001
            print(f"- {y}: failed ({exc})")
    weeks = [("2024-01-15", "2024-01-22"), ("2024-04-15", "2024-04-22"), ("2024-07-15", "2024-07-22"), ("2024-10-14", "2024-10-21"),
             ("2025-01-13", "2025-01-20"), ("2025-04-14", "2025-04-21"), ("2025-07-14", "2025-07-21"), ("2025-10-13", "2025-10-20")]
    frames = []
    for s, e in weeks:
        d = iem_get(s, e)
        d["week"] = s
        frames.append(d)
        print(f"- sampled week {s}: {len(d)} reports")
    d = pd.concat(frames, ignore_index=True)
    for c in ("LAT", "LON", "FL"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d["year"] = d.week.str[:4]
    d["ice"] = d.ICING.map(cls_ice)
    d["turb"] = d.TURBULENCE.map(cls_turb)
    d["cat_txt"] = d.TURBULENCE.fillna("").str.upper().str.contains(r"\bCAT\b")
    n_w = d.week.nunique()
    print(f"\nColumns: {list(d.columns[:11])}; FL is in feet (FL270 -> 27000); intensity text is free-form (examples below).")
    print(f"Reports in {n_w} sampled weeks: {len(d)} ({len(d)/n_w:,.0f}/week); per sampled week 2024 {d[d.year=='2024'].shape[0]/4:,.0f}, 2025 {d[d.year=='2025'].shape[0]/4:,.0f}.")
    print(f"Extrapolated x52 (4 weeks per year, one per season, seasonality unresolved): 2024 ~{d[d.year=='2024'].shape[0]/4*52:,.0f}, 2025 ~{d[d.year=='2025'].shape[0]/4*52:,.0f} reports/year.")
    print(f"Missing FL: {d.FL.isna().mean():.1%}; missing lat/lon: {d.LAT.isna().mean():.2%}.")
    conus = d.LAT.between(24, 50) & d.LON.between(-125, -66)
    eu = d.LAT.between(34, 72) & d.LON.between(-12, 40)
    es = d.LAT.between(35.5, 44.5) & d.LON.between(-10, 4.5)
    print(f"Inside a CONUS box (24-50N, 125-66W): {conus.mean():.1%}; inside a Europe box (34-72N, 12W-40E): {int(eu.sum())} reports; Spain box (35.5-44.5N, 10W-4.5E): {int(es.sum())} reports.")
    print("Europe-box examples:", d[eu].REPORT.head(3).tolist())
    for name, col, cl in (("ICING", "ice", "ICING"), ("TURBULENCE", "turb", "TURBULENCE")):
        nm = d[col].notna()
        print(f"\n{name}: field filled in {int(nm.sum())} of {len(d)} reports ({nm.mean():.1%}); classes {d[col].value_counts().to_dict()}")
        print(f"- NEG share of filled reports: {(d[col]=='NEG').sum()/nm.sum():.1%}; extrapolated filled reports/year ~{nm.sum()/n_w*52:,.0f}")
        print(f"- most frequent raw strings: {d[cl].value_counts().head(8).to_dict()}")
    hi = d.FL >= 18000
    print(f"\nTurbulence at FL>=180: filled {int((hi & d.turb.notna()).sum())}, NEG {int((hi & (d.turb=='NEG')).sum())}, "
          f"LGT {int((hi & (d.turb=='LGT')).sum())}, MOD+ {int((hi & d.turb.isin(['MOD','SEV','EXTRM'])).sum())}, text contains 'CAT' {int((hi & d.cat_txt).sum())} "
          "(most upper-level positives are 'CHOP' or unspecified, not tagged CAT).")
    ic = d.ice.isin(["TRACE", "LGT", "MOD", "SEV"])
    print(f"Icing positives: {int(ic.sum())} ({d[ic].ice.value_counts().to_dict()}); FL quantiles 5/50/95% positives {d[ic].FL.quantile([.05,.5,.95]).tolist()}, "
          f"NEG {d[d.ice=='NEG'].FL.quantile([.05,.5,.95]).tolist()}")
    print(f"Icing reports at FL 030-250 with a filled field: {int(((d.FL>=3000)&(d.FL<=25000)&d.ice.notna()).sum())}.")


# ============================================================================ contrails, radiosondes, ADS-B
def part_contrails() -> None:
    print("\n### OpenContrails bucket (`gs://goes_contrails_dataset`)\n")
    B = "https://storage.googleapis.com/storage/v1/b/goes_contrails_dataset/o"
    for p in ("20230419/", "20250305/"):
        j = requests.get(B, params={"prefix": p, "delimiter": "/"}, timeout=60).json()
        print(f"- {p}: files {[(i['name'].split('/')[-1], i['size']) for i in j.get('items', [])]}")
        tot, n, tok = 0, 0, None
        while True:
            q = {"prefix": p + "tfrecords/", "maxResults": 1000}
            if tok:
                q["pageToken"] = tok
            jj = requests.get(B, params=q, timeout=60).json()
            for i in jj.get("items", []):
                tot += int(i["size"])
                n += 1
            tok = jj.get("nextPageToken")
            if not tok:
                break
        print(f"  tfrecords: {n} objects, {tot/1e9:.0f} GB")
    print("- LICENSE file starts:", requests.get("https://storage.googleapis.com/goes_contrails_dataset/20250305/LICENSE", timeout=60).text[:40].strip())

    print("\n### IGRA2 radiosondes, Spain\n")
    r = requests.get("https://www.ncei.noaa.gov/pub/data/igra/igra2-station-list.txt", timeout=60)
    for ln in r.text.split("\n"):
        if ln.startswith("SPM") and ln[72:76].strip() and int(ln[72:76]) >= 2000 and int(ln[77:81]) >= 2025 or ln.startswith("SPM00008221"):
            print("-", ln)
    for u in ("https://www.ncei.noaa.gov/pub/data/igra/data/data-por/SPM00008221-data.txt.zip",
              "https://www.ncei.noaa.gov/pub/data/igra/derived/derived-por/SPM00008221-drvd.txt.zip"):
        h = requests.head(u, timeout=60)
        print(f"- {u.split('/')[-3]}/{u.split('/')[-1]}: HTTP {h.status_code}, {int(h.headers.get('Content-Length', 0))/1e6:.0f} MB, last modified {h.headers.get('Last-Modified')}")
    t = requests.get("https://www.ncei.noaa.gov/pub/data/igra/data/igra2-data-format.txt", timeout=60).text
    print("- IGRA2 data format carries:", [ln.strip()[:60] for ln in t.split("\n") if re.match(r"^(RH|DPDP|TEMP|PRESS|GPH)\s", ln)])

    print("\n### OpenSky REST probes (anonymous, one call each)\n")
    for name, url, prm in (
        ("states/all (Spain box, live)", "https://opensky-network.org/api/states/all", {"lamin": 35.5, "lomin": -10, "lamax": 44.5, "lomax": 4.5}),
        ("flights/all 2025-06-15 10:00-11:00", "https://opensky-network.org/api/flights/all", {"begin": 1749981600, "end": 1749985200}),
        ("tracks 2025-06-15", "https://opensky-network.org/api/tracks/all", {"icao24": "340123", "time": 1749981600}),
    ):
        try:
            r = requests.get(url, params=prm, timeout=60)
            body = r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text[:120]
            extra = f"{len(body['states'])} aircraft" if isinstance(body, dict) and "states" in body and body["states"] else str(body)[:120]
            print(f"- {name}: HTTP {r.status_code}; remaining credits header {r.headers.get('X-Rate-Limit-Remaining')}; {extra}")
        except Exception as exc:  # noqa: BLE001
            print(f"- {name}: failed ({type(exc).__name__}: {exc})")

    print("\n### adsb.lol daily archives (GitHub releases)\n")
    for repo in ("globe_history_2024", "globe_history_2025"):
        j = requests.get(f"https://api.github.com/repos/adsblol/{repo}/releases", params={"per_page": 2}, timeout=30).json()
        for rel in j[:2] if isinstance(j, list) else []:
            print(f"- {repo} {rel['tag_name']}: {[(a['name'], round(a['size']/1e6)) for a in rel['assets']]} (MB)")


# ============================================================================ main
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("part", choices=["ifs", "aifs", "gefsv", "gefsaws", "wb2", "cost", "pirep", "contrails", "all"])
    ap.add_argument("--sec-ifs", type=float, default=None, help="seconds per IFS virtual message (from the ifs part)")
    ap.add_argument("--sec-gefs", type=float, default=None, help="seconds per GEFS range read (from the gefsaws part)")
    ap.add_argument("--bytes-gefs", type=int, default=None, help="mean GEFS message bytes (from the gefsaws part)")
    a = ap.parse_args()
    todo = ["ifs", "aifs", "gefsv", "gefsaws", "wb2", "cost", "pirep", "contrails"] if a.part == "all" else [a.part]
    res: dict = {}
    for p in todo:
        if p == "ifs":
            res["ifs"] = part_virtual("ifs", ["temperature", "relative_humidity", "wind_u", "wind_v", "geopotential_height", "specific_humidity"], ("temperature", 24, 500))
        elif p == "aifs":
            res["aifs"] = part_virtual("aifs", ["temperature", "specific_humidity", "wind_u", "wind_v", "geopotential_height"], ("temperature", 24, 500))
        elif p == "gefsv":
            res["gefsv"] = part_virtual("gefsv", ["temperature", "relative_humidity", "wind_u", "wind_v", "geopotential_height", "icing_probability", "icing_severity"], ("temperature", 24, 500))
        elif p == "gefsaws":
            res["gefsaws"] = part_gefsaws()
        elif p == "wb2":
            part_wb2()
        elif p == "cost":
            si = a.sec_ifs or res.get("ifs", {}).get("sec")
            sg = a.sec_gefs or res.get("gefsaws", {}).get("sec")
            bg = a.bytes_gefs or res.get("gefsaws", {}).get("bytes_mean")
            if not (si and sg and bg):
                sys.exit("cost needs --sec-ifs, --sec-gefs and --bytes-gefs (or run `all`)")
            part_cost(si, sg, bg)
        elif p == "pirep":
            part_pirep()
        elif p == "contrails":
            part_contrails()


if __name__ == "__main__":
    main()
