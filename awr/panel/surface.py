"""Phase 7 panel, T4: the surface file of one day (plan 3.1, 3.2, 4.2 and 8.1; answers P3, P4 and P7 of section 17).

From the sealed manifests of the pass and the members of the capture to the ``surface`` file of the site
(``awr.panel.schema``).  The panel TRANSLATES: it computes no probability and no verdict.

* **Curves.**  ``p[arm]`` is the series of ``arm`` of the manifest, lead by lead, as it is (``SealedManifest.series``).  A
  lead or an arm the manifest does not have is ``None`` ("no data"): nothing is filled in (plan 5.3).  A risk whose
  served arm is not in the manifest of the day is left out; an airport with no risk is ``no_data`` (today LEMD and LEMG,
  which the real pass does not seal).
* **Shown arm.**  ``served_arm`` is what the frozen rule serves (``cells.json``).  ``default_arm`` is the arm the page
  opens on: the one of the declared table ``data/posthoc.json`` (decision of Francisco, 2026-12-02, reason ``latest_model``:
  the latest model B of each risk where it exists; E-3 is superseded and kept there as history), else the served one.  It is
  presentation only: the capture still seals every arm and ``served_arm`` is what the frozen rule serves.
  The page can switch to ANY arm of ``arms`` in every airport (answer P4): every arm carries its own series and tiles.
  The series shown for the arm in use is, by construction, the series of the manifest for that arm.
* **Traffic-light tiles** (answer P3).  Per arm and per UTC day of the pass (today, tomorrow, the day after: leads
  ``24 d`` to ``24 d + 23``): the maximum probability, the lead where it happens, ``x_clim`` = that probability over the
  probability of C at the same lead, and the colour: green below 10 %, amber from 10 % to below 40 %, red from 40 %, grey
  without data.  They are presentation thresholds, with no operational authority.  Fog has one tile (the next night).
  Each tile also says, in the three bands of :data:`CLIM_ABOVE` and :data:`CLIM_BELOW`, whether the maximum is above, normal or
  below the climatology of the time of year (``clim_band``; the page turns it into words with the i18n keys
  ``tile.clim.<band>``), and, in wind, the **window of maximum risk** of the day: ``peak_h`` (every lead of the day where the
  probability is exactly its maximum) and ``windows_h`` (the runs of consecutive leads, each ``[first, last]``, where the
  probability stays at :data:`WINDOW_FRAC` of the maximum or more: one run on a one-peak day, two on a two-peak day).  The fog night has one probability, so it has no hourly window.
* **Members** (raw, no correction): IFS and GEFS pooled, every member weighing the same.  Per lead: the number of valid
  members, the median and p10-p90 of the mean speed and of the gust speed, the median direction (circular), and per runway
  end the crosswind and the tailwind (median, p10, p90) of the speed the event uses (the gust speed) through
  ``crosswind_spain._components``, the same function that decides the event.  ``day_peak``: per UTC day, the median and the p90
  across members of the largest value of the day of the quantity the event looks at (see :func:`event_metric`), against the
  limit of the event.  ``by_model``: per model (IFS, GEFS) the fraction of its raw members that meet the event, per lead and per day.  They are **raw members, uncorrected**: A0 and B are probability classifiers and give no knots, so there
  is one figure per airport and day, not one per arm.
* **Runway ends.**  :func:`runway_pairs` pairs the ends of the same runway (reciprocal designators); :func:`event_ends`
  names the ends the effective event looks at, for the sketch to highlight.

Nothing here writes a file or opens a label.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from awr import crosswind_spain as cs
from awr.crosswind import PREFERENTIAL
from awr.panel import inputs as pin
from awr.panel import schema as sch
from awr.prospective_common import iso, utc
from awr.runways import RUNWAYS

POSTHOC_PATH = Path(__file__).resolve().parent / "data" / "posthoc.json"
SHOWN_ARMS = ("A0", "B", "C")  # the curves of the panel (plan 3.2); the served arm is added if it is another
AMBER_FROM = 0.10  # traffic-light thresholds (answer P3): presentation only
RED_FROM = 0.40
CLIM_ABOVE = 1.5  # ``x_clim`` from here: «above normal for the time of year»; presentation only, like the traffic light
CLIM_BELOW = 0.67  # ``x_clim`` up to here: «below normal»; in between: «normal»
WINDOW_FRAC = 0.9  # the window of maximum risk keeps the leads whose probability is at least this share of the maximum
N_DAYS = 3  # today, tomorrow, the day after
FOG_NIGHT_HOURS = 12  # the fog night of the pass is 00-12 UTC of the next day (plan 4.3)
NO_DATA_REASON = "not sealed in the manifest of the pass"
FROZEN_EVENT = {"LEMD": "E3", "LEMG": "E3"}  # the frozen events of phases 1-2 (``awr.crosswind``), for when they are sealed
RECIPROCAL_TOL_DEG = 2.0  # the two ends of a runway differ by 180 deg within this
DEC = 1  # decimals of the member statistics (kt and degrees)

# The ends each AIP wind event looks at, by designator (the event spec only carries bearings, which two parallel runways
# share).  ``test_panel_surface`` checks them against ``crosswind_spain.event_spec``.
EVENT_ENDS = {
    "aip_lebl_dia": ("24L", "24R"),
    "aip_lebl_noche": ("02", "06R"),
    "aip_lepa_cola": ("24L", "24R"),
    "aip_leib_cola": ("24",),
    "aip_leib_cola_medio": ("24",),
}
# LEMD / LEMG: the ends of the frozen E3 criterion (``awr.crosswind.PREFERENTIAL``, core ends)
FROZEN_EVENT_ENDS = {"LEMD": ("32L", "32R", "36L", "36R"), "LEMG": ("13",)}


class SurfaceError(RuntimeError):
    """The surface file of a day cannot be built from the inputs."""


# =========================================================================== traffic light
def tile_color(p: float | None) -> str:
    """Green below 10 %, amber from 10 % to below 40 %, red from 40 %, grey without a probability (answer P3)."""
    if p is None:
        return "grey"
    return "green" if p < AMBER_FROM else "amber" if p < RED_FROM else "red"


def clim_band(x: float | None) -> str | None:
    """``above`` from ``CLIM_ABOVE`` times the climatological frequency, ``below`` up to ``CLIM_BELOW``, else ``normal``;
    ``None`` without a ratio."""
    if x is None:
        return None
    return "above" if x >= CLIM_ABOVE else "below" if x <= CLIM_BELOW else "normal"


def _x_clim(p: float | None, c: float | None) -> float | None:
    """How many times the climatological frequency (``C`` at the same lead) the probability is."""
    if p is None or c is None or c <= 0:
        return None
    return round(p / c, 2)


def wind_tiles(arm_series: dict[str, list], c_series: list | None, leads=sch.WIND_LEADS, n_days: int = N_DAYS) -> list[dict]:
    """The tiles of ONE arm: one per UTC day, the maximum of its leads (the first lead on a tie)."""
    out = []
    for day in range(n_days):
        idx = [i for i, lead in enumerate(leads) if lead // 24 == day and arm_series[i] is not None]
        if not idx:
            out.append({"day": day, "max_p": None, "x_clim": None, "color": "grey"})
            continue
        i = max(idx, key=lambda j: (arm_series[j], -j))
        m = arm_series[i]
        c = None if c_series is None else c_series[i]
        x = _x_clim(m, c)
        # the windows: the runs of consecutive leads that stay at WINDOW_FRAC of the maximum or more (two runs on a two-peak day)
        runs: list[list[int]] = []
        for j in idx:
            if arm_series[j] >= WINDOW_FRAC * m:
                if runs and runs[-1][1] == leads[j] - (leads[1] - leads[0]):
                    runs[-1][1] = leads[j]
                else:
                    runs.append([leads[j], leads[j]])
        t = {"day": day, "max_p": m, "x_clim": x, "color": tile_color(m), "lead_h": leads[i],
             "peak_h": [leads[j] for j in idx if arm_series[j] == m], "windows_h": runs}
        if x is not None:
            t["clim_band"] = clim_band(x)
        out.append(t)
    return out


# =========================================================================== runway ends
@dataclass(frozen=True)
class End:
    designator: str
    bearing: float  # true bearing, deg
    usable: bool  # False only where the AIP says "not available for landing"


def airport_ends(icao: str, runways: dict | None = None) -> list[End]:
    """The runway ends of an airport: the AIP file for the ten of phase 7, ``awr.runways`` for LEMD and LEMG."""
    if icao in RUNWAYS:
        return [End(e.designator, float(e.true_bearing_deg), True) for e in RUNWAYS[icao]]
    df = cs.runway_ends(icao, runways)
    return [End(str(r.designator), float(r.bearing), bool(r.usable)) for r in df.itertuples(index=False)]


def _parse_designator(des: str) -> tuple[int, str]:
    num = "".join(ch for ch in des if ch.isdigit())
    if not num or not 1 <= int(num) <= 36 or des[len(num):] not in ("", "L", "C", "R"):
        raise SurfaceError(f"not a runway designator: {des!r}")
    return int(num), des[len(num):]


def reciprocal(des: str) -> str:
    """``06L`` -> ``24R``, ``18`` -> ``36``, ``13`` -> ``31``: the other end of the same runway."""
    num, side = _parse_designator(des)
    other = (num + 18 - 1) % 36 + 1
    swapped = {"L": "R", "R": "L"}.get(side, side)
    return f"{other:02d}{swapped}"


def runway_pairs(icao: str, runways: dict | None = None) -> list[tuple[str, str]]:
    """The runways of ``icao`` as pairs of reciprocal ends, the lower designator first, sorted.  Every end is in exactly one
    pair, and the two bearings of a pair differ by 180 deg (within ``RECIPROCAL_TOL_DEG``), or it stops."""
    ends = {e.designator: e for e in airport_ends(icao, runways)}
    pairs, seen = [], set()
    for des in ends:
        if des in seen:
            continue
        mate = reciprocal(des)
        if mate not in ends:
            raise SurfaceError(f"{icao}: runway end {des} has no reciprocal {mate} in the data")
        gap = abs((ends[des].bearing - ends[mate].bearing + 180.0) % 360.0 - 180.0)
        if abs(gap - 180.0) > RECIPROCAL_TOL_DEG:
            raise SurfaceError(f"{icao}: {des} ({ends[des].bearing}) and {mate} ({ends[mate].bearing}) are not reciprocal")
        seen |= {des, mate}
        pairs.append(tuple(sorted((des, mate), key=lambda d: (_parse_designator(d)[0], d))))
    return sorted(pairs)


def event_ends(icao: str, event_id: str, runways: dict | None = None) -> list[str]:
    """The designators of the ends the event ``event_id`` looks at (the sketch highlights them).  The common indicators
    look at every usable end."""
    ends = airport_ends(icao, runways)
    if event_id in EVENT_ENDS:
        out = list(EVENT_ENDS[event_id])
    elif event_id.startswith("comun_"):
        out = [e.designator for e in ends if e.usable]
    elif event_id == "E3" and icao in FROZEN_EVENT_ENDS:
        out = list(FROZEN_EVENT_ENDS[icao])
    else:
        raise SurfaceError(f"{icao}: no ends known for the event {event_id!r}")
    names = {e.designator for e in ends}
    if missing := [d for d in out if d not in names]:
        raise SurfaceError(f"{icao}: event {event_id} names ends {missing} that the airport does not have")
    return out


# =========================================================================== members
def end_components(speed, direction, bearing: float, vrb=None) -> tuple[np.ndarray, np.ndarray]:
    """Crosswind (absolute) and tailwind (kt) of ``speed`` (kt) from ``direction`` (deg true, FROM) on the end of true
    bearing ``bearing``: ``crosswind_spain._components`` for one end.  ``vrb`` true: variable wind, both are the speed."""
    xw, tw = cs._components(speed, direction, [bearing], vrb)
    return xw[0], tw[0]


def circular_median(deg) -> float | None:
    """Median direction of angles in degrees: the one that minimises the sum of the angular distances to all the others
    (the first on a tie).  ``None`` without finite angles."""
    a = np.asarray(deg, float)
    a = a[np.isfinite(a)]
    if a.size == 0:
        return None
    dist = np.abs((a[:, None] - a[None, :] + 180.0) % 360.0 - 180.0).sum(axis=0)
    return round(float(a[int(np.argmin(dist))]) % 360.0, DEC) % 360.0


def _quantiles(x) -> tuple[float | None, float | None, float | None]:
    """``(median, p10, p90)`` of the finite values of ``x``, to ``DEC`` decimals; ``None`` where there are none."""
    a = np.asarray(x, float)
    a = a[np.isfinite(a)]
    if a.size == 0:
        return None, None, None
    med, p10, p90 = (round(float(v), DEC) for v in np.percentile(a, [50, 10, 90]))
    return med, p10, p90


def _pack(rows: list[tuple]) -> dict:
    return {k: [r[i] for r in rows] for i, k in enumerate(("med", "p10", "p90"))}


def event_metric(icao: str, event_id: str, runways: dict | None = None) -> dict:
    """What the event looks at, to say how far the members are from its limit: ``quantity`` (``crosswind`` or, in the AIP events
    that only have a tailwind limit, ``tailwind``), ``scope`` (``worst_event_end``: the largest on the ends the event names, as
    the event is exceeded when ANY of them is over the limit; ``best_end``: the smallest on the usable ends, as the common
    indicator is exceeded only when EVERY usable end is over the limit or its tailwind is), ``limit_kt``, the ends, whether the
    mean speed is used, the local-hour window of the event and ``spec``, the event itself (``awr.crosswind_spain.WindEventSpec``)."""
    if event_id == "E3" and icao in FROZEN_EVENT_ENDS:
        cfg = PREFERENTIAL[icao]  # the frozen E3 as a spec (the construction the E-6 descriptive script uses)
        spec = cs.WindEventSpec(icao, "E3", "aip", tuple(float(b) for b in cfg.bearings(icao, "core")), cfg.crosswind_kt, cfg.tailwind_kt,
                                cfg.inclusive, False, cfg.local_window)
        return {"quantity": "crosswind", "scope": "worst_event_end", "limit_kt": float(cfg.crosswind_kt), "mean": False,
                "window": cfg.local_window, "tz": cfg.tz, "spec": spec}
    spec = cs.event_spec(icao, event_id, runways)
    if spec.kind == "common":
        return {"quantity": "crosswind", "scope": "best_end", "limit_kt": float(spec.xw_limit), "mean": False, "window": None, "tz": spec.tz,
                "spec": spec}
    if spec.xw_limit is not None:
        return {"quantity": "crosswind", "scope": "worst_event_end", "limit_kt": float(spec.xw_limit), "mean": spec.use_mean_speed,
                "window": spec.local_window, "tz": spec.tz, "spec": spec}
    return {"quantity": "tailwind", "scope": "worst_event_end", "limit_kt": float(spec.tw_limit), "mean": spec.use_mean_speed,
            "window": spec.local_window, "tz": spec.tz, "spec": spec}


def day_peak_spec(icao: str, event_id: str, runways: dict | None, init, notes: list[str]) -> dict | None:
    """The :func:`event_metric` of the event with the ends it looks at and the pass' init time, or ``None`` (with a note) if the
    event has no ends or metric here."""
    try:
        spec = event_metric(icao, event_id, runways)
        names = set(event_ends(icao, event_id, runways))
    except (KeyError, SurfaceError) as e:
        notes.append(f"{icao}|wind: no peak of the day ({e})")
        return None
    return {**spec, "ends": names, "init": init}


def _in_event_hours(lead_h, peak: dict) -> np.ndarray:
    """True where the valid time of the lead is inside the local-hour window of the event (always, if the event has none)."""
    ok = np.ones(len(lead_h), bool)
    if peak["window"] is not None:
        lo, hi = peak["window"]
        valid = pd.DatetimeIndex(peak["init"] + pd.to_timedelta(lead_h, unit="h")).tz_convert(peak["tz"])
        h = np.asarray(valid.hour)
        ok &= (h >= lo) & (h < hi) if lo < hi else (h >= lo) | (h < hi)
    return ok


def _by_model(members: pd.DataFrame, speed, gspd, direction, peak: dict, leads) -> dict:
    """``by_model``: per model (``ifs``, ``gefs``), the fraction of its raw members that meet the event (``awr.crosswind_spain.indicator``, the
    event of the plan, the same one ``day_peak`` looks at), per lead (``frac``, ``n``: the hour of the slider) and per UTC day
    (``day_frac``, ``day_n``: the members that meet it at some hour of the day).  Hours outside the event's local window count no member
    (``n`` 0, ``frac`` null).  A model with no member at all is ``None``.  Dispersion of the ensemble, not a confidence interval."""
    ev = cs.indicator(peak["spec"], speed if peak["spec"].use_mean_speed else gspd, direction)
    lead_h = members["lead_h"].to_numpy(int)
    ok = np.isfinite(ev) & _in_event_hours(lead_h, peak)
    mid = members["mid"].to_numpy(int)
    out = {}
    for k, name in enumerate(pin.MODELS):
        mine = (mid // 1000 == k) & ok
        if not mine.any():
            out[name] = None
            continue
        frac, n = [], []
        for lead in leads:
            m = mine & (lead_h == lead)
            n.append(int(m.sum()))
            frac.append(round(float(ev[m].mean()), 4) if m.any() else None)
        dfrac, dn = [], []
        for day in range(N_DAYS):
            m = mine & (lead_h // 24 == day)
            per = pd.Series(ev[m]).groupby(mid[m]).max() if m.any() else pd.Series(dtype=float)
            dn.append(int(len(per)))
            dfrac.append(round(float(per.mean()), 4) if len(per) else None)
        out[name] = {"frac": frac, "n": n, "day_frac": dfrac, "day_n": dn}
    return out


def _day_peak(members: pd.DataFrame, ends: list[End], gspd, speed, direction, peak: dict, leads) -> list[dict]:
    """``day_peak``: per UTC day, the median and p90 over the members of each member's largest value of the day of the quantity the
    event looks at, from the raw members (no correction).  A day with no member in the event's hours has ``n`` 0 and no figure."""
    use = speed if peak["mean"] else gspd
    sel = [e for e in ends if e.designator in peak["ends"]]
    if not sel:
        return []
    comps = [end_components(use, direction, e.bearing)[0 if peak["quantity"] == "crosswind" else 1] for e in sel]
    stack = np.vstack(comps)  # (ends, member-lead rows); a missing wind is missing on every end, so NaN propagates
    val = stack.min(axis=0) if peak["scope"] == "best_end" else stack.max(axis=0)
    lead_h = members["lead_h"].to_numpy(int)
    ok = np.isfinite(val) & _in_event_hours(lead_h, peak)
    out = []
    for day in range(N_DAYS):
        m = ok & (lead_h // 24 == day)
        per = pd.Series(val[m]).groupby(members["mid"].to_numpy()[m]).max() if m.any() else pd.Series(dtype=float)
        med = p90 = None
        if len(per):
            med, p90 = (round(float(v), DEC) for v in np.percentile(per.to_numpy(float), [50, 90]))
        out.append({"day": day, "quantity": peak["quantity"], "scope": peak["scope"], "limit_kt": peak["limit_kt"], "n": int(len(per)),
                    "med": med, "p90": p90, "basis": "members_raw"})
    return out


def member_block(members: pd.DataFrame, ends: list[End], leads=sch.WIND_LEADS, use_mean_speed: bool = False,
                 peak: dict | None = None) -> dict | None:
    """The ``members`` block of one airport: ``members`` has ``lead_h``, ``u10``, ``v10`` (m/s) and ``gust`` (m/s), IFS and
    GEFS stacked (and ``mid``, one id per member, for the peak of the day).  ``None`` if there are no members at all."""
    if members is None or members.empty:
        return None
    speed, gspd, direction = cs.member_speed_dir(members["u10"].to_numpy(float), members["v10"].to_numpy(float),
                                                 members["gust"].to_numpy(float))
    use = speed if use_mean_speed else gspd
    ok = np.isfinite(speed) & np.isfinite(direction)
    lead_h = members["lead_h"].to_numpy(int)
    n, dirs, spd, gst = [], [], [], []
    xw = {e.designator: [] for e in ends}
    tw = {e.designator: [] for e in ends}
    comp = {e.designator: end_components(use, direction, e.bearing) for e in ends}
    for lead in leads:
        m = (lead_h == lead) & ok
        n.append(int(m.sum()))
        dirs.append(circular_median(direction[m]))
        spd.append(_quantiles(speed[m]))
        gst.append(_quantiles(gspd[m]))
        for e in ends:
            x, t = comp[e.designator]
            xw[e.designator].append(_quantiles(x[m]))
            tw[e.designator].append(_quantiles(t[m]))
    out = {"n": n, "speed_kt": _pack(spd), "gust_kt": _pack(gst), "dir_deg": dirs,
           "ends": {d: {"xw": _pack(xw[d]), "tw": _pack(tw[d])} for d in xw}}
    if peak is not None and "mid" in members.columns:
        rows = _day_peak(members, ends, gspd, speed, direction, peak, leads)
        if rows:
            out["day_peak"] = rows
        out["by_model"] = _by_model(members, speed, gspd, direction, peak, leads)
    return out


def pooled_members(paths: pin.PanelPaths, icao: str, pass_date) -> pd.DataFrame:
    """IFS and GEFS members of the run at ``icao`` for the leads of the slider, stacked (every member weighs the same)."""
    frames = []
    for model in pin.MODELS:
        df = pin.read_members(paths, model, icao, pass_date)
        if len(df):
            df = df.loc[df["lead_h"].isin(sch.WIND_LEADS), ["lead_h", "member", "u10", "v10", "gust"]].copy()
            df["mid"] = pin.MODELS.index(model) * 1000 + df.pop("member").astype(int)  # one id per member across leads, IFS and GEFS apart
            frames.append(df)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["lead_h", "mid", "u10", "v10", "gust"])


# =========================================================================== post-hoc table (E-3)
def load_posthoc_defaults(path: Path = POSTHOC_PATH) -> dict[str, str]:
    """``{cell id: default arm}`` of the declared post-hoc table (``data/posthoc.json``): E-3 is a table, not a condition
    in the code.  A missing table is an error, not an empty one (the cells would silently lose E-3)."""
    obj = json.loads(Path(path).read_text())
    out = {}
    for e in obj["cells"]:
        if e["cell"] in out:
            raise SurfaceError(f"post-hoc table: {e['cell']} twice")
        out[e["cell"]] = e["default_arm"]
    return out


def default_arm(posthoc: dict[str, str], cell_id: str, served: str) -> str:
    """The arm the page opens on in a cell: the one of the declared table, else the one the frozen rule serves (wind and fog)."""
    return posthoc.get(cell_id, served)


def load_posthoc_flags(path: Path = POSTHOC_PATH) -> set[str]:
    """The cells whose default is a post-hoc decision of the plan's amendments (``post_hoc`` true in the active table): the
    ``posthoc`` flag of their wind and fog blocks.  Today none: E-3 is superseded and the ``latest_model`` default is not an
    amendment (its date and author travel in the switch table of the seals file)."""
    return {e["cell"] for e in json.loads(Path(path).read_text())["cells"] if e.get("post_hoc")}


# =========================================================================== one airport
def _arms(man: pin.SealedManifest, icao: str, served: str) -> list[str]:
    have = set(man.arms_of(icao))
    return [a for a in sch.ARMS if a in have and (a in SHOWN_ARMS or a == served)]


def _risk_inputs(cells: dict[str, dict], icao: str, risk: str, man: pin.SealedManifest | None, posthoc: dict[str, str],
                 notes: list[str]):
    """``(served_arm, default_arm, arms)`` of a risk at an airport, or ``None`` (with a note) if it cannot be shown."""
    cid = f"{icao}|{risk}"
    if man is None or icao not in man.sites():
        return None
    cell = cells.get(cid)
    if cell is None:
        notes.append(f"{cid}: no cell in cells.json, not shown")
        return None
    served = cell["served_arm"]
    default = default_arm(posthoc, cid, served)
    arms = _arms(man, icao, served)
    for what, arm in (("served", served), ("default", default)):
        if arm not in arms:
            notes.append(f"{cid}: the {what} arm {arm} is not in the manifest of the day, shown as no data")
            return None
    return served, default, arms


def wind_entry(icao: str, man: pin.SealedManifest, served: str, default: str, arms: list[str], event_id: str,
               members: dict | None, posthoc: bool = False, leads=sch.WIND_LEADS) -> dict:
    p = {a: man.series(icao, a, leads) for a in arms}
    c = p.get("C")
    out = {"event_id": event_id, "served_arm": served, "default_arm": default, "arms": arms, "p": p,
           "tiles": {a: wind_tiles(p[a], c, leads) for a in arms}}
    if posthoc:
        out["posthoc"] = True
    if members is not None:
        out["members"] = members
    return out


def _fog_tile(v: float | None, c: float | None) -> dict:
    x = _x_clim(v, c)
    t = {"day": 0, "max_p": v, "x_clim": x, "color": tile_color(v)}
    if x is not None:
        t["clim_band"] = clim_band(x)
    return t


def fog_entry(icao: str, man: pin.SealedManifest, served: str, arms: list[str], default: str | None = None) -> dict:
    case = next(c for c in man.data["cases"] if c["site"] == icao)
    start = utc(case["valid_time"])
    p = {a: man.night(icao, a) for a in arms}
    c = p.get("C")
    return {"event_id": case["event"], "served_arm": served, "default_arm": default or served, "arms": arms, "p": p,
            "night_start": iso(start), "night_end": iso(start + pd.Timedelta(hours=FOG_NIGHT_HOURS)),
            "tiles": {a: [_fog_tile(v, c)] for a, v in p.items()}}


# =========================================================================== the file
def assemble(pass_date, wind: pin.SealedManifest | None, fog: pin.SealedManifest | None, cells: dict[str, dict],
             wind_events: dict[str, str | None], members_of, posthoc: dict[str, str],
             runways: dict | None = None, flagged: frozenset | set = frozenset()) -> tuple[dict, list[str]]:
    """The pure part: ``(surface file, notes)`` from manifests already read.  ``cells`` is ``{cell id: cell}``,
    ``wind_events`` the effective wind event of each airport (``None``: no event), ``members_of(icao)`` the pooled member
    frame (or ``None``), ``posthoc`` the declared defaults (``{cell id: arm}``), ``flagged`` the cells of them that are post-hoc decisions of the plan's
    amendments.  ``notes`` lists what was left out and why."""
    init = utc(pass_date)
    leads = list(sch.WIND_LEADS)
    notes: list[str] = []
    airports: dict[str, dict] = {}
    for icao in sch.AIRPORTS:
        entry: dict = {"status": "ok"}
        wi = _risk_inputs(cells, icao, "wind", wind, posthoc, notes)
        event = wind_events.get(icao, FROZEN_EVENT.get(icao))
        if wi and event is None:
            notes.append(f"{icao}|wind: no effective event (n/r), not shown")
            wi = None
        if wi:
            served, default, arms = wi
            blk = None
            ends = airport_ends(icao, runways)
            mem = members_of(icao)
            if mem is not None and len(mem):
                spec_mean = event == "aip_leib_cola_medio"
                blk = member_block(mem, ends, leads, use_mean_speed=spec_mean,
                                   peak=day_peak_spec(icao, event, runways, init, notes))
            entry["wind"] = wind_entry(icao, wind, served, default, arms, event, blk, f"{icao}|wind" in flagged, leads)
        fi = _risk_inputs(cells, icao, "fog", fog, posthoc, notes)
        if fi:
            served, default, arms = fi
            entry["fog"] = fog_entry(icao, fog, served, arms, default)
            if f"{icao}|fog" in flagged:
                entry["fog"]["posthoc"] = True
        if "wind" not in entry and "fog" not in entry:
            entry = {"status": "no_data", "reason": NO_DATA_REASON}
        airports[icao] = entry
    out = {"schema": sch.SCHEMA_VERSION, "kind": "surface", "pass_date": str(pass_date), "init_time": iso(init),
           "leads": leads, "valid_times": [iso(init + pd.Timedelta(hours=h)) for h in leads], "airports": airports}
    return sch.validate("surface", out), notes


def data_key(pass_date) -> str:
    """The key of the file in the site: ``days/20261215/surface``."""
    return f"days/{pass_date}/surface"


def build_surface(paths: pin.PanelPaths, pass_date, posthoc: dict[str, str] | None = None) -> tuple[dict, list[str]]:
    """The ``surface`` file of the pass ``pass_date`` and the notes of what was left out.  Reads the manifests (wind
    required, fog optional), ``cells.json``, the E4 events and the members; writes nothing."""
    pass_date = str(pass_date)
    wind = pin.read_manifest(paths, "wind", pass_date)
    fog_path = pin.manifest_path(paths, "fog", pass_date)
    fog = pin.read_manifest(paths, "fog", pass_date) if fog_path.is_file() else None
    cells = {c["cell"]: c for c in pin.read_cells(paths)["cells"]}
    events: dict[str, str | None] = {k: (None if v == "nr" else v) for k, v in pin.read_event_assignment(paths).items()}
    cache: dict[str, pd.DataFrame] = {}

    def members_of(icao: str):
        if icao not in cache:
            cache[icao] = pooled_members(paths, icao, pass_date)
        return cache[icao]

    ph = load_posthoc_defaults() if posthoc is None else posthoc
    flags = load_posthoc_flags() if posthoc is None else set()
    return assemble(pass_date, wind, fog, cells, events, members_of, ph, pin.read_runways(paths), flags)
