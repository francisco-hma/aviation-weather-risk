// Phase 7 panel, task T10: the pure half of web/js/airfield.js.  Run: node --test tests/js/airfield.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const JS = path.resolve(__dirname, '..', '..', 'awr', 'panel', 'web', 'js');
require(path.join(JS, 'core.js')); // airfield.js adds itself to the global AWR that core.js makes
const A = require(path.join(JS, 'airfield.js'));
const near = (a, b, e = 1e-9) => assert.ok(Math.abs(a - b) < e, `${a} vs ${b}`);

test('screen vectors: north is up, east is right', () => {
  const n = A.vec(0), e = A.vec(90), s = A.vec(180);
  near(n.x, 0); near(n.y, -1); near(e.x, 1); near(e.y, 0, 1e-12); near(s.y, 1);
});

test('wind against a runway: head, tail and cross components', () => {
  // a runway landed on heading 240; the wind from 240 is a pure head wind, from 60 a pure tail wind, from 330 a pure cross wind from the right
  let a = A.against(240, 10, 240); near(a.head, 10); near(a.along, -10); near(a.cross, 0, 1e-9);
  a = A.against(60, 10, 240); near(a.head, -10); near(a.along, 10);
  a = A.against(330, 10, 240); near(a.cross, 10); near(a.head, 0, 1e-9);
  a = A.against(150, 10, 240); near(a.cross, -10); // from the left
  near(A.against(100, 7, 240).toward, 280);
});

test('the cross arrow blows to the side the wind goes: from the right it points to the left of the heading', () => {
  assert.equal(A.crossBearing(330, 240), 150); // wind from the right (cross > 0): towards heading - 90
  assert.equal(A.crossBearing(150, 240), 330); // from the left: towards heading + 90
});

test('limit colours: red at the limit, amber near it or with the p90 over it, none when the file gives no limit', () => {
  assert.equal(A.limitClass(20, 25, 20), 'red');
  assert.equal(A.limitClass(14, 17, 20), 'amber'); // within 30 % of the limit
  assert.equal(A.limitClass(8, 21, 20), 'amber'); // the p90 reaches it
  assert.equal(A.limitClass(8, 12, 20), 'ok');
  assert.equal(A.limitClass(8, 12, null), 'none');
  assert.equal(A.limitClass(NaN, 12, 20), 'none');
});

test('the wind of the slider hour comes from the members of the block, and is nothing before the first lead', () => {
  const block = { members: { dir_deg: [10, 250], speed_kt: { med: [4, 9], p10: [2, 6], p90: [6, 12] }, gust_kt: { med: [8, null] } } };
  assert.deepEqual(A.windAt(block, 1), { dir: 250, kt: 9, p10: 6, p90: 12, gust: null });
  assert.deepEqual(A.windAt(block, 0), { dir: 10, kt: 4, p10: 2, p90: 6, gust: 8 });
  assert.equal(A.windAt(block, -1), null);
  assert.equal(A.windAt({}, 0), null);
});

test('the fog veil: nothing at 0 %, thin from 1 %, never solid', () => {
  assert.equal(A.fogOpacity(0), 0);
  assert.equal(A.fogOpacity(0.001), 0);
  assert.equal(A.fogOpacity(null), 0);
  assert.ok(A.fogOpacity(0.01) > 0 && A.fogOpacity(0.01) < 0.3);
  assert.ok(A.fogOpacity(0.3) > A.fogOpacity(0.1));
  assert.ok(A.fogOpacity(1) <= 0.88);
});

test('the limit of the event is read from the day peak of the file, never assumed', () => {
  const block = { members: { day_peak: [{ day: 0, quantity: 'crosswind', limit_kt: 20 }, { day: 1, quantity: 'tailwind', limit_kt: 10 }] } };
  assert.equal(A.limitOf(block, 0, 'crosswind'), 20);
  assert.equal(A.limitOf(block, 1, 'tailwind'), 10);
  assert.equal(A.limitOf(block, 1, 'crosswind'), null);
  assert.equal(A.limitOf({}, 0, 'crosswind'), null);
});
