"""Crosswind and preferential-configuration events for LEMD and LEMG (phase 1).

Pure, vectorised functions: arrays in, arrays out, no I/O. Units: knots and degrees
TRUE (direction the wind blows FROM, as in METAR). Runway geometry comes from
``awr.runways`` (AIP AD 2.12 true bearings).

Events (see ``docs/crosswind.md`` for the operational meaning):

* ``E1_<t>``: best-AXIS crosswind of the sustained wind >= t kt (t = 15/20/25): the
  geometric minimum crosswind over all runway axes, regardless of runway role or
  tailwind (a lower bound of the crosswind on the runway actually in use).
* ``E2_<t>``: same with the gust speed, combined with the mean wind direction.
* ``E3``: the AIP AD 2.20 wind criterion for keeping the preferential configuration is
  exceeded: tailwind 10 kt and/or crosswind 20 kt, gusts included, on any of the E3 ends.
  LEMD north: any of the four daytime ends, arrivals 32L/32R and departures 36L/36R
  (07-23 LT; the 23-07 LT north variant, arr 32R / dep 36L, has practically the same
  bearings). LEMG south: runway 13, used in both the two-runway variant (arr 12 /
  dep 13) and the one-runway variant (13 for both), so losing 12 alone is NOT losing
  the south configuration. This is the AIP wind criterion, not an observed runway change:
  no runway-configuration logs are used.
* ``E3_2rwy`` (LEMG only, NaN at LEMD): the same criterion on all ends of the two-runway
  south variant (12 and 13).
* ``E3b``: a change "may be considered": tailwind from 7 kt on the E3 ends (or E3).

Threshold operators are a modelling reading of the AIP wording (see ``PREFERENTIAL``):
LEMD keeps the configuration "until wind components are produced, including 10 kt
[...] of tailwind and/or 20 kt crosswind" -> criterion exceeded when a component REACHES the
value (>=). LEMG maintains it "for wind components, including gusts, of up to 10 kt
tailwind and/or 20 kt crosswind" -> 10/20 kt still keep it, exceeded only ABOVE (>).
"Changing may be considered from a tailwind of 7 kt" -> >= 7 at both. E1/E2 use >=.
Because runway bearings are not multiples of 10 deg and METAR directions are, a
component from a reported direction does not equal a threshold exactly; the VRB /
missing-direction rule sets the components to the (integer) speed, so equality is
possible there. The pipeline counts the scored pairs the opposite operator would change.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from awr.runways import RUNWAYS, best_runway_crosswind, wind_components

MS_TO_KT = 3600.0 / 1852.0  # 1 kt = 1852 m per 3600 s
XW_THRESHOLDS = (15, 20, 25)
EVENTS = tuple(f"E1_{t}" for t in XW_THRESHOLDS) + tuple(f"E2_{t}" for t in XW_THRESHOLDS) + ("E3", "E3b", "E3_2rwy")
GUST_EVENTS = tuple(e for e in EVENTS if not e.startswith("E1"))


@dataclass(frozen=True)
class PreferentialConfig:
    """Preferential runway configuration of one airport (AIP AD 2.20)."""

    name: str
    arrivals: tuple[str, ...]
    departures: tuple[str, ...]
    crosswind_kt: float = 20.0
    tailwind_kt: float = 10.0
    tailwind_consider_kt: float = 7.0
    inclusive: bool = True  # True: exceeded when component >= limit; False: when > limit
    local_window: tuple[int, int] | None = None  # [start, end) local hours, None = always
    tz: str = "Europe/Madrid"
    core: tuple[str, ...] | None = None  # ends used by EVERY variant (None = all ends)

    @property
    def ends(self) -> tuple[str, ...]:
        """All ends of the (largest) preferential variant."""
        return tuple(dict.fromkeys(self.arrivals + self.departures))

    @property
    def core_ends(self) -> tuple[str, ...]:
        """Ends the E3 criterion is evaluated on (present in every variant)."""
        return self.core or self.ends

    @property
    def has_variants(self) -> bool:
        return set(self.core_ends) != set(self.ends)

    def bearings(self, site: str, which: str = "core") -> np.ndarray:
        by_name = {e.designator: e.true_bearing_deg for e in RUNWAYS[site]}
        names = self.core_ends if which == "core" else self.ends
        return np.array([by_name[d] for d in names], dtype=float)


PREFERENTIAL: dict[str, PreferentialConfig] = {
    # AIP AD 2-LEMD 2.20: 0700-2300 LT north = arr 32L/32R, dep 36L/36R; 2300-0700 LT
    # north = arr 32R, dep 36L (same two bearings, 322.2 and 359.8 deg). Scored 07-23 LT.
    "LEMD": PreferentialConfig("north", ("32L", "32R"), ("36L", "36R"), inclusive=True, local_window=(7, 23)),
    # AIP AD 2-LEMG 2.20: south (preferential) = two runways arr 12 / dep 13, or one runway
    # 13 for both. Runway 13 is in every south variant -> E3 core; 12+13 -> E3_2rwy.
    "LEMG": PreferentialConfig("south", ("12",), ("13",), inclusive=False, local_window=None, core=("13",)),
}


# --------------------------------------------------------------------------- basics
def uv_to_speed_dir(u, v):
    """Wind components (m/s, east/north) -> (speed kt, direction FROM deg true in [0, 360)).

    Calm (u = v = 0) returns direction 0. NaN propagates.
    """
    u = np.asarray(u, dtype=np.float64)
    v = np.asarray(v, dtype=np.float64)
    speed = np.hypot(u, v) * MS_TO_KT
    direction = np.mod(np.degrees(np.arctan2(-u, -v)), 360.0)
    direction = np.where(np.isclose(direction, 360.0), 0.0, direction)
    return speed, direction


def best_crosswind(speed, direction, site: str, vrb=None):
    """Best-AXIS crosswind (kt): the minimum crosswind over all runway ends of ``site``,
    regardless of runway role or tailwind (geometry only).

    Thin wrapper over ``awr.runways.best_runway_crosswind`` that drops the designator.
    NaN speed or NaN direction -> NaN, except where ``vrb`` (variable wind without a
    direction) is True: the crosswind is then taken equal to the speed (conservative).
    """
    speed = np.asarray(speed, dtype=float)
    direction = np.asarray(direction, dtype=float)
    xw, _ = best_runway_crosswind(speed, np.nan_to_num(direction), site)
    xw = np.asarray(xw, dtype=float)
    vrb_a = np.zeros(np.broadcast(speed, direction).shape, bool) if vrb is None else np.asarray(vrb, bool)
    xw = np.where(np.isfinite(speed) & np.isfinite(direction), xw, np.nan)
    return np.where(vrb_a & np.isfinite(speed), speed, xw)


def config_components(speed, direction, site: str, vrb=None, which: str = "core"):
    """Maximum crosswind and maximum tailwind (kt) over the preferential-configuration ends
    (``which="core"``: the ends of every variant, used by E3; ``"full"``: all ends of the
    two-runway variant, used by E3_2rwy).

    Tailwind is positive when the wind blows from behind (0 if headwind on every end).
    NaN speed or direction -> NaN; with ``vrb`` true both are set to the speed (conservative).
    """
    speed = np.asarray(speed, dtype=float)
    direction = np.asarray(direction, dtype=float)
    brg = PREFERENTIAL[site].bearings(site, which).reshape((-1,) + (1,) * speed.ndim)
    hw, xw = wind_components(speed[None, ...], direction[None, ...], brg)
    xw_max = np.max(xw, axis=0)
    tw_max = np.maximum(np.max(-hw, axis=0), 0.0)
    bad = ~(np.isfinite(speed) & np.isfinite(direction))
    xw_max, tw_max = np.where(bad, np.nan, xw_max), np.where(bad, np.nan, tw_max)
    if vrb is not None:
        vrb = np.asarray(vrb, bool) & np.isfinite(speed)
        xw_max = np.where(vrb, speed, xw_max)
        tw_max = np.where(vrb, speed, tw_max)
    return xw_max, tw_max


def in_config_window(valid_time, site: str) -> np.ndarray:
    """True where the preferential configuration applies at ``valid_time`` (UTC).

    LEMD: [07:00, 23:00) Europe/Madrid local time (DST aware). LEMG: always.
    """
    cfg = PREFERENTIAL[site]
    vt = pd.DatetimeIndex(pd.to_datetime(np.asarray(valid_time).ravel(), utc=True))
    if cfg.local_window is None:
        return np.ones(np.shape(valid_time), dtype=bool)
    h = vt.tz_convert(cfg.tz).hour
    lo, hi = cfg.local_window
    return np.asarray((h >= lo) & (h < hi)).reshape(np.shape(valid_time))


def _exceeds(x, limit, inclusive):
    return (x >= limit) if inclusive else (x > limit)


def preferential_exceedance(xw_cfg, tw_cfg, site: str):
    """(E3, E3b) as float arrays (1/0, NaN where inputs are NaN).

    E3: crosswind or tailwind (gust included) at the AIP limit -> the AIP wind criterion
    for keeping the preferential configuration is exceeded.
    E3b: change may be considered: tailwind >= 7 kt, or E3.
    """
    cfg = PREFERENTIAL[site]
    xw_cfg = np.asarray(xw_cfg, float)
    tw_cfg = np.asarray(tw_cfg, float)
    e3 = _exceeds(xw_cfg, cfg.crosswind_kt, cfg.inclusive) | _exceeds(tw_cfg, cfg.tailwind_kt, cfg.inclusive)
    e3b = e3 | (tw_cfg >= cfg.tailwind_consider_kt)
    bad = ~(np.isfinite(xw_cfg) & np.isfinite(tw_cfg))
    return np.where(bad, np.nan, e3.astype(float)), np.where(bad, np.nan, e3b.astype(float))


# --------------------------------------------------------------------------- members
def member_quantities(u, v, gust, site: str, speed_factor=1.0, gust_factor=1.0) -> dict[str, np.ndarray]:
    """Per-member wind quantities in kt for ``site``.

    ``u``, ``v``, ``gust`` in m/s, any (broadcastable) shape; ``gust`` may be None (AIFS).
    ``speed_factor`` / ``gust_factor`` multiply the speeds (walk-forward correction; the
    direction is unchanged). The gust speed is ``max(gust, sustained speed)`` and is
    defined only where the gust AND the vector wind are finite (a gust without a
    direction would otherwise fall back to 0 deg); such members drop out of every gust
    event's denominator.
    Returns speed, dir, xw_s (best-axis sustained crosswind) and, if gust is given,
    gspd, xw_g (best-axis gust crosswind with the mean direction), xw_cfg, tw_cfg
    (max crosswind / tailwind on the E3 configuration ends, gust included) and, where the
    configuration has variants (LEMG), xw_cfg2 / tw_cfg2 on all two-runway ends.
    """
    speed, direction = uv_to_speed_dir(u, v)
    speed = speed * np.asarray(speed_factor, dtype=float)
    out = {"speed": speed, "dir": direction, "xw_s": best_crosswind(speed, direction, site)}
    if gust is not None:
        g = np.asarray(gust, dtype=float) * MS_TO_KT * np.asarray(gust_factor, dtype=float)
        ok = np.isfinite(g) & np.isfinite(speed) & np.isfinite(direction)
        gspd = np.where(ok, np.fmax(g, speed), np.nan)
        out["gspd"] = gspd
        out["xw_g"] = best_crosswind(gspd, direction, site)
        out["xw_cfg"], out["tw_cfg"] = config_components(gspd, direction, site)
        if PREFERENTIAL[site].has_variants:
            out["xw_cfg2"], out["tw_cfg2"] = config_components(gspd, direction, site, which="full")
    return out


def events_from_quantities(q: dict[str, np.ndarray], site: str, cfg_mask=None) -> dict[str, np.ndarray]:
    """Binary events (float 1/0, NaN where undefined) from ``member_quantities`` output
    (or from the equivalent observed quantities).

    ``cfg_mask`` (bool, broadcastable): where False, E3/E3b/E3_2rwy are NaN (outside the
    LEMD 07-23 LT window). E3_2rwy is NaN where the configuration has no variants.
    """
    ev = {}
    for t in XW_THRESHOLDS:
        x = q["xw_s"]
        ev[f"E1_{t}"] = np.where(np.isfinite(x), (x >= t).astype(float), np.nan)
    if "xw_g" in q:
        for t in XW_THRESHOLDS:
            x = q["xw_g"]
            ev[f"E2_{t}"] = np.where(np.isfinite(x), (x >= t).astype(float), np.nan)
        e3, e3b = preferential_exceedance(q["xw_cfg"], q["tw_cfg"], site)
        if "xw_cfg2" in q:
            e32, _ = preferential_exceedance(q["xw_cfg2"], q["tw_cfg2"], site)
        else:
            e32 = np.full(np.shape(e3), np.nan)
        if cfg_mask is not None:
            e3, e3b, e32 = (np.where(cfg_mask, a, np.nan) for a in (e3, e3b, e32))
        ev["E3"], ev["E3b"], ev["E3_2rwy"] = e3, e3b, e32
    return ev


def exceed_fraction(events_member: np.ndarray, axis: int = -1):
    """(fraction of members exceeding, number of valid members) along ``axis``."""
    e = np.asarray(events_member, dtype=float)
    n = np.sum(np.isfinite(e), axis=axis)
    k = np.nansum(e, axis=axis)
    with np.errstate(invalid="ignore", divide="ignore"):
        p = np.where(n > 0, k / np.maximum(n, 1), np.nan)
    return p, n


def pooled_probability(counts: list[np.ndarray], ns: list[np.ndarray]) -> np.ndarray:
    """Multi-model pooled probability: every member weighs the same.

    ``counts[i]`` = members of model i exceeding, ``ns[i]`` = valid members of model i
    (0 or NaN for an absent model, which then simply does not contribute).
    """
    k = np.zeros(np.shape(counts[0]), dtype=float)
    n = np.zeros_like(k)
    for c, m in zip(counts, ns):
        c = np.asarray(c, float)
        m = np.asarray(m, float)
        ok = np.isfinite(c) & np.isfinite(m) & (m > 0)
        k += np.where(ok, c, 0.0)
        n += np.where(ok, m, 0.0)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(n > 0, k / np.maximum(n, 1), np.nan)


# --------------------------------------------------------------------------- observations
def metar_quantities(metar: pd.DataFrame, site: str) -> pd.DataFrame:
    """Per-report quantities from a cleaned METAR table (``awr.sources.metar`` schema).

    Gust speed = reported gust, or the mean speed when the report has no gust group.
    Variable wind (VRB) or missing direction: crosswind and tailwind = speed
    (conservative, primary). The ``*_novrb`` columns are the sensitivity alternative that
    EXCLUDES those reports (NaN); ``directional`` marks the reports it keeps.
    """
    m = metar.loc[metar["sknt"].notna(), ["valid", "drct", "sknt", "gust", "is_vrb"]].copy()
    m = m.drop_duplicates("valid", keep="last").sort_values("valid").reset_index(drop=True)
    spd = m["sknt"].to_numpy(float)
    gspd = np.fmax(m["gust"].to_numpy(float), spd)
    vrb = m["is_vrb"].to_numpy(bool) | ~np.isfinite(m["drct"].to_numpy(float))
    d = m["drct"].to_numpy(float)
    m["gspd"] = gspd
    m["vrb"] = vrb
    m["directional"] = ~vrb
    m["xw_s"] = best_crosswind(spd, d, site, vrb=vrb)
    m["xw_g"] = best_crosswind(gspd, d, site, vrb=vrb)
    m["xw_cfg"], m["tw_cfg"] = config_components(gspd, d, site, vrb=vrb)
    cols = ["xw_s", "xw_g", "xw_cfg", "tw_cfg"]
    if PREFERENTIAL[site].has_variants:
        m["xw_cfg2"], m["tw_cfg2"] = config_components(gspd, d, site, vrb=vrb, which="full")
        cols += ["xw_cfg2", "tw_cfg2"]
    for c in cols:
        m[f"{c}_novrb"] = np.where(vrb, np.nan, m[c])
    return m


_WIN = ("xw_g", "xw_cfg", "tw_cfg", "xw_cfg2", "tw_cfg2")


def observed_series(
    metar: pd.DataFrame,
    site: str,
    times: pd.DatetimeIndex,
    tol_min: int = 10,
    window_h: int = 3,
    min_reports: int = 4,
) -> pd.DataFrame:
    """Observed quantities and events at the forecast valid ``times`` (UTC).

    * Sustained wind: the report nearest to the valid time within +-``tol_min`` min.
    * Gust quantities: maximum over all reports in (valid - ``window_h``, valid], which
      matches IFS ``10fg`` (max since the previous 3-hourly step). Windows with fewer
      than ``min_reports`` reports are dropped (NaN). For the ``*_novrb`` sensitivity the
      minimum applies to the directional (non-VRB) reports of the window.
    * E3/E3b/E3_2rwy use the gust window; at LEMD they are NaN outside 07-23 local time.
    """
    q = metar_quantities(metar, site)
    times = pd.DatetimeIndex(times).sort_values().unique()
    out = pd.DataFrame({"valid_time": times})
    near = pd.merge_asof(
        out,
        q[["valid", "sknt", "drct", "vrb", "xw_s", "xw_s_novrb"]].rename(columns={"valid": "obs_time"}),
        left_on="valid_time", right_on="obs_time", direction="nearest",
        tolerance=pd.Timedelta(minutes=tol_min),
    )
    out["obs_speed"] = near["sknt"].to_numpy(float)
    out["obs_vrb"] = near["vrb"].astype("boolean").fillna(False).to_numpy(bool)
    out["xw_s"] = near["xw_s"].to_numpy(float)
    out["xw_s_novrb"] = near["xw_s_novrb"].to_numpy(float)

    # (t - window, t] -> the window end is the ceiling of the report time to the step.
    q["wend"] = q["valid"].dt.ceil(f"{window_h}h")
    prim = [c for c in _WIN if c in q]
    alt = [f"{c}_novrb" for c in prim]
    g = q.groupby("wend").agg(n_reports=("gspd", "size"), n_directional=("directional", "sum"),
                              any_vrb=("vrb", "any"), gspd=("gspd", "max"),
                              **{c: (c, "max") for c in prim + alt})
    g = g.reindex(times)
    ok = g["n_reports"].fillna(0).to_numpy() >= min_reports
    ok_alt = g["n_directional"].fillna(0).to_numpy() >= min_reports
    out["n_reports"] = g["n_reports"].fillna(0).to_numpy(int)
    out["n_directional"] = g["n_directional"].fillna(0).to_numpy(int)
    out["win_vrb"] = g["any_vrb"].astype("boolean").fillna(False).to_numpy(bool)
    out["obs_gust"] = np.where(ok, g["gspd"].to_numpy(float), np.nan)
    for c in prim:
        out[c] = np.where(ok, g[c].to_numpy(float), np.nan)
    for c in alt:
        out[c] = np.where(ok_alt, g[c].to_numpy(float), np.nan)

    mask = in_config_window(out["valid_time"].to_numpy(), site)
    base = {c: out[c].to_numpy() for c in ["xw_s"] + prim}
    alt_q = {c: out[f"{c}_novrb"].to_numpy() for c in ["xw_s"] + prim}
    for name, arr in events_from_quantities(base, site, cfg_mask=mask).items():
        out[name] = arr
    for name, arr in events_from_quantities(alt_q, site, cfg_mask=mask).items():
        out[f"{name}_novrb"] = arr
    # The same events with the opposite threshold operator (to show it does not matter).
    cfg = PREFERENTIAL[site]
    flip = PreferentialConfig(**{**cfg.__dict__, "inclusive": not cfg.inclusive})
    e3f = _exceeds(base["xw_cfg"], flip.crosswind_kt, flip.inclusive) | _exceeds(base["tw_cfg"], flip.tailwind_kt, flip.inclusive)
    ok3 = np.isfinite(base["xw_cfg"]) & mask
    out["E3_opflip"] = np.where(ok3, e3f.astype(float), np.nan)
    return out
