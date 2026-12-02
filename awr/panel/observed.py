"""Phase 7 panel, T5: what was observed, from the METAR, by airport and month (plan v1, 3.5, 3.6 and 8.1).

Nothing is defined here.  Every label comes out of the code the verification already uses:

* wind of the ten phase-7 airports: ``awr.crosswind_spain.observed_table`` (event of ``effective_event``, window
  (t - 3 h, t], fewer than 4 reports in the window -> no label, observed sustained speed and gust);
* wind of LEMD and LEMG: ``awr.crosswind.observed_series`` (event ``E3`` by default), same window and same rule;
* fog: the phase-3 parser through ``awr.frozen_refs.fog_parse`` and ``awr.fog.night_table`` (night [D 00, D 12) UTC,
  usable with >= 10 UTC hours with a visibility report; unusable night -> no label), as ``awr.m4_entry.labels``.

What this module adds is only (a) the month grid (3-hourly UTC valid times; one row per night), (b) the ``asof``
guard: a label that is not complete at ``asof`` (the data the capture has left) is left empty, never filled with a
partial window, and (c) the shape of the site file ``obs/ICAO/AAAA-MM`` of ``awr.panel.schema`` (kind ``obs``).

The METAR handed in is the frame of the capture: ``valid`` (UTC), ``drct``, ``sknt``, ``gust``, ``is_vrb`` and
``metar`` (the text, for fog), as ``awr.sources.metar`` leaves it.  The panel only uses reports after the freeze of
2026-12-02, which are not in custody; this module opens no file.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from awr import crosswind, fog
from awr import crosswind_spain as cs
from awr import frozen_refs as fr

SCHEMA_VERSION = 1  # ``awr.panel.schema.SCHEMA_VERSION`` (the file declares it; this module does not import the schema)
WIND_STEP = "3h"  # the valid times of the forecast: every 3 h, UTC
OBS_TOL = pd.Timedelta(minutes=10)  # the sustained report nearest to t within +-10 min (``observed_table``)
FOG_NIGHT_END_H = fog.WINDOW_H  # a night is complete at D 12 UTC
FROZEN_WIND_AIRPORTS = tuple(crosswind.PREFERENTIAL)  # LEMD, LEMG: phase-1 events (``awr.crosswind``)
DEFAULT_FROZEN_WIND_EVENT = "E3"  # preferential-configuration criterion of the AIP
DEFAULT_FOG_EVENT = "v800"  # the served fog event (``contrasts.DEFAULT_SUBSET``: V800)


# =========================================================================== grids
def _month_bounds(month: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    start = pd.Timestamp(f"{month}-01", tz="UTC")
    return start, start + pd.offsets.MonthBegin(1)


def month_valid_times(month: str) -> pd.DatetimeIndex:
    """The 3-hourly UTC valid times of ``month`` ('YYYY-MM'): 00, 03, ..., 21 UTC of every day."""
    start, end = _month_bounds(month)
    return pd.date_range(start, end, freq=WIND_STEP, inclusive="left")


def month_nights(month: str) -> pd.DatetimeIndex:
    """The nights of ``month`` (tz-naive midnight UTC of day D: the night is [D 00, D 12) UTC)."""
    start, end = _month_bounds(month)
    return pd.date_range(start.tz_localize(None), end.tz_localize(None), freq="D", inclusive="left", name="night")


def _utc_reports(metar: pd.DataFrame, lo: pd.Timestamp, hi: pd.Timestamp) -> pd.DataFrame:
    """The reports with ``lo < valid <= hi`` (UTC), sorted; nothing later than ``hi`` is ever seen."""
    m = metar.copy()
    m["valid"] = pd.to_datetime(m["valid"], utc=True)
    return m.loc[(m["valid"] > lo) & (m["valid"] <= hi)].sort_values("valid", kind="stable", ignore_index=True)


def _asof(asof) -> pd.Timestamp | None:
    if asof is None:
        return None
    t = pd.Timestamp(asof)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


# =========================================================================== wind
def wind_event_ids(icao: str, assignment=cs.E4_PATH) -> tuple[str, ...]:
    """The events the panel can show at ``icao``: the effective event of the E4 table (airports of phase 7; empty
    when the reserve chain ended in ``n/r``) or ``("E3",)`` for LEMD and LEMG."""
    if icao in FROZEN_WIND_AIRPORTS:
        return (DEFAULT_FROZEN_WIND_EVENT,)
    spec = cs.effective_event(icao, assignment)
    return () if spec is None else (spec.event_id,)


def wind_observed(icao: str, metar: pd.DataFrame, times, event_ids: tuple[str, ...] | None = None,
                  asof=None, assignment=cs.E4_PATH) -> pd.DataFrame:
    """Observed wind at the valid ``times`` (UTC, 3-hourly): ``valid_time``, ``n_reports`` (reports of
    (t - 3 h, t]), ``obs_speed`` (sustained, report nearest to t within +-10 min), ``obs_gust`` (maximum gust speed of
    the window; NaN with < 4 reports) and one 0/1/NaN column per event (``event_ids``; default: the effective event).

    With ``asof``, everything at a time t whose data are not complete (t + 10 min > ``asof``) is NaN and
    ``complete`` is False; the reports after ``asof`` are never read."""
    times = pd.DatetimeIndex(times)
    if times.tz is None:
        times = times.tz_localize("UTC")
    if event_ids is None:
        event_ids = wind_event_ids(icao, assignment)
    event_ids = tuple(event_ids)
    lim = _asof(asof)
    rep = _utc_reports(metar, times.min() - pd.Timedelta(hours=cs.WINDOW_H + 1),
                       times.max() + pd.Timedelta(hours=1) if lim is None else lim)
    if icao in FROZEN_WIND_AIRPORTS:
        obs = crosswind.observed_series(rep, icao, times)
        for e in event_ids:
            if e not in obs:
                raise KeyError(f"{icao}: no observed event {e!r} in awr.crosswind.observed_series")
    else:
        specs = [cs.event_spec(icao, e) for e in event_ids]
        obs = cs.observed_table(rep, specs, times)
    out = obs[["valid_time", "n_reports", "obs_speed", "obs_gust", *event_ids]].copy()
    out["valid_time"] = pd.DatetimeIndex(out["valid_time"])
    out["complete"] = True if lim is None else (out["valid_time"] + OBS_TOL <= lim).to_numpy()
    cols = ["obs_speed", "obs_gust", *event_ids]
    done = out["complete"].to_numpy(bool)
    for c in cols:
        out[c] = np.where(done, out[c].to_numpy(float), np.nan)
    return out.reset_index(drop=True)


# =========================================================================== fog
def fog_event_ids(icao: str) -> tuple[str, ...]:
    """The fog events of ``icao``: V800, V1500 and, at LEMD and LEMG, the LVP criterion."""
    return tuple(e for e in fog.event_columns(icao) if e != "v550")


def fog_observed(icao: str, metar: pd.DataFrame, nights, event_ids: tuple[str, ...] | None = None,
                 asof=None) -> pd.DataFrame:
    """Observed fog by night (tz-naive midnight UTC of day D; window [D 00, D 12) UTC): ``night``, ``n_reports``
    (reports of the window), ``n_hours`` (UTC hours with a visibility), ``ok`` (>= 10 hours: the 80 % rule),
    ``complete`` and one 0/1/NaN column per event, NaN where the night is not ``ok`` or not complete at ``asof``
    (same rule as ``awr.m4_entry.labels``)."""
    nights = pd.DatetimeIndex(nights).tz_localize(None) if pd.DatetimeIndex(nights).tz is not None else \
        pd.DatetimeIndex(nights)
    event_ids = tuple(fog_event_ids(icao) if event_ids is None else event_ids)
    lim = _asof(asof)
    lo = nights.min().tz_localize("UTC") - pd.Timedelta(seconds=1)
    hi = nights.max().tz_localize("UTC") + pd.Timedelta(hours=FOG_NIGHT_END_H)
    rep = _utc_reports(metar[["valid", "metar"]], lo, hi if lim is None else min(hi, lim))
    complete = np.ones(len(nights), bool) if lim is None else \
        (nights.tz_localize("UTC") + pd.Timedelta(hours=FOG_NIGHT_END_H) <= lim)
    if len(rep):
        nt = fog.night_table(fr.fog_parse(icao)(rep), icao, nights.min(), nights.max()).reindex(nights)
        ok = nt["ok"].fillna(False).to_numpy(bool)
        out = pd.DataFrame({"night": nights, "n_reports": nt["n_reports"].fillna(0).to_numpy(int),
                            "n_hours": nt["n_hours"].fillna(0).to_numpy(int), "ok": ok, "complete": complete})
        for e in event_ids:
            out[e] = np.where(ok & complete, nt[e].to_numpy(float), np.nan)
    else:  # no report at all: every night unusable
        out = pd.DataFrame({"night": nights, "n_reports": 0, "n_hours": 0, "ok": False, "complete": complete})
        for e in event_ids:
            out[e] = np.nan
    return out


# =========================================================================== the site file
def _num(x) -> float | None:
    return None if x is None or not np.isfinite(x) else round(float(x), 1)


def _label(x) -> int | None:
    return None if x is None or not np.isfinite(x) else int(x)


def _iso(t) -> str:
    return pd.Timestamp(t).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_month(icao: str, month: str, metar: pd.DataFrame, *, asof=None, generated_at=None,
                wind_event: str | None = None, fog_event: str | None = DEFAULT_FOG_EVENT,
                assignment=cs.E4_PATH) -> dict:
    """The site file ``obs/ICAO/AAAA-MM`` (kind ``obs`` of ``awr.panel.schema``) of ``icao`` and ``month``
    ('YYYY-MM'), ready for ``schema.validate("obs", ...)``.

    Wind: the effective event of the airport (``wind_event`` to name another; ``None`` event of an ``n/r`` airport: the
    labels are all empty but the observed speed and gust are kept), one row per 3-hourly valid time of the month.
    Fog: ``fog_event`` (default V800; ``None``, or a METAR without the ``metar`` text, leaves the block out), one row per night, empty label where the
    night is unusable or not yet complete.  ``asof``: when the METAR was cut (default: nothing is cut);
    ``generated_at``: UTC stamp of the file (default: now)."""
    times = month_valid_times(month)
    ids = wind_event_ids(icao, assignment) if wind_event is None else (wind_event,)
    wind_id = ids[0] if ids else None
    w = wind_observed(icao, metar, times, ids, asof, assignment)
    rec = {
        "schema": SCHEMA_VERSION, "kind": "obs", "icao": icao, "month": month,
        "generated_at": _iso(pd.Timestamp.now(tz="UTC") if generated_at is None else generated_at),
        "wind": {
            "event_id": wind_id,
            "valid_times": [_iso(t) for t in w["valid_time"]],
            "label": [_label(v) for v in (w[wind_id] if wind_id else np.full(len(w), np.nan))],
            "n_reports": [int(n) for n in w["n_reports"]],
            "speed_kt": [_num(v) for v in w["obs_speed"]],
            "gust_kt": [_num(v) for v in w["obs_gust"]],
        },
    }
    if fog_event is not None and "metar" in metar.columns:
        f = fog_observed(icao, metar, month_nights(month), (fog_event,), asof)
        rec["fog"] = {
            "event_id": fog_event,
            "nights": [pd.Timestamp(n).strftime("%Y-%m-%d") for n in f["night"]],
            "label": [_label(v) for v in f[fog_event]],
            "n_reports": [int(n) for n in f["n_reports"]],
        }
    return rec
