"""Report-level and rolling-window labels, restricted to one station."""
from __future__ import annotations

from collections.abc import Iterable
from functools import lru_cache

import numpy as np
import pandas as pd

from awr import crosswind, crosswind_spain, fog
from awr.nowcast.metar_text import Report, decode, label_versions


@lru_cache(maxsize=12)
def wind_event(station: str) -> crosswind_spain.WindEventSpec:
    """Effective wind event. LEBL and LEMD (E3) only count cases ending in the 07-23 local window."""
    if station in crosswind.PREFERENTIAL:
        cfg = crosswind.PREFERENTIAL[station]
        return crosswind_spain.WindEventSpec(
            station, "E3", "aip", tuple(cfg.bearings(station)), cfg.crosswind_kt, cfg.tailwind_kt,
            cfg.inclusive, local_window=cfg.local_window, tz=cfg.tz,
        )
    spec = crosswind_spain.effective_event(station)
    if spec is None:
        raise ValueError(f"{station}: no effective wind event")
    return spec


def wind_quantities(decoded: pd.DataFrame) -> pd.DataFrame:
    """Same quantities as clean_reports, retaining METAR and SPECI at the same time."""
    return decoded.assign(
        s=decoded["sknt"], g=np.fmax(decoded["gust"], decoded["sknt"]),
        vrb=decoded["is_vrb"] | decoded["drct"].isna(),
    )


def report_events(station: str, reports: Iterable[Report]) -> pd.DataFrame:
    versions = label_versions(report for report in reports if report.station == station)
    decoded = decode(versions)
    out = decoded[["valid"]].copy()
    out["wind"] = crosswind_spain.report_indicator(wind_event(station), wind_quantities(decoded))
    for event in ("v800", "v1500"):
        vis = decoded["vis_m"]
        out[event] = (vis < fog.V_THRESH[event]).where(vis.notna()).astype(float)
    return out


def window_labels(station: str, events: pd.DataFrame, valid_times, *, hours: int = 1) -> pd.DataFrame:
    """Vectorised labels over (valid − hours, valid]. For 3 h, return only S5 wind."""
    if hours not in (1, 3):
        raise ValueError("the label window must be 1 h or 3 h")
    ends = pd.DatetimeIndex(pd.to_datetime(valid_times, utc=True)).as_unit("ns")
    observations = pd.DatetimeIndex(events["valid"]).as_unit("ns")
    if ends.hasnans or observations.hasnans or not observations.is_monotonic_increasing:
        raise ValueError("window bounds must be present and observations sorted")
    left = observations.searchsorted(ends - pd.Timedelta(hours=hours), side="right")
    right = observations.searchsorted(ends, side="right")
    columns = ("wind",) if hours == 3 else ("wind", "v800", "v1500")
    minimum = crosswind_spain.MIN_REPORTS if hours == 3 else 2
    out = pd.DataFrame(index=ends)
    for col in columns:
        values = events[col].to_numpy(dtype=float)
        is_present = np.r_[0, np.cumsum(np.isfinite(values))]
        is_positive = np.r_[0, np.cumsum(values == 1)]
        out[f"{col}_reports"] = is_present[right] - is_present[left]
        out[col] = np.where(out[f"{col}_reports"] >= minimum, (is_positive[right] > is_positive[left]), np.nan)
    allowed = crosswind_spain.in_local_window(ends.to_numpy(), wind_event(station))
    out["wind"] = out["wind"].where(allowed)
    return out
