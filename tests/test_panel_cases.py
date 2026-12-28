"""The two days of the «Does it work?» screen: the rule on a small synthetic table and the guard on the sealed window."""
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

_spec = importlib.util.spec_from_file_location("phase7_panel_cases", Path(__file__).resolve().parent.parent / "scripts" / "phase7_panel_cases.py")
C = importlib.util.module_from_spec(_spec)
sys.modules["phase7_panel_cases"] = C
_spec.loader.exec_module(C)


def _day(init, p, over, scored=(2, 3, 4, 5, 6, 7), drop=None):
    t0 = pd.Timestamp(init, tz="UTC")
    rows = []
    for k, lead in enumerate(range(24, 49, 3)):
        if drop == lead:
            continue
        rows.append({"site": "LEMD", "init_time": t0, "lead_h": lead, "valid_time": t0 + pd.Timedelta(hours=lead), "E3": float(over) if k in scored else np.nan,
                     "L1c_p_E3": p, "y_gust": 10.0})
    return rows


def _table():
    rows = []
    rows += _day("2025-03-01", 0.9, 1) + _day("2025-03-02", 0.95, 1) + _day("2025-03-03", 0.99, 1, drop=30)  # the last one has no full set of leads
    rows += _day("2025-03-04", 0.2, 0) + _day("2025-03-05", 0.6, 0) + _day("2025-03-06", 0.8, 0, scored=(2, 3, 4, 5, 6))  # 5 scored hours: not the full set
    rows += _day("2025-03-07", 0.99, 0.0, scored=())  # nothing scored: no day
    return pd.DataFrame(rows)


def test_the_rule_picks_the_highest_mean_probability_in_each_group():
    out = C.build_from(_table(), "x" * 64)
    ids = {c["id"]: c for c in out["cases"]}
    assert ids["hit"]["issue"] == "2025-03-02" and ids["hit"]["day"] == "2025-03-03"
    assert ids["false_alarm"]["issue"] == "2025-03-05"
    assert out["n_days"] == 4 and out["input_sha256"] == "x" * 64
    r = ids["hit"]["rows"]
    assert len(r) == 9 and [x["over"] for x in r].count(None) == 3 and r[2]["over"] is True and set(r[0]) == {"lead_h", "valid", "p", "gust_kt", "over"}


def test_a_late_valid_time_is_refused():
    df = pd.concat([_table(), pd.DataFrame(_day("2026-12-01", 0.5, 1))])
    with pytest.raises(ValueError, match="sealed window"):
        C.days(df)


def test_the_file_holds_no_date_of_the_sealed_window():
    import json
    f = Path(__file__).resolve().parent.parent / "results" / "phase7" / "panel" / "cases.json"
    c = json.loads(f.read_text())
    assert c["period"][1] < "2026-12-01" and all(x["valid"] < "2026-12-01" for k in c["cases"] for x in k["rows"])
    assert [k["id"] for k in c["cases"]] == ["hit", "false_alarm"]
