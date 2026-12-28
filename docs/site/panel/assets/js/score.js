/* Phase 7 panel, task T12: the provisional scoreboard (plan 3.6, amendment E-4).
 *
 * Per airport and surface risk: cases with an observation, events and non-events, the Brier score of the model shown and of climatology
 * on the same cases and, only with the minimum sample (20 hours with the event and 20 without it), the BSS.  Below it the row says
 * "insufficient sample" and no BSS is shown.  No interval and no verdict.  Everything carries the label "provisional, not confirmatory"
 * and the fixed E-4 box.  Surface risks only: there is no truth aloft over Spain.
 *
 * The data are one file per arm (``score/provisional`` is the arm the page opens on in each cell; ``score/provisional_<ARM>`` has every
 * cell for that arm).  The model switch (``m=new``, in the URL) chooses the file; a cell the B file does not have keeps its row of
 * ``score/provisional`` and says which model it is.  The pure half (``AWR.score``) is tested in tests/js/switches.test.js.
 */
(function (root) {
  'use strict';
  const AWR = (root.AWR = root.AWR || {});
  const KEY = 'score/provisional';
  const RISKS = ['wind', 'fog'];

  /** The data keys of the scoreboard for a switch position, most specific first (``default``: the arm each cell opens on; ``new``: B). */
  function fileKeys(model) { return model === 'new' ? [`${KEY}_B`, KEY] : [KEY]; }

  /**
   * The rows of the scoreboard for a switch position: ``files`` is ``{key: score file or null}``.  Every cell takes the row of the first
   * file of :func:`fileKeys` that has it.  Returns ``{[risk]: {[icao]: row}}`` and each row says which file it came from.
   */
  function pickRows(model, files) {
    const out = { wind: {}, fog: {} };
    for (const key of fileKeys(model).slice().reverse()) { // the most specific file last, so that it wins
      const f = files[key];
      if (!f) continue;
      for (const r of f.rows) out[r.risk][r.icao] = Object.assign({}, r, { file: key });
    }
    return out;
  }

  /** What the page may show of a row: the BSS only when the sample is sufficient (a number that the file should not carry is dropped). */
  function view(row, minEvents) {
    if (!row) return null;
    const enough = row.n_events >= minEvents && row.n_nonevents >= minEvents;
    const sufficient = !!row.sufficient && enough;
    return {
      icao: row.icao, risk: row.risk, shown_arm: row.shown_arm, n_cases: row.n_cases, n_events: row.n_events, n_nonevents: row.n_nonevents,
      brier_shown: row.brier_shown, brier_c: row.brier_c, sufficient, bss: sufficient && Number.isFinite(row.bss) ? row.bss : null, file: row.file,
    };
  }

  AWR.score = { KEY, fileKeys, pickRows, view };

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = AWR.score;
    return; // node: the pure half only
  }

  // =================================================================== the screen (browser only)
  const h = AWR.h, t = (k, p) => AWR.t(k, p);
  const ALL_AIRPORT_LABELS = {
    wind: ['previous_no_skill', 'improvement_not_demonstrated', 'post_hoc'],
    fog: ['approx_lvp', 'lemg_no_skill', 'lezl_descriptive'],
  };
  const COMMON = { wind: ['wind_a0'], fog: ['next_night', 'fog_reportable'] };
  let gen = 0;

  const fmtBrier = (v) => (v === null || v === undefined ? '–' : AWR.num(v, 4));
  const fmtInt = (v) => AWR.num(v, 0);

  function rowEl(icao, risk, rows, minEvents) {
    const r = view(rows[risk][icao], minEvents);
    const head = h('th', { scope: 'row', class: 'ap-col' }, h('b', { text: icao }), h('span', { class: 'apname', text: AWR.airportMeta(icao).name }));
    if (!r) return h('tr', { 'data-icao': icao, class: 'noscore' }, head, h('td', { colspan: '7', class: 'muted', text: t('app.no_data') }));
    const sw = AWR.switches.row(AWR.data['static/seals'], icao, risk);
    const note = AWR.switches.notice(sw, r.shown_arm, AWR.state.lang);
    const ph = !!(sw && sw.posthoc);
    const bss = r.sufficient && r.bss !== null ? h('b', { text: AWR.num(r.bss, 2) }) : h('span', { class: 'insufficient', text: t('score.insufficient') });
    const model = h('td', {}, t('arm.' + r.shown_arm), ph && r.shown_arm === sw.default_arm ? h('span', { class: 'muted small', text: ' · ' + t('label.post_hoc') }) : null,
      note ? h('div', { class: 'muted small', text: note }) : null);
    return h('tr', { 'data-icao': icao, class: r.sufficient ? 'enough' : 'short' }, head, model,
      h('td', { class: 'num', text: fmtInt(r.n_cases) }), h('td', { class: 'num', text: fmtInt(r.n_events) }), h('td', { class: 'num', text: fmtInt(r.n_nonevents) }),
      h('td', { class: 'num', title: t('score.brier_shown'), text: fmtBrier(r.brier_shown) }), h('td', { class: 'num', title: t('score.brier_c'), text: fmtBrier(r.brier_c) }),
      h('td', { class: 'num', title: t('score.bss') }, bss, ' ', h('span', { class: 'prov-chip', title: t('label.provisional'), text: t('seal.provisional') })));
  }

  function tableFor(risk, rows, minEvents) {
    const cols = ['table.airport', 'score.model', 'score.cases', 'score.events', 'score.nonevents', 'score.brier_shown', 'score.brier_c', 'score.bss'];
    return h('section', { class: 'score-risk' }, h('h2', { text: t('risk.' + risk) }),
      h('table', { class: 'grid score-table', 'data-risk': risk }, h('caption', { class: 'sr-only', text: `${t('score.title')} · ${t('risk.' + risk)}` }),
        h('thead', {}, h('tr', {}, cols.map((c) => h('th', { scope: 'col', class: c === 'table.airport' || c === 'score.model' ? 'ap-col' : '', text: t(c) })))),
        h('tbody', {}, AWR.AIRPORTS.map((icao) => rowEl(icao, risk, rows, minEvents)))),
      h('ul', { class: 'labels' }, [...COMMON[risk], ...ALL_AIRPORT_LABELS[risk]].map((i) => h('li', { text: t('label.' + i) }))));
  }

  async function paint(view_, g) {
    view_.replaceChildren(h('p', { class: 'loading', text: t('app.loading') }));
    const keys = fileKeys(AWR.state.model);
    const loaded = await Promise.all(keys.map((k) => AWR.tryLoad(k)));
    if (g !== gen) return;
    const files = Object.fromEntries(keys.map((k, i) => [k, loaded[i]]));
    const base = files[KEY];
    const rows = pickRows(AWR.state.model, files);
    const minEvents = (base || loaded.find(Boolean) || {}).min_events || 20;
    const day0 = base && base.day0;
    const out = [
      h('h1', { class: 'screen-title', text: t('score.title') }),
      AWR.staticModelNote(),
      h('p', { class: 'prov-tag', text: t('label.provisional') }),
      h('div', { class: 'e4-box', role: 'note' }, h('p', { text: t('label.provisional_box') })),
      h('p', { class: 'small muted', text: t('score.surface_only') }),
      h('p', { class: 'small', text: t('score.min_sample', { n: minEvents }) }),
      h('p', { class: 'small', text: day0 ? t('verif.day0', { date: AWR.fmtDate(day0.slice(0, 10).replace(/-/g, '')) }) : t('score.not_started') }),
    ];
    if (!base) out.push(h('p', { class: 'nodata-msg', role: 'status', text: t('score.no_file') }));
    else {
      if (!base.rows.length) out.push(h('p', { class: 'nodata-msg', role: 'status', text: t('score.no_rows') }));
      for (const risk of RISKS) out.push(tableFor(risk, rows, minEvents));
    }
    view_.replaceChildren(h('div', { class: 'scoreboard' }, out));
  }

  AWR.registerScreen('scoreboard', {
    render(view_) { gen += 1; paint(view_, gen).catch((e) => AWR.showError(e)); },
    update(view_, changed) {
      if (changed.length && changed.every((k) => k === 'h')) return;
      gen += 1;
      paint(view_, gen).catch((e) => AWR.showError(e));
    },
    destroy() { gen += 1; },
  });
})(typeof window !== 'undefined' ? window : globalThis);
