"""Phase 8 references (protocol section 7): climatology C, hierarchical persistence P, P0, D_B, D_A0 and raw D.

Every table and map is built once per cut (2023-01-01, 2024-01-01 and 2025-01-01) and only from rows that belong
before the cut.  Membership of a label is decided by its window end t_k, without ``LAT_METAR`` (section 3.1);
the latency rules only the inputs, here the state of P.

* C: the 1 h labels with window_start <= t_k < cut, window_start the first instant of the years (wind: the five calendar
  years before the cut; fog: from 2012-01-01).
* P: the pairs (state, label) with ``t_cut`` inside those years and t_k < cut.  The back-off is resolved per case:
  level 1 if the case's own level-1 cell has >= 30 pairs, else its own level-2 cell, and so on; level 5 is C at t_k.
* Maps: cases with t_k before the cut whose daily value is out of sample at both ends of its bracket
  (``fit_cut <= run``, the run in force at ``t_cut``); an end may be valid after the cut, since it comes from that
  causal run.  B from 2022, A0 from its first causal row; LEZL never enters a fog fit.  Firth's penalised logistic
  regression with the rank check and stopping rules of section 7 in every map (E8-3).

Calendar (E8-3): every field in UTC.  P level 1: month and hour of t0; level 2: season of the month of t0 and
day/night at t0 (``awr.nowcast.solar``); C: day of year (365-day calendar) and hour of t_k.
D absent is a condition of evaluation: it is never replaced by C or by anything else.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal, getcontext, localcontext
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit, logit

from awr.custody import PHASE7_AIRPORTS
from awr.nowcast.asof import DAILY_DELAY
from awr.nowcast.daily import DAILY_START, PROB_FLOOR
from awr.nowcast.labels import wind_event, wind_quantities, window_labels
from awr.nowcast.metar_text import Report, decode
from awr.nowcast.solar import airport_point, is_night, noleap_doy  # noqa: F401  (re-exported)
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
FOG_FIT_EXCLUDED = ("LEZL",)  # descriptive only: never in a fog fit, the map is applied to it descriptively
GRID_H = {"wind": np.arange(9, 73, 3, dtype=float), "fog": np.arange(24, 37, dtype=float)}  # hours after the run
FOG_NIGHTS_H = (24, 48)  # N1 and N2 of a fog run; only N1 is used
FOG_HOURS = tuple(range(12))
RECENT = pd.Timedelta(hours=2)
SEASONS = {12: "DJF", 1: "DJF", 2: "DJF", 3: "MAM", 4: "MAM", 5: "MAM",
           6: "JJA", 7: "JJA", 8: "JJA", 9: "SON", 10: "SON", 11: "SON"}
LEVEL_KEYS = {
    1: ["icao", "state", "lead", "month", "hour"],
    2: ["icao", "state", "lead", "season", "night"],
    3: ["icao", "state", "lead"],
    4: ["state", "lead"],
}
ALL_KEYS = ["icao", "state", "lead", "month", "hour", "season", "night"]
CODE_FILES = ("refs.py", "solar.py", "labels.py", "metar_text.py", "asof.py", "daily.py")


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


def valid_of(cases: pd.DataFrame) -> pd.Series:
    """t_k of each case (a column, or t0 + lead when the compact frame leaves it out)."""
    if "valid" in cases:
        return cases["valid"]
    return cases["t0"] + pd.to_timedelta(cases["lead"].astype("int64"), unit="h")


def cutoff_of(cases: pd.DataFrame) -> pd.Series:
    return cases["cutoff"] if "cutoff" in cases else cases["t0"] - CUT_DELAY


def _text(values) -> np.ndarray:
    """Object array of the labels, without one new string per row (``astype(str)`` on a category makes them)."""
    return np.asarray(values, dtype=object)


def _categories(values, fixed) -> pd.CategoricalDtype:
    extra = sorted({str(v) for v in pd.unique(np.asarray(values, dtype=object))} - set(fixed))
    return pd.CategoricalDtype([*fixed, *extra])


def compact(cases: pd.DataFrame) -> pd.DataFrame:
    """The memory-light form of a case frame: categories (always the same ones, so blocks concatenate without
    leaving the categorical type), int8, and no derived times."""
    out = cases.drop(columns=[c for c in ("valid", "cutoff") if c in cases])
    return out.astype({"icao": _categories(out["icao"], PHASE7_AIRPORTS), "event": _categories(out["event"], EVENTS),
                       "lead": "int8", "label": "int8", "state": "int8"})


def compact_labels(labels: pd.DataFrame) -> pd.DataFrame:
    """Labels with the same fixed categories as :func:`compact`."""
    return labels.astype({"icao": _categories(labels["icao"], PHASE7_AIRPORTS),
                          "event": _categories(labels["event"], EVENTS)})


# --------------------------------------------------------------------------- labels and cases from METAR
def _indicators(site: str, decoded: pd.DataFrame) -> pd.DataFrame:
    from awr import crosswind_spain, fog

    out = pd.DataFrame({"valid": decoded["valid"]})
    indicator = crosswind_spain.report_indicator(wind_event(site), wind_quantities(decoded))
    # protocol 2.1: a usable wind report carries a decodable direction (or VRB) and speed
    decodable = (decoded["drct"].notna() | decoded["is_vrb"].astype(bool)) & decoded["sknt"].notna()
    out["wind"] = pd.Series(np.asarray(indicator, float), index=decoded.index).where(decodable.to_numpy())
    for event in ("v800", "v1500"):
        vis = decoded["vis_m"]
        out[event] = (vis < fog.V_THRESH[event]).where(vis.notna()).astype(float)
    return out.reset_index(drop=True)


def predictor_versions(site: str, reports: Iterable[Report]) -> list[Report]:
    """Protocol 2.5: no COR, and one report per (station, observation time), whatever its METAR/SPECI type: the last
    received live (by ``receiptTime``, then first capture), the last row in the archive (input order).  Chosen
    before any magnitude is looked at."""
    earliest = pd.Timestamp.min.tz_localize("UTC")
    candidates = [r for r in reports if r.station == site and not r.is_correction]
    ordered = sorted(enumerate(candidates), key=lambda item: (
        item[1].received_at or earliest, item[1].first_seen_at or earliest, item[0]))
    chosen: dict[pd.Timestamp, Report] = {}
    for _, report in ordered:
        chosen[report.observed_at] = report  # the later one replaces
    return [chosen[t] for t in sorted(chosen)]


def _state_columns(site: str, versions: list[Report], cut: pd.DatetimeIndex, lat_metar: pd.Timedelta) -> dict:
    ind = _indicators(site, decode(versions)) if versions else pd.DataFrame(
        {"valid": pd.DatetimeIndex([], tz="UTC"), **{e: [] for e in EVENTS}})
    obs_all = pd.DatetimeIndex(ind["valid"]).as_unit("ns")
    out = {}
    low = (cut - RECENT).asi8
    for event in EVENTS:
        values = ind[event].to_numpy(float)
        usable = np.isfinite(values)
        obs, values = obs_all[usable].asi8, values[usable]
        if not len(obs):
            out[f"{event}_usable"], out[event] = np.zeros(len(cut), bool), np.full(len(cut), np.nan)
            continue
        last = np.searchsorted(obs, (cut - lat_metar).asi8, side="right") - 1
        inside = lambda i: (i >= 0) & (obs[np.maximum(i, 0)] >= low)  # noqa: E731  closed [t_cut - 2 h, t_cut]
        recent, second = inside(last), inside(last - 1) & (last >= 1)
        a = np.where(recent, values[np.maximum(last, 0)], np.nan)
        b = np.where(recent & second, values[np.maximum(last - 1, 0)], np.nan)
        out[f"{event}_usable"], out[event] = recent, np.fmax(a, b)
    return out


def metar_state(site: str, reports: Iterable[Report], cutoffs, lat_metar: pd.Timedelta, *,
                live: bool = False) -> pd.DataFrame:
    """The state of protocol 2.1, the one function for P, P0, S10 and the state features of N*.

    Per ``t_cut`` and event (wind, v800, v1500): ``<event>_usable`` (a usable report of the hazard observed in
    [``t_cut`` - 2 h, ``t_cut``]) and the state (1 if either of the two most recent usable reports of that closed
    interval has the event; the only one when there is one; NaN without any).  A usable report: not a COR, one per
    observation time (:func:`predictor_versions`), available (observation + ``LAT_METAR`` <= ``t_cut``; live also
    ``receiptTime`` <= ``t_cut``) and carrying the magnitude (in wind a decodable direction or VRB, a speed and
    an indicator value; ``vis_m`` in fog).
    Reports observed before ``t_cut`` - 2 h never count.
    """
    cut = pd.DatetimeIndex(pd.to_datetime(cutoffs, utc=True)).as_unit("ns")
    reports = [r for r in reports if r.station == site]
    if not live:
        columns = _state_columns(site, predictor_versions(site, reports), cut, lat_metar)
        return pd.DataFrame({"cutoff": cut, **columns})
    rows = []
    for one in cut:  # live: the versions themselves depend on what had been received at each t_cut
        received = [r for r in reports if r.received_at is not None and r.received_at <= one]
        rows.append({k: v[0] for k, v in _state_columns(
            site, predictor_versions(site, received), pd.DatetimeIndex([one]), lat_metar).items()})
    return pd.DataFrame(rows).assign(cutoff=cut)[["cutoff", *(c for e in EVENTS for c in (f"{e}_usable", e))]]


states = metar_state  # former name


def site_frames(site: str, reports: Iterable[Report], start, stop, lat_metar: pd.Timedelta):
    """``(labels, cases, excluded)`` of one airport for t0 in [start, stop).

    ``labels``: icao, event, valid, label for every window end (the input of C, by t_k).
    ``cases``: icao, event, t0, lead, label, state of every case (candidate key with a label; protocol 2.1).
    ``excluded``: icao, event, lead, reason, n: keys left out (``sin_parte_utilizable``: no usable report of the
    hazard in the 2 h before ``t_cut``, so no state; ``sin_etiqueta``: candidate key without a label).
    """
    from awr import crosswind_spain
    from awr.nowcast.labels import report_events

    reports = [report for report in reports if report.station == site]
    events = report_events(site, reports)
    start, stop = utc(start), utc(stop)
    t0 = pd.date_range(start.floor("h") + pd.Timedelta("20min"), stop, freq="30min", inclusive="left")
    t0 = t0[t0 >= start]
    if not len(t0):
        raise ValueError("no issue time in the period")
    # Every window end from the first HH:20 / HH:50 at or after ``start`` (C takes t_k >= its start; protocol 3.1)
    valid_all = pd.date_range(t0[0], t0[-1] + pd.Timedelta(hours=6), freq="30min")
    window = window_labels(site, events, valid_all)
    labels = pd.concat(
        [pd.DataFrame({"icao": site, "event": event, "valid": valid_all, "label": window[event].to_numpy()})
         for event in EVENTS], ignore_index=True,
    )
    labels = labels.loc[labels["label"].notna()].reset_index(drop=True)
    st = metar_state(site, reports, t0 - CUT_DELAY, lat_metar)
    chunks, excluded = [], []
    for lead in LEADS:
        valid = t0 + pd.Timedelta(hours=lead)
        lab = window.reindex(valid)
        scheduled = crosswind_spain.in_local_window(valid.to_numpy(), wind_event(site))
        for event in EVENTS:
            label = lab[event].to_numpy()
            usable = st[f"{event}_usable"].to_numpy()
            keyed = scheduled if event == "wind" else np.ones(len(valid), bool)
            for reason, mask in (("sin_parte_utilizable", keyed & ~usable),
                                 ("sin_etiqueta", keyed & usable & np.isnan(label))):
                excluded.append({"icao": site, "event": event, "lead": lead, "reason": reason, "n": int(mask.sum())})
            keep = keyed & usable & np.isfinite(label)
            chunks.append(pd.DataFrame({
                "icao": site, "event": event, "t0": t0[keep], "lead": lead,
                "label": label[keep], "state": st[event].to_numpy()[keep],
            }))
    cases = pd.concat(chunks, ignore_index=True)
    if cases["state"].isna().any():
        raise AssertionError("a case without state")  # usable report => state, by construction
    return labels, cases, pd.DataFrame(excluded)


# --------------------------------------------------------------------------- selection before the cut
def select_labels(labels: pd.DataFrame, event: str, cut) -> pd.DataFrame:
    """1-h labels of ``event`` with window_start <= t_k < cut (membership by t_k; protocol 3.1)."""
    cut = check_cut(cut)
    valid = labels["valid"]
    keep = labels["event"].eq(event) & labels["label"].notna() & (valid >= window_start(event, cut)) & (valid < cut)
    return labels.loc[keep]


def select_cases(cases: pd.DataFrame, event: str, cut) -> pd.DataFrame:
    """Persistence pairs of ``event``: state and label present, ``t_cut`` in the years, t_k before the cut."""
    cut = check_cut(cut)
    sub = cases.loc[cases["event"].eq(event)]
    keep = sub["label"].notna() & sub["state"].notna() & (cutoff_of(sub) >= window_start(event, cut)) & (valid_of(sub) < cut)
    return sub.loc[keep]


def _span(times: pd.Series) -> dict:
    if not len(times):
        return {"rows": 0, "first": None, "last": None}
    return {"rows": int(len(times)), "first": times.min().isoformat(), "last": times.max().isoformat()}


# --------------------------------------------------------------------------- C
def climatology_table(labels: pd.DataFrame, cut, events=EVENTS) -> tuple[pd.DataFrame, dict]:
    """C by airport x event x day of year x UTC hour of t_k, smoothed over +-15 days and +-1 h (circular)."""
    rows, meta = [], {}
    for event in events:
        used = select_labels(labels, event, cut)
        if used.groupby(["icao", "valid"], observed=True)["label"].nunique().gt(1).any():
            raise ValueError("one window end with two labels")
        used = used.drop_duplicates(["icao", "valid"])
        meta[event] = {**_span(used["valid"]), "window_start": window_start(event, cut).isoformat()}
        for icao, group in used.groupby("icao", sort=True, observed=True):
            k, n = np.zeros((365, 24)), np.zeros((365, 24))
            doy = noleap_doy(group["valid"]) - 1
            hour = pd.DatetimeIndex(group["valid"]).hour.to_numpy()
            np.add.at(n, (doy, hour), 1.0)
            np.add.at(k, (doy, hour), group["label"].to_numpy(float))
            ks, ns = np.zeros_like(k), np.zeros_like(n)
            for d in range(-SMOOTH_DAYS, SMOOTH_DAYS + 1):
                for h in range(-SMOOTH_HOURS, SMOOTH_HOURS + 1):
                    ks += np.roll(k, (d, h), axis=(0, 1))
                    ns += np.roll(n, (d, h), axis=(0, 1))
            with np.errstate(invalid="ignore", divide="ignore"):
                c = np.where(ns > 0, ks / ns, np.nan)
            grid = np.indices((365, 24)).reshape(2, -1)
            rows.append(pd.DataFrame({
                "event": event, "icao": str(icao), "doy": grid[0] + 1, "hour": grid[1],
                "k": ks.ravel(), "n": ns.ravel().astype(int), "c": c.ravel(),
            }))
    columns = ["event", "icao", "doy", "hour", "k", "n", "c"]
    table = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=columns)
    return table[columns], meta


def climatology_at(table: pd.DataFrame, frame: pd.DataFrame) -> np.ndarray:
    """C at t_k of each row of ``frame`` (icao, event, and valid or t0 + lead); NaN where C has no data."""
    valid = valid_of(frame)
    keys = pd.DataFrame({
        "event": _text(frame["event"]), "icao": _text(frame["icao"]),
        "doy": noleap_doy(valid), "hour": pd.DatetimeIndex(valid).hour.to_numpy(),
    })
    found = keys.merge(table[["event", "icao", "doy", "hour", "c"]], how="left", on=["event", "icao", "doy", "hour"],
                       validate="many_to_one")
    return found["c"].to_numpy(float)


# --------------------------------------------------------------------------- P
SEASON_NAMES = ["DJF", "MAM", "JJA", "SON"]


def calendar(frame: pd.DataFrame) -> pd.DataFrame:
    """Keys of P for each case: month, hour and season of t0, and night (solar elevation < 0° at t0).
    Small dtypes (categories and int8): at full scale this frame has tens of millions of rows."""
    t0 = pd.DatetimeIndex(frame["t0"])
    state = frame["state"].to_numpy(float)
    month = t0.month.to_numpy().astype("int8")
    out = pd.DataFrame({
        "icao": frame["icao"].astype("category").to_numpy(), "state": np.where(np.isfinite(state), state, -1).astype("int8"),
        "lead": frame["lead"].to_numpy().astype("int8"), "month": month, "hour": t0.hour.to_numpy().astype("int8"),
    }, index=frame.index)
    out["season"] = pd.Categorical.from_codes((month % 12) // 3, SEASON_NAMES)
    night = np.zeros(len(out), bool)
    for site in pd.unique(frame["icao"]):
        mask = frame["icao"].eq(site).to_numpy()
        night[mask] = is_night(str(site), t0[mask])
    out["night"] = night.astype("int8")
    return out


def _airport_slices(cases: pd.DataFrame, event: str, cut):
    """The pairs of :func:`select_cases`, one airport at a time (bounded memory at full scale)."""
    of_event = cases["event"].eq(event).to_numpy()
    for site in sorted(str(s) for s in pd.unique(cases.loc[of_event, "icao"])):
        yield select_cases(cases.loc[of_event & cases["icao"].eq(site).to_numpy()], event, cut)


def persistence_table(cases: pd.DataFrame, cut, events=EVENTS) -> tuple[dict, dict]:
    """Counts (n pairs, k events) of every level 1-4 cell, by event: ``{event: {level: frame}}``.  Levels 1-3 hold
    the airport, so each airport adds its own cells; level 4 sums the airports."""
    tables, meta = {}, {}
    for event in events:
        parts = {level: [] for level in (1, 2, 3, 4)}
        spans, first_cut = [], []
        for used in _airport_slices(cases, event, cut):
            if not len(used):
                continue
            keys = calendar(used).assign(label=used["label"].to_numpy(float))
            spans.append(valid_of(used).agg(["min", "max", "count"]))
            first_cut.append(cutoff_of(used).min())
            for level in parts:
                parts[level].append(
                    keys.groupby(LEVEL_KEYS[level], observed=True)["label"].agg(k="sum", n="count").reset_index())
            del keys, used
        tables[event] = {}
        for level, pieces in parts.items():
            table = pd.concat(pieces, ignore_index=True) if pieces else pd.DataFrame(
                columns=[*LEVEL_KEYS[level], "k", "n"])
            for key in ("icao", "season"):
                if key in table:
                    table[key] = table[key].astype(object)
            if level == 4 and len(table):
                table = table.groupby(LEVEL_KEYS[4], as_index=False)[["k", "n"]].sum()
            tables[event][level] = table
        rows = int(sum(s["count"] for s in spans))
        meta[event] = {
            "rows": rows, "first": min(s["min"] for s in spans).isoformat() if rows else None,
            "last": max(s["max"] for s in spans).isoformat() if rows else None,
            "window_start": window_start(event, cut).isoformat(),
            "cutoff_first": min(first_cut).isoformat() if first_cut else None,
        }
    return tables, meta


def resolve(ptables: dict, keys: pd.DataFrame, event: str) -> pd.DataFrame:
    """Per row of ``keys`` (from :func:`calendar`): the first level whose own cell has >= ``MIN_PAIRS`` pairs, with
    its ``n``, ``k`` and ``p``; level 5 (``p`` NaN here) when level 4 does not reach it."""
    level = np.full(len(keys), 5)
    n, k = np.zeros(len(keys), int), np.zeros(len(keys), float)
    has_state = keys["state"].isin((0, 1)).to_numpy()
    probe = keys
    for lv in (1, 2, 3, 4):
        table = ptables[event][lv]
        names = LEVEL_KEYS[lv]
        index = pd.MultiIndex.from_arrays([np.asarray(table[c], dtype=object if c in ("icao", "season") else None)
                                           for c in names])
        at = index.get_indexer(pd.MultiIndex.from_arrays(
            [np.asarray(probe[c], dtype=object if c in ("icao", "season") else None) for c in names]))
        found = at >= 0
        counts = np.where(found, table["n"].to_numpy()[np.maximum(at, 0)] if len(table) else 0, 0)
        ok = (level == 5) & (counts >= MIN_PAIRS)
        level[ok], n[ok] = lv, counts[ok].astype(int)
        k[ok] = table["k"].to_numpy(float)[at[ok]]
        del at, found, counts
    with np.errstate(invalid="ignore", divide="ignore"):
        p = np.where(level < 5, k / np.where(n > 0, n, 1), np.nan)
    return pd.DataFrame({"level": np.where(has_state, level, -1), "n": n, "k": k, "p": p}, index=keys.index)


def persistence_at(ptables: dict, ctable: pd.DataFrame, cases: pd.DataFrame) -> pd.DataFrame:
    """``p`` and ``level`` of P per case; C at t_k in level 5; NaN without state."""
    out = pd.DataFrame({"p": np.nan, "level": np.nan}, index=cases.index)
    events = _text(cases["event"])
    for event in pd.unique(events):
        sub = cases.loc[events == event]
        got = resolve(ptables, calendar(sub), event)
        c = climatology_at(ctable, sub)
        p = np.where(got["level"].to_numpy() == 5, c, got["p"].to_numpy())
        has_state = got["level"].to_numpy() > 0
        out.loc[sub.index, "p"] = np.where(has_state, p, np.nan)
        out.loc[sub.index, "level"] = np.where(has_state, got["level"].to_numpy(float), np.nan)
    return out


def p0(cases: pd.DataFrame) -> np.ndarray:
    """P0: the label is the state (descriptive)."""
    return cases["state"].to_numpy(float)


def level_counts(ptables: dict, cases: pd.DataFrame, cut) -> pd.DataFrame:
    """G0 count (E8-3): units = level-1 cell x day/night among the pairs of the cut, where the resolving level is
    unique; the number of units and of pairs resolved at each level, by event and state."""
    rows = []
    for event in ptables:
        for used in _airport_slices(cases, event, cut):  # the unit holds the airport: slices add up
            keys = calendar(used)
            keys["level"] = resolve(ptables, keys, event)["level"].to_numpy()
            units = keys.drop_duplicates(ALL_KEYS)
            cases_n = keys.groupby(["state", "level"], observed=True).size().rename("cases")
            units_n = units.groupby(["state", "level"], observed=True).size().rename("units")
            rows.append(pd.concat([units_n, cases_n], axis=1).fillna(0).astype(int).reset_index().assign(event=event))
            del keys, units
    if rows:
        rows = [pd.concat(rows, ignore_index=True).groupby(["event", "state", "level"], as_index=False)[
            ["units", "cases"]].sum()]
    columns = ["event", "state", "level", "units", "cases"]
    out = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=columns)
    return out[columns].sort_values(["event", "state", "level"]).reset_index(drop=True)


def persistence_long(ptables: dict) -> pd.DataFrame:
    """Every stored count of every level in one table (unused keys empty), for the artefact."""
    rows = [table.assign(event=event, level=level) for event, levels in ptables.items() for level, table in levels.items()]
    out = pd.concat(rows, ignore_index=True)
    for key in ALL_KEYS:
        if key not in out:
            out[key] = pd.NA
    for key in ALL_KEYS:  # plain values: the categories of each level would differ
        out[key] = out[key].astype(object).where(out[key].notna(), None)
    out["p"] = out["k"] / out["n"]
    return out[["event", "level", *ALL_KEYS, "n", "k", "p"]].sort_values(
        ["event", "level", *ALL_KEYS], na_position="first").reset_index(drop=True)


# --------------------------------------------------------------------------- D
def _daily_points(daily: pd.DataFrame, risk: str) -> pd.DataFrame:
    """One row per (icao, series, run, scheduled valid hour): wind as given, fog night N1 spread to 00-12 UTC.
    The offsets of the source must be those of the grid of the daily field (otherwise refs and the reader differ)."""
    cols = ["icao", "series", "init_time", "valid_time", "p", "fit_cut", "source", "source_sha256"]
    data = daily[cols].copy()
    offset = (data["valid_time"] - data["init_time"]) / pd.Timedelta(hours=1)
    allowed = GRID_H["wind"] if risk == "wind" else np.asarray(FOG_NIGHTS_H, float)
    if len(data) and not offset.isin(allowed).all():
        raise ValueError(f"{risk}: daily valid times outside the grid of the daily field")
    if risk == "fog":
        data = data.loc[offset.eq(FOG_NIGHTS_H[0])]
        size = len(GRID_H["fog"])
        data = data.loc[data.index.repeat(size)].copy()
        data["valid_time"] = data["valid_time"] + pd.to_timedelta(np.tile(GRID_H["fog"] - 24, len(data) // size), unit="h")
    if data.duplicated(["icao", "series", "init_time", "valid_time"]).any():
        raise ValueError("two daily probabilities for one airport, series, run and valid hour")
    return data


def _point_key(icao_code: np.ndarray, run, offset_h) -> np.ndarray:
    """Integer key of (airport, run day, whole hours after the run)."""
    days = pd.DatetimeIndex(run).as_unit("ns").asi8 // 86_400_000_000_000
    return (icao_code.astype(np.int64) * 1_000_000 + days) * 1_000 + np.asarray(offset_h, float).astype(np.int64)


def daily_at_cases(cases: pd.DataFrame, daily: pd.DataFrame, risk: str, series: str) -> pd.DataFrame:
    """For each case: the run in force at ``t_cut`` (R + 8 h <= t_cut), the two scheduled hours of that run around
    t_k, and the logit of the daily value interpolated between them after clipping (protocol 7; as
    ``AsofReader.select`` + ``interpolate_logit``).  Both ends keep their valid time, fit cut and provenance.
    Absent (NaN ``x``) unless both hours have a probability in [0, 1]; a missing hour is never bridged."""
    points = _daily_points(daily.loc[daily["series"].eq(series)], risk)
    if not len(points):  # one never-matching row keeps the lookups below well defined
        points = pd.DataFrame({"icao": [""], "series": [series], "init_time": [pd.NaT], "p": [np.nan],
                               "valid_time": [pd.NaT], "fit_cut": [pd.NaT], "source": [None],
                               "source_sha256": [None]})
    valid = pd.DatetimeIndex(valid_of(cases))
    run = (pd.DatetimeIndex(cutoff_of(cases)) - DAILY_DELAY).normalize()
    offset = np.asarray((valid - run) / pd.Timedelta(hours=1), float)
    grid = GRID_H[risk]
    left = np.searchsorted(grid, offset, side="right") - 1
    right = np.searchsorted(grid, offset, side="left")
    inside = (left >= 0) & (right < len(grid))
    hours = {"left": grid[np.clip(left, 0, len(grid) - 1)], "right": grid[np.clip(right, 0, len(grid) - 1)]}
    sites = sorted(set(points["icao"]) | set(pd.unique(_text(cases["icao"]))))
    code = {site: i for i, site in enumerate(sites)}
    point_offset = (points["valid_time"] - points["init_time"]) / pd.Timedelta(hours=1)
    index = pd.Index(_point_key(points["icao"].map(code).to_numpy(), points["init_time"], point_offset.fillna(-1)))
    case_code = pd.Series(_text(cases["icao"])).map(code).to_numpy()
    out = pd.DataFrame({"run": run, "series": pd.Categorical([series] * len(cases))}, index=cases.index)
    values = {}
    for side, h in hours.items():
        times = run + pd.to_timedelta(h, unit="h")
        at = index.get_indexer(_point_key(case_code, run, h))
        found = (at >= 0) & inside
        pick = np.where(found, at, 0)
        p = np.where(found, points["p"].to_numpy(float)[pick], np.nan)
        values[side] = np.where(np.isfinite(p) & (p >= 0) & (p <= 1), p, np.nan)
        out[f"{side}_valid"] = pd.Series(times, index=cases.index).where(found)
        out[f"{side}_fit_cut"] = pd.to_datetime(points["fit_cut"], utc=True).to_numpy()[pick]
        out.loc[~found, f"{side}_fit_cut"] = pd.NaT
        for col in ("source", "source_sha256"):
            codes, names = pd.factorize(points[col])
            out[f"{side}_{col}"] = pd.Categorical.from_codes(np.where(found, codes[pick], -1), names)
    lo, hi = (logit(np.clip(values[s], PROB_FLOOR, 1 - PROB_FLOOR)) for s in ("left", "right"))
    span = hours["right"] - hours["left"]
    with np.errstate(invalid="ignore", divide="ignore"):
        weight = np.where(span > 0, (offset - hours["left"]) / np.where(span > 0, span, 1), 0.0)
    out["x"] = lo + weight * (hi - lo)
    return out


def map_rows(cases: pd.DataFrame, daily_x: pd.DataFrame, risk: str, series: str, cut) -> pd.DataFrame:
    """Rows that may fit a map at ``cut``: label of the map event, daily value present, both bracket ends out of
    sample (``fit_cut <= run``), the case (t_k) before the cut, from the first year of the series; LEZL never in a
    fog fit.  The cut applies to the case times, not to the valid hours of the run (protocol 3.1, 4.5)."""
    cut = check_cut(cut)
    frame = cases.join(daily_x)
    frame["valid"] = valid_of(frame)
    keep = pd.Series(_text(frame["event"]) == MAP_EVENT[risk], index=frame.index) & frame["label"].notna() & np.isfinite(frame["x"])
    for side in ("left", "right"):  # both ends from the causal run in force, fitted before it
        keep &= frame[f"{side}_fit_cut"] <= frame["run"]
    keep &= (cutoff_of(frame) >= MAP_START[series]) & (frame["valid"] < cut) & (frame["run"] < cut)
    if risk == "fog":
        keep &= pd.DatetimeIndex(frame["valid"]).hour.isin(FOG_HOURS) & ~np.isin(_text(frame["icao"]), FOG_FIT_EXCLUDED)
    return frame.loc[keep.fillna(False).astype(bool)]


FIRTH_MAX_ITER, FIRTH_MAX_HALVINGS, FIRTH_TOL = 100, 30, 1e-8


def _design_chunks(groups: np.ndarray, x: np.ndarray, n_groups: int, size: int = 500_000):
    eye = np.eye(n_groups)
    for start in range(0, len(x), size):
        yield np.column_stack([eye[groups[start:start + size]], x[start:start + size]])


def design_rank(groups: np.ndarray, x: np.ndarray, n_groups: int) -> int:
    """``numpy.linalg.matrix_rank`` of the design (one column per group and x) with its default tolerance, computed
    from the R factor of a chunked QR (same singular values) so the full design is never held in memory."""
    factors = [np.linalg.qr(block, mode="r") for block in _design_chunks(groups, x, n_groups)]
    singular = np.linalg.svd(np.linalg.qr(np.vstack(factors), mode="r"), compute_uv=False)
    if not len(singular) or singular.max() == 0:
        return 0
    tolerance = singular.max() * max(len(x), n_groups + 1) * np.finfo(float).eps
    return int((singular > tolerance).sum())


def _info(groups: np.ndarray, x: np.ndarray, w: np.ndarray, n_groups: int) -> np.ndarray:
    """X' diag(w) X for the design [one-hot(group), x] without building it."""
    m = n_groups + 1
    mat = np.zeros((m, m))
    mat[np.arange(n_groups), np.arange(n_groups)] = np.bincount(groups, w, n_groups)
    mat[:n_groups, -1] = mat[-1, :n_groups] = np.bincount(groups, w * x, n_groups)
    mat[-1, -1] = np.sum(w * x * x)
    return mat


def _modified_score(groups: np.ndarray, x: np.ndarray, y: np.ndarray, n_groups: int, beta: np.ndarray):
    """Firth's modified score U* = X'(y - p + h (1/2 - p)) and its analytic Jacobian.

    With I = X'WX, U* is the gradient of l + 1/2 log det I, so dU*/dbeta = -I + 1/2 d2 log det I, where
    d2 log det I [j, k] = tr(I^-1 X' diag(w'' x_j x_k) X) - tr(I^-1 dI_j I^-1 dI_k), dI_j = X' diag(w' x_j) X,
    w' = w (1 - 2p) and w'' = w (1 - 6w)."""
    m = n_groups + 1
    p = expit(beta[groups] + beta[-1] * x)
    w = p * (1 - p)
    fisher = _info(groups, x, w, n_groups)
    inverse = np.linalg.inv(fisher)
    q = inverse[groups, groups] + 2 * x * inverse[groups, -1] + x * x * inverse[-1, -1]  # x_i' I^-1 x_i
    r = y - p + w * q * (0.5 - p)
    score = np.append(np.bincount(groups, r, n_groups), np.sum(r * x))
    w1, w2 = w * (1 - 2 * p), w * (1 - 6 * w)
    derivatives = np.zeros((m, m, m))  # dI_j, one m x m matrix per coefficient j
    derivatives[-1] = _info(groups, x, w1 * x, n_groups)
    sums = np.bincount(groups, w1, n_groups), np.bincount(groups, w1 * x, n_groups), np.bincount(groups, w1 * x * x, n_groups)
    for j in range(n_groups):
        derivatives[j, j, j] = sums[0][j]
        derivatives[j, j, -1] = derivatives[j, -1, j] = sums[1][j]
        derivatives[j, -1, -1] = sums[2][j]
    products = np.einsum("ab,jbc->jac", inverse, derivatives)  # I^-1 dI_j
    cross = np.einsum("jab,kba->jk", products, products)
    jacobian = -fisher + 0.5 * (_info(groups, x, w2 * q, n_groups) - cross)
    return score, jacobian


def _log_ratio(p: np.ndarray, q: np.ndarray, d: np.ndarray) -> np.ndarray:
    """log(q + p e^d), with p + q = 1, accurate to a few ulps of itself for small d."""
    with np.errstate(over="ignore", divide="ignore"):
        small = np.log1p(p * np.expm1(np.minimum(d, 0.5)))
        large = np.logaddexp(np.log(q), np.log(p) + d)
    return np.where(np.abs(d) <= 0.5, small, large)


PRECISE_DIGITS = 50


def _log1p_decimal(z: Decimal) -> Decimal:
    """log(1 + z) for z >= 0 to the working precision, by its series when z is too small for 1 + z to keep it."""
    if z >= Decimal("1e-6"):
        return (1 + z).ln()
    total, power, k = Decimal(0), z, 1
    limit = Decimal(10) ** -(getcontext().prec + 5)
    while True:
        term = power / k
        if term <= limit * abs(total) or term == 0:
            return total
        total += term if k % 2 else -term
        power *= z
        k += 1


def _det_decimal(matrix: list[list[Decimal]]) -> Decimal:
    """Determinant by Gaussian elimination with partial pivoting."""
    a = [row[:] for row in matrix]
    n, det = len(a), Decimal(1)
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        if a[pivot][col] == 0:
            return Decimal(0)
        if pivot != col:
            a[col], a[pivot] = a[pivot], a[col]
            det = -det
        det *= a[col][col]
        for r in range(col + 1, n):
            f = a[r][col] / a[col][col]
            for c in range(col, n):
                a[r][c] -= f * a[col][c]
    return det


def _firth_gain_precise(groups, x, y, n_groups, old, new) -> float:
    """The same difference in 50-digit arithmetic (``decimal``, standard library): the sign check when the double
    result is within its error."""
    m = n_groups + 1
    with localcontext() as ctx:
        ctx.prec = PRECISE_DIGITS
        old_d, new_d = [Decimal(float(v)) for v in old], [Decimal(float(v)) for v in new]
        total = Decimal(0)
        info0 = [[Decimal(0)] * m for _ in range(m)]
        info1 = [[Decimal(0)] * m for _ in range(m)]
        for g, xi, yi in zip(groups.tolist(), x.tolist(), y.tolist()):
            xm = Decimal(float(xi))
            eta0, eta1 = old_d[g] + old_d[-1] * xm, new_d[g] + new_d[-1] * xm
            total += Decimal(float(yi)) * (eta1 - eta0) - (_log1p_decimal(eta1.exp()) - _log1p_decimal(eta0.exp()))
            for info, eta in ((info0, eta0), (info1, eta1)):
                p = 1 / (1 + (-eta).exp())
                w = p * (1 - p)
                info[g][g] += w
                info[g][m - 1] += w * xm
                info[m - 1][m - 1] += w * xm * xm
        for info in (info0, info1):
            for g in range(n_groups):
                info[m - 1][g] = info[g][m - 1]
        det0, det1 = _det_decimal(info0), _det_decimal(info1)
        if det1 <= 0 or det0 <= 0:
            return -np.inf
        return float(total + (det1.ln() - det0.ln()) / 2)


def _firth_gain(groups, x, y, n_groups, old, new) -> float:
    """Penalised log-likelihood at ``new`` minus at ``old``, evaluated as a difference rather than as two totals.

    Per row, with delta = eta_new - eta_old, p0 = expit(eta_old) and q0 = 1 - p0: the log-likelihood change is
    -log(q0 + p0 e^delta) for y = 0 and -log(p0 + q0 e^-delta) for y = 1, each accurate to a few ulps of itself;
    the rows are summed with ``math.fsum``.  The log-det ratio is
    sum log1p(eig(L^-1 (I_new - I_old) L^-T)), L the Cholesky factor of I_old, with I_new - I_old built from the
    row differences of the weights.  When the result is within its rounding bound of zero, the sign is settled in
    50-digit arithmetic (``_firth_gain_precise``)."""
    step = new - old
    delta = step[groups] + step[-1] * x
    eta0 = old[groups] + old[-1] * x
    p0, q0 = expit(eta0), expit(-eta0)
    rows = np.where(y > 0, -_log_ratio(q0, p0, -delta), -_log_ratio(p0, q0, delta))
    with np.errstate(over="ignore", invalid="ignore"):
        grow = np.expm1(delta)
        dp = np.where(np.abs(delta) <= 0.5, p0 * q0 * grow / (1 + p0 * grow), expit(eta0 + delta) - p0)
    dw = dp * (q0 - p0 - dp)  # p1 q1 - p0 q0
    fisher = _info(groups, x, p0 * q0, n_groups)
    try:
        chol = np.linalg.cholesky(fisher)
    except np.linalg.LinAlgError:
        return -np.inf
    change = np.linalg.solve(chol, np.linalg.solve(chol, _info(groups, x, dw, n_groups)).T)
    eigen = np.linalg.eigvalsh((change + change.T) / 2)
    if not np.all(np.isfinite(rows)) or not np.all(np.isfinite(eigen)) or np.any(eigen <= -1):
        return -np.inf
    logdet = 0.5 * np.log1p(eigen)
    total = math.fsum(np.append(rows, logdet))
    eps = np.finfo(float).eps
    bound = 32 * eps * (np.sum(np.abs(rows)) + (n_groups + 1) * (np.log2(len(x) + 2) + np.linalg.cond(fisher))
                        * np.sum(np.abs(eigen)))
    if abs(total) <= bound:
        return _firth_gain_precise(groups, x, y, n_groups, old, new)
    return total


def _firth(groups: np.ndarray, x: np.ndarray, y: np.ndarray, n_groups: int) -> np.ndarray:
    """Firth's penalised logistic regression for logit p = a_group + b x, by the rules of protocol section 7.

    Full column rank first; Newton-Raphson on the modified score U* (step -J^-1 U*, J its analytic Jacobian) from
    beta = 0, at most 100 iterations.  Each iteration first tests convergence (max |U*| < 1e-8 or a full step with
    max |delta| < 1e-8); otherwise the full step is tried and halved while the penalised log-likelihood does not
    strictly increase, at most 30 halvings.  Failure raises ``ValueError`` (the map is then absent in that cut).
    O(n) memory: no dense design."""
    m = n_groups + 1
    if design_rank(groups, x, n_groups) < m:
        raise ValueError("the design matrix does not have full column rank")
    beta = np.zeros(m)
    for _ in range(FIRTH_MAX_ITER):
        score, jacobian = _modified_score(groups, x, y, n_groups, beta)
        try:
            step = -np.linalg.solve(jacobian, score)
        except np.linalg.LinAlgError as error:
            raise ValueError("Firth: the Jacobian of the modified score is singular") from error
        if np.max(np.abs(score)) < FIRTH_TOL or np.max(np.abs(step)) < FIRTH_TOL:
            return beta
        t = 1.0
        for _halving in range(FIRTH_MAX_HALVINGS + 1):
            candidate = beta + t * step
            if _firth_gain(groups, x, y, n_groups, beta, candidate) > 0:
                beta = candidate
                break
            t /= 2
        else:
            raise ValueError("Firth: the step halvings ran out with the score outside the tolerance")
    raise ValueError("Firth: no convergence in 100 iterations")


def fit_map(rows: pd.DataFrame, risk: str, series: str, cut) -> dict:
    """Wind: logit D = a + airport intercept + b logit(daily), stored as one intercept per airport.  Fog: logit D =
    a_h + b logit(p_night), one intercept per UTC hour of t_k (0-11).  Groups with no row have no intercept (absent)."""
    valid = pd.DatetimeIndex(rows["valid"])
    key = _text(rows["icao"]).astype(str) if risk == "wind" else valid.hour.to_numpy()
    names, groups = np.unique(key, return_inverse=True)
    y = rows["label"].to_numpy(float)
    beta = _firth(groups, rows["x"].to_numpy(float), y, len(names))
    sources = set()
    for side in ("left", "right"):
        sources |= {f"{s}@{h}" for s, h in zip(rows[f"{side}_source"], rows[f"{side}_source_sha256"])}
    return {
        "risk": risk, "event": MAP_EVENT[risk], "series": series, "cut": check_cut(cut).isoformat(),
        "estimator": "firth", "intercept_by": "icao" if risk == "wind" else "hour_utc_of_t_k",
        "intercepts": {str(g): float(v) for g, v in zip(names, beta[:-1])}, "b": float(beta[-1]),
        "rows": int(len(rows)), "events": int(y.sum()),
        "rows_by_group": {str(g): int(c) for g, c in zip(names, np.bincount(groups))},
        "valid_first": valid.min().isoformat(), "valid_last": valid.max().isoformat(),
        "run_first": rows["run"].min().isoformat(), "run_last": rows["run"].max().isoformat(),
        "bracket_last": max(rows["left_valid"].max(), rows["right_valid"].max()).isoformat(),
        "fit_cut_last": max(rows["left_fit_cut"].max(), rows["right_fit_cut"].max()).isoformat(),
        "sources": sorted(sources),
    }


def apply_map(fitted: dict, cases: pd.DataFrame, daily_x: pd.DataFrame) -> np.ndarray:
    """D of each case; NaN (absent, never filled) without a daily value or outside the groups of the map."""
    risk = fitted["risk"]
    valid = pd.DatetimeIndex(valid_of(cases))
    key = pd.Series(_text(cases["icao"]), index=cases.index) if risk == "wind" else pd.Series(valid.hour, index=cases.index).astype(str)
    intercept = key.map(fitted["intercepts"]).to_numpy(float)
    ok = _text(cases["event"]) == fitted["event"]
    if risk == "fog":
        ok &= valid.hour.isin(FOG_HOURS)
    eta = intercept + fitted["b"] * daily_x["x"].reindex(cases.index).to_numpy(float)
    return np.where(ok, expit(eta), np.nan)


def raw_d(daily_x: pd.DataFrame) -> np.ndarray:
    """Raw D (S5): the interpolated daily probability, without changing the event; NaN where absent."""
    return expit(daily_x["x"].to_numpy(float))


def fit_maps(cases: pd.DataFrame, daily: pd.DataFrame, cuts=CUTS) -> dict:
    """The four maps (D_B and D_A0, wind and fog) of each cut: ``{cut: {"maps", "meta", "failures"}}``.

    One (risk, series) at a time and one airport at a time for the daily values, so memory holds one slice; a map
    that cannot be fitted is absent and recorded, and never stops another map, C or P."""
    cuts = [check_cut(cut) for cut in cuts]
    out = {cut: {"maps": {}, "meta": {}, "failures": {}} for cut in cuts}
    for risk in ("wind", "fog"):
        event = cases["event"].eq(MAP_EVENT[risk]).to_numpy()
        sites = sorted(str(site) for site in pd.unique(cases.loc[event, "icao"]))
        for series in ("B", "A0"):
            name = f"D_{series}_{risk}"
            try:  # protocol 7: a failure in the preparation is a failure of this map only
                fit_all = _map_fit_rows(cases, daily, event, sites, risk, series, max(cuts))
            except Exception as error:  # noqa: BLE001
                reason = f"preparación: {type(error).__name__}: {error}"
                for cut in cuts:
                    out[cut]["meta"][name] = _span(pd.Series([], dtype=object))
                    out[cut]["failures"][name] = reason
                continue
            for cut in cuts:
                rows = fit_all.loc[_before(fit_all, cut)] if len(fit_all) else fit_all
                out[cut]["meta"][name] = _span(rows["valid"]) if len(rows) else _span(pd.Series([], dtype=object))
                if not len(rows):
                    out[cut]["failures"][name] = "sin filas fuera de muestra"
                    continue
                try:
                    out[cut]["maps"][name] = fit_map(rows, risk, series, cut)
                except (ValueError, np.linalg.LinAlgError) as error:
                    out[cut]["failures"][name] = str(error)
                except Exception as error:  # noqa: BLE001  protocol 7: a failure affects only its own mapping
                    out[cut]["failures"][name] = f"{type(error).__name__}: {error}"
    return out


FIT_COLUMNS = ("icao", "valid", "label", "run", "x", *(f"{side}_{c}" for side in ("left", "right")
                                                    for c in ("valid", "fit_cut", "source", "source_sha256")))


def _map_fit_rows(cases: pd.DataFrame, daily: pd.DataFrame, event: np.ndarray, sites: list, risk: str, series: str,
                  last_cut: pd.Timestamp) -> pd.DataFrame:
    """The rows that may fit the (risk, series) map at the last cut, one airport at a time."""
    mine = daily.loc[daily["risk"].eq(risk) & daily["series"].eq(series)]
    pieces = []
    for icao in sites:
        rows = cases.loc[event & cases["icao"].eq(icao).to_numpy()]
        rows = rows.loc[((cutoff_of(rows) >= MAP_START[series]) & (valid_of(rows) < last_cut)).to_numpy()]
        x = daily_at_cases(rows, mine.loc[mine["icao"].eq(icao)], risk, series)
        kept = map_rows(rows, x, risk, series, last_cut)
        pieces.append(kept[[c for c in kept if c in FIT_COLUMNS]])
        del rows, x, kept
    return pd.concat(pieces) if pieces else pd.DataFrame()


def _before(rows: pd.DataFrame, cut) -> pd.Series:
    """The conditions of :func:`map_rows` that depend on the cut (the others do not)."""
    return rows["valid"] < cut


# --------------------------------------------------------------------------- one cut
@dataclass
class Refs:
    cut: pd.Timestamp
    climatology: pd.DataFrame
    persistence: pd.DataFrame
    levels: pd.DataFrame
    maps: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)
    ptables: dict = field(default_factory=dict, repr=False)


def build_refs(labels: pd.DataFrame, cases: pd.DataFrame, daily: pd.DataFrame | None, cut,
               lat_metar: pd.Timedelta, maps: dict | None = None, extra: dict | None = None) -> Refs:
    """C, P and the four maps of one cut.  ``maps``: this cut's entry of :func:`fit_maps`, computed once for the
    three cuts; otherwise it is computed here from ``daily``."""
    cut = check_cut(cut)
    clim, c_meta = climatology_table(labels, cut)
    ptables, p_meta = persistence_table(cases, cut)
    if maps is None:
        maps = fit_maps(cases, daily, [cut])[cut] if daily is not None else {"maps": {}, "meta": {}, "failures": {}}
    m_meta, failures = maps["meta"], maps["failures"]
    maps = maps["maps"]
    meta = {"cut": cut.isoformat(), "lat_metar_min": lat_metar / pd.Timedelta(minutes=1),
            "climatology": c_meta, "persistence": p_meta, "maps": m_meta, "map_failures": failures, **(extra or {})}
    for part in (c_meta, p_meta, m_meta):
        for span in part.values():
            if span["last"] is not None and pd.Timestamp(span["last"]) >= cut:
                raise AssertionError("an input row at or after the cut reached a reference")
    return Refs(cut, clim, persistence_long(ptables), level_counts(ptables, cases, cut), maps, meta, ptables)


def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def code_sha256() -> dict:
    here = Path(__file__).parent
    return {name: _sha256(here / name) for name in CODE_FILES}


def write_refs(refs: Refs, out_dir: Path) -> dict:
    """Deterministic files of one cut and a manifest with their SHA-256, the code SHA-256 and the meta."""
    folder = Path(out_dir) / f"cut_{refs.cut:%Y-%m-%d}"
    folder.mkdir(parents=True, exist_ok=True)
    files = {"climatology.csv": refs.climatology, "persistence.csv": refs.persistence, "p_levels.csv": refs.levels}
    for name, frame in files.items():
        frame.to_csv(folder / name, index=False, float_format="%.12g", lineterminator="\n")
    (folder / "maps.json").write_text(json.dumps(refs.maps, indent=2, sort_keys=True) + "\n")
    names = [*files, "maps.json"]
    manifest = {**refs.meta, "code_sha256": code_sha256(), "files": {name: _sha256(folder / name) for name in names}}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest
