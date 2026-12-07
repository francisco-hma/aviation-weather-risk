"""Phase 7 panel, T13: the ``upper`` file of the site, from the products of ``awr.panel.upper_display`` (plan 2.4, 3.1, 3.3).

``upper_display`` leaves ``<panel>/upper/YYYYMMDD/products.parquet`` (one row per layer: risk, level, lead, the 39 x 49 grid
flattened).  This module turns it into ``days/YYYYMMDD/upper`` (kind ``upper`` of ``awr.panel.schema``): the layers as base64
percentage grids, the mean wind of the five turbulence levels as signed grids in knots, and the en-route strip (plan 3.1,
answer P8 = A): per zone, risk and day of the pass, the share of the area where the product is at least 0.5 at the worst
level, with the traffic-light colour of ``awr.panel.palette.zone_class`` (green below 5 %, amber to 25 %, red from 25 %).

Decisions of this module (D, not requirements of the plan):

* the two zones are boxes of the display grid: Peninsula and Balearics 35.0-44.5 N, 10.0 W-4.5 E (the box the contrail model
  was trained on) and the Canary Islands 27.0-30.0 N, 19.0-13.0 W; the sea between them belongs to neither;
* the share is weighted by cos(latitude) and counts only cells with data; a layer with none gives no share;
* a day of the strip takes the leads 24 d to 24 d + 23 h (as the surface tiles); the worst case of its leads and levels is
  shown, verified or not (the strip does not hide a lead outside the verified range: the layer is hatched on the map);
* the wind is converted from m/s to knots and rounded to whole knots (the grid codec).

Refresh runs (phase 8, plan 8.4): for each valid hour the file serves the last complete run of the day.  The hours of the
file stay counted from 00 UTC; a layer of a refresh carries ``refresh`` (6, 12, 18) and is never ``verified``.

Nothing is read but the products file; nothing is written.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from awr.panel import palette
from awr.panel import schema as sch
from awr.prospective_common import iso, utc

MS_TO_KT = 1.0 / 0.514444
PRODUCT_RISKS = ("icing", "turbulence", "contrails")
SHARE_FROM = 0.5  # a cell "has the product" at a fraction of members (or P(ISSR)) of at least this (plan 3.1)
N_DAYS = 3
ZONE_BOXES = {  # (lat_min, lat_max, lon_min, lon_max)
    "iberia_baleares": (35.0, 44.5, -10.0, 4.5),
    "canarias": (27.0, 30.0, -19.0, -13.0),
}


class UpperSiteError(RuntimeError):
    """The products cannot be turned into the upper file of the site."""


def _grid(values, nlat: int, nlon: int) -> np.ndarray:
    a = np.asarray(values, dtype="float64")
    if a.size != nlat * nlon:
        raise UpperSiteError(f"a layer has {a.size} cells, the domain {nlat} x {nlon}")
    return a.reshape(nlat, nlon)


def zone_masks(domain: dict) -> dict[str, np.ndarray]:
    """Boolean (nlat, nlon) mask of each zone: row 0 is ``lat_max`` (north), column 0 is ``lon_min`` (west)."""
    lat = domain["lat_max"] - domain["step"] * np.arange(domain["nlat"])
    lon = domain["lon_min"] + domain["step"] * np.arange(domain["nlon"])
    la, lo = np.meshgrid(lat, lon, indexing="ij")
    return {z: (la >= b[0]) & (la <= b[1]) & (lo >= b[2]) & (lo <= b[3]) for z, b in ZONE_BOXES.items()}


def area_share(grid: np.ndarray, mask: np.ndarray, lat: np.ndarray) -> float | None:
    """Share of the area (cos-latitude weights) of the cells of ``mask`` with data whose value is >= 0.5; ``None`` without data."""
    w = np.cos(np.deg2rad(lat))[:, None] * np.ones((1, grid.shape[1]))
    ok = mask & np.isfinite(grid)
    tot = float(w[ok].sum())
    if tot <= 0:
        return None
    return round(float(w[ok & (grid >= SHARE_FROM)].sum()) / tot, 4)


def zone_rows(df: pd.DataFrame, domain: dict) -> dict:
    """``{zone: {risk: [row per day]}}`` of the en-route strip (schema ``upper.zones``)."""
    nlat, nlon = domain["nlat"], domain["nlon"]
    lat = domain["lat_max"] - domain["step"] * np.arange(nlat)
    masks = zone_masks(domain)
    out: dict = {}
    for zone, mask in masks.items():
        by_risk: dict = {}
        for risk in PRODUCT_RISKS:
            sub = df[df["risk"] == risk]
            rows = []
            for day in range(N_DAYS):
                best: tuple[float, int] | None = None
                for r in sub[sub["lead_h"] // 24 == day].itertuples(index=False):
                    share = area_share(_grid(r.values, nlat, nlon), mask, lat)
                    if share is not None and (best is None or (share, -int(r.level)) > (best[0], -best[1])):
                        best = (share, int(r.level))
                if best is None:
                    rows.append({"day": day, "area_share": None, "worst_level": None, "color": "grey"})
                else:
                    cls = palette.zone_class(best[0])
                    rows.append({"day": day, "area_share": best[0], "worst_level": best[1], "color": "grey" if cls == "none" else cls})
            by_risk[risk] = rows
        out[zone] = by_risk
    return out


def _merge(df: pd.DataFrame, meta: dict, init: pd.Timestamp, refreshes) -> pd.DataFrame:
    """One row per (risk, level, hour from 00 UTC), from the latest run that has it."""
    frames = [df.assign(refresh=0)]
    for rdf, rm in sorted(refreshes, key=lambda r: utc(r[1]["init_time"])):
        hour = (utc(rm["init_time"]) - init) / pd.Timedelta(hours=1)
        if hour not in sch.UPPER_REFRESH_CYCLES:
            raise UpperSiteError(f"the run {rm['init_time']} is not a refresh of {init:%Y-%m-%d}")
        for key in ("domain", "thresholds", "contrails_model"):
            if rm.get(key) != meta.get(key):
                raise UpperSiteError(f"the run {rm['init_time']} has another {key} than the 00 UTC run")
        frames.append(rdf.assign(lead_h=rdf["lead_h"].astype(int) + int(hour), verified=False, refresh=int(hour)))
    return pd.concat(frames, ignore_index=True).drop_duplicates(["risk", "level", "lead_h"], keep="last")


def _mark(row) -> dict:
    hour = int(getattr(row, "refresh", 0))
    return {"refresh": hour} if hour else {}


def build_upper(df: pd.DataFrame, meta: dict, pass_date, refreshes=()) -> dict:
    """The ``upper`` site file of ``pass_date`` from the products frame and its metadata (``upper_display.read_products``) of the
    00 UTC run, and of its completed ``refreshes`` (``upper_display.read_refreshes``)."""
    d = meta["domain"]
    nlat, nlon = d["nlat"], d["nlon"]
    init = utc(pass_date)
    if utc(meta["init_time"]) != init:
        raise UpperSiteError(f"the products are of the run {meta['init_time']}, not of {init:%Y-%m-%d}")
    if refreshes:
        df = _merge(df, meta, init, refreshes)
    order = {r: i for i, r in enumerate(PRODUCT_RISKS)}
    layers = []
    for r in df[df["risk"].isin(PRODUCT_RISKS)].itertuples(index=False):
        layers.append({"risk": r.risk, "level": int(r.level), "unit": r.unit, "lead_h": int(r.lead_h), "verified": bool(r.verified),
                       "grid": sch.encode_pct(_grid(r.values, nlat, nlon)), **_mark(r)})
    layers.sort(key=lambda x: (order[x["risk"]], x["level"], x["lead_h"]))
    marks = {(int(r.level), int(r.lead_h)): _mark(r) for r in df[df["risk"] == "wind_u"].itertuples(index=False)}
    wu = {(int(r.level), int(r.lead_h)): r.values for r in df[df["risk"] == "wind_u"].itertuples(index=False)}
    wv = {(int(r.level), int(r.lead_h)): r.values for r in df[df["risk"] == "wind_v"].itertuples(index=False)}
    if set(wu) != set(wv):
        raise UpperSiteError("the wind has u and v for different levels or leads")
    winds = [{"level": lv, "lead_h": lead, "u": sch.encode_signed(_grid(wu[lv, lead], nlat, nlon) * MS_TO_KT),
              "v": sch.encode_signed(_grid(wv[lv, lead], nlat, nlon) * MS_TO_KT), **marks[lv, lead]} for lv, lead in sorted(wu)]
    th = meta.get("thresholds") or {}
    out = {"schema": sch.SCHEMA_VERSION, "kind": "upper", "pass_date": init.strftime("%Y%m%d"), "init_time": iso(init),
           "domain": {k: d[k] for k in ("lat_min", "lat_max", "lon_min", "lon_max", "step", "nlat", "nlon")},
           "thresholds": {k: th[k] for k in ("icing", "turbulence") if k in th}, "layers": layers, "winds": winds,
           "zones": zone_rows(df, d)}
    cm = meta.get("contrails_model")
    if cm and cm.get("sha256"):
        out["contrails_model_sha256"] = cm["sha256"]
    return sch.validate("upper", out)


def risks_present(upper: dict) -> list[str]:
    """The upper-air risks the file has layers for (for ``meta.risks``)."""
    have = {ly["risk"] for ly in upper["layers"]}
    return [r for r in PRODUCT_RISKS if r in have]
