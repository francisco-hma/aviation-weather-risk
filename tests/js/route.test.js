// Phase 7 panel, task T11: tests of the pure half of web/js/enroute.js and web/js/route.js.  Run: node --test tests/js/route.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..', '..');
const JS = path.join(ROOT, 'awr', 'panel', 'web', 'js');
const AWR = require(path.join(JS, 'core.js'));
const W = require(path.join(JS, 'wind.js'));
const UP = require(path.join(JS, 'enroute.js'));
const R = require(path.join(JS, 'route.js'));
// written by tests/test_panel_route.py from an independent Python implementation of the great circle
const REF = JSON.parse(fs.readFileSync(path.join(__dirname, 'route_reference.json'), 'utf8'));

const close = (a, b, tol, msg) => assert.ok(Math.abs(a - b) <= tol, `${msg || ''} ${a} vs ${b}`);

// ---------------------------------------------------------------- the great circle, against Python (5 pairs, one to the Canaries)
test('the great circle equals the Python reference on five pairs, one of them to the Canaries', () => {
  assert.equal(REF.pairs.length, 5);
  assert.ok(REF.pairs.some((p) => p.to === 'GCLP' || p.from === 'GCLP'));
  for (const p of REF.pairs) {
    const a = { lat: p.a[0], lon: p.a[1] }, b = { lat: p.b[0], lon: p.b[1] };
    const id = p.from + '-' + p.to;
    close(R.haversineKm(a.lat, a.lon, b.lat, b.lon), p.km, 1e-6, id + ' km');
    close(R.bearingDeg(a.lat, a.lon, b.lat, b.lon), p.bearing, 1e-6, id + ' bearing');
    REF.fractions.forEach((f, k) => {
      const q = R.gcPoint(a.lat, a.lon, b.lat, b.lon, f);
      close(q.lat, p.points[k][0], 1e-7, id + ' lat ' + f);
      close(q.lon, p.points[k][1], 1e-7, id + ' lon ' + f);
    });
    assert.equal(R.routeSamples(a, b, 25).points.length, p.n_points, id);
  }
});

test('the route has both ends, equal steps of about 25 km and distances that add up', () => {
  const a = { lat: 40.4719, lon: -3.5626 }, b = { lat: 27.9319, lon: -15.3866 };
  const s = R.routeSamples(a, b, 25);
  assert.equal(s.points[0].km, 0);
  close(s.points[s.points.length - 1].km, s.km, 1e-9);
  assert.ok(s.step <= 25 && s.step > 24, String(s.step));
  assert.equal(s.points.length, Math.ceil(s.km / 25) + 1);
  close(s.points[0].lat, a.lat, 1e-9); close(s.points[0].lon, a.lon, 1e-9);
  const last = s.points[s.points.length - 1];
  close(last.lat, b.lat, 1e-7); close(last.lon, b.lon, 1e-7);
  for (let i = 1; i < s.points.length; i++) {
    close(R.haversineKm(s.points[i - 1].lat, s.points[i - 1].lon, s.points[i].lat, s.points[i].lon), s.step, 1e-6, 'step ' + i);
  }
  // an airport to itself is a point, not NaN
  const z = R.routeSamples(a, a, 25);
  assert.equal(z.points.length, 2);
  assert.ok(Number.isFinite(z.points[1].lat));
});

// ---------------------------------------------------------------- cells
test('the nearest cell: row 0 is the northern row; half a cell outside is still in, more is out', () => {
  assert.deepEqual(UP.cellIndex(DOMAIN, 41, -1), { i: 0, j: 0 });
  assert.deepEqual(UP.cellIndex(DOMAIN, 40, 0.5), { i: 2, j: 3 });
  assert.deepEqual(UP.cellIndex(DOMAIN, 40.8, -0.26), { i: 0, j: 1 }); // 0.2 from the row of 41.0, 0.26 from the column of -0.5
  assert.deepEqual(UP.cellIndex(DOMAIN, 40.74, -0.26), { i: 1, j: 1 }); // 0.26 from 41.0 but 0.24 from 40.5
  assert.deepEqual(UP.cellIndex(DOMAIN, 41.2, -1.2), { i: 0, j: 0 });
  assert.equal(UP.cellIndex(DOMAIN, 41.3, 0), null);
  assert.equal(UP.cellIndex(DOMAIN, 40.5, 0.8), null);
  assert.equal(UP.cellIndex(DOMAIN, 27.9, -15.4), null); // Gran Canaria is outside this small test domain
});

test('the real display domain (26-45 N, 20 W-6 E) holds the 12 airports and the corridor to the Canaries', () => {
  const dom = { lat_min: 26, lat_max: 45, lon_min: -20, lon_max: 6, step: 0.5, nlat: 39, nlon: 53 };
  const s = R.routeSamples({ lat: 40.4719, lon: -3.5626 }, { lat: 27.9319, lon: -15.3866 }, 25);
  for (const p of s.points) assert.ok(UP.cellIndex(dom, p.lat, p.lon), JSON.stringify(p));
  assert.deepEqual(UP.cellIndex(dom, 45, -20), { i: 0, j: 0 });
  assert.deepEqual(UP.cellIndex(dom, 26, 6), { i: 38, j: 52 });
  for (const [lat, lon] of [[27.93, -15.39], [28.04, -16.57], [28.48, -16.34]]) assert.ok(UP.cellIndex(dom, lat, lon), 'Canaries ' + lat);
});

// A 3 x 4 grid (rows from the NORTH): 41.0 N to 40.0 N, 1.0 W to 0.5 E, every 0.5 deg.
const DOMAIN = { lat_min: 40, lat_max: 41, lon_min: -1, lon_max: 0.5, step: 0.5, nlat: 3, nlon: 4 };
const b64 = (bytes) => Buffer.from(bytes).toString('base64');
const layer = (risk, level, lead, bytes, verified) => ({ risk, level, unit: risk === 'contrails' ? 'hPa' : 'FL', lead_h: lead, verified: verified !== undefined ? verified : lead >= 24 && lead <= 48, grid: b64(bytes) });
const sgn = (kt) => kt + 127; // the signed encoding of awr.panel.schema
const uniform = (kt) => new Array(12).fill(sgn(kt));
const wind = (level, lead, u, v) => ({ level, lead_h: lead, u: b64(uniform(u)), v: b64(uniform(v)) });
const UPPER = {
  domain: DOMAIN,
  layers: [
    layer('icing', 100, 24, [0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 255]),
    layer('icing', 100, 30, [100, 100, 100, 100, 0, 0, 0, 0, 50, 50, 50, 50]),
    layer('icing', 100, 72, [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1]),
    layer('icing', 50, 24, new Array(12).fill(20)),
    layer('turbulence', 450, 24, new Array(12).fill(7)),
    layer('contrails', 250, 24, new Array(12).fill(40)),
    layer('contrails', 250, 36, new Array(12).fill(60)),
  ],
  winds: [wind(240, 24, 20, 0), wind(300, 24, 40, 0), wind(300, 30, 60, 0), wind(240, 30, 40, 0), wind(450, 24, -30, 10)],
};

// ---------------------------------------------------------------- the layer of a lead (never extrapolated)
test('a layer is chosen within 3 h of the slider hour, the earlier lead on a tie, and never stretched', () => {
  assert.equal(UP.layerFor(UPPER, 'icing', 100, 24).lead_h, 24);
  assert.equal(UP.layerFor(UPPER, 'icing', 100, 26).lead_h, 24);
  assert.equal(UP.layerFor(UPPER, 'icing', 100, 27).lead_h, 24); // 3 h from both: the earlier lead
  assert.equal(UP.layerFor(UPPER, 'icing', 100, 28).lead_h, 30);
  assert.equal(UP.layerFor(UPPER, 'icing', 100, 50), null);
  assert.equal(UP.layerFor(UPPER, 'icing', 100, 6), null);
  assert.equal(UP.layerFor(UPPER, 'icing', 100, 72).lead_h, 72);
  assert.equal(UP.layerFor(UPPER, 'icing', 140, 24), null); // a level the file does not have
});

test('the field of an hour blends the two leads around it in time when they are 6 h apart or less, else it is the nearest lead', () => {
  const f27 = UP.fieldAt(UPPER, 'icing', 100, 27); // between 24 and 30: halfway
  assert.deepEqual(f27.leads, [24, 30]);
  close(f27.grid[0], 0.5, 1e-6); // 0 % at 24 h and 100 % at 30 h
  close(f27.grid[4], 0.2, 1e-6); // 40 % and 0 %
  assert.ok(Number.isNaN(f27.grid[11])); // no data at 24 h stays no data
  close(UP.fieldAt(UPPER, 'icing', 100, 24).grid[0], 0, 1e-9);
  close(UP.fieldAt(UPPER, 'icing', 100, 30).grid[0], 1, 1e-9);
  // 30 h to 72 h are 42 h apart: no blending; 50 h is far from both: nothing
  assert.equal(UP.fieldAt(UPPER, 'icing', 100, 50), null);
  assert.equal(UP.fieldAt(UPPER, 'icing', 100, 71).lead, 72);
  assert.equal(UP.fieldAt(UPPER, 'icing', 140, 24), null);
  // contrails exist at 24 and 36 only (12 h apart): never blended, drawn only around those hours
  assert.equal(UP.fieldAt(UPPER, 'contrails', 250, 30), null);
  assert.deepEqual(UP.fieldAt(UPPER, 'contrails', 250, 26).leads, [24, 24]);
  const hours = [];
  for (let h = 0; h <= 72; h++) if (UP.fieldAt(UPPER, 'contrails', 250, h)) hours.push(h);
  assert.deepEqual(hours, [21, 22, 23, 24, 25, 26, 27, 33, 34, 35, 36, 37, 38, 39]);
});

test('hatching: a lead outside 24-48 h (either of the two blended) and the least supported level; unverified says only the lead', () => {
  assert.equal(UP.fieldAt(UPPER, 'icing', 100, 24).hatched, false);
  assert.equal(UP.fieldAt(UPPER, 'icing', 100, 72).hatched, true);
  assert.equal(UP.fieldAt(UPPER, 'icing', 100, 72).unverified, true);
  assert.equal(UP.fieldAt(UPPER, 'icing', 50, 24).hatched, true); // FL050
  assert.equal(UP.fieldAt(UPPER, 'icing', 50, 24).unverified, false);
  assert.equal(UP.fieldAt(UPPER, 'turbulence', 450, 24).hatched, true); // FL450
  assert.equal(UP.fieldAt(UPPER, 'contrails', 250, 24).hatched, false);
  assert.equal(UP.isHatched('icing', null), false);
  const early = { layers: [layer('icing', 100, 18, [0], false), layer('icing', 100, 24, [100], true)], domain: { nlat: 1, nlon: 1 } };
  void early;
});

test('levels: flight levels from the lowest up, pressure levels from the highest pressure down; the default and the fallback', () => {
  assert.deepEqual(UP.levelsOf(UPPER, 'icing'), [50, 100]);
  assert.deepEqual(UP.levelsOf({ layers: [layer('contrails', 200, 24, []), layer('contrails', 300, 24, []), layer('contrails', 250, 24, [])] }, 'contrails'), [300, 250, 200]);
  assert.equal(UP.levelText('icing', 50), 'FL050');
  assert.equal(UP.levelText('contrails', 250), '250 hPa');
  assert.equal(UP.flOf('contrails', 250), 340);
  assert.equal(UP.flOf('icing', 100), 100);
  assert.equal(UP.pickLevel(UPPER, 'icing', null), 100);
  assert.equal(UP.pickLevel(UPPER, 'icing', 50), 50);
  assert.equal(UP.pickLevel(UPPER, 'icing', 999), 100);
  assert.equal(UP.pickLevel(UPPER, 'turbulence', null), 450);
  assert.equal(UP.pickLevel({ layers: [] }, 'icing', null), null);
});

// ---------------------------------------------------------------- the soft zones
test('the colour scale is the palette: its first and last stops at 0 and 100 %, in between a mix, never outside', () => {
  const stops = UP.FALLBACK_STOPS;
  assert.deepEqual(UP.colorAt(0, stops), UP.hexRgb(stops[0]));
  assert.deepEqual(UP.colorAt(1, stops), UP.hexRgb(stops[stops.length - 1]));
  assert.deepEqual(UP.colorAt(-3, stops), UP.hexRgb(stops[0]));
  assert.deepEqual(UP.colorAt(7, stops), UP.hexRgb(stops[stops.length - 1]));
  assert.deepEqual(UP.colorAt(0.5, stops), UP.hexRgb(stops[4]));
});

test('the opacity of a zone grows with the value: nothing below 2 %, a veil at 10 %, nearly solid from 60 %', () => {
  assert.equal(UP.zoneAlpha(0), 0);
  assert.equal(UP.zoneAlpha(0.01), 0);
  assert.equal(UP.zoneAlpha(NaN), 0);
  let prev = 0;
  for (let p = 0.02; p <= 1.0001; p += 0.02) { const a = UP.zoneAlpha(p); assert.ok(a >= prev - 1e-12 && a <= 0.94 + 1e-12, String(p)); prev = a; }
  assert.ok(UP.zoneAlpha(0.1) < 0.5 && UP.zoneAlpha(0.6) >= 0.9);
});

test('the zones are a smooth surface, not blocks: neighbouring pixels differ by a little, and the edge of the domain fades out', () => {
  const dom = { lat_min: 40, lat_max: 42, lon_min: -2, lon_max: 0, step: 0.5, nlat: 5, nlon: 5 };
  const vals = new Float32Array(25).fill(0.8);
  vals[12] = 0.1; // a hole at the centre
  const img = UP.renderSoft(vals, dom, UP.FALLBACK_STOPS, false, 8);
  const px = (x, y) => Array.from(img.data.slice((y * img.width + x) * 4, (y * img.width + x) * 4 + 4));
  assert.equal(img.width, 40);
  const cy = Math.floor(img.height / 2);
  const row = Array.from({ length: img.width }, (_, x) => px(x, cy)[3]);
  assert.ok(row[0] < 20 && row[0] < row[10], 'the very edge is almost transparent: ' + row[0]);
  const inner = row.slice(8, 32);
  const maxStep = Math.max(...inner.slice(1).map((a, k) => Math.abs(a - inner[k])));
  assert.ok(maxStep < 40, 'steps of ' + maxStep); // blocks of 8 px would jump by far more at the hole
  assert.ok(row[20] < row[12], 'the hole at the centre is fainter than its surroundings');
});

test('where there is no data or almost no risk the image is transparent; the hatched one has full and quarter opacity in diagonal stripes', () => {
  const dom = { lat_min: 40, lat_max: 44, lon_min: -4, lon_max: 1.5, step: 0.5, nlat: 9, nlon: 12 };
  const N = 9 * 12;
  assert.ok(Array.from(UP.renderSoft(new Float32Array(N).fill(NaN), dom, UP.FALLBACK_STOPS, false, 4).data).every((v) => v === 0));
  assert.ok(Array.from(UP.renderSoft(new Float32Array(N).fill(0.01), dom, UP.FALLBACK_STOPS, false, 4).data).every((v) => v === 0));
  const flat = new Float32Array(N).fill(0.7);
  const plain = UP.renderSoft(flat, dom, UP.FALLBACK_STOPS, false, 8);
  const hat = UP.renderSoft(flat, dom, UP.FALLBACK_STOPS, true, 8);
  const a = (img, x, y) => img.data[(y * img.width + x) * 4 + 3];
  const cx = 48, cyy = Math.floor(plain.height / 2);
  assert.ok(a(plain, cx, cyy) > 200);
  const vals = new Set();
  for (let x = cx - 6; x < cx + 6; x++) vals.add(a(hat, x, cyy));
  assert.ok(vals.size >= 2, 'stripes');
  for (let y = cyy; y < cyy + 6; y++) for (let x = cx - 6; x < cx + 2; x++) assert.equal(a(hat, x, y) > 100, a(hat, x + 1, y - 1) > 100); // stripes at 45 degrees
});

test('the border of the domain fades out over 2 degrees: the image is clearly fainter at the edge than inside', () => {
  const dom = { lat_min: 40, lat_max: 44, lon_min: -4, lon_max: 1.5, step: 0.5, nlat: 9, nlon: 12 };
  const img = UP.renderSoft(new Float32Array(108).fill(0.8), dom, UP.FALLBACK_STOPS, false, 8);
  const a = (x, y) => img.data[(y * img.width + x) * 4 + 3];
  const y = Math.floor(img.height / 2);
  assert.ok(a(2, y) < 20);
  assert.ok(a(4, y) < a(12, y) && a(12, y) < a(24, y));
  assert.ok(a(48, y) > 190);
});

test('the image corners are the cell edges, clockwise from the top left', () => {
  assert.deepEqual(UP.imageCoordinates(DOMAIN), [[-1.25, 41.25], [0.75, 41.25], [0.75, 39.75], [-1.25, 39.75]]);
});

test('the contours (marching squares) cut the field at the level: a bump gives a closed line around it', () => {
  const nx = 7, ny = 7, v = new Float32Array(nx * ny);
  for (let y = 0; y < ny; y++) for (let x = 0; x < nx; x++) v[y * nx + x] = Math.max(0, 1 - Math.hypot(x - 3, y - 3) / 3);
  const segs = UP.isoSegments(v, nx, ny, 0.5); // the circle of radius 1.5 around (3, 3)
  assert.ok(segs.length >= 8);
  for (const s of segs) { for (const [x, y] of [[s[0], s[1]], [s[2], s[3]]]) close(Math.hypot(x - 3, y - 3), 1.5, 0.1, 'on the circle'); }
  // every end meets another one: the line is closed
  const key = (x, y) => x.toFixed(4) + ',' + y.toFixed(4);
  const count = new Map();
  for (const s of segs) for (const k of [key(s[0], s[1]), key(s[2], s[3])]) count.set(k, (count.get(k) || 0) + 1);
  assert.ok([...count.values()].every((c) => c === 2));
  assert.deepEqual(UP.isoSegments(new Float32Array(9).fill(0.2), 3, 3, 0.5), []);
  assert.deepEqual(UP.isoSegments(new Float32Array(9).fill(NaN), 3, 3, 0.5), []); // cells with no data are skipped
});

test('the GeoJSON contours are at 10 % and 40 %, in lon/lat, and never drawn along the border of the domain', () => {
  const dom = { lat_min: 40, lat_max: 50, lon_min: -10, lon_max: 0, step: 0.5, nlat: 21, nlon: 21 };
  const bump = new Float32Array(441);
  for (let i = 0; i < 21; i++) for (let j = 0; j < 21; j++) bump[i * 21 + j] = Math.max(0, 1 - Math.hypot(i - 10, j - 10) / 6);
  const g = UP.isoGeo(bump, dom, UP.BANDS);
  assert.deepEqual(g.features.map((f) => f.properties.lv), [0.1, 0.4]);
  const inside = (lon, lat) => lon >= -10 + 1.5 - 1e-9 && lon <= -1.5 + 1e-9 && lat >= 40 + 1.5 - 1e-9 && lat <= 50 - 1.5 + 1e-9;
  for (const f of g.features) for (const seg of f.geometry.coordinates) for (const [lon, lat] of seg) assert.ok(inside(lon, lat), `${lon},${lat}`);
  // a field that rises to the west edge: its 10 % line would run along the border, and it is left out
  const ramp = new Float32Array(441);
  for (let i = 0; i < 21; i++) for (let j = 0; j < 21; j++) ramp[i * 21 + j] = Math.max(0, 0.6 - 0.2 * j);
  const raw = UP.isoGeo(ramp, dom, UP.BANDS, 4, 0);
  assert.ok(raw.features.some((f) => f.geometry.coordinates.some((seg) => seg[0][0] < -9)));
  for (const f of UP.isoGeo(ramp, dom, UP.BANDS).features) for (const seg of f.geometry.coordinates) for (const [lon, lat] of seg) assert.ok(inside(lon, lat), `${lon},${lat}`);
});

// ---------------------------------------------------------------- wind (wind.js)
test('the wind of a level exists only where the file has it: nothing below FL240, nothing from another level', () => {
  assert.deepEqual(W.levels(UPPER), [240, 300, 450]);
  assert.equal(W.fieldAt(UPPER, 100, 24), null);
  assert.equal(W.fieldAt(UPPER, 180, 24), null);
  assert.equal(W.fieldAt(UPPER, 340, 24), null); // the file has 300 and 450 but not 340: no invention
  assert.equal(W.fieldAt(UPPER, 300, 60), null); // no lead near
  assert.equal(UP.windFieldFor(UPPER, 'icing', 100, 24), null);
  assert.ok(UP.windFieldFor(UPPER, 'turbulence', 300, 24));
  assert.ok(UP.windFieldFor(UPPER, 'icing', 240, 24)); // FL240 is also an icing level
  assert.equal(UP.windFieldFor(UPPER, 'contrails', 250, 24), null); // 250 hPa is FL340: not in this file
});

test('the wind is blended in time between the two leads around the hour', () => {
  const a = W.fieldAt(UPPER, 300, 24), mid = W.fieldAt(UPPER, 300, 27), b = W.fieldAt(UPPER, 300, 30);
  close(a.u[0], 40, 1e-6); close(b.u[0], 60, 1e-6); close(mid.u[0], 50, 1e-6);
  assert.deepEqual(mid.leads, [24, 30]);
  assert.notEqual(a.key, mid.key);
  assert.equal(W.fieldAt(UPPER, 450, 26).leads[0], 24); // one lead only: the nearest within 3 h
  assert.equal(W.fieldAt(UPPER, 450, 28), null);
});

test('the wind is sampled bilinearly, and not outside the grid', () => {
  const dom = { lat_min: 40, lat_max: 41, lon_min: -1, lon_max: 0, step: 1, nlat: 2, nlon: 2 };
  const field = { domain: dom, u: Float32Array.from([0, 10, 20, 30]), v: Float32Array.from([0, 0, 0, 0]) };
  const out = [0, 0];
  assert.equal(W.sample(field, 41, -1, out), true); assert.equal(out[0], 0);
  assert.equal(W.sample(field, 40, 0, out), true); assert.equal(out[0], 30);
  assert.equal(W.sample(field, 40.5, -0.5, out), true); close(out[0], 15, 1e-6);
  assert.equal(W.sample(field, 41.2, -0.5, out), false);
  assert.equal(W.sample(field, 40.5, 0.4, out), false);
  field.u[0] = NaN;
  assert.equal(W.sample(field, 40.9, -0.9, out), false); // a corner without data
  close(W.alongCourse(10, 0, 90), 10, 1e-9); // an east wind on an eastbound track: tail
  close(W.alongCourse(10, 0, 270), -10, 1e-9);
  close(W.alongCourse(0, 10, 90), 0, 1e-9);
});

test('the wind direction is where it comes FROM', () => {
  close(UP.windDirFrom(0, -10), 0, 1e-9);
  close(UP.windDirFrom(-10, 0), 90, 1e-9);
  close(UP.windDirFrom(0, 10), 180, 1e-9);
  close(UP.windDirFrom(10, 0), 270, 1e-9);
});

test('the barbs (reduced motion): a point every stride cells, none where there is no wind', () => {
  const f = W.fieldAt(UPPER, 450, 24);
  const pts = UP.barbPoints(DOMAIN, f.u, f.v, 2);
  assert.deepEqual(pts.map((p) => [p.lat, p.lon]), [[41, -1], [41, 0], [40, -1], [40, 0]]);
  close(pts[0].kt, Math.hypot(-30, 10), 1e-6);
});

// ---------------------------------------------------------------- the profile of a typical aircraft
test('climb and descent at 3:1 (300 ft per NM); a route too short for the cruise level is a triangle', () => {
  const s = R.profileShape(1000, 350);
  close(s.kC, 350 / (3 / 1.852), 1e-9); // 216 km to reach FL350
  close(s.kC, 216.07, 0.01);
  close(s.kD, 1000 - s.kC, 1e-9);
  assert.equal(s.peak, 350);
  const t = R.profileShape(202, 350); // Barcelona-Palma: too short
  close(t.kC, 101, 1e-9); close(t.kD, 101, 1e-9);
  close(t.peak, 101 * (3 / 1.852), 1e-9);
  close(R.profileAlt(0, 1000, 350), 0, 1e-9);
  close(R.profileAlt(100, 1000, 350), 100 * 3 / 1.852, 1e-9); // 3 FL per NM
  assert.equal(R.profileAlt(500, 1000, 350), 350);
  close(R.profileAlt(900, 1000, 350), 100 * 3 / 1.852, 1e-9);
  close(R.profileAlt(1000, 1000, 350), 0, 1e-9);
});

test('the vertical interpolation is linear between levels and never extrapolated', () => {
  const rows = [{ fl: 100 }, { fl: 200 }, { fl: 300 }];
  const vals = [0.2, 0.6, 1.0];
  close(R.verticalValue(rows, vals, 150), 0.4, 1e-9);
  close(R.verticalValue(rows, vals, 250), 0.8, 1e-9);
  assert.equal(R.verticalValue(rows, vals, 100), 0.2);
  assert.ok(Number.isNaN(R.verticalValue(rows, vals, 99)));
  assert.ok(Number.isNaN(R.verticalValue(rows, vals, 301)));
  assert.ok(Number.isNaN(R.verticalValue(rows, [NaN, NaN, 1], 150)));
  assert.equal(R.verticalValue([{ fl: 450 }], [0.07], 445), 0.07); // one level: 10 FL around it
  assert.ok(Number.isNaN(R.verticalValue([{ fl: 450 }], [0.07], 300)));
});

// ---------------------------------------------------------------- the profile along the route
test('the section takes the nearest cell of every point, level by level, with no data outside the domain', () => {
  const pts = [{ km: 0, lat: 41, lon: -1 }, { km: 50, lat: 40.5, lon: -0.5 }, { km: 100, lat: 40, lon: 0.5 }, { km: 150, lat: 40, lon: 0.9 }];
  const m = R.sectionModel(UPPER, 'icing', 24, pts);
  assert.equal(m.lead, 24);
  assert.deepEqual(m.rows.map((r) => r.level), [100, 50]); // the highest first
  assert.deepEqual(Array.from(m.rows[0].values).map((v) => (Number.isNaN(v) ? null : Math.round(v * 100) / 100)), [0, 0.5, null, null]);
  assert.equal(m.rows[0].hatched, false);
  assert.equal(m.rows[1].hatched, true); // FL050
  assert.equal(m.outside, false);
  assert.deepEqual(R.rowsAsc(m).map((r) => r.fl), [50, 100]);
});

test('the section at an hour without a field draws nothing and the one at +72 h is marked outside the verified range', () => {
  const pts = [{ km: 0, lat: 41, lon: -1 }, { km: 50, lat: 40.5, lon: -0.5 }];
  const none = R.sectionModel(UPPER, 'icing', 55, pts);
  assert.equal(none.lead, null);
  assert.ok(none.rows.every((r) => r.field === null && r.values.every(Number.isNaN)));
  assert.equal(R.sectionModel(UPPER, 'icing', 72, pts).outside, true);
  assert.equal(R.sectionModel(UPPER, 'contrails', 60, pts).lead, null);
});

test('a risk belongs to the leg whose trajectory crosses it, read at the level where the aircraft is (never the nearest level outside the product)', () => {
  const dom = { lat_min: 30, lat_max: 40, lon_min: -10, lon_max: 0, step: 1, nlat: 11, nlon: 11 };
  const cells = (v) => new Array(121).fill(v);
  const up = { domain: dom, layers: [
    { risk: 'icing', level: 50, unit: 'FL', lead_h: 24, verified: true, grid: b64(cells(20)) },
    { risk: 'icing', level: 100, unit: 'FL', lead_h: 24, verified: true, grid: b64(cells(60)) },
    { risk: 'turbulence', level: 300, unit: 'FL', lead_h: 24, verified: true, grid: b64(cells(10)) },
    { risk: 'turbulence', level: 400, unit: 'FL', lead_h: 24, verified: true, grid: b64(cells(50)) },
    { risk: 'contrails', level: 300, unit: 'hPa', lead_h: 24, verified: true, grid: b64(cells(30)) },
    { risk: 'contrails', level: 250, unit: 'hPa', lead_h: 24, verified: true, grid: b64(cells(70)) },
  ], winds: [] };
  const route = R.routeSamples({ lat: 38, lon: -9 }, { lat: 32, lon: -1 }, 25);
  const mk = (h) => ({ icing: R.sectionModel(up, 'icing', h, route.points), turbulence: R.sectionModel(up, 'turbulence', h, route.points), contrails: R.sectionModel(up, 'contrails', h, route.points) });
  const idx = R.legIndices(route, 350);
  assert.ok(idx.climb.length > 3 && idx.cruise.length > 5 && idx.descent.length > 3);
  assert.equal(idx.climb[idx.climb.length - 1] >= 0, true);
  const lv = R.legValues(mk(24), route, 350);
  assert.ok(lv.climb.icing > 0.2 && lv.climb.icing <= 0.6); // the climb crosses FL050-FL100
  assert.equal(lv.cruise.icing, null); // the cruise is above the highest icing level: nothing is made up
  assert.equal(lv.descent.icing > 0.2, true);
  close(lv.cruise.turbulence, 0.3, 1e-6); // FL350 is between FL300 (10 %) and FL400 (50 %)
  assert.equal(lv.climb.turbulence !== null && lv.climb.turbulence <= 0.3, true); // the climb reaches FL300 and above: a share of the turbulence layer belongs to it
  // contrails: pressure levels 300 and 250 hPa are FL300 and FL340: the cruise at FL350 is above the highest level, the climb crosses them
  assert.equal(lv.cruise.contrails, null);
  assert.ok(lv.climb.contrails >= 0.3 && lv.climb.contrails <= 0.7);
  // a cruise level inside the product reads it, one below it reads nothing
  close(R.legValues(mk(24), route, 330).cruise.contrails, 0.3 + (0.7 - 0.3) * (330 - 300) / 40, 1e-6);
  assert.equal(R.legValues(mk(24), route, 290).cruise.contrails, null);
  const none = R.legValues(mk(70), route, 350);
  assert.deepEqual(none.cruise, { icing: null, turbulence: null, contrails: null });
});

test('a route too short to reach the cruise level has one cruise point, nearest the peak', () => {
  const route = R.routeSamples({ lat: 40, lon: -3 }, { lat: 40.8, lon: -3 }, 25);
  const idx = R.legIndices(route, 350);
  assert.equal(idx.cruise.length, 1);
});

test('the wind along the track: tail positive, only between FL240 and FL450, interpolated between levels', () => {
  const dom = { lat_min: 38, lat_max: 42, lon_min: -2, lon_max: 2, step: 1, nlat: 5, nlon: 5 };
  const uni = (kt) => b64(new Array(25).fill(kt + 127));
  const up = { domain: dom, layers: [], winds: [
    { level: 240, lead_h: 24, u: uni(20), v: uni(0) }, { level: 300, lead_h: 24, u: uni(40), v: uni(0) }, { level: 450, lead_h: 24, u: uni(100), v: uni(0) }] };
  const pts = [-1.5, -1, -0.5, 0, 0.5, 1, 1.5].map((lon, i) => ({ km: i * 160, lat: 40, lon }));
  const route = { km: 960, step: 160, points: pts };
  const wa = R.windAlong(up, route, 24, 350, 1);
  assert.ok(wa.length >= 3);
  assert.ok(wa.every((w) => w.alt >= 240 && w.alt <= 450), 'nothing below FL240');
  const mid = wa.find((w) => w.km === 480);
  assert.equal(mid.alt, 350);
  close(mid.kt, 40 + (100 - 40) * (350 - 300) / 150, 0.5); // between FL300 (40 kt) and FL450 (100 kt), eastbound: all tail
  assert.ok(R.windAlong(up, route, 70, 350, 1).length === 0);
  const west = { km: 960, step: 160, points: pts.slice().reverse().map((p, i) => Object.assign({}, p, { km: i * 160 })) };
  assert.ok(R.windAlong(up, west, 24, 350, 1).every((w) => w.kt < 0)); // the same wind on a westbound track is a head wind
});

test('a short route never reaches FL240: no wind arrows at all', () => {
  const dom = { lat_min: 38, lat_max: 42, lon_min: -2, lon_max: 2, step: 1, nlat: 5, nlon: 5 };
  const up = { domain: dom, layers: [], winds: [{ level: 240, lead_h: 24, u: b64(new Array(25).fill(150)), v: b64(new Array(25).fill(127)) }] };
  const route = R.routeSamples({ lat: 40, lon: -1 }, { lat: 40, lon: -0.2 }, 25);
  assert.equal(R.windAlong(up, route, 24, 350, 1).length, 0);
});

// ---------------------------------------------------------------- the extra keys of the URL
test('the extra keys of the URL survive a round trip; invalid values are dropped and defaults are not written', () => {
  const ex = UP.parseExtra('#s=route&h=30&lay=contrails&fl=250&op=55&wd=0&from=GCTS&to=LEBB&cr=390');
  assert.deepEqual(ex, { lay: 'contrails', fl: 250, op: 55, wd: 0, from: 'GCTS', to: 'LEBB', cr: 390 });
  assert.deepEqual(UP.parseExtra(UP.formatExtra(ex)), ex);
  assert.deepEqual(UP.parseExtra('lay=rain&fl=abc&op=500&wd=2&from=XXXX&to=lebl&cr=999'), { op: 100 });
  assert.deepEqual(UP.parseExtra('op=5000'), {});
  assert.equal(UP.formatExtra(UP.EXTRA_DEFAULTS), '');
  assert.equal(UP.formatExtra({ lay: 'icing', fl: 100, from: 'LEMD' }), 'fl=100');
  const st = AWR.parseHash('#s=enroute&h=30&lay=turbulence&fl=300&op=40');
  assert.equal(st.screen, 'flight'); // the old en-route address opens the map view of the Flight screen
  assert.equal(st.part, 'map');
  assert.equal(st.h, 30);
  assert.equal(AWR.parseHash('#s=route').part, null);
  assert.equal(AWR.parseHash('#s=verification').part, 'res');
  assert.equal(AWR.parseHash('#s=verification').screen, 'works');
  assert.equal(AWR.formatHash(Object.assign({}, st, { screen: 'summary' })), 'h=30'); // another screen never carries the part
});

// ---------------------------------------------------------------- the labels
test('every mandatory label of the two screens is in the table, and the route says great circle', () => {
  for (const risk of UP.RISKS) {
    assert.ok(UP.labelIds('enroute', risk).includes('map_attribution'));
    assert.ok(UP.labelIds('route', risk).includes('great_circle'));
    assert.ok(!UP.labelIds('enroute', risk).includes('great_circle'));
    assert.ok(UP.labelIds('enroute', risk).includes('outside_lead'));
  }
  assert.ok(UP.labelIds('enroute', 'icing').includes('us_only'));
  assert.ok(UP.labelIds('enroute', 'turbulence').includes('us_only'));
  assert.ok(UP.labelIds('enroute', 'contrails').includes('modelled_exposure'));
});

// ---------------------------------------------------------------- the terrain under the section (static/terrain)
const terrainFile = (z, nlat, nlon, step, lat_max, lon_min) => {
  const b = Buffer.alloc(2 * z.length);
  z.forEach((v, i) => b.writeInt16LE(v, 2 * i));
  return { schema: 1, kind: 'terrain', domain: { lat_min: lat_max - (nlat - 1) * step, lat_max, lon_min, lon_max: lon_min + (nlon - 1) * step, step, nlat, nlon }, z: b.toString('base64') };
};

test('the terrain is int16 metres, north first, decoded once; the elevation is bilinear and 0 outside the grid', () => {
  const t = R.decodeTerrain(terrainFile([0, 100, 200, 0, 1000, 2000, -5, 300, 3700], 3, 3, 1, 41, -1)); // -5 would be negative: the file never has it, a decode keeps the sign
  assert.equal(t.z[8], 3700);
  assert.equal(t.z[6], -5);
  assert.equal(R.elevationAt(t, 41, -1), 0);
  assert.equal(R.elevationAt(t, 39, 1), 3700);
  close(R.elevationAt(t, 40.5, -0.5), (0 + 100 + 0 + 1000) / 4, 1e-6);
  assert.equal(R.elevationAt(t, 42, 0), 0);
  assert.equal(R.elevationAt(t, 40, 1.5), 0);
  const f = terrainFile([1, 2, 3, 4], 2, 2, 1, 41, -1);
  assert.equal(R.decodeTerrain(f), R.decodeTerrain(f)); // cached
  assert.throws(() => R.decodeTerrain(Object.assign({}, f, { domain: Object.assign({}, f.domain, { nlat: 3 }) })), /expected/);
  assert.equal(R.decodeTerrain(null), null);
});

test('the terrain along the route is pinned to the aerodrome elevation within 10 km of each airport', () => {
  const t = R.decodeTerrain(terrainFile(new Array(25 * 25).fill(900), 25, 25, 0.5, 46, -6)); // a plateau of 900 m
  const a = { lat: 40, lon: -3 }, b = { lat: 41, lon: 1 };
  const tp = R.terrainProfile(t, a, b, 610, 3);
  assert.equal(tp.m[0], 610);
  close(tp.m[tp.m.length - 1], 3, 5e-3); // float32
  const total = R.haversineKm(a.lat, a.lon, b.lat, b.lon);
  assert.ok(Math.abs(tp.step - total / (tp.km.length - 1)) < 1e-6 && tp.step <= 4);
  assert.equal(tp.m[Math.floor(tp.m.length / 2)], 900);
  const k = tp.km.findIndex((v) => v >= 5); // halfway into the pin: halfway between the aerodrome and the grid
  close(tp.m[k], 610 * (1 - tp.km[k] / 10) + 900 * (tp.km[k] / 10), 1e-3);
  close(R.terrainAtKm(tp, 0), 610, 1e-6);
  close(R.terrainAtKm(tp, total), 3, 5e-3);
  const sea = R.terrainProfile(R.decodeTerrain(terrainFile(new Array(9).fill(0), 3, 3, 1, 41, -1)), { lat: 40.4, lon: -0.5 }, { lat: 40.6, lon: 0.5 }, 0, 0);
  assert.ok(Array.from(sea.m).every((v) => v === 0));
});

test('the profile starts at the elevation of the origin and ends at that of the destination (3:1 from there)', () => {
  const e0 = 610 * R.M_TO_FL, e1 = 3 * R.M_TO_FL; // LEMD and a coastal airport, in flight levels
  close(e0, 20, 0.1);
  const s = R.profileShape(1000, 350, e0, e1);
  close(s.kC, (350 - e0) / R.CLIMB_FL_PER_KM, 1e-9);
  close(s.kD, 1000 - (350 - e1) / R.CLIMB_FL_PER_KM, 1e-9);
  assert.equal(R.profileAlt(0, 1000, 350, e0, e1), e0);
  assert.equal(R.profileAlt(1000, 1000, 350, e0, e1), e1);
  close(R.profileAlt(100, 1000, 350, e0, e1), e0 + 100 * R.CLIMB_FL_PER_KM, 1e-9);
  const t = R.profileShape(200, 350, e0, e1); // a triangle: the climb from e0 meets the descent to e1
  close(t.peak, e0 + R.CLIMB_FL_PER_KM * t.kC, 1e-9);
  close(t.peak, e1 + R.CLIMB_FL_PER_KM * (200 - t.kD), 1e-9);
  const high = R.profileShape(100, 100, 150, 0); // the origin above the cruise level: no climb, never a negative distance
  assert.ok(high.kC >= 0 && high.kC <= 100);
});

test('the profile is raised over a ridge by 305 m and never cuts the terrain; at the airports it stays on the aerodrome', () => {
  const km = Float32Array.from({ length: 101 }, (_, i) => i * 5);
  const m = Float32Array.from(km, (k) => (k >= 200 && k <= 300 ? 2500 : 100)); // a ridge of 2 500 m in the middle of a 500 km route
  m[0] = 100; m[100] = 100;
  const tp = { step: 5, km, m };
  const over = R.profileOverTerrain(tp, 500, 150, 3.3, 3.3); // cruise FL150 = 4 570 m: clears 2 500 m; try FL080 too
  for (let i = 0; i < km.length; i++) assert.ok(over[i] / R.M_TO_FL - m[i] >= -1e-3);
  const low = R.profileOverTerrain(tp, 500, 80, 3.3, 3.3); // FL080 = 2 440 m: the ridge is higher
  const mid = km.findIndex((k) => k === 250);
  close(low[mid] / R.M_TO_FL, 2500 + 305, 1);
  close(low[0], 3.3, 1e-4);
  assert.ok(R.minClearance(tp, 500, 80, 3.3, 3.3) < 0, 'the nominal profile does cut it: that is why it is raised');
  assert.ok(R.minClearance(tp, 500, 150, 3.3, 3.3) > 0);
});

// ---------------------------------------------------------------- the surface of the first and last leg
test('take-off reads the lead at or before the slider hour; arrival the nearest lead at hour + flight time, capped at the last', () => {
  const leads = [9, 12, 15, 18, 21, 24];
  const block = { p: { B: [0.1, 0.2, 0.3, 0.4, 0.5, 0.6] } };
  const at = (hour, mode) => R.surfaceAtHour(block, 'B', 'wind', leads, '2026-12-18T00:00:00Z', hour, mode);
  assert.equal(at(16, 'before'), 0.3); // 15 h is the last lead at or before 16 h
  assert.equal(at(8, 'before'), null); // nothing before the first lead: no data
  assert.equal(at(16 + R.flightHours(800), 'nearest'), 0.4); // 17 h: the nearest lead is 18 h
  assert.equal(at(40, 'nearest'), 0.6); // beyond the end: the last lead
  close(R.flightHours(1600), 2, 1e-12, 'km / 800');
  assert.equal(R.legLeadIndex(leads, 13.4, 'nearest'), 1);
});

test('fog counts only when the hour is inside the forecast night, and a missing value is null (no data)', () => {
  const fog = { p: { B: 0.5, C: 0.1 }, night_start: '2026-12-18T20:00:00Z', night_end: '2026-12-19T08:00:00Z' };
  const at = (hour) => R.surfaceAtHour(fog, 'B', 'fog', [9], '2026-12-18T00:00:00Z', hour, 'before');
  assert.equal(at(19), null); // 19:00, the night has not started
  assert.equal(at(20), 0.5);
  assert.equal(at(32), 0.5); // 08:00 on the 19th, the last hour
  assert.equal(at(33), null);
  assert.equal(R.surfaceAtHour({ p: {} }, 'B', 'wind', [9], '2026-12-18T00:00:00Z', 12, 'before'), null);
  assert.equal(R.surfaceAtHour(null, 'B', 'fog', [9], '2026-12-18T00:00:00Z', 12, 'before'), null);
});

// ---------------------------------------------------------------- the field of a risk in the section
test('the field is painted only between the first and the last level, and a hole is no value, never a zero', () => {
  const rows = [{ fl: 100, values: [0.5, 0.5, 0.5, 0.5, 0.5] }, { fl: 200, values: [0.5, 0.5, NaN, 0.5, 0.5] }, { fl: 300, values: [0.5, 0.5, 0.5, 0.5, 0.5] }];
  const w = 8, ph = 40, top = 400, f = R.riskField(rows, 5, w, ph, top);
  const at = (x, fl) => f[Math.min(ph - 1, Math.floor((1 - fl / top) * ph)) * w + x];
  assert.ok(Number.isNaN(at(3, 50)), 'below the lowest level');
  assert.ok(Number.isNaN(at(3, 350)), 'above the highest level');
  assert.ok(at(0, 150) >= 0.4, 'a value between two levels');
  assert.ok(Number.isNaN(at(3, 150)), 'the hole at the middle level leaves the cells around it unpainted');
  assert.ok(Number.isNaN(at(3, 250)));
  assert.ok(at(0, 250) >= 0.4 && at(7, 250) >= 0.4);
  assert.equal(R.riskField([{ fl: 100, values: [0.5, 0.5] }], 2, 4, 4, 400).every(Number.isNaN), true); // one level: nothing to span
});

test('a night the fog forecast does not cover is told apart from a night without warning', () => {
  const fog = { night_start: '2026-12-19T00:00:00Z', night_end: '2026-12-19T12:00:00Z' }, gap = (hour) => R.fogNotForecast(fog, '2026-12-18T00:00:00Z', hour);
  assert.equal(gap(30), false); // 06 UTC of the forecast night
  assert.equal(gap(39), false); // 15 UTC: not a fog night
  assert.equal(gap(50), true); // 02 UTC of the next night
  assert.equal(R.fogNotForecast(null, '2026-12-18T00:00:00Z', 30), true);
});

test('the same flight at each height: kilometres at risk, the best level and the levels that cannot be compared', () => {
  const n = 41, km = 2000, points = Array.from({ length: n }, (_, i) => ({ km: (i * km) / (n - 1) })), route = { km, points, e0: 0, e1: 0, step: 50 };
  const row = (level, v) => ({ level, field: {}, values: new Float32Array(n).fill(v) });
  const model = (risk, lv) => ({ risk, rows: lv.map(([l, v]) => row(l, v)) }); // the highest first
  const models = { turbulence: model('turbulence', [[390, 0.05], [340, 0.6], [300, 0.6], [240, 0.6]]) };
  const th = { greenBelow: 0.1, redFrom: 0.4 }, o = R.heightOptions(models, route, [390, 350, 290, 200], th, ['turbulence']);
  assert.equal(o[0].cells.length, n);
  assert.ok(o[0].high < o[1].high && o[1].high <= o[0].km);
  assert.equal(o[0].gap, null);
  assert.equal(o[3].gap, 'turbulence'); // FL200 is under the lowest level: it has no figure and is never the best
  assert.equal(o[3].high, 0);
  assert.deepEqual(R.bestHeights(o), [390]);
  assert.deepEqual(R.bestHeights([o[1], o[2]].map((x) => ({ ...x, high: 500, warn: 500 }))), []); // all alike
  const as = (fl, high, warn) => ({ fl, high, warn, gap: null });
  assert.deepEqual(R.bestHeights([as(390, 70, 120), as(370, 70, 120), as(330, 70, 190)]), [390, 370]); // two as good: both
  assert.deepEqual(R.bestHeights([as(390, 300, 300), as(370, 100, 900), as(330, 110, 400)]), [330]); // red first, then amber
  assert.deepEqual(R.bestHeights([o[0], o[3]]), []); // nothing to compare with
});
