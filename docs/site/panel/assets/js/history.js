/* Phase 7 panel, task T12: the history screen (plan 3.5) and the model switch of every airport (answer P4).
 *
 * History: for a day, an airport and a risk, what the pass forecast and what the METAR said afterwards (``obs/ICAO/YYYY-MM``, built by
 * ``awr.panel.observed``): the probability curve of the model shown with the observed event per valid hour, and the observed wind
 * against the p10-p90 band of the members; in fog, the forecast of the night against the observed night.  A valid hour or night with no
 * usable report is shown as "not yet observed" (a day with none says so), never as "no event".  Every figure is provisional (E-4).
 *
 * The pure half (``AWR.history``, ``AWR.switches``) needs no DOM and is tested with ``node --test`` (tests/js/switches.test.js).
 * ``AWR.switches`` reads ``seals.switch`` (``awr.panel.seals.model_switch_table``): the model switch exists in EVERY airport; where the
 * post-hoc table says so (E-3: GCLP and GCXO in wind; LEMG in fog) its default is climatology.  The state of the switch is ``m=new`` in
 * the URL (``core.js``), so it survives reloading the page.
 */
(function (root) {
  'use strict';
  const AWR = (root.AWR = root.AWR || {});

  // =================================================================== the model switch (pure)
  const cellId = (icao, risk) => `${icao}|${risk}`;
  const switches = {
    /** The row of ``seals.switch`` of a cell, or ``null`` (a file without the table, a cell without arms). */
    row(seals, icao, risk) {
      const sw = seals && seals.switch;
      return sw && sw.cells ? sw.cells.find((c) => c.cell === cellId(icao, risk)) || null : null;
    },
    /** The cells whose default is not the arm the frozen rule serves: exactly the post-hoc table (E-3 and the phase-3 default). */
    differing(seals) {
      const sw = seals && seals.switch;
      return sw && sw.cells ? sw.cells.filter((c) => c.default_arm !== c.served_by_rule).map((c) => c.cell).sort() : [];
    },
    /** Arm shown for a switch position: ``default`` is the arm the page opens on; ``new`` is the candidate B (where the cell has it). */
    shownArm(row, model) {
      if (!row) return null;
      if (model === 'new') return row.options.some((o) => o.arm === 'B') ? 'B' : row.served_by_rule;
      return row.default_arm;
    },
    option(row, arm) { return row ? row.options.find((o) => o.arm === arm) || null : null; },
    /** The post-hoc wording that goes with the arm shown (climatology by default, the new model on the switch), or ``null``. */
    notice(row, arm, lang) {
      if (!row || !row.posthoc) return null;
      const tx = row.posthoc.texts[lang] || row.posthoc.texts.en;
      if (arm === row.default_arm) return tx.default;
      if (arm === row.posthoc.switch_arm) return tx.switch;
      return null;
    },
  };

  // =================================================================== observed against forecast (pure)
  const monthOf = (iso) => String(iso).slice(0, 7);
  const sortedUnique = (a) => Array.from(new Set(a)).sort();

  /** The months of ``obs/ICAO/YYYY-MM`` a list of valid times touches. */
  function obsMonths(validTimes) { return sortedUnique((validTimes || []).map(monthOf)); }

  /** ``obs`` is a list of obs files (a missing month is ``null``).  Event state of a hour: ``event``, ``no_event`` or ``unobserved``. */
  const stateOf = (label) => (label === 1 ? 'event' : label === 0 ? 'no_event' : 'unobserved');

  /** One row per valid hour of the surface file: forecast of the arm shown and of C, and what the METAR said at that hour. */
  function windRows(surface, block, arm, obs) {
    if (!surface || !block) return [];
    const byTime = new Map();
    for (const o of obs || []) {
      const w = o && o.wind;
      if (!w) continue;
      w.valid_times.forEach((t, i) => byTime.set(t, { label: w.label[i], n: w.n_reports[i], speed: w.speed_kt[i], gust: w.gust_kt[i] }));
    }
    const m = block.members;
    const q = (k, i) => (m && m.speed_kt && m.speed_kt[k] ? m.speed_kt[k][i] : null);
    return surface.leads.map((lead, i) => {
      const o = byTime.get(surface.valid_times[i]);
      const label = o ? o.label : null;
      return {
        lead, valid: surface.valid_times[i],
        p: block.p[arm] ? block.p[arm][i] : null, c: block.p.C ? block.p.C[i] : null,
        label, state: stateOf(label), n_reports: o ? o.n : 0, speed: o ? o.speed : null, gust: o ? o.gust : null,
        band: m ? { p10: q('p10', i), med: q('med', i), p90: q('p90', i) } : null,
      };
    });
  }

  function windSummary(rows) {
    return { total: rows.length, observed: rows.filter((r) => r.state !== 'unobserved').length, events: rows.filter((r) => r.state === 'event').length };
  }

  /** The night of a fog block (``[D 00, D 12)`` UTC, ``D`` = the date of ``night_start``) against the observed night of ``obs/ICAO/YYYY-MM``. */
  function fogNight(block, arm, obs) {
    if (!block) return null;
    const night = block.night_start.slice(0, 10);
    let label = null, n = 0;
    for (const o of obs || []) {
      const f = o && o.fog;
      const i = f ? f.nights.indexOf(night) : -1;
      if (i >= 0) { label = f.label[i]; n = f.n_reports[i]; }
    }
    return { night, p: block.p[arm] === undefined ? null : block.p[arm], c: block.p.C === undefined ? null : block.p.C, label, state: stateOf(label), n_reports: n };
  }

  Object.assign(AWR, { switches, history: { monthOf, obsMonths, stateOf, windRows, windSummary, fogNight } });

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = AWR.history;
    return; // node: the pure half only
  }

  // =================================================================== the screen (browser only)
  const h = AWR.h, t = (k, p) => AWR.t(k, p);
  const SVGNS = 'http://www.w3.org/2000/svg';
  const SURFACE = ['wind', 'fog'];
  const AIRPORT_LABELS = { // labels.AIRPORT_LABELS: shown where the airport is the one on screen
    wind: { GCLP: ['previous_no_skill', 'improvement_not_demonstrated', 'post_hoc'], GCXO: ['previous_no_skill', 'improvement_not_demonstrated', 'post_hoc'] },
    fog: { LEMD: ['approx_lvp'], LEMG: ['lemg_no_skill'], LEZL: ['lezl_descriptive'] },
  };
  const COMMON = { wind: ['wind_a0', 'aip_backwards'], fog: ['next_night', 'fog_reportable'] };
  let ui = null;
  let gen = 0;

  const svg = (tag, attrs, ...kids) => {
    const el = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null) el.setAttribute(k, String(v));
    for (const k of kids.flat()) if (k) el.appendChild(typeof k === 'string' ? document.createTextNode(k) : k);
    return el;
  };

  const W = 720, L = 46, R = 12, T = 10;
  const xOf = (lead) => L + (lead / AWR.MAX_H) * (W - L - R);
  const niceMax = (v) => { for (const s of [0.05, 0.1, 0.2, 0.25, 0.5, 1]) if (v <= s) return s; return 1; };

  function axisX(g, top, bottom) {
    for (const v of [0, 12, 24, 36, 48, 60, 72]) {
      g.appendChild(svg('line', { x1: xOf(v), x2: xOf(v), y1: top, y2: bottom, class: v % 24 === 0 && v ? 'day' : 'grid' }));
      g.appendChild(svg('text', { x: xOf(v), y: bottom + 14, 'text-anchor': 'middle', class: 'tick' }, '+' + v));
    }
  }

  /** The path of a series with gaps where the value is missing. */
  function pathOf(rows, val, y) {
    let d = '', pen = false;
    for (const r of rows) {
      const v = val(r);
      if (v === null || v === undefined) { pen = false; continue; }
      d += `${pen ? 'L' : 'M'}${xOf(r.lead).toFixed(1)} ${y(v).toFixed(1)}`;
      pen = true;
    }
    return d;
  }

  const stateText = (s) => t(s === 'event' ? 'history.event_yes' : s === 'no_event' ? 'history.event_no' : 'history.not_observed');
  const when = (r) => AWR.fmtValid(r.valid, 0, AWR.state.lang) + ' UTC';

  /** What the pointer shows for one valid hour (hover and focus; click pins it, as in the other screens). */
  function tipOf(r, forecast) {
    const e = AWR.esc;
    const lines = [`<p class="tip-h"><b>${e(when(r))}</b> · +${r.lead} h</p>`];
    if (forecast) lines.push(`<p>${e(t('history.forecast'))}: ${r.p === null ? e(t('app.no_data')) : e(AWR.pct(r.p, 1) + ' %')}${r.c === null ? '' : ' · ' + e(t('arm.C')) + ' ' + e(AWR.pct(r.c, 1) + ' %')}</p>`);
    lines.push(`<p>${e(t('history.observed'))}: ${e(stateText(r.state))}${r.speed === null || r.speed === undefined ? '' : ' · ' + e(AWR.num(r.speed, 0) + ' ' + t('unit.kt'))}</p>`);
    if (!forecast && r.band && r.band.p10 !== null) lines.push(`<p class="muted">p10-p90: ${e(AWR.num(r.band.p10, 0))}–${e(AWR.num(r.band.p90, 0))} ${e(t('unit.kt'))}</p>`);
    lines.push(`<p class="muted small">${e(t('label.provisional'))}</p>`);
    return lines.join('');
  }

  /** A transparent column over one valid hour: the hover and focus target is wider than the mark. */
  function hitColumn(g, r, top, bottom, rows, build) {
    const step = rows.length > 1 ? xOf(rows[1].lead) - xOf(rows[0].lead) : 12;
    const rect = svg('rect', { x: xOf(r.lead) - step / 2, y: top, width: step, height: bottom - top, class: 'hist-hit', 'aria-label': `${when(r)}: ${stateText(r.state)}` });
    g.appendChild(rect);
    AWR.tip.bind(rect, build);
  }

  function probChart(rows, arm) {
    const H = 150, top = T, bottom = T + H;
    const ymax = niceMax(Math.max(0.05, ...rows.map((r) => Math.max(r.p || 0, r.c || 0))));
    const y = (p) => top + (1 - p / ymax) * H;
    const strip = bottom + 26;
    const s = svg('svg', { class: 'chart hist-chart', viewBox: `0 0 ${W} ${strip + 22}`, role: 'img', 'aria-label': t('history.curve') });
    const g = svg('g');
    for (const f of [0, 0.5, 1]) {
      g.appendChild(svg('line', { x1: L, x2: W - R, y1: y(f * ymax), y2: y(f * ymax), class: 'grid' }));
      g.appendChild(svg('text', { x: L - 6, y: y(f * ymax) + 4, 'text-anchor': 'end', class: 'tick' }, `${AWR.pct(f * ymax, ymax < 0.1 ? 1 : 0)} %`));
    }
    axisX(g, top, strip + 8);
    g.appendChild(svg('path', { d: pathOf(rows, (r) => r.c, y), class: 'ln ln-c' }));
    g.appendChild(svg('path', { d: pathOf(rows, (r) => r.p, y), class: `ln ln-${arm.toLowerCase()} shown` }));
    for (const r of rows) {
      const x = xOf(r.lead);
      g.appendChild(svg('rect', { x: x - 5, y: bottom + 12, width: 10, height: 12, class: `ev-mark ev-${r.state}` }));
    }
    for (const r of rows) hitColumn(g, r, top, strip + 8, rows, () => tipOf(r, true));
    s.appendChild(g);
    return s;
  }

  function speedChart(rows) {
    const H = 120, top = T, bottom = T + H;
    const vals = rows.flatMap((r) => [r.speed, r.band && r.band.p90]).filter((v) => v !== null && v !== undefined);
    const ymax = Math.max(10, Math.ceil(Math.max(0, ...vals) / 5) * 5);
    const y = (v) => top + (1 - v / ymax) * H;
    const s = svg('svg', { class: 'chart hist-chart', viewBox: `0 0 ${W} ${bottom + 22}`, role: 'img', 'aria-label': t('history.speed') });
    const g = svg('g');
    for (const f of [0, 0.5, 1]) {
      g.appendChild(svg('line', { x1: L, x2: W - R, y1: y(f * ymax), y2: y(f * ymax), class: 'grid' }));
      g.appendChild(svg('text', { x: L - 6, y: y(f * ymax) + 4, 'text-anchor': 'end', class: 'tick' }, `${AWR.num(f * ymax, 0)}`));
    }
    axisX(g, top, bottom);
    // the p10-p90 band, one polygon per run of hours that have it
    let run = [];
    const flush = () => {
      if (run.length > 1) {
        const up = run.map((r) => `${xOf(r.lead).toFixed(1)} ${y(r.band.p90).toFixed(1)}`);
        const dn = run.slice().reverse().map((r) => `${xOf(r.lead).toFixed(1)} ${y(r.band.p10).toFixed(1)}`);
        g.appendChild(svg('path', { d: `M${up.join('L')}L${dn.join('L')}Z`, class: 'band' }));
      }
      run = [];
    };
    for (const r of rows) { if (r.band && r.band.p10 !== null && r.band.p90 !== null) run.push(r); else flush(); }
    flush();
    g.appendChild(svg('path', { d: pathOf(rows, (r) => (r.band ? r.band.med : null), y), class: 'ln ln-med' }));
    for (const r of rows) {
      if (r.speed === null || r.speed === undefined) continue;
      g.appendChild(svg('circle', { cx: xOf(r.lead), cy: y(r.speed), r: 4, class: 'obs-dot' }));
    }
    for (const r of rows) hitColumn(g, r, top, bottom, rows, () => tipOf(r, false));
    s.appendChild(g);
    return s;
  }

  /** The same data as a table (for people who read tables, for screen readers and for print). */
  function tableView(rows, wind) {
    const head = [t('history.date'), t('history.forecast'), t('arm.C'), t('history.observed'), ...(wind ? [t('unit.kt')] : [])];
    return h('details', { class: 'table-view' }, h('summary', { text: t('history.table') }),
      h('div', { class: 'table-wrap' }, h('table', { class: 'grid vtable' }, h('thead', {}, h('tr', {}, head.map((c) => h('th', { scope: 'col', text: c })))),
        h('tbody', {}, rows.map((r) => h('tr', {}, h('th', { scope: 'row', text: `${when(r)} (+${r.lead} h)` }),
          h('td', { class: 'num', text: r.p === null ? '–' : AWR.pct(r.p, 1) + ' %' }), h('td', { class: 'num', text: r.c === null ? '–' : AWR.pct(r.c, 1) + ' %' }),
          h('td', { text: stateText(r.state) }), ...(wind ? [h('td', { class: 'num', text: r.speed === null || r.speed === undefined ? '–' : AWR.num(r.speed, 0) })] : [])))))));
  }

  function legend(items) {
    return h('ul', { class: 'chart-legend' }, items.map(([cls, text]) => h('li', {}, h('span', { class: `swatch ${cls}`, 'aria-hidden': 'true' }), h('span', { text }))));
  }

  const eventLegend = () => legend([['ev-mark ev-event', t('history.event_yes')], ['ev-mark ev-no_event', t('history.event_no')], ['ev-mark ev-unobserved', t('history.not_observed')]]);

  function labelList(risk, icao) {
    const ids = [...COMMON[risk], ...((AIRPORT_LABELS[risk] || {})[icao] || [])];
    return h('ul', { class: 'labels' }, ids.map((i) => h('li', { text: t('label.' + i) })));
  }

  function header() {
    const st = AWR.state;
    const days = (AWR.data['days/index'] || { days: [] }).days;
    const daySel = h('select', { id: 'hist-day', 'aria-label': t('history.date') }, days.map((d) => h('option', { value: d, text: AWR.fmtDate(d), selected: d === st.day ? true : null })));
    daySel.value = st.day || '';
    daySel.addEventListener('change', () => AWR.setState({ day: daySel.value }));
    const sel = h('select', { id: 'hist-ap', 'aria-label': t('airport.select') }, AWR.AIRPORTS.map((i) => h('option', { value: i, text: AWR.apOption(i), selected: i === st.ap ? true : null })));
    sel.value = st.ap;
    sel.addEventListener('change', () => AWR.setState({ ap: sel.value }));
    const riskBtn = (r) => h('button', { type: 'button', class: 'seg' + (st.risk === r ? ' on' : ''), 'aria-pressed': st.risk === r ? 'true' : 'false', text: t('risk.' + r), onclick: () => AWR.setState({ risk: r }) });
    return h('div', { class: 'ap-head hist-head' },
      h('label', { class: 'field' }, h('span', { class: 'muted small', text: t('history.date') }), daySel), sel,
      h('div', { class: 'segs', role: 'group', 'aria-label': t('airport.select') }, riskBtn('wind'), riskBtn('fog')),
      h('span', { class: 'prov-tag', text: t('label.provisional') }));
  }

  /** The line under the title: the model shown (the switch is global, ``m=new`` in the URL) and its post-hoc wording. */
  function modelLine(cv, row) {
    if (!cv) return null;
    const note = switches.notice(row, cv.arm, AWR.state.lang);
    return h('div', { class: 'model-line' },
      h('p', { class: 'small', text: t('arm.shown', { arm: t('arm.' + cv.arm) }) + (cv.posthoc ? ' · ' + t('label.post_hoc') : '') }),
      note ? h('p', { class: 'e3 small', text: note }) : null);
  }

  function lostPasses(meta) {
    const lp = (meta && meta.lost_passes) || [];
    return lp.length ? h('ul', { class: 'lost' }, lp.map((p) => h('li', { text: `${AWR.fmtDate(p.pass_date)}: ` + t('history.lost_pass', { reason: p.detail ? `${p.cause} (${p.detail})` : p.cause }) }))) : null;
  }

  async function loadObs(icao, months) {
    const have = ((AWR.data['days/index'] || {}).obs || {})[icao] || [];
    // a month the index does not list has no file: asking for it would only log a failed script load
    return Promise.all(months.map((m) => (have.includes(m) ? AWR.tryLoad(`obs/${icao}/${m}`) : Promise.resolve(null))));
  }

  function windBody(cv, rows) {
    const sum = windSummary(rows);
    const out = [h('h2', { text: t('history.curve') })];
    if (!sum.observed) out.push(h('p', { class: 'nodata-msg', role: 'status', text: t('history.not_observed') }));
    else out.push(h('p', { class: 'small', text: t('history.coverage', { obs: sum.observed, total: sum.total, events: sum.events }) }));
    out.push(probChart(rows, cv.arm), legend([[`ln-${cv.arm.toLowerCase()} shown`, t('history.forecast') + ' · ' + t('arm.' + cv.arm)], ['ln-c', t('arm.C')]]), eventLegend());
    out.push(h('h2', { text: t('history.band') }), speedChart(rows),
      legend([['band-sw', 'p10-p90'], ['ln-med', t('history.median')], ['obs-dot-sw', t('history.observed')]]), tableView(rows, true));
    return out;
  }

  function fogBody(cv, night) {
    const cls = AWR.sem(night.p);
    const bar = h('div', { class: 'fogrow' },
      h('div', { class: `tile big sem-${cls} seal-ref`, 'aria-label': t('airport.fog_bar') }, h('span', { class: 't-main' }, h('span', { html: AWR.shapeSvg(cls, 20) }), h('b', { class: 't-p', text: night.p === null ? '–' : AWR.pct(night.p) }), night.p === null ? null : h('span', { class: 't-pc', text: '%' }))),
      h('div', { class: 'night-obs' }, h('p', { class: 'small muted', text: `${t('night.next')} · ${night.night}` }),
        h('p', {}, h('span', { class: `ev-mark ev-${night.state}`, 'aria-hidden': 'true' }), ' ', h('b', { text: stateText(night.state) }))));
    const out = [h('h2', { text: t('history.night') }), bar];
    if (night.state === 'unobserved') out.push(h('p', { class: 'nodata-msg', role: 'status', text: t('history.night_coverage', { state: t('history.not_observed') }) }));
    out.push(eventLegend());
    return out;
  }

  async function paint(view, g) {
    const st = AWR.state;
    const body = h('div', { class: 'hist-body' });
    view.replaceChildren(h('div', { class: 'history' }, h('h1', { class: 'screen-title', text: t('history.title') }), AWR.staticModelNote(), header(), body));
    const d = AWR.day();
    if (!st.day || !d) { body.appendChild(h('p', { class: 'nodata-msg', text: t('history.no_days') })); return; }
    body.append(...[lostPasses(AWR.meta())].filter(Boolean));
    const cv = AWR.cellView(st.ap, st.risk);
    if (!cv) { body.appendChild(h('p', { class: 'nodata-msg', text: t('app.not_in_manifest') })); body.appendChild(labelList(st.risk, st.ap)); return; }
    const row = switches.row(AWR.data['static/seals'], st.ap, st.risk);
    body.append(...[modelLine(cv, row)].filter(Boolean));
    const months = st.risk === 'wind' ? obsMonths(d.valid_times) : [monthOf(cv.block.night_start)];
    const obs = await loadObs(st.ap, months);
    if (g !== gen) return; // the screen moved on while the files loaded
    const parts = st.risk === 'wind' ? windBody(cv, windRows(d, cv.block, cv.arm, obs)) : fogBody(cv, fogNight(cv.block, cv.arm, obs));
    body.append(...parts.filter(Boolean));
    body.appendChild(labelList(st.risk, st.ap));
  }

  AWR.registerScreen('history', {
    render(view) { ui = { view }; gen += 1; paint(view, gen).catch((e) => AWR.showError(e)); },
    update(view, changed) {
      if (changed.length && changed.every((k) => k === 'h')) return; // the lead slider does not move this screen
      gen += 1;
      paint(view, gen).catch((e) => AWR.showError(e));
    },
    destroy() { gen += 1; ui = null; },
  });
})(typeof window !== 'undefined' ? window : globalThis);
