"""Phase 7 panel: «Model performance» of the model shown in each cell, descriptive post-test (reliability and skill by lead window).

``perf_final.json`` (``results/phase7/panel/``; ``scripts/phase7_panel_perf_final.py build|check``) has one entry per cell of the panel.  Wind and fog
read ``results/phase7/descriptive_final/`` (``scripts/phase7_descriptive_final.py``: after the opening of the 2025+ test, not a contrast of the
plan).  The altitude cells (icing, turbulence, contrails) collect the reliability tables that phases 4, 5 and 6 already published, unchanged
(nothing is recomputed).  A cell that has no figure says why (``available`` false, ``status``, ``reason`` in both languages).
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from awr.panel.schema import ZONES

SCHEMA = 1
DESC_DIR = "results/phase7/descriptive_final"
WINDOWS = ("9-24", "27-48", "51-72", "all")
LABELS = {
    "descriptive_post_test": {"en": "descriptive, after the opening of the 2025+ test; not a contrast of the plan",
                              "es": "descriptivo, tras abrir el test 2025+; no es un contraste del plan"},
    "descriptive_post_test_e6": {"en": "descriptive, out of sample, not blind (2025-01 to 2026-11; labels seen in phases 2 and 3)",
                                 "es": "descriptivo, fuera de muestra, no ciego (2025-01 a 2026-11; etiquetas vistas en las fases 2 y 3)"},
    "phase": {"en": "table published by the phase, unchanged", "es": "tabla publicada por la fase, sin cambios"},
}
REASONS = {
    "pending": {"en": "Pending: the descriptive performance (results/phase7/descriptive_final/) has not been run yet.",
                "es": "Pendiente: el rendimiento descriptivo (results/phase7/descriptive_final/) aún no se ha ejecutado."},
    "not_computed": {"en": "Not computed: the E-6 evaluation of this cell kept only aggregates, and the per-case calculation was not re-run for it.",
                     "es": "No calculado: la evaluación E-6 de esta celda solo guardó agregados, y el cálculo por caso no se repitió para ella."},
    "lemd_fog": {"en": "Not computed yet: LEMD fog (V800 night 1, B = N7) needs the descriptive run with --lemd-lemg (non-custodied airport, METAR labels of phases 2 and 3).",
                 "es": "Aún no calculado: la niebla de LEMD (V800 noche 1, B = N7) necesita la ejecución descriptiva con --lemd-lemg (aeropuerto sin custodia, etiquetas METAR de las fases 2 y 3)."},
    "altitude_no_window": {"en": "Reliability only: the phase did not publish skill by lead window.",
                           "es": "Solo fiabilidad: la fase no publicó la habilidad por plazo."},
}
ALTITUDE = {  # risk -> (phase, reliability file, column of the system, delivered system, raw system or None)
    "icing": (4, "reliability_in_sample.csv", "level", "L2", None),
    "turbulence": (5, "reliability_in_sample.csv", "level", "L1", None),
    "contrails": (6, "reliability.csv", "system", "L1", "E0"),
}


def _num(v):
    return None if v is None or pd.isna(v) else float(v)


def _bins(df: pd.DataFrame, lo="bin_lo", hi="bin_hi", with_ci=True) -> list[dict]:
    out = []
    for r in df.sort_values(lo).itertuples():
        ci = None
        if with_ci and _num(r.ci_lo) is not None:
            ci = [float(r.ci_lo), float(r.ci_hi)]
        out.append({"lo": round(float(getattr(r, lo)), 1), "hi": round(float(getattr(r, hi)), 1), "n": int(r.n), "mean_p": _num(r.mean_p),
                    "obs_freq": _num(r.obs_freq), "ci": ci})
    return out


def _skill(df: pd.DataFrame) -> list[dict]:
    out = []
    for w in WINDOWS:
        r = df[df["window"] == w]
        if r.empty:
            continue
        r = r.iloc[0]
        ent = {"window": w, "n_cases": int(r.n_cases), "n_events": int(r.n_events), "n_blocks": int(r.n_blocks), "low_events": bool(r.low_events),
               "bss_vs_c": {"est": _num(r.bss_vs_c), "ci": None if _num(r.bss_vs_c_lo) is None else [float(r.bss_vs_c_lo), float(r.bss_vs_c_hi)]}}
        ent["bss_vs_raw"] = None if _num(r.bss_vs_raw) is None else {
            "est": float(r.bss_vs_raw), "ci": None if _num(r.bss_vs_raw_lo) is None else [float(r.bss_vs_raw_lo), float(r.bss_vs_raw_hi)]}
        out.append(ent)
    return out


def altitude(risk: str, zone: str, repo: Path) -> dict:
    ph, fname, col, shown, raw = ALTITUDE[risk]
    d = pd.read_csv(repo / f"results/phase{ph}/{fname}")
    rel = d[d[col] == shown].rename(columns={"p_mean": "mean_p", "o_freq": "obs_freq"})
    rel = rel.assign(ci_lo=None, ci_hi=None)
    out = {"cell": f"{zone}|{risk}", "zone": zone, "risk": risk, "shown_arm": None, "available": True, "status": "ok", "source": f"phase_{ph}",
           "label": LABELS["phase"], "link": f"results/phase{ph}/{fname}#{col}={shown}", "system": shown, "reliability": _bins(rel, with_ci=False),
           "skill_by_window": [], "reason": REASONS["altitude_no_window"]}
    if raw:
        r = d[d[col] == raw].rename(columns={"p_mean": "mean_p", "o_freq": "obs_freq"}).assign(ci_lo=None, ci_hi=None)
        out["reliability_raw"] = {"system": raw, "reliability": _bins(r, with_ci=False)}
    return out


def build(repo: Path, served: dict) -> dict:
    """The ``perf_final`` file from ``served.json`` and the result files under ``repo``."""
    repo = Path(repo)
    base = repo / DESC_DIR
    have = (base / "reliability.csv").is_file() and (base / "skill_by_window.csv").is_file()
    e6 = (base / "reliability_lemd_lemg.csv").is_file() and (base / "skill_by_window_lemd_lemg.csv").is_file()  # LEMD and LEMG: no custody
    rel = pd.concat([pd.read_csv(base / n) for n, ok in (("reliability.csv", have), ("reliability_lemd_lemg.csv", e6)) if ok]) if have or e6 else None
    skl = pd.concat([pd.read_csv(base / n) for n, ok in (("skill_by_window.csv", have), ("skill_by_window_lemd_lemg.csv", e6)) if ok]) if have or e6 else None
    cells: dict[str, dict] = {}
    for c in served["cells"]:
        zone, risk = c["zone"], c["risk"]
        cid = f"{zone}|{risk}"
        r = None if rel is None else rel[(rel["icao"] == zone) & (rel["risk"] == risk)]
        if r is None or r.empty:
            closed = zone not in ("LEMD", "LEMG")  # the ten airports of the closed test need its labels; LEMD and LEMG have their own files
            why = "pending" if (have if closed else e6) is False else ("lemd_fog" if (zone, risk) == ("LEMD", "fog") else "not_computed")
            cells[cid] = {"cell": cid, "zone": zone, "risk": risk, "shown_arm": None, "available": False,
                          "status": "pending" if why == "pending" else "not_computed", "reason": REASONS[why]}
            continue
        sk = skl[(skl["icao"] == zone) & (skl["risk"] == risk)]
        src = str(r["source"].iloc[0])
        cells[cid] = {"cell": cid, "zone": zone, "risk": risk, "shown_arm": str(r["arm"].iloc[0]), "available": True, "status": "ok", "source": src,
                      "label": LABELS[src], "period": "2025-01-01 to 2026-11-30", "link": f"{DESC_DIR}/skill_by_window.csv#{zone}|{risk}",
                      "reliability": _bins(r), "skill_by_window": _skill(sk)}
    for zone in ZONES:
        for risk in ALTITUDE:
            cells[f"{zone}|{risk}"] = altitude(risk, zone, repo)
    by_risk = {}
    if have and (base / "reliability_by_risk.csv").is_file():
        rr = pd.read_csv(base / "reliability_by_risk.csv")
        for risk, g in rr.groupby("risk"):
            by_risk[risk] = {"cells": int(g["cells"].iloc[0]), "source": "descriptive_post_test", "label": LABELS["descriptive_post_test"],
                             "reliability": _bins(g)}
    return {"schema": SCHEMA, "kind": "perf_final", "windows": list(WINDOWS),
            "label": LABELS["descriptive_post_test"], "descriptive_file": f"{DESC_DIR}/skill_by_window.csv" if have else None,
            "descriptive_file_lemd_lemg": f"{DESC_DIR}/skill_by_window_lemd_lemg.csv" if e6 else None,
            "bins": "10 equal bins; the interval of each bin is the 95 % Wilson interval (null for the altitude tables, published without it)",
            "cells": dict(sorted(cells.items())), "by_risk": by_risk}
