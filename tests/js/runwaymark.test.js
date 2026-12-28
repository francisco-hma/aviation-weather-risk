// Panel maps: the pure half of web/js/runwaymark.js.  Run: node --test tests/js/runwaymark.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const JS = path.resolve(__dirname, '..', '..', 'awr', 'panel', 'web', 'js');
require(path.join(JS, 'core.js'));
const AWR = globalThis.AWR;
const R = require(path.join(JS, 'runwaymark.js'));
const RW = require('./runways_fixture.json').airports;
const COAST = require('./coast_fixture.json');

test('the 12 airports: every strip is inside the disc, has the true heading and at least 3 px', () => {
  assert.equal(Object.keys(RW).length, 12);
  for (const size of [64, 46]) for (const [icao, a] of Object.entries(RW)) {
    const lay = R.layout(AWR.pairRunways(a.ends), size);
    assert.ok(lay.strips.length >= 1, icao);
    for (const s of lay.strips) {
      assert.ok(Math.hypot(s.ax, s.ay) <= size / 2 - 1, `${icao} a`);
      assert.ok(Math.hypot(s.bx, s.by) <= size / 2 - 1, `${icao} b`);
      assert.ok(s.w >= 3, `${icao} width`);
    }
  }
});

test('headings are the true ones (north up, y down) when runways are not nudged', () => {
  for (const icao of ['GCTS', 'LEAL', 'GCXO']) {
    const [s] = R.layout(AWR.pairRunways(RW[icao].ends), 64).strips;
    const brg = ((Math.atan2(s.bx - s.ax, -(s.by - s.ay)) * 180) / Math.PI + 360) % 360;
    assert.ok(Math.abs(brg - s.brg) < 1.5, `${icao} ${brg} vs ${s.brg}`);
  }
});

test('relative lengths are kept: the longer runway is the longer strip', () => {
  const lay = R.layout(AWR.pairRunways(RW.LEBB.ends), 64);
  const byLen = lay.strips.map((s) => s.len);
  assert.ok(Math.max(...byLen) > Math.min(...byLen));
  assert.ok(Math.abs(lay.strips[0].len - Math.hypot(lay.strips[0].bx - lay.strips[0].ax, lay.strips[0].by - lay.strips[0].ay)) < 1e-6);
});

test('two close parallel runways (GCLP) stay apart by the gap', () => {
  const lay = R.layout(AWR.pairRunways(RW.GCLP.ends), 64);
  assert.equal(lay.strips.length, 2);
  const [A, B] = lay.strips, h = Math.atan2(A.by - A.ay, A.bx - A.ax);
  const sep = Math.abs(((B.ax + B.bx) / 2 - (A.ax + A.bx) / 2) * -Math.sin(h) + ((B.ay + B.by) / 2 - (A.ay + A.by) / 2) * Math.cos(h));
  assert.ok(sep >= R.PARALLEL_GAP - 1e-6, String(sep));
});

test('wind arrow: three steps, longer and thicker, pointing where the wind goes', () => {
  assert.equal(R.windStep(9.9), 1); assert.equal(R.windStep(10), 2); assert.equal(R.windStep(20), 2); assert.equal(R.windStep(20.1), 3);
  assert.equal(R.windStep(NaN), null); assert.equal(R.windStep(null), null);
  const a = R.windArrow(330, 8, 64), b = R.windArrow(330, 15, 64), c = R.windArrow(330, 30, 64);
  assert.ok(a.len < b.len && b.len < c.len && a.width < b.width && b.width < c.width);
  assert.equal(a.toward, 150); // from 330: it goes to 150
  assert.equal(R.windArrow(10, 5, 64).toward, 190);
  assert.equal(R.windArrow(NaN, 5, 64), null);
});

test('ring width grows with the probability and is capped', () => {
  assert.ok(R.ringWidth(0, 64) < R.ringWidth(0.2, 64) && R.ringWidth(0.2, 64) < R.ringWidth(0.6, 64));
  assert.equal(R.ringWidth(0.9, 64), R.ringWidth(0.6, 64));
  assert.equal(R.ringWidth(null, 64), 2);
});

test('offline land: islands are rings, the open lines are closed along the border with the land on the left', () => {
  const box = [-20, 25.5, 6, 46];
  const g = R.landPolygons(COAST, box);
  assert.equal(g.features.length, COAST.features.length);
  const inside = (pt, ring) => { let c = false; for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) { const [xi, yi] = ring[i], [xj, yj] = ring[j]; if ((yi > pt[1]) !== (yj > pt[1]) && pt[0] < ((xj - xi) * (pt[1] - yi)) / (yj - yi) + xi) c = !c; } return c; };
  const land = (pt) => g.features.some((f) => inside(pt, f.geometry.coordinates[0]));
  assert.ok(land([-3.7, 40.4]), 'Madrid is land');
  assert.ok(land([2.3, 48 - 3]), 'France is land');
  assert.ok(land([2, 30]), 'Algeria / Sahara is land');
  assert.ok(!land([-12, 38]), 'the Atlantic is sea');
  assert.ok(!land([3, 38]), 'the Mediterranean is sea');
});
