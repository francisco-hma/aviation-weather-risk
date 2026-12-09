// The Summary map at the slider hour: the 0-6 h nowcast when the emission is at most 90 min old and the hour is one of its leads; else the daily model.
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs'), vm = require('node:vm'), path = require('node:path');

const JS = path.join(__dirname, '../../awr/panel/web/js');
const INIT = '2026-12-09T00:00:00Z';
const T0 = '2026-12-09T10:20:00Z'; // leads +1..+6 = 11:20..16:20 -> slider hours 11..16 from INIT
const sem = (p) => (p === null ? 'none' : p < 0.1 ? 'green' : p < 0.3 ? 'amber' : 'red');
const E = (lead, p, served) => ({ valid: new Date(Date.parse(T0) + lead * 3600000).toISOString().slice(0, 19) + 'Z', p, served, x_clim: p === null ? null : 2 });
const LATEST = () => ({
  t0: T0, generated_at: '2026-12-09T10:30:00Z',
  airports: { LEMD: { wind: [E(1, 0.11, 'N'), E(2, 0.22, 'P'), null, E(4, 0.4, 'N'), E(5, 0.5, 'N'), E(6, 0.6, 'N')], fog: [E(1, 0.05, 'N'), E(2, 0.7, 'N'), E(3, 0.05, 'N'), null, null, null] } },
});

function load(latest, nowIso, h) {
  const AWR = {
    data: latest ? { 'nowcast/latest': latest } : {}, state: { h }, registerScreen: () => {},
    h: () => ({}), t: (k) => k, num: String, pct: (p) => String(Math.round(p * 100)), sem,
    day: () => ({ init_time: INIT, leads: [0, 24, 48] }), leadIndex: () => 0,
    cellView: () => ({ block: {}, arm: 'B' }), tileOf: () => ({ max_p: 0.03, x_clim: null }),
  };
  const FakeDate = function (...a) { return new Date(...a); };
  FakeDate.now = () => Date.parse(nowIso); FakeDate.parse = Date.parse;
  const win = { AWR }, base = { window: win, Date: FakeDate, Math, Number, Object, Array, String };
  vm.runInNewContext(fs.readFileSync(path.join(JS, 'nowcast.js'), 'utf8'), { ...base }); // no document: the pure half only
  vm.runInNewContext(fs.readFileSync(path.join(JS, 'summary.js'), 'utf8'), { ...base, document: {} });
  return AWR;
}
const NOW_OK = '2026-12-09T11:00:00Z'; // 40 min after t0

test('(a) inside the window and fresh: the mark takes the p of the nowcast at that lead, with the label data', () => {
  const AWR = load(LATEST(), NOW_OK, 12); // 12:00 -> lead +2
  const st = AWR.mapMark('LEMD');
  assert.ok(st.nowcast && st.nowcast.lead === 2);
  assert.strictEqual(st.wind.p, 0.22);
  assert.strictEqual(st.fog.p, 0.7);
  assert.strictEqual(st.worst.p, 0.7);
  assert.strictEqual(st.worst.cls, 'red');
  assert.strictEqual(st.nowcast.level, 'fresh');
  assert.strictEqual(st.nowcast.t0, Date.parse(T0));
});

test('(b) outside the window: the mark is that of the daily model', () => {
  for (const h of [0, 10, 17, 40]) { // lead 0, lead <1, lead 7 and beyond
    const AWR = load(LATEST(), NOW_OK, h);
    const st = AWR.mapMark('LEMD');
    assert.strictEqual(st.nowcast, null, `h=${h}`);
    assert.strictEqual(st.wind.p, 0.03);
    assert.strictEqual(st.fog.p, 0.03);
  }
});

test('(c) emission older than 90 min, or none: the mark of today and no label data', () => {
  const old = load(LATEST(), '2026-12-09T11:51:00Z', 12); // 91 min
  assert.strictEqual(old.mapMark('LEMD').nowcast, null);
  assert.strictEqual(old.mapMark('LEMD').wind.p, 0.03);
  const edge = load(LATEST(), '2026-12-09T11:50:00Z', 12); // exactly 90 min still counts
  assert.ok(edge.mapMark('LEMD').nowcast);
  const none = load(null, NOW_OK, 12);
  assert.strictEqual(none.mapNowcast(), null);
  assert.strictEqual(none.mapMark('LEMD').wind.p, 0.03);
});

test('(d) a null entry is no data: it is not filled from the daily model nor interpolated', () => {
  const AWR = load(LATEST(), NOW_OK, 13); // lead +3: wind null
  const st = AWR.mapMark('LEMD');
  assert.strictEqual(st.wind.p, null);
  assert.strictEqual(st.wind.cls, 'none');
  assert.strictEqual(st.fog.p, 0.05);
  assert.strictEqual(st.worst.p, 0.05);
  const st2 = load(LATEST(), NOW_OK, 14).mapMark('LEMD'); // lead +4: fog null too? wind 0.4, fog null
  assert.strictEqual(st2.fog.p, null);
  assert.strictEqual(st2.worst.p, 0.4);
  const none = load(LATEST(), NOW_OK, 15).mapMark('LEZL'); // airport absent from the emission: no data, not the daily 0.03
  assert.strictEqual(none.wind.p, null);
  assert.strictEqual(none.worst.p, null);
});

test('(e) the served series (N or P) and the valid time are carried', () => {
  const AWR = load(LATEST(), NOW_OK, 12);
  const st = AWR.mapMark('LEMD');
  assert.strictEqual(st.wind.src, 'P');
  assert.strictEqual(st.fog.src, 'N');
  assert.strictEqual(st.wind.valid, '2026-12-09T12:20:00Z');
  assert.strictEqual(load(LATEST(), NOW_OK, 11).mapMark('LEMD').wind.src, 'N');
});
