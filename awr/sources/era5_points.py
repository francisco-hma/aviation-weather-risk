"""ERA5 at IAGOS profile layers: the analysis reference "A" of the phase-4 IAGOS addendum (not a forecast).

Only the points and hours of the profile layers are requested from the Copernicus Climate Data Store
(``cdsapi``; credentials in ``~/.cdsapirc``, read by ``cdsapi`` alone and never by this code): per month
and per area cluster (Iberia + Canaries, France strip), the days and hours that hold a layer, cropped to the
cluster's layer centres plus 0.5 deg.  Each download is reduced at once to one row per layer and deleted.

Datasets and names (checked against the CDS catalogue by a test request on 2026-12-01; a wrong name makes
the request fail):

* ``reanalysis-era5-pressure-levels``: ``temperature`` (t, K), ``specific_humidity`` (q, kg/kg),
  ``specific_cloud_liquid_water_content`` (clwc, kg/kg), ``specific_cloud_ice_water_content`` (ciwc,
  kg/kg) at 850, 825, 800, 775, 750, 700, 650, 600, 550, 500, 450, 400 hPa;
* ``reanalysis-era5-single-levels``: ``surface_pressure`` (sp, Pa).

Rules (plan 9.3): hour = nearest whole hour to the layer's mean time (hh:30:00 -> the earlier); grid point =
nearest 0.25 deg point (ties -> lower latitude, then lower longitude); vertical = linear in ln p between the
two levels that bracket the case pressure, a level used only if its pressure <= the point's surface
pressure; RH over liquid water recomputed from T and q (Murphy and Koop 2005).  Only final ERA5 is accepted:
every field must carry ``expver`` 1 (``0001``); preliminary ERA5T (``0005``) is rejected.

The builder receives ``layer_id, lat, lon, time, p_case`` only (no IAGOS temperature or humidity).
"""

from __future__ import annotations

import hashlib
import json
import time as _time
from pathlib import Path

import numpy as np
import pandas as pd

from awr import icing as I
from awr.icing_iagos import T_WIN, W_RHW, era5_cell, era5_hour, rhw_from_q
from awr.physics import thermo

DATASET_PL = "reanalysis-era5-pressure-levels"
DATASET_SL = "reanalysis-era5-single-levels"
VARIABLES_PL = ("temperature", "specific_humidity", "specific_cloud_liquid_water_content",
                "specific_cloud_ice_water_content")
SHORT = {"temperature": "t", "specific_humidity": "q", "specific_cloud_liquid_water_content": "clwc",
         "specific_cloud_ice_water_content": "ciwc"}
LEVELS = (850, 825, 800, 775, 750, 700, 650, 600, 550, 500, 450, 400)
DOI = "10.24381/cds.bd0915c6"  # ERA5 hourly data on pressure levels
DOI_SL = "10.24381/cds.adbb2d47"  # ERA5 hourly data on single levels
CLUSTERS = {"south": (27.5, 44.5), "north": (44.5, 52.5)}  # by layer-centre latitude
INPUT_COLUMNS = ["layer_id", "lat", "lon", "time", "p_case"]


MAX_ITEMS = 6000  # fields per request (days x hours x levels x variables); the CDS refused ~13 000 on 2026-12-01


def plan_requests(layers: pd.DataFrame, pad: float = 0.5, max_items: int = MAX_ITEMS) -> list[dict]:
    """Requests per (month, cluster), split into runs of consecutive days so that each stays under
    ``max_items`` fields: days, hours and area (N, W, S, E) that cover their layers."""
    d = layers[INPUT_COLUMNS].copy()
    d["hour"] = era5_hour(d["time"]).to_numpy()
    d["glat"], d["glon"] = era5_cell(d["lat"], d["lon"])
    out = []
    per_day = len(LEVELS) * len(VARIABLES_PL)
    for (ym, cl), g0 in d.groupby([d["hour"].dt.strftime("%Y-%m"),
                                   np.where(d["lat"] < CLUSTERS["south"][1], "south", "north")]):
        days = sorted(g0["hour"].dt.day.unique())
        chunks, cur = [], []
        for dd in days:
            trial = cur + [dd]
            nh = g0.loc[g0["hour"].dt.day.isin(trial), "hour"].dt.hour.nunique()
            if cur and len(trial) * nh * per_day > max_items:
                chunks.append(cur)
                cur = [dd]
            else:
                cur = trial
        chunks.append(cur)
        for k, ch in enumerate(chunks):
            g = g0.loc[g0["hour"].dt.day.isin(ch)]
            out.append(_req(g, ym, cl if len(chunks) == 1 and k == 0 else f"{cl}{k}", pad))
    return out


def _req(g: pd.DataFrame, ym: str, cl: str, pad: float) -> dict:
    return {
            "key": f"{ym}_{cl}",
            "year": ym[:4],
            "month": ym[5:],
            "day": sorted({f"{x:02d}" for x in g["hour"].dt.day}),
            "time": sorted({f"{x:02d}:00" for x in g["hour"].dt.hour}),
            "area": [float(np.ceil((g["glat"].max() + pad) * 4) / 4), float(np.floor((g["glon"].min() - pad) * 4) / 4),
                     float(np.floor((g["glat"].min() - pad) * 4) / 4), float(np.ceil((g["glon"].max() + pad) * 4) / 4)],
            "layer_ids": g["layer_id"].tolist(),
        }


def request_body(r: dict, single: bool = False) -> dict:
    body = {
        "product_type": ["reanalysis"],
        "year": [r["year"]],
        "month": [r["month"]],
        "day": r["day"],
        "time": r["time"],
        "area": r["area"],
        "data_format": "netcdf",
        "download_format": "unarchived",
    }
    if single:
        body["variable"] = ["surface_pressure"]
    else:
        body["variable"] = list(VARIABLES_PL)
        body["pressure_level"] = [str(x) for x in LEVELS]
    return body


def _read_nc(path: Path, names) -> dict:
    import h5py

    with h5py.File(path, "r") as f:
        tname = "valid_time" if "valid_time" in f else "time"
        out = {
            "time": pd.to_datetime(np.asarray(f[tname][()], "int64"), unit="s", utc=True),
            "lat": np.round(np.asarray(f["latitude"][()], float), 4),
            "lon": np.round(((np.asarray(f["longitude"][()], float) + 180) % 360) - 180, 4),
        }
        if "pressure_level" in f:
            out["lev"] = np.asarray(f["pressure_level"][()], float)
        out["expver"] = (
            [x.decode() if isinstance(x, bytes) else str(x) for x in np.asarray(f["expver"][()]).ravel()]
            if "expver" in f else []
        )
        for n in names:
            ds = f[n]
            a = np.asarray(ds[()], float)
            sf, off = ds.attrs.get("scale_factor"), ds.attrs.get("add_offset")
            if sf is not None:
                a = a * float(np.atleast_1d(sf)[0]) + (float(np.atleast_1d(off)[0]) if off is not None else 0.0)
            fv = ds.attrs.get("_FillValue")
            if fv is not None:
                a[np.isclose(a, float(np.atleast_1d(fv)[0]))] = np.nan
            out[n] = a
    return out


def check_final(expver: list[str]) -> None:
    """Final ERA5 only: every value must be expver 0001; an empty or missing list is rejected too."""
    if not expver:
        raise ValueError("ERA5 expver missing: final data (0001) cannot be confirmed")
    bad = [e for e in expver if str(e).strip().lstrip("0") not in ("1",)]
    if bad:
        raise ValueError(f"preliminary or unknown ERA5 expver values: {sorted(set(bad))}")


def rows_sha256(rows: pd.DataFrame) -> str:
    """Hash of the reduced rows of one request (sorted by layer), binding the rows to their request."""
    r = rows.sort_values("layer_id").reset_index(drop=True)
    cols = {}
    for c in sorted(r.columns):  # canonical text, independent of dtype changes in parquet or concatenation
        v = r[c]
        if pd.api.types.is_datetime64_any_dtype(v):
            cols[c] = pd.to_datetime(v, utc=True).dt.strftime("%Y-%m-%dT%H:%M:%S").fillna("NaT")
        elif pd.api.types.is_bool_dtype(v) or pd.api.types.is_numeric_dtype(v):
            cols[c] = v.astype("float64").map(lambda x: "nan" if x != x else f"{x:.9g}")
        else:
            cols[c] = v.astype(str)
    return hashlib.sha256(pd.DataFrame(cols).to_csv(index=False).encode()).hexdigest()


def entry_complete(e: dict | None) -> bool:
    """A manifest entry counts only with the expver of both datasets checked and its rows hashed."""
    return bool(e) and bool(e.get("expver_pl")) and bool(e.get("expver_sl")) and bool(e.get("rows_sha256"))


def store_request(r: dict, nc_pl: Path, nc_sl: Path, secs: float, layers: pd.DataFrame, outdir: Path, log=print,
                  lock=None) -> None:
    """Check both files (expver of the pressure levels and of the surface, separately), reduce, and write the
    rows (replacing any earlier rows of the same request) and the manifest entry."""
    import contextlib

    pl = _read_nc(nc_pl, ("t", "q", "clwc", "ciwc"))
    sl = _read_nc(nc_sl, ("sp",))
    check_final(pl["expver"])
    check_final(sl["expver"])
    sub = layers.loc[layers["layer_id"].isin(r["layer_ids"])]
    rows = reduce_points(pl, sl, sub).assign(request=r["key"])
    entry = {
        "n_layers": len(sub),
        "n_rows": len(rows),
        "found": int(rows["era5_found"].sum()),
        "rows_sha256": rows_sha256(rows),
        "bytes_pl": nc_pl.stat().st_size,
        "bytes_sl": nc_sl.stat().st_size,
        "sha256_pl": hashlib.sha256(nc_pl.read_bytes()).hexdigest(),
        "sha256_sl": hashlib.sha256(nc_sl.read_bytes()).hexdigest(),
        "expver_pl": sorted(set(pl["expver"])),
        "expver_sl": sorted(set(sl["expver"])),
        "downloaded": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
        "seconds": round(secs),
        "area": r["area"],
        "n_days": len(r["day"]),
        "n_hours": len(r["time"]),
    }
    out, man = outdir / "era5_layers.parquet", outdir / "era5_manifest.json"
    with lock if lock is not None else contextlib.nullcontext():
        done = pd.read_parquet(out) if out.is_file() else pd.DataFrame(columns=["request"])
        manifest = json.loads(man.read_text()) if man.is_file() else {"requests": {}}
        done = done.loc[done["request"] != r["key"]]
        manifest["requests"][r["key"]] = entry
        pd.concat([done, rows], ignore_index=True).to_parquet(out, index=False)
        man.write_text(json.dumps(manifest, indent=1))
    nc_pl.unlink()
    nc_sl.unlink()
    log(f"ERA5 {r['key']}: {len(sub)} layers, {round(secs)} s")


def reduce_points(pl: dict, sl: dict, layers: pd.DataFrame) -> pd.DataFrame:
    """One row per layer: T, q, RHw, clwc, ciwc at ``p_case`` and the scores of reference A."""
    d = layers[INPUT_COLUMNS].reset_index(drop=True).copy()
    d["era5_time"] = era5_hour(d["time"]).to_numpy()
    d["era5_lat"], d["era5_lon"] = era5_cell(d["lat"], d["lon"])
    it = pd.Index(pl["time"]).get_indexer(pd.DatetimeIndex(d["era5_time"]))
    ia = pd.Index(pl["lat"]).get_indexer(d["era5_lat"])
    io = pd.Index(pl["lon"]).get_indexer(d["era5_lon"])
    jt = pd.Index(sl["time"]).get_indexer(pd.DatetimeIndex(d["era5_time"]))
    ja = pd.Index(sl["lat"]).get_indexer(d["era5_lat"])
    jo = pd.Index(sl["lon"]).get_indexer(d["era5_lon"])
    ok = (it >= 0) & (ia >= 0) & (io >= 0) & (jt >= 0) & (ja >= 0) & (jo >= 0)
    n, nl = len(d), len(pl["lev"])
    prof = {k: np.full((n, nl), np.nan) for k in ("t", "q", "clwc", "ciwc")}
    for k in prof:
        prof[k][ok] = pl[k][it[ok], :, ia[ok], io[ok]]
    sp = np.full(n, np.nan)
    sp[ok] = sl["sp"][jt[ok], ja[ok], jo[ok]]
    lev_pa = pl["lev"] * 100.0
    below = lev_pa[None, :] > sp[:, None]
    for k in prof:
        prof[k][below] = np.nan
    pt = d["p_case"].to_numpy(float) * 100.0
    tk = thermo.interp_log_pressure(prof["t"], lev_pa, pt)
    rhw_lev = rhw_from_q(prof["t"], prof["q"], lev_pa[None, :])
    rhw = thermo.interp_log_pressure(rhw_lev, lev_pa, pt)
    clwc = thermo.interp_log_pressure(prof["clwc"], lev_pa, pt)
    ciwc = thermo.interp_log_pressure(prof["ciwc"], lev_pa, pt)
    tc = tk - 273.15
    d["era5_found"] = ok
    d["era5_sp_hpa"] = sp / 100.0
    d["era5_t_c"] = tc
    d["era5_rhw"] = rhw
    d["era5_clwc"] = clwc
    d["era5_ciwc"] = ciwc
    with np.errstate(invalid="ignore"):
        d["A_H"] = rhw
        d["A_W"] = np.where(np.isfinite(tc) & np.isfinite(rhw),
                            ((tc > T_WIN[0]) & (tc < T_WIN[1]) & (rhw >= W_RHW)).astype(float), np.nan)
        d["A_P"] = I.fip_potential(tc, rhw)
        d["A_CLW"] = np.where(np.isfinite(tc) & np.isfinite(clwc), np.where(tc < 0, clwc, 0.0), np.nan)
    d["era5_lag_min"] = (pd.to_datetime(d["time"], utc=True) - pd.to_datetime(d["era5_time"], utc=True)).dt.total_seconds() / 60
    return d.drop(columns=["lat", "lon", "time", "p_case"])


def run(layers: pd.DataFrame, outdir: Path, log=print, max_requests: int | None = None) -> pd.DataFrame:
    """Download, reduce and delete, request by request (serial).  Resumable: finished keys are skipped."""
    import cdsapi

    outdir.mkdir(parents=True, exist_ok=True)
    out = outdir / "era5_layers.parquet"
    man = outdir / "era5_manifest.json"
    done = pd.read_parquet(out) if out.is_file() else pd.DataFrame()
    manifest = json.loads(man.read_text()) if man.is_file() else {"requests": {}}
    client = cdsapi.Client(quiet=True, progress=False)
    reqs = plan_requests(layers)
    k = 0
    for r in reqs:
        if entry_complete(manifest["requests"].get(r["key"])):
            continue
        if max_requests is not None and k >= max_requests:
            break
        k += 1
        t0 = _time.time()
        nc_pl, nc_sl = outdir / f"{r['key']}_pl.nc", outdir / f"{r['key']}_sl.nc"
        try:
            client.retrieve(DATASET_PL, request_body(r), str(nc_pl))
            client.retrieve(DATASET_SL, request_body(r, single=True), str(nc_sl))
        except Exception as exc:  # noqa: BLE001  (CDS refusal or network: logged, the next request goes on)
            log(f"ERA5 {r['key']} failed: {type(exc).__name__}: {str(exc)[:200]}")
            continue
        store_request(r, nc_pl, nc_sl, _time.time() - t0, layers, outdir, log=log)
        done = pd.read_parquet(out)
        manifest = json.loads(man.read_text())
    return done
