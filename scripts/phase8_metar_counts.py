#!/usr/bin/env python3
"""Development-only input inventory and provisional event counts for T2."""
from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from awr.custody import PHASE7_AIRPORTS, TEST_START
from awr.nowcast.custody import RESULTS, DevelopmentMetar
from awr.nowcast.labels import report_events, window_labels
from awr.nowcast.metar_text import from_iem
from awr.nowcast.tramo import CUT_DELAY, INTERNAL_START, TRAIN_START, VALIDATION_START


def counts(reader: DevelopmentMetar, site: str, lat_min: int) -> list[dict]:
    reports = list(from_iem(site, reader.metar(site, columns=["valid", "metar"])))
    reports = [report for report in reports if TRAIN_START <= report.observed_at < TEST_START]
    observations = report_events(site, reports)
    predictor_times = pd.DatetimeIndex(sorted({r.observed_at for r in reports if not r.is_correction}))
    report_counts = {
        "reports": len(reports),
        "cor": sum(r.is_correction for r in reports),
        "speci": sum(r.report_type == "SPECI" for r in reports),
        "duplicates": len(reports) - len({r.key for r in reports}),
    }
    out = [{"airport": site, "tramo": "2012-2024", "event": "reports", "lat_metar_min": lat_min, **report_counts}]
    delay = pd.Timedelta(minutes=lat_min)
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
            values["t0"] = t0s[keep]
            chunks.append(values)
        cases = pd.concat(chunks, ignore_index=True)
        for event in ("wind", "v800", "v1500"):
            detected = cases[event].eq(1)
            absent = cases[event].eq(0)
            offset = pd.Timedelta(hours=0 if event == "wind" else 12)
            days = (cases["t0"] - offset).dt.normalize()
            weeks = ((cases["t0"] - TRAIN_START) // pd.Timedelta(days=7)).to_numpy()
            out.append({
                "airport": site, "tramo": period, "event": event, "lat_metar_min": lat_min,
                "cases": int(detected.sum() + absent.sum()), "events": int(detected.sum()),
                "days_with": days[detected].nunique(), "days_without": days[absent].nunique(),
                "weeks_with": len(np.unique(weeks[detected])), "weeks_without": len(np.unique(weeks[absent])),
            })
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lat-metar-min", type=int, default=10)
    parser.add_argument("--site", choices=PHASE7_AIRPORTS)
    args = parser.parse_args()
    if args.lat_metar_min < 10:
        parser.error("METAR latency cannot be below 10 min")
    reader = DevelopmentMetar()
    sites = (args.site,) if args.site else PHASE7_AIRPORTS
    table = pd.DataFrame(row for site in sites for row in counts(reader, site, args.lat_metar_min))
    if args.site:
        print(table.to_csv(index=False), end="")
    else:
        table.convert_dtypes().to_csv(RESULTS / "metar_dev_counts.csv", index=False)
