#!/usr/bin/env python3
"""G0 table of the daily series (A0 and B) by airport, risk and period.  Run ``phase8_fog_a0.py`` first.

Only probabilities and case keys are read; the phase 7 pass manifests are read, never written.
"""
import argparse
import json

import pandas as pd

from awr import crosswind_spain
from awr.custody import PHASE7_AIRPORTS
from awr.nowcast.asof import DAILY_DELAY
from awr.nowcast.custody import REPO, RESULTS, DailySources
from awr.nowcast.daily import (
    PUBLISHED_REPO,
    coverage_table,
    fog_a0_dev,
    published_test,
    rolling_b,
    scheduled_cases,
    wind_a0,
)
from awr.nowcast.labels import wind_event
from awr.nowcast.live_daily import live_coverage
from awr.nowcast.tramo import utc

WINDOWS = REPO / "results/phase7/prospective_windows.json"
IFS_GAP = (utc("2024-04-01"), utc("2024-11-12"))


def wind_2024_denominators(frames: list[pd.DataFrame]) -> pd.DataFrame:
    """Wind A0 of 2024 under both denominators: every row of the source file (preliminary table) and the
    scheduled cases (leads 9-72 h inside the local window), with what takes each missing row."""
    rows = []
    for site, data in zip(PHASE7_AIRPORTS, frames, strict=True):
        data = data[data["init_time"].dt.year == 2024]
        gap = data["init_time"].between(IFS_GAP[0], IFS_GAP[1])
        valid = data["init_time"] + pd.to_timedelta(data["lead_h"], unit="h")
        inside = pd.Series(crosswind_spain.in_local_window(valid.to_numpy(), wind_event(site)), index=data.index)
        lacking = data["p"].isna()
        cases = scheduled_cases(site, "wind", 2024)  # the calendar, also the rows the source file lacks
        found = cases.merge(data[["init_time", "lead_h", "p"]], how="left", validate="one_to_one")["p"]
        rows.append({
            "aeropuerto": site,
            "preliminar_filas": len(data), "preliminar_presentes": int((~lacking).sum()),
            "preliminar_cobertura": round(float((~lacking).mean()), 4),
            "faltan_solo_hueco_ifs": int((lacking & gap & inside).sum()),
            "faltan_solo_franja": int((lacking & ~gap & ~inside).sum()),
            "faltan_hueco_y_franja": int((lacking & gap & ~inside).sum()),
            "faltan_otra_causa": int((lacking & ~gap & inside).sum()),
            "nuevo_casos": len(cases), "nuevo_presentes": int(found.count()),
            "nuevo_cobertura": round(found.count() / len(cases), 4),
        })
    return pd.DataFrame(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", default=None, help="last t_cut of the live coverage (UTC); default: now")
    end = parser.parse_args().as_of or pd.Timestamp.now(tz="UTC").floor("30min")
    wind = [wind_a0(site) for site in PHASE7_AIRPORTS]
    published = DailySources(repo=PUBLISHED_REPO)  # test_predictions.parquet, digest checked, never copied
    frames = [*wind, rolling_b("wind"), rolling_b("fog"), published_test("wind", published),
              published_test("fog", published), fog_a0_dev()]
    table = coverage_table(pd.concat(frames, ignore_index=True))
    unexplained = table[(table["presentes"] == 0) & table["motivo"].eq("")]
    if len(unexplained):
        raise SystemExit(f"absent without a known reason:\n{unexplained.to_string(index=False)}")
    day0 = pd.Timestamp(json.loads(WINDOWS.read_text())["wind"]["day0"])
    live = live_coverage(day0 + DAILY_DELAY, end)  # from the first cut that can use the pass of day 0
    pd.concat([table, live], ignore_index=True).to_csv(RESULTS / "g0/daily_series.csv", index=False)
    wind_2024_denominators(wind).to_csv(RESULTS / "g0/wind_a0_2024_denominators.csv", index=False)


if __name__ == "__main__":
    main()
