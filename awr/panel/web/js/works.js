/* Phase 7 panel: the «Does it work?» screen (¿Acierta?).
 *
 * The answer first: when the model says 80 % it happens about 80 % of the time (``static/perf``), three figures that keep it honest (``static/vsraw``: the error
 * removed against the raw ECMWF and NOAA forecasts at Madrid and Málaga and the airports where it does not clearly improve), and two real days at Madrid, a hit and
 * a false alarm, chosen by a fixed rule written on the page (``static/cases``, ``scripts/phase7_panel_cases.py``).  Then four steps in plain words and, folded, the
 * previous Model performance tab (the tables by airport and hazard) and the previous How it works diagrams, unchanged: they are drawn by their own screens
 * (verification.js, howitworks.js) into the folds.  Pure half first (``node --test tests/js/works.test.js``).
 */
(function (root) {
  'use strict';
  const AWR = (root.AWR = root.AWR || {});
  AWR.data = AWR.data || {};

  /** The class of a bar: grey below 10 %, amber below 40 %, red from 40 % (the presentation thresholds of the whole panel). */
  const barClass = (p) => (p === null || p === undefined ? 'n' : p < 0.1 ? 'g' : p < 0.4 ? 'a' : 'r');
  /** A probability as a bar label: ``>99`` and ``<1`` at the ends, whole percent between. */
  const pLabel = (p) => (p > 0.99 ? '>99' : p < 0.01 ? '<1' : String(Math.round(p * 100)));

  /**
   * The three figures of the left column from ``static/vsraw``: ``{madrid, malaga}`` (per cent less error than the raw ensemble, phase 2) and ``{notClear, total}``,
   * the airports whose wind does not clearly improve on it (the lower end of the interval is not above zero, or the cell has no comparison).  The arm is the one the
   * public copy opens with (B); Madrid and Málaga have no arms, only a ``vs_raw``.
   */
  function rawFigures(cells, airports) {
    const out = { madrid: null, malaga: null, madridPeriod: null, malagaPeriod: null, notClear: 0, total: 0 };
    for (const icao of airports) {
      const c = cells && cells[`${icao}|wind`];
      if (!c) continue;
      const v = (c.by_arm && c.by_arm.B) || c.vs_raw || null;
      const pct = v ? (v.pct_less_error !== undefined ? v.pct_less_error : null) : null;
      const lo = v && Array.isArray(v.ci) ? v.ci[0] : null;
      out.total += 1;
      if (!(c.available && pct !== null && lo !== null && lo > 0)) out.notClear += 1;
      const per = v && typeof v.period === 'string' ? v.period : null; // the years of the figure, from the file
      if (icao === 'LEMD') { out.madrid = pct; out.madridPeriod = per; }
      if (icao === 'LEMG') { out.malaga = pct; out.malagaPeriod = per; }
    }
    return out;
  }

  AWR.works = { barClass, pLabel, rawFigures };

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = AWR.works;
    return; // node: the pure half only
  }

  // =================================================================== the screen (browser only)
  const h = AWR.h, t = (k, p) => AWR.t(k, p);
  let ui = null;

  const monthYear = (iso) => new Intl.DateTimeFormat(AWR.state.lang === 'es' ? 'es-ES' : 'en-GB', { month: 'long', year: 'numeric', timeZone: 'UTC' }).format(new Date(iso + 'T00:00:00Z'));

  function reliability(perf) {
    const rel = ((perf && perf.by_risk && perf.by_risk.wind) || {}).reliability || [];
    const K = 330, L = 44, T = 10, NS = 'http://www.w3.org/2000/svg';
    const el = (tag, a, txt) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(a || {})) e.setAttribute(k, v); if (txt !== undefined) e.textContent = txt; return e; };
    const svg = el('svg', { class: 'wk-rel', viewBox: `0 0 ${K + L + 14} ${K + T + 42}`, role: 'img', 'aria-label': t('wk.rel.title') });
    svg.appendChild(el('rect', { x: L, y: T, width: K, height: K, rx: 6, class: 'wk-plot' }));
    for (const v of [0, 25, 50, 75, 100]) {
      const x = L + (v / 100) * K, y = T + K - (v / 100) * K;
      svg.appendChild(el('line', { x1: L, x2: L + K, y1: y, y2: y, class: 'wk-grid' }));
      svg.appendChild(el('text', { x: L - 8, y: y + 4, class: 'wk-tick', 'text-anchor': 'end' }, String(v)));
      svg.appendChild(el('text', { x, y: T + K + 18, class: 'wk-tick', 'text-anchor': 'middle' }, String(v)));
    }
    svg.appendChild(el('line', { x1: L, y1: T + K, x2: L + K, y2: T, class: 'wk-diag' }));
    for (const b of rel) {
      if (b.obs_freq === null || b.obs_freq === undefined || b.mean_p === null) continue;
      const c = el('circle', { cx: L + b.mean_p * K, cy: T + K - b.obs_freq * K, r: 7.5, class: 'wk-dot' });
      c.appendChild(el('title', {}, `${t('perf.said')} ${AWR.pct(b.mean_p, 0)} % · ${t('perf.seen')} ${AWR.pct(b.obs_freq, 0)} % · ${AWR.num(b.n, 0)} ${t('perf.n').toLowerCase()}`));
      svg.appendChild(c);
    }
    svg.appendChild(el('text', { x: L + K / 2, y: T + K + 38, class: 'wk-axis', 'text-anchor': 'middle' }, t('wk.rel.axis')));
    return svg;
  }

  function figure(value, text) { return h('div', { class: 'wk-fig' }, h('b', { text: value }), h('span', { text })); }

  function leftCard(perf, period) {
    const cells = (AWR.data['static/vsraw'] || {}).cells || {};
    const f = rawFigures(cells, AWR.AIRPORTS);
    const wind = (perf && perf.by_risk && perf.by_risk.wind) || {};
    const figs = [];
    const err = (pct, city, per) => figure(`${AWR.num(pct, 0)} %`, t('wk.fig.err', { city }) + (per ? ` (${per})` : ''));
    if (f.madrid !== null) figs.push(err(f.madrid, AWR.cityOf('LEMD'), f.madridPeriod));
    if (f.malaga !== null) figs.push(err(f.malaga, AWR.cityOf('LEMG'), f.malagaPeriod));
    if (f.total) figs.push(figure(`${f.notClear}/${f.total}`, t('wk.fig.no')));
    return h('section', { class: 'wk-left card-like' }, h('h2', { text: t('wk.rel.title') }), h('p', { class: 'muted wk-subline', text: t('wk.rel.sub', { n: wind.cells || 10 }) + (period.length === 2 ? ' ' + t('wk.rel.when', { from: monthYear(period[0]), to: monthYear(period[1]) }) : '') }), reliability(perf), h('div', { class: 'wk-figs' }, figs));
  }

  function caseCard(c, kind) {
    const lang = AWR.state.lang, peak = Math.max(...c.rows.map((r) => r.p));
    const date = AWR.longDate(c.day, lang);
    const cols = c.rows.map((r) => {
      const cls = barClass(r.p), hh = String(new Date(r.valid).getUTCHours()).padStart(2, '0');
      return h('div', { class: 'wk-col' }, h('div', { class: 'wk-barwrap' }, h('b', { class: 'wk-pv', text: pLabel(r.p) }), h('i', { class: `wk-bar ${cls}`, style: `height:${Math.max(3, Math.round(r.p * 100))}px` })),
        h('span', { class: 'wk-hh', text: `${hh} h` }), r.gust_kt === null ? h('span', { class: 'wk-gust na' }) : h('span', { class: 'wk-gust ' + (r.over === null ? 'na' : r.over ? 'over' : 'ok'), title: r.over === null ? t('fl.nodata') : '', text: AWR.num(r.gust_kt, 0) }));
    });
    return h('section', { class: 'wk-case ' + kind, 'aria-label': t(kind === 'hit' ? 'wk.case.hit' : 'wk.case.fa', { city: AWR.cityOf(c.site) }) },
      h('p', { class: 'wk-kind', text: t(kind === 'hit' ? 'wk.case.hit' : 'wk.case.fa', { city: AWR.cityOf(c.site) }) }),
      h('h3', { text: kind === 'hit' ? t('wk.case.hit_t', { date }) : t('wk.case.fa_t', { date, p: Math.round(peak * 100) }) }),
      h('div', { class: 'wk-bars' }, cols),
      h('p', { class: 'wk-legend muted' }, h('span', { text: t('wk.case.bars') }), h('span', { text: t('wk.case.circ') })));
  }

  function steps() {
    return h('section', { class: 'wk-steps-box' }, h('h2', { text: t('wk.how.title') }), h('ol', { class: 'wk-steps' }, [['wk.s1', 'wk.s1d'], ['wk.s2', 'wk.s2d'], ['wk.s3', 'wk.s3d'], ['wk.s4', 'wk.s4d']].map(([a, b], n) => h('li', {}, h('span', { class: 'wk-n', text: String(n + 1) }), h('b', { text: t(a) }), h('p', { text: t(b) })))));
  }

  function fold(id, summary, screen, open) {
    const body = h('div', { class: 'wk-embed', 'data-screen': screen });
    const d = h('details', { class: 'wk-fold', id, open: open ? true : null }, h('summary', { text: summary }), body);
    const draw = () => { if (d.open && !body.firstChild && AWR.screens[screen] && ui) { ui.drawn.add(screen); AWR.screens[screen].render(body); } };
    d.addEventListener('toggle', draw);
    if (open) setTimeout(draw, 0);
    return d;
  }

  function build() {
    const perf = AWR.data['static/perf'], cs = AWR.data['static/cases'] || { cases: [] };
    const part = AWR.state.part, openHow = part === 'how' || !!AWR.state.view, openRes = part === 'res';
    const byId = Object.fromEntries((cs.cases || []).map((c) => [c.id, c]));
    const right = h('div', { class: 'wk-cases' }, byId.hit ? caseCard(byId.hit, 'hit') : null, byId.false_alarm ? caseCard(byId.false_alarm, 'fa') : null,
      cs.rule ? h('p', { class: 'wk-rule muted small' }, h('b', { text: t('wk.case.rule') + '. ' }), cs.rule[AWR.state.lang] || cs.rule.en) : null);
    const per = cs.period || [];
    const more = h('details', { class: 'wk-more', open: openHow || openRes ? true : null },
      h('summary', {}, h('span', { text: t('wk.details') }), h('span', { class: 'wk-show', text: t('wk.show') })),
      h('p', { class: 'muted small', text: t('wk.d.table') }), h('p', { class: 'muted small', text: t('wk.d.note') }),
      fold('wk-res', t('wk.d.res'), 'verification', openRes), fold('wk-how', t('wk.d.how'), 'how', openHow));
    ui.root.replaceChildren(h('div', { class: 'wk' },
      h('div', { class: 'wk-head' }, h('h1', { text: t('wk.title') }), per.length === 2 ? h('span', { class: 'wk-sub', text: t('wk.sub', { from: monthYear(per[0]), to: monthYear(per[1]) }) }) : null),
      h('div', { class: 'wk-grid-top' }, right, leftCard(perf, per)), steps(), more));
  }

  AWR.registerScreen('works', {
    render(view) {
      ui = { root: view, drawn: new Set() };
      const mine = ui;
      Promise.all([AWR.tryLoad('static/perf'), AWR.tryLoad('static/cases'), AWR.tryLoad('static/nowverif')]).then(() => { if (ui === mine) build(); }).catch((e) => AWR.showError(e));
    },
    update(view, changed) {
      if (!ui || !ui.drawn) return;
      if (changed.includes('view') && ui.drawn.has('how') && AWR.screens.how.update) AWR.screens.how.update(view, ['view']);
    },
    destroy() {
      if (ui) for (const s of ui.drawn) if (AWR.screens[s] && AWR.screens[s].destroy) AWR.screens[s].destroy();
      ui = null;
    },
  });
})(typeof window !== 'undefined' ? window : globalThis);
