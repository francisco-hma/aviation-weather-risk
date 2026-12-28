// Phase 7 panel, task T10: the plain-language comparison of the models (web/js/compare.js, pure half).  node --test tests/js/compare.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const JS = path.resolve(__dirname, '..', '..', 'awr', 'panel', 'web', 'js');
require(path.join(JS, 'core.js'));
const C = require(path.join(JS, 'compare.js'));
const cell = (figs) => ({ figures: Object.entries(figs).map(([name, value]) => ({ name, value })) });
const num = (v, d) => v.toFixed(d);
const dev = { vsPrev: { p: 21.52, n: 7892, period: '2023-2024', note: 'dev' } };
const keys = (k, p) => `${k}${p ? '|' + JSON.stringify(p) : ''}`;

test('the BSS with its interval is "X % less error"; B-L0 is against the phase-2 reference', () => {
  const l = C.lines(cell({ 'B-C.bss': 0.2704, 'B-C.bss_lo': 0.19, 'B-C.bss_hi': 0.34, 'B-L0.bss': 0.12, 'B-L0.bss_lo': 0.09, 'B-L0.bss_hi': 0.15 }));
  assert.equal(l.vsC.kind, 'bss'); assert.ok(Math.abs(l.vsC.p - 27.04) < 1e-9); assert.ok(Math.abs(l.vsC.lo - 19) < 1e-9);
  assert.equal(l.vsPrev.ref, 'L0');
  assert.equal(C.text(l.vsC, keys, num), 'cmp.src_closed: cmp.less_ci|{"p":"27","lo":"19","hi":"34"}');
});

test('a negative skill is "more error", never hidden', () => {
  const l = C.lines(cell({ 'B-C.bss': -0.05, 'B-C.bss_lo': -0.1, 'B-C.bss_hi': 0.0 }));
  assert.match(C.text(l.vsC, keys, num), /cmp\.more_ci/);
});

test('closed-test cells have a difference of Brier with its interval, and the pair of skills against the previous model', () => {
  const l = C.lines(cell({ 'B-C.estimate': -0.047, 'B-C.ci_lo': -0.0585, 'B-C.ci_hi': -0.0362, 'B-A0.estimate': -0.0105, 'B-A0.ci_lo': -0.0141, 'B-A0.ci_hi': -0.0072, 'B-A0.bss_B': 0.492, 'B-A0.bss_A0': 0.383 }));
  assert.equal(l.vsC.kind, 'point'); assert.equal(l.vsC.delta.est, -0.047); // the single skill figure of B, with the difference of Brier and its interval beside it
  assert.equal(C.lines(cell({ 'B-C.estimate': -0.047, 'B-C.ci_lo': -0.06, 'B-C.ci_hi': -0.03 })).vsC.kind, 'delta');
  assert.equal(l.vsPrev.kind, 'delta'); assert.deepEqual([Math.round(l.vsPrev.pair.b), Math.round(l.vsPrev.pair.a0)], [49, 38]);
  assert.equal(C.text(l.vsPrev, keys, num), 'cmp.src_closed: cmp.no_pct'); // a difference in Brier only: no percentage to write
  assert.match(C.tip(l.vsPrev, keys, num, ''), /cmp\.delta/);
});

test('one figure without interval is a point; without any figure the line says pending, and no number is made up', () => {
  const p = C.lines(cell({ 'B-A0.bss_B': 0.5 }));
  assert.equal(p.vsC.kind, 'point');
  assert.equal(C.text(p.vsC, keys, num), 'cmp.src_closed: cmp.less|{"p":"50","lo":"","hi":""}');
  const none = C.lines(cell({ 'A0-C.estimate': 0.01, 'A0-C.n_cases': 100 })); // only the previous model's own figures: nothing about B
  assert.deepEqual([none.vsC.kind, none.vsPrev.kind, none.vsC.source], ['none', 'none', 'none']);
  assert.equal(C.text(none.vsC, keys, num), 'cmp.no_dev');
  assert.equal(C.lines({}).vsC.kind, 'none');
});

test('the best measure there is, with where it comes from: closed test, then procedure development, then validation, else "no development measure"', () => {
  const closed = { evidence: [{ contrast: 'B-C', kind: 'closed_test', verdict: 'demostrada', n_cases: 15349, n_events: 589 }], figures: [{ name: 'B-C.bss', value: 0.3 }, { name: 'B-C.bss_lo', value: 0.2 }, { name: 'B-C.bss_hi', value: 0.4 }] };
  assert.equal(C.lines(closed, dev).vsC.source, 'closed');
  assert.equal(C.lines(closed).vsC.inconclusive, false);
  const proc = { evidence: [{ contrast: 'B-C', kind: 'procedure_test', verdict: 'demostrada', phase: 2, years: '2022-2026', n_cases: 24065, n_events: 5054 }], figures: closed.figures };
  assert.equal(C.lines(proc).vsC.source, 'procedure');
  assert.equal(C.text(C.lines(proc).vsC, keys, num), 'cmp.src_proc|{"phase":2,"years":"2022-2026"}: cmp.less_ci|{"p":"30","lo":"20","hi":"40"}');
  const weak = { evidence: [{ contrast: 'B-C', kind: 'closed_test', verdict: 'n/r' }], figures: closed.figures };
  assert.equal(C.lines(weak).vsC.inconclusive, true); // "no concluyente" next to the figure
  assert.match(C.text(C.lines(weak).vsC, keys, num), /cmp\.inconclusive/);
  const d = C.lines({ evidence: [], figures: [] }, dev);
  assert.deepEqual([d.vsC.source, d.vsPrev.source, d.vsPrev.period, d.vsPrev.n], ['none', 'dev', '2023-2024', 7892]);
  assert.match(C.text(d.vsPrev, keys, num), /^cmp\.src_dev\|\{"period":"2023-2024"\}: cmp\.less\|\{"p":"22"/);
  assert.match(C.tip(d.vsPrev, keys, num, ''), /cmp\.tip_period.*cmp\.tip_cases/);
  const ci0 = C.lines({}, { vsC: { p: 0.36, lo: -10.6, hi: 5.5, period: '2025-2026', n: 699, events: 6 } });
  assert.equal(ci0.vsC.inconclusive, true); // the interval includes 0
});

test('the real seals file: every number of the text is a figure of the file', { skip: !fs.existsSync(path.resolve(__dirname, '..', '..', 'results', 'phase7', 'panel', 'seals.json')) }, () => {
  const seals = JSON.parse(fs.readFileSync(path.resolve(__dirname, '..', '..', 'results', 'phase7', 'panel', 'seals.json'), 'utf8'));
  let shown = 0;
  for (const c of seals.cells) {
    const l = C.lines(c), names = new Set(c.figures.map((f) => f.name));
    if (l.vsC.kind === 'bss') assert.ok(names.has('B-C.bss'), c.cell);
    if (l.vsC.kind === 'delta') assert.ok(names.has('B-C.estimate'), c.cell);
    if (l.vsPrev.kind === 'delta') assert.ok(names.has('B-A0.estimate'), c.cell);
    if (l.vsC.kind !== 'pending' || l.vsPrev.kind !== 'pending') shown += 1;
  }
  assert.ok(shown >= 5, 'some cells have evidence for B');
});

test('the closed test 2025-26 comes first and its figure is always shown, with "inconclusive" when the verdict is not demonstrated', () => {
  const test = { vsC: { p: 13.34, lo: 5.15, hi: 24.17, verdict: 'demostrado', n: 15346, est: -0.0012, ci_lo: -0.0023, ci_hi: -0.0005 }, vsPrev: { b: 13.34, a0: 9.14, gap: 4.19, verdict: 'no demostrado', n: 15346 } };
  const l = C.lines({ evidence: [], figures: [] }, dev, test);
  assert.equal(l.vsC.source, 'closed'); assert.equal(l.vsC.inconclusive, false); assert.equal(l.vsPrev.inconclusive, true);
  assert.equal(C.text(l.vsC, keys, num), 'cmp.src_closed: cmp.less_ci|{"p":"13","lo":"5","hi":"24"}');
  assert.match(C.text(l.vsPrev, keys, num), /^cmp\.src_closed: cmp\.gap.*\(cmp\.inconclusive\)$/);
  assert.equal(l.vsPrev.source, 'closed'); // not the validation years: that is only for cells without a test figure
  const worse = C.lines({}, null, { vsC: { p: -197.5, verdict: 'n/r' }, vsPrev: { b: -197.5, a0: -105246, gap: 105048, verdict: 'n/r' } });
  assert.match(C.text(worse.vsC, keys, num), /cmp\.more\|\{"p":"198"/); // negative: "more error", and inconclusive
  assert.equal(worse.vsC.inconclusive, true);
  assert.match(C.text(worse.vsPrev, keys, num), /500\+/); // a figure not worth printing in full
});

// ---- the third column: against the raw ECMWF/NOAA ensemble (results/phase7/panel/vs_raw.json) ----
const rawCells = JSON.parse(fs.readFileSync(path.resolve(__dirname, '..', '..', 'results', 'phase7', 'panel', 'vs_raw.json'), 'utf8')).cells;
const tt = (k, p) => `${k}${p ? '|' + JSON.stringify(p) : ''}`;

test('raw column: ok cells give the percent, the interval and the origin; nothing is invented', () => {
  const l = C.raw(rawCells['LEMD|wind']);
  assert.equal(l.kind, 'ok'); assert.equal(l.source, 'phase_2');
  assert.match(C.rawText(l, tt, num), /cmp\.raw_less_ci\|\{"p":"30","lo":"27","hi":"32"\} \(cmp\.raw_src\.phase_2\)/);
  const d = C.raw(rawCells['LEZL|wind']); // slightly worse than the raw ensemble: said as more error
  assert.match(C.rawText(d, tt, num), /cmp\.raw_more_ci/);
});

test('raw column: every wind airport now has a descriptive figure and no cell is left pending', () => {
  for (const [k, c] of Object.entries(rawCells)) if (k.endsWith('|wind')) assert.equal(C.raw(c).kind, 'ok', k);
  assert.equal(C.raw(rawCells['GCXO|wind']).source, 'descriptive_post_test');
  assert.equal(C.rawText({ kind: 'pending' }, tt, num), 'cmp.raw_pending');
  assert.equal(C.raw(undefined).kind, 'pending');
});

test('raw column: fog and aloft give the reason or the two AUCs', () => {
  const f = C.raw(rawCells['LEMD|fog']);
  assert.equal(f.kind, 'reason');
  assert.ok(C.rawText(f, tt, num, 'No se compara: el modelo. Segunda frase.').startsWith('No se compara'));
  assert.ok(!C.rawText(f, tt, num, 'Una frase. Otra.').includes('Otra'));
  const a = C.raw(rawCells['iberia_baleares|icing']);
  assert.equal(a.kind, 'auc');
  assert.equal(C.rawText(a, tt, num), 'cmp.raw_auc|{"a":"0.82","b":"0.73"}');
});

test('raw column: contrails keep the second measure as "also"', () => {
  const l = C.raw(rawCells['canarias|contrails']);
  assert.equal(l.kind, 'ok'); assert.ok(l.also.length >= 1);
});

// ---- the matrix: bars, numbers, headline medians ----
test('matrix: the bar runs from 0, to the right for less error, to the left for more, clipped at -100 with a mark', () => {
  const g = C.geom({ p: 40, lo: 20, hi: 60 });
  assert.equal(g.left, 50); assert.equal(g.width, 20); assert.equal(g.gain, true); assert.equal(g.clipped, false); assert.equal(g.wl, 60); assert.equal(g.ww, 20);
  const w = C.geom({ p: -30 });
  assert.equal(w.left, 35); assert.equal(w.width, 15); assert.equal(w.gain, false);
  const c = C.geom({ p: -198 });
  assert.equal(c.left, 0); assert.equal(c.width, 50); assert.equal(c.clipped, true);
});

test('matrix: the signed number uses a real minus, no sign at zero and 500+ for the huge ones', () => {
  assert.equal(C.signed(49.2, num), '+49 %'); assert.equal(C.signed(-12.4, num), '−12 %');
  assert.equal(C.signed(0.2, num), '0 %'); assert.equal(C.signed(-0.2, num), '0 %'); assert.equal(C.signed(900, num), '+500+ %');
});

test('matrix: against the previous model the closed-test skills give the exact percentage, with an interval from the Brier difference', () => {
  const m = C.rel({ kind: 'gap', b: 49.22, a0: 38.3, source: 'closed', inconclusive: false, raw: { est: -0.010451, lo: -0.014136, hi: -0.007217 } });
  assert.ok(Math.abs(m.p - (100 * (49.22 - 38.3)) / (100 - 38.3)) < 1e-9 && Math.abs(m.p - 17.7) < 0.1);
  assert.ok(m.lo > 0 && m.hi > m.p && m.inconclusive === false && m.src === 'test');
  const n = C.rel({ kind: 'gap', b: 31.53, a0: 9.08, source: 'closed', inconclusive: true, raw: { est: null, lo: null, hi: null } });
  assert.ok(Number.isNaN(n.lo) && n.inconclusive === true); // no interval in the file: none invented
  assert.equal(C.rel({ kind: 'none' }), null); assert.equal(C.rel({ kind: 'delta', est: -0.01, lo: -0.02, hi: 0 }), null);
});

test('matrix: an interval that crosses 0 is not conclusive; sources map to test, dev and descr.', () => {
  assert.equal(C.rel({ kind: 'bss', p: 15, lo: -3, hi: 43, source: 'closed' }).inconclusive, true);
  assert.equal(C.rel({ kind: 'bss', p: 47, lo: 43, hi: 50, source: 'procedure' }).src, 'dev');
  assert.equal(C.rawRel(rawCells['LEMD|wind']).src, 'dev'); assert.equal(C.rawRel(rawCells['GCXO|wind']).src, 'desc'); assert.equal(C.rawRel(rawCells['canarias|contrails']).src, 'test');
  assert.equal(C.rawRel(rawCells['LEZL|wind']).inconclusive, true); // interval -8 to 6
  assert.equal(C.rawRel(rawCells['LEMD|fog']), null);
});

test('matrix: the headline figure is the median of the cells, so one far-off airport does not drag it', () => {
  assert.equal(C.median([1, 2, 100]), 2); assert.equal(C.median([1, 3]), 2); assert.equal(C.median([NaN]), null);
  assert.ok(C.aucPos(0.5) === 0 && C.aucPos(1) === 100 && C.aucPos(0.75) === 50);
});

test('aloft: zones with identical figures are one row; where it was measured comes from the risk and the period', () => {
  const g = C.altGroups(rawCells, ['contrails', 'icing', 'turbulence'], ['iberia_baleares', 'canarias']);
  for (const x of g) { assert.equal(x.groups.length, 1, x.risk); assert.deepEqual(x.groups[0].zones, ['iberia_baleares', 'canarias']); }
  const diff = C.altGroups({ 'a|icing': { status: 'ok', auc: { shown: 1 } }, 'b|icing': { status: 'ok', auc: { shown: 2 } } }, ['icing'], ['a', 'b']);
  assert.equal(diff[0].groups.length, 2); // zones that really differ stay apart
  assert.equal(C.where('icing'), 'cmp.where_pirep'); assert.equal(C.where('turbulence'), 'cmp.where_pirep');
  assert.equal(C.where('contrails', 'issue years 2022-2024 (IAGOS flights)'), 'cmp.where_iagos'); assert.equal(C.where('contrails', 'test years 2023-2026 (radiosonde reference)'), 'cmp.where_sondes');
});

test('fewer than 5 events in the closed test: not evaluable (no bar, no number), with the count', () => {
  assert.deepEqual(C.evaluable({ events: { with: 0, without: 698 } }), { ok: false, events: 0 });
  assert.equal(C.evaluable({ events: { with: 1 } }).ok, false); assert.equal(C.evaluable({ events: { with: 4 } }).ok, false);
  assert.equal(C.evaluable({ events: { with: 5 } }).ok, true); assert.equal(C.evaluable({}).ok, true); assert.equal(C.evaluable(undefined).ok, true);
  assert.equal(C.MIN_EVENTS, 5);
});

test('the matrix compares one model per row: the new one, also where the sealed rule serves A0', () => {
  const lebl = rawCells['LEBL|wind'];
  assert.strictEqual(lebl.shown_arm, 'A0');
  assert.strictEqual(C.rawRel(C.newModel(lebl)).p, lebl.by_arm.B.pct_less_error);
  assert.notStrictEqual(C.rawRel(C.newModel(lebl)).p, C.rawRel(lebl).p);
  assert.strictEqual(C.newModel(rawCells['LEMD|wind']), rawCells['LEMD|wind']); // one model only
  assert.strictEqual(C.newModel(undefined), undefined);
});
