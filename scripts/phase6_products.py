"""Phase 6 products and the adsb.lol illustration (no radiosonde labels are used here).

* ``run(cases, ...)``: fits the delivered level and L1 on everything before 2023 (development data,
  frozen hyper-parameters), applies them to the ``contrail_box`` summaries (Iberian box) and to the route
  cells at lead 36 h (valid 12 UTC) of the test inits, and picks three illustration days **by a rule on the
  forecasts only**: maximum, median and minimum area with P(ISSR) >= 0.5 at 250 hPa (FL340), among the
  2023-2024 valid times (their adsb.lol archives fit the 3 GB budget). Writes
  ``results/phase6/maps_cases.csv``, ``route_cases.csv`` and ``case_days.csv``.
* ``adsb(...)``: downloads those three days from adsb.lol one at a time (parts deleted right after
  filtering; only the filtered points stay under DATA_DIR/adsb) and counts cruise points over forecast ISSR:
  **modelled exposure, not observed contrails**.
"""

from __future__ import annotations

import json
import logging

import numpy as np
import pandas as pd
import phase6_contrails as S
import pyarrow.parquet as pq

from awr import contrails as C
from awr.config import DATA_DIR
from awr.physics.thermo import flight_level_to_pressure

ADSB_LAST = pd.Timestamp("2025-01-01", tz="UTC")
BOX = (35.0, 44.5, -10.0, 4.5)  # lat_min, lat_max, lon_min, lon_max (the extraction box)
log = logging.getLogger("phase6.products")


def _box_rows(lead: int = 36, start=C.TEST_START) -> pd.DataFrame:
    cols = [
        "init_time",
        "lead_h",
        "valid_time",
        "ilat",
        "ilon",
        "grid_lat",
        "grid_lon",
        "level_hpa",
        "rhi_mean",
        "rhi_sd",
        "rhi_q10",
        "rhi_q25",
        "rhi_q50",
        "rhi_q75",
        "rhi_q90",
        "f_rhi_ge100",
        "t_mean",
    ]
    parts = []
    for f in sorted((S.JOB / "contrail_box").glob("*.parquet")):
        if pd.Timestamp(f.stem + "-01", tz="UTC") < start.replace(day=1):
            continue
        d = pq.read_table(f, columns=cols, filters=[("lead_h", "=", lead)]).to_pandas()
        parts.append(d)
    return pd.concat(parts, ignore_index=True)


def fit_product_models(cases: pd.DataFrame, frozen: dict) -> dict:
    """L1 and the delivered level fitted on all years before 2023 with the development hyper-parameters."""
    hp = frozen["dev_hyperparameters"]
    fit_mask = (cases["year"] < C.TEST_START.year).to_numpy()
    models = {}
    for lv in dict.fromkeys(["L1", frozen["delivered_level"]]):
        parts = ["L1", "L2", "L3"] if lv == "L4" else [lv]
        for p in parts:
            if p in models:
                continue
            params = dict(hp[p])
            if p == "L3":
                params["epochs"] = (
                    [int(e) for e in params["epochs"]]
                    if isinstance(params["epochs"], list)
                    else json.loads(str(params["epochs"]))
                )
            tr = S.train_rows(cases, fit_mask, params["pooling"])
            models[p] = (S.fit_level(p, params, tr, "ISSR")[0], params)
    return models


def predict_product(models: dict, level: str, df: pd.DataFrame) -> np.ndarray:
    if level == "L4":
        return np.mean([S.predict_level(p, *models[p], df) for p in ("L1", "L2", "L3")], axis=0)
    m, params = models[level]
    return S.predict_level(level, m, params, df)


def run(cases: pd.DataFrame, summ: pd.DataFrame) -> pd.DataFrame:
    frozen = json.loads(S.FROZEN.read_text())
    deliv = frozen["delivered_level"]
    models = fit_product_models(cases, frozen)
    box = C.model_frame(_box_rows())
    box["p_deliv"] = predict_product(models, deliv, box)
    box["p_L1"] = predict_product(models, "L1", box)
    a250 = (
        box[box["level_hpa"] == 250]
        .groupby("valid_time")
        .agg(area=("p_deliv", lambda x: float((x >= 0.5).mean())), n=("p_deliv", "size"))
    )
    a250 = a250[a250["n"] >= 0.9 * a250["n"].max()]
    # candidates: test valid times of 2023-2024 only, whose adsb.lol archives fit the 3 GB budget
    # (2.1 GB or less; 2025-2026 days are about 3.2 GB). A rule on dates, fixed before looking.
    a250 = a250[a250.index < ADSB_LAST].sort_values("area")
    pick = {"max": a250.index[-1], "median": a250.index[len(a250) // 2], "min": a250.index[0]}
    days = pd.DataFrame(
        [{"rule": k, "valid_time": v, "area_p_ge_0.5_250hPa": a250.loc[v, "area"]} for k, v in pick.items()]
    )
    days.to_csv(S.OUT / "case_days.csv", index=False)
    sel = box[box["valid_time"].isin(list(pick.values()))]
    sel[
        ["valid_time", "level_hpa", "grid_lat", "grid_lon", "p_deliv", "p_L1", "rhi_mean", "f_rhi_ge100"]
    ].to_csv(S.OUT / "maps_cases.csv", index=False)
    # route cross-sections at the same valid times (member summaries at the route cells)
    pts = pd.read_csv(S.JOB / "points.csv")
    rt = pts[pts["kind"] == "route"].copy()
    rt["route"] = rt["point_id"].str.split("#").str[0]
    rt["k"] = rt["point_id"].str.split("#").str[1].astype(int)
    s = summ.copy()
    s[["ilat", "ilon"]] = s[["ilat", "ilon"]].astype(int)
    s = s[(s["lead_h"] == 36) & pd.to_datetime(s["valid_time"], utc=True).isin(list(pick.values()))]
    mf = C.model_frame(s.merge(rt[["ilat", "ilon"]].drop_duplicates(), on=["ilat", "ilon"]))
    mf["p_deliv"] = predict_product(models, deliv, mf)
    mf["p_L1"] = predict_product(models, "L1", mf)
    rr = rt.merge(
        mf[["valid_time", "ilat", "ilon", "level_hpa", "p_deliv", "p_L1", "f_rhi_ge100"]], on=["ilat", "ilon"]
    )
    rr[["route", "k", "lat", "lon", "valid_time", "level_hpa", "p_deliv", "p_L1", "f_rhi_ge100"]].sort_values(
        ["valid_time", "route", "k", "level_hpa"]
    ).to_csv(S.OUT / "route_cases.csv", index=False)
    log.info("case days: %s", days.to_dict("records"))
    return days


def adsb(days: pd.DataFrame | None = None) -> pd.DataFrame:
    """Fetch the three case days from adsb.lol and summarise cruise traffic over the forecast ISSR."""
    from awr.sources import adsb as A

    days = days if days is not None else pd.read_csv(S.OUT / "case_days.csv", parse_dates=["valid_time"])
    maps = pd.read_csv(S.OUT / "maps_cases.csv", parse_dates=["valid_time"])
    out, rows = DATA_DIR / "adsb", []
    for _, d in days.iterrows():
        vt = pd.Timestamp(d["valid_time"])
        f = out / f"{vt:%Y-%m-%d}_box_fl290.parquet"
        if f.is_file():
            pts = pd.read_parquet(f)
        else:
            try:
                pts = A.day_points(
                    vt.tz_localize(None).normalize(),
                    BOX,
                    out / "_tmp",
                    min_alt_ft=29000.0,
                    hours=(10.5, 13.5),
                )
            except (
                RuntimeError,
                FileNotFoundError,
            ) as exc:  # over the 3 GB budget, or no release: stays a hook
                log.warning("adsb.lol %s skipped: %s", f"{vt:%Y-%m-%d}", exc)
                rows.append(
                    {
                        "valid_time": vt,
                        "rule": d["rule"],
                        "level_hpa": np.nan,
                        "skipped": str(exc),
                        "label": "modelled exposure, not observed contrails",
                    }
                )
                continue
            A.save(pts, f)
        # nearest model level by ISA pressure of the barometric altitude, and the forecast cell
        p_hpa = flight_level_to_pressure(pts["alt_ft"].to_numpy(float) / 100.0) / 100.0
        lv = np.array(C.LEVELS)[np.argmin(np.abs(p_hpa[:, None] - np.array(C.LEVELS)[None, :]), axis=1)]
        pts = pts.assign(
            level_hpa=lv, grid_lat=np.round(pts["lat"] * 2) / 2, grid_lon=np.round(pts["lon"] * 2) / 2
        )
        m = maps[maps["valid_time"] == vt][["level_hpa", "grid_lat", "grid_lon", "p_deliv"]].copy()
        m["grid_lon"] = np.where(m["grid_lon"] > 180, m["grid_lon"] - 360, m["grid_lon"])
        j = pts.merge(m, on=["level_hpa", "grid_lat", "grid_lon"], how="left")
        for L in C.LEVELS:
            jl = j[j["level_hpa"] == L]
            rows.append(
                {
                    "valid_time": vt,
                    "rule": d["rule"],
                    "level_hpa": L,
                    "aircraft": jl["icao"].nunique(),
                    "points_1min": len(jl),
                    "points_p_ge_0.5": int((jl["p_deliv"] >= 0.5).sum()),
                    "share_p_ge_0.5": float((jl["p_deliv"] >= 0.5).mean()) if len(jl) else np.nan,
                    "label": "modelled exposure, not observed contrails",
                }
            )
    t = pd.DataFrame(rows)
    t.to_csv(S.OUT / "adsb_exposure.csv", index=False)
    return t
