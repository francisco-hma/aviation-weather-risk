"""Phase 8, task T16: the 0-6 h block of the Verification tab (protocol 12.1, 13 and 14.1), made from files.

:func:`build` makes ``static/nowverif`` from the outputs of ``scripts/phase8_open_test.py --final``.  It has figures
only when ``test_opened.json`` records a completed opening, every output that record declares (shown here or not) is,
byte for byte, the one that opening wrote, and every file read here is among them.  Before that the block is ``pending``; with a record or a file that does not hold, ``unavailable``.
Neither of the two carries a figure, and the rehearsal on validation is never read.  It does not raise on a bad file:
the daily panel of phase 7 must go on.

Nothing is computed here: every value is that of its CSV or of ``summary.json``.
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

import pandas as pd

KEY = "static/nowverif"
TABLES = ("star.csv", "reliability.csv", "scores.csv", "metrics.csv")
FILES = (*TABLES, "contrasts.csv", "cells.csv", "coverage.csv", "summary.json")  # those read here
PRINCIPAL_COLUMNS = ("contrast_id", "hazard", "comparator", "estimate", "ci_lo", "ci_hi", "p", "p_adj", "n_cases",
                     "verdict", "verdict_14d")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _state(state: str, **content) -> dict:
    return {"schema": 1, "kind": "nowverif", "state": state, **content}


def _frame(data: bytes) -> pd.DataFrame:
    return pd.read_csv(io.BytesIO(data))


def _text(value) -> str:
    return "" if pd.isna(value) else str(value)


def _records(frame: pd.DataFrame) -> list[dict]:
    return [{k: None if pd.isna(v) else v for k, v in row.items()} for row in frame.to_dict("records")]


def build(results: Path | str) -> dict:
    """The block of ``results`` (``results/phase8``)."""
    results = Path(results)
    opened = results / "test_opened.json"
    if not opened.exists():
        return _state("pending")
    try:
        record = json.loads(opened.read_text())
        if record["status"] != "completed":
            return _state("pending")
        outputs = record["outputs"]
        raw = {name: (results / "test" / name).read_bytes() for name in {*outputs, *FILES}}
        if any(digest(data) != outputs[name] for name, data in raw.items()):
            return _state("unavailable")
        summary = json.loads(raw["summary.json"])
        if summary["period"] != "test":
            return _state("unavailable")
        contrasts = _frame(raw["contrasts.csv"])
        principal = contrasts.loc[contrasts["family"] == "principal", list(PRINCIPAL_COLUMNS)]
        units = _frame(raw["cells.csv"]).set_index("contrast_id")["units"]
        coverage = _frame(raw["coverage.csv"])  # protocol 13.1: by contrast, lead and version, over the airports
        coverage = coverage.loc[coverage["icao"] == "all"].drop(columns="icao")
        return _state(
            "opened",
            coverage={"columns": list(coverage), "rows": [list(row.values()) for row in _records(coverage)]},
            principal=[{**row, "airports": _text(units[row["contrast_id"]])} for row in _records(principal)],
            success=summary["success"], crossing=summary["crossing_lead_of_P_and_D_B"], airports=summary["airports"],
            **{name.removesuffix(".csv"): _records(_frame(raw[name])) for name in TABLES},
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return _state("unavailable")
