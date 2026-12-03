"""Per-issue METAR features from inputs already selected by the as-of reader."""
from __future__ import annotations

import numpy as np
import pandas as pd

from awr.crosswind_spain import report_indicator
from awr.nowcast.asof import Inputs
from awr.nowcast.labels import wind_event, wind_quantities
from awr.nowcast.metar_text import decode
from awr.nowcast.tramo import Case
from awr.runways import wind_components

_LOOKBACK = pd.Timedelta(hours=6)
_RECENT = pd.Timedelta(hours=2)


def metar_features(station: str, case: Case, inputs: Inputs) -> dict[str, float] | None:
    """Feature block shared by the six leads, or None without a recent report."""
    reports = tuple(r for r in inputs.metar if case.cutoff - _LOOKBACK <= r.observed_at <= case.cutoff)
    if not reports or reports[-1].observed_at < case.cutoff - _RECENT:
        return None
    data = wind_quantities(decode(reports)).set_index("valid")
    event = wind_event(station)
    data["wind_event"] = report_indicator(event, data)
    data["log_vis_m"] = np.log(data["vis_m"].clip(lower=1))
    data["dewpoint_depression_c"] = data["temp_c"] - data["dewp_c"]
    ends = {}
    for i, bearing in enumerate(event.bearings, start=1):
        head, cross = wind_components(data["g"], data["drct"], bearing)
        speed = data["g"].where(data["vrb"])
        ends[f"crosswind_kt_{i}"] = speed.combine_first(pd.Series(cross, index=data.index))
        ends[f"tailwind_kt_{i}"] = speed.combine_first(pd.Series(np.maximum(-head, 0), index=data.index))
    data = data.assign(**ends)

    continuous = ["s", "g", "gust", *ends, "log_vis_m", "bkn_ovc_ft", "vv_ft",
                  "temp_c", "dewp_c", "dewpoint_depression_c", "qnh_hpa"]
    rows = data.iloc[-1]
    result = {name: float(rows[name]) for name in continuous}
    result.update(
        gust_missing=float(pd.isna(rows["gust"])), variable_wind=float(rows["vrb"]),
        rvr_present=float(rows["rvr_n"] > 0), vv_present=float(rows["vv_present"]),
        fg=float(rows["fg"]), br=float(rows["br"]), dz=float(rows["dz"]), ra=float(rows["ra"]),
        last_wind_event=float(rows["wind_event"]), wind_event_last_two=float(data["wind_event"].tail(2).max()),
        wind_events_6h=float(data["wind_event"].sum(min_count=1)),
    )
    for hours in (1, 2, 3):
        at = data.index.searchsorted(data.index[-1] - pd.Timedelta(hours=hours), side="right") - 1
        for name in continuous:
            previous = data[name].iloc[at] if at >= 0 else np.nan
            result[f"d{hours}h_{name}"] = float(rows[name] - previous)
    for name, condition in (
        ("hours_since_wind_event", data["wind_event"].eq(1)),
        ("hours_since_vis_below_1000", data["vis_m"].lt(1000)),
    ):
        result[name] = (
            float((case.cutoff - data.index[condition][-1]) / pd.Timedelta(hours=1)) if condition.any() else np.nan
        )
    return result
