"""README.md, README.es.md, docs/phases*.md, docs/crosswind.md and docs/airports_results.md: every result
figure comes from results/.

1. Rendering the documents from results/ must leave them unchanged (no stale or hand-edited number inside a
   generated region).
2. Hand-written text (outside generated regions) may not contain decimal numbers or percentages other than
   fixed definitions (render_readme.STATIC_NUMBERS).
3. Each Spanish document (README.es.md, docs/phases.es.md) carries the same figures, links, images and
   generated regions as its English twin, and each carries the language switch line.
4. The README overview shows the final model of each hazard, the opening count of each test (never «once»
   across the board), and only references from the checked list.
5. The key-results figure (docs/img/key_results*.png) carries, in its own PNG metadata, the numbers it draws, and
   they equal what results/ says (read here without going through render_readme).
6. Scientific wording: calibrated probability vs experimental risk score per hazard, contrails as «conditions
   favourable», badges that state only checkable facts, the author section.
"""
import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import render_readme as R  # noqa: E402

pytestmark = pytest.mark.skipif(
    not all((r / "summary.json").is_file() for r in (R.RES, R.RES2, R.RES3, R.RES5, R.RES6, R.RES6 / "iagos", R.RES6 / "opensky",
                                                      R.RES7 / "test")),
    reason="no phase-1/3/5/6/7 results")

READMES = {"en": R.REPO / "README.md", "es": R.README_ES}
PAIRS = {"readme": (R.REPO / "README.md", R.README_ES), "phases": (R.PHASES, R.PHASES_ES)}
SWITCH_TARGETS = {"README.es.md", "README.md", "phases.es.md", "phases.md"}


def decimals(text, *, decimal_comma=False):
    if decimal_comma:
        text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    return re.findall(r"[-+]?\d+\.\d+", text)


def test_documents_match_results():
    exp = R.expected(R.load())
    assert {R.PHASES, R.PHASES_ES} <= set(R.TARGETS), "docs/phases*.md must be checked"
    for path in R.TARGETS:
        text = path.read_text()
        assert R.render_target(path, text, exp) == text, f"{path.name} is stale: run scripts/render_readme.py"


@pytest.mark.parametrize("path", R.TARGETS, ids=lambda p: p.name)
def test_no_hand_written_figures(path):
    found = R.static_numbers(path.read_text())
    assert not found, f"{path.name}: figures outside generated regions: {found[:10]}"


@pytest.mark.parametrize("pair", PAIRS, ids=str)
def test_both_languages_share_figures_links_and_regions(pair):
    en, es = (p.read_text() for p in PAIRS[pair])
    # same generated regions, same inline value keys, same images and links, in the same order
    assert [m[1] for m in R.BLOCK_RE.findall(en)] == [m[1] for m in R.BLOCK_RE.findall(es)]
    assert [m[1] for m in R.INLINE_RE.findall(en)] == [m[1] for m in R.INLINE_RE.findall(es)]
    link = re.compile(r"\]\(([^)#]+)\)")
    # Localized Shields URLs are checked by test_badges_state_only_checkable_facts.
    norm = lambda t: [x.replace(".es.md", ".md").replace(".es.png", ".png").replace(".es.gif", ".gif") for x in link.findall(t)  # noqa: E731
                      if Path(x).name not in SWITCH_TARGETS and not x.startswith("https://img.shields.io/badge/")]
    assert norm(en) == norm(es)
    # same figures (decimals only; integers inside counts differ in the thousands separator)
    assert decimals(R.strip_generated(en)) == decimals(R.strip_generated(es))
    assert decimals(en) == decimals(es, decimal_comma=pair == "readme")


def test_generated_blocks_carry_the_same_decimals_in_both_languages():
    exp = R.expected(R.load())
    for name in ("key-results", "key-results-table", "airports-skill", "verification", "verification-short", "panel-short", "limitations",
                 "limitations-full", "conclusions", "roadmap", "references", "phase1", "status", "phase2", "phase3", "phase4", "phase5", "phase6", "airports", "panel"):
        assert decimals(exp["en"][1][name]) == decimals(exp["es"][1][name], decimal_comma=True), name
    for key, val in exp["en"][0].items():
        assert decimals(val) == decimals(exp["es"][0][key]), key


def test_language_switch_lines():
    assert READMES["en"].read_text().splitlines()[2] == "English | [Español](README.es.md)"
    assert READMES["es"].read_text().splitlines()[2] == "[English](README.md) | Español"
    assert R.PHASES.read_text().splitlines()[2] == "English | [Español](phases.es.md)"
    assert R.PHASES_ES.read_text().splitlines()[2] == "[English](phases.md) | Español"


def test_readme_layout_and_footer():
    """The front page, in order: title and badges, the three-line opener, the demo line, the animated tour and the key-results
    figure, Key results (with the wind reliability figure), How it works (one Mermaid diagram), Research contributions, Limitations, How it is verified, Run it, Data and licences, Roadmap, About the
    author, References and the closing line. Everything else (by airport, test openings, how it works, the panel, the layout)
    is in docs/phases*.md."""
    for path, footer, heads, tour, fig in (
            (READMES["en"], "Developed with the assistance of AI tools.",
             ["Key results", "How it works", "Research contributions", "Limitations", "How it is verified", "Run it", "Data and licences",
              "Conclusions and future work", "Roadmap", "About the author", "References"], "docs/img/panel_tour.gif", "docs/img/key_results.png"),
            (READMES["es"], "Desarrollado con la ayuda de herramientas de IA.",
             ["Resultados principales", "Cómo funciona", "Aportaciones", "Limitaciones", "Cómo se verifica", "Cómo ejecutarlo", "Datos y licencias",
              "Conclusiones y trabajo futuro", "Hoja de ruta", "Sobre el autor", "Referencias"], "docs/img/panel_tour.es.gif", "docs/img/key_results.es.png")):
        text = path.read_text()
        assert text.rstrip().splitlines()[-1] == footer
        h2 = [x[3:] for x in text.splitlines() if x.startswith("## ")]
        assert h2 == heads, h2
        assert text.rstrip().splitlines()[-2] == "" and text.rstrip().splitlines()[-3] == "---"
        top = text.split("\n## ")[0]
        assert "<!-- BEGIN demo -->" in top and "<!-- BEGIN badges -->" in top
        assert top.index("<!-- END demo -->") < top.index(tour) < top.index(fig), "demo line, then the tour, then the key-results figure"
        assert "docs/img/phase7_panel_summary.png" not in text  # the tour replaces the static summary image
        assert text.count("```mermaid") == 1 and "docs/img/phase2_reliability_readme" in text  # one diagram, one reliability figure
        assert "What is original here" not in text and "Qué es aportación propia" not in text
        # the sections that left the front page are linked, not lost
        assert "docs/phases" in text and ("#how-it-is-verified" in text or "#cómo-se-verifica" in text)
        # the short sections are short: the folded ones (data, references) are the only long blocks
        short = R.strip_generated(text)
        assert len(short.split()) < 900, (path.name, len(short.split()))
    for path, heads in ((R.PHASES, ["What it does", "How it works", "Results by hazard", "Results by airport", "How it is verified", "Limitations in full",
                                    "The panel", "What comes from others", "Repository layout", "Reproduce each phase"]),
                        (R.PHASES_ES, ["Qué hace", "Cómo funciona", "Resultados por peligro", "Resultados por aeropuerto", "Cómo se verifica", "Limitaciones completas",
                                       "El panel", "Tomado de otros", "Estructura del repositorio", "Reproducir cada fase"])):
        text = path.read_text()
        h2 = [x[3:] for x in text.splitlines() if x.startswith("## ")]
        assert all(h in h2 for h in heads), (path.name, [h for h in heads if h not in h2])
        assert "```mermaid" in text, path.name
        for block in ("key-results-table", "airports-skill", "verification", "limitations-full", "panel-short"):
            assert f"<!-- BEGIN {block} -->" in text, (path.name, block)


def test_front_page_is_about_half_as_long_and_the_tour_gif_is_within_budget():
    """The README front page is short (the long tables and sections live in docs/phases*.md) and carries the panel tour."""
    from PIL import Image

    for path, limit in ((READMES["en"], 3500), (READMES["es"], 3800)):  # the old front page had 4,953 and 5,603 words
        assert len(path.read_text().split()) <= limit, path.name
    for name in ("panel_tour.gif", "panel_tour.es.gif"):
        gif = R.REPO / "docs" / "img" / name
        assert gif.is_file() and gif.stat().st_size <= 4_000_000, name
        with Image.open(gif) as im:
            assert im.size[0] <= 1200 and im.n_frames >= 100, (name, im.size, im.n_frames)
            total = 0
            for k in range(im.n_frames):
                im.seek(k)
                total += im.info.get("duration", 0)
        assert 12_000 <= total <= 25_000, (name, total)  # a 15-20 s tour
        assert f"docs/img/{name}" in READMES["es" if ".es." in name else "en"].read_text()
    assert (R.REPO / "scripts" / "render_panel_tour.py").is_file()


def test_opener_is_plain_and_its_number_comes_from_the_results():
    d = R.load()
    exp = R.expected(d)
    less = round(R.figure_values(d)["wind_vs_raw"]["values"]["LEMD"][0])
    en, es = exp["en"][1]["opener"], exp["es"][1]["opener"]
    assert f"with {less} % less error than the raw European and American ensemble forecasts" in en and "walk-forward" in en
    assert f"con un {less} % menos de error" in es and "walk-forward" in es
    # the summary comes first, with the same figure, the nowcast result and what is missing
    assert en.startswith("**In short.**") and es.startswith("**En resumen.**")
    assert f"At Madrid-Barajas it has {less} % less error than the raw forecasts" in en
    assert f"En Madrid-Barajas tiene un {less} % menos de error" in es
    assert "beats conditioned persistence" in en and "sealed prospective confirmation" in en
    assert "mejora a la persistencia condicionada" in es and "confirmación prospectiva sellada" in es
    for blk in (en, es):
        assert blk.count("\n\n") == 3  # a plain-language summary and the three short paragraphs
        for jargon in ("BSS", "AUC", "EMOS", "Brier", "CI"):
            assert jargon not in blk, jargon
    assert R.EXPERIMENTAL["en"].lower() in en.lower() and R.EXPERIMENTAL["es"].lower() in es.lower()
    # the opener sits right under the badges, before the demo line and the panel tour
    for path in READMES.values():
        text = path.read_text()
        assert text.index("<!-- END badges -->") < text.index("<!-- BEGIN opener -->") < text.index("<!-- BEGIN demo -->") < text.index("panel_tour")


def test_honest_framing_experimental_label_and_one_line_receipts():
    exp = R.expected(R.load())
    for lang, needles in (("en", ("built in a few {d}, with AI-assisted implementation", "not a blind pre-registration", "only truly blind evidence", "its receipts make that checkable")),
                          ("es", ("se construyó en {d}, con implementación asistida por IA", "no son un preregistro a ciegas", "única evidencia realmente a ciegas", "sus recibos permiten comprobarlo"))):
        for name in ("verification", "verification-short"):  # the README's six lines and the full design in docs/phases*.md
            ver = exp[lang][1][name]
            span = {"en": "weeks", "es": "unas semanas"}[lang]  # the same in the README and in docs/phases*.md
            for n in needles:
                assert n.format(d=span) in ver, (lang, name, n)
            if name == "verification":
                assert "RFC 3161" not in ver  # the stamps are in docs/phases*.md, one line of receipts here
            assert sum(1 for line in ver.splitlines() if "recibo" in line.lower() or "receipt" in line.lower()) == 2  # the framing line and the one receipts line
        short = exp[lang][1]["verification-short"]
        assert "few days" not in short and "pocos días" not in short and "unos días" not in short
        # the two public receipts repositories, linked from «How it is verified», worded so that it holds once they are public
        for url in (R.RECEIPTS_URL, R.RECEIPTS_NOWCAST_URL):
            assert f"]({url})" in short, (lang, url)
        assert R.RECEIPTS_URL == "https://github.com/francisco-hma/awr-receipts"
        assert R.RECEIPTS_NOWCAST_URL == "https://github.com/francisco-hma/awr-receipts-nowcast"
        assert "RFC 3161" in short and "A1-A4" in short and "DigiCert/Sectigo" in short
        assert ("are in" in short) if lang == "en" else ("están en" in short)
        assert "are public" not in short and "ya son públicos" not in short
        receipts_line = next(ln for ln in short.splitlines() if R.RECEIPTS_URL in ln)
        assert "public" not in receipts_line.lower() and "públic" not in receipts_line.lower()  # no claim about their visibility
        assert len([ln for ln in short.splitlines() if ln.startswith("- ")]) == 6 and "Not every test" not in short  # five or six lines and a link
        assert exp[lang][1]["limitations"].count("\n- ") == 5  # six bullets; the full list is in limitations-full
        assert exp[lang][1]["limitations-full"].count("\n- ") == 9  # ten bullets
        assert ("48r1" in exp[lang][1]["limitations"] and "50r1" in exp[lang][1]["limitations"]
                and "walk-forward" in exp[lang][1]["limitations"]), lang  # model upgrades and how the walk-forward mitigates them
        assert exp[lang][1]["key-results-table"].count(R.EXPERIMENTAL[lang]) == 2, lang  # the two rows of the full table
        # the front table: one metric per row; icing and turbulence say US only, experimental over Spain
        front = exp[lang][1]["key-results"]
        assert front.count("(experimental over Spain)" if lang == "en" else "(experimental sobre España)") == 2, lang
        assert front.count("|---|---|---|---|---|") == 1 and ("Verdicts of the rules" not in front and "Veredictos de las reglas" not in front), lang
    for path, needle in ((R.PHASES, "RFC 3161"), (R.PHASES_ES, "RFC 3161")):
        assert needle in path.read_text() and "awr/receipts.py" in path.read_text()
    for path in (R.PHASES, R.PHASES_ES):
        assert R.EXPERIMENTAL[R.lang_of(path)] in " ".join(R.strip_generated(path.read_text()).split()), path.name  # «What it does», next to icing and turbulence


def test_short_limitations_keep_the_whole_experimental_scores_sentence():
    exp = R.expected(R.load())
    assert ("Engelamiento y turbulencia son puntuaciones de riesgo experimentales (solo AUC, solo PIREP de EE. UU.); "
            "las estelas son condiciones favorables a la persistencia (aire sobresaturado de hielo), no estelas pronosticadas.\n"
            in exp["es"][1]["limitations"])
    assert ("Icing and turbulence are experimental risk scores (AUC only, US PIREPs only); "
            "contrails are conditions favourable to persistence (ice-supersaturated air), not forecast contrails.\n"
            in exp["en"][1]["limitations"])


def test_overview_blocks_carry_final_models_and_openings():
    d = R.load()
    exp = R.expected(d)
    en, es = exp["en"][1], exp["es"][1]
    k = en["key-results"] + en["key-results-table"]
    # final (delivered) models: wind phase 2 at LEMD/LEMG, fog X-I4-hgb, icing L2, turbulence L1, contrails L1
    for needle in ("+0.467 [+0.427, +0.503]", "+0.593 [+0.558, +0.627]", "+0.63 [+0.35, +1.30]", "+0.200 [+0.081, +0.299]",
                   "+0.114 [+0.063, +0.182]", "AUC 0.821 [0.794, 0.847]", "AUC 0.766 [0.747, 0.782]",
                   "+0.307 [+0.265, +0.347]", "+0.475 [+0.376, +0.552]", "partial success",
                   "primary model L1: AUC 0.807 [0.782, 0.834]", "(delivered model L2)", "Experimental risk score",
                   "Conditions favourable to persistent contrails"):
        assert needle in k, needle
    # the front table: one metric per row, both fog figures, the verdict words, the footnote on the wind mean
    for needle in ("30.0 % [27.4, 32.4]", "16.4 % [13.8, 19.1]", "less error at 11 of 12", "declared L1 +0.169 [+0.081, +0.240]",
                   "delivered +0.200 [+0.081, +0.299]", "| partial success |", "humidity, not observed contrails",
                   "+0.63 [+0.35, +1.30]; without GCLP and GCXO, about +0.07¹",
                   "¹ The mean is dominated by Gran Canaria (GCLP) and Tenerife Norte (GCXO)", "91 % of the gain"):
        assert needle in en["key-results"], needle
    for needle in ("| éxito parcial |", "humedad, no estelas observadas", "declarado L1 +0,169", "sin GCLP y GCXO, unos +0,07¹",
                   "¹ La media la dominan Gran Canaria (GCLP) y Tenerife Norte (GCXO)"):
        assert needle in es["key-results"], needle
    assert "Verdicts of the rules" not in en["key-results"] and "Veredictos de las reglas" not in es["key-results"], "the verdict paragraph stays in docs"
    assert "| Hazard |" in en["key-results-table"] and "Verdicts of the rules" in en["key-results-table"]
    assert "| Peligro |" in es["key-results-table"] and "Veredictos de las reglas" in es["key-results-table"]
    # on disk: the compact table is on the README front pages, the full table and the verdicts in docs/phases*.md
    for path, nxt, kr, anchor in (
            (READMES["en"], "## How it works", "## Key results", "docs/phases.md#results-by-hazard"),
            (READMES["es"], "## Cómo funciona", "## Resultados principales", "docs/phases.es.md#resultados-por-peligro")):
        front = path.read_text().split(nxt)[0].split(kr)[-1]
        assert front.count("|---|---|---|---|---|") == 1 and "<!-- BEGIN key-results-table -->" not in front, path.name
        assert front.count(anchor) == 1 and front.index(anchor) > front.index("docs/img/phase2_reliability_readme"), path.name
    for path in (R.PHASES, R.PHASES_ES):
        assert "<!-- BEGIN key-results-table -->" in path.read_text(), path.name
    # opening counts as recorded, per evaluation; «opened once» is never global
    ver = en["verification"]
    for row in ("| Phase 3: fog at Madrid | once |", "| Phase 4: icing | twice |", "| Phase 5: clear-air turbulence | twice |",
                "| Phase 6 step 1: contrails (soundings) | twice", "| Phase 6 step 2: contrails (IAGOS) | three times",
                "| Phase 7: closed test of the ten airports | once |"):
        assert row in ver, row
    assert "Not every test was opened only once" in ver and "No todos los tests se abrieron una sola vez" in es["verification"]
    # per airport: final-model cells, «not evaluable» below the minimum, GCLP fog on climatology
    ap = en["airports-skill"]
    assert ap.count("| ") >= 12 and "not evaluable (0 events); climatology shown" in ap and "Sevilla (LEZL)" in ap
    assert "Descriptive" in ap and "descriptivo" in es["airports-skill"]
    # the demo line links the Pages demo from the start (PAGES_LIVE); the placeholder text is kept for live=False
    assert R.PAGES_LIVE is True and R.PAGES_URL in en["demo"] and es["demo"].startswith("**Demo en vivo:** <")
    assert "coming when the repository is made public" in R.overview_demo("en", live=False)
    assert "llegará cuando el repositorio se haga público" in R.overview_demo("es", live=False)


def test_references_are_the_checked_list():
    refs = R.overview_references("en")
    assert refs.count("\n- ") == len(R.REFERENCES)
    for _, au, yr, *_rest in R.REFERENCES:
        assert f"{au} ({yr})" in refs
    assert all(r[7] is None or r[7].startswith("10.") for r in R.REFERENCES)
    assert "Ellrod and Knapp" not in refs  # not read for the project: the indices come from Sharman et al. (2006)


def test_spanish_number_format():
    assert R.nf(14148, "es") == "14 148" and R.nf(14148, "en") == "14,148"
    es = R.expected(R.load())["es"][1]["phase5"]
    assert "14 148" in es and "14,148" not in es
    text = READMES["es"].read_text()
    blocks = {name: body for _, name, body, _ in R.BLOCK_RE.findall(text)}
    for name, needles in (
            ("key-results", ("+0,467 [+0,427, +0,503]", "30,0 %", "AUC 0,720", "BSS -1,70 y -2,69", "+0,07.", "0,5 = azar")),
            ("limitations", ("GCLP -1,70, GCXO -2,69", "48r1 el 2023-06-27")),
            ("conclusions", ("+0,307 [+0,265, +0,347]", "30,0 % y un 16,4 %"))):
        assert all(needle in blocks[name] for needle in needles), name
        assert not decimals(blocks[name]), name
    assert "Python 3.12" in blocks["badges"]
    assert "CC BY 4.0" in blocks["data"] and "IGRA v2.2" in blocks["data"]
    assert "<https://doi.org/10.1175/1520-0493(1950)078<0001:VOFEIT>2.0.CO;2>" in blocks["references"]
    assert "v1.0" in blocks["roadmap"] and "v2.0" in blocks["roadmap"]
    assert "python3.12 -m venv" in text and "docs/img/key_results.es.png" in text


def test_roadmap_v2_scope_and_phase8_running():
    exp = R.expected(R.load())
    assert (R.REPO / "docs" / "v2-contrails-scope.md").is_file()
    for lang, terms, out in (("en", (("IFS ENS", "ISSR", "raw against humidity-corrected", "IAGOS 2023-24"),
                                     ("satellite detections", "AUC", "OpenSky", "MSG cloud mask", "declared beforehand"),
                                     ("Vaisala RS41", "sealed prospective window", "secondary", "dry bias"),
                                     ("Persistence", "IFS analysis 24 h earlier", "reference")),
                             ("flight-to-contrail attribution", "own detector", "CoCiP except as context", "operational product")),
                            ("es", (("IFS ENS", "ISSR", "cruda frente a corregida de humedad", "IAGOS 2023-24"),
                                    ("Detecciones de satélite", "AUC", "OpenSky", "máscara de nubes MSG", "declarado antes"),
                                    ("Vaisala RS41", "ventana prospectiva sellada", "secundaria", "sesgo seco"),
                                    ("Persistencia", "análisis del IFS 24 h antes", "referencia")),
                             ("atribución vuelo-estela", "detector propio", "CoCiP salvo como contexto", "producto operativo"))):
        roadmap = exp[lang][1]["roadmap"]
        heading, points = roadmap.split("v2.0", 1)[1].split("\n", 1)
        assert "docs/v2-contrails-scope.md" in heading
        assert "Not started." in heading if lang == "en" else "Sin empezar." in heading
        bullets = points.splitlines()
        assert len(bullets) == 5
        for line, needles in zip(bullets, (*terms, out), strict=True):
            assert line.startswith("  - ") and all(needle in line for needle in needles), (lang, line)
        # the old plan is gone
        low = roadmap.lower()
        for gone in ("contrail attribution", "plan b", "opencontrails", "google's contrails api", "advecting",
                     "atribución vuelo-estela por", "contrails api de google"):
            assert gone not in low.replace("flight-to-contrail attribution", ""), (lang, gone)
        # phase 8 is running, not done
        p8 = next(ln for ln in roadmap.splitlines() if "docs/nowcast.md" in ln)
        assert p8.startswith("- **Running: phase 8**" if lang == "en" else "- **En marcha: fase 8**")
        assert "Done" not in roadmap and "Hecha" not in roadmap
        assert ("not yet closed" in p8) if lang == "en" else ("aún no cerrada" in p8)


def test_front_table_has_the_phase8_rows_with_the_same_figures_in_both_languages():
    import json

    import pandas as pd

    t8 = R.REPO / "results" / "phase8" / "test"
    s = json.loads((t8 / "summary.json").read_text())
    c = pd.read_csv(t8 / "contrasts.csv").set_index("contrast_id")
    exp = R.expected(R.load())
    fog_top = max((a for a in s["airports"] if a["hazard"] == "fog"), key=lambda a: a["event_share"])
    for lang in ("en", "es"):
        front = exp[lang][1]["key-results"]
        rows = [ln for ln in front.splitlines() if "0-6 h" in ln and ln.startswith("|")]
        assert len(rows) == 2, lang
        wind, fog = rows
        loc = (lambda x: x.replace(".", ",")) if lang == "es" else (lambda x: x)
        # wind: H1; fog: H2; the BSS has no interval of its own and none is shown for it
        assert loc(f"{s['success']['wind']['bss_vs_P']:+.3f}") == ("+0,290" if lang == "es" else "+0.290")
        for row, hz, cid, dec in ((wind, "wind", "H1", 4), (fog, "fog", "H2", 5)):
            r = c.loc[cid]
            assert f"BSS {loc(format(s['success'][hz]['bss_vs_P'], '+.3f'))};" in row, (lang, hz)
            assert (f"{loc(format(r['estimate'], f'.{dec}f'))} [{loc(format(r['ci_lo'], f'.{dec}f'))}, "
                    f"{loc(format(r['ci_hi'], f'.{dec}f'))}]") in row, (lang, hz)
            assert "(Holm)" in row and ("demonstrated" if lang == "en" else "demostrado") in row
            assert "METAR + " in row and "2025-26" in row
        assert (f"only {s['reportable_airports']['fog']} of 11" if lang == "en" else f"solo {s['reportable_airports']['fog']} de 11") in fog
        assert f"{fog_top['icao']} holds {loc(format(100 * fog_top['event_share'], '.1f'))} %" in fog if lang == "en" else \
            f"{fog_top['icao']} concentra el {loc(format(100 * fog_top['event_share'], '.1f'))} %" in fog
        assert fog_top["icao"] == "GCXO" and round(100 * fog_top["event_share"], 1) == 56.5
        assert ("small gain" in fog) if lang == "en" else ("ganancia pequeña" in fog)
        assert ("blind confirmation is the prospective window" in wind) if lang == "en" else ("confirmación ciega es la ventana prospectiva" in wind)
        assert ("no interval of its own" in front) if lang == "en" else ("sin intervalo propio" in front)
    # the same digits in both languages (decimal comma in Spanish)
    assert decimals(exp["en"][1]["key-results"]) == decimals(exp["es"][1]["key-results"], decimal_comma=True)


def test_phase8_is_in_the_diagram_of_both_readmes():
    for path, label in ((READMES["en"], "METAR in real time + MSG clouds (level 2)"), (READMES["es"], "METAR en tiempo real + nubes MSG (nivel 2)")):
        text = path.read_text()
        diagram = text.split("```mermaid", 1)[1].split("```", 1)[0]
        assert f'M["{label}"] --> N["Nowcast 0-6 h"]' in diagram and "N --> E" in diagram and "N -.-> V" in diagram, path.name


def test_pages_link_and_linkedin_address():
    assert R.PAGES_LIVE is True and R.PAGES_URL == "https://francisco-hma.github.io/aviation-weather-risk/"
    assert R.LINKEDIN_URL == "https://www.linkedin.com/in/francisco-heras-martinez-amo"
    for path in READMES.values():
        text = path.read_text()
        assert R.PAGES_URL in text and R.LINKEDIN_URL in text
    header = (R.REPO / ".github" / "workflows" / "pages.yml").read_text().split("name: Pages demo")[0]
    assert "DISABLED" not in header and "PAGES_LIVE = True" in header
    assert (R.REPO / "docs" / "demo" / "index.html").is_file()


def test_phase5_status_row_is_done_with_headline():
    exp = R.expected(R.load())
    for lang in ("en", "es"):
        row = [x for x in exp[lang][1]["status"].splitlines() if x.startswith("| 5 |")][0]
        assert "AUC 0.766 [0.747, 0.782]" in row and "+0.129" in row and "docs/turbulence.md" in row


def test_phase6_status_row_and_block():
    exp = R.expected(R.load())
    for lang, done in (("en", "done (steps 1-3)"), ("es", "hecha (pasos 1-3)")):
        row = [x for x in exp[lang][1]["status"].splitlines() if x.startswith("| 6 |")][0]
        assert done in row and "BSS +0.307 [+0.265, +0.347]" in row and "docs/contrails.md" in row
        block = exp[lang][1]["phase6"]
        assert "+0.307 [+0.265, +0.347]" in block and "docs/img/phase6_headline.png" in block
        assert "+0.475 [+0.376, +0.552]" in block and "-0.068 [-0.113, -0.030]" in block
        assert "15.7 % [8.8, 24.0]" in block and "43 % [30, 64]" in block
        assert "modelled exposure, not observed contrails" in block.lower() or "exposición modelada" in block
        assert "docs/img/phase6_opensky_exposure.png" in block
        assert "docs/img/phase6_iagos_headline.png" in block and "+0.475 [+0.376, +0.552]" in row
        assert "2 753" in block if lang == "es" else "2,753" in block


def test_phase3_status_row_and_block():
    exp = R.expected(R.load())
    for lang, done in (("en", "done (success at LEMD; no skill at LEMG)"), ("es", "hecha (éxito en LEMD; sin habilidad en LEMG)")):
        row = [x for x in exp[lang][1]["status"].splitlines() if x.startswith("| 3 |")][0]
        assert done in row and "BSS +0.169 [+0.081, +0.240]" in row and "docs/fog.md" in row
        block = exp[lang][1]["phase3"]
        assert "+0.169 [+0.081, +0.240]" in block and "+0.164 [+0.089, +0.227]" in block
        assert "+0.200 [+0.081, +0.299]" in block and "docs/img/phase3_headline.png" in block


def test_phase2_status_row_and_block():
    exp = R.expected(R.load())
    for lang, cond in (("en", "conditional on IFS gust availability"), ("es", "condicionado a la disponibilidad de ráfaga IFS")):
        row = [x for x in exp[lang][1]["status"].splitlines() if x.startswith("| 2 |")][0]
        assert cond in row and "docs/phase2_results.md" in row
        block = exp[lang][1]["phase2"]
        assert cond in block and "L1c" in block and "docs/phase2_results.md" in block


def test_airports_headlines_as_declared():
    """Phase 7 (closed 2025+ test): the four headlines, as declared, with their denominators."""
    d = R.load()
    pr = {(h["hazard"], h["kind"]): h for h in R._p7_principal(d)}
    assert [pr[k]["reading"] for k in (("wind", "transfer"), ("wind", "improvement"), ("fog", "transfer"), ("fog", "improvement"))] \
        == ["peor", "demostrado", "no demostrado", "demostrado"]
    assert pr[("wind", "transfer")]["est"] == "-0.41 [-1.11, -0.12]" and pr[("wind", "improvement")]["est"] == "+0.63 [+0.35, +1.30]"
    assert pr[("fog", "transfer")]["est"] == "-0.001 [-0.066, +0.053]" and pr[("fog", "improvement")]["est"] == "+0.114 [+0.063, +0.182]"
    assert pr[("wind", "transfer")]["k_of_n"] == "8 de 10" and pr[("fog", "transfer")]["k_of_n"] == "2 de 9"
    assert R._p7_reportable(d, "fog") == ["LEPA", "GCXO"]
    for lang, of in (("en", "8 of 10"), ("es", "8 de 10")):
        assert of in R.p7_headline_table(d, lang)


def test_airports_served_and_means_agree_with_headlines():
    d = R.load()
    sw, sf = R._p7_served(d, "wind"), R._p7_served(d, "fog")
    assert list(sw[sw["served"] == "B"]["icao"]) == ["LEPA", "LEZL", "LEBB"] and list(sf[sf["served"] == "B"]["icao"]) == ["GCXO"]
    # the headline means are the means of the published per-airport BSS over the reportable airports
    for hz, s in (("wind", sw), ("fog", sf)):
        rep = s[s["icao"].isin(R._p7_reportable(d, hz))]
        r = R._p7_row(d, f"principal.{hz}.transfer")
        assert abs(rep["bss_A0"].mean() - r["estimate"]) < 1e-9
        r = R._p7_row(d, f"principal.{hz}.improvement")
        assert abs((rep["bss_B"] - rep["bss_A0"]).mean() - r["estimate"]) < 1e-9
    assert R._p7_drag(d)["icaos"] == ["GCLP", "GCXO"]
    # the three seals of an airport are paired on the same cases
    for hz in ("wind", "fog"):
        for i in R._p7_served(d, hz)["icao"]:
            assert len({int(R._p7_pair(d, hz, i, p)["n_cases"]) for p in ("A0-C", "B-C", "B-A0")}) == 1


def test_airports_note_and_limitations_are_present():
    d = R.load()
    served = R.p7_served_block(d)
    assert "serves A0 at GCLP and GCXO (wind)" in served and "demonstrably worse than climatology" in served
    assert "post-hoc" in served and "not changed after the opening" in served
    lim = R.p7_limits_block(d)
    for needle in ("only 2 of 9", "GCLP (-1.70) and GCXO (-2.69)", "-1052.46", "GCRR", "2026 AIP", "latency", "IFS gust",
                   "annulled", "114 of 114 files equal, 0 unmatched", "Validation figures are not quoted"):
        assert needle in lim, needle
    for lang in ("en", "es"):
        block = R.p7_readme_block(d, lang)
        assert "docs/airports_results.md" in block and "post-hoc" in block


def test_erratum_block_comes_from_results():
    d = R.load()
    text = R.erratum_block(d)
    assert "| LEMG |" in text and "| LEMD |" in text and "complete pairs" in text


def test_static_number_detector():
    text = "BSS +0.44 [0.40, 0.48] and 17.9 % here; grid 0.25 deg; version 12.1.2; 95 % interval\n" \
           "<!--v:x-->0.33<!--/v--> <!-- BEGIN t -->\n1.5 %\n<!-- END t -->"
    assert R.static_numbers(text) == ["+0.44", "0.40", "0.48", "17.9 %"]


def test_unknown_placeholder_fails():
    with pytest.raises(KeyError):
        R.render("<!--v:nope-->1<!--/v-->", {}, {})


def test_panel_block_and_phase7_status_row():
    """Phase 7 panel: counts from results/phase7/panel, thresholds from the palette, images present and under 300 KB."""
    d = R.load()
    exp = R.expected(d)
    for lang, wip in (("en", "in progress (closed test done"), ("es", "en curso (test cerrado hecho")):
        block = exp[lang][1]["panel"]
        row = [x for x in exp[lang][1]["status"].splitlines() if x.startswith("| 7 |")][0]
        assert wip in row and "docs/panel.md" in row and "+0.63 [+0.35, +1.30]" in row
        assert "24 a 48 h (L48)" in block if lang == "es" else "24 to 48 h only (L48)" in block
        assert "FL240" in block and "docs/panel.md" in block and "10 %" in block and "40 %" in block
        for name in R.PANEL_IMAGES:
            img = R.REPO / "docs" / "img" / f"{name}.png"
            assert f"docs/img/{name}.png" in block and img.is_file() and img.stat().st_size <= 300 * 1024, name
    served = R.p7_served_block(d)
    assert "superseded by a decision of Francisco" in served and "E-6" in served and "V800 on night N1" in served
    for lang in ("en", "es"):
        assert "E-3" in R.p7_readme_block(d, lang)


def test_figure_numbers_come_from_results():
    """The numbers embedded in the key-results figures are those of results/ (read directly, not through render_readme)."""
    res = R.REPO / "results"
    j = lambda *p: json.loads(res.joinpath(*p).read_text())  # noqa: E731
    p4, p5, p6 = j("phase4", "summary.json"), j("phase5", "summary.json"), j("phase6", "summary.json")
    raw = j("phase7", "panel", "vs_raw.json")["cells"]
    for lang, path in R.FIGURE.items():
        emb = R.figure_embedded(path)
        assert emb is not None, f"{path.name}: no numbers embedded: run scripts/render_key_results_figure.py"
        for icao in ("LEMD", "LEMG"):
            v = raw[f"{icao}|wind"]["vs_raw"]
            assert emb["wind_vs_raw"]["values"][icao] == [round(v["pct_less_error"], 2), *(round(x, 2) for x in v["ci"])]
        assert emb["icing"]["primary_level"] == "L1" and emb["icing"]["delivered_level"] == p4["delivered_level"]
        assert emb["icing"]["primary"][0] == round(p4["auc"]["L1"], 4) and emb["icing"]["delivered"][0] == round(p4["auc"]["L2"], 4)
        assert emb["icing"]["climatology"][0] == round(p4["auc"]["C"], 4) and emb["icing"]["n"] == p4["n_cases"]
        assert emb["turbulence"]["delivered"][0] == round(p5["auc"][p5["delivered_level"]], 4)
        assert emb["contrails"]["soundings"] == [round(x, 4) for x in p6["bss_delivered_vs_best"]]
        assert emb["contrails"]["n_soundings"] == p6["n"]
    # headline values as stated: icing primary 0.807, delivered 0.821; CAT 0.766; wind LEMD 30.0 %, LEMG 16.4 % less error
    e = R.figure_embedded(R.FIGURE["en"])
    assert [round(x, 3) for x in (e["icing"]["primary"][0], e["icing"]["delivered"][0], e["turbulence"]["delivered"][0])] \
        == [0.807, 0.821, 0.766]
    assert [round(e["wind_vs_raw"]["values"][k][0], 1) for k in ("LEMD", "LEMG")] == [30.0, 16.4]
    assert R.figure_stale(R.load()) == [], "figure out of date: run scripts/render_readme.py"


def test_figure_size_and_stale_detection(tmp_path):
    from PIL import Image
    for path in R.FIGURE.values():
        with Image.open(path) as im:
            assert max(im.size) <= 1600, (path.name, im.size)
    assert R.figure_embedded(tmp_path / "missing.png") is None  # a missing figure counts as stale


def test_hazards_wording():
    """Calibrated probability vs experimental risk score; contrails are conditions, not forecast contrails; no overclaims."""
    exp = R.expected(R.load())
    en = exp["en"][1]["key-results"] + exp["en"][1]["key-results-table"] + exp["en"][1]["limitations"] + exp["en"][1]["phase4"] + exp["en"][1]["phase6"]
    es = exp["es"][1]["key-results"] + exp["es"][1]["key-results-table"] + exp["es"][1]["limitations"] + exp["es"][1]["phase4"] + exp["es"][1]["phase6"]
    for needle in ("Experimental risk score", "experimental risk score", "conditions favourable to persistent contrails",
                   "primary model", "delivered model", "only 2 of 9", "not confirmatory"):
        assert needle.lower() in en.lower(), needle
    for needle in ("Puntuación de riesgo experimental", "condiciones favorables a estelas persistentes", "modelo principal",
                   "modelo entregado", "solo 2 de 9", "no confirmatorios"):
        assert needle.lower() in es.lower(), needle
    # the highest «less error than the raw ensemble» (GCXO) is never a highlight; where it appears in a table or in the record it carries its note
    for lang in ("en", "es"):
        note = R.RAW_OUTLIER_NOTE[lang]
        top = max(c["vs_raw"]["pct_less_error"] for c in R.load()["p7"]["panel"]["vs_raw"]["cells"].values()
                  if c["risk"] == "wind" and c["status"] == "ok")
        top_s = f"{top:.1f}"
        b = exp[lang][1]
        assert top_s not in b["key-results"] and top_s not in b["opener"], (lang, "the outlier is not a highlight")
        # the front table gives a count (less error at 11 of 12), not a range, so no figure of GCXO and no note there
        assert top_s in b["airports-skill"] and "⁴ " in b["airports-skill"] and note in b["airports-skill"], lang
        assert top_s in b["panel"] and note in b["panel"] and ("descriptive retrospective" in b["panel"] or "descriptivas" in b["panel"]), lang
    for path in (*READMES.values(), R.PHASES, R.PHASES_ES):
        text = path.read_text()
        for banned in ("physics-informed", "Calibrated 72-hour", "Probabilidades calibradas a 72", "open source", "open-source",
                       "zenodo", "doi.org/10.5281"):
            assert banned.lower() not in text.lower(), (path.name, banned)


def test_badges_state_only_checkable_facts():
    d = R.load()
    for lang, labels in (("en", ("license", "airports", "hazards", "languages")),
                         ("es", ("licencia", "aeropuertos", "peligros", "idiomas"))):
        b = R.overview_badges(d, lang)
        assert b.count("img.shields.io/badge/") == 5
        assert "badge/python-3.12-3776ab" in b
        for label, message in zip(labels, ("MIT", "12", "5", "EN%20%7C%20ES"), strict=True):
            assert f"badge/{label}-{message}-" in b
        assert f"github.com/{R.GITHUB_REPO}/actions/workflows/ci.yml/badge.svg" in b
        assert "open" not in b.lower().replace("openai", "") and "doi" not in b.lower()
    assert (R.REPO / ".github" / "workflows" / "ci.yml").is_file() and (R.REPO / "LICENSE").read_text().startswith("MIT License")
    assert len(R.HAZARDS) == 5 and 'python-version: "3.12"' in (R.REPO / ".github" / "workflows" / "ci.yml").read_text()


def test_author_section_and_contact_slot(monkeypatch):
    for path, needles in ((READMES["en"], ("Universidad Politécnica de Madrid (UPM)", "not directed, funded or endorsed by UPM",
                                           "Design, decisions and scientific judgement are the author's.",
                                           "implementation was assisted by AI tools (Claude), with independent review by OpenAI Codex",
                                           "**Contact:** [GitHub](https://github.com/francisco-hma)")),
                          (READMES["es"], ("Universidad Politécnica de Madrid (UPM)", "no lo dirige, no lo financia ni lo respalda",
                                           "El diseño, las decisiones y el criterio científico son del autor.",
                                           "la implementación se hizo con ayuda de herramientas de IA (Claude), con revisión independiente de OpenAI Codex",
                                           "**Contacto:** [GitHub](https://github.com/francisco-hma)"))):
        text = path.read_text()
        tail = text[text.index("\n## About the author" if path.name == "README.md" else "\n## Sobre el autor"):]
        for n in needles:
            assert n in tail.replace("\n", " ").replace("  ", " ") or n in tail, n
        assert "TODO" not in text
        assert ("LinkedIn" in tail) == bool(R.LINKEDIN_URL), "the LinkedIn link shows only when the profile address is set"
    monkeypatch.setattr(R, "LINKEDIN_URL", None)
    assert "LinkedIn" not in R.overview_contact("en")
    monkeypatch.setattr(R, "LINKEDIN_URL", "https://www.linkedin.com/in/example")
    assert "[LinkedIn](https://www.linkedin.com/in/example)" in R.overview_contact("en")
    assert "[LinkedIn](https://www.linkedin.com/in/example)" in R.overview_contact("es")


def test_the_summary_names_madrid_and_the_conditioned_persistence_and_the_legend_says_either_report():
    exp = R.expected(R.load())
    for lang in ("en", "es"):
        opener = exp[lang][1]["opener"]
        summary = opener.split("\n\n")[0]
        assert "Madrid-Barajas" in summary and "walk-forward" in summary, lang  # the 30 % is Madrid's, not the closed test's
        assert "nothing changes" not in summary and "nada cambia" not in summary
        assert ("conditioned persistence" if lang == "en" else "persistencia condicionada") in summary
    legend = R.FRONT["en"]["p8_legend"], R.FRONT["es"]["p8_legend"]
    assert "either of the last two usable reports" in legend[0]
    assert "cualquiera de los dos últimos informes utilizables" in legend[1]
