#!/usr/bin/env python3
"""Night coverage of the prospective fog contrasts (protocol 15.6, plan 7.6), from development METAR 2012-2024.

    ~/.venvs/awr/bin/python scripts/phase8_night_coverage.py      # writes results/phase8/g0/night_coverage.csv

Cases are those of ``phase8_metar_counts.py`` (t0 at :20 / :50, k = 1..6, event V800).  Per airport and population (H2:
all hours; H4: t_k from 00 to 12 UTC): the share of V800 = 1 cases whose t_k falls in [22, 08) local time, and the cases
and events left with 100 % coverage, 50 % (whole nights lost at random: half of those of the night emissions, t0 in
[22, 08) local, and all those of the day, analytically) and daytime only (emissions with t0 in [08, 22) local), with ``factor`` = sqrt(events at 100 % / events of the scenario).  The minimum
detectable effect needs the standard error of a fitted contrast: at G3 it is that of H2 / H4 in ``power.csv`` times
``factor``.
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))

import pandas as pd  # noqa: E402
from phase8_metar_counts import FOG_EXCLUDED, grid_cases, load_reports  # noqa: E402

from awr.custody import PHASE7_AIRPORTS, TEST_START  # noqa: E402
from awr.nowcast.asof import LAT_METAR  # noqa: E402
from awr.nowcast.custody import RESULTS, DevelopmentMetar  # noqa: E402
from awr.nowcast.refs import FOG_HOURS  # noqa: E402
from awr.nowcast.tramo import TRAIN_START  # noqa: E402

OUT = RESULTS / "g0/night_coverage.csv"
POPULATIONS = ("H2", "H4")
SCENARIOS = ("100", "50", "day")
AGGREGATED = tuple(site for site in PHASE7_AIRPORTS if site != FOG_EXCLUDED)  # LEZL is shown apart


def local_zone(site: str) -> str:
    return "Atlantic/Canary" if site.startswith("GC") else "Europe/Madrid"


def factor(full: float, left: float) -> float:
    if full == 0:
        return float("nan")
    return math.sqrt(full / left) if left else float("inf")


def tallies(site: str, cases: pd.DataFrame) -> list[dict]:
    """One row per population and scenario of one airport; ``events_night`` counts the events with t_k at night."""
    labelled = cases.loc[cases["v800"].notna()]
    event = labelled["v800"].eq(1)
    hour = labelled["valid"].dt.tz_convert(local_zone(site)).dt.hour
    night = (hour >= 22) | (hour < 8)
    daytime = labelled["t0"].dt.tz_convert(local_zone(site)).dt.hour.between(8, 21)
    rows = []
    for population in POPULATIONS:
        mine = pd.Series(True, index=labelled.index)
        if population == "H4":
            mine = labelled["valid"].dt.hour.isin(FOG_HOURS)
        total, events = int(mine.sum()), int((mine & event).sum())
        day = (int((mine & daytime).sum()), int((mine & daytime & event).sum()))
        left = {"100": (total, events), "50": ((total + day[0]) / 2, (events + day[1]) / 2), "day": day}
        for scenario in SCENARIOS:
            rows.append({"airport": site, "population": population, "scenario": scenario,
                         "cases": left[scenario][0], "events": left[scenario][1],
                         "events_100": events, "events_night": int((mine & event & night).sum())})
    return rows


def table(rows: list[dict]) -> pd.DataFrame:
    """The airport rows plus ``ALL`` (the 11 of the fog contrasts, summed), with the share and the factor."""
    frame = pd.DataFrame(rows)
    pooled = frame.loc[frame["airport"].isin(AGGREGATED)]
    pooled = pooled.groupby(["population", "scenario"], sort=False)[
        ["cases", "events", "events_100", "events_night"]].sum().reset_index()
    out = pd.concat([frame, pooled.assign(airport="ALL")], ignore_index=True)
    out["night_fraction"] = out["events_night"] / out["events_100"].where(out["events_100"] > 0)
    out["factor"] = [factor(full, left) for full, left in zip(out["events_100"], out["events"], strict=True)]
    return out[["airport", "population", "scenario", "cases", "events", "night_fraction", "factor"]]


def main(argv: list[str] | None = None) -> None:
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args(argv)
    reader = DevelopmentMetar()
    rows = []
    for site in PHASE7_AIRPORTS:
        _, observations, predictor_times = load_reports(reader, site)
        rows += tallies(site, grid_cases(site, observations, predictor_times, TRAIN_START, TEST_START, LAT_METAR))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    table(rows).to_csv(OUT, index=False, lineterminator="\n")
    print(OUT)


if __name__ == "__main__":
    main()
