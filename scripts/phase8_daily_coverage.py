#!/usr/bin/env python3
"""Coverage of the daily series verified on disk, preliminary T4."""
import pandas as pd

from awr.custody import PHASE7_AIRPORTS
from awr.nowcast.custody import RESULTS
from awr.nowcast.daily import published_test, rolling_b, wind_a0

if __name__ == "__main__":
    sources = [wind_a0(site) for site in PHASE7_AIRPORTS]
    sources += [load(risk) for risk in ("wind", "fog") for load in (rolling_b, published_test)]
    data = pd.concat(sources, ignore_index=True)
    data["period"] = data["init_time"].dt.year
    group = ["icao", "risk", "event", "series", "period", "source", "source_sha256", "hash_scope", "keys_sha256"]
    result = data.groupby(group, dropna=False).agg(
        first_init=("init_time", "min"), last_init=("init_time", "max"), rows=("p", "size"),
        present=("p", "count"), first_fit_cut=("fit_cut", "min"), last_fit_cut=("fit_cut", "max"),
    )
    result["coverage"] = result["present"] / result["rows"]
    result.to_csv(RESULTS / "daily_series_preliminary.csv")
