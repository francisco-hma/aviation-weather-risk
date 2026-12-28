// The 0-6 h block of the Summary tab (summary.js, AWR.nowSummarySection) on a stub of the DOM: nothing is computed, all literal.
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs'), vm = require('node:vm'), path = require('node:path');

const make = (tag, attrs, kids) => {
  const el = { tag, attrs: { ...attrs }, kids: [] };
  el.append = (...k) => el.kids.push(...k.flat(Infinity).filter((x) => x !== null && x !== undefined && x !== false));
  el.appendChild = (k) => el.append(k);
  el.setAttribute = (k, v) => { el.attrs[k] = v; };
  el.addEventListener = () => {};
  el.append(...kids);
  return el;
};

function render(data) {
  const AWR = {
    data: data === undefined ? {} : { 'static/nowverif': data }, registerScreen: () => {}, staticDay: () => null, publicCopy: () => null,
    h: (tag, attrs, ...kids) => make(tag, attrs, kids), t: (k, p) => (p ? `${k}:${Object.values(p).join(',')}` : k), num: (v, d) => v.toFixed(d),
  };
  const document = { createElementNS: (ns, tag) => make(tag, {}, []), createTextNode: (s) => s };
  const context = { window: { AWR }, document };
  for (const f of ['nowverif.js', 'summary.js']) vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../awr/panel/web/js', f), 'utf8'), context);
  const section = AWR.nowSummarySection();
  const texts = [];
  const walk = (el) => {
    if (typeof el === 'string') { texts.push(el); return; }
    if (el.attrs.text !== undefined) texts.push(String(el.attrs.text));
    el.kids.forEach(walk);
  };
  if (section) walk(section);
  return { section, texts };
}

const P = (id, hazard, comparator, est) => ({ contrast_id: id, hazard, comparator, estimate: est, ci_lo: est - 0.001, ci_hi: est + 0.001, p_adj: 0.0006, n_cases: 10, verdict: 'demostrado', verdict_14d: 'n/r', airports: '' });
const OPENED = {
  state: 'opened',
  principal: [P('H1', 'wind', 'P', -0.0102381), P('H2', 'wind', 'D_B', -0.02), P('H3', 'wind', 'D_A0', -0.03), P('H4', 'fog', 'P', -0.04), P('H5', 'fog', 'D_B', -0.05), P('H6', 'fog', 'D_A0', -0.06)],
  success: {
    wind: { reading: 'success', bss_vs_P: 0.2904049, against_P: 'demostrado', against_rival: 'peor', rival: 'D_B' },
    fog: { reading: 'partial', bss_vs_P: 0.0607962, against_P: 'no demostrado', against_rival: 'demostrado', rival: 'D_B' },
  },
};

test('opened: both readings and the six contrasts, with the figures of the block as they are', () => {
  const { section, texts } = render(OPENED);
  assert.strictEqual(section.attrs['data-state'], 'opened');
  for (const id of ['H1', 'H2', 'H3', 'H4', 'H5', 'H6']) assert.ok(texts.some((s) => s.startsWith(id + ' · ')), id);
  for (const want of ['-0.01024', '-0.01124 … -0.00924', '0.0006', '-0.06000', 'nowcast.label.test', 'nowcast.label.research', 'summary.nowcast.open']) assert.ok(texts.includes(want), `${want} in ${JSON.stringify(texts)}`);
  const wind = texts.find((s) => s.startsWith('risk.wind: nowverif.success.success'));
  assert.ok(wind && wind.includes('0.290') && wind.includes('nowverif.verdict.demonstrated') && wind.includes('nowverif.verdict.worse'), wind);
  const fog = texts.find((s) => s.startsWith('risk.fog: nowverif.success.partial'));
  assert.ok(fog && fog.includes('0.061') && fog.includes('nowverif.verdict.not_demonstrated'), fog);
});

test('opened: no figure is computed, every number in the section is one of the block (formatted)', () => {
  const { texts } = render(OPENED);
  const allowed = new Set(['0.290', '0.061', '0.0006']);
  for (const r of OPENED.principal) for (const v of [r.estimate, r.ci_lo, r.ci_hi]) allowed.add(v.toFixed(5));
  const nums = texts.flatMap((s) => s.match(/-?\d+\.\d+/g) || []);
  assert.ok(nums.length >= 20);
  for (const n of nums) assert.ok(allowed.has(n), `${n} is not in the block`);
});

test('pending shows only the pending label; unavailable a neutral notice', () => {
  assert.deepStrictEqual(render({ state: 'pending' }).texts, ['summary.nowcast.title', 'nowcast.label.pending']);
  assert.deepStrictEqual(render({ state: 'unavailable' }).texts, ['summary.nowcast.title', 'summary.nowcast.unavailable']);
});

test('another state or no block: nothing is drawn and nothing fails', () => {
  assert.strictEqual(render(undefined).section, null);
  assert.strictEqual(render({ state: 'weird' }).section, null);
  assert.strictEqual(render(null).section, null);
});

test('the flight into an airport opens its screen only if the Summary and its map are still the ones that took off', () => {
  const AWR = { data: {}, registerScreen: () => {}, staticDay: () => null, publicCopy: () => null, h: () => null, t: (k) => k };
  const context = { window: { AWR }, document: { createElementNS: () => ({}), createTextNode: (s) => s } };
  for (const f of ['nowverif.js', 'summary.js']) vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../awr/panel/web/js', f), 'utf8'), context);
  const map = {};
  assert.equal(AWR.flightStillWanted('summary', map, map), true);
  assert.equal(AWR.flightStillWanted('flight', map, map), false); // the user left the Summary
  assert.equal(AWR.flightStillWanted('summary', map, {}), false); // the map was rebuilt
  assert.equal(AWR.flightStillWanted('summary', map, null), false); // the map was destroyed
  assert.equal(AWR.flightStillWanted('summary', null, null), false);
});
