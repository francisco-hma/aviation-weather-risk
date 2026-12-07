"""Phase 8 references (plan 5.1): climatology C, hierarchical persistence P, P0, the maps D_B and D_A0, raw D.

Every table and map is built once per cut (2023-01-01, 2024-01-01 and 2025-01-01; plan 3.4) and only from
input rows that were complete and available before the cut:

* a 1-h label at window end ``valid`` enters when ``valid + LAT_METAR <= cut`` (its last report is then
  available) and its window starts inside the years of the reference;
* a persistence pair (state, label) enters when, besides, its ``t_cut`` is inside those years;
* a map row enters when, besides, the daily probability is out of sample: the model behind it was fitted with
  labels before its run (``fit_cut <= run``).

Years: wind uses the five calendar years before the cut, fog everything from 2012-01-01 (plan 5.1).  The maps
use B from 2022 (rolling origin) and A0 from its first causal row (plan 2.4).

Conventions fixed here (†):
* day of year without leap day: 29 February is counted as 28 February, so the year has 365 days and the
  +-15-day smoothing wraps around the end of the year;
* "día o noche" of P level 2: the sun above the horizon at the airport at HH:30 UTC on day 15 of the month of
  t0 (Cooper declination, no equation of time), so each level-1 cell has exactly one level-2 cell;
* the fog map uses windows ending in [00:00, 12:00] UTC of night N1 (the hours of the daily field), and has one
  intercept per UTC hour of the window end (0-11).

D absent is a condition of evaluation: it is never replaced by C or by anything else (plan 5.1, C13).
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit, logit

from awr.config import SITES
from awr.custody import PHASE7_AIRPORTS
from awr.nowcast.asof import DAILY_DELAY
from awr.nowcast.daily import DAILY_START, PROB_FLOOR
from awr.nowcast.labels import wind_event, wind_quantities, window_labels
from awr.nowcast.metar_text import Report, decode
from awr.nowcast.tramo import CUT_DELAY, utc

CUTS = tuple(pd.Timestamp(c, tz="UTC") for c in ("2023-01-01", "2024-01-01", "2025-01-01"))
EVENTS = ("wind", "v800", "v1500")
FOG_START = pd.Timestamp("2012-01-01", tz="UTC")
WIND_YEARS = 5
MIN_PAIRS = 30
SMOOTH_DAYS, SMOOTH_HOURS = 15, 1
LEADS = tuple(range(1, 7))
MAP_START = {"B": pd.Timestamp("2022-01-01", tz="UTC"), "A0": DAILY_START}
MAP_EVENT = {"wind": "wind", "fog": "v800"}
GRID_H = {"wind": np.arange(9, 73, 3, dtype=float), "fog": np.arange(24, 37, dtype=float)}  # hours after run
FOG_HOURS = tuple(range(12))
RECENT, LOOKBACK = pd.Timedelta(hours=2), pd.Timedelta(hours=6)  # as awr.nowcast.features
SEASONS = {12: "DEF", 1: "DEF", 2: "DEF", 3: "MAM", 4: "MAM", 5: "MAM",
           6: "JJA", 7: "JJA", 8: "JJA", 9: "SON", 10: "SON", 11: "SON"}
LEVEL_KEYS = {
    1: ["icao", "state", "lead", "month", "hour"],
    2: ["icao", "state", "lead", "season", "daylight"],
    3: ["icao", "state", "lead"],
    4: ["state", "lead"],
}


def check_cut(cut) -> pd.Timestamp:
    cut = utc(cut)
    if cut not in CUTS:
        raise ValueError(f"{cut}: phase 8 references exist only at the cuts {[str(c.date()) for c in CUTS]}")
    return cut


def window_start(event: str, cut) -> pd.Timestamp:
    """First instant of the years of C and P: five calendar years for wind, 2012-01-01 for fog."""
    if event not in EVENTS:
        raise ValueError(f"unknown event {event!r}")
    cut = utc(cut)
    return pd.Timestamp(f"{cut.year - WIND_YEARS}-01-01", tz="UTC") if event == "wind" else FOG_START


def noleap_doy(times) -> np.ndarray:
    """Day of year 1-365, with 29 February counted as 28 February."""
    t = pd.DatetimeIndex(times)
    doy = t.day_of_year.to_numpy()
    return doy - (t.is_leap_year & (doy >= 60)).astype(int)


# --------------------------------------------------------------------------- day or night
def airport_point(icao: str) -> tuple[float, float]:
    if icao in SITES:
        return SITES[icao]
    from awr.g0_audit import aip_arp

    return aip_arp(icao)


def daylight(icao: str, month, hour) -> np.ndarray:
    """1 if the sun is above the horizon at the airport at HH:30 UTC on day 15 of ``month``, else 0."""
    lat, lon = (np.deg2rad(v) for v in airport_point(icao))
    month, hour = np.asarray(month, int), np.asarray(hour, int)
    doy = noleap_doy(pd.to_datetime({"year": 2001, "month": month.ravel(), "day": 15})).reshape(month.shape)
    dec = np.deg2rad(23.44) * np.sin(2 * np.pi * (284 + doy) / 365.0)
    angle = np.deg2rad(15.0 * (hour + 0.5 - 12.0)) + lon
    elevation = np.sin(lat) * np.sin(dec) + np.cos(lat) * np.cos(dec) * np.cos(angle)
    return (elevation > 0).astype(int)


# --------------------------------------------------------------------------- labels and cases from METAR
def _indicators(site: str, decoded: pd.DataFrame) -> pd.DataFrame:
    from awr import crosswind_spain, fog

    out = pd.DataFrame({"valid": decoded["valid"]})
    out["wind"] = crosswind_spain.report_indicator(wind_event(site), wind_quantities(decoded))
    for event in ("v800", "v1500"):
        vis = decoded["vis_m"]
        out[event] = (vis < fog.V_THRESH[event]).where(vis.notna()).astype(float)
    return out.reset_index(drop=True)


def predictor_versions(site: str, reports: Iterable[Report]) -> list[Report]:
    """Archive rule of ``AsofReader.metar_at``: no COR, the first row of each observation."""
    chosen: dict[tuple, Report] = {}
    for report in reports:
        if report.station == site and not report.is_correction and report.observation not in chosen:
            chosen[report.observation] = report
    return sorted(chosen.values(), key=lambda report: report.key)


def states(site: str, reports: Iterable[Report], cutoffs, lat_metar: pd.Timedelta) -> pd.DataFrame:
    """State of each event at each ``t_cut``: event in either of the last two reports available at it (the
    ``wind_event_last_two`` of ``awr.nowcast.features``).  ``recent`` is False without a report in the 2 h
    before ``t_cut`` (no case, plan 3.1); the state is missing when neither report has the quantity."""
    versions = predictor_versions(site, reports)
    cut = pd.DatetimeIndex(pd.to_datetime(cutoffs, utc=True)).as_unit("ns")
    out = pd.DataFrame({"cutoff": cut})
    if not versions:
        out["recent"] = False
        for event in EVENTS:
            out[event] = np.nan
        return out
    ind = _indicators(site, decode(versions))
    obs = pd.DatetimeIndex(ind["valid"]).as_unit("ns")
    n = obs.searchsorted(cut - lat_metar, side="right")
    last, second = n - 1, n - 2
    obs_ns = obs.asi8
    recent = (last >= 0) & (obs_ns[np.maximum(last, 0)] >= (cut - RECENT).asi8)
    has_second = recent & (second >= 0) & (obs_ns[np.maximum(second, 0)] >= (cut - LOOKBACK).asi8)
    out["recent"] = recent
    for event in EVENTS:
        values = ind[event].to_numpy(float)
        a = np.where(recent, values[np.maximum(last, 0)], np.nan)
        b = np.where(has_second, values[np.maximum(second, 0)], np.nan)
        out[event] = np.fmax(a, b)
    return out


def site_frames(site: str, reports: Iterable[Report], start, stop, lat_metar: pd.Timedelta):
    """``(labels, cases)`` of one airport for t0 in [start, stop).

    ``labels``: icao, event, valid, label, for every window end at HH:20 / HH:50 (the input of C).
    ``cases``: icao, event, t0, cutoff, lead, valid, label, state, for the cases of plan 3.1 (label present and
    a usable report in the 2 h before ``t_cut``); state may be missing (then P is undefined, plan 5.1).
    """
    from awr.nowcast.labels import report_events

    reports = [report for report in reports if report.station == site]
    events = report_events(site, reports)
    start, stop = utc(start), utc(stop)
    t0 = pd.date_range(start.floor("h") + pd.Timedelta("20min"), stop, freq="30min", inclusive="left")
    t0 = t0[t0 >= start]
    if not len(t0):
        raise ValueError("no issue time in the period")
    valid_all = pd.date_range(t0[0] + pd.Timedelta(hours=1), t0[-1] + pd.Timedelta(hours=6), freq="30min")
    window = window_labels(site, events, valid_all)
    labels = pd.concat(
        [pd.DataFrame({"icao": site, "event": event, "valid": valid_all, "label": window[event].to_numpy()})
         for event in EVENTS], ignore_index=True,
    )
    labels = labels.loc[labels["label"].notna()].reset_index(drop=True)
    st = states(site, reports, t0 - CUT_DELAY, lat_metar)
    chunks = []
    for lead in LEADS:
        valid = t0 + pd.Timedelta(hours=lead)
        lab = window.reindex(valid)
        for event in EVENTS:
            chunks.append(pd.DataFrame({
                "icao": site, "event": event, "t0": t0, "cutoff": t0 - CUT_DELAY, "lead": lead, "valid": valid,
                "label": lab[event].to_numpy(), "state": st[event].to_numpy(), "recent": st["recent"].to_numpy(),
            }))
    cases = pd.concat(chunks, ignore_index=True)
    cases = cases.loc[cases["label"].notna() & cases["recent"].astype(bool)].drop(columns="recent")
    return labels, cases.reset_index(drop=True)


# --------------------------------------------------------------------------- selection before the cut
def select_labels(labels: pd.DataFrame, event: str, cut, lat_metar: pd.Timedelta) -> pd.DataFrame:
    """1-h labels of ``event`` complete and available at ``cut``, with their window inside the years of C."""
    cut = check_cut(cut)
    valid = labels["valid"]
    keep = (labels["event"].eq(event) & labels["label"].notna() & (valid - pd.Timedelta(hours=1) >= window_start(event, cut))
            & (valid + lat_metar <= cut))
    return labels.loc[keep]


def select_cases(cases: pd.DataFrame, event: str, cut, lat_metar: pd.Timedelta) -> pd.DataFrame:
    """Persistence pairs of ``event``: state and label present, ``t_cut`` in the years, label available."""
    cut = check_cut(cut)
    keep = (cases["event"].eq(event) & cases["label"].notna() & cases["state"].notna()
            & (cases["cutoff"] >= window_start(event, cut)) & (cases["valid"] + lat_metar <= cut))
    return cases.loc[keep]


def _span(times: pd.Series) -> dict:
    if not len(times):
        return {"rows": 0, "first": None, "last": None}
    return {"rows": int(len(times)), "first": times.min().isoformat(), "last": times.max().isoformat()}


# --------------------------------------------------------------------------- C
def climatology_table(labels: pd.DataFrame, cut, lat_metar: pd.Timedelta, events=EVENTS) -> tuple[pd.DataFrame, dict]:
    """C by airport x event x day of year x UTC hour of the window end, smoothed over +-15 days and +-1 h."""
    rows, meta = [], {}
    kernel_days = np.arange(-SMOOTH_DAYS, SMOOTH_DAYS + 1)
    kernel_hours = np.arange(-SMOOTH_HOURS, SMOOTH_HOURS + 1)
    for event in events:
        used = select_labels(labels, event, cut, lat_metar).drop_duplicates(["icao", "valid"])
        if used.groupby(["icao", "valid"])["label"].nunique().gt(1).any():
            raise ValueError("one window end with two labels")
        meta[event] = {**_span(used["valid"]), "window_start": window_start(event, cut).isoformat()}
        for icao, group in used.groupby("icao", sort=True):
            k = np.zeros((365, 24))
            n = np.zeros((365, 24))
            doy = noleap_doy(group["valid"]) - 1
            hour = group["valid"].dt.hour.to_numpy()
            np.add.at(n, (doy, hour), 1.0)
            np.add.at(k, (doy, hour), group["label"].to_numpy(float))
            ks, ns = np.zeros_like(k), np.zeros_like(n)
            for d in kernel_days:
                for h in kernel_hours:
                    ks += np.roll(np.roll(k, d, axis=0), h, axis=1)
                    ns += np.roll(np.roll(n, d, axis=0), h, axis=1)
            with np.errstate(invalid="ignore", divide="ignore"):
                c = np.where(ns > 0, ks / ns, np.nan)
            grid = np.indices((365, 24)).reshape(2, -1)
            rows.append(pd.DataFrame({
                "event": event, "icao": icao, "doy": grid[0] + 1, "hour": grid[1],
                "k": ks.ravel(), "n": ns.ravel().astype(int), "c": c.ravel(),
            }))
    columns = ["event", "icao", "doy", "hour", "k", "n", "c"]
    table = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=columns)
    return table[columns], meta


def climatology_at(table: pd.DataFrame, frame: pd.DataFrame) -> np.ndarray:
    """C at the window end ``valid`` of each row of ``frame`` (icao, event, valid); NaN where C has no data."""
    keys = pd.DataFrame({
        "event": frame["event"].to_numpy(), "icao": frame["icao"].to_numpy(),
        "doy": noleap_doy(frame["valid"]), "hour": pd.DatetimeIndex(frame["valid"]).hour.to_numpy(),
    })
    found = keys.merge(table[["event", "icao", "doy", "hour", "c"]], how="left", on=["event", "icao", "doy", "hour"],
                       validate="many_to_one")
    return found["c"].to_numpy(float)


# --------------------------------------------------------------------------- P
def _calendar(frame: pd.DataFrame) -> pd.DataFrame:
    t0 = pd.DatetimeIndex(frame["t0"])
    out = frame.assign(month=t0.month, hour=t0.hour)
    out["season"] = out["month"].map(SEASONS)
    out["daylight"] = 0
    for icao, index in out.groupby("icao").groups.items():
        out.loc[index, "daylight"] = daylight(icao, out.loc[index, "month"], out.loc[index, "hour"])
    return out


def persistence_table(cases: pd.DataFrame, cut, lat_metar: pd.Timedelta, events=EVENTS,
                      airports=PHASE7_AIRPORTS) -> tuple[pd.DataFrame, dict]:
    """Every level-1 cell (airport x state x lead x month x UTC hour of t0) with the first level that has at
    least ``MIN_PAIRS`` pairs.  Level 5 has no value in the table: it is C at the window end of each case."""
    rows, meta = [], {}
    grid_index = pd.MultiIndex.from_product(
        [list(airports), [0, 1], list(LEADS), range(1, 13), range(24)], names=LEVEL_KEYS[1])
    for event in events:
        used = _calendar(select_cases(cases, event, cut, lat_metar).assign(state=lambda f: f["state"].astype(int)))
        meta[event] = {**_span(used["valid"]), "window_start": window_start(event, cut).isoformat(),
                       "cutoff_first": used["cutoff"].min().isoformat() if len(used) else None}
        grid = grid_index.to_frame(index=False)
        grid["season"] = grid["month"].map(SEASONS)
        grid["daylight"] = 0
        for icao in airports:
            mask = grid["icao"].eq(icao)
            grid.loc[mask, "daylight"] = daylight(icao, grid.loc[mask, "month"], grid.loc[mask, "hour"])
        grid["level"], grid["n"], grid["k"] = 5, 0, 0.0
        for level in (1, 2, 3, 4):
            keys = LEVEL_KEYS[level]
            counts = used.groupby(keys)["label"].agg(k="sum", n="count").reset_index()
            found = grid[keys].merge(counts, how="left", on=keys, validate="many_to_one")
            ok = grid["level"].eq(5).to_numpy() & (found["n"].fillna(0).to_numpy() >= MIN_PAIRS)
            grid.loc[ok, "level"] = level
            grid.loc[ok, "n"] = found.loc[ok, "n"].astype(int).to_numpy()
            grid.loc[ok, "k"] = found.loc[ok, "k"].to_numpy(float)
        grid["p"] = np.where(grid["level"] < 5, grid["k"] / grid["n"].where(grid["n"] > 0), np.nan)
        rows.append(grid.assign(event=event))
    columns = ["event", *LEVEL_KEYS[1], "season", "daylight", "level", "n", "k", "p"]
    return pd.concat(rows, ignore_index=True)[columns], meta


def persistence_at(ptable: pd.DataFrame, ctable: pd.DataFrame, cases: pd.DataFrame) -> pd.DataFrame:
    """``p`` and ``level`` of P for each case; C at its window end in level 5; NaN without state."""
    t0 = pd.DatetimeIndex(cases["t0"])
    keys = pd.DataFrame({
        "event": cases["event"].to_numpy(), "icao": cases["icao"].to_numpy(), "lead": cases["lead"].to_numpy(),
        "month": t0.month, "hour": t0.hour, "state": cases["state"].to_numpy(float),
    })
    has_state = keys["state"].isin((0.0, 1.0)).to_numpy()
    keys["state"] = keys["state"].where(has_state, -1).astype(int)
    found = keys.merge(ptable[["event", *LEVEL_KEYS[1], "level", "p"]], how="left",
                       on=["event", *LEVEL_KEYS[1]], validate="many_to_one")
    level = found["level"].to_numpy(float)
    p = found["p"].to_numpy(float)
    c = climatology_at(ctable, cases)
    p = np.where(level == 5, c, p)
    level = np.where(has_state, level, np.nan)
    return pd.DataFrame({"p": np.where(has_state, p, np.nan), "level": level}, index=cases.index)


def p0(cases: pd.DataFrame) -> np.ndarray:
    """P0: the label is the state (descriptive)."""
    return cases["state"].to_numpy(float)


def level_counts(ptable: pd.DataFrame) -> pd.DataFrame:
    """How many level-1 cells each level resolves, by event and state (published in G0)."""
    out = ptable.groupby(["event", "state", "level"]).size().rename("cells").reset_index()
    return out.sort_values(["event", "state", "level"]).reset_index(drop=True)


# --------------------------------------------------------------------------- D
def _daily_points(daily: pd.DataFrame, risk: str) -> pd.DataFrame:
    """One row per (icao, series, run, scheduled valid hour): wind as given, fog night N1 spread to 00-12 UTC."""
    data = daily.loc[daily["risk"].eq(risk)] if "risk" in daily else daily
    cols = ["icao", "series", "init_time", "valid_time", "p", "fit_cut", "source", "source_sha256"]
    data = data[cols].copy()
    if risk == "fog":
        data = data.loc[data["valid_time"].eq(data["init_time"] + pd.Timedelta(days=1))]
        data = data.loc[data.index.repeat(len(GRID_H["fog"]))].copy()
        data["valid_time"] = data["valid_time"] + pd.to_timedelta(np.tile(GRID_H["fog"] - 24, len(data) // len(GRID_H["fog"])), unit="h")
    if data.duplicated(["icao", "series", "init_time", "valid_time"]).any():
        raise ValueError("two daily probabilities for one airport, series, run and valid hour")
    return data


def daily_at_cases(cases: pd.DataFrame, daily: pd.DataFrame, risk: str, series: str) -> pd.DataFrame:
    """For each case: the run in force at ``t_cut`` (R + 8 h <= t_cut), the two scheduled hours of that run
    around ``valid``, and the logit of B or A0 interpolated between them after clipping (plan 2.4, 5.1).
    Absent (NaN ``x``) unless both hours exist with a probability in [0, 1]; a missing hour is never bridged."""
    points = _daily_points(daily.loc[daily["series"].eq(series)], risk)
    run = (pd.DatetimeIndex(cases["cutoff"]) - DAILY_DELAY).normalize()
    offset = (pd.DatetimeIndex(cases["valid"]) - run) / pd.Timedelta(hours=1)
    grid = GRID_H[risk]
    left = np.searchsorted(grid, offset, side="right") - 1
    right = np.searchsorted(grid, offset, side="left")
    inside = (left >= 0) & (right < len(grid))
    left_h = np.where(inside, grid[np.clip(left, 0, len(grid) - 1)], np.nan)
    right_h = np.where(inside, grid[np.clip(right, 0, len(grid) - 1)], np.nan)
    out = pd.DataFrame({"icao": cases["icao"].to_numpy(), "run": run}, index=cases.index)
    lookup = points.rename(columns={"init_time": "run"}).set_index(["icao", "run", "valid_time"])
    found = {}
    for side, hours in (("left", left_h), ("right", right_h)):
        keys = pd.MultiIndex.from_arrays(
            [out["icao"].to_numpy(), out["run"], out["run"] + pd.to_timedelta(np.nan_to_num(hours), unit="h")],
            names=["icao", "run", "valid_time"])
        rows = lookup.reindex(keys)
        p = rows["p"].to_numpy(float)
        p = np.where(inside & np.isfinite(p) & (p >= 0) & (p <= 1), p, np.nan)
        found[side] = (p, rows)
    p_left, p_right = found["left"][0], found["right"][0]
    lo, hi = (logit(np.clip(p, PROB_FLOOR, 1 - PROB_FLOOR)) for p in (p_left, p_right))
    span = right_h - left_h
    with np.errstate(invalid="ignore", divide="ignore"):
        weight = np.where(span > 0, (offset - left_h) / span, 0.0)
    x = lo + weight * (hi - lo)
    rows = found["left"][1]
    present = np.isfinite(x)
    out["series"] = series
    out["x"] = x
    for col in ("fit_cut", "source", "source_sha256"):
        out[col] = rows[col].to_numpy()
        out.loc[~present, col] = None
    return out


def map_rows(cases: pd.DataFrame, daily_x: pd.DataFrame, risk: str, series: str, cut,
             lat_metar: pd.Timedelta) -> pd.DataFrame:
    """Rows that may fit a map at ``cut``: event label of the risk, daily value present and out of sample
    (``fit_cut <= run``), window end available at the cut, from the first year of the series."""
    cut = check_cut(cut)
    frame = cases.join(daily_x[["run", "series", "x", "fit_cut", "source", "source_sha256"]])
    fit_cut = pd.to_datetime(frame["fit_cut"], utc=True)
    keep = (frame["event"].eq(MAP_EVENT[risk]) & frame["label"].notna() & np.isfinite(frame["x"])
            & (fit_cut <= frame["run"]) & (frame["cutoff"] >= MAP_START[series])
            & (frame["valid"] + lat_metar <= cut))
    if risk == "fog":
        keep &= pd.DatetimeIndex(frame["valid"]).hour.isin(FOG_HOURS)
    return frame.loc[keep]


def _design(frame: pd.DataFrame, risk: str, groups: list) -> np.ndarray:
    key = frame["icao"] if risk == "wind" else pd.DatetimeIndex(frame["valid"]).hour.to_series(index=frame.index)
    onehot = (key.to_numpy()[:, None] == np.asarray(groups, dtype=object)[None, :]).astype(float)
    return np.column_stack([onehot, frame["x"].to_numpy(float)])


def _logistic(X: np.ndarray, y: np.ndarray, max_iter: int = 200, tol: float = 1e-10) -> np.ndarray:
    """Unpenalised maximum likelihood by Newton steps with step halving; fails rather than diverge."""
    beta = np.zeros(X.shape[1])

    def loglik(b):
        eta = X @ b
        return float(np.sum(y * eta - np.logaddexp(0, eta)))

    current = loglik(beta)
    for _ in range(max_iter):
        p = expit(X @ beta)
        grad = X.T @ (y - p)
        hess = X.T @ (X * (p * (1 - p))[:, None])
        step = np.linalg.solve(hess, grad)
        t = 1.0
        while loglik(beta + t * step) < current - 1e-12 and t > 1e-10:
            t /= 2
        beta = beta + t * step
        current = loglik(beta)
        if np.max(np.abs(t * step)) < tol:
            if not np.all(np.isfinite(beta)):
                break
            return beta
    raise ValueError("the D map did not converge")


def fit_map(rows: pd.DataFrame, risk: str, series: str, cut) -> dict:
    """Wind: logit D = intercept of the airport (a + its own) + b logit(daily).  Fog: logit D = a_h + b logit(p_night)."""
    if not len(rows):
        raise ValueError(f"no out-of-sample rows for the {series} map of {risk}")
    groups = sorted(rows["icao"].unique()) if risk == "wind" else sorted(
        pd.DatetimeIndex(rows["valid"]).hour.unique().tolist())
    y = rows["label"].to_numpy(float)
    key = rows["icao"] if risk == "wind" else pd.Series(pd.DatetimeIndex(rows["valid"]).hour, index=rows.index)
    for group, values in pd.Series(y, index=rows.index).groupby(key):
        if values.nunique() < 2:
            raise ValueError(f"{series} map of {risk}: group {group} has only one outcome; its intercept diverges")
    beta = _logistic(_design(rows, risk, groups), y)
    return {
        "risk": risk, "event": MAP_EVENT[risk], "series": series, "cut": check_cut(cut).isoformat(),
        "intercept_by": "icao" if risk == "wind" else "hour_utc_of_window_end",
        "intercepts": {str(g): float(v) for g, v in zip(groups, beta[:-1])}, "b": float(beta[-1]),
        "rows": int(len(rows)), "events": int(y.sum()),
        "valid_first": rows["valid"].min().isoformat(), "valid_last": rows["valid"].max().isoformat(),
        "run_first": rows["run"].min().isoformat(), "run_last": rows["run"].max().isoformat(),
        "fit_cut_last": pd.to_datetime(rows["fit_cut"], utc=True).max().isoformat(),
        "sources": sorted({f"{s}@{h}" for s, h in zip(rows["source"], rows["source_sha256"])}),
    }


def apply_map(fitted: dict, cases: pd.DataFrame, daily_x: pd.DataFrame) -> np.ndarray:
    """D of each case; NaN (absent, never filled) without a daily value or outside the groups of the map."""
    risk = fitted["risk"]
    key = cases["icao"].astype(str) if risk == "wind" else pd.Series(
        pd.DatetimeIndex(cases["valid"]).hour, index=cases.index).astype(str)
    intercept = key.map(fitted["intercepts"]).to_numpy(float)
    ok = cases["event"].eq(fitted["event"]).to_numpy().copy()
    if risk == "fog":
        ok &= pd.DatetimeIndex(cases["valid"]).hour.isin(FOG_HOURS)
    eta = intercept + fitted["b"] * daily_x["x"].reindex(cases.index).to_numpy(float)
    return np.where(ok, expit(eta), np.nan)


def raw_d(daily_x: pd.DataFrame) -> np.ndarray:
    """Raw D (S5): the interpolated daily probability, without changing the event; NaN where absent."""
    return expit(daily_x["x"].to_numpy(float))


# --------------------------------------------------------------------------- one cut
@dataclass
class Refs:
    cut: pd.Timestamp
    climatology: pd.DataFrame
    persistence: pd.DataFrame
    levels: pd.DataFrame
    maps: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)


def build_refs(labels: pd.DataFrame, cases: pd.DataFrame, daily: pd.DataFrame | None, cut,
               lat_metar: pd.Timedelta, airports=PHASE7_AIRPORTS) -> Refs:
    """C, P and the four maps (D_B and D_A0 of wind and fog) of one cut.  A map without rows is left out."""
    cut = check_cut(cut)
    clim, c_meta = climatology_table(labels, cut, lat_metar)
    pers, p_meta = persistence_table(cases, cut, lat_metar, airports=airports)
    maps, m_meta = {}, {}
    if daily is not None:
        for risk in ("wind", "fog"):
            event_cases = cases.loc[cases["event"].eq(MAP_EVENT[risk])]
            for series in ("B", "A0"):
                x = daily_at_cases(event_cases, daily.loc[daily["risk"].eq(risk)], risk, series)
                rows = map_rows(event_cases, x, risk, series, cut, lat_metar)
                if len(rows):
                    maps[f"D_{series}_{risk}"] = fit_map(rows, risk, series, cut)
                m_meta[f"D_{series}_{risk}"] = _span(rows["valid"])
    meta = {"cut": cut.isoformat(), "lat_metar_min": lat_metar / pd.Timedelta(minutes=1),
            "climatology": c_meta, "persistence": p_meta, "maps": m_meta}
    for part in (c_meta, p_meta, m_meta):
        for span in part.values():
            if span["last"] is not None and pd.Timestamp(span["last"]) >= cut:
                raise AssertionError("an input row at or after the cut reached a reference")
    return Refs(cut, clim, pers, level_counts(pers), maps, meta)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_refs(refs: Refs, out_dir: Path) -> dict:
    """Deterministic files of one cut and a manifest with their SHA-256."""
    folder = Path(out_dir) / f"cut_{refs.cut:%Y-%m-%d}"
    folder.mkdir(parents=True, exist_ok=True)
    files = {
        "climatology.csv": refs.climatology, "persistence.csv": refs.persistence, "p_levels.csv": refs.levels,
    }
    for name, frame in files.items():
        frame.to_csv(folder / name, index=False, float_format="%.12g", lineterminator="\n")
    (folder / "maps.json").write_text(json.dumps(refs.maps, indent=2, sort_keys=True) + "\n")
    names = [*files, "maps.json"]
    manifest = {**refs.meta, "files": {name: _sha256(folder / name) for name in names}}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest
