"""Frozen schema of the stored upper-air primitives (``docs/upper_air_schema.md``, version 2).

This module is the single source of truth: the extractor writes exactly these columns with these dtypes
and :func:`validate` rejects anything else.  Changing a field list, a level, a lead or a column is a
**schema change**: bump ``SCHEMA_VERSION``, update the doc, and never mix versions in one directory.

Two extraction jobs (lanes of ``phase4-plan.md`` section 16):

* ``contrails`` (J6, phase 6): ``TMP``, ``SPFH``, ``RH`` at 350/250/300/200/150 hPa (two-sided neighbours
  for the 300/250/200 targets), leads 24 and 36 h of the 00 UTC run.  Tables ``contrail_points`` (per
  member at the cells of the Spanish IGRA2 stations and of the Spanish routes, incl. LEMD-GCLP) and
  ``contrail_box`` (ensemble summaries per cell of the Iberian box).
* ``icing_cat`` (U1, phases 4 and 5): 55 fields, leads 24-48 h every 6 h.  Tables ``icing_points``
  (850-300 hPa: T, RH, q, ICIP, ICSEV) and ``cat_points`` (400-100 hPa) per member at the cells of the
  PIREP positions (only position and time are read) and of the Spanish routes.

Version 3 (additive, phase-4 IAGOS addendum) adds the job ``icing_iagos`` (33 fields at the cells of IAGOS
profile layers; tables ``icing_points`` of version 2 and ``surface_points`` with the control member's
surface pressure).  Version 2 jobs and their directories are untouched: :data:`SCHEMA_VERSION` stays "2" and
only ``icing_iagos`` writes :data:`SCHEMA_VERSION_V3` (see :attr:`Job.schema_version`).

Version 2 (2026-12-01) replaces version 1 of the same day before any extraction, after an independent
review: ICSEV and SPFH added, ICIP at 300 hPa, icing T/RH at 800 and 300 hPa, CAT 100 hPa, contrail
350 and 150 hPa, route cells.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

SCHEMA_VERSION = "2"
SCHEMA_VERSION_V3 = "3"  # additive: job icing_iagos, table surface_points


@dataclass(frozen=True)
class Field:
    """One GRIB message per member and lead: GEFS ``.idx`` abbreviation and pressure level (hPa)."""

    var: str
    level: int

    @property
    def idx_level(self) -> str:
        """``.idx`` level label; ``level == 0`` is the surface (``PRES:surface``)."""
        return "surface" if self.level == 0 else f"{self.level} mb"


def _fields(var: str, levels) -> tuple[Field, ...]:
    return tuple(Field(var, int(lv)) for lv in levels)


ICING_LEVELS = (850, 800, 700, 600, 500, 400, 300)  # ICIP / ICSEV exist only 800-300 hPa in GEFS
ICING_NATIVE_LEVELS = (800, 700, 600, 500, 400, 300)
CAT_LEVELS = (400, 300, 250, 200, 150, 100)
CONTRAIL_LEVELS = (350, 300, 250, 200, 150)
CONTRAIL_TARGET_LEVELS = (300, 250, 200)  # verification levels of phase 6; 350 and 150 are neighbours

# Column name -> GEFS variable.
ICING_VARS = {"t": "TMP", "rh": "RH", "q": "SPFH", "icip": "ICIP", "icsev": "ICSEV"}
CAT_VARS = {"u": "UGRD", "v": "VGRD", "t": "TMP", "gh": "HGT"}
CONTRAIL_VARS = {"t": "TMP", "q": "SPFH", "rh": "RH"}


@dataclass(frozen=True)
class Job:
    name: str
    fields: tuple[Field, ...]
    leads_h: tuple[int, ...]
    tables: tuple[str, ...]
    init_hour: int = 0
    schema_version: str = SCHEMA_VERSION
    control_fields: tuple[Field, ...] = ()  # read for member 0 (the control) only


_U1_FIELDS = (
    _fields("TMP", ICING_LEVELS)
    + _fields("RH", ICING_LEVELS)
    + _fields("SPFH", ICING_LEVELS)
    + _fields("ICIP", ICING_NATIVE_LEVELS)
    + _fields("ICSEV", ICING_NATIVE_LEVELS)
    + _fields("UGRD", CAT_LEVELS)
    + _fields("VGRD", CAT_LEVELS)
    + _fields("TMP", tuple(lv for lv in CAT_LEVELS if lv not in ICING_LEVELS))
    + _fields("HGT", CAT_LEVELS)
)
_J6_FIELDS = _fields("TMP", CONTRAIL_LEVELS) + _fields("SPFH", CONTRAIL_LEVELS) + _fields("RH", CONTRAIL_LEVELS)

# icing_iagos (schema v3): TMP / RH / SPFH at the 7 icing levels (21) + ICIP / ICSEV at the 6 native levels (12).
_IAGOS_ICING_FIELDS = (
    _fields("TMP", ICING_LEVELS)
    + _fields("RH", ICING_LEVELS)
    + _fields("SPFH", ICING_LEVELS)
    + _fields("ICIP", ICING_NATIVE_LEVELS)
    + _fields("ICSEV", ICING_NATIVE_LEVELS)
)
SURFACE_PRESSURE = Field("PRES", 0)  # GEFS pgrb2a ``PRES:surface`` (Pa), control member only

JOBS: dict[str, Job] = {
    "contrails": Job("contrails", _J6_FIELDS, (24, 36), ("contrail_points", "contrail_box")),
    "icing_cat": Job("icing_cat", _U1_FIELDS, (24, 30, 36, 42, 48), ("icing_points", "cat_points")),
    "icing_iagos": Job("icing_iagos", _IAGOS_ICING_FIELDS, (24, 30, 36, 42, 48), ("icing_points", "surface_points"),
                       schema_version=SCHEMA_VERSION_V3, control_fields=(SURFACE_PRESSURE,)),
}

# Phase-6 ensemble summaries.  ISSR thresholds: 1.00 is the definition (Schumann 1996); 0.90/0.95/1.05
# are the sensitivity thresholds of phase6-plan.md section 2.  Propulsion efficiencies: 0.3 is the value
# of Schumann's (1996) Fig. 4; 0.4 is a sensitivity value chosen by this project (modern engines), a
# design choice, not a sourced number.
RHI_QUANTILES = (0.10, 0.25, 0.50, 0.75, 0.90)
RHI_THRESHOLDS = (0.90, 0.95, 1.00, 1.05)
SAC_ETAS = (0.3, 0.4)

# Iberian box of the phase-6 product (design choice: mainland Spain, Portugal and the Balearics on the
# 0.5 deg GEFS grid).  Canary Islands are covered by their station point only.
IBERIAN_BOX = {"lat_min": 35.0, "lat_max": 44.5, "lon_min": -10.0, "lon_max": 4.5}

_KEYS_MEMBER = {
    "init_time": "datetime64[ns, UTC]",
    "lead_h": "int16",
    "valid_time": "datetime64[ns, UTC]",
    "member": "int16",
    "ilat": "int16",
    "ilon": "int16",
    "grid_lat": "float32",
    "grid_lon": "float32",
    "level_hpa": "int16",
}
_KEYS_BOX = {k: v for k, v in _KEYS_MEMBER.items() if k != "member"} | {"n_members": "int16"}


def _f32(*names) -> dict[str, str]:
    return {n: "float32" for n in names}


TABLES: dict[str, dict[str, str]] = {
    # t K; rh % (GEFS RH as stored: over water for T >= 0 degC, over ice for T < -20 degC, blended between --
    # measured, see the doc); q kg/kg; icip GEFS ICIP as decoded (0-1); icsev GEFS ICSEV code (0,1,2,4,5 seen)
    "icing_points": _KEYS_MEMBER | _f32("t", "rh", "q", "icip", "icsev"),
    # u, v m/s; t K; gh gpm; velocity-gradient tensor s-1 (metric terms included, awr.physics.kinematics);
    # dtdx, dtdy K/m; dzdx, dzdy gpm/m.  Horizontal derivatives are centred differences on the 0.5 deg grid.
    "cat_points": _KEYS_MEMBER
    | _f32("u", "v", "t", "gh", "dudx", "dudy", "dvdx", "dvdy", "dtdx", "dtdy", "dzdx", "dzdy"),
    # t K; q kg/kg; rh % (GEFS); rhi, rhw fractions derived from (t, q, p) with Murphy and Koop (2005)
    "contrail_points": _KEYS_MEMBER | _f32("t", "q", "rh", "rhi", "rhw"),
    # schema v3: GEFS control-member surface pressure (Pa) at the cells of the icing_iagos job (no member, no level)
    "surface_points": {k: v for k, v in _KEYS_MEMBER.items() if k not in ("member", "level_hpa")} | _f32("pres"),
    "contrail_box": _KEYS_BOX
    | _f32("rhi_mean", "rhi_sd", "rhi_min", "rhi_max")
    | _f32(*(f"rhi_q{int(round(q * 100)):02d}" for q in RHI_QUANTILES))
    | _f32(*(f"f_rhi_ge{int(round(t * 100)):03d}" for t in RHI_THRESHOLDS))
    | _f32("t_mean", "t_sd", "q_mean")
    | _f32(*(f"f_sac_eta{int(round(e * 100)):02d}" for e in SAC_ETAS))
    | _f32(*(f"f_pc_eta{int(round(e * 100)):02d}" for e in SAC_ETAS)),
}

SORT_KEYS = {
    "icing_points": ["init_time", "lead_h", "member", "ilat", "ilon", "level_hpa"],
    "cat_points": ["init_time", "lead_h", "member", "ilat", "ilon", "level_hpa"],
    "contrail_points": ["init_time", "lead_h", "member", "ilat", "ilon", "level_hpa"],
    "surface_points": ["init_time", "lead_h", "ilat", "ilon"],
    "contrail_box": ["init_time", "lead_h", "level_hpa", "ilat", "ilon"],
}


def empty_frame(table: str) -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype=t) for c, t in TABLES[table].items()})


def coerce(df: pd.DataFrame, table: str) -> pd.DataFrame:
    """Order and cast columns to the frozen schema (raises KeyError on a missing column)."""
    out = pd.DataFrame(index=df.index)
    for col, dtype in TABLES[table].items():
        s = df[col]
        if dtype.startswith("datetime64"):
            s = pd.to_datetime(s, utc=True).astype(dtype)
        else:
            s = s.astype(dtype)
        out[col] = s
    return out.sort_values(SORT_KEYS[table], kind="stable").reset_index(drop=True)


def validate(df: pd.DataFrame, table: str) -> None:
    """Raise ValueError unless ``df`` has exactly the frozen columns, dtypes and unique keys."""
    spec = TABLES[table]
    if list(df.columns) != list(spec):
        raise ValueError(f"{table}: columns {list(df.columns)} != schema {list(spec)}")
    for col, dtype in spec.items():
        if str(df[col].dtype) != dtype:
            raise ValueError(f"{table}.{col}: dtype {df[col].dtype} != {dtype}")
    keys = [k for k in SORT_KEYS[table]]
    if df.duplicated(keys).any():
        raise ValueError(f"{table}: duplicated keys {keys}")
    if table == "surface_points":
        return
    lev_ok = {
        "icing_points": ICING_LEVELS,
        "cat_points": CAT_LEVELS,
        "contrail_points": CONTRAIL_LEVELS,
        "contrail_box": CONTRAIL_LEVELS,
    }[table]
    if len(df) and not np.isin(df["level_hpa"].to_numpy(), lev_ok).all():
        raise ValueError(f"{table}: level outside {lev_ok}")


def schema_markdown() -> str:
    """Tables of the schema as markdown (used to check docs/upper_air_schema.md stays in sync)."""
    lines = []
    for name, job in JOBS.items():
        by_var: dict[str, list[int]] = {}
        for f in job.fields:
            by_var.setdefault(f.var, []).append(f.level)
        flds = "; ".join(f"`{v}` {'/'.join(map(str, lv))}" for v, lv in by_var.items())
        lines.append(f"- `{name}`: {len(job.fields)} fields ({flds}); leads {list(job.leads_h)} h; tables "
                     + ", ".join(f"`{t}`" for t in job.tables))
    for t, cols in TABLES.items():
        lines.append(f"- `{t}`: " + ", ".join(f"`{c}` {d}" for c, d in cols.items()))
    return "\n".join(lines)
