#!/usr/bin/env python3
"""Development-only input inventory and provisional event counts for T2."""
from __future__ import annotations

import argparse

import pandas as pd

from awr.custody import PHASE7_AIRPORTS, TEST_START
from awr.nowcast.asof import LAT_METAR
from awr.nowcast.custody import RESULTS, DevelopmentMetar
from awr.nowcast.labels import report_events, wind_event, window_labels
from awr.nowcast.metar_text import from_iem
from awr.nowcast.tramo import CUT_DELAY, INTERNAL_START, TRAIN_START, VALIDATION_START


def sample_counts(cases: pd.DataFrame, event: str, anchor: pd.Timestamp) -> dict:
    """Plan 3.5. Units are assigned by t_k (``valid``); one is "without" only if none of its cases has the event."""
    labelled = cases.loc[cases[event].notna()]
    detected = labelled[event].eq(1)
    offset = pd.Timedelta(hours=0 if event == "wind" else 12)  # fog nights run from 12 to 12 UTC
    days = (labelled["valid"] - offset).dt.normalize()
    weeks = (labelled["valid"] - anchor) // pd.Timedelta(days=7)
    days_with, weeks_with = set(days[detected].unique()), set(weeks[detected].unique())
    days_all, weeks_all = set(days.unique()), set(weeks.unique())
    return {
        "cases": len(labelled), "events": int(detected.sum()),
        "days_with": len(days_with), "days_without": len(days_all - days_with),
        "weeks_with": len(weeks_with), "weeks_without": len(weeks_all - weeks_with),
        "blocks_7d": len(weeks_all),
    }


def counts(reader: DevelopmentMetar, site: str, lat_min: int) -> list[dict]:
    reports = list(from_iem(site, reader.metar(site, columns=["valid", "metar"])))
    reports = [report for report in reports if TRAIN_START <= report.observed_at < TEST_START]
    observations = report_events(site, reports)
    predictor_times = pd.DatetimeIndex(sorted({r.observed_at for r in reports if not r.is_correction}))
    report_counts = {
        "reports": len(reports),
        "cor": sum(r.is_correction for r in reports),
        "speci": "no identificable en IEM",  # the archive text keeps no METAR/SPECI prefix
        "duplicates": len(reports) - len({r.key for r in reports}),
    }
    out = [{"airport": site, "tramo": "2012-2024", "event": "reports", "lat_metar_min": lat_min, **report_counts}]
    delay = pd.Timedelta(minutes=lat_min)
    wind = wind_event(site)
    window = {}
    if wind.local_window:
        window = {"local_window": "{:02}-{:02} {}".format(*wind.local_window, wind.tz)}
    for start, stop, period in (
        (TRAIN_START, INTERNAL_START, "entrenamiento"),
        (INTERNAL_START, VALIDATION_START, "validacion_interna"),
        (VALIDATION_START, TEST_START, "validacion"),
    ):
        t0s = pd.date_range(start + pd.Timedelta("20min"), stop, freq="30min", inclusive="left")
        cutoff = t0s - CUT_DELAY
        n = predictor_times.searchsorted(cutoff - delay, side="right")
        has_metar = n > predictor_times.searchsorted(cutoff - pd.Timedelta("2h"), side="left")
        chunks = []
        for lead in range(1, 7):
            valid = t0s + pd.Timedelta(hours=lead)
            keep = has_metar & (cutoff >= start) & (valid < stop)
            values = window_labels(site, observations, valid[keep])
            values["valid"] = valid[keep]
            chunks.append(values)
        cases = pd.concat(chunks, ignore_index=True)
        for event in ("wind", "v800", "v1500"):
            out.append({
                "airport": site, "tramo": period, "event": event, "lat_metar_min": lat_min,
                **sample_counts(cases, event, start), **(window if event == "wind" else {}),
            })
    return out


def main(argv: list[str] | None = None) -> None:
    fixed = int(LAT_METAR.total_seconds() // 60)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lat-metar-min", type=int, default=fixed)
    parser.add_argument("--site", choices=PHASE7_AIRPORTS)
    args = parser.parse_args(argv)
    if args.lat_metar_min != fixed:
        parser.error(f"METAR latency is fixed at {fixed} min (amendment A1.1)")
    reader = DevelopmentMetar()
    sites = (args.site,) if args.site else PHASE7_AIRPORTS
    table = pd.DataFrame(row for site in sites for row in counts(reader, site, args.lat_metar_min))
    if args.site:
        print(table.to_csv(index=False), end="")
    else:
        table.convert_dtypes().to_csv(RESULTS / "metar_dev_counts.csv", index=False)


if __name__ == "__main__":
    main()
