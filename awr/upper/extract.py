"""Streaming extraction of the upper-air primitives, one init at a time, resumable.

Per init: every (lead, member) is a task -- read its fields by byte range, derive the primitives at the
requested cells, drop the grids.  At most ``workers`` member-leads are in memory (55 float32 global
fields, about 57 MB, for ``icing_cat``).  Output (zstd parquet) under ``DATA_DIR/upper/{job}/`` (or ``{job_dir}``)::

    {table}/{YYYY-MM}.parquet       one file per table and month of init (final)
    _parts/{YYYYMMDDHH[_rN]}/{table}.parquet + _SUCCESS   finished attempts not yet merged
    points.csv                      point -> cell mapping of fixed points (when used)
    _manifest/{YYYY-MM}.json        per init: member-leads missing (HTTP 404) and attempts

An init is done when it is in its month's manifest or has a ``_SUCCESS`` part.  When every scheduled init
of a month is done the parts are merged into the month files (existing inits kept, so densifying a schedule
later only adds inits) and deleted; the manifest keeps the gaps, and later runs re-extract the leads with
gaps (up to ``MAX_ATTEMPTS`` attempts).  Before each init and each merge the free space under ``DATA_DIR``
is checked: below ``MIN_FREE_GB`` the run waits or stops (:class:`LowDisk`).
"""
from __future__ import annotations

import json
import logging
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from awr.config import DATA_DIR
from awr.upper import derive, gefs, points as pts
from awr.upper.schema import (
    CAT_LEVELS,
    CONTRAIL_LEVELS,
    ICING_LEVELS,
    JOBS,
    SCHEMA_VERSION,
    Job,
    coerce,
    validate,
)

MIN_FREE_GB = 1.5
META_KEY = b"awr_upper"

log = logging.getLogger("awr.upper")


class LowDisk(RuntimeError):
    pass


def free_gb(path: Path) -> float:
    path = Path(path)
    while not path.exists():
        path = path.parent
    return shutil.disk_usage(path).free / 1e9


def check_disk(path: Path, min_free_gb: float = MIN_FREE_GB, wait_h: float = 0.0, poll_s: float = 600.0) -> None:
    """Raise :class:`LowDisk` if free space stays below ``min_free_gb`` for ``wait_h`` hours."""
    deadline = time.time() + wait_h * 3600.0
    while True:
        free = free_gb(path)
        if free >= min_free_gb:
            return
        if time.time() >= deadline:
            raise LowDisk(f"{free:.2f} GB free under {path} < {min_free_gb} GB")
        log.warning("low disk: %.2f GB free < %.1f GB; waiting %.0f s", free, min_free_gb, poll_s)
        time.sleep(poll_s)


def init_schedule(start: date, end: date, every_days: int, hour: int = 0) -> list[datetime]:
    """Inits at ``hour`` UTC every ``every_days`` days from ``start`` (anchor) to ``end`` inclusive."""
    out, d = [], start
    while d <= end:
        out.append(datetime(d.year, d.month, d.day, hour))
        d += timedelta(days=every_days)
    return out


# ------------------------------------------------------------------------------------------ sources
@dataclass(frozen=True)
class Source:
    """A model archive: its grid and a ``fetch(init, member, lead, fields, max_gap=, stats=)`` function."""

    name: str
    lat: np.ndarray
    lon: np.ndarray
    n_members: int
    fetch: object


GEFS = Source("gefs", gefs.LAT, gefs.LON, gefs.N_MEMBERS, gefs.fetch_fields)


# ------------------------------------------------------------------------------------------- cells
@dataclass
class CellPlan:
    """Cells to sample per lead and per table (arrays of (ilat, ilon))."""

    by_lead: dict[int, dict[str, np.ndarray]]

    def union(self, lead: int) -> np.ndarray:
        arrs = [a for a in self.by_lead[lead].values() if len(a)]
        if not arrs:
            return np.empty((0, 2), dtype="int64")
        return np.unique(np.concatenate(arrs), axis=0)


def plan_cells(job: Job, init: datetime, fixed: pd.DataFrame | None = None, dynamic: pd.DataFrame | None = None,
               tol_h: float = 2.0, radius: int = 0, source: Source = GEFS, box: dict | None = None) -> CellPlan:
    """Cells per lead and table.  ``box`` replaces the Iberian box of ``contrails``; an empty ``fixed`` frame
    means no station / route points (box only).  ``icing_iagos`` uses dynamic points only."""
    by_lead: dict[int, dict[str, np.ndarray]] = {}
    for lead in job.leads_h:
        if job.name == "contrails":
            if fixed is None:
                raise ValueError("contrails needs fixed points")
            by_lead[lead] = {
                "contrail_points": fixed[["ilat", "ilon"]].drop_duplicates().to_numpy("int64"),
                "contrail_box": pts.box_cells(**({"box": box} if box else {}), grid_lat=source.lat, grid_lon=source.lon),
            }
        elif job.name == "icing_iagos":
            if dynamic is None:
                raise ValueError("icing_iagos needs dynamic points (IAGOS layer centres)")
            vt = pd.Timestamp(init, tz="UTC") + pd.Timedelta(hours=lead)
            cells = pts.dynamic_cells(dynamic, vt, tol_h, radius, source.lat, source.lon)
            by_lead[lead] = {"icing_points": cells, "surface_points": cells}
        elif job.name == "icing_cat":
            if dynamic is None and fixed is None:
                raise ValueError("icing_cat needs dynamic (PIREP) points and/or fixed (route) points")
            parts = []
            if dynamic is not None:
                vt = pd.Timestamp(init, tz="UTC") + pd.Timedelta(hours=lead)
                parts.append(pts.dynamic_cells(dynamic, vt, tol_h, radius, source.lat, source.lon))
            if fixed is not None and len(fixed):
                parts.append(fixed[["ilat", "ilon"]].to_numpy("int64"))
            cells = np.unique(np.concatenate(parts), axis=0) if parts else np.empty((0, 2), "int64")
            by_lead[lead] = {"icing_points": cells, "cat_points": cells}
        else:
            raise ValueError(job.name)
    return CellPlan(by_lead)


# ------------------------------------------------------------------------------------- one init
@dataclass
class InitResult:
    tables: dict[str, pd.DataFrame]
    missing: list[tuple[int, int]] = field(default_factory=list)  # (lead, member) not on the server
    seconds: float = 0.0


def _member_task(job: Job, init: datetime, lead: int, member: int, sub: dict[str, np.ndarray],
                 max_gap: int, stats: gefs.FetchStats | None, source: Source):
    wanted = list(job.fields) + (list(job.control_fields) if member == 0 else [])
    grids = source.fetch(init, member, lead, wanted, max_gap=max_gap, stats=stats)
    lat, lon = source.lat, source.lon
    it = pd.Timestamp(init, tz="UTC")
    out: dict[str, object] = {}
    if job.name == "icing_iagos":
        c = sub["icing_points"]
        if len(c):
            out["icing_points"] = derive.long_frame(derive.icing_values(grids, c), c, ICING_LEVELS, lat, lon, it, lead, member)
            if member == 0:
                out["surface_points"] = derive.surface_frame(grids, sub["surface_points"], lat, lon, it, lead)
    elif job.name == "icing_cat":
        c = sub["icing_points"]
        if len(c):
            out["icing_points"] = derive.long_frame(derive.icing_values(grids, c), c, ICING_LEVELS, lat, lon, it, lead, member)
            out["cat_points"] = derive.long_frame(derive.cat_values(grids, c, lat, lon), c, CAT_LEVELS, lat, lon, it, lead, member)
    else:
        c = sub["contrail_points"]
        if len(c):
            out["contrail_points"] = derive.long_frame(derive.contrail_values(grids, c), c, CONTRAIL_LEVELS, lat, lon, it, lead, member)
        b = sub["contrail_box"]
        vals = derive.contrail_values(grids, b)
        out["_box_tq"] = (vals["t"], vals["q"])
    del grids
    return out


def extract_init(job: Job, init: datetime, plan: CellPlan, workers: int = 4, max_gap: int = 0,
                 stats: gefs.FetchStats | None = None, members: list[int] | None = None,
                 source: Source = GEFS) -> InitResult:
    """Extract one init (all leads x members) and return the frames of every table of the job."""
    t0 = time.time()
    members = list(range(source.n_members)) if members is None else members
    tasks = [(lead, m) for lead in job.leads_h for m in members if len(plan.union(lead))]

    def run(task):
        lead, m = task
        try:
            return task, _member_task(job, init, lead, m, plan.by_lead[lead], max_gap, stats, source)
        except FileNotFoundError as exc:
            log.warning("%s %s lead %d member %d: missing (%s)", job.name, init, lead, m, exc)
            return task, None

    frames: dict[str, list[pd.DataFrame]] = {t: [] for t in job.tables}
    box: dict[int, dict[int, tuple[np.ndarray, np.ndarray]]] = {}
    missing = []
    with ThreadPoolExecutor(max(1, workers)) as pool:
        for (lead, m), res in pool.map(run, tasks):
            if res is None:
                missing.append((lead, m))
                continue
            for k, v in res.items():
                if k == "_box_tq":
                    box.setdefault(lead, {})[m] = v
                else:
                    frames[k].append(v)
    if job.name == "contrails":
        it = pd.Timestamp(init, tz="UTC")
        for lead, by_m in box.items():
            ms = sorted(by_m)
            t = np.stack([by_m[m][0] for m in ms])
            q = np.stack([by_m[m][1] for m in ms])
            frames["contrail_box"].append(
                derive.box_summary(t, q, plan.by_lead[lead]["contrail_box"], source.lat, source.lon, it, lead))
    tables = {}
    for t, lst in frames.items():
        df = pd.concat(lst, ignore_index=True) if lst else None
        tables[t] = coerce(df, t) if df is not None and len(df) else None
    return InitResult(tables, missing, time.time() - t0)


# -------------------------------------------------------------------------------------- storage
def job_root(job: str, data_dir: Path = DATA_DIR) -> Path:
    return Path(data_dir) / "upper" / job


def month_label(init: datetime) -> str:
    return f"{init:%Y-%m}"


def _init_tag(init: datetime) -> str:
    return f"{init:%Y%m%d%H}"


def _write_parquet(df: pd.DataFrame, path: Path, meta: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pandas(df, preserve_index=False)
    table = table.replace_schema_metadata({**(table.schema.metadata or {}), META_KEY: json.dumps(meta).encode()})
    tmp = path.with_suffix(".tmp")
    pq.write_table(table, tmp, compression="zstd")
    tmp.replace(path)


def read_meta(path: Path) -> dict:
    try:
        md = pq.read_schema(path).metadata or {}
        return json.loads(md[META_KEY].decode())
    except Exception:
        return {}


def _part_dir(root: Path, init: datetime, attempt: int) -> Path:
    return root / "_parts" / (_init_tag(init) + ("" if attempt == 1 else f"_r{attempt}"))


def _manifest_path(root: Path, month: str) -> Path:
    return root / "_manifest" / f"{month}.json"


def read_manifest(root: Path, month: str) -> dict[str, dict]:
    """{init iso: {"missing": [[lead, member], ...], "attempts": n}} of the merged inits of a month."""
    p = _manifest_path(root, month)
    return json.loads(p.read_text())["inits"] if p.is_file() else {}


def _write_manifest(root: Path, month: str, inits: dict[str, dict], schema_version: str = SCHEMA_VERSION) -> None:
    p = _manifest_path(root, month)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"schema_version": schema_version, "inits": dict(sorted(inits.items()))}, indent=1))
    tmp.replace(p)


def write_part(job: Job, init: datetime, res: InitResult, root: Path, extra_meta: dict, attempt: int = 1) -> None:
    d = _part_dir(root, init, attempt)
    d.mkdir(parents=True, exist_ok=True)
    for t, df in res.tables.items():
        if df is None:
            continue
        validate(df, t)
        _write_parquet(df, d / f"{t}.parquet", {"schema_version": job.schema_version, "job": job.name,
                                               "inits": [init.isoformat()], **extra_meta})
    (d / "_SUCCESS").write_text(json.dumps({"init": init.isoformat(), "attempt": attempt,
                                            "missing": [list(x) for x in res.missing],
                                            "seconds": round(res.seconds, 1),
                                            "written": datetime.now(timezone.utc).isoformat()}))


def _parts_of(root: Path, month: str) -> list[Path]:
    base = root / "_parts"
    if not base.is_dir():
        return []
    return sorted((d for d in base.glob(month.replace("-", "") + "*") if (d / "_SUCCESS").is_file()),
                  key=lambda d: (d.name[:10], json.loads((d / "_SUCCESS").read_text())["attempt"]))


def done_inits(job: Job, root: Path, month: str) -> dict[str, dict]:
    """Inits already extracted (merged or waiting in ``_parts``) -> {"missing": [...], "attempts": n, "merged": bool}."""
    done = {k: {**v, "merged": True} for k, v in read_manifest(root, month).items()}
    for d in _parts_of(root, month):
        info = json.loads((d / "_SUCCESS").read_text())
        done[info["init"]] = {"missing": info["missing"], "attempts": info["attempt"], "merged": False}
    return done


def merge_month(job: Job, root: Path, month: str, extra_meta: dict) -> None:
    """Fold the finished parts of ``month`` into the month files, update the gap manifest, delete the parts.

    Parts are applied in (init, attempt) order and later rows replace earlier ones with the same key, so a
    retry of some leads overwrites them.  The manifest keeps, per init, the member-leads still missing after
    the latest attempt (a gap is never forgotten: it stays listed until a retry fills it).
    """
    parts = _parts_of(root, month)
    if not parts:
        return
    manifest = read_manifest(root, month)
    for d in parts:
        info = json.loads((d / "_SUCCESS").read_text())
        manifest[info["init"]] = {"missing": info["missing"], "attempts": info["attempt"]}
    for t in job.tables:
        p = root / t / f"{month}.parquet"
        frames = [pd.read_parquet(p)] if p.is_file() else []
        frames += [pd.read_parquet(d / f"{t}.parquet") for d in parts if (d / f"{t}.parquet").is_file()]
        if not frames:
            continue
        df = coerce(pd.concat(frames, ignore_index=True), t)
        keys = [c for c in ("init_time", "lead_h", "member", "ilat", "ilon", "level_hpa") if c in df.columns]
        df = df.drop_duplicates(subset=keys, keep="last")
        df = coerce(df, t)
        validate(df, t)
        _write_parquet(df, p, {"schema_version": job.schema_version, "job": job.name,
                               "inits": sorted(manifest), **extra_meta})
    _write_manifest(root, month, manifest, job.schema_version)
    for d in parts:
        shutil.rmtree(d)
    log.info("%s %s: merged %d part(s) into the month files", job.name, month, len(parts))


# ------------------------------------------------------------------------------------------ runner
MAX_ATTEMPTS = 3  # design choice: a member-lead still missing after 3 runs is a recorded archive gap


def run(job_name: str, inits: list[datetime], fixed: pd.DataFrame | None = None, dynamic: pd.DataFrame | None = None,
        tol_h: float = 2.0, radius: int = 0, workers: int = 4, max_gap: int = 0, data_dir: Path = DATA_DIR,
        min_free_gb: float = MIN_FREE_GB, wait_low_disk_h: float = 0.0, source: Source = GEFS,
        job_dir: str | None = None, box: dict | None = None) -> dict:
    """Extract every init of ``inits`` not yet done and retry recorded gaps; returns counters.

    Stops on :class:`LowDisk`.  An init with missing member-leads (HTTP 404) is complete for scheduling
    but its gaps are listed in ``_manifest/{month}.json`` and the affected leads are re-extracted on the
    next runs, up to ``MAX_ATTEMPTS`` attempts in total.

    ``job_dir`` writes under ``upper/{job_dir}`` instead of ``upper/{job}`` (targeted runs never mix with the
    regular schedule); ``box`` replaces the Iberian box of the ``contrails`` job.
    """
    import dataclasses

    job = JOBS[job_name]
    root = job_root(job_dir or (job_name if source.name == "gefs" else f"{job_name}_{source.name}"), data_dir)
    root.mkdir(parents=True, exist_ok=True)
    meta = {"tol_h": tol_h, "radius": radius}
    if box is not None:
        meta["box"] = dict(box)
    if fixed is not None and len(fixed):
        fixed.to_csv(root / "points.csv", index=False)
        meta["fixed_points_sha"] = pts.frame_sha(fixed)
    if dynamic is not None:
        meta["dynamic_points_sha"] = pts.frame_sha(dynamic)
    by_month: dict[str, list[datetime]] = {}
    for it in sorted(inits):
        by_month.setdefault(month_label(it), []).append(it)
    counts = {"done_before": 0, "extracted": 0, "retried": 0, "failed": 0, "empty": 0}
    for month, month_inits in by_month.items():
        done = done_inits(job, root, month)
        empty: set[str] = set()
        for it in month_inits:
            key = it.isoformat()
            state = done.get(key)
            if state is not None:
                retry = state["merged"] and state["missing"] and state["attempts"] < MAX_ATTEMPTS
                if not retry:
                    counts["done_before"] += 1
                    continue
                run_job = dataclasses.replace(job, leads_h=tuple(sorted({int(x[0]) for x in state["missing"]})))
                attempt = state["attempts"] + 1
            else:
                run_job, attempt = job, 1
            check_disk(data_dir, min_free_gb, wait_low_disk_h)
            plan = plan_cells(run_job, it, fixed, dynamic, tol_h, radius, source, box)
            if not any(len(plan.union(lead)) for lead in run_job.leads_h):
                # nothing to sample (e.g. no PIREP yet): not marked done, so a later run with more points
                # extracts it; it does not block the month merge either.
                counts["empty"] += 1
                empty.add(key)
                continue
            stats = gefs.FetchStats()
            try:
                res = extract_init(run_job, it, plan, workers=workers, max_gap=max_gap, stats=stats, source=source)
            except LowDisk:
                raise
            except Exception as exc:  # network exhausted retries, decode error: retry on next run
                counts["failed"] += 1
                log.error("%s %s failed: %s: %s", job_name, it, type(exc).__name__, exc)
                continue
            write_part(job, it, res, root, meta, attempt=attempt)
            done[key] = {"missing": [list(x) for x in res.missing], "attempts": attempt, "merged": False}
            counts["extracted" if attempt == 1 else "retried"] += 1
            rows = {t: (0 if df is None else len(df)) for t, df in res.tables.items()}
            log.info("%s %s (attempt %d): %.0f s, %d req + %d idx, %.1f MB, rows %s, missing %d",
                     job_name, it.strftime("%Y-%m-%d %H"), attempt, res.seconds, stats.requests, stats.idx_requests,
                     stats.bytes / 1e6, rows, len(res.missing))
        if all(it.isoformat() in done or it.isoformat() in empty for it in month_inits):
            check_disk(data_dir, min_free_gb, wait_low_disk_h)
            merge_month(job, root, month, meta)
    return counts
