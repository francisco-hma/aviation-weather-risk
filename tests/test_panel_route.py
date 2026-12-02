"""Phase 7 panel, task T11: the en-route map and the route between two airports (``web/js/{enroute,route}.js``).

The great circle exists twice: in JavaScript (``route.js``, which the browser runs) and here, written independently (the reference).
Five pairs, one of them to the Canaries, are compared two ways: live (node runs ``route.js`` and its answers are compared with the
Python ones) and through ``tests/js/route_reference.json`` (which ``node --test`` reads, so the JavaScript suite checks the same
numbers without Python).  To rewrite the fixture: ``python tests/test_panel_route.py``.

Also here: the label tables of the two screens equal ``awr.panel.labels``, and headless Chrome (from disk, no network) shows the
mandatory labels of plan 4.3 on both screens in both languages.  Tests that need node or Chrome are skipped where missing.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import pytest

from awr.panel import i18n, labels, site
from tests import panel_factory as pf
from tests.test_panel_site import NODE, _dump, _expected, _squash, needs_chrome, needs_node

REPO = Path(__file__).resolve().parents[1]
WEB = REPO / "awr" / "panel" / "web" / "js"
FIXTURE = REPO / "tests" / "js" / "route_reference.json"
EARTH_KM = 6371.0088
PAIRS = (("LEMD", "LEBL"), ("LEBL", "LEPA"), ("LEMD", "GCLP"), ("GCTS", "LEBB"), ("LEZL", "LEIB"))
FRACTIONS = (0.0, 0.25, 0.5, 0.75, 1.0)
STEP_KM = 25.0


# =========================================================================== the reference (independent of route.js)
def _unit(lat: float, lon: float) -> tuple[float, float, float]:
    p, lam = math.radians(lat), math.radians(lon)
    return math.cos(p) * math.cos(lam), math.cos(p) * math.sin(lam), math.sin(p)


def distance_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Angle between the two unit vectors (atan2 of cross and dot), times the mean radius: not the haversine of the JavaScript."""
    u, v = _unit(*a), _unit(*b)
    cross = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
    return EARTH_KM * math.atan2(math.sqrt(sum(c * c for c in cross)), sum(x * y for x, y in zip(u, v)))


def point_at(a: tuple[float, float], b: tuple[float, float], f: float) -> tuple[float, float]:
    """The point at fraction ``f`` of the great circle a->b: rotate ``u`` towards ``v`` by ``f`` of the angle between them."""
    u, v = _unit(*a), _unit(*b)
    delta = distance_km(a, b) / EARTH_KM
    if delta < 1e-12:
        return a
    # the unit vector perpendicular to u in the plane of u and v
    dot = sum(x * y for x, y in zip(u, v))
    w = [y - dot * x for x, y in zip(u, v)]
    n = math.sqrt(sum(c * c for c in w))
    w = [c / n for c in w]
    t = f * delta
    p = [math.cos(t) * x + math.sin(t) * y for x, y in zip(u, w)]
    return math.degrees(math.atan2(p[2], math.hypot(p[0], p[1]))), math.degrees(math.atan2(p[1], p[0]))


def bearing_deg(a: tuple[float, float], b: tuple[float, float]) -> float:
    p1, p2, dl = math.radians(a[0]), math.radians(b[0]), math.radians(b[1] - a[1])
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return math.degrees(math.atan2(y, x)) % 360.0


def reference() -> dict:
    coords = {k: (v["lat"], v["lon"]) for k, v in site.airports_static()["airports"].items()}
    out = []
    for o, d in PAIRS:
        a, b = coords[o], coords[d]
        km = distance_km(a, b)
        n = max(1, math.ceil(km / STEP_KM))
        out.append({"from": o, "to": d, "a": list(a), "b": list(b), "km": km, "bearing": bearing_deg(a, b), "n_points": n + 1,
                    "points": [list(point_at(a, b, f)) for f in FRACTIONS]})
    return {"earth_km": EARTH_KM, "step_km": STEP_KM, "fractions": list(FRACTIONS), "pairs": out}


def test_the_reference_is_a_great_circle():
    ref = reference()
    for p in ref["pairs"]:
        mid = p["points"][2]
        d1 = distance_km(tuple(p["a"]), tuple(mid))
        d2 = distance_km(tuple(mid), tuple(p["b"]))
        assert d1 == pytest.approx(p["km"] / 2, rel=1e-9) and d2 == pytest.approx(p["km"] / 2, rel=1e-9)
        assert tuple(p["points"][0]) == pytest.approx(tuple(p["a"]), abs=1e-9)
        assert tuple(p["points"][4]) == pytest.approx(tuple(p["b"]), abs=1e-9)
    madrid_canarias = next(p for p in ref["pairs"] if p["to"] == "GCLP")
    assert 1700 < madrid_canarias["km"] < 1800  # Madrid to Gran Canaria, a known order of magnitude
    assert madrid_canarias["points"][2][0] < 38  # the middle of the route is well south of Madrid


def test_the_fixture_of_the_javascript_tests_is_the_python_reference():
    assert FIXTURE.is_file(), "run: python tests/test_panel_route.py"
    got, want = json.loads(FIXTURE.read_text()), reference()
    assert got["fractions"] == want["fractions"] and [p["from"] + p["to"] for p in got["pairs"]] == [o + d for o, d in PAIRS]
    for g, w in zip(got["pairs"], want["pairs"]):
        assert g["km"] == pytest.approx(w["km"], abs=1e-9) and g["bearing"] == pytest.approx(w["bearing"], abs=1e-9)
        assert g["n_points"] == w["n_points"]
        assert [x for p in g["points"] for x in p] == pytest.approx([x for p in w["points"] for x in p], abs=1e-9)


# =========================================================================== JavaScript against Python, live
@needs_node
def test_route_js_gives_the_great_circles_python_gives_on_five_pairs_one_to_the_canaries():
    script = """
      require(process.argv[1] + '/core.js');
      require(process.argv[1] + '/enroute.js');
      const R = require(process.argv[1] + '/route.js');
      const pairs = JSON.parse(process.argv[2]), fr = JSON.parse(process.argv[3]);
      const out = pairs.map((p) => {
        const a = {lat: p.a[0], lon: p.a[1]}, b = {lat: p.b[0], lon: p.b[1]};
        const s = R.routeSamples(a, b, 25);
        return {km: R.haversineKm(a.lat, a.lon, b.lat, b.lon), bearing: R.bearingDeg(a.lat, a.lon, b.lat, b.lon), n_points: s.points.length,
                points: fr.map((f) => { const q = R.gcPoint(a.lat, a.lon, b.lat, b.lon, f); return [q.lat, q.lon]; }),
                first: [s.points[0].lat, s.points[0].lon], last: [s.points[s.points.length - 1].lat, s.points[s.points.length - 1].lon]};
      });
      console.log(JSON.stringify(out));
    """
    ref = reference()
    r = subprocess.run([NODE, "-e", script, str(WEB), json.dumps(ref["pairs"]), json.dumps(ref["fractions"])], capture_output=True, text=True, check=True)
    got = json.loads(r.stdout)
    assert len(got) == 5 and any(p["to"] == "GCLP" for p in ref["pairs"])
    for g, w in zip(got, ref["pairs"]):
        assert g["km"] == pytest.approx(w["km"], abs=1e-6), (w["from"], w["to"])
        assert g["bearing"] == pytest.approx(w["bearing"], abs=1e-6)
        assert g["n_points"] == w["n_points"]
        assert [x for p in g["points"] for x in p] == pytest.approx([x for p in w["points"] for x in p], abs=1e-7), (w["from"], w["to"])
        assert g["first"] == pytest.approx(w["a"], abs=1e-9) and g["last"] == pytest.approx(w["b"], abs=1e-7)


@needs_node
def test_node_tests_of_route_js_pass():
    r = subprocess.run([NODE, "--test", str(REPO / "tests" / "js" / "route.test.js")], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1000:]


# =========================================================================== the label tables
@needs_node
def test_the_label_tables_of_the_scripts_are_the_registry_of_awr_panel_labels():
    script = """
      require(process.argv[1] + '/core.js');
      const UP = require(process.argv[1] + '/enroute.js');
      const out = {};
      for (const screen of ['enroute', 'route']) for (const risk of UP.RISKS) out[screen + '|' + risk] = UP.labelIds(screen, risk);
      console.log(JSON.stringify(out));
    """
    got = json.loads(subprocess.run([NODE, "-e", script, str(WEB)], capture_output=True, text=True, check=True).stdout)
    for screen in ("enroute", "route"):
        for risk in ("icing", "turbulence", "contrails"):
            want = [i for i in labels.required(screen, risk) if i != "footer"]  # the footer belongs to the page
            assert sorted(got[f"{screen}|{risk}"]) == sorted(want), (screen, risk)


def test_the_texts_the_screens_define_themselves_exist_in_both_languages():
    text = (WEB / "enroute.js").read_text()
    en = text[text.index("    en: {"):text.index("    es: {")]
    es = text[text.index("    es: {"):text.index("  const fillText")]
    import re
    keys = lambda block: set(re.findall(r"'((?:enroute|route|up|ph)\.[a-z0-9_]+)':", block))  # noqa: E731
    assert keys(en) == keys(es) and len(keys(en)) >= 30
    t9 = set(json.loads(i18n.bundle("en")))
    assert not keys(en) & t9, f"T9 defines {sorted(keys(en) & t9)} now: remove them from OWN_TEXT"


# =========================================================================== the pages (headless Chrome, from disk, no network)
@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("panel_route")
    day = pf.make_day(root / "inputs")
    out = root / "site"
    site.write_site(out, pf.site_files(day))
    return out


@pytest.fixture(scope="module")
def pages(built, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("chrome_route")
    cache: dict[str, tuple[str, str]] = {}

    def get(fragment: str):
        if fragment not in cache:
            cache[fragment] = _dump(built, fragment, tmp)
        return cache[fragment]

    return get


@needs_chrome
@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("risk", ["icing", "turbulence", "contrails"])
def test_the_enroute_screen_carries_its_mandatory_labels(pages, lang, risk):
    _, text = pages(f"s=enroute&l={lang}&lay={risk}&h=30")
    keys = set(labels.required_keys("enroute")) | set(labels.required_keys("enroute", risk))
    for key in sorted(keys):
        assert _expected(key, lang) in text, f"{lang} {risk}: {key}"


@needs_chrome
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_route_screen_carries_its_mandatory_labels_for_the_three_risks(pages, lang):
    _, text = pages(f"s=route&l={lang}&from=LEMD&to=GCLP&h=30")
    keys = set(labels.required_keys("route"))
    for risk in ("icing", "turbulence", "contrails"):
        keys |= set(labels.required_keys("route", risk))
    for key in sorted(keys):
        assert _expected(key, lang) in text, f"{lang}: {key}"


@needs_chrome
def test_the_route_screen_has_the_strip_of_four_phases_one_section_and_its_table_twin(pages):
    dom, text = pages("s=route&from=LEBL&to=GCLP&h=30")
    for phase in ("takeoff", "climb", "cruise", "arrival"):
        assert f'data-phase="{phase}"' in dom
    assert dom.count('class="rt-section"') == 1 and dom.count('class="rt-canvas"') == 1  # one section for the risk chosen, not three panels
    assert "<details class=\"table-view\"" in dom
    assert "LEBL" in text and "GCLP" in text
    assert _expected("label.great_circle", "en") in text  # the label is on the page, inside the folded notes
    assert 'class="up-notes"' in dom and dom.count('class="up-notes"') == 1


@needs_chrome
def test_the_notes_are_one_folded_block_per_screen_and_the_wind_says_when_there_is_none(pages):
    for fragment in ("s=enroute&h=24", "s=route&h=24"):
        dom, _ = pages(fragment)
        assert dom.count('class="up-notes"') == 1 and "<details" in dom
    _, text = pages("s=enroute&lay=icing&fl=100&h=24")
    assert _squash("No upper wind below FL240") in text  # nothing is made up below FL240
    _, text = pages("s=enroute&lay=turbulence&fl=300&h=24")
    assert _squash("No upper wind below FL240") not in text


@needs_chrome
@pytest.mark.parametrize("lang", ["en", "es"])
@pytest.mark.parametrize("screen,fragment", [("enroute", "s=enroute&h=30&l={l}&lay={r}"), ("route", "s=route&from=LEMD&to=GCLP&h=30&l={l}&lay={r}")])
def test_icing_and_turbulence_wear_the_visible_experimental_badge_and_contrails_do_not(pages, screen, fragment, lang):
    """Item 4 of 2 Dec 2026: «Experimental over Spain — verified only with US pilot reports», outside any fold, on the layer controls, the legend and (route) the section."""
    for risk in ("icing", "turbulence", "contrails"):
        dom, text = pages(fragment.format(l=lang, r=risk))
        shown = dom.count('class="exp-badge"')
        if risk == "contrails":
            assert shown == 0 and (screen == "route" or 'class="exp-badge' not in dom), (screen, lang)  # (the route strip names icing and turbulence whatever the layer: small badges there)
            continue
        want = 3 if screen == "route" else 2  # controls + legend (+ the section of the route screen); the route strip adds its own small badges
        assert shown >= want, (screen, risk, lang, shown)
        assert f'data-risk="{risk}"' in dom
        assert _expected("label.experimental_spain", lang) in text


@needs_chrome
def test_the_enroute_screen_says_when_there_is_no_field_for_the_hour(pages):
    _, text = pages("s=enroute&lay=contrails&h=60")
    assert _squash("No field for this hour") in text  # contrails are drawn around +24 h and +36 h only: nothing is drawn, never extrapolated


if __name__ == "__main__":  # rewrite the fixture of tests/js/route.test.js
    FIXTURE.write_text(json.dumps(reference(), indent=1) + "\n")
    print("wrote", FIXTURE, file=sys.stderr)
