// Phase 7 panel, task T10: tests of the pure half of web/js/core.js.  Run: node --test tests/js/core.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..', '..');
const AWR = require(path.join(ROOT, 'awr', 'panel', 'web', 'js', 'core.js'));
const RUNWAYS = JSON.parse(fs.readFileSync(path.join(ROOT, 'awr', 'data', 'runways_spain.json'), 'utf8')).airports;

const ends = (icao) => RUNWAYS[icao].ad_2_12.ends.map((e) => ({ d: e.designator, brg: e.true_bearing_deg, lat: e.lat, lon: e.lon, len: e.length_m, w: e.width_m }));
const haversine = (a, b) => {
  const r = Math.PI / 180, dlat = (b.lat - a.lat) * r, dlon = (b.lon - a.lon) * r;
  const x = Math.sin(dlat / 2) ** 2 + Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin(dlon / 2) ** 2;
  return 2 * 6371008.8 * Math.asin(Math.sqrt(x));
};

// ---------------------------------------------------------------- state in the URL
test('the state survives the URL and an unknown or invalid value falls back to its default', () => {
  const st = AWR.parseHash('#s=airport&ap=GCLP&r=fog&h=30&l=es&d=20261215&m=new&c=1&p=1&map=0&f=GCXO%7Cwind,LEMG%7Cfog');  // f= (a cell switched to its other model) is no key any more
  assert.deepEqual(st, { screen: 'airport', ap: 'GCLP', risk: 'fog', h: 30, lang: 'es', day: '20261215', model: 'default', cand: 1, pres: 1, map: 0, part: null }); // m=new and f= are ignored: the probability shown does not depend on a comparison or on a switch
  assert.deepEqual(AWR.parseHash(AWR.formatHash(st)), st);
  assert.deepEqual(AWR.parseHash(''), AWR.DEFAULTS);
  const bad = AWR.parseHash('#s=nope&ap=XXXX&h=900&l=fr&d=2026&m=zzz&c=2&x=1');
  assert.deepEqual(bad, Object.assign({}, AWR.DEFAULTS, { h: 72 }));
  assert.equal(AWR.parseHash('#h=-5').h, 0);
  assert.equal(AWR.formatHash(AWR.DEFAULTS), '');
  assert.equal(AWR.formatHash(Object.assign({}, AWR.DEFAULTS, { screen: 'airport', h: 30 })), 's=airport&h=30');
});

// ---------------------------------------------------------------- grids
test('grids decode as awr.panel.schema encodes them (pct and signed)', () => {
  // schema.encode_pct([[0, .5], [1, nan]]) and schema.encode_signed([[-10, 0], [20, nan]])
  const pct = AWR.decodePct('ADJk/w==', 2, 2);
  assert.deepEqual(Array.from(pct).map((v) => (Number.isNaN(v) ? null : v)), [0, 0.5, 1, null]);
  const signed = AWR.decodeSigned('dX+T/w==', 2, 2);
  assert.deepEqual(Array.from(signed).map((v) => (Number.isNaN(v) ? null : v)), [-10, 0, 20, null]);
});

test('grids with the wrong size or an impossible byte are refused', () => {
  assert.throws(() => AWR.decodePct('ADJk/w==', 3, 2), /expected 6/);
  assert.throws(() => AWR.decodePct(Buffer.from([0, 101]).toString('base64'), 1, 2), /neither a percentage/);
  assert.throws(() => AWR.decodeSigned(Buffer.from([0, 255]).toString('base64'), 1, 3), /expected 3/);
});

// ---------------------------------------------------------------- traffic light
test('the colour follows the thresholds of the palette: 10 % and 40 %', () => {
  const cases = [[0, 'green'], [0.0999, 'green'], [0.1, 'amber'], [0.3999, 'amber'], [0.4, 'red'], [1, 'red'], [null, 'none'], [undefined, 'none'], [NaN, 'none']];
  for (const [p, cls] of cases) assert.equal(AWR.semClass(p), cls, String(p));
  const zones = [[0, 'green'], [0.0499, 'green'], [0.05, 'amber'], [0.2499, 'amber'], [0.25, 'red'], [null, 'none']];
  for (const [p, cls] of zones) assert.equal(AWR.zoneClass(p), cls, String(p));
});

test('every class has its own shape: the colour is never alone', () => {
  const shapes = ['green', 'amber', 'red', 'none'].map((c) => AWR.shapeSvg(c).match(/shape-(\w+)/)[1]);
  assert.deepEqual(shapes, ['circle', 'triangle', 'square', 'dash']);
});

// ---------------------------------------------------------------- wind barbs
test('a barb is drawn with half barbs of 5 kt, full barbs of 10 kt and pennants of 50 kt', () => {
  const spec = (kt) => { const s = AWR.barbSpec(kt); return [s.pennants, s.full, s.half]; };
  assert.deepEqual(spec(5), [0, 0, 1]);
  assert.deepEqual(spec(10), [0, 1, 0]);
  assert.deepEqual(spec(15), [0, 1, 1]);
  assert.deepEqual(spec(50), [1, 0, 0]);
  assert.deepEqual(spec(65), [1, 1, 1]);
  assert.deepEqual(spec(100), [2, 0, 0]);
  assert.deepEqual(spec(7.4), [0, 0, 1]); // rounded to 5 kt
  assert.deepEqual(spec(7.5), [0, 1, 0]); // rounded to 10 kt
  assert.equal(AWR.barbSpec(2.4).calm, true);
  assert.equal(AWR.barbSpec(2.5).calm, false);
  assert.equal(AWR.barbSpec(-1), null);
  assert.equal(AWR.barbSpec(NaN), null);
});

test('the barb path has one stroke per feather and a closed triangle per pennant', () => {
  for (const [kt, f, p] of [[5, 1, 0], [10, 1, 0], [25, 3, 0], [50, 0, 1], [65, 2, 1], [110, 1, 2]]) {
    const b = AWR.barbPath(kt, 40, 16, 6);
    assert.equal((b.feathers.match(/M/g) || []).length, f, `${kt} kt feathers`);
    assert.equal((b.pennants.match(/Z/g) || []).length, p, `${kt} kt pennants`);
    assert.equal(b.staff, 'M0 0L0 -40');
  }
  assert.ok(AWR.barbPath(1).calm.length > 0);
  // a half barb is half as long as a full one
  const full = AWR.barbPath(10, 40, 16, 6).feathers.match(/L(-?[\d.]+) /)[1];
  const half = AWR.barbPath(5, 40, 16, 6).feathers.match(/L(-?[\d.]+) /)[1];
  assert.equal(Number(half) * 2, Number(full));
});

// ---------------------------------------------------------------- runway sketch
test('runway ends pair by designator: 06L with 24R, 02 with 20', () => {
  assert.equal(AWR.reciprocal('06L'), '24R');
  assert.equal(AWR.reciprocal('24R'), '06L');
  assert.equal(AWR.reciprocal('02'), '20');
  assert.equal(AWR.reciprocal('36'), '18');
  assert.equal(AWR.reciprocal('18C'), '36C');
  assert.equal(AWR.reciprocal('xx'), null);
  const names = (icao) => AWR.pairRunways(ends(icao)).map((p) => p.map((e) => e.d).sort().join('/')).sort();
  assert.deepEqual(names('LEBL'), ['02/20', '06L/24R', '06R/24L']);
  assert.deepEqual(names('LEPA'), ['06L/24R', '06R/24L']);
});

test('pairing falls back to geometry when the designators do not match', () => {
  const e = [{ d: 'AA', brg: 90, lat: 40, lon: 0 }, { d: 'BB', brg: 270, lat: 40, lon: 0.03 }, { d: 'CC', brg: 10, lat: 41, lon: 1 }];
  const pairs = AWR.pairRunways(e).map((p) => p.map((x) => x.d).join('/')).sort();
  assert.deepEqual(pairs, ['AA/BB', 'CC']);
});

test('the sketch is to scale, one scale for both axes, north up', () => {
  for (const icao of ['LEBL', 'LEPA', 'GCLP', 'LEBB']) {
    const W = 400, H = 330;
    const lay = AWR.sketchLayout(ends(icao), W, H, 46);
    assert.ok(lay.scale > 0);
    const byDes = Object.fromEntries(ends(icao).map((e) => [e.d, e]));
    for (const rw of lay.runways.filter((r) => r.ends.length === 2)) {
      const [a, b] = rw.ends;
      assert.ok(a.x >= 0 && a.x <= W && a.y >= 0 && a.y <= H && b.x >= 0 && b.x <= W && b.y >= 0 && b.y <= H, `${icao} inside the box`);
      const metres = Math.hypot(a.x - b.x, a.y - b.y) / lay.scale;
      const truth = haversine(byDes[a.d], byDes[b.d]);
      assert.ok(Math.abs(metres - truth) / truth < 0.005, `${icao} ${a.d}/${b.d}: ${metres.toFixed(0)} m vs ${truth.toFixed(0)} m`);
      // north up: the end that is further north has the smaller y
      assert.equal(byDes[a.d].lat > byDes[b.d].lat, a.y < b.y, `${icao} ${a.d}/${b.d} north up`);
      // the drawn direction is the true bearing (SVG y grows down): bearing = atan2(dx, -dy)
      const drawn = ((Math.atan2(b.x - a.x, -(b.y - a.y)) * 180) / Math.PI + 360) % 360;
      const want = haversineBearing(byDes[a.d], byDes[b.d]);
      assert.ok(Math.abs(((drawn - want + 540) % 360) - 180) < 1.0, `${icao} ${a.d}->${b.d}: ${drawn.toFixed(1)} vs ${want.toFixed(1)}`);
    }
  }
});

function haversineBearing(a, b) {
  const r = Math.PI / 180;
  const y = Math.sin((b.lon - a.lon) * r) * Math.cos(b.lat * r);
  const x = Math.cos(a.lat * r) * Math.sin(b.lat * r) - Math.sin(a.lat * r) * Math.cos(b.lat * r) * Math.cos((b.lon - a.lon) * r);
  return ((Math.atan2(y, x) / r) + 360) % 360;
}

test('the scale bar is a round length that fits', () => {
  const b = AWR.scaleBar(0.1, 120); // 0.1 px per metre
  assert.equal(b.m, 1000);
  assert.ok(b.px <= 120);
  assert.deepEqual(AWR.scaleBar(0, 120), { m: 0, px: 0 });
});

// ---------------------------------------------------------------- leads, numbers, times
test('the slider hour maps to the last scored lead; before +9 h there is no product', () => {
  const leads = []; for (let l = 9; l <= 72; l += 3) leads.push(l);
  assert.equal(AWR.leadIndex(leads, 0), -1);
  assert.equal(AWR.leadIndex(leads, 8), -1);
  assert.equal(AWR.leadIndex(leads, 9), 0);
  assert.equal(AWR.leadIndex(leads, 11), 0);
  assert.equal(AWR.leadIndex(leads, 12), 1);
  assert.equal(AWR.leadIndex(leads, 72), leads.length - 1);
});

test('numbers are written as each language writes them', () => {
  assert.equal(AWR.fmtNumber(1234.5, 'en', 1), '1,234.5');
  assert.equal(AWR.fmtNumber(1234.5, 'es', 1), '1 234,5');
  assert.equal(AWR.fmtNumber(-2.04, 'en', 1), '−2.0');
  assert.equal(AWR.fmtNumber(-0.04, 'en', 1), '0.0');
  assert.equal(AWR.fmtPctNumber(0.123, 'en'), '12');
  assert.equal(AWR.fmtPctNumber(0.123, 'es', 1), '12,3');
  assert.equal(AWR.sig3(0.012345), '0.0123');
  assert.equal(AWR.sig3(123.456), '123');
  assert.equal(AWR.sig3(0), '0');
});

test('times are UTC and the weekday and month follow the language', () => {
  assert.equal(AWR.fmtValid('2026-12-15T00:00:00Z', 30, 'en'), 'Wed 16 Dec 06:00');
  assert.equal(AWR.fmtValid('2026-12-15T00:00:00Z', 30, 'es'), 'mié 16 dic 06:00');
  assert.equal(AWR.fmtDate('20261215'), '2026-12-15');
});

test('placeholders are filled and html is escaped', () => {
  assert.equal(AWR.fill('+{h} h, valid {time} UTC', { h: 24, time: 'x' }), '+24 h, valid x UTC');
  assert.equal(AWR.fill('{missing}', {}), '{missing}');
  assert.equal(AWR.esc('<a href="x">&\'</a>'), '&lt;a href=&quot;x&quot;&gt;&amp;&#39;&lt;/a&gt;');
});

// ---------------------------------------------------------------- the model switch and the seals
const block = { arms: ['A0', 'B', 'C'], served_arm: 'A0', default_arm: 'B' };
test('the model shown is always the default of the data: neither "compare with" nor a per-cell switch choose another', () => {
  assert.equal(AWR.shownArm(block), 'B');
  assert.equal(AWR.shownArm(block, 'default'), 'B');
  for (const old of ['new', 'A0', 'C']) assert.equal(AWR.shownArm(block, old), 'B', old); // arguments of older callers are not read
  assert.equal(AWR.shownArm(block, 'default', true), 'B'); // the "flipped" of f= is gone
  const noB = { arms: ['A0', 'C'], served_arm: 'A0', default_arm: 'A0' }; // LEMD fog: only the L1 model
  assert.equal(AWR.shownArm(noB), 'A0');
  assert.equal(AWR.shownArm(null), null);
  assert.equal(AWR.isFlipped, undefined);
  for (const link of ['#m=A0', '#m=C', '#m=new', '#f=LEMG%7Cfog', '#compare=C', '#f=GCXO%7Cwind,LEMG%7Cfog&m=A0']) {
    assert.deepEqual(AWR.parseHash(link), AWR.DEFAULTS, link);
  }
});

test('the model-switch table of a cell still names the other model (Verification and Scoreboard use it)', () => {
  assert.equal(AWR.switchArm(block), 'A0');
  assert.equal(AWR.switchArm({ arms: ['B', 'C'], served_arm: 'B', default_arm: 'B' }), 'C');
  assert.equal(AWR.switchArm({ arms: ['A0', 'B', 'C'], served_arm: 'A0', default_arm: 'C' }), 'B');
});

const cell = { cell: 'LEPA|wind', served_arm: 'A0', label_key: 'not_demonstrated', field1: 'no demostrada', posthoc: false,
  candidate: { arm: 'B', test: 'no demostrada', inference_sha256: 'a'.repeat(64) } };

test('the seal of the arm shown: served, candidate, reference', () => {
  assert.deepEqual(AWR.sealOf(cell, 'A0'), { kind: 'served', labelKey: 'not_demonstrated', variant: 'not_demonstrated', posthoc: false });
  assert.equal(AWR.sealOf(cell, 'B').kind, 'candidate');
  assert.equal(AWR.sealOf(cell, 'B').labelKey, 'not_demonstrated');
  assert.equal(AWR.sealOf(cell, 'C').kind, 'reference');
  assert.equal(AWR.sealOf(null, 'A0').labelKey, 'no_evidence');
  const demo = Object.assign({}, cell, { label_key: 'demonstrated', field1: 'demostrada (test cerrado)' });
  assert.equal(AWR.sealOf(demo, 'A0').variant, 'demonstrated_closed');
  // the model-switch table gives B its own seal where the cell has no candidate entry
  const opt = { arm: 'B', label_key: 'worse', field1: 'peor que la climatología' };
  assert.equal(AWR.sealOf(Object.assign({}, cell, { candidate: null }), 'B', opt).labelKey, 'worse');
});

test('the seal style: "not demonstrated" and "no evidence" are dashed, "n/r" is the dimmed one, climatology has no seal', () => {
  assert.equal(AWR.sealClass({ kind: 'served', labelKey: 'not_demonstrated' }), 'seal-not-demonstrated');
  assert.equal(AWR.sealClass({ kind: 'served', labelKey: 'no_evidence' }), 'seal-not-demonstrated');
  assert.equal(AWR.sealClass({ kind: 'served', labelKey: 'nr' }), 'seal-nr');
  assert.equal(AWR.sealClass({ kind: 'served', labelKey: 'demonstrated' }), 'seal-demonstrated');
  assert.equal(AWR.sealClass({ kind: 'reference' }), 'seal-ref');
});

test('the tile of a day comes from the file, or from the series by the same rule', () => {
  const leads = [9, 12, 24, 27, 48];
  const b = { p: { A0: [0.1, 0.3, 0.2, null, 0.5], C: [0.05, 0.05, 0.05, 0.05, 0.05] } };
  assert.deepEqual(AWR.tileOf(b, 'A0', 0, leads), { day: 0, max_p: 0.3, x_clim: 6 });
  assert.deepEqual(AWR.tileOf(b, 'A0', 1, leads), { day: 1, max_p: 0.2, x_clim: 4 });
  const withTiles = { p: b.p, tiles: { A0: [{ day: 0, max_p: 0.31, x_clim: 6.2, color: 'amber' }] } };
  assert.equal(AWR.tileOf(withTiles, 'A0', 0, leads).max_p, 0.31);
  assert.equal(AWR.tileOf({ p: { A0: 0.07, C: 0.035 } }, 'A0', 0).x_clim, 2); // fog: one night
  assert.equal(AWR.tileOf(null, 'A0', 0).max_p, null);
});

test('the hours of highest risk are UTC clock hours of the valid day, never "00:00 to 00:00"', () => {
  assert.deepEqual(AWR.windowParts([[9, 12]], 0), [{ a: '09', b: '12', single: false }]);
  assert.deepEqual(AWR.windowParts([[15, 15]], 0), [{ a: '15', b: '15', single: true }]);
  assert.deepEqual(AWR.windowParts([[33, 36], [45, 45]], 0), [{ a: '09', b: '12', single: false }, { a: '21', b: '21', single: true }]); // day 2
  assert.deepEqual(AWR.windowParts([[21, 27]], 0), [{ a: '21', b: '03', single: false }]); // across midnight
  assert.deepEqual(AWR.windowParts([[3, 6]], 12), [{ a: '15', b: '18', single: false }]); // a pass that is not at 00 UTC
  assert.deepEqual(AWR.windowParts(undefined, 0), []);
  assert.deepEqual(AWR.windowParts([], 0), []);
  assert.deepEqual(AWR.windowParts([[1]], 0), []); // malformed: no line
});

test('the long names of the URL are accepted: #lang=es&tab=route is #l=es&s=route', () => {
  const st = AWR.parseHash('#lang=es&tab=route&airport=GCLP&hour=36&compare=A0&from=LEMD&to=GCLP');
  assert.equal(st.lang, 'es'); assert.equal(st.screen, 'flight'); assert.equal(st.ap, 'GCLP'); assert.equal(st.h, 36); assert.equal(st.model, 'default'); // compare=A0 is ignored
  assert.equal(AWR.formatHash(st), 's=flight&ap=GCLP&h=36&l=es'); // what the page writes back; ``from`` and ``to`` belong to the route screen
  assert.deepEqual(AWR.parseHash('#s=route&l=es'), AWR.parseHash('#tab=route&lang=es'));
});

// ---------------------------------------------------------------- "<1 %" instead of a visible 0 %, and the 72 h film
test('a probability that rounds to zero is shown as "<1", never as 0; the exact value is for the tooltip', () => {
  assert.equal(AWR.fmtPctLabel(0.003, 'en', 0), '<1'); assert.equal(AWR.fmtPctLabel(0, 'es', 0), '<1'); assert.equal(AWR.fmtPctLabel(0.0049, 'es', 0), '<1');
  assert.equal(AWR.fmtPctLabel(0.005, 'en', 0), '1'); assert.equal(AWR.fmtPctLabel(0.23, 'en', 0), '23');
  assert.equal(AWR.fmtPctLabel(0.0004, 'es', 1), '<0,1'); assert.equal(AWR.fmtPctLabel(0.0123, 'es', 1), '1,2');
  assert.equal(AWR.fmtPctExact(0.003, 'es', 0), '0,30 %'); assert.equal(AWR.fmtPctExact(0.23, 'es', 0), '');
  assert.equal(AWR.fmtPctExact(0.00004, 'en', 0), '0.0040 %');
});

test('the film goes hour by hour, skips the hours with no product and stops at 72', () => {
  assert.equal(AWR.playNext(9, 72, 1, null), 10); assert.equal(AWR.playNext(71, 72, 1, null), 72); assert.equal(AWR.playNext(72, 72, 1, null), null);
  assert.equal(AWR.playNext(-1, 72, 1, (n) => n >= 9), 9); // starts at the first lead with a product
  assert.equal(AWR.playNext(20, 72, 3, null), 23); // reduced motion: jumps
  assert.equal(AWR.playNext(70, 72, 1, (n) => n < 70), null);
});

// ---------------------------------------------------------------- the badge of the experimental layers
test('only icing and turbulence carry the «Experimental over Spain» badge', () => {
  assert.deepEqual(AWR.EXPERIMENTAL_RISKS, ['icing', 'turbulence']);
  for (const risk of ['wind', 'fog', 'contrails', undefined]) assert.equal(AWR.expBadge(risk), null);
});

// ---------------------------------------------------------------- the saved example (<html data-static>)
test('the static flag opens every cell on the new model B, except a cell that opens on climatology; the live panel keeps the default of its data', () => {
  const blockA0 = { default_arm: 'A0', arms: ['A0', 'B', 'C'] }, blockC = { default_arm: 'C', arms: ['A0', 'B', 'C'] };
  const blockNoB = { default_arm: 'A0', arms: ['A0', 'C'] }, blockB = { default_arm: 'B', arms: ['A0', 'B', 'C'] };
  assert.deepEqual([blockA0, blockC, blockNoB, blockB].map((b) => AWR.shownArm(b)), ['A0', 'C', 'A0', 'B']); // live: switch.json default as written in the day
  const prev = global.document;
  global.document = { documentElement: { getAttribute: (k) => (k === 'data-static' ? '2026-12-09' : null) } };
  try {
    assert.equal(AWR.staticDay(), '2026-12-09');
    assert.deepEqual([blockA0, blockC, blockNoB, blockB].map((b) => AWR.shownArm(b)), ['B', 'C', 'A0', 'B']); // static: B, C stays C, no B stays as it is
  } finally {
    if (prev === undefined) delete global.document; else global.document = prev;
  }
  assert.equal(AWR.staticDay(), null);
  assert.deepEqual([blockA0, blockC].map((b) => AWR.shownArm(b)), ['A0', 'C']);
});

test('a merged screen name given to setState becomes the screen that carries it, with its part', () => {
  assert.deepEqual(AWR.resolveLegacy({ screen: 'verification' }), { screen: 'works', part: 'res' });
  assert.deepEqual(AWR.resolveLegacy({ screen: 'how', h: 3 }), { screen: 'works', part: 'how', h: 3 });
  assert.deepEqual(AWR.resolveLegacy({ screen: 'enroute' }), { screen: 'flight', part: 'map' });
  assert.deepEqual(AWR.resolveLegacy({ screen: 'route' }), { screen: 'flight', part: null });
  assert.deepEqual(AWR.resolveLegacy({ screen: 'summary' }), { screen: 'summary' });
  assert.deepEqual(AWR.resolveLegacy({ h: 30 }), { h: 30 });
});
