"""The web of the 0-6 h data (T14): the pure half of ``nowcast.js`` (node) and the page opened from disk (headless Chrome).

The emissions are synthetic ones of the live pipeline with every time moved next to the clock of the browser.  No network:
``map=0``.  The tests that need node or Chrome are skipped where they are not installed.
"""
import json
import re
import subprocess

import pandas as pd
import pytest
import test_nowcast_panel as np_
from test_panel_site import CHROME, NODE, REPO, _squash, _Text, needs_chrome, needs_node

from awr.nowcast import panel_data
from awr.nowcast.tramo import utc
from awr.panel import i18n, site
from awr.panel import schema as sch
from tests import panel_factory as pf

ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
# 1x1 transparent PNG
PIXEL = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                      "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


@needs_node
def test_the_pure_half_of_the_screen():
    done = subprocess.run([NODE, "--test", str(REPO / "tests/js/nowcast.test.js")], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]


def test_the_labels_of_plan_8_5_and_protocol_14_2_are_in_both_languages():
    en, es = i18n.load("en"), i18n.load("es")
    assert en["tab.nowcast"] == "Next 6 h" and es["tab.nowcast"] == "Próximas 6 h"
    for key, text in {
        "line": "Nowcast · updated {time} UTC",
        "daily": "daily model B expressed per hour (declared mapping, verified only as the +1..+6 h reference)",
        "research": "Research project; not an operational service. Satellite: EUMETSAT",
        "test": "closed test for the nowcast; labels not blind (seen in phase 7)",
        "pending": "no evidence yet: test pending",
        "view_only": "view only, not the model input",
        "no_satellite": "satellite unavailable: model without satellite",
        "l2": "cloud mask and cloud-top height only; no infrared night-fog channel",
        "persistence": "the nowcast does not beat persistence here",
    }.items():
        assert en[f"nowcast.label.{key}"] == text
        assert es[f"nowcast.label.{key}"] != text
    # the keys the screen builds from a value
    for key in (*(f"nowcast.zone.{z}" for z in sch.ZONES), *(f"seal.{v}" for v in sch.SEAL_VS_P)):
        assert key in en and key in es, key


# --------------------------------------------------------------------------- the page
def moved(obj, delta):
    """``obj`` with every time moved by ``delta`` (still a valid file of the schema)."""
    text = ISO.sub(lambda m: f"{utc(m[0]) + delta:%Y-%m-%dT%H:%M:%SZ}", json.dumps(obj))
    return json.loads(text)


@pytest.fixture(scope="module")
def emission(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("emission")
    repo = np_.emit(tmp, np_.T0)
    panel_data.publish(repo, tmp / "panel", now=np_.NOW, daily=np_.daily_runs(), maps=np_.maps(),
                       images=[panel_data.Image("canarias", np_.T0 - pd.Timedelta(minutes=20), PIXEL, "eumetview")])
    return np_.latest(tmp / "panel"), tmp / "panel/site/data/nowcast/sat"


def latest_js(emission, age_minutes, edit=None):
    obj = emission[0]
    t0 = pd.Timestamp.now(tz="UTC").floor("min") - pd.Timedelta(minutes=age_minutes)
    obj = moved(obj, t0 - utc(obj["t0"]))
    if edit:
        edit(obj)
    sch.validate("nowcast", obj, "nowcast/latest")
    return obj, sch.to_js("nowcast/latest", obj)


@pytest.fixture(scope="module")
def web(tmp_path_factory):
    out = tmp_path_factory.mktemp("web") / "site"
    site.write_site(out, pf.site_files(pf.make_day(out.parent / "inputs")))
    return out


def put(web, emission, js):
    folder = web / "data/nowcast"
    (folder / "sat").mkdir(parents=True, exist_ok=True)
    for png in emission[1].glob("*.png"):
        (folder / "sat" / png.name).write_bytes(png.read_bytes())
    (folder / "latest.js").write_text(js)


def dump(web, fragment, profile):
    cmd = [CHROME, "--headless=new", "--disable-gpu", "--no-first-run", "--use-mock-keychain",
           f"--user-data-dir={profile}", "--virtual-time-budget=20000", "--dump-dom",
           f"file://{web}/index.html#{fragment}&map=0"]
    dom = subprocess.run(cmd, capture_output=True, text=True, timeout=90).stdout
    assert 'data-ready="1"' in dom and 'data-errors="0"' in dom, (fragment, dom[-1500:])
    parser = _Text()
    parser.feed(dom)
    return dom, _squash(" ".join(parser.parts))


@needs_chrome
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_tab_opens_from_disk_with_its_blocks_and_labels(web, emission, tmp_path, lang):
    obj, js = latest_js(emission, 20)
    put(web, emission, js)
    before = pd.Timestamp.now(tz="UTC")
    dom, text = dump(web, f"s=nowcast&ap=LEBL&l={lang}", tmp_path / "chrome")
    shown = re.search(r'class="nc-readout"[^>]*><p><b>[^<]*?(\d\d:\d\d) UTC', dom)[1]
    assert shown in {f"{t:%H}:00" for t in (before, pd.Timestamp.now(tz="UTC"))}  # it starts at the hour of the clock
    words = i18n.load(lang)
    for key in ("tab.nowcast", "nowcast.label.research", "nowcast.label.pending", "nowcast.label.daily",
                "nowcast.label.l2", "nowcast.label.view_only", "nowcast.sat_ok"):
        assert _squash(words[key]) in text, key
    assert _squash(words["nowcast.label.line"].format(time=obj["t0"][11:16])) in text
    for key in ("nowcast.label.test", "nowcast.label.persistence", "nowcast.label.no_satellite"):
        assert _squash(words[key]) not in text, key
    assert 'class="nc-open"' in dom  # the slider of the daily pass is hidden here
    assert "age-fresh" in dom and "age-amber" not in dom
    tables = re.findall(r'<table class="grid nc-table" data-risk="(\w+)">(.*?)</table>', dom, re.S)
    assert [risk for risk, _ in tables] == ["wind", "fog"]
    assert all(len(re.findall(r'<tr data-icao="', body)) == 12 for _, body in tables)
    assert _squash(obj["airports"]["LEBL"]["metar"][-1]["raw"]) in text
    assert obj["images"][0]["file"] in dom
    assert "nc-splice" in dom and 'id="nc-slider"' in dom


@needs_chrome
def test_a_5_hour_old_emission_is_red_dimmed_and_past(web, emission, tmp_path):
    put(web, emission, latest_js(emission, 300)[1])
    dom, text = dump(web, "s=nowcast&ap=LEBL", tmp_path / "chrome")
    assert "age-red" in dom and 'class="nc-part dim"' in dom
    assert "Dataage:30" in text and "past" in text


@needs_chrome
def test_after_the_opening_the_seals_and_a_missing_satellite_are_said(web, emission, tmp_path):
    def edit(obj):
        obj["evidence"], obj["satellite"] = "test_opened", "unavailable"
        for icao, airport in obj["airports"].items():
            airport["seal"] = {r: {"vs_p": "demonstrated", "vs_db": "nr"} for r in ("wind", "fog")}
            if icao == "LEZL":
                airport["seal"]["fog"] = None  # nothing is served there
            airport["satellite"]["missing"] = True
            if icao == "LEMD":
                airport["seal"]["fog"] = {"vs_p": "worse", "vs_db": "not_applicable"}
                airport["fog"] = [c and c | {"served": "P"} for c in airport["fog"]]

    put(web, emission, latest_js(emission, 60, edit)[1])
    dom, text = dump(web, "s=nowcast&ap=LEBL&r=fog", tmp_path / "chrome")
    words = i18n.load("en")
    for key in ("nowcast.label.test", "nowcast.label.persistence", "nowcast.label.no_satellite", "nowcast.sat_none"):
        assert _squash(words[key]) in text, key
    assert _squash(words["nowcast.label.pending"]) not in text
    assert "age-amber" in dom and "seal-demonstrated" in dom


@needs_chrome
def test_without_any_emission_the_tab_says_so_and_the_page_has_no_error(web, tmp_path):
    (web / "data/nowcast/latest.js").unlink(missing_ok=True)
    _, text = dump(web, "s=nowcast", tmp_path / "chrome")
    assert _squash(i18n.load("en")["nowcast.none"]) in text


@needs_chrome
@needs_node
def test_a_new_latest_js_reaches_a_page_opened_from_disk(web, emission, tmp_path):
    put(web, emission, latest_js(emission, 40)[1])
    second, js = latest_js(emission, 10)
    (tmp_path / "next.js").write_text(js)
    done = subprocess.run([NODE, str(REPO / "tests/js/nowcast_reload.mjs"), CHROME, str(tmp_path / "chrome"), str(web),
                           str(tmp_path / "next.js")], capture_output=True, text=True, timeout=90)
    assert done.returncode == 0, done.stderr[-2000:]
    got = json.loads(done.stdout)
    assert got["errors"] == "0" and got["before"] != got["after"]
    assert second["t0"][11:16] in got["after"]
