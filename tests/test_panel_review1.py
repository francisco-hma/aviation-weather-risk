"""Phase 7 panel: the findings of the independent review (pass 1, 2026-12-02) that still held, each with the test that reproduced it.

The pages are opened from disk in headless Chrome with the synthetic day (a copy of ``index.html`` with a probe script that runs after
the boot and writes what it found on ``<body data-probe>``); the pure half of the scripts is in ``tests/js/review1.test.js``.
No network: every page is opened with ``map=0``.
"""
from __future__ import annotations

import copy
import html as htmllib
import json
import re
import subprocess

import pytest

from awr.panel import schema, site
from awr.panel import surface as sf
from tests import panel_factory as pf
from tests.test_panel_site import CHROME, WEB, needs_chrome

PRELUDE = """
const R = {};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function ready() { while (document.body.getAttribute('data-ready') !== '1') await sleep(20); }
const tipOf = (el) => { el.dispatchEvent(new Event('focus')); return document.getElementById('tip').innerHTML; };
function done() { R.errors = AWR.errors.slice(); document.body.setAttribute('data-probe', JSON.stringify(R)); }
"""


def _probe(out, fragment: str, script: str, tmp) -> dict:
    page = (out / "index.html").read_text().replace(
        "</body>", f"<script>{PRELUDE}(async () => {{ await ready(); try {{ {script} }} catch (e) {{ R.crash = String(e && e.stack || e); }} done(); }})();</script></body>")
    (out / "probe.html").write_text(page)
    cmd = [CHROME, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tmp / 'chrome'}", "--virtual-time-budget=30000",
           "--dump-dom", f"file://{out}/probe.html#{fragment}&map=0"]
    dom = subprocess.run(cmd, capture_output=True, text=True, timeout=120).stdout
    m = re.search(r'data-probe="([^"]*)"', dom)
    assert m, dom[-800:]
    res = json.loads(htmllib.unescape(m.group(1)))
    assert "crash" not in res, res["crash"]
    return res


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """The synthetic day with what the real generator has and the factory does not: every end of LEBL in the block of members (the event
    looks at 24L and 24R only) and the contrails of the zone strip in hPa."""
    root = tmp_path_factory.mktemp("review1")
    day = pf.make_day(root / "inputs")
    files = pf.site_files(day)
    d = day.pass_date
    lebl = files[f"days/{d}/surface"]["airports"]["LEBL"]["wind"]["members"]
    any_end = next(iter(lebl["ends"].values()))
    for end in ("02", "20", "06L", "06R"):
        lebl["ends"][end] = copy.deepcopy(any_end)
    for zone, level in (("iberia_baleares", 300), ("canarias", 250)):
        for row in files[f"days/{d}/upper"]["zones"][zone]["contrails"]:
            row["worst_level"] = level
    out = root / "site"
    site.write_site(out, files)
    return out


@pytest.fixture(scope="module")
def tmp(tmp_path_factory):
    return tmp_path_factory.mktemp("chrome")


# =========================================================================== 1. only the ends of the event
@needs_chrome
def test_only_the_ends_the_event_looks_at_are_highlighted_or_tabulated(built, tmp):
    runways = schema.from_js((built / "data/static/runways.js").read_text())[1]["airports"]["LEBL"]
    assert runways["event_ends"] == ["24L", "24R"]
    res = _probe(built, "s=airport&ap=LEBL&r=wind&h=24", """
        R.rows = [...document.querySelectorAll('table.ends tbody th')].map((x) => x.textContent);
        R.evRunways = document.querySelectorAll('.sketch line.rwy.ev').length;
        R.runways = document.querySelectorAll('.sketch line.rwy').length;
        R.evLabels = [...document.querySelectorAll('.sketch text.rwlabel.ev')].map((x) => x.textContent);
        R.thr = document.querySelectorAll('.sketch circle.thr-ev').length;
    """, tmp)
    assert len(res["rows"]) == 2 and all(("24L" in r or "24R" in r) for r in res["rows"])
    assert res["runways"] == 3 and res["evRunways"] == 2  # 06L/24R and 06R/24L; not 02/20, which the block has numbers for but the event does not look at
    assert sorted(res["evLabels"]) == ["24L", "24R"] and res["thr"] == 2 and res["errors"] == []


# =========================================================================== 2. the head wind is a projection, and says so
@needs_chrome
def test_the_head_wind_chip_says_it_is_a_projection_and_the_tail_wind_a_median_of_the_members(built, tmp):
    res = _probe(built, "s=airport&ap=LEBL&r=wind&h=24", """
        window.maplibregl = { Marker: class { constructor(o) { this.el = o.element; } setLngLat() { return this; } addTo() { document.body.appendChild(this.el); return this; } remove() { this.el.remove(); } } };
        const q = (m) => ({ med: [m], p10: [m - 1], p90: [m + 1] });
        const cv = { block: { members: { dir_deg: [155.1], speed_kt: q(10), gust_kt: q(16.2), day_peak: [],
          ends: { '21R': { xw: q(3), tw: q(0) }, '03L': { xw: q(3), tw: q(4) } } } } };
        const ends = [{ d: '21R', brg: 201.43, lat: 27.9, lon: -15.3, ux: 0, uy: -1 }, { d: '03L', brg: 21.43, lat: 27.9, lon: -15.3, ux: 0, uy: 1 }];
        const arrows = AWR.airfield.endArrows(null, ends);
        arrows.set(cv, 0, 0, 63);
        R.titles = [...document.querySelectorAll('.af-end')].map((x) => x.title);
    """, tmp)
    head, tail = res["titles"]
    assert "21R" in head and "projection of the median direction and gust" in head and "not a median of the members" in head
    assert "03L" in tail and "tailwind 4 kt" in tail and "projection" not in tail and "median of the members" in tail
    es = site.i18n_bundle()["es"]
    assert "proyección de la mediana de dirección y racha" in es["airfield.tip_hw"] and "↑ cara (proyección" in es["airfield.comp_note"]
    assert res["errors"] == []


# =========================================================================== 3, 4, 5. the tooltips of the summary
@needs_chrome
@pytest.mark.parametrize("lang,above,below", [("en", "1.5", "0.67"), ("es", "1,5", "0,67")])
def test_the_summary_tooltips_open_with_the_thresholds_filled_in_and_the_levels_in_their_unit(built, tmp, lang, above, below):
    res = _probe(built, f"s=summary&l={lang}", """
        R.cell = tipOf(document.querySelector('button.tile[data-key="LEBL|wind|0"]'));
        while (!AWR.upper()) await sleep(50);
        await sleep(300);
        R.strip = [...document.querySelectorAll('.strip .tile.small')].map((el) => tipOf(el));
    """, tmp)
    assert res["errors"] == [] and "LEBL" in res["cell"]  # a ReferenceError (dayIdx) left the tooltip empty
    assert "{above}" not in res["cell"] and "{below}" not in res["cell"]
    assert f"{above}×" in res["cell"] and f"{below}×" in res["cell"]
    text = " ".join(res["strip"])
    assert "250 hPa" in text and "300 hPa" in text and "FL250" not in text and "FL300" not in text  # contrails: pressure, not flight level
    assert "FL100" in text  # icing and turbulence stay flight levels


def test_the_thresholds_the_page_shows_are_those_of_the_surface_file():
    src = (WEB / "js" / "summary.js").read_text()
    m = re.search(r"CLIM_ABOVE = ([\d.]+), CLIM_BELOW = ([\d.]+)", src)
    assert (float(m[1]), float(m[2])) == (sf.CLIM_ABOVE, sf.CLIM_BELOW)


# =========================================================================== 6. the daily lines belong to the day of the hour shown
@needs_chrome
def test_at_72_h_the_sheet_does_not_mix_the_hour_with_the_window_of_another_day(built, tmp):
    lines = """R.lines = [...document.querySelectorAll('.readout .ro-text p.xl')].map((x) => x.textContent); R.tags = document.querySelectorAll('.readout .xtag').length;"""
    at60 = _probe(built, "s=airport&ap=LEBL&r=wind&h=60", lines, tmp)
    at72 = _probe(built, "s=airport&ap=LEBL&r=wind&h=72", lines, tmp)
    assert at60["tags"] == 1 and any("Highest-risk" in x for x in at60["lines"])  # day 2: its window and its expected peak
    assert at72["tags"] == 0 and not any("Highest-risk" in x for x in at72["lines"])  # +72 h is day 3, which has no daily lines
    assert at72["errors"] == []


# =========================================================================== 10 and 11. the fragment of the URL
@needs_chrome
def test_a_date_the_site_does_not_have_or_no_date_goes_to_the_latest_day_with_the_screen_open(built, tmp):
    res = _probe(built, "s=route&to=GCLP", """
        while (!AWR.upper()) await sleep(50);
        const idx = AWR.data['days/index'], latest = idx.latest, old = '20261214';
        for (const k of ['meta', 'surface', 'upper']) AWR.data[`days/${old}/${k}`] = JSON.parse(JSON.stringify(AWR.data[`days/${latest}/${k}`]));
        idx.days.unshift(old);
        R.latest = latest;
        location.hash = '#s=summary&d=' + old; await sleep(100);
        R.old = AWR.state.day;
        location.hash = '#s=summary&d=20990101'; await sleep(100);   // a date the site does not have
        R.missing = AWR.state.day; R.fragment = location.hash;
        location.hash = '#s=summary&d=' + old; await sleep(100);
        location.hash = '#s=summary'; await sleep(100);              // d deleted
        R.deleted = AWR.state.day;
        location.hash = '#s=route&to=GCLP&d=20990101'; await sleep(100);
        R.kept = location.hash;
    """, tmp)
    assert res["old"] == "20261214" and res["missing"] == res["latest"] and res["deleted"] == res["latest"]
    assert f"d={res['latest']}" in res["fragment"]  # the fragment says the day that is really shown
    assert "to=GCLP" in res["kept"] and f"d={res['latest']}" in res["kept"]  # the keys of a screen survive the correction
    assert res["errors"] == []  # no promise left unhandled


@needs_chrome
def test_the_route_and_the_layer_of_the_fragment_are_applied_with_the_screen_open(built, tmp):
    route = _probe(built, "s=route&from=LEMD&to=LEBL", """
        location.hash = '#s=route&from=LEMD&to=GCLP'; await sleep(150);
        R.to = AWR.up.ex.to; R.select = (document.querySelector('#route-to') || {}).value;
        location.hash = '#s=route&from=LEBL&to=GCLP'; await sleep(150);
        R.from = AWR.up.ex.from;
        location.hash = '#s=route'; await sleep(150);                 // keys removed: back to their defaults
        R.defaults = [AWR.up.ex.from, AWR.up.ex.to];
    """, tmp)
    assert route["to"] == "GCLP" and route["select"] == "GCLP" and route["from"] == "LEBL" and route["defaults"] == ["LEMD", "LEBL"]
    assert route["errors"] == []
    layer = _probe(built, "s=enroute&lay=icing", """
        location.hash = '#s=enroute&lay=contrails&fl=250'; await sleep(150);
        R.lay = AWR.up.ex.lay; R.fl = AWR.up.ex.fl;
        R.on = [...document.querySelectorAll('.up-head .seg.on')].map((x) => x.textContent);
        location.hash = '#s=enroute'; await sleep(150);
        R.back = AWR.up.ex.lay;
    """, tmp)
    assert layer["lay"] == "contrails" and layer["fl"] == 250 and "250 hPa" in layer["on"] and layer["back"] == "icing"
    assert layer["errors"] == []


@needs_chrome
def test_an_old_model_link_changes_no_arm(built, tmp):
    plain = _probe(built, "s=airport&ap=LEBL&r=wind", "R.arms = ['LEBL', 'GCLP'].map((a) => AWR.cellView(a, 'wind').arm);", tmp)
    for old in ("m=A0", "m=C", "f=LEBL%7Cwind,GCLP%7Cwind", "m=C&f=LEBL%7Cwind"):
        res = _probe(built, f"s=airport&ap=LEBL&r=wind&{old}", "R.arms = ['LEBL', 'GCLP'].map((a) => AWR.cellView(a, 'wind').arm);", tmp)
        assert res["arms"] == plain["arms"], old


# =========================================================================== 7. the probe says the lead of the layer it reads
@needs_chrome
def test_the_probe_of_the_en_route_map_names_the_lead_of_the_layer_not_the_one_of_the_slider(built, tmp):
    res = _probe(built, "s=enroute&lay=contrails&fl=250&h=27", """
        while (!AWR.upper()) await sleep(50);
        const vm = AWR.up.viewModel();
        R.layer = vm.field && vm.field.lead; R.leads = vm.field && vm.field.leads;
        R.text = AWR.up.probeText(vm, { lat: 36, lng: -6 });
    """, tmp)
    assert res["leads"] == [24, 24]  # contrails at 250 hPa have the leads 24 and 36: the layer of +24 h is used at +27 h
    assert "+24 h" in res["text"] and "+27 h" not in res["text"] and res["errors"] == []
