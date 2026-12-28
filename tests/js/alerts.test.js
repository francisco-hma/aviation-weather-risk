// The airport board of the Summary and the headline of the Airport: the pure half of web/js/alerts.js.  Run: node --test tests/js/alerts.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const JS = path.resolve(__dirname, '..', '..', 'awr', 'panel', 'web', 'js');
require(path.join(JS, 'core.js'));
const A = require(path.join(JS, 'alerts.js'));
const TH = { greenBelow: 0.1, redFrom: 0.4 };
const LEADS = [9, 12, 15, 18, 21, 24, 27, 30, 33, 36];
const INIT = '2026-12-18T00:00:00Z';
const T = (k, p) => `${k}:${Object.values(p || {}).join('|')}`;
const day = (airports) => ({ leads: LEADS, init_time: INIT, airports });
const wind = (B, extra) => ({ status: 'ok', wind: Object.assign({ arms: ['B', 'C'], default_arm: 'B', p: { B, C: B.map(() => 0.04) } }, extra || {}) });
const O = { th: TH, arm: (b) => b.default_arm };

test('alert selection: only the shown arm reaching the red class; order by highest probability', () => {
  const d = day({
    LEAA: wind([0.02, 0.05, 0.3, 0.39, 0.2, 0.1, 0.02, 0.02, 0.02, 0.02]), // amber peak: no alert
    LEBB: wind([0.0, 0.1, 0.5, 0.92, 0.6, 0.1, 0.02, 0.02, 0.02, 0.02]),
    LEMD: wind([0.0, 0.0, 0.1, 0.4, 0.6, 0.3, 0.1, 0.0, 0.0, 0.0]),
    LEZZ: { status: 'no_data' },
  });
  const r = A.collect(d, Object.assign({ icaos: ['LEAA', 'LEBB', 'LEMD', 'LEZZ', 'XXXX'] }, O));
  assert.deepEqual(r.alerts.map((x) => x.icao), ['LEBB', 'LEMD']);
  assert.deepEqual(r.rest.map((x) => x.icao), ['LEAA']);
  assert.deepEqual(r.near, []);
});

test('the window is the run of consecutive leads at amber or above around the peak', () => {
  const d = day({ LEMD: wind([0.0, 0.0, 0.1, 0.4, 0.6, 0.3, 0.1, 0.0, 0.2, 0.0]) });
  const row = A.rowOf('LEMD', d, O);
  assert.equal(row.peak.lead, 21);
  assert.deepEqual([row.win.a, row.win.b], [15, 27]); // the 20 % at +33 h is another run
});

test('window text: one lead, one day, across days (UTC clock from the pass)', () => {
  assert.equal(A.whenText(15, 15, INIT, 'es', T).startsWith('board.when.one:'), true);
  assert.equal(A.whenText(9, 18, INIT, 'es', T), 'board.when.same:vie 18|09|18');
  assert.equal(A.whenText(33, 48, INIT, 'es', T), 'board.when.span:sáb 19|09|dom 20|00');
  assert.equal(A.whenText(33, 48, INIT, 'en', T), 'board.when.span:Sat 19|09|Sun 20|00');
});

test('a lead without a product is a gap in the curve, never a zero, and breaks the window', () => {
  const d = day({ LEMD: wind([0.0, 0.5, null, 0.6, 0.7, 0.1, 0.0, 0.0, 0.0, 0.0]) });
  const row = A.rowOf('LEMD', d, O);
  assert.equal(row.series[2].p, null);
  assert.deepEqual([row.win.a, row.win.b], [18, 24]); // the gap at +15 h ends the first run
  const segs = A.segments(row.series, (l) => l, (p) => 100 - p * 100, 100);
  assert.equal(segs.length, 2); // the gap splits the curve in two; nothing is drawn at +15 h
  assert.equal(segs.reduce((n, s) => n + s.pts.length, 0), 9);
});

test('no alert at all: the three airports with the highest probability', () => {
  const d = day({ A1: wind([0.01, 0.02, 0.2, 0, 0, 0, 0, 0, 0, 0]), A2: wind([0.05, 0.3, 0, 0, 0, 0, 0, 0, 0, 0]), A3: wind([0.0, 0.0, 0.01, 0, 0, 0, 0, 0, 0, 0]), A4: wind([0.08, 0, 0, 0, 0, 0, 0, 0, 0, 0]) });
  const r = A.collect(d, Object.assign({ icaos: ['A1', 'A2', 'A3', 'A4'] }, O));
  assert.equal(r.alerts.length, 0);
  assert.deepEqual(r.near.map((x) => x.icao), ['A2', 'A1', 'A4']);
});

test('fog counts: a red fog night makes an alert, an amber one only a chip', () => {
  const fog = (p) => ({ arms: ['B', 'C'], default_arm: 'B', p: { B: p, C: 0.05 }, night_start: '2026-12-19T00:00:00Z', night_end: '2026-12-19T12:00:00Z' });
  const d = day({ F1: Object.assign(wind([0.01, 0, 0, 0, 0, 0, 0, 0, 0, 0]), { fog: fog(0.7) }), F2: Object.assign(wind([0, 0, 0, 0, 0, 0, 0, 0, 0, 0]), { fog: fog(0.2) }), F3: wind([0, 0, 0, 0, 0, 0, 0, 0, 0, 0]) });
  const r = A.collect(d, Object.assign({ icaos: ['F1', 'F2', 'F3'] }, O));
  assert.deepEqual(r.alerts.map((x) => [x.icao, x.fogRed, x.windRed]), [['F1', true, false]]);
  assert.equal(r.rest.find((x) => x.icao === 'F2').fog.cls, 'amber');
  assert.equal(r.rest.find((x) => x.icao === 'F3').fog, null);
});

test('expected peak wind of the day of the peak comes from day_peak', () => {
  const dp = [{ day: 0, n: 80, med: 23, limit_kt: 20, quantity: 'crosswind' }, { day: 1, n: 80, med: 34, limit_kt: 20, quantity: 'crosswind' }];
  const d = day({ LEMD: wind([0, 0, 0, 0, 0, 0.2, 0.9, 0.5, 0.1, 0], { members: { day_peak: dp } }) });
  assert.equal(A.rowOf('LEMD', d, O).dayPeak.med, 34);
});

test('headline wording by class of the peak', () => {
  assert.equal(A.band(0.99, TH), 'sure');
  assert.equal(A.band(0.9, TH), 'sure');
  assert.equal(A.band(0.89, TH), 'likely');
  assert.equal(A.band(0.4, TH), 'likely');
  assert.equal(A.band(0.39, TH), 'possible');
  assert.equal(A.band(0.1, TH), 'possible');
  assert.equal(A.band(0.099, TH), 'unlikely');
});

test('peak labels: the highest always, others from 20 % and apart, at most three; night bands clipped to the axis', () => {
  const s = [0.2, 0.25, 0.22, 0.2, 0.2, 0.3, 0.1, 0.1, 0.1, 0.1, 0.1, 0.5].map((p, i) => ({ lead: i * 3, p }));
  assert.deepEqual(A.labels(s), [11, 5, 0]);
  assert.deepEqual(A.nights(0, 9, 72), [[17, 31], [41, 55], [65, 72]]);
  assert.equal(A.nearest(s, 0.5, 0, 33), 5);
});

test('fog at 40 % or more without a wind block: a row with no series, no curve and no crash; the airport is still an alert', () => {
  const fogOnly = { status: 'ok', fog: { arms: ['B'], default_arm: 'B', p: { B: 0.6, C: 0.1 }, night_start: '2026-12-18T20:00:00Z', night_end: '2026-12-19T08:00:00Z' } };
  const d = day({ LEAA: fogOnly, LEBB: wind([0, 0.1, 0.5, 0.92, 0.6, 0.1, 0.02, 0.02, 0.02, 0.02]) });
  const row = A.rowOf('LEAA', d, O);
  assert.equal(row.series, null);
  assert.equal(row.peak, null);
  assert.equal(row.fogRed, true);
  const r = A.collect(d, Object.assign({ icaos: ['LEAA', 'LEBB'] }, O));
  assert.deepEqual(r.alerts.map((x) => x.icao), ['LEBB', 'LEAA']); // 0.92 wind first, then the fog row
  assert.deepEqual(A.labels([]), []);
});

test('airports without data are named apart and never counted as low; nothing to assess leaves everything empty', () => {
  const d = day({ LEAA: wind([0, 0.02, 0.05, 0, 0, 0, 0, 0, 0, 0]), LEBB: { status: 'no_data' }, LEMD: { status: 'ok' } });
  const r = A.collect(d, Object.assign({ icaos: ['LEAA', 'LEBB', 'LEMD', 'LEZZ'] }, O));
  assert.deepEqual(r.rest.map((x) => x.icao), ['LEAA']);
  assert.deepEqual(r.nodata, ['LEBB', 'LEMD', 'LEZZ']);
  const none = A.collect(day({ LEBB: { status: 'no_data' } }), Object.assign({ icaos: ['LEBB'] }, O));
  assert.deepEqual([none.alerts.length, none.rest.length, none.near.length, none.nodata.length], [0, 0, 0, 1]);
});

test('one rule names what the wind event limits: Barcelona wind, Palma and Ibiza tailwind, the rest from the day peak, crosswind by default', () => {
  assert.equal(A.quantityOf({ event_id: 'aip_lebl_dia' }, { quantity: 'crosswind' }), 'wind');
  assert.equal(A.quantityOf({ event_id: 'aip_lepa_cola' }, null), 'tailwind');
  assert.equal(A.quantityOf({ event_id: 'aip_leib_cola' }, { quantity: 'crosswind' }), 'tailwind');
  assert.equal(A.quantityOf({ event_id: 'aip_lemd' }, { quantity: 'tailwind' }), 'tailwind');
  assert.equal(A.quantityOf({ event_id: 'aip_lemd' }, null), 'crosswind');
  assert.equal(A.quantityOf(null, null), 'crosswind');
});
