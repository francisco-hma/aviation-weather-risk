// The pure half of nowverif.js: synthetic figures, no DOM.
const test = require('node:test');
const assert = require('node:assert');
const N = require('../../awr/panel/web/js/nowverif.js');

const star = (series, lead, v) => ({ hazard: 'wind', series, lead, n_cases: 10, bss_vs_C: v });
const rel = (series, lo, hi, n, p, o) => ({ hazard: 'wind', series, bin_lo: lo, bin_hi: hi, n, p_mean: p, o_freq: o, ci_lo: o === null ? null : 0, ci_hi: o === null ? null : 0.5 });
const DATA = {
  state: 'opened',
  star: [star('N', 2, 0.1), star('N', 1, 0.3), star('P', 1, -0.4), { ...star('D_B', 1, null) }],
  crossing: { wind: 3, fog: null },
  reliability: [rel('N', 0, 0.001, 4, 0.00001, 0), rel('N', 0.1, 0.3, 5, 0.2, 0.4), rel('N', 0.3, 1, 0, null, null), rel('C', 0.01, 0.03, 2, 0.02, 0.5)],
};

test('the star figure: one line per series in the order of the protocol, by lead, with the missing values left out', () => {
  const s = N.star(DATA, 'wind');
  assert.deepStrictEqual(s.series.map((x) => x.id), ['P', 'N']);
  assert.deepStrictEqual(s.series[1].points.map((p) => [p.lead, p.v]), [[1, 0.3], [2, 0.1]]);
  assert.ok(s.lo <= -0.4 && s.hi >= 0.3);
  assert.strictEqual(s.crossing, 3);
});

test('the zero line is always inside the star figure', () => {
  const s = N.star({ star: [star('N', 1, 0.5)], crossing: {} }, 'wind');
  assert.ok(s.lo <= 0 && s.hi >= 0.5);
  assert.deepStrictEqual(N.star({ star: [], crossing: {} }, 'fog').series, []);
});

test('the crossing: a lead, none up to 6 h, or no daily model to compare', () => {
  const both = { star: [star('P', 1, 0), star('D_B', 1, 0)], crossing: { wind: null } };
  assert.strictEqual(N.crossing(both, 'wind'), 'never');
  assert.strictEqual(N.crossing({ ...both, crossing: { wind: 4 } }, 'wind'), 4);
  assert.strictEqual(N.crossing({ star: [star('P', 1, 0)], crossing: { wind: null } }, 'wind'), null);
});

test('the logarithmic scale: one decade is a quarter of the axis, and what is under the floor sits on it', () => {
  assert.strictEqual(N.logPos(1), 1);
  assert.ok(Math.abs(N.logPos(0.01) - 0.5) < 1e-12);
  assert.strictEqual(N.logPos(1e-4), 0);
  assert.strictEqual(N.logPos(0), 0);
  assert.strictEqual(N.logPos(0.00001), 0);
});

test('the reliability points: empty bins have none, and an observed frequency of zero is marked', () => {
  const pts = N.relPoints(DATA, 'wind', 'N');
  assert.strictEqual(pts.length, 2);
  assert.deepStrictEqual([pts[0].x, pts[0].y, pts[0].floor], [0.00001, 0, true]);
  assert.deepStrictEqual([pts[1].x, pts[1].y, pts[1].floor, pts[1].bin], [0.2, 0.4, false, [0.1, 0.3]]);
  assert.deepStrictEqual(N.relSeries(DATA, 'wind'), ['N', 'C']);
});

// ------------------------------------------------------------------ the section, on a stub of the DOM (no browser)
function render(data) {
  const fs = require('node:fs'), vm = require('node:vm'), path = require('node:path');
  const make = (tag, attrs, kids) => {
    const el = { tag, attrs: { ...attrs }, kids: [] };
    el.append = (...k) => el.kids.push(...k.flat(Infinity).filter((x) => x !== null && x !== undefined && x !== false));
    el.appendChild = (k) => el.append(k);
    el.replaceChildren = (...k) => { el.kids = []; el.append(...k); };
    el.setAttribute = (k, v) => { el.attrs[k] = v; };
    el.addEventListener = () => {};
    el.append(...kids);
    return el;
  };
  const AWR = {
    data: { 'static/nowverif': data }, perf: { logBar: () => 0.5 }, staticDay: () => null, publicCopy: () => null,
    h: (tag, attrs, ...kids) => make(tag, attrs, kids), t: (k, p) => (p ? `${k}:${Object.values(p).join(',')}` : k), num: (v, d) => v.toFixed(d),
  };
  const document = { createElementNS: (ns, tag) => make(tag, {}, []), createTextNode: (s) => s };
  const context = { window: { AWR }, document };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../../awr/panel/web/js/nowverif.js'), 'utf8'), context);
  const section = AWR.nowVerifSection();
  const texts = [];
  const walk = (el) => {
    if (typeof el === 'string') { texts.push(el); return; }
    if (el.attrs.text !== undefined) texts.push(String(el.attrs.text));
    el.kids.forEach(walk);
  };
  walk(section);
  return { section, texts };
}

test('before the opening the section says so and holds no figure', () => {
  const { texts } = render({ state: 'pending' });
  assert.deepStrictEqual(texts, ['nowverif.title', 'nowcast.label.pending', 'nowverif.pending']);
  assert.deepStrictEqual(render({ state: 'unavailable' }).texts, ['nowverif.title', 'nowverif.unavailable']);
});

test('after the opening the section writes the figures of the file', () => {
  const { texts } = render({
    ...DATA, state: 'opened',
    principal: [{ contrast_id: 'H1', hazard: 'wind', comparator: 'P', estimate: -0.00123, ci_lo: -0.002, ci_hi: -0.0004, p_adj: 0.0123, n_cases: 77, verdict: 'demostrado', verdict_14d: 'n/r', airports: 'LEAL,LEBL' }],
    success: { wind: { reading: 'success', bss_vs_P: 0.0456, rival: 'D_A0' } },
    metrics: [{ hazard: 'wind', series: 'N', reference: 'P', n_cases: 77, brier: 0.01234, brier_reference: 0.02, bss: 0.383 }],
    scores: [{ hazard: 'wind', series: 'N', n_cases: 77, reliability_term: 0.000012, auc: 0.912, auc_ci_lo: 0.9, auc_ci_hi: 0.92, pod: 0.5, far: null, csi: 0.25 }],
    airports: [{ hazard: 'wind', icao: 'LEAL', events: 9, event_share: 0.25, brier_share: 0.5 }],
    coverage: { columns: ['contrast_id', 'hazard', 'lead', 'version', 'n_cases', 'n_model', 'n_comparator', 'n_paired'], rows: [['H1<b>', 'wind', 4, '50r1', 901, 902, 903, 899]] },
  });
  for (const want of ['-0.00123', '-0.00200 … -0.00040', '0.0123', 'nowverif.verdict.demonstrated', 'nowverif.verdict.nr', 'LEAL, LEBL', '0.01234', '0.912', '25.0 %', 'nowverif.crossing:3']) {
    assert.ok(texts.includes(want), `${want} in ${JSON.stringify(texts)}`);
  }
  assert.ok(texts.some((s) => s.includes('0.046') && s.includes('nowverif.earlier_headline')));
  const at = texts.indexOf('H1<b> · risk.wind'); // written as text, never as markup
  assert.ok(at > 0, JSON.stringify(texts));
  assert.deepStrictEqual(texts.slice(at, at + 7), ['H1<b> · risk.wind', '+4', '50r1', '901', '902', '903', '899']);
});
