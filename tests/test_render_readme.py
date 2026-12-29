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

import pandas as pd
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


def test_readme_layout():
    """The front page is for a reader in a hurry: the question, the links, the panel tour, the author, results in plain words with
    one figure, what did not work, how it works (one diagram, one table), how to try it and how it was built. The tables, the
    verification, the limitations and the data are folded in <details>; the rest lives in docs/phases*.md."""
    for path, level1, level2, tour, fig in (
            (READMES["en"], ["Results", "What did not work", "How it works", "Try it", "How it was built", "In more depth"],
             ["Key results", "How it is verified", "Limitations", "Data and licences"], "docs/img/panel_tour.gif", "docs/img/results.png"),
            (READMES["es"], ["Resultados", "Lo que no salió", "Cómo funciona", "Pruébalo", "Cómo se hizo", "Con más detalle"],
             ["Resultados principales", "Cómo se verifica", "Limitaciones", "Datos y licencias"], "docs/img/panel_tour.es.gif",
             "docs/img/results.es.png")):
        text = path.read_text()
        assert [x[3:] for x in text.splitlines() if x.startswith("## ")] == level1 + level2
        order = ["<!-- BEGIN demo -->", tour, "<!-- BEGIN contact -->", "<!-- BEGIN badges -->", f"## {level1[0]}\n",
                 "<!-- BEGIN plain-results -->", fig, f"## {level1[1]}\n", "<!-- BEGIN misses -->", f"## {level1[2]}\n", "```mermaid",
                 f"## {level1[3]}\n", "examples/quickstart.py", f"## {level1[4]}\n", f"## {level1[5]}\n", "<details>"]
        pos = [text.index(x) for x in order]
        assert pos == sorted(pos) and len(set(pos)) == len(pos), order
        assert text.count("<details>") == text.count("</details>") == 4 and text.count("```mermaid") == 1
        assert all(m.group(0).endswith("</summary>\n\n") for m in re.finditer(r"<summary>.*?</summary>\n*", text))
        for inside, block in zip(text.split("<details>")[1:], ("key-results", "verification-short", "limitations", "data"), strict=True):
            assert f"<!-- BEGIN {block} -->" in inside.split("</details>")[0], block
        assert len(text.split("<details>")[0].split()) < 950, (path.name, len(text.split("<details>")[0].split()))
        assert "docs/phases" in text and "docs/v2-contrails-scope.md" in text
    for path, heads in ((R.PHASES, ["What it does", "How it works", "Results by hazard", "Results by airport", "How it is verified", "Limitations in full",
                                    "The panel", "What comes from others", "Conclusions and future work", "Roadmap", "References", "Repository layout", "Reproduce each phase"]),
                        (R.PHASES_ES, ["Qué hace", "Cómo funciona", "Resultados por peligro", "Resultados por aeropuerto", "Cómo se verifica", "Limitaciones completas",
                                       "El panel", "Tomado de otros", "Conclusiones y trabajo futuro", "Hoja de ruta", "Referencias", "Estructura del repositorio", "Reproducir cada fase"])):
        text = path.read_text()
        h2 = [x[3:] for x in text.splitlines() if x.startswith("## ")]
        assert all(h in h2 for h in heads), (path.name, [h for h in heads if h not in h2])
        assert "```mermaid" in text, path.name
        for block in ("key-results-table", "airports-skill", "verification", "limitations-full", "panel-short", "conclusions", "roadmap", "references"):
            assert f"<!-- BEGIN {block} -->" in text, (path.name, block)


def test_front_page_is_about_half_as_long_and_the_tour_gif_is_within_budget():
    """The README front page is short (the long tables and sections live in docs/phases*.md) and carries the panel tour."""
    from PIL import Image

    for path, limit in ((READMES["en"], 3300), (READMES["es"], 3600)):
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


def test_the_links_to_the_project_page_and_the_panel_are_a_heading():
    for lang in ("en", "es"):
        on = R.overview_demo(lang, live=True)
        assert on.startswith("### ") and f"]({R.PAGES_URL})" in on and f"]({R.PAGES_URL}panel/index.html)" in on


def _raw_figures():
    """The figures of the plain sentences, read from results/ without going through ``story_values``."""
    raw = json.loads((R.RES7 / "panel" / "vs_raw.json").read_text())["cells"]
    s8 = json.loads((R.REPO / "results" / "phase8" / "test" / "summary.json").read_text())["success"]
    c8 = pd.read_csv(R.REPO / "results" / "phase8" / "test" / "contrasts.csv").set_index("contrast_id").loc["H3"]
    ia = pd.read_csv(R.RES6 / "iagos" / "metrics.csv")
    ia = ia[(ia["subset"] == "primary: all years") & (ia["system"] == "L1")].iloc[0]
    rel = pd.read_csv(R.RES2 / "reliability.csv")
    rel = rel[(rel["config"] == "ifs_gefs") & (rel["site"] == "LEMD") & (rel["event"] == "E3")]
    near = {lv: rel[rel["level"] == lv].iloc[(rel[rel["level"] == lv]["p"] - 0.9).abs().argmin()] for lv in ("L0", "L1c")}
    pc = lambda x: f"{round(100 * float(x))} %"  # noqa: E731
    return {"md": f"{round(raw['LEMD|wind']['vs_raw']['pct_less_error'])} %", "mg": f"{round(raw['LEMG|wind']['vs_raw']['pct_less_error'])} %",
            "raw_p": pc(near["L0"]["p"]), "raw_o": pc(near["L0"]["recalibrated"]), "own_p": pc(near["L1c"]["p"]),
            "own_o": pc(near["L1c"]["recalibrated"]), "iagos": pc(ia["bss"]), "auc": pc(ia["auc"]), "now_w": pc(s8["wind"]["bss_vs_P"]),
            "daily": pc(1 - c8["brier_model"] / c8["brier_comparator"])}


def test_plain_results_say_the_figures_of_the_results():
    f = _raw_figures()
    assert R._story_text(R.load(), "en").items() >= f.items()
    exp = R.expected(R.load())
    for lang, first, limits in (("en", ("raw forecast", "119 airliner flights"), "It forecasts the conditions, not the contrails."),
                                ("es", ("pronóstico en bruto", "119 vuelos de línea"), "Predice las condiciones, no las estelas.")):
        b = exp[lang][1]["plain-results"]
        assert b.count("\n- ") == 2 and all(x in b for x in first) and limits in b
        for key, fig in f.items():
            assert fig in b, (lang, key)
        text = READMES[lang].read_text()  # «error» is defined next to the bullets
        assert ("Error here means the Brier score" if lang == "en" else "«Error» es aquí el índice de Brier") in text
        assert ("Tests on past data" if lang == "en" else "Pruebas con datos pasados") in text


def test_what_did_not_work_is_on_the_front_page_with_its_figures():
    exp = R.expected(R.load())
    m = pd.read_csv(R.RES4 / "iagos" / "metrics.csv")
    m = m[(m["event"] == "sat") & (m["subset"] == "all") & m["stratum_var"].isna()].set_index("level")["auc"]
    assert m["L2"] < m["P"]
    en, es = exp["en"][1]["misses"], exp["es"][1]["misses"]
    assert f"AUC {m['L2']:.3f} against {m['P']:.3f}" in en and "only 2 of 9 other airports" in en and "no measurable improvement" in en
    assert f"AUC {m['L2']:.3f} frente a {m['P']:.3f}".replace("0.", "0,") in es and "solo 2 de otros 9 aeropuertos" in es
    for b in (en, es):
        assert b.count("\n- ") == 3 and all(x in b for x in ("2026-12-03", "2027-10-20", "2028-03-31"))
    for lang in ("en", "es"):
        assert f"{m['L2']:.3f}" in exp[lang][1]["limitations-full"] and "docs/icing_europe.md" in exp[lang][1]["limitations-full"]


def test_the_landing_page_and_its_figure_carry_the_numbers_of_the_results():
    d = R.load()
    assert R.STORY_JS.read_text() == R.story_js(d), "run scripts/render_readme.py"
    st = R.story_values(d)
    for lang, png in R.STORY_FIGURE.items():
        assert R.figure_embedded(png) == st, f"{png.name}: run scripts/render_story_figure.py"
        assert png.stat().st_size < 400_000 and f"docs/img/{png.name}" in READMES[lang].read_text()
    page = (R.DOCS / "site" / "index.html").read_text()
    assert set(re.findall(r'data-v="(\w+)"', page)) <= set(st["text"])
    hand = re.sub(r"<[^>]+>", " ", page.split("<main", 1)[1].split("</main>")[0])
    assert re.findall(r"\d+(?:[.,]\d+)?\s*%", hand) in ([], ["95 %", "95 %"]), "percentages of the page come from data.js"
    # every sentence exists in both languages
    assert page.count('<span lang="en">') == page.count('<span lang="es">') > 30


def test_the_secondary_satellite_contrast_is_worded_as_not_demonstrated():
    exp = R.expected(R.load())
    for lang, plain in (("en", "No additional predictive benefit was demonstrated from the satellite cloud products used"),
                        ("es", "No se demostró una mejora predictiva adicional con los productos satelitales utilizados")):
        assert plain in exp[lang][1]["roadmap"] and "CLM/CTH" in exp[lang][1]["key-results"]
        for name in ("plain-results", "misses", "roadmap"):
            assert not any(re.search(rf"\b{w}\b", exp[lang][1][name]) for w in ("S2", "CLM", "CTH", "A0")), name
    c = pd.read_csv(R.REPO / "results" / "phase8" / "test" / "contrasts.csv").set_index("contrast_id")
    for cid in ("S2.wind", "S2.fog"):
        assert not bool(c.loc[cid, "rejected"]) and c.loc[cid, "ci_lo"] < 0 < c.loc[cid, "ci_hi"]


def test_lower_brier_score_and_ai_wording():
    text = READMES["en"].read_text()
    assert "lower Brier score" in text and "I built it with AI tools, which wrote most of the code" in text
    text = READMES["es"].read_text()
    assert "menos de Brier score" in text and "Lo desarrollé con herramientas de IA, que escribieron la mayor parte del código" in text
    page = (R.DOCS / "site" / "index.html").read_text()
    assert "I built it with AI tools, which wrote most of the code" in page and "Lo desarrollé con herramientas de IA, que escribieron la mayor parte del código" in page
    figtxt = (R.REPO / "scripts" / "render_key_results_figure.py").read_text()
    assert "lower Brier score" in figtxt and "menos de Brier score" in figtxt


def test_contrail_conclusion_separates_literature_from_what_awr_measured_and_cites_teoh():
    exp = R.expected(R.load())
    en, es = exp["en"][1]["conclusions"], exp["es"][1]["conclusions"]
    lit = ("Published studies estimate that small altitude changes for a few percent of flights could remove most of the contrail "
           "climate forcing in the region studied (Teoh et al. 2020, Japanese airspace).")
    mine = ("AWR measured only the skill of the conditions favourable to persistent contrails (not contrails observed, not climate "
            "impact, not avoidance).")
    assert lit in en and mine in en and en.index(lit) < en.index(mine)
    assert "low-cost lever" not in en and "bajo coste" not in es
    assert "Teoh et al. 2020, espacio aéreo japonés" in es and "AWR solo midió la habilidad" in es
    assert [ln for ln in en.splitlines() if lit in ln] != [ln for ln in en.splitlines() if mine in ln], "two separate lines"
    for lang in ("en", "es"):
        refs = exp[lang][1]["references"]
        assert ("Teoh, R., Schumann, U., Majumdar, A. and Stettler, M. E. J. (2020). Mitigating the climate forcing of aircraft "
                "contrails by small-scale diversions and technology adoption. *Environmental Science & Technology*, 54(5), "
                "2941-2950. <https://doi.org/10.1021/acs.est.9b05608>") in refs
    for path in (R.PHASES, R.PHASES_ES):
        assert "10.1021/acs.est.9b05608" in path.read_text()


def test_phase8_deviations_line_in_the_limitations_with_a_working_link():
    exp = R.expected(R.load())
    anchor = "docs/nowcast.md#51-deviations-from-the-written-plan"
    heading = next(ln for ln in (R.REPO / "docs" / "nowcast.md").read_text().splitlines() if ln.startswith("### 5.1 "))
    assert heading == "### 5.1 Deviations from the written plan"  # GitHub anchor: 51-deviations-from-the-written-plan
    for lang, needles in (("en", ("24-hour operational rehearsal was dropped", "24 emissions instead of 48")),
                          ("es", ("ensayo operativo de 24 h se descartó", "24 emisiones en vez de 48"))):
        for name in ("limitations", "limitations-full"):
            blk = exp[lang][1][name]
            line = next(ln for ln in blk.splitlines() if "nowcast.md" in ln)
            assert all(n in line for n in needles) and (anchor in line), (lang, name)
    assert "](nowcast.md#51-deviations-from-the-written-plan)" in R.render_target(R.PHASES, "<!-- BEGIN limitations-full -->\n<!-- END limitations-full -->", exp)


def test_scope_labels_in_the_front_table_and_the_legend():
    exp = R.expected(R.load())
    for lang, words in (("en", ("retrospective walk-forward test", "descriptive, retrospective", "retrospective (experimental over Spain)")),
                        ("es", ("test walk-forward retrospectivo", "descriptivo, retrospectivo", "retrospectivo (experimental sobre España)"))):
        front = exp[lang][1]["key-results"]
        assert all(w in front for w in words), (lang, words)
        assert front.count("closed test" if lang == "en" else "test cerrado") >= 3
        for line in front.splitlines():
            if line.startswith("|") and not line.startswith("|---") and not line.startswith("| Hazard") and not line.startswith("| Peligro"):
                cells = [c.strip() for c in line.strip("|").split("|")]
                text = " ".join(cells[3:]).lower()
                assert any(w in text for w in ("retrospective", "retrospectivo", "closed test", "test cerrado")), line


def test_release_files_version_and_social_preview():
    import tomllib

    assert tomllib.loads((R.REPO / "pyproject.toml").read_text())["project"]["version"] == "1.0.0"
    cff = (R.REPO / "CITATION.cff").read_text()
    assert 'version: "1.0.0"' in cff and 'date-released: "2026-12-28"' in cff
    notes = R.DOCS / "release-notes-v1.0.md"
    assert notes.is_file() and 20 <= len(notes.read_text().splitlines()) <= 45
    assert not R.static_numbers(notes.read_text()), "release notes: no hand-copied figures"
    from PIL import Image

    with Image.open(R.DOCS / "img" / "social_preview.png") as im:
        assert im.size == (1280, 640)
    assert (R.REPO / "scripts" / "render_social_preview.py").is_file()


def test_honest_framing_experimental_label_and_one_line_receipts():
    exp = R.expected(R.load())
    for lang, needles in (("en", ("built between 30 November and 10 December 2026, and AI tools wrote most of the code", "not a blind pre-registration", "sealed, with a receipt, before its observation exists", "not the same as blind")),
                          ("es", ("se construyó entre el 30 de noviembre y el 10 de diciembre de 2026, y las herramientas de IA escribieron la mayor parte del código", "no son un preregistro a ciegas", "se sella, con un recibo, antes de que exista su observación", "no es lo mismo que «a ciegas»"))):
        for name in ("verification", "verification-short"):  # the README's six lines and the full design in docs/phases*.md
            ver = exp[lang][1][name]
            for n in needles:
                assert n in ver, (lang, name, n)
            if name == "verification":
                assert "RFC 3161" not in ver  # the stamps are in docs/phases*.md, one line of receipts here
            n_rec = 2 if name == "verification" else 3  # the framing line and the receipts line(s): one per prospective window in the short one
            assert sum(1 for line in ver.splitlines() if "recibo" in line.lower() or "receipt" in line.lower()) == n_rec
            assert "truly blind" not in ver and "realmente a ciegas" not in ver
        short = exp[lang][1]["verification-short"]
        w8 = next(ln for ln in short.splitlines() if "`awr-receipts-nowcast`" in ln)
        assert "2026-12-10" in w8 and ("No results yet" if lang == "en" else "Aún no ha dado resultados") in w8  # results/phase8/window_day0.json
        assert "few days" not in short and "pocos días" not in short and "unos días" not in short
        # the daily receipts are linked; the nowcast ones hold the METAR reports of the sealed window, so they stay private, with the reason and without a link
        assert f"]({R.RECEIPTS_URL})" in short, lang
        assert "github.com/francisco-hma/awr-receipts-nowcast" not in short and "METAR" in w8 and ("private until" if lang == "en" else "privado hasta") in w8
        assert R.RECEIPTS_URL == "https://github.com/francisco-hma/awr-receipts"
        assert "RFC 3161" in short and "A1-A4" in short and "DigiCert/Sectigo" in short
        assert ("are in" in short) if lang == "en" else ("están en" in short)
        assert "are public" not in short and "ya son públicos" not in short
        receipts_line = next(ln for ln in short.splitlines() if R.RECEIPTS_URL in ln)
        assert "public" not in receipts_line.lower() and "públic" not in receipts_line.lower()  # no claim about their visibility
        assert len([ln for ln in short.splitlines() if ln.startswith("- ")]) == 7 and "Not every test" not in short  # five or six lines and a link
        assert exp[lang][1]["limitations"].count("\n- ") == 6  # seven bullets (the last one: phase 8 deviations); the full list is in limitations-full
        assert exp[lang][1]["limitations-full"].count("\n- ") == 10  # eleven bullets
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
    for needle in ("30.0 % [27.4, 32.4]", "16.4 % [13.8, 19.1]", "lower Brier score at 11 of 12", "declared L1 +0.169 [+0.081, +0.240]",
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
            (READMES["en"], "## How it is verified", "## Key results", "docs/phases.md#results-by-hazard"),
            (READMES["es"], "## Cómo se verifica", "## Resultados principales", "docs/phases.es.md#resultados-por-peligro")):
        front = path.read_text().split(nxt)[0].split(kr)[-1]
        assert front.count("|---|---|---|---|---|") == 1 and "<!-- BEGIN key-results-table -->" not in front, path.name
        assert front.count(anchor) == 1, path.name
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
    assert R.PAGES_LIVE is True and R.PAGES_URL in en["demo"] and "Último pronóstico" in es["demo"] and R.DAILY_URL in en["demo"] and R.PANEL_URL in en["demo"]
    assert "coming when the repository is made public" in R.overview_demo("en", live=False)
    assert "llegará cuando el repositorio sea público" in R.overview_demo("es", live=False)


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
            ("limitations", ("GCLP -1,70, GCXO -2,69", "48r1 el 2023-06-27"))):
        assert all(needle in blocks[name] for needle in needles), name
        assert not decimals(blocks[name]), name
    assert "Python 3.12" in blocks["badges"]
    assert "CC BY 4.0" in blocks["data"] and "IGRA v2.2" in blocks["data"]
    phases = {name: body for _, name, body, _ in R.BLOCK_RE.findall(R.PHASES_ES.read_text())}
    assert "<https://doi.org/10.1175/1520-0493(1950)078<0001:VOFEIT>2.0.CO;2>" in phases["references"]
    assert "v1.0" in phases["roadmap"] and "v2.0" in phases["roadmap"]
    assert "python3.12 -m venv" in text and "docs/img/results.es.png" in text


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
        assert ("has produced no results yet" in p8) if lang == "en" else ("aún no ha dado resultados" in p8)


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
        assert ("sealed confirmation is the prospective window" in wind) if lang == "en" else ("confirmación sellada es la ventana prospectiva" in wind)
        assert ("no interval of its own" in front) if lang == "en" else ("sin intervalo propio" in front)
    # the same digits in both languages (decimal comma in Spanish)
    assert decimals(exp["en"][1]["key-results"]) == decimals(exp["es"][1]["key-results"], decimal_comma=True)


def test_phase8_is_in_the_diagram_of_both_readmes():
    for path, label in ((READMES["en"], "Next six hours"), (READMES["es"], "Próximas seis horas")):
        diagram = path.read_text().split("```mermaid", 1)[1].split("```", 1)[0]
        assert f'N["{label}"]' in diagram and "N --> D" in diagram, path.name


def test_pages_link_and_linkedin_address():
    assert R.PAGES_LIVE is True and R.PAGES_URL == "https://francisco-hma.github.io/aviation-weather-risk/"
    assert R.LINKEDIN_URL == "https://www.linkedin.com/in/francisco-heras-martinez-amo"
    for path in READMES.values():
        text = path.read_text()
        assert R.PAGES_URL in text and R.LINKEDIN_URL in text
    header = (R.REPO / ".github" / "workflows" / "pages.yml").read_text().split("name: Pages demo")[0]
    assert "DISABLED" not in header and "PAGES_LIVE = True" in header
    assert (R.REPO / "docs" / "site" / "panel" / "index.html").is_file()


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
        assert top_s not in b["key-results"] and top_s not in b["plain-results"], (lang, "the outlier is not a highlight")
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
    for lang, label in (("en", "license"), ("es", "licencia")):
        b = R.overview_badges(d, lang)
        assert b.count("img.shields.io/badge/") == 2
        assert "badge/python-3.12-3776ab" in b and f"badge/{label}-MIT-" in b
        assert f"github.com/{R.GITHUB_REPO}/actions/workflows/ci.yml/badge.svg" in b
        assert "open" not in b.lower().replace("openai", "") and "doi" not in b.lower()
    assert (R.REPO / ".github" / "workflows" / "ci.yml").is_file() and (R.REPO / "LICENSE").read_text().startswith("MIT License")
    assert len(R.HAZARDS) == 5 and 'python-version: "3.12"' in (R.REPO / ".github" / "workflows" / "ci.yml").read_text()


def test_author_line_and_how_it_was_built(monkeypatch):
    for path, needles in ((READMES["en"], ("Aerospace Engineering student at UPM (Madrid)", "not endorsed by UPM", "I chose which hazards to study",
                                           "do not use it for flight planning or navigation")),
                          (READMES["es"], ("estudiante de Ingeniería Aeroespacial en la UPM (Madrid)", "sin respaldo de la UPM", "Elegí qué riesgos estudiar",
                                           "no lo uses para planificar vuelos ni para navegar"))):
        text = path.read_text()
        assert all(n in text for n in needles) and "TODO" not in text
        assert f"[GitHub]({R.GITHUB_PROFILE}) · [LinkedIn]({R.LINKEDIN_URL})" in text
        assert not any(name in text for name in ("Claude", "Codex", "OpenAI", "Anthropic"))
    monkeypatch.setattr(R, "LINKEDIN_URL", None)
    assert "LinkedIn" not in R.overview_contact("en")
    monkeypatch.setattr(R, "LINKEDIN_URL", "https://www.linkedin.com/in/example")
    assert "[LinkedIn](https://www.linkedin.com/in/example)" in R.overview_contact("en")
    assert "[LinkedIn](https://www.linkedin.com/in/example)" in R.overview_contact("es")


def test_the_legend_says_either_report():
    legend = R.FRONT["en"]["p8_legend"], R.FRONT["es"]["p8_legend"]
    assert "either of the last two usable reports" in legend[0]
    assert "cualquiera de los dos últimos informes utilizables" in legend[1]