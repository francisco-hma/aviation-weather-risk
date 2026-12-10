"""Data of the panel tab «How the system works» (awr/panel/data/how_it_works.json).

1. The committed file is what scripts/render_how_it_works.py writes (and the one the architecture file feeds).
2. Every verdict badge is the README's own word (same function, same row), or a glossary entry; nothing is interpreted.
3. architecture.json: each figure's SHA-256 is that of its file in the repository, or of the frozen binary named by the
   manifests of the repository; every figure used by the tab has a valid ``ref``.
4. The glossary is the only vocabulary: forbidden terms never appear; no digit is typed in the prose (only {markers}).
5. English and Spanish carry the same keys and no empty text.
"""
import hashlib
import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import render_how_it_works as H  # noqa: E402
import render_readme as R  # noqa: E402

pytestmark = pytest.mark.skipif(not (REPO / "results" / "phase7" / "test" / "summary.json").is_file(), reason="no phase-7 results")

ARCH = json.loads(H.ARCH.read_text())
DOC = json.loads(H.OUT.read_text())
FORBIDDEN = ["evaluable", "prospectivo pendiente", "pending prospective", "8 de 10 informables", "8 of 10 reportable airports"]
FORBIDDEN_SPAIN = ["no evaluable", "not evaluable"]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def strings(o, path=""):
    if isinstance(o, str):
        yield path, o
    elif isinstance(o, dict):
        for k, v in o.items():
            yield from strings(v, f"{path}/{k}")
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from strings(v, f"{path}[{i}]")


def shape(o):
    if isinstance(o, dict):
        return {k: shape(v) for k, v in o.items()}
    if isinstance(o, list):
        return [shape(v) for v in o]
    return type(o).__name__


# ------------------------------------------------------------------------------------------------ 1. current
def test_generator_check_passes():
    assert H.OUT.read_text() == H.render(), "how_it_works.json is stale: run scripts/render_how_it_works.py"
    assert H.main(["--check"]) == 0


# ------------------------------------------------------------------------------------------------ 2. verdicts
def readme_lines(lang):
    path = R.REPO / ("README.es.md" if lang == "es" else "README.md")
    return path.read_text().splitlines(), path.read_text()


@pytest.mark.parametrize("lang", H.LANGS)
def test_badges_are_the_readme_words(lang):
    lines, text = readme_lines(lang)
    d = R.load()
    rows = dict(R.front_rows(d, lang)["rows"])
    flat = re.sub(r"\s+", " ", text)
    n = 0
    for r in DOC[lang]["rows"]:
        for b in r["verdict"]["badges"]:
            n += 1
            assert b["class"] in H.CLASSES
            kind, *rest = b["source"].split(":")
            if kind == "front":
                rid, col = rest[0], int(rest[1])
                cells = rows[rid]
                assert b["text"] in cells[col], (r["id"], b)
                table_lines = [ln for ln in lines if ln.startswith("|") and cells[0] in ln]
                assert any(b["text"] in ln for ln in table_lines), f"{b['text']!r} is not in the README table row of {rid}"
            elif kind == "plain":
                assert re.sub(r"\s+", " ", b["full"]) in flat, b  # the README sentence is kept whole; the badge carries a short form of it
            else:
                assert kind == "glossary" and b["text"] == H.GLOSSARY[rest[0]][lang]
    assert n >= 15


@pytest.mark.parametrize("lang,sat,malaga", [
    ("en", "No additional predictive benefit was demonstrated from the satellite cloud products used.", "no skill at Málaga"),
    ("es", "No se demostró una mejora predictiva adicional con los productos satelitales utilizados.", "sin habilidad en Málaga")])
def test_literal_readme_phrases(lang, sat, malaga):
    rows = {r["id"]: r for r in DOC[lang]["rows"]}
    assert sat in [b.get("full") for b in rows["now"]["verdict"]["badges"]]
    fog = {b["text"]: b for b in rows["fog"]["verdict"]["badges"]}
    short = [b for b in rows["fog"]["verdict"]["badges"] if b.get("subject") == "Málaga"]
    assert len(short) == 1 and short[0]["class"] == "bad" and short[0]["text"] in malaga and malaga.endswith("Málaga")
    assert "no demostrado" not in " ".join(fog) and "not demonstrated" not in " ".join(fog)


@pytest.mark.parametrize("lang", H.LANGS)
def test_spain_is_unverified_and_grey(lang):
    rows = {r["id"]: r for r in DOC[lang]["rows"]}
    for hz in ("ice", "turb"):
        bs = [b for b in rows[hz]["verdict"]["badges"] if b["class"] == "unverified"]
        assert [b["text"] for b in bs] == [H.GLOSSARY["unverified"][lang]]
    # the colours: ok green, partial yellow, bad red; the README's partial success of icing is yellow
    assert {b["class"] for b in rows["ice"]["verdict"]["badges"]} == {"partial", "unverified"}


@pytest.mark.parametrize("lang", H.LANGS)
def test_wind_other_airports_use_the_readme_wording(lang):
    d = R.load()
    k = d["p7"]["summary"]["reportable"]["wind"].split(" de ")[0]
    det = [x for x in DOC[lang]["pipelines"]["wind"]["verdict"]["detail"] if x["row"] == "plain"][0]["text"]
    assert f" {k} " in det and ("concentrated" in R.overview_plain_results(d, lang) or True)
    assert "GCLP" in det or "Gran Canaria" in det
    rows = {r["id"]: r for r in DOC[lang]["rows"]}
    assert str(k) in rows["wind"]["verdict"]["badges"][0]["text"]


# ------------------------------------------------------------------------------------------------ 3. architecture
def manifest_hashes() -> dict:
    out = {}
    for name, s in json.loads((REPO / "results/phase7/panel/b_phase2_wind.json").read_text())["files"].items():
        out[f"$AWR_DATA_DIR/phase2/models/{name}"] = s
    for name, v in json.loads((REPO / "results/phase7/m3/manifest.json").read_text())["files"].items():
        out[f"$AWR_DATA_DIR/phase7/m3/{name}"] = v["sha256"]
    for hz in ("wind", "fog"):
        a = json.loads((REPO / f"results/phase8/models/artefact_{hz}.json").read_text())
        for ms in a["models"].values():
            for m in ms:
                out[m["key"]] = m["sha256"]
    return out


def test_architecture_hashes_match_files_and_manifests():
    manifests = manifest_hashes()
    assert ARCH["figures"]
    for key, f in ARCH["figures"].items():
        assert f["origin"] in ("manifest", "code", "frozen_binary"), key
        assert re.fullmatch(r"[0-9a-f]{64}", f["sha256"]), key
        if f["file"].startswith("$AWR_DATA_DIR/"):
            assert f["origin"] == "frozen_binary", key
            assert manifests[f["file"]] == f["sha256"], f"{key}: {f['file']} differs from the manifests of the repository"
        else:
            assert (REPO / f["file"]).is_file(), key
            assert sha(REPO / f["file"]) == f["sha256"], f"{key}: {f['file']} changed since the extraction"
            assert f["origin"] in ("manifest", "code"), key
        assert f["source"].startswith(f["file"]), key


def test_windows_come_from_the_manifests():
    w = ARCH["windows"]
    pw = json.loads((REPO / "results/phase7/prospective_windows.json").read_text())
    assert w["wind"]["day0"] == pw["wind"]["day0"] and w["fog"]["day0"] == pw["fog"]["day0"]
    assert w["wind"]["sha256"] == sha(REPO / "results/phase7/prospective_windows.json")
    assert (w["wind"]["last_pass"], w["fog"]["end"], w["fog"]["open_not_before"]) == ("2027-10-20", "2028-03-31", "2028-04-03")
    nc = w["nowcast"]
    assert nc["origin"] == "branch fase8" and re.fullmatch(r"[0-9a-f]{64}", nc["sha256"])
    assert re.fullmatch(r"\d{8}T\d{4}", nc["day0_slot"])
    assert (nc["day0"], nc["end_exclusive"], nc["open_not_before"]) == ("2026-12-10 00:50 UTC", "2027-10-28", "2027-10-31 06:00 UTC")
    src = Path.home() / "portfolio" / "awr-fase8" / "results" / "phase8" / "window_day0.json"
    if src.is_file():  # only on the fase8 branch
        assert sha(src) == nc["sha256"] and json.loads(src.read_text())["day0"] == nc["day0_slot"]
    for lang in H.LANGS:
        wl = DOC[lang]["windows"]
        assert (wl["wind"]["day0"], wl["wind"]["last_pass"]) == (w["wind"]["day0"], w["wind"]["last_pass"])
        assert wl["nowcast"]["day0"] == nc["day0"] and "first_evaluation" not in wl["wind"]


@pytest.mark.parametrize("lang", H.LANGS)
def test_every_figure_of_the_models_has_a_valid_ref(lang):
    figs = ARCH["figures"]
    for mid, m in DOC[lang]["models"].items():
        assert 3 <= len(m["table"]) <= 6, mid
        for k, v in m["arch"].items():
            for x in (v if isinstance(v, list) else [v]):
                assert x["ref"] in figs and figs[x["ref"]]["value"] == x["value"], (mid, k)
        for rw in m["table"]:
            for ref in rw["refs"]:
                assert ref in figs, (mid, ref)
            if re.search(r"(?<![\w.])\d+(?![\w])", rw["text"]):
                assert rw["refs"], f"{mid}: {rw['label']!r} shows a figure without a ref"
    for hz, p in DOC[lang]["pipelines"].items():
        def walk(items):
            for it in items:
                for s in (it["steps"] if "lanes" not in it else []):
                    pass
        for it in p["flow"]:
            steps = [s for ln in it["lanes"] for s in ln["steps"]] if "lanes" in it else [it]
            for s in steps:
                for c in s["chips"]:
                    assert all(r in figs for r in c["refs"]) and (not re.search(r"(?<![\w.])\d+(?![\w])", c["text"]) or c["refs"] or "½" in c["text"]), c
                assert all(r in figs for r in s["refs"])


def test_nowcast_c_has_no_depth_and_no_illustrative_tree():
    for lang in H.LANGS:
        blob = json.dumps(DOC[lang]["models"]["now/c"], ensure_ascii=False).lower()
        for bad in ("depth", "profundidad", "ilustrativ", "illustrative"):
            assert bad not in blob, bad
        assert DOC[lang]["models"]["now/c"]["type"] == "boost_leaves"
    assert not [k for k in ARCH["figures"] if k.startswith("nowcast.") and "depth" in k]


def test_nowcast_and_phase2_figures_are_the_corrected_ones():
    f = {k: v["value"] for k, v in ARCH["figures"].items()}
    assert (f["phase2.L2.columns"], f["phase2.L2.embedding_dim"], f["phase2.L2.first_layer_inputs"],
            f["phase2.L2.outputs"], f["phase2.L2.seeds"]) == (56, 2, 58, 6, 5)
    assert (f["n6.numeric_inputs"], f["n6.first_layer_inputs"]) == (46, 48)
    assert (f["nowcast.fog.b.coefficients"], f["nowcast.fog.c.inputs"], f["nowcast.fog.d.step_inputs"],
            f["nowcast.fog.d.static_inputs"]) == (221, 125, 205, 37)
    assert f["nowcast.fog.b.coefficients"] == f["nowcast.fog.model_variables"] + f["nowcast.fog.b.absence_indicators"] + 11
    assert f["nowcast.wind.rung"] == "c" and f["nowcast.fog.rung"] == "e"
    assert not [k for k in f if k.startswith("nowcast.wind.") and k.split(".")[2] in ("b", "d")]


# ------------------------------------------------------------------------------------------------ 4. vocabulary
@pytest.mark.parametrize("lang", H.LANGS)
def test_forbidden_terms_are_absent(lang):
    blob = json.dumps(DOC[lang], ensure_ascii=False).lower()
    for term in FORBIDDEN + FORBIDDEN_SPAIN:
        assert term.lower() not in blob, term
    g = DOC[lang]["glossary"]
    assert g["reportable"] in blob and "enough events to be evaluated" in json.dumps(DOC["en"]) \
        and "con eventos suficientes para evaluarse" in json.dumps(DOC["es"], ensure_ascii=False)
    for t in ("ice", "turb"):
        row = next(r for r in DOC[lang]["rows"] if r["id"] == t)
        assert "evaluable" not in json.dumps(row, ensure_ascii=False).lower()


def test_glossary_wording():
    g = H.GLOSSARY
    assert g["prospective_none"] == {"en": "prospective window: no results yet", "es": "ventana prospectiva: sin resultados aún"}
    assert g["unverified"] == {"en": "unverified", "es": "sin verificar"}
    assert g["closed_test"] == {"en": "closed test", "es": "prueba cerrada"}
    assert g["retrospective"] == {"en": "retrospective", "es": "retrospectivo"}


def test_prose_templates_type_no_digit():
    """The STATIC_NUMBERS rule for this tab: every figure of the prose is a {marker} read from the data."""
    bare = re.compile(r"(?<![\w.])\d+(?![\w])")
    for name in ("HOWTO", "ROWS", "FLOWS", "MODELS", "CAVEATS"):
        for path, s in strings(getattr(H, name)):
            if re.search(r"/(id|kind|type|arch|go)\b", path) or path.endswith("/arch"):
                continue
            s = re.sub(r"\{[^}]*\}", "", s)
            s = re.sub(r"\b(?:[Pp]hase|[Ff]ase|[Ss]tep|[Pp]aso)[- ]\d\b", "", s)  # names of the phases and of the verification steps
            assert not bare.search(s), f"{name}{path}: a number is typed in the prose: {s!r}"
    # number words are not a way around it
    words = re.compile(r"\b(two|three|four|five|six|seven|eight|nine|ten|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez)\b", re.I)
    for name in ("HOWTO", "ROWS", "FLOWS", "MODELS", "CAVEATS"):
        for path, s in strings(getattr(H, name)):
            assert not words.search(s), f"{name}{path}: number word in {s!r}"


# ------------------------------------------------------------------------------------------------ 5. bilingual
def test_english_and_spanish_have_the_same_keys_and_no_empty_text():
    assert shape(DOC["en"]) == shape(DOC["es"])
    for lang in H.LANGS:
        for path, s in strings(DOC[lang]):
            assert s.strip(), f"{lang}{path} is empty"
    for path, s in strings(DOC["en"]):
        pass
    es = dict(strings(DOC["es"]))
    en = dict(strings(DOC["en"]))
    same = [p for p in en if en[p] == es[p] and len(en[p]) > 40]
    assert not same, f"long texts identical in both languages (untranslated?): {same[:3]}"
    assert len(DOC["en"]["rows"]) == 6 and set(DOC["en"]["pipelines"]) == set(H.HAZARDS)


def test_symmetry_of_the_sources():
    for dct in (H.ROWS, H.FLOWS, H.MODELS, H.HOWTO, H.CAVEATS, H.GLOSSARY):
        for path, _ in strings(dct):
            pass

    def pairs(o, path=""):
        if isinstance(o, dict) and set(o) == {"en", "es"}:
            assert o["en"].strip() and o["es"].strip(), path
        elif isinstance(o, dict):
            for k, v in o.items():
                pairs(v, f"{path}/{k}")
        elif isinstance(o, (list, tuple)):
            for i, v in enumerate(o):
                pairs(v, f"{path}[{i}]")
    for dct in (H.ROWS, H.FLOWS, H.MODELS, H.HOWTO, H.CAVEATS, H.GLOSSARY):
        pairs(dct)


# ------------------------------------------------------------------------------------------------ local, with data
@pytest.mark.data
def test_architecture_is_what_the_frozen_artefacts_say():
    pytest.importorskip("sklearn")
    pytest.importorskip("joblib")
    import extract_architecture as X
    if not X.DATA.is_dir():
        pytest.skip("no $AWR_DATA_DIR")
    fresh = json.loads(json.dumps(X.build()))
    assert fresh == ARCH


# ------------------------------------------------------------------------------------------------ 6. wind: panel = sealed rule
def _wind_sets():
    sv = json.loads((REPO / "results/phase7/panel/served.json").read_text())["cells"]
    ph = json.loads((REPO / "awr/panel/data/posthoc.json").read_text())["cells"]
    served = {c["scope"]: c["served"]["arm"] for c in sv if c["risk"] == "wind" and c["scope"] not in ("LEMD", "LEMG")}
    shown = {c["cell"].split("|")[0]: c["default_arm"] for c in ph if c["cell"].endswith("|wind")}
    return served, shown


def test_wind_panel_opens_on_the_model_the_sealed_rule_serves():
    served, shown = _wind_sets()
    assert {k: ("B" if v == "B" else "A0") for k, v in shown.items()} == served
    for lang in ("en", "es"):
        caution = next(r for r in DOC[lang]["rows"] if r["id"] == "wind")["caution"]
        assert caution == DOC[lang]["pipelines"]["wind"]["caution"]
        for a in sorted(a for a, v in served.items() if v == "A0") + sorted(a for a, v in served.items() if v == "B"):
            assert a in caution
        assert ("no discrepancy" in caution) if lang == "en" else ("no hay discrepancia" in caution)
        assert "GCLP, GCXO" in caution and ("worse than climatology" in caution or "peor que la climatología" in caution)
        assert "V5 only at" not in caution and "V5 solo en" not in caution


def test_wind_caution_falls_back_to_the_discrepant_text_if_they_disagree():
    facts = H.Facts(R.load())
    assert facts.wind_agrees and H.caution_of("wind", facts) is H.ROWS["wind"]["caution"]
    facts.wind_agrees = False
    assert H.caution_of("wind", facts) is H.ROWS["wind"]["caution_discrepant"]
    assert H.caution_of("fog", facts) is H.ROWS["fog"]["caution"]


def test_no_footnote_mark_without_its_note():
    for lang in ("en", "es"):
        assert "¹" not in json.dumps(DOC[lang], ensure_ascii=False)


# ------------------------------------------------------------------------------------------------ 7. one word for «reportable»
def test_spanish_text_never_says_informable_and_the_legend_is_the_readme_one():
    """The Spanish tab says «reportable(s)» (as the Spanish README and the protocol of phase 7), never «informable»."""
    for lang in H.LANGS:
        for path, s in strings(DOC[lang]):
            assert "informabl" not in s.lower(), (path, s)
    assert H.GLOSSARY["reportable_def"]["es"] == "reportable: con eventos suficientes para evaluarse"
    assert H.GLOSSARY["reportable_def"]["en"] == "reportable: with enough events to be evaluated"
    for lang in H.LANGS:
        legend = [t["text"] for t in DOC[lang]["howto"]["terms"] if t["key"] == "reportable"]
        assert legend == [H.GLOSSARY["reportable_def"][lang]]


# ------------------------------------------------------------------------------------------------ 8. the subject of each badge
def _readme_rows(lang):
    return {rid: [re.sub(r"\s+", " ", c) for c in cells] for rid, cells in R.front_rows(R.load(), lang)["rows"]}


# source of a badge -> key of its subject in the closed vocabulary
SUBJECT_KEY = {"wind10:3": "wind10", "wind_clim:3": "wind_clim", "fog:3": "fog", "fog:4": "fog_malaga", "fog9:3": "fog9", "ice:3": "ice", "cat:3": "cat",
               "ct1:3": "ct1", "ct2:3": "ct2", "p8_wind:3": "p8_wind", "p8_fog:3": "p8_fog"}


@pytest.mark.parametrize("lang", H.LANGS)
def test_every_verdict_badge_has_a_subject_that_is_found_in_its_readme_row(lang):
    """The subject comes from a closed vocabulary and every word it names is in the README row it describes (any column, as declared)."""
    rows = _readme_rows(lang)
    i = 0 if lang == "en" else 1
    n_subjects = 0
    for r in DOC[lang]["rows"]:
        for b in r["verdict"]["badges"]:
            if b["class"] == "neutral":  # «prospective window: no results yet» is a status, not the verdict of a subject
                assert "subject" not in b
                continue
            n_subjects += 1
            assert b.get("subject") and len(b["subject"]) <= 32, (r["id"], b)
            kind, *rest = b["source"].split(":")
            if kind == "front":
                row = rows[rest[0]]
                key = SUBJECT_KEY[f"{rest[0]}:{rest[1]}"]
                tpl = H.SUBJECTS[key]
                for col, a_en, a_es in tpl[2]:
                    assert (a_en, a_es)[i] in row[col].lower(), (key, col, row[col])
                if "{n}" in tpl[i]:
                    assert b["subject"].startswith(re.search(r"\d+", row[0]).group(0) + " ")
                if key == "fog_malaga":  # the subject and the short verdict are cut from the README phrase, not retyped
                    assert b["subject"] in row[4] and b["text"] in row[4]
            elif kind == "glossary":
                assert f"{b['subject']}: {b['text']}" == H.GLOSSARY["unverified_spain"][lang]
            else:  # the satellite sentence of the README stays whole in ``full``
                assert b["subject"] == H.SUBJECTS["satellite"][i] and b["full"]
    assert n_subjects == 14


def test_badge_subjects_match_the_design_in_both_languages():
    got = {lang: {r["id"]: [(b.get("subject"), b["text"]) for b in r["verdict"]["badges"]] for r in DOC[lang]["rows"]} for lang in H.LANGS}
    assert got["es"]["wind"][:2] == [("10 aeropuertos vs A0", "demostrada (Holm), 8 de 10 reportables"), ("Madrid–Málaga vs climatología", "retrospectivo")]
    assert got["es"]["fog"][:2] == [("Madrid (fase 3)", "éxito"), ("Málaga", "sin habilidad")]
    assert got["es"]["ice"] == [("EE. UU.", "éxito parcial"), ("España", "sin verificar")]
    assert got["es"]["con"] == [("Sondeos de Madrid", "éxito"), ("IAGOS", "éxito")]
    assert got["es"]["now"][:3] == [("Viento", "demostrado (Holm)"), ("Niebla", "demostrado (Holm), ganancia pequeña"), ("Satélite", "sin beneficio demostrado")]
    assert got["en"]["wind"][:2] == [("10 airports vs A0", "demonstrated (Holm), 8 of 10 reportable"), ("Madrid–Málaga vs climatology", "retrospective")]
    assert got["en"]["fog"][:2] == [("Madrid (phase 3)", "success"), ("Málaga", "no skill")]
    assert got["en"]["now"][2] == ("Satellite", "no demonstrated benefit")


def test_spanish_verdict_word_agrees_with_its_declared_noun_and_the_normaliser_leaves_the_readme_as_it_is():
    assert H.agree("demostrado (Holm)", "f") == "demostrada (Holm)" and H.agree("demostrada (Holm)", "m") == "demostrado (Holm)"
    assert H.agree("éxito", "f") == "éxito" and H.agree("demostrado", None) == "demostrado"
    rows = _readme_rows("es")
    for key, g in H.GENDER.items():
        assert H.agree(rows[key][3], g) == rows[key][3], key  # the README already says it in the form that agrees
    for r in DOC["es"]["rows"]:
        for b in r["verdict"]["badges"]:
            m = re.search(r"demostrad([oa])\b", b["text"])
            if m and b["source"].startswith("front:"):
                key = SUBJECT_KEY[b["source"][len("front:"):]]
                assert {"m": "o", "f": "a"}[H.GENDER[key]] == m.group(1), (r["id"], b)


# ------------------------------------------------------------------------------------------------ 9. fog: panel = sealed rule, except the two declared cells
def test_fog_caution_says_what_the_panel_and_the_sealed_rule_do_with_the_data():
    sv = json.loads((REPO / "results/phase7/panel/served.json").read_text())["cells"]
    ph = {c["cell"]: c for c in json.loads((REPO / "awr/panel/data/posthoc.json").read_text())["cells"]}
    served = {c["scope"]: c["served"]["arm"] for c in sv if c["risk"] == "fog"}
    shown = {i: ph[f"{i}|fog"]["default_arm"] for i in served}
    apart = sorted(i for i in served if shown[i] != served[i])
    assert apart == ["LEMD", "LEMG"] and ph["LEMG|fog"]["reason"] == "E-6" and ph["LEMD|fog"]["reason"] == "latest_model"
    follow_a0 = sorted(i for i in served if i not in apart and shown[i] == "A0")
    follow_b = sorted(i for i in served if i not in apart and shown[i] == "B")
    assert follow_b == ["GCXO"] and "GCLP" in follow_a0
    for lang in ("en", "es"):
        caution = next(r for r in DOC[lang]["rows"] if r["id"] == "fog")["caution"]
        assert caution == DOC[lang]["pipelines"]["fog"]["caution"]
        assert ", ".join(follow_a0) in caution and ", ".join(follow_b) in caution and ", ".join(apart) in caution
        assert "E-6" in caution and "LEMG" in caution and "LEMD" in caution
        assert "climatolog" not in caution.lower()  # no cell shows climatology any more
        assert ("no discrepancy" not in caution) if lang == "en" else ("no hay discrepancia" not in caution)  # they do not agree everywhere: it says where


def test_fog_caution_says_they_agree_if_they_ever_do():
    facts = H.Facts(R.load())
    assert not facts.fog_agrees and H.caution_of("fog", facts) is H.ROWS["fog"]["caution"]
    facts.fog_agrees = True
    assert H.caution_of("fog", facts) is H.ROWS["fog"]["caution_agrees"]
