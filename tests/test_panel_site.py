"""Phase 7 panel, task T10: the site generator and the first screens (summary and airport detail).

The synthetic day of ``tests.panel_factory`` is written as a site; the tests check what is written (files, schemas, bytes, vendored library,
nothing private), the pure half of the JavaScript (``node --test``) and the pages themselves: headless Chrome opens
``index.html`` from disk and dumps the DOM, so the mandatory labels of plan 4.3 are looked for on the screen, in both languages.
The tests that need node or Chrome are skipped where they are not installed.  No network: every page is opened with ``map=0``.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest

from awr.panel import i18n, labels, palette, schema, site
from tests import panel_factory as pf

REPO = Path(__file__).resolve().parents[1]
WEB = REPO / "awr" / "panel" / "web"
NODE = shutil.which("node")
CHROME = next((p for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", shutil.which("google-chrome") or "",
                           shutil.which("chromium") or "") if p and Path(p).exists()), None)
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
needs_chrome = pytest.mark.skipif(CHROME is None, reason="Chrome is not installed")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """One synthetic day written as a site: ``(site dir, files given, manifest)``."""
    root = tmp_path_factory.mktemp("panel")
    day = pf.make_day(root / "inputs")
    files = pf.site_files(day)
    out = root / "site"
    manifest = site.write_site(out, files)
    return out, files, manifest


# =========================================================================== what is written
def test_the_site_has_its_pages_scripts_vendor_and_data(built):
    out, files, manifest = built
    for rel in ("index.html", "assets/app.css", "assets/js/core.js", "assets/js/summary.js", "assets/js/airport.js",
                "assets/vendor/maplibre-gl.js", "assets/vendor/maplibre-gl.css", "assets/vendor/LICENSES.md", "assets/vendor/SHA256SUMS"):
        assert (out / rel).is_file(), rel
    for key in files:
        assert (out / "data" / f"{key}.js").is_file(), key
    for key in ("static/i18n", "static/airports", "static/runways", "static/palette", "static/coast", "days/index"):
        assert (out / "data" / f"{key}.js").is_file(), key
    assert set(manifest) == {str(p.relative_to(out)) for p in out.rglob("*") if p.is_file()}
    html = (out / "index.html").read_text()
    assert html.index("assets/js/airfield.js") < html.index("assets/js/airport.js")  # the sheet uses what airfield.js adds
    assert html.index("assets/js/core.js") < html.index("assets/js/summary.js")  # core first: the screens register on it
    assert "{{" not in html


def test_the_live_build_never_carries_the_static_flag_and_has_a_favicon(built):
    html = (built[0] / "index.html").read_text()
    assert "data-static" not in html  # only scripts/export_pages_demo.py writes it
    assert 'rel="icon"' in html and "data:image/svg+xml" in html  # no /favicon.ico request
    assert "data-static" not in site.index_html()


def test_the_responsive_layouts_are_part_of_the_css(built):
    css = (built[0] / "assets" / "app.css").read_text()
    assert "@media (max-width: 760px)" in css and "@media (max-width: 1100px)" in css
    assert css.rindex("@media (max-width: 760px)") > css.index(".summary .sum-below")  # last: the phone layout wins over the desktop one


def test_the_summary_sentence_does_not_call_icing_and_turbulence_calibrated_probabilities():
    for lang, experimental in (("en", "experimental"), ("es", "experimentales")):
        text = site.UI_EXTRA[lang]["summary.calibrated"]
        assert experimental in text and re.search(r"icing|engelamiento", text.lower()) and "turbulen" in text.lower()
    assert site.UI_EXTRA["en"]["summary.calibrated"].startswith("Crosswind and fog percentages")
    assert site.UI_EXTRA["es"]["summary.calibrated"].startswith("Los porcentajes de viento cruzado y niebla")


def test_every_data_file_is_valid_javascript_that_follows_its_schema(built):
    out, files, _ = built
    for key in files:
        k, obj = schema.validate_js((out / "data" / f"{key}.js").read_text())
        assert k == key and obj == json.loads(schema.dumps(files[key]))
    idx = schema.from_js((out / "data/days/index.js").read_text())[1]
    assert idx["days"] == ["20261215"] and idx["latest"] == "20261215" and idx["obs"] == {"LEBL": ["2026-12"]}


def test_two_builds_of_the_same_day_give_the_same_bytes(built, tmp_path):
    out, files, manifest = built
    again = site.write_site(tmp_path / "again", files)
    assert again == manifest
    for rel in manifest:
        assert (tmp_path / "again" / rel).read_bytes() == (out / rel).read_bytes(), rel


def test_a_file_that_does_not_follow_its_schema_is_never_written(built, tmp_path):
    _, files, _ = built
    bad = json.loads(json.dumps(files))
    bad["days/20261215/surface"]["airports"]["LEBL"]["wind"]["p"]["A0"][0] = 7.0  # a probability above 1
    with pytest.raises(schema.PanelSchemaError):
        site.write_site(tmp_path / "bad", bad)
    assert not (tmp_path / "bad").exists()
    with pytest.raises(schema.PanelSchemaError):  # a key with no schema
        site.write_site(tmp_path / "bad2", {"days/20261215/other": {"schema": 1}})


def test_the_vendored_library_is_the_one_of_t1_and_is_never_edited(built, tmp_path, monkeypatch):
    out, _, _ = built
    sums = (WEB.parent / "vendor" / "SHA256SUMS").read_text()
    assert "a9c9e2aa36d4d5b63b131f27c1272f1a28883eeecc0eddd1e0dbfae4033bc7c9  maplibre-gl.js" in sums  # T1: 5.24.1 UMD
    assert "ab1e70d59ec40465bae7e7030da2f3ccf28133fd502e62bd598eefbadfd7a732  maplibre-gl.css" in sums
    assert "v5.24.1" in (out / "assets/vendor/maplibre-gl.js").read_text(errors="ignore")[:400]
    fake = tmp_path / "vendor"
    shutil.copytree(WEB.parent / "vendor", fake)
    (fake / "maplibre-gl.js").write_bytes(b"// edited")
    monkeypatch.setattr(site, "VENDOR_DIR", fake)
    with pytest.raises(site.SiteError, match="must not be edited"):
        site.check_vendor()


def test_nothing_private_is_in_the_site(built):
    out, _, manifest = built
    for rel in manifest:
        if rel.startswith("assets/vendor/") or rel.endswith("LICENSES.md"):
            continue
        text = (out / rel).read_text(errors="ignore")
        assert "/Users/" not in text and "/home/" not in text, rel
        assert not re.search(r"(token|secret|api[_-]?key)\s*[:=]", text, re.I), rel


def test_the_size_budgets_of_the_plan_hold(built):
    out, _, manifest = built
    own = sum((out / r).stat().st_size for r in manifest if r in ("index.html", "assets/app.css") or (r.startswith("assets/js/")))
    vendor = sum((out / r).stat().st_size for r in manifest if r.startswith("assets/vendor/maplibre"))
    initial = sum((out / r).stat().st_size for r in manifest if not r.endswith(("upper.js", "verification.js")))
    assert own <= 640_000, own  # plan 7.1: index + css + own scripts (0.6 MB until 2026-12-28, 0.64 with the Flight and Does-it-work screens)
    assert vendor <= 1_500_000, vendor
    assert initial <= 3_500_000, initial


def test_fonts_and_gsap_are_vendored_with_their_licences_and_the_css_has_its_tokens_and_reduced_motion(built):
    out, _, manifest = built
    vend = WEB.parent / "vendor"
    for name in ("Geist-Variable.woff2", "GeistMono-Variable.woff2", "gsap.min.js"):
        assert f"assets/vendor/{name}" in manifest
        assert re.search(rf"^[0-9a-f]{{64}}  {re.escape(name)}$", (vend / "SHA256SUMS").read_text(), re.M)
    assert "SIL OPEN FONT LICENSE" in (vend / "OFL-Geist.txt").read_text().upper()
    assert "@license" in (out / "assets/vendor/gsap.min.js").read_text()[:400]  # GSAP's notices are not removed
    lic = (vend / "LICENSES.md").read_text()
    assert "gsap.com/standard-license" in lic and "2026-12-02" in lic and "orthophoto" in lic.lower() and "CC BY 4.0 scne.es" in lic
    css = (out / "assets/app.css").read_text()
    for token in ("--ease-out", "--radius-lg", "--sp-4", "--fs-num", "--font-mono"):
        assert token in css
    assert "@keyframes halo-pulse" in css and re.search(r"prefers-reduced-motion: reduce\) \{ \.mk2\.pulse \.halo::after \{ animation: none", css)  # the slow pulse of the red halos
    assert "prefers-reduced-motion: reduce" in css and "url(\"vendor/Geist-Variable.woff2\")" in css
    assert 'src="assets/js/motion.js"' in (out / "index.html").read_text() and 'src="assets/vendor/gsap.min.js"' in (out / "index.html").read_text()


def test_the_css_carries_the_seal_styles_of_the_palette(built):
    css = (built[0] / "assets/app.css").read_text()
    assert css.startswith("/* generated from awr/panel/palette.py")
    for sem in palette.SEMAPHORE:
        for seal in palette.SEAL_STYLES:
            assert f".tile.sem-{sem}.seal-{seal.replace('_', '-')} " in css
    rule = lambda sem, seal: re.search(rf"\.tile\.sem-{sem}\.seal-{seal} \{{([^}}]*)\}}", css).group(1)  # noqa: E731
    green = palette.SEMAPHORE["green"]["fill"]
    # P7: «no demostrado» keeps the full colour with a thin dashed border; «n/r» is a little dimmed
    assert f"background: {green}" in rule("green", "not-demonstrated") and "dashed" in rule("green", "not-demonstrated")
    assert f"background: {green}" not in rule("green", "nr") and "solid" in rule("green", "nr")
    assert f"background: {green}" in rule("green", "demonstrated") and "dashed" not in rule("green", "demonstrated")


# =========================================================================== the texts
def _js_keys() -> set[str]:
    keys = set()
    for f in (WEB / "js").glob("*.js"):
        text = f.read_text()
        keys |= set(re.findall(r"\bt\('([a-z0-9_]+(?:\.[a-z0-9_]+)+)'", text))
        keys |= set(re.findall(r"AWR\.(?:t|has)\('([a-z0-9_]+(?:\.[a-z0-9_]+)+)'", text))
        keys |= set(re.findall(r"'([a-z0-9_]+\.[a-z0-9_.]+)'\)", text) if f.name == "core.js" else [])
    # keys built from a prefix and a value
    for pre, vals in (("tab", ("summary", "airport", "enroute", "route", "history", "scoreboard", "verification")),
                      ("risk", ("wind", "fog", "icing", "turbulence", "contrails")), ("arm", ("A0", "B", "C")),
                      ("legend.class", ("green", "amber", "red", "none")), ("app.lang", ("en", "es")),
                      ("seal", ("demonstrated", "not_demonstrated", "nr", "worse", "sensitivity", "no_evidence")),
                      ("seal.variant", ("demonstrated_closed", "demonstrated_prospective", "confirmed", "not_demonstrated", "nr", "worse", "sensitivity")),
                      ("seal.field2", ("demonstrated", "not_applicable")),
                      ("summary.status", ("verified", "procedure", "worse", "pending", "none", "verified.long", "procedure.long", "worse.long", "pending.long", "none.long")),
                      ("summary.model", ("improved", "phase2", "clim"))):
        keys |= {f"{pre}.{v}" for v in vals}
    keys |= {f"label.{i}" for i in labels.all_required_ids()}
    return keys


def test_the_screens_use_only_keys_that_exist_in_both_languages():
    bundle = site.i18n_bundle()
    assert bundle["en"].keys() == bundle["es"].keys()
    used = {k for k in _js_keys() if not k.endswith(".")}
    # ``seal.variant.*`` keys are looked up with ``has`` and have a fallback: only the ones T9 defines are required to exist
    missing = sorted(k for k in used if k not in bundle["en"] and not k.startswith("seal.variant."))
    assert not missing, missing
    assert not [k for k in site.UI_EXTRA["en"] if k not in site.UI_EXTRA["es"]]


def test_the_provisional_keys_do_not_shadow_the_dictionaries_of_t9():
    t9 = {lang: json.loads(i18n.bundle(lang)) for lang in site.LANGS}
    bundle = site.i18n_bundle()
    for lang in site.LANGS:
        for k, v in t9[lang].items():
            assert bundle[lang][k] == v
    shadowed = [k for k in site.UI_EXTRA["en"] if k in t9["en"]]
    assert not shadowed, f"T9 now defines {shadowed}: remove them from UI_EXTRA"


# =========================================================================== the pure half of the scripts
@needs_node
def test_every_script_is_valid_javascript():
    for f in sorted((WEB / "js").glob("*.js")):
        r = subprocess.run([NODE, "--check", str(f)], capture_output=True, text=True)
        assert r.returncode == 0, f"{f.name}: {r.stderr}"


@needs_node
def test_node_tests_of_core_js_pass():
    r = subprocess.run([NODE, "--test", str(REPO / "tests" / "js" / "core.test.js")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1000:]


@needs_node
def test_core_js_decodes_the_grids_python_encodes_and_shares_the_palette_thresholds(built):
    out, files, _ = built
    upper = files["days/20261215/upper"]
    n = upper["domain"]
    script = """
      const AWR = require(process.argv[1]);
      const up = JSON.parse(process.argv[2]);
      const nlat = up.domain.nlat, nlon = up.domain.nlon;
      const layer = up.layers[0], wind = up.winds[0];
      const f = (a) => Array.from(a).map((v) => (Number.isNaN(v) ? null : v));
      console.log(JSON.stringify({pct: f(AWR.decodePct(layer.grid, nlat, nlon)), u: f(AWR.decodeSigned(wind.u, nlat, nlon)), th: AWR.THRESHOLDS}));
    """
    r = subprocess.run([NODE, "-e", script, str(WEB / "js" / "core.js"), json.dumps(upper)], capture_output=True, text=True, check=True)
    got = json.loads(r.stdout)
    want_pct = schema.decode_pct(upper["layers"][0]["grid"], n["nlat"], n["nlon"]).ravel()
    want_u = schema.decode_signed(upper["winds"][0]["u"], n["nlat"], n["nlon"]).ravel()
    assert [None if x != x else round(x, 6) for x in want_pct] == [None if x is None else round(x, 6) for x in got["pct"]]
    assert [None if x != x else x for x in want_u] == got["u"]
    assert got["th"] == {"greenBelow": palette.GREEN_BELOW, "redFrom": palette.RED_FROM,
                         "zoneGreenBelow": palette.ZONE_GREEN_BELOW, "zoneRedFrom": palette.ZONE_RED_FROM}
    pal = schema.from_js((out / "data/static/palette.js").read_text())[1]
    assert pal["thresholds"]["green_below"] == palette.GREEN_BELOW


# =========================================================================== the pages (headless Chrome, from disk, no network)
class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        self._skip += tag in ("script", "style")

    def handle_endtag(self, tag):
        self._skip -= tag in ("script", "style")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def _squash(text: str) -> str:
    return re.sub(r"[\s ]+", "", text)


def _dump(out: Path, fragment: str, tmp_path: Path) -> tuple[str, str]:
    """``(DOM, visible text)`` of ``index.html#fragment`` after the scripts ran."""
    cmd = [CHROME, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp_path / 'chrome'}",
           "--virtual-time-budget=20000", "--dump-dom", f"file://{out}/index.html#{fragment}&map=0"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    dom = r.stdout
    assert 'data-ready="1"' in dom, (fragment, dom[-600:])
    assert 'data-errors="0"' in dom, (fragment, re.findall(r'data-errors="\d+"', dom))
    p = _Text()
    p.feed(dom)
    return dom, _squash(" ".join(p.parts))


def _expected(key: str, lang: str) -> str:
    text = i18n.load(lang)[key]
    values = {n: {"green": "10", "red": "40"}[n] for n in i18n.placeholders(text)}
    return _squash(text.format(**values) if values else text)


@pytest.fixture(scope="module")
def pages(built, tmp_path_factory):
    out = built[0]
    tmp = tmp_path_factory.mktemp("chrome")
    cache: dict[str, tuple[str, str]] = {}

    def get(fragment: str):
        if fragment not in cache:
            cache[fragment] = _dump(out, fragment, tmp)
        return cache[fragment]

    return get


@needs_chrome
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_summary_carries_every_mandatory_label_in_both_languages(pages, lang):
    dom, text = pages(f"s=summary&l={lang}")
    keys = set(labels.required_keys("summary"))
    for risk in labels.SCREEN_RISKS["summary"]:
        keys |= set(labels.required_keys("summary", risk))
    assert {"label.footer", "label.map_attribution", "label.presentation_thresholds", "label.twelve_of_14"} <= keys
    for key in sorted(keys):
        assert _expected(key, lang) in text, f"{lang}: {key}"
    assert 'lang="' + lang + '"' in dom


@needs_chrome
@pytest.mark.parametrize("lang,saved,notice", [("en", "Saved example · 9 December 2026", "Static copy of the pass of 9 December 2026"),
                                               ("es", "Ejemplo guardado · 9 de diciembre de 2026", "Copia estática de la pasada del 9 de diciembre de 2026")])
def test_the_static_flag_gives_a_saved_example_in_one_language(built, tmp_path, lang, saved, notice):
    out = tmp_path / "static"
    shutil.copytree(built[0], out)
    idx = out / "index.html"
    idx.write_text(idx.read_text().replace("<html", '<html data-static="2026-12-09"', 1))
    dom, text = _dump(out, f"s=summary&l={lang}", tmp_path)
    assert _squash(saved) in text and _squash(notice) in text
    assert 'class="stale"' not in dom and "Expired" not in text and "Caducad" not in text
    assert 'href="../index.html"' in dom
    model_note = _squash(i18n.load(lang)["app.static.model"])
    assert model_note in text  # the saved example says it opens on the new model, once where the models are listed
    other = "Copia estática" if lang == "en" else "Static copy"
    assert other not in text  # the bar speaks the active language only
    live, live_text = _dump(built[0], f"s=summary&l={lang}", tmp_path)
    assert "saved-chip" not in live and "snapshot-notice" not in live and _squash(saved) not in live_text and model_note not in live_text


@needs_chrome
@pytest.mark.parametrize("fragment,min_badges", [("s=summary&l={l}", 1), ("s=verification&l={l}", 2)])
@pytest.mark.parametrize("lang", ["en", "es"])
def test_summary_and_verification_show_the_visible_experimental_badge(pages, fragment, min_badges, lang):
    """Icing and turbulence: «Experimental over Spain — verified only with US pilot reports» outside the folded notes (map legend; aloft rows and reliability blocks)."""
    dom, _ = pages(fragment.format(l=lang))
    assert dom.count('class="exp-badge"') + dom.count('class="exp-badge sm"') >= min_badges
    assert 'data-risk="contrails"' not in "".join(re.findall(r'<span class="exp-badge[^>]*>', dom))


@needs_chrome
@pytest.mark.parametrize("lang,risk,icao", [("en", "wind", "GCLP"), ("es", "wind", "GCLP"), ("en", "wind", "LEBL"), ("en", "fog", "LEMD"),
                                            ("es", "fog", "LEMD"), ("en", "fog", "LEMG"), ("en", "fog", "LEZL")])
def test_the_airport_detail_carries_its_mandatory_labels(pages, lang, risk, icao):
    _, text = pages(f"s=airport&ap={icao}&r={risk}&l={lang}")
    model = "a0" if risk == "wind" else None  # GCLP and LEBL wind: the arm the sealed rule serves (A0) is on screen by default (2026-12-10)
    keys = set(labels.required_keys("airport")) | set(labels.required_keys("airport", risk, icao, model))
    if model:
        assert "label.wind_a0" in keys
    for key in sorted(keys):
        assert _expected(key, lang) in text, f"{lang} {risk} {icao}: {key}"
    assert _squash(i18n.load(lang)["airport.sketch"]) in text
    if not (risk == "fog" and icao in ("LEMD", "LEMG")):  # (these two have no fog in the synthetic day)
        assert _squash(site.i18n_bundle()[lang][f"airport.event.{risk}"]) in text  # the event in plain words


@needs_chrome
def test_the_summary_cells_carry_only_the_number_and_the_status_is_its_own_column(pages):
    dom, text = pages("s=summary")
    rows = dict(re.findall(r'<tr data-icao="(\w{4})">(.*?)</tr>', dom, re.S))
    assert list(rows) == list(schema.AIRPORTS)
    assert "vs-pend" in rows["LEPA"]  # not demonstrated yet: pending the 2027 window
    assert rows["LEMD"].count("nodata") == 4 and "vs-none" in rows["LEMD"]  # not sealed in the manifest: a dash, never filled
    for icao, row in rows.items():
        cells = re.findall(r'<button type="button" class="tile sem-\w+[^"]*"[^>]*>(.*?)</button>', row, re.S)
        for c in cells:  # a cell is a shape, the number and the %: no seal text, no times-climatology
            assert re.sub(r"<svg.*?</svg>|<[^>]+>", "", c, flags=re.S).strip().rstrip("%").strip().isdigit(), (icao, c)
    for shape in ("shape-circle", "shape-triangle"):
        assert shape in dom  # the colour never travels alone
    en = site.i18n_bundle()["en"]
    for key in ("summary.head.wind", "summary.head.fog", "summary.calibrated"):
        assert _squash(en[key]) in text
    assert "summary.head" not in text  # no key shows through


@needs_chrome
def test_the_probability_shown_never_depends_on_a_comparison(pages):
    default, _ = pages("s=summary")
    assert 'id="compare-select"' not in default  # there is no "compare with" any more: comparing models is for Verification and Scoreboard
    probs = lambda dom: re.findall(r'<b class="t-p">([^<]*)</b>', dom)  # noqa: E731
    for old in ("m=A0", "m=C", "m=new"):  # links of an earlier version are ignored without breaking
        dom, _ = pages(f"s=summary&{old}")
        assert probs(dom) == probs(default), old
    assert "×" not in re.sub(r"<[^>]+>", "", re.search(r'<table class="grid main".*?</table>', default, re.S).group(0))  # no ratio in the cells


@needs_chrome
def test_the_airport_page_follows_the_url_state(pages):
    dom, text = pages("s=airport&ap=GCXO&h=60&m=A0")  # m=A0 is ignored: the model shown is the default one
    en = site.i18n_bundle()["en"]
    assert 'id="ap-select"' in dom and "GCXO" in dom
    assert en["slider.value"].format(h=60, time="Thu 17 Dec 12:00") in re.sub(r"\s+", " ", " ".join(re.findall(r">([^<]+)<", dom)))
    assert 'id="compare-select"' not in dom
    assert en["arm.shown"].format(arm=en["summary.model.a0"]) in re.sub(r"<[^>]+>", "", dom)  # the arm of the sealed rule (GCXO wind: A0)
    assert "ln-b cand" not in dom  # no dashed curve of a compared model
    assert "×" not in re.sub(r"<[^>]+>", "", dom.split('class="readout"')[1].split("</div></div>")[0])  # no ratio in the big cell


@needs_chrome
def test_the_airport_map_carries_the_attribution_the_ign_asks_for(pages):
    dom, text = pages("s=airport&ap=LEMD")
    assert 'href="https://www.scne.es/"' in dom and "CC BY 4.0 scne.es" in dom
    assert _squash(site.i18n_bundle()["en"]["map.pnoa_attribution"]) in text


# =========================================================================== with the real served.json and seals.json
REAL = REPO / "results" / "phase7" / "panel"


@pytest.fixture(scope="module")
def real_pages(tmp_path_factory):
    """A synthetic forecast over the real ``served.json`` and ``seals.json`` of ``results/phase7/panel``."""
    if not (REAL / "seals.json").is_file() or not (REAL / "served.json").is_file():
        pytest.skip("the real panel cells are not in results/phase7/panel")
    root = tmp_path_factory.mktemp("real")
    day = pf.make_day(root / "inputs", sealed=schema.AIRPORTS)
    files = pf.site_files(day)
    seals = json.loads((REAL / "seals.json").read_text())
    served = json.loads((REAL / "served.json").read_text())
    surf = files[f"days/{day.pass_date}/surface"]["airports"]
    for c in served["cells"]:
        blk = surf.get(c["zone"], {}).get(c["risk"])
        if blk:
            blk["served_arm"] = c["served"]["arm"]
    for icao, a in surf.items():  # the defaults these checks were written for (see ``built``): the served arm; climatology at E-3's two cells
        for risk in ("wind", "fog"):
            if a.get(risk):
                a[risk]["default_arm"] = "C" if risk == "wind" and icao in ("GCLP", "GCXO") else a[risk]["served_arm"]
    files["static/seals"] = seals
    out = root / "site"
    site.write_site(out, files, served=served)
    tmp = root / "chrome"
    cache: dict[str, tuple[str, str]] = {}

    def get(fragment: str):
        if fragment not in cache:
            cache[fragment] = _dump(out, fragment, tmp)
        return cache[fragment]

    return get


@needs_chrome
def test_the_status_column_comes_from_the_real_seals_and_the_model_line_names_the_model_of_each_cell(real_pages):
    dom, _ = real_pages("s=summary")
    rows = dict(re.findall(r'<tr data-icao="(\w{4})">(.*?)</tr>', dom, re.S))
    seals = {c["cell"]: c["label_key"] for c in json.loads((REAL / "seals.json").read_text())["cells"]}
    status = {"demonstrated": "vs-ok", "procedure_verified": "vs-proc", "worse": "vs-worse", "nr": "vs-pend", "not_demonstrated": "vs-pend", "no_evidence": "vs-pend"}
    for icao in ("LEMD", "LEMG"):  # the procedure of phase 2: «procedimiento verificado», not «pending»
        assert seals[f"{icao}|wind"] == "procedure_verified" and "vs-proc" in rows[icao]
    for icao in ("LEPA", "LEZL", "LEBB"):
        assert seals[f"{icao}|wind"] == "demonstrated" and "vs-ok" in rows[icao]
    assert status[seals["LEAL|wind"]] in rows["LEAL"]
    line = re.search(r'<div class="modelline">(.*?)</div>', dom, re.S).group(1)
    en = site.i18n_bundle()["en"]
    groups = {m[0]: m[1] for m in re.findall(r"<b>([^<]+?): </b>(.*?)</li>", line, re.S)}
    assert groups[en["summary.model.phase2"]] == "LEMD, LEMG (Crosswind)"  # only these two cells use the model of phase 2
    assert "LEMD" not in groups[en["summary.model.a0"]].split("(Crosswind)")[0]
    assert "LEBL" in groups[en["summary.model.a0"]] and "LEPA" in groups[en["summary.model.improved"]]
    assert "GCLP, GCXO (Crosswind)" in groups[en["summary.model.clim"]]


@needs_chrome
def test_the_seal_panel_speaks_plain_language_first(real_pages):
    en = site.i18n_bundle()["en"]
    _, text = real_pages("s=airport&ap=LEMD")
    assert _squash(en["seal.headline.procedure"]) in text
    _, text = real_pages("s=airport&ap=LEBL")
    assert _squash(en["seal.headline.pending"]) in text
    _, text = real_pages("s=airport&ap=LEPA")
    assert _squash(en["seal.headline.verified"]) in text


@needs_chrome
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_hours_of_highest_risk_are_utc_clock_hours_never_zero_to_zero(pages, lang):
    dom, text = pages(f"s=airport&ap=LEBL&h=30&l={lang}")
    plain = re.sub(r"\s+", " ", " ".join(re.findall(r">([^<]+)<", dom)))
    assert not re.search(r"\b(\d\d):00 (to|a) \1:00", plain)  # the old reading of a lead as a clock time
    assert re.search(r"(Highest-risk hours: \d\d-\d\d UTC|Highest-risk hour: around \d\d UTC|Horas de mayor riesgo: \d\d-\d\d UTC|Hora de mayor riesgo: hacia las \d\d UTC)", plain), plain[:600]


@needs_chrome
def test_the_chart_has_the_usual_frequency_and_the_previous_model_only_as_references(pages):
    dom, _ = pages("s=airport&ap=LEBL&h=30")
    en = site.i18n_bundle()["en"]
    assert dom.count(f'class="reftag">{en["airport.ref"]}<') == 1  # the usual frequency is the only reference line
    assert "lg-toggle" not in dom and "ln-a0 cand" not in dom  # no compared model curve on the panel
    assert "ln-a0 shown" in dom  # the line of the model shown is the one of the sealed rule (A0 at LEBL), solid


@needs_chrome
def test_the_verification_compares_the_models_in_plain_words_with_where_each_figure_comes_from(pages):
    dom, text = pages("s=verification&l=en")
    en = site.i18n_bundle()["en"]
    assert 'class="grid cmp-table"' in dom and _squash(en["cmp.brier"]) in text
    assert _squash(en["cmp.final"]) in text  # always: the definitive verification is the 2027 window
    plain = re.sub(r"\s+", " ", " ".join(re.findall(r">([^<]+)<", dom)))
    assert en["cmp.no_dev"] in plain or "In the 2025-26 test" in plain or "In development" in plain  # the best measure there is, or none


@needs_chrome
def test_the_verification_has_the_third_column_against_the_raw_ensemble_and_the_aloft_section(pages):
    dom, _ = pages("s=verification&l=es")
    es = site.i18n_bundle()["es"]
    plain = re.sub(r"\s+", " ", " ".join(re.findall(r">([^<]+)<", dom)))
    assert es["cmp.vs_raw"] in plain and es["cmp.alt_title"] in plain
    assert "menos de error que el conjunto en bruto" in plain and es["cmp.raw_src.descriptive_post_test"] in plain
    assert 'data-risk="aloft"' in dom and 'data-zone=' not in dom.split('cmp-alt', 1)[1].split('</section>')[0]  # the table in words, folded; no split by zone
    assert 'class="grid cmp-matrix"' in dom and dom.count('class="mx-bar"') >= 20  # the matrix: a bar per figure
    assert es["cmp.where_pirep"] in plain and es["cmp.where_iagos"] in plain and es["cmp.where_sondes"] in plain  # where aloft was measured
    assert 'class="cmp-stats"' in dom and 'class="cmp-big"' in dom  # the headline figures
    assert 1 <= plain.count(es["cmp.final"]) <= 2  # the 2027 window is said in the header of each section, not in every cell
    assert "<details" in dom and es["cmp.read"] in plain
    assert re.search(r"ordena mejor: AUC 0,\d\d frente a 0,\d\d del conjunto en bruto", plain), plain[:300]
    assert 'data-errors="0"' in dom


@needs_chrome
def test_the_verification_shows_only_the_final_model_two_columns_and_no_cell_shows_climatology_any_more(real_pages):
    dom, _ = real_pages("s=verification&l=es")
    es = site.i18n_bundle()["es"]
    plain = re.sub(r"\s+", " ", " ".join(re.findall(r">([^<]+)<", dom)))
    assert es["cmp.vs_clim"] in plain and es["cmp.vs_raw"] in plain and es["cmp.vs_prev"] not in plain  # no column against the previous model
    gclp = re.search(r'<tr data-icao="GCLP">(.*?)</tr>', dom.split('data-risk="fog"', 1)[1], re.S).group(1)
    assert es["cmp.noeval_fog"].format(n=0) in gclp  # no fog nights in the test: the cell is not evaluable
    assert es["cmp.shows_clim_nofog"] not in gclp and 'class="mx-chip clim"' not in dom  # since 2026-12-10 the panel opens on the served model there, not on climatology
    assert "\u2212198" not in gclp and "mx-bar" not in gclp.split("</th>", 1)[1].split("</td>", 1)[0]  # no -198 % and no bar
    gcts = re.search(r'<tr data-icao="GCTS">(.*?)</tr>', dom.split('data-risk="fog"', 1)[1], re.S).group(1)
    assert es["cmp.noeval_fog_one"] in gcts  # one night
    assert es["cmp.shows_clim_nofog"] not in re.search(r'<tr data-icao="LEMD">(.*?)</tr>', dom.split('data-risk="fog"', 1)[1], re.S).group(1)
    assert es["verif.docs_line"] in plain and 'class="vnotes' in dom and es["verif.notes"] in plain
    for gone in ('data-block=', "vtoc", "v-e3", "vhistory"):  # the protocol, the contrasts and the history are in the repository
        assert gone not in dom, gone


@needs_chrome
@pytest.mark.parametrize("fragment", ["s=summary&l=en", "s=summary&l=es&h=30", "s=airport&ap=LEBL&l=es&h=12", "s=airport&ap=LEMD&r=fog&l=en&h=40"])
def test_no_visible_zero_percent_it_says_less_than_one(real_pages, fragment):
    dom, _ = real_pages(fragment)
    body = re.sub(r"<svg\b.*?</svg>", "", dom, flags=re.S)  # the axes of the charts have a 0 % tick: it is a scale, not a probability
    body = re.sub(r"<(script|style)\b.*?</\1>", "", body, flags=re.S)
    for cell in re.findall(r'<b class="t-p">([^<]*)</b>', body):
        assert cell.strip() not in ("0", "0,0", "0.0"), (fragment, cell)  # a tile never says 0
    visible = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))
    assert not re.search(r"(?<![\d.,<])0\s?%", visible), (fragment, re.findall(r".{20}(?<![\d.,<])0\s?%.{10}", visible)[:3])


@needs_chrome
def test_the_film_buttons_and_the_renamed_tab(pages):
    dom, text = pages("s=summary&l=es")
    es = site.i18n_bundle()["es"]
    assert 'class="play-btn"' in dom and es["slider.play"] in dom and 'class="speed-btn' in dom
    assert _squash("Rendimiento del modelo") in text and ">Verificación<" not in dom


@pytest.fixture(scope="module")
def agreement_pages(tmp_path_factory):
    """The synthetic day with ``members.by_model`` at LEBL wind: IFS at 60 % and GEFS at 10 % (they disagree by more than 25 points)."""
    root = tmp_path_factory.mktemp("agree")
    day = pf.make_day(root / "inputs")
    files = pf.site_files(day)
    mem = files[f"days/{day.pass_date}/surface"]["airports"]["LEBL"]["wind"]["members"]
    n = len(mem["n"])
    mem["by_model"] = {k: {"frac": [f] * n, "n": [c] * n, "day_frac": [f] * 3, "day_n": [c] * 3} for k, f, c in (("ifs", 0.6, 51), ("gefs", 0.1, 31))}
    out = root / "site"
    site.write_site(out, files)
    tmp = root / "chrome"

    def get(fragment: str):
        return _dump(out, fragment, tmp)

    return get


@needs_chrome
def test_the_airport_shows_the_agreement_of_the_two_ensembles_as_spread_not_as_an_interval(agreement_pages):
    dom, text = agreement_pages("s=airport&ap=LEBL&r=wind&l=en&h=12")
    en = site.i18n_bundle()["en"]
    assert _squash("ECMWF 60 % · NOAA 10 %") in text
    assert _squash(en["members.by_model.note"]) in text and "confidence interval" in en["members.by_model.note"]  # labelled: ensemble spread, not a confidence interval
    assert _squash(en["members.by_model.disagree"]) in text  # 50 points apart: a small mark
    dom2, text2 = agreement_pages("s=airport&ap=LEMD&r=wind&l=en&h=12")
    assert _squash("ECMWF 60") not in text2 and _squash(en["members.by_model.note"]) not in text2  # a file without the fields: no line is made up


@needs_chrome
def test_model_performance_has_reliability_diagrams_and_skill_by_lead_window_from_the_perf_file(real_pages):
    dom, text = real_pages("s=verification&l=es")
    es = site.i18n_bundle()["es"]
    assert dom.count('class="rel-chart"') >= 4 and 'class="rel-bar"' in dom and 'class="rel-diag"' in dom  # a diagram per risk with the perfect diagonal and the counts
    assert _squash(es["perf.all"]) in text  # the selector: all airports by default
    assert _squash(es["perf.win_col"]) in text and dom.count('class="win-g"') >= 20  # skill by lead window in the matrix
    assert _squash(es["cmp.final"]) in text  # definitive verification: 2027
    gclp = re.search(r'<tr data-icao="GCLP">(.*?)</tr>', dom.split('data-risk="fog"', 1)[1], re.S).group(1)
    lemd = re.search(r'<tr data-icao="LEMD">(.*?)</tr>', dom.split('data-risk="fog"', 1)[1], re.S).group(1)
    assert es["cmp.none"] not in lemd and "mx-fill gain hollow" in lemd and es["cmp.chip_desc"] in lemd  # LEMD fog: the descriptive figure, hollow, not «sin medida»
    assert "win-g" not in gclp and es["cmp.noeval_short"] in gclp.rsplit("<td", 1)[1]  # no event in the test: no bars by window
