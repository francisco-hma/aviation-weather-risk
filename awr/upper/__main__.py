"""Command line for the upper-air layer.

    python -m awr.upper schema
    python -m awr.upper pilot [--init 2024-10-01] [--threads 1,4,6] [--max-gap 0,1000000]
    python -m awr.upper extract --job contrails --start 2020-10-01 --end 2026-11-30 --every-days 1
    python -m awr.upper extract --job icing_cat --pirep-dir $AWR_DATA_DIR/pirep --start 2023-01-01 --every-days 13
    python -m awr.upper status --job contrails
    # targeted runs (phase 6 / IAGOS addendum): explicit init days, a box override, a separate directory
    python -m awr.upper extract --job contrails --inits inits.txt --job-dir contrails_iagos_iberia
    python -m awr.upper extract --job contrails --inits inits.txt --box 44,52,-10,10 --no-fixed --job-dir contrails_iagos_france
    python -m awr.upper extract --job icing_iagos --inits inits.txt --points iagos_points.parquet --tol-h 3 --radius 1

``extract`` is resumable (rerun the same command) and stops with exit code 3 when free disk space under
``AWR_DATA_DIR`` is below 1.5 GB.  Logs go to ``AWR_DATA_DIR/logs/extract_upper.log``.
"""
from __future__ import annotations

import argparse
import dataclasses
import logging
import resource
import sys
import tempfile
import time
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from awr.config import DATA_DIR
from awr.upper import extract as ex, gefs, points as pts
from awr.upper.schema import JOBS, SCHEMA_VERSION, schema_markdown

log = logging.getLogger("awr.upper")


def setup_logging(data_dir: Path = DATA_DIR) -> None:
    (data_dir / "logs").mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    root = logging.getLogger("awr")
    root.setLevel(logging.INFO)
    for h in (logging.FileHandler(data_dir / "logs" / "extract_upper.log"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt)
        root.addHandler(h)


def _box(s: str) -> dict[str, float]:
    a, b, c, d = (float(x) for x in s.split(","))
    return {"lat_min": a, "lat_max": b, "lon_min": c, "lon_max": d}


def read_inits(path: Path) -> list[datetime]:
    """Init days (00 UTC) from a text file, one YYYY-MM-DD per line ('#' comments and blank lines ignored)."""
    days = {date.fromisoformat(ln.split("#")[0].strip()) for ln in Path(path).read_text().splitlines()
            if ln.split("#")[0].strip()}
    return [datetime(d.year, d.month, d.day) for d in sorted(days)]


def _ints(s: str) -> list[int]:
    return [int(x) for x in s.split(",") if x.strip()]


def _rss_mb() -> float:
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / 1e6 if sys.platform == "darwin" else r / 1e3  # bytes on macOS, KiB on Linux


# ------------------------------------------------------------------------------------------- pilot
def pilot(init: datetime, threads: list[int], gaps: list[int], out_dir: Path) -> None:
    """Read one init (all members) with several thread counts and range-merging gaps; print timings, bytes
    and the extrapolation to the planned schedules."""
    fixed = pts.contrail_fixed_points()
    print(f"# Upper-air pilot, schema v{SCHEMA_VERSION}, init {init:%Y-%m-%d %H} UTC, "
          f"{gefs.N_MEMBERS} members, run started {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC\n")
    j6 = JOBS["contrails"]
    leads_cycle = [24, 30, 36, 42, 48, 54, 60, 66, 72]
    rows = []
    best = None
    k = 0
    for g in gaps:
        for n in threads:
            lead = leads_cycle[k % len(leads_cycle)]
            k += 1
            job = dataclasses.replace(j6, leads_h=(lead,))
            plan = ex.plan_cells(job, init, fixed=fixed)
            stats = gefs.FetchStats()
            t0 = time.time()
            res = ex.extract_init(job, init, plan, workers=n, max_gap=g, stats=stats)
            wall = time.time() - t0
            per_ml = wall / gefs.N_MEMBERS
            rows.append([n, g, lead, round(wall, 1), round(per_ml, 2), stats.requests, stats.idx_requests,
                         round(stats.bytes / 1e6, 1), round(stats.seconds / max(stats.requests, 1), 2),
                         round(stats.idx_seconds / max(stats.idx_requests, 1), 2), len(res.missing)])
            if best is None or per_ml < best[0]:
                best = (per_ml, n, g, res)
    print(f"## contrails job ({len(j6.fields)} fields), one lead, 31 members, "
          f"{len(fixed[['ilat', 'ilon']].drop_duplicates())} station/route cells + Iberian box\n")
    print("| threads | max_gap B | lead h | wall s | s per member-lead | range req | idx req | MB | mean s/range | mean s/idx | missing |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        print("| " + " | ".join(map(str, r)) + " |")
    per_ml, n_best, g_best, res = best

    out_dir.mkdir(parents=True, exist_ok=True)
    sizes = {}
    for t, df in res.tables.items():
        p = out_dir / f"pilot_{t}.parquet"
        df.to_parquet(p, compression="zstd", index=False)
        sizes[t] = (len(df), p.stat().st_size)
    print(f"\nBest: {n_best} threads, max_gap {g_best} B: {per_ml:.2f} s per member-lead. Peak RSS {_rss_mb():.0f} MB.")
    print("Pilot output (one lead): " + "; ".join(f"`{t}` {r} rows, {b / 1e3:.0f} kB" for t, (r, b) in sizes.items()))

    # icing_cat: one lead, all members, synthetic CONUS cells (2 deg lattice) only to size bytes per cell
    u1 = dataclasses.replace(JOBS["icing_cat"], leads_h=(24,))
    lat = np.arange(26.0, 49.0, 2.0)
    lon = np.arange(-124.0, -67.0, 2.0)
    la, lo = np.meshgrid(lat, lon, indexing="ij")
    dyn = pd.DataFrame({"lat": la.ravel(), "lon": lo.ravel(),
                        "time": pd.Timestamp(init, tz="UTC") + pd.Timedelta(hours=24)})
    plan = ex.plan_cells(u1, init, fixed=pts.route_fixed_points(), dynamic=dyn, tol_h=1.0, radius=1)
    n_cells = len(plan.union(24))
    stats = gefs.FetchStats()
    t0 = time.time()
    res_u1 = ex.extract_init(u1, init, plan, workers=n_best, max_gap=g_best, stats=stats)
    wall_u1 = time.time() - t0
    per_ml_u1 = wall_u1 / gefs.N_MEMBERS
    u1_bytes = 0
    for t, df in res_u1.tables.items():
        p = out_dir / f"pilot_{t}.parquet"
        df.to_parquet(p, compression="zstd", index=False)
        u1_bytes += p.stat().st_size
    per_cml = u1_bytes / (n_cells * gefs.N_MEMBERS)
    print(f"\n## icing_cat job ({len(u1.fields)} fields), lead 24 h, 31 members, {n_cells} cells (synthetic CONUS "
          f"lattice with radius 1 + Spanish route cells), {n_best} threads\n")
    print(f"- wall {wall_u1:.1f} s = {per_ml_u1:.2f} s per member-lead; {stats.requests} range + {stats.idx_requests} idx "
          f"requests, {stats.bytes / 1e6:.1f} MB; mean {stats.seconds / max(stats.requests, 1):.2f} s/range; "
          f"missing {len(res_u1.missing)}; peak RSS {_rss_mb():.0f} MB")
    print(f"- stored: {u1_bytes / 1e3:.0f} kB = {per_cml:.0f} bytes per cell x member x lead (both tables, zstd)")
    mb_ml_u1 = stats.bytes / 1e6 / gefs.N_MEMBERS

    # extrapolation (arithmetic on the measurements above)
    end = date(2026, 11, 30)
    designs = [
        ("contrails", "daily 2020-10-01..2026-11-30", len(ex.init_schedule(date(2020, 10, 1), end, 1)), per_ml,
         sum(b for _, b in sizes.values()) * 2, rows_best_mb(rows, n_best, g_best)),
        ("contrails", "every 3 days (plan example)", len(ex.init_schedule(date(2020, 10, 1), end, 3)), per_ml,
         sum(b for _, b in sizes.values()) * 2, rows_best_mb(rows, n_best, g_best)),
        ("icing_cat", "every 13 days 2023-01-01..2026-11-30, 5 leads", len(ex.init_schedule(date(2023, 1, 1), end, 13)),
         per_ml_u1, None, mb_ml_u1),
    ]
    print(f"\n## Extrapolation at {n_best} threads (serial in inits; measured s per member-lead x 31 x leads)\n")
    print("| job | schedule | inits | wall per init min | total h | GB in transit | stored per init MB |")
    print("|---|---|---|---|---|---|---|")
    for name, sched, n_inits, s_ml, stored_init, mb_ml in designs:
        n_leads = len(JOBS[name].leads_h)
        per_init = s_ml * gefs.N_MEMBERS * n_leads
        stored = "per cell: see above" if stored_init is None else f"{stored_init / 1e6:.2f}"
        print(f"| {name} | {sched} | {n_inits} | {per_init / 60:.1f} | {per_init * n_inits / 3600:.1f} | "
              f"{mb_ml * gefs.N_MEMBERS * n_leads * n_inits / 1e3:.1f} | {stored} |")
    print(f"\nFree disk under {DATA_DIR}: {ex.free_gb(DATA_DIR):.1f} GB.")


def rows_best_mb(rows, n, g) -> float:
    for r in rows:
        if r[0] == n and r[1] == g:
            return r[7] / gefs.N_MEMBERS
    return float("nan")


# ------------------------------------------------------------------------------------------ status
def status(job: str, data_dir: Path = DATA_DIR, job_dir: str | None = None) -> None:
    root = ex.job_root(job_dir or job, data_dir)
    for t in JOBS[job].tables:
        files = sorted((root / t).glob("*.parquet")) if (root / t).is_dir() else []
        n = sum(len(ex.read_meta(p).get("inits", [])) for p in files)
        size = sum(p.stat().st_size for p in files)
        print(f"{job}/{t}: {len(files)} month files, {n} inits, {size / 1e6:.1f} MB")
    parts = list((root / "_parts").glob("*/_SUCCESS")) if (root / "_parts").is_dir() else []
    print(f"{job}: {len(parts)} finished parts waiting to be merged")
    gaps = 0
    for m in sorted((root / "_manifest").glob("*.json")) if (root / "_manifest").is_dir() else []:
        for it, st in ex.read_manifest(root, m.stem).items():
            if st["missing"]:
                gaps += 1
                print(f"  gap {it}: {len(st['missing'])} member-leads missing after {st['attempts']} attempt(s)")
    print(f"{job}: {gaps} init(s) with recorded gaps")


# -------------------------------------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m awr.upper")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("schema", help="print the frozen schema")
    pl = sub.add_parser("pilot", help="time one init and extrapolate")
    pl.add_argument("--init", type=date.fromisoformat, default=date(2024, 10, 1))
    pl.add_argument("--threads", type=_ints, default=[1, 4, 6])
    pl.add_argument("--max-gap", type=_ints, default=[0])
    pl.add_argument("--out", type=Path, default=Path(tempfile.gettempdir()) / "awr_upper_pilot")
    e = sub.add_parser("extract", help="resumable extraction")
    e.add_argument("--job", required=True, choices=sorted(JOBS))
    e.add_argument("--start", type=date.fromisoformat, help="anchor of the --every-days schedule")
    e.add_argument("--end", type=date.fromisoformat, default=date(2026, 11, 30))
    e.add_argument("--every-days", type=int)
    e.add_argument("--inits", type=Path, help="file with one init day (YYYY-MM-DD) per line, instead of --start/--every-days")
    e.add_argument("--box", type=_box, help="lat_min,lat_max,lon_min,lon_max: replaces the Iberian box (contrails)")
    e.add_argument("--no-fixed", action="store_true", help="contrails: no station / route points (box only)")
    e.add_argument("--job-dir", help="write under upper/<job-dir> instead of upper/<job>")
    e.add_argument("--points", type=Path, help="dynamic points (lat, lon, time) for icing_cat")
    e.add_argument("--pirep-dir", type=Path, help="build icing_cat points from the monthly PIREP files here")
    e.add_argument("--tol-h", type=float, default=2.0)
    e.add_argument("--radius", type=int, default=1, help="PIREP neighbourhood (1 = 3x3, the plan's sensitivity)")
    e.add_argument("--workers", type=int, default=4)
    e.add_argument("--max-gap", type=int, default=0)
    e.add_argument("--min-free-gb", type=float, default=ex.MIN_FREE_GB)
    e.add_argument("--wait-low-disk-h", type=float, default=0.0)
    s = sub.add_parser("status")
    s.add_argument("--job", required=True, choices=sorted(JOBS))
    s.add_argument("--job-dir")
    a = p.parse_args(argv)

    if a.cmd == "schema":
        print(schema_markdown())
        return 0
    if a.cmd == "status":
        status(a.job, job_dir=a.job_dir)
        return 0
    if a.cmd == "pilot":
        pilot(datetime(a.init.year, a.init.month, a.init.day), a.threads, a.max_gap, a.out)
        return 0
    setup_logging()
    if a.inits is not None:
        inits = read_inits(a.inits)
    elif a.start is not None and a.every_days:
        inits = ex.init_schedule(a.start, a.end, a.every_days)
    else:
        p.error("extract needs --inits FILE or --start with --every-days")
    if a.job == "contrails":
        fixed = pd.DataFrame(columns=["ilat", "ilon"], dtype="int64") if a.no_fixed else pts.contrail_fixed_points()
    elif a.job == "icing_iagos":
        fixed = None  # no route cells: a lead without profile layers stays empty
    else:
        fixed = pts.route_fixed_points()
    dynamic = None
    if a.job in ("icing_cat", "icing_iagos"):
        if a.points is not None:
            dynamic = pts.load_dynamic_points(a.points)
        elif a.pirep_dir is not None and a.job == "icing_cat":
            dynamic = pts.pirep_points(sorted(a.pirep_dir.glob("*.parquet")))
            log.info("PIREP points: %d reports from %s", len(dynamic), a.pirep_dir)
        else:
            p.error(f"{a.job} needs --points" + (" or --pirep-dir" if a.job == "icing_cat" else ""))
    log.info("start %s: %d inits %s..%s (%s), workers %d, max_gap %d, dir %s", a.job, len(inits),
             inits[0].date(), inits[-1].date(), "list" if a.inits else f"every {a.every_days} d", a.workers,
             a.max_gap, a.job_dir or a.job)
    try:
        counts = ex.run(a.job, inits, fixed=fixed, dynamic=dynamic, tol_h=a.tol_h, radius=a.radius,
                        workers=a.workers, max_gap=a.max_gap, min_free_gb=a.min_free_gb,
                        wait_low_disk_h=a.wait_low_disk_h, job_dir=a.job_dir, box=a.box)
    except ex.LowDisk as exc:
        log.error("stopped: %s", exc)
        return 3
    log.info("done %s: %s", a.job, counts)
    return 0 if counts["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
