"""Shared data loading for the verification pipelines (phase 1 onwards).

Extracted from ``scripts/phase1_crosswind.py`` so that phase 2 (post-processing) uses
EXACTLY the same cases, observation matching, raw member counts and reference
climatology as phase 1. The data cut-off ``end`` (exclusive UTC timestamp) is an explicit
argument everywhere; nothing here reads a global.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from awr import verify as V
from awr.config import DATA_DIR
from awr.crosswind import (
    EVENTS,
    GUST_EVENTS,
    events_from_quantities,
    in_config_window,
    member_quantities,
    metar_quantities,
    observed_series,
)

MODELS = ("ifs", "gefs", "aifs")
GUST_MODELS = ("ifs", "gefs")  # AIFS ENS has no gust field
BLOCKS = {"0-24": (0, 24), "24-48": (24, 48), "48-72": (48, 72)}  # (lo, hi] hours
VERIF_START = pd.Timestamp("2020-10-01", tz="UTC")
CLIM_YEARS = (2005, 2019)
WF_CLIM_YEARS = 5  # primary reference: the 5 calendar years before the run's year
MIN_EVENTS = 20  # fewer DISTINCT observed valid times with (or without) the event -> flagged n/r
BLOCK_DAYS = 7
N_BOOT = 1000
# Observed labels: primary events + the VRB-excluded sensitivity labels of the gust events.
OBS_EVENTS = list(EVENTS) + [f"{e}_novrb" for e in GUST_EVENTS]
MIN_BLOCKS = 30  # fewer bootstrap blocks (7-day blocks of run dates) -> no interval, n/r
# Forecast availability (hours after the 00 UTC nominal run time). Sources, read 2026-11-30:
# ECMWF dissemination schedule (IFS ENS 00 UTC steps 0-360 h and AIFS ENS: 06:40-07:40 UTC;
# open data released at the end of the real-time schedule) and NCEP SCN 20-74 (GEFSv12
# NOMADS/FTP arrival window 03-06 UTC for the 00 UTC cycle). The latest time is used.
LATENCY_H = {"ifs": 7 + 40 / 60, "aifs": 7 + 40 / 60, "gefs": 6.0}
MIN_LEAD_H = 9  # first 3-hourly lead after every system is in hand; leads 3 and 6 h are not scored
PERSIST_ANCHOR_H = 6  # persistence state = observed event at run day 06 UTC (in hand at 07:40)
DEFAULT_UNTIL = "2026-11-29"  # fixed data cut-off (last complete UTC day of the published run)
CHUNK = 3000


def end_from_until(until: str) -> pd.Timestamp:
    """Exclusive cut-off timestamp from an inclusive UTC date string."""
    return pd.Timestamp(until, tz="UTC") + pd.Timedelta(days=1)


def lead_block(lead_h) -> np.ndarray:
    lead_h = np.asarray(lead_h)
    out = np.full(lead_h.shape, "", dtype=object)
    for name, (lo, hi) in BLOCKS.items():
        out[(lead_h > lo) & (lead_h <= hi)] = name
    return out


# --------------------------------------------------------------------------- observations
def build_observations(site: str, end: pd.Timestamp):
    """Observed events at every 3-hourly time, the three reference climatologies and the
    per-report table.

    References: PRIMARY = walk-forward climatology (month x UTC hour from the 5 calendar
    years before the run's year, ``V.walk_forward_climatology``); secondary = fixed
    2005-2019 climatology (``clim_``) and the in-sample climatology of the verification
    period (``sclim_``, uses future data: a harder bar, not a forecast)."""
    metar = pd.read_parquet(DATA_DIR / "metar" / f"{site}.parquet")
    metar = metar[metar["valid"] < end]
    t0 = metar["valid"].min().ceil("D")
    t1 = metar["valid"].max().floor("3h")
    times = pd.date_range(t0, t1, freq="3h")
    obs = observed_series(metar, site, times)
    obs["month"] = obs["valid_time"].dt.month
    obs["hour"] = obs["valid_time"].dt.hour
    yr = obs["valid_time"].dt.year
    train = obs[(yr >= CLIM_YEARS[0]) & (yr <= CLIM_YEARS[1])]
    clim = train.groupby(["month", "hour"])[OBS_EVENTS].mean()
    clim_n = train.groupby(["month", "hour"])[OBS_EVENTS].count()
    obs = obs.merge(clim.add_prefix("clim_"), left_on=["month", "hour"], right_index=True, how="left")
    # In-sample climatology of the verification period itself (uses future data, so it is
    # NOT a forecast; it is a harder reference that removes any 2005-2019 vs 2020+ shift).
    sclim = obs[obs["valid_time"] >= VERIF_START].groupby(["month", "hour"])[OBS_EVENTS].mean()
    obs = obs.merge(sclim.add_prefix("sclim_"), left_on=["month", "hour"], right_index=True, how="left")
    reports = metar_quantities(metar, site)
    years = range(VERIF_START.year, end.year + 1)
    wf = V.walk_forward_climatology(obs["valid_time"], obs[OBS_EVENTS], years, WF_CLIM_YEARS)
    return obs, clim.join(clim_n.add_prefix("n_")), reports, wf


# --------------------------------------------------------------------------- ensembles
def month_files(model: str, site: str, end: pd.Timestamp) -> list[Path]:
    """Month files up to the cut-off month."""
    last = (end - pd.Timedelta(days=1)).strftime("%Y-%m")
    return sorted(f for f in (DATA_DIR / "ens" / model / site).glob("*.parquet") if f.stem <= last)


def load_members(model: str, site: str, end: pd.Timestamp, init: pd.Timestamp | None = None, max_lead: int = 72):
    """Members as 2D arrays (case x member). Cases: 0 < lead <= max_lead, init >= VERIF_START,
    valid < ``end`` (only ``init`` if given). Returns ``(cases, arrays)`` or None."""
    cols = ["init_time", "lead_h", "valid_time", "member", "u10", "v10"] + (["gust"] if model in GUST_MODELS else [])
    files = month_files(model, site, end)
    if init is not None:
        files = [f for f in files if f.stem == init.strftime("%Y-%m")]
    parts = []
    for f in files:
        d = pd.read_parquet(f, columns=cols)
        d = d[(d["lead_h"] > 0) & (d["lead_h"] <= max_lead) & (d["init_time"] >= VERIF_START)
              & (d["valid_time"] < end)]
        if init is not None:
            d = d[d["init_time"] == init]
        parts.append(d)
    if not parts:
        return None
    df = pd.concat(parts, ignore_index=True)
    if df.empty:
        return None
    codes, uniq = pd.factorize(pd.MultiIndex.from_arrays([df["init_time"], df["lead_h"]]), sort=True)
    cases = uniq.to_frame(index=False, name=["init_time", "lead_h"])
    vt = df.groupby(codes)["valid_time"].first()
    cases["valid_time"] = vt.reindex(np.arange(len(cases))).to_numpy()
    mem = df["member"].to_numpy(int)
    nmem = int(mem.max()) + 1
    arrs = {}
    for c in ("u10", "v10", "gust"):
        if c in df:
            a = np.full((len(cases), nmem), np.nan, dtype=np.float32)
            a[codes, mem] = df[c].to_numpy(np.float32)
            arrs[c] = a
    return cases, arrs


def case_counts(cases: pd.DataFrame, arrs: dict, site: str, sf=None, gf=None) -> pd.DataFrame:
    """Per-case member exceedance counts k_<event> and valid-member counts n_<event>."""
    nc = len(cases)
    sf = np.ones(nc) if sf is None else np.asarray(sf, float)
    gf = np.ones(nc) if gf is None else np.asarray(gf, float)
    mask_all = in_config_window(cases["valid_time"].to_numpy(), site)
    res = {f"{p}_{e}": np.full(nc, np.nan) for e in EVENTS for p in ("k", "n")}
    res["mean_speed"] = np.full(nc, np.nan)
    res["mean_gspd"] = np.full(nc, np.nan)
    gust = arrs.get("gust")
    for s in range(0, nc, CHUNK):
        sl = slice(s, min(s + CHUNK, nc))
        q = member_quantities(arrs["u10"][sl], arrs["v10"][sl], None if gust is None else gust[sl], site,
                              speed_factor=sf[sl, None], gust_factor=gf[sl, None])
        ev = events_from_quantities(q, site, cfg_mask=mask_all[sl, None])
        for e, a in ev.items():
            res[f"k_{e}"][sl] = np.nansum(a, axis=1)
            res[f"n_{e}"][sl] = np.isfinite(a).sum(axis=1)
        res["mean_speed"][sl] = np.nanmean(q["speed"], axis=1)
        if "gspd" in q:
            with np.errstate(all="ignore"):
                res["mean_gspd"][sl] = np.nanmean(q["gspd"], axis=1)
    return pd.DataFrame(res)


def event_time_counts(valid_time, o) -> tuple[int, int]:
    """Distinct observed valid times with and without the event (the reportability gate
    counts these, not run x lead rows, which repeat each observed time up to 3 times)."""
    vt = np.asarray(valid_time)
    o = np.asarray(o, float)
    return int(pd.unique(vt[o == 1]).size), int(pd.unique(vt[o == 0]).size)


def is_reportable(valid_time, o, min_events: int = MIN_EVENTS, n_blocks: int | None = None,
                  min_blocks: int = MIN_BLOCKS) -> bool:
    """Event gate on distinct observed times; with ``n_blocks`` also the bootstrap-block gate."""
    ev, nonev = event_time_counts(valid_time, o)
    ok = ev >= min_events and nonev >= min_events
    if n_blocks is not None:
        ok = ok and n_blocks >= min_blocks
    return bool(ok)


def effective_lead(lead_h, system: str):
    """Lead counted from the time the forecast is in hand (nominal lead - latency)."""
    lat = max(LATENCY_H[m] for m in MODELS) if system.startswith("pool") else LATENCY_H[system]
    return np.asarray(lead_h, float) - lat


def months_compact(months: list[str]) -> str:
    """'2020-10..2022-05, 2025-09' style ranges of consecutive months."""
    if not months:
        return "none"
    p = pd.PeriodIndex(sorted(months), freq="M")
    out, start, prev = [], p[0], p[0]
    for x in p[1:]:
        if x != prev + 1:
            out.append(f"{start}" if start == prev else f"{start}..{prev}")
            start = x
        prev = x
    out.append(f"{start}" if start == prev else f"{start}..{prev}")
    return ", ".join(out)


# --------------------------------------------------------------------------- input manifest
def input_files(end: pd.Timestamp, sites) -> list[Path]:
    files = [DATA_DIR / "metar" / f"{s}.parquet" for s in sites]
    for m in MODELS:
        for s in sites:
            files += month_files(m, s, end)
    return files


def build_manifest(until: str, end: pd.Timestamp, sites) -> dict:
    """Every input file with SHA-256, row count and min/max init/valid time."""
    import pyarrow.parquet as pq

    recs = []
    for f in input_files(end, sites):
        h = hashlib.sha256(f.read_bytes()).hexdigest()
        names = pq.read_schema(f).names
        tcols = [c for c in ("init_time", "valid_time", "valid") if c in names]
        t = pd.read_parquet(f, columns=tcols)
        rec = {"path": str(f.relative_to(DATA_DIR)), "sha256": h, "rows": pq.ParquetFile(f).metadata.num_rows}
        for c in tcols:
            rec[f"{c}_min"], rec[f"{c}_max"] = str(t[c].min()), str(t[c].max())
        recs.append(rec)
    return {"until": until, "data_dir": "AWR_DATA_DIR", "n_files": len(recs), "files": recs}


def check_manifest(path: Path, until: str, end: pd.Timestamp, sites) -> int:
    """0 if the inputs match the manifest at ``path``, 1 (with a diff printed) otherwise."""
    if not path.is_file():
        print(f"no manifest at {path}")
        return 1
    old = json.loads(path.read_text())
    if old.get("until") != until:
        print(f"cut-off differs: manifest {old.get('until')} vs requested {until}")
        return 1
    new = build_manifest(until, end, sites)
    a = {r["path"]: r for r in old["files"]}
    b = {r["path"]: r for r in new["files"]}
    diffs = [f"missing: {p}" for p in sorted(set(a) - set(b))] + [f"new: {p}" for p in sorted(set(b) - set(a))]
    diffs += [f"changed: {p}" for p in sorted(set(a) & set(b)) if a[p]["sha256"] != b[p]["sha256"]]
    for d in diffs:
        print(d)
    print("manifest OK" if not diffs else f"manifest DRIFT: {len(diffs)} file(s)")
    return 1 if diffs else 0
