"""Extract point time series for the airports from the dynamical.org Icechunk archives.

Units are kept as stored: wind components and gusts in m/s.
  - ``u10`` / ``v10``: 10 m eastward / northward wind (instantaneous, at valid_time).
  - ``gust``: IFS ``10fg`` is the maximum gust since the previous post-processing step
    (3 h in the 3-hourly part of the run), NaN at lead 0; GEFS ``wind_gust_surface`` is
    the model's surface gust field (present at lead 0 too).
  - AIFS ENS has no gust field, so its frames have no ``gust`` column.

Output: ``DATA_DIR/ens/{model}/{site}/{YYYY-MM}.parquet`` (zstd), one per month.
"""
from __future__ import annotations

import argparse
import calendar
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

STAC_CATALOG = "https://stac.dynamical.org/catalog.json"
MAX_LEAD_H = 78
RETRIES = 5


@dataclass(frozen=True)
class ModelSpec:
    collection: str
    variables: dict[str, str]  # output column -> archive variable
    init_hours: tuple[int, ...] = (0,)  # init hours (UTC) to keep


MODELS: dict[str, ModelSpec] = {
    "ifs": ModelSpec(
        "ecmwf-ifs-ens-forecast-15-day-0-25-degree",
        {"u10": "wind_u_10m", "v10": "wind_v_10m", "gust": "wind_gust_10m"},
    ),
    "gefs": ModelSpec(
        "noaa-gefs-forecast-35-day",
        {"u10": "wind_u_10m", "v10": "wind_v_10m", "gust": "wind_gust_surface"},
    ),
    "aifs": ModelSpec(
        "ecmwf-aifs-ens-forecast",
        {"u10": "wind_u_10m", "v10": "wind_v_10m"},
    ),
}

log = logging.getLogger("awr.dynamical")


# --------------------------------------------------------------------------- helpers
def month_windows(start: date, end: date) -> list[tuple[str, date, date]]:
    """Split [start, end] into calendar months: [(YYYY-MM, first_day, last_day), ...]."""
    out = []
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        first = max(start, date(y, m, 1))
        last = min(end, date(y, m, calendar.monthrange(y, m)[1]))
        out.append((f"{y:04d}-{m:02d}", first, last))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def month_path(model: str, site: str, label: str, data_dir: Path = DATA_DIR) -> Path:
    return data_dir / "ens" / model / site / f"{label}.parquet"


def _window_meta(first: date, last: date) -> dict[bytes, bytes]:
    return {b"awr_window": f"{first.isoformat()}/{last.isoformat()}".encode()}


def is_month_complete(path: Path, first: date, last: date, today: date | None = None) -> bool:
    """A month file is complete if it covers the requested window and was written after
    the month had finished (so the last inits were already ingested). The month that
    contains ``today`` is never complete."""
    today = today or datetime.now(UTC).date()
    if not path.is_file():
        return False
    month_end = date(first.year, first.month, calendar.monthrange(first.year, first.month)[1])
    if today <= month_end:
        return False
    try:
        meta = pq.read_schema(path).metadata or {}
        w0, w1 = meta[b"awr_window"].decode().split("/")
    except Exception:
        return False
    if not (date.fromisoformat(w0) <= first and date.fromisoformat(w1) >= last):
        return False
    written = datetime.fromtimestamp(path.stat().st_mtime, UTC).date()
    return written > month_end


def nearest_index(coord: np.ndarray, value: float) -> int:
    """Index of the grid coordinate nearest to ``value``."""
    return int(np.abs(np.asarray(coord, dtype="float64") - value).argmin())


def retry(fn, what: str, tries: int = RETRIES, base_sleep: float = 5.0):
    for k in range(tries):
        try:
            return fn()
        except Exception as exc:  # network / transient storage errors surface as many types
            if k == tries - 1:
                raise
            wait = base_sleep * 2**k
            log.warning("%s failed (%s: %s); retry %d/%d in %.0fs", what, type(exc).__name__, exc, k + 1, tries - 1, wait)
            time.sleep(wait)


def open_archive(model: str):
    """Open the model's Icechunk archive lazily as an xarray Dataset (no dask)."""
    import icechunk
    import pystac
    import xarray as xr

    spec = MODELS[model]

    def _open():
        cat = pystac.Catalog.from_file(STAC_CATALOG)
        href = cat.get_child(spec.collection).assets["icechunk-https"].href
        repo = icechunk.Repository.open(icechunk.http_storage(href))
        return xr.open_zarr(repo.readonly_session("main").store, chunks=None)

    return retry(_open, f"open {model}")


# --------------------------------------------------------------------------- extraction
def extract_points(
    model: str,
    start: date | str,
    end: date | str,
    ds=None,
    sites: dict[str, tuple[float, float]] | None = None,
    workers: int = 24,
) -> pd.DataFrame:
    """Nearest-gridpoint ensemble wind series for each site, long format.

    Columns: site, init_time (UTC), lead_h, valid_time (UTC), member, grid_lat, grid_lon,
    u10, v10 [, gust] (float32, m/s). Only inits at 00 UTC (``MODELS[model].init_hours``)
    with start <= init date <= end and leads 0..78 h at the archive's native steps.
    Rows with all variables missing (inits not yet ingested) are dropped.
    """
    spec = MODELS[model]
    sites = sites or SITES
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    ds = ds if ds is not None else open_archive(model)

    inits = pd.DatetimeIndex(ds["init_time"].values)
    sel = (inits >= start) & (inits < end + pd.Timedelta(days=1)) & np.isin(inits.hour, spec.init_hours)
    init_idx = np.flatnonzero(sel)
    leads = pd.TimedeltaIndex(ds["lead_time"].values)
    lead_idx = np.flatnonzero(leads <= pd.Timedelta(hours=MAX_LEAD_H))
    if len(init_idx) == 0:
        return pd.DataFrame()
    members = np.asarray(ds["ensemble_member"].values)
    lat, lon = np.asarray(ds["latitude"].values), np.asarray(ds["longitude"].values)

    # Lazy (non-dask) backend arrays: building a dask graph over the ~2M chunks of the
    # whole archive is far slower than the reads. One task = one chunk read.
    n_lead = len(lead_idx)
    assert (lead_idx == np.arange(n_lead)).all(), "lead_time must be sorted ascending"
    meta, jobs = {}, []
    for site, (slat, slon) in sites.items():
        ilat, ilon = nearest_index(lat, slat), nearest_index(lon, slon)
        meta[site] = (float(lat[ilat]), float(lon[ilon]))
        for col, var in spec.variables.items():
            for k, i in enumerate(init_idx):
                jobs.append((site, col, k, var, ilat, ilon, int(i)))

    def read(job):
        site, col, k, var, ilat, ilon, i = job
        da = ds[var].isel(latitude=ilat, longitude=ilon, init_time=i, lead_time=slice(0, n_lead))
        return retry(lambda: da.transpose("lead_time", "ensemble_member").values, f"read {var} init#{i}")

    arrays = {
        (site, col): np.full((len(init_idx), n_lead, len(members)), np.nan, dtype="float32")
        for site in sites
        for col in spec.variables
    }
    with ThreadPoolExecutor(workers) as pool:
        for job, arr in zip(jobs, pool.map(read, jobs)):
            arrays[(job[0], job[1])][job[2]] = arr
    values = arrays

    shape = (len(init_idx), len(lead_idx), len(members))
    ii, ll, mm = (a.ravel() for a in np.meshgrid(*(np.arange(n) for n in shape), indexing="ij"))
    init_t = inits[init_idx][ii]
    lead_t = leads[lead_idx][ll]
    frames = []
    for site in sites:
        df = pd.DataFrame(
            {
                "site": site,
                "init_time": init_t.tz_localize("UTC"),
                "lead_h": (lead_t / pd.Timedelta(hours=1)).astype("int16"),
                "valid_time": (init_t + lead_t).tz_localize("UTC"),
                "member": members[mm].astype("int16"),
                "grid_lat": np.float32(meta[site][0]),
                "grid_lon": np.float32(meta[site][1]),
            }
        )
        for col in spec.variables:
            df[col] = np.asarray(values[(site, col)], dtype="float32").ravel()
        frames.append(df)
    out = pd.concat(frames, ignore_index=True)
    out = out.dropna(subset=list(spec.variables), how="all").reset_index(drop=True)
    return out


def write_month(df: pd.DataFrame, path: Path, first: date, last: date) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pandas(df, preserve_index=False)
    table = table.replace_schema_metadata({**(table.schema.metadata or {}), **_window_meta(first, last)})
    tmp = path.with_suffix(".tmp")
    pq.write_table(table, tmp, compression="zstd")
    tmp.replace(path)


def run_extract(model: str, start: date, end: date, workers: int = 24, data_dir: Path = DATA_DIR) -> None:
    sites = list(SITES)
    for label, first, last in month_windows(start, end):
        paths = {s: month_path(model, s, label, data_dir) for s in sites}
        if all(is_month_complete(p, first, last) for p in paths.values()):
            log.info("%s %s: complete, skipped", model, label)
            continue
        t0 = time.time()
        ds = open_archive(model)
        df = extract_points(model, first, last, ds=ds, workers=workers)
        if df.empty:
            log.info("%s %s: no data in archive for this window", model, label)
            continue
        for site, sub in df.groupby("site"):
            write_month(sub.reset_index(drop=True), paths[site], first, last)
        log.info(
            "%s %s: %d rows/site, %d inits, %.0f s",
            model, label, len(df) // len(sites), df["init_time"].nunique(), time.time() - t0,
        )


def setup_logging(model: str, data_dir: Path = DATA_DIR) -> None:
    (data_dir / "logs").mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    root = logging.getLogger("awr")
    root.setLevel(logging.INFO)
    for h in (logging.FileHandler(data_dir / "logs" / f"extract_{model}.log"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt)
        root.addHandler(h)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m awr.sources.dynamical")
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("extract", help="extract nearest-gridpoint series month by month")
    e.add_argument("--model", required=True, choices=sorted(MODELS))
    e.add_argument("--start", required=True, type=date.fromisoformat)
    e.add_argument("--end", type=date.fromisoformat, default=datetime.now(UTC).date())
    e.add_argument("--workers", type=int, default=24)
    args = p.parse_args(argv)
    setup_logging(args.model)
    log.info("start model=%s %s..%s", args.model, args.start, args.end)
    run_extract(args.model, args.start, args.end, workers=args.workers)
    log.info("done model=%s", args.model)


if __name__ == "__main__":
    main()
