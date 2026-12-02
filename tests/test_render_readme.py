"""README.md, README.es.md and docs/crosswind.md: every result figure comes from results/.

1. Rendering the documents from results/phase1 must leave them unchanged (no stale or
   hand-edited number inside a generated region).
2. Hand-written text (outside generated regions) may not contain decimal numbers or
   percentages other than fixed definitions (render_readme.STATIC_NUMBERS).
3. The Spanish README carries the same figures, links, images and generated regions as the
   English one, and each carries the language switch line.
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


def test_documents_match_results():
    exp = R.expected(R.load())
    for path in R.TARGETS:
        v, b = exp[R.lang_of(path)]
        text = path.read_text()
        assert R.render(text, v, b) == text, f"{path.name} is stale: run scripts/render_readme.py"


@pytest.mark.parametrize("path", R.TARGETS, ids=lambda p: p.name)
def test_no_hand_written_figures(path):
    found = R.static_numbers(path.read_text())
    assert not found, f"{path.name}: figures outside generated regions: {found[:10]}"


def test_both_readmes_share_figures_links_and_regions():
    en, es = (READMES[k].read_text() for k in ("en", "es"))
    # same generated regions, same inline value keys, same images and links, in the same order
    assert [m[1] for m in R.BLOCK_RE.findall(en)] == [m[1] for m in R.BLOCK_RE.findall(es)]
    assert [m[1] for m in R.INLINE_RE.findall(en)] == [m[1] for m in R.INLINE_RE.findall(es)]
    link = re.compile(r"\]\(([^)#]+)\)")
    assert [x for x in link.findall(en) if x != "README.es.md"] == [x for x in link.findall(es) if x != "README.md"]
    # same figures (decimals only; integers inside counts differ in the thousands separator)
    dec = lambda t: re.findall(r"[-+]?\d+\.\d+", R.strip_generated(t))  # noqa: E731
    assert dec(en) == dec(es)


def test_generated_blocks_carry_the_same_decimals_in_both_languages():
    exp = R.expected(R.load())
    dec = lambda t: re.findall(r"[-+]?\d+\.\d+", t)  # noqa: E731
    for name in ("key-results", "status", "phase3", "phase4", "phase5", "phase6", "airports", "panel"):
        assert dec(exp["en"][1][name]) == dec(exp["es"][1][name]), name
    for key, val in exp["en"][0].items():
        assert dec(val) == dec(exp["es"][0][key]), key


def test_language_switch_lines():
    assert READMES["en"].read_text().splitlines()[2] == "English | [Español](README.es.md)"
    assert READMES["es"].read_text().splitlines()[2] == "[English](README.md) | Español"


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
