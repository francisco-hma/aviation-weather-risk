"""Phase 7 panel: the third column, «against the raw ECMWF IFS ENS / NOAA GEFS ensemble» (the probability the professional models give with
no post-processing: the fraction of members that meet the event).

``vs_raw.json`` (``results/phase7/panel/``; ``scripts/phase7_panel_vs_raw.py build|check``) has one entry per cell of the panel
(``icao|risk`` for wind and fog, ``zone|risk`` for icing, turbulence and contrails).  Every figure is read from a result file; nothing is typed by
hand and nothing is invented.  The quantity is

    pct_less_error = 100 x (1 - Brier(model shown) / Brier(raw ensemble))    positive: less error than the raw ensemble

Sources (``vs_raw.source``): ``descriptive_post_test`` (wind of the ten new airports, ``results/phase7/descriptive_raw_ens/``: after the opening
of the 2025+ test, not a contrast of the plan), ``phase_2`` (wind of LEMD and LEMG: BSS against L0, the raw pool, of the
delivered level), ``phase_6`` (contrails: E0, the raw GEFS fraction of members at or above 100 % RHi).  Where the comparison cannot be made
honestly the entry says so (``available`` false, ``status`` and a ``reason`` in both languages): fog (the raw models give no visibility
probability), icing and turbulence (the raw reference was only scored by AUC) and wind of the ten airports while the descriptive file is not there.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from awr.panel import surface as sf
from awr.panel.schema import ZONES

SCHEMA = 1
NEW_AIRPORTS = ("LEBL", "LEPA", "LEAL", "GCLP", "GCTS", "GCXO", "LEVC", "LEZL", "LEBB", "LEIB")
LEMD_LEMG = ("LEMD", "LEMG")
DESC_DIR = "results/phase7/descriptive_raw_ens"
DESC_PERIOD = "2025-01-01 to 2026-11-30"

RAW_REF = {
    "wind": {"en": "raw ECMWF IFS ENS + NOAA GEFS: fraction of the pooled members that meet the event, no correction",
             "es": "ECMWF IFS ENS + NOAA GEFS en bruto: fracción de miembros reunidos que cumplen el evento, sin corrección"},
    "contrails": {"en": "raw NOAA GEFS: fraction of members with RHi at or above 100 % at the level",
                  "es": "NOAA GEFS en bruto: fracción de miembros con RHi igual o superior al 100 % en el nivel"},
}
LABELS = {
    "descriptive_post_test": {"en": "descriptive, after the opening of the 2025+ test; not a contrast of the plan",
                              "es": "descriptivo, tras abrir el test 2025+; no es un contraste del plan"},
    "phase_2": {"en": "phase 2 (rolling fits of the same procedure, 2022-2026), BSS against the raw pool L0",
                "es": "fase 2 (ajustes móviles del mismo procedimiento, 2022-2026), BSS frente al conjunto en bruto L0"},
    "phase_6": {"en": "phase 6 test: the frozen model against the raw GEFS", "es": "test de la fase 6: el modelo congelado frente al GEFS en bruto"},
}
REASONS = {
    "fog": {"en": "Not compared: the raw models give no probability of visibility below 800 m. The only raw reference of phase 3 (L0, share of members with "
                  "humidity of 95 % or more and wind of 3 m/s or less) is a rule of our own, judged by discrimination and never scored as a probability of the event.",
            "es": "No se compara: los modelos en bruto no dan una probabilidad de visibilidad menor de 800 m. La única referencia en bruto de la fase 3 (L0, "
                   "proporción de miembros con humedad del 95 % o más y viento de 3 m/s o menos) es una regla nuestra, juzgada por discriminación y nunca "
                   "puntuada como probabilidad del evento."},
    "auc_only": {"en": "Not given as a percentage of error: the raw ensemble of this risk was only scored by AUC (discrimination), with no probability to take a Brier "
                       "score of. The AUCs are given instead.",
                 "es": "No se da como porcentaje de error: el conjunto en bruto de este riesgo solo se puntuó con AUC (discriminación), sin una probabilidad con la que "
                       "calcular un Brier. Se dan los AUC."},
    "pending": {"en": "Pending: the descriptive comparison of the wind of the ten airports (results/phase7/descriptive_raw_ens/) has not been run yet.",
                "es": "Pendiente: la comparación descriptiva del viento de los diez aeropuertos (results/phase7/descriptive_raw_ens/) aún no se ha ejecutado."},
}
ALTITUDE_PHASE = {"icing": 4, "turbulence": 5, "contrails": 6}


def _entry(cell: str, risk: str, shown_arm, **kw) -> dict:
    zone = cell.split("|")[0]
    return {"cell": cell, "zone": zone, "risk": risk, "shown_arm": shown_arm, **kw}


def _unavailable(cell, risk, shown_arm, status: str, reason: dict, **kw) -> dict:
    return _entry(cell, risk, shown_arm, available=False, status=status, vs_raw=None, reason=reason, **kw)


def _stat(pct, lo, hi, source, period, n_events, n_cases, **kw) -> dict:
    return {"pct_less_error": pct, "ci": None if lo is None or hi is None else [lo, hi], "source": source, "period": period,
            "n_events": int(n_events), "n_cases": int(n_cases), **kw}


def _num(v):
    return None if v is None or pd.isna(v) else float(v)


def wind_new(icao: str, shown: str, desc: pd.DataFrame | None, repo: Path) -> dict:
    cell = f"{icao}|wind"
    if desc is None or desc[desc["icao"] == icao].empty:
        return _unavailable(cell, "wind", shown, "pending", REASONS["pending"], raw_reference=RAW_REF["wind"])
    by_arm = {}
    for r in desc[desc["icao"] == icao].itertuples():
        by_arm[r.arm] = _stat(_num(r.pct_less_error), _num(r.ci_lo), _num(r.ci_hi), "descriptive_post_test", DESC_PERIOD, r.n_events, r.n_cases,
                              low_events=bool(r.low_events), brier_shown=_num(r.brier_arm), brier_raw=_num(r.brier_raw))
    return _entry(cell, "wind", shown, available=True, status="ok", vs_raw=by_arm[shown], by_arm=by_arm, raw_reference=RAW_REF["wind"],
                  label=LABELS["descriptive_post_test"], link=f"{DESC_DIR}/vs_raw_wind.csv#{icao}")


def wind_lemd_lemg(icao: str, shown: str, evidence: list[dict]) -> dict:
    rows = [e for e in evidence if e["scope"] == icao and e["contrast"] == "B-L0" and e["kind"] == "procedure_test"]
    if len(rows) != 1:
        raise ValueError(f"{icao}|wind: {len(rows)} B-L0 evidence rows of phase 2; expected one")
    e = rows[0]
    f = {x["name"]: x["value"] for x in e["figures"]}
    st = _stat(100 * f["bss"], 100 * f["bss_lo"], 100 * f["bss_hi"], "phase_2", e["years"], e["n_events"], e["n_cases"])
    return _entry(f"{icao}|wind", "wind", shown, available=True, status="ok", vs_raw=st, raw_reference=RAW_REF["wind"],
                  label=LABELS["phase_2"], link=e["link"])


def contrails(zone: str, repo: Path) -> dict:
    m = pd.read_csv(repo / "results/phase6/metrics.csv")
    m = m[(m["event"] == "ISSR") & (m["subset"] == "all")].set_index("system")
    pd_ = pd.read_csv(repo / "results/phase6/paired_differences.csv")
    d = pd_[(pd_["event"] == "ISSR") & (pd_["subset"] == "all") & (pd_["a"] == "L1") & (pd_["b"] == "E0")].iloc[0]
    bs_raw, bs_l1 = float(m.loc["E0", "brier"]), float(m.loc["L1", "brier"])
    # the interval of the published paired difference L1 - E0, over the Brier of E0 (the denominator is held at its estimate)
    st = _stat(100 * (1 - bs_l1 / bs_raw), -100 * float(d["d_hi"]) / bs_raw, -100 * float(d["d_lo"]) / bs_raw, "phase_6",
               "test years 2023-2026 (radiosonde reference)", m.loc["L1", "events"], m.loc["L1", "n"], brier_shown=bs_l1, brier_raw=bs_raw,
               ci_note="interval of the paired difference L1 - E0 (results/phase6/paired_differences.csv) over the Brier of E0")
    i = pd.read_csv(repo / "results/phase6/iagos/metrics.csv")
    i = i[(i["subset"] == "primary: all years") & (i["event"] == "any_ge100")].set_index("system")
    ib_raw, ib_l1 = float(i.loc["E0", "brier"]), float(i.loc["L1", "brier"])
    also = _stat(100 * (1 - ib_l1 / ib_raw), None, None, "phase_6", "issue years 2022-2024 (IAGOS flights)", i.loc["L1", "events"],
                 i.loc["L1", "n"], brier_shown=ib_l1, brier_raw=ib_raw, ci_note="no paired L1 - E0 interval was published for the IAGOS check")
    return _entry(f"{zone}|contrails", "contrails", None, available=True, status="ok", vs_raw=st, also=[also], raw_reference=RAW_REF["contrails"],
                  label=LABELS["phase_6"], link="results/phase6/metrics.csv#ISSR|all|L1,E0",
                  scope_note={"en": "pooled test of phase 6, not per zone", "es": "test conjunto de la fase 6, no por zona"})


def auc_only(zone: str, risk: str, repo: Path) -> dict:
    ph = ALTITUDE_PHASE[risk]
    m = pd.read_csv(repo / f"results/phase{ph}/metrics.csv")
    s = json.loads((repo / f"results/phase{ph}/summary.json").read_text())
    level = s["delivered_level"]
    ev, sub = ("mog", "all") if risk == "icing" else ("TURB_MOG", "all")
    g = m[(m["event"] == ev) & (m["subset"] == sub)].set_index("level")
    return _unavailable(f"{zone}|{risk}", risk, None, "not_comparable", REASONS["auc_only"],
                        auc={"shown_level": level, "shown": float(g.loc[level, "auc"]), "raw": float(g.loc["E0", "auc"]),
                             "source": f"phase_{ph}", "n_cases": int(g.loc[level, "n"]), "n_events": int(g.loc[level, "n_yes"]),
                             "link": f"results/phase{ph}/metrics.csv#{ev}|{sub}|{level},E0"})


def build(repo: Path, served: dict, evidence: dict, posthoc_defaults: dict[str, str] | None = None) -> dict:
    """The ``vs_raw`` file from ``served.json``, ``evidence.json`` and the result files under ``repo``."""
    repo = Path(repo)
    defaults = sf.load_posthoc_defaults() if posthoc_defaults is None else posthoc_defaults
    desc_path = repo / DESC_DIR / "vs_raw_wind.csv"
    desc = pd.read_csv(desc_path) if desc_path.is_file() else None
    cells: dict[str, dict] = {}
    for c in served["cells"]:
        cid, risk = f"{c['zone']}|{c['risk']}", c["risk"]
        shown = defaults.get(cid, c["served"]["arm"])
        if risk == "fog":
            cells[cid] = _unavailable(cid, "fog", shown, "not_comparable", REASONS["fog"])
        elif c["zone"] in LEMD_LEMG:
            cells[cid] = wind_lemd_lemg(c["zone"], shown, evidence["evidence"])
        else:
            cells[cid] = wind_new(c["zone"], shown, desc, repo)
    for zone in ZONES:
        cells[f"{zone}|contrails"] = contrails(zone, repo)
        for risk in ("icing", "turbulence"):
            cells[f"{zone}|{risk}"] = auc_only(zone, risk, repo)
    return {"schema": SCHEMA, "kind": "vs_raw",
            "definition": {"en": "100 x (1 - Brier of the model shown / Brier of the raw ensemble); positive: less error than the raw ECMWF IFS ENS / NOAA GEFS",
                           "es": "100 x (1 - Brier del modelo mostrado / Brier del conjunto en bruto); positivo: menos error que el ECMWF IFS ENS / NOAA GEFS en bruto"},
            "descriptive_file": f"{DESC_DIR}/vs_raw_wind.csv" if desc is not None else None,
            "cells": dict(sorted(cells.items()))}
