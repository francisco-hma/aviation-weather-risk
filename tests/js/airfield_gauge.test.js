// Panel maps: the crosswind arrow against the limit, the class of a runway end, the main runway, the streak density and the legend of the Summary map.
// Run: node --test tests/js/airfield_gauge.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs'), vm = require('node:vm'), path = require('node:path');
const JS = path.resolve(__dirname, '..', '..', 'awr', 'panel', 'web', 'js');
require(path.join(JS, 'core.js'));
const A = require(path.join(JS, 'airfield.js'));
const near = (a, b, e = 1e-9) => assert.ok(Math.abs(a - b) < e, `${a} vs ${b}`);

test('the cross arrow points where the push goes and is as long as the crosswind', () => {
  // runway landed on 240; wind from 330 = pure crosswind from the right: the push goes to the left of the heading, 150
  const g = A.gauge(330, 240, 10, 20, 11, 6, 400);
  assert.equal(g.toward, 150);
  near(g.len, 60); near(g.limitLen, 120); assert.equal(g.kt, 10);
  // from the left it goes the other way
  assert.equal(A.gauge(150, 240, 10, 20, 11, 6, 400).toward, 330);
  // twice the wind, twice the arrow
  near(A.gauge(330, 240, 20, 40, 21, 6, 1000).len, 2 * g.len);
});

test('the cross arrow against the limit: fine, close, over; the tick is where the limit is', () => {
  const cls = (xw) => A.gauge(330, 240, xw, 20, xw, 6, 400).cls;
  assert.equal(cls(6), 'ok'); assert.equal(cls(14), 'amber'); assert.equal(cls(19), 'amber'); assert.equal(cls(20), 'red'); assert.equal(cls(25), 'red');
  const over = A.gauge(330, 240, 25, 20, 26, 6, 400);
  assert.ok(over.len > over.limitLen); // over the limit: the arrow passes the tick
  const fine = A.gauge(330, 240, 6, 20, 7, 6, 400);
  assert.ok(fine.len < fine.limitLen);
});

test('no limit in the file: no tick, no class (nothing is made up)', () => {
  const g = A.gauge(330, 240, 8, null, 9, 6, 400);
  assert.equal(g.limitLen, null); assert.equal(g.cls, 'none');
});

test('the scale shrinks so that the arrow and its limit fit in the room', () => {
  const g = A.gauge(330, 240, 12, 20, 13, 8, 100);
  assert.ok(g.limitLen <= 100 && g.len <= 100); near(g.k, 100 / 21);
});

const block = (xw, p90, tw) => ({ members: { ends: { '06L': { xw: { med: [xw], p90: [p90] }, tw: { med: [tw], p90: [tw] } } }, day_peak: [{ day: 0, quantity: 'crosswind', limit_kt: 20 }, { day: 0, quantity: 'tailwind', limit_kt: 10 }] } });

test('class of a runway end: the worse of the crosswind and the tail wind, none without data', () => {
  assert.equal(A.endClass(block(5, 6, 0), 0, 0, '06L'), 'ok');
  assert.equal(A.endClass(block(15, 17, 0), 0, 0, '06L'), 'amber');
  assert.equal(A.endClass(block(21, 22, 0), 0, 0, '06L'), 'red');
  assert.equal(A.endClass(block(5, 6, 11), 0, 0, '06L'), 'red'); // a tail wind over its limit counts too
  assert.equal(A.endClass(block(5, 6, 0), 0, 0, '24R'), 'none'); // an end the file does not have
  assert.equal(A.endClass(block(null, null, 0), 0, 0, '06L'), 'none');
  assert.equal(A.endClass(block(5, 6, 0), -1, 0, '06L'), 'none');
  const noLimit = { members: { ends: { '06L': { xw: { med: [5], p90: [6] }, tw: { med: [0], p90: [0] } } } } };
  assert.equal(A.endClass(noLimit, 0, 0, '06L'), 'none');
});

test('main runway: the longest of the ones the rule looks at', () => {
  const pairs = [[{ d: '02', len: 3000 }, { d: '20', len: 3000 }], [{ d: '06L', len: 3500 }, { d: '24R', len: 3500 }], [{ d: '06R', len: 2600 }, { d: '24L', len: 2600 }]];
  assert.equal(A.mainPair(pairs, new Set(['06R', '24L', '06L', '24R']))[0].d, '06L');
  assert.equal(A.mainPair(pairs, new Set(['06R', '24L']))[0].d, '06R');
  assert.equal(A.mainPair(pairs, new Set())[0].d, '06L'); // no event ends: the longest
  assert.equal(A.mainPair([], new Set()), null);
});

test('more wind, more streaks', () => {
  assert.ok(A.streakCount(700, 600, 2) < A.streakCount(700, 600, 8));
  assert.ok(A.streakCount(700, 600, 8) < A.streakCount(700, 600, 25));
  assert.ok(A.streakCount(390, 340, 10) < A.streakCount(700, 600, 10));
});

// ---- the legend of the Summary map: «Turn off» must not print «null»
function summaryEnv() {
  const AWR = {
    data: {}, state: { h: 0 }, registerScreen: () => {}, now: () => 0, h: (tag, attrs, ...kids) => ({ tag, attrs, kids }), t: (k) => k, num: String,
    expBadge: (r) => ({ tag: 'badge', risk: r }), wind: { RAMP: ['#000', '#fff'] }, up: {},
  };
  const win = { AWR };
  vm.runInNewContext(fs.readFileSync(path.join(JS, 'summary.js'), 'utf8'), { window: win, document: {}, Date, Math, Number, Object, Array, String });
  return AWR;
}
test('legend: no null child when the cruise layer is off, unavailable or on', () => {
  const AWR = summaryEnv();
  const ok = (kids) => { assert.ok(Array.isArray(kids) && kids.length > 0); for (const k of kids) assert.ok(k !== null && k !== undefined && typeof k === 'object', JSON.stringify(k)); };
  ok(AWR.mapLegendKids({ available: true, on: false, risk: 'turbulence', level: 340 }, 'FL340')); // «Turn off»
  ok(AWR.mapLegendKids({ available: false, on: true, risk: 'turbulence', level: null }, ''));
  const on = AWR.mapLegendKids({ available: true, on: true, risk: 'turbulence', level: 340 }, 'FL340');
  ok(on);
  assert.ok(on.some((k) => k.attrs && k.attrs.class === 'lg-ramp')); // the ramp of the wind aloft
  const low = AWR.mapLegendKids({ available: true, on: true, risk: 'icing', level: 140 }, 'FL140');
  assert.ok(!low.some((k) => k.attrs && k.attrs.class === 'lg-ramp')); // no wind below FL240, so no ramp
});
