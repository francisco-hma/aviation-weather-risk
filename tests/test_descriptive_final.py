"""Reliability and skill by lead window of the model shown (``awr.descriptive_final`` and ``scripts/phase7_descriptive_final.py``)."""
import importlib.util

import numpy as np
import pandas as pd
import pytest

from awr import descriptive_final as dfn
from awr.prospective_common import REPO

spec = importlib.util.spec_from_file_location("phase7_descriptive_final", REPO / "scripts" / "phase7_descriptive_final.py")
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


def test_wilson_hand_values():
    lo, hi = dfn.wilson(5, 10)
    assert (lo, hi) == pytest.approx((0.2366, 0.7634), abs=1e-3)
    assert dfn.wilson(0, 10)[0] == 0.0 and dfn.wilson(10, 10)[1] == pytest.approx(1.0) and dfn.wilson(0, 0) is None


def test_reliability_bins_counts_and_the_last_bin_holds_one():
    p = np.array([0.0, 0.05, 0.1, 0.19, 0.95, 1.0])
    o = np.array([0, 1, 0, 1, 1, 1], float)
    r = dfn.reliability(p, o)
    assert [b["n"] for b in r] == [2, 2, 0, 0, 0, 0, 0, 0, 0, 2] and sum(b["n"] for b in r) == 6
    assert r[0]["obs_freq"] == 0.5 and r[9]["obs_freq"] == 1.0 and r[2]["obs_freq"] is None and r[2]["ci"] is None
    assert r[9]["mean_p"] == pytest.approx(0.975) and r[0]["ci"][0] < 0.5 < r[0]["ci"][1]
    assert (r[0]["lo"], r[0]["hi"], r[9]["lo"], r[9]["hi"]) == (0.0, 0.1, 0.9, 1.0)


def _synthetic():
    rng = np.random.default_rng(5)
    rows = []
    for icao in ("AAAA", "BBBB"):
        for day in range(400):
            for lead in range(9, 73, 3):
                t = rng.beta(1, 9)
                o = float(rng.random() < t)
                rows.append({"hazard": "wind", "icao": icao, "event": "main", "case_id": f"{day}_{lead}",
                             "init_time": pd.Timestamp("2025-01-01", tz="UTC") + pd.Timedelta(days=day), "lead_h": float(lead),
                             "p_A0": 0.1, "p_B": float(np.clip(t + rng.normal(0, 0.03), 0, 1)), "p_C": 0.1,
                             "p_A0_nocorr": float(np.clip(t + rng.normal(0, 0.2), 0, 1)), "o": o})
    return pd.DataFrame(rows)


def test_compute_per_cell_windows_arm_shown_and_the_reference_columns():
    d = _synthetic()
    labels = d[script.KEYS + ["o"]]
    pred = d.drop(columns="o")
    pred = pd.concat([pred, pred.assign(hazard="fog", event="V800", lead_h=np.nan).drop_duplicates(["icao", "init_time"])], ignore_index=True)
    labels = pd.concat([labels, labels.assign(hazard="fog", event="V800").drop_duplicates(["icao", "case_id"])], ignore_index=True)
    fog_labels = pred[pred.hazard == "fog"][script.KEYS].merge(labels.drop_duplicates(script.KEYS), on=script.KEYS, how="left")
    labels = pd.concat([labels[labels.hazard == "wind"], fog_labels.fillna({"o": 0.0})], ignore_index=True)
    shown = {"AAAA|wind": "B", "BBBB|wind": "C", "AAAA|fog": "B", "BBBB|fog": "C"}
    rel_cell, rel_risk, skill = script.compute(pred, labels, shown)
    assert set(rel_cell["icao"]) == {"AAAA", "BBBB"} and set(rel_cell["arm"]) == {"B", "C"}
    assert (rel_cell.groupby(["risk", "icao"])["n"].sum() > 0).all() and len(rel_cell) == 4 * 10
    assert set(rel_risk["risk"]) == {"wind", "fog"} and (rel_risk.groupby("risk")["n"].sum() > 0).all()
    w = skill[(skill.risk == "wind")]
    assert set(w["window"]) == {"9-24", "27-48", "51-72", "all"} and set(skill[skill.risk == "fog"]["window"]) == {"all"}
    a = w[(w.icao == "AAAA") & (w.window == "all")].iloc[0]
    assert a.arm == "B" and a.bss_vs_c > 0 and a.bss_vs_raw > a.bss_vs_c and a.bss_vs_c_lo < a.bss_vs_c < a.bss_vs_c_hi
    assert a.n_cases == 400 * 22  # every lead of the common cases
    parts = w[(w.icao == "AAAA") & (w.window != "all")]["n_cases"].sum()
    assert parts == a.n_cases  # the three windows partition the leads
    c = w[(w.icao == "BBBB") & (w.window == "all")].iloc[0]
    assert c.arm == "C" and c.bss_vs_c == 0.0 and c.bss_vs_c_lo == 0.0 and c.bss_vs_c_hi == 0.0  # C against C: 0 by construction
    assert skill[skill.risk == "fog"].bss_vs_raw.isna().all()  # no raw reference in fog
