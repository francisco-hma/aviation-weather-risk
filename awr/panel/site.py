"""Phase 7 panel, task T10: writes the static site (plan 2.3 and 2.5).

``write_site(out, files)`` takes the data files of a day (``{data key: object}``, the shape of ``tests.panel_factory.site_files``) and writes:

* ``index.html``, ``assets/app.css``, ``assets/js/*.js`` (``awr/panel/web``) and ``assets/vendor/*`` (MapLibre 5.24.1, whose SHA-256
  is checked against ``vendor/SHA256SUMS`` before it is copied);
* ``data/<key>.js`` for each file given, validated first with ``awr.panel.schema`` (a site file that does not follow its schema is
  never written), plus the static files this module derives: ``static/{i18n,airports,runways,palette,coast}`` and ``days/index``.

Everything is deterministic (sorted keys, no timestamps): two builds of the same day give the same bytes.  Nothing is read from
the network and nothing private is written (``schema.assert_public`` runs over every object).  The texts come from
``awr.panel.i18n`` (T9); :data:`UI_EXTRA` (empty now) is for provisional keys, overridden by the dictionaries as soon as they define them.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from pathlib import Path

from awr.panel import palette, schema

WEB_DIR = Path(__file__).resolve().parent / "web"
VENDOR_DIR = Path(__file__).resolve().parent / "vendor"
VENDOR_FILES = ("maplibre-gl.js", "maplibre-gl.css", "Geist-Variable.woff2", "GeistMono-Variable.woff2", "OFL-Geist.txt", "gsap.min.js",
                "LICENSES.md", "SHA256SUMS")
# The screens, in loading order; a screen whose file does not exist yet (T11, T12) is simply not loaded.
JS_ORDER = ("core", "motion", "alerts", "summary", "compare", "perf", "nowverif", "airfield", "runwaymark", "airport", "wind", "enroute", "layers", "route", "history", "score", "verification", "nowcast", "howitworks", "works")
COAST_BOX = (-20.0, 25.5, 6.0, 46.0)  # lon_min, lat_min, lon_max, lat_max of the embedded coast: the display domain with a margin
COAST_FILE = "ne_50m_coastline.geojson"

AIRPORT_NAMES = {
    "LEMD": "Madrid-Barajas", "LEMG": "Málaga-Costa del Sol", "LEBL": "Barcelona-El Prat", "LEPA": "Palma de Mallorca",
    "LEAL": "Alicante-Elche", "GCLP": "Gran Canaria", "GCTS": "Tenerife Sur", "GCXO": "Tenerife Norte", "LEVC": "Valencia",
    "LEZL": "Sevilla", "LEBB": "Bilbao", "LEIB": "Ibiza",
}

# The keys of the screens that the dictionaries of T9 did not hold yet used to live here; they now are in ``data/i18n.{en,es}.json``
# and this table stays empty (the dictionaries win where both define a key), so that a screen of a later task can add provisional keys.
UI_EXTRA: dict[str, dict[str, str]] = {
    "en": {
        "map.pnoa_attribution": "Orthophoto: PNOA, Instituto Geográfico Nacional de España · CC BY 4.0 scne.es",
        "summary.head.wind": "Probability of exceeding the runway crosswind limit (maximum of the day)",
        "summary.head.fog": "Probability of visibility < 800 m / LVP the next night",
        "summary.col.status": "Status",
        "summary.status.verified": "verified",
        "summary.status.verified.long": "Verified: skill against climatology demonstrated",
        "summary.status.procedure": "procedure verified",
        "summary.status.procedure.long": "Procedure verified; skill against climatology not demonstrated",
        "summary.status.worse": "worse than climatology",
        "summary.status.worse.long": "Worse than climatology in the closed test",
        "summary.status.pending": "pending 2027",
        "summary.status.pending.long": "Pending the 2027 window: not enough evidence yet",
        "summary.status.none": "climatology",
        "summary.status.none.long": "Climatology: no skill is claimed",
        "summary.model.improved": "Improved model (phase 7)",
        "summary.model.phase2": "Model of phase 2 (delivered by the previous phase)",
        "summary.model.a0": "Frozen procedure A0 (phase 7)",
        "summary.model.a0fog": "Model of phase 3 (frozen)",
        "peak.tag": "uncorrected members",
        "tile.window.range": "Highest-risk hours: {a}-{b} UTC",
        "tile.window.at": "Highest-risk hour: around {a} UTC",
        "airfield.xw": "XW",
        "airfield.comp_note": "Runway chips: ⟂ cross and ↓ tail (medians of the members), ↑ head (projection of the median direction and gust), with gusts",
        "airfield.tip": "End {d}: crosswind {x} kt (p10-p90 {xl}-{xh}); {kind} {v} kt. With gusts (the rule of the event), median of the members at +{h} h, uncorrected. ⟂ crosswind, ↓ tailwind, ↑ headwind.",
        "airfield.tip_hw": "End {d}: crosswind {x} kt (p10-p90 {xl}-{xh}, median of the members); {kind} {v} kt, projection of the median direction and gust (not a median of the members). With gusts (the rule of the event), at +{h} h, uncorrected. ⟂ crosswind, ↓ tailwind, ↑ headwind.",
        "airfield.kind.tw": "tailwind",
        "airfield.kind.hw": "headwind",
        "airfield.tw": "TW",
        "airfield.hw": "HW",
        "airfield.compass": "Wind at the slider hour: {kt} kt from {dir}°",
        "airfield.gust": "Gusts {g} kt",
        "airfield.range": "Speed p10-p90 of the members: {a}-{b} kt",
        "airfield.fog": "Fog veil: probability of the night {p} %",
        "tile.clim.usual": "Usual frequency at this time of year: {p} %",
        "airport.ref": "reference",
        "airport.ref_hint": "Click to show or hide this reference line",
        "airport.clim_ref": "Usual frequency (climatology)",
        "cmp.title": "How accurate the model is",
        "cmp.brier": "Brier: mean error of the probability.",
        "cmp.note": "Less error is the Brier skill score as a percentage; it compares models and does not change the probability shown. Figures of the closed test.",
        "cmp.vs_clim": "Against climatology",
        "cmp.vs_prev": "Against the previous model",
        "cmp.less": "{p} % less error than climatology",
        "cmp.less_ci": "{p} % less error than climatology (interval {lo} to {hi} %)",
        "cmp.more": "{p} % more error than climatology",
        "cmp.more_ci": "{p} % more error than climatology (interval {lo} to {hi} %)",
        "cmp.less_ref": "{p} % less error than the phase-2 reference (L0)",
        "cmp.less_ci_ref": "{p} % less error than the phase-2 reference (L0) (interval {lo} to {hi} %)",
        "cmp.more_ref": "{p} % more error than the phase-2 reference (L0)",
        "cmp.more_ci_ref": "{p} % more error than the phase-2 reference (L0) (interval {lo} to {hi} %)",
        "cmp.delta": "Brier difference {est} (interval {lo} to {hi}); negative is less error",
        "cmp.gap": "the latest model has {b}; the previous model (A0), {a}",
        "cmp.no_pct": "difference measured only in Brier (see the tooltip)",
        "cmp.tip_derived": "the interval in % is derived from that of the Brier difference and the Brier of climatology",
        "cmp.pair": "{b} % less error than climatology against {a} % of the previous model",
        "cmp.vs_raw": "Against raw ECMWF/NOAA",
        "cmp.raw_note": "Raw: the share of ensemble members that meet the event, with no post-processing.",
        "cmp.raw_less": "{p} % less error than the raw ensemble",
        "cmp.raw_less_ci": "{p} % less error than the raw ensemble (interval {lo} to {hi} %)",
        "cmp.raw_more": "{p} % more error than the raw ensemble",
        "cmp.raw_more_ci": "{p} % more error than the raw ensemble (interval {lo} to {hi} %)",
        "cmp.raw_pending": "pending calculation",
        "cmp.raw_src.phase_2": "phase 2",
        "cmp.raw_src.phase_6": "phase 6",
        "cmp.raw_src.descriptive_post_test": "descriptive, computed after opening the test",
        "cmp.raw_auc": "ranks better: AUC {a} against {b} of the raw ensemble",
        "cmp.raw_auc_worse": "ranks worse: AUC {a} against {b} of the raw ensemble",
        "cmp.raw_few": "few events",
        "cmp.alt_title": "Aloft: against the raw ensemble",
        "cmp.alt_note": "By zone, in climb, descent and cruise. Raw: the share of members that meet the event.",
        "cmp.alt_risk": "Risk",
        "cmp.also": "Also",
        "cmp.line": "Brier: mean error of the probability; bar = % less error.",
        "cmp.read": "How to read",
        "cmp.words": "Full table in words",
        "cmp.read1": "A bar to the right of 0 is less error than the reference; to the left, more error. The thin whisker is the interval.",
        "cmp.read2": "Solid bar: conclusive. Dashed outline: not conclusive (the interval crosses 0 or the test did not demonstrate it).",
        "cmp.read3": "test: closed test 2025-26. development: years of fitting, not a result. descr.: descriptive, computed after opening the test.",
        "cmp.read4": "The mark ‹ is a value below -100 %, clipped on the scale.",
        "cmp.read5": "AUC: how well the days of risk are ranked (0.5 is chance, 1 is perfect); the raw ensemble of icing and turbulence was only scored this way.",
        "cmp.chip_test": "test",
        "cmp.chip_dev": "development",
        "cmp.chip_desc": "descr.",
        "cmp.na": "not comparable",
        "cmp.none": "no measure",
        "cmp.legend_solid": "conclusive",
        "cmp.legend_dashed": "not conclusive",
        "cmp.legend_less": "less error",
        "cmp.legend_more": "more error",
        "cmp.hl_wind_clim": "Crosswind against climatology",
        "cmp.hl_wind_raw": "Crosswind against raw",
        "cmp.hl_fog_clim": "Fog against climatology",
        "cmp.hl_contrails_raw": "Contrails against raw",
        "cmp.hl_auc": "Icing and turbulence",
        "cmp.hl_mean": "median of {n} airports",
        "cmp.shows_clim": "climatology shown",
        "cmp.shows_clim_tip": "The panel shows the usual frequency (climatology) in this cell, so the model figures here are not what is on screen.",
        "cmp.shows_clim_worse": "The model was worse than climatology in the test, which is why the panel shows climatology.",
        "cmp.hl_auc_sub": "against {b} of the raw ensemble",
        "cmp.auc_ours": "ours",
        "cmp.auc_raw": "raw",
        "cmp.auc_scale": "AUC scale from 0.5 to 1.",
        "seal.more": "More detail",
        "slider.play": "Play the 72 hours",
        "slider.pause": "Pause",
        "slider.speed": "Speed {x}x (press to change)",
        "slider.film": "Play the 72 hours",
        "summary.cases": "Four ways of not having a number",
        "summary.case.low": "low probability: below 1 % (the exact value is in the tooltip)",
        "summary.case.nodata": "no data for that cell",
        "summary.case.hatch": "hatched: outside the validated range or the domain of the model",
        "summary.case.noprod": "hatched strip on the slider: no product at that lead",
        "members.by_model.short": "ECMWF {a} % · NOAA {b} %",
        "members.by_model.disagree": "models disagree",
        "cmp.noeval_short": "not evaluable",
        "cmp.noeval_fog": "not evaluable · {n} fog nights in the test",
        "cmp.noeval_fog_one": "not evaluable · 1 fog night in the test",
        "cmp.noeval_event": "not evaluable · {n} events in the test",
        "cmp.noeval_event_one": "not evaluable · 1 event in the test",
        "cmp.noeval_tip": "Fewer than 5 events in the test: the skill score means nothing here (the Brier score of climatology is almost 0). Raw figure: {raw}.",
        "cmp.shows_clim_nofog": "airport with no fog in the test: climatology is shown",
        "perf.title": "Reliability: when the model says X %, how often it happened",
        "perf.hist": "cases per bin (log scale)",
        "perf.all": "All airports (pooled)",
        "perf.none": "No table for this selection.",
        "perf.table": "Table of bins",
        "perf.bin": "Bin",
        "perf.n": "Cases",
        "perf.said": "Said",
        "perf.seen": "Happened",
        "perf.interval": "95 % interval",
        "perf.perfect": "perfect reliability",
        "perf.ours": "model (whisker: 95 % Wilson interval)",
        "perf.fewcases": "hollow: fewer than 30 cases",
        "perf.wilson": "whisker: 95 % Wilson interval",
        "perf.noint": "no interval",
        "perf.raw": "squares: raw GEFS",
        "perf.win_col": "By lead window (h)",
        "perf.win": "Lead",
        "perf.events": "events",
        "cmp.no_dev": "no development measure",
        "cmp.final": "Definitive verification: prospective window 2027",
        "cmp.src_closed": "In the 2025-26 test",
        "cmp.src_proc": "In development (phase {phase}, {years})",
        "cmp.src_dev": "In development (validation {period})",
        "cmp.inconclusive": "inconclusive",
        "cmp.tip_period": "Period {period}",
        "cmp.tip_cases": "{n} cases",
        "cmp.tip_events": "{n} events",
        "summary.card.open": "Open the airport sheet",
        "app.offline_gl": "No WebGL: flat map with the coastline; the altitude layers need it",
        "summary.bg.label": "Background of the map: altitude",
        "summary.cruise.chip": "At cruise · {fl}",
        "summary.cruise.chip_icing": "Climb and descent · {fl}",
        "summary.cruise.off": "Altitude background off",
        "summary.cruise.turnon": "Turn on",
        "summary.cruise.turnoff": "Turn off",
        "summary.legend.marks": "Marks: airport surface (crosswind | fog)",
        "summary.legend.bg_turb": "Background: altitude, {fl}. Wind in motion; turbulence zones from 10 %, outlined from 40 %",
        "summary.legend.bg_icing": "Background: altitude, {fl}. Icing zones (climb and descent) from 10 %, outlined from 40 %",
        "summary.bg.noupper": "No upper-air data for this day",
        "airport.event.wind": "Crosswind above the runway limit",
        "airport.event.fog": "Visibility below 800 m",
        "model.note.phase2": "Model of phase 2: post-processing of the IFS and GEFS ensembles (logistic, EMOS and network), delivered by the previous phase.",
        "model.note.b": "Model B of phase 7 (V5 for wind), shown here by default; what is known of it is in the seal and in the Model performance tab.",
        "model.note.b_alt": "Model B of phase 7 (V5 for wind), chosen as an alternative: not the model shown by default here; see the seal and the Model performance tab.",
        "model.note.b_fog": "Model B of phase 7 (N7 for fog), shown here by default; what is known of it is in the seal and in the Model performance tab.",
        "model.note.b_fog_alt": "Model B of phase 7 (N7 for fog), chosen as an alternative: not the model shown by default here; see the seal and the Model performance tab.",
        "model.note.a0_fog": "Model A0 (the frozen fog model of phase 3), shown here by default; what is known of it is in the seal and in the Model performance tab.",
        "model.note.a0_fog_alt": "Model A0 (the frozen fog model of phase 3), chosen for comparison: not the model shown by default here; see the seal and the Model performance tab.",
        "model.note.clim": "Climatology: how often the event happened in the past; it is not a forecast.",
        "seal.headline.nr": "Not evaluable in the closed test: too few events",
        "seal.headline.verified": "Verified: better than climatology",
        "seal.headline.procedure": "Procedure verified; this exact fit awaits 2027 data",
        "seal.headline.pending": "Pending verification with 2027 data",
        "seal.headline.worse": "Worse than climatology in the test",
        "seal.headline.none": "Climatology: the reference, no skill claimed",
        "seal.field2.previous_phase": "not applicable: model delivered by the previous phase",
        "summary.model.clim": "Climatology (post-hoc, E-3)",
        "summary.calibrated": "Crosswind and fog percentages are calibrated probabilities of the model named below (see Model performance); icing and turbulence are experimental scores.",
    },
    "es": {
        "map.pnoa_attribution": "Ortofoto: PNOA, Instituto Geográfico Nacional de España · CC BY 4.0 scne.es",
        "summary.head.wind": "Probabilidad de superar el límite de viento cruzado de la pista (máx. del día)",
        "summary.head.fog": "Probabilidad de visibilidad < 800 m / LVP la noche siguiente",
        "summary.col.status": "Estado",
        "summary.status.verified": "verificado",
        "summary.status.verified.long": "Verificado: habilidad frente a la climatología demostrada",
        "summary.status.procedure": "procedimiento verificado",
        "summary.status.procedure.long": "Procedimiento verificado; habilidad frente a la climatología no demostrada",
        "summary.status.worse": "peor que la climatología",
        "summary.status.worse.long": "Peor que la climatología en el test cerrado",
        "summary.status.pending": "pendiente 2027",
        "summary.status.pending.long": "Pendiente de la ventana de 2027: aún no hay evidencia suficiente",
        "summary.status.none": "climatología",
        "summary.status.none.long": "Climatología: no se afirma ninguna habilidad",
        "summary.model.improved": "Modelo mejorado (fase 7)",
        "summary.model.phase2": "Modelo de la fase 2 (entregado por la fase anterior)",
        "summary.model.a0": "Procedimiento congelado A0 (fase 7)",
        "summary.model.a0fog": "Modelo de la fase 3 (congelado)",
        "peak.tag": "miembros sin corregir",
        "tile.window.range": "Horas de mayor riesgo: {a}-{b} UTC",
        "tile.window.at": "Hora de mayor riesgo: hacia las {a} UTC",
        "airfield.xw": "Cruz.",
        "airfield.comp_note": "Etiquetas de pista: ⟂ cruzado y ↓ cola (medianas de los miembros), ↑ cara (proyección de la mediana de dirección y racha), con rachas",
        "airfield.tip": "Cabecera {d}: cruzado {x} kt (p10-p90 {xl}-{xh}); {kind} {v} kt. Con rachas (la regla del evento), mediana de los miembros a +{h} h, sin corregir. ⟂ cruzado, ↓ cola, ↑ cara.",
        "airfield.tip_hw": "Cabecera {d}: cruzado {x} kt (p10-p90 {xl}-{xh}, mediana de los miembros); {kind} {v} kt, proyección de la mediana de dirección y racha (no una mediana de los miembros). Con rachas (la regla del evento), a +{h} h, sin corregir. ⟂ cruzado, ↓ cola, ↑ cara.",
        "airfield.kind.tw": "cola",
        "airfield.kind.hw": "cara",
        "airfield.tw": "Cola",
        "airfield.hw": "Cara",
        "airfield.compass": "Viento a la hora del deslizador: {kt} kt de {dir}°",
        "airfield.gust": "Rachas de {g} kt",
        "airfield.range": "Velocidad p10-p90 de los miembros: {a}-{b} kt",
        "airfield.fog": "Veladura de niebla: probabilidad de la noche {p} %",
        "tile.clim.usual": "Frecuencia habitual en esta época: {p} %",
        "airport.ref": "referencia",
        "airport.ref_hint": "Clic para mostrar u ocultar esta línea de referencia",
        "airport.clim_ref": "Frecuencia habitual (climatología)",
        "cmp.title": "Cuánto acierta el modelo",
        "cmp.brier": "Brier: error medio de la probabilidad.",
        "cmp.note": "Menos error es el índice de habilidad de Brier expresado en porcentaje; compara modelos y no cambia la probabilidad que se muestra. Cifras del test cerrado.",
        "cmp.vs_clim": "Frente a la climatología",
        "cmp.vs_prev": "Frente al modelo anterior",
        "cmp.less": "un {p} % menos de error que la climatología",
        "cmp.less_ci": "un {p} % menos de error que la climatología (intervalo {lo} a {hi} %)",
        "cmp.more": "un {p} % más de error que la climatología",
        "cmp.more_ci": "un {p} % más de error que la climatología (intervalo {lo} a {hi} %)",
        "cmp.less_ref": "un {p} % menos de error que la referencia de la fase 2 (L0)",
        "cmp.less_ci_ref": "un {p} % menos de error que la referencia de la fase 2 (L0) (intervalo {lo} a {hi} %)",
        "cmp.more_ref": "un {p} % más de error que la referencia de la fase 2 (L0)",
        "cmp.more_ci_ref": "un {p} % más de error que la referencia de la fase 2 (L0) (intervalo {lo} a {hi} %)",
        "cmp.delta": "Diferencia de Brier {est} (intervalo {lo} a {hi}); negativo es menos error",
        "cmp.gap": "el modelo más reciente comete {b}; el modelo anterior (A0), {a}",
        "cmp.no_pct": "diferencia medida solo en Brier (ver el tooltip)",
        "cmp.tip_derived": "el intervalo en % se deriva del de la diferencia de Brier y del Brier de la climatología",
        "cmp.pair": "un {b} % menos de error que la climatología frente al {a} % del modelo anterior",
        "cmp.vs_raw": "Frente a ECMWF/NOAA en bruto",
        "cmp.raw_note": "En bruto: la proporción de miembros del conjunto que cumplen el evento, sin post-proceso.",
        "cmp.raw_less": "un {p} % menos de error que el conjunto en bruto",
        "cmp.raw_less_ci": "un {p} % menos de error que el conjunto en bruto (intervalo {lo} a {hi} %)",
        "cmp.raw_more": "un {p} % más de error que el conjunto en bruto",
        "cmp.raw_more_ci": "un {p} % más de error que el conjunto en bruto (intervalo {lo} a {hi} %)",
        "cmp.raw_pending": "pendiente de cálculo",
        "cmp.raw_src.phase_2": "fase 2",
        "cmp.raw_src.phase_6": "fase 6",
        "cmp.raw_src.descriptive_post_test": "descriptivo, calculado después de abrir el test",
        "cmp.raw_auc": "ordena mejor: AUC {a} frente a {b} del conjunto en bruto",
        "cmp.raw_auc_worse": "ordena peor: AUC {a} frente a {b} del conjunto en bruto",
        "cmp.raw_few": "pocos eventos",
        "cmp.alt_title": "En altura: frente al conjunto en bruto",
        "cmp.alt_note": "Por zona, en ascenso, descenso y crucero. En bruto: la proporción de miembros que cumplen el evento.",
        "cmp.alt_risk": "Riesgo",
        "cmp.also": "También",
        "cmp.line": "Brier: error medio de la probabilidad; barra = % de menos error.",
        "cmp.read": "Cómo leer",
        "cmp.words": "Tabla completa en palabras",
        "cmp.read1": "Una barra a la derecha del 0 es menos error que la referencia; a la izquierda, más error. El bigote fino es el intervalo.",
        "cmp.read2": "Barra sólida: concluyente. Contorno a trazos: no concluyente (el intervalo cruza el 0 o el test no lo demostró).",
        "cmp.read3": "test: test cerrado 2025-26. desarrollo: años de ajuste, no es un resultado. descr.: descriptivo, calculado después de abrir el test.",
        "cmp.read4": "La marca ‹ es un valor por debajo de −100 %, recortado en la escala.",
        "cmp.read5": "AUC: cómo de bien se ordenan los días de riesgo (0,5 es azar, 1 es perfecto); el conjunto en bruto de hielo y turbulencia solo se puntuó así.",
        "cmp.chip_test": "test",
        "cmp.chip_dev": "desarrollo",
        "cmp.chip_desc": "descr.",
        "cmp.na": "no comparable",
        "cmp.none": "sin medida",
        "cmp.legend_solid": "concluyente",
        "cmp.legend_dashed": "no concluyente",
        "cmp.legend_less": "menos error",
        "cmp.legend_more": "más error",
        "cmp.hl_wind_clim": "Viento frente a la climatología",
        "cmp.hl_wind_raw": "Viento frente al bruto",
        "cmp.hl_fog_clim": "Niebla frente a la climatología",
        "cmp.hl_contrails_raw": "Estelas frente al bruto",
        "cmp.hl_auc": "Hielo y turbulencia",
        "cmp.hl_mean": "mediana de {n} aeropuertos",
        "cmp.shows_clim": "se muestra la climatología",
        "cmp.shows_clim_tip": "El panel muestra aquí la frecuencia habitual (climatología), así que las cifras del modelo no son lo que se ve en pantalla.",
        "cmp.shows_clim_worse": "El modelo fue peor que la climatología en el test, por eso el panel muestra la climatología.",
        "cmp.hl_auc_sub": "frente a {b} del conjunto en bruto",
        "cmp.auc_ours": "nuestro",
        "cmp.auc_raw": "bruto",
        "cmp.auc_scale": "Escala de AUC de 0,5 a 1.",
        "seal.more": "Más detalle",
        "slider.play": "Reproducir las 72 horas",
        "slider.pause": "Pausa",
        "slider.speed": "Velocidad {x}x (pulsa para cambiar)",
        "slider.film": "Reproducir las 72 horas",
        "summary.cases": "Cuatro formas de no tener un número",
        "summary.case.low": "probabilidad baja: menos del 1 % (el valor exacto está en el tooltip)",
        "summary.case.nodata": "sin dato en esa celda",
        "summary.case.hatch": "trama: fuera del rango validado o del dominio del modelo",
        "summary.case.noprod": "franja de trama en el deslizador: sin producto en ese plazo",
        "members.by_model.short": "ECMWF {a} % · NOAA {b} %",
        "members.by_model.disagree": "modelos en desacuerdo",
        "cmp.noeval_short": "no evaluable",
        "cmp.noeval_fog": "no evaluable · {n} noches de niebla en el test",
        "cmp.noeval_fog_one": "no evaluable · 1 noche de niebla en el test",
        "cmp.noeval_event": "no evaluable · {n} eventos en el test",
        "cmp.noeval_event_one": "no evaluable · 1 evento en el test",
        "cmp.noeval_tip": "Menos de 5 eventos en el test: el índice de habilidad no significa nada aquí (el Brier de la climatología es casi 0). Cifra cruda: {raw}.",
        "cmp.shows_clim_nofog": "aeropuerto sin niebla en el test: se muestra la climatología",
        "perf.title": "Fiabilidad: cuando el modelo dice X %, pasó Y %",
        "perf.hist": "casos por tramo (escala log)",
        "perf.all": "Todos (agrupado)",
        "perf.none": "No hay tabla para esta selección.",
        "perf.table": "Tabla de tramos",
        "perf.bin": "Tramo",
        "perf.n": "Casos",
        "perf.said": "Dijo",
        "perf.seen": "Pasó",
        "perf.interval": "Intervalo al 95 %",
        "perf.perfect": "fiabilidad perfecta",
        "perf.ours": "modelo (bigote: intervalo de Wilson al 95 %)",
        "perf.fewcases": "hueco: menos de 30 casos",
        "perf.wilson": "bigote: intervalo de Wilson al 95 %",
        "perf.noint": "sin intervalo",
        "perf.raw": "cuadrados: GEFS en bruto",
        "perf.win_col": "Por plazo (h)",
        "perf.win": "Plazo",
        "perf.events": "eventos",
        "cmp.no_dev": "sin medida de desarrollo",
        "cmp.final": "Verificación definitiva: ventana prospectiva 2027",
        "cmp.src_closed": "En el test 2025-26",
        "cmp.src_proc": "En desarrollo (fase {phase}, {years})",
        "cmp.src_dev": "En desarrollo (validación {period})",
        "cmp.inconclusive": "no concluyente",
        "cmp.tip_period": "Periodo {period}",
        "cmp.tip_cases": "{n} casos",
        "cmp.tip_events": "{n} eventos",
        "summary.card.open": "Abrir la ficha del aeropuerto",
        "app.offline_gl": "Sin WebGL: mapa plano con la costa; las capas de altura lo necesitan",
        "summary.bg.label": "Fondo del mapa: altura",
        "summary.cruise.chip": "En crucero · {fl}",
        "summary.cruise.chip_icing": "En ascenso y descenso · {fl}",
        "summary.cruise.off": "Fondo de altura apagado",
        "summary.cruise.turnon": "Encender",
        "summary.cruise.turnoff": "Apagar",
        "summary.legend.marks": "Marcas: superficie del aeropuerto (viento cruzado | niebla)",
        "summary.legend.bg_turb": "Fondo: altura, {fl}. Viento en movimiento; zonas de turbulencia desde el 10 %, con contorno desde el 40 %",
        "summary.legend.bg_icing": "Fondo: altura, {fl}. Zonas de hielo (ascenso y descenso) desde el 10 %, con contorno desde el 40 %",
        "summary.bg.noupper": "Sin datos de altura este día",
        "airport.event.wind": "Viento cruzado por encima del límite de pista",
        "airport.event.fog": "Visibilidad inferior a 800 m",
        "model.note.phase2": "Modelo de la fase 2: posproceso de los conjuntos IFS y GEFS (logístico, EMOS y red), entregado por la fase anterior.",
        "model.note.b": "Modelo B de la fase 7 (V5 en viento), el que se muestra aquí por defecto; lo que se sabe de él está en el sello y en la pestaña Rendimiento del modelo.",
        "model.note.b_alt": "Modelo B de la fase 7 (V5 en viento), elegido como alternativa: no es el que se muestra por defecto aquí; véase el sello y la pestaña Rendimiento del modelo.",
        "model.note.b_fog": "Modelo B de la fase 7 (N7 en niebla), el que se muestra aquí por defecto; lo que se sabe de él está en el sello y en la pestaña Rendimiento del modelo.",
        "model.note.b_fog_alt": "Modelo B de la fase 7 (N7 en niebla), elegido como alternativa: no es el que se muestra por defecto aquí; véase el sello y la pestaña Rendimiento del modelo.",
        "model.note.a0_fog": "Modelo A0 (el modelo congelado de niebla de la fase 3), el que se muestra aquí por defecto; lo que se sabe de él está en el sello y en la pestaña Rendimiento del modelo.",
        "model.note.a0_fog_alt": "Modelo A0 (el modelo congelado de niebla de la fase 3), elegido para comparar: no es el que se muestra por defecto aquí; véase el sello y la pestaña Rendimiento del modelo.",
        "model.note.clim": "Climatología: con qué frecuencia ocurrió el suceso en el pasado; no es un pronóstico.",
        "seal.headline.nr": "No evaluable en el test cerrado: pocos eventos",
        "seal.headline.verified": "Verificado: mejora a la climatología",
        "seal.headline.procedure": "Procedimiento verificado; este ajuste, pendiente de datos de 2027",
        "seal.headline.pending": "Pendiente de verificar con datos de 2027",
        "seal.headline.worse": "Peor que la climatología en el test",
        "seal.headline.none": "Climatología: la referencia, sin habilidad que afirmar",
        "seal.field2.previous_phase": "no aplica: modelo entregado por la fase anterior",
        "summary.model.clim": "Climatología (post-hoc, E-3)",
        "summary.calibrated": "Los porcentajes de viento cruzado y niebla son probabilidades calibradas del modelo que se indica debajo (véase Rendimiento del modelo); engelamiento y turbulencia son puntuaciones experimentales.",
    },
}
LANGS = ("en", "es")


class SiteError(RuntimeError):
    """The site cannot be written (vendored library altered, a file that does not follow its schema...)."""


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# =========================================================================== vendored library
def check_vendor() -> dict[str, str]:
    """``{file: sha256}`` of the vendored files; stops if one differs from ``SHA256SUMS`` (the library is never edited)."""
    want = {}
    for line in (VENDOR_DIR / "SHA256SUMS").read_text().splitlines():
        if line.strip():
            h, name = line.split(None, 1)
            want[name.strip()] = h
    got = {}
    for name, h in want.items():
        p = VENDOR_DIR / name
        if not p.is_file():
            raise SiteError(f"vendor/{name} is missing")
        got[name] = sha256_bytes(p.read_bytes())
        if got[name] != h:
            raise SiteError(f"vendor/{name} does not match SHA256SUMS: the library must not be edited")
    return got


# =========================================================================== static data
def i18n_bundle() -> dict[str, dict[str, str]]:
    """``{lang: {key: text}}``: the dictionaries of T9 (imports resolved) over the provisional keys of this module."""
    try:
        from awr.panel import i18n
    except ImportError:  # T9 not there yet: only the provisional keys
        return {lang: dict(UI_EXTRA[lang]) for lang in LANGS}
    out = {}
    for lang in LANGS:
        d = dict(UI_EXTRA[lang])
        d.update(json.loads(i18n.bundle(lang)))
        out[lang] = d
    return out


def _etopo_dir(data_dir: Path | None) -> Path | None:
    """The folder with the ETOPO subset (``scripts/phase7_panel_terrain.py fetch``): ``<data dir>/static/etopo``; ``None``: the default one."""
    return Path(data_dir) / "static" / "etopo" if data_dir else None


def airports_static(paths=None, data_dir: Path | None = None) -> dict:
    from awr.panel import inputs, terrain

    coords = inputs.airport_coordinates(paths)
    elev = terrain.airport_elevations(inputs.read_runways(paths)["airports"], coords, _etopo_dir(data_dir))  # the Route section starts at it
    out = {}
    for icao in schema.AIRPORTS:
        lat, lon = coords[icao]
        out[icao] = {"name": AIRPORT_NAMES[icao], "lat": round(lat, 5), "lon": round(lon, 5),
                     "zone": "canarias" if icao in schema.CANARY_AIRPORTS else "iberia_baleares"}
        if icao in elev:
            out[icao]["elev_m"], out[icao]["elev_src"] = elev[icao]["m"], elev[icao]["src"]
    return {"schema": 1, "kind": "airports", "airports": out}


def runways_static(paths=None) -> dict:
    """Runway ends of the 12 airports: the AIP file for the ten of phase 7 and ``awr.runways`` for LEMD and LEMG.  Read only.

    Besides the ends, each airport carries what the sketch highlights, from ``awr.panel.surface`` (T4): ``pairs`` (the ends
    of each runway, reciprocal designators), ``event_id`` (the effective wind event: the E4 table, the frozen E3 at LEMD and
    LEMG) and ``event_ends`` (the ends that event looks at)."""
    from awr import runways as rw
    from awr.panel import inputs
    from awr.panel import surface as sf

    aip = inputs.read_runways(paths)
    events = inputs.read_event_assignment(paths) if paths is not None else inputs.read_event_assignment(inputs.PanelPaths.default())
    out = {}
    for icao in schema.AIRPORTS:
        if icao in aip["airports"]:
            ends = [{"d": e["designator"], "brg": e["true_bearing_deg"], "lat": e["lat"], "lon": e["lon"], "len": e["length_m"],
                     "w": e.get("width_m"), "disp": e.get("thr_displaced_m")} for e in aip["airports"][icao]["ad_2_12"]["ends"]
                    if e.get("lat") is not None]
        else:
            ends = [{"d": e.designator, "brg": e.true_bearing_deg, "lat": round(e.lat, 6), "lon": round(e.lon, 6), "len": e.length_m,
                     "w": None, "disp": e.thr_displaced_m or None} for e in rw.RUNWAYS[icao]]
        event = events.get(icao)
        event = sf.FROZEN_EVENT.get(icao) if event in (None, "nr") else event
        out[icao] = {"ends": ends, "pairs": [list(p) for p in sf.runway_pairs(icao, aip)], "event_id": event,
                     "event_ends": sf.event_ends(icao, event, aip) if event else []}
    return {"schema": 1, "kind": "runways", "airac": aip["aip_edition"]["airac"], "airports": out}


def coast_static(data_dir: Path | None = None) -> dict:
    """Natural Earth 1:50 000 000 coastline clipped to the display domain (the offline fallback map, plan 2.2).
    Without the file the collection is empty and ``available`` is false: the panel says so, it does not break."""
    if data_dir is None:
        from awr import config

        data_dir = config.DATA_DIR
    p = Path(data_dir) / "naturalearth" / COAST_FILE
    feats: list[dict] = []
    if p.is_file():
        x0, y0, x1, y1 = COAST_BOX
        for f in json.loads(p.read_text())["features"]:
            g = f["geometry"]
            lines = g["coordinates"] if g["type"] == "MultiLineString" else [g["coordinates"]] if g["type"] == "LineString" else []
            for line in lines:
                run: list[list[float]] = []
                for lon, lat, *_ in line:
                    if x0 <= lon <= x1 and y0 <= lat <= y1:
                        pt = [round(lon, 2), round(lat, 2)]
                        if not run or run[-1] != pt:
                            run.append(pt)
                    else:
                        if len(run) > 1:
                            feats.append({"type": "Feature", "properties": {}, "geometry": {"type": "LineString", "coordinates": run}})
                        run = []
                if len(run) > 1:
                    feats.append({"type": "Feature", "properties": {}, "geometry": {"type": "LineString", "coordinates": run}})
    return {"type": "FeatureCollection", "features": feats, "available": bool(feats), "source": "Natural Earth 1:50m coastline"}


def models_static(served: dict | None) -> dict:
    """Which model is behind each arm of each cell, from ``served.json``: ``phase2`` (the artifact of the previous phase), ``a0`` (the
    frozen procedure of phase 7) or ``b`` (the new model of phase 7).  Without ``served`` the page takes A0 as ``a0`` and B as ``b``."""
    cells: dict[str, dict[str, str]] = {}
    for c in (served or {"cells": []})["cells"]:
        cells[f"{c['zone']}|{c['risk']}"] = {arm: "phase2" if "phase2" in str(art) else "a0" if arm == "A0" else "b"
                                             for arm, art in (c.get("arms") or {}).items()}
    return {"schema": 1, "kind": "models", "cells": cells}


def dev_static(paths=None) -> dict:
    """The figures of development, for the cells that have no figure of the closed test for their latest model: read from ``results/phase7/m3``
    (``selection_{wind,fog}.json``: validation Brier of the new model G and of the previous one A0 per airport, years 2023-2024, a development filter,
    not a result) and ``results/phase7/descriptive_lemd_lemg`` (E-6: LEMG fog, B against climatology, 2025-26, out of sample but not blind).
    Only numbers that are in those files; a cell without one has no entry.  Read only."""
    root = Path(paths.repo if paths is not None else Path(__file__).resolve().parents[2]) / "results" / "phase7"
    cells: dict[str, dict] = {}
    for risk in ("wind", "fog"):
        f = root / "m3" / f"selection_{risk}.json"
        if not f.is_file():
            continue
        sel = json.loads(f.read_text())
        m = re.search(r"(\d{4})-(\d{4})", str(sel.get("note", "")))
        period = f"{m[1]}-{m[2]}" if m else None
        for a in sel.get("a0_validation", {}).get("per_airport", []):
            if period and a.get("brier_A0"):
                cells[f"{a['icao']}|{risk}"] = {"vsPrev": {
                    "p": round(100 * (a["brier_A0"] - a["brier_G"]) / a["brier_A0"], 2), "n": int(a["n"]), "period": period,
                    "source": f"results/phase7/m3/selection_{risk}.json", "note": str(sel.get("note", ""))}}
    d = root / "descriptive_lemd_lemg" / "summary.json"
    if d.is_file():
        for c in json.loads(d.read_text()).get("cells", []):
            if c.get("risk") == "fog" and c.get("bss_B_vs_C") is not None:  # the only cell of E-6 whose B is the default and has no test figure
                cells.setdefault(f"{c['icao']}|fog", {})["vsC"] = {
                    "p": round(100 * c["bss_B_vs_C"], 2), "lo": round(100 * c["bss_ci_lo"], 2), "hi": round(100 * c["bss_ci_hi"], 2),
                    "n": int(c["n_cases"]), "events": int(c["n_events"]), "period": "-".join(x[:4] for x in str(c["period"]).split("..")),
                    "source": "results/phase7/descriptive_lemd_lemg/summary.json", "note": str(c.get("label", ""))}
    return {"schema": 1, "kind": "devfigs", "cells": cells}


def testfigs_static(paths=None) -> dict:
    """The figures of the closed test 2025-26 for the ten airports of phase 7, from ``results/phase7/test``: ``served.csv`` (BSS of B and of A0 against
    climatology, per airport and risk) and ``contrasts.csv`` (``B`` against ``C`` and ``B`` against ``A0``, with the interval of the difference of Brier and the
    verdict).  The interval of the BSS is derived from that of the Brier difference and the Brier of climatology (``BS_C = -estimate / BSS_B``; only where
    ``|BSS_B| > 0.02``); the raw Brier figures go to the tooltip.  Read only; a cell not in the files has no entry."""
    import pandas as pd

    d = Path(paths.repo if paths is not None else Path(__file__).resolve().parents[2]) / "results" / "phase7" / "test"
    fs, fc = d / "served.csv", d / "contrasts.csv"
    if not (fs.is_file() and fc.is_file()):
        return {"schema": 1, "kind": "testfigs", "cells": {}}
    served, con = pd.read_csv(fs), pd.read_csv(fc)
    num = lambda v: None if v is None or v != v else float(v)  # noqa: E731
    cells: dict[str, dict] = {}
    for r in served.itertuples():
        key = f"{r.icao}|{r.hazard}"

        def row(cmp_id):
            m = con[(con["contrast_id"] == f"seal.{r.hazard}.{r.icao}.{cmp_id}") & (con["statistic"] == "brier_diff")]
            return None if m.empty else m.iloc[0]

        bc, ba = row("B-C"), row("B-A0")
        c = {"vsC": {"p": round(100 * float(r.bss_B), 2), "verdict": None if bc is None else str(bc["verdict"]), "n": None if bc is None else int(bc["n_cases"]),
                     "est": None if bc is None else num(bc["estimate"]), "ci_lo": None if bc is None else num(bc["ci_lo"]), "ci_hi": None if bc is None else num(bc["ci_hi"])},
             "vsPrev": {"b": round(100 * float(r.bss_B), 2), "a0": round(100 * float(r.bss_A0), 2), "gap": round(100 * (float(r.bss_B) - float(r.bss_A0)), 2),
                        "verdict": None if ba is None else str(ba["verdict"]), "n": None if ba is None else int(ba["n_cases"]),
                        "est": None if ba is None else num(ba["estimate"]), "ci_lo": None if ba is None else num(ba["ci_lo"]), "ci_hi": None if ba is None else num(ba["ci_hi"])}}
        v = c["vsC"]
        if v["est"] is not None and v["ci_lo"] is not None and abs(float(r.bss_B)) > 0.02 and v["est"] != 0:
            bs_c = -v["est"] / float(r.bss_B)
            if bs_c > 0:
                v["lo"], v["hi"] = round(100 * -v["ci_hi"] / bs_c, 2), round(100 * -v["ci_lo"] / bs_c, 2)
        cells[key] = c
    # events in the closed test (``cells.csv``, the main subset of each hazard: wind ``{"event": "main"}``, fog ``{"event": "V800", "night": 1}``): below 5 a skill score means nothing
    fcells = d / "cells.csv"
    if fcells.is_file():
        main = {"wind": {"event": "main"}, "fog": {"event": "V800", "night": 1}}
        for r in pd.read_csv(fcells).itertuples():
            if r.hazard in main and json.loads(r.subset) == main[r.hazard] and f"{r.icao}|{r.hazard}" in cells:
                cells[f"{r.icao}|{r.hazard}"]["events"] = {"with": int(r.units_with), "without": int(r.units_without)}
    return {"schema": 1, "kind": "testfigs", "cells": cells, "period": "2025-26", "source": "results/phase7/test/{served,contrasts,cells}.csv"}


def vsraw_static(paths=None) -> dict:
    """The third column of the comparison, «against the raw ECMWF/NOAA ensemble»: ``results/phase7/panel/vs_raw.json`` as it is (``awr.panel.vs_raw``).
    Without the file the page says nothing is computed yet."""
    d = Path(paths.panel_cells_dir if paths is not None else Path(__file__).resolve().parents[2] / "results" / "phase7" / "panel") / "vs_raw.json"
    if d.is_file():
        return json.loads(d.read_text())
    return {"schema": 1, "kind": "vs_raw", "cells": {}}


def perf_static(paths=None) -> dict:
    """«Model performance»: ``results/phase7/panel/perf_final.json`` as it is (``awr.panel.perf_final``: reliability with Wilson intervals, skill by lead window, the altitude
    tables of phases 4 to 6).  Without the file the tab simply has no reliability section."""
    d = Path(paths.panel_cells_dir if paths is not None else Path(__file__).resolve().parents[2] / "results" / "phase7" / "panel") / "perf_final.json"
    return json.loads(d.read_text()) if d.is_file() else {"schema": 1, "kind": "perf_final", "cells": {}}


def cases_static(paths=None) -> dict:
    """The two real days of «Does it work?» (``results/phase7/panel/cases.json``, ``scripts/phase7_panel_cases.py``): a hit and a false alarm of the wind forecast
    at Madrid, chosen by a fixed rule on the 2025-26 test that was already opened (valid times before 2026-12-01).  Without the file the screen has no cases."""
    d = Path(paths.panel_cells_dir if paths is not None else Path(__file__).resolve().parents[2] / "results" / "phase7" / "panel") / "cases.json"
    return json.loads(d.read_text()) if d.is_file() else {"schema": 1, "cases": []}


def nowverif_static(paths=None) -> dict:
    """The 0-6 h block of Verification (``awr.panel.nowverif``): pending until the closed test of phase 8 has been opened."""
    from awr.panel import nowverif

    repo = Path(paths.repo) if paths is not None else Path(__file__).resolve().parents[2]
    return nowverif.build(repo / "results" / "phase8")


HOW_FILE = Path(__file__).resolve().parent / "data" / "how_it_works.json"


def how_static(lang: str) -> dict:
    """The «How it works» tab for one language: the language's part of ``data/how_it_works.json`` (made by ``scripts/render_how_it_works.py``) as it is,
    in the envelope of the site files (``schema`` is the panel's, the document's own is ``source_schema``).  One file per language: the page loads only
    the one in use."""
    if lang not in LANGS:
        raise SiteError(f"unknown language {lang!r}")
    src = json.loads(HOW_FILE.read_text(encoding="utf-8"))
    return {"schema": 1, "kind": "how_it_works", "lang": lang, "source_schema": src["schema"], "doc": src[lang]}


def days_index(keys, lost=None) -> dict:
    """What the site has: the days with a ``meta``, the latest, the months of observation per airport and, when the capture
    registered passes it lost (``lost``: ``[{"pass_date", "cause"}]``), those days with their cause (the history shows them
    as lost, not as missing)."""
    days = sorted({k.split("/")[1] for k in keys if re.fullmatch(r"days/\d{8}/meta", k)})
    obs: dict[str, list[str]] = {}
    for k in keys:
        m = re.fullmatch(r"obs/([A-Z]{4})/(\d{4}-\d{2})", k)
        if m:
            obs.setdefault(m[1], []).append(m[2])
    out = {"schema": 1, "kind": "index", "days": days, "latest": days[-1] if days else None,
           "obs": {a: sorted(v) for a, v in sorted(obs.items())}}
    if lost:
        out["lost"] = sorted(({"pass_date": str(x["pass_date"]), "cause": str(x["cause"])} for x in lost), key=lambda x: (x["pass_date"], x["cause"]))
    return out


# =========================================================================== assets
def app_css() -> str:
    """The palette's variables and seal rules (``awr.panel.palette``), the layout of ``web/app.css`` and the rules of the screens
    of T12 (``web/screens.css``: history, scoreboard, verification)."""
    head = "/* generated from awr/panel/palette.py: do not edit */\n" + palette.css_variables() + palette.seal_css() + "\n"
    extra, small, maps, flight = WEB_DIR / "screens.css", WEB_DIR / "responsive.css", WEB_DIR / "maps.css", WEB_DIR / "flight.css"  # flight.css (Flight, Does it work?, the phone's bottom bar) and responsive.css last: the phone and tablet layouts override the desktop ones
    return head + (WEB_DIR / "app.css").read_text() + (extra.read_text() if extra.is_file() else "") + (maps.read_text() if maps.is_file() else "") + (small.read_text() if small.is_file() else "") + (flight.read_text() if flight.is_file() else "")


def js_files() -> list[str]:
    """The scripts that exist, in loading order; ``core.js`` is required."""
    if not (WEB_DIR / "js" / "core.js").is_file():
        raise SiteError("web/js/core.js is missing")
    return [n for n in JS_ORDER if (WEB_DIR / "js" / f"{n}.js").is_file()]


def index_html() -> str:
    tpl = (WEB_DIR / "index.html").read_text()
    scripts = "\n".join(f'<script src="assets/js/{n}.js"></script>' for n in js_files())
    if "{{SCRIPTS}}" not in tpl:
        raise SiteError("web/index.html has no {{SCRIPTS}} placeholder")
    return tpl.replace("{{SCRIPTS}}", scripts)


# =========================================================================== writing
def _write(out: Path, rel: str, data: bytes, manifest: dict[str, str]) -> None:
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.is_file() or p.read_bytes() != data:  # untouched files keep their mtime: a rebuild changes nothing
        p.write_bytes(data)
    manifest[rel] = sha256_bytes(data)


def validate_files(files: Mapping[str, object]) -> None:
    """Every file of the day against its schema (``awr.panel.schema``); a file with no schema for its key is refused."""
    for key, obj in files.items():
        schema.validate(schema.kind_of(key), obj, key)


def write_site(out: Path | str, files: Mapping[str, dict], *, paths=None, data_dir: Path | None = None, lost=None,
               served: dict | None = None) -> dict[str, str]:
    """Write the site under ``out`` and return ``{relative path: sha256}`` of every file.

    ``files`` is ``{data key: object}`` (``days/D/{meta,surface,upper}``, ``obs/ICAO/YYYY-MM``, ``score/provisional``,
    ``static/{seals,verification}``).  Nothing is written if one of them does not follow its schema.  ``lost``: the lost
    passes of the capture's registry, listed in ``days/index``.  ``served``: ``served.json``, to say which model is behind
    each arm of each cell (``static/models``)."""
    out = Path(out)
    validate_files(files)
    vendor = check_vendor()
    if served is None and paths is not None:  # the model behind each arm of each cell: from the served.json of the same results
        sp = Path(paths.panel_cells_dir) / "served.json"
        if sp.is_file():
            served = json.loads(sp.read_text())
    static = {
        "static/i18n": i18n_bundle(), "static/airports": airports_static(paths, data_dir), "static/runways": runways_static(paths),
        "static/palette": json.loads(palette.palette_json()), "static/coast": coast_static(data_dir),
        "days/index": days_index(files, lost), "static/models": models_static(served), "static/devfigs": dev_static(paths), "static/testfigs": testfigs_static(paths), "static/vsraw": vsraw_static(paths), "static/perf": perf_static(paths), "static/cases": cases_static(paths),
        "static/nowverif": nowverif_static(paths),
        **{f"static/how_{lang}": how_static(lang) for lang in LANGS},
    }
    from awr.panel import terrain

    terr = terrain.terrain_static(_etopo_dir(data_dir))  # the terrain of the Route section; without the download the section has none
    # always written, so the page never asks for a file that is not there (a failed script load counts as an error of the page)
    static["static/terrain"] = terr if terr is not None else {"schema": 1, "kind": "terrain", "available": False}
    for key, obj in static.items():
        schema.assert_public(obj, key)
    manifest: dict[str, str] = {}
    _write(out, "index.html", index_html().encode(), manifest)
    _write(out, "assets/app.css", app_css().encode(), manifest)
    for n in js_files():
        _write(out, f"assets/js/{n}.js", (WEB_DIR / "js" / f"{n}.js").read_bytes(), manifest)
    for name in VENDOR_FILES:
        _write(out, f"assets/vendor/{name}", (VENDOR_DIR / name).read_bytes(), manifest)
    assert set(vendor) <= set(VENDOR_FILES)
    for key, obj in {**static, **files}.items():
        _write(out, f"data/{key}.js", schema.to_js(key, obj).encode(), manifest)
    return dict(sorted(manifest.items()))
