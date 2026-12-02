"""Wind events of the phase-7 airports (plan v4, sections 4.1-4.3): one event per airport.

``awr.crosswind.member_quantities`` consults ``PREFERENTIAL[site]``, which only has LEMD and LEMG, so
it cannot serve the ten new airports.  This module is the adapter: it reads the AIP runway ends of
``awr/data/runways_spain.json`` and applies the per-header formulas of section 4.2 to each METAR report
or ensemble member BEFORE anything is aggregated.  It does not import or modify ``awr.crosswind``'s
``PREFERENTIAL`` or ``awr.runways``' ``RUNWAYS`` (it only reuses the pure helpers ``wind_components``,
``uv_to_speed_dir``, ``exceed_fraction`` and ``pooled_probability``).

Event kinds (``WindEventSpec.kind``):

* ``aip``: criterion of the AIP.  Per report or member, XW = max over the configuration's ends of the
  crosswind and TW = max of the tailwind; event = ``XW > xw_limit`` or ``TW > tw_limit`` (``>=`` when
  ``inclusive``).  Without crosswind limit in the AIP only the tailwind part exists.
* ``common``: common indicator 20/10 (or 15/10).  Event = NO usable end has ``xw_e < xw`` and
  ``tw_e < tw`` at the same time (the SAME end must meet both limits).
* ``axis``: best-axis crosswind >= limit (``E2_<t>`` of the frozen code).  Not used by the new airports;
  it exists so that the test can show the adapter reproduces the frozen LEMD/LEMG events bit by bit.

Speed is the gust speed g (``max(gust, mean wind)``, the mean wind when there is no gust group) except
in the secondary LEIB tail-wind event, which uses the mean wind.  Variable or direction-less wind sets
xw_e = tw_e = g on every end (the conservative rule of the frozen code); ``novrb`` excludes those reports.

Observation: the event at valid time t is 1 if ANY report of (t - 3 h, t] has the indicator, and the
label is missing with fewer than 4 reports in the window (``awr.crosswind.observed_series``).
Forecast: fraction of members with the indicator; IFS and GEFS pooled, every member weighing the same.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from awr.crosswind import MS_TO_KT, exceed_fraction, pooled_probability, uv_to_speed_dir
from awr.runways import wind_components

REPO_ROOT = Path(__file__).resolve().parent.parent
RUNWAYS_JSON = Path(__file__).resolve().parent / "data" / "runways_spain.json"
E4_PATH = REPO_ROOT / "results" / "phase7" / "g0" / "event_assignment.csv"

WINDOW_H = 3  # observation window (t - 3 h, t]
MIN_REPORTS = 4  # fewer reports in the window: the label is missing and the case does not exist
TIE_KT = 0.05  # best-axis tie tolerance of ``awr.runways.best_runway_crosswind``
TZ = "Europe/Madrid"
COMMON_TW_KT = 10.0
BEARING_TOL_DEG = 0.1  # the plan's table must agree with the JSON within this, or we stop (plan 4.1)
PLAN_BEARINGS = {  # (icao, ends) -> true bearings printed in the plan's table (4.1)
    ("LEBL", ("24L", "24R")): 245.6,
    ("LEBL", ("02",)): 19.0,
    ("LEBL", ("06R",)): 65.6,
    ("LEPA", ("24L", "24R")): 238.6,
    ("LEIB", ("24",)): 242.1,
}


# =========================================================================== specification
@dataclass(frozen=True)
class WindEventSpec:
    """One wind event of one airport (see the module docstring)."""

    icao: str
    event_id: str
    kind: str  # aip | common | axis
    bearings: tuple[float, ...]  # true bearings of the ends the event looks at
    xw_limit: float | None = None
    tw_limit: float | None = None
    inclusive: bool = False  # aip / axis: ``>=`` instead of ``>``
    use_mean_speed: bool = False  # tail wind with the mean wind (secondary LEIB event)
    local_window: tuple[int, int] | None = None  # [lo, hi) local hours (wraps over midnight when lo > hi)
    tz: str = TZ

    def __post_init__(self):
        if self.kind not in ("aip", "common", "axis"):
            raise ValueError(f"unknown event kind {self.kind!r}")
        if self.kind == "common" and (self.xw_limit is None or self.tw_limit is None):
            raise ValueError("the common indicator needs both limits")
        if self.kind == "axis" and self.xw_limit is None:
            raise ValueError("the axis event needs a crosswind limit")
        if self.kind == "aip" and self.xw_limit is None and self.tw_limit is None:
            raise ValueError("an AIP event needs at least one limit")


@lru_cache(maxsize=4)
def _load_runways(path: str = str(RUNWAYS_JSON)) -> dict:
    return json.loads(Path(path).read_text())


def load_runways(path: Path | str = RUNWAYS_JSON) -> dict:
    """The AIP runway JSON (``awr/data/runways_spain.json``), cached."""
    return _load_runways(str(path))


def runway_ends(icao: str, runways: dict | None = None) -> pd.DataFrame:
    """Runway ends of an airport: designator, true bearing and whether usable for landing.  An end is
    unusable only if the AIP remark says ``Not available for landing`` (today: LEBL 20).  A displaced
    threshold does not remove an end (plan 4.2)."""
    rw = runways or load_runways()
    rows = []
    for e in rw["airports"][icao]["ad_2_12"]["ends"]:
        blocked = any(re.search(r"not available for landing", r, re.I) for r in e.get("remarks", []))
        rows.append({"designator": e["designator"], "bearing": float(e["true_bearing_deg"]), "usable": not blocked})
    return pd.DataFrame(rows)


def _bearings(icao: str, names: tuple[str, ...], runways: dict | None) -> tuple[float, ...]:
    ends = runway_ends(icao, runways).set_index("designator")["bearing"]
    out = tuple(float(ends[n]) for n in names)
    # the plan's table is checked against the JSON; the JSON rules (plan 4.1: "si no coinciden, se para")
    for (ic, nm), brg in PLAN_BEARINGS.items():
        if ic == icao and nm == names:
            worst = max(abs(b - brg) for b in out)
            if worst > BEARING_TOL_DEG:
                raise ValueError(f"{icao} {names}: JSON bearings {out} differ from the plan's {brg} by {worst:.2f} deg")
    return out


def usable_bearings(icao: str, runways: dict | None = None) -> tuple[float, ...]:
    ends = runway_ends(icao, runways)
    return tuple(float(b) for b in ends.loc[ends["usable"], "bearing"])


def event_ids(icao: str) -> tuple[str, ...]:
    """Event ids defined for ``icao`` (E4 names), principal first."""
    if icao == "LEBL":
        return ("aip_lebl_dia", "aip_lebl_noche", "comun_20_10", "comun_15_10")
    if icao == "LEPA":
        return ("aip_lepa_cola", "comun_20_10", "comun_15_10")
    if icao == "LEIB":
        return ("aip_leib_cola", "aip_leib_cola_medio", "comun_20_10", "comun_15_10")
    return ("comun_20_10", "comun_15_10")


def event_spec(icao: str, event_id: str, runways: dict | None = None) -> WindEventSpec:
    """The event ``event_id`` of airport ``icao`` (plan 4.1 table and secondaries)."""
    if event_id not in event_ids(icao):
        raise KeyError(f"{icao}: no event {event_id!r} (defined: {event_ids(icao)})")
    if event_id in ("comun_20_10", "comun_15_10"):
        xw = 20.0 if event_id == "comun_20_10" else 15.0
        return WindEventSpec(icao, event_id, "common", usable_bearings(icao, runways), xw, COMMON_TW_KT)
    if event_id == "aip_lebl_dia":  # day configuration: West parallel (24L, 24R), 07-23 local
        return WindEventSpec(icao, event_id, "aip", _bearings(icao, ("24L", "24R"), runways), 20.0, 10.0,
                             False, False, (7, 23))
    if event_id == "aip_lebl_noche":  # night configuration: North intersecting (02, 06R), 23-07 local
        return WindEventSpec(icao, event_id, "aip", _bearings(icao, ("02",), runways) + _bearings(icao, ("06R",), runways),
                             20.0, 10.0, False, False, (23, 7))
    if event_id == "aip_lepa_cola":
        return WindEventSpec(icao, event_id, "aip", _bearings(icao, ("24L", "24R"), runways), None, 10.0)
    if event_id == "aip_leib_cola":
        return WindEventSpec(icao, event_id, "aip", _bearings(icao, ("24",), runways), None, 5.0)
    if event_id == "aip_leib_cola_medio":
        return WindEventSpec(icao, event_id, "aip", _bearings(icao, ("24",), runways), None, 5.0, False, True)
    raise KeyError(event_id)  # pragma: no cover


def effective_event(icao: str, assignment: Path | str = E4_PATH, runways: dict | None = None) -> WindEventSpec | None:
    """The effective event of ``icao`` from the E4 deliverable (``event_assignment.csv``); ``None`` when the
    reserve chain ended in ``n/r``."""
    e4 = pd.read_csv(assignment).set_index("icao")
    eid = str(e4.loc[icao, "evento_efectivo"])
    return None if eid == "nr" else event_spec(icao, eid, runways)


def in_local_window(valid_time, spec: WindEventSpec) -> np.ndarray:
    """True where the valid time (UTC) lies in the spec's local-hour window ([lo, hi), wrapping at midnight)."""
    vt = pd.DatetimeIndex(pd.to_datetime(np.asarray(valid_time).ravel(), utc=True))
    if spec.local_window is None:
        return np.ones(np.shape(valid_time), dtype=bool)
    lo, hi = spec.local_window
    h = np.asarray(vt.tz_convert(spec.tz).hour)
    m = (h >= lo) & (h < hi) if lo < hi else (h >= lo) | (h < hi)
    return m.reshape(np.shape(valid_time))


# =========================================================================== per report / per member
def _components(g, d, bearings, vrb=None):
    """Per case x per end: crosswind |.| and tailwind (kt) of speed ``g`` from direction ``d`` (deg true).
    Variable or missing direction (``vrb`` true, or non-finite ``d``): both equal ``g`` on every end."""
    g = np.asarray(g, float)
    d = np.asarray(d, float)
    shape = np.broadcast(g, d).shape
    brg = np.asarray(bearings, float).reshape((-1,) + (1,) * len(shape))
    hw, xw = wind_components(g[None, ...], np.where(np.isfinite(d), d, 0.0)[None, ...], brg)
    hw, xw = np.asarray(hw, float), np.asarray(xw, float)
    tw = np.maximum(-hw, 0.0)
    if vrb is not None:
        v = np.asarray(vrb, bool)[None, ...] & np.isfinite(g)[None, ...]
        xw, tw = np.where(v, g[None, ...], xw), np.where(v, g[None, ...], tw)
    return xw, tw


def _best_axis_crosswind(g, d, bearings, vrb=None):
    """Best-axis crosswind: the end with the smallest crosswind, ties within ``TIE_KT`` going to the larger
    headwind (the rule of ``awr.runways.best_runway_crosswind``); ``g`` where ``vrb``; NaN without speed/direction."""
    g = np.asarray(g, float)
    d = np.asarray(d, float)
    hw, xw = [], []
    for b in bearings:
        h, x = wind_components(g, np.where(np.isfinite(d), d, 0.0), b)
        hw.append(np.asarray(h, float))
        xw.append(np.asarray(x, float))
    hw, xw = np.stack(hw), np.stack(xw)
    xmin = xw.min(axis=0)
    tied = xw <= xmin + TIE_KT
    idx = np.where(tied, hw, -np.inf).argmax(axis=0)
    best = np.take_along_axis(xw, idx[None, ...], axis=0)[0]
    best = np.where(np.isfinite(g) & np.isfinite(d), best, np.nan)
    if vrb is not None:
        best = np.where(np.asarray(vrb, bool) & np.isfinite(g), g, best)
    return best


def indicator(spec: WindEventSpec, g, d, vrb=None) -> np.ndarray:
    """Event indicator (float 1/0, NaN where the speed is not finite) of speed ``g`` (kt) from direction ``d``
    (deg true) for one event.  ``vrb``: variable wind or no direction (conservative rule)."""
    g = np.asarray(g, float)
    d = np.asarray(d, float)
    if spec.kind == "axis":
        x = _best_axis_crosswind(g, d, spec.bearings, vrb)
        ev = (x >= spec.xw_limit) if spec.inclusive else (x > spec.xw_limit)
        return np.where(np.isfinite(x), ev.astype(float), np.nan)
    xw, tw = _components(g, d, spec.bearings, vrb)
    if spec.kind == "common":
        ev = ~((xw < spec.xw_limit) & (tw < spec.tw_limit)).any(axis=0)
        return np.where(np.isfinite(g) & (np.isfinite(d) | (np.asarray(vrb, bool) if vrb is not None else False)),
                        ev.astype(float), np.nan)
    cmp = (lambda a, lim: a >= lim) if spec.inclusive else (lambda a, lim: a > lim)
    ev = np.zeros(np.shape(xw)[1:], dtype=bool)
    if spec.xw_limit is not None:
        ev |= cmp(xw.max(axis=0), spec.xw_limit)
    if spec.tw_limit is not None:
        ev |= cmp(tw.max(axis=0), spec.tw_limit)
    ok = np.isfinite(g) & (np.isfinite(d) | (np.asarray(vrb, bool) if vrb is not None else False))
    return np.where(ok, ev.astype(float), np.nan)


# =========================================================================== observations
def clean_reports(metar: pd.DataFrame) -> pd.DataFrame:
    """Reports as ``awr.crosswind.metar_quantities`` takes them: wind speed present, one report per instant
    (the last), sorted.  Adds the mean speed ``s``, the gust speed ``g = max(gust, mean wind)`` and ``vrb``
    (variable wind or no direction)."""
    m = metar.loc[metar["sknt"].notna(), ["valid", "drct", "sknt", "gust", "is_vrb"]].copy()
    m = m.drop_duplicates("valid", keep="last").sort_values("valid").reset_index(drop=True)
    spd = m["sknt"].to_numpy(float)
    m["s"] = spd
    m["g"] = np.fmax(m["gust"].to_numpy(float), spd)
    m["vrb"] = m["is_vrb"].to_numpy(bool) | ~np.isfinite(m["drct"].to_numpy(float))
    return m


def report_indicator(spec: WindEventSpec, reports: pd.DataFrame) -> np.ndarray:
    """Per-report indicator of ``spec`` on ``clean_reports`` output."""
    g = reports["s"] if spec.use_mean_speed else reports["g"]
    return indicator(spec, g.to_numpy(float), reports["drct"].to_numpy(float), reports["vrb"].to_numpy(bool))


def observed_labels(
    metar: pd.DataFrame,
    spec: WindEventSpec,
    times,
    min_reports: int = MIN_REPORTS,
    novrb: bool = False,
) -> pd.DataFrame:
    """Observed label of ``spec`` at the valid ``times`` (UTC, 3-hourly): 1 if any report of
    (t - 3 h, t] has the indicator, 0 if none, NaN with fewer than ``min_reports`` reports (``novrb``: with
    fewer than that many reports that have a direction, and the others are left out).  Outside the spec's
    local window the label is NaN.  Index = ``times``; columns ``n_reports``, ``label``."""
    rep = clean_reports(metar)
    times = pd.DatetimeIndex(times)
    if novrb:
        rep = rep.loc[~rep["vrb"]]
    ev = report_indicator(spec, rep) if len(rep) else np.array([])
    wend = rep["valid"].dt.ceil(f"{WINDOW_H}h")
    g = pd.DataFrame({"wend": wend.to_numpy(), "ev": ev}).groupby("wend")["ev"].agg(["max", "size"])
    g = g.reindex(times)
    n = g["size"].fillna(0).to_numpy(int)
    lab = np.where(n >= min_reports, g["max"].to_numpy(float), np.nan)
    lab = np.where(in_local_window(times.to_numpy(), spec), lab, np.nan)
    return pd.DataFrame({"n_reports": n, "label": lab}, index=times)


def observed_table(metar: pd.DataFrame, specs, times, tol_min: int = 10) -> pd.DataFrame:
    """What the A0 procedure needs from the observations at the valid ``times``: ``obs_speed`` (the report
    nearest to the valid time within +-``tol_min`` min), ``obs_gust`` (the maximum gust speed of the window
    with at least 4 reports, NaN otherwise), the report count and one label column per spec
    (``<event_id>`` and ``<event_id>_novrb``).  Same definitions as ``awr.crosswind.observed_series``."""
    rep = clean_reports(metar)
    times = pd.DatetimeIndex(times).sort_values().unique()
    out = pd.DataFrame({"valid_time": times})
    near = pd.merge_asof(
        out,
        rep[["valid", "s"]].rename(columns={"valid": "obs_time"}),
        left_on="valid_time", right_on="obs_time", direction="nearest",
        tolerance=pd.Timedelta(minutes=tol_min),
    )
    out["obs_speed"] = near["s"].to_numpy(float)
    wend = rep["valid"].dt.ceil(f"{WINDOW_H}h")
    g = rep.assign(wend=wend).groupby("wend").agg(n_reports=("g", "size"), gspd=("g", "max")).reindex(times)
    ok = g["n_reports"].fillna(0).to_numpy() >= MIN_REPORTS
    out["n_reports"] = g["n_reports"].fillna(0).to_numpy(int)
    out["obs_gust"] = np.where(ok, g["gspd"].to_numpy(float), np.nan)
    for s in specs:
        out[s.event_id] = observed_labels(metar, s, times)["label"].to_numpy()
        out[f"{s.event_id}_novrb"] = observed_labels(metar, s, times, novrb=True)["label"].to_numpy()
    return out


# =========================================================================== members
def member_speed_dir(u, v, gust=None, speed_factor=1.0, gust_factor=1.0):
    """``(mean speed, gust speed, direction)`` per member in kt and degrees true.  Gust speed =
    ``max(gust, mean speed)``, defined only where gust AND vector wind are finite (NaN otherwise); ``None``
    gust gives NaN.  The correction factors multiply the speeds, not the direction."""
    speed, direction = uv_to_speed_dir(u, v)
    speed = speed * np.asarray(speed_factor, dtype=float)
    if gust is None:
        return speed, np.full(np.shape(speed), np.nan), direction
    gk = np.asarray(gust, dtype=float) * MS_TO_KT * np.asarray(gust_factor, dtype=float)
    ok = np.isfinite(gk) & np.isfinite(speed) & np.isfinite(direction)
    return speed, np.where(ok, np.fmax(gk, speed), np.nan), direction


def member_indicator(spec: WindEventSpec, u, v, gust, speed_factor=1.0, gust_factor=1.0) -> np.ndarray:
    """Per-member event indicator (float 1/0, NaN where undefined) from u, v (m/s) and gust (m/s)."""
    speed, gspd, direction = member_speed_dir(u, v, gust, speed_factor, gust_factor)
    return indicator(spec, speed if spec.use_mean_speed else gspd, direction)


def case_counts(cases: pd.DataFrame, arrs: dict, spec: WindEventSpec, sf=None, gf=None, chunk: int = 3000) -> pd.DataFrame:
    """Per-case member counts ``k_<id>`` (exceeding) and ``n_<id>`` (valid members), plus the ensemble-mean
    speed and gust speed the correction needs.  Same layout as ``awr.pipeline.case_counts``; ``cases`` has
    ``valid_time``, ``arrs`` holds the case x member arrays ``u10``, ``v10`` and ``gust``."""
    nc = len(cases)
    sf = np.ones(nc) if sf is None else np.asarray(sf, float)
    gf = np.ones(nc) if gf is None else np.asarray(gf, float)
    mask = in_local_window(cases["valid_time"].to_numpy(), spec)
    k, n = np.full(nc, np.nan), np.full(nc, np.nan)
    ms, mg = np.full(nc, np.nan), np.full(nc, np.nan)
    gust = arrs.get("gust")
    for s in range(0, nc, chunk):
        sl = slice(s, min(s + chunk, nc))
        speed, gspd, direction = member_speed_dir(arrs["u10"][sl], arrs["v10"][sl], None if gust is None else gust[sl],
                                                  sf[sl, None], gf[sl, None])
        ev = indicator(spec, speed if spec.use_mean_speed else gspd, direction)
        ev = np.where(mask[sl, None], ev, np.nan)
        k[sl], n[sl] = np.nansum(ev, axis=1), np.isfinite(ev).sum(axis=1)
        ms[sl] = np.nanmean(speed, axis=1)
        if gust is not None:
            with np.errstate(all="ignore"):
                mg[sl] = np.nanmean(gspd, axis=1)
    return pd.DataFrame({f"k_{spec.event_id}": k, f"n_{spec.event_id}": n, "mean_speed": ms, "mean_gspd": mg})


def pooled_forecast(k_by_model: dict[str, np.ndarray], n_by_model: dict[str, np.ndarray],
                    models=("ifs", "gefs")) -> np.ndarray:
    """IFS + GEFS pooled probability, every member weighing the same.  A case needs ALL ``models`` (NaN
    otherwise), as the phase-1 ``p_pool`` columns."""
    ks = [np.asarray(k_by_model[m], float) for m in models]
    ns = [np.asarray(n_by_model[m], float) for m in models]
    both = np.ones(np.shape(ks[0]), bool)
    for k, n in zip(ks, ns):
        with np.errstate(all="ignore"):
            both &= np.isfinite(np.where(n > 0, k / n, np.nan))
    return np.where(both, pooled_probability(ks, ns), np.nan)


def member_fraction(ev_members: np.ndarray, axis: int = -1):
    """``(fraction of members exceeding, number of valid members)`` (re-export of the frozen helper)."""
    return exceed_fraction(ev_members, axis=axis)
