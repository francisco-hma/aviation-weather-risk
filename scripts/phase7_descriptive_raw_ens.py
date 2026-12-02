"""Descriptive post-test: the model the panel shows against the RAW ECMWF IFS ENS + NOAA GEFS ensemble, wind of the ten new airports.

    ~/.venvs/awr/bin/python scripts/phase7_descriptive_raw_ens.py                  # labels through the opened test (see below)
    ~/.venvs/awr/bin/python scripts/phase7_descriptive_raw_ens.py --labels FILE    # labels (hazard, icao, event, case_id, o) already read

The raw reference is ``p_A0_nocorr`` (fraction of the 82 pooled members that meet the event, no speed correction) of
``results/phase7/test/test_predictions.parquet``; the arms are A0, B and C of the same file.  The labels of the 2025+ test are the ones
``awr.m4_entry.labels`` gives for the sealed keys; reading them needs the opening order of the custody
(``awr.custody.authorize_opening``, read only).  Nothing of the freeze, the custody or ``results/phase7/test`` is written; the output goes to
``results/phase7/descriptive_raw_ens/`` (``vs_raw_wind.csv``, ``summary.json``, ``README.md``).  Fog is NOT compared (README).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from awr import descriptive_raw_ens as dre  # noqa: E402
from awr import significance as sg  # noqa: E402

TEST = ROOT / "results" / "phase7" / "test"
OUT = ROOT / "results" / "phase7" / "descriptive_raw_ens"
KEYS = ["hazard", "icao", "event", "case_id"]
ARMS = ("A0", "B", "C")


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_labels(keys: pd.DataFrame) -> pd.DataFrame:
    """The observed event of every sealed key, through the opened test (read only)."""
    from awr import custody as cu
    from awr import m4_entry as m4
    frozen = json.loads((ROOT / "results" / "phase7" / "frozen_choices.json").read_text())
    return m4.labels(cu.authorize_opening(), keys, frozen)[[*KEYS, "o"]]


def compute(pred: pd.DataFrame, labels: pd.DataFrame) -> pd.DataFrame:
    w = pred[(pred["hazard"] == "wind") & (pred["event"] == "main")]
    m = w.merge(labels, on=KEYS, how="inner", validate="one_to_one")
    rows = []
    for icao, g in m.groupby("icao", sort=True):
        g = g[g[["o", "p_A0_nocorr", *[f"p_{a}" for a in ARMS]]].notna().all(axis=1)].reset_index(drop=True)
        res = dre.pct_less_error(g["init_time"], g["o"], g["p_A0_nocorr"], {a: g[f"p_{a}"] for a in ARMS})
        for arm, r in res.items():
            rows.append({"hazard": "wind", "icao": icao, "event": "main", "arm": arm, "reference": "raw_ens_fraction",
                         "pct_less_error": r["pct_less_error"], "ci_lo": None if r["ci"] is None else r["ci"][0],
                         "ci_hi": None if r["ci"] is None else r["ci"][1], "brier_arm": r["brier_arm"], "brier_raw": r["brier_raw"],
                         "n_cases": r["n_cases"], "n_events": r["n_events"], "n_blocks": r["n_blocks"], "low_events": r["low_events"]})
    return pd.DataFrame(rows)


README = """# Wind of the ten new airports against the raw IFS ENS + GEFS ensemble (descriptive, post-test)

**Descriptive, after the opening of the 2025+ test. It is not a contrast of the plan and draws no verdict.** Nothing of the freeze, the
custody or `results/phase7/test` is written.

* Raw reference: fraction of the pooled IFS ENS (51) + GEFS (31) members that meet the event, with no speed correction and no
  calibration (`p_A0_nocorr` of `test_predictions.parquet`; 83 distinct values, k / 82). It is what the professional ensembles say
  as they are.
* Arms: A0 (phase-1 procedure), B (new global model V5), C (climatology), from the same file; event `main` (the effective event of each airport).
* `pct_less_error = 100 x (1 - Brier(arm) / Brier(raw))` on the paired cases (arm, raw and label all present). Positive: less error
  than the raw ensemble. 95 % interval: block bootstrap, blocks of 7 days by initialisation date, 10 000 resamples, seed 20261201
  (`awr.significance`), nominal and uncorrected.
* `low_events` is true where there are fewer than 20 events: the figure is given and flagged.
* **Fog is not compared.** The raw models give no visibility probability; the only raw reference of phase 3 (L0: share of members with
  RH2m >= 95 % and wind <= 3 m/s) is a proxy rule of ours, judged by discrimination, never scored as a probability of the event.
"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--labels", type=Path, help="parquet or csv with hazard, icao, event, case_id, o (skips the custody)")
    a = ap.parse_args(argv)
    pred_path = TEST / "test_predictions.parquet"
    summ = json.loads((TEST / "summary.json").read_text())
    if sha256(pred_path) != summ["predictions_sha256"]:
        raise SystemExit("test_predictions.parquet does not match summary.json")
    pred = pd.read_parquet(pred_path, columns=[*KEYS, "init_time", "valid_time", "p_A0_nocorr", *[f"p_{x}" for x in ARMS]])
    if a.labels:
        labels = pd.read_parquet(a.labels) if a.labels.suffix == ".parquet" else pd.read_csv(a.labels)
    else:
        labels = read_labels(pred.loc[(pred["hazard"] == "wind") & (pred["event"] == "main"), [*KEYS, "valid_time"]])
    table = compute(pred, labels)
    OUT.mkdir(parents=True, exist_ok=True)
    table.to_csv(OUT / "vs_raw_wind.csv", index=False, float_format="%.6g")
    (OUT / "summary.json").write_text(json.dumps({
        "kind": "descriptive_post_test", "predictions_sha256": summ["predictions_sha256"], "recipe": sg.recipe(),
        "labels_rows": int(len(labels)), "cells": int(table["icao"].nunique()),
        "raw_reference": "p_A0_nocorr: fraction of the 82 pooled IFS ENS + GEFS members, no correction",
        "fog": "not compared: no raw visibility probability exists (README)"}, indent=1, sort_keys=True) + "\n")
    (OUT / "README.md").write_text(README)
    print(table.to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
