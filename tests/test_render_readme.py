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


def test_readme_layout_and_footer():
    """The front page has two levels. Level 1, visible and in this order: title, the one-sentence what-it-is, «At a glance», the big
    demo link, the panel tour, Why it matters, the five hazards, Results in plain words (five bullets and the key-results figure),
    How it works (one Mermaid diagram) and Key limitations; then Roadmap and About the author. Level 2, folded in <details>: the full
    results table, how it is verified, the full limitations, contributions and conclusions, data, references and Run it."""
    for path, footer, level1, level2, tour, fig, glance in (
            (READMES["en"], "Developed with the assistance of AI tools.",
             ["Why it matters", "The five hazards", "Results in plain words", "How it works", "Key limitations", "Roadmap", "About the author"],
             ["Key results", "How it is verified", "Limitations", "Research contributions", "Conclusions and future work", "Data and licences",
              "References", "Run it"], "docs/img/panel_tour.gif", "docs/img/key_results.png", "**At a glance:**"),
            (READMES["es"], "Desarrollado con la ayuda de herramientas de IA.",
             ["Por qué importa", "Los cinco peligros", "Resultados en palabras llanas", "Cómo funciona", "Limitaciones clave", "Hoja de ruta", "Sobre el autor"],
             ["Resultados principales", "Cómo se verifica", "Limitaciones", "Aportaciones", "Conclusiones y trabajo futuro", "Datos y licencias",
              "Referencias", "Cómo ejecutarlo"], "docs/img/panel_tour.es.gif", "docs/img/key_results.es.png", "**De un vistazo:**")):
        text = path.read_text()
        assert text.rstrip().splitlines()[-1] == footer
        h2 = [x[3:] for x in text.splitlines() if x.startswith("## ")]
        assert h2[0].split(":")[0] in ("Interactive demo (static snapshot)", "Demo interactiva (captura estática)") and R.PAGES_URL in h2[0]  # the big demo link is a heading
        assert h2[1:] == level1 + level2, h2
        # the order of level 1
        order = ["<!-- BEGIN badges -->", glance, "<!-- BEGIN demo -->", tour, f"## {level1[0]}", f"## {level1[1]}", f"## {level1[2]}",
                 "<!-- BEGIN plain-results -->", fig, f"## {level1[3]}", "```mermaid", f"## {level1[4]}", f"## {level1[5]}", f"## {level1[6]}"]
        pos = [text.index(x) for x in order]
        assert pos == sorted(pos) and len(set(pos)) == len(pos), order
        first_details = text.index("<details>")
        assert first_details > text.index(f"## {level1[6]}") and "<!-- BEGIN key-results -->" not in text[:first_details]
        # level 2: one <details> per topic, a blank line after </summary>, the headings inside so that docs/ links keep working
        assert text.count("<details>") == text.count("</details>") == 7
        assert all(m.group(0).endswith("</summary>\n\n") for m in re.finditer(r"<summary>.*?</summary>\n*", text))
        inside = [b for b in re.split(r"<details>", text)[1:]]
        folded = [x[3:] for b in inside for x in b.split("</details>")[0].splitlines() if x.startswith("## ")]
        assert folded == level2, folded
        for blockname, in_details in (("key-results", 0), ("verification-short", 1), ("limitations", 2), ("conclusions", 3), ("data", 4), ("references", 5)):
            assert f"<!-- BEGIN {blockname} -->" in inside[in_details].split("</details>")[0], blockname
        assert "```bash" in inside[6].split("</details>")[0] and "docs/img/phase2_reliability_readme" in inside[0]
        # Roadmap and About the author stay visible
        assert "<!-- BEGIN roadmap -->" in text[:first_details] and "<!-- BEGIN contact -->" in text[:first_details]
        assert "docs/img/phase7_panel_summary.png" not in text  # the tour replaces the static summary image
        assert text.count("```mermaid") == 1
        assert "What is original here" not in text and "Qué es aportación propia" not in text
        # the sections that left the front page are linked, not lost
        assert "docs/phases" in text and ("#how-it-is-verified" in text or "#cómo-se-verifica" in text)
        short = R.strip_generated(text)
        assert len(short.split()) < 1200, (path.name, len(short.split()))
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

    for path, limit in ((READMES["en"], 4200), (READMES["es"], 4500)):  # the old front page had 4,953 and 5,603 words; level 2 is folded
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


def test_glance_line_and_the_demo_heading():
    d = R.load()
    exp = R.expected(d)
    assert exp["en"][1]["glance"] == ("**At a glance:** 12 airports · 5 hazards · ECMWF + NOAA ensembles · closed tests with sealed "
                                      "protocols · live 0-6 h nowcast every 30 min\n")
    assert exp["es"][1]["glance"] == ("**De un vistazo:** 12 aeropuertos · 5 peligros · conjuntos ECMWF + NOAA · tests cerrados con "
                                      "protocolos sellados · nowcasting en vivo de 0-6 h cada 30 min\n")
    for lang in ("en", "es"):
        on = R.overview_demo(lang, live=True)
        assert on.startswith("## ") and f"<{R.PAGES_URL}>" in on  # a heading: the link is big


def test_plain_results_bullets_carry_reference_scope_and_figures_from_the_results():
    d = R.load()
    exp = R.expected(d)
    less = [round(R.figure_values(d)["wind_vs_raw"]["values"][k][0]) for k in ("LEMD", "LEMG")]
    s8 = json.loads((R.REPO / "results" / "phase8" / "test" / "summary.json").read_text())["success"]
    bw, bf = (f"{s8[h]['bss_vs_P']:.2f}" for h in ("wind", "fog"))
    en, es = exp["en"][1]["plain-results"], exp["es"][1]["plain-results"]
    for blk, emojis, scope in ((en, "🌬️🌫️🧊✈️⏱️", ("retrospective", "closed test", "prospective")),
                               (es, "🌬️🌫️🧊✈️⏱️", ("retrospectivo", "test cerrado", "prospectiva"))):
        bullets = blk.strip().split("\n")
        assert len(bullets) == 5 and all(b.startswith("- ") for b in bullets)
        assert [b[2:].split()[0] for b in bullets] == ["🌬️", "🌫️", "🧊", "✈️", "⏱️"]
        assert not any("[" in b and "]" in b for b in bullets), "no intervals"
        for b in bullets:  # every bullet names its scope
            assert any(w in b for w in scope), b
        assert "retrospective" in bullets[0] + bullets[1] + bullets[2] + bullets[3] or "retrospectivo" in bullets[0]
    assert f"{less[0]} % lower Brier score than the raw ECMWF + NOAA ensemble, and Málaga {less[1]} %" in en
    assert f"un {less[0]} % menos de Brier score que el conjunto ECMWF + NOAA en bruto, y Málaga un {less[1]} %" in es
    assert "walk-forward test 2022-2026, no sealed holdout" in en and "closed test 2025-26" in en
    assert "Beats conditioned persistence for wind (BSS " + bw + ") and, modestly, for fog (BSS " + bf + ")" in en
    assert "Supera a la persistencia condicionada en viento (BSS " + bw.replace(".", ",") + ")" in es
    assert ("mean gain over the previous model, taken over the 8 of 10 that are evaluable (not 8 airports with an individual "
            "improvement); that mean gain is concentrated in Gran Canaria and Tenerife Norte") in en
    assert ("ganancia media sobre el modelo anterior, calculada sobre los 8 de 10 que son evaluables (no son 8 aeropuertos con "
            "una mejora individual); esa ganancia media se concentra en Gran Canaria y Tenerife Norte") in es
    assert "Runway wind" in en and "Viento en pista" in es
    for lang in ("en", "es"):  # the two prospective windows are separate, each with its receipts repository; phase 8 has no invented date
        short = exp[lang][1]["verification-short"]
        w7 = next(ln for ln in short.splitlines() if "7" in ln and R.RECEIPTS_URL in ln)
        w8 = next(ln for ln in short.splitlines() if R.RECEIPTS_NOWCAST_URL in ln)
        assert "2026-12-03" in w7 and "2026-12-03" not in w8
        assert ("no start date is fixed yet" in w8) if lang == "en" else ("aún no tiene fecha fijada" in w8)  # the generated text itself, per language
        assert ("48 archive-versus-live slots" if lang == "en" else "48 ranuras archivo-directo") in exp[lang][1]["limitations-full"]
    assert "blind (prospective) confirmation is a separate window that has produced no results yet" in en
    assert "confirmación ciega (prospectiva) es una ventana aparte que aún no ha dado resultados" in es
    assert "under way" not in en.split("Nowcast 0-6 h")[1] and "está en curso" not in es.split("Nowcasting de 0-6 h")[1]
    assert "These are conditions, not observed contrails" in en and "Son condiciones, no estelas observadas" in es
    assert "US pilot reports only; experimental over Spain" in en
    # B4: the plain-words bullets and the roadmap say it in words (no S2, CLM, CTH or A0); the technical note stays under the table
    plain_en = "No additional predictive benefit was demonstrated from the satellite cloud products used"
    plain_es = "No se demostró una mejora predictiva adicional con los productos satelitales utilizados"
    for txt in (en, exp["en"][1]["roadmap"]):
        assert plain_en in txt and "does not come from them" not in txt
    for txt in (es, exp["es"][1]["roadmap"]):
        assert plain_es in txt
    for txt in (en, es, exp["en"][1]["roadmap"], exp["es"][1]["roadmap"]):
        assert not any(re.search(rf"\b{w}\b", txt) for w in ("S2", "CLM", "CTH", "A0"))
    for txt in (exp["en"][1]["key-results"], exp["es"][1]["key-results"]):
        assert "CLM" in txt and "L2" in txt
    assert "S2 showed no demonstrated contribution of the CLM/CTH L2 cloud products on the archive evaluated" in exp["en"][1]["key-results"]
    assert "S2 no mostró una contribución demostrada de los productos L2 de nubes CLM/CTH en el archivo evaluado" in exp["es"][1]["key-results"]
    for txt in (es, exp["es"][1]["key-results"], exp["es"][1]["roadmap"]):
        assert "no viene de ellos" not in txt
    c = pd.read_csv(R.REPO / "results" / "phase8" / "test" / "contrasts.csv").set_index("contrast_id")
    for cid in ("S2.wind", "S2.fog"):
        assert not bool(c.loc[cid, "rejected"]) and c.loc[cid, "ci_lo"] < 0 < c.loc[cid, "ci_hi"]
    for lang in ("en", "es"):  # none of the figures of that contrast is printed
        assert "0.0000002" not in exp[lang][1]["plain-results"] and "0,0000002" not in exp[lang][1]["plain-results"]
    # the old wording is gone, in the README and in the figure
    for path in READMES.values():
        low = path.read_text().lower()
        for gone in ("less error", "menos de error", "menos error", "independent review", "revisión independiente"):
            assert gone not in low, (path.name, gone)
    figtxt = (R.REPO / "scripts" / "render_key_results_figure.py").read_text()
    assert "less error" not in figtxt and "menos error" not in figtxt


def test_lower_brier_score_and_ai_assisted_review_wording():
    text = READMES["en"].read_text()
    assert "lower Brier score" in text and "AI-assisted code review with OpenAI Codex" in text
    text = READMES["es"].read_text()
    assert "menos de Brier score" in text and "revisión de código asistida por IA con OpenAI Codex" in text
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
    for path in READMES.values():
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
    assert 'version: "1.0.0"' in cff and 'date-released: "2026-12-09"' in cff
    notes = R.DOCS / "release-notes-v1.0.md"
    assert notes.is_file() and 20 <= len(notes.read_text().splitlines()) <= 45
    assert not R.static_numbers(notes.read_text()), "release notes: no hand-copied figures"
    from PIL import Image

    with Image.open(R.DOCS / "img" / "social_preview.png") as im:
        assert im.size == (1280, 640)
    assert (R.REPO / "scripts" / "render_social_preview.py").is_file()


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
            n_rec = 2 if name == "verification" else 3  # the framing line and the receipts line(s): one per prospective window in the short one
            assert sum(1 for line in ver.splitlines() if "recibo" in line.lower() or "receipt" in line.lower()) == n_rec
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
    assert R.PAGES_LIVE is True and R.PAGES_URL in en["demo"] and es["demo"].startswith("## Demo interactiva (captura estática): <")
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
                                           "implementation was assisted by AI tools (Claude), plus AI-assisted code review with OpenAI Codex",
                                           "**Contact:** [GitHub](https://github.com/francisco-hma)")),
                          (READMES["es"], ("Universidad Politécnica de Madrid (UPM)", "no lo dirige, no lo financia ni lo respalda",
                                           "El diseño, las decisiones y el criterio científico son del autor.",
                                           "la implementación se hizo con ayuda de herramientas de IA (Claude), más revisión de código asistida por IA con OpenAI Codex",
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
        plain = exp[lang][1]["plain-results"].splitlines()
        assert "Madrid-Barajas" in plain[0] and "walk-forward" in plain[0]  # the wind figure is Madrid's, not the closed test's
        assert ("conditioned persistence" if lang == "en" else "persistencia condicionada") in plain[4]
    legend = R.FRONT["en"]["p8_legend"], R.FRONT["es"]["p8_legend"]
    assert "either of the last two usable reports" in legend[0]
    assert "cualquiera de los dos últimos informes utilizables" in legend[1]
