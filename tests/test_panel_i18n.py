"""Phase 7 panel T9: dictionaries EN/ES, imported wordings, registry of mandatory labels, number formats."""
import json
import re
from pathlib import Path

import pytest

from awr import icing, turbulence
from awr.panel import i18n, labels, verification
from awr.panel import palette as pal
from awr.panel_cells import FIELD1

REPO = Path(__file__).resolve().parents[1]
EN, ES = i18n.raw("en"), i18n.raw("es")
# Keys whose text is the same in both languages on purpose (proper names, symbols, a licence line).
SAME_IN_BOTH = {"app.lang.en", "app.lang.es", "seal.nr", "seal.provisional", "seal.post_hoc", "label.post_hoc", "cmp.where_iagos", "tile.prob",
                "unit.kt", "unit.km", "unit.h", "route.distance", "enroute.hover", "map.basemap",
                "members.by_model.ifs", "members.by_model.gefs", "how.col.var", "how.g.lead", "board.hover", "airport.hourly.bar"}


def _flat(text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"(?m)^>\s?", "", text).replace("*", "")
    return re.sub(r"\s+", " ", text)


# --------------------------------------------------------------------------------- the two files
def test_both_languages_have_the_same_keys():
    assert set(EN) == set(ES)
    assert i18n.keys() == tuple(sorted(EN))
    assert len(EN) > 150  # the whole interface, not a stub


def test_keys_are_dotted_lowercase_names():
    for k in EN:
        assert re.fullmatch(r"[a-z0-9_]+(\.[A-Za-z0-9_-]+)+", k), k


def test_no_empty_text_and_no_stray_whitespace():
    for lang, d in (("en", EN), ("es", ES)):
        for k, v in d.items():
            assert v.strip() == v and v, (lang, k)
            assert "  " not in v and "\n" not in v, (lang, k)


def test_same_placeholders_in_both_languages():
    for k in EN:
        pe = i18n.placeholders(i18n.load("en")[k])
        ps = i18n.placeholders(i18n.load("es")[k])
        assert pe == ps, (k, pe, ps)


def test_every_placeholder_is_a_plain_name():
    for lang in i18n.LANGS:
        for k, v in i18n.load(lang).items():
            for name in i18n.placeholders(v):
                assert re.fullmatch(r"[a-z_]+", name), (lang, k, name)


def test_spanish_is_translated_not_copied():
    en_full, es_full = i18n.load("en"), i18n.load("es")
    same = {k for k in en_full if en_full[k] == es_full[k]}
    assert same <= SAME_IN_BOTH, sorted(same - SAME_IN_BOTH)


def test_no_private_paths_or_tokens_in_the_texts():
    for lang in i18n.LANGS:
        blob = json.dumps(i18n.load(lang))
        assert "/Users/" not in blob and "franciscoherasmartinez" not in blob
        assert not re.search(r"(ghp_|sk-[A-Za-z0-9]{10}|api[_-]?key)", blob, re.I)


def test_no_validation_figure_is_hard_coded_in_a_text():
    # every number of a result comes from a file; the dictionaries hold only wording and thresholds (placeholders)
    fig = re.compile(r"(BSS|AUC|Brier|skill|habilidad)\W{0,3}[-+]?\d", re.I)
    for lang in i18n.LANGS:
        for k, v in i18n.load(lang).items():
            assert not fig.search(v), (lang, k, v)


# --------------------------------------------------------------------------------- imported wordings
def test_references_point_to_known_imports_with_a_source_in_that_language():
    for lang, d in (("en", EN), ("es", ES)):
        for k, v in d.items():
            name = i18n.import_name(v)
            if name is None:
                continue
            assert labels.is_import(name), (lang, k)
            assert labels.imported_text(name, lang), (lang, k)  # an import has a source in that language


def test_where_the_repo_has_the_wording_the_json_does_not_retype_it():
    for name, imp in labels.IMPORTS.items():
        key = f"label.{name}"
        if name == "icing_us" or name == "turb_us":
            key = f"label.{name}"
        for lang, d in (("en", EN), ("es", ES)):
            has_source = imp.text(lang) is not None
            value = d[key]
            if has_source:
                assert value == labels.IMPORT_PREFIX + name, (lang, name)
            else:
                assert i18n.import_name(value) is None and value, (lang, name)  # a translation, written by hand


def test_the_sentences_are_the_ones_of_the_code():
    assert i18n.load("en")["label.icing_us"] == icing.SPAIN_SENTENCE
    assert i18n.load("en")["label.turb_us"] == turbulence.SPAIN_SENTENCE
    # copied, not imported (contract C0): the Spanish text is the one of WIND_LABEL in awr/a0_surface.py, which
    # is read here as a text file, never imported
    src = (REPO / "awr" / "a0_surface.py").read_text(encoding="utf-8")
    m = re.search(r'^WIND_LABEL = "([^"]+)"', src, re.M)
    assert m and i18n.load("es")["label.wind_a0"] == m.group(1)
    assert labels.imported_text("icing_us", "en") is icing.SPAIN_SENTENCE or \
        labels.imported_text("icing_us", "en") == icing.SPAIN_SENTENCE


def test_the_footer_is_the_disclaimer_of_the_phase_history_in_each_language():
    en = i18n.t("label.footer", "en")
    es = i18n.t("label.footer", "es")
    assert en in _flat((REPO / "docs" / "phases.md").read_text())
    assert es in _flat((REPO / "docs" / "phases.es.md").read_text())
    for part in ("not an aeronautical meteorological service", "Annex 3", "2017/373", "not for flight planning",
                 "AIRAC AMDT 11/26", "not for navigation"):
        assert part.lower() in en.lower(), part
    assert "AIRAC AMDT 11/26" in es and "navegación" in es


@pytest.mark.parametrize("name", sorted(labels.IMPORTS))
def test_each_imported_sentence_is_found_literally_in_its_source(name):
    imp = labels.IMPORTS[name]
    for lang in i18n.LANGS:
        text = imp.text(lang)
        if text is None:
            continue
        if name in ("icing_us", "turb_us", "wind_a0"):
            continue  # code constants, checked above
        # the README and its phase history (docs/phases*.md), where the phase blocks live
        src = _flat("\n".join((REPO / f).read_text() for f in (("README.es.md", "docs/phases.es.md") if lang == "es"
                                                               else ("README.md", "docs/phases.md"))))
        if name in ("lezl_descriptive", "twelve_of_14"):
            src = _flat((REPO / "docs" / "airports_results.md").read_text())
        assert text in src, (name, lang)


def test_a_missing_sentence_fails_loudly(tmp_path, monkeypatch):
    monkeypatch.setattr(labels, "REPO", tmp_path)
    (tmp_path / "README.md").write_text("nothing here")
    loader = labels._from_file("README.md", r"Verification is US-only\.")
    with pytest.raises(labels.ImportedTextError):
        loader()
    with pytest.raises(labels.ImportedTextError):
        labels._from_file("NOPE.md", "x")()


def test_the_mandatory_phrases_of_the_brief_are_in_english_and_spanish():
    en, es = i18n.load("en"), i18n.load("es")
    must_en = {
        "label.icing_us": "not verified over spain", "label.us_only": "us-only",
        "label.modelled_exposure": "modelled exposure, not observed contrails",
        "label.outside_lead": "outside the verified range", "label.provisional": "provisional, not confirmatory",
        "label.improvement_not_demonstrated": "improvement not demonstrated at this airport",
        "label.previous_no_skill": "the previous model has no skill here",
        "label.great_circle": "great circle, not an ats route", "label.twelve_of_14": "12 of the first 14",
        "label.next_night": "next night (00-12 utc)", "label.lemg_no_skill": "no skill",
        "label.lezl_descriptive": "descriptive", "label.fog_reportable": "airports are reportable",
        "label.aip_backwards": "2026 aip applied backwards", "label.post_hoc": "post-hoc",
        "label.approx_lvp": "not the tower's decision",
        "label.icing_fl050": "least supported", "label.turb_fl450": "least supported",
        "label.icing_fraction": "not a calibrated probability", "label.turb_fraction": "not a calibrated probability",
        "label.runway_sketch": "raw members, no correction",
    }
    must_es = {
        "label.icing_us": "no verificada sobre españa", "label.modelled_exposure": "no estelas observadas",
        "label.outside_lead": "fuera del rango verificado", "label.provisional": "provisional, no confirmatorio",
        "label.improvement_not_demonstrated": "mejora no demostrada en este aeropuerto",
        "label.previous_no_skill": "el modelo anterior no tiene habilidad aquí",
        "label.great_circle": "no una ruta ats", "label.twelve_of_14": "12 de los 14 primeros",
        "label.wind_a0": "adaptación causal de 90 días",
    }
    for k, frag in must_en.items():
        assert frag in en[k].lower(), (k, en[k])
    for k, frag in must_es.items():
        assert frag in es[k].lower(), (k, es[k])


def test_capfirst():
    assert i18n.capfirst("the previous model") == "The previous model"
    assert i18n.capfirst("") == ""


# --------------------------------------------------------------------------------- Verification titles (T8)
def test_verification_titles_are_imported_from_t8_in_both_languages():
    ids = set(verification.TITLES)
    assert "note" in ids  # the generic title of every block without one of its own
    for lang in i18n.LANGS:
        raw = i18n.raw(lang)
        assert {k for k in raw if k.startswith("verification.")} == {f"verification.{i}" for i in ids}
        for i in ids:
            assert raw[f"verification.{i}"] == f"{labels.IMPORT_PREFIX}verification.{i}"  # not retyped
            assert i18n.t(f"verification.{i}", lang) == verification.TITLES[i][lang]
    assert labels.verification_ids() == tuple(verification.TITLES)
    assert i18n.t("verification.note", "es") == "Notas"
    # whatever title key a block asks for exists in the dictionaries
    for block_id in (*ids, "no-such-block"):
        assert verification.title_key(block_id) in EN


def test_the_panel_texts_do_not_import_the_modules_the_contract_forbids():
    import subprocess
    import sys

    code = ("import sys; import awr.panel.i18n as i; i.load('en'); i.load('es'); import awr.panel.palette; "
            "bad=[m for m in ('awr.a0_surface','awr.frozen_refs') if m in sys.modules]; print(bad)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=REPO, check=True)
    assert out.stdout.strip() == "[]"


# --------------------------------------------------------------------------------- registry of labels
def test_every_label_has_a_key_in_both_files():
    for lab in labels.LABELS.values():
        assert lab.key in EN and lab.key in ES, lab.id
        assert lab.key == f"label.{lab.id}"
        assert lab.kind in ("repo", "copied", "D"), lab.id
        assert (lab.imported is not None) == (lab.kind == "repo"), lab.id
        if lab.imported:
            assert lab.imported in labels.IMPORTS


def test_every_label_key_in_the_files_is_in_the_registry():
    assert {k for k in EN if k.startswith("label.")} == {l.key for l in labels.LABELS.values()}


def test_every_import_is_used_by_a_label():
    assert {l.imported for l in labels.LABELS.values() if l.imported} == set(labels.IMPORTS)


def test_required_labels_exist_and_every_label_is_required_somewhere():
    for screen in labels.SCREENS:
        for risk in (None, *labels.SCREEN_RISKS[screen]):
            for key in labels.required_keys(screen, risk):
                assert key in EN, (screen, risk, key)
    assert set(labels.all_required_ids()) | set(labels.DOCS_ONLY) == set(labels.LABELS)  # the E-3 history is the only exception: in docs/, not on a screen


def test_every_screen_carries_the_footer():
    for screen in labels.SCREENS:
        assert "footer" in labels.required(screen)
        for risk in labels.SCREEN_RISKS[screen]:
            assert "footer" in labels.required(screen, risk)


def test_experimental_over_spain_badge_goes_with_icing_and_turbulence_only():
    """Decision of 2 Dec 2026: icing and turbulence over Spain are «Experimental over Spain — verified only with US pilot reports», in both languages."""
    assert EN["label.experimental_spain"] == "Experimental over Spain — verified only with US pilot reports"
    assert ES["label.experimental_spain"].startswith("Experimental sobre España — verificado solo con")
    assert labels.LABELS["experimental_spain"].kind == "D"
    for screen in ("summary", "enroute", "route", "verification"):
        for risk in ("icing", "turbulence"):
            assert "experimental_spain" in labels.required(screen, risk), (screen, risk)
        for risk in ("wind", "fog", "contrails"):
            if risk in labels.SCREEN_RISKS[screen]:
                assert "experimental_spain" not in labels.required(screen, risk), (screen, risk)


def test_plan_4_3_label_per_risk():
    assert {"icing_us", "icing_fraction", "icing_fl050", "outside_lead"} <= set(labels.required("enroute", "icing"))
    assert {"turb_us", "turb_fraction", "turb_fl450"} <= set(labels.required("enroute", "turbulence"))
    assert {"modelled_exposure", "issr_station"} <= set(labels.required("enroute", "contrails"))
    assert "great_circle" in labels.required("route", "icing")
    assert {"next_night", "fog_reportable"} <= set(labels.required("summary", "fog"))
    assert {"wind_a0", "aip_backwards"} <= set(labels.required("airport", "wind"))
    for screen in ("history", "scoreboard"):
        assert "provisional" in labels.required(screen, "wind")
    assert "provisional_box" in labels.required("scoreboard", "fog")
    assert "twelve_of_14" in labels.required("verification")


def test_e3_labels_are_required_on_no_screen_the_history_is_in_the_docs():
    # E-3 is superseded by the latest-model default (2 Dec 2026) and the panel shows only the final model: its labels are required nowhere (they live in README and docs/)
    assert set(labels.DOCS_ONLY) == {"post_hoc", "previous_no_skill", "improvement_not_demonstrated"}
    assert not set(labels.DOCS_ONLY) & set(labels.all_required_ids())
    for screen in labels.SCREENS:
        for risk in (None, *labels.SCREEN_RISKS[screen]):
            assert not set(labels.DOCS_ONLY) & set(labels.required(screen, risk)), (screen, risk)
    docs = "\n".join(p.read_text() for p in (labels.REPO / "docs").glob("*.md")) + (labels.REPO / "README.md").read_text()
    assert "improvement not demonstrated at this airport" in docs and "the previous model has no skill here" in docs and "post-hoc" in docs


def test_fog_caveats_follow_their_airports():
    assert "lemg_no_skill" in labels.required("airport", "fog", "LEMG")
    assert "lemg_no_skill" not in labels.required("airport", "fog", "LEMD")
    assert "approx_lvp" not in labels.required("airport", "fog", "LEMD")  # LEMD fog is V800 now; the LVP wording is the closed test's, on Verification
    assert "lezl_descriptive" in labels.required("summary", "fog", "LEZL")
    assert {"approx_lvp", "lemg_no_skill", "lezl_descriptive"} <= set(labels.required("verification", "fog"))


def test_required_rejects_unknown_screens_and_risks():
    with pytest.raises(KeyError):
        labels.required("nope")
    with pytest.raises(KeyError):
        labels.required("scoreboard", "icing")  # no scoreboard for the route risks
    with pytest.raises(KeyError):
        labels.required("enroute", "wind")


def test_design_wordings_are_the_ones_without_a_source():
    d = {l.id for l in labels.design_wordings()}
    assert d == {l.id for l in labels.LABELS.values() if l.kind == "D"}
    assert {l.id for l in labels.LABELS.values() if l.kind == "copied"} == {"wind_a0"}
    assert {"provisional", "outside_lead", "icing_fraction", "turb_fraction", "runway_sketch"} <= d
    assert not d & {"footer", "icing_us", "modelled_exposure"}


# --------------------------------------------------------------------------------- seals
def test_field1_values_are_the_ones_of_panel_cells():
    assert set(labels.field1_seals()) == set(FIELD1)
    assert labels.seal_id("no demostrada") == "not_demonstrated"
    assert labels.seal_id("n/r") == "nr"
    assert labels.seal_id("peor que la climatología") == "worse"
    for f in ("demostrada (test cerrado)", "demostrada (ventana prospectiva)", "confirmada"):
        assert labels.seal_id(f) == "demonstrated"
    assert labels.seal_id("sensibilidad (sin recibo previo)") == "sensitivity"
    with pytest.raises(KeyError):
        labels.seal_id("demostrado")


def test_seal_texts_exist_for_every_seal_and_variant():
    for sid in pal.SEAL_IDS:
        assert f"seal.{sid}" in EN
    for f in FIELD1:
        assert f"seal.variant.{labels.variant_id(f)}" in EN
    assert "seal.post_hoc" in EN and "seal.provisional" in EN
    assert i18n.t("seal.not_demonstrated", "es") == "no demostrado"
    assert i18n.t("seal.demonstrated", "en") == "demonstrated"
    assert i18n.t("seal.nr", "en") == i18n.t("seal.nr", "es") == "n/r"
    with pytest.raises(KeyError):
        labels.variant_id("x")


# --------------------------------------------------------------------------------- t(), bundle, formats
def test_t_fills_placeholders_and_checks_them():
    assert i18n.t("slider.value", "en", h=24, time="12:00") == "+24 h, valid 12:00 UTC"
    assert i18n.t("slider.value", "es", h=24, time="12:00") == "+24 h, válido 12:00 UTC"
    assert i18n.t("app.loading") == "Loading…"  # English by default
    with pytest.raises(i18n.I18nError):
        i18n.t("slider.value", "en", h=24)  # missing placeholder
    with pytest.raises(i18n.I18nError):
        i18n.t("app.loading", "en", extra=1)
    with pytest.raises(i18n.I18nError):
        i18n.t("no.such.key")
    with pytest.raises(i18n.I18nError):
        i18n.t("app.loading", "fr")


def test_threshold_texts_take_their_numbers_from_the_palette():
    g, r = round(100 * pal.GREEN_BELOW), round(100 * pal.RED_FROM)
    assert i18n.t("legend.green", "en", p=g) == "below 10 %"
    assert i18n.t("legend.amber", "en", lo=g, hi=r) == "10 to 40 %"
    assert i18n.t("legend.red", "es", p=r) == "desde el 40 %"
    txt = i18n.t("label.presentation_thresholds", "en", green=g, red=r)
    assert "presentation thresholds" in txt and "no operational authority" in txt
    assert "{" not in i18n.t("zones.strip.legend", "es", green=5, red=25)


def test_bundle_is_resolved_deterministic_json():
    for lang in i18n.LANGS:
        b = i18n.bundle(lang)
        assert b == i18n.bundle(lang)
        data = json.loads(b)
        assert data == i18n.load(lang)
        assert labels.IMPORT_PREFIX not in b


def test_load_returns_a_copy():
    d = i18n.load("en")
    d["app.title"] = "changed"
    assert i18n.load("en")["app.title"] != "changed"


def test_unknown_language_is_refused():
    with pytest.raises(i18n.I18nError):
        i18n.load("fr")
    with pytest.raises(i18n.I18nError):
        i18n.fmt_number(1.0, "fr")


@pytest.mark.parametrize("x,lang,dec,signed,expected", [
    (12.345, "en", 1, False, "12.3"), (12.345, "es", 1, False, "12,3"),
    (475684, "en", 0, False, "475,684"), (475684, "es", 0, False, "475 684"),
    (0.18, "en", 2, True, "+0.18"), (0.18, "es", 2, True, "+0,18"),
    (-1.7, "en", 2, False, "−1.70"), (-0.001, "en", 1, False, "0.0"), (0, "es", 0, True, "+0"),
    (1234567.891, "es", 2, False, "1 234 567,89"),
])
def test_number_formats(x, lang, dec, signed, expected):
    assert i18n.fmt_number(x, lang, dec, signed) == expected


def test_percent_and_factor_formats():
    assert i18n.fmt_pct(0.1234, "en", 1) == "12.3 %"
    assert i18n.fmt_pct(0.1234, "es", 1) == "12,3 %"
    assert i18n.fmt_pct(0.4) == "40 %"
    assert i18n.fmt_times(2.345, "es") == "2,3"
    with pytest.raises(ValueError):
        i18n.fmt_number(float("nan"))
