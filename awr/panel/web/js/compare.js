/* Phase 7 panel, task T10: how much more accurate the latest model is, in plain words (Verification and Scoreboard).
 *
 * The probability on the Summary, the airport sheet and the route screens is the one of the default model of each cell and never changes:
 * comparing models is a matter of verification.  This section turns the figures of the evidence of each cell (``static/seals``: BSS with its
 * interval, or the difference of Brier with its interval) into "X % less error than climatology" and "Y % less than the previous model".  The BSS
 * is exactly that: the share of the Brier score of the reference that the model removes.  Nothing is computed beyond that and nothing is invented:
 * where the file has no figure the line says "pending 2027".
 *
 * Pure half first (``node --test tests/js/compare.test.js``), then the section for the screens.
 */
(function (root) {
  'use strict';
  const AWR = root.AWR;
  if (!AWR) return;
  const C = (AWR.compare = AWR.compare || {});

  const fig = (cell, name) => {
    const f = ((cell && cell.figures) || []).find((x) => x.name === name);
    return f && Number.isFinite(f.value) ? f.value : undefined;
  };

  const entryOf = (cell, contrast) => ((cell && cell.evidence) || []).find((e) => e.contrast === contrast) || null;
  const INCONCLUSIVE = ['n/r', 'no demostrada', 'no demostrado']; // the seals say «no demostrada», the contrasts of the test «no demostrado»

  /**
   * ``{vsC, vsPrev}`` for a cell of the seals file, each ``{kind, source, ...}``.  ``kind``: ``bss`` (percent with interval), ``point`` (percent, one
   * figure, perhaps with the Brier difference beside it), ``delta`` (difference of Brier with interval; negative is less error), ``none``.  ``source`` is where
   * the number was measured, best first: ``closed`` (the closed test 2025-26), ``procedure`` (development of the procedure, phase 2: ``phase`` and ``years``
   * of the evidence), ``dev`` (a development figure of ``static/devfigs``: validation years, not a result), ``none``.  ``inconclusive`` when the evidence is
   * ``n/r`` or not demonstrated.  The latest model is B (the default); the figures are named by the contrast: ``B-C``, ``B-A0`` (the previous model),
   * ``B-L0`` (the phase-2 reference).
   */
  C.lines = function (cell, dev, test) {
    const out = { vsC: { kind: 'none', source: 'none' }, vsPrev: { kind: 'none', source: 'none' } };
    const meta = (e) => ({ source: e && e.kind === 'procedure_test' ? 'procedure' : 'closed', period: e && e.years ? String(e.years) : '2025-26', phase: e && e.phase, inconclusive: !!(e && INCONCLUSIVE.includes(e.verdict)),
      n: e ? e.n_cases : undefined, events: e ? (e.n_events ?? undefined) : undefined });
    const eC = entryOf(cell, 'B-C'), bss = fig(cell, 'B-C.bss');
    if (bss !== undefined) out.vsC = Object.assign({ kind: 'bss', p: bss * 100, lo: (fig(cell, 'B-C.bss_lo') ?? NaN) * 100, hi: (fig(cell, 'B-C.bss_hi') ?? NaN) * 100 }, meta(eC));
    else {
      const d = fig(cell, 'B-C.estimate') !== undefined ? { est: fig(cell, 'B-C.estimate'), lo: fig(cell, 'B-C.ci_lo'), hi: fig(cell, 'B-C.ci_hi') } : null;
      if (fig(cell, 'B-A0.bss_B') !== undefined) out.vsC = Object.assign({ kind: 'point', p: fig(cell, 'B-A0.bss_B') * 100, delta: d }, meta(eC || entryOf(cell, 'B-A0')));
      else if (d) out.vsC = Object.assign({ kind: 'delta' }, d, meta(eC));
    }
    if (out.vsC.kind === 'none' && dev && dev.vsC) out.vsC = { kind: 'bss', p: dev.vsC.p, lo: dev.vsC.lo, hi: dev.vsC.hi, source: 'dev', period: dev.vsC.period, n: dev.vsC.n, events: dev.vsC.events, note: dev.vsC.note,
      inconclusive: Number.isFinite(dev.vsC.lo) && Number.isFinite(dev.vsC.hi) && dev.vsC.lo <= 0 && dev.vsC.hi >= 0 };
    const l0 = fig(cell, 'B-L0.bss'), eP = entryOf(cell, 'B-L0') || entryOf(cell, 'B-A0');
    if (l0 !== undefined) out.vsPrev = Object.assign({ kind: 'bss', ref: 'L0', p: l0 * 100, lo: (fig(cell, 'B-L0.bss_lo') ?? NaN) * 100, hi: (fig(cell, 'B-L0.bss_hi') ?? NaN) * 100 }, meta(eP));
    else if (fig(cell, 'B-A0.estimate') !== undefined) {
      out.vsPrev = Object.assign({ kind: 'delta', est: fig(cell, 'B-A0.estimate'), lo: fig(cell, 'B-A0.ci_lo'), hi: fig(cell, 'B-A0.ci_hi') }, meta(eP));
      if (fig(cell, 'B-A0.bss_B') !== undefined && fig(cell, 'B-A0.bss_A0') !== undefined) out.vsPrev.pair = { b: fig(cell, 'B-A0.bss_B') * 100, a0: fig(cell, 'B-A0.bss_A0') * 100 };
    } else if (dev && dev.vsPrev) out.vsPrev = { kind: 'point', p: dev.vsPrev.p, source: 'dev', period: dev.vsPrev.period, n: dev.vsPrev.n, note: dev.vsPrev.note, inconclusive: false };
    // the closed test 2025-26 comes first wherever it has a figure (the ten airports of phase 7): BSS of B and of A0 against climatology, with the verdicts of its contrasts
    if (test && test.vsC && Number.isFinite(test.vsC.p)) {
      const v = test.vsC;
      out.vsC = { kind: 'bss', p: v.p, lo: v.lo === undefined ? NaN : v.lo, hi: v.hi === undefined ? NaN : v.hi, source: 'closed', period: '2025-26', n: v.n || undefined,
        inconclusive: INCONCLUSIVE.includes(v.verdict), raw: { est: v.est, lo: v.ci_lo, hi: v.ci_hi }, derived: v.lo !== undefined, verdict: v.verdict };
    }
    if (test && test.vsPrev && Number.isFinite(test.vsPrev.b) && Number.isFinite(test.vsPrev.a0)) {
      const v = test.vsPrev;
      out.vsPrev = { kind: 'gap', b: v.b, a0: v.a0, gap: v.gap, source: 'closed', period: '2025-26', n: v.n || undefined, inconclusive: INCONCLUSIVE.includes(v.verdict), raw: { est: v.est, lo: v.ci_lo, hi: v.ci_hi }, verdict: v.verdict };
    }
    return out;
  };

  /** A percentage for the text: whole numbers, and "more than 500" for the figures that the file has but that are not worth printing in full. */
  const pctText = (v, num) => (Math.abs(v) > 500 ? '500+' : num(Math.abs(v), 0));

  /** One "X % less/more error" phrase. */
  function phrase(p, lo, hi, ref, t, num) {
    const ci = Number.isFinite(lo) && Number.isFinite(hi);
    const key = (p >= 0 ? 'cmp.less' : 'cmp.more') + (ci ? '_ci' : '') + (ref === 'L0' ? '_ref' : '');
    return t(key, { p: pctText(p, num), lo: ci ? num(lo, 0) : '', hi: ci ? num(hi, 0) : '' });
  }

  /** A line as words, with where it was measured in front; ``t`` and ``num`` are injected (this half has no DOM).  Raw Brier figures are not here: see :func:`tip`. */
  C.text = function (line, t, num) {
    if (line.kind === 'none') return t('cmp.no_dev');
    let body;
    if (line.kind === 'gap') body = t('cmp.gap', { b: phrase(line.b, NaN, NaN, null, t, num), a: phrase(line.a0, NaN, NaN, null, t, num) });
    else if (line.kind === 'bss' || line.kind === 'point') body = phrase(line.p, line.kind === 'bss' ? line.lo : NaN, line.kind === 'bss' ? line.hi : NaN, line.ref, t, num);
    else body = t('cmp.no_pct'); // a difference of Brier without a percentage: its figures are in the tooltip
    const src = line.source === 'closed' ? t('cmp.src_closed') : line.source === 'procedure' ? t('cmp.src_proc', { phase: line.phase || '', years: line.period || '' }) : t('cmp.src_dev', { period: line.period || '' });
    return `${src}: ${body}${line.inconclusive ? ' (' + t('cmp.inconclusive') + ')' : ''}`;
  };

  /** The detail for the tooltip: period, number of cases and of events, the raw Brier figures and where the figure comes from. */
  C.tip = function (line, t, num, source) {
    if (line.kind === 'none') return t('cmp.no_dev');
    const parts = [t('cmp.tip_period', { period: line.period || '' })];
    if (Number.isFinite(line.n)) parts.push(t('cmp.tip_cases', { n: num(line.n, 0) }));
    if (Number.isFinite(line.events)) parts.push(t('cmp.tip_events', { n: num(line.events, 0) }));
    const r = line.raw || (line.kind === 'delta' ? { est: line.est, lo: line.lo, hi: line.hi } : line.delta);
    if (r && Number.isFinite(r.est)) parts.push(t('cmp.delta', { est: num(r.est, 4), lo: num(r.lo, 4), hi: num(r.hi, 4) }));
    if (line.derived) parts.push(t('cmp.tip_derived'));
    if (line.verdict) parts.push(line.verdict);
    if (line.note) parts.push(line.note);
    return parts.join(' · ') + (source ? ` · ${source}` : '');
  };

  /**
   * The third column from ``vs_raw.json``: ``{kind, ...}`` with ``kind`` ``ok`` (percent less error than the raw ensemble, interval, origin), ``auc`` (the two
   * AUCs: the raw ensemble was only scored by discrimination), ``pending`` or ``reason`` (not comparable: one line of why).  ``cell`` is an entry of ``cells``.
   */
  C.raw = function (cell) {
    if (!cell) return { kind: 'pending' };
    if (cell.status === 'ok' && cell.vs_raw && Number.isFinite(cell.vs_raw.pct_less_error)) {
      const v = cell.vs_raw, ci = Array.isArray(v.ci) && v.ci.length === 2 && v.ci.every(Number.isFinite);
      return { kind: 'ok', p: v.pct_less_error, lo: ci ? v.ci[0] : NaN, hi: ci ? v.ci[1] : NaN, source: v.source, period: v.period, n: v.n_cases, events: v.n_events, few: !!v.low_events,
        also: Array.isArray(cell.also) ? cell.also : [] };
    }
    if (cell.auc && Number.isFinite(cell.auc.shown) && Number.isFinite(cell.auc.raw)) return { kind: 'auc', shown: cell.auc.shown, raw: cell.auc.raw, source: cell.auc.source, n: cell.auc.n_cases, events: cell.auc.n_events };
    if (cell.status === 'pending') return { kind: 'pending' };
    return { kind: 'reason' };
  };

  /** The words of a raw line; ``t`` and ``num`` are injected; ``reason`` is the text of the cell in the language on screen (its first sentence). */
  C.rawText = function (line, t, num, reason) {
    if (line.kind === 'pending') return t('cmp.raw_pending');
    if (line.kind === 'reason') return String(reason || '').split(/(?<=[.])\s/)[0] || t('cmp.raw_pending');
    if (line.kind === 'auc') return t(line.shown >= line.raw ? 'cmp.raw_auc' : 'cmp.raw_auc_worse', { a: num(line.shown, 2), b: num(line.raw, 2) });
    const ci = Number.isFinite(line.lo) && Number.isFinite(line.hi);
    const key = 'cmp.raw_' + (line.p >= 0 ? 'less' : 'more') + (ci ? '_ci' : '');
    const src = line.source ? ` (${t('cmp.raw_src.' + line.source)})` : '';
    return t(key, { p: Math.abs(line.p) > 500 ? '500+' : num(Math.abs(line.p), 0), lo: ci ? num(line.lo, 0) : '', hi: ci ? num(line.hi, 0) : '' }) + src + (line.few ? ` (${t('cmp.raw_few')})` : '');
  };


  // ---------------------------------------------------------------- the matrix: one bar per figure, diverging from 0 (pure half)
  const MIN_EVENTS = 5; // below this many events in the closed test a skill score means nothing (the Brier score of climatology is almost 0)
  /** ``{ok, events}`` of a closed-test cell (``static/testfigs``): not evaluable with fewer than 5 events; a cell with no count is taken as evaluable. */
  C.evaluable = function (testCell) {
    const ev = testCell && testCell.events && Number.isFinite(testCell.events.with) ? testCell.events.with : undefined;
    return { ok: ev === undefined || ev >= MIN_EVENTS, events: ev };
  };
  C.MIN_EVENTS = MIN_EVENTS;
  const SCALE = 100; // the bars run from -100 % to +100 %; anything below -100 % is clipped and marked

  /**
   * One cell of the matrix from a line of :func:`lines` (against climatology or the previous model): ``{p, lo, hi, src, inconclusive}`` or ``null``.
   * ``src``: ``test`` (closed test 2025-26) or ``dev`` (years of development).  Against the previous model the closed-test figures are two skills against
   * climatology; the percentage of error removed by B over A0 follows exactly from them, (b - a0) / (1 - a0), and its interval from the interval of the Brier
   * difference (the Brier of A0 is recovered from the difference and the two skills; no interval where the two skills are too close to recover it).
   */
  C.rel = function (line) {
    if (!line || line.kind === 'none') return null;
    const src = line.source === 'closed' ? 'test' : 'dev';
    const cross = (lo, hi) => Number.isFinite(lo) && Number.isFinite(hi) && lo <= 0 && hi >= 0;
    if (line.kind === 'bss' || line.kind === 'point') {
      const lo = line.kind === 'bss' ? line.lo : NaN, hi = line.kind === 'bss' ? line.hi : NaN;
      return { p: line.p, lo, hi, src, inconclusive: !!line.inconclusive || cross(lo, hi) };
    }
    let b, a0, r;
    if (line.kind === 'gap') { b = line.b / 100; a0 = line.a0 / 100; r = line.raw; } else if (line.kind === 'delta' && line.pair) { b = line.pair.b / 100; a0 = line.pair.a0 / 100; r = { est: line.est, lo: line.lo, hi: line.hi }; } else return null;
    if (!(a0 < 1)) return null;
    const out = { p: ((b - a0) / (1 - a0)) * 100, lo: NaN, hi: NaN, src, inconclusive: !!line.inconclusive };
    if (r && [r.est, r.lo, r.hi].every(Number.isFinite) && Math.abs(a0 - b) > 0.02) {
      const bsA0 = (r.est / (a0 - b)) * (1 - a0);
      if (bsA0 > 0) { out.lo = (-r.hi / bsA0) * 100; out.hi = (-r.lo / bsA0) * 100; out.inconclusive = out.inconclusive || cross(out.lo, out.hi); }
    }
    return out;
  };

  /**
   * The same cell with the figures of the new model (arm B): ``vs_raw`` of the file is the arm the sealed rule serves, A0 at several airports, and the row
   * would mix two models (its first column is always the new one).  Madrid, Málaga and the hazards aloft have one model only and stay as they are.
   */
  C.newModel = (cell) => (cell && cell.status === 'ok' && cell.by_arm && cell.by_arm.B ? Object.assign({}, cell, { vs_raw: cell.by_arm.B }) : cell);

  /** A raw-ensemble cell of ``vs_raw.json`` as a matrix cell: ``{p, lo, hi, src, inconclusive, few}`` (``src``: ``test``, ``dev`` or ``desc``) or ``null``. */
  C.rawRel = function (cell) {
    const l = C.raw(cell);
    if (l.kind !== 'ok') return null;
    const src = l.source === 'phase_2' ? 'dev' : l.source === 'descriptive_post_test' ? 'desc' : 'test';
    const crosses = Number.isFinite(l.lo) && Number.isFinite(l.hi) && l.lo <= 0 && l.hi >= 0;
    return { p: l.p, lo: l.lo, hi: l.hi, src, inconclusive: crosses, few: l.few };
  };

  /** Where the bar and the whisker go, in % of the track (the axis 0 is at 50 %); ``clipped`` when the value is below the scale. */
  C.geom = function (m) {
    const pos = (v) => 50 + (Math.max(-SCALE, Math.min(SCALE, v)) / SCALE) * 50;
    const a = pos(0), b = pos(m.p);
    const g = { left: Math.min(a, b), width: Math.abs(b - a), clipped: m.p < -SCALE, gain: m.p >= 0 };
    if (Number.isFinite(m.lo) && Number.isFinite(m.hi)) { g.wl = pos(m.lo); g.ww = pos(m.hi) - pos(m.lo); }
    return g;
  };

  /** The number beside the bar: "+49 %" for less error, "−12 %" for more (the minus sign is U+2212); "500+" past 500. */
  C.signed = function (p, num) {
    const a = Math.abs(p), body = a > 500 ? '500+' : num(a, 0);
    if (body === '0') return '0 %'; // rounds to zero: no sign
    return (p < 0 ? '\u2212' : '+') + body + ' %';
  };

  /** The median of the finite numbers, or ``null``: the headline figures are medians of the cells that have a figure (one airport far below 0 does not drag a mean). */
  C.median = function (xs) {
    const v = xs.filter(Number.isFinite).sort((x, y) => x - y);
    if (!v.length) return null;
    const m = v.length >> 1;
    return v.length % 2 ? v[m] : (v[m - 1] + v[m]) / 2;
  };

  /**
   * The aloft rows: per risk, the zones whose figures are identical are one group (the checks are not by zone: radiosondes of Madrid and IAGOS for contrails, US pilot
   * reports for icing and turbulence); zones that did differ would stay apart.  ``[{risk, groups: [{zones, cell}]}]``.
   */
  C.altGroups = function (raw, risks, zones) {
    return risks.map((risk) => {
      const groups = [];
      for (const zone of zones) {
        const c = raw[`${zone}|${risk}`];
        if (!c) continue;
        const sig = JSON.stringify([c.status, c.vs_raw, c.also, c.auc]);
        let g = groups.find((x) => x.sig === sig);
        if (!g) groups.push((g = { sig, zones: [], cell: c }));
        g.zones.push(zone);
      }
      return { risk, groups: groups.map(({ zones: z, cell }) => ({ zones: z, cell })) };
    });
  };

  /** Where a figure was measured, as an i18n key: contrails by the period text of the file (radiosondes of Madrid, IAGOS flights), icing and turbulence by US pilot reports. */
  C.where = function (risk, period) {
    if (risk === 'icing' || risk === 'turbulence') return 'cmp.where_pirep';
    if (/IAGOS/i.test(period || '')) return 'cmp.where_iagos';
    if (/radiosonde/i.test(period || '')) return 'cmp.where_sondes';
    return null;
  };

  /** Position of an AUC on the 0.5 to 1 scale, in % of the track. */
  C.aucPos = (v) => Math.max(0, Math.min(100, ((v - 0.5) / 0.5) * 100));

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = C;
    return; // node: the pure half only
  }

  const h = AWR.h, t = (k, p) => AWR.t(k, p);
  const words = (line) => C.text(line, t, (v, d) => AWR.num(v, d));
  const num = (v, d) => AWR.num(v, d);
  const AIRPORTS = () => AWR.AIRPORTS;
  const first = (txt) => String(txt || '').split(/(?<=[.])\s/)[0];
  const pick = (o, lang) => (o ? o[lang] || o.en : '');

  /** The bar of one figure: track with a centre line, the diverging bar, the whisker of its interval and the clip mark. */
  function barEl(m) {
    const g = C.geom(m);
    const fill = h('i', { class: `mx-fill ${g.gain ? 'gain' : 'loss'} ${m.inconclusive ? 'hollow' : 'solid'}`, style: `left:${g.left}%;width:${g.width}%` });
    const kids = [h('i', { class: 'mx-zero' }), fill];
    if (g.ww !== undefined) kids.push(h('i', { class: 'mx-wh', style: `left:${g.wl}%;width:${Math.max(g.ww, 0.5)}%` }));
    if (g.clipped) kids.push(h('i', { class: 'mx-clip', text: '‹' }));
    return h('span', { class: 'mx-bar', 'aria-hidden': 'true' }, kids);
  }
  const CHIP = { test: 'cmp.chip_test', dev: 'cmp.chip_dev', desc: 'cmp.chip_desc' };

  /** A matrix cell: bar, big signed number, tiny origin chip; the long sentence only in the tooltip (and for screen readers). */
  function cellEl(m, sentence, tip, short) {
    if (!m) return h('td', { class: 'mx mx-none', title: tip || sentence }, h('span', { class: 'mx-na', text: short || t('cmp.na') }), h('span', { class: 'sr-only', text: sentence }));
    return h('td', { class: 'mx', title: tip || sentence },
      h('div', { class: 'mx-c' }, barEl(m), h('b', { class: 'mx-n' + (m.inconclusive ? ' dim' : ''), text: C.signed(m.p, num) }), h('span', { class: 'mx-chip', text: t(CHIP[m.src]) }), h('span', { class: 'sr-only', text: sentence })));
  }
  const axisEl = () => h('span', { class: 'mx-axis', 'aria-hidden': 'true' }, h('span', { text: '−100' }), h('span', { text: '0' }), h('span', { text: '+100' }));

  /** The AUC of ours against the raw ensemble: two dots on a 0.5 to 1 scale. */
  function aucEl(a) {
    const track = h('span', { class: 'auc-track', 'aria-hidden': 'true' }, h('i', { class: 'auc-line', style: `left:${Math.min(C.aucPos(a.shown), C.aucPos(a.raw))}%;width:${Math.abs(C.aucPos(a.shown) - C.aucPos(a.raw))}%` }),
      h('i', { class: 'auc-dot raw', style: `left:${C.aucPos(a.raw)}%` }), h('i', { class: 'auc-dot ours', style: `left:${C.aucPos(a.shown)}%` }));
    return h('div', { class: 'mx-c' }, track, h('b', { class: 'mx-n', text: num(a.shown, 2) }), h('span', { class: 'mx-chip raw', text: `${t('cmp.auc_raw')} ${num(a.raw, 2)}` }),
      h('span', { class: 'sr-only', text: t('cmp.raw_auc', { a: num(a.shown, 2), b: num(a.raw, 2) }) }));
  }

  function rawTitle(cellRaw, lang, extra) {
    return [pick(cellRaw && cellRaw.raw_reference, lang), pick(cellRaw && cellRaw.label, lang), extra, cellRaw && cellRaw.link].filter(Boolean).join(' · ');
  }

  /** Everything the section draws comes from these three files; the headline figures are means of the same cells. */
  AWR.compareSection = function () {
    const seals = AWR.data['static/seals'];
    const cells = seals && seals.cells ? seals.cells : [];
    const dev = (AWR.data['static/devfigs'] || {}).cells || {};
    const test = (AWR.data['static/testfigs'] || {}).cells || {};
    const raw = (AWR.data['static/vsraw'] || {}).cells || {};
    const perf = AWR.data['static/perf'] || null; // skill by lead window (the file of the performance tab), when it is there
    const lang = AWR.state.lang;
    const stats = { clim: { wind: [], fog: [] }, raw: { wind: [] } };

    // ---- the matrix per risk
    const matrix = (risk) => {
      const notes = [];
      const rows = AIRPORTS().map((icao) => {
        const cell = cells.find((c) => c.cell === `${icao}|${risk}`);
        if (!cell) return null;
        const key = `${icao}|${risk}`;
        const l = C.lines(cell, dev[key], test[key]);
        const tdOf = (line) => {
          if (!ev.ok) {
            const n = ev.events, one = n === 1, k = risk === 'fog' ? 'cmp.noeval_fog' : 'cmp.noeval_event';
            return cellEl(null, words(line), t('cmp.noeval_tip', { raw: words(line) }) + ' ' + C.tip(line, t, num, ''), t(one ? k + '_one' : k, { n: num(n, 0) }));
          }
          if (line.kind === 'none' && perf && AWR.perf) { // no measure in the seals or the closed test: the descriptive figure of the performance file, hollow and not conclusive
            const pb = AWR.perf.allBar(perf.cells[key]);
            if (pb) {
              const cr = Number.isFinite(pb.lo) && Number.isFinite(pb.hi) && pb.lo <= 0 && pb.hi >= 0;
              const m = { p: pb.p, lo: pb.lo, hi: pb.hi, src: 'desc', inconclusive: cr };
              const lab = pick(perf.cells[key].label, lang);
              return cellEl(m, `${C.signed(pb.p, num)} (${num(pb.lo, 0)} ... ${num(pb.hi, 0)} %)${cr ? ', ' + t('cmp.inconclusive') : ''}`, `${lab} \u00b7 ${num(pb.events, 0)} ${t('perf.events')}${cr ? ' \u00b7 ' + t('cmp.inconclusive') : ''}`);
            }
          }
          const m = C.rel(line); return cellEl(m, words(line), C.tip(line, t, num, line.source === 'closed' ? 'results/phase7/test/{served,contrasts}.csv' : ''), line.kind === 'none' ? t('cmp.none') : t('cmp.na')); };
        const ev = C.evaluable(test[key]);
        const mC = ev.ok ? C.rel(l.vsC) : null; // fewer than 5 events in the test: no bar and no number in the headline figures
        if (mC) stats.clim[risk].push(mC.p);
        const cr = C.newModel(raw[key]), mR = C.rawRel(cr);
        let rawTd;
        if (mR) { if (risk === 'wind') stats.raw.wind.push(mR.p); const lr = C.raw(cr); rawTd = cellEl(mR, C.rawText(lr, t, num), rawTitle(cr, lang, [Number.isFinite(lr.n) ? t('cmp.tip_cases', { n: num(lr.n, 0) }) : null, Number.isFinite(lr.events) ? t('cmp.tip_events', { n: num(lr.events, 0) }) : null, lr.period].filter(Boolean).join(' \u00b7 '))); } else {
          const kind = C.raw(cr).kind, reason = pick(cr && cr.reason, lang);
          if (kind === 'pending') rawTd = cellEl(null, t('cmp.raw_pending'), t('cmp.raw_pending'), t('cmp.raw_pending'));
          else { rawTd = cellEl(null, t('cmp.na'), rawTitle(cr, lang, reason)); if (reason && !notes.includes(first(reason))) notes.push(first(reason)); }
        }
        const sw = ((seals && seals.switch && seals.switch.cells) || []).find((c) => c.cell === key);
        const showsClim = sw && sw.default_arm === 'C'; // the panel shows the usual frequency here: the model figures beside it are not what is on screen
        const climMark = showsClim ? h('span', { class: 'mx-chip clim', tabindex: '0', title: t('cmp.shows_clim_tip') + (sw.default_reason === 'b_worse_than_climatology_in_test' ? ' ' + t('cmp.shows_clim_worse') : ''), text: t(ev.events === 0 ? 'cmp.shows_clim_nofog' : 'cmp.shows_clim') }) : null;
        return h('tr', { 'data-icao': icao }, h('th', { scope: 'row', class: 'ap-col' }, h('b', { text: icao }), h('span', { class: 'apname', text: AWR.airportMeta(icao).name }), climMark), tdOf(l.vsC), rawTd, perf && AWR.perfWindowCell ? AWR.perfWindowCell(perf, key) : null);
      }).filter(Boolean);
      const col = (k) => h('th', { scope: 'col' }, h('span', { class: 'mx-h', text: t(k) }), axisEl());
      const perfCol = perf ? h('th', { scope: 'col' }, h('span', { class: 'mx-h', text: t('perf.win_col') })) : null;
      return h('div', { class: 'cmp-risk', id: 'v-' + risk }, h('h3', { text: t('risk.' + risk) }),
        h('div', { class: 'table-wrap' }, h('table', { class: 'grid cmp-matrix', 'data-risk': risk }, h('caption', { class: 'sr-only', text: `${t('cmp.title')} · ${t('risk.' + risk)}` }),
          h('colgroup', {}, h('col', { class: 'c-ap' }), h('col'), h('col'), perf ? h('col', { class: 'c-win' }) : null),
          h('thead', {}, h('tr', {}, h('th', { scope: 'col', class: 'ap-col', text: t('table.airport') }), col('cmp.vs_clim'), col('cmp.vs_raw'), perfCol)), h('tbody', {}, rows))),
        notes.length ? h('p', { class: 'small muted cmp-na-note', text: notes.join(' ') }) : null);
    };
    const matrices = ['wind', 'fog'].map(matrix);

    // ---- aloft: one row per risk (the checks are not by zone: radiosondes of Madrid and IAGOS for contrails, US pilot reports for icing and turbulence)
    const groups = C.altGroups(raw, ['contrails', 'icing', 'turbulence'], ['iberia_baleares', 'canarias']);
    const zoneName = { iberia_baleares: 'zone.peninsula', canarias: 'zone.canarias' };
    const aucs = [], aucsRaw = [], contr = [];
    const whereChip = (key) => (key ? h('span', { class: 'mx-chip where', text: t(key) }) : null);
    const barRow = (m, key, tip, cls) => h('div', { class: 'mx-c' + (cls ? ' ' + cls : ''), title: tip }, barEl(m), h('b', { class: 'mx-n' + (cls ? ' dim' : ''), text: C.signed(m.p, num) }), whereChip(key));
    const altRows = [];
    for (const { risk, groups: gs } of groups) {
      for (const g of gs) {
        const c = g.cell, l = C.raw(c), mR = C.rawRel(c);
        const suffix = gs.length > 1 ? ` (${g.zones.map((z) => t(zoneName[z])).join(', ')})` : '';
        let td;
        if (mR) {
          contr.push(mR.p);
          const parts = [barRow(mR, C.where(risk, l.period), rawTitle(c, lang, [l.period, C.rawText(l, t, num)].filter(Boolean).join(' · ')))];
          for (const a of l.also || []) {
            const m = C.rawRel({ status: 'ok', vs_raw: a });
            if (m) parts.push(barRow(m, C.where(risk, a.period), `${t('cmp.also')}: ${C.rawText({ kind: 'ok', lo: m.lo, hi: m.hi, p: m.p, source: a.source }, t, num)} · ${a.period || ''}`, 'also'));
          }
          td = h('td', { class: 'mx' }, parts);
        } else if (l.kind === 'auc') {
          aucs.push(l.shown); aucsRaw.push(l.raw);
          td = h('td', { class: 'mx', title: rawTitle(c, lang, pick(c.reason, lang)) }, h('div', { class: 'mx-c' }, aucEl(l).firstChild, h('b', { class: 'mx-n', text: num(l.shown, 2) }), h('span', { class: 'mx-chip raw', text: `${t('cmp.auc_raw')} ${num(l.raw, 2)}` }), whereChip(C.where(risk)),
            h('span', { class: 'sr-only', text: t('cmp.raw_auc', { a: num(l.shown, 2), b: num(l.raw, 2) }) })));
        } else td = h('td', { class: 'mx mx-none', title: rawTitle(c, lang, pick(c.reason, lang)) }, h('span', { class: 'mx-na', text: t('cmp.na') }));
        altRows.push(h('tr', { 'data-risk': risk }, h('th', { scope: 'row', class: 'ap-col' }, t('risk.' + risk) + suffix, AWR.expBadge(risk, 'sm')), td));
      }
    }
    const alt = h('div', { class: 'cmp-risk cmp-alt', id: 'v-alt' }, h('h3', { text: t('cmp.alt_title') }),
      h('div', { class: 'table-wrap' }, h('table', { class: 'grid cmp-matrix cmp-alt-matrix', 'data-risk': 'aloft-matrix' }, h('caption', { class: 'sr-only', text: t('cmp.alt_title') }), h('colgroup', {}, h('col', { class: 'c-ap' }), h('col')),
        h('thead', {}, h('tr', {}, h('th', { scope: 'col', class: 'ap-col', text: t('cmp.alt_risk') }), h('th', { scope: 'col' }, h('span', { class: 'mx-h', text: t('cmp.vs_raw') })))),
        h('tbody', {}, altRows))),
      h('p', { class: 'small muted legend-auc' }, h('span', {}, h('i', { class: 'auc-dot ours inl', 'aria-hidden': 'true' }), ` ${t('cmp.auc_ours')}`), h('span', {}, h('i', { class: 'auc-dot raw inl', 'aria-hidden': 'true' }), ` ${t('cmp.auc_raw')}`), h('span', { text: t('cmp.auc_scale') })));

    // ---- the headline figures: plain means of the same cells
    const mean = C.median;
    const stat = (label, value, sub, tip) => h('div', { class: 'cmp-stat', title: tip || '' }, h('b', { class: 'cmp-big', text: value }), h('span', { class: 'cmp-stat-l', text: label }), h('span', { class: 'cmp-stat-s muted', text: sub }));
    const stats5 = [];
    const mw = mean(stats.clim.wind), mr = mean(stats.raw.wind), mf = mean(stats.clim.fog), mc = mean(contr), au = mean(aucs), aur = mean(aucsRaw);
    if (mw !== null) stats5.push(stat(t('cmp.hl_wind_clim'), C.signed(mw, num), t('cmp.hl_mean', { n: stats.clim.wind.length })));
    if (mr !== null) stats5.push(stat(t('cmp.hl_wind_raw'), C.signed(mr, num), t('cmp.hl_mean', { n: stats.raw.wind.length })));
    if (mf !== null) stats5.push(stat(t('cmp.hl_fog_clim'), C.signed(mf, num), t('cmp.hl_mean', { n: stats.clim.fog.length })));
    if (mc !== null) stats5.push(stat(t('cmp.hl_contrails_raw'), C.signed(mc, num), t('cmp.where_sondes')));
    if (au !== null) stats5.push(stat(t('cmp.hl_auc'), `AUC ${num(au, 2)}`, t('cmp.hl_auc_sub', { b: num(aur, 2) })));
    const strip = stats5.length ? h('div', { class: 'cmp-stats', id: 'v-figures' }, stats5) : null;

    // ---- the same figures in words, for screen readers and for whoever wants the sentence
    const rawTd = (key) => {
      const cellRaw = raw[key], line = C.raw(cellRaw);
      const reason = cellRaw && cellRaw.reason ? pick(cellRaw.reason, lang) : '';
      const tip = [cellRaw && cellRaw.raw_reference ? pick(cellRaw.raw_reference, lang) : null, cellRaw && cellRaw.label ? pick(cellRaw.label, lang) : null,
        line.kind === 'reason' ? reason : null, Number.isFinite(line.n) ? t('cmp.tip_cases', { n: num(line.n, 0) }) : null, Number.isFinite(line.events) ? t('cmp.tip_events', { n: num(line.events, 0) }) : null,
        cellRaw && cellRaw.link ? cellRaw.link : null].filter(Boolean).join(' · ');
      return h('td', { class: line.kind === 'pending' || line.kind === 'reason' ? 'muted' : '', title: tip }, h('span', { text: C.rawText(line, t, num, reason) }),
        ...((line.also || []).map((a) => h('span', { class: 'cmp-final small muted', text: `${t('cmp.also')}: ${C.rawText({ kind: 'ok', lo: NaN, hi: NaN, p: a.pct_less_error, source: a.source, period: a.period }, t, num)}` }))));
    };
    const tables = ['wind', 'fog'].map((risk) => {
      const rows = AIRPORTS().map((icao) => {
        const cell = cells.find((c) => c.cell === `${icao}|${risk}`);
        if (!cell) return null;
        const l = C.lines(cell, dev[`${icao}|${risk}`], test[`${icao}|${risk}`]);
        const td = (line) => h('td', { class: line.kind === 'none' ? 'muted' : '', title: C.tip(line, t, num, line.source === 'closed' ? 'results/phase7/test/{served,contrasts}.csv' : '') }, h('span', { text: words(line) }));
        return h('tr', { 'data-icao': icao }, h('th', { scope: 'row', class: 'ap-col' }, h('b', { text: icao }), h('span', { class: 'apname', text: AWR.airportMeta(icao).name })), td(l.vsC), rawTd(`${icao}|${risk}`));
      }).filter(Boolean);
      return h('div', { class: 'cmp-risk' }, h('h3', { text: t('risk.' + risk) }),
        h('table', { class: 'grid cmp-table', 'data-risk': risk }, h('caption', { class: 'sr-only', text: `${t('cmp.title')} · ${t('risk.' + risk)}` }),
          h('thead', {}, h('tr', {}, h('th', { scope: 'col', class: 'ap-col', text: t('table.airport') }), h('th', { scope: 'col', text: t('cmp.vs_clim') }), h('th', { scope: 'col', text: t('cmp.vs_raw') }))),
          h('tbody', {}, rows)));
    });
    const altRowsW = [];
    for (const { risk, groups: gs } of groups) {
      for (const g of gs) {
        const zk = g.zones.map((z) => t(zoneName[z])).join(', ');
        altRowsW.push(h('tr', { 'data-risk': risk }, h('th', { scope: 'row', class: 'ap-col', text: t('risk.' + risk) + (gs.length > 1 ? ` (${zk})` : '') }), rawTd(`${g.zones[0]}|${risk}`)));
      }
    }
    const altW = altRowsW.length ? h('div', { class: 'cmp-risk cmp-alt' }, h('h3', { text: t('cmp.alt_title') }),
      h('table', { class: 'grid cmp-table', 'data-risk': 'aloft' }, h('caption', { class: 'sr-only', text: t('cmp.alt_title') }),
        h('thead', {}, h('tr', {}, h('th', { scope: 'col', class: 'ap-col', text: t('cmp.alt_risk') }), h('th', { scope: 'col', text: t('cmp.vs_raw') }))), h('tbody', {}, altRowsW))) : null;

    const read = h('details', { class: 'cmp-more' }, h('summary', { text: t('cmp.read') }),
      h('ul', { class: 'small' }, ['cmp.read1', 'cmp.read2', 'cmp.read3', 'cmp.read4', 'cmp.read5', 'cmp.raw_note'].map((k) => h('li', { text: t(k) }))));
    const wordsBox = h('details', { class: 'cmp-more' }, h('summary', { text: t('cmp.words') }), h('p', { class: 'small', text: `${t('cmp.brier')} ${t('cmp.note')} ${t('cmp.raw_note')}` }), tables, altW);
    const legend = h('p', { class: 'cmp-legend small' }, h('span', { class: 'lg-i' }, h('i', { class: 'mx-fill gain solid sample', 'aria-hidden': 'true' }), ' ', t('cmp.legend_solid')),
      h('span', { class: 'lg-i' }, h('i', { class: 'mx-fill gain hollow sample', 'aria-hidden': 'true' }), ' ', t('cmp.legend_dashed')),
      h('span', { class: 'lg-i muted', text: `${t('cmp.legend_more')} ← 0 → ${t('cmp.legend_less')}` }));
    return h('section', { class: 'vblock cmp-section' }, h('h2', { id: 'v-compare', text: t('cmp.title') }),
      h('p', { class: 'cmp-lead' }, h('span', { class: 'cmp-final', text: t('cmp.final') }), h('span', { class: 'muted', text: ` \u00b7 ${t('cmp.line')}` })), strip, legend, ...matrices, alt, read, wordsBox);
  };
})(typeof window !== 'undefined' ? window : globalThis);
