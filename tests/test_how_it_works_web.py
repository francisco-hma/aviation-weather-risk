"""The «How it works» tab of the panel (web/js/howitworks.js): the site that carries it, and the page opened from disk in headless Chrome.

The page is the site of the synthetic day of ``tests.panel_factory`` written to a temporary folder (never the user's real site).  A probe script
(``tests/js/howitworks_probe.js``) is loaded first, through a copy of ``index.html``; once the screen is drawn it measures the SVG and writes the result
to ``<body data-probe>``, which the test reads from the dumped DOM.  The tests that need node or Chrome are skipped where they are not installed.
"""
from __future__ import annotations

import html
import importlib.util
import json
import re
import subprocess
import sys

import pytest
from test_panel_site import CHROME, NODE, REPO, needs_chrome, needs_node

from awr.panel import i18n, site
from awr.panel import schema as sch
from tests import panel_factory as pf

_spec = importlib.util.spec_from_file_location("phase7_panel", REPO / "scripts" / "phase7_panel.py")
_panel = sys.modules.get("phase7_panel") or importlib.util.module_from_spec(_spec)
if "phase7_panel" not in sys.modules:
    sys.modules["phase7_panel"] = _panel
    _spec.loader.exec_module(_panel)
SIZE_BUDGETS_MB = _panel.SIZE_BUDGETS_MB  # the budgets of the generator, not copies of them

DOC = json.loads((REPO / "awr/panel/data/how_it_works.json").read_text(encoding="utf-8"))
PROBE = REPO / "tests/js/howitworks_probe.js"


# --------------------------------------------------------------------------- the files of the site
@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("how")
    day = pf.make_day(root / "inputs")
    out = root / "site"
    manifest = site.write_site(out, pf.site_files(day))
    return out, manifest


def test_the_site_carries_the_script_and_one_data_file_per_language(built):
    out, manifest = built
    assert "assets/js/howitworks.js" in manifest
    html_text = (out / "index.html").read_text()
    assert html_text.index("assets/js/core.js") < html_text.index("assets/js/howitworks.js")
    for lang in ("en", "es"):
        key, obj = sch.from_js((out / f"data/static/how_{lang}.js").read_text())
        assert key == f"static/how_{lang}"
        assert obj["schema"] == 1 and obj["lang"] == lang and obj["doc"] == DOC[lang]  # the document as it is, nothing added or changed
        assert obj["source_schema"] == DOC["schema"]
    assert obj == site.how_static("es")


def test_the_data_files_are_identical_between_builds_and_public(built, tmp_path):
    out, manifest = built
    again = site.write_site(tmp_path / "again", pf.site_files(pf.make_day(tmp_path / "inputs")))
    for lang in ("en", "es"):
        rel = f"data/static/how_{lang}.js"
        assert manifest[rel] == again[rel]
    sch.assert_public(site.how_static("en"), "how_en")


def test_the_size_budgets_still_hold_with_the_tab(built):
    out, manifest = built
    own = sum((out / r).stat().st_size for r in manifest if r in ("index.html", "assets/app.css") or r.startswith("assets/js/"))
    static = sum((out / r).stat().st_size for r in manifest if re.fullmatch(r"data/static/[a-z0-9_]+\.js", r))
    assert own <= SIZE_BUDGETS_MB["own_html_css_js"] * 1e6, own  # plan 7.1: index + css + own scripts
    assert static <= SIZE_BUDGETS_MB["static_data"] * 1e6, static  # plan 7.1: the fixed data, both languages of the tab included


def test_an_unknown_language_is_refused():
    with pytest.raises(site.SiteError):
        site.how_static("fr")


def test_the_interface_keys_of_the_tab_exist_in_both_languages():
    en, es = i18n.load("en"), i18n.load("es")
    assert en["tab.how"] == "How it works" and es["tab.how"] == "Cómo funciona"
    assert es["how.system"] == "Sistema" and es["how.back"] == "Volver" and es["how.see_inside"] == "ver por dentro"
    used = set()
    src = (REPO / "awr/panel/web/js/howitworks.js").read_text()
    used |= set(re.findall(r"\bt\('([a-z0-9_]+(?:\.[a-z0-9_]+)+)'", src))
    used |= {f"how.win.{k}" for w in DOC["en"]["windows"].values() for k in w if k not in ("label", "status")}
    assert used and not sorted(k for k in used if k not in en or k not in es)


@needs_node
def test_the_pure_half_of_the_screen():
    done = subprocess.run([NODE, "--test", str(REPO / "tests/js/howitworks.test.js")], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]


@needs_node
def test_every_node_test_of_the_panel_passes():
    """All of ``tests/js/*.test.js`` in one run, so that CI (pytest) sees every pure half of the screens."""
    files = sorted(str(p) for p in (REPO / "tests/js").glob("*.test.js"))
    assert files
    done = subprocess.run([NODE, "--test", *files], capture_output=True, text=True, cwd=REPO)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]


# --------------------------------------------------------------------------- the page
@pytest.fixture(scope="module")
def probe(built, tmp_path_factory):
    out, _ = built
    tmp = tmp_path_factory.mktemp("chrome")
    (out / "probe.js").write_text(PROBE.read_text())
    page = (out / "index.html").read_text().replace('<script src="assets/vendor/maplibre-gl.js">', '<script src="probe.js"></script>\n<script src="assets/vendor/maplibre-gl.js">', 1)
    (out / "probe.html").write_text(page)
    cache: dict[str, dict] = {}

    def run(fragment: str) -> dict:
        if fragment not in cache:
            cmd = [CHROME, "--headless=new", "--use-mock-keychain", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp / 'chrome'}", "--window-size=1320,1000",
                   "--virtual-time-budget=20000", "--dump-dom", f"file://{out}/probe.html#{fragment}&map=0"]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            m = re.search(r'data-probe="([^"]*)"', r.stdout)
            assert m, (fragment, r.stdout[-800:])
            cache[fragment] = json.loads(html.unescape(m[1]))
            cache[fragment]["_dom"] = r.stdout
        return cache[fragment]

    return run


def _clean(p: dict, fragment: str):
    assert p["ready"] and not p.get("timeout"), (fragment, p)
    assert p["errors"] == [], (fragment, p["errors"])  # nothing on the console, no script that failed to load
    assert p["net"] == [], (fragment, p["net"])  # nothing was asked of the network: every resource is a file
    assert 'data-errors="0"' in p["_dom"], fragment
    m = p["m"]
    assert m["svgs"] >= 1 and m["texts"] >= (0 if m["level"] == "2" else 6)
    assert m["minFont"] >= 11, (fragment, m["minFont"])  # no letter under 11 px in the drawing...
    assert m["minEffective"] >= 11, (fragment, m["minEffective"])  # ...and none under 11 px on the screen at 1320 px
    assert m["outside"] == [], (fragment, m["outside"][:5])  # no text cut by, or hanging out of, its box or the drawing
    assert m["overlaps"] == [], (fragment, m["overlaps"][:5])  # no two texts on top of each other
    assert m["scrollW"] <= m["innerW"] + 1, (fragment, m["scrollW"], m["innerW"])  # the page does not scroll sideways


@needs_chrome
@pytest.mark.parametrize("lang", ["en", "es"])
def test_level_1_has_the_six_rows_and_the_badges_of_the_document(probe, lang):
    frag = f"s=how&l={lang}"
    p = probe(frag)
    _clean(p, frag)
    d = DOC[lang]
    rows = p["m"]["rows"]
    assert [r["row"] for r in rows] == [r["id"] for r in d["rows"]] and len(rows) == 6
    for got, want in zip(rows, d["rows"], strict=True):
        assert got["name"].replace(" ", " ").startswith(want["name"]), got
        assert [x.replace("\xa0", " ") for x in got["badges"]] == [(b["subject"] + ": " if b.get("subject") else "").replace("\xa0", " ") + b["text"] for b in want["verdict"]["badges"]], (want["id"], got["badges"])  # subject first, then the verdict
        assert got["classes"] == [b["class"] for b in want["verdict"]["badges"]], (want["id"], got["classes"])  # the colour class of the document
    assert p["m"]["level"] == "1" and p["m"]["view"] == ""
    dom = p["_dom"]
    assert d["howto"]["fixed"] in html.unescape(dom)  # the fixed sentence of the guide
    assert re.search(r"<details class=\"hw-guide\" open", dom)  # the guide is open
    assert f'lang="{lang}"' in dom


@needs_chrome
@pytest.mark.parametrize("lang", ["en", "es"])
def test_level_2_shows_the_path_of_a_hazard(probe, lang):
    frag = f"s=how&v=ice&l={lang}"
    p = probe(frag)
    _clean(p, frag)
    d = DOC[lang]
    n_steps = sum(len(it["lanes"][0]["steps"]) + len(it["lanes"][1]["steps"]) if "lanes" in it else 1 for it in d["pipelines"]["ice"]["flow"])
    assert p["m"]["level"] == "2" and p["m"]["view"] == "ice"
    assert p["m"]["steps"] == n_steps
    assert p["m"]["cautions"] >= 1
    assert html.unescape(p["_dom"]).count(d["pipelines"]["ice"]["caution"]) == 1


@needs_chrome
@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("view", ["now/d", "wind/v5"])
def test_level_3_draws_one_model_and_its_table(probe, lang, view):
    frag = f"s=how&v={view}&l={lang}"
    p = probe(frag)
    _clean(p, frag)
    m = DOC[lang]["models"][view]
    assert p["m"]["level"] == "3" and p["m"]["view"] == view and p["m"]["l3"]
    assert p["m"]["tableRows"] == len(m["table"])
    text = html.unescape(p["_dom"])
    assert m["title"] in text and m["not_this"] in text


@needs_chrome
def test_a_wrong_route_falls_back_one_level(probe):
    p = probe("s=how&v=wind/nope&l=en")
    assert p["m"]["level"] == "2"
    p = probe("s=how&v=zzz&l=en")
    assert p["m"]["level"] == "1"


@needs_chrome
def test_the_routes_follow_clicks_and_the_back_button(probe):
    p = probe("s=how&l=en&nav=1")
    assert p["errors"] == [] and p["net"] == []
    start, row, model, drawn, back1, back2 = p["nav"]
    assert start[:2] == ["1", ""]
    assert row[:2] == ["2", "ice"] and "v=ice" in row[2]
    assert model[0] == "3" and model[1] == "ice/l2" and "v=ice%2Fl2" in model[2] and drawn is True
    assert back1[:2] == ["2", "ice"]
    assert back2[:2] == ["1", ""] and "&v=" not in back2[2]


@needs_chrome
@pytest.mark.parametrize("view", sorted(DOC["en"]["models"]))
def test_every_model_of_the_document_is_drawn_in_both_languages_without_cuts(probe, view):
    for lang in ("en", "es"):
        frag = f"s=how&v={view}&l={lang}"
        _clean(probe(frag), frag)
