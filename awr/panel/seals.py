"""Phase 7 panel, task T3: the seals (plan v7 4.1 and 4.2, plan v4 section 10).

The panel does **not** compute a verdict: it translates what ``cells.json`` (``awr.panel_cells``) already says.  This module
holds the pure functions of that translation:

* :func:`label_key` / :func:`short_label`: the short label of a cell, from its field 1 and the post-hoc table (4.1);
* :func:`hover_text`: the text that appears on hover (and is pinned on click), every figure with its file and column;
* :func:`site_seals_file`: the ``seals`` file of the site (``awr.panel.schema``, kind ``seals``);
* :func:`model_switch_table`: the model switch of EVERY airport (answer P4 = B): the served model, the other one and
  climatology, each with its own seal; the default arm comes from the declared table (``data/posthoc.json``): since the
  decision of Francisco of 2026-12-02 (reason ``latest_model``) it is the latest model B of each fog cell where it exists; for
  wind, since his decision of 2026-12-10 (reason ``frozen_rule_default``) it is the arm that ``served.json`` serves, and the
  other model is the alternative to compare with;
* :func:`load_posthoc` / :func:`check_posthoc`: the table is declared, not a condition in the code.  Its E-3 entries (superseded
  by ``latest_model``, kept as history) must be exactly the cells where the closed test showed a served A0 worse than climatology.

Nothing here reads a label, a prediction or the closed custody.  Every figure of a seal is read from
``results/phase7/test/{contrasts,cells,served}.csv`` and carries ``file#row`` and ``column``; :func:`resolve_figure`
re-reads it from there (the round trip the tests run).

Decisions of this module (D, to be confirmed by the coordinator): ``no_evidence`` has its own short label («sin evidencia
propia») instead of reusing «no demostrado» (plan v4 section 10 says such a cell reads «sin evidencia propia»); the style
table :data:`STYLE` follows answer P7 (no demostrado: full colour, thin dashed border; n/r: slightly dimmed).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd

from awr import panel_cells as pcell
from awr.prospective_common import REPO, RESULTS, ProspectiveError, sha256_bytes

DATA_DIR = Path(__file__).resolve().parent / "data"
POSTHOC_PATH = DATA_DIR / "posthoc.json"
TEST_DIR = RESULTS / "test"
TEST_REL = "results/phase7/test"

LANGS = ("en", "es")

# --------------------------------------------------------------------------- labels (plan 4.1)
# field 1 of cells.json -> the label key of the site schema (``awr.panel.schema.LABEL_KEYS``).
FIELD1_KEY = {
    "demostrada (test cerrado)": "demonstrated",
    "demostrada (ventana prospectiva)": "demonstrated",
    "confirmada": "demonstrated",
    "no demostrada": "not_demonstrated",
    "n/r": "nr",
    "peor que la climatología": "worse",
    "sensibilidad (sin recibo previo)": "sensitivity",
    "procedimiento verificado": "procedure_verified",  # C0: evidence of the procedure (rolling fits), not of this fit
}
NO_EVIDENCE_NOTE = "sin evidencia propia"
LABELS = {
    "demonstrated": {"en": "demonstrated", "es": "demostrado"},
    "not_demonstrated": {"en": "not demonstrated", "es": "no demostrado"},
    "nr": {"en": "n/r", "es": "n/r"},
    "worse": {"en": "worse than climatology", "es": "peor que la climatología"},
    "sensitivity": {"en": "sensitivity", "es": "sensibilidad"},
    "no_evidence": {"en": "no evidence of its own", "es": "sin evidencia propia"},
    "procedure_verified": {"en": "procedure verified", "es": "procedimiento verificado"},
}
POSTHOC_SUFFIX = {"en": "post-hoc", "es": "post-hoc"}
PROVISIONAL = {"en": "provisional", "es": "provisional"}
# Which variant of «demostrado» it is (shown on hover).
VARIANT = {
    "demostrada (test cerrado)": {"en": "demonstrated (closed test)", "es": "demostrado (test cerrado)"},
    "demostrada (ventana prospectiva)": {"en": "demonstrated (prospective window)", "es": "demostrado (ventana prospectiva)"},
    "confirmada": {"en": "confirmed (closed test and prospective window, same key)", "es": "confirmado (test cerrado y ventana prospectiva, misma clave)"},
}
# «procedimiento verificado»: the wording is the coordinator's (C0); never to be confused with «demostrado».
PROCEDURE_TEXT = {
    "en": "procedure verified on test (phase {phase}, {years}); this exact fit has no own evidence",
    "es": "procedimiento verificado en test (fase {phase}, {years}); este ajuste concreto sin evidencia propia",
}
# P7: «no demostrado» keeps its full colour with a thin dashed border and the seal; «n/r» is slightly dimmed.
STYLE = {
    "demonstrated": {"border": "solid", "dim": False},
    "worse": {"border": "solid", "dim": False},
    "not_demonstrated": {"border": "dashed", "dim": False},
    "no_evidence": {"border": "dashed", "dim": False},
    "procedure_verified": {"border": "double", "dim": False},
    "sensitivity": {"border": "dashed", "dim": False},
    "nr": {"border": "solid", "dim": True},
}
VERDICT_TEXT = {
    "demostrada": {"en": "demonstrated", "es": "demostrado"},
    "no demostrada": {"en": "not demonstrated", "es": "no demostrado"},
    "peor": {"en": "worse", "es": "peor"},
    "n/r": {"en": "n/r", "es": "n/r"},
}
UNIT_TEXT = {  # what a "unit" is in each risk (the hours or the nights with and without the event)
    "wind": {"en": ("hours", "hours"), "es": ("horas", "horas")},
    "fog": {"en": ("nights", "nights"), "es": ("noches", "noches")},
}
ROUNDING = "3 significant figures"
SIG = 3


# The CSV of the closed test writes its verdicts in the masculine; ``awr.panel_cells`` expects the feminine.  This is the ONE
# place where they are normalised.  «no aplica» (7 secondary contrasts without arm) has no seal and is refused.
CSV_VERDICT = {"demostrado": "demostrada", "no demostrado": "no demostrada", "peor": "peor", "n/r": "n/r"}


def normalize_verdict(csv_value: str) -> str:
    """A verdict of ``results/phase7/test/contrasts.csv`` in the form ``awr.panel_cells`` expects."""
    if csv_value not in CSV_VERDICT:
        raise ProspectiveError(f"verdict {csv_value!r} of the closed-test CSV has no seal; known: {sorted(CSV_VERDICT)}")
    return CSV_VERDICT[csv_value]


def label_key(field1: str, note: str | None = None) -> str:
    """The label key of a cell (T2's ``LABEL_KEYS``).  A «no demostrada» that has no evidence at all is ``no_evidence``."""
    if field1 not in FIELD1_KEY:
        raise ProspectiveError(f"field 1 {field1!r} has no label; known: {sorted(FIELD1_KEY)}")
    if field1 == "no demostrada" and note == NO_EVIDENCE_NOTE:
        return "no_evidence"
    return FIELD1_KEY[field1]


def seal_style(key: str) -> dict:
    return dict(STYLE[key])


def short_label(key: str, lang: str = "en", posthoc: bool = False) -> str:
    """The short label printed on the chip: the five requested plus «peor que la climatología» and «sensibilidad» (4.1)."""
    out = LABELS[key][lang]
    return f"{out} + {POSTHOC_SUFFIX[lang]}" if posthoc else out


def provisional_label(lang: str = "en") -> str:
    """Every figure of the scoreboard and of the history carries this label instead of a seal (plan 4.1, E-4)."""
    return PROVISIONAL[lang]


def short_pair(key: str, posthoc: bool = False) -> dict:
    return {lang: short_label(key, lang, posthoc) for lang in LANGS}


# --------------------------------------------------------------------------- numbers
def round_sig(v: float, sig: int = SIG) -> float:
    if v == 0 or not math.isfinite(v):
        return v
    return round(v, sig - 1 - math.floor(math.log10(abs(v))))


def fmt_number(v: float, lang: str = "en", sig: int = SIG) -> str:
    """Fixed notation with ``sig`` significant figures; the Spanish text uses the decimal comma."""
    if v == 0:
        s = "0"
    else:
        dec = max(0, sig - 1 - math.floor(math.log10(abs(v))))
        s = f"{round_sig(v, sig):.{dec}f}"
    return s.replace(".", ",") if lang == "es" else s


def parse_number(text: str, lang: str = "en") -> float:
    return float(text.replace(",", ".")) if lang == "es" else float(text)


# --------------------------------------------------------------------------- figures with their file and column
def row_key_contrast(contrast_id: str) -> str:
    return contrast_id


def row_key_cells(hazard: str, icao: str, event: str) -> str:
    return f"{hazard}.{icao}.{event}"


def row_key_served(hazard: str, icao: str) -> str:
    return f"{hazard}.{icao}"


# The subset of cells.csv that is the headline of each risk (``frozen_choices.population``): never a free choice here.
HEADLINE_SUBSET = {"wind": {"event": "main"}, "fog": {"event": "V800", "night": 1}}
HEADLINE_ROW_EVENT = {"wind": "main", "fog": "V800.N1"}


def make_figure(name: str, value, file: str, row: str, column: str, folder: str = TEST_REL) -> dict | None:
    """One figure of a seal: its name, its value as in the file, and where it comes from (``file#row`` and column).
    A missing value (NaN) is not a figure."""
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return None
    v = value.item() if hasattr(value, "item") else value
    return {"name": name, "value": v, "source": f"{folder}/{file}#{row}", "column": column}


def _pick(df: pd.DataFrame, mask, src: str) -> pd.Series:
    sel = df[mask]
    if len(sel) != 1:
        raise ProspectiveError(f"{src}: {len(sel)} rows match; a figure names exactly one")
    return sel.iloc[0]


def resolve_figure(fig: dict, root: Path = REPO):
    """Re-read a figure from its CSV (the round trip): the raw value of ``column`` in the row ``file#row``.  The files
    are the ones of the closed test and the result tables of phases 2 and 3 that the procedure seals quote."""
    src = fig["source"]
    path, row = src.split("#", 1)
    name = Path(path).name
    df = pd.read_csv(Path(root) / path)
    if path == f"{TEST_REL}/contrasts.csv":
        r = _pick(df, df["contrast_id"] == row, src)
    elif path == f"{TEST_REL}/served.csv":
        hz, ic = row.split(".")
        r = _pick(df, (df["hazard"] == hz) & (df["icao"] == ic), src)
    elif path == f"{TEST_REL}/cells.csv":
        hz, ic, ev = row.split(".", 2)
        if HEADLINE_ROW_EVENT[hz] != ev:
            raise ProspectiveError(f"{src}: only the headline subset of each risk is a source of seals")
        want = HEADLINE_SUBSET[hz]
        r = _pick(df, (df["hazard"] == hz) & (df["icao"] == ic) & df["subset"].map(lambda x: json.loads(x) == want), src)
    elif path == "results/phase2/scores.csv":  # row: config.site.product.metric.block.level
        cf, site, prod, met, blk, lvl = row.split(".")
        r = _pick(df, (df["config"] == cf) & (df["site"] == site) & (df["product"] == prod) & (df["metric"] == met)
                  & (df["block"] == blk) & (df["level"] == lvl), src)
    elif path == "results/phase2/sensitivity_coverage.csv":  # row: config.site.years.level
        cf, site, yrs, lvl = row.split(".")
        r = _pick(df, (df["config"] == cf) & (df["site"] == site) & (df["years"] == yrs) & (df["level"] == lvl), src)
    elif path == "results/phase3/metrics.csv":  # row: scope|system|mode
        scope, system, mode = row.split("|")
        r = _pick(df, (df["scope"] == scope) & (df["system"] == system) & (df["mode"] == mode) & df["experiment"].isna(), src)
    else:
        raise ProspectiveError(f"{name}: not a result file a seal may quote")
    v = r[fig["column"]]
    return v.item() if hasattr(v, "item") else v


# --------------------------------------------------------------------------- the post-hoc table (E-3)
AUTHOR_REASONS = ("latest_model", "frozen_rule_default")  # decisions of a person (date and author travel with the table), not amendments


def _check_entry(e: dict, where: str) -> None:
    for k in ("cell", "date", "reason", "post_hoc", "default_arm", "switch_arm", "texts"):
        if k not in e:
            raise ProspectiveError(f"post-hoc table: entry without {k!r}: {e}")
    if e["post_hoc"] and not (e.get("amendment") or e.get("decided_by")):
        raise ProspectiveError(f"post-hoc table: {e['cell']} is post-hoc and names neither an amendment nor who decided")
    if e["reason"] in AUTHOR_REASONS and not e.get("decided_by"):
        raise ProspectiveError(f"post-hoc table: {e['cell']} ({where}) has the reason {e['reason']} and no author")
    for lang in LANGS:
        for k in ("default", "switch") + (("frozen_rule",) if e["post_hoc"] else ()) + (("title",) if e["reason"] in AUTHOR_REASONS else ()):
            if not e["texts"].get(lang, {}).get(k):
                raise ProspectiveError(f"post-hoc table: {e['cell']} lacks the {lang} text {k!r}")


def load_posthoc(path: Path = POSTHOC_PATH) -> dict:
    """The declared table, validated; returns ``{"sha256", "raw", "cells": {cell id: entry}, "superseded": {cell id: [entry]}}``.
    ``cells`` are the active entries (the default arm of the panel); ``superseded`` keeps the earlier decisions (E-3) as history."""
    raw = Path(path).read_bytes()
    obj = json.loads(raw)
    cells: dict[str, dict] = {}
    for e in obj["cells"]:
        _check_entry(e, "active")
        if e["cell"] in cells:
            raise ProspectiveError(f"post-hoc table: {e['cell']} twice")
        cells[e["cell"]] = e
    old: dict[str, list] = {}
    for e in obj.get("superseded", []):
        _check_entry(e, "superseded")
        if e.get("status") != "superseded" or not e.get("superseded_by"):
            raise ProspectiveError(f"post-hoc table: {e['cell']} is in the history and is not marked superseded")
        old.setdefault(e["cell"], []).append(e)
    return {"sha256": sha256_bytes(raw), "raw": obj, "cells": cells, "superseded": old}


def derive_posthoc_cells(served_rows: pd.DataFrame) -> set[str]:
    """The cells E-3 names, from ``served.csv``: wind, served arm A0, and the closed test read A0 - C as «peor»."""
    sel = served_rows[(served_rows["hazard"] == "wind") & (served_rows["served"] == "A0")
                      & (served_rows["verdict_A0_C"] == "peor")]
    return {f"{r.icao}|wind" for r in sel.itertuples()}


def check_posthoc(posthoc: dict, served_rows: pd.DataFrame) -> None:
    """The post-hoc cells are exactly the A0 «peor» ones of ``served.csv`` (plan 4.2): a test, not a condition in code."""
    # E-3 only (wind, A0 «peor»): active or kept as history.  Other post-hoc decisions (an author's, with no amendment) have their own reason.
    declared = {k for k, e in posthoc["cells"].items() if e["post_hoc"] and e.get("amendment") == "E-3"}
    declared |= {k for k, es in posthoc.get("superseded", {}).items() for e in es if e["post_hoc"] and e.get("amendment") == "E-3"}
    derived = derive_posthoc_cells(served_rows)
    if declared != derived:
        raise ProspectiveError(f"post-hoc table {sorted(declared)} differs from the A0 'peor' cells of served.csv {sorted(derived)}")


# --------------------------------------------------------------------------- hover text
_T = {
    "en": {
        "seal": "Seal: {v}",
        "line": "{contrast}: Brier difference {est} (95 % interval {lo} to {hi}, nominal, not corrected); Holm p {p}; {verdict}",
        "line_bss": "{contrast}: Brier skill score {est} (95 % interval {lo} to {hi}); {verdict}",
        "line_nr": "{contrast}: {verdict} (below the minimum sample; no p-value)",
        "line_basic": "{contrast}: {verdict}",
        "cases_n": "{n} cases, {ne} with the event",
        "cases": "{n} paired cases; {nw} {unit} with the event, {nwo} without",
        "measured": "Measured: {m}",
        "served": "Served model {arm}, inference hash {h}",
        "candidate": "Candidate, not served: {arm} (hash {h}); test: {t}",
        "note": "Note: {n}",
        "opened": "Opened {d}",
        "posthoc": "Post-hoc ({w}, {d}): {a}; {b}",
        "default_note": "Shown by default ({d}): {a}; switch: {b}",
        "latest": "Shown by default (decision of {who}, {d}): {a}",
        "superseded": "Earlier decision, superseded on {d} ({a}): climatology was shown by default",
        "superseded_arm": "Earlier decision, superseded on {d} ({a}): model {arm} was shown by default",
        "freq": "Climatological frequency {f} %",
        "rounding": "Figures to " + ROUNDING + "; sources in the file and column of each figure",
        "negative": "a negative difference favours the first model",
    },
    "es": {
        "seal": "Sello: {v}",
        "line": "{contrast}: diferencia de Brier {est} (intervalo del 95 % {lo} a {hi}, nominal, sin corregir); p de Holm {p}; {verdict}",
        "line_bss": "{contrast}: índice de habilidad de Brier {est} (intervalo del 95 % {lo} a {hi}); {verdict}",
        "line_nr": "{contrast}: {verdict} (por debajo de la muestra mínima; sin p-valor)",
        "line_basic": "{contrast}: {verdict}",
        "cases_n": "{n} casos, {ne} con evento",
        "cases": "{n} casos emparejados; {nw} {unit} con evento, {nwo} sin evento",
        "measured": "Qué se midió: {m}",
        "served": "Modelo servido {arm}, hash de inferencia {h}",
        "candidate": "Candidato, no servido: {arm} (hash {h}); test: {t}",
        "note": "Nota: {n}",
        "opened": "Abierto el {d}",
        "posthoc": "Post-hoc ({w}, {d}): {a}; {b}",
        "default_note": "Por defecto ({d}): {a}; interruptor: {b}",
        "latest": "Por defecto (decisión de {who}, {d}): {a}",
        "superseded": "Decisión anterior, superada el {d} ({a}): por defecto se mostraba la climatología",
        "superseded_arm": "Decisión anterior, superada el {d} ({a}): por defecto se mostraba el modelo {arm}",
        "freq": "Frecuencia climatológica {f} %",
        "rounding": "Cifras con " + ROUNDING.replace("significant figures", "cifras significativas") + "; fuente en el fichero y la columna de cada cifra",
        "negative": "una diferencia negativa favorece al primer modelo",
    },
}
NOTE_TEXT = {  # the notes of cells.json, in both languages (the cell file carries the Spanish one)
    pcell.PROCEDURE_NOTE: {"en": "procedure verified on rolling fits, not on this fit", "es": pcell.PROCEDURE_NOTE},
    "sin evidencia propia": {"en": "no evidence of its own", "es": "sin evidencia propia"},
    "confirmación no concluyente": {"en": "confirmation inconclusive", "es": "confirmación no concluyente"},
}
INSUFFICIENT = {"en": "insufficient sample", "es": "sin muestra suficiente"}
_CANDIDATE_TEST = {"demostrada": VERDICT_TEXT["demostrada"], "no demostrada": VERDICT_TEXT["no demostrada"], "peor": VERDICT_TEXT["peor"],
                   "n/r": INSUFFICIENT, pcell.NO_TEST: {"en": "no test: pending the window", "es": pcell.NO_TEST}}


def _figs(cell: dict, prefix: str) -> dict:
    return {f["name"][len(prefix) + 1:]: f["value"] for f in cell.get("figures", []) if f["name"].startswith(prefix + ".")}


def hover_text(cell: dict, lang: str = "en", posthoc: dict | None = None) -> str:
    """The text shown on hover and pinned on click.  ``cell`` is one entry of the ``seals`` file of the site; every
    number printed is a figure of ``cell["figures"]`` rounded to 3 significant figures."""
    t = _T[lang]
    meas = cell.get("measured")
    if isinstance(meas, dict):
        meas = meas[lang]
    if cell["field1"] == "procedimiento verificado":
        pe = [e for e in cell.get("evidence", []) if e.get("kind") == "procedure_test" and e.get("counts_for_field1")]
        v = PROCEDURE_TEXT[lang].format(phase=pe[0]["phase"], years=pe[0]["years"])
    else:
        v = VARIANT.get(cell["field1"], {}).get(lang) or short_label(cell["label_key"], lang)
    if cell.get("field1_note") == pcell.PROCEDURE_NOTE and cell["field1"] != "procedimiento verificado":
        v = f"{v} ({NOTE_TEXT[pcell.PROCEDURE_NOTE][lang]})"  # the evidence is the procedure's: never read as the served hash's
    lines = [t["seal"].format(v=v)]
    unit = UNIT_TEXT.get(cell["risk"], {"en": ("units", "units"), "es": ("unidades", "unidades")})[lang][0]
    for ev in cell.get("evidence", []):
        prefix = ev["contrast"]
        f = _figs(cell, prefix)
        verdict = VERDICT_TEXT[ev["verdict"]][lang]
        contrast = prefix.replace("-", " - ")
        if "bss" in f:
            lines.append(t["line_bss"].format(contrast=contrast, est=fmt_number(f["bss"], lang), lo=fmt_number(f["bss_lo"], lang),
                                              hi=fmt_number(f["bss_hi"], lang), verdict=verdict))
        elif "estimate" in f:
            lines.append(t["line"].format(contrast=contrast, est=fmt_number(f["estimate"], lang), lo=fmt_number(f["ci_lo"], lang),
                                          hi=fmt_number(f["ci_hi"], lang), p=fmt_number(f["p_holm"], lang), verdict=verdict))
        elif ev["verdict"] == "n/r":
            lines.append(t["line_nr"].format(contrast=contrast, verdict=verdict))
        else:
            lines.append(t["line_basic"].format(contrast=contrast, verdict=verdict))
        if ev.get("counts_for_field1") and "n_cases" in f and "n_events" in f and "units_with" not in f:
            lines.append(t["cases_n"].format(n=int(f["n_cases"]), ne=int(f["n_events"])))
        if ev.get("counts_for_field1") and "n_cases" in f and "units_with" in f:
            lines.append(t["cases"].format(n=int(f["n_cases"]), nw=int(f["units_with"]), nwo=int(f["units_without"]), unit=unit))
        if ev.get("opened") and ev.get("kind") != "procedure_test":
            lines.append(t["opened"].format(d=ev["opened"]))
    if meas:
        lines.append(t["measured"].format(m=meas))
    lines.append(t["served"].format(arm=cell["served_arm"], h=cell["served_inference_sha256"][:16]))
    if cell.get("field1_note"):
        lines.append(t["note"].format(n=NOTE_TEXT.get(cell["field1_note"], {}).get(lang, cell["field1_note"])))
    if cell.get("climatology_frequency") is not None:
        lines.append(t["freq"].format(f=fmt_number(100 * cell["climatology_frequency"], lang)))
    cand = cell.get("candidate")
    if cand:
        lines.append(t["candidate"].format(arm=cand["arm"], h=cand["inference_sha256"][:16], t=_CANDIDATE_TEST[cand["test"]][lang]))
    e = (posthoc or {"cells": {}})["cells"].get(cell["cell"])
    if e is not None:
        tx = e["texts"][lang]
        if e["post_hoc"]:
            lines.append(t["posthoc"].format(w=e.get("amendment") or e["reason"], d=e["date"], a=tx["frozen_rule"], b=f"{tx['default']} / {tx['switch']}"))
        elif e["reason"] in AUTHOR_REASONS:  # the decision of the author, with its date; not an amendment of the plan
            lines.append(t["latest"].format(who=e["decided_by"], d=e["date"], a=tx["default"], b=tx["switch"]))
        else:  # a default known before the test (its own reason), not a post-hoc decision
            lines.append(t["default_note"].format(d=e["reason"], a=tx["default"], b=tx["switch"]))
    for old in (posthoc or {"superseded": {}}).get("superseded", {}).get(cell["cell"], []):  # the history stays visible
        otx = old["texts"][lang]
        key = "superseded" if old["default_arm"] == "C" else "superseded_arm"  # E-3 showed climatology; the later ones a model
        lines.append(t[key].format(d=old["superseded_date"], a=old["amendment"], arm=old["default_arm"], b=f"{otx['default']} / {otx['switch']}"))
    lines.append(t["rounding"] + "; " + t["negative"])
    return "\n".join(lines)


# --------------------------------------------------------------------------- the seals file of the site
def _evidence_index(evidence: dict) -> dict:
    """(four-field key, contrast) -> evidence rows.  The panel joins cells.json (which has no figures) to the evidence file."""
    out: dict = {}
    for e in evidence["evidence"]:
        out.setdefault((pcell.evidence_key(e), e["contrast"]), []).append(e)
    return out


def cell_figures(cell: dict, evidence: dict) -> list[dict]:
    """The figures of the evidence lines of a cell, named ``<contrast>.<name>``, in a fixed order."""
    idx = _evidence_index(evidence)
    out: list[dict] = []
    for ln in cell["evidence"]:
        key = pcell.canonical(ln["key"]).decode()
        rows = [e for e in idx.get((key, ln["contrast"]), []) if e.get("opened") == ln["opened"]]
        if len(rows) != 1:
            raise ProspectiveError(f"{cell['cell']}: {len(rows)} evidence rows for {ln['contrast']}; expected exactly one")
        for fg in rows[0].get("figures", []):
            out.append({**fg, "name": f"{ln['contrast']}.{fg['name']}"})
    return out


def _measured_pair(c: dict, spec: dict | None) -> dict | str:
    """``measured`` of a seal: the Spanish text of cells.json and, when ``served.json`` carries it, the English one composed
    the same way (``awr.panel_cells``)."""
    if not spec or "measured_en" not in spec:
        return c["measured"]
    m = spec["measured_en"]
    en = " · ".join(x for x in (m.get("truth_place"), m.get("event"), m.get("range"), m.get("caveat")) if x)
    return {"en": en, "es": c["measured"]}


def _enrich_lines(c: dict, evidence: dict) -> list[dict]:
    """The evidence lines of a cell, with the phase and years of the lines of kind ``procedure_test`` (the seal quotes them)."""
    idx = _evidence_index(evidence)
    out = []
    for ln in c["evidence"]:
        rows = idx.get((pcell.canonical(ln["key"]).decode(), ln["contrast"]), [])
        rows = [e for e in rows if e.get("opened") == ln["opened"]]
        if ln["kind"] == pcell.PROCEDURE_KIND and len(rows) == 1:
            ln = {**ln, "phase": rows[0]["phase"], "years": rows[0]["years"]}
        out.append(ln)
    return out


def site_seals_file(cells: dict, evidence: dict, posthoc: dict, served: dict | None = None, root: Path = REPO) -> dict:
    """The ``seals`` file of the site (``awr.panel.schema.validate("seals", ...)``), from ``cells.json`` and the evidence.
    Every cell carries its hover text in both languages, built here from the figures it lists.  With ``served`` it also carries
    ``switch``, the model switch of every airport (:func:`model_switch_table`; answer P4): the page reads it as ``seals.switch``."""
    by_spec = {f"{s['zone']}|{s['risk']}": s for s in (served or {"cells": []})["cells"]}
    out = []
    for c in cells["cells"]:
        key = label_key(c["field1"], c.get("field1_note"))
        ph = bool(posthoc["cells"].get(c["cell"], {}).get("post_hoc"))  # the «+ post-hoc» mark is E-3's only
        e = {
            "cell": c["cell"], "zone": c["zone"], "risk": c["risk"], "scope": c["scope"], "served_arm": c["served_arm"],
            "served_inference_sha256": c["served_inference_sha256"], "label_key": key, "field1": c["field1"], "field2": c["field2"],
            "measured": _measured_pair(c, by_spec.get(c["cell"])), "evidence": _enrich_lines(c, evidence), "posthoc": ph,
            "figures": cell_figures(c, evidence), "short": short_pair(key, ph),
        }
        if c.get("field1_note"):
            e["field1_note"] = c["field1_note"]
        if c.get("candidate"):
            e["candidate"] = c["candidate"]
        if "climatology_frequency" in c:
            e["climatology_frequency"] = c["climatology_frequency"]
        e["hover"] = {lang: hover_text(e, lang, posthoc) for lang in LANGS}
        out.append(e)
    file = {"schema": 1, "kind": "seals", "cells_sha256": sha256_bytes(pcell.dumps(cells).encode()),
            "posthoc_sha256": posthoc["sha256"], "cells": out}
    if served is not None:
        file["switch"] = model_switch_table(served, evidence, posthoc, root)
    return file


# --------------------------------------------------------------------------- the model switch of every airport (P4 = B)
SWITCH_ARMS = ("A0", "B")


def _arm_seal(spec: dict, arm: str, evidence: list[dict], root: Path) -> dict:
    h = pcell.artifact_hash(spec["arms"][arm], root)
    direct = [e for e in evidence if e["inference_sha256"] == h and e["scope"] == spec["scope"] and e["contrast"] == f"{arm}-C"
              and e["event"] == spec["event"] and e["provider_version"] == spec.get("provider_version")]
    value, note, _ = pcell.field1(direct)
    key = label_key(value, note)
    out = {"arm": arm, "inference_sha256": h, "field1": value, "label_key": key, "short": short_pair(key),
           "figures": [{**fg, "name": f"{e['contrast']}.{fg['name']}"} for e in direct for fg in e.get("figures", [])]}
    if note:
        out["field1_note"] = note
    if arm == "B":
        imp = [e for e in evidence if e["inference_sha256"] == h and e["scope"] == spec["scope"] and e["contrast"] == "B-A0"
               and e["event"] == spec["event"] and e["provider_version"] == spec.get("provider_version")
               and (e["kind"] == "closed_test" or e.get("sealed"))]
        out["improvement_vs_A0"] = pcell._latest(imp)["verdict"] if imp else None
        out["improvement_margin_ok"] = bool(pcell._latest(imp).get("margin_ok")) if imp else None
    return out


def model_switch_table(served: dict, evidence: dict, posthoc: dict, root: Path = REPO) -> dict:
    """The switch of the model at every airport and risk of ``served.json`` (answer P4 = B).

    Per cell: ``default_arm`` (what the panel shows when it opens: the arm the frozen rule serves, or climatology where the
    post-hoc table says so), and one option per arm: A0, B (each with the seal of its own hash against C: the same function
    ``awr.panel_cells.field1`` the cell uses) and C (the reference, no seal).  Switching changes the model shown and its
    seal; it never changes ``served.csv`` or the frozen rule.  A cell whose spec has no ``arms`` has no switch."""
    cells = []
    for spec in served["cells"]:
        if "arms" not in spec:
            continue
        cell_id = f"{spec['zone']}|{spec['risk']}"
        ph = posthoc["cells"].get(cell_id)
        served_arm = spec["served"]["arm"]
        options = []
        for arm in SWITCH_ARMS:
            o = _arm_seal(spec, arm, evidence["evidence"], root)
            o["role"] = "served" if arm == served_arm else ("candidate" if arm == "B" else "previous")
            options.append(o)
        options.append({"arm": "C", "role": "reference", "field1": None, "label_key": None, "short": None})
        default = ph["default_arm"] if ph else served_arm
        row = {"cell": cell_id, "zone": spec["zone"], "risk": spec["risk"], "scope": spec["scope"], "served_by_rule": served_arm,
               "default_arm": default, "default_reason": ph["reason"] if ph else "frozen rule", "options": options}
        if ph:
            row["posthoc"] = {"date": ph["date"], "reason": ph["reason"], "post_hoc": ph["post_hoc"],
                              "switch_arm": ph["switch_arm"], "texts": ph["texts"]}
            for k in ("amendment", "decided_by", "compare_arms"):  # E-3 / E-6 name an amendment; latest_model a person and the arms to compare
                if ph.get(k):
                    row["posthoc"][k] = ph[k]
        old = [{"amendment": e["amendment"], "date": e["date"], "default_arm": e["default_arm"], "status": e["status"],
                "superseded_by": e["superseded_by"], "superseded_date": e["superseded_date"],
                **({"texts": e["texts"]} if e["default_arm"] == "C" else {})}  # the texts of a model default stay in posthoc.json and in the hover; the climatology ones, here
               for e in posthoc.get("superseded", {}).get(cell_id, [])]
        if old:
            row["superseded"] = old
        cells.append(row)
    return {"schema": 1, "posthoc_sha256": posthoc["sha256"], "cells": sorted(cells, key=lambda c: c["cell"])}
