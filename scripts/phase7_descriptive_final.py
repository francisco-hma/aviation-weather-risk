"""Descriptive post-test: reliability and skill by lead window of the model the panel SHOWS in each cell (wind: ten new airports; fog: nine).

    ~/.venvs/awr/bin/python scripts/phase7_descriptive_final.py                 # labels through the opened test (read only), as the raw-ens script
    ~/.venvs/awr/bin/python scripts/phase7_descriptive_final.py --labels FILE   # labels (hazard, icao, event, case_id, o) already read
    ~/.venvs/awr/bin/python scripts/phase7_descriptive_final.py --lemd-lemg     # also LEMD and LEMG (see README): re-runs the per-case E-6 calculation
    ~/.venvs/awr/bin/python scripts/phase7_descriptive_final.py --only-lemd-lemg  # ONLY LEMD and LEMG: no label of the closed test is read

The shown arm of each cell is the ``default_arm`` of ``seals.switch`` in ``results/phase7/panel/seals.json`` (B almost everywhere; GCLP fog is C).
Predictions: ``results/phase7/test/test_predictions.parquet`` (read only; its hash is checked against ``summary.json``).  Labels as in
``scripts/phase7_descriptive_raw_ens.py``.  Nothing of the freeze, the custody or ``results/phase7/test`` is written; the output goes to
``results/phase7/descriptive_final/``.  Then ``scripts/phase7_panel_perf_final.py build`` writes the file of the panel.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from awr import descriptive_final as df_  # noqa: E402
from awr import significance as sg  # noqa: E402

TEST = ROOT / "results" / "phase7" / "test"
PANEL = ROOT / "results" / "phase7" / "panel"
OUT = ROOT / "results" / "phase7" / "descriptive_final"
KEYS = ["hazard", "icao", "event", "case_id"]
EVENT = {"wind": "main", "fog": "V800"}  # the headline subset of each risk (``frozen_choices.population``)
PERIOD = "2025-01-01 to 2026-11-30"


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_labels(keys: pd.DataFrame) -> pd.DataFrame:
    """The observed event of every sealed key, through the opened test (read only)."""
    from awr import custody as cu
    from awr import m4_entry as m4
    frozen = json.loads((ROOT / "results" / "phase7" / "frozen_choices.json").read_text())
    return m4.labels(cu.authorize_opening(), keys, frozen)[[*KEYS, "o"]]


def shown_arms() -> dict[str, str]:
    """``{cell id: arm the panel shows}`` from the switch table of the seals file."""
    sw = json.loads((PANEL / "seals.json").read_text())["switch"]["cells"]
    return {c["cell"]: c["default_arm"] for c in sw}


def window_rows(g: pd.DataFrame, arm: str, by_lead: bool, raw: bool) -> list[tuple[str, dict]]:
    """The skill rows of one cell: wind by lead window and all together; fog (one night per case) all together.  ``raw``: the raw
    ensemble column ``p_A0_nocorr`` is there."""
    out = []
    spans = [(k, (g["lead_h"] >= lo) & (g["lead_h"] <= hi)) for k, (lo, hi) in df_.WINDOWS.items()] if by_lead else []
    for name, m in [*spans, ("all", pd.Series(True, index=g.index))]:
        h = g[m]
        if h.empty:
            continue
        out.append((name, df_.skill(h["init_time"], h["o"], h[f"p_{arm}"], h["p_C"], h["p_A0_nocorr"] if raw else None)))
    return out


def compute(pred: pd.DataFrame, labels: pd.DataFrame, shown: dict[str, str]) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """``(reliability by cell, reliability by risk, skill by window)`` for the shown arm of every cell."""
    rel_cell, rel_risk, skill_rows = [], [], []
    pooled: dict[str, list[pd.DataFrame]] = {"wind": [], "fog": []}
    for risk, ev in EVENT.items():
        w = pred[(pred["hazard"] == risk) & (pred["event"] == ev)]
        m = w.merge(labels, on=KEYS, how="inner", validate="one_to_one")
        for icao, g in m.groupby("icao", sort=True):
            arm = shown[f"{icao}|{risk}"]
            need = ["o", f"p_{arm}", "p_C"] + (["p_A0_nocorr"] if risk == "wind" else [])
            g = g[g[need].notna().all(axis=1)].reset_index(drop=True)
            pooled[risk].append(g.assign(p=g[f"p_{arm}"]))
            for b in df_.reliability(g[f"p_{arm}"], g["o"]):
                rel_cell.append({"risk": risk, "icao": icao, "arm": arm, "source": "descriptive_post_test", **_flat(b)})
            for name, s in window_rows(g, arm, risk == "wind", risk == "wind"):
                skill_rows.append(_skill_row(risk, icao, arm, name, s, "descriptive_post_test"))
    for risk, parts in pooled.items():
        if parts:
            all_ = pd.concat(parts, ignore_index=True)
            for b in df_.reliability(all_["p"], all_["o"]):
                rel_risk.append({"risk": risk, "arm": "shown", "cells": len(parts), **_flat(b)})
    return pd.DataFrame(rel_cell), pd.DataFrame(rel_risk), pd.DataFrame(skill_rows)


def _flat(b: dict) -> dict:
    return {"bin_lo": b["lo"], "bin_hi": b["hi"], "n": b["n"], "mean_p": b["mean_p"], "obs_freq": b["obs_freq"],
            "ci_lo": None if b["ci"] is None else b["ci"][0], "ci_hi": None if b["ci"] is None else b["ci"][1]}


def _skill_row(risk, icao, arm, window, s, source) -> dict:
    r = {"risk": risk, "icao": icao, "arm": arm, "window": window, "source": source, "n_cases": s["n_cases"], "n_events": s["n_events"],
         "n_blocks": s["n_blocks"], "low_events": s["low_events"]}
    for ref in ("vs_c", "vs_raw"):
        x = s[ref]
        r[f"bss_{ref}"] = None if x is None else x["est"]
        r[f"bss_{ref}_lo"] = None if x is None or x["ci"] is None else x["ci"][0]
        r[f"bss_{ref}_hi"] = None if x is None or x["ci"] is None else x["ci"][1]
    return r


def fog_cell(e6, icao: str, frozen: dict, reader, p3: pd.DataFrame, log=print) -> tuple[pd.DataFrame, dict]:
    """V800 night 1 (morning issue) of ``icao`` with the frozen B (N7 = mean of N6 and N5), the frozen climatology C and the L1 of phase 3 on the common
    nights: the construction of ``fog_cell_lemg`` of the E-6 script with the airport as a parameter (that script is not edited).  LEMD and LEMG are not
    custodied: ensembles and METAR sit in ``$AWR_DATA_DIR`` and the labels are the METAR ones of phases 2 and 3 (as in E-6)."""
    m4, fr_, fog = e6.m4, e6.fr_, e6.fog
    desc = pd.read_csv(m4.data_path(frozen["e3_file"])).set_index("icao")
    members = [m4.load_model(frozen, k) for k in frozen["models"]["fog"]["B"]]
    c = m4.fog_case_frame(icao, reader, desc, e6.WIN_FOG)
    c["night"] = pd.DatetimeIndex(c["run"]).normalize() + pd.Timedelta(days=1)
    c = c[(c["night"] >= e6.START.tz_localize(None)) & (c["night"] <= e6.END.tz_localize(None))].reset_index(drop=True)
    c["p_B"] = np.mean([m.predict(c) for m in members], axis=0)
    metar = reader.metar(icao)
    rep = fr_.fog_parse(icao)(metar[["valid", "metar"]])
    nt = fog.night_table(rep, icao, c["night"].min(), c["night"].max()).reindex(c["night"])
    c["o"] = np.where(nt["ok"].fillna(False).to_numpy(bool), nt["v800"].to_numpy(float), np.nan)
    tabs = fr_.build_fog_tables(reader.asof, icao, e6.CUT, ["v800"])
    c["p_C"] = fr_.fog_climatology_forecast(tabs["C_v800"], pd.DatetimeIndex(c["night"]).tz_localize("UTC"))
    cur = p3[(p3["site"] == icao) & (p3["issue"] == "morning") & (p3["night_k"] == 1) & (p3["fold"] == "S" + p3["season"].astype(str))]
    cur = cur[["night", "L1_v800", "y_v800"]].rename(columns={"L1_v800": "p_current", "y_v800": "o_phase3"})
    m = c[["run", "night", "p_B", "p_C", "o"]].merge(cur, on="night", how="left")
    m["init_time"] = pd.DatetimeIndex(m["run"]).tz_localize("UTC")
    both = m["o"].notna() & m["o_phase3"].notna()
    diag = {"nights_B": int(len(c)), "nights_with_L1_of_phase3": int(m["p_current"].notna().sum()),
            "label_disagreements_vs_phase3": int((m.loc[both, "o"] != m.loc[both, "o_phase3"]).sum()),
            "months_with_L1": sorted({int(x) for x in pd.DatetimeIndex(m.loc[m["p_current"].notna(), "night"]).month})}
    ok = m[["p_B", "p_C", "o"]].notna().all(axis=1)
    diag["nights_scored"] = int(ok.sum())
    log(f"fog {icao}: {diag}")
    return m[ok].reset_index(drop=True), diag


def lemd_lemg() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame, dict]:
    """LEMD and LEMG: the per-case frames of the E-6 script (non-custodied airports; the model shown is B: V5 in wind and N7 in fog), re-run,
    because E-6 kept only its aggregates.  Wind by lead window against C and reliability (no raw column here: phase 2 gives the BSS against its raw
    pool L0).  Fog V800 night 1 at both: B against C on all the nights with a label, and against the L1 of phase 3 on the nights where it exists
    (``fog_vs_current.csv``: paired Brier difference B - L1 and BSS of B against C, ``awr.descriptive_e6``)."""
    spec = importlib.util.spec_from_file_location("e6_script", ROOT / "scripts" / "phase7_descriptive_lemd_lemg.py")
    e6 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(e6)
    e6.check_integrity()
    frozen = json.loads(e6.FROZEN.read_text())
    reader = e6.OpenReader()
    p2 = pd.read_parquet(e6.P2_CACHE, columns=["site", "init_time", "lead_h", "issue_year", "E3", "L1c_p_E3", "L2_p_E3"])
    p3 = pd.read_parquet(e6.P3_PRED, columns=["site", "issue", "night_k", "night", "season", "fold", "L1_v800", "L1_lvp", "y_v800", "y_lvp"])
    rel_cell, skill_rows, vs_cur, notes = [], [], [], {}
    for icao in ("LEMD", "LEMG"):
        m, diag = e6.wind_cell(icao, frozen, reader, p2)
        notes[f"wind_{icao}"] = diag
        for b in df_.reliability(m["p_B"], m["o"]):
            rel_cell.append({"risk": "wind", "icao": icao, "arm": "B", "source": "descriptive_post_test_e6", **_flat(b)})
        for name, s in window_rows(m, "B", True, False):
            skill_rows.append(_skill_row("wind", icao, "B", name, s, "descriptive_post_test_e6"))
    for icao in ("LEMD", "LEMG"):
        m, diag = fog_cell(e6, icao, frozen, reader, p3)
        notes[f"fog_{icao}"] = diag
        for b in df_.reliability(m["p_B"], m["o"]):
            rel_cell.append({"risk": "fog", "icao": icao, "arm": "B", "source": "descriptive_post_test_e6", **_flat(b)})
        skill_rows.append(_skill_row("fog", icao, "B", "all", df_.skill(m["init_time"], m["o"], m["p_B"], m["p_C"]), "descriptive_post_test_e6"))
        both = m[m["p_current"].notna()].reset_index(drop=True)
        if len(both):
            vs_cur.append({"risk": "fog", "icao": icao, "event": "V800 N1 morning", "current": "L1 (phase 3)", "period": PERIOD,
                           **e6.e6.evaluate_cell(both["init_time"], both["o"], both["p_B"], both["p_current"], both["p_C"])})
        else:
            notes[f"fog_{icao}_vs_L1"] = "no night with the L1 of phase 3 in the period"
    return pd.DataFrame(rel_cell), pd.DataFrame(), pd.DataFrame(skill_rows), pd.DataFrame(vs_cur), notes


README = """# Reliability and skill by lead window of the model shown (descriptive, post-test)

**Descriptive, after the opening of the 2025+ test. It is not a contrast of the plan and draws no verdict.** Nothing of the freeze, the
custody or `results/phase7/test` is written.

* Cells: wind of the ten new airports (event `main`, leads 9-72 h) and fog of nine (V800, night 1). Arm: the one the panel shows
  (`seals.switch.default_arm`: B almost everywhere; GCLP fog is C).
* `reliability.csv` / `reliability_by_risk.csv`: ten probability bins [0, 0.1) ... [0.9, 1] with the count, the mean forecast, the observed
  frequency and its 95 % Wilson interval; by cell and pooled by risk (the shown arms of all its cells).
* `skill_by_window.csv`: BSS = 1 - Brier(arm) / Brier(reference) against the climatology C and, in wind, against the raw IFS ENS + GEFS ensemble
  (`p_A0_nocorr`), in the lead windows 9-24, 27-48 and 51-72 h and all together; fog has one night per case, so only `all`. 95 % interval: block
  bootstrap, blocks of 7 days by initialisation date, 10 000 resamples, seed 20261201, nominal and uncorrected. `low_events` marks fewer than 20 events.
* Where the shown arm is C, the BSS against C is 0 by construction.
* LEMD and LEMG (`--lemd-lemg`): the per-case frames of the E-6 script are re-run (E-6 kept only aggregates). Descriptive, out of sample, not blind
  (labels seen in phases 2 and 3; METAR labels of those phases, not the custody). Wind against C only (phase 2 gives its BSS against the raw pool); fog V800
  night 1 at both with B (N7) against C and, in `fog_vs_current.csv`, against the L1 of phase 3 on the nights where it exists.
* The altitude tables (phase 4, 5 and 6 reliability files) are collected into the panel file as they are; nothing is recomputed.
"""


def write_lemd_lemg(notes_out: dict) -> None:
    """LEMD and LEMG (no custody): their own files, so that they can be produced without the labels of the closed test."""
    rel, _, skl, vc, notes = lemd_lemg()
    OUT.mkdir(parents=True, exist_ok=True)
    rel.to_csv(OUT / "reliability_lemd_lemg.csv", index=False, float_format="%.6g")
    skl.to_csv(OUT / "skill_by_window_lemd_lemg.csv", index=False, float_format="%.6g")
    vc.to_csv(OUT / "fog_vs_current.csv", index=False, float_format="%.6g")
    (OUT / "summary_lemd_lemg.json").write_text(json.dumps({
        "kind": "descriptive_post_test_e6", "period": PERIOD, "recipe": sg.recipe(), "notes": notes, "windows": df_.WINDOWS,
        "label": "descriptive, out of sample, not blind (labels seen in phases 2 and 3)"}, indent=1, sort_keys=True, default=str) + "\n")
    (OUT / "README.md").write_text(README)
    notes_out.update(notes)
    print(skl.to_string())
    print(vc.drop(columns=["decision"]).T.to_string())


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--labels", type=Path, help="parquet or csv with hazard, icao, event, case_id, o (skips the custody)")
    ap.add_argument("--lemd-lemg", action="store_true", help="also LEMD and LEMG, re-running the per-case E-6 calculation (no custody)")
    ap.add_argument("--only-lemd-lemg", action="store_true", help="ONLY LEMD and LEMG: no label of the closed test is read")
    a = ap.parse_args(argv)
    if a.only_lemd_lemg:
        write_lemd_lemg({})
        return 0
    pred_path = TEST / "test_predictions.parquet"
    summ = json.loads((TEST / "summary.json").read_text())
    if sha256(pred_path) != summ["predictions_sha256"]:
        raise SystemExit("test_predictions.parquet does not match summary.json")
    pred = pd.read_parquet(pred_path, columns=[*KEYS, "init_time", "valid_time", "lead_h", "p_A0", "p_B", "p_C", "p_A0_nocorr"])
    sel = pred[[(h, e) in EVENT.items() for h, e in zip(pred["hazard"], pred["event"])]]
    if a.labels:
        labels = pd.read_parquet(a.labels) if a.labels.suffix == ".parquet" else pd.read_csv(a.labels)
    else:
        labels = read_labels(sel[[*KEYS, "valid_time"]])
    rel_cell, rel_risk, skill_rows = compute(pred, labels, shown_arms())
    OUT.mkdir(parents=True, exist_ok=True)
    rel_cell.to_csv(OUT / "reliability.csv", index=False, float_format="%.6g")
    rel_risk.to_csv(OUT / "reliability_by_risk.csv", index=False, float_format="%.6g")
    skill_rows.to_csv(OUT / "skill_by_window.csv", index=False, float_format="%.6g")
    (OUT / "summary.json").write_text(json.dumps({
        "kind": "descriptive_post_test", "period": PERIOD, "predictions_sha256": summ["predictions_sha256"], "recipe": sg.recipe(),
        "labels_rows": int(len(labels)), "cells": sorted({f"{r.icao}|{r.risk}" for r in rel_cell.itertuples()}),
        "shown_arms": {f"{r.icao}|{r.risk}": r.arm for r in rel_cell.drop_duplicates(["icao", "risk"]).itertuples()},
        "windows": df_.WINDOWS}, indent=1, sort_keys=True, default=str) + "\n")
    (OUT / "README.md").write_text(README)
    print(skill_rows.to_string())
    if a.lemd_lemg:
        write_lemd_lemg({})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
