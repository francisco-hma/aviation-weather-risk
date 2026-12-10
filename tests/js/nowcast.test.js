// Phase 8, task T14: the pure half of web/js/nowcast.js (plan 8.1 and 8.3).  Run: node --test tests/js/nowcast.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const JS = path.resolve(__dirname, '..', '..', 'awr', 'panel', 'web', 'js');
const AWR = require(path.join(JS, 'core.js'));
const nc = require(path.join(JS, 'nowcast.js'));

const HOUR = 3600000, MIN = 60000;
const ms = (iso) => Date.parse(iso);
const iso = (t) => new Date(t).toISOString().replace('.000Z', 'Z');
const hm = (t) => iso(t).slice(11, 16);

/** An emission at ``t0`` with a daily line from the hour of t0 for ``hours`` hours; ``edit`` changes it. */
function payload(t0, { hours = 60, run = null, nowcast = () => 0.2, daily = () => 0.05 } = {}) {
  const start = Math.floor(ms(t0) / HOUR) * HOUR;
  const hs = Array.from({ length: hours }, (_, i) => start + i * HOUR);
  const cells = [1, 2, 3, 4, 5, 6].map((k) => {
    const p = nowcast(k);
    return p === null ? null : { valid: iso(ms(t0) + k * HOUR), p, served: 'N', x_clim: 2 };
  });
  return {
    t0, airports: { LEBL: { wind: cells, fog: cells } },
    line: { runs: { wind: run || iso(start), fog: run || iso(start) }, hours: hs.map(iso), series: { LEBL: { wind: hs.map(daily), fog: hs.map(daily) } } },
  };
}

test('the age of the data turns amber after 45 min and red after 90 min', () => {
  assert.equal(nc.freshness(45), 'fresh');
  assert.equal(nc.freshness(45.1), 'amber');
  assert.equal(nc.freshness(90), 'amber');
  assert.equal(nc.freshness(90.1), 'red');
  const p = payload('2027-01-12T09:20:00Z');
  for (const [after, level] of [[30, 'fresh'], [60, 'amber'], [95, 'red']]) {
    const m = nc.line(p, 'LEBL', 'wind', ms(p.t0) + after * MIN);
    assert.equal(m.level, level);
    assert.equal(m.age, after);
  }
});

test('fresh: the nowcast at t0+1..t0+6, the daily model only after the last of them, never both', () => {
  const p = payload('2027-01-12T09:20:00Z');
  const m = nc.line(p, 'LEBL', 'wind', ms('2027-01-12T09:40:00Z'));
  assert.deepEqual(m.nowcast.map((x) => hm(x.t)), ['10:20', '11:20', '12:20', '13:20', '14:20', '15:20']);
  assert.equal(hm(m.splice), '15:20');
  assert.equal(hm(m.daily[0].t), '16:00');
  assert.ok(m.daily.every((x) => x.t > m.splice));
  assert.equal(m.dim, false);
  assert.equal(iso(m.end), '2027-01-14T20:00:00Z'); // as far as the daily run goes
});

test('the slider starts at the hour of the browser clock and past hours are marked as past', () => {
  const p = payload('2027-01-12T09:20:00Z');
  const m = nc.line(p, 'LEBL', 'wind', ms('2027-01-12T10:40:00Z'));
  assert.deepEqual(m.nowcast.map((x) => x.past), [true, false, false, false, false, false]);
  assert.equal(iso(m.stops[0]), '2027-01-12T10:00:00Z'); // the hour of the clock
  assert.equal(m.stops[m.stops.length - 1], m.end);
  assert.equal(nc.stopAt(m, null), m.stops[0]);
  assert.equal(nc.stopAt(m, m.stops[3]), m.stops[3]);
  assert.equal(nc.stopAt(m, ms('2027-01-12T01:00:00Z')), m.stops[0]); // a stored hour that has gone by
});

for (const [minute, clock, first, past] of [['20', '22:40', '22:20', true], ['50', '22:40', '22:50', false]]) {
  test(`emission at minute ${minute}: hourly positions from the hour of the clock to the end of the daily run`, () => {
    const p = payload(`2027-01-12T21:${minute}:00Z`, { hours: 30 });
    const m = nc.line(p, 'LEBL', 'wind', ms(`2027-01-12T${clock}:00Z`));
    assert.equal(iso(m.stops[0]), '2027-01-12T22:00:00Z');
    assert.equal(nc.stopAt(m, null), m.stops[0]);
    assert.equal(iso(m.stops[m.stops.length - 1]), p.line.hours[p.line.hours.length - 1]);
    assert.ok(m.stops.every((t, i) => t % HOUR === 0 && (i === 0 || t - m.stops[i - 1] === HOUR)));
    // the nowcast keeps its absolute time inside the hour of the position
    const at = nc.valuesAt(m, m.stops[0]);
    assert.equal(hm(at.nowcast.t), first);
    assert.equal(at.nowcast.past, past);
    assert.equal(at.daily, null); // before the splice the daily model is not drawn
    // t0+6 h is in the position of its hour, and the daily model starts in the next one
    const sixth = nc.valuesAt(m, ms('2027-01-13T03:00:00Z'));
    assert.equal(hm(sixth.nowcast.t), `03:${minute}`);
    assert.equal(sixth.daily, null);
    const after = nc.valuesAt(m, ms('2027-01-13T04:00:00Z'));
    assert.equal(after.nowcast, null);
    assert.equal(after.daily.p, 0.05);
  });
}

test('an emission 5 h old: mostly past, red, dimmed, and the daily model is under it', () => {
  const p = payload('2027-01-12T09:20:00Z');
  const m = nc.line(p, 'LEBL', 'wind', ms('2027-01-12T14:20:00Z'));
  assert.equal(m.level, 'red');
  assert.equal(m.dim, true);
  assert.deepEqual(m.nowcast.map((x) => x.past), [true, true, true, true, false, false]);
  assert.equal(hm(m.daily[0].t), '09:00');
  assert.ok(m.daily.some((x) => x.t < m.splice));
  const both = nc.valuesAt(m, ms('2027-01-12T15:00:00Z'));
  assert.equal(hm(both.nowcast.t), '15:20');
  assert.equal(hm(both.daily.t), '15:00');
  // the two parts keep their own values: no blend
  assert.ok(m.nowcast.every((x) => x.p === 0.2) && m.daily.every((x) => x.p === 0.05));
});

test('an emission older than everything it holds leaves no stop', () => {
  const m = nc.line(payload('2027-01-12T09:20:00Z', { hours: 10 }), 'LEBL', 'wind', ms('2027-01-14T00:00:00Z'));
  assert.deepEqual(m.stops, []);
  assert.equal(nc.stopAt(m, null), null);
});

test('across midnight the hours stay absolute and in order', () => {
  const p = payload('2027-01-12T21:20:00Z');
  const m = nc.line(p, 'LEBL', 'fog', ms('2027-01-12T22:40:00Z'));
  assert.equal(iso(m.nowcast[2].t), '2027-01-13T00:20:00Z');
  assert.equal(iso(m.stops[0]), '2027-01-12T22:00:00Z');
  assert.equal(iso(nc.valuesAt(m, ms('2027-01-13T00:00:00Z')).nowcast.t), '2027-01-13T00:20:00Z');
  assert.ok(m.stops.every((t, i) => i === 0 || t > m.stops[i - 1]));
  assert.equal(nc.segments(m.nowcast).length, 1);
});

test('a new daily run changes where the line ends and what it says of the run', () => {
  const now = ms('2027-01-13T00:30:00Z');
  const old = nc.line(payload('2027-01-12T23:50:00Z', { hours: 40, run: '2027-01-12T00:00:00Z' }), 'LEBL', 'wind', now);
  const next = nc.line(payload('2027-01-13T00:20:00Z', { hours: 70, run: '2027-01-13T00:00:00Z' }), 'LEBL', 'wind', now);
  assert.equal(old.run, '2027-01-12T00:00:00Z');
  assert.equal(next.run, '2027-01-13T00:00:00Z');
  assert.ok(next.end > old.end);
});

test('fog by day: the hours with no value are gaps, never bridged', () => {
  const night = (_, i) => { const h = (9 + i) % 24; return h <= 12 ? 0.1 : null; };
  const m = nc.line(payload('2027-01-12T09:20:00Z', { daily: night }), 'LEBL', 'fog', ms('2027-01-12T09:30:00Z'));
  const runs = nc.segments(m.daily);
  assert.ok(runs.length >= 2);
  for (const run of runs) {
    assert.ok(run.every((x) => new Date(x.t).getUTCHours() <= 12 && x.p === 0.1));
    assert.ok(run.every((x, i) => i === 0 || x.t - run[i - 1].t === HOUR));
  }
  assert.ok(m.stops.includes(ms('2027-01-12T18:00:00Z'))); // the gap is an hour of the slider, with no value
  assert.equal(nc.valuesAt(m, ms('2027-01-12T18:00:00Z')).daily.p, null);
});

test('a missing lead is a gap of the nowcast and the daily model does not fill it', () => {
  const p = payload('2027-01-12T09:20:00Z', { nowcast: (k) => (k === 3 || k === 6 ? null : 0.2) });
  const m = nc.line(p, 'LEBL', 'wind', ms('2027-01-12T09:30:00Z'));
  assert.deepEqual(m.nowcast.map((x) => x.p), [0.2, 0.2, null, 0.2, 0.2, null]);
  assert.deepEqual(nc.segments(m.nowcast).map((r) => r.length), [2, 2]);
  assert.equal(hm(m.splice), '15:20'); // the splice stays at t0+6 h
  assert.equal(hm(m.daily[0].t), '16:00');
});

test('without a daily line there is only the nowcast', () => {
  const p = Object.assign(payload('2027-01-12T09:20:00Z'), { line: null });
  const m = nc.line(p, 'LEBL', 'wind', ms('2027-01-12T09:30:00Z'));
  assert.deepEqual(m.daily, []);
  assert.equal(m.run, null);
  assert.equal(hm(m.end), '15:20');
  assert.equal(hm(m.stops[m.stops.length - 1]), '15:00');
});

// --------------------------------------------------------------------------- reload (plan 8.3)
function harness() {
  const timers = new Map();
  let next = 1;
  const w = { loads: [], reloads: 0, ticks: 0, now: ms('2027-01-12T09:30:00Z'), t0: ms('2027-01-12T09:20:00Z') };
  w.env = {
    setInterval: (fn, every) => { timers.set(next, { fn, every }); return next++; },
    clearInterval: (id) => timers.delete(id),
    insert: (url) => new Promise((resolve, reject) => w.loads.push({ url, resolve, reject })),
    now: () => w.now,
    t0: () => w.t0,
    paint: () => { w.ticks += 1; },
    reloadPage: () => { w.reloads += 1; },
  };
  w.timers = () => [...timers.values()].map((t) => t.every).sort((a, b) => a - b);
  w.fire = (every) => { for (const t of [...timers.values()]) if (t.every === every) t.fn(); };
  w.settle = () => new Promise((r) => setImmediate(r));
  return w;
}

test('latest.js is inserted again at once and every 60 s with a new ?v=', async () => {
  const w = harness();
  const r = nc.reloader(w.env);
  r.start();
  w.loads[0].resolve();
  await w.settle();
  w.now += 60000;
  w.fire(60000);
  assert.equal(w.loads.length, 2);
  assert.match(w.loads[0].url, /^data\/nowcast\/latest\.js\?v=\d+$/);
  assert.notEqual(w.loads[0].url, w.loads[1].url);
  assert.deepEqual(w.timers(), [60000]);
  r.stop();
  assert.deepEqual(w.timers(), []);
});

test('if the script fails the page reloads every 5 min, and stops doing so when it loads again', async () => {
  const w = harness();
  const r = nc.reloader(w.env);
  r.start();
  w.loads[0].reject(new Error('blocked'));
  await w.settle();
  assert.deepEqual(w.timers(), [60000, 300000]);
  w.fire(300000);
  assert.equal(w.reloads, 1);
  w.fire(60000);
  w.loads[1].resolve();
  await w.settle();
  assert.deepEqual(w.timers(), [60000]);
  r.stop();
});

test('a script that loads but never brings newer data (a cache) also ends in a page reload', async () => {
  const w = harness();
  const r = nc.reloader(w.env);
  w.now = w.t0 + 46 * MIN;
  r.start();
  w.loads[0].resolve();
  await w.settle();
  assert.deepEqual(w.timers(), [60000, 300000]);
  r.stop();
  assert.deepEqual(w.timers(), []);
});

test('the chosen hour travels in the # so that a page reload keeps it', () => {
  const st = AWR.parseHash('#s=nowcast&ap=GCLP&r=fog&nh=20270112T1620');
  assert.equal(st.screen, 'nowcast');
  assert.equal(st.at, '20270112T1620');
  assert.equal(AWR.formatHash(st), 's=nowcast&ap=GCLP&r=fog&nh=20270112T1620');
  assert.equal(AWR.parseHash('#nh=tomorrow').at, undefined);
  assert.equal(nc.stampMs('20270112T1620'), ms('2027-01-12T16:20:00Z'));
  assert.equal(nc.stamp(ms('2027-01-12T16:20:00Z')), '20270112T1620');
});

test('an EUMETView image is credited with a translated text and the year of its scan', () => {
  const image = { source: 'eumetview', slot_end: '2027-01-12T09:12:30Z', attribution: 'EUMETSAT, CC BY 4.0' };
  assert.deepEqual(nc.credit(image), { key: 'nowcast.credit.eumetview', params: { year: '2027' } });
  assert.deepEqual(nc.credit({ ...image, source: 'clm_cth' }), { text: 'EUMETSAT, CC BY 4.0' });
});

test('the 6 h picture: axis top, peak, trend and the climatological frequency behind each value', () => {
  const pt = (lead, p, x) => ({ lead, t: lead * HOUR, p, x_clim: x });
  const m = nc.profile([pt(1, 0.02, 2), pt(2, 0.05, 2.5), pt(3, null, null), pt(4, 0.11, 0.8), pt(5, 0.11, 1), pt(6, 0, 0)]);
  assert.equal(m.top, 0.2);
  assert.deepEqual([m.peak.lead, m.peak.p], [4, 0.11]); // the earliest of equal peaks
  assert.equal(m.trend, 'down'); // first 2 % against last 0 %: falls by 2 points
  // the 13.75 % mark of lead 4 is under the 20 % top; a mark above the axis would be dropped
  assert.deepEqual(m.clim.map((v) => (v === null ? null : Math.round(v * 1e4) / 1e4)), [0.01, 0.02, null, 0.1375, 0.11, null]);
  assert.equal(nc.profile([pt(1, 0.02, 0.1)]).clim[0], null);
  assert.equal(nc.profile([pt(1, 0.02, 1), pt(2, 0.025, 1)]).trend, 'flat');
  assert.equal(nc.profile([pt(1, 0.02, 1), pt(2, 0.04, 1)]).trend, 'up');
  const none = nc.profile([pt(1, null, null)]);
  assert.deepEqual([none.peak, none.trend, none.top], [null, null, 0.1]);
});

test('the freshness gauge fills to the 90 min expiry and says how long is left', () => {
  assert.deepEqual(nc.gauge(0), { pct: 0, left: 90, level: 'fresh' });
  assert.deepEqual(nc.gauge(45), { pct: 50, left: 45, level: 'fresh' });
  const late = nc.gauge(72.5);
  assert.equal(late.left, 18);
  assert.equal(late.level, 'amber');
  assert.deepEqual(nc.gauge(120), { pct: 100, left: 0, level: 'red' });
  assert.equal(nc.gauge(-5).pct, 0);
});
