"""Phase 7 panel, task T11: the terrain of the Route section (``awr.panel.terrain``, ``web/js/route.js``).

The terrain is ETOPO 2022 (60 arc-seconds, NOAA NCEI, public domain) downloaded once by ``scripts/phase7_panel_terrain.py fetch`` into
``$AWR_DATA_DIR/static/etopo/``; the tests that need that download are skipped where it is not there.  What is checked: the sampling against
known points (the Teide, LEMD, the sea), the airport elevations, that JavaScript samples the grid as Python does, and that the typical profile
does not cut the terrain on a set of routes (take-off, landing and the Iberian System, the Atlas and the Canaries).
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from awr.panel import site
from awr.panel import terrain as T

REPO = Path(__file__).resolve().parents[1]
WEB = REPO / "awr" / "panel" / "web" / "js"
NODE = shutil.which("node")
needs_etopo = pytest.mark.skipif(T.load_etopo() is None, reason="ETOPO subset not downloaded (scripts/phase7_panel_terrain.py fetch)")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
LEMD = (40.4719, -3.5626)
TEIDE = (28.2723, -16.6423)
GCXO = 633.0  # AIP AD 2-GCXO: the highest threshold or touchdown-zone elevation of the runway table


@pytest.fixture(scope="module")
def etopo():
    return T.load_etopo()


@pytest.fixture(scope="module")
def grid(etopo):
    return T.panel_grid(etopo)


@needs_etopo
def test_the_download_is_the_panel_domain_with_its_source_recorded(etopo):
    src = etopo["source"]
    assert src["licence"].startswith("public domain") and src["doi"] == "10.25921/fd45-gt74"
    assert len(src["npz_sha256"]) == 64 and src["npz_sha256"] == T.sha256_file(T.ETOPO_DIR / T.NPZ_NAME)
    assert etopo["z"].shape == (1141, 1561) and etopo["lat"][0] < 26.01 and etopo["lat"][-1] > 45.0 and etopo["lon"][0] < -19.99 and etopo["lon"][-1] > 6.0
    assert (T.ETOPO_DIR / T.NPZ_NAME).stat().st_size < 5_000_000  # a few MB


@needs_etopo
def test_known_points_the_teide_madrid_and_the_sea(etopo, grid):
    # ETOPO 60 arc-second is a smoothed model: its cell over the Teide is 3 374 m (the summit is 3 718 m); the highest-cell grid keeps it
    assert 3200 <= T.etopo_at(etopo, *TEIDE) <= 3450
    i0, j0 = int((45 - 28.35) / 0.05), int((-16.7 + 20) / 0.05)
    box = grid["z"][i0:i0 + 4, j0:j0 + 4]
    assert 3300 <= box.max() <= 3450
    assert 540 <= T.etopo_at(etopo, *LEMD) <= 680  # Barajas is at 610 m
    assert 560 <= T.sample_m(grid, *LEMD) <= 720  # the highest cell of its box is a little higher
    assert T.sample_m(grid, 36.0, -12.0) == 0.0 and T.sample_m(grid, 38.0, -19.0) == 0.0  # the sea is 0, not its depth
    assert T.sample_m(grid, 10.0, 0.0) == 0.0  # outside the domain
    assert grid["z"].min() == 0 and grid["z"].max() == int(np.maximum(etopo["z"], 0).max())


@needs_etopo
def test_the_site_grid_is_never_lower_than_the_source_it_comes_from(etopo, grid):
    d = grid["domain"]
    assert (d["nlat"], d["nlon"]) == (381, 521) and d["step"] == 0.05
    rng = np.random.default_rng(3)
    for lat, lon in zip(rng.uniform(26.1, 44.9, 200), rng.uniform(-19.9, 5.9, 200)):
        node_i, node_j = round((45 - lat) / 0.05), round((lon + 20) / 0.05)
        node_lat, node_lon = 45 - 0.05 * node_i, -20 + 0.05 * node_j
        assert grid["z"][node_i, node_j] >= max(0.0, T.etopo_at(etopo, node_lat, node_lon)) - 1.5  # the maximum of 9 cells, one of them is this one


@needs_etopo
def test_the_aerodrome_elevations_come_from_the_aip_table_and_from_etopo_only_for_lemd_and_lemg(etopo):
    airports = site.airports_static()["airports"]
    assert airports["GCXO"]["elev_m"] == GCXO and airports["GCXO"]["elev_src"] == "AIP"
    assert airports["LEBL"]["elev_src"] == "AIP" and 2 <= airports["LEBL"]["elev_m"] <= 4
    assert airports["LEMD"]["elev_src"] == "ETOPO" and 540 <= airports["LEMD"]["elev_m"] <= 680
    assert airports["LEMG"]["elev_src"] == "ETOPO" and 0 <= airports["LEMG"]["elev_m"] <= 60


@needs_etopo
def test_the_site_file_round_trips_the_grid(grid):
    f = T.terrain_static()
    z = np.frombuffer(__import__("base64").b64decode(f["z"]), "<i2").reshape(f["domain"]["nlat"], f["domain"]["nlon"])
    assert (z == grid["z"]).all()
    assert f["source"]["licence"].startswith("public domain") and f["source"]["sha256"]
    assert len(f["z"]) < 800_000  # about half a MB: loaded only by the Route screen


@needs_etopo
@needs_node
def test_javascript_samples_the_terrain_as_python_does_and_the_profile_never_cuts_it(tmp_path):
    (tmp_path / "terrain.json").write_text(json.dumps(T.terrain_static()))
    (tmp_path / "airports.json").write_text(json.dumps(site.airports_static()))
    rng = np.random.default_rng(5)
    pts = [(float(a), float(b)) for a, b in zip(rng.uniform(26.0, 45.0, 40), rng.uniform(-20.0, 6.0, 40))] + [TEIDE, LEMD, (36.0, -12.0)]
    pairs = [("LEMD", "GCLP"), ("LEBL", "LEMD"), ("LEMD", "LEBL"), ("GCXO", "LEPA"), ("LEMD", "LEBB"), ("LEBL", "GCTS"), ("LEZL", "LEIB"),
             ("GCLP", "GCXO"), ("LEMG", "LEBL"), ("LEAL", "LEMD"), ("GCTS", "GCXO"), ("LEMG", "GCLP")]
    script = """
      const fs = require('fs'); const dir = process.argv[1], J = process.argv[2] + '/';
      const AWR = require(J + 'core.js'); require(J + 'wind.js'); require(J + 'enroute.js'); const R = require(J + 'route.js');
      const t = R.decodeTerrain(JSON.parse(fs.readFileSync(dir + '/terrain.json')));
      const A = JSON.parse(fs.readFileSync(dir + '/airports.json')).airports;
      const pts = JSON.parse(process.argv[3]), pairs = JSON.parse(process.argv[4]);
      const sampled = pts.map(([la, lo]) => R.elevationAt(t, la, lo));
      const clear = pairs.map(([o, d]) => [350, 290, 390].map((cr) => {
        const a = A[o], b = A[d], e0 = a.elev_m * R.M_TO_FL, e1 = b.elev_m * R.M_TO_FL;
        const tp = R.terrainProfile(t, a, b, a.elev_m, b.elev_m), tot = R.haversineKm(a.lat, a.lon, b.lat, b.lon);
        const over = R.profileOverTerrain(tp, tot, cr, e0, e1);
        let worst = Infinity; for (let i = 0; i < tp.km.length; i++) worst = Math.min(worst, over[i] / R.M_TO_FL - tp.m[i]);
        return { worst, start: over[0] / R.M_TO_FL - a.elev_m, end: over[over.length - 1] / R.M_TO_FL - b.elev_m, tp0: tp.m[0] - a.elev_m, tp1: tp.m[tp.m.length - 1] - b.elev_m };
      }));
      console.log(JSON.stringify({ sampled, clear }));
    """
    r = subprocess.run([NODE, "-e", script, str(tmp_path), str(WEB), json.dumps(pts), json.dumps(pairs)], capture_output=True, text=True, check=True)
    got = json.loads(r.stdout)
    g = T.panel_grid(T.load_etopo())
    for (lat, lon), js in zip(pts, got["sampled"]):
        assert js == pytest.approx(T.sample_m(g, lat, lon), abs=0.01), (lat, lon)
    for (o, d), per_cruise in zip(pairs, got["clear"]):
        for c in per_cruise:
            assert c["worst"] >= -0.5, (o, d, c)  # the profile never cuts the terrain
            assert abs(c["start"]) < 0.5 and abs(c["end"]) < 0.5, (o, d, c)  # it starts and ends on the aerodrome
            assert abs(c["tp0"]) < 5e-3 and abs(c["tp1"]) < 5e-3  # the terrain is pinned to the aerodrome elevation at both ends


def test_without_the_etopo_subset_the_site_still_writes_a_terrain_file_that_the_page_ignores(tmp_path):
    # CI has no ETOPO download: the page must not ask for a missing script (a failed load is an error of the page)
    assert T.terrain_static(tmp_path / "no-etopo") is None
    src = (REPO / "awr" / "panel" / "site.py").read_text()
    assert '"available": False' in src
    js = (WEB / "route.js").read_text()
    assert "file.available === false" in js
