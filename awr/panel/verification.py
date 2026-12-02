"""Phase 7 panel, task T8: the «Verification» tab, generated from files (plan v7, section 3.7).

Every figure of the tab comes from a file of ``results/`` or from a marked block of the READMEs.  Nothing is typed by
hand: :func:`build` makes the ``static/verification`` site file and :func:`check` rebuilds it from the sources and
fails on any difference, so a figure changed by hand in the site file is caught.

The payload follows ``awr.panel.schema`` (kind ``verification``: a list of ``table`` and ``text`` blocks).  It carries
both languages in one file: a table cell, a column name or a text is either a plain string (the same in both
languages: figures, airport codes) or an object ``{"en": ..., "es": ...}``.  The web side resolves the object with the
language of the page (:func:`for_lang` does the same in Python).  ``title_key`` of every block is
``verification.<id>``; :data:`TITLES` has its two texts for the dictionaries of the panel.  ``text`` blocks coming from
the READMEs are GitHub Markdown (tables, bullets, ``**``, ``*``, backticks); links to files of the repository, which
the site does not carry, are reduced to their text and images are dropped.

Blocks (3.7): the four headlines; the per-airport tables of wind and fog; what is served and why not B (with the
post-hoc case of GCLP and GCXO, amendment E-3); the secondary contrasts; the **post-hoc** breakdown Peninsula+Baleares
against the Canary Islands (descriptive arithmetic means of the published per-airport BSS, no interval, not a
contrast); the headlines of phases 1 to 6 and the limitations (blocks of the two READMEs); provenance; the
prospective windows; amendments E-1 to E-5; how to read the seals.

Read-only: this module opens no test, reads no label and writes nothing but what the caller asks (``build --out``).

    ~/.venvs/awr/bin/python -m awr.panel.verification build --out verification.js
    ~/.venvs/awr/bin/python -m awr.panel.verification check --file verification.js
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path

import pandas as pd

from awr import panel_cells
from awr.panel import schema
from awr.prospective_common import (
    RISKS,
    WINDOW_DAYS,
    WINDOW_WEEKS,
    earliest_opening,
    iso,
    utc,
    window_last_pass,
)

REPO = Path(__file__).resolve().parents[2]
KEY = "static/verification"
LANGS = ("en", "es")

WIND_MAIN = '{"event": "main"}'
FOG_MAIN = '{"event": "V800", "night": 1}'
CANARY = ("GCLP", "GCTS", "GCXO")  # the Canary Islands airports of the test (``schema.CANARY_AIRPORTS``)
E3_EXCLUDED = ("GCLP", "GCXO")  # wind: the two airports where the frozen rule serves an A0 that is «peor» than C (E-3)
LABEL_KEYS = ("demostrado", "peor", "no demostrado", "n/r", "no aplica")
README_BLOCKS = ("key-results", "key-results-table", "status", "phase2", "phase3", "phase4", "phase5", "phase6")
LIMITS_MARKER = {"en": "**Limitations, first:**", "es": "**Limitaciones, primero:**"}
BLOCK_RE = re.compile(r"<!-- BEGIN (\S+) -->\n(.*?)<!-- END \1 -->", re.S)

REL = {  # the files each block is made from (relative to the repository)
    "contrasts": "results/phase7/test/contrasts.csv",
    "served": "results/phase7/test/served.csv",
    "cells": "results/phase7/test/cells.csv",
    "summary": "results/phase7/test/summary.json",
    "e1": "results/phase7/test/e1_quarantine_gefs.csv",
    "events": "results/phase7/g0/event_assignment.csv",
    "opened": "results/phase7/test_opened.json",
    "annulled": "results/phase7/test_reservations_annulled.json",
    "frozen": "results/phase7/frozen_choices.json",
    "windows": "results/phase7/prospective_windows.json",
    "readme_en": "README.md",
    "readme_es": "README.es.md",
    "panel_cells": "awr/panel_cells.py",
}


class VerificationError(RuntimeError):
    """A source is missing or does not have the expected shape."""


# =========================================================================== bilingual text
def bi(en, es=None):
    """A cell: one string if both languages read the same, else ``{"en", "es"}``."""
    es = en if es is None else es
    return en if en == es else {"en": en, "es": es}


def nf(n: int, lang: str) -> str:
    """Integer with thousands separator: comma in English, space in Spanish (the decimal is a dot in both, as in the README)."""
    return f"{int(n):,}".replace(",", " ") if lang == "es" else f"{int(n):,}"


def ints(n) -> str | dict:
    return bi(nf(n, "en"), nf(n, "es"))


def signed(x: float, prec: int) -> str:
    return f"{x:+.{prec}f}"


def label(v: str) -> str:
    if v not in LABEL_KEYS:
        raise VerificationError(f"unknown verdict label {v!r}")
    return f"«{v}»"


def of_k_n(s: str, lang: str) -> str:
    """'8 de 10' (summary.json) -> '8 of 10' / '8 de 10'."""
    m = re.fullmatch(r"(\d+) de (\d+)", s)
    if not m:
        raise VerificationError(f"unexpected reportable count {s!r}")
    return f"{m.group(1)} {'de' if lang == 'es' else 'of'} {m.group(2)}"


def for_lang(obj, lang: str):
    """The payload (or any part) with every ``{"en", "es"}`` object replaced by its text in ``lang``."""
    if lang not in LANGS:
        raise VerificationError(f"language must be one of {LANGS}")
    if isinstance(obj, dict):
        if set(obj) == set(LANGS):
            return obj[lang]
        return {k: for_lang(v, lang) for k, v in obj.items()}
    if isinstance(obj, list):
        return [for_lang(v, lang) for v in obj]
    return obj


TITLES = {
    "headlines": {"en": "The four headlines of the 2025+ test", "es": "Los cuatro titulares del test 2025+"},
    "airports-wind": {"en": "Wind, per airport", "es": "Viento, por aeropuerto"},
    "airports-fog": {"en": "Fog, per airport", "es": "Niebla, por aeropuerto"},
    "served": {"en": "What is served, and why not B", "es": "Qué se sirve y por qué no B"},
    "served-e3": {"en": "GCLP and GCXO in wind (post-hoc, E-3)", "es": "GCLP y GCXO en viento (post-hoc, E-3)"},
    "secondary": {"en": "Secondary contrasts", "es": "Contrastes secundarios"},
    "breakdown": {"en": "Peninsula + Balearics against the Canary Islands (post-hoc)",
                  "es": "Península + Baleares frente a Canarias (post-hoc)"},
    "readme-key-results": {"en": "Headlines of phases 1 to 6: key results", "es": "Titulares de las fases 1 a 6: resultados clave"},
    "readme-key-results-table": {"en": "Key results by hazard: table and verdicts", "es": "Resultados clave por peligro: tabla y veredictos"},
    "readme-status": {"en": "Headlines of phases 1 to 6: status", "es": "Titulares de las fases 1 a 6: estado"},
    "readme-phase2": {"en": "Phase 2", "es": "Fase 2"},
    "readme-phase3": {"en": "Phase 3", "es": "Fase 3"},
    "readme-phase4": {"en": "Phase 4", "es": "Fase 4"},
    "readme-phase5": {"en": "Phase 5", "es": "Fase 5"},
    "readme-phase6": {"en": "Phase 6", "es": "Fase 6"},
    "prospective-coverage": {"en": "Coverage by lead", "es": "Cobertura por plazo"},
    "note": {"en": "Notes", "es": "Notas"},
    "limitations": {"en": "Limitations", "es": "Limitaciones"},
    "provenance": {"en": "Provenance", "es": "Procedencia"},
    "prospective": {"en": "Prospective windows", "es": "Ventanas prospectivas"},
    "amendments": {"en": "Amendments E-1 to E-5", "es": "Enmiendas E-1 a E-5"},
    "seals": {"en": "How to read the seals", "es": "Cómo leer los sellos"},
}


def title_key(block_id: str) -> str:
    """i18n key of a block title: its own if it has one in :data:`TITLES`, else the generic ``verification.note``."""
    return f"verification.{block_id if block_id in TITLES else 'note'}"


# =========================================================================== sources
def _need(path: Path) -> Path:
    if not path.exists():
        raise VerificationError(f"missing source: {path}")
    return path


def load_sources(root: Path | str = REPO) -> dict:
    """Read the sources (read-only).  Same files as ``scripts/render_readme.py`` uses for the airports section."""
    root = Path(root)
    t = root / "results" / "phase7" / "test"
    r7 = root / "results" / "phase7"
    d = {
        "summary": json.loads(_need(t / "summary.json").read_text()),
        "contrasts": pd.read_csv(_need(t / "contrasts.csv")),
        "served": pd.read_csv(_need(t / "served.csv")),
        "cells": pd.read_csv(_need(t / "cells.csv")),
        "e1": pd.read_csv(_need(t / "e1_quarantine_gefs.csv")),
        "events": pd.read_csv(_need(r7 / "g0" / "event_assignment.csv")).set_index("icao"),
        "opened": json.loads(_need(r7 / "test_opened.json").read_text()),
        "annulled": json.loads(_need(r7 / "test_reservations_annulled.json").read_text()),
        "frozen": json.loads(_need(r7 / "frozen_choices.json").read_text()),
        "windows": json.loads((r7 / "prospective_windows.json").read_text()) if (r7 / "prospective_windows.json").exists() else None,
        # the README and its phase history (docs/phases*.md, where the phase-by-phase blocks moved): a block may live in either
        "readme": {"en": _need(root / "README.md").read_text() + "\n" + _opt_text(root / "docs" / "phases.md"),
                   "es": _need(root / "README.es.md").read_text() + "\n" + _opt_text(root / "docs" / "phases.es.md")},
    }
    return d


def contrast(d: dict, cid: str) -> pd.Series:
    c = d["contrasts"]
    r = c[c["contrast_id"] == cid]
    if len(r) != 1:
        raise VerificationError(f"contrast {cid}: {len(r)} rows")
    return r.iloc[0]


def main_cell(d: dict, hazard: str, icao: str) -> pd.Series:
    c = d["cells"]
    sub = WIND_MAIN if hazard == "wind" else FOG_MAIN
    r = c[(c["hazard"] == hazard) & (c["icao"] == icao) & (c["subset"] == sub)]
    if len(r) != 1:
        raise VerificationError(f"cell {hazard}/{icao}: {len(r)} rows")
    return r.iloc[0]


def served_of(d: dict, hazard: str) -> pd.DataFrame:
    s = d["served"]
    return s[s["hazard"] == hazard].reset_index(drop=True)


def reportable_of(d: dict, hazard: str) -> list[str]:
    return [i for i in served_of(d, hazard)["icao"] if bool(main_cell(d, hazard, i)["reportable"])]


# =========================================================================== the descriptive breakdown (post-hoc)
def zone_of(icao: str) -> str:
    """``schema.ZONES`` id of an airport of the test: Canary Islands, or Peninsula + Balearics."""
    return "canarias" if icao in CANARY else "iberia_baleares"


def descriptive_mean(served: pd.DataFrame, cells: pd.DataFrame, hazard: str, *, zone: str | None = None,
                     exclude: Sequence[str] = (), column: str = "bss_A0") -> tuple[float, list[str]]:
    """Arithmetic mean of the published per-airport BSS (``served.csv``) over the **reportable** airports of a group.

    Group = the reportable airports of ``hazard`` in ``zone`` (``None``: all) without those in ``exclude``.  A
    description, not a test: no interval, no p-value.  ``cells`` is ``cells.csv`` (the ``reportable`` flag of the
    headline event).  Returns ``(mean, airports)``; an empty group is an error."""
    sub = WIND_MAIN if hazard == "wind" else FOG_MAIN
    c = cells[(cells["hazard"] == hazard) & (cells["subset"] == sub)].set_index("icao")
    s = served[served["hazard"] == hazard]
    icaos = [i for i in s["icao"] if bool(c.loc[i, "reportable"]) and i not in exclude and (zone is None or zone_of(i) == zone)]
    if not icaos:
        raise VerificationError(f"no reportable {hazard} airport in the group (zone={zone}, exclude={tuple(exclude)})")
    vals = s[s["icao"].isin(icaos)][column]
    return float(vals.mean()), icaos


GROUPS = (  # (id, zone, exclude, English, Spanish)
    ("iberia_baleares", "iberia_baleares", (), "Peninsula + Balearics", "Península + Baleares"),
    ("canarias", "canarias", (), "Canary Islands", "Canarias"),
    ("all", None, (), "All reportable airports", "Todos los aeropuertos reportables"),
    ("without_e3", None, E3_EXCLUDED, "Reportable airports without GCLP and GCXO", "Reportables sin GCLP ni GCXO"),
)


def breakdown_rows(d: dict) -> list[list]:
    """Rows of the post-hoc table.  The group «reportable without GCLP and GCXO» exists for wind only (it is the group
    of the published descriptive mean, ``docs/airports_results.md``, limitation 2)."""
    rows = []
    for hazard, hz_en, hz_es in (("wind", "Wind", "Viento"), ("fog", "Fog", "Niebla")):
        for gid, zone, excl, g_en, g_es in GROUPS:
            if gid == "without_e3" and hazard != "wind":
                continue
            try:
                m0, icaos = descriptive_mean(d["served"], d["cells"], hazard, zone=zone, exclude=excl, column="bss_A0")
            except VerificationError:
                continue
            mb, _ = descriptive_mean(d["served"], d["cells"], hazard, zone=zone, exclude=excl, column="bss_B")
            prec = 2 if hazard == "wind" else 3  # as the headlines: wind to two decimals, fog to three
            rows.append([bi(hz_en, hz_es), bi(g_en, g_es), ", ".join(icaos), str(len(icaos)), signed(m0, prec), signed(mb, prec)])
    return rows


# =========================================================================== blocks
def _table(bid: str, columns: list, rows: list[list], sources: list[str]) -> dict:
    return {"id": bid, "type": "table", "title_key": title_key(bid), "sources": sources, "columns": columns, "rows": rows}


def _text(bid: str, text, sources: list[str]) -> dict:
    return {"id": bid, "type": "text", "title_key": title_key(bid), "sources": sources, "text": text}


def _cols(*pairs: tuple[str, str]) -> list:
    return [bi(en, es) for en, es in pairs]


def headline_blocks(d: dict) -> list[dict]:
    s = d["summary"]
    rows = []
    kinds = {"transfer": ("Transfer: mean BSS of A0 against climatology C", "Transferencia: BSS medio de A0 frente a la climatología C"),
             "improvement": ("Improvement: mean BSS(B) - BSS(A0)", "Mejora: BSS(B) - BSS(A0) medio")}
    hz = {"wind": ("Wind", "Viento", 2), "fog": ("Fog", "Niebla", 3)}
    same14 = True
    for h in ("wind", "fog"):
        for k in ("transfer", "improvement"):
            r = contrast(d, f"principal.{h}.{k}")
            en, es, prec = hz[h]
            same14 &= str(r["verdict"]) == str(r["verdict_14d"])
            rows.append([bi(en, es), bi(*kinds[k]), signed(r["estimate"], prec), f"[{signed(r['ci_lo'], prec)}, {signed(r['ci_hi'], prec)}]",
                         f"{r['p_adj']:.4f}", label(str(r["verdict"])),
                         bi(of_k_n(s["reportable"][h], "en"), of_k_n(s["reportable"][h], "es")), ints(r["n_cases"]), str(r["units"])])
    cols = _cols(("Hazard", "Peligro"), ("Headline", "Titular"), ("Estimate", "Estimación"),
                 ("95 % interval (nominal, uncorrected)", "Intervalo al 95 % (nominal, sin corregir)"), ("Holm p", "p de Holm"),
                 ("Reading", "Lectura"), ("Reportable airports", "Aeropuertos reportables"), ("Paired cases", "Casos emparejados"),
                 ("Airports in the mean", "Aeropuertos en la media"))
    b = s["bootstrap"]
    note_en = (
        "Readings are the labels declared in advance: «demostrado» (Holm-corrected p of 0.05 or less, estimate on the good side), "
        "«peor» (the same, on the bad side), «no demostrado» (anything else) and «n/r» (cell below the minimum sample, p = 1). BSS is "
        "the Brier skill score against climatology; A0 is the phase-1 procedure and B the new global model. The interval is a "
        f"{b['block_days']}-day block bootstrap and does not decide the reading. Bootstrap: {nf(b['n_boot'], 'en')} resamples, seed "
        f"{b['seed']}, blocks of {b['block_days']} days anchored at {b['test_anchor'][:10]}; the {b['block_days_sensitivity']}-day block "
        f"sensitivity {'gives the same reading in the four headlines' if same14 else 'changes a headline reading (see the contrasts file)'}.")
    note_es = (
        "Las lecturas son las etiquetas declaradas de antemano: «demostrado» (p corregido por Holm de 0.05 o menos, estimación del lado "
        "bueno), «peor» (lo mismo, del lado malo), «no demostrado» (lo demás) y «n/r» (celda por debajo de la muestra mínima, p = 1). "
        "BSS es el Brier skill score frente a la climatología; A0 es el procedimiento de la fase 1 y B el nuevo modelo global. El "
        f"intervalo es un bootstrap por bloques de {b['block_days']} días y no decide la lectura. Bootstrap: {nf(b['n_boot'], 'es')} "
        f"remuestreos, semilla {b['seed']}, bloques de {b['block_days']} días anclados en {b['test_anchor'][:10]}; la sensibilidad con "
        f"bloques de {b['block_days_sensitivity']} días "
        f"{'da la misma lectura en los cuatro titulares' if same14 else 'cambia la lectura de algún titular (véase el fichero de contrastes)'}.")
    src = [REL["contrasts"], REL["summary"]]
    return [_table("headlines", cols, rows, src), _text("headlines-note", bi(note_en, note_es), src)]


def _reason(txt: str, lang: str) -> str:
    """``reasons`` of served.csv, with the verdict signs of the README; Spanish: the margin clause is translated."""
    txt = str(txt).replace(" - ", " − ")
    if lang == "es":
        txt = re.sub(r"skill gap ([\d.]+) < margin ([\d.]+)", r"diferencia de habilidad \1 < margen \2", txt)
    return txt


def airport_table(d: dict, hazard: str) -> dict:
    sv = served_of(d, hazard)
    rows = []
    for _, r in sv.iterrows():
        i = r["icao"]
        c = main_cell(d, hazard, i)
        rep = bool(c["reportable"])
        star = "" if rep else " *"
        ev = f"{d['events'].loc[i, 'evento_efectivo']}" if hazard == "wind" else "V800"
        v = [label(str(contrast(d, f"seal.{hazard}.{i}.{p}")["verdict"])) for p in ("A0-C", "B-C", "B-A0")]
        cand = str(r["candidate"]) == "B"
        served = bi(str(r["served"]) + (" (B candidate)" if cand else ""), str(r["served"]) + (" (B candidato)" if cand else ""))
        why = "-" if str(r["served"]) == "B" else bi(_reason(r["reasons"], "en"), _reason(r["reasons"], "es"))
        rows.append([i, ev, ints(c["n_cases"]), bi(f"{nf(c['units_with'], 'en')} / {nf(c['units_without'], 'en')}",
                                                      f"{nf(c['units_with'], 'es')} / {nf(c['units_without'], 'es')}"),
                     bi("yes" if rep else "no", "sí" if rep else "no"), *v,
                     signed(r["bss_A0"], 3) + star, signed(r["bss_B"], 3) + star, served, why])
    unit = (("Hours with / without event", "Horas con / sin evento") if hazard == "wind"
            else ("Nights with / without event", "Noches con / sin evento"))
    cols = _cols(("Airport", "Aeropuerto"), ("Effective event" if hazard == "wind" else "Event", "Evento efectivo" if hazard == "wind" else "Evento"),
                 ("Cases", "Casos"), unit, ("Reportable", "Reportable"), ("A0 − C", "A0 − C"), ("B − C", "B − C"), ("B − A0", "B − A0"),
                 ("BSS A0", "BSS A0"), ("BSS B", "BSS B"), ("Served", "Servido"), ("Why B is not served", "Por qué no se sirve B"))
    return _table(f"airports-{hazard}", cols, rows, [REL["served"], REL["cells"], REL["contrasts"], REL["events"]])


def airports_note(d: dict) -> dict:
    en = ("«n/r» cells (below the minimum sample) are marked with an asterisk: their BSS is shown because it is in the published file and "
          "is not to be read. A0 − C, B − C and B − A0 are the Brier-score seals of each airport (Holm over 30 wind and 27 fog "
          "contrasts, 7-day blocks); a negative difference favours the first model. «Cases» are the paired cases of the headline event; "
          "the same cases are used by the three seals. Wind: the effective event of each airport (`aip_*` is the airport's own AIP rule, "
          "`comun_20_10` the common indicator of 20 kt crosswind or 10 kt tailwind); the 2026 AIP is applied backwards. Fog: event V800 "
          "on night N1; LEZL is descriptive and is not here. Only 2 of the 9 fog airports are reportable.")
    es = ("Las celdas «n/r» (por debajo de la muestra mínima) llevan un asterisco: su BSS se enseña porque está en el fichero publicado y "
          "no debe leerse. A0 − C, B − C y B − A0 son los sellos en Brier score de cada aeropuerto (Holm sobre 30 contrastes de viento y "
          "27 de niebla, bloques de 7 días); una diferencia negativa favorece al primer modelo. «Casos» son los casos emparejados del "
          "evento titular; los tres sellos usan los mismos casos. Viento: el evento efectivo de cada aeropuerto (`aip_*` es la regla "
          "AIP propia del aeropuerto, `comun_20_10` el indicador común de 20 kt de viento cruzado o 10 kt de cola); el AIP de 2026 se "
          "aplica hacia atrás. Niebla: evento V800 en la noche N1; LEZL es descriptivo y no está aquí. Solo 2 de los 9 aeropuertos de "
          "niebla son reportables.")
    return _text("airports-note", bi(en, es), [REL["served"], REL["cells"], REL["contrasts"], REL["events"]])


def served_blocks(d: dict) -> list[dict]:
    s = d["served"]
    rows = []
    for _, r in s.iterrows():
        cand = str(r["candidate"]) == "B"
        why = "-" if str(r["served"]) == "B" else bi(_reason(r["reasons"], "en"), _reason(r["reasons"], "es"))
        rows.append([bi("Wind" if r["hazard"] == "wind" else "Fog", "Viento" if r["hazard"] == "wind" else "Niebla"), r["icao"],
                     str(r["served"]), bi("yes" if cand else "no", "sí" if cand else "no"), signed(r["skill_gap"], 4),
                     f"{r['margin']:.2f}", why])
    cols = _cols(("Hazard", "Peligro"), ("Airport", "Aeropuerto"), ("Served", "Servido"), ("B is a candidate", "B es candidato"),
                 ("BSS(B) − BSS(A0)", "BSS(B) − BSS(A0)"), ("Margin", "Margen"), ("Why B is not served", "Por qué no se sirve B"))
    rule_en = ("The frozen rule serves B at an airport only if B − C and B − A0 are «demostrado» and BSS(B) − BSS(A0) is at least the margin "
               "as a point estimate; otherwise it serves A0 and shows B as a candidate. In fog the comparison with X-I4-hgb does not decide.")
    rule_es = ("La regla congelada sirve B en un aeropuerto solo si B − C y B − A0 son «demostrado» y BSS(B) − BSS(A0) es al menos el "
               "margen como estimación puntual; si no, sirve A0 y enseña B como candidato. En niebla la comparación con X-I4-hgb no decide.")
    sw = served_of(d, "wind")
    bad = sw[(sw["served"] == "A0") & (sw["verdict_A0_C"] == "peor")]
    e3_rows = []
    for _, r in bad.iterrows():
        i = r["icao"]
        a, bc, ba = (contrast(d, f"seal.wind.{i}.{p}") for p in ("A0-C", "B-C", "B-A0"))
        e3_rows.append([i, f"{signed(a['estimate'], 4)} [{signed(a['ci_lo'], 4)}, {signed(a['ci_hi'], 4)}]", f"{a['p_adj']:.4f}",
                        label(str(a["verdict"])), signed(r["bss_A0"], 2), label(str(ba["verdict"])), label(str(bc["verdict"]))])
    e3_cols = _cols(("Airport", "Aeropuerto"), ("A0 − C in Brier score", "A0 − C en Brier score"), ("Holm p", "p de Holm"),
                    ("A0 − C", "A0 − C"), ("BSS A0", "BSS A0"), ("B − A0", "B − A0"), ("B − C", "B − C"))
    e3_en = ("This is a consequence of the frozen rule, which is not changed after the opening; `served.csv` does not change. What the panel "
             "does in these cells was decided **post-hoc** (2 Dec 2026, after seeing these results, so not a pre-declared choice; "
             "amendment E-3): climatology was shown by default, labelled \"the previous model has no skill here\". That decision was superseded "
             "on 2 Dec 2026 by the decision of Francisco that the panel shows the latest model B by default, with a switch to compare with "
             "the previous model A0 or with climatology C; B keeps the seal its own test earned, \"improvement not demonstrated at this "
             "airport\" where that is the case. The 2027 prospective window decides whether B becomes the served model.")
    e3_es = ("Es una consecuencia de la regla congelada, que no se cambia tras la apertura; `served.csv` no cambia. Lo que el panel hace "
             "en estas celdas se decidió **post-hoc** (2-12-2026, tras ver estos resultados, así que no es una elección declarada de "
             "antemano; enmienda E-3): por defecto se mostraba la climatología, rotulada \"el modelo anterior no tiene habilidad aquí\". Esa "
             "decisión quedó superada el 2-12-2026 por la decisión de Francisco de que el panel muestre por defecto el modelo más reciente "
             "B, con un interruptor para comparar con el modelo anterior A0 o con la climatología C; B conserva el sello que ganó en su "
             "propio test, \"mejora no demostrada en este aeropuerto\" donde es el caso. La ventana prospectiva de 2027 decide si B pasa a "
             "ser el modelo servido.")
    src = [REL["served"], REL["contrasts"]]
    return [_table("served", cols, rows, [REL["served"]]), _text("served-rule", bi(rule_en, rule_es), [REL["served"]]),
            _table("served-e3", e3_cols, e3_rows, src), _text("served-e3-note", bi(e3_en, e3_es), src)]


def secondary_blocks(d: dict) -> list[dict]:
    c = d["contrasts"]
    s = c[c["family"] == "secondary"]
    s1 = s[s["contrast_id"].str.startswith("S1.")]
    rest = s[~s["contrast_id"].str.startswith("S1.")]
    na = rest[rest["verdict"] == "no aplica"]
    shown = rest[rest["verdict"] != "no aplica"]
    rows = []
    for _, r in shown.iterrows():
        if pd.isna(r["estimate"]):
            est = "-"
        else:
            big = max(abs(r["estimate"]), abs(r["ci_lo"]), abs(r["ci_hi"]))
            prec = 2 if big >= 0.5 else (3 if big >= 0.05 else 4)
            est = f"{signed(r['estimate'], prec)} [{signed(r['ci_lo'], prec)}, {signed(r['ci_hi'], prec)}]"
        note = str(r["note"]) if isinstance(r["note"], str) else ""
        rows.append([str(r["contrast_id"]), est, f"{r['p_adj']:.4f}", label(str(r["verdict"])), ints(r["n_cases"]), note])
    cols = _cols(("Contrast", "Contraste"), ("Estimate", "Estimación"), ("BH p", "p de BH"), ("Reading", "Lectura"),
                 ("Cases", "Casos"), ("Note", "Nota"))
    counts = s1["verdict"].value_counts().to_dict()
    cnt = [(k, counts[k]) for k in ("demostrado", "peor", "no demostrado", "n/r") if k in counts]
    cnt_s = ", ".join(f"{label(k)} {n}" for k, n in cnt)
    wnc = shown[shown["contrast_id"] == "S4.wind.A0nocorr-C"].iloc[0]
    est = f"{signed(wnc['estimate'], 2)} [{signed(wnc['ci_lo'], 2)}, {signed(wnc['ci_hi'], 2)}]"
    en = (f"Secondary contrasts S2 to S8 (closed list; Benjamini-Hochberg at q = 0.05 over {len(s)} contrasts; the estimate is a "
          "difference of BSS for the means and of Brier score for the rest; 95 % intervals nominal). The sensitivity of A0 in wind "
          f"without the correction (S4) reads {label(str(wnc['verdict']))} against climatology ({est}). {len(na)} secondary contrasts "
          "are «no aplica» (declared before the opening), with p = 1 and not listed. "
          f"S1 (A0 − P and B − P per airport, {len(s1)} contrasts): {cnt_s}.")
    es = (f"Contrastes secundarios S2 a S8 (lista cerrada; Benjamini-Hochberg con q = 0.05 sobre {len(s)} contrastes; la estimación es "
          "una diferencia de BSS en las medias y de Brier score en el resto; intervalos al 95 % nominales). La sensibilidad de A0 en "
          f"viento sin la corrección (S4) se lee {label(str(wnc['verdict']))} frente a la climatología ({est}). {len(na)} contrastes "
          "secundarios son «no aplica» (declarados antes de la apertura), con p = 1 y no se listan. "
          f"S1 (A0 − P y B − P por aeropuerto, {len(s1)} contrastes): {cnt_s}.")
    return [_table("secondary", cols, rows, [REL["contrasts"]]), _text("secondary-note", bi(en, es), [REL["contrasts"]])]


def breakdown_blocks(d: dict) -> list[dict]:
    cols = _cols(("Hazard", "Peligro"), ("Group", "Grupo"), ("Reportable airports", "Aeropuertos reportables"), ("n", "n"),
                 ("Mean BSS of A0", "BSS medio de A0"), ("Mean BSS of B", "BSS medio de B"))
    en = ("**Post-hoc.** The grouping was made after seeing the test results (2 Dec 2026), it is not a declared contrast. Each figure is the "
          "arithmetic mean of the per-airport BSS published in the served-models file, over the reportable airports of the group "
          "only; no interval and no p-value: descriptive, not a contrast. The groups are small (in fog, one airport each). "
          "The row «all reportable airports» is the mean behind the headline of the test; the row «without GCLP and GCXO» is the "
          "descriptive mean quoted in the limitations of the airports results.")
    es = ("**Post-hoc.** La agrupación se hizo tras ver los resultados del test (2-12-2026); no es un contraste declarado. Cada cifra es "
          "la media aritmética del BSS por aeropuerto publicado en el fichero de modelos servidos, solo sobre los aeropuertos "
          "reportables del grupo; sin intervalo ni p-valor: descriptivo, no es un contraste. Los grupos son pequeños (en niebla, un "
          "aeropuerto cada uno). La fila «todos los aeropuertos reportables» es la media que hay detrás del titular del test; la fila "
          "«sin GCLP ni GCXO» es la media descriptiva que citan las limitaciones de los resultados de aeropuertos.")
    src = [REL["served"], REL["cells"]]
    return [_table("breakdown", cols, breakdown_rows(d), src), _text("breakdown-note", bi(en, es), src)]


def _clean_md(text: str) -> str:
    """README block -> text for the site: no HTML comments, no image lines, links to repository files reduced to their text."""
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("!["))
    text = re.sub(r"(?<!!)\[([^\]]+)\]\((?!https?://)[^)]*\)", r"\1", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + "\n"


def _opt_text(path: Path) -> str:
    return path.read_text() if path.is_file() else ""


def readme_blocks(text: str) -> dict[str, str]:
    """The marked blocks of a README, by name (same marks as ``scripts/render_readme.py``)."""
    return {m.group(1): m.group(2) for m in BLOCK_RE.finditer(text)}


def readme_texts(d: dict) -> tuple[list[dict], dict]:
    out = []
    for name in README_BLOCKS:
        per = {}
        for lang in LANGS:
            b = readme_blocks(d["readme"][lang])
            if name not in b:
                raise VerificationError(f"README ({lang}): no block {name!r}")
            per[lang] = _clean_md(b[name])
        out.append(_text(f"readme-{name}", {"en": per["en"], "es": per["es"]}, [REL["readme_en"], REL["readme_es"]]))
    lim = {}
    for lang in LANGS:
        b = readme_blocks(d["readme"][lang])
        if "airports" not in b or LIMITS_MARKER[lang] not in b["airports"]:
            raise VerificationError(f"README ({lang}): no «airports» block with {LIMITS_MARKER[lang]!r}")
        lim[lang] = _clean_md(b["airports"].split(LIMITS_MARKER[lang], 1)[1])
    pointer = bi("The long detail is in `docs/airports_results.md` of the repository, in English only.",
                 "El detalle largo está en `docs/airports_results.md` del repositorio, solo en inglés.")
    return out, {"limits": lim, "pointer": pointer}


def phases_and_limits(d: dict) -> list[dict]:
    blocks, lim = readme_texts(d)
    src = [REL["readme_en"], REL["readme_es"]]
    return blocks + [_text("limitations", {"en": lim["limits"]["en"], "es": lim["limits"]["es"]}, src),
                     _text("limitations-detail", lim["pointer"], src)]


def provenance_block(d: dict) -> dict:
    s, o, f, ann, e1 = d["summary"], d["opened"], d["frozen"], d["annulled"], d["e1"]
    rows = [
        [bi("Freeze of the surface choices", "Congelación de las elecciones de superficie"), f["frozen_utc"], REL["frozen"]],
        [bi("SHA-256 of the freeze (prefix)", "SHA-256 de la congelación (prefijo)"), s["frozen_sha256"][:12], REL["summary"]],
        [bi("SHA-256 of the sealed predictions (prefix)", "SHA-256 de las predicciones selladas (prefijo)"), s["predictions_sha256"][:12], REL["summary"]],
        [bi("SHA-256 of the labels (prefix)", "SHA-256 de las etiquetas (prefijo)"), s["labels_sha256"][:12], REL["summary"]],
        [bi("Test opened (UTC)", "Test abierto (UTC)"), o["opened_utc"], REL["opened"]],
        [bi("Test completed (UTC)", "Test completado (UTC)"), o["completed_utc"], REL["opened"]],
        [bi("Status of the opening", "Estado de la apertura"), o["status"], REL["opened"]],
        [bi("Cases of the sealed test: wind", "Casos del test sellado: viento"), ints(s["n_cases"]["wind"]), REL["summary"]],
        [bi("Cases of the sealed test: fog", "Casos del test sellado: niebla"), ints(s["n_cases"]["fog"]), REL["summary"]],
        [bi("Reservations annulled before the seal", "Reservas anuladas antes del sellado"), str(len(ann)), REL["annulled"]],
    ]
    for a in ann:
        rows.append([bi("Annulled reservation (UTC) and reason", "Reserva anulada (UTC) y causa"),
                     f"{a['opened_utc']} / {a['annulled_utc']}: {a['annul_reason']}", REL["annulled"]])
    rows.append([bi("GEFS copies in quarantine (E-1): equal / total / unmatched", "Copias GEFS en cuarentena (E-1): iguales / total / sin pareja"),
                 f"{int((e1['status'] == 'equal').sum())} / {len(e1)} / {s['e1']['n_unmatched']}", REL["e1"]])
    rows.append([bi("GEFS quarantine: maximum absolute difference of the used variables", "Cuarentena GEFS: diferencia absoluta máxima de las variables usadas"),
                 f"{e1['max_abs_diff_used'].max():.1f}", REL["e1"]])
    rows.append([bi("Kaggle sensitivity required", "Sensibilidad con las copias de Kaggle necesaria"),
                 bi("yes" if s["e1"]["sensitivity_required"] else "no", "sí" if s["e1"]["sensitivity_required"] else "no"), REL["summary"]])
    inf = f["inference_sha256"]
    models = [(f"A0 / {k}", v) for k, v in sorted(inf["A0"].items())] + [("A1 / " + k, v) for k, v in sorted(inf["A1"].items())]
    models += [(f"B / {Path(k).name}", v) for k, v in sorted(inf["B"].items())]
    for name, h in models:
        rows.append([bi(f"Model hash (prefix): {name}", f"Hash del modelo (prefijo): {name}"), h[:12], REL["frozen"]])
    cols = _cols(("Item", "Elemento"), ("Value", "Valor"), ("File", "Fichero"))
    return _table("provenance", cols, rows, [REL["frozen"], REL["summary"], REL["opened"], REL["annulled"], REL["e1"]])


def _pass_count(root: Path | None, risk: str) -> tuple[int | None, int | None]:
    """(sealed, lost) passes of a risk in the receipts copy: file names only, no manifest is opened."""
    if root is None:
        return None, None
    mdir = root / "manifest" / risk
    sealed = len(list(mdir.glob("*.json"))) if mdir.is_dir() else 0
    mp = root / "missed_passes" / f"{risk}.json"
    lost = len(json.loads(mp.read_text())) if mp.exists() else 0
    return sealed, lost


RISK_NAME = {"wind": ("Wind", "Viento"), "fog": ("Fog", "Niebla"), "icing": ("Icing", "Hielo"),
             "turbulence": ("Turbulence", "Turbulencia"), "contrails": ("Contrails", "Estelas")}


def prospective_blocks(d: dict, now, receipts_root: Path | None, coverage: Sequence[dict] | None) -> list[dict]:
    now = utc(now)
    w = d["windows"]
    src = [REL["windows"]]
    cols = _cols(("Risk", "Peligro"), ("Freeze (UTC)", "Congelación (UTC)"), ("Day 0", "Día 0"), ("Last pass of the window", "Última pasada de la ventana"),
                 ("Earliest opening", "Apertura más temprana"), ("Sealed passes", "Pasadas selladas"), ("Lost passes", "Pasadas perdidas"),
                 ("Status", "Estado"))
    rows = []
    if w:
        for risk in RISKS:
            if risk not in w:
                continue
            day0 = utc(w[risk]["day0"])
            last = window_last_pass(day0)
            opening = earliest_opening(risk, day0)
            sealed, lost = _pass_count(receipts_root, risk)
            if now < day0:
                st = bi("window not started", "ventana aún no iniciada")
            elif now.normalize() > last:
                st = bi("window closed", "ventana cerrada")
            else:
                k = (now.normalize() - day0.normalize()).days + 1
                st = bi(f"day {k} of {WINDOW_DAYS}", f"día {k} de {WINDOW_DAYS}")
            rows.append([bi(*RISK_NAME[risk]), str(w[risk]["freeze"]), iso(day0), iso(last)[:10], iso(opening)[:10],
                         "-" if sealed is None else str(sealed), "-" if lost is None else str(lost), st])
    blocks = [_table("prospective", cols, rows, src + ([] if receipts_root is None else ["manifest/", "missed_passes/"]))]
    waiting = [r for r in RISKS if not w or r not in w]
    wait_en = ", ".join(RISK_NAME[r][0].lower() for r in waiting) or "none"
    wait_es = ", ".join(RISK_NAME[r][1].lower() for r in waiting) or "ninguno"
    en = (f"Each window is {WINDOW_WEEKS} weeks ({WINDOW_DAYS} daily passes) from day 0, opened once, without extensions; the earliest "
          "opening adds the maturation of the truth of each risk. Sealed and lost passes are counted in the receipts copy "
          "(`manifest/`, `missed_passes/`); «-» means that the copy is not available to this build. "
          f"No window yet for: {wait_en}.")
    es = (f"Cada ventana dura {WINDOW_WEEKS} semanas ({WINDOW_DAYS} pasadas diarias) desde el día 0, se abre una sola vez, sin prórrogas; "
          "la apertura más temprana suma la maduración de la verdad de cada riesgo. Las pasadas selladas y perdidas se cuentan en la "
          "copia de recibos (`manifest/`, `missed_passes/`); «-» significa que esa copia no está disponible para esta generación. "
          f"Aún sin ventana: {wait_es}.")
    blocks.append(_text("prospective-note", bi(en, es), src))
    if coverage:
        crow = []
        for r in sorted(coverage, key=lambda x: x["lead_h"]):
            crow.append([str(int(r["lead_h"])), ints(r["n"]), ints(r["confirmatory"]), f"{float(r['share']) * 100:.1f} %"])
        ccols = _cols(("Lead (h)", "Plazo (h)"), ("Cases", "Casos"), ("Confirmatory", "Confirmatorios"), ("Share", "Proporción"))
        blocks.append(_table("prospective-coverage", ccols, crow, ["awr/prospective.py (coverage_by_lead)"]))
    return blocks


def amendments_block(d: dict) -> dict:
    e1, s = d["e1"], d["summary"]
    eq = int((e1["status"] == "equal").sum())
    d_en, d_es = "2026-12-02", "2-12-2026"
    maxd = f"{e1['max_abs_diff_used'].max():.1f}"
    rows = [
        ["E-1", d_en, bi(
            f"GEFS copies in quarantine. The {len(e1)} Kaggle copies of GEFS 2026-06 to 2026-11 differ byte by byte from the custodied Mac "
            f"copies; the Mac copies are used. Compared at the opening: {eq} of {len(e1)} files equal in values, {s['e1']['n_unmatched']} "
            f"unmatched, maximum absolute difference {maxd}; the Kaggle sensitivity was "
            f"{'required' if s['e1']['sensitivity_required'] else 'not required'}.",
            f"Copias GEFS en cuarentena. Las {len(e1)} copias de Kaggle de GEFS 2026-06 a 2026-11 difieren byte a byte de las del Mac "
            f"custodiadas; se usan las del Mac. Comparadas en la apertura: {eq} de {len(e1)} ficheros iguales en valores, "
            f"{s['e1']['n_unmatched']} sin pareja, diferencia absoluta máxima {maxd}; la sensibilidad con Kaggle "
            f"{'fue necesaria' if s['e1']['sensitivity_required'] else 'no fue necesaria'}.")],
        ["E-2", d_en, bi(
            "Airport list. By Aena 2025 the real top 12 includes GCRR (11th) and not LEBB (13th). The frozen list is kept and published "
            "as a limitation («12 of the first 14»). No airports are added.",
            "Lista de aeropuertos. Según Aena 2025, el top 12 real incluye GCRR (11.º) y no LEBB (13.º). La lista congelada se mantiene y "
            "se publica como limitación («12 de los 14 primeros»). No se añaden aeropuertos.")],
        ["E-3", d_en, bi(
            "Post-hoc (Francisco). Where the frozen rule serves an A0 that the test showed worse than climatology (wind: GCLP and GCXO), "
            "the panel shows climatology by default, labelled \"the previous model has no skill here\", with a switch to the new model B, "
            "labelled \"improvement not demonstrated at this airport\". `served.csv` does not change. The 2027 window decides. "
            "Superseded on 2026-12-02 by the decision of Francisco that the panel shows the latest model of each risk by default (switch: "
            "previous model A0 or climatology C); the entry is kept as history.",
            "Post-hoc (Francisco). Donde la regla congelada sirve un A0 que el test mostró peor que la climatología (viento: GCLP y GCXO), "
            "el panel muestra por defecto la climatología, rotulada \"el modelo anterior no tiene habilidad aquí\", con un interruptor al "
            "modelo nuevo B, rotulado \"mejora no demostrada en este aeropuerto\". `served.csv` no cambia. La ventana de 2027 decide. "
            "Superada el 2-12-2026 por la decisión de Francisco de que el panel muestre por defecto el modelo más reciente de cada riesgo "
            "(interruptor: modelo anterior A0 o climatología C); la entrada se conserva como histórico.")],
        ["E-4", d_en, bi(
            "Francisco, before the first prospective pass. The panel carries a live scoreboard, labelled \"provisional, not confirmatory\". "
            "A separate module computes it; it writes nothing in the sealed window or in the evaluator. The opening stays fixed by "
            f"calendar ({WINDOW_WEEKS} weeks, once, no extensions) and no frozen choice can change because of what it shows. Published as a "
            "deviation: the confirmatory window was not blind for the author.",
            "Francisco, antes de la primera pasada prospectiva. El panel lleva un marcador de aciertos en vivo, rotulado \"provisional, no "
            "confirmatorio\". Lo calcula un módulo aparte que no escribe nada en la ventana sellada ni en el evaluador. La apertura sigue "
            f"fijada por calendario ({WINDOW_WEEKS} semanas, una sola vez, sin prórrogas) y ninguna elección congelada puede cambiar por lo "
            "que muestre. Se publica como desviación: la ventana confirmatoria no fue ciega para el autor.")],
        ["E-5", d_en, bi(
            "Registered hypothesis (not a result). A wind adjustment of its own for the Canary Islands (GCLP, GCTS, GCXO; the trade-wind "
            "regime), trained only with data up to 2024 and frozen with its own hash before its window starts. It is judged only in the "
            "2027 prospective window, against the served B and against C. It does not touch the opened 2025+ test.",
            "Hipótesis registrada (no es un resultado). Un ajuste propio de viento para Canarias (GCLP, GCTS, GCXO; el régimen del "
            "alisio), entrenado solo con datos hasta 2024 y congelado con su propio hash antes de que empiece su ventana. Se juzga solo en "
            "la ventana prospectiva de 2027, frente al B servido y frente a C. No toca el test 2025+ ya abierto.")],
    ]
    rows = [[r[0], bi(d_en, d_es), r[2]] for r in rows]
    cols = _cols(("Amendment", "Enmienda"), ("Date", "Fecha"), ("Text", "Texto"))
    return _table("amendments", cols, rows, [REL["e1"], REL["summary"]])


SEAL_MEANING = {  # field 1 and field 2 of ``panel_cells`` -> meaning (rules of panel_cells.field1)
    "demostrada (test cerrado)": ("Shown against climatology in the closed test, with the declared rule (Holm-corrected).",
                                  "Demostrada frente a la climatología en el test cerrado, con la regla declarada (corregida por Holm)."),
    "demostrada (ventana prospectiva)": ("Shown against climatology in the sealed prospective window.",
                                         "Demostrada frente a la climatología en la ventana prospectiva sellada."),
    "confirmada": ("Shown in the closed test and again in the prospective window, with the same evidence key (hash, version, event, scope).",
                   "Demostrada en el test cerrado y de nuevo en la ventana prospectiva, con la misma clave de evidencia (hash, versión, evento, ámbito)."),
    "no demostrada": ("The evidence does not show skill against climatology; it does not show that there is none. Also the label of a cell with no evidence of its own.",
                      "La evidencia no muestra habilidad frente a la climatología; no muestra que no la haya. Es también la etiqueta de una celda sin evidencia propia."),
    "peor que la climatología": ("The model served is demonstrably worse than climatology. A prospective «peor» takes precedence over everything.",
                                 "El modelo servido es demostrablemente peor que la climatología. Un «peor» prospectivo tiene precedencia sobre todo."),
    "n/r": ("Below the minimum sample (20 events and 20 non-events, and the block minimums): no p-value, nothing can be read.",
            "Por debajo de la muestra mínima (20 eventos y 20 no eventos, y los mínimos por bloques): sin p-valor, no se puede leer nada."),
    "sensibilidad (sin recibo previo)": ("A sensitivity run without a receipt sealed before the data: descriptive only.",
                                         "Una sensibilidad sin recibo sellado antes de los datos: solo descriptiva."),
    "procedimiento verificado": ("The procedure was verified on the test of an earlier phase with rolling fits; this exact fit has no evidence of its own. It is not «demostrada».",
                                 "El procedimiento se verificó en el test de una fase anterior con ajustes rodantes; este ajuste concreto no tiene evidencia propia. No es «demostrada»."),
    "no aplica: modelo entregado por la fase anterior": ("Field 2: not applicable, the model delivered by an earlier phase is the one shown.",
                                                         "Campo 2: no aplica, se muestra el modelo entregado por una fase anterior."),
    "demostrada": ("Field 2: the improvement of B over the previous headline (B − A0) is demonstrated.",
                   "Campo 2: la mejora de B sobre el titular anterior (B − A0) está demostrada."),
    "no aplica: se sirve el titular": ("Field 2: not applicable, the previous headline is the one served.",
                                       "Campo 2: no aplica, se sirve el titular anterior."),
}


def seals_blocks() -> list[dict]:
    rows = []
    for k in (*panel_cells.FIELD1, *panel_cells.FIELD2):
        if k not in SEAL_MEANING:
            raise VerificationError(f"no explanation for the seal value {k!r} of panel_cells")
        en, es = SEAL_MEANING[k]
        rows.append([k, bi(en, es)])
    cols = _cols(("Value in the cell", "Valor en la celda"), ("Meaning", "Significado"))
    en = ("A cell has two fields. Field 1 is the skill against climatology C of the model that is served, read from its inference hash; "
          "field 2 is the improvement against the previous headline, only if B is served. The panel does not compute any verdict: it "
          "translates the cell file, which is generated from the hash. Precedence of field 1: prospective «peor», then «confirmada», then "
          "prospective «demostrada», closed-test «demostrada», closed-test «peor», «no demostrada», «n/r», sensitivity. The scoreboard "
          "and the history are always «provisional, not confirmatory». A «post-hoc» mark means a presentation decision taken after "
          "seeing the test results.")
    es = ("Una celda tiene dos campos. El campo 1 es la habilidad frente a la climatología C del modelo que se sirve, leída de su hash de "
          "inferencia; el campo 2 es la mejora frente al titular anterior, solo si se sirve B. El panel no calcula ningún veredicto: "
          "traduce el fichero de celdas, que se genera desde el hash. Precedencia del campo 1: «peor» prospectivo, luego «confirmada», "
          "luego «demostrada» prospectiva, «demostrada» del test cerrado, «peor» del test cerrado, «no demostrada», «n/r», sensibilidad. "
          "El marcador y el histórico son siempre «provisionales, no confirmatorios». La marca «post-hoc» indica una decisión de "
          "presentación tomada tras ver los resultados del test.")
    return [_table("seals", cols, rows, [REL["panel_cells"]]), _text("seals-note", bi(en, es), [REL["panel_cells"]])]


# =========================================================================== build and check
def build(root: Path | str = REPO, *, now: str | None = None, receipts_root: Path | str | None = None,
          coverage: Sequence[dict] | None = None) -> dict:
    """The ``static/verification`` site file (both languages), validated against ``awr.panel.schema``.

    ``now`` (UTC ISO) is the generation time and decides the status of the prospective windows; the same ``now`` and the
    same sources give the same bytes.  ``receipts_root``: the copy of the receipts (names of the files of ``manifest/`` and
    ``missed_passes/`` only).  ``coverage``: rows of ``prospective.coverage_by_lead`` (lead_h, n, confirmatory, share)."""
    root = Path(root)
    d = load_sources(root)
    now = iso(utc(now)) if now else iso(pd.Timestamp.now(tz="UTC").floor("s"))
    rcp = None if receipts_root is None else Path(receipts_root)
    blocks = (headline_blocks(d) + [airport_table(d, "wind"), airport_table(d, "fog"), airports_note(d)] + served_blocks(d)
              + secondary_blocks(d) + breakdown_blocks(d) + phases_and_limits(d) + [provenance_block(d)]
              + prospective_blocks(d, now, rcp, coverage) + [amendments_block(d)] + seals_blocks())
    obj = {"schema": schema.SCHEMA_VERSION, "kind": "verification", "generated_at": now, "blocks": blocks}
    return schema.validate("verification", obj)


def _walk(a, b, path: str, out: list[str], limit: int = 20) -> None:
    if len(out) >= limit:
        return
    if type(a) is not type(b):
        out.append(f"{path}: {a!r} != {b!r}")
    elif isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append(f"{path}.{k}: present in only one side")
            else:
                _walk(a[k], b[k], f"{path}.{k}", out, limit)
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append(f"{path}: {len(a)} items != {len(b)} items")
        for i, (x, y) in enumerate(zip(a, b)):
            _walk(x, y, f"{path}[{i}]", out, limit)
    elif a != b:
        out.append(f"{path}: {a!r} (site) != {b!r} (sources)")


PUBLISHED_MEAN_EN = re.compile(r"descriptive arithmetic mean of the other (\d+) reportable airports is ([+-]\d+\.\d+)")


def published_descriptive_mean(root: Path | str = REPO) -> tuple[int, str]:
    """``(n, "+0.18")``: the descriptive mean that ``docs/airports_results.md`` publishes for wind without GCLP and GCXO."""
    path = Path(root) / "docs" / "airports_results.md"
    m = PUBLISHED_MEAN_EN.search(_need(path).read_text())
    if not m:
        raise VerificationError("docs/airports_results.md does not publish the descriptive mean (limitation 2)")
    return int(m.group(1)), m.group(2)


def check(payload: dict, root: Path | str = REPO, *, receipts_root: Path | str | None = None,
          coverage: Sequence[dict] | None = None) -> list[str]:
    """Problems of a verification site file; an empty list means it is right.

    The file is rebuilt from the sources with its own ``generated_at`` and compared figure by figure (a number changed by
    hand fails); both languages must be present in every translated text; and the descriptive mean of the breakdown for
    the group «reportable without GCLP and GCXO» is compared with the one published in ``docs/airports_results.md``."""
    problems: list[str] = []
    try:
        schema.validate("verification", payload)
    except schema.PanelSchemaError as e:
        return [f"schema: {e}"]
    _lang_complete(payload, "verification", problems)
    try:
        fresh = build(root, now=payload["generated_at"], receipts_root=receipts_root, coverage=coverage)
    except (VerificationError, schema.PanelSchemaError, KeyError, ValueError) as e:
        return problems + [f"rebuild: {e}"]
    _walk(payload, fresh, "verification", problems)
    try:
        d = load_sources(root)
        n, published = published_descriptive_mean(root)
        mean, icaos = descriptive_mean(d["served"], d["cells"], "wind", exclude=E3_EXCLUDED)
        if len(icaos) != n or signed(mean, 2) != published:
            problems.append(f"breakdown: {signed(mean, 2)} over {len(icaos)} airports, but docs/airports_results.md publishes "
                            f"{published} over {n}")
    except (VerificationError, OSError) as e:
        problems.append(f"cross-check with docs/airports_results.md: {e}")
    return problems


def _lang_complete(obj, path: str, out: list[str]) -> None:
    if isinstance(obj, dict):
        if set(obj) == set(LANGS):
            for lg in LANGS:
                if not isinstance(obj[lg], str) or not obj[lg].strip():
                    out.append(f"{path}.{lg}: empty text")
            return
        if set(obj) & set(LANGS):
            out.append(f"{path}: a language object needs exactly 'en' and 'es'")
        for k, v in obj.items():
            _lang_complete(v, f"{path}.{k}", out)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _lang_complete(v, f"{path}[{i}]", out)


def render_js(payload: dict) -> str:
    return schema.to_js(KEY, payload)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="write the static/verification data file")
    b.add_argument("--out", required=True)
    b.add_argument("--root", default=str(REPO))
    b.add_argument("--now", default=None)
    b.add_argument("--receipts", default=None)
    c = sub.add_parser("check", help="rebuild from the sources and compare with a written file; exit 1 on any difference")
    c.add_argument("--file", required=True)
    c.add_argument("--root", default=str(REPO))
    c.add_argument("--receipts", default=None)
    a = ap.parse_args(argv)
    if a.cmd == "build":
        Path(a.out).write_text(render_js(build(a.root, now=a.now, receipts_root=a.receipts)))
        return 0
    key, payload = schema.from_js(Path(a.file).read_text())
    if key != KEY:
        print(f"the file holds {key!r}, expected {KEY!r}", file=sys.stderr)
        return 1
    problems = check(payload, a.root, receipts_root=a.receipts)
    for p in problems:
        print(p, file=sys.stderr)
    print("verification: " + ("FAILED" if problems else "ok"))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
