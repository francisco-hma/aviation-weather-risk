"""Data of the panel tab «How the system works» (EN + ES): ``awr/panel/data/how_it_works.json``.

Presentation only: it computes no result. Every verdict comes from the same functions as the README «Key results» table
(``render_readme.front_rows``, ``overview_misses``), every architecture figure from
``results/how_it_works/architecture.json`` (written by ``scripts/extract_architecture.py``), every window from the manifests.
The hand-written prose lives here with markers ``{key}`` for the figures (no digit may be typed in it), and the words that
the tab uses for a verdict live in one glossary (``GLOSSARY``).

    python scripts/render_how_it_works.py           # write the file
    python scripts/render_how_it_works.py --check   # exit 1 if the file on disk differs
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "scripts"))
import render_readme as R  # noqa: E402

from awr.panel.site import AIRPORT_NAMES  # noqa: E402

OUT = REPO / "awr" / "panel" / "data" / "how_it_works.json"
ARCH = REPO / "results" / "how_it_works" / "architecture.json"
SCHEMA = "awr-how-it-works-v1"
LANGS = ("en", "es")

# ----------------------------------------------------------------------------------------------- the single glossary
# The tab uses these words and no synonyms. «unverified» is the tab's own text (it is NOT the README's «not evaluable»,
# which means a cell with fewer than five events); all the other verdict words are the README's, read from its generator.
GLOSSARY = {
    "reportable": {"en": "reportable", "es": "reportable"},
    "reportable_def": {"en": "reportable: with enough events to be evaluated", "es": "reportable: con eventos suficientes para evaluarse"},
    "prospective_none": {"en": "prospective window: no results yet", "es": "ventana prospectiva: sin resultados aún"},
    "closed_test": {"en": "closed test", "es": "prueba cerrada"},
    "retrospective": {"en": "retrospective", "es": "retrospectivo"},
    "unverified": {"en": "unverified", "es": "sin verificar"},
    "unverified_spain": {"en": "Spain: unverified", "es": "España: sin verificar"},
    "class_ok": {"en": "demonstrated or success (Holm)", "es": "demostrado o éxito (Holm)"},
    "class_partial": {"en": "partial success", "es": "éxito parcial"},
    "class_bad": {"en": "no skill, or no demonstrated benefit", "es": "sin habilidad, o sin beneficio demostrado"},
    "class_retro": {"en": "retrospective", "es": "retrospectivo"},
    "class_neutral": {"en": "prospective window: no results yet, or unverified", "es": "ventana prospectiva sin resultados aún, o sin verificar"},
}
CLASSES = ("ok", "partial", "bad", "retro", "neutral", "unverified")
# Constants of a definition, written as words in the legend
CONSTS = {"zero": "0", "one": "1", "auc_chance": "0.5", "e6": "E-6"}  # «e6» is the name of an amendment, not a figure

HAZARDS = ("wind", "fog", "ice", "turb", "con", "now")
NAME = {"wind": ("Runway wind", "Viento cruzado"), "fog": ("Fog / low-visibility procedures", "Niebla / procedimientos de baja visibilidad"),
        "ice": ("Icing", "Engelamiento"), "turb": ("Turbulence", "Turbulencia"),
        "con": ("Persistent contrails", "Estelas persistentes"), "now": ("Nowcast 0-6 h", "Nowcast 0-6 h")}


def pair(en: str, es: str) -> dict:
    return {"en": en, "es": es}


# ----------------------------------------------------------------------------------------------- figures and markers
class Facts:
    def __init__(self, d: dict) -> None:
        self.d = d
        self.arch = json.loads(ARCH.read_text())
        self.fig = {k: v["value"] for k, v in self.arch["figures"].items()}
        self.derived: dict[str, tuple] = {}  # key -> (value, [refs])
        f = self.fig
        self._derive("now.fog.b.airport_columns", f["nowcast.fog.b.coefficients"] - f["nowcast.fog.model_variables"]
                     - f["nowcast.fog.b.absence_indicators"],
                     ["nowcast.fog.b.coefficients", "nowcast.fog.model_variables", "nowcast.fog.b.absence_indicators"])
        self._derive("now.c.airport_columns", f["nowcast.fog.c.inputs"] - f["nowcast.fog.model_variables"],
                     ["nowcast.fog.c.inputs", "nowcast.fog.model_variables"])
        self._derive("now.fog.d.absence_step", f["nowcast.fog.d.step_inputs"] - f["nowcast.fog.d.step_variables"],
                     ["nowcast.fog.d.step_inputs", "nowcast.fog.d.step_variables"])
        self._derive("n6.layer_inputs_embedding", f["n6.first_layer_inputs"] - f["n6.numeric_inputs"],
                     ["n6.first_layer_inputs", "n6.numeric_inputs"])
        self._derive("n7.members", len(f["n7.members"]), ["n7.members"])
        pr = {(x["hazard"], x["kind"]): x for x in R._p7_principal(d)}
        k, n = pr[("wind", "improvement")]["k_of_n"].split(" de ")
        self.derived["wind.reportable_k"] = (int(k), ["results/phase7/test/summary.json :: reportable.wind"])
        self.derived["wind.reportable_n"] = (int(n), ["results/phase7/test/summary.json :: reportable.wind"])
        sv = json.loads((REPO / "results/phase7/panel/served.json").read_text())["cells"]
        ph = json.loads((REPO / "awr/panel/data/posthoc.json").read_text())["cells"]
        seals = json.loads((REPO / "results/phase7/panel/seals.json").read_text())["cells"]
        self.served = {(c["risk"], c["scope"]): c["served"]["arm"] for c in sv}
        self.default = {tuple(c["cell"].split("|")[::-1]): c["default_arm"] for c in ph}
        reason = {tuple(c["cell"].split("|")[::-1]): c["reason"] for c in ph}
        fog_diff = {s for (h, s), a in self.default.items() if h == "fog" and a != self.served[("fog", s)]}  # panel and sealed rule apart
        self.sets = {
            "wind_v5_panel": sorted(s for (h, s), a in self.default.items() if h == "wind" and a == "B"),
            "wind_v5_rule": sorted(s for (h, s), a in self.served.items() if h == "wind" and a == "B" and s not in ("LEMD", "LEMG")),
            "wind_a0_rule": sorted(s for (h, s), a in self.served.items() if h == "wind" and a == "A0"),
            "wind_a0_panel": sorted(s for (h, s), a in self.default.items() if h == "wind" and a == "A0"),
            "wind_a0_worse": sorted(c["cell"].split("|")[0] for c in seals
                                    if c["cell"].endswith("|wind") and c["field1"] == "peor que la climatología"
                                    and self.served.get(("wind", c["cell"].split("|")[0])) == "A0"),
            "fog_follow_a0": sorted(s for (h, s), a in self.default.items() if h == "fog" and a == "A0" and s not in fog_diff),
            "fog_follow_b": sorted(s for (h, s), a in self.default.items() if h == "fog" and a == "B" and s not in fog_diff),
            "fog_diff": sorted(fog_diff),
            "fog_e6": sorted(s for s in fog_diff if reason[("fog", s)] == "E-6"),
            "fog_left": sorted(s for s in fog_diff if reason[("fog", s)] != "E-6"),
            "fog_a0_rule": sorted(s for (h, s), a in self.served.items() if h == "fog" and a == "A0"),
            "fog_b_rule": sorted(s for (h, s), a in self.served.items() if h == "fog" and a == "B"),
        }
        for k2, v in self.sets.items():
            self._derive(f"count.{k2}", len(v), [f"served.json/posthoc.json :: {k2}"])
        # the panel opens on the model the sealed rule serves in the wind of the 10 airports (LEMD, LEMG: phase 2)
        self.fog_agrees = not fog_diff
        self.wind_agrees = (self.sets["wind_v5_panel"] == self.sets["wind_v5_rule"]
                            and self.sets["wind_a0_panel"] == self.sets["wind_a0_rule"])
        self._derive("count.wind_airports", len(self.sets["wind_v5_rule"]) + len(self.sets["wind_a0_rule"]),
                     ["served.json :: wind"])
        bl = f["phase2.best_level"]
        self.l1c = sorted(f"{s} {t}" for s, tt in bl.items() for t, lv in tt.items() if lv == "L1c")
        self.l2 = sorted(f"{s} {t}" for s, tt in bl.items() for t, lv in tt.items() if lv == "L2")
        self.lemd_l2 = sorted(t for t, lv in bl["LEMD"].items() if lv == "L2")
        self.heads = sorted({t for tt in bl.values() for t in tt})

    def _derive(self, key, value, refs) -> None:
        self.derived[key] = (value, refs)

    def value(self, key: str, lang: str, spec: str = ""):
        if key.startswith("="):
            return CONSTS[key[1:]].replace(".", ",") if lang == "es" else CONSTS[key[1:]], []
        if key in self.derived:
            v, refs = self.derived[key]
            return self._fmt(v, lang, spec), (refs if all(r in self.fig for r in refs) else [])
        if key in self.fig:
            return self._fmt(self.fig[key], lang, spec), [key]
        if key.startswith("set."):
            return ", ".join(self.sets[key[4:]]), []
        if key.startswith("lst."):
            return ", ".join(getattr(self, key[4:])), []
        if key.startswith("win."):
            _, hz, k = key.split(".")
            return self.arch["windows"][hz][k], []
        raise KeyError(key)

    @staticmethod
    def _fmt(v, lang: str, spec: str) -> str:
        if isinstance(v, list):
            sep = " × " if spec == "x" else " · "
            return sep.join(Facts._fmt(x, lang, "") for x in v)
        if isinstance(v, bool):
            return str(v)
        if isinstance(v, int):
            return R.nf(v, lang) if v >= 10000 else str(v)
        if isinstance(v, float):
            s = format(v, spec if spec and spec != "x" else ".6g")
            return R.decimal_text(s, lang)
        return str(v)


MARK = re.compile(r"\{([=\w.]+)(?::([.\w]+))?\}")


def fill(text: str, facts: Facts, lang: str) -> tuple[str, list[str]]:
    refs: list[str] = []

    def sub(m):
        v, r = facts.value(m.group(1), lang, m.group(2) or "")
        refs.extend(r)
        return v

    return MARK.sub(sub, text), sorted(set(refs))


# ----------------------------------------------------------------------------------------------- verdicts
def classes_of(fr_rows: dict, d: dict) -> dict:
    """Class of each README row, from the same results that write its verdict cell."""
    pr = {(x["hazard"], x["kind"]): x for x in R._p7_principal(d)}
    reading = lambda r: "ok" if r == "demostrado" else ("neutral" if r == "n/r" else "bad")  # noqa: E731
    word = lambda v: "ok" if str(v).startswith("success") else ("partial" if str(v).startswith("partial") else "bad")  # noqa: E731
    s4, s5, s6 = d["p4"]["summary"], d["p5"]["summary"], d["p6"]["summary"]
    ia = R._iagos_row(d, "primary: all years", "L1")
    iap = R._iagos_pair(d, "primary: all years", "L1", "C")
    return {"wind10": reading(pr[("wind", "improvement")]["reading"]), "fog9": reading(pr[("fog", "improvement")]["reading"]),
            "fog": word(d["p3"]["summary"]["verdict"]), "ice": word(s4["verdict"]), "cat": word(s5["verdict"]),
            "ct1": word(s6["verdict"]), "ct2": "ok" if (iap["d_hi"] < 0 and ia["bss"] >= 0.05) else "bad",
            "p8_wind": "ok", "p8_fog": "ok", "wind_clim": "retro", "wind_raw": "retro"}


# Subject of each verdict badge (level 1): a short noun phrase in front of the verdict, so that a badge reads alone («Madrid (phase 3): success»).
# Rule: the subject is a closed vocabulary key -> (EN, ES) template, and every word of it that names something must be found in the README row it
# describes (``needs``: column, EN substring, ES substring, compared in lower case); ``{n}`` is the number in the first column of that row and
# ``{ref}`` the reference of its second column («A0», or the word of the climatology).  The generator refuses a subject whose anchors are not in the
# README row, and ``tests/test_how_it_works.py`` checks the same against the README text on disk.  The phase of «Madrid (phase 3)» is the phase of the
# result the row is read from (``classes_of`` reads it from ``d["p3"]``).
SUBJECTS = {
    "wind10": ("{n} airports vs {ref}", "{n} aeropuertos vs {ref}", [(1, "a0", "a0")]),
    "wind_clim": ("Madrid–Málaga vs {ref}", "Madrid–Málaga vs {ref}", [(0, "madrid", "madrid"), (0, "málaga", "málaga"), (1, "climatology", "climatología")]),
    "fog": ("Madrid (phase 3)", "Madrid (fase 3)", [(0, "madrid", "madrid")]),
    "fog_malaga": ("Málaga", "Málaga", []),
    "fog9": ("{n} airports vs {ref}", "{n} aeropuertos vs {ref}", [(1, "a0", "a0")]),
    "ice": ("US", "EE. UU.", [(4, "us pilot", "ee. uu.")]),
    "cat": ("US", "EE. UU.", [(4, "us pilot", "ee. uu.")]),
    "ct1": ("Madrid soundings", "Sondeos de Madrid", [(0, "madrid soundings", "sondeos de madrid")]),
    "ct2": ("IAGOS", "IAGOS", [(0, "iagos", "iagos")]),
    "p8_wind": ("Wind", "Viento", [(0, "wind", "viento")]),
    "p8_fog": ("Fog", "Niebla", [(0, "fog", "niebla")]),
    "satellite": ("Satellite", "Satélite", []),
    "spain": ("Spain", "España", []),
}
# Gender of the noun the Spanish verdict word agrees with («la mejora» over A0 -> demostrada; «el resultado» of the nowcast -> demostrado).  The README
# writes each row in the form that agrees with it; ``agree`` makes that explicit and the test refuses a badge that does not agree.
GENDER = {"wind10": "f", "fog9": "f", "p8_wind": "m", "p8_fog": "m"}
SHORT = {"satellite": ("no demonstrated benefit", "sin beneficio demostrado")}


def agree(text: str, gender: str | None) -> str:
    """Spanish «demostrad[oa]» in the form of the declared gender (identity for any other text)."""
    if gender is None:
        return text
    return re.sub(r"demostrad[oa]\b", "demostrada" if gender == "f" else "demostrado", text)


def wind_sentence(d: dict, lang: str) -> str:
    """The wind result in one line, with its scope; the figures come from results/ with the functions of the README."""
    fv = R.figure_values(d)["wind_vs_raw"]["values"]
    md, mg = (round(fv[k][0]) for k in ("LEMD", "LEMG"))
    years = d["p2"]["summary"]["configs_run"][d["p2"]["post"]["primary_config"]]
    yrs, ty = f"{years[0]}-{years[-1]}", R._test_years(d)
    n_w = sum(1 for c in d["p7"]["contrasts"]["contrast_id"] if c.startswith("seal.wind.") and c.endswith(".B-A0"))
    k = d["p7"]["summary"]["reportable"]["wind"].split(" de ")[0]
    wi = next(x for x in R._p7_principal(d) if x["hazard"] == "wind" and x["kind"] == "improvement")
    assert wi["k_of_n"].split()[0] == k, (wi["k_of_n"], k)
    n1, n2 = (AIRPORT_NAMES[a] for a in R.A0_DOMINANT)
    assert R._wind_gain_split(d)["share"] > 50, "the gain is concentrated in the two airports"
    if lang == "es":
        return (f"🌬️ **Viento en pista.** Madrid-Barajas: un Brier score un {md} % menor que el conjunto ECMWF + NOAA en bruto, y Málaga un {mg} % menor "
                f"(retrospectivo: test walk-forward {yrs}, sin reserva sellada). Los otros {n_w} aeropuertos: de media mejora al modelo anterior "
                f"(promedio sobre los {k} reportables), y la mayor parte de la ganancia viene de {n1} y {n2} (test cerrado {ty}).")
    return (f"🌬️ **Runway wind.** Madrid-Barajas: {md} % lower Brier score than the raw ECMWF + NOAA ensemble, and Málaga {mg} % (retrospective: "
            f"walk-forward test {yrs}, no sealed holdout). The other {n_w} airports: on average it improves on the previous model (averaged over the "
            f"{k} reportable airports), with most of the gain coming from {n1} and {n2} (closed test {ty}).")


def verdicts(d: dict, lang: str) -> dict:
    """{hazard: {"badges": [...], "line": str, "detail": [...]}}: every text is a README string or a glossary entry."""
    fr = R.front_rows(d, lang)
    rows = dict(fr["rows"])
    cls = classes_of(fr, d)
    g = lambda k: GLOSSARY[k][lang]  # noqa: E731
    retro = g("retrospective")
    assert retro in rows["wind_clim"][3].lower(), "the README says «retrospective» in the wind row"
    malaga = rows["fog"][4].split("; ")[-1]
    assert "Málaga" in malaga, malaga
    # the README's own words about the satellite («What did not work»), without the bold marks
    satellite = next(x for x in R.overview_misses(d, lang).splitlines() if "atellite" in x or "satélite" in x).removeprefix("- ").replace("**", "")

    def subject(key, rid):
        en, es, needs = SUBJECTS[key]
        row = rows[rid] if rid else None
        for col, a_en, a_es in needs:  # the README row must hold what the subject names
            assert (a_en if lang == "en" else a_es) in row[col].lower(), (key, col, row[col])
        n = re.search(r"\d+", row[0]).group(0) if row and "{n}" in en else ""
        ref = ("A0" if re.search(r"\bA0\b", row[1]) else row[1].split(" (")[0]) if row and "{ref}" in en else ""
        return (en if lang == "en" else es).format(n=n, ref=ref)

    def badge(cls_, text, source, subj=None, full=None):
        assert cls_ in CLASSES
        b = {"class": cls_, "text": text, "source": source}
        if subj is not None:
            b["subject"] = subj
        if full is not None:
            b["full"] = full
        return b

    def front(rid, col=3, cls_=None, key=None):
        key = key or rid
        txt = rows[rid][col]
        if lang == "es":
            txt = agree(txt, GENDER.get(key))
        return badge(cls_ or cls[rid], txt, f"front:{rid}:{col}", subject(key, rid))

    def detail(rid):
        c = [x.replace("¹", "") for x in rows[rid]]  # the footnote mark is the README's; its note is not in the tab
        return {"row": rid, "what": c[0], "against": c[1], "result": c[2], "verdict": c[3], "scope": c[4]}

    def line(rid):
        a, s = rows[rid][1], rows[rid][4]
        return f"{a} · {s}" if len(s) <= 72 else a

    i = 0 if lang == "en" else 1
    pro = badge("neutral", g("prospective_none"), "glossary:prospective_none")
    unv = badge("unverified", g("unverified"), "glossary:unverified", SUBJECTS["spain"][i])
    assert f"{unv['subject']}: {unv['text']}" == g("unverified_spain")
    sat_badge = badge("bad", SHORT["satellite"][i], "plain:nowcast", SUBJECTS["satellite"][i], full=satellite)
    mal_text = re.sub(r"\s+(at|en)\s+Málaga$", "", malaga)
    assert mal_text != malaga
    mal_badge = badge("bad", mal_text, "front:fog:4", SUBJECTS["fog_malaga"][i])
    assert mal_badge["subject"] in malaga
    out = {
        "wind": {"badges": [front("wind10"), badge("retro", retro, "front:wind_clim:3", subject("wind_clim", "wind_clim")), pro], "line": line("wind10"),
                 "detail": [detail("wind10"), detail("wind_clim"), detail("wind_raw"), detail("wind12"),
                            {"row": "plain", "text": wind_sentence(d, lang)}]},
        "fog": {"badges": [front("fog"), mal_badge, front("fog9"), pro], "line": line("fog"),
                "detail": [detail("fog"), detail("fog9")]},
        "ice": {"badges": [front("ice"), unv], "line": line("ice"),
                "detail": [detail("ice"), {"row": "spain", "text": g("unverified_spain")}]},
        "turb": {"badges": [front("cat"), unv], "line": line("cat"),
                 "detail": [detail("cat"), {"row": "spain", "text": g("unverified_spain")}]},
        "con": {"badges": [front("ct1"), front("ct2")], "line": line("ct1"), "detail": [detail("ct1"), detail("ct2")]},
        "now": {"badges": [front("p8_wind"), front("p8_fog"), sat_badge, pro],
                "line": rows["p8_wind"][1], "detail": [detail("p8_wind"), detail("p8_fog"), {"row": "plain", "text": satellite}]},
    }
    return out


# ----------------------------------------------------------------------------------------------- prose
# (en, es) pairs. Numbers only as {markers}; the test refuses any digit typed in these texts.
HOWTO = {
    "symbols": [
        ("solid_arrow", pair("solid arrow: the data feeds the model", "flecha continua: el dato alimenta el modelo")),
        ("dashed_arrow", pair("dashed arrow: the data verifies (it is compared with the output)",
                              "flecha discontinua: el dato verifica (se compara con la salida)")),
        ("dashed_box", pair("box with a dashed border: output that is not verified as it is shown",
                            "caja con borde discontinuo: salida no verificada tal cual se muestra")),
        ("colours", pair("blue: input variables · grey: model computation · the colour bar on the side only identifies the hazard",
                         "azul: variables de entrada · gris: cálculo del modelo · la barra de color lateral solo identifica el peligro")),
        ("clickable", pair("▸ can be clicked", "▸ se puede pulsar")),
    ],
    "verdict_legend": [
        ("ok", pair("demonstrated or success: beats the reference with a confidence interval",
                    "demostrado o éxito: supera a la referencia con intervalo de confianza")),
        ("partial", pair("partial success: beats the reference but not the required margin",
                         "éxito parcial: supera a la referencia pero no el margen exigido")),
        ("bad", pair("no skill, or no demonstrated benefit", "sin habilidad, o sin beneficio demostrado")),
        ("unverified", pair("unverified: nothing has been checked against observations there", "sin verificar: no se ha comprobado con observaciones")),
        ("retro", pair("retrospective: historical data, models fixed before each test was opened; not blind",
                       "retrospectivo: datos históricos, con los modelos fijados antes de abrir cada test; no es ciego")),
        ("neutral", pair("prospective window: no results yet", "ventana prospectiva: sin resultados aún")),
    ],
    "terms": [
        ("closed_test", pair("closed test: sealed and opened once; only the prospective window is blind",
                             "prueba cerrada: sellada y abierta una vez; solo la ventana prospectiva es ciega")),
        ("reportable", pair("reportable: with enough events to be evaluated", "reportable: con eventos suficientes para evaluarse")),
        ("scores", pair("BSS: {=zero} = no better than the reference, {=one} = perfect. AUC: {=auc_chance} = chance.",
                        "BSS: {=zero} = no mejora a la referencia, {=one} = perfecto. AUC: {=auc_chance} = azar.")),
    ],
    "columns": pair("DATA: sources that enter · VARIABLES: real number and groups · MODEL: real architecture · OUTPUT: only its shape, no values · "
                    "VERIFIED WITH: the observations it is compared with · VERDICT: result, with reference, period and level of evidence.",
                    "DATOS: fuentes que entran · VARIABLES: número real y grupos · MODELO: arquitectura real · SALIDA: solo su forma, sin valores · "
                    "CON QUÉ SE VERIFICA: las observaciones con que se compara · VEREDICTO: resultado, con referencia, periodo y nivel de evidencia."),
    "levels": pair("Overview: the whole system · Path: step-by-step route of one hazard · Model: inside a model. The breadcrumbs go back.",
                   "Visión general: todo el sistema · Recorrido: paso a paso de un peligro · Modelo: interior de un modelo. Las migas de pan permiten volver."),
    "fixed": pair("Diagram of the data flow. It does not explain why the model gives each probability.",
                  "Esquema del flujo de datos. No explica por qué el modelo da cada probabilidad."),
    "fixed_extra": pair("The model drawings show the real architecture (steps, layers, trees, inputs), not its reasoning.",
                        "Los dibujos de modelos muestran su arquitectura real (pasos, capas, árboles, entradas), no su razonamiento."),
    "title": pair("How the system works", "Cómo funciona el sistema"),
}

# ---- level 1 ---------------------------------------------------------------------------------------------------
ROWS = {
    "wind": {
        "data": [pair("IFS ENS ensemble", "Conjunto IFS ENS"), pair("GEFS ensemble", "Conjunto GEFS"),
                 pair("AIP Spain (runways and limits)", "AIP España (pistas y límites)"),
                 pair("METAR: last report (V5 only)", "METAR: último informe (solo V5)")],
        "vars": [("{v5.inputs}", pair("V5, the other {v5.airports} airports: member fractions, runway, wind sector, last METAR, airport",
                                      "V5, los otros {v5.airports} aeropuertos: fracciones de miembros, pista, sector de viento, último METAR, aeropuerto")),
                 ("{phase2.L2.first_layer_inputs}", pair("Phase 2, LEMD and LEMG: {phase2.L2.columns} ensemble statistics and calendar columns + {phase2.L2.embedding_dim} of the airport embedding",
                                                         "Fase 2, LEMD y LEMG: {phase2.L2.columns} columnas de estadísticos del conjunto y calendario + {phase2.L2.embedding_dim} del embedding de aeropuerto"))],
        "models": [("wind/l2", "mlp", pair("Phase 2: L2 MLP", "Fase 2: L2 MLP"),
                    pair("LEMG all heads; LEMD heads {lst.lemd_l2}", "LEMG, todas las cabezas; LEMD, cabezas {lst.lemd_l2}")),
                   ("wind/l1c", "mlp", pair("Phase 2: L1c linear", "Fase 2: L1c lineal"),
                    pair("only the head {lst.l1c}", "solo la cabeza {lst.l1c}")),
                   ("wind/v5", "boost", pair("V5 boosting", "V5 boosting"),
                    pair("{v5.trees} trees, depth {v5.depth}", "{v5.trees} árboles, profundidad {v5.depth}")),
                   ("wind/a0", "proc", pair("A0 procedure", "A0 procedimiento"), pair("no learned model", "sin modelo aprendido"))],
        "output": ("grid", pair("hourly probability", "probabilidad horaria"), pair("one probability per hour over the whole forecast horizon", "una probabilidad por hora en todo el horizonte de pronóstico")),
        "verify": [pair("METAR", "METAR")],
        "caution": pair(
            "The panel opens on the model that the sealed rule serves at each airport: V5 at {set.wind_v5_panel}, A0 at {set.wind_a0_panel}; LEMD and LEMG belong to phase 2. "
            "The other model (V5 or A0) is one click away and labelled. In wind there is no discrepancy between what the panel shows and the sealed rule at those {count.wind_airports} airports. "
            "At {set.wind_a0_worse} the A0 served carries the seal «worse than climatology» in the panel.",
            "El panel abre en el modelo que sirve la regla sellada en cada aeropuerto: V5 en {set.wind_v5_panel}, A0 en {set.wind_a0_panel}; LEMD y LEMG son de la fase 2. "
            "El otro modelo (V5 o A0) está a un clic y rotulado. En viento no hay discrepancia entre lo que muestra el panel y la regla sellada en esos {count.wind_airports} aeropuertos. "
            "En {set.wind_a0_worse} el A0 servido lleva en el panel el sello «peor que la climatología»."),
        # only if the panel and the rule ever disagree again in wind
        "caution_discrepant": pair(
            "The panel default and the frozen rule are drawn apart. What the panel shows by default: phase-2 model at LEMD and LEMG, V5 at the other {count.wind_v5_panel} airports. "
            "The frozen serving rule of the seals: V5 only at {set.wind_v5_rule}, A0 at the other {count.wind_a0_rule}.",
            "Se dibujan aparte el valor por defecto del panel y la regla congelada. Lo que el panel muestra por defecto: modelo de la fase 2 en LEMD y LEMG, V5 en los otros {count.wind_v5_panel} aeropuertos. "
            "La regla congelada de los sellos: V5 solo en {set.wind_v5_rule}, A0 en los otros {count.wind_a0_rule}."),
    },
    "fog": {
        "data": [pair("IFS ENS ensemble", "Conjunto IFS ENS"), pair("GEFS ensemble", "Conjunto GEFS"),
                 pair("METAR of the morning (rain of the previous day)", "METAR de la mañana (lluvia del día anterior)"), pair("Airport type (AIP)", "Tipo de aeropuerto (AIP)")],
        "vars": [("{n5.inputs}", pair("N5: calendar, humidity and dew point IFS/GEFS, wind, rain of the previous day, deviations by airport and type",
                                      "N5: calendario, humedad y rocío IFS/GEFS, viento, lluvia del día anterior, desviaciones por aeropuerto y tipo")),
                 ("{n6.first_layer_inputs}", pair("N6: {n6.numeric_inputs} numeric (those of N5 plus type indicators) + {n6.layer_inputs_embedding} of the airport embedding",
                                                  "N6: {n6.numeric_inputs} numéricas (las de N5 más indicadores de tipo) + {n6.layer_inputs_embedding} del embedding de aeropuerto"))],
        "models": [("fog/n5", "stages", pair("N5 boosting", "N5 boosting"), pair("{n5.stages} stages: {n5.trees.v1500} · {n5.trees.v800} · {n5.trees.v550} trees", "{n5.stages} etapas: {n5.trees.v1500} · {n5.trees.v800} · {n5.trees.v550} árboles")),
                   ("fog/n6", "mlp", pair("N6 MLP network", "N6 red MLP"), pair("{n6.first_layer_inputs} → {n6.hidden} ReLU → {n6.outputs} · {n6.seeds} seeds", "{n6.first_layer_inputs} → {n6.hidden} ReLU → {n6.outputs} · {n6.seeds} semillas"))],
        "comb": ("fog/n7", pair("N7 mean", "N7 media"), pair("V800 only", "solo V800")),
        "output": ("one", pair("one value per night", "un valor por noche"), pair("V800 of the next night", "V800 de la noche siguiente")),
        "verify": [pair("METAR", "METAR")],
        "caution": pair(
            "The panel opens on the model that the sealed rule serves in fog: A0 at {set.fog_follow_a0}, N7 (B) at {set.fog_follow_b}; the other model is one click away and labelled. "
            "At {set.fog_diff} it opens on N7 although the rule serves A0: at {set.fog_e6} because of {=e6} (a rule fixed before it was computed, met only there), "
            "and at {set.fog_left} because it was left as it was (its A0 evidence is the phase-3 low-visibility-procedures event, while the panel shows V800). "
            "The Madrid verdict in the table above (declared and delivered BSS, phase 3) belongs to another model than the N7 that the panel shows at {set.fog_diff}: do not read that BSS as N7's.",
            "El panel abre en el modelo que sirve la regla sellada en niebla: A0 en {set.fog_follow_a0}, N7 (B) en {set.fog_follow_b}; el otro modelo está a un clic y rotulado. "
            "En {set.fog_diff} el panel abre en N7 aunque la regla sirve A0: en {set.fog_e6} por {=e6} (una regla fijada antes de calcularse, cumplida solo allí), "
            "y en {set.fog_left} porque se dejó como estaba (su evidencia de A0 es el evento de procedimientos de baja visibilidad de la fase 3, mientras que el panel muestra V800). "
            "El veredicto de Madrid de la tabla (BSS declarado y entregado, fase 3) es de otro modelo que el N7 que muestra el panel en {set.fog_diff}: no se debe leer ese BSS como el de N7."),
        # only if the panel and the rule agree in every fog cell
        "caution_agrees": pair(
            "The panel opens on the model that the sealed rule serves in fog: A0 at {set.fog_follow_a0}, N7 (B) at {set.fog_follow_b}; the other model is one click away and labelled. "
            "There is no discrepancy between what the panel shows and the sealed rule.",
            "El panel abre en el modelo que sirve la regla sellada en niebla: A0 en {set.fog_follow_a0}, N7 (B) en {set.fog_follow_b}; el otro modelo está a un clic y rotulado. "
            "No hay discrepancia entre lo que muestra el panel y la regla sellada."),
    },
    "ice": {
        "data": [pair("GEFS ensemble: T, humidity, ICIP, ICSEV", "Conjunto GEFS: T, humedad, ICIP, ICSEV"),
                 pair("Previous PIREPs (climatology C only)", "PIREP previos (solo la climatología C)")],
        "vars": [("{ice.inputs}", pair("ensemble FIP potential, member fraction in the SP window, native ICIP, climatology, pressure and lead",
                                       "potencial FIP del conjunto, fracción de miembros en la ventana SP, ICIP nativo, climatología, presión y plazo"))],
        "models": [("ice/l2", "boost", pair("L2 boosting", "L2 boosting"), pair("{ice.trees} trees, depth {ice.depth}", "{ice.trees} árboles, profundidad {ice.depth}")),
                   (None, "rule", pair("Panel rule", "Regla del panel"), pair("member fraction with FIP potential above the threshold (not the model)", "fracción de miembros con potencial FIP sobre el umbral (no es el modelo)"))],
        "output": ("levels", pair("flight levels", "niveles de vuelo"), pair("model probability: only to verify; the panel shows the member fraction", "probabilidad del modelo: solo para verificar; el panel muestra la fracción de miembros")),
        "verify": [pair("US PIREPs", "PIREP de EE. UU."), pair("IAGOS: humidity proxy only", "IAGOS: solo proxy de humedad")],
        "caution": pair("Verified only with US PIREPs; unverified over Spain. The panel shows a member fraction, not the model probability.",
                        "Verificado solo con PIREP de EE. UU.; sin verificar en España. El panel muestra una fracción de miembros, no la probabilidad del modelo."),
    },
    "turb": {
        "data": [pair("GEFS ensemble: wind, T, geopotential height", "Conjunto GEFS: viento, T, altura geopotencial"),
                 pair("Previous PIREPs (climatology C only)", "PIREP previos (solo la climatología C)")],
        "vars": [("{turb.inputs}", pair("mean and spread of ln G, member fraction above the G threshold, climatology, pressure and lead",
                                        "media y dispersión de ln G, fracción de miembros sobre el umbral de G, climatología, presión y plazo"))],
        "models": [("turb/l1", "logit", pair("L1 ridge logistic", "L1 logística ridge"), pair("{turb.inputs} inputs", "{turb.inputs} entradas")),
                   (None, "rule", pair("Panel rule", "Regla del panel"), pair("member fraction with G above the threshold (not the model)", "fracción de miembros con G sobre el umbral (no es el modelo)"))],
        "output": ("levels", pair("flight levels", "niveles de vuelo"), pair("model probability: only to verify; the panel shows the member fraction", "probabilidad del modelo: solo para verificar; el panel muestra la fracción de miembros")),
        "verify": [pair("US PIREPs", "PIREP de EE. UU.")],
        "caution": pair("Verified only with US PIREPs; unverified over Spain. The panel shows a member fraction, not the model probability.",
                        "Verificado solo con PIREP de EE. UU.; sin verificar en España. El panel muestra una fracción de miembros, no la probabilidad del modelo."),
    },
    "con": {
        "data": [pair("GEFS ensemble: T and humidity (RHi) at several levels", "Conjunto GEFS: T y humedad (RHi) en varios niveles")],
        "vars": [("{con.inputs}", pair("RHi quantiles and spread, member fraction above the RHi threshold, T, level, season, lead, neighbouring levels",
                                       "cuantiles y dispersión de RHi, fracción de miembros sobre el umbral de RHi, T, nivel, estación, plazo, niveles vecinos"))],
        "models": [("con/l1", "logit", pair("L1 ridge logistic", "L1 logística ridge"), pair("{con.inputs} inputs · Madrid only", "{con.inputs} entradas · solo Madrid"))],
        "output": ("grid32", pair("levels × leads", "niveles × plazos"), pair("«favourable conditions», not contrails", "«condiciones favorables», no estelas")),
        "verify": [pair("Madrid soundings", "Radiosondeos de Madrid"), pair("IAGOS (airliners)", "IAGOS (aviones)"),
                   pair("OpenSky: traffic exposure only, not truth", "OpenSky: solo exposición del tráfico, no es verdad")],
        "caution": pair("The output is «favourable conditions» (air supersaturated with respect to ice), not observed contrails. OpenSky only measures exposed traffic.",
                        "La salida son «condiciones favorables» (aire sobresaturado respecto al hielo), no estelas observadas. OpenSky solo mide el tráfico expuesto."),
    },
    "now": {
        "data": [pair("METAR: recent reports of the airports", "METAR: informes recientes de los aeropuertos"),
                 pair("MSG L2 satellite: cloud mask and height", "Satélite MSG L2: máscara y altura de nubes"),
                 pair("Daily A0 model of phase 7", "Modelo diario A0 de la fase 7")],
        "vars": [("{nowcast.features.total}", pair("{nowcast.features.metar} METAR · {nowcast.features.daily} of the daily A0 model · {nowcast.features.satellite} satellite · {nowcast.features.calendar} calendar and sun · {nowcast.features.static} elevation",
                                                   "{nowcast.features.metar} METAR · {nowcast.features.daily} del modelo diario A0 · {nowcast.features.satellite} de satélite · {nowcast.features.calendar} de calendario y sol · {nowcast.features.static} de altitud"))],
        "models": [("now/b", "logit", pair("b logistic", "b logística"), pair("fog: one third of the mean", "niebla: un tercio de la media")),
                   ("now/c", "boost", pair("c boosting", "c boosting"), pair("wind: the served model · fog: one third", "viento: el modelo servido · niebla: un tercio")),
                   ("now/d", "gru", pair("d GRU network", "d red GRU"), pair("fog: one third of the mean", "niebla: un tercio de la media"))],
        "comb": ("now/e", pair("e mean", "e media"), pair("fog", "niebla")),
        "output": ("leadsgrid", pair("leads", "plazos"), pair("{nowcast.leads} hourly leads, for wind and fog", "{nowcast.leads} plazos horarios, para viento y niebla")),
        "verify": [pair("METAR", "METAR")],
        "caution": pair("The daily variables are from the phase-7 A0 model, not from B (B is only a rival). Wind serves model c only; fog serves the mean of b, c and d.",
                        "Las variables diarias son del modelo A0 de la fase 7, no del B (B solo es un rival). El viento sirve solo el modelo c; la niebla sirve la media de b, c y d."),
    },
}


def S(step_en, step_es):  # noqa: D401
    return pair(step_en, step_es)


# ---- level 2: each step = (name, text, chips, go) ----------------------------------------------------------------
def st(name, text, chips=(), go=()):
    return {"name": name, "text": text, "chips": list(chips), "go": list(go)}


FLOWS = {
    "wind": {
        "intro": pair("Every day, per airport and lead. The first steps are common; then the path splits.",
                      "Cada día, por aeropuerto y plazo. Los primeros pasos son comunes; después el recorrido se bifurca."),
        "steps": [
            st(pair("Download of the ensembles", "Descarga de los ensembles"),
               pair("IFS ENS and GEFS, the midnight UTC run, nearest grid point.",
                    "IFS ENS y GEFS, pasada de medianoche UTC, punto de rejilla más cercano.")),
            st(pair("Wind per member", "Viento por miembro"),
               pair("Each member turns u and v into knots and direction; the gust is the larger of gust and mean speed.",
                    "Cada miembro pasa u y v a nudos y dirección; la racha es el máximo entre racha y velocidad media.")),
            st(pair("Runway components and event", "Componentes de pista y evento"),
               pair("With gust and direction, crosswind and tailwind are computed per runway end; each airport has its own AIP criterion.",
                    "Con racha y dirección se calcula viento cruzado y de cola por cabecera; cada aeropuerto tiene su criterio del AIP.")),
            st(pair("Raw pool probability", "Probabilidad cruda del pool"),
               pair("Fraction of the pooled IFS and GEFS members, with equal weight, that meet the event. It is the raw reference.",
                    "Fracción de los miembros de IFS y GEFS juntos, con el mismo peso, que cumplen el evento. Es la referencia cruda.")),
            {"lanes": [
                {"title": pair("A0 procedure", "Procedimiento A0"),
                 "sub": pair("served by the sealed rule at {set.wind_a0_rule}", "servido por la regla sellada en {set.wind_a0_rule}"),
                 "steps": [st(pair("Correction over the previous days", "Corrección de los días previos"),
                              pair("Factor: mean METAR over mean ensemble in the previous days, by airport and lead block; it multiplies each member's speed.",
                                   "Factor: media METAR entre media del conjunto en los días previos, por aeropuerto y bloque de plazo; multiplica la velocidad de cada miembro."),
                              ["{a0.window_days} days", "min. {a0.min_days} days", "clip {a0.clip_low}-{a0.clip_high}"], ["wind/a0"])]},
                {"title": pair("Phase 2: LEMD and LEMG", "Fase 2: LEMD y LEMG"),
                 "sub": pair("what the panel shows there", "lo que el panel muestra ahí"),
                 "steps": [st(pair("Supervised post-processing", "Postproceso supervisado"),
                              pair("Ensemble statistics and calendar feed a linear model (L1c, one head at LEMD) or an MLP (L2, all other heads); P(E3) is capped by the probability of a gust at or above the gust threshold.",
                                   "Estadísticos del conjunto y calendario alimentan un modelo lineal (L1c, una cabeza en LEMD) o una red MLP (L2, todas las demás); P(E3) se limita por la probabilidad de una racha igual o superior al umbral de racha."),
                              ["{phase2.L2.columns} + {phase2.L2.embedding_dim} inputs", "L2 {phase2.L2.hidden:x}"], ["wind/l2", "wind/l1c"])]},
                {"title": pair("Phase 7: the other airports", "Fase 7: los otros aeropuertos"),
                 "sub": pair("V5: served by the sealed rule at {set.wind_v5_rule}; the panel opens on it at {set.wind_v5_panel}",
                             "V5: servido por la regla sellada en {set.wind_v5_rule}; el panel abre en él en {set.wind_v5_panel}"),
                 "steps": [st(pair("Building the inputs", "Construcción de las entradas"),
                              pair("Uncorrected IFS and GEFS fractions, crosswind and tailwind statistics, wind sector, fog ensemble variables, last METAR and airport indicators.",
                                   "Fracciones IFS y GEFS sin corregir, estadísticos de cruzado y cola, sector del viento, variables del ensemble de niebla, último METAR e indicadores de aeropuerto."),
                              ["{v5.inputs} inputs"]),
                         st(pair("One global boosting", "Un único boosting global"),
                            pair("One HistGradientBoosting for all those airports and every lead, with monotonic constraints on some variables.",
                                 "Un HistGradientBoosting para todos esos aeropuertos y todos los plazos, con restricciones de monotonía en algunas variables."),
                            ["{v5.trees} trees", "depth {v5.depth}"], ["wind/v5"])]}]},
            st(pair("Output and verification", "Salida y verificación"),
               pair("Probability of the event per airport and lead; verified with METAR against climatology and persistence (Brier and BSS).",
                    "Probabilidad del evento por aeropuerto y plazo; se verifica con METAR frente a climatología y persistencia (Brier y BSS).")),
        ],
    },
    "fog": {
        "intro": pair("Every morning, per airport: the probability for the following night. The models run in parallel and are averaged.",
                      "Cada mañana, por aeropuerto: la probabilidad de la noche siguiente. Los modelos corren en paralelo y se promedian."),
        "steps": [
            st(pair("Download of the run and issue", "Descarga de la pasada y emisión"),
               pair("IFS ENS and GEFS, midnight UTC run, issued in the morning. Target: the following night from midnight to noon UTC.",
                    "IFS ENS y GEFS, pasada de medianoche UTC, emitida por la mañana. Objetivo: la noche siguiente de medianoche a mediodía UTC.")),
            st(pair("Statistics per member and per ensemble", "Estadísticos por miembro y por conjunto"),
               pair("Maximum humidity, minimum dew-point depression, share of members with high humidity and light wind, inversion, cloud and mean wind.",
                    "Humedad máxima, depresión de rocío mínima, cuota de miembros con humedad alta y viento flojo, inversión, nube y viento medio.")),
            st(pair("Building the input vector", "Construcción del vector de entrada"),
               pair("Calendar columns and deviations by airport and type, up to the inputs of each model.",
                    "Columnas de calendario y desviaciones por aeropuerto y tipo, hasta las entradas de cada modelo."),
               ["N5 {n5.inputs}", "N6 {n6.numeric_inputs} + {n6.layer_inputs_embedding}"]),
            {"lanes": [
                {"title": pair("N5", "N5"), "sub": pair("in parallel with N6", "en paralelo con N6"),
                 "steps": [st(pair("Nested boosting in stages", "Boosting anidado en etapas"),
                              pair("{n5.stages} HistGradientBoosting; the stages multiply (nested conditional probabilities).",
                                   "{n5.stages} HistGradientBoosting; las etapas se multiplican (probabilidades condicionales anidadas)."),
                              ["{n5.trees.v1500} · {n5.trees.v800} · {n5.trees.v550} trees", "depth {n5.depth}"], ["fog/n5"])]},
                {"title": pair("N6", "N6"), "sub": pair("in parallel with N5", "en paralelo con N5"),
                 "steps": [st(pair("MLP neural network", "Red neuronal MLP"),
                              pair("MLP with ReLU neurons, airport embedding and {n6.outputs} nested heads; the seeds are averaged.",
                                   "MLP con neuronas ReLU, embedding de aeropuerto y {n6.outputs} cabezas anidadas; las semillas se promedian."),
                              ["{n6.first_layer_inputs} → {n6.hidden} → {n6.outputs}", "{n6.seeds} seeds"], ["fog/n6"])]}]},
            st(pair("Equal mean (N7)", "Media igual (N7)"),
               pair("N7 is the equal-weight mean of the V800 probability of N5 and N6. It is model B of fog: the panel shows it by default only where the sealed rule serves it or the caution of the row says so; elsewhere it is one click away.",
                    "N7 es la media con igual peso de la probabilidad V800 de N5 y de N6. Es el modelo B de niebla: el panel lo muestra por defecto solo donde lo sirve la regla sellada o lo dice la cautela de la fila; en los demás está a un clic."),
               ["½ N5 + ½ N6"], ["fog/n7"]),
            st(pair("Output and verification", "Salida y verificación"),
               pair("Probability of the V800 low-visibility event in some METAR of the next night; compared with climatology and persistence by Brier and BSS.",
                    "Probabilidad del evento de baja visibilidad V800 en algún METAR de la noche siguiente; se compara con climatología y persistencia por Brier y BSS.")),
        ],
    },
    "ice": {
        "intro": pair("Verified with US pilot reports (PIREP). After the choice of model, the model and what the panel shows over Spain take different paths.",
                      "Verificado con reportes de piloto (PIREP) de EE. UU. Tras la elección del modelo, el modelo y lo que ve el panel en España van por caminos distintos."),
        "steps": [
            st(pair("GEFS download and extraction", "Descarga y extracción GEFS"),
               pair("TMP, RH, SPFH, ICIP and ICSEV of each member and lead; only cells near PIREPs and the routes are kept.",
                    "Se leen TMP, RH, SPFH, ICIP e ICSEV de cada miembro y plazo; solo se guardan celdas cercanas a PIREP y a las rutas.")),
            st(pair("Matching with the report and level", "Colocación con el reporte y nivel"),
               pair("Each PIREP goes to the nearest cell; each member's profile is interpolated in ln p to the pressure of the level.",
                    "Cada PIREP va a la celda más cercana; los perfiles de cada miembro se interpolan en ln p a la presión del nivel.")),
            st(pair("Humidity over water", "Humedad sobre agua"),
               pair("GEFS RH mixes water and ice; humidity over liquid water is recomputed from SPFH, T and p (Murphy and Koop).",
                    "El RH de GEFS mezcla agua y hielo; se recalcula la humedad sobre agua líquida desde SPFH, T y p (Murphy y Koop).")),
            st(pair("Indices per member", "Índices por miembro"),
               pair("FIP-type potential = function of T × function of humidity; Schultz-Politovich score; native ICIP and ICSEV.",
                    "Potencial tipo FIP = función de T × función de humedad; puntuación Schultz-Politovich; ICIP e ICSEV nativos.")),
            st(pair("Ensemble summaries", "Resúmenes del conjunto"),
               pair("Mean and spread of the FIP potential, member fractions in the SP classes, mean ICIP and fraction above the threshold.",
                    "Media y dispersión del potencial FIP, fracciones de miembros en las clases SP, media de ICIP y fracción sobre el umbral.")),
            st(pair("PIREP climatology C", "Climatología C de PIREP"),
               pair("Frequency of moderate or worse icing in previous PIREPs, by pressure band, region, month and hour; it enters as logit(C).",
                    "Frecuencia de engelamiento moderado o peor en PIREP previos, por banda de presión, región, mes y hora; entra como logit(C).")),
            st(pair("Split and fit", "División y ajuste"),
               pair("Training, validation and a closed test; refit with the frozen settings before the test.",
                    "Entrenamiento, validación y test cerrado; se reajusta con los ajustes congelados antes del test."),
               ["{ice.test_runs} runs", "{ice.test_cases} cases"]),
            st(pair("Ladder of models and choice", "Escalera de modelos y elección"),
               pair("The simplest model is delivered unless a later one improves the validation AUC by the declared margin: L2 (boosting) won.",
                    "Se entrega el modelo más simple salvo que uno posterior mejore el AUC de validación en el margen declarado: ganó L2 (boosting)."),
               ["{ice.trees} trees", "{ice.inputs} inputs"], ["ice/l2"]),
            {"lanes": [
                {"title": pair("The model", "El modelo"), "sub": pair("only used to verify", "solo se usa para verificar"),
                 "steps": [st(pair("Verification", "Verificación"),
                              pair("AUC with block bootstrap by runs against US PIREPs; paired differences with climatology and with the control logistic.",
                                   "AUC con bootstrap por bloques de corridas contra PIREP de EE. UU.; diferencias pareadas con la climatología y con la logística del control.")),
                         st(pair("European addendum with IAGOS", "Adenda europea con IAGOS"),
                            pair("The frozen models are applied to IAGOS layers; the «truth» is a circular saturation proxy, not icing.",
                                 "Los modelos congelados se aplican a capas IAGOS; la «verdad» es un proxy circular de saturación, no engelamiento."))]},
                {"title": pair("What the panel shows over Spain", "Lo que ve el panel en España"), "dashed": True,
                 "sub": pair("verified only with US PIREPs; unverified over Spain", "verificado solo con PIREP de EE. UU.; sin verificar en España"),
                 "steps": [st(pair("Route product over Spain", "Producto de ruta en España"),
                              pair("At each flight level it is the fraction of members with FIP potential above the threshold. It is not the L2 probability.",
                                   "En cada nivel de vuelo es la fracción de miembros con potencial FIP sobre el umbral. No es la probabilidad L2."))]}]},
        ],
    },
    "turb": {
        "intro": pair("Verified with US PIREPs. After the choice of model, the model and what the panel shows over Spain take different paths.",
                      "Verificado con PIREP de EE. UU. Tras la elección del modelo, el modelo y lo que ve el panel en España van por caminos distintos."),
        "steps": [
            st(pair("GEFS extraction", "Extracción GEFS"),
               pair("UGRD, VGRD, TMP and HGT per member; horizontal derivatives are computed on the full grid and the useful cells are kept.",
                    "UGRD, VGRD, TMP y HGT por miembro; las derivadas horizontales se calculan en la rejilla completa y se guardan las celdas útiles.")),
            st(pair("Matching and layer", "Colocación y capa"),
               pair("The report goes to the nearest cell; vertical derivatives come from the layer holding its pressure; the rest is interpolated.",
                    "El reporte va a la celda más cercana; las derivadas verticales salen de la capa que contiene su presión; el resto se interpola.")),
            st(pair("Diagnostics per member", "Diagnósticos por miembro"),
               pair("VWS, Ellrod TI1 and TI2, inverse Richardson number, Brown, Dutton, wind × deformation and |grad T|.",
                    "VWS, Ellrod TI1 y TI2, inverse Richardson number, Brown, Dutton, viento × deformación y |grad T|."), ["{turb.diagnostics} diagnostics"]),
            st(pair("Remapping and GTG-type combination", "Remapeo y combinación tipo GTG"),
               pair("Each diagnostic becomes an EDR equivalent; G is the equal-weight mean of them.",
                    "Cada diagnóstico pasa a un equivalente de EDR; G es la media de pesos iguales de ellos.")),
            st(pair("Ensemble summaries of G", "Resúmenes del conjunto de G"),
               pair("Mean and spread of ln G and fraction of members with G at or above the threshold.",
                    "Media y dispersión de ln G y fracción de miembros con G en el umbral o por encima."), ["G ≥ {turb.g_threshold}"]),
            st(pair("Climatology C", "Climatología C"),
               pair("Frequency of moderate or worse turbulence in PIREPs before the run, by band, region, month and hour; it enters as logit(C).",
                    "Frecuencia de turbulencia moderada o peor en PIREP anteriores a la corrida, por banda, región, mes y hora; entra como logit(C).")),
            st(pair("Split, embargo and fit", "División, embargo y ajuste"),
               pair("Training, validation and test; what falls in more than one period is embargoed. Refit with training and validation.",
                    "Entrenamiento, validación y test; lo que cae en más de un periodo se embarga. Reajuste con entrenamiento y validación."),
               ["{turb.test_runs} runs", "{turb.test_cases} cases"]),
            st(pair("Ladder and choice of the delivered level", "Escalera y elección del nivel entregado"),
               pair("The simplest is delivered unless a later one improves the validation AUC by the declared margin; none did, so L1 is delivered.",
                    "Se entrega el más simple salvo mejora del AUC de validación en el margen declarado; ninguno la logró, así que se entrega L1."),
               ["{turb.inputs} inputs"], ["turb/l1"]),
            {"lanes": [
                {"title": pair("The model", "El modelo"), "sub": pair("only used to verify", "solo se usa para verificar"),
                 "steps": [st(pair("Verification and opening of the test", "Verificación y apertura del test"),
                              pair("AUC with block bootstrap by run; the test was opened more than once after protocol corrections.",
                                   "AUC con bootstrap por bloques de corrida; el test se abrió más de una vez tras correcciones de protocolo."))]},
                {"title": pair("What the panel shows over Spain", "Lo que ve el panel en España"), "dashed": True,
                 "sub": pair("verified only with US PIREPs; unverified over Spain", "verificado solo con PIREP de EE. UU.; sin verificar en España"),
                 "steps": [st(pair("Route product over Spain", "Producto de ruta en España"),
                              pair("At each flight level: fraction of members with G at or above the threshold. It is what the panel shows; it is not the L1 probability.",
                                   "En cada nivel de vuelo: fracción de miembros con G en el umbral o por encima. Es lo que muestra el panel; no es la probabilidad L1."))]}]},
        ],
    },
    "con": {
        "intro": pair("The output is «favourable conditions» (humidity that would allow persistent contrails). Observed contrails are not verified.",
                      "La salida se llama «condiciones favorables» (humedad que permitiría estelas persistentes). No se verifican estelas observadas."),
        "steps": [
            st(pair("GEFS extraction and RHi", "Extracción GEFS y RHi"),
               pair("T, q and RH per member at several levels; RHi is computed from SPFH, T and p. Summaries per cell are kept.",
                    "Por miembro se leen T, q y RH en varios niveles; RHi se calcula con SPFH, T y p. Se guardan resúmenes por celda."),
               ["{con.levels_hpa} hPa"]),
            st(pair("Ensemble summaries per cell", "Resúmenes del conjunto por celda"),
               pair("Mean, spread, minimum, maximum and quantiles of RHi; member fractions above several RHi thresholds; mean T and q.",
                    "Media, dispersión, mínimo, máximo y cuantiles de RHi; fracciones de miembros sobre varios umbrales de RHi; T y q medias.")),
            st(pair("Cases and event", "Construcción de casos y evento"),
               pair("A case is a run, a lead and a level. The event is RHi at or above saturation in the sounding.",
                    "Un caso es una pasada, un plazo y un nivel. El evento es RHi en saturación o por encima en el sondeo."),
               ["leads {con.leads_h} h", "{con.test_cases} test cases"]),
            st(pair("Model variables", "Variables del modelo"),
               pair("Base predictors of the cell and of the neighbouring levels: RHi quantiles, logit of the fraction, T, level, season, lead.",
                    "Predictores base de la celda y de los niveles vecinos: cuantiles de RHi, logit de la fracción, T, nivel, estación, plazo."),
               ["{con.inputs} inputs"]),
            st(pair("References and ladder", "Referencias y escalera"),
               pair("Climatology, persistence, raw fraction, lowered-threshold control, quantile mapping, control logistic and the ladder L1 to L4.",
                    "Climatología, persistencia, fracción bruta, control con umbral bajado, mapeo de cuantiles, logística del control y la escalera L1 a L4.")),
            st(pair("Fit and yearly refit", "Ajuste y reajuste anual"),
               pair("Each test year the hyperparameters are re-chosen and the model is refitted with labels before that year.",
                    "Cada año de test se reeligen hiperparámetros y se reajusta con etiquetas anteriores a ese año."),
               ["{con.test_years} refits"]),
            st(pair("Choice of the delivered level", "Elección del nivel entregado"),
               pair("The simplest of L1 to L4 whose validation Brier is not significantly worse than the best: L1 won.",
                    "El más simple de L1 a L4 cuyo Brier de validación no sea significativamente peor que el mejor: ganó L1."),
               ["{con.inputs} inputs · {con.pooling}"], ["con/l1"]),
            {"lanes": [
                {"title": pair("Step 1: Madrid", "Paso 1: Madrid"), "sub": pair("radiosondes", "radiosondeos"),
                 "steps": [st(pair("Verification in Madrid", "Verificación en Madrid"),
                              pair("Brier of ISSR in Madrid against climatology and persistence, with block bootstrap.",
                                   "Brier de ISSR en Madrid frente a climatología y persistencia, con bootstrap por bloques."))]},
                {"title": pair("Step 2: IAGOS", "Paso 2: IAGOS"), "sub": pair("airliners in flight", "aviones en vuelo"),
                 "steps": [st(pair("IAGOS on the frozen L1", "IAGOS sobre el L1 congelado"),
                              pair("The L1 of step 1 is applied without refitting to IAGOS segments.",
                                   "Se aplica el L1 del paso 1 sin reajustar a segmentos IAGOS."))]},
                {"title": pair("Step 3: OpenSky", "Paso 3: OpenSky"), "sub": pair("exposure only, not truth", "solo exposición, no es verdad"), "dotted": True,
                 "steps": [st(pair("Traffic exposure", "Exposición del tráfico"),
                              pair("The model probability is crossed with the kilometres flown in chosen hours. Descriptive, without a score.",
                                   "Se cruza la probabilidad del modelo con los kilómetros volados en horas elegidas. Descriptivo, sin puntuación."))]}]},
        ],
    },
    "now": {
        "intro": pair("Every half hour, per airport. Models b, c and d are rungs of a ladder; for each hazard one (c) or their mean (e) is chosen.",
                      "Cada media hora, por aeropuerto. Los modelos b, c y d son escalones de una escalera; para cada peligro se elige uno (c) o su media (e)."),
        "steps": [
            st(pair("Fix the slot", "Fijar el hueco (slot)"),
               pair("The latest t0 (minutes {nowcast.t0_minutes} past the hour, UTC) whose t_cut = t0 minus {nowcast.t_cut_min} minutes has passed is issued. Earlier slots are recorded as missed.",
                    "Se emite el último t0 (minutos {nowcast.t0_minutes} de cada hora UTC) cuyo t_cut = t0 menos {nowcast.t_cut_min} minutos ya pasó. Los huecos anteriores se registran como perdidos.")),
            st(pair("Capture the sources", "Capturar fuentes"),
               pair("One AWC request with the METAR of the airports, capture of the TAF (a rival), MSG satellite crops and the sealed daily pass of phase 7.",
                    "Una petición AWC con el METAR de los aeropuertos, captura del TAF (rival), recortes de satélite MSG y pasada diaria sellada de la fase 7.")),
            st(pair("Cut the data at t_cut", "Cortar datos en t_cut"),
               pair("Only what is available at t_cut enters: METAR with its observation, satellite with its scan, the sealed daily pass.",
                    "Solo entra lo disponible en t_cut: METAR con su observación, satélite con su escaneo, la pasada diaria sellada.")),
            st(pair("Missing data", "Datos ausentes"),
               pair("Missing satellite: the sat_missing flag is set and the variables are empty. Missing daily: absence indicator. No usable METAR, no key. Nothing is filled in.",
                    "Satélite ausente: se marca sat_missing y las variables quedan vacías. Diario ausente: indicador de ausencia. Sin METAR usable no hay clave. Nada se rellena.")),
            st(pair("Build the variables", "Construir variables"),
               pair("The variables per airport. For the GRU, the previous emissions; if one is missing, that airport receives neither (d) nor (e).",
                    "Las variables por aeropuerto. Para la GRU, las emisiones previas; si falta alguna, ese aeropuerto no recibe (d) ni (e)."),
               ["{nowcast.features.total} variables", "{nowcast.gru.steps} steps"]),
            st(pair("Leads and candidate keys", "Plazos y claves candidatas"),
               pair("Hourly leads after t0, each over its own hour. The keys with a usable METAR are sealed.",
                    "Plazos horarios tras t0, cada uno sobre su hora. Se sellan las claves con METAR usable."),
               ["{nowcast.leads} leads"]),
            {"lanes": [
                {"title": pair("Wind", "Viento"), "sub": pair("only model c", "solo el modelo c"),
                 "steps": [st(pair("Infer: boosting (c)", "Inferir: boosting (c)"),
                              pair("One HistGradientBoosting per lead. The logistic b and the GRU d were fitted in the ladder but are only development fits, not frozen, and are not used.",
                                   "Un HistGradientBoosting por plazo. La logística b y la red GRU d se ajustaron en la escalera pero son solo ajustes de desarrollo, no congelados, y no se usan."),
                              ["lr {nowcast.wind.c.learning_rate} · leaves {nowcast.wind.c.max_leaf_nodes} · min. {nowcast.wind.c.min_samples_leaf}"], ["now/c"])]},
                {"title": pair("Fog", "Niebla"), "sub": pair("simple mean of b, c and d", "media simple de b, c y d"),
                 "steps": [st(pair("Infer: mean of b, c and d", "Inferir: media de b, c y d"),
                              pair("Simple mean of the logistic (b), the boosting (c) and the GRU (d), without learned weights.",
                                   "Media simple de la logística (b), el boosting (c) y la red GRU (d), sin pesos aprendidos."),
                              ["⅓ b + ⅓ c + ⅓ d"], ["now/e", "now/b", "now/c", "now/d"])]}]},
            st(pair("Seal", "Sellar"),
               pair("An immutable manifest chained by hash before t0, with trusted timestamps, pushed to the private receipts repository.",
                    "Manifiesto inmutable encadenado por hash antes de t0, con sellos de tiempo de confianza y push al repositorio privado de recibos.")),
            st(pair("Publish in the panel", "Publicar en el panel"),
               pair("latest.js keeps the latest emission per lead; amber and red when it has not been updated for a while.",
                    "latest.js guarda la última emisión por plazo; ámbar y rojo si lleva un tiempo sin actualizarse."),
               ["{nowcast.leads} leads"]),
        ],
    },
}

# ---- level 3 ----------------------------------------------------------------------------------------------------
# row = (label, text): the text carries {markers}; every row with a figure gets its refs.
def M(h, title, sub, rows, no, typ, arch):
    return {"hazard": h, "title": title, "sub": sub, "rows": rows, "no": no, "type": typ, "arch": arch}


def row(le, ee, lt, et):
    return {"label": pair(le, ee), "text": pair(lt, et)}


MODELS = {
    "wind/l2": M("wind", pair("Wind · phase 2: L2, MLP network", "Viento · fase 2: L2, red MLP"),
        pair("One joint network for LEMD and LEMG with an airport embedding. It predicts the distribution of crosswind and of gust, and logit heads for the AIP events (heads: {lst.heads}). Heads served by L2: LEMG all, LEMD {lst.lemd_l2}.",
             "Una red conjunta para LEMD y LEMG con embedding de aeropuerto. Predice la distribución del viento cruzado y de la racha, y cabezas logit para los eventos del AIP (cabezas: {lst.heads}). Cabezas servidas por L2: LEMG todas, LEMD {lst.lemd_l2}."),
        [row("Inputs", "Entradas", "{phase2.L2.columns} columns + {phase2.L2.embedding_dim} of the airport embedding = {phase2.L2.first_layer_inputs}", "{phase2.L2.columns} columnas + {phase2.L2.embedding_dim} del embedding de aeropuerto = {phase2.L2.first_layer_inputs}"),
         row("Hidden layers", "Capas ocultas", "{phase2.L2.hidden:x}", "{phase2.L2.hidden:x}"),
         row("Output units", "Unidades de salida", "{phase2.L2.outputs}", "{phase2.L2.outputs}"),
         row("Seeds averaged", "Semillas promediadas", "{phase2.L2.seeds}", "{phase2.L2.seeds}"),
         row("Epochs", "Épocas", "{phase2.L2.epochs}", "{phase2.L2.epochs}"),
         row("Annual refit served", "Reajuste anual servido", "test year {phase2.refit_test_year}: {phase2.refit_rows} rows, data until {phase2.until}", "año de test {phase2.refit_test_year}: {phase2.refit_rows} filas, datos hasta {phase2.until}")],
        pair("The units have no meteorological meaning and the drawing shows no weights. The consistency cap (P(E3) at most the probability of a gust above the gust threshold) is part of the method, not of the network.",
             "Las unidades no equivalen a conceptos meteorológicos y el dibujo no muestra ningún peso. El tope de coherencia (P(E3) como mucho la probabilidad de una racha sobre el umbral de racha) es parte del método, no de la red."),
        "mlp", {"inputs": "phase2.L2.columns", "embedding": "phase2.L2.embedding_dim", "hidden": "phase2.L2.hidden",
                "outputs": "phase2.L2.outputs", "seeds": "phase2.L2.seeds"}),
    "wind/l1c": M("wind", pair("Wind · phase 2: L1c, linear regression", "Viento · fase 2: L1c, regresión lineal"),
        pair("The same network as L2 without a hidden layer: inputs go straight to the outputs. It serves only the head {lst.l1c}.",
             "La misma red que L2 pero sin capa oculta: las entradas llegan directamente a las salidas. Solo sirve la cabeza {lst.l1c}."),
        [row("Inputs", "Entradas", "{phase2.L1c.columns} columns + {phase2.L1c.embedding_dim} of the airport embedding = {phase2.L1c.first_layer_inputs}", "{phase2.L1c.columns} columnas + {phase2.L1c.embedding_dim} del embedding de aeropuerto = {phase2.L1c.first_layer_inputs}"),
         row("Output units", "Unidades de salida", "{phase2.L1c.outputs}", "{phase2.L1c.outputs}"),
         row("Seeds averaged", "Semillas promediadas", "{phase2.L1c.seeds}", "{phase2.L1c.seeds}"),
         row("Epochs", "Épocas", "{phase2.L1c.epochs}", "{phase2.L1c.epochs}"),
         row("Annual refit served", "Reajuste anual servido", "test year {phase2.refit_test_year}: {phase2.refit_rows} rows, data until {phase2.until}", "año de test {phase2.refit_test_year}: {phase2.refit_rows} filas, datos hasta {phase2.until}")],
        pair("Being linear does not mean each coefficient can be read here: they are not shown.",
             "Que sea lineal no significa que se pueda leer cada coeficiente en este dibujo: no se enseñan."),
        "mlp", {"inputs": "phase2.L1c.columns", "embedding": "phase2.L1c.embedding_dim", "hidden": "phase2.L1c.hidden",
                "outputs": "phase2.L1c.outputs", "seeds": "phase2.L1c.seeds"}),
    "wind/v5": M("wind", pair("Wind · V5: global boosting (phase 7)", "Viento · V5: boosting global (fase 7)"),
        pair("One tree classifier for all those airports and all leads. Each tree corrects the error of the previous ones and the sum goes through a sigmoid. The sealed rule serves it at {set.wind_v5_rule}, where the panel opens on it; at the other wind airports it is one click away.",
             "Un solo clasificador de árboles para todos esos aeropuertos y todos los plazos. Cada árbol corrige el error de los anteriores y la suma pasa por una sigmoide. La regla sellada lo sirve en {set.wind_v5_rule}, donde el panel abre en él; en los demás aeropuertos de viento está a un clic."),
        [row("Inputs", "Entradas", "{v5.inputs}", "{v5.inputs}"), row("Trees", "Árboles", "{v5.trees} (early stopping, cap {v5.tree_cap})", "{v5.trees} (parada temprana, tope {v5.tree_cap})"),
         row("Depth of each tree", "Profundidad de cada árbol", "{v5.depth} (up to {v5.leaves} leaves)", "{v5.depth} (hasta {v5.leaves} hojas)"),
         row("Learning rate", "Tasa de aprendizaje", "{v5.learning_rate}", "{v5.learning_rate}"),
         row("Airports", "Aeropuertos", "{v5.airports}, one global model", "{v5.airports}, un modelo global"),
         row("Training rows", "Filas de entrenamiento", "{v5.train_rows}", "{v5.train_rows}")],
        pair("The drawing shows the real shape of the trees (depth), not the trained trees: it does not show which variable weighs or which thresholds it uses.",
             "El dibujo muestra la forma real de los árboles (profundidad), no los árboles entrenados: no enseña qué variable pesa ni qué umbrales usa."),
        "boost", {"inputs": "v5.inputs", "trees": "v5.trees", "depth": "v5.depth", "learning_rate": "v5.learning_rate"}),
    "wind/a0": M("wind", pair("Wind · A0: correction procedure (no learned model)", "Viento · A0: procedimiento de corrección (sin modelo aprendido)"),
        pair("There is no network or trees: it is a fixed rule. Each member's speed is multiplied by a factor computed with the previous days. The sealed rule serves it at {set.wind_a0_rule}, where the panel opens on it; at {set.wind_v5_rule} it is one click away.",
             "No hay red ni árboles: es una regla fija. Se multiplica la velocidad de cada miembro por un factor calculado con los días anteriores. La regla sellada lo sirve en {set.wind_a0_rule}, donde el panel abre en él; en {set.wind_v5_rule} está a un clic."),
        [row("Window of the factor", "Ventana del factor", "{a0.window_days} previous days", "{a0.window_days} días anteriores"),
         row("Minimum days", "Mínimo de días", "{a0.min_days} (with fewer, factor one)", "{a0.min_days} (con menos, factor uno)"),
         row("Clip of the factor", "Recorte del factor", "between {a0.clip_low} and {a0.clip_high}", "entre {a0.clip_low} y {a0.clip_high}")],
        pair("It is not a model that learns: it has no weights or trees.", "No es un modelo que aprenda: no tiene pesos ni árboles."),
        "proc", {"window_days": "a0.window_days", "min_days": "a0.min_days", "clip_low": "a0.clip_low", "clip_high": "a0.clip_high"}),
    "fog/n5": M("fog", pair("Fog · N5: nested boosting in stages", "Niebla · N5: boosting anidado en etapas"),
        pair("{n5.stages} tree classifiers in a chain: visibility under the first threshold, then under the second given the first, then under the third given the second. The stages are multiplied.",
             "{n5.stages} clasificadores de árboles en cadena: visibilidad bajo el primer umbral, luego bajo el segundo dado el primero, luego bajo el tercero dado el segundo. Las etapas se multiplican."),
        [row("Inputs", "Entradas", "{n5.inputs}", "{n5.inputs}"), row("Stages", "Etapas", "{n5.stages}", "{n5.stages}"),
         row("Trees per stage", "Árboles por etapa", "{n5.trees.v1500} · {n5.trees.v800} · {n5.trees.v550}", "{n5.trees.v1500} · {n5.trees.v800} · {n5.trees.v550}"),
         row("Depth", "Profundidad", "{n5.depth} ({n5.leaves} leaves)", "{n5.depth} ({n5.leaves} hojas)"),
         row("Learning rate", "Tasa de aprendizaje", "{n5.learning_rate}", "{n5.learning_rate}"),
         row("Training rows (nights)", "Filas de entrenamiento (noches)", "{n5.train_rows}", "{n5.train_rows}")],
        pair("The drawing does not say which variable decides each split: it only shows the shape. The stages are not independent predictions: each depends on the previous.",
             "El dibujo no dice qué variable decide cada división: solo enseña la forma. Las etapas no son predicciones independientes: cada una depende de la anterior."),
        "stages", {"inputs": "n5.inputs", "stages": "n5.stages", "depth": "n5.depth", "learning_rate": "n5.learning_rate",
                   "trees": ["n5.trees.v1500", "n5.trees.v800", "n5.trees.v550"]}),
    "fog/n6": M("fog", pair("Fog · N6: MLP network with airport embedding", "Niebla · N6: red MLP con embedding de aeropuerto"),
        pair("A small network: numeric inputs plus the airport embedding, one hidden ReLU layer and {n6.outputs} nested outputs.",
             "Una red pequeña: entradas numéricas más el embedding de aeropuerto, una capa oculta ReLU y {n6.outputs} salidas anidadas."),
        [row("Numeric inputs", "Entradas numéricas", "{n6.numeric_inputs} + {n6.layer_inputs_embedding} of the embedding = {n6.first_layer_inputs}", "{n6.numeric_inputs} + {n6.layer_inputs_embedding} del embedding = {n6.first_layer_inputs}"),
         row("Hidden layer", "Capa oculta", "{n6.hidden} ReLU neurons", "{n6.hidden} neuronas ReLU"),
         row("Outputs", "Salidas", "{n6.outputs} nested heads", "{n6.outputs} cabezas anidadas"),
         row("Airport embedding", "Embedding de aeropuerto", "{n6.embedding_sites} airports × {n6.embedding_dim}", "{n6.embedding_sites} aeropuertos × {n6.embedding_dim}"),
         row("Seeds averaged", "Semillas promediadas", "{n6.seeds}", "{n6.seeds}"),
         row("Epochs", "Épocas", "{n6.epochs} (Adam, lr {n6.learning_rate}, full batch)", "{n6.epochs} (Adam, lr {n6.learning_rate}, lote completo)")],
        pair("The neurons have no concrete meaning and the drawing shows no weights or activations. Only the V800 output enters the N7 mean.",
             "Las neuronas no tienen un significado concreto y el dibujo no muestra pesos ni activaciones. Solo la salida V800 entra en la media N7."),
        "mlp", {"inputs": "n6.numeric_inputs", "embedding": "n6.embedding_dim", "hidden": "n6.hidden", "outputs": "n6.outputs",
                "seeds": "n6.seeds"}),
    "fog/n7": M("fog", pair("Fog · N7: equal mean of N5 and N6", "Niebla · N7: media igual de N5 y N6"),
        pair("Model B of phase 7 is not a new network: it averages with the same weight the V800 probability of N5 and of N6. It is what the panel shows by default only where the sealed rule serves it (see the caution of the row); elsewhere it is one click away.",
             "El modelo B de la fase 7 no es una red nueva: promedia con el mismo peso la probabilidad V800 de N5 y la de N6. Es lo que el panel muestra por defecto solo donde lo sirve la regla sellada (véase la cautela de la fila); en los demás está a un clic."),
        [row("Models combined", "Modelos combinados", "{n7.members}", "{n7.members}"),
         row("Weight of each", "Peso de cada uno", "equal: one over {n7.members}", "igual: uno entre {n7.members}"),
         row("Output", "Salida", "only V800 of the next night", "solo V800 de la noche siguiente"),
         row("Selection loss, validation", "Pérdida de selección, validación", "N7 {n7.validation_loss.N7:.6f} · N6 {n7.validation_loss.N6:.6f} · N5 {n7.validation_loss.N5:.6f}", "N7 {n7.validation_loss.N7:.6f} · N6 {n7.validation_loss.N6:.6f} · N5 {n7.validation_loss.N5:.6f}")],
        pair("Averaging does not show that the mean is better at each airport. The validation losses served to choose; they are not a result.",
             "Promediar no demuestra que la media sea mejor en cada aeropuerto. Las pérdidas de validación sirvieron para elegir, no son resultado."),
        "mean", {"members": "n7.members"}),
    "ice/l2": M("ice", pair("Icing · L2: boosting", "Engelamiento · L2: boosting"),
        pair("One tree model, grouped by level, region and lead. Its probability only serves to verify with US PIREPs; the panel uses something else.",
             "Un solo modelo de árboles, agrupado en niveles, regiones y plazos. Su probabilidad solo sirve para verificar con PIREP de EE. UU.; el panel usa otra cosa."),
        [row("Inputs", "Entradas", "{ice.inputs}", "{ice.inputs}"), row("Trees", "Árboles", "{ice.trees}", "{ice.trees}"),
         row("Depth", "Profundidad", "{ice.depth}", "{ice.depth}"), row("Learning rate", "Tasa de aprendizaje", "{ice.learning_rate}", "{ice.learning_rate}"),
         row("Minimum samples per leaf", "Mín. muestras por hoja", "{ice.min_samples_leaf}", "{ice.min_samples_leaf}")],
        pair("The L2 probability is calibrated to the PIREP sample; it is not an atmospheric probability. The panel does not show it: it shows a member fraction.",
             "La probabilidad L2 está calibrada a la muestra de PIREP, no es una probabilidad atmosférica. El panel no la muestra: muestra una fracción de miembros."),
        "boost", {"inputs": "ice.inputs", "trees": "ice.trees", "depth": "ice.depth", "learning_rate": "ice.learning_rate"}),
    "turb/l1": M("turb", pair("Turbulence · L1: ridge logistic regression", "Turbulencia · L1: regresión logística ridge"),
        pair("Several diagnostics are combined in an index G and the ensemble is summarised; with the context variables, a logistic regression gives the probability.",
             "Se combinan varios diagnósticos en un índice G y se resume el conjunto; con las variables de contexto, una logística da la probabilidad."),
        [row("Inputs", "Entradas", "{turb.inputs}", "{turb.inputs}"), row("Diagnostics combined in G", "Diagnósticos combinados en G", "{turb.diagnostics}", "{turb.diagnostics}"),
         row("Ridge penalty", "Penalización ridge", "{turb.ridge}", "{turb.ridge}"), row("Threshold of the panel output", "Umbral de la salida del panel", "G ≥ {turb.g_threshold}", "G ≥ {turb.g_threshold}")],
        pair("G is an «EDR equivalent» built with constants from a secondary source: it is not an EDR forecast. And the panel does not show the L1 probability.",
             "G es un «equivalente de EDR» construido con constantes de una fuente secundaria: no es un pronóstico de EDR. Y el panel no muestra la probabilidad L1."),
        "logit", {"inputs": "turb.inputs", "ridge": "turb.ridge"}),
    "con/l1": M("con", pair("Contrails · L1: ridge logistic regression", "Estelas · L1: regresión logística ridge"),
        pair("Summaries of the GEFS ensemble (humidity quantiles, temperature, level, lead) give the probability of «favourable conditions». It is refitted each test year with earlier data; trained with Madrid only.",
             "Resúmenes del conjunto GEFS (cuantiles de humedad, temperatura, nivel, plazo) dan la probabilidad de «condiciones favorables». Se reajusta cada año de test con datos anteriores; entrenado solo con Madrid."),
        [row("Inputs", "Entradas", "{con.inputs}", "{con.inputs}"), row("Refits", "Reajustes", "{con.test_years}, one per test year", "{con.test_years}, uno por año de test"),
         row("Levels (hPa)", "Niveles (hPa)", "{con.levels_hpa}", "{con.levels_hpa}"), row("Leads (h)", "Plazos (h)", "{con.leads_h}", "{con.leads_h}"),
         row("Test cases", "Casos de test", "{con.test_cases}", "{con.test_cases}")],
        pair("It does not predict contrails: it predicts that the air is supersaturated with respect to ice. Maps outside Madrid are the same model applied to other cells, unverified there.",
             "No predice estelas: predice que el aire está sobresaturado respecto al hielo (condiciones favorables). Los mapas fuera de Madrid son el mismo modelo aplicado a otras celdas, sin verificar allí."),
        "logit", {"inputs": "con.inputs"}),
    "now/b": M("now", pair("Nowcast · b: ridge logistic, one per lead", "Nowcast · b: logística ridge, una por plazo"),
        pair("One simple model per lead. It is the simplest rung of the ladder. In wind it is only a development fit, not frozen, and is not used; in fog it is one third of the mean e.",
             "Un modelo simple por plazo. Es el escalón más sencillo de la escalera. En viento es solo un ajuste de desarrollo, no congelado, y no se usa; en niebla es un tercio de la media e."),
        [row("Coefficients (fog)", "Coeficientes (niebla)", "{nowcast.fog.b.coefficients} = {nowcast.fog.model_variables} variables + {nowcast.fog.b.absence_indicators} absence indicators + {now.fog.b.airport_columns} airport columns", "{nowcast.fog.b.coefficients} = {nowcast.fog.model_variables} variables + {nowcast.fog.b.absence_indicators} indicadores de ausencia + {now.fog.b.airport_columns} columnas de aeropuerto"),
         row("Models", "Modelos", "{nowcast.leads}, one per lead", "{nowcast.leads}, uno por plazo"),
         row("C in fog", "C en niebla", "{nowcast.fog.b.C}", "{nowcast.fog.b.C}"),
         row("Maximum iterations", "Iteraciones máximas", "{nowcast.logit.max_iter}", "{nowcast.logit.max_iter}")],
        pair("No coefficients are shown. «Simple» does not mean «worse»: in fog it is a third of the final mean. In wind, b is only an alternative fitted in development and discarded; no width is given for it.",
             "No se enseñan coeficientes. «Simple» no quiere decir «peor»: en niebla es un tercio de la media final. En viento, b es solo una alternativa ajustada en desarrollo y descartada; no se da anchura para ella."),
        "logit", {"coefficients": "nowcast.fog.b.coefficients", "absence": "nowcast.fog.b.absence_indicators"}),
    "now/c": M("now", pair("Nowcast · c: boosting, one per lead", "Nowcast · c: boosting, uno por plazo"),
        pair("One tree model per lead. In wind it is the model that is used; in fog it is one third of the mean.",
             "Un modelo de árboles por plazo. En viento es el modelo que se usa; en niebla es un tercio de la media."),
        [row("Inputs", "Entradas", "{nowcast.fog.c.inputs} = {nowcast.fog.model_variables} variables + {now.c.airport_columns} airport columns (missing values go natively: no absence indicators)", "{nowcast.fog.c.inputs} = {nowcast.fog.model_variables} variables + {now.c.airport_columns} columnas de aeropuerto (los valores ausentes van de forma nativa: sin indicadores de ausencia)"),
         row("Trees per lead, wind", "Árboles por plazo, viento", "{nowcast.wind.c.trees}", "{nowcast.wind.c.trees}"),
         row("Trees per lead, fog", "Árboles por plazo, niebla", "{nowcast.fog.c.trees}", "{nowcast.fog.c.trees}"),
         row("Learning rate", "Tasa de aprendizaje", "{nowcast.wind.c.learning_rate}", "{nowcast.wind.c.learning_rate}"),
         row("Maximum leaves per tree", "Hojas máx. por árbol", "{nowcast.wind.c.max_leaf_nodes} in wind · {nowcast.fog.c.max_leaf_nodes} in fog", "{nowcast.wind.c.max_leaf_nodes} en viento · {nowcast.fog.c.max_leaf_nodes} en niebla"),
         row("Minimum samples per leaf", "Mín. muestras por hoja", "{nowcast.wind.c.min_samples_leaf}", "{nowcast.wind.c.min_samples_leaf}")],
        pair("The drawing shows the number of trees per lead and the leaf limit; it does not show any tree, nor what each one decides.",
             "El dibujo muestra el número de árboles por plazo y el límite de hojas; no muestra ningún árbol ni lo que decide cada uno."),
        "boost_leaves", {"inputs": "nowcast.fog.c.inputs", "trees_wind": "nowcast.wind.c.trees", "trees_fog": "nowcast.fog.c.trees",
                         "learning_rate": "nowcast.wind.c.learning_rate", "max_leaf_nodes_wind": "nowcast.wind.c.max_leaf_nodes",
                         "max_leaf_nodes_fog": "nowcast.fog.c.max_leaf_nodes", "min_samples_leaf": "nowcast.wind.c.min_samples_leaf"}),
    "now/d": M("now", pair("Nowcast · d: GRU network", "Nowcast · d: red GRU"),
        pair("A recurrent network that reads a sequence of half hours, summarises the history in a state and, with the fixed variables of the airport, gives all the leads at once. It is used only in fog; in wind it is a development fit, not frozen, and is discarded.",
             "Una red recurrente que lee una secuencia de medias horas, resume la historia en un estado y, con las variables fijas del aeropuerto, da todos los plazos a la vez. Solo se usa en niebla; en viento es un ajuste de desarrollo, no congelado, y se descarta."),
        [row("Steps (half hours)", "Pasos (medias horas)", "{nowcast.gru.steps}", "{nowcast.gru.steps}"),
         row("Inputs per step (fog)", "Entradas por paso (niebla)", "{nowcast.fog.d.step_inputs} = {nowcast.fog.d.step_variables} variables + {now.fog.d.absence_step} absence indicators", "{nowcast.fog.d.step_inputs} = {nowcast.fog.d.step_variables} variables + {now.fog.d.absence_step} indicadores de ausencia"),
         row("Static inputs (fog)", "Entradas estáticas (niebla)", "{nowcast.fog.d.static_inputs} ({nowcast.fog.d.static_variables} variables plus airport and absence indicators)", "{nowcast.fog.d.static_inputs} ({nowcast.fog.d.static_variables} variables más indicadores de aeropuerto y de ausencia)"),
         row("GRU layer (fog)", "Capa GRU (niebla)", "{nowcast.gru.layers} layer, {nowcast.fog.d.hidden} cells", "{nowcast.gru.layers} capa, {nowcast.fog.d.hidden} celdas"),
         row("Outputs", "Salidas", "{nowcast.fog.d.outputs}", "{nowcast.fog.d.outputs}"),
         row("Seeds averaged", "Semillas promediadas", "{nowcast.fog.d.seeds}", "{nowcast.fog.d.seeds}")],
        pair("The cells have no concrete meaning and their insides are not drawn. In wind, d is only a discarded development alternative: no width is given for it.",
             "Las celdas no tienen un significado concreto y no se dibujan sus interiores. En viento, d es solo una alternativa de desarrollo descartada: no se da anchura para ella."),
        "gru", {"steps": "nowcast.gru.steps", "step_inputs": "nowcast.fog.d.step_inputs", "static_inputs": "nowcast.fog.d.static_inputs",
                "hidden": "nowcast.fog.d.hidden", "outputs": "nowcast.fog.d.outputs", "seeds": "nowcast.fog.d.seeds"}),
    "now/e": M("now", pair("Nowcast · e: simple mean of b, c and d", "Nowcast · e: media simple de b, c y d"),
        pair("It is not another network: it is the arithmetic mean of the probabilities of b, c and d. It is used only in fog; in wind only c is used.",
             "No es otra red: es la media aritmética de las probabilidades de b, c y d. Solo se usa en niebla; en viento se usa únicamente c."),
        [row("Models combined", "Modelos combinados", "{nowcast.fog.rung} = b, c and d", "{nowcast.fog.rung} = b, c y d"),
         row("Where it is used", "Dónde se usa", "fog; in wind only c ({nowcast.wind.rung})", "niebla; en viento solo c ({nowcast.wind.rung})"),
         row("Leads", "Plazos", "{nowcast.leads}", "{nowcast.leads}")],
        pair("Averaging adds no new information and does not guarantee accuracy. In wind, b and d are only development fits and are discarded.",
             "Promediar no añade información nueva ni garantiza acierto. En viento, b y d son solo ajustes de desarrollo y se descartan."),
        "mean", {"leads": "nowcast.leads"}),
}

# fix labels that must show a figure-free word for the mean of three
CAVEATS = {
    "spain_unverified": pair("Icing and turbulence over Spain are unverified: they were checked only with US pilot reports.",
                             "El engelamiento y la turbulencia sobre España están sin verificar: solo se comprobaron con reportes de piloto de EE. UU."),
    "diagram_not_reasoning": HOWTO["fixed"],
    "contrails_conditions": pair("Contrails: the output is «favourable conditions», not observed contrails.",
                                 "Estelas: la salida son «condiciones favorables», no estelas observadas."),
    "bss_not_same_model": ROWS["fog"]["caution"],  # fog: the panel and the rule do differ
}


# ----------------------------------------------------------------------------------------------- assembly
def caution_of(hz: str, facts: Facts) -> dict:
    """The caution of a row; in wind it is the discrepant one only if the panel and the sealed rule disagree."""
    if hz == "wind" and not facts.wind_agrees:
        return ROWS["wind"]["caution_discrepant"]
    if hz == "fog" and facts.fog_agrees:
        return ROWS["fog"]["caution_agrees"]
    return ROWS[hz]["caution"]


def windows_doc(facts: Facts, lang: str) -> dict:
    w = facts.arch["windows"]
    t = lambda en, es: es if lang == "es" else en  # noqa: E731
    return {
        "wind": {"label": t("Wind (phase 7)", "Viento (fase 7)"), "day0": w["wind"]["day0"], "last_pass": w["wind"]["last_pass"],
                 "status": GLOSSARY["prospective_none"][lang]},
        "fog": {"label": t("Fog (phase 7)", "Niebla (fase 7)"), "day0": w["fog"]["day0"], "end": w["fog"]["end"],
                "open_not_before": w["fog"]["open_not_before"], "status": GLOSSARY["prospective_none"][lang]},
        "nowcast": {"label": t("Nowcast (phase 8)", "Nowcast (fase 8)"), "day0": w["nowcast"]["day0"],
                    "end_exclusive": w["nowcast"]["end_exclusive"], "open_not_before": w["nowcast"]["open_not_before"],
                    "status": GLOSSARY["prospective_none"][lang]},
    }


def build_lang(d: dict, facts: Facts, lang: str) -> dict:
    P = lambda p: fill(p[lang], facts, lang)[0]  # noqa: E731
    ver = verdicts(d, lang)

    def ref_text(p):
        text, refs = fill(p[lang], facts, lang)
        return text, refs

    howto = {
        "title": P(HOWTO["title"]),
        "symbols": [{"key": k, "text": P(p)} for k, p in HOWTO["symbols"]],
        "verdict_legend": [{"class": k, "text": P(p)} for k, p in HOWTO["verdict_legend"]],
        "terms": [{"key": k, "text": P(p)} for k, p in HOWTO["terms"]],
        "columns": P(HOWTO["columns"]), "levels": P(HOWTO["levels"]), "fixed": P(HOWTO["fixed"]), "fixed_extra": P(HOWTO["fixed_extra"]),
    }
    rows = []
    for hz in HAZARDS:
        r = ROWS[hz]
        models = []
        for mid, kind, title, sub in r["models"]:
            models.append({"id": mid, "kind": kind, "title": P(title), "sub": P(sub)})
        out = {"kind": r["output"][0], "caption": P(r["output"][1]), "sub": P(r["output"][2])}
        if hz in ("ice", "turb"):
            out["panel_dashed"] = True
        row_ = {"id": hz, "name": NAME[hz][lang == "es"], "data": [P(x) for x in r["data"]],
                "variables": [{"big": P(pair(b, b)), "text": P(t)} for b, t in r["vars"]],
                "models": models, "output": out, "verified_with": [P(x) for x in r["verify"]],
                "verdict": {"badges": ver[hz]["badges"], "line": ver[hz]["line"]}, "caution": P(caution_of(hz, facts))}
        if "comb" in r:
            row_["combination"] = {"id": r["comb"][0], "title": P(r["comb"][1]), "sub": P(r["comb"][2])}
        rows.append(row_)

    def step(s):
        text, refs = ref_text(s["text"])
        chips = []
        for c in s["chips"]:
            ct, cr = fill(c, facts, lang)
            chips.append({"text": ct, "refs": cr})
        return {"name": P(s["name"]), "text": text, "chips": chips, "go": s["go"], "refs": refs}

    pipelines = {}
    for hz in HAZARDS:
        f = FLOWS[hz]
        seq, n = [], 0
        for item in f["steps"]:
            if "lanes" in item:
                lanes = []
                for ln in item["lanes"]:
                    lane = {"title": P(ln["title"]), "sub": P(ln["sub"]), "dashed": bool(ln.get("dashed")), "dotted": bool(ln.get("dotted")),
                            "steps": []}
                    for s in ln["steps"]:
                        n += 1
                        lane["steps"].append({"n": n, **step(s)})
                    lanes.append(lane)
                seq.append({"lanes": lanes})
            else:
                n += 1
                seq.append({"n": n, **step(item)})
        pipelines[hz] = {"intro": P(f["intro"]), "flow": seq, "verdict": {"detail": ver[hz]["detail"]},
                         "caution": P(caution_of(hz, facts))}

    models = {}
    for mid, m in MODELS.items():
        table = []
        for rw in m["rows"]:
            text, refs = fill(rw["text"][lang], facts, lang)
            table.append({"label": rw["label"][lang], "text": text, "refs": refs})
        arch = {}
        for k, v in m["arch"].items():
            keys = v if isinstance(v, list) else [v]
            arch[k] = [{"ref": x, "value": facts.fig[x]} for x in keys] if isinstance(v, list) else {"ref": v, "value": facts.fig[v]}
        models[mid] = {"hazard": m["hazard"], "type": m["type"], "title": P(m["title"]), "sub": P(m["sub"]), "arch": arch, "table": table,
                       "not_this": P(m["no"])}
    glossary = {k: v[lang] for k, v in GLOSSARY.items()}
    return {"glossary": glossary, "howto": howto, "rows": rows, "pipelines": pipelines, "models": models,
            "caveats": {k: P(v) for k, v in CAVEATS.items()}, "windows": windows_doc(facts, lang)}


def build() -> dict:
    d = R.load()
    facts = Facts(d)
    return {"schema": SCHEMA, **{lang: build_lang(d, facts, lang) for lang in LANGS}}


def render() -> str:
    return json.dumps(build(), indent=1, ensure_ascii=False) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Write awr/panel/data/how_it_works.json")
    ap.add_argument("--check", action="store_true", help="exit 1 if the file on disk differs")
    a = ap.parse_args(argv)
    text = render()
    if a.check:
        if not OUT.is_file() or OUT.read_text() != text:
            print("how_it_works.json is stale: run scripts/render_how_it_works.py", file=sys.stderr)
            return 1
        print("how_it_works.json: current")
        return 0
    OUT.write_text(text)
    print(f"wrote {OUT.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
