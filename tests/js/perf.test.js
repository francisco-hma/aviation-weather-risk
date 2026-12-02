// Phase 7 panel, task T10: the pure half of web/js/perf.js (reliability and skill by lead window).  node --test tests/js/perf.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
global.AWR = { data: {} };
const P = require(path.resolve(__dirname, '..', '..', 'awr', 'panel', 'web', 'js', 'perf.js'));
const perf = JSON.parse(fs.readFileSync(path.resolve(__dirname, '..', '..', 'results', 'phase7', 'panel', 'perf_final.json'), 'utf8'));

test('a reliability point is a bin with cases; its whisker is the Wilson interval of the file', () => {
  const pts = P.points(perf.cells['LEBL|wind'].reliability);
  assert.ok(pts.length >= 3 && pts.every((p) => p.n > 0));
  assert.ok(pts.every((p) => p.lo !== null && p.lo <= p.y && p.y <= p.hi));
  assert.equal(P.points([{ n: 0, mean_p: null, obs_freq: null, lo: 0.1, hi: 0.2 }]).length, 0); // an empty bin has no point
  const alt = P.points(perf.cells['iberia_baleares|icing'].reliability);
  assert.ok(alt.length && alt.every((p) => p.lo === null && p.hi === null)); // the altitude tables have no interval: none is drawn
  assert.equal(P.points([{ n: 12, mean_p: 0.2, obs_freq: 0.3, ci: null, lo: 0.1, hi: 0.2 }])[0].few, true);
});

test('the counts are on a log scale and an empty bin has no bar', () => {
  assert.equal(P.logBar(0, 1000), 0); assert.equal(P.logBar(1000, 1000), 1);
  assert.ok(P.logBar(10, 100000) > 0 && P.logBar(10, 100000) < P.logBar(1000, 100000));
});

test('fewer than 5 events in the test is not evaluable, with its count; no bars for it', () => {
  assert.equal(P.events(perf.cells['GCLP|fog']), 0); assert.equal(P.evaluable(perf.cells['GCLP|fog']), false);
  assert.equal(P.evaluable(perf.cells['GCTS|fog']), false); assert.equal(P.evaluable(perf.cells['LEVC|fog']), false); // 1 and 3 events
  assert.equal(P.evaluable(perf.cells['LEBL|fog']), true); assert.equal(P.evaluable(perf.cells['LEBL|wind']), true);
  assert.equal(P.evaluable(perf.cells['iberia_baleares|icing']), true); // no count in a phase table: taken as evaluable
});

test('the skill by lead window comes from the file; fog only has the whole window', () => {
  const w = P.windowBars(perf.cells['LEBL|wind']);
  assert.deepEqual(w.map((x) => x.window), ['9-24', '27-48', '51-72']);
  assert.ok(Math.abs(w[0].p - 100 * perf.cells['LEBL|wind'].skill_by_window[0].bss_vs_c.est) < 1e-9 && w.every((x) => x.ok));
  assert.deepEqual(P.windowBars(perf.cells['LEBL|fog']).map((x) => x.window), ['all']);
  assert.deepEqual(P.windowBars(perf.cells['iberia_baleares|icing']), []); // the phases published no skill by window
  assert.equal(P.windowBars(perf.cells['GCLP|fog'])[0].ok, false);
});

test('the airport selector lists the airports that have a table', () => {
  assert.ok(P.airportsOf(perf, 'wind').includes('LEBL'));
  for (const r of ['wind', 'fog']) for (const k of Object.keys(perf.cells).filter((x) => x.endsWith('|' + r))) assert.equal(P.airportsOf(perf, r).includes(k.split('|')[0]), !!(perf.cells[k].available && perf.cells[k].reliability.length), k); // only the cells the file computed
});
