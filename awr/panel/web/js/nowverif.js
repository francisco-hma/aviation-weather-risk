/* Phase 8, task T16: the 0-6 h block of the Verification tab (protocol 12.1, 13 and 14.1).
 *
 * ``static/nowverif`` (``awr.panel.nowverif``) is made from the files of the single opening of the closed test.  While that has not
 * happened the block says so and shows nothing else.  Nothing is computed here: every figure is that of the file.  Two figures: the
 * star figure (BSS against climatology by lead) and the reliability diagram on logarithmic scales.
 *
 * The pure half (``AWR.nowverif``) needs no DOM and is tested with ``node --test`` (tests/js/nowverif.test.js).
 */
(function (root) {
  'use strict';
  const AWR = (root.AWR = root.AWR || {});

  const HAZARDS = ['wind', 'fog'];
  const CURVES = ['P', 'D_B', 'D_A0', 'N', 'N_noL2']; // the star figure, protocol 12.1
  const SERIES = ['N', 'N_noL2', 'C', 'P', 'D_B', 'D_A0'];
  const FLOOR = 1e-4; // the lower end of the logarithmic axes: the first bin ends at 0.1 %
  const finite = (v) => typeof v === 'number' && Number.isFinite(v);

  /** Where ``p`` falls on a logarithmic axis from the floor to 1, as a fraction; what is under the floor (a zero too) sits on it. */
  const logPos = (p) => (p > FLOOR ? 1 - Math.log10(p) / Math.log10(FLOOR) : 0);

  /** The crossing lead of a hazard: a number, ``'never'`` (P stays ahead up to 6 h) or ``null`` (no daily model to compare). */
  function crossing(data, hazard) {
    if (!(data.star || []).some((r) => r.hazard === hazard && r.series === 'D_B')) return null;
    const lead = (data.crossing || {})[hazard];
    return finite(lead) ? lead : 'never';
  }

  /** The star figure of a hazard: ``{series: [{id, points: [{lead, v, n}]}], lo, hi, crossing}``; ``lo..hi`` always holds the zero. */
  function star(data, hazard) {
    const series = CURVES.map((id) => ({
      id,
      points: (data.star || []).filter((r) => r.hazard === hazard && r.series === id && finite(r.bss_vs_C))
        .map((r) => ({ lead: r.lead, v: r.bss_vs_C, n: r.n_cases })).sort((a, b) => a.lead - b.lead),
    })).filter((s) => s.points.length);
    const values = series.flatMap((s) => s.points.map((p) => p.v));
    return { series, lo: Math.min(0, ...values), hi: Math.max(0, ...values), crossing: crossing(data, hazard) };
  }

  const relRows = (data, hazard, series) => (data.reliability || []).filter((r) => r.hazard === hazard && r.series === series);

  /** The series that have at least one case in the reliability table of a hazard, N* first. */
  const relSeries = (data, hazard) => SERIES.filter((s) => relRows(data, hazard, s).some((r) => r.n > 0));

  /** One point per bin with cases: ``{x, y, lo, hi, n, bin, floor}``; ``floor`` marks a point drawn on the floor of an axis. */
  const relPoints = (data, hazard, series) => relRows(data, hazard, series).filter((r) => r.n > 0)
    .map((r) => ({ x: r.p_mean, y: r.o_freq, lo: r.ci_lo, hi: r.ci_hi, n: r.n, bin: [r.bin_lo, r.bin_hi], floor: r.p_mean < FLOOR || r.o_freq < FLOOR }));

  const nowverif = (AWR.nowverif = { logPos, crossing, star, relSeries, relPoints });

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = nowverif;
    return; // node: the pure half only
  }

  // =================================================================== the section (browser only)
  const h = AWR.h, t = (k, p) => AWR.t(k, p);
  const NS = 'http://www.w3.org/2000/svg';
  const svg = (tag, attrs, ...kids) => {
    const el = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null) el.setAttribute(k, String(v));
    for (const k of kids.flat()) if (k) el.appendChild(typeof k === 'string' ? document.createTextNode(k) : k);
    return el;
  };
  const num = (v, d) => (finite(v) ? AWR.num(v, d) : '–');
  const pct = (v, d = 1) => (finite(v) ? `${AWR.num(100 * v, d)} %` : '–');
  const interval = (lo, hi, d) => (finite(lo) && finite(hi) ? `${AWR.num(lo, d)} … ${AWR.num(hi, d)}` : '–');
  const name = (series) => t('nowverif.series.' + series);
  const VERDICTS = { demostrado: 'demonstrated', peor: 'worse', 'no demostrado': 'not_demonstrated', 'n/r': 'nr', 'no aplica': 'not_applicable' };
  const verdict = (v) => (VERDICTS[v] ? t('nowverif.verdict.' + VERDICTS[v]) : '–');
  nowverif.fmt = { num, interval, verdict, name }; // the same formats for the 0-6 h block of the Summary tab (summary.js)

  function table(heads, rows, cls) {
    return h('div', { class: 'nv-scroll' }, h('table', { class: 'grid vtable ' + (cls || '') },
      h('thead', {}, h('tr', {}, heads.map((k) => h('th', { scope: 'col', text: t(k) })))),
      h('tbody', {}, rows.map((r) => h('tr', {}, h('th', { scope: 'row', text: r[0] }), r.slice(1).map((c) => h('td', { text: c })))))));
  }
  const folded = (key, el) => h('details', { class: 'cmp-more' }, h('summary', { text: t(key) }), el);

  function starChart(s, title) {
    const W = 420, H = 270, L = 48, R = 12, T = 12, B = 36, PW = W - L - R, PH = H - T - B;
    const span = (s.hi - s.lo) || 1, lo = s.lo - 0.05 * span, hi = s.hi + 0.05 * span;
    const X = (lead) => L + ((lead - 1) / 5) * PW, Y = (v) => T + PH * (1 - (v - lo) / (hi - lo));
    const el = svg('svg', { class: 'nv-chart', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': title }, svg('title', {}, title));
    for (let i = 0; i <= 4; i++) {
      const v = lo + (i / 4) * (hi - lo);
      el.appendChild(svg('line', { class: 'rel-grid', x1: L, x2: W - R, y1: Y(v), y2: Y(v) }));
      el.appendChild(svg('text', { class: 'rel-tick', x: L - 5, y: Y(v) + 3.5, 'text-anchor': 'end' }, AWR.num(v, 2)));
    }
    el.appendChild(svg('line', { class: 'rel-diag', x1: L, x2: W - R, y1: Y(0), y2: Y(0) }));
    for (let lead = 1; lead <= 6; lead++) el.appendChild(svg('text', { class: 'rel-tick', x: X(lead), y: T + PH + 13, 'text-anchor': 'middle' }, `+${lead}`));
    el.appendChild(svg('text', { class: 'rel-tick', x: L + PW / 2, y: H - 6, 'text-anchor': 'middle' }, t('nowverif.lead')));
    if (finite(s.crossing)) el.appendChild(svg('line', { class: 'nv-cross', x1: X(s.crossing), x2: X(s.crossing), y1: T, y2: T + PH }));
    for (const line of s.series) {
      el.appendChild(svg('polyline', { class: 'nv-line nv-' + line.id, points: line.points.map((p) => `${X(p.lead)},${Y(p.v)}`).join(' ') }));
      for (const p of line.points) {
        el.appendChild(svg('circle', { class: 'nv-dot nv-' + line.id, cx: X(p.lead), cy: Y(p.v), r: 3 },
          svg('title', {}, `${name(line.id)} +${p.lead} h: ${AWR.num(p.v, 3)} (n = ${AWR.num(p.n, 0)})`)));
      }
    }
    return el;
  }

  function starFigure(data, hazard) {
    const s = star(data, hazard);
    const box = h('figure', { class: 'nv-fig nv-star', 'data-risk': hazard }, h('h4', { text: t('risk.' + hazard) }));
    if (!s.series.length) { box.appendChild(h('p', { class: 'nodata-msg', text: t('perf.none') })); return box; }
    box.appendChild(starChart(s, `${t('risk.' + hazard)}: ${t('nowverif.star')}`));
    box.appendChild(h('p', { class: 'nv-legend small' }, s.series.map((l) => h('span', {}, h('i', { class: 'nv-key nv-' + l.id, 'aria-hidden': 'true' }), ` ${name(l.id)}`))));
    if (s.crossing !== null) {
      box.appendChild(h('figcaption', { class: 'small muted', text: s.crossing === 'never' ? t('nowverif.crossing_never') : t('nowverif.crossing', { lead: s.crossing }) }));
    }
    const rows = s.series.flatMap((l) => l.points.map((p) => [name(l.id), `+${p.lead}`, AWR.num(p.v, 3), AWR.num(p.n, 0)]));
    box.appendChild(folded('perf.table', table(['nowverif.col.series', 'nowverif.lead', 'nowverif.col.bss', 'perf.n'], rows)));
    return box;
  }

  /** Reliability on logarithmic scales: diagonal, points with their Wilson whisker and, under them, the cases per bin. */
  function relChart(pts, title) {
    const W = 300, H = 340, L = 44, R = 16, T = 12, PW = W - L - R, PH = 226, HY = T + PH + 44, HH = 50;
    const X = (v) => L + logPos(v) * PW, Y = (v) => T + PH * (1 - logPos(v));
    const el = svg('svg', { class: 'rel-chart', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': title }, svg('title', {}, title));
    for (const v of [0.001, 0.01, 0.1, 1]) {
      el.appendChild(svg('line', { class: 'rel-grid', x1: L, x2: W - R, y1: Y(v), y2: Y(v) }));
      el.appendChild(svg('line', { class: 'rel-grid', x1: X(v), x2: X(v), y1: T, y2: T + PH }));
      el.appendChild(svg('text', { class: 'rel-tick', x: L - 5, y: Y(v) + 3.5, 'text-anchor': 'end' }, `${AWR.num(100 * v, v < 0.01 ? 1 : 0)} %`));
      el.appendChild(svg('text', { class: 'rel-tick', x: X(v), y: T + PH + 12, 'text-anchor': 'middle' }, `${AWR.num(100 * v, v < 0.01 ? 1 : 0)} %`));
    }
    el.appendChild(svg('line', { class: 'rel-diag', x1: X(FLOOR), y1: Y(FLOOR), x2: X(1), y2: Y(1) }));
    for (const q of pts) {
      if (finite(q.lo) && finite(q.hi)) el.appendChild(svg('line', { class: 'rel-wh', x1: X(q.x), x2: X(q.x), y1: Y(q.lo), y2: Y(q.hi) }));
      const tip = `${pct(q.bin[0])} - ${pct(q.bin[1])}: ${pct(q.x, 2)} → ${pct(q.y, 2)} (n = ${AWR.num(q.n, 0)})`;
      el.appendChild(svg('circle', { class: 'rel-pt' + (q.floor || q.n < 30 ? ' few' : ''), cx: X(q.x), cy: Y(q.y), r: 4 }, svg('title', {}, tip)));
    }
    const maxN = Math.max(0, ...pts.map((q) => q.n));
    el.appendChild(svg('line', { class: 'rel-grid', x1: L, x2: W - R, y1: HY + HH, y2: HY + HH }));
    for (const q of pts) {
      const f = AWR.perf.logBar(q.n, maxN), x0 = X(q.bin[0]), x1 = X(q.bin[1]);
      el.appendChild(svg('rect', { class: 'rel-bar', x: x0 + 1, y: HY + HH * (1 - f), width: Math.max(1, x1 - x0 - 2), height: HH * f }, svg('title', {}, `n = ${AWR.num(q.n, 0)}`)));
    }
    el.appendChild(svg('text', { class: 'rel-tick', x: L, y: HY - 8 }, t('perf.hist')));
    return el;
  }

  function relFigure(data, hazard) {
    const found = relSeries(data, hazard);
    const box = h('figure', { class: 'rel-fig nv-rel', 'data-risk': hazard });
    const body = h('div', { class: 'rel-body' });
    if (!found.length) { box.append(h('h4', { text: t('risk.' + hazard) }), h('p', { class: 'nodata-msg', text: t('perf.none') })); return box; }
    const sel = h('select', { 'aria-label': `${t('risk.' + hazard)}: ${t('nowverif.col.series')}` }, found.map((s) => h('option', { value: s, text: name(s) })));
    const paint = () => {
      const pts = relPoints(data, hazard, sel.value || found[0]);
      const rows = pts.map((q) => [`${pct(q.bin[0])} - ${pct(q.bin[1])}`, AWR.num(q.n, 0), pct(q.x, 2), pct(q.y, 2), `${pct(q.lo, 2)} - ${pct(q.hi, 2)}`]);
      body.replaceChildren(relChart(pts, `${t('risk.' + hazard)}: ${t('nowverif.reliability')}`),
        folded('perf.table', table(['perf.bin', 'perf.n', 'perf.said', 'perf.seen', 'perf.interval'], rows, 'rel-table')));
    };
    sel.addEventListener('change', paint);
    paint();
    box.append(h('div', { class: 'rel-head' }, h('h4', { text: t('risk.' + hazard) }), sel), body, h('figcaption', { class: 'small muted', text: t('perf.wilson') }));
    return box;
  }

  function principalTable(data) {
    return table(['nowverif.col.contrast', 'nowverif.col.diff', 'perf.interval', 'nowverif.col.p_adj', 'perf.n', 'nowverif.col.verdict', 'nowverif.col.verdict_14d', 'nowverif.col.airports'],
      data.principal.map((r) => [
        `${r.contrast_id} · ${t('risk.' + r.hazard)}: ${name('N')} − ${name(r.comparator)}`,
        num(r.estimate, 5), interval(r.ci_lo, r.ci_hi, 5), num(r.p_adj, 4), num(r.n_cases, 0), verdict(r.verdict), verdict(r.verdict_14d),
        r.airports ? r.airports.split(',').join(', ') : '–']), 'nv-principal');
  }

  function successList(data) {
    return h('ul', { class: 'labels' }, HAZARDS.filter((hz) => data.success[hz]).map((hz) => {
      const s = data.success[hz];
      const earlier = s.rival === 'D_A0' ? ` · ${t('nowverif.earlier_headline')}` : '';
      return h('li', { text: `${t('risk.' + hz)}: ${t('nowverif.success.' + s.reading)} (${t('nowverif.col.bss_p')}: ${num(s.bss_vs_P, 3)})${earlier}` });
    }));
  }

  const metricsTable = (data) => table(['nowverif.col.contrast', 'perf.n', 'nowverif.col.brier', 'nowverif.col.brier_ref', 'nowverif.col.bss_any'],
    data.metrics.map((r) => [`${t('risk.' + r.hazard)}: ${name(r.series)} / ${name(r.reference)}`, num(r.n_cases, 0), num(r.brier, 5), num(r.brier_reference, 5), num(r.bss, 3)]));

  const scoresTable = (data) => table(['nowverif.col.series', 'perf.n', 'nowverif.col.reliability_term', 'nowverif.col.auc', 'perf.interval', 'nowverif.col.pod', 'nowverif.col.far', 'nowverif.col.csi'],
    data.scores.map((r) => [`${t('risk.' + r.hazard)}: ${name(r.series)}`, num(r.n_cases, 0), num(r.reliability_term, 6), num(r.auc, 3), interval(r.auc_ci_lo, r.auc_ci_hi, 3), num(r.pod, 3), num(r.far, 3), num(r.csi, 3)]));

  const airportsTable = (data) => table(['table.airport', 'nowverif.col.events', 'nowverif.col.event_share', 'nowverif.col.brier_share'],
    data.airports.map((r) => [`${t('risk.' + r.hazard)}: ${r.icao}`, num(r.events, 0), pct(r.event_share), pct(r.brier_share)]));

  /** Protocol 13.1: the cases of each contrast by lead and version, over its airports. */
  function coverageTable(data) {
    const c = data.coverage;
    return table(['nowverif.col.contrast', 'nowverif.lead', 'nowverif.col.version', 'perf.n', 'nowverif.col.n_model', 'nowverif.col.n_comparator', 'nowverif.col.n_paired'],
      c.rows.map((row) => {
        const r = Object.fromEntries(c.columns.map((k, i) => [k, row[i]]));
        return [`${r.contrast_id} · ${t('risk.' + r.hazard)}`, `+${r.lead}`, String(r.version), num(r.n_cases, 0), num(r.n_model, 0), num(r.n_comparator, 0), num(r.n_paired, 0)];
      }));
  }

  /** The section of the Verification tab, or ``null`` when the site has no ``static/nowverif``. */
  AWR.nowVerifSection = function () {
    const data = AWR.data['static/nowverif'];
    if (!data) return null;
    const section = h('section', { class: 'vblock nv-section', id: 'v-nowcast', 'data-state': data.state }, h('h2', { text: t('nowverif.title') }));
    if (data.state !== 'opened') {
      if (data.state === 'pending' && !AWR.staticDay()) section.appendChild(h('p', { class: 'cmp-lead', text: t('nowcast.label.pending') }));
      section.appendChild(h('p', { class: 'nodata-msg', text: t(data.state === 'pending' ? 'nowverif.pending' : 'nowverif.unavailable') }));
      return section;
    }
    section.append(
      h('p', { class: 'cmp-lead', text: t('nowcast.label.test') }),
      h('h3', { text: t('nowverif.principal') }), successList(data), principalTable(data), h('p', { class: 'small muted', text: t('nowverif.principal_note') }),
      h('h3', { text: t('nowverif.star') }), h('p', { class: 'small muted', text: t('nowverif.descriptive') }),
      h('div', { class: 'nv-grid' }, HAZARDS.map((hz) => starFigure(data, hz))),
      h('h3', { text: t('nowverif.reliability') }), h('div', { class: 'rel-grid-wrap' }, HAZARDS.map((hz) => relFigure(data, hz))),
      folded('nowverif.metrics', metricsTable(data)), folded('nowverif.scores', scoresTable(data)), folded('nowverif.airports', airportsTable(data)), folded('nowverif.coverage', coverageTable(data)));
    return section;
  };
})(typeof window !== 'undefined' ? window : globalThis);
