"""Tests of the Verification tab of the panel (plan 3.7, task T8).

Every figure of the tab is compared with the CSV or JSON it comes from, read here with the plain readers (not with the
code under test).  The breakdown function is applied to the group «reportable without GCLP and GCXO» and must give the
descriptive mean that ``docs/airports_results.md`` publishes.
"""
import ast
import copy
import json
import re
import shutil
from pathlib import Path

import pandas as pd
import pytest

from awr import panel_cells
from awr.panel import schema
from awr.panel import verification as ver

REPO = ver.REPO
T = REPO / "results" / "phase7" / "test"
NOW = "2026-12-02T12:00:00Z"


@pytest.fixture(scope="module")
def payload():
    return ver.build(REPO, now=NOW)


def block(p, bid):
    return next(b for b in p["blocks"] if b["id"] == bid)


def en(p, bid):
    return ver.for_lang(block(p, bid), "en")


def es(p, bid):
    return ver.for_lang(block(p, bid), "es")


def read_csv(name):
    return pd.read_csv(T / name)


# --------------------------------------------------------------------------- shape
def test_validates_and_is_bilingual(payload):
    schema.validate("verification", payload)
    assert ver.check(payload, REPO) == []
    for lang in ("en", "es"):
        flat = ver.for_lang(payload, lang)
        assert "{" not in json.dumps(flat["blocks"][0]["columns"])  # no language object left
    # every translated leaf has both languages and the two differ only where the text differs
    problems = []
    ver._lang_complete(payload, "p", problems)
    assert problems == []


def test_every_title_has_both_languages_and_no_block_is_untitled(payload):
    keys = {b["title_key"] for b in payload["blocks"]}
    assert keys <= {f"verification.{k}" for k in ver.TITLES}
    for k, t in ver.TITLES.items():
        assert t["en"].strip() and t["es"].strip(), k


def test_ids_unique_and_expected_blocks_exist(payload):
    ids = [b["id"] for b in payload["blocks"]]
    assert len(ids) == len(set(ids))
    for must in ("headlines", "airports-wind", "airports-fog", "served", "served-e3", "secondary", "breakdown", "limitations",
                 "provenance", "prospective", "amendments", "seals", *[f"readme-{n}" for n in ver.README_BLOCKS]):
        assert must in ids


def test_same_bytes_twice_and_js_roundtrip(payload):
    again = ver.build(REPO, now=NOW)
    assert schema.dumps(again) == schema.dumps(payload)
    key, back = schema.from_js(ver.render_js(payload))
    assert key == ver.KEY == "static/verification"
    assert back == payload
    schema.validate_js(ver.render_js(payload))


def test_nothing_private_in_the_file(payload):
    text = json.dumps(payload)
    assert "/Users/" not in text and "franciscoherasmartinez" not in text
    assert "awr-receipts" not in text and "francisco-hma" not in text  # the owner and repo of the receipts copy


# --------------------------------------------------------------------------- each figure equals its file
def test_headlines_equal_the_contrasts_csv(payload):
    c = read_csv("contrasts.csv").set_index("contrast_id")
    summary = json.loads((T / "summary.json").read_text())
    rows = en(payload, "headlines")["rows"]
    assert len(rows) == 4
    order = [("wind", "transfer"), ("wind", "improvement"), ("fog", "transfer"), ("fog", "improvement")]
    for row, (hz, kind) in zip(rows, order):
        r = c.loc[f"principal.{hz}.{kind}"]
        prec = 2 if hz == "wind" else 3
        assert row[2] == f"{r['estimate']:+.{prec}f}"
        assert row[3] == f"[{r['ci_lo']:+.{prec}f}, {r['ci_hi']:+.{prec}f}]"
        assert row[4] == f"{r['p_adj']:.4f}"
        assert row[5] == f"«{r['verdict']}»"
        assert row[6] == summary["reportable"][hz].replace(" de ", " of ")
        assert row[7] == f"{int(r['n_cases']):,}"
        assert row[8] == r["units"]
    # the Spanish file differs only in words and in the thousands separator
    assert es(payload, "headlines")["rows"][0][7] == f"{int(c.loc['principal.wind.transfer', 'n_cases']):,}".replace(",", " ")
    assert es(payload, "headlines")["rows"][0][6] == "8 de 10"


@pytest.mark.parametrize("hazard", ["wind", "fog"])
def test_airport_tables_equal_the_csv(payload, hazard):
    served = read_csv("served.csv")
    served = served[served["hazard"] == hazard].reset_index(drop=True)
    cells = read_csv("cells.csv")
    sub = '{"event": "main"}' if hazard == "wind" else '{"event": "V800", "night": 1}'
    cells = cells[(cells["hazard"] == hazard) & (cells["subset"] == sub)].set_index("icao")
    c = read_csv("contrasts.csv").set_index("contrast_id")
    ev = pd.read_csv(REPO / "results/phase7/g0/event_assignment.csv").set_index("icao")
    rows = en(payload, f"airports-{hazard}")["rows"]
    assert [r[0] for r in rows] == list(served["icao"])
    for row, (_, s) in zip(rows, served.iterrows()):
        i = s["icao"]
        cell = cells.loc[i]
        rep = bool(cell["reportable"])
        star = "" if rep else " *"
        assert row[1] == (ev.loc[i, "evento_efectivo"] if hazard == "wind" else "V800")
        assert row[2] == f"{int(cell['n_cases']):,}"
        assert row[3] == f"{int(cell['units_with']):,} / {int(cell['units_without']):,}"
        assert row[4] == ("yes" if rep else "no")
        assert row[5:8] == [f"«{c.loc[f'seal.{hazard}.{i}.{p}', 'verdict']}»" for p in ("A0-C", "B-C", "B-A0")]
        assert row[8] == f"{s['bss_A0']:+.3f}{star}" and row[9] == f"{s['bss_B']:+.3f}{star}"
        assert row[10] == s["served"] + (" (B candidate)" if s["candidate"] == "B" else "")
        assert row[11] == ("-" if s["served"] == "B" else str(s["reasons"]).replace(" - ", " − "))


def test_unreportable_cells_are_starred_and_wind_events_are_the_effective_ones(payload):
    rows = {r[0]: r for r in en(payload, "airports-wind")["rows"]}
    assert rows["LEBL"][8].endswith(" *") and rows["LEIB"][9].endswith(" *")
    assert not rows["LEPA"][8].endswith("*")
    assert rows["LEBL"][1] == "aip_lebl_dia" and rows["GCLP"][1] == "comun_20_10"
    fog = {r[0]: r for r in en(payload, "airports-fog")["rows"]}
    assert "LEZL" not in fog and fog["GCLP"][8].endswith(" *")


def test_served_table_and_e3_block_equal_the_csv(payload):
    served = read_csv("served.csv")
    rows = en(payload, "served")["rows"]
    assert len(rows) == len(served) == 19
    for row, (_, s) in zip(rows, served.iterrows()):
        assert row[1] == s["icao"] and row[2] == s["served"]
        assert row[4] == f"{s['skill_gap']:+.4f}" and row[5] == f"{s['margin']:.2f}"
    c = read_csv("contrasts.csv").set_index("contrast_id")
    e3 = en(payload, "served-e3")["rows"]
    # exactly the cells where the frozen rule serves an A0 that is «peor» than C: GCLP and GCXO in wind
    bad = served[(served["hazard"] == "wind") & (served["served"] == "A0") & (served["verdict_A0_C"] == "peor")]
    assert [r[0] for r in e3] == list(bad["icao"]) == ["GCLP", "GCXO"]
    for r in e3:
        a = c.loc[f"seal.wind.{r[0]}.A0-C"]
        assert r[1] == f"{a['estimate']:+.4f} [{a['ci_lo']:+.4f}, {a['ci_hi']:+.4f}]" and r[2] == f"{a['p_adj']:.4f}"
        assert r[3] == "«peor»"
    text = en(payload, "served-e3-note")["text"]
    assert "post-hoc" in text and "2 Dec 2026" in text and "the previous model has no skill here" in text
    assert "improvement not demonstrated at this airport" in text
    assert "el modelo anterior no tiene habilidad aquí" in es(payload, "served-e3-note")["text"]


def test_secondary_equals_the_csv(payload):
    c = read_csv("contrasts.csv")
    s = c[(c["family"] == "secondary") & ~c["contrast_id"].str.startswith("S1.") & (c["verdict"] != "no aplica")]
    rows = en(payload, "secondary")["rows"]
    assert [r[0] for r in rows] == list(s["contrast_id"])
    for row, (_, r) in zip(rows, s.iterrows()):
        assert row[2] == f"{r['p_adj']:.4f}" and row[3] == f"«{r['verdict']}»" and row[4] == f"{int(r['n_cases']):,}"
        if not pd.isna(r["estimate"]):
            assert float(row[1].split(" ")[0]) == pytest.approx(r["estimate"], abs=0.0051)
    s4 = c[c["contrast_id"] == "S4.wind.A0nocorr-C"].iloc[0]
    assert f"{s4['estimate']:+.2f} [{s4['ci_lo']:+.2f}, {s4['ci_hi']:+.2f}]" in en(payload, "secondary-note")["text"]


def test_provenance_and_prospective_equal_their_files(payload):
    summary = json.loads((T / "summary.json").read_text())
    opened = json.loads((REPO / "results/phase7/test_opened.json").read_text())
    ann = json.loads((REPO / "results/phase7/test_reservations_annulled.json").read_text())
    frozen = json.loads((REPO / "results/phase7/frozen_choices.json").read_text())
    rows = {r[0]: r[1] for r in en(payload, "provenance")["rows"]}
    assert rows["SHA-256 of the freeze (prefix)"] == summary["frozen_sha256"][:12]
    assert rows["SHA-256 of the sealed predictions (prefix)"] == summary["predictions_sha256"][:12]
    assert rows["SHA-256 of the labels (prefix)"] == summary["labels_sha256"][:12]
    assert rows["Test opened (UTC)"] == opened["opened_utc"] and rows["Test completed (UTC)"] == opened["completed_utc"]
    assert rows["Cases of the sealed test: wind"] == f"{summary['n_cases']['wind']:,}"
    assert rows["Reservations annulled before the seal"] == str(len(ann))
    assert rows["Model hash (prefix): A0 / wind_A0"] == frozen["inference_sha256"]["A0"]["wind_A0"][:12]
    assert rows["Model hash (prefix): B / final_wind_V5.pkl"].startswith(
        frozen["inference_sha256"]["B"]["$AWR_DATA_DIR/phase7/m3/final_wind_V5.pkl"][:12])
    e1 = read_csv("e1_quarantine_gefs.csv")
    assert rows["GEFS copies in quarantine (E-1): equal / total / unmatched"] == f"{int((e1['status'] == 'equal').sum())} / {len(e1)} / 0"
    # prospective: day 0 of the two windows from the window file; before day 0 the status says so
    w = json.loads((REPO / "results/phase7/prospective_windows.json").read_text())
    prow = {r[0]: r for r in en(payload, "prospective")["rows"]}
    assert prow["Wind"][2] == w["wind"]["day0"] and prow["Fog"][4] == "2028-04-03"
    assert prow["Wind"][7] == "window not started"


# --------------------------------------------------------------------------- the descriptive breakdown (post-hoc)
def test_breakdown_function_reproduces_the_published_mean():
    """Plan T8: the group «reportable without GCLP and GCXO» gives, from served.csv, the mean docs/airports_results.md publishes."""
    served, cells = read_csv("served.csv"), read_csv("cells.csv")
    mean, icaos = ver.descriptive_mean(served, cells, "wind", exclude=("GCLP", "GCXO"))
    n, published = ver.published_descriptive_mean(REPO)
    assert (n, published) == (6, "+0.18")
    assert len(icaos) == n and sorted(icaos) == sorted(["LEPA", "LEAL", "GCTS", "LEVC", "LEZL", "LEBB"])
    assert f"{mean:+.2f}" == published
    # by hand, from the published per-airport values (independent of the function)
    bss = served[(served["hazard"] == "wind") & served["icao"].isin(icaos)]["bss_A0"]
    assert mean == pytest.approx(bss.sum() / 6)
    assert mean == pytest.approx(0.18202060770260284)
    # the phase history of both languages (docs/phases*.md, where the per-hazard table now lives) says the same figure
    for name in ("docs/phases.md", "docs/phases.es.md"):
        assert f"{published}" in (REPO / name).read_text()


def test_all_reportable_mean_is_the_headline_estimate():
    served, cells = read_csv("served.csv"), read_csv("cells.csv")
    c = read_csv("contrasts.csv").set_index("contrast_id")
    m0, ic = ver.descriptive_mean(served, cells, "wind")
    mb, _ = ver.descriptive_mean(served, cells, "wind", column="bss_B")
    assert len(ic) == 8
    assert m0 == pytest.approx(c.loc["principal.wind.transfer", "estimate"])
    assert mb - m0 == pytest.approx(c.loc["principal.wind.improvement", "estimate"])
    f0, fi = ver.descriptive_mean(served, cells, "fog")
    assert fi == ["LEPA", "GCXO"] and f0 == pytest.approx(c.loc["principal.fog.transfer", "estimate"])


def test_breakdown_zones_and_group_means(payload):
    assert ver.CANARY == tuple(schema.CANARY_AIRPORTS)
    served, cells = read_csv("served.csv"), read_csv("cells.csv")
    assert {ver.zone_of(i) for i in served["icao"]} == {"iberia_baleares", "canarias"}
    assert {i for i in served["icao"] if ver.zone_of(i) == "canarias"} == {"GCLP", "GCTS", "GCXO"}
    rows = {(r[0], r[1]): r for r in en(payload, "breakdown")["rows"]}
    pen = rows[("Wind", "Peninsula + Balearics")]
    can = rows[("Wind", "Canary Islands")]
    sub = served[served["hazard"] == "wind"].set_index("icao")
    assert pen[2] == "LEPA, LEAL, LEVC, LEZL, LEBB" and pen[3] == "5"
    assert pen[4] == f"{sub.loc[['LEPA', 'LEAL', 'LEVC', 'LEZL', 'LEBB'], 'bss_A0'].mean():+.2f}"
    assert can[2] == "GCLP, GCTS, GCXO" and can[4] == f"{sub.loc[['GCLP', 'GCTS', 'GCXO'], 'bss_A0'].mean():+.2f}"
    assert can[5] == f"{sub.loc[['GCLP', 'GCTS', 'GCXO'], 'bss_B'].mean():+.2f}"
    ref = rows[("Wind", "Reportable airports without GCLP and GCXO")]
    assert ref[4] == "+0.18" and ref[3] == "6"
    # unreportable airports (LEBL, LEIB) are in no group
    assert all("LEBL" not in r[2] and "LEIB" not in r[2] for r in rows.values())
    # fog: one reportable airport per zone
    assert rows[("Fog", "Peninsula + Balearics")][2] == "LEPA" and rows[("Fog", "Canary Islands")][2] == "GCXO"
    assert ("Fog", "Reportable airports without GCLP and GCXO") not in rows


def test_breakdown_is_labelled_post_hoc_and_descriptive(payload):
    for lang in ("en", "es"):
        text = ver.for_lang(block(payload, "breakdown-note"), lang)["text"]
        assert "post-hoc" in text.lower()
        assert ("not a contrast" in text) if lang == "en" else ("no es un contraste" in text)
        assert "no interval" in text if lang == "en" else "sin intervalo" in text
    assert "post-hoc" in ver.TITLES["breakdown"]["en"] and "post-hoc" in ver.TITLES["breakdown"]["es"]


def test_empty_group_is_an_error():
    served, cells = read_csv("served.csv"), read_csv("cells.csv")
    with pytest.raises(ver.VerificationError):
        ver.descriptive_mean(served, cells, "wind", zone="canarias", exclude=("GCLP", "GCTS", "GCXO"))


# --------------------------------------------------------------------------- README blocks and static texts
def test_readme_blocks_are_extracted_by_their_marks_and_cleaned(payload):
    # the blocks live in the README (key-results) or in its phase history docs/phases*.md (status, phase2-6, airports)
    for lang, names in (("en", ("README.md", "docs/phases.md")), ("es", ("README.es.md", "docs/phases.es.md"))):
        raw = ver.readme_blocks("\n".join((REPO / n).read_text() for n in names))
        assert set(ver.README_BLOCKS) | {"airports"} <= set(raw)
        # the front page keeps only the key results; the phase blocks and the phase-7 limitations live in docs/phases*.md
        front = set(ver.readme_blocks((REPO / names[0]).read_text()))
        history = set(ver.readme_blocks((REPO / names[1]).read_text()))
        assert "key-results" in front and not ({"status", "phase2", "phase3", "phase4", "phase5", "phase6", "airports"} & front)
        assert {"status", "phase2", "phase3", "phase4", "phase5", "phase6", "airports"} <= history
        for b in ver.README_BLOCKS:
            got = ver.for_lang(block(payload, f"readme-{b}"), lang)["text"]
            assert got == ver._clean_md(raw[b])
            assert "![" not in got and "<!--" not in got
            assert not re.search(r"\]\((?!https?://)", got)
    lim_en = en(payload, "limitations")["text"]
    assert lim_en.startswith("- *In fog only 2 of 9 airports are reportable*")
    assert es(payload, "limitations")["text"].startswith("- *En niebla solo hay 2 de 9")
    assert "English only" in en(payload, "limitations-detail")["text"] and "solo en inglés" in es(payload, "limitations-detail")["text"]


def test_clean_md_rules():
    md = "Text [a link](docs/x.md) and [web](https://example.org/p).\n\n![img](docs/img/a.png)\n\n<!-- hidden -->\n\n\n\nEnd\n"
    assert ver._clean_md(md) == "Text a link and [web](https://example.org/p).\n\nEnd\n"


def test_amendments_cover_e1_to_e5_with_their_date(payload):
    rows = en(payload, "amendments")["rows"]
    assert [r[0] for r in rows] == ["E-1", "E-2", "E-3", "E-4", "E-5"]
    assert all(r[1] == "2026-12-02" for r in rows)
    assert all(r[1] == "2-12-2026" for r in es(payload, "amendments")["rows"])
    e1 = read_csv("e1_quarantine_gefs.csv")
    assert f"The {len(e1)} Kaggle copies" in rows[0][2]
    assert "hypothesis" in rows[4][2].lower() and "2027 prospective window" in rows[4][2]  # E-5: registered, judged in 2027
    assert "Registered hypothesis (not a result)" in rows[4][2]


def test_seals_table_covers_every_value_of_the_cell_file(payload):
    keys = [r[0] for r in en(payload, "seals")["rows"]]
    assert keys == [*panel_cells.FIELD1, *panel_cells.FIELD2]


# --------------------------------------------------------------------------- check mode
def test_check_fails_on_a_figure_changed_by_hand(payload):
    bad = copy.deepcopy(payload)
    row = block(bad, "headlines")["rows"][0]
    assert row[2] == "-0.41"
    row[2] = "-0.40"
    problems = ver.check(bad, REPO)
    assert problems and any("headlines" in p or "blocks[0]" in p for p in problems)
    assert any("-0.40" in p and "-0.41" in p for p in problems)


@pytest.mark.parametrize("bid,edit", [
    ("airports-wind", lambda b: b["rows"][1].__setitem__(8, "+0.390")),
    ("breakdown", lambda b: b["rows"][3].__setitem__(4, "+0.19")),
    ("secondary", lambda b: b["rows"][0].__setitem__(2, "0.0001")),
    ("provenance", lambda b: b["rows"][1].__setitem__(1, "deadbeef0000")),
    ("readme-phase2", lambda b: b["text"].__setitem__("en", b["text"]["en"].replace("0.", "9.", 1))),
])
def test_check_fails_on_any_block_edited_by_hand(payload, bid, edit):
    bad = copy.deepcopy(payload)
    edit(block(bad, bid))
    assert ver.check(bad, REPO)


def test_check_fails_on_a_missing_language_or_a_bad_schema(payload):
    bad = copy.deepcopy(payload)
    bad["blocks"][1]["text"] = bad["blocks"][1]["text"]["en"]  # a note with one language only
    assert ver.check(bad, REPO)
    worse = copy.deepcopy(payload)
    del worse["blocks"][0]["sources"]
    assert any(p.startswith("schema:") for p in ver.check(worse, REPO))
    empty_es = copy.deepcopy(payload)
    empty_es["blocks"][1]["text"]["es"] = " "
    assert any("empty text" in p for p in ver.check(empty_es, REPO))


def mini_root(tmp_path: Path) -> Path:
    """A copy of the inputs of the tab, to edit a source and see ``check`` notice it."""
    for rel in ("results/phase7/test/summary.json", "results/phase7/test/contrasts.csv", "results/phase7/test/served.csv",
                "results/phase7/test/cells.csv", "results/phase7/test/e1_quarantine_gefs.csv", "results/phase7/g0/event_assignment.csv",
                "results/phase7/test_opened.json", "results/phase7/test_reservations_annulled.json",
                "results/phase7/frozen_choices.json", "results/phase7/prospective_windows.json", "README.md", "README.es.md",
                "docs/phases.md", "docs/phases.es.md", "docs/airports_results.md"):
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / rel, dst)
    return tmp_path


def test_check_notices_a_source_that_changed_under_a_written_file(tmp_path, payload):
    root = mini_root(tmp_path)
    assert ver.check(ver.build(root, now=NOW), root) == []
    written = ver.build(root, now=NOW)
    served = pd.read_csv(root / "results/phase7/test/served.csv")
    served.loc[(served["hazard"] == "wind") & (served["icao"] == "LEAL"), "bss_A0"] += 0.5
    served.to_csv(root / "results/phase7/test/served.csv", index=False)
    problems = ver.check(written, root)
    assert problems
    # and the cross-check with the published mean fails too, as the descriptive mean moved
    assert any("docs/airports_results.md publishes" in p for p in problems)


def test_check_cross_checks_the_published_mean(tmp_path):
    root = mini_root(tmp_path)
    doc = root / "docs/airports_results.md"
    doc.write_text(doc.read_text().replace("is +0.18 (published", "is +0.21 (published"))
    problems = ver.check(ver.build(root, now=NOW), root)
    assert any("publishes +0.21" in p for p in problems)
    doc.write_text("no figure here")
    assert any("cross-check" in p for p in ver.check(ver.build(root, now=NOW), root))


def test_cli_build_then_check_then_tamper(tmp_path, capsys):
    out = tmp_path / "verification.js"
    assert ver.main(["build", "--out", str(out), "--now", NOW]) == 0
    assert ver.main(["check", "--file", str(out)]) == 0
    assert "verification: ok" in capsys.readouterr().out
    text = out.read_text()
    assert "+0.63" in text
    out.write_text(text.replace("+0.63", "+0.64", 1))
    assert ver.main(["check", "--file", str(out)]) == 1
    assert "FAILED" in capsys.readouterr().out
    wrong_key = tmp_path / "other.js"
    wrong_key.write_text(schema.to_js("static/seals", {"x": 1}))
    assert ver.main(["check", "--file", str(wrong_key)]) == 1


# --------------------------------------------------------------------------- prospective windows (fixture)
def test_prospective_status_counts_and_coverage(tmp_path):
    root = mini_root(tmp_path)
    receipts = tmp_path / "receipts"
    (receipts / "manifest" / "wind").mkdir(parents=True)
    for d in ("20261203", "20261204", "20261206"):
        (receipts / "manifest" / "wind" / f"{d}.json").write_text("{}")
    (receipts / "missed_passes").mkdir()
    (receipts / "missed_passes" / "wind.json").write_text(json.dumps([{"pass_date": "20261205"}]))
    cov = [{"lead_h": 9, "n": 100, "confirmatory": 80, "share": 0.8}, {"lead_h": 12, "n": 100, "confirmatory": 100, "share": 1.0}]
    p = ver.build(root, now="2026-12-06T08:00:00Z", receipts_root=receipts, coverage=cov)
    row = {r[0]: r for r in en(p, "prospective")["rows"]}["Wind"]
    assert row[5:8] == ["3", "1", "day 4 of 322"]
    assert {r[0]: r for r in es(p, "prospective")["rows"]}["Viento"][7] == "día 4 de 322"
    fog_row = {r[0]: r for r in en(p, "prospective")["rows"]}["Fog"]
    assert fog_row[5:7] == ["0", "0"]  # a receipts copy without fog manifests: none sealed, none lost
    c = en(p, "prospective-coverage")["rows"]
    assert c == [["9", "100", "80", "80.0 %"], ["12", "100", "100", "100.0 %"]]
    assert ver.check(p, root, receipts_root=receipts, coverage=cov) == []
    # a window that has ended
    late = ver.build(root, now="2027-11-01T00:00:00Z")
    assert {r[0]: r for r in en(late, "prospective")["rows"]}["Wind"][7] == "window closed"


def test_prospective_without_a_window_file_says_so(tmp_path):
    root = mini_root(tmp_path)
    (root / "results/phase7/prospective_windows.json").unlink()
    p = ver.build(root, now=NOW)
    assert en(p, "prospective")["rows"] == []
    assert "No window yet for: wind, fog, icing, turbulence, contrails" in en(p, "prospective-note")["text"]


# --------------------------------------------------------------------------- isolation (plan 5.4)
def test_module_opens_nothing_and_asks_no_network():
    src = (REPO / "awr/panel/verification.py").read_text()
    imported = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
    forbidden = {"awr.prospective_eval", "awr.prospective_blind", "awr.m4_entry", "awr.custody", "requests", "urllib", "urllib.request",
                 "socket", "httpx", "boto3", "s3fs", "fsspec"}
    assert not imported & forbidden
    assert "test_predictions" not in src and "custody_manifest" not in src
    assert not re.search(r"https?://", src)
