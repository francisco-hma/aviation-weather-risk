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
"""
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
    norm = lambda t: [x.replace(".es.md", ".md") for x in link.findall(t) if Path(x).name not in SWITCH_TARGETS]  # noqa: E731
    assert norm(en) == norm(es)
    # same figures (decimals only; integers inside counts differ in the thousands separator)
    dec = lambda t: re.findall(r"[-+]?\d+\.\d+", R.strip_generated(t))  # noqa: E731
    assert dec(en) == dec(es)
    full = lambda t: re.findall(r"[-+]?\d+\.\d+", t)  # noqa: E731
    assert full(en) == full(es)


def test_generated_blocks_carry_the_same_decimals_in_both_languages():
    exp = R.expected(R.load())
    dec = lambda t: re.findall(r"[-+]?\d+\.\d+", t)  # noqa: E731
    for name in ("key-results", "airports-skill", "verification", "panel-short", "limitations", "roadmap", "references",
                 "phase1", "status", "phase2", "phase3", "phase4", "phase5", "phase6", "airports", "panel"):
        assert dec(exp["en"][1][name]) == dec(exp["es"][1][name]), name
    for key, val in exp["en"][0].items():
        assert dec(val) == dec(exp["es"][0][key]), key


def test_language_switch_lines():
    assert READMES["en"].read_text().splitlines()[2] == "English | [Español](README.es.md)"
    assert READMES["es"].read_text().splitlines()[2] == "[English](README.md) | Español"
    assert R.PHASES.read_text().splitlines()[2] == "English | [Español](phases.es.md)"
    assert R.PHASES_ES.read_text().splitlines()[2] == "[English](phases.md) | Español"


def test_readme_layout_and_footer():
    """The overview order: pitch, hero image, demo line and key results before any method; the footer kept."""
    for path, footer, heads in ((READMES["en"], "Developed with the assistance of AI tools.",
                                 ["Key results", "What it does", "How it works", "How it is verified", "The panel",
                                  "Limitations", "What is original here"]),
                                (READMES["es"], "Desarrollado con la ayuda de herramientas de IA.",
                                 ["Resultados principales", "Qué hace", "Cómo funciona", "Cómo se verifica", "El panel",
                                  "Limitaciones", "Qué es aportación propia"])):
        text = path.read_text()
        assert text.rstrip().splitlines()[-1] == footer
        h2 = [x[3:] for x in text.splitlines() if x.startswith("## ")]
        assert h2[:len(heads)] == heads, h2
        top = text.split("\n## ")[0]
        assert "docs/img/phase7_panel_summary.png" in top and "<!-- BEGIN demo -->" in top
        assert "```mermaid" in text and "docs/phases" in text


def test_overview_blocks_carry_final_models_and_openings():
    d = R.load()
    exp = R.expected(d)
    en, es = exp["en"][1], exp["es"][1]
    k = en["key-results"]
    # final (delivered) models: wind phase 2 at LEMD/LEMG, fog X-I4-hgb, icing L2, turbulence L1, contrails L1
    for needle in ("+0.467 [+0.427, +0.503]", "+0.593 [+0.558, +0.627]", "+0.63 [+0.35, +1.30]", "+0.200 [+0.081, +0.299]",
                   "+0.114 [+0.063, +0.182]", "AUC 0.821 [0.794, 0.847]", "AUC 0.766 [0.747, 0.782]",
                   "+0.307 [+0.265, +0.347]", "+0.475 [+0.376, +0.552]", "partial success"):
        assert needle in k, needle
    assert k.startswith("- **") and k.index("- **") < k.index("| Hazard |"), "highlights come before the table"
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
    # demo line is a placeholder until DEMO_URL is set; no invented address
    assert "coming when the repository is made public" in en["demo"] and "http" not in en["demo"]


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
