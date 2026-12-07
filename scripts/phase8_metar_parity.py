#!/usr/bin/env python3
"""Per-report wind parity between the raw-text reader and the IEM decoded columns, development data only."""
from __future__ import annotations

import numpy as np
import pandas as pd

from awr.crosswind_spain import clean_reports, report_indicator
from awr.custody import PHASE7_AIRPORTS, TEST_START
from awr.nowcast.custody import RESULTS, DevelopmentMetar
from awr.nowcast.labels import report_events, wind_event, wind_quantities
from awr.nowcast.metar_text import decode, from_iem, label_versions
from awr.nowcast.tramo import TRAIN_START

_COLUMNS = ["valid", "drct", "sknt", "gust", "is_vrb", "metar"]


def parity(site: str, frame: pd.DataFrame) -> dict:
    """Compare instants where IEM has a speed. Equal wind quantities must give an equal indicator."""
    frame = frame.loc[frame["valid"].ge(TRAIN_START) & frame["valid"].lt(TEST_START)]
    reports = list(from_iem(site, frame))
    text = wind_quantities(decode(label_versions(reports))).set_index("valid")
    text["event"] = report_events(site, reports)["wind"].to_numpy()
    iem = clean_reports(frame).set_index("valid")
    iem["event"] = report_indicator(wind_event(site), iem)
    both = text.index.intersection(iem.index)
    a, b = text.loc[both], iem.loc[both]
    same_wind = np.logical_and.reduce(
        [np.isclose(a[col], b[col], atol=0.01, equal_nan=True) for col in ("s", "g", "drct")]
    ) & (a["vrb"].to_numpy(bool) == b["vrb"].to_numpy(bool))
    differs = a["event"].to_numpy(float) != b["event"].to_numpy(float)
    return {
        "airport": site, "compared": len(both), "iem_without_speed": len(text.index.difference(iem.index)),
        "iem_without_text": len(iem.index.difference(text.index)), "wind_differs": int((~same_wind).sum()),
        "indicator_differs": int(differs.sum()), "indicator_differs_same_wind": int((differs & same_wind).sum()),
        "indicator_differs_pct": round(100 * differs.sum() / max(len(both), 1), 4),
    }


if __name__ == "__main__":
    reader = DevelopmentMetar()
    table = pd.DataFrame(parity(site, reader.metar(site, columns=_COLUMNS)) for site in PHASE7_AIRPORTS)
    table.to_csv(RESULTS / "g0/metar_parity.csv", index=False)
    print(table.to_csv(index=False), end="")
