#!/usr/bin/env python3
"""Per-report wind parity between the raw-text reader and the IEM decoded columns, development data only."""
from __future__ import annotations

import numpy as np
import pandas as pd

from awr.crosswind_spain import report_indicator
from awr.custody import PHASE7_AIRPORTS, TEST_START
from awr.nowcast.custody import RESULTS, DevelopmentMetar
from awr.nowcast.labels import wind_event, wind_quantities
from awr.nowcast.metar_text import decode, from_iem, label_versions
from awr.nowcast.tramo import TRAIN_START

_COLUMNS = ["valid", "drct", "sknt", "gust", "is_vrb", "metar"]


def parity(site: str, frame: pd.DataFrame) -> dict:
    """Decoder parity row by row, so both sides see the same report; version choice is measured apart.

    Equal wind quantities must give an equal indicator. The version columns compare, with one decoder,
    the row the labels keep (COR first) with the last row with an IEM speed (``clean_reports``). When
    that last row has no text, the choice cannot be compared and is counted apart.
    """
    frame = frame.loc[frame["valid"].ge(TRAIN_START) & frame["valid"].lt(TEST_START)].reset_index(drop=True)
    has_text = frame["metar"].map(lambda raw: isinstance(raw, str) and bool(raw.strip()))
    source = frame.index[has_text]  # position in the full frame of each report
    rows = frame.loc[source].reset_index(drop=True)
    reports = list(from_iem(site, rows))  # one report per row, in row order
    spec = wind_event(site)
    text, iem = wind_quantities(decode(reports)), wind_quantities(rows)
    text_event, iem_event = report_indicator(spec, text), report_indicator(spec, iem)
    comparable = rows["sknt"].notna().to_numpy()
    same_wind = np.logical_and.reduce(
        [np.isclose(text[col], iem[col], atol=0.01, equal_nan=True) for col in ("s", "g", "drct")]
    ) & (text["vrb"].to_numpy(bool) == iem["vrb"].to_numpy(bool))
    differs = comparable & ~np.isclose(text_event, iem_event, equal_nan=True)

    position = {id(report): i for i, report in enumerate(reports)}
    kept = {report.observed_at: position[id(report)] for report in label_versions(reports)}
    row_of = {full: i for i, full in enumerate(source)}
    last = frame.loc[frame["sknt"].notna()].drop_duplicates("valid", keep="last")
    chosen = [(kept[time], row_of.get(full)) for full, time in last["valid"].items() if time in kept]
    pairs = [(i, j) for i, j in chosen if j is not None]
    raw = rows["metar"].to_numpy()
    compared = int(comparable.sum())
    return {
        "airport": site, "compared": compared, "iem_without_speed": int((~comparable).sum()),
        "iem_without_text": int((~has_text & frame["sknt"].notna()).sum()),
        "wind_differs": int((comparable & ~same_wind).sum()), "indicator_differs": int(differs.sum()),
        "indicator_differs_same_wind": int((differs & same_wind).sum()),
        "indicator_differs_pct": round(100 * differs.sum() / max(compared, 1), 4),
        "instants_with_versions": int(rows.groupby("valid")["metar"].nunique().gt(1).sum()),
        "version_choice_not_comparable": len(chosen) - len(pairs),
        "version_choice_differs": sum(raw[i] != raw[j] for i, j in pairs),
        "version_indicator_differs": sum(not np.isclose(text_event[i], text_event[j], equal_nan=True) for i, j in pairs),
    }


if __name__ == "__main__":
    reader = DevelopmentMetar()
    table = pd.DataFrame(parity(site, reader.metar(site, columns=_COLUMNS)) for site in PHASE7_AIRPORTS)
    table.to_csv(RESULTS / "g0/metar_parity.csv", index=False)
    print(table.to_csv(index=False), end="")
