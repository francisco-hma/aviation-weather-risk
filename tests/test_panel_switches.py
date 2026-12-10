"""Phase 7 panel, task T12: history, scoreboard, Verification and the model switch of every airport.

* the ``seals.switch`` block (``awr.panel.seals.model_switch_table``) in the site schema and in the file the generator emits;
* the keys the screens of T10 held in ``site.UI_EXTRA`` now live in the dictionaries of T9, in both languages;
* the pure half of ``history.js``, ``score.js`` and ``verification.js`` (``node --test tests/js/switches.test.js``);
* the pages themselves, opened from disk in headless Chrome with the synthetic day: the mandatory labels of plan 4.3 in both
  languages, a day with no observation saying so, the state of the switch coming back from the URL.
No network: every page is opened with ``map=0``.  The tests that need node, Chrome or the generated results are skipped without them.
"""
from __future__ import annotations

import copy
import json
import re
import subprocess

import pytest

from awr.panel import i18n, labels, schema, seals, site
from tests import panel_factory as pf
from tests.test_panel_site import NODE, REPO, WEB, _dump, _expected, _squash, needs_chrome, needs_node

PANEL = REPO / "results" / "phase7" / "panel"
needs_results = pytest.mark.skipif(not (PANEL / "seals.json").is_file(), reason="results/phase7/panel/seals.json is not generated")
MOVED = ("app.day", "app.screen_pending", "summary.notes", "seal.note", "seal.climatology", "seal.field2.demonstrated",
         "seal.field2.not_applicable")


# =========================================================================== the schema and the generator
@needs_results
def test_the_seals_file_with_its_switch_validates_and_the_switch_is_what_the_table_function_gives():
    obj = json.loads((PANEL / "seals.json").read_text())
    schema.validate("seals", obj)
    cells, ev, served = (json.loads((PANEL / f"{n}.json").read_text()) for n in ("cells", "evidence", "served"))
    posthoc = seals.load_posthoc()
    assert obj["switch"] == json.loads(schema.dumps(seals.model_switch_table(served, ev, posthoc)))
    assert seals.site_seals_file(cells, ev, posthoc, served)["switch"] == seals.model_switch_table(served, ev, posthoc)
    assert "switch" not in seals.site_seals_file(cells, ev, posthoc)  # without served.json there is no switch to build


@needs_results
def test_the_switch_exists_in_every_airport_and_only_the_declared_cells_open_on_another_arm():
    sw = json.loads((PANEL / "seals.json").read_text())["switch"]
    assert {c["zone"] for c in sw["cells"]} == set(schema.AIRPORTS)  # P4: every airport
    posthoc = seals.load_posthoc()
    differing = {c["cell"] for c in sw["cells"] if c["default_arm"] != c["served_by_rule"]}
    assert differing == {k for k, v in posthoc["cells"].items() if v["default_arm"] != next(
        c["served_by_rule"] for c in sw["cells"] if c["cell"] == k)}
    for c in sw["cells"]:
        assert {o["arm"] for o in c["options"]} == {"A0", "B", "C"}


@needs_results
def test_a_malformed_switch_is_refused():
    obj = json.loads((PANEL / "seals.json").read_text())
    for edit in (lambda s: s["cells"][0].update(default_arm="P"),  # an arm that is not an option
                 lambda s: s["cells"][0]["options"].append(dict(s["cells"][0]["options"][0])),  # an arm twice
                 lambda s: s["cells"][0]["options"][0].update(label_key=None),  # a seal missing where the model is not the reference
                 lambda s: s["cells"][0].update(extra=1),
                 lambda s: s.update(posthoc_sha256="xyz")):
        bad = copy.deepcopy(obj)
        edit(bad["switch"])
        with pytest.raises(schema.PanelSchemaError):
            schema.validate("seals", bad)
    nothing = copy.deepcopy(obj)
    nothing["switch"]["cells"] = []  # a served.json without arms has no switch: allowed
    schema.validate("seals", nothing)


# =========================================================================== the dictionaries
def test_the_keys_of_site_ui_extra_are_in_the_dictionaries_of_t9_in_both_languages():
    for lang in ("en", "es"):
        assert not [k for k in MOVED if k in site.UI_EXTRA[lang]]  # retired from UI_EXTRA (T10 may add keys of its own there)
    for lang in ("en", "es"):
        d = i18n.load(lang)
        for k in MOVED:
            assert d[k], (lang, k)
    assert i18n.load("en")["seal.field2.demonstrated"] != i18n.load("es")["seal.field2.demonstrated"]
    bundle = site.i18n_bundle()
    assert bundle["en"].keys() == bundle["es"].keys()
    assert all(k in bundle["en"] for k in MOVED)


def test_every_key_the_t12_screens_name_exists_in_both_languages():
    en, es = i18n.load("en"), i18n.load("es")
    for name in ("history", "score", "verification"):
        text = (WEB / "js" / f"{name}.js").read_text()
        keys = set(re.findall(r"\bt\('([a-z0-9_]+(?:\.[a-z0-9_]+)+)'", text))
        keys |= set(re.findall(r"'((?:history|score|verif|night|unit|switch|arm)\.[a-z0-9_]+)'", text))
        assert keys, name
        assert not sorted(k for k in keys if k not in en or k not in es), (name, sorted(k for k in keys if k not in en or k not in es))


# =========================================================================== the pure half of the scripts
@needs_node
def test_node_tests_of_the_switches_pass():
    r = subprocess.run([NODE, "--test", str(REPO / "tests" / "js" / "switches.test.js")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1000:]


@needs_node
def test_the_scripts_are_valid_javascript():
    for n in ("history", "score", "verification", "core"):
        r = subprocess.run([NODE, "--check", str(WEB / "js" / f"{n}.js")], capture_output=True, text=True)
        assert r.returncode == 0, f"{n}: {r.stderr}"


def test_core_tells_a_capture_when_the_maps_are_idle():
    """The empty maps of the first captures: they were taken before the tiles arrived.  The page now says when every map is idle."""
    core = (WEB / "js" / "core.js").read_text()
    for needle in ("data-maps-idle", "map.on('idle'", "AWR.mapsIdle"):
        assert needle in core, needle


# =========================================================================== the pages (headless Chrome, from disk, no network)
@pytest.fixture(scope="module")
def built(tmp_path_factory):
    from awr.panel import verification

    root = tmp_path_factory.mktemp("t12")
    day = pf.make_day(root / "inputs")
    files = pf.site_files(day)
    if (PANEL / "seals.json").is_file():
        files["static/seals"] = json.loads((PANEL / "seals.json").read_text())
    files["static/verification"] = verification.build()
    sc = copy.deepcopy(files["score/provisional"])
    sc["rows"] = [dict(r, shown_arm="B") for r in sc["rows"]]
    files["score/provisional_B"] = sc
    out = root / "site"
    site.write_site(out, files)
    return out, files


@pytest.fixture(scope="module")
def pages(built, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("chrome12")
    cache: dict[str, tuple[str, str]] = {}

    def get(fragment: str):
        if fragment not in cache:
            cache[fragment] = _dump(built[0], fragment, tmp)
        return cache[fragment]

    return get


def test_the_css_of_the_screens_is_part_of_the_site(built):
    css = (built[0] / "assets" / "app.css").read_text()
    assert ".e4-box" in css and ".score-table" in css and css.startswith("/* generated from awr/panel/palette.py")
    for n in ("history", "score", "verification"):
        assert (built[0] / "assets" / "js" / f"{n}.js").is_file()


@needs_chrome
@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("risk,icao", [("wind", "LEBL"), ("wind", "GCLP"), ("fog", "LEMG"), ("fog", "LEMD"), ("fog", "LEZL")])
def test_the_history_carries_its_mandatory_labels(pages, lang, risk, icao):
    _, text = pages(f"s=history&ap={icao}&r={risk}&l={lang}")
    keys = set(labels.required_keys("history")) | set(labels.required_keys("history", risk, icao))
    for key in sorted(keys):
        assert _expected(key, lang) in text, f"{lang} {risk} {icao}: {key}"


@needs_chrome
def test_a_day_with_no_observation_says_so_and_a_day_with_some_says_how_many(pages):
    _, none = pages("s=history&ap=GCLP&r=wind")  # the synthetic day only has the METAR of LEBL
    assert _squash(i18n.load("en")["history.not_observed"]) in none
    assert _squash("0 of 22 valid hours") not in none  # nothing was observed: no coverage line pretends otherwise
    dom, some = pages("s=history&ap=LEBL&r=wind")
    assert _squash("4 of 22 valid hours with an observation; 1 with the event") in some
    assert dom.count('class="ev-mark ev-event"') == 1 and dom.count("ev-no_event") >= 3 and "ev-unobserved" in dom
    _, fog = pages("s=history&ap=LEBL&r=fog&l=es")
    assert _squash(i18n.load("es")["history.not_observed"]) in fog


def _ui(lang):
    return {**i18n.load(lang), **site.UI_EXTRA[lang]}


def _closed_test_b_vs_a0(icao):
    """The verdict of the contrast B-A0 of the closed test for the wind of an airport, read from the public contrasts file."""
    import pandas as pd

    df = pd.read_csv(REPO / "results" / "phase7" / "test" / "contrasts.csv")
    return df.loc[df["contrast_id"] == f"seal.wind.{icao}.B-A0", "verdict"].iloc[0]


A0_WIND = ("LEBL", "LEAL", "GCLP", "GCTS", "GCXO", "LEVC", "LEIB")  # the wind cells whose sealed rule serves A0


@needs_results
def test_the_alternative_label_of_every_a0_airport_is_derived_from_the_closed_test_not_typed():
    """«better in the closed test» only where the contrast B-A0 of the closed test is demonstrated; neutral otherwise (the seals file carries that verdict)."""
    sw = {c["cell"]: c for c in json.loads((PANEL / "seals.json").read_text())["switch"]["cells"]}
    served = {c["scope"]: c["served"]["arm"] for c in json.loads((PANEL / "served.json").read_text())["cells"] if c["risk"] == "wind"}
    assert {i for i, a in served.items() if a == "A0" and i not in ("LEMD", "LEMG")} == set(A0_WIND)
    better = set()
    for i in A0_WIND:
        b = {o["arm"]: o for o in sw[f"{i}|wind"]["options"]}["B"]
        test = _closed_test_b_vs_a0(i)
        assert b["improvement_vs_A0"] == seals.normalize_verdict(test), i  # the seals file says what the closed test says
        if b["improvement_vs_A0"] == "demostrada":
            better.add(i)
    assert better == {"GCLP", "GCXO"}  # the only two where B is demonstrably better than A0 in the closed test


@needs_chrome
@needs_results
@pytest.mark.parametrize("lang", ["en", "es"])
def test_wind_opens_on_the_sealed_rule_with_v5_one_click_away_and_labelled(pages, lang):
    ui = _ui(lang)
    shown = lambda arm: ui["arm.shown"].format(arm=ui[arm])  # noqa: E731
    # LEBL (the rule serves A0): opens on A0, the selector offers V5 (B) with the neutral label (no evidence at this airport)
    dom, text = pages(f"s=airport&ap=LEBL&r=wind&l={lang}")
    assert _squash(shown("summary.model.a0")) in text and 'data-arm="B"' in dom and 'data-arm="A0"' in dom
    assert _squash(ui["alt.v5"]) in text and 'data-alt="neutral"' in dom and _squash(ui["alt.neutral"]) in text
    assert _squash(ui["alt.better"]) not in text
    # one click: the alternative (m=alt in the URL) shows V5 (B)
    dom_alt, text_alt = pages(f"s=airport&ap=LEBL&r=wind&l={lang}&m=alt")
    assert _squash(shown("summary.model.improved")) in text_alt
    assert _squash(ui["model.note.b_alt"]) in text_alt and _squash(ui["model.note.b"]) not in text_alt  # B chosen as an alternative is not said to be the default
    # LEPA (the rule serves B): opens on B, the alternative is the previous model
    dom, text = pages(f"s=airport&ap=LEPA&r=wind&l={lang}")
    assert _squash(ui["model.note.b"]) in text and _squash(ui["model.note.b_alt"]) not in text  # B served by the rule: shown by default
    assert _squash(shown("summary.model.improved")) in text and 'data-alt="previous"' in dom and _squash(ui["alt.previous"]) in text
    # LEMD (phase 2): no entry, no selector
    dom, _ = pages(f"s=airport&ap=LEMD&r=wind&l={lang}")
    assert 'class="model-toggle"' not in dom


@needs_chrome
@needs_results
@pytest.mark.parametrize("icao", A0_WIND)
def test_the_label_on_the_page_is_the_one_the_closed_test_derives(pages, icao):
    ui = _ui("en")
    dom, text = pages(f"s=airport&ap={icao}&r=wind&l=en")
    kind = "better" if seals.normalize_verdict(_closed_test_b_vs_a0(icao)) == "demostrada" else "neutral"
    assert f'data-alt="{kind}"' in dom and _squash(ui["alt." + kind]) in text, icao


@needs_chrome
@needs_results
@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("icao", ["GCLP", "GCXO"])
def test_worse_than_climatology_is_visible_next_to_the_value_not_in_a_tooltip(pages, icao, lang):
    ui = _ui(lang)
    dom, text = pages(f"s=airport&ap={icao}&r=wind&l={lang}")
    m = re.search(r'<div class="value-seal vs-worse"[^>]*>(.*?)</div>', dom, re.S)
    assert m and _squash(ui["seal.headline.worse"]) in _squash(re.sub(r"<[^>]+>", " ", m.group(1)))
    assert dom.index('class="readout"') < dom.index('class="value-seal') < dom.index('class="model-toggle"')  # right under the value, above the curves
    assert _squash(ui["alt.better"]) in text  # and V5 is labelled as better in the closed test where that is true


@needs_chrome
def test_the_model_switch_of_the_url_is_read_back_on_the_history_and_follows_the_declared_table(pages):
    dflt, _ = pages("s=history&ap=GCLP&r=wind")
    new, _ = pages("s=history&ap=GCLP&r=wind&m=new")
    en = i18n.load("en")
    assert _squash(en["arm.shown"].format(arm=en["arm.A0"])) in _squash(re.sub(r"<[^>]+>", "", dflt))  # the arm of the sealed rule by default (Francisco, 2026-12-10)
    assert _squash(en["arm.shown"].format(arm=en["arm.A0"])) in _squash(re.sub(r"<[^>]+>", "", new))  # the history ignores older m= links
    assert 'id="compare-select"' not in new  # there is no "compare with" any more
    # the same state, after a "reload": the fragment is all there is
    again, _ = pages("s=history&ap=GCLP&r=wind&m=new")
    assert again == new


@needs_chrome
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_scoreboard_carries_its_labels_the_e4_box_and_the_rule_of_the_minimum_sample(pages, lang):
    dom, text = pages(f"s=scoreboard&l={lang}")
    keys = set(labels.required_keys("scoreboard"))
    for risk in labels.SCREEN_RISKS["scoreboard"]:
        keys |= set(labels.required_keys("scoreboard", risk))
    for key in sorted(keys):
        assert _expected(key, lang) in text, f"{lang}: {key}"
    assert 'class="e4-box"' in dom
    d = i18n.load(lang)
    assert _squash(d["score.insufficient"]) in text  # LEPA: 4 events
    assert _squash(d["score.min_sample"].format(n=20)) in text
    # LEBL (30 events, 400 without) shows its BSS and LEPA (4 events) does not
    lepa = re.search(r'<tr data-icao="LEPA" class="short">(.*?)</tr>', dom, re.S).group(1)
    assert "0.17" not in lepa and "insufficient" in lepa
    lebl = re.search(r'<tr data-icao="LEBL" class="enough">(.*?)</tr>', dom, re.S).group(1)
    assert "0.17" in lebl.replace(",", ".") and "provisional" in lebl or lang == "es"
    # the model shown does not depend on a comparison: older links with m=new give the same page
    older, _ = pages(f"s=scoreboard&l={lang}&m=new")
    assert older == dom


@needs_chrome
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_verification_shows_only_the_final_model_and_carries_its_labels_in_the_notes(pages, built, lang):
    dom, text = pages(f"s=verification&l={lang}")
    keys = set(labels.required_keys("verification"))
    for risk in labels.SCREEN_RISKS["verification"]:
        keys |= set(labels.required_keys("verification", risk))
    for key in sorted(keys):
        assert _expected(key, lang) in text, f"{lang}: {key}"
    assert 'class="vnotes cmp-more"' in dom  # the mandatory labels are in the folded notes
    assert not set(labels.DOCS_ONLY) & set(labels.required("verification")).union(*(labels.required("verification", r) for r in labels.SCREEN_RISKS["verification"]))  # E-3 history: in docs/, not required on the panel
    for b in built[1]["static/verification"]["blocks"]:  # the protocol blocks (static/verification still exists for the repository) are not drawn
        assert f'data-block="{b["id"]}"' not in dom, b["id"]
    assert "**" not in re.sub(r"<[^>]+>", "", dom)


# =========================================================================== fog: the same criterion as wind (decision of 2026-12-10)
def _served_fog_arms():
    return {c["scope"]: c["served"]["arm"] for c in json.loads((PANEL / "served.json").read_text())["cells"] if c["risk"] == "fog"}


def _closed_test_fog_b_vs_a0(icao):
    import pandas as pd

    df = pd.read_csv(REPO / "results" / "phase7" / "test" / "contrasts.csv")
    return df.loc[df["contrast_id"] == f"seal.fog.{icao}.B-A0", "verdict"].iloc[0]


FOG_RULE_A0 = ("LEBL", "LEPA", "LEAL", "GCLP", "GCTS", "LEVC", "LEBB", "LEIB")


@needs_results
def test_the_fog_alternative_label_is_derived_from_the_closed_test_and_never_better_where_it_is_not_demonstrated():
    served = _served_fog_arms()
    assert {i for i, a in served.items() if a == "A0" and i not in ("LEMD", "LEMG")} == set(FOG_RULE_A0) and served["GCXO"] == "B"
    sw = {c["cell"]: c for c in json.loads((PANEL / "seals.json").read_text())["switch"]["cells"]}
    for i in FOG_RULE_A0:
        b = {o["arm"]: o for o in sw[f"{i}|fog"]["options"]}["B"]
        assert b["improvement_vs_A0"] == seals.normalize_verdict(_closed_test_fog_b_vs_a0(i)), i
        assert b["improvement_vs_A0"] != "demostrada", i  # so no fog alternative may say «better in the closed test»


@needs_chrome
@needs_results
@pytest.mark.parametrize("lang", ["en", "es"])
def test_fog_opens_on_the_sealed_rule_with_n7_one_click_away_and_the_note_is_true_in_each_case(pages, lang):
    ui = _ui(lang)
    shown = lambda arm: ui["arm.shown"].format(arm=ui[arm])  # noqa: E731
    # LEBL (the rule serves A0): A0 by default, N7 (B) as a neutral alternative; the note under the chart says A0 is the default
    dom, text = pages(f"s=airport&ap=LEBL&r=fog&l={lang}")
    assert _squash(shown("summary.model.a0fog")) in text and 'data-arm="B"' in dom and 'data-alt="neutral"' in dom and _squash(ui["alt.n7"]) in text
    assert _squash(ui["model.note.a0_fog"]) in text and _squash(ui["model.note.a0_fog_alt"]) not in text and _squash(ui["alt.better"]) not in text
    dom_alt, text_alt = pages(f"s=airport&ap=LEBL&r=fog&l={lang}&m=alt")  # one click: B (N7), said to be a chosen alternative
    assert _squash(shown("summary.model.improved")) in text_alt and _squash(ui["model.note.b_fog_alt"]) in text_alt and _squash(ui["model.note.b_fog"]) not in text_alt
    # GCXO (the rule serves B): B by default, the alternative is the previous model A0
    dom, text = pages(f"s=airport&ap=GCXO&r=fog&l={lang}")
    assert _squash(shown("summary.model.improved")) in text and _squash(ui["model.note.b_fog"]) in text and 'data-alt="previous"' in dom
    # GCLP: the served A0 with its seal «n/r» printed next to the value, not climatology
    dom, text = pages(f"s=airport&ap=GCLP&r=fog&l={lang}")
    m = re.search(r'<div class="value-seal[^"]*"[^>]*>(.*?)</div>', dom, re.S)
    assert m and _squash(shown("summary.model.a0fog")) in _squash(re.sub(r"<[^>]+>", " ", m.group(1)))
    assert dom.index('class="fog"') < dom.index('class="value-seal')
