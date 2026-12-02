"""Amendment E-6 (plan v4, section 20): descriptive evaluation of the frozen surface B at LEMD and LEMG, 2025-01-01 to
2026-11-30, against the current model's out-of-sample predictions of the same period.

Reads the frozen entry points of ``awr.m4_entry`` WITHOUT the custody and without the opening order: LEMD and LEMG are
not custodied airports, their ensembles (``ens``, ``ens_fog``) and METAR sit in ``$AWR_DATA_DIR``.  Writes only
``results/phase7/descriptive_lemd_lemg/``.  Never touches the freeze, ``test_opened.json`` or any test result.

    ~/.venvs/awr/bin/python scripts/phase7_descriptive_lemd_lemg.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from awr import crosswind as cw  # noqa: E402
from awr import crosswind_spain as cs  # noqa: E402
from awr import descriptive_e6 as e6  # noqa: E402
from awr import fog  # noqa: E402
from awr import frozen_refs as fr_  # noqa: E402
from awr import m4_entry as m4  # noqa: E402
from awr import significance as sg  # noqa: E402
from awr.config import DATA_DIR  # noqa: E402

OUT = ROOT / "results" / "phase7" / "descriptive_lemd_lemg"
FROZEN = ROOT / "results" / "phase7" / "frozen_choices.json"
FROZEN_SHA_PREFIX = "2aee8be0"
PANEL = ROOT / "results" / "phase7" / "panel"
P2_CACHE = DATA_DIR / "phase2_runs" / "20261201T1641Z" / "cache" / "predictions_ifs_gefs.parquet"
P3_PRED = ROOT / "results" / "phase3" / "predictions.parquet"
START, END = pd.Timestamp("2025-01-01", tz="UTC"), pd.Timestamp("2026-11-30", tz="UTC")
CUT = pd.Timestamp("2025-01-01", tz="UTC")  # the cut of the frozen references C
WIN_WIND = m4.Window("2025-01-01", "2026-12-04", test=False)  # init >= 2025-01-01; valid times to 2026-12-03
WIN_FOG = m4.Window("2024-12-31", "2026-12-04", test=False)  # run of 2024-12-31 is the night of 2025-01-01
CURRENT_WIND = {"LEMD": "L1c", "LEMG": "L2"}  # level delivered by phase 2 (E3, ifs_gefs), docs/phase2_results.md


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# =========================================================================== integrity (before any prediction)
def check_integrity() -> dict:
    frozen_sha = sha256(FROZEN)
    if not frozen_sha.startswith(FROZEN_SHA_PREFIX):
        raise SystemExit(f"frozen_choices.json: SHA {frozen_sha} does not start with {FROZEN_SHA_PREFIX}")
    frozen = json.loads(FROZEN.read_text())
    code_bad = [f for f, h in frozen["code_sha256"].items() if sha256(ROOT / f) != h]
    if code_bad:
        raise SystemExit(f"code files that differ from the freeze: {code_bad}")
    rec = {"frozen_choices_sha256": frozen_sha, "code_files_checked": len(frozen["code_sha256"]), "code_files_differing": []}
    arts = {}
    for key in (*frozen["models"]["wind"]["B"], *frozen["models"]["fog"]["B"]):
        got = hashlib.sha256(m4.data_path(key).read_bytes()).hexdigest()
        if got != frozen["files"][key]:
            raise SystemExit(f"{key}: does not match the freeze")
        arts[key] = got
    desc = frozen["e3_file"]
    if sha256(m4.data_path(desc)) != frozen["files"][desc]:
        raise SystemExit(f"{desc}: does not match the freeze")
    for name in ("b_wind.json", "b_fog.json"):  # the panel's record of B: its members must be the frozen ones
        members = json.loads((PANEL / name).read_text())["members"]
        for key, h in members.items():
            if frozen["files"].get(key) != h or arts.get(key) != h:
                raise SystemExit(f"panel/{name}: member {key} does not match the freeze")
        rec[f"panel_{name}_members_ok"] = True
    rec["artefacts_sha256"] = arts
    return rec


# =========================================================================== reader without custody
class OpenReader:
    """The ``m4_entry`` reader interface over the plain files of ``$AWR_DATA_DIR`` (non-custodied airports)."""

    def __init__(self, data_dir: Path = DATA_DIR):
        self.root, self.used, self._fr = Path(data_dir), set(), {}
        self.asof = self

    def _frame(self, icao: str) -> fr_.FrameReader:
        if icao not in self._fr:
            self._fr[icao] = fr_.FrameReader(pd.read_parquet(self.root / "metar" / f"{icao}.parquet"))
        return self._fr[icao]

    def metar(self, icao: str, t_cut=None, columns=None) -> pd.DataFrame:
        fr = self._frame(icao)
        df = fr.reports if t_cut is None else fr.metar(icao, t_cut)
        return df[list(columns)].copy() if columns is not None else df.copy()

    def ens(self, model: str, icao: str, month: str, root: str = "ens") -> pd.DataFrame:
        rel = f"{root}/{model}/{icao}/{month}.parquet"
        self.used.add(rel)
        return pd.read_parquet(self.root / rel)

    def months(self, model: str, icao: str, root: str, months) -> list[str]:
        return [m for m in months if (self.root / root / model / icao / f"{m}.parquet").exists()]

    def inputs_sha256(self) -> dict:
        return {rel: sha256(self.root / rel) for rel in sorted(self.used)}


# =========================================================================== wind
def e3_spec(icao: str) -> cs.WindEventSpec:
    """The phase-1/2 event E3 as a spec (the construction ``tests/test_crosswind_spain.py`` checks bit by bit)."""
    cfg = cw.PREFERENTIAL[icao]
    return cs.WindEventSpec(icao, "E3", "aip", tuple(float(b) for b in cfg.bearings(icao, "core")),
                            cfg.crosswind_kt, cfg.tailwind_kt, cfg.inclusive, False, cfg.local_window)


def wind_cell(icao: str, frozen: dict, reader: OpenReader, p2: pd.DataFrame, log=print) -> tuple[pd.DataFrame, dict]:
    spec = e3_spec(icao)
    v5 = m4.load_model(frozen, frozen["models"]["wind"]["B"][0])
    feats = m4.wind_case_frame(icao, reader, spec, WIN_WIND)
    feats = feats[(feats["init_time"] >= START) & (feats["init_time"] < END + pd.Timedelta(days=1))].reset_index(drop=True)
    feats["p_B"] = v5.predict(feats)
    metar = reader.metar(icao)
    feats["o"] = cs.observed_labels(metar, spec, pd.DatetimeIndex(feats["valid_time"]))["label"].to_numpy(float)
    tabs = fr_.build_wind_tables(reader.asof, icao, CUT, lambda rep, t: cs.observed_table(rep, [spec], pd.DatetimeIndex(t).as_unit("ns")), ["E3"])
    feats["p_C"] = fr_.wind_climatology_forecast(tabs["C"], "E3", feats["valid_time"])
    cur = p2[(p2["site"] == icao) & (p2["issue_year"].isin([2025, 2026]))]
    cur = cur[["init_time", "lead_h", "E3", f"{CURRENT_WIND[icao]}_p_E3"]].rename(
        columns={"E3": "o_phase2", f"{CURRENT_WIND[icao]}_p_E3": "p_current"})
    m = feats[["init_time", "lead_h", "p_B", "p_C", "o"]].merge(cur, on=["init_time", "lead_h"], how="inner")
    both = m["o"].notna() & m["o_phase2"].notna()
    diag = {"cases_B": int(len(feats)), "cases_current": int(len(cur)), "cases_merged": int(len(m)),
            "label_disagreements_vs_phase2": int((m.loc[both, "o"] != m.loc[both, "o_phase2"]).sum()),
            "label_nan_only_in_one": int((m["o"].isna() != m["o_phase2"].isna()).sum())}
    ok = m[["p_B", "p_C", "p_current", "o"]].notna().all(axis=1)
    diag["cases_dropped_nan"] = int((~ok).sum())
    log(f"wind {icao}: {diag}")
    return m[ok].reset_index(drop=True), diag


# =========================================================================== fog (LEMG: V800)
def fog_cell_lemg(frozen: dict, reader: OpenReader, p3: pd.DataFrame, log=print) -> tuple[pd.DataFrame, dict]:
    icao = "LEMG"
    desc = pd.read_csv(m4.data_path(frozen["e3_file"])).set_index("icao")
    members = [m4.load_model(frozen, k) for k in frozen["models"]["fog"]["B"]]  # N7 = mean of N6 and N5
    c = m4.fog_case_frame(icao, reader, desc, WIN_FOG)
    c["night"] = pd.DatetimeIndex(c["run"]).normalize() + pd.Timedelta(days=1)
    c = c[(c["night"] >= START.tz_localize(None)) & (c["night"] <= END.tz_localize(None))].reset_index(drop=True)
    c["p_B"] = np.mean([m.predict(c) for m in members], axis=0)
    metar = reader.metar(icao)
    rep = fr_.fog_parse(icao)(metar[["valid", "metar"]])
    nt = fog.night_table(rep, icao, c["night"].min(), c["night"].max()).reindex(c["night"])
    c["o"] = np.where(nt["ok"].fillna(False).to_numpy(bool), nt["v800"].to_numpy(float), np.nan)
    tabs = fr_.build_fog_tables(reader.asof, icao, CUT, ["v800"])
    c["p_C"] = fr_.fog_climatology_forecast(tabs["C_v800"], pd.DatetimeIndex(c["night"]).tz_localize("UTC"))
    cur = p3[(p3["site"] == icao) & (p3["issue"] == "morning") & (p3["night_k"] == 1) & (p3["fold"] == "S" + p3["season"].astype(str))]
    cur = cur[["night", "L1_v800", "y_v800"]].rename(columns={"L1_v800": "p_current", "y_v800": "o_phase3"})
    m = c[["run", "night", "p_B", "p_C", "o"]].merge(cur, on="night", how="inner")
    m["init_time"] = pd.DatetimeIndex(m["run"]).tz_localize("UTC")
    both = m["o"].notna() & m["o_phase3"].notna()
    diag = {"cases_B": int(len(c)), "cases_current": int(len(cur[(cur["night"] >= START.tz_localize(None)) & (cur["night"] <= END.tz_localize(None))])),
            "cases_merged": int(len(m)), "label_disagreements_vs_phase3": int((m.loc[both, "o"] != m.loc[both, "o_phase3"]).sum()),
            "label_nan_only_in_one": int((m["o"].isna() != m["o_phase3"].isna()).sum())}
    ok = m[["p_B", "p_C", "p_current", "o"]].notna().all(axis=1)
    diag["cases_dropped_nan"] = int((~ok).sum())
    log(f"fog {icao}: {diag}")
    return m[ok].reset_index(drop=True), diag


# =========================================================================== main
def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    integrity = check_integrity()
    print("integrity ok:", integrity["frozen_choices_sha256"])
    frozen = json.loads(FROZEN.read_text())
    reader = OpenReader()
    p2 = pd.read_parquet(P2_CACHE, columns=["site", "init_time", "lead_h", "issue_year", "E3", "L1c_p_E3", "L2_p_E3"])
    p3 = pd.read_parquet(P3_PRED, columns=["site", "issue", "night_k", "night", "season", "fold", "L1_v800", "L1_lvp", "y_v800", "y_lvp"])
    inputs = {"phase2_cache": {"path": str(P2_CACHE.relative_to(DATA_DIR)), "sha256": sha256(P2_CACHE)},
              "phase3_predictions": {"path": "results/phase3/predictions.parquet", "sha256": sha256(P3_PRED)}}
    rows, diags = [], {}
    for icao in ("LEMD", "LEMG"):
        m, diag = wind_cell(icao, frozen, reader, p2)
        r = e6.evaluate_cell(m["init_time"], m["o"], m["p_B"], m["p_current"], m["p_C"])
        rows.append({"risk": "wind", "icao": icao, "event": "E3", "B": "V5 (G)", "current": f"{CURRENT_WIND[icao]} ifs_gefs (phase 2)", **r})
        diags[f"wind_{icao}"] = diag
    rows.insert(2, {"risk": "fog", "icao": "LEMD", "event": "LVP N1 morning", "B": "N7 (no LVP layer frozen)",
                    "current": "L1 (phase 3)", "decision": e6.NOT_EVALUABLE})
    m, diag = fog_cell_lemg(frozen, reader, p3)
    r = e6.evaluate_cell(m["init_time"], m["o"], m["p_B"], m["p_current"], m["p_C"])
    rows.append({"risk": "fog", "icao": "LEMG", "event": "V800 N1 morning", "B": "N7 (G)", "current": "L1 (phase 3)", **r})
    diags["fog_LEMG"] = diag
    diags["fog_LEMD"] = {"reason": "the frozen B (N5, N6) predicts V800 only; the LVP layer of B at LEMD is trained on B's own out-of-sample "
                                   "predictions (plan 4.4) and is not in the freeze; nothing was reconstructed"}
    df = pd.DataFrame(rows)
    df["period"] = "2025-01-01..2026-11-30"
    df["label"] = e6.LABEL
    df.to_csv(OUT / "resultados.csv", index=False, float_format="%.6g")
    summary = {
        "amendment": "E-6", "label": e6.LABEL, "period": "2025-01-01..2026-11-30",
        "rule": "B by default only if the 95% CI of the paired Brier difference (B - current) is entirely below 0 AND BSS of B vs C > 0",
        "bootstrap": sg.recipe() | {"unit": "7-day blocks by init_time (fog: run), common weights"},
        "integrity": integrity, "inputs": inputs, "ens_inputs_sha256": reader.inputs_sha256(),
        "diagnostics": diags, "cells": json.loads(df.to_json(orient="records")),
    }
    (OUT / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True, default=str))
    print(df.drop(columns=["label", "period"]).to_string())


if __name__ == "__main__":
    main()
