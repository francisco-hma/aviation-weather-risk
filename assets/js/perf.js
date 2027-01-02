/* Phase 7 panel, task T10: «Model performance» (Rendimiento del modelo): reliability diagrams and skill by lead window, from ``static/perf``
 * (``results/phase7/panel/perf_final.json``, ``awr.panel.perf_final``).
 *
 * Wind and fog are descriptive, computed after the 2025+ test was opened (not a contrast of the plan; the definitive verification is the 2027 window).  The altitude
 * tables are those that phases 4, 5 and 6 published, unchanged, and have no interval.  Nothing is computed here: every figure is read from the file, and a cell with
 * fewer than 5 events in the test says "not evaluable" with its count.  Pure half first (``node --test tests/js/perf.test.js``), then the section.
 */
(function (root) {
  'use strict';
  const AWR = (root.AWR = root.AWR || {});
  const P = (AWR.perf = AWR.perf || {});
  const MIN_EVENTS = 5;
  const WINDOWS = ['9-24', '27-48', '51-72'];

  /** The points of a reliability table: bins with no case have no point.  ``{x, y, lo, hi, n, few}``; ``few`` under 30 cases (hollow marker). */
  P.points = function (rel) {
    return (Array.isArray(rel) ? rel : []).filter((b) => b && b.n > 0 && Number.isFinite(b.mean_p) && Number.isFinite(b.obs_freq))
      .map((b) => ({ x: b.mean_p, y: b.obs_freq, lo: b.ci && Number.isFinite(b.ci[0]) ? b.ci[0] : null, hi: b.ci && Number.isFinite(b.ci[1]) ? b.ci[1] : null, n: b.n, few: b.n < 30, bin: [b.lo, b.hi] }));
  };

  /** Height of a count bar as a fraction of the track, on a log scale (the counts run from tens to hundreds of thousands). */
  P.logBar = function (n, maxN) { return !(n > 0) || !(maxN > 0) ? 0 : Math.log10(n + 1) / Math.log10(maxN + 1); };

  /** Events of a cell in the test: the 'all' window's ``n_events`` (``null`` when the file has none). */
  P.events = function (cell) {
    const w = ((cell && cell.skill_by_window) || []).find((x) => x.window === 'all');
    return w && Number.isFinite(w.n_events) ? w.n_events : null;
  };
  /** Fewer than 5 events in the test: not evaluable (a cell with no count is taken as evaluable). */
  P.evaluable = function (cell) { const e = P.events(cell); return e === null || e >= MIN_EVENTS; };

  /**
   * The skill by lead window against climatology of a cell: ``[{window, p, lo, hi, events, ok}]`` (``p`` in percent; ``ok`` false under 5 events).  Fog only has the
   * 'all' window in the file: then that one is given alone.
   */
  P.windowBars = function (cell) {
    const sw = (cell && cell.skill_by_window) || [];
    const pick = (w) => {
      const x = sw.find((y) => y.window === w);
      if (!x || !x.bss_vs_c || !Number.isFinite(x.bss_vs_c.est)) return null;
      const ci = x.bss_vs_c.ci;
      return { window: w, p: 100 * x.bss_vs_c.est, lo: ci && Number.isFinite(ci[0]) ? 100 * ci[0] : NaN, hi: ci && Number.isFinite(ci[1]) ? 100 * ci[1] : NaN, events: x.n_events, ok: x.n_events >= MIN_EVENTS, few: !!x.low_events };
    };
    const three = WINDOWS.map(pick).filter(Boolean);
    return three.length ? three : [pick('all')].filter(Boolean);
  };

  /** The whole-window skill against climatology of a cell as a matrix figure (``{p, lo, hi, events, source}``), or ``null`` (no figure, or fewer than 5 events). */
  P.allBar = function (cell) {
    const w = ((cell && cell.skill_by_window) || []).find((x) => x.window === 'all');
    if (!w || !w.bss_vs_c || !Number.isFinite(w.bss_vs_c.est) || !(w.n_events >= MIN_EVENTS)) return null;
    const ci = w.bss_vs_c.ci;
    return { p: 100 * w.bss_vs_c.est, lo: ci && Number.isFinite(ci[0]) ? 100 * ci[0] : NaN, hi: ci && Number.isFinite(ci[1]) ? 100 * ci[1] : NaN, events: w.n_events, source: cell.source };
  };

  /** Airports that have a reliability table for a surface risk, in the order of the file. */
  P.airportsOf = function (perf, risk) {
    return Object.keys((perf && perf.cells) || {}).filter((k) => k.endsWith('|' + risk) && perf.cells[k].available && (perf.cells[k].reliability || []).length).map((k) => k.split('|')[0]);
  };

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = P;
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
  const pick = (o, lang) => (o ? o[lang] || o.en : '');
  const pctTick = (v) => `${AWR.num(100 * v, 0)} %`;

  /** One reliability diagram: perfect diagonal, points with their Wilson whisker, and under it the counts per bin (log scale).  ``raw`` is a second table (hollow squares). */
  function chart(rel, raw, titleText) {
    const W = 300, H = 340, L = 44, R = 22, T = 12, PW = W - L - R, PH = 226, HY = T + PH + 44, HH = 50;
    const X = (v) => L + v * PW, Y = (v) => T + PH * (1 - v);
    const s = svg('svg', { class: 'rel-chart', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': titleText });
    s.appendChild(svg('title', {}, titleText));
    for (const v of [0, 0.25, 0.5, 0.75, 1]) {
      s.appendChild(svg('line', { class: 'rel-grid', x1: L, x2: W - R, y1: Y(v), y2: Y(v) }));
      s.appendChild(svg('text', { class: 'rel-tick', x: L - 5, y: Y(v) + 3.5, 'text-anchor': 'end' }, pctTick(v)));
      s.appendChild(svg('text', { class: 'rel-tick', x: X(v), y: T + PH + 12, 'text-anchor': 'middle' }, pctTick(v)));
    }
    s.appendChild(svg('line', { class: 'rel-diag', x1: X(0), y1: Y(0), x2: X(1), y2: Y(1) }));
    const draw = (pts, cls) => {
      for (const q of pts) {
        if (q.lo !== null && q.hi !== null) {
          s.appendChild(svg('line', { class: 'rel-wh', x1: X(q.x), x2: X(q.x), y1: Y(q.lo), y2: Y(q.hi) }));
          s.appendChild(svg('line', { class: 'rel-wh', x1: X(q.x) - 3, x2: X(q.x) + 3, y1: Y(q.lo), y2: Y(q.lo) }));
          s.appendChild(svg('line', { class: 'rel-wh', x1: X(q.x) - 3, x2: X(q.x) + 3, y1: Y(q.hi), y2: Y(q.hi) }));
        }
        const tip = `${AWR.num(100 * q.bin[0], 0)}-${AWR.num(100 * q.bin[1], 0)} %: ${AWR.pct(q.x, 1)} % → ${AWR.pct(q.y, 1)} % (n = ${AWR.num(q.n, 0)})`;
        const dot = cls === 'raw' ? svg('rect', { class: 'rel-pt raw', x: X(q.x) - 3.5, y: Y(q.y) - 3.5, width: 7, height: 7 }, svg('title', {}, tip))
          : svg('circle', { class: 'rel-pt' + (q.few ? ' few' : ''), cx: X(q.x), cy: Y(q.y), r: 4 }, svg('title', {}, tip));
        s.appendChild(dot);
      }
    };
    if (raw) draw(P.points(raw), 'raw');
    draw(P.points(rel), 'ours');
    // the counts per bin, under the diagram, on a log scale
    const maxN = Math.max(0, ...rel.map((b) => b.n));
    s.appendChild(svg('line', { class: 'rel-grid', x1: L, x2: W - R, y1: HY + HH, y2: HY + HH }));
    const bw = PW / (rel.length || 10);
    rel.forEach((b, i) => {
      const f = P.logBar(b.n, maxN);
      if (f > 0) s.appendChild(svg('rect', { class: 'rel-bar', x: L + i * bw + 1, y: HY + HH * (1 - f), width: Math.max(1, bw - 2), height: HH * f }, svg('title', {}, `${AWR.num(100 * b.lo, 0)}-${AWR.num(100 * b.hi, 0)} %: n = ${AWR.num(b.n, 0)}`)));
    });
    s.appendChild(svg('text', { class: 'rel-tick', x: L, y: HY - 8 }, t('perf.hist')));
    return s;
  }

  function binTable(rel) {
    return h('table', { class: 'grid vtable rel-table' }, h('thead', {}, h('tr', {}, ['perf.bin', 'perf.n', 'perf.said', 'perf.seen', 'perf.interval'].map((k) => h('th', { scope: 'col', text: t(k) })))),
      h('tbody', {}, rel.filter((b) => b.n > 0).map((b) => h('tr', {}, h('th', { scope: 'row', text: `${AWR.num(100 * b.lo, 0)}-${AWR.num(100 * b.hi, 0)} %` }), h('td', { text: AWR.num(b.n, 0) }),
        h('td', { text: Number.isFinite(b.mean_p) ? `${AWR.pct(b.mean_p, 1)} %` : '' }), h('td', { text: Number.isFinite(b.obs_freq) ? `${AWR.pct(b.obs_freq, 1)} %` : '' }),
        h('td', { text: b.ci ? `${AWR.pct(b.ci[0], 1)} - ${AWR.pct(b.ci[1], 1)} %` : '' })))));
  }

  /** A reliability block for a risk: a select (all, pooled, by default; one airport) for the surface risks, or the phase table for the altitude ones. */
  function block(perf, risk) {
    const lang = AWR.state.lang;
    const surface = risk === 'wind' || risk === 'fog';
    const box = h('figure', { class: 'rel-fig', 'data-risk': risk });
    const body = h('div', { class: 'rel-body' });
    const cap = h('figcaption', { class: 'small muted' });
    const sel = surface ? h('select', { 'aria-label': `${t('risk.' + risk)}: ${t('table.airport')}` }, h('option', { value: '' }, t('perf.all')), ...P.airportsOf(perf, risk).map((a) => h('option', { value: a, text: a }))) : null;
    const paint = () => {
      const key = surface ? (sel.value ? `${sel.value}|${risk}` : null) : `iberia_baleares|${risk}`;
      const src = key ? perf.cells[key] : (perf.by_risk && perf.by_risk[risk]);
      body.replaceChildren();
      if (!src || !(src.reliability || []).length) { body.appendChild(h('p', { class: 'nodata-msg', text: t('perf.none') })); cap.textContent = ''; return; }
      if (key && !P.evaluable(src)) { // fewer than 5 events: no diagram, and the raw count is said
        const n = P.events(src), k = risk === 'fog' ? 'cmp.noeval_fog' : 'cmp.noeval_event';
        body.appendChild(h('p', { class: 'nodata-msg', text: t(n === 1 ? k + '_one' : k, { n: AWR.num(n, 0) }) }));
        cap.textContent = '';
        return;
      }
      const rel = src.reliability, raw = src.reliability_raw ? src.reliability_raw.reliability : null;
      const title = `${t('risk.' + risk)}${sel && sel.value ? ' ' + sel.value : ''}: ${t('perf.title')}`;
      body.appendChild(chart(rel, raw, title));
      body.appendChild(h('details', { class: 'cmp-more' }, h('summary', { text: t('perf.table') }), binTable(rel)));
      const lab = pick(src.label || (perf.by_risk[risk] || {}).label, lang);
      cap.textContent = `${lab}${surface ? ' · ' + t('perf.wilson') : ' · ' + t('perf.noint')}${raw ? ' · ' + t('perf.raw') : ''}`;
    };
    if (sel) sel.addEventListener('change', paint);
    paint();
    box.append(h('div', { class: 'rel-head' }, h('h3', { text: t('risk.' + risk) }), AWR.expBadge(risk), sel), body, cap);
    return box;
  }

  /** The reliability section: the diagram per risk and the labels. */
  AWR.perfSection = function () {
    const perf = AWR.data['static/perf'];
    if (!perf || !perf.cells) return null;
    const legend = h('p', { class: 'small muted rel-legend' }, h('span', {}, h('i', { class: 'rel-key diag', 'aria-hidden': 'true' }), ` ${t('perf.perfect')}`), h('span', {}, h('i', { class: 'rel-key pt', 'aria-hidden': 'true' }), ` ${t('perf.ours')}`),
      h('span', {}, h('i', { class: 'rel-key few', 'aria-hidden': 'true' }), ` ${t('perf.fewcases')}`));
    return h('section', { class: 'vblock rel-section', id: 'v-reliability' }, h('h2', { text: t('perf.title') }),
      h('p', { class: 'cmp-lead' }, h('span', { class: 'cmp-final', text: t('cmp.final') }), h('span', { class: 'muted', text: ` · ${pick(perf.label, AWR.state.lang)}` })), legend,
      h('div', { class: 'rel-grid-wrap' }, ['wind', 'fog', 'icing', 'turbulence', 'contrails'].map((r) => block(perf, r))));
  };

  /**
   * The skill by lead window of one cell for the matrix: three mini bars against climatology (or the 'all' one for fog), each with its number; "not evaluable" under 5 events.
   * ``perf`` is ``static/perf``; ``key`` is ``ICAO|risk``.
   */
  AWR.perfWindowCell = function (perf, key) {
    const cell = perf && perf.cells ? perf.cells[key] : null;
    if (!cell || !cell.available) return h('td', { class: 'mx mx-none' }, h('span', { class: 'mx-na', text: cell && cell.reason ? t('cmp.na') : t('cmp.raw_pending') }));
    const bars = P.windowBars(cell);
    if (!P.evaluable(cell) || !bars.length) return h('td', { class: 'mx mx-none', title: t('cmp.noeval_tip', { raw: '' }) }, h('span', { class: 'mx-na', text: P.evaluable(cell) ? t('cmp.na') : t('cmp.noeval_short') }));
    const lang = AWR.state.lang, SC = 100;
    const groups = bars.map((b) => {
      const half = 50 * Math.min(1, Math.abs(b.p) / SC);
      const fill = h('i', { class: `mx-fill ${b.p >= 0 ? 'gain' : 'loss'} ${b.ok && !(Number.isFinite(b.lo) && b.lo <= 0 && b.hi >= 0) ? 'solid' : 'hollow'}`, style: `left:${b.p >= 0 ? 50 : 50 - half}%;width:${half}%` });
      const wh = Number.isFinite(b.lo) && Number.isFinite(b.hi) ? h('i', { class: 'mx-wh', style: `left:${50 + 50 * Math.max(-1, b.lo / SC)}%;width:${Math.max(0.5, 50 * (Math.min(1, b.hi / SC) - Math.max(-1, b.lo / SC)))}%` }) : null;
      const tip = `${t('perf.win')} ${b.window} h: ${AWR.signed ? AWR.signed(b.p) : (b.p >= 0 ? '+' : '−') + AWR.num(Math.abs(b.p), 0) + ' %'}` + (Number.isFinite(b.lo) ? ` (${AWR.num(b.lo, 0)} … ${AWR.num(b.hi, 0)})` : '') + ` · ${AWR.num(b.events, 0)} ${t('perf.events')}`;
      return h('span', { class: 'win-g', title: tip }, h('span', { class: 'mx-bar win-bar', 'aria-hidden': 'true' }, h('i', { class: 'mx-zero' }), fill, wh),
        h('b', { class: 'win-n', text: (b.p < 0 ? '−' : '+') + AWR.num(Math.abs(b.p), 0) }), h('span', { class: 'win-l', text: b.window === 'all' ? '9-72' : b.window }));
    });
    return h('td', { class: 'mx mx-win', title: pick(cell.label, lang) }, h('div', { class: 'win-row' }, groups));
  };
})(typeof window !== 'undefined' ? window : globalThis);
