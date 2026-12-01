"""Fog / low-visibility predictors from the dynamical.org Icechunk archives (phase 3).

Companion of :mod:`awr.sources.dynamical` (wind): same archives, same long layout, but

* configurable variable sets per extraction job (J1..J7 of the phase-3 plan),
* more airports (``FOG_SITES``), and
* **chunk-aware reading**: sites whose nearest grid points fall in the same spatial chunk
  of the archive are read together, one box read per (chunk, variable, init) instead of
  one read per (site, variable, init).  A chunk holds one init x all leads x all members
  of a 32x32 (IFS/AIFS) or 17x16 (GEFS) block of cells, so a read costs the whole chunk
  no matter how many of its cells are used.

Output: ``DATA_DIR/ens_fog/{model}/{site}/{YYYY-MM}.parquet`` (zstd), long layout
``site, init_time, lead_h, valid_time, member, grid_lat, grid_lon`` plus one float32 column
per variable, named exactly as in the archive (units as stored: K/degC per the archive,
``temperature_2m`` and ``dew_point_temperature_2m`` in degC, cloud cover in %, ...).
Jobs that write different variables for the same site and month are merged into the same
file; parquet metadata ``awr_fog`` records, per variable, the window and the date written,
which is what makes each month resumable per variable.  Logs: ``DATA_DIR/logs/extract_fog_{job}.log``.

CLI: ``python -m awr.sources.dynamical_fog extract --job J1``.  The wind output
``DATA_DIR/ens`` is never touched.
"""

from __future__ import annotations

import argparse
import calendar
import json
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

import awr  # noqa: F401  (sets SSL_CERT_FILE)
from awr.config import DATA_DIR, SITES
from awr.sources.dynamical import (
    MAX_LEAD_H,
    MODELS,
    month_windows,
    nearest_index,
    open_archive,
    retry,
)

log = logging.getLogger("awr.dynamical_fog")

# --------------------------------------------------------------------------- sites
# Airport reference points (latitude, longitude), degrees, east positive.
# LEMD / LEMG come from awr.config.SITES so their nearest grid points are exactly those of the
# wind extraction.  All other airports: OurAirports ``airports.csv``
# (https://davidmegginson.github.io/ourairports-data/airports.csv, downloaded 2026-11-30,
# ``latitude_deg`` / ``longitude_deg`` of each ICAO ident).
FOG_SITES: dict[str, tuple[float, float]] = {
    **SITES,
    "LEDA": (41.728185, 0.535023),  # Lleida-Alguaire
    "LEVD": (41.7061, -4.85194),  # Valladolid
    "LEJR": (36.744598, -6.06011),  # Jerez
    "LEZG": (41.666199, -1.04155),  # Zaragoza
    "LEZL": (37.417999, -5.89311),  # Sevilla
    "LEGR": (37.188702, -3.77736),  # Granada-Jaen
    "LEVT": (42.882801, -2.72447),  # Vitoria
    "LEPP": (42.77, -1.64633),  # Pamplona
    "LETO": (40.487875, -3.456808),  # Madrid-Torrejon
}

# Archive chunk shape (latitude, longitude) per model; verified against the opened dataset's
# encoding at run time (see ``spatial_chunks``).
SPATIAL_CHUNKS: dict[str, tuple[int, int]] = {"ifs": (32, 32), "aifs": (32, 32), "gefs": (17, 16)}


# --------------------------------------------------------------------------- jobs
@dataclass(frozen=True)
class FogJob:
    model: str
    variables: tuple[str, ...]  # archive variable names (= output column names)
    sites: tuple[str, ...]
    start: date
    end: date | None = None  # None -> today (UTC)


_GEFS_FOG = (
    "relative_humidity_2m",
    "temperature_2m",
    "total_cloud_cover_atmosphere",
    "geopotential_height_cloud_ceiling",
)
_GEFS_RAD = (
    "downward_long_wave_radiation_flux_surface",
    "precipitable_water_atmosphere",
    "pressure_reduced_to_mean_sea_level",
    "pressure_surface",
)
_IFS_SITES = ("LEMD", "LEMG", "LEDA", "LEVD", "LEJR", "LEZG", "LEZL", "LEGR", "LETO")

# Plan phase3-plan.md, section 16 (lane / order is decided by scripts/run_fog_queue.sh).
JOBS: dict[str, FogJob] = {
    "J1": FogJob(
        "gefs", _GEFS_FOG, ("LEMD", "LEMG", "LEZG", "LEJR", "LEZL", "LEVT", "LEPP", "LETO"), date(2020, 10, 1)
    ),
    "J2": FogJob("ifs", ("temperature_2m", "dew_point_temperature_2m"), _IFS_SITES, date(2020, 10, 15)),
    "J3": FogJob("gefs", _GEFS_FOG, ("LEVD", "LEDA", "LEGR"), date(2020, 10, 1)),
    "J4": FogJob(
        "ifs", ("total_cloud_cover_atmosphere", "temperature_850hpa"), _IFS_SITES, date(2020, 10, 15)
    ),
    "J5": FogJob(
        "gefs",
        _GEFS_RAD,
        ("LEMD", "LEMG", "LEZG", "LEJR", "LEZL", "LEVT", "LEPP", "LETO", "LEVD", "LEDA", "LEGR"),
        date(2020, 10, 1),
    ),
    "J6": FogJob(
        "ifs",
        ("temperature_925hpa", "downward_long_wave_radiation_flux_surface"),
        _IFS_SITES,
        date(2020, 10, 15),
    ),
    "J7": FogJob(
        "aifs",
        ("temperature_2m", "dew_point_temperature_2m", "total_cloud_cover_atmosphere", "temperature_850hpa"),
        ("LEMD", "LEMG"),
        date(2025, 7, 2),
    ),
    # Added while building phase 3 (2026-12-01): the wind of the phase-1/2 extraction
    # (DATA_DIR/ens) exists only for LEMD and LEMG, but the wind speed is a core predictor
    # and part of the L0 rule at every training airport (docs/phase3_protocol.md, deviation D2).
    "J8": FogJob(
        "gefs",
        ("wind_u_10m", "wind_v_10m"),
        ("LEMD", "LEMG", "LEZG", "LEJR", "LEZL", "LEVT", "LEPP", "LETO", "LEVD", "LEDA", "LEGR"),
        date(2020, 10, 1),
    ),
    "J9": FogJob("ifs", ("wind_u_10m", "wind_v_10m"), _IFS_SITES, date(2020, 10, 15)),
}


# --------------------------------------------------------------------------- chunk grouping
def group_sites_by_chunk(
    idx: dict[str, tuple[int, int]], chunk_lat: int, chunk_lon: int
) -> dict[tuple[int, int], list[str]]:
    """Group sites by the spatial chunk of their nearest grid point.

    ``idx`` maps site -> (lat index, lon index); chunks start at index 0 of each axis, so the
    chunk key is ``(ilat // chunk_lat, ilon // chunk_lon)``.  Sites are kept in input order.
    """
    groups: dict[tuple[int, int], list[str]] = {}
    for site, (ilat, ilon) in idx.items():
        groups.setdefault((ilat // chunk_lat, ilon // chunk_lon), []).append(site)
    return groups


def spatial_chunks(model: str, ds=None) -> tuple[int, int]:
    """(latitude, longitude) chunk shape; read from the dataset encoding when available."""
    default = SPATIAL_CHUNKS[model]
    if ds is None:
        return default
    var = next(iter(MODELS[model].variables.values()), None)
    var = var if var in ds else next(iter(ds.data_vars))
    enc = ds[var].encoding.get("chunks")
    if not enc:
        return default
    dims = dict(zip(ds[var].dims, enc))
    got = (int(dims["latitude"]), int(dims["longitude"]))
    if got != default:
        log.warning("%s: chunk shape %s differs from expected %s; using the dataset's", model, got, default)
    return got


# --------------------------------------------------------------------------- month files / resume
def fog_month_path(model: str, site: str, label: str, data_dir: Path = DATA_DIR) -> Path:
    return data_dir / "ens_fog" / model / site / f"{label}.parquet"


KEY_COLS = ["site", "init_time", "lead_h", "valid_time", "member", "grid_lat", "grid_lon"]


def read_fog_meta(path: Path) -> dict[str, list[str]]:
    """{variable: [window_first, window_last, written_date]} stored in the parquet metadata."""
    try:
        meta = pq.read_schema(path).metadata or {}
        return json.loads(meta[b"awr_fog"].decode())
    except Exception:
        return {}


def is_fog_month_complete(
    path: Path, variables: tuple[str, ...] | list[str], first: date, last: date, today: date | None = None
) -> bool:
    """Complete if every requested variable was extracted for a window covering [first, last]
    and written after the month had finished (so the last inits were already ingested).  The
    month that contains ``today`` is never complete."""
    today = today or datetime.now(UTC).date()
    month_end = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
    if today <= month_end or not path.is_file():
        return False
    meta = read_fog_meta(path)
    for v in variables:
        if v not in meta:
            return False
        try:
            w0, w1, written = (date.fromisoformat(x) for x in meta[v])
        except Exception:
            return False
        if not (w0 <= first and w1 >= last and written > month_end):
            return False
    return True


def write_fog_month(df: pd.DataFrame, path: Path, variables: list[str], first: date, last: date) -> None:
    """Write ``df`` for ``path``, merging with an existing file (other jobs' variables are kept,
    the same variables are replaced)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = read_fog_meta(path)
    if path.is_file():
        old = pq.read_table(path).to_pandas()
        old = old.drop(columns=[v for v in variables if v in old.columns])
        df = old.merge(df, on=KEY_COLS, how="outer").sort_values(
            ["init_time", "lead_h", "member"], ignore_index=True
        )
    today = datetime.now(UTC).date().isoformat()
    for v in variables:
        meta[v] = [first.isoformat(), last.isoformat(), today]
    table = pa.Table.from_pandas(df, preserve_index=False)
    table = table.replace_schema_metadata(
        {**(table.schema.metadata or {}), b"awr_fog": json.dumps(meta).encode()}
    )
    tmp = path.with_suffix(".tmp")
    pq.write_table(table, tmp, compression="zstd")
    tmp.replace(path)


# --------------------------------------------------------------------------- extraction
def extract_fog_points(
    model: str,
    variables: list[str] | tuple[str, ...],
    sites: dict[str, tuple[float, float]],
    start: date | str,
    end: date | str,
    ds=None,
    workers: int = 8,
    stats: dict | None = None,
) -> pd.DataFrame:
    """Nearest-gridpoint ensemble series for ``variables`` at ``sites``, chunk-aware.

    One read per (spatial chunk, variable, init): the bounding box of the chunk's sites,
    leads 0..78 h, all members.  Rows with every variable missing are dropped.  ``stats``
    (optional dict) receives ``reads`` (box reads done) and ``naive_reads`` (what one read
    per site would have needed).
    """
    spec = MODELS[model]
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    ds = ds if ds is not None else open_archive(model)
    missing = [v for v in variables if v not in ds]
    if missing:
        raise KeyError(f"{model}: variables not in archive: {missing}")

    inits = pd.DatetimeIndex(ds["init_time"].values)
    sel = (inits >= start) & (inits < end + pd.Timedelta(days=1)) & np.isin(inits.hour, spec.init_hours)
    init_idx = np.flatnonzero(sel)
    if len(init_idx) == 0:
        return pd.DataFrame()
    leads = pd.TimedeltaIndex(ds["lead_time"].values)
    lead_idx = np.flatnonzero(leads <= pd.Timedelta(hours=MAX_LEAD_H))
    n_lead = len(lead_idx)
    assert (lead_idx == np.arange(n_lead)).all(), "lead_time must be sorted ascending"
    members = np.asarray(ds["ensemble_member"].values)
    lat, lon = np.asarray(ds["latitude"].values), np.asarray(ds["longitude"].values)

    idx = {s: (nearest_index(lat, la), nearest_index(lon, lo)) for s, (la, lo) in sites.items()}
    groups = group_sites_by_chunk(idx, *spatial_chunks(model, ds))
    box = {}  # group key -> (lat0, lat1, lon0, lon1) inclusive index bounds
    for key, members_of in groups.items():
        ilats = [idx[s][0] for s in members_of]
        ilons = [idx[s][1] for s in members_of]
        box[key] = (min(ilats), max(ilats), min(ilons), max(ilons))

    jobs = [(key, var, k, int(i)) for key in groups for var in variables for k, i in enumerate(init_idx)]
    if stats is not None:
        stats["reads"] = len(jobs)
        stats["naive_reads"] = len(sites) * len(variables) * len(init_idx)
        stats["groups"] = {str(k): v for k, v in groups.items()}

    def read(job):
        key, var, _, i = job
        la0, la1, lo0, lo1 = box[key]
        da = ds[var].isel(
            latitude=slice(la0, la1 + 1),
            longitude=slice(lo0, lo1 + 1),
            init_time=i,
            lead_time=slice(0, n_lead),
        )
        return retry(
            lambda: da.transpose("lead_time", "ensemble_member", "latitude", "longitude").values,
            f"read {var} init#{i} chunk{key}",
        )

    values = {
        (s, v): np.full((len(init_idx), n_lead, len(members)), np.nan, dtype="float32")
        for s in sites
        for v in variables
    }
    with ThreadPoolExecutor(workers) as pool:
        for job, cube in zip(jobs, pool.map(read, jobs)):
            key, var, k, _ = job
            la0, _, lo0, _ = box[key]
            for s in groups[key]:
                values[(s, var)][k] = cube[:, :, idx[s][0] - la0, idx[s][1] - lo0]

    shape = (len(init_idx), n_lead, len(members))
    ii, ll, mm = (a.ravel() for a in np.meshgrid(*(np.arange(n) for n in shape), indexing="ij"))
    init_t, lead_t = inits[init_idx][ii], leads[lead_idx][ll]
    frames = []
    for s in sites:
        df = pd.DataFrame(
            {
                "site": s,
                "init_time": init_t.tz_localize("UTC"),
                "lead_h": (lead_t / pd.Timedelta(hours=1)).astype("int16"),
                "valid_time": (init_t + lead_t).tz_localize("UTC"),
                "member": members[mm].astype("int16"),
                "grid_lat": np.float32(lat[idx[s][0]]),
                "grid_lon": np.float32(lon[idx[s][1]]),
            }
        )
        for v in variables:
            df[v] = values[(s, v)].ravel()
        frames.append(df)
    out = pd.concat(frames, ignore_index=True)
    return out.dropna(subset=list(variables), how="all").reset_index(drop=True)


def run_job(
    model: str,
    variables: tuple[str, ...],
    site_names: tuple[str, ...],
    start: date,
    end: date,
    workers: int = 8,
    data_dir: Path = DATA_DIR,
) -> None:
    for label, first, last in month_windows(start, end):
        todo = [
            s
            for s in site_names
            if not is_fog_month_complete(fog_month_path(model, s, label, data_dir), variables, first, last)
        ]
        if not todo:
            log.info("%s %s: complete, skipped", model, label)
            continue
        t0 = time.time()
        stats: dict = {}
        ds = open_archive(model)
        df = extract_fog_points(
            model,
            variables,
            {s: FOG_SITES[s] for s in todo},
            first,
            last,
            ds=ds,
            workers=workers,
            stats=stats,
        )
        if df.empty:
            log.info("%s %s: no data in archive for this window", model, label)
            continue
        for site, sub in df.groupby("site"):
            write_fog_month(
                sub.reset_index(drop=True),
                fog_month_path(model, site, label, data_dir),
                list(variables),
                first,
                last,
            )
        log.info(
            "%s %s: %d sites, %d rows/site, %d inits, reads %d (naive %d), %.0f s",
            model,
            label,
            len(todo),
            len(df) // len(todo),
            df["init_time"].nunique(),
            stats["reads"],
            stats["naive_reads"],
            time.time() - t0,
        )


def setup_logging(job: str, data_dir: Path = DATA_DIR) -> None:
    (data_dir / "logs").mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    root = logging.getLogger("awr")
    root.setLevel(logging.INFO)
    for h in (
        logging.FileHandler(data_dir / "logs" / f"extract_fog_{job}.log"),
        logging.StreamHandler(sys.stdout),
    ):
        h.setFormatter(fmt)
        root.addHandler(h)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m awr.sources.dynamical_fog")
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract", help="run one extraction job (J1..J7), month by month, resumable")
    e.add_argument("--job", required=True, choices=sorted(JOBS))
    e.add_argument("--workers", type=int, default=8)
    e.add_argument("--start", type=date.fromisoformat, help="override the job's start date (smoke tests)")
    e.add_argument("--end", type=date.fromisoformat, help="override the job's end date (default: today)")
    args = p.parse_args(argv)
    job = JOBS[args.job]
    start = args.start or job.start
    end = args.end or job.end or datetime.now(UTC).date()
    setup_logging(args.job)
    log.info(
        "start job=%s model=%s vars=%s sites=%s %s..%s",
        args.job,
        job.model,
        job.variables,
        job.sites,
        start,
        end,
    )
    run_job(job.model, job.variables, job.sites, start, end, workers=args.workers)
    log.info("done job=%s", args.job)


if __name__ == "__main__":
    main()
