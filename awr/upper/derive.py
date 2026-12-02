"""From decoded grids of one member and lead to the stored primitives (pure functions, no I/O).

Horizontal derivatives are computed on the whole grid of the level (cheap at 0.5 deg) and only then
sampled at the requested cells, so the grids can be dropped right after.  Vertical quantities (shear,
N^2, Ri, Ellrod) are *not* stored: they are rebuilt later from the per-level primitives.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from awr.physics import contrails as sac
from awr.physics.kinematics import horizontal_gradient, velocity_gradient
from awr.physics.thermo import rh_ice_from_q, rh_liquid_from_q
from awr.upper.schema import (
    CAT_LEVELS,
    CAT_VARS,
    CONTRAIL_LEVELS,
    CONTRAIL_VARS,
    ICING_LEVELS,
    ICING_VARS,
    RHI_QUANTILES,
    RHI_THRESHOLDS,
    SAC_ETAS,
    SURFACE_PRESSURE,
    Field,
)

Grids = dict[Field, np.ndarray]


def _at(grid: np.ndarray, cells: np.ndarray) -> np.ndarray:
    return np.asarray(grid[cells[:, 0], cells[:, 1]], dtype="float64")


def _plain(grids: Grids, cells: np.ndarray, levels, var_map: dict[str, str]) -> dict[str, np.ndarray]:
    """{column: (n_cells, n_levels)}; NaN where the (variable, level) field is not part of the job."""
    out = {}
    for col, var in var_map.items():
        arr = np.full((len(cells), len(levels)), np.nan)
        for k, lv in enumerate(levels):
            g = grids.get(Field(var, lv))
            if g is not None:
                arr[:, k] = _at(g, cells)
        out[col] = arr
    return out


def icing_values(grids: Grids, cells: np.ndarray) -> dict[str, np.ndarray]:
    return _plain(grids, cells, ICING_LEVELS, ICING_VARS)


def cat_values(grids: Grids, cells: np.ndarray, lat: np.ndarray, lon: np.ndarray) -> dict[str, np.ndarray]:
    out = _plain(grids, cells, CAT_LEVELS, CAT_VARS)
    names = ("dudx", "dudy", "dvdx", "dvdy", "dtdx", "dtdy", "dzdx", "dzdy")
    for n in names:
        out[n] = np.full((len(cells), len(CAT_LEVELS)), np.nan)
    for k, lv in enumerate(CAT_LEVELS):
        u, v = grids.get(Field("UGRD", lv)), grids.get(Field("VGRD", lv))
        if u is not None and v is not None:
            vg = velocity_gradient(u, v, lat, lon)
            for n in ("dudx", "dudy", "dvdx", "dvdy"):
                out[n][:, k] = _at(getattr(vg, n), cells)
        for var, (nx, ny) in (("TMP", ("dtdx", "dtdy")), ("HGT", ("dzdx", "dzdy"))):
            g = grids.get(Field(var, lv))
            if g is not None:
                gx, gy = horizontal_gradient(g, lat, lon)
                out[nx][:, k] = _at(gx, cells)
                out[ny][:, k] = _at(gy, cells)
    return out


def contrail_values(grids: Grids, cells: np.ndarray) -> dict[str, np.ndarray]:
    out = _plain(grids, cells, CONTRAIL_LEVELS, CONTRAIL_VARS)
    p = 100.0 * np.asarray(CONTRAIL_LEVELS, dtype="float64")[None, :]
    with np.errstate(invalid="ignore", divide="ignore"):
        out["rhi"] = rh_ice_from_q(out["t"], out["q"], p)
        out["rhw"] = rh_liquid_from_q(out["t"], out["q"], p)
    return out


def surface_frame(grids: Grids, cells: np.ndarray, lat: np.ndarray, lon: np.ndarray, init: pd.Timestamp,
                  lead_h: int) -> pd.DataFrame:
    """Control-member surface pressure (Pa) at ``cells`` (table ``surface_points``, schema v3)."""
    pres = _at(grids[SURFACE_PRESSURE], cells)
    df = pd.DataFrame({
        "init_time": init,
        "lead_h": np.int16(lead_h),
        "valid_time": init + pd.Timedelta(hours=lead_h),
        "ilat": cells[:, 0].astype("int16"),
        "ilon": cells[:, 1].astype("int16"),
        "grid_lat": np.asarray(lat)[cells[:, 0]].astype("float32"),
        "grid_lon": np.asarray(lon)[cells[:, 1]].astype("float32"),
        "pres": pres.astype("float32"),
    })
    return df.loc[df["pres"].notna()].reset_index(drop=True)


def long_frame(values: dict[str, np.ndarray], cells: np.ndarray, levels, lat: np.ndarray, lon: np.ndarray,
               init: pd.Timestamp, lead_h: int, member: int) -> pd.DataFrame:
    """(n_cells, n_levels) arrays -> one row per (cell, level).  Rows where every value is NaN are dropped."""
    n_c, n_l = len(cells), len(levels)
    ci = np.repeat(np.arange(n_c), n_l)
    df = pd.DataFrame({
        "init_time": init,
        "lead_h": np.int16(lead_h),
        "valid_time": init + pd.Timedelta(hours=lead_h),
        "member": np.int16(member),
        "ilat": cells[ci, 0].astype("int16"),
        "ilon": cells[ci, 1].astype("int16"),
        "grid_lat": np.asarray(lat)[cells[ci, 0]].astype("float32"),
        "grid_lon": np.asarray(lon)[cells[ci, 1]].astype("float32"),
        "level_hpa": np.tile(np.asarray(levels, dtype="int16"), n_c),
    })
    for col, arr in values.items():
        df[col] = arr.reshape(-1).astype("float32")
    data_cols = list(values)
    return df.loc[~df[data_cols].isna().all(axis=1)].reset_index(drop=True)


def box_summary(t: np.ndarray, q: np.ndarray, cells: np.ndarray, lat: np.ndarray, lon: np.ndarray,
                init: pd.Timestamp, lead_h: int) -> pd.DataFrame:
    """Ensemble summaries per (cell, level) from member arrays ``t``, ``q`` of shape (members, cells, levels)."""
    p = 100.0 * np.asarray(CONTRAIL_LEVELS, dtype="float64")[None, None, :]
    with np.errstate(invalid="ignore", divide="ignore"):
        rhi = rh_ice_from_q(t, q, p)
        rhw = rh_liquid_from_q(t, q, p)
    valid = np.isfinite(rhi) & np.isfinite(t)
    n = valid.sum(axis=0)
    cols: dict[str, np.ndarray] = {}
    with np.errstate(invalid="ignore", divide="ignore"), _quiet():
        cols["rhi_mean"] = np.nanmean(rhi, axis=0)
        cols["rhi_sd"] = np.nanstd(rhi, axis=0, ddof=1)
        cols["rhi_min"] = np.nanmin(rhi, axis=0)
        cols["rhi_max"] = np.nanmax(rhi, axis=0)
        qs = np.nanquantile(rhi, RHI_QUANTILES, axis=0)
        for qv, arr in zip(RHI_QUANTILES, qs):
            cols[f"rhi_q{int(round(qv * 100)):02d}"] = arr
        for thr in RHI_THRESHOLDS:
            cols[f"f_rhi_ge{int(round(thr * 100)):03d}"] = np.where(valid, rhi >= thr, False).sum(axis=0) / n
        cols["t_mean"] = np.nanmean(t, axis=0)
        cols["t_sd"] = np.nanstd(t, axis=0, ddof=1)
        cols["q_mean"] = np.nanmean(q, axis=0)
        for eta in SAC_ETAS:
            forms = sac.sac_forms(t, p, rhw, eta)
            pc = forms & sac.issr(rhi)
            tag = f"{int(round(eta * 100)):02d}"
            cols[f"f_sac_eta{tag}"] = np.where(valid, forms, False).sum(axis=0) / n
            cols[f"f_pc_eta{tag}"] = np.where(valid, pc, False).sum(axis=0) / n
    n_c, n_l = len(cells), len(CONTRAIL_LEVELS)
    ci = np.repeat(np.arange(n_c), n_l)
    df = pd.DataFrame({
        "init_time": init,
        "lead_h": np.int16(lead_h),
        "valid_time": init + pd.Timedelta(hours=lead_h),
        "ilat": cells[ci, 0].astype("int16"),
        "ilon": cells[ci, 1].astype("int16"),
        "grid_lat": np.asarray(lat)[cells[ci, 0]].astype("float32"),
        "grid_lon": np.asarray(lon)[cells[ci, 1]].astype("float32"),
        "level_hpa": np.tile(np.asarray(CONTRAIL_LEVELS, dtype="int16"), n_c),
        "n_members": n.reshape(-1).astype("int16"),
    })
    for c, arr in cols.items():
        df[c] = np.asarray(arr, dtype="float64").reshape(-1).astype("float32")
    return df.loc[df["n_members"] > 0].reset_index(drop=True)


class _quiet:
    """Silence numpy's 'All-NaN slice' / 'Degrees of freedom' RuntimeWarnings inside summaries."""

    def __enter__(self):
        import warnings

        self._cm = warnings.catch_warnings()
        self._cm.__enter__()
        warnings.simplefilter("ignore", RuntimeWarning)

    def __exit__(self, *exc):
        return self._cm.__exit__(*exc)
