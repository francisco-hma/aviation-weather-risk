"""G0 pilot (deliverable E6 of ``mejoras-dirigidas-plan-v4`` sections 9.3, 12.2, 12.3 and 13.2): cost of the
three batch types of the upper-air work, measured pass by pass on one Kaggle CPU slot.

Only cost is measured.  No PIREP from 2025 on and no label of any test period is read: the dynamic points of
batch a are position columns (lat, lon, time) of the 2023-2024 monthly files (:func:`build_points`) and the
sealed-grid models of batch c are *surrogates* of the same shape (random weights; see :class:`Surrogates`).

Batches (12 passes each: the 15th of every odd month of 2023 and 2024, 00 UTC, chosen by rule):

* **a, densification**: one pass of the ``icing_cat`` job at the cells of the PIREP positions, through the
  production functions of :mod:`awr.upper.extract` (plan, extract, write part, merge month).
* **b, low-level wind and orography**: ``UGRD`` / ``VGRD`` at 850 and 700 hPa per member and lead at the same
  cells, plus the model orography (``HGT:surface``, control, analysis time) and the terrain slope and
  roughness derived from it (the inputs of candidates I3 and U3).  Measured as its own fetch, idx files
  included, so it is an upper bound of the increment on an already extracted pass.
* **c, sealed grid**: the whole CONUS box (:data:`awr.icing.CONUS_BOX`, 53 x 119 = 6 307 cells) at the 24, 30,
  36, 42 and 48 h leads: 55 fields x 31 members x 5 leads, the features of A0p (L1 / L2 columns), of C and of
  the most expensive candidate whose input exists (I4, the per-member network, plus the I1 neighbourhood
  fractions and the West deviation), and the same for turbulence (L1, U1 indices, C).  Output: one parquet
  per pass and hazard with ``init_time, lead_h, level_hpa, lat, lon, arm, p``.

Per pass it records wall-clock seconds, peak disk used by the pass directory, bytes in transit, coverage
(fields, members and leads present) and, for the stored output, its size.  The projection is the maximum
over the passes times 1.2 (plan 12.2) and the branch rules of 12.2 / 12.3 are in :func:`decide`.

    python -m awr.g0_pilot points --pirep-dir DIR --out points.parquet
    python -m awr.g0_pilot run --out DIR --points points.parquet [--workers 12] [--batches a,b,c] [--smoke]
    python -m awr.g0_pilot report --passes DIR/passes.jsonl --out results/phase7/g0/pilot_report.json
"""
from __future__ import annotations

import argparse
import dataclasses
import gc
import hashlib
import json
import logging
import os
import platform
import resource
import shutil
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from scipy.special import expit

from awr import icing
from awr import turbulence as turb
from awr.physics.kinematics import horizontal_gradient
from awr.upper import derive, gefs
from awr.upper import extract as ex
from awr.upper import points as pts
from awr.upper.schema import JOBS, Field

log = logging.getLogger("awr.g0")

# ---------------------------------------------------------------------------------------- plan constants
SELECTION_RULE = "day 15 of every odd month (01, 03, ..., 11) of 2023 and 2024, 00 UTC; no label looked at"
PROJECTION_FACTOR = 1.2  # plan 12.2: projection = maximum over the passes x 1.2
HIST_BUDGET_PLATE_H = 135.0  # plan 12.3: 3 rounds x 27 h clock = 135 plate-hours (5 plates x 27 h)
HIST_MAX_BATCH_H = 9.0
N_DENSE_PASSES = 186  # plan 12.3 (v1 arithmetic)
N_DEV_PASSES = 57  # plan 7.3: development passes 2023-01..2024-12
N_TEST_PASSES = 53  # plan 9.4: passes of the closed test
GRID_MAX_MIN_PER_PASS = 60.0  # plan 12.3 recurrent condition 1
GRID_RECEIPT_LIMIT_H = 20.0  # recurrent condition 2: receipt before init + 20 h
GRID_MAX_OUTPUT_MB = 50.0  # recurrent condition 3
GEFS_LATENCY_H = turb.GEFS_LATENCY_H  # plan 2.2: run available 6 h after the init (assumed, not measured)
LEADS = (24, 30, 36, 42, 48)
ICE_ALL_LEVELS = icing.LEVELS_HPA  # 850..300
ICE_GRID_LEVELS = (850, 800, 700, 600, 500, 400)  # plan 9.3
TURB_GRID_LEVELS = (400, 300, 250, 200, 150)  # plan 9.3
WIND_LEVELS = (850, 700)
OROGRAPHY = Field("HGT", 0)
SEED = 20261201


def pilot_inits() -> list[datetime]:
    """The 12 passes: day 15 of the odd months of 2023 and 2024 at 00 UTC (rule, no label involved)."""
    return [datetime(y, m, 15) for y in (2023, 2024) for m in (1, 3, 5, 7, 9, 11)]


# ------------------------------------------------------------------------------------------- the rules
def _stats(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"min": None, "median": None, "max": None}
    return {"min": float(min(values)), "median": float(statistics.median(values)), "max": float(max(values))}


def projection(times_s: list[float], n_passes: int) -> dict:
    """Plan 12.2: per-pass time = maximum observed x 1.2; the total of a type is that time x its passes."""
    per_pass = max(times_s) * PROJECTION_FACTOR if times_s else None
    return {
        "per_pass_s": per_pass,
        "per_pass_min": None if per_pass is None else per_pass / 60.0,
        "n_passes_planned": n_passes,
        "total_plate_h": None if per_pass is None else per_pass * n_passes / 3600.0,
    }


def decide(proj_a: dict, proj_b: dict, grid: dict) -> dict:
    """The four branches of plan 12.2 / 12.3 as rules of the numbers.

    ``grid`` carries ``per_pass_s`` (projection of batch c), ``startup_s``, ``gefs_latency_h`` and ``output_mb``
    (maximum stored size of a pass, both hazards).  Returns each rule with the numbers it used.
    """
    dense_fits = proj_a["total_plate_h"] is not None and proj_a["total_plate_h"] <= HIST_BUDGET_PLATE_H
    b_total = proj_b["total_plate_h"]
    b_plus_a = None if b_total is None else b_total + (proj_a["total_plate_h"] if dense_fits else 0.0)
    b_fits = b_plus_a is not None and b_plus_a <= HIST_BUDGET_PLATE_H
    per_pass_min = grid["per_pass_s"] / 60.0
    receipt_h = grid["gefs_latency_h"] + grid["startup_s"] / 3600.0 + grid["per_pass_s"] / 3600.0
    c1 = per_pass_min <= GRID_MAX_MIN_PER_PASS
    c2 = receipt_h <= GRID_RECEIPT_LIMIT_H
    c3 = grid["output_mb"] <= GRID_MAX_OUTPUT_MB
    return {
        "dense": {
            "rule": f"batch a total (projection x {N_DENSE_PASSES} passes) <= {HIST_BUDGET_PLATE_H:g} plate-hours "
                    f"(equivalent to <= {HIST_BUDGET_PLATE_H * 60 / N_DENSE_PASSES:.1f} min per pass)",
            "total_plate_h": proj_a["total_plate_h"], "per_pass_min": proj_a["per_pass_min"],
            "branch": "densa" if dense_fits else "sin_densas",
        },
        "i3_u3": {
            "rule": f"batch b total (x {proj_b['n_passes_planned']} passes), plus batch a if the branch is dense, "
                    f"<= {HIST_BUDGET_PLATE_H:g} plate-hours",
            "b_total_plate_h": b_total, "b_plus_a_plate_h": b_plus_a,
            "branch": "i3_u3_siguen" if b_fits else "i3_u3_se_retiran",
        },
        "grid": {
            "rule": "all three: (1) projection <= 60 min per pass; (2) receipt (availability + startup + projection) "
                    "<= init + 20 h; (3) output <= 50 MB per pass",
            "conditions": {
                "per_pass_min": per_pass_min, "per_pass_min_ok": c1,
                "receipt_h": receipt_h, "receipt_h_ok": c2,
                "output_mb": grid["output_mb"], "output_mb_ok": c3,
            },
            "branch": "malla_confirmatoria" if (c1 and c2 and c3) else "sensibilidad",
        },
    }


# ------------------------------------------------------------------------------------- measuring helpers
class DiskPeak:
    """Peak size (bytes) of everything under ``path`` while the context is open, polled in a thread."""

    def __init__(self, path: Path, interval: float = 0.25):
        self.path, self.interval, self.peak = Path(path), interval, 0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    @staticmethod
    def size(path: Path) -> int:
        total = 0
        for root, _, files in os.walk(path):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        return total

    def _run(self):
        while not self._stop.is_set():
            self.peak = max(self.peak, self.size(self.path))
            self._stop.wait(self.interval)

    def __enter__(self):
        self.path.mkdir(parents=True, exist_ok=True)
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join()
        self.peak = max(self.peak, self.size(self.path))


def _rss_mb() -> float:
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / 1e6 if sys.platform == "darwin" else r / 1e3


def _write(df: pd.DataFrame, path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pandas(df, preserve_index=False), path, compression="zstd")
    return path.stat().st_size


def _member_leads(init: datetime, leads, members, fetch, workers: int):
    """Run ``fetch(lead, member)`` over every member-lead on a thread pool.  A file or field missing from the
    archive (HTTP 404, field not in .idx) is recorded as missing, never raised."""
    tasks = [(lead, m) for lead in leads for m in members]

    def run(task):
        try:
            return task, fetch(*task), None
        except (FileNotFoundError, KeyError) as exc:
            return task, None, f"{type(exc).__name__}: {str(exc)[:80]}"

    done, missing = {}, []
    with ThreadPoolExecutor(max(1, workers)) as pool:
        for task, res, err in pool.map(run, tasks):
            if res is None:
                missing.append([task[0], task[1], err])
            else:
                done[task] = res
    return done, missing


def _coverage(expected_ml: int, done: int, fields_per_ml: int, leads_with_data, n_members_full: int, missing) -> dict:
    return {
        "member_leads_expected": expected_ml,
        "member_leads_present": done,
        "fields_per_member_lead": fields_per_ml,
        "fields_expected": expected_ml * fields_per_ml,
        "fields_present": done * fields_per_ml,
        "leads_present": sorted(int(x) for x in leads_with_data),
        "members_complete": n_members_full,
        "missing_first": missing[:10],
        "n_missing": len(missing),
    }


def _members_complete(done: dict, leads, members) -> int:
    return sum(all((lead, m) in done for lead in leads) for m in members)


# ------------------------------------------------------------------------------------------ batch a
def batch_a(init: datetime, dyn: pd.DataFrame, root: Path, workers: int, leads=LEADS, members=None) -> dict:
    """One densification pass: ``icing_cat`` at the PIREP cells, with the production extract / write / merge."""
    job = dataclasses.replace(JOBS["icing_cat"], leads_h=tuple(leads))
    members = list(range(gefs.N_MEMBERS)) if members is None else list(members)
    work = root / "a"
    shutil.rmtree(work, ignore_errors=True)
    stats = gefs.FetchStats()
    rec = {"batch": "a", "init": init.isoformat(), "error": None}
    with DiskPeak(work) as disk:
        t0 = time.time()
        try:
            plan = ex.plan_cells(job, init, fixed=pts.route_fixed_points(), dynamic=dyn, tol_h=2.0, radius=1)
            leads_cells = [lead for lead in job.leads_h if len(plan.union(lead))]
            res = ex.extract_init(job, init, plan, workers=workers, max_gap=0, stats=stats, members=members)
            t_fetch = time.time() - t0
            meta = {"tol_h": 2.0, "radius": 1}
            ex.write_part(job, init, res, work, meta)
            part_bytes = disk.size(work)
            ex.merge_month(job, work, ex.month_label(init), meta)
            rows = {t: (0 if df is None else len(df)) for t, df in res.tables.items()}
            expected = len(leads_cells) * len(members)
            got = expected - len(res.missing)
            rec.update(
                cells={str(lead): int(len(plan.union(lead))) for lead in job.leads_h},
                rows=rows, stored_bytes=int(part_bytes),
                coverage=_coverage(expected, got, len(job.fields), leads_cells,
                                   len(members) - len({m for _, m in res.missing}), [list(x) for x in res.missing]),
                fetch_s=t_fetch,
            )
        except Exception as exc:  # recorded, the pilot goes on
            rec["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        rec["wall_s"] = time.time() - t0
    rec.update(peak_disk_bytes=int(disk.peak), transit_bytes=int(stats.bytes), requests=stats.requests,
               idx_requests=stats.idx_requests, rss_mb=_rss_mb())
    shutil.rmtree(work, ignore_errors=True)
    return rec


# ------------------------------------------------------------------------------------------ batch b
def terrain(hgt: np.ndarray) -> dict[str, np.ndarray]:
    """Model orography -> gradient components (gpm / m), slope (rad) and roughness (std of the 3 x 3 block, m)."""
    from scipy.ndimage import uniform_filter

    dhdx, dhdy = horizontal_gradient(hgt.astype("float64"), gefs.LAT, gefs.LON)
    mean = uniform_filter(hgt.astype("float64"), size=3, mode="nearest")
    sq = uniform_filter(hgt.astype("float64") ** 2, size=3, mode="nearest")
    return {"dhdx": dhdx, "dhdy": dhdy, "slope": np.arctan(np.hypot(dhdx, dhdy)),
            "rough": np.sqrt(np.maximum(sq - mean**2, 0.0))}


def batch_b(init: datetime, plan: ex.CellPlan, root: Path, workers: int, leads=LEADS, members=None,
            keep: Path | None = None) -> dict:
    """Wind at 850 and 700 hPa per member and lead, and the orography fields, at the cells of ``plan``."""
    members = list(range(gefs.N_MEMBERS)) if members is None else list(members)
    work = root / "b"
    shutil.rmtree(work, ignore_errors=True)
    stats = gefs.FetchStats()
    fields = [Field(v, lv) for v in ("UGRD", "VGRD") for lv in WIND_LEVELS]
    it = pd.Timestamp(init, tz="UTC")
    leads = [lead for lead in leads if len(plan.union(lead))]
    rec = {"batch": "b", "init": init.isoformat(), "error": None}
    with DiskPeak(work) as disk:
        t0 = time.time()
        try:
            oro = gefs.fetch_fields(init, 0, 0, [OROGRAPHY], max_gap=0, stats=stats)[OROGRAPHY]
            tr = terrain(oro)
            all_cells = np.unique(np.concatenate([plan.union(lead) for lead in leads]), axis=0)
            static = pd.DataFrame({
                "ilat": all_cells[:, 0].astype("int16"), "ilon": all_cells[:, 1].astype("int16"),
                "elev_m": oro[all_cells[:, 0], all_cells[:, 1]].astype("float32"),
                **{k: v[all_cells[:, 0], all_cells[:, 1]].astype("float32") for k, v in tr.items()},
            })

            def fetch(lead, m):
                cells = plan.union(lead)
                grids = gefs.fetch_fields(init, m, lead, fields, max_gap=0, stats=stats)
                vals = {c: np.full((len(cells), len(WIND_LEVELS)), np.nan) for c in ("u", "v", "upslope")}
                for k, lv in enumerate(WIND_LEVELS):
                    u = grids[Field("UGRD", lv)][cells[:, 0], cells[:, 1]].astype("float64")
                    v = grids[Field("VGRD", lv)][cells[:, 0], cells[:, 1]].astype("float64")
                    vals["u"][:, k], vals["v"][:, k] = u, v
                    vals["upslope"][:, k] = u * tr["dhdx"][cells[:, 0], cells[:, 1]] + v * tr["dhdy"][cells[:, 0], cells[:, 1]]
                return derive.long_frame(vals, cells, WIND_LEVELS, gefs.LAT, gefs.LON, it, lead, m)

            done, missing = _member_leads(init, leads, members, fetch, workers)
            t_fetch = time.time() - t0
            wind = pd.concat(done.values(), ignore_index=True) if done else pd.DataFrame()
            size = _write(wind, work / "wind_levels.parquet") + _write(static, work / "orography.parquet")
            rec.update(
                cells={str(lead): int(len(plan.union(lead))) for lead in leads}, rows={"wind": len(wind)},
                stored_bytes=int(size), fetch_s=t_fetch,
                coverage=_coverage(len(leads) * len(members), len(done), len(fields), leads,
                                   _members_complete(done, leads, members), missing)
                | {"orography_present": True},
            )
        except Exception as exc:
            rec["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        rec["wall_s"] = time.time() - t0
    rec.update(peak_disk_bytes=int(disk.peak), transit_bytes=int(stats.bytes), requests=stats.requests,
               idx_requests=stats.idx_requests, rss_mb=_rss_mb())
    if keep is not None and rec["error"] is None:  # resumable output: the pass folder appears whole, with its manifest
        dest = keep / f"{init:%Y%m%d%H}"
        shutil.rmtree(dest, ignore_errors=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(work), str(dest))
        (dest / "_SUCCESS").write_text(json.dumps({k: rec[k] for k in ("init", "cells", "rows", "coverage", "wall_s",
                                                                       "transit_bytes", "stored_bytes")}))
    shutil.rmtree(work, ignore_errors=True)
    return rec


def extract_b(inits: list[date], points: Path, out_root: Path, workers: int, min_free_gb: float = 2.0) -> int:
    """Batch b as an extraction: wind at 850 and 700 hPa and orography at the PIREP cells of every init, one folder
    per pass under ``out_root`` (``wind_levels.parquet``, ``orography.parquet``, ``_SUCCESS``); resumable (a pass
    with ``_SUCCESS`` is skipped).  Positions come from ``points`` (2023-2024 PIREP position columns only)."""
    setup_logging(out_root)
    dyn = pts.load_dynamic_points(points)
    assert dyn["time"].max() < pd.Timestamp("2025-01-01", tz="UTC"), "points file holds a report from 2025 or later"
    job = JOBS["icing_cat"]
    fixed = pts.route_fixed_points()
    failed = 0
    for d in sorted(inits):
        init = datetime(d.year, d.month, d.day)
        if (out_root / f"{init:%Y%m%d%H}" / "_SUCCESS").is_file():
            continue
        ex.check_disk(out_root, min_free_gb)
        plan = ex.plan_cells(job, init, fixed=fixed, dynamic=dyn, tol_h=2.0, radius=1)
        rec = batch_b(init, plan, out_root / "_tmp", workers, keep=out_root)
        failed += rec["error"] is not None
        log.info("b %s: %.0f s, stored %.1f MB, transit %.0f MB, error %s", d, rec["wall_s"],
                 rec.get("stored_bytes", 0) / 1e6, rec["transit_bytes"] / 1e6, rec["error"])
    shutil.rmtree(out_root / "_tmp", ignore_errors=True)
    return 1 if failed else 0


# ------------------------------------------------------------------------------- surrogates for batch c
def _l1_frame(rng, n):
    return pd.DataFrame({
        "ens_pot_mean": rng.random(n), "ens_pot_sd": rng.random(n) * 0.3, "ens_f_sp1": rng.random(n),
        "ens_f_sp2": rng.random(n), "ens_icip_mean0": rng.random(n) * 0.5, "icip_missing": (rng.random(n) < 0.1) * 1.0,
        "logit_C": rng.normal(-2.5, 0.8, n), "p_hpa": rng.choice(ICE_GRID_LEVELS, n).astype(float),
        "lead_h": rng.choice(LEADS, n).astype(float),
    })


class Surrogates:
    """Models of the shape the sealed grid will run (random weights, never fitted on a label).

    * ``a0p_ice``: HistGradientBoosting depth 3, ``min_samples_leaf`` 20, 66 iterations on ``icing.L1_COLS``
      (the delivered L2 of ``frozen_choices_recheck.json``); ``a0p_turb``: ridge logistic on ``turbulence.L1_COLS``.
    * ``member``: the control logistic applied to every member (7 columns); ``i1``: logistic on L1 + member
      probability mean and sd + the 3 x 3 fraction; ``i2``: same inputs, applied only to the West region
      (stand-in of the regional deviation); ``i4``: network phi(12 -> 16) per member, mean and max, rho(35 -> 16 -> 1).
    * ``u1``: ridge logistic on the 16 per-index mean and sd + C columns.
    * ``c_table``: the climatology C as a (band, region, month, hour slot) table, frozen values random in (0.005, 0.25).
    """

    MEMBER_COLS = ["ctrl_pot", "ctrl_sp", "ctrl_icip0", "icip_missing", "logit_C", "p_hpa", "lead_h"]
    I1_COLS = icing.L1_COLS + ["mem_p_mean", "mem_p_sd", "f_nb"]
    U1_COLS = [f"{k}_{s}" for k in turb.G_INDICES for s in ("mean", "sd")] + turb.C_COVS

    def __init__(self, seed: int = SEED):
        from sklearn.ensemble import HistGradientBoostingClassifier

        from awr.postprocess.logistic import Logistic

        rng = np.random.default_rng(seed)
        n = 6000
        x = _l1_frame(rng, n)
        y = rng.random(n) < expit(-2.0 + 3.0 * x["ens_pot_mean"] + 0.5 * x["logit_C"])
        self.a0p_ice = HistGradientBoostingClassifier(max_depth=3, min_samples_leaf=20, max_iter=66, early_stopping=False,
                                                      random_state=0).fit(x[icing.L1_COLS].to_numpy(), y)
        xt = pd.DataFrame({"ens_lnG_mean": rng.normal(-3, 1, n), "ens_lnG_sd": rng.random(n), "ens_f_G": rng.random(n),
                           "logit_C": rng.normal(-3, 0.8, n), "p_hpa": rng.choice(TURB_GRID_LEVELS, n).astype(float),
                           "lead_h": rng.choice(LEADS, n).astype(float)})
        yt = rng.random(n) < expit(-3.0 + 0.8 * xt["ens_lnG_mean"] + xt["ens_f_G"])
        self.a0p_turb = Logistic(1e-2).fit(xt[turb.L1_COLS], yt)
        xm = pd.DataFrame({"ctrl_pot": rng.random(n), "ctrl_sp": rng.integers(0, 3, n) * 1.0, "ctrl_icip0": rng.random(n) * 0.5,
                           "icip_missing": x["icip_missing"], "logit_C": x["logit_C"], "p_hpa": x["p_hpa"], "lead_h": x["lead_h"]})
        self.member = Logistic(1e-2).fit(xm[self.MEMBER_COLS], rng.random(n) < expit(-2 + 3 * xm["ctrl_pot"]))
        xi = x.assign(mem_p_mean=rng.random(n) * 0.4, mem_p_sd=rng.random(n) * 0.1, f_nb=rng.random(n))
        yi = rng.random(n) < expit(-2.0 + 3.0 * xi["mem_p_mean"])
        self.i1 = Logistic(1e-2).fit(xi[self.I1_COLS], yi)
        self.i2 = Logistic(1e-2).fit(xi[self.I1_COLS], yi)
        xu = pd.DataFrame({c: rng.random(n) for c in self.U1_COLS}).assign(logit_C=rng.normal(-3, 0.8, n))
        self.u1 = Logistic(1e-2).fit(xu, rng.random(n) < expit(-3.0 + 2.0 * xu[self.U1_COLS[0]]))
        self.net = {"w1": rng.normal(0, 0.3, (12, 16)), "b1": rng.normal(0, 0.1, 16), "w2": rng.normal(0, 0.3, (35, 16)),
                    "b2": rng.normal(0, 0.1, 16), "w3": rng.normal(0, 0.3, 16), "b3": -2.0}
        bands = [b[2] for b in icing.BANDS]
        tb = [b[2] for b in turb.BANDS]
        idx = pd.MultiIndex.from_product([sorted(set(bands + tb)), list(icing.REGIONS), range(1, 13), (0, 6, 12, 18)],
                                         names=["band", "region", "month", "hslot"])
        self.c_table = pd.Series(rng.uniform(0.005, 0.25, len(idx)), index=idx)
        self.turb_params: dict | None = None
        self.g_thr: float | None = None

    def sha(self) -> str:
        """Hash of the surrogates' behaviour on a fixed probe (they are one reproducible object)."""
        rng = np.random.default_rng(1)
        probe = _l1_frame(rng, 64)
        h = hashlib.sha256()
        h.update(self.a0p_ice.predict_proba(probe[icing.L1_COLS].to_numpy()).tobytes())
        for k, v in self.net.items():
            h.update(np.asarray(v, dtype="float64").tobytes())
        for m in (self.a0p_turb, self.member, self.i1, self.i2, self.u1):
            h.update(json.dumps(m.to_dict(), sort_keys=True).encode())
        h.update(self.c_table.to_numpy().tobytes())
        return h.hexdigest()

    def c_lookup(self, band, region, month: int, hslot: int) -> np.ndarray:
        idx = pd.MultiIndex.from_arrays([band, region, np.full(len(band), month), np.full(len(band), hslot)])
        return self.c_table.reindex(idx).to_numpy(float)

    def i4(self, feats: np.ndarray, cov: np.ndarray) -> np.ndarray:
        """feats (n, K, 12), cov (n, 3) -> probability (n,)."""
        w = self.net
        h = np.maximum(np.nan_to_num(feats) @ w["w1"] + w["b1"], 0.0)
        z = np.concatenate([h.mean(axis=1), h.max(axis=1), cov], axis=1)
        r = np.maximum(z @ w["w2"] + w["b2"], 0.0)
        return expit(r @ w["w3"] + w["b3"])


def _neigh_fraction(pm: np.ndarray, shape: tuple[int, int], thr: float = 0.5) -> np.ndarray:
    """Fraction of members x 3 x 3 cells with probability >= thr (cells in row-major lat, lon order)."""
    from scipy.ndimage import uniform_filter

    hit = (np.nan_to_num(pm, nan=0.0) >= thr).astype("float64").reshape(*shape, pm.shape[1])
    return uniform_filter(hit, size=(3, 3, 1), mode="nearest").mean(axis=2).reshape(-1)


def _rows(init, lead, level, lat, lon, arm, p, mask=None) -> pd.DataFrame:
    sel = np.ones(len(p), bool) if mask is None else mask
    return pd.DataFrame({
        "init_time": pd.Timestamp(init, tz="UTC"), "lead_h": np.int16(lead), "level_hpa": np.int16(level),
        "lat": lat[sel].astype("float32"), "lon": lon[sel].astype("float32"), "arm": arm,
        "p": np.asarray(p)[sel].astype("float32"),
    })


def ice_arms(init, lead, prof, lat, lon, shape, S: Surrogates) -> list[pd.DataFrame]:
    n = prof.shape[0]
    valid = pd.Timestamp(init, tz="UTC") + pd.Timedelta(hours=lead)
    region = icing.region_of(lat, lon)
    west = region == "West"
    hslot = int(icing.hour_slot([valid])[0])
    ind = {lv: icing.member_indices(prof, np.full(n, float(lv))) for lv in ICE_ALL_LEVELS}
    out = []
    for lv in ICE_GRID_LEVELS:
        s = icing.summarise(ind[lv])
        c = S.c_lookup(icing.band_of(np.full(n, float(lv))), region, valid.month, hslot)
        logit_c = np.log(np.clip(c, 1e-3, 1 - 1e-3) / (1 - np.clip(c, 1e-3, 1 - 1e-3)))
        miss = ~np.isfinite(s["ens_icip_mean"])
        base = pd.DataFrame({
            "ens_pot_mean": s["ens_pot_mean"], "ens_pot_sd": s["ens_pot_sd"], "ens_f_sp1": s["ens_f_sp1"],
            "ens_f_sp2": s["ens_f_sp2"], "ens_icip_mean0": np.where(miss, 0.0, s["ens_icip_mean"]),
            "icip_missing": miss * 1.0, "logit_C": logit_c, "p_hpa": float(lv), "lead_h": float(lead),
        })
        out.append(_rows(init, lead, lv, lat, lon, "A0p", S.a0p_ice.predict_proba(base[icing.L1_COLS].to_numpy())[:, 1]))
        out.append(_rows(init, lead, lv, lat, lon, "C", c))
        # I1 / I2 features: the control logistic on every member, its mean and sd, the 3 x 3 fraction
        k = ind[lv]["pot"].shape[1]
        icip0 = np.nan_to_num(ind[lv]["icip"])
        mem = pd.DataFrame({
            "ctrl_pot": ind[lv]["pot"].reshape(-1), "ctrl_sp": ind[lv]["sp"].reshape(-1), "ctrl_icip0": icip0.reshape(-1),
            "icip_missing": np.repeat(base["icip_missing"].to_numpy(), k), "logit_C": np.repeat(logit_c, k),
            "p_hpa": float(lv), "lead_h": float(lead),
        })
        pm = S.member.predict_proba(mem[S.MEMBER_COLS]).reshape(n, k)
        x1 = base.assign(mem_p_mean=pm.mean(axis=1), mem_p_sd=pm.std(axis=1), f_nb=_neigh_fraction(pm, shape))
        out.append(_rows(init, lead, lv, lat, lon, "B_west", S.i2.predict_proba(x1[S.I1_COLS]), mask=west))
        # I4: T, humidity, potential and ICIP at the level and its two neighbours, per member
        j = ICE_ALL_LEVELS.index(lv)
        trio = [ICE_ALL_LEVELS[max(j - 1, 0)], lv, ICE_ALL_LEVELS[min(j + 1, len(ICE_ALL_LEVELS) - 1)]]
        feats = np.concatenate([np.stack([ind[t][v] for v in ("t", "rhg", "pot", "icip")], axis=2) for t in trio], axis=2)
        p_b = S.i4(feats, np.stack([logit_c, np.full(n, float(lv)), np.full(n, float(lead))], axis=1))
        S.i1.predict_proba(x1[S.I1_COLS])  # the ridge I1 is evaluated too (cost); the stored B arm is the network
        out.append(_rows(init, lead, lv, lat, lon, "B", p_b))
    return out


def turb_arms(init, lead, prof, lat, lon, S: Surrogates) -> list[pd.DataFrame]:
    n = prof.shape[0]
    valid = pd.Timestamp(init, tz="UTC") + pd.Timedelta(hours=lead)
    region = icing.region_of(lat, lon)
    hslot = int(icing.hour_slot([valid])[0])
    out = []
    for lv in TURB_GRID_LEVELS:
        ind = turb.member_cat_indices(prof, np.full(n, float(lv)), lat)
        if S.turb_params is None:  # fitted once per run on the first lead and level (index distribution only)
            S.turb_params = turb.fit_lognormal({k: ind[k] for k in turb.G_INDICES})
        gm = turb.gtg({k: ind[k] for k in turb.G_INDICES}, S.turb_params)
        if S.g_thr is None:
            S.g_thr = float(np.nanquantile(gm, 0.9))
        with np.errstate(invalid="ignore", divide="ignore"):
            lg = np.log(gm)
            mean, sd = np.nanmean(lg, axis=1), np.nanstd(lg, axis=1)
        c = S.c_lookup(turb.band_of(np.full(n, float(lv))), region, valid.month, hslot)
        logit_c = np.log(np.clip(c, 1e-3, 1 - 1e-3) / (1 - np.clip(c, 1e-3, 1 - 1e-3)))
        x = pd.DataFrame({"ens_lnG_mean": mean, "ens_lnG_sd": sd, "ens_f_G": turb.frac_ge(gm, S.g_thr),
                          "logit_C": logit_c, "p_hpa": float(lv), "lead_h": float(lead)})
        out.append(_rows(init, lead, lv, lat, lon, "A0p", S.a0p_turb.predict_proba(x[turb.L1_COLS])))
        out.append(_rows(init, lead, lv, lat, lon, "C", c))
        cols = {}
        for k in turb.G_INDICES:
            e = turb.edr_map(ind[k], S.turb_params[k])
            cols[f"{k}_mean"], cols[f"{k}_sd"] = np.nanmean(e, axis=1), np.nanstd(e, axis=1)
        xu = pd.DataFrame(cols).assign(logit_C=logit_c, p_hpa=float(lv), lead_h=float(lead))
        out.append(_rows(init, lead, lv, lat, lon, "B", S.u1.predict_proba(xu[S.U1_COLS])))
    return out


# ------------------------------------------------------------------------------------------ batch c
def batch_c(init: datetime, root: Path, workers: int, S: Surrogates, leads=LEADS, members=None) -> dict:
    """The sealed CONUS grid for one pass: fetch and derive every member-lead, features, arms, parquet."""
    members = list(range(gefs.N_MEMBERS)) if members is None else list(members)
    work = root / "c"
    shutil.rmtree(work, ignore_errors=True)
    stats = gefs.FetchStats()
    job = JOBS["icing_cat"]
    cells = pts.box_cells(icing.CONUS_BOX)
    shape = (len(np.unique(cells[:, 0])), len(np.unique(cells[:, 1])))
    lat, lon = gefs.LAT[cells[:, 0]], ((gefs.LON[cells[:, 1]] + 180.0) % 360.0) - 180.0
    n = len(cells)
    rec = {"batch": "c", "init": init.isoformat(), "error": None, "cells": n}
    with DiskPeak(work) as disk:
        t0 = time.time()
        try:
            def fetch(lead, m):
                grids = gefs.fetch_fields(init, m, lead, list(job.fields), max_gap=0, stats=stats)
                ice = derive.icing_values(grids, cells)
                cat = derive.cat_values(grids, cells, gefs.LAT, gefs.LON)
                return (np.stack([ice[v] for v in icing._VARS], axis=-1).astype("float32"),
                        np.stack([cat[v] for v in turb.VARS], axis=-1).astype("float32"))

            done, missing = _member_leads(init, leads, members, fetch, workers)
            t_fetch = time.time() - t0
            ice_parts, turb_parts = [], []
            for lead in leads:
                got = [m for m in range(len(members)) if (lead, members[m]) in done]
                if not got:
                    continue
                pi = np.full((n, len(members), len(ICE_ALL_LEVELS), 5), np.nan, dtype="float32")
                pc = np.full((n, len(members), len(turb.LEVELS_HPA), len(turb.VARS)), np.nan, dtype="float32")
                for m in got:
                    a, b = done[(lead, members[m])]
                    pi[:, m], pc[:, m] = a, b
                ice_parts += ice_arms(init, lead, pi, lat, lon, shape, S)
                turb_parts += turb_arms(init, lead, pc, lat, lon, S)
                del pi, pc
            t_feat = time.time() - t0 - t_fetch
            n_done = len(done)
            leads_present = [lead for lead in leads if any((lead, m) in done for m in members)]
            members_complete = _members_complete(done, leads, members)
            del done
            sizes = {}
            for hz, parts in (("icing", ice_parts), ("turbulence", turb_parts)):
                df = pd.concat(parts, ignore_index=True)
                df["arm"] = df["arm"].astype("category")
                sizes[f"{hz}_bytes"] = _write(df, work / f"{hz}_{init:%Y%m%d%H}.parquet")
                sizes[f"{hz}_rows"] = len(df)
            rec.update(
                stored_bytes=int(sizes["icing_bytes"] + sizes["turbulence_bytes"]), rows=sizes,
                coverage=_coverage(len(leads) * len(members), n_done, len(job.fields), leads_present,
                                   members_complete, missing),
                fetch_s=t_fetch, features_s=t_feat,
            )
        except Exception as exc:
            rec["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        rec["wall_s"] = time.time() - t0
        if "stored_bytes" in rec:
            rec["write_s"] = rec["wall_s"] - rec["fetch_s"] - rec["features_s"]
    rec.update(peak_disk_bytes=int(disk.peak), transit_bytes=int(stats.bytes), requests=stats.requests,
               idx_requests=stats.idx_requests, rss_mb=_rss_mb())
    shutil.rmtree(work, ignore_errors=True)
    return rec


def dense_inits(start: date = date(2023, 1, 1), end: date = date(2024, 12, 31), every_days: int = 4) -> list[date]:
    """Densification schedule (an assumption of this pilot: the plan gives only 'about 186 passes'): 00 UTC every
    4 days over 2023-2024, 183 passes."""
    return [start + timedelta(days=every_days * k) for k in range((end - start).days // every_days + 1)]


def chunk_by_month(days: list[date], n: int) -> list[list[date]]:
    """Split ``days`` into ``n`` consecutive chunks of whole calendar months (months are never shared between
    kernels); each month goes to the chunk its mid-point falls in when the passes are cut into ``n`` equal parts."""
    months: dict[str, list[date]] = {}
    for d in days:
        months.setdefault(f"{d:%Y-%m}", []).append(d)
    out: list[list[date]] = [[] for _ in range(n)]
    seen = 0
    for m in sorted(months):
        mid = seen + len(months[m]) / 2
        out[min(int(mid / len(days) * n), n - 1)] += months[m]
        seen += len(months[m])
    return [c for c in out if c]


# ------------------------------------------------------------------------------------------- the run
def build_points(pirep_dir: Path, out: Path) -> dict:
    """Position-only points (lat, lon, time) of the PIREP files of 2023 and 2024.  Files from 2025 on are
    never listed, let alone opened."""
    files = sorted(p for p in Path(pirep_dir).glob("*.parquet") if "2023-01" <= p.stem <= "2024-12")
    df = pts.pirep_points(files)
    assert df["time"].max() < pd.Timestamp("2025-01-01", tz="UTC"), "a report from 2025 or later got in"
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    return {"files": [p.name for p in files], "rows": len(df), "tmax": str(df["time"].max())}


def setup_logging(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("awr")
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    for h in (logging.FileHandler(out / "g0_pilot.log"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt)
        root.addHandler(h)


def run(out: Path, points: Path, workers: int, batches: str, smoke: bool, min_free_gb: float) -> int:
    t_start = time.time()
    setup_logging(out)
    leads = LEADS[:1] if smoke else LEADS
    members = [0, 1, 2] if smoke else None
    inits = pilot_inits()[:1] if smoke else pilot_inits()
    dyn = pts.load_dynamic_points(points)
    assert dyn["time"].max() < pd.Timestamp("2025-01-01", tz="UTC"), "points file holds a report from 2025 or later"
    S = Surrogates()
    meta = {
        "started": datetime.now(UTC).isoformat(), "python": platform.python_version(), "cpus": os.cpu_count(),
        "workers": workers, "smoke": smoke, "surrogate_sha": S.sha(), "n_points": len(dyn),
        "selection_rule": SELECTION_RULE, "batches": batches, "free_gb_start": ex.free_gb(out),
    }
    (out / "meta.json").write_text(json.dumps(meta, indent=1))
    log.info("pilot start %s", meta)
    work = out / "work"
    passes = out / "passes.jsonl"
    first_pass_s = None
    for init in inits:
        plan = None
        for b in batches.split(","):
            ex.check_disk(out, min_free_gb)
            if first_pass_s is None:
                first_pass_s = time.time() - t_start + float(os.environ.get("G0_STARTUP_S", 0.0))
                meta["startup_s"] = first_pass_s
                (out / "meta.json").write_text(json.dumps(meta, indent=1))
            gc.collect()
            if b == "a":
                rec = batch_a(init, dyn, work, workers, leads, members)
            elif b == "b":
                job = dataclasses.replace(JOBS["icing_cat"], leads_h=tuple(leads))
                plan = ex.plan_cells(job, init, fixed=pts.route_fixed_points(), dynamic=dyn, tol_h=2.0, radius=1)
                rec = batch_b(init, plan, work, workers, leads, members)
            elif b == "c":
                rec = batch_c(init, work, workers, S, leads, members)
            else:
                raise SystemExit(f"unknown batch {b}")
            with passes.open("a") as fh:
                fh.write(json.dumps(rec) + "\n")
            log.info("%s %s: %.0f s, peak disk %.1f MB, transit %.0f MB, stored %.1f MB, error %s", b, init.date(),
                     rec["wall_s"], rec["peak_disk_bytes"] / 1e6, rec["transit_bytes"] / 1e6,
                     rec.get("stored_bytes", 0) / 1e6, rec["error"])
    shutil.rmtree(work, ignore_errors=True)
    log.info("pilot done in %.1f min", (time.time() - t_start) / 60)
    return 0


# ----------------------------------------------------------------------------------------- the report
DEVIATIONS = [
    "Batch c uses surrogate models of the shape of A0p, C and of the candidates (A0p, C tables and candidate fits do not exist yet): "
    "same columns and same output, random weights, never fitted on a label.",
    "Candidate with the dearest features whose input exists = I4 (per-member network) plus the I1 3 x 3 fractions and the West "
    "deviation (I2 shape); turbulence: L1, the eight U1 indices and C.",
    "Batch b is measured as its own fetch (idx files included), so it is an upper bound of the increment on an already extracted pass; "
    "its planned passes are 57 development + 53 test = 110 (assumption; the test passes' PIREP cells cannot be read before the opening).",
    "The 186 densification passes of plan 12.3 are taken as given; the extraction schedule used (every 4 days over 2023-2024) has 183.",
    "Receipt condition uses the plan's assumed 6 h GEFS availability; the measured f048 latency (4.0-4.3 h) is recorded and gives the same branch.",
    "Peak disk is the peak size of the pass directory (parts, merge and output); raw GEFS fields are never written to disk.",
    "frozen_choices.json is not written by this deliverable (it does not exist yet); E6 holds the rule outcomes to be copied there.",
]


def build_report(passes_path: Path, meta_path: Path, availability: dict | None = None, extra: dict | None = None) -> dict:
    recs = [json.loads(ln) for ln in Path(passes_path).read_text().splitlines() if ln.strip()]
    meta = json.loads(Path(meta_path).read_text())
    by = {b: [r for r in recs if r["batch"] == b] for b in "abc"}
    names = {"a": "a_densificacion", "b": "b_viento_bajo_y_orografia", "c": "c_malla_sellada"}
    n_plan = {"a": N_DENSE_PASSES, "b": N_DEV_PASSES + N_TEST_PASSES, "c": None}
    batches, proj = {}, {}
    for b, rs in by.items():
        ok = [r for r in rs if not r["error"]]
        times = [r["wall_s"] for r in ok]
        cov = {
            "member_leads_present_min": min((r["coverage"]["member_leads_present"] for r in ok), default=None),
            "member_leads_expected": ok[0]["coverage"]["member_leads_expected"] if ok else None,
            "fields_present_min": min((r["coverage"]["fields_present"] for r in ok), default=None),
            "fields_expected": ok[0]["coverage"]["fields_expected"] if ok else None,
            "members_complete_min": min((r["coverage"]["members_complete"] for r in ok), default=None),
            "passes_with_gaps": [r["init"][:10] for r in ok if r["coverage"]["n_missing"]],
            "leads_present_all_passes": sorted(set.intersection(*[set(r["coverage"]["leads_present"]) for r in ok])) if ok else [],
        }
        if b == "c":
            proj[b] = projection(times, 1)
        else:
            proj[b] = projection(times, n_plan[b])
        batches[names[b]] = {
            "passes": len(rs), "passes_ok": len(ok), "errors": [r["error"] for r in rs if r["error"]],
            "time_s": _stats(times),
            "peak_disk_mb": _stats([r["peak_disk_bytes"] / 1e6 for r in ok]),
            "transit_mb": _stats([r["transit_bytes"] / 1e6 for r in ok]),
            "stored_mb": _stats([r["stored_bytes"] / 1e6 for r in ok]),
            "requests": _stats([r["requests"] + r["idx_requests"] for r in ok]),
            "coverage": cov,
            "projection": proj[b],
        }
    cmax = max((r["stored_bytes"] for r in by["c"] if not r["error"]), default=0) / 1e6
    gl = (availability or {}).get("max_h", GEFS_LATENCY_H)
    grid = {"per_pass_s": proj["c"]["per_pass_s"], "startup_s": meta.get("startup_s", 0.0), "gefs_latency_h": gl,
            "output_mb": cmax}
    branches = decide(proj["a"], proj["b"], grid)
    sens = decide(proj["a"], projection([r["wall_s"] for r in by["b"] if not r["error"]], N_DEV_PASSES + N_TEST_PASSES + N_DENSE_PASSES),
                  grid)["i3_u3"]
    report = {
        "schema": "g0_pilot_report/1", "deliverable": "E6", "plan": "mejoras-dirigidas-plan-v4 sections 9.3, 12.2, 12.3",
        "generated": datetime.now(UTC).isoformat(), "inits": sorted({r["init"][:10] for r in recs}),
        "selection_rule": meta["selection_rule"], "projection_rule": "maximum observed x 1.2 per pass; total = per pass x passes",
        "environment": {k: meta[k] for k in ("python", "cpus", "workers", "started", "startup_s") if k in meta},
        "batches": batches,
        "branches": branches,
        "sensitivity_i3_u3_if_b_runs_on_all_dense_passes": sens,
        "grid_receipt_inputs": {"gefs_latency_h": gl, "source": (availability or {}).get("source", "assumed: plan 2.2"),
                                "measured_max_h": (availability or {}).get("measured_max_h"),
                                "startup_s": meta.get("startup_s")},
        "deviations_and_assumptions": DEVIATIONS,
        "surrogate": {"used_for": "batch c: A0p, C and the I4 / I1 / I2 / U1 candidates",
                      "reason": "A0p, C tables and candidate fits do not exist yet (M2 / M5 pending)",
                      "same_shape": "same columns (icing.L1_COLS, turbulence.L1_COLS, 12 per-member inputs, 16 U1 columns) "
                                    "and same output (init_time, lead_h, level_hpa, lat, lon, arm, p float32)",
                      "sha256": meta["surrogate_sha"]},
        "assumptions": {
            "n_dense_passes": N_DENSE_PASSES, "n_batch_b_passes": N_DEV_PASSES + N_TEST_PASSES,
            "hist_budget_plate_h": HIST_BUDGET_PLATE_H,
        },
    }
    if extra:
        report.update(extra)
    return report


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m awr.g0_pilot")
    sub = p.add_subparsers(dest="cmd", required=True)
    pp = sub.add_parser("points")
    pp.add_argument("--pirep-dir", type=Path, required=True)
    pp.add_argument("--out", type=Path, required=True)
    di = sub.add_parser("dense-inits")
    di.add_argument("--chunks", type=int, default=1)
    di.add_argument("--out", type=Path, required=True)
    be = sub.add_parser("bextract", help="batch b as a persistent, resumable extraction")
    be.add_argument("--inits", type=Path, required=True, help="file with one YYYY-MM-DD per line")
    be.add_argument("--points", type=Path, required=True)
    be.add_argument("--out", type=Path, required=True)
    be.add_argument("--workers", type=int, default=12)
    r = sub.add_parser("run")
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--points", type=Path, required=True)
    r.add_argument("--workers", type=int, default=12)
    r.add_argument("--batches", default="a,b,c")
    r.add_argument("--smoke", action="store_true", help="1 init, 3 members, lead 24 only: a code check, not a measurement")
    r.add_argument("--min-free-gb", type=float, default=2.0)
    rp = sub.add_parser("report")
    rp.add_argument("--passes", type=Path, required=True)
    rp.add_argument("--meta", type=Path, required=True)
    rp.add_argument("--availability", type=Path)
    rp.add_argument("--out", type=Path, required=True)
    a = p.parse_args(argv)
    if a.cmd == "points":
        print(json.dumps(build_points(a.pirep_dir, a.out), indent=1))
        return 0
    if a.cmd == "dense-inits":
        a.out.mkdir(parents=True, exist_ok=True)
        for k, ch in enumerate(chunk_by_month(dense_inits(), a.chunks), 1):
            (a.out / f"dense_{k}.txt").write_text("".join(f"{d.isoformat()}\n" for d in ch))
            print(f"dense_{k}.txt: {len(ch)} inits {ch[0]}..{ch[-1]}")
        return 0
    if a.cmd == "bextract":
        days = [date.fromisoformat(ln.split("#")[0].strip()) for ln in a.inits.read_text().splitlines()
                if ln.split("#")[0].strip()]
        return extract_b(days, a.points, a.out, a.workers)
    if a.cmd == "run":
        return run(a.out, a.points, a.workers, a.batches, a.smoke, a.min_free_gb)
    av = json.loads(a.availability.read_text()) if a.availability else None
    rep = build_report(a.passes, a.meta, av)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(rep, indent=1) + "\n")
    print(json.dumps(rep["branches"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
