"""Phase 7 (Spain network), block M2: the climatology (C) and persistence (P) references, frozen once per
cut with labels that were complete and available before the cut (plan v4, section 5.1).

The frozen functions of phases 1 and 3 (``awr.verify.walk_forward_*``, ``awr.fog.walk_forward_*``) are not
touched.  What was wrong with them (checked): ``awr.verify.walk_forward_persistence`` takes the historical
label at ``days + lead`` and groups the pair by the year of ``days``, so a run of the last days of December
brings a January label into the table of the following year; the wind climatology uses the five calendar
years before each issue year and the fog references grow until 1 July of each season, so in phase 7 all
three would take labels from the test.

Rule.  A table is built ONCE per cut from labels whose observation window ends before the cut, and a
historical pair (state, label) enters only when both are inside the window and the LABEL is available at
the cut.  Times follow ``awr.custody``: a label is available ``LAT_METAR`` after the last report it can use.

* Wind (``awr.crosswind.observed_series`` semantics).  The label at valid time ``v`` uses the gust window
  (v - 3 h, v] and the sustained report nearest to ``v`` within +-10 min, so it is complete at
  ``v + OBS_TOL`` and available at ``v + OBS_TOL + LAT_METAR``.
  C: frequency by calendar month x UTC hour over the five calendar years before the cut.
  P: frequency conditioned on the state (event at D + 06 UTC), by month of the run and lead, over the
  pairs of those five years whose state and label are both in the window and available at the cut; the
  unconditional frequency of (month, lead) when the state is missing or the cell has < ``MIN_N`` pairs.
* Fog (``awr.fog`` semantics).  Night D is the window [D 00, D 12) UTC, complete at D 12 UTC.
  C: frequency by month of the usable nights from ``CLIM_START`` (2012-01-01) and before the cut.
  P: pairs (d, d + k) whose target night is before the cut, by month of the target night and state (the
  event among the reports of night d before 07:00 UTC); C when the cell has < ``MIN_N`` pairs.

The state a P forecast consults is read per case through an as-of reader (``awr.custody.AsofReader``, or
:class:`FrameReader` with the same rule): only reports with ``valid + LAT_METAR <= t_cut``.  Every state
comes with ``obs_time_max`` (the latest report handed to the state computation, an upper bound on what was
consumed) and ``avail_assumed = obs_time_max + LAT_METAR``, checked against the case's availability.

Secondary (plan 5.1): :func:`walk_forward_persistence_complete` is the phase-1 walk-forward persistence
with the complete-pair condition (cut = 1 January of each issue year), used for the phase-1 erratum, and
:func:`walk_forward_climatology_complete` its climatology counterpart.  Phase 3's fog references already
cut every pair at a complete night before the issue (``awr.fog._cutoffs``); the tests check it.

Tables are hashed with :func:`table_sha256` for ``frozen_choices.json``.
"""
from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable

import numpy as np
import pandas as pd

from awr.custody import CUTS, FOG_AVAIL_H, LAT_METAR, WIND_AVAIL_H, CustodyError, _utc
from awr.fog import CLIM_START, ISSUES, WINDOW_H, night_table, parse_reports, report_events
from awr.pipeline import PERSIST_ANCHOR_H, WF_CLIM_YEARS

YEARS_BACK = WF_CLIM_YEARS  # five calendar years before the cut (wind C and P)
MIN_N = 10  # fewer pairs in a (month, lead, state) / (month, state) cell -> fall back
OBS_TOL = pd.Timedelta(minutes=10)  # observed_series: sustained report within +-10 min of the valid time
GUST_WINDOW = pd.Timedelta(hours=3)  # observed_series: gust window (valid - 3 h, valid]
WIND_LEADS = tuple(range(9, 73, 3))  # scored leads, 9-72 h every 3 h
FOG_CUTOFF_H = ISSUES["morning"]["cutoff_h"]  # fog state: reports of night R strictly before 07:00 UTC
UNCOND = -1  # ``state`` value of the unconditional rows of a wind P table
FREEZE_CUTS = CUTS  # the four development cuts; the freeze date is added for the prospective window


# --------------------------------------------------------------------------- times
def _naive(t) -> pd.DatetimeIndex:
    """UTC times as a tz-naive DatetimeIndex (the convention of ``awr.fog`` night tables)."""
    return _utc(t).tz_localize(None)


def wind_label_avail(valid) -> pd.DatetimeIndex:
    """When the wind label at ``valid`` is complete and available: valid + 10 min + LAT_METAR."""
    return _utc(valid) + OBS_TOL + LAT_METAR


def fog_label_avail(night) -> pd.DatetimeIndex:
    """When the fog label of night D (window [D 00, D 12) UTC) is available: D 12 UTC + LAT_METAR."""
    return _utc(pd.DatetimeIndex(pd.to_datetime(night)).normalize()) + pd.Timedelta(hours=WINDOW_H) + LAT_METAR


def wind_window(cut, years_back: int = YEARS_BACK) -> tuple[pd.Timestamp, pd.Timestamp]:
    """[start, end) of the ``years_back`` complete calendar years before ``cut``: the last complete year is
    always ``cut.year - 1`` (a 1 January 00 UTC cut closes it; any later cut leaves ``cut.year`` partial)."""
    c = _utc(cut)[0]
    end = pd.Timestamp(year=c.year, month=1, day=1, tz="UTC")
    return pd.Timestamp(year=c.year - years_back, month=1, day=1, tz="UTC"), end


def _events_frame(times, events: pd.DataFrame) -> pd.DataFrame:
    ev = events.reset_index(drop=True).astype(float)
    ev.index = _utc(times)
    return ev[~ev.index.duplicated()].sort_index()


# --------------------------------------------------------------------------- wind tables
def wind_climatology_table(times, events: pd.DataFrame, cut, years_back: int = YEARS_BACK) -> pd.DataFrame:
    """Frozen wind C: per event, month x UTC hour, ``k`` events in ``n`` labels with valid time in the
    ``years_back`` calendar years before ``cut`` and available at the cut.  Columns: event, month, hour, k, n."""
    c = _utc(cut)[0]
    ev = _events_frame(times, events)
    start, end = wind_window(c, years_back)
    t = ev.index
    keep = (t >= start) & (t < end) & (wind_label_avail(t) <= c)
    ev = ev[keep]
    rows = []
    for e in ev.columns:
        v = ev[e]
        g = pd.DataFrame({"month": v.index.month, "hour": v.index.hour, "y": v.to_numpy()}).dropna()
        a = g.groupby(["month", "hour"])["y"].agg(k="sum", n="count").reset_index()
        rows.append(a.assign(event=e))
    out = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["event", "month", "hour", "k", "n"])
    out["n"] = out["n"].astype(int)
    return out[["event", "month", "hour", "k", "n"]].sort_values(["event", "month", "hour"], ignore_index=True)


def wind_persistence_table(times, events: pd.DataFrame, cut, leads: Iterable[int] = WIND_LEADS,
                           anchor_h: int = PERSIST_ANCHOR_H, years_back: int = YEARS_BACK) -> pd.DataFrame:
    """Frozen wind P: per event, month of the run day d, lead L and state s (0/1, or ``UNCOND`` for all
    pairs), ``k`` events in ``n`` historical pairs (state at d + ``anchor_h``, label at d + L).

    A pair enters only when its state AND its label are inside the ``years_back`` calendar years before
    ``cut`` and the label is available at the cut (:func:`wind_label_avail`): the run of 31 December with a
    lead into January belongs to the next cut's table, never to this one."""
    c = _utc(cut)[0]
    ev = _events_frame(times, events)
    start, end = wind_window(c, years_back)
    days = pd.DatetimeIndex(ev.index.normalize().unique())
    days = days[(days >= start) & (days < end)]
    st_t = days + pd.Timedelta(hours=anchor_h)
    st_ok = (st_t < end) & (wind_label_avail(st_t) <= c)
    st = np.where(st_ok[:, None], ev.reindex(st_t).to_numpy(), np.nan)
    rows = []
    for li in sorted({int(x) for x in leads}):
        lab_t = days + pd.Timedelta(hours=li)
        lab_ok = np.asarray((lab_t < end) & (wind_label_avail(lab_t) <= c))
        y = ev.reindex(lab_t).to_numpy()
        for j, e in enumerate(ev.columns):
            ok = lab_ok & np.isfinite(y[:, j])
            h = pd.DataFrame({"month": days.month[ok], "s": st[ok, j], "y": y[ok, j]})
            unc = h.groupby("month")["y"].agg(k="sum", n="count").reset_index().assign(state=UNCOND)
            cond = h.dropna(subset=["s"]).groupby(["month", "s"])["y"].agg(k="sum", n="count").reset_index()
            cond = cond.rename(columns={"s": "state"})
            rows.append(pd.concat([cond, unc], ignore_index=True).assign(event=e, lead_h=li))
    cols = ["event", "month", "lead_h", "state", "k", "n"]
    if not rows:
        return pd.DataFrame(columns=cols)
    out = pd.concat(rows, ignore_index=True)
    out["state"] = out["state"].astype(int)
    out["n"] = out["n"].astype(int)
    return out[cols].sort_values(["event", "month", "lead_h", "state"], ignore_index=True)


def wind_climatology_forecast(table: pd.DataFrame, event: str, valid_time) -> np.ndarray:
    """C at the cases' valid times (NaN where the table has no label for that month x hour)."""
    vt = _utc(valid_time)
    t = table[table["event"] == event].set_index(["month", "hour"])
    key = pd.MultiIndex.from_arrays([vt.month, vt.hour], names=["month", "hour"])
    k, n = t["k"].reindex(key).to_numpy(float), t["n"].reindex(key).to_numpy(float)
    with np.errstate(all="ignore"):
        return np.where(n > 0, k / n, np.nan)


def wind_persistence_forecast(table: pd.DataFrame, event: str, case_init, case_lead, case_state,
                              min_n: int = MIN_N) -> np.ndarray:
    """P of each case: the (run month, lead, state) frequency with >= ``min_n`` pairs, otherwise (or with a
    missing state) the unconditional (run month, lead) frequency; NaN only without any pair."""
    init = _utc(case_init)
    m = np.asarray(init.month)
    lead = np.asarray(case_lead, float).astype(int)
    s = np.asarray(case_state, float)
    t = table[table["event"] == event].set_index(["month", "lead_h", "state"])
    ku = t["k"].reindex(pd.MultiIndex.from_arrays([m, lead, np.full(len(m), UNCOND)])).to_numpy(float)
    nu = t["n"].reindex(pd.MultiIndex.from_arrays([m, lead, np.full(len(m), UNCOND)])).to_numpy(float)
    sk = np.where(np.isfinite(s), s, UNCOND - 1).astype(int)  # a missing state matches no row
    kc = t["k"].reindex(pd.MultiIndex.from_arrays([m, lead, sk])).to_numpy(float)
    nc = t["n"].reindex(pd.MultiIndex.from_arrays([m, lead, sk])).to_numpy(float)
    use_c = np.isfinite(s) & (np.nan_to_num(nc) >= min_n)
    with np.errstate(all="ignore"):
        return np.where(use_c, kc / nc, np.where(nu > 0, ku / nu, np.nan))


# --------------------------------------------------------------------------- secondary: phase-1 walk-forward
def _jan1(year: int) -> pd.Timestamp:
    return pd.Timestamp(year=int(year), month=1, day=1, tz="UTC")


def walk_forward_climatology_complete(times, events: pd.DataFrame, issue_years,
                                      years_back: int = YEARS_BACK) -> pd.DataFrame:
    """``awr.verify.walk_forward_climatology`` rebuilt from frozen tables with one cut per issue year
    (1 January 00 UTC): same layout, indexed by (issue_year, month, hour), one column per event plus
    ``n_<event>``.  Every label of the table of year Y is available before 1 January of Y."""
    out = []
    for y in sorted({int(v) for v in issue_years}):
        tab = wind_climatology_table(times, events, _jan1(y), years_back)
        res = None
        for e in events.columns:
            t = tab[tab["event"] == e].set_index(["month", "hour"])
            part = pd.DataFrame({e: np.where(t["n"] > 0, t["k"] / t["n"].where(t["n"] > 0, 1), np.nan),
                                 f"n_{e}": t["n"].astype(int)}, index=t.index)
            res = part if res is None else res.join(part, how="outer")
        res["issue_year"] = y
        out.append(res.reset_index())
    return pd.concat(out, ignore_index=True).set_index(["issue_year", "month", "hour"])


def walk_forward_persistence_complete(times, events: pd.DataFrame, case_init, case_lead,
                                      anchor_h: int = PERSIST_ANCHOR_H, years_back: int = YEARS_BACK,
                                      min_n: int = MIN_N) -> pd.DataFrame:
    """``awr.verify.walk_forward_persistence`` with complete pairs (plan 5.1, secondary; phase-1 erratum).

    Same inputs, same state (the observed event at D + ``anchor_h``, read from the same record) and the same
    fall-back; the only change is the table: for issue year Y it is :func:`wind_persistence_table` at the
    cut 1 January Y, so a pair whose label falls in Y (a run of the last days of December with a lead into
    January) is no longer counted for Y.  Returns one column per event, aligned with the cases."""
    ev = _events_frame(times, events)
    init = _utc(case_init)
    lead = np.asarray(case_lead, float).astype(int)
    state = ev.reindex(init + pd.Timedelta(hours=anchor_h)).to_numpy()
    out = np.full((len(init), ev.shape[1]), np.nan)
    for y in sorted({int(v) for v in init.year}):
        rows = np.flatnonzero(init.year == y)
        tab = wind_persistence_table(ev.index, ev.reset_index(drop=True), _jan1(y), np.unique(lead[rows]),
                                     anchor_h, years_back)
        for j, e in enumerate(ev.columns):
            out[rows, j] = wind_persistence_forecast(tab, e, init[rows], lead[rows], state[rows, j], min_n)
    return pd.DataFrame(out, columns=ev.columns)


# --------------------------------------------------------------------------- fog tables
def _fog_hist(nights: pd.DataFrame, event: str, cut, start) -> pd.DataFrame:
    c = _utc(cut)[0]
    idx = pd.DatetimeIndex(nights.index)
    keep = (nights["ok"].to_numpy(bool) & nights[event].notna().to_numpy()
            & np.asarray(idx >= _naive(start)[0]) & np.asarray(fog_label_avail(idx) <= c))
    return nights.loc[keep, [event]]


def fog_climatology_table(nights: pd.DataFrame, event: str, cut, start=CLIM_START) -> pd.DataFrame:
    """Frozen fog C: by calendar month, ``k`` nights with ``event`` among ``n`` usable nights from ``start``
    whose window is complete and available at ``cut``.  ``nights``: ``awr.fog.night_table``."""
    h = _fog_hist(nights, event, cut, start)
    out = h.groupby(h.index.month)[event].agg(k="sum", n="count").rename_axis("month").reset_index()
    out["n"] = out["n"].astype(int)
    return out.assign(event=event)[["event", "month", "k", "n"]]


def fog_persistence_table(nights: pd.DataFrame, state: pd.Series, event: str, k: int, cut,
                          start=CLIM_START) -> pd.DataFrame:
    """Frozen fog P: pairs (d, d + ``k``) whose target night is usable, from ``start`` and available at
    ``cut``, with a known state on day d (``state``: day-indexed, see :func:`fog_day_states`); by month of
    the target night and state.  Columns: event, night_k, month, state, k, n."""
    h = _fog_hist(nights, event, cut, start)
    st = pd.Series(state, dtype=float)
    st.index = _naive(st.index).normalize()
    s = st.reindex(h.index - pd.Timedelta(days=int(k))).to_numpy()
    g = pd.DataFrame({"month": h.index.month, "state": s, "y": h[event].to_numpy(float)}).dropna()
    out = g.groupby(["month", "state"])["y"].agg(k="sum", n="count").reset_index()
    out["state"] = out["state"].astype(int)
    out["n"] = out["n"].astype(int)
    return out.assign(event=event, night_k=int(k))[["event", "night_k", "month", "state", "k", "n"]]


def fog_climatology_forecast(clim: pd.DataFrame, target_nights) -> np.ndarray:
    tn = _naive(target_nights)
    t = clim.set_index("month")
    k, n = t["k"].reindex(tn.month).to_numpy(float), t["n"].reindex(tn.month).to_numpy(float)
    with np.errstate(all="ignore"):
        return np.where(n > 0, k / n, np.nan)


def fog_persistence_forecast(clim: pd.DataFrame, pers: pd.DataFrame, runs, k: int, case_state,
                             min_n: int = MIN_N) -> np.ndarray:
    """P of each run day R for night R + ``k``: the (target month, state) frequency with >= ``min_n``
    pairs, otherwise (or with a missing state) C of the target month."""
    tn = _naive(runs).normalize() + pd.Timedelta(days=int(k))
    out = fog_climatology_forecast(clim, tn)
    s = np.asarray(case_state, float)
    t = pers[pers["night_k"] == int(k)].set_index(["month", "state"])
    sk = np.where(np.isfinite(s), s, -9).astype(int)
    key = pd.MultiIndex.from_arrays([tn.month, sk])
    kc, nc = t["k"].reindex(key).to_numpy(float), t["n"].reindex(key).to_numpy(float)
    use = np.isfinite(s) & (np.nan_to_num(nc) >= min_n)
    with np.errstate(all="ignore"):
        return np.where(use, kc / nc, out)


# --------------------------------------------------------------------------- states, read as of the issue
class FrameReader:
    """In-memory reader with the ``AsofReader`` rule (``valid + lat <= t_cut``): for tests and for the
    airports outside the custody.  ``reports``: at least a ``valid`` column (UTC)."""

    def __init__(self, reports: pd.DataFrame, lat: pd.Timedelta = LAT_METAR):
        r = reports.copy()
        r["valid"] = _utc(r["valid"])
        self.reports, self.lat = r.sort_values("valid", kind="stable", ignore_index=True), lat

    def metar(self, icao: str, t_cut) -> pd.DataFrame:
        limit = _utc(t_cut)[0] - self.lat
        return self.reports[self.reports["valid"] <= limit].reset_index(drop=True)


def _read_asof(reader, icao: str, t_cut: pd.DatetimeIndex) -> tuple[pd.DataFrame, pd.Timedelta]:
    """One read at the latest cut (``AsofReader`` decides whether the custody is needed and refuses it
    without the opening order); each case is then sliced with its own cut by the caller."""
    lat = getattr(reader, "lat", LAT_METAR)
    rep = reader.metar(icao, t_cut.max())
    rep = rep.copy()
    rep["valid"] = _utc(rep["valid"])
    return rep.sort_values("valid", kind="stable", ignore_index=True), lat


def _check_avail(avail_assumed: pd.DatetimeIndex, case_avail: pd.DatetimeIndex, what: str) -> None:
    a = avail_assumed.asi8
    bad = (a != pd.NaT.value) & (a > case_avail.asi8)
    if bad.any():
        raise CustodyError(f"{what}: {int(bad.sum())} cases consume a report after their availability")


def fog_day_states(reports: pd.DataFrame, events: Iterable[str], days, cutoff_h: float = FOG_CUTOFF_H,
                   lat: pd.Timedelta = LAT_METAR) -> pd.DataFrame:
    """Fog persistence state of each day R: the event among the reports of night R with observation time
    in [R 00, R + ``cutoff_h``) (strictly before the cut-off, plan 2.3); NaN without such a report.
    ``reports``: ``valid`` plus one boolean column per event.  Also ``obs_time_max`` (the latest report of
    the window) and ``avail_assumed``."""
    d = _utc(pd.DatetimeIndex(pd.to_datetime(days))).normalize()
    t = _utc(reports["valid"]).asi8
    lo = np.searchsorted(t, d.asi8, side="left")
    hi = np.searchsorted(t, (d + pd.Timedelta(hours=cutoff_h)).asi8, side="left")  # strictly before
    has = hi > lo
    out = pd.DataFrame(index=pd.Index(d.tz_localize(None), name="day"))
    for e in events:
        cs = np.concatenate([[0.0], np.cumsum(reports[e].fillna(False).astype(float).to_numpy())])
        out[f"state_{e}"] = np.where(has, (cs[hi] - cs[lo]) > 0, np.nan).astype(float)
    last = np.where(has, t[np.maximum(hi - 1, 0)] if len(t) else pd.NaT.value, pd.NaT.value)
    otm = pd.DatetimeIndex(pd.to_datetime(last, utc=True))
    out["obs_time_max"] = otm
    out["avail_assumed"] = otm + lat
    return out


def fog_parse(site: str) -> Callable[[pd.DataFrame], pd.DataFrame]:
    """``valid, metar`` -> ``valid`` + parsed fields + per-report fog events (``awr.fog`` parser; the
    reconstructed ISD reports are dropped as in ``awr.fog.read_metar``)."""

    def parse(df: pd.DataFrame) -> pd.DataFrame:
        df = df[~df["metar"].fillna("").str.contains("IEM_DS3505", regex=False)]
        df = df.drop_duplicates(["valid", "metar"]).sort_values("valid", kind="stable", ignore_index=True)
        rep = pd.concat([df[["valid"]], parse_reports(df["metar"].to_numpy()).reset_index(drop=True)], axis=1)
        return pd.concat([rep, report_events(rep, site)], axis=1)

    return parse


def fog_state_asof(reader, icao: str, run_days, events: Iterable[str],
                   parse: Callable[[pd.DataFrame], pd.DataFrame], cutoff_h: float = FOG_CUTOFF_H) -> pd.DataFrame:
    """Fog P state of each run day R read through ``reader`` as of R + ``cutoff_h`` + LAT_METAR, keeping
    the reports with observation time < R + ``cutoff_h`` (plan 2.3).  Checks ``avail_assumed`` <= R + 07:40."""
    d = _utc(pd.DatetimeIndex(pd.to_datetime(run_days))).normalize().unique().sort_values()
    rep, lat = _read_asof(reader, icao, d + pd.Timedelta(hours=cutoff_h) + LAT_METAR)
    out = fog_day_states(parse(rep), list(events), d, cutoff_h, lat)
    _check_avail(pd.DatetimeIndex(out["avail_assumed"]), d + pd.Timedelta(hours=FOG_AVAIL_H), f"fog state {icao}")
    return out


def wind_state_asof(reader, icao: str, run_days,
                    events_fn: Callable[[pd.DataFrame, pd.DatetimeIndex], pd.DataFrame],
                    events: Iterable[str], anchor_h: int = PERSIST_ANCHOR_H) -> pd.DataFrame:
    """Wind P state of each run day D: the observed events at D + ``anchor_h`` computed by
    ``events_fn(reports, times)`` (e.g. ``awr.crosswind.observed_series`` bound to a site) on the reports
    read as of D + ``anchor_h`` + 10 min + LAT_METAR and inside (anchor - 3 h - 10 min, anchor + 10 min],
    the only reports the observed state can use (plan 2.3).  Checks ``avail_assumed`` <= D + 07:40."""
    events = list(events)
    d = _utc(pd.DatetimeIndex(pd.to_datetime(run_days))).normalize().unique().sort_values()
    anchor = d + pd.Timedelta(hours=anchor_h)
    t_cut = anchor + OBS_TOL + LAT_METAR
    rep, lat = _read_asof(reader, icao, t_cut)
    t = rep["valid"].to_numpy("datetime64[ns]") if len(rep) else np.array([], "datetime64[ns]")
    lo = np.searchsorted(t, (anchor - GUST_WINDOW - OBS_TOL).tz_localize(None).to_numpy("datetime64[ns]"), "right")
    hi = np.searchsorted(t, (t_cut - lat).tz_localize(None).to_numpy("datetime64[ns]"), "right")
    st = np.full((len(d), len(events)), np.nan)
    otm = np.full(len(d), pd.NaT.value, dtype=np.int64)
    for i in range(len(d)):
        if hi[i] <= lo[i]:
            continue
        part = rep.iloc[lo[i]:hi[i]]
        res = events_fn(part.reset_index(drop=True), pd.DatetimeIndex([anchor[i]]))
        st[i] = res[events].to_numpy(float)[0]
        otm[i] = part["valid"].iloc[-1].value
    out = pd.DataFrame(st, columns=[f"state_{e}" for e in events], index=pd.Index(d.tz_localize(None), name="day"))
    otm_idx = pd.DatetimeIndex(pd.to_datetime(otm, utc=True))
    out["obs_time_max"] = otm_idx
    out["avail_assumed"] = otm_idx + lat
    _check_avail(pd.DatetimeIndex(out["avail_assumed"]), d + pd.Timedelta(hours=WIND_AVAIL_H), f"wind state {icao}")
    return out


# --------------------------------------------------------------------------- builders (one cut)
def wind_label_times(cut, years_back: int = YEARS_BACK) -> pd.DatetimeIndex:
    """3-hourly valid times of the window of ``cut`` (plus the last 72 h, so the pairs can be checked)."""
    start, end = wind_window(cut, years_back)
    return pd.date_range(start, end + pd.Timedelta(hours=max(WIND_LEADS)), freq="3h", inclusive="left")


def build_wind_tables(reader, icao: str, cut, events_fn, events: Iterable[str],
                      leads: Iterable[int] = WIND_LEADS, years_back: int = YEARS_BACK) -> dict[str, pd.DataFrame]:
    """C and P of one airport at one cut, from the reports read as of the cut (``reader.metar(icao, cut)``:
    for a cut on or before 2025-01-01 the development part only).  ``events_fn(reports, times)`` gives the
    0/1/NaN events at ``times`` (column ``valid_time`` plus one column per event)."""
    events = list(events)
    rep = reader.metar(icao, _utc(cut)[0])
    times = wind_label_times(cut, years_back)
    obs = events_fn(rep, times)
    tt, ev = obs["valid_time"], obs[events]
    return {"C": wind_climatology_table(tt, ev, cut, years_back),
            "P": wind_persistence_table(tt, ev, cut, leads, years_back=years_back)}


def build_fog_tables(reader, icao: str, cut, events: Iterable[str], parse=None, ks: Iterable[int] = (1, 2),
                     start=CLIM_START) -> dict[str, pd.DataFrame]:
    """C and P (N1 and N2) of one airport at one cut from the reports read as of the cut."""
    parse = parse or fog_parse(icao)
    events = list(events)
    rep = parse(reader.metar(icao, _utc(cut)[0]))
    nights = night_table(rep, icao)
    st = fog_day_states(rep, events, nights.index)
    out = {}
    for e in events:
        out[f"C_{e}"] = fog_climatology_table(nights, e, cut, start)
        out[f"P_{e}"] = pd.concat([fog_persistence_table(nights, st[f"state_{e}"], e, k, cut, start) for k in ks],
                                  ignore_index=True)
    return out


# --------------------------------------------------------------------------- hashes
def table_sha256(df: pd.DataFrame) -> str:
    """SHA-256 of a table in a canonical form: rows sorted by every column, CSV with 17 significant digits."""
    t = df.sort_values(list(df.columns), kind="stable", ignore_index=True)
    text = t.to_csv(index=False, float_format="%.17g", lineterminator="\n")
    return hashlib.sha256(text.encode()).hexdigest()


def frozen_entry(tables: dict[str, pd.DataFrame], cut, icao: str) -> dict:
    """The ``frozen_choices.json`` record of one airport and cut: SHA-256 and row count of each table."""
    return {"icao": icao, "cut": _utc(cut)[0].isoformat(),
            "tables": {k: {"sha256": table_sha256(v), "rows": len(v)} for k, v in sorted(tables.items())}}
