"""Phase 7 panel: the upper-air layers to paint over Spain (plan fase7-plan-v1, section 2.4, task T7).

The upper-air tables of phases 4-6 only hold members at the cells of three routes, summaries over the Iberian box,
and leads 24-48 h.  Nothing exists to paint over Spain at 0-72 h, so this module extracts a grid of its own from GEFS
(``awr.upper``, read-only: it is imported, never edited) and turns it into the **published products** of the closed
phases, at the same definitions:

========== ================================================== ============================== =======================
layer      definition (frozen)                                levels                         source of the definition
========== ================================================== ============================== =======================
icing      fraction of members with FIP-like potential >= u    FL050 100 140 180 240          phase 4: ``route.u``
turbulence fraction of members with G >= u                      FL240 300 340 390 450          phase 5: ``route.u``
contrails  P(ISSR) of the frozen L1 model of phase 6 step 1     300 250 200 hPa, leads 24, 36  ``frozen_l1_models.json``
wind       ensemble mean of u and v                             the 5 turbulence levels        (plain mean)
========== ================================================== ============================== =======================

The icing and turbulence layers are **not calibrated probabilities** (plan 2.4): they are the member fractions that
phases 4 and 5 published for Spain, with the PODy and PODn measured in the US test.  They are verified at 24-48 h only;
other leads carry ``verified = False`` and the site paints them hatched.  Contrails are verified at 24 and 36 h and are
not produced at any other lead (the model only distinguishes ``lead36``).

Design (all of it mine, marked (D) in the plan unless said otherwise):

* **Members never touch the disk.**  The members of a lead (31 x the derived primitives at the 2 067 cells, about
  25 MB) live in memory while the lead is computed and are dropped; what is saved after each lead is the finished
  product, a few hundred KB.  That is also the unit of resumption: ``work/upper_YYYYMMDD/lead_LLL.parquet``.
* **Only the fields the products use** (41 GEFS fields, see :func:`needed_fields`) instead of the 64 of the plan: RH,
  ICIP and ICSEV are not used by any of the three products (the potential and the ISSR summaries are built from T and q;
  the L1 model uses only ``contrail_box`` summaries).  ``fields="plan"`` restores the 64.
* **One measurement per day.**  The first lead processed (24 h, which both lead sets contain) is timed; the projection is
  ``measure x 12 leads x 1.2`` (the conservative factor of plan v4, 12.2).  If it fits 40 min and Francisco asked for 0-72 h
  (P2 = A) the day uses L72 (6 to 72 h every 6 h), else L48 (24 to 48 h).  The decision is stored and survives a resume.
* **Out of range is "no data", never extrapolated**: a level outside the stored levels of the table it is read from
  (icing 850-300 hPa, turbulence 400-100 hPa) gives NaN.

Output (outside the repository): ``<DATA_DIR>/panel/upper/YYYYMMDD/products.parquet`` (one row per layer, ``values`` =
39 x 53 grid flattened row-major: row 0 = 45.0 N (north), column 0 = 20.0 W (west)) and ``measure.json``.

Refresh runs (phase 8, plan 8.4): the 06, 12 and 18 UTC runs are for display only.  They go to
``upper/YYYYMMDD_HH/``, always with the leads of L48, within their own budget of :data:`REFRESH_BUDGET_MIN`; a run that
is incomplete or over the budget writes no products and keeps nothing to resume from.  The 00 UTC run is unchanged.

Imports from ``awr.upper`` are read-only; nothing here opens custody, labels, PIREPs or soundings.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import resource
import shutil
import subprocess
import sys
import time
import warnings
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from awr import contrails as C
from awr import icing as I  # noqa: E741  (the plan calls the modules by phase)
from awr import turbulence as T
from awr.config import DATA_DIR
from awr.physics import thermo
from awr.postprocess.logistic import Logistic
from awr.upper import derive, gefs
from awr.upper.schema import (
    CAT_LEVELS,
    CONTRAIL_LEVELS,
    ICING_LEVELS,
    JOBS,
    SCHEMA_VERSION,
    Field,
)

log = logging.getLogger("awr.panel.upper")

REPO = Path(__file__).resolve().parents[2]
META_KEY = b"awr_panel_upper"
PRODUCTS_SCHEMA = 1

# ---------------------------------------------------------------------------------------------- domain
DOMAIN = {"lat_min": 26.0, "lat_max": 45.0, "lon_min": -20.0, "lon_max": 6.0, "step": 0.5, "nlat": 39, "nlon": 53}
ILAT0 = int(round((90.0 - DOMAIN["lat_max"]) / DOMAIN["step"]))  # 90: row of 45.0 N in the GEFS grid (row 0 of the display grid = NORTH)
ILON0 = int(round((360.0 + DOMAIN["lon_min"]) / DOMAIN["step"]))  # 680: column of 20.0 W (column 0 of the display grid = WEST)


def display_cells() -> np.ndarray:
    """(2067, 2) ``(ilat, ilon)`` of the display grid (39 x 53), row-major: **row 0 is the north** (45.0 N) and the last row the
    south (26.0 N); **column 0 is the west** (20.0 W) and the last column the east (6.0 E); the longitude index wraps."""
    ii = ILAT0 + np.arange(DOMAIN["nlat"])
    jj = (ILON0 + np.arange(DOMAIN["nlon"])) % gefs.GRID_SHAPE[1]
    return np.stack(np.meshgrid(ii, jj, indexing="ij"), axis=-1).reshape(-1, 2).astype("int64")


# ------------------------------------------------------------------------------------- products, leads
ICING_FLS = tuple(I.SPAIN_FLS)  # (50, 100, 140, 180, 240)
TURB_FLS = tuple(T.SPAIN_FLS)  # (240, 300, 340, 390, 450)
CONTRAIL_HPA = (300, 250, 200)
CONTRAIL_LEADS = (24, 36)  # the model only distinguishes lead36 (plan 2.4); anything else is not drawn
VERIFIED_RANGE_H = (24, 48)  # icing and turbulence were verified at 24-48 h only
LEADS_L72 = tuple(range(6, 73, 6))
LEADS_L48 = tuple(range(24, 49, 6))
PROBE_LEAD = 24  # in L72, L48 and CONTRAIL_LEADS: the lead whose time is measured
BUDGET_MIN = 150.0  # plan 2.4 / P2: above this a day falls back to L48 (raised from 40 on 2026-12-02: the Mac runs it in the background, stage 1 is already published)
SAFETY = 1.2  # plan v4, 12.2
CYCLES = (0, 6, 12, 18)
REFRESH_BUDGET_MIN = 40.0  # plan 8.4: per refresh run, to be confirmed with 7 days of measurements
REFRESH_WORKERS = 2  # the 00 UTC run measured 460-740 MB of peak memory with 3; plan 9.1 gives a refresh 500 MB
MIN_MEMBERS = 24  # (D) a lead with fewer members than this is not published (it is retried on the next run)
MIN_FREE_GB = 2.0  # plan 5.3 and v4 12.1
MIN_RAM_GB = 1.5
RISKS = ("icing", "turbulence", "contrails", "wind_u", "wind_v")
CHOICES = {"icing": "results/phase4/frozen_choices.json", "turbulence": "results/phase5/frozen_choices.json"}
CONTRAIL_MODEL = "results/phase6/iagos/frozen_l1_models.json"
CONTRAIL_MODEL_YEAR = "2024"  # the latest frozen issue year (fitted on Madrid labels valid before 2024)


class ResourceError(RuntimeError):
    """Not enough disk or memory to start (the generator refuses, plan 5.3)."""


class OverBudget(RuntimeError):
    """A refresh run took longer than :data:`REFRESH_BUDGET_MIN`: it is not published."""


class IncompleteCycle(RuntimeError):
    """A lead of a refresh run could not be extracted: the run is not published."""


# ------------------------------------------------------------------------------------------ the fields
def needed_fields() -> tuple[Field, ...]:
    """The 41 GEFS fields the products use: T and q at the icing levels plus 350 and the stored CAT levels, u, v and
    height at the CAT levels."""
    cat_extra = tuple(lv for lv in CAT_LEVELS if lv not in ICING_LEVELS)
    tmp = ICING_LEVELS + (350,) + cat_extra
    spfh = ICING_LEVELS + (350,) + tuple(lv for lv in CONTRAIL_LEVELS if lv not in ICING_LEVELS and lv != 350)
    out = [Field("TMP", lv) for lv in tmp] + [Field("SPFH", lv) for lv in spfh]
    out += [Field(v, lv) for v in ("UGRD", "VGRD", "HGT") for lv in CAT_LEVELS]
    return tuple(dict.fromkeys(out))


def plan_fields() -> tuple[Field, ...]:
    """The 64 fields of the plan: the 55 of ``icing_cat`` plus the 9 of ``contrails`` it does not have."""
    return tuple(dict.fromkeys(JOBS["icing_cat"].fields + JOBS["contrails"].fields))


# ----------------------------------------------------------------------------------------- frozen inputs
def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_frozen(repo: Path = REPO) -> dict:
    """Thresholds and EDR parameters of the closed phases, and the frozen L1 contrails model if it exists.

    Returns ``{"u": {"icing", "turbulence"}, "edr_params", "sources": {path: sha256}, "contrails": None | {...}}``.
    ``contrails`` is ``None`` when the model file is absent (plan D3: the layer is then "pending the artefact").
    """
    sources, u = {}, {}
    for risk, rel in CHOICES.items():
        p = repo / rel
        sources[rel] = _sha256(p)
        ch = json.loads(p.read_text())
        u[risk] = float(ch["route"]["u"])
        if risk == "turbulence":
            edr = ch["edr_params"]
    con = None
    mp = repo / CONTRAIL_MODEL
    if mp.is_file():
        models = json.loads(mp.read_text())
        year = CONTRAIL_MODEL_YEAR if CONTRAIL_MODEL_YEAR in models else max(models)
        con = {"model": Logistic.from_dict(models[year]), "issue_year": year, "sha256": _sha256(mp), "path": CONTRAIL_MODEL}
        sources[CONTRAIL_MODEL] = con["sha256"]
    return {"u": u, "edr_params": edr, "sources": sources, "contrails": con}


# -------------------------------------------------------------------------------------- guards, plazos
def available_ram_gb() -> float | None:
    """Memory the OS can hand out without swapping (GB), or ``None`` if it cannot be read."""
    try:
        import psutil

        return psutil.virtual_memory().available / 1e9
    except Exception:
        pass
    try:  # macOS fallback: free + inactive + speculative pages
        out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=10).stdout
        page = int(re.search(r"page size of (\d+) bytes", out).group(1))
        pages = sum(int(re.search(rf"Pages {k}:\s+(\d+)", out).group(1)) for k in ("free", "inactive", "speculative"))
        return pages * page / 1e9
    except Exception:
        return None


def check_resources(path: Path, min_free_gb: float = MIN_FREE_GB, min_ram_gb: float = MIN_RAM_GB,
                    free_gb: float | None = None, ram_gb: float | None = None) -> dict:
    """Raise :class:`ResourceError` below 2 GB of free disk or 1.5 GB of available memory (injectable for tests)."""
    p = Path(path)
    while not p.exists():
        p = p.parent
    free = shutil.disk_usage(p).free / 1e9 if free_gb is None else free_gb
    ram = available_ram_gb() if ram_gb is None else ram_gb
    if free < min_free_gb:
        raise ResourceError(f"{free:.2f} GB free < {min_free_gb} GB")
    if ram is not None and ram < min_ram_gb:
        raise ResourceError(f"{ram:.2f} GB of memory available < {min_ram_gb} GB")
    return {"free_disk_gb": round(free, 2), "available_ram_gb": None if ram is None else round(ram, 2)}


def choose_leads(seconds_per_lead: float, p2_full: bool = True, budget_min: float = BUDGET_MIN,
                 safety: float = SAFETY) -> dict:
    """The rule of the lead set (plan 2.4, answer P2 = A): L72 if ``measure x 12 x 1.2`` fits the budget and 0-72 h was
    chosen, else L48.  ``seconds_per_lead`` is the measured wall time of one complete lead (31 members)."""
    projection = seconds_per_lead * len(LEADS_L72) * safety / 60.0
    full = bool(p2_full) and projection <= budget_min
    return {"set": "L72" if full else "L48", "leads": list(LEADS_L72 if full else LEADS_L48),
            "measure_s_per_lead": round(seconds_per_lead, 2), "projection_L72_min": round(projection, 2),
            "budget_min": budget_min, "safety": safety, "p2_full": bool(p2_full)}


def verified(risk: str, lead_h: int) -> bool | None:
    """Whether a layer lies inside the range its product was verified in (``None`` for the wind: not a product)."""
    if risk == "contrails":
        return lead_h in CONTRAIL_LEADS
    if risk in ("icing", "turbulence"):
        return VERIFIED_RANGE_H[0] <= lead_h <= VERIFIED_RANGE_H[1]
    return None


# --------------------------------------------------------------------------- one member, one lead
def member_primitives(grids: dict, cells: np.ndarray, lat: np.ndarray = gefs.LAT, lon: np.ndarray = gefs.LON) -> dict:
    """The primitives of one member at ``cells``, exactly as the extractor stores them (float32 for the icing and
    CAT tables, float64 for the contrail box): ``ice`` (n, 7, 5) in :data:`awr.icing._VARS` order, ``cat`` (n, 6, 10) in
    :data:`awr.turbulence.VARS` order, ``t`` and ``q`` (n, 5) at the contrail levels."""
    iv = derive.icing_values(grids, cells)
    ice = np.stack([iv[c] for c in I._VARS], axis=-1).astype("float32")
    cv = derive.cat_values(grids, cells, lat, lon)
    cat = np.stack([cv[c] for c in T.VARS], axis=-1).astype("float32")
    kv = derive.contrail_values(grids, cells)
    return {"ice": ice, "cat": cat, "t": kv["t"], "q": kv["q"]}


def _level_ok(p_hpa: float, levels: Sequence[int]) -> bool:
    return min(levels) <= p_hpa <= max(levels)


def _f32(x: np.ndarray) -> np.ndarray:
    return np.asarray(x, dtype="float32")


def icing_layers(ice: np.ndarray, u: float, fls: Sequence[int] = ICING_FLS) -> dict[int, np.ndarray]:
    """Fraction of members with potential >= ``u`` per flight level: the phase-4 route product on ``ice`` (n, 31, 7, 5).
    A level outside 850-300 hPa gives NaN."""
    n = ice.shape[0]
    out = {}
    for fl in fls:
        p = float(thermo.flight_level_to_pressure(fl)) / 100.0
        if not _level_ok(p, ICING_LEVELS):
            out[fl] = np.full(n, np.nan, dtype="float32")
            continue
        s = I.summarise(I.member_indices(ice, np.full(n, p)))
        out[fl] = _f32(s[I.pot_frac_col(u)])
    return out


def turbulence_layers(cat: np.ndarray, lat_deg: np.ndarray, u: float, edr_params: dict,
                      fls: Sequence[int] = TURB_FLS) -> dict[int, np.ndarray]:
    """Fraction of members with G >= ``u`` per flight level: the phase-5 route product (equal weights, as
    ``phase5_turbulence._route_panels``) on ``cat`` (n, 31, 6, 10).  A level outside 400-100 hPa gives NaN."""
    n = cat.shape[0]
    out = {}
    for fl in fls:
        p = float(thermo.flight_level_to_pressure(fl)) / 100.0
        if not _level_ok(p, CAT_LEVELS):
            out[fl] = np.full(n, np.nan, dtype="float32")
            continue
        ind = T.member_cat_indices(cat, np.full(n, p), lat_deg)
        g = T.gtg({k: ind[k] for k in edr_params}, edr_params)
        out[fl] = _f32(T.frac_ge(g, u))
    return out


def wind_layers(cat: np.ndarray, fls: Sequence[int] = TURB_FLS) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """Ensemble mean of u and v (m/s) at each flight level, interpolated in ln p between the stored levels."""
    n = cat.shape[0]
    iu, iv = T.VARS.index("u"), T.VARS.index("v")
    lev_pa = np.asarray(CAT_LEVELS, float) * 100.0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN cells
        mu = np.nanmean(cat[..., iu].astype(float), axis=1)  # (n, 6)
        mv = np.nanmean(cat[..., iv].astype(float), axis=1)
    out = {}
    for fl in fls:
        p = float(thermo.flight_level_to_pressure(fl))
        out[fl] = (_f32(thermo.interp_log_pressure(mu, lev_pa, np.full(n, p))),
                   _f32(thermo.interp_log_pressure(mv, lev_pa, np.full(n, p))))
    return out


def contrail_layers(t: np.ndarray, q: np.ndarray, cells: np.ndarray, init: pd.Timestamp, lead_h: int,
                    model: Logistic, lat: np.ndarray = gefs.LAT, lon: np.ndarray = gefs.LON) -> dict[int, np.ndarray]:
    """P(ISSR) of the frozen L1 model at 300/250/200 hPa for ``t``, ``q`` of shape (31, n, 5).  Rows with any missing
    predictor give NaN, as ``phase6_iagos._pred``.  Only leads 24 and 36 are meaningful (``lead36`` feature)."""
    if lead_h not in CONTRAIL_LEADS:
        raise ValueError(f"contrails are only produced at {CONTRAIL_LEADS} h, not {lead_h}")
    box = derive.box_summary(t, q, cells, lat, lon, init, lead_h)
    mf = C.model_frame(box)
    X = mf[model.columns_]
    ok = X.notna().all(axis=1).to_numpy()
    p = np.full(len(mf), np.nan)
    if ok.any():
        p[ok] = model.predict_proba(X[ok])
    mf = mf.assign(p=p)
    pos = pd.MultiIndex.from_arrays([cells[:, 0], cells[:, 1]])
    out = {}
    for lv in CONTRAIL_HPA:
        sub = mf[mf["level_hpa"].astype(int) == lv].set_index(["ilat", "ilon"])["p"]
        out[lv] = sub.reindex(pos).to_numpy(dtype="float32")
    return out


# ----------------------------------------------------------------------------------------------- a lead
def _fetch_member(fetch: Callable, init: datetime, lead: int, member: int, fields, cells, stats):
    try:
        grids = fetch(init, member, lead, list(fields), max_gap=0, stats=stats)
    except FileNotFoundError as exc:  # not (yet) on the server
        log.warning("lead %d member %d missing (%s)", lead, member, exc)
        return member, None
    except Exception as exc:  # network gave up after its retries, decode error
        log.error("lead %d member %d failed: %s: %s", lead, member, type(exc).__name__, exc)
        return member, None
    prim = member_primitives(grids, cells)
    del grids
    return member, prim


def compute_lead(init: datetime, lead: int, cells: np.ndarray, frozen: dict, fetch: Callable = gefs.fetch_fields,
                 fields: Sequence[Field] | None = None, members: Sequence[int] | None = None, workers: int = 3,
                 stats: gefs.FetchStats | None = None, min_members: int = MIN_MEMBERS) -> tuple[list[dict], dict]:
    """Extract one lead (all ``members``), compute every layer and drop the members.  Returns ``(rows, info)``;
    rows is empty when fewer than ``min_members`` (:data:`MIN_MEMBERS`) members were delivered."""
    fields = needed_fields() if fields is None else fields
    members = list(range(gefs.N_MEMBERS)) if members is None else list(members)
    n = len(cells)
    lat_deg = gefs.LAT[cells[:, 0]].astype(float)
    ice = np.full((n, gefs.N_MEMBERS, len(ICING_LEVELS), len(I._VARS)), np.nan, dtype="float32")
    cat = np.full((n, gefs.N_MEMBERS, len(CAT_LEVELS), len(T.VARS)), np.nan, dtype="float32")
    ct = np.full((gefs.N_MEMBERS, n, len(CONTRAIL_LEVELS)), np.nan)
    cq = np.full_like(ct, np.nan)
    got, missing = [], []
    with ThreadPoolExecutor(max(1, workers)) as pool:
        for m, prim in pool.map(lambda m: _fetch_member(fetch, init, lead, m, fields, cells, stats), members):
            if prim is None:
                missing.append(m)
                continue
            ice[:, m], cat[:, m], ct[m], cq[m] = prim["ice"], prim["cat"], prim["t"], prim["q"]
            got.append(m)
    info = {"lead_h": lead, "members_ok": len(got), "members_missing": missing}
    if len(got) < min_members:
        log.error("lead %d: only %d members, not published", lead, len(got))
        return [], info
    it = pd.Timestamp(init, tz="UTC")
    vt = it + pd.Timedelta(hours=lead)

    def row(risk, unit, level, values):
        return {"init_time": it, "valid_time": vt, "lead_h": lead, "risk": risk, "unit": unit, "level": int(level),
                "verified": verified(risk, lead), "n_members": len(got), "values": np.asarray(values, dtype="float32")}

    rows = []
    for fl, v in icing_layers(ice, frozen["u"]["icing"]).items():
        rows.append(row("icing", "FL", fl, v))
    for fl, v in turbulence_layers(cat, lat_deg, frozen["u"]["turbulence"], frozen["edr_params"]).items():
        rows.append(row("turbulence", "FL", fl, v))
    for fl, (u_, v_) in wind_layers(cat).items():
        rows.append(row("wind_u", "FL", fl, u_))
        rows.append(row("wind_v", "FL", fl, v_))
    if frozen["contrails"] is not None and lead in CONTRAIL_LEADS:
        for lv, v in contrail_layers(ct, cq, cells, it, lead, frozen["contrails"]["model"]).items():
            rows.append(row("contrails", "hPa", lv, v))
    return rows, info


# ------------------------------------------------------------------------------------ parquet, state
def _table(rows: list[dict], meta: dict | None = None) -> pa.Table:
    df = pd.DataFrame(rows)
    schema = pa.schema([
        ("init_time", pa.timestamp("ns", tz="UTC")), ("valid_time", pa.timestamp("ns", tz="UTC")),
        ("lead_h", pa.int16()), ("risk", pa.string()), ("unit", pa.string()), ("level", pa.int16()),
        ("verified", pa.bool_()), ("n_members", pa.int16()), ("values", pa.list_(pa.float32())),
    ])
    tab = pa.Table.from_pydict(
        {c: ([None if pd.isna(x) else bool(x) for x in df[c]] if c == "verified" else list(df[c])) for c in schema.names},
        schema=schema)
    if meta is not None:
        tab = tab.replace_schema_metadata({META_KEY: json.dumps(meta).encode()})
    return tab


def _atomic_write(tab: pa.Table, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    pq.write_table(tab, tmp, compression="zstd")
    tmp.replace(path)


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True))
    tmp.replace(path)


def read_products(path: Path) -> tuple[pd.DataFrame, dict]:
    """``products.parquet`` -> (frame, metadata)."""
    md = pq.read_schema(path).metadata or {}
    meta = json.loads(md[META_KEY].decode()) if META_KEY in md else {}
    return pq.read_table(path).to_pandas(), meta


def layer_grid(values) -> np.ndarray:
    """A ``values`` cell of the products as the (39, 53) grid: **row 0 is the north (45.0 N)**, row 38 is 26.0 N; column 0 is
    20.0 W, column 52 is 6.0 E.  Canarias (27.6-29.5 N, 18.2-13.3 W) and Gran Canaria (27.93 N, 15.39 W) lie inside."""
    return np.asarray(values, dtype="float32").reshape(DOMAIN["nlat"], DOMAIN["nlon"])


def _dir_mb(path: Path) -> float:
    return sum(f.stat().st_size for f in Path(path).rglob("*") if f.is_file()) / 1e6


def _rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6  # bytes on macOS


# -------------------------------------------------------------------------------------------------- a day
def run_day(init: datetime, root: Path | None = None, *, p2_full: bool = True, workers: int = 3,
            fetch: Callable = gefs.fetch_fields, fields: str | Sequence[Field] = "needed",
            members: Sequence[int] | None = None, cells: np.ndarray | None = None, min_members: int = MIN_MEMBERS,
            repo: Path = REPO, force: bool = False, guard: Callable | None = None, clock: Callable[[], float] = time.time) -> dict:
    """Extract and compute the upper-air products of one GEFS run (``init.hour`` in :data:`CYCLES`).

    The 00 UTC run is resumable and has one measurement.  A refresh (06, 12, 18) has the leads of L48 and
    :data:`REFRESH_BUDGET_MIN`, starts from nothing and leaves no work folder behind.

    ``root`` is ``<DATA_DIR>/panel``.  Finished leads are kept in ``work/upper_YYYYMMDD/`` and skipped on a rerun; the
    lead set is decided once, after the first lead (24 h) has been timed, and stored in ``state.json``.  When every lead
    is done the products are merged into ``upper/YYYYMMDD/products.parquet``, ``measure.json`` is written and the work
    folder is removed.  A day already written is returned unchanged (``force`` redoes it).
    """
    root = Path(DATA_DIR) / "panel" if root is None else Path(root)
    if init.hour not in CYCLES or (init.minute, init.second) != (0, 0):
        raise ValueError(f"a GEFS run starts at 00, 06, 12 or 18 UTC, not at {init:%H:%M}")
    refresh = init.hour != 0
    day = f"{init:%Y%m%d}" + (f"_{init.hour:02d}" if refresh else "")
    out_dir, work = root / "upper" / day, root / "work" / f"upper_{day}"
    prod = out_dir / "products.parquet"
    if prod.is_file() and not force and (not refresh or (out_dir / "measure.json").is_file()):
        log.info("%s already written: %s", day, prod.name)
        return json.loads((out_dir / "measure.json").read_text())
    start = (guard or check_resources)(root)
    flds = (needed_fields() if fields == "needed" else plan_fields() if fields == "plan" else tuple(fields))
    frozen = load_frozen(repo)
    cells = display_cells() if cells is None else cells
    if (force or refresh) and work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)
    sp = work / "state.json"
    state = json.loads(sp.read_text()) if sp.is_file() else {}
    if state and state.get("init") != init.isoformat():
        raise RuntimeError(f"{work.name} holds another init: {state.get('init')}")
    state.setdefault("init", init.isoformat())
    state.setdefault("lead_stats", {})
    t_run = clock()

    def do_lead(lead: int) -> bool:
        lp = work / f"lead_{lead:03d}.parquet"
        if lp.is_file():
            return True
        st = gefs.FetchStats()
        t0 = clock()
        rows, info = compute_lead(init, lead, cells, frozen, fetch, flds, members, workers, st, min_members)
        secs = clock() - t0
        info |= {"seconds": round(secs, 2), "bytes": st.bytes, "range_requests": st.requests,
                 "idx_requests": st.idx_requests, "rss_mb_after": round(_rss_mb(), 1)}
        state["lead_stats"][str(lead)] = info
        _write_json(sp, state)  # before the part: a crash in between only repeats the lead
        if not rows:
            return False
        _atomic_write(_table(rows), lp)
        log.info("lead %d: %.0f s, %.0f MB, %d members, %d layers", lead, secs, st.bytes / 1e6, info["members_ok"], len(rows))
        return True

    if refresh:
        state["plan"] = {"set": "L48", "leads": list(LEADS_L48), "budget_min": REFRESH_BUDGET_MIN}
        try:
            for lead in LEADS_L48:
                ok = do_lead(lead)
                if clock() - t_run > REFRESH_BUDGET_MIN * 60:
                    raise OverBudget(f"{day}: over {REFRESH_BUDGET_MIN:.0f} min after lead {lead}; not published")
                if not ok:
                    raise IncompleteCycle(f"{day}: lead {lead} has too few members; not published")
        except BaseException:
            shutil.rmtree(work, ignore_errors=True)
            raise
    if "plan" not in state:  # the measurement: one complete lead, timed
        if not do_lead(PROBE_LEAD):
            raise RuntimeError(f"lead {PROBE_LEAD} could not be extracted (see the log): nothing to measure")
        state["plan"] = choose_leads(state["lead_stats"][str(PROBE_LEAD)]["seconds"], p2_full)
        _write_json(sp, state)
        log.info("plan %s: projection L72 %.1f min (budget %.0f)", state["plan"]["set"],
                 state["plan"]["projection_L72_min"], state["plan"]["budget_min"])
    leads = state["plan"]["leads"]
    failed = [lead for lead in leads if not do_lead(lead)]
    if failed:
        raise RuntimeError(f"leads not published (too few members): {failed}; rerun to retry them")

    parts = [pq.read_table(work / f"lead_{lead:03d}.parquet") for lead in leads]
    ls = state["lead_stats"]
    meta = {
        "schema": PRODUCTS_SCHEMA, "kind": "upper_products", "init_time": init.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "domain": DOMAIN, "leads": leads, "lead_set": state["plan"]["set"], "fields": len(flds),
        "thresholds": frozen["u"], "verified_range_h": list(VERIFIED_RANGE_H), "contrail_leads": list(CONTRAIL_LEADS),
        "inputs_sha256": frozen["sources"], "upper_schema_version": SCHEMA_VERSION,
        "contrails_model": None if frozen["contrails"] is None else {
            "sha256": frozen["contrails"]["sha256"], "path": frozen["contrails"]["path"],
            "issue_year": frozen["contrails"]["issue_year"],
            "trained_box": {"lat_min": 35.0, "lat_max": 44.5, "lon_min": -10.0, "lon_max": 4.5}},
        "contrails_status": "ok" if frozen["contrails"] is not None else "pending the frozen model artefact (plan D3)",
    }
    if refresh:
        meta["cycle"] = init.hour
    final = work / prod.name if refresh else prod  # a refresh is promoted only if it is still in time
    _atomic_write(pa.concat_tables(parts).replace_schema_metadata({META_KEY: json.dumps(meta).encode()}), final)
    if refresh:
        if clock() - t_run > REFRESH_BUDGET_MIN * 60:
            shutil.rmtree(work)
            raise OverBudget(f"{day}: over {REFRESH_BUDGET_MIN:.0f} min while writing the product; not published")
        out_dir.mkdir(parents=True, exist_ok=True)
        final.replace(prod)
    products_mb = prod.stat().st_size / 1e6
    peak_work_mb = _dir_mb(work)
    shutil.rmtree(work)  # the members were never written; this removes the finished parts
    report = {
        "init": init.isoformat(), "plan": state["plan"], "fields": len(flds), "leads": leads, "workers": workers,
        "members_requested": len(list(range(gefs.N_MEMBERS)) if members is None else list(members)),
        "lead_stats": ls,
        "total_seconds_this_run": round(clock() - t_run, 1),
        "total_seconds_all_leads": round(sum(v["seconds"] for v in ls.values()), 1),
        "download_gb": round(sum(v["bytes"] for v in ls.values()) / 1e9, 3),
        "products_mb": round(products_mb, 3), "work_mb_before_cleanup": round(peak_work_mb, 3),
        "peak_rss_mb": round(_rss_mb(), 1), "start_resources": start,
        "contrails_model_sha256": None if frozen["contrails"] is None else frozen["contrails"]["sha256"],
        "contrails_status": meta["contrails_status"],
    }
    _write_json(out_dir / "measure.json", report)
    return report


# --------------------------------------------------------------------------------------- latest init
def latest_init(now: datetime | None = None, last_lead: int = max(LEADS_L72), max_back_days: int = 3,
                read_idx: Callable = gefs.read_idx) -> datetime | None:
    """The most recent 00 UTC GEFS run whose last member (``gep30``) already has its ``last_lead`` file on the server."""
    now = datetime.now(UTC).replace(tzinfo=None) if now is None else now
    day = datetime(now.year, now.month, now.day)
    for back in range(max_back_days + 1):
        init = day - timedelta(days=back)
        if init > now:
            continue
        try:
            read_idx(gefs.file_key(init, gefs.N_MEMBERS - 1, last_lead, "a"))
            return init
        except FileNotFoundError:
            continue
    return None


def cycle_ready(init: datetime, read_idx: Callable = gefs.read_idx) -> bool:
    """Whether the last member of a refresh run already has its last L48 lead on the server, in both files."""
    try:
        for part in ("a", "b"):
            read_idx(gefs.file_key(init, gefs.N_MEMBERS - 1, max(LEADS_L48), part))
    except FileNotFoundError:
        return False
    return True


def read_refreshes(root: Path, day: str) -> list[tuple[pd.DataFrame, dict]]:
    """The products of the refresh runs of ``day`` (YYYYMMDD) that were completed, oldest first."""
    paths = (Path(root) / "upper" / f"{day}_{hour:02d}" / "products.parquet" for hour in CYCLES[1:])
    return [read_products(p) for p in paths if p.is_file()]


# ----------------------------------------------------------------------------------------------- CLI
def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m awr.panel.upper_display", description=__doc__.split("\n")[0])
    ap.add_argument("--init", default="latest", help="YYYYMMDD of the 00 UTC run, or 'latest' (default)")
    ap.add_argument("--root", type=Path, default=None, help="default <DATA_DIR>/panel")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--p2", choices=("full", "verified"), default="full", help="P2: 0-72 h or only 24-48 h")
    ap.add_argument("--fields", choices=("needed", "plan"), default="needed")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        os.nice(10)  # the capture and the Mac come first
    except OSError:
        pass
    init = latest_init() if a.init == "latest" else datetime.strptime(a.init, "%Y%m%d")
    if init is None:
        print("no complete GEFS 00 UTC run found in the last days", file=sys.stderr)
        return 2
    rep = run_day(init, a.root, p2_full=a.p2 == "full", workers=a.workers, fields=a.fields, force=a.force)
    print(json.dumps({k: v for k, v in rep.items() if k != "lead_stats"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
