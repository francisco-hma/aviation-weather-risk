/* Phase 7 panel, task T10 (redesign): the summary screen (plan 3.1).
 *
 * Each cell carries only the probability, big, on the colour of its band (10 % and 40 %) with the shape of its class.  What the
 * panel knows about how far a cell can be trusted (the seal of cells.json) is a small icon in its own narrow column and, in full,
 * on hover.  The percentages are those of the model shown; the line under the table says which model that is.
 */
(function (root) {
  'use strict';
  const AWR = root.AWR;
  if (!AWR || typeof document === 'undefined') return;
  const h = AWR.h, t = (k, p) => AWR.t(k, p);
  const DAY_KEYS = ['day.today', 'day.tomorrow', 'day.after'];
  // the presentation thresholds of ``tile.clim_band`` (``awr.panel.surface.CLIM_ABOVE`` and ``CLIM_BELOW``; a test keeps them equal)
  const CLIM_ABOVE = 1.5, CLIM_BELOW = 0.67;
  /** The level of the zone strip as the file gives it: contrails in hPa (a pressure, not converted), icing and turbulence in flight levels. */
  const levelLabel = (risk, level) => (risk === 'contrails' ? `${level} hPa` : 'FL' + String(level).padStart(3, '0'));
  const ZONES = [['iberia_baleares', 'zone.peninsula'], ['canarias', 'zone.canarias']];
  const UPPER = [['icing', 'risk.icing'], ['turbulence', 'risk.turbulence'], ['contrails', 'risk.contrails']];
  // verification status of a seal: a small icon in its own column (✓ verified, ◐ procedure verified, ○ pending the 2027 window)
  const STATUS = {
    demonstrated: { icon: '✓', cls: 'ok', key: 'summary.status.verified' },
    procedure_verified: { icon: '◐', cls: 'proc', key: 'summary.status.procedure' },
    not_demonstrated: { icon: '○', cls: 'pend', key: 'summary.status.pending' },
    worse: { icon: '▼', cls: 'worse', key: 'summary.status.worse' },
    nr: { icon: '○', cls: 'pend', key: 'summary.status.pending' },
    sensitivity: { icon: '○', cls: 'pend', key: 'summary.status.pending' },
    no_evidence: { icon: '○', cls: 'pend', key: 'summary.status.pending' },
  };
  let mapState = null;
  let gen = 0;
  let mapWatch = null; // the reloader of nowcast/latest while the Summary is mounted
  let lastP = {}; // probability shown in each cell before the last redraw: the numbers count from it to the new one

  AWR.verifStatus = statusOf;
  /** The camera has finished its flight: the airport screen opens only if the Summary is still the screen and its map is the one that took off (it was not rebuilt, not left). */
  AWR.flightStillWanted = (screen, started, current) => screen === 'summary' && !!started && started === current;
  /** Name of the model behind an arm in a cell: phase 2, frozen A0, new B of phase 7 or climatology (``static/models``, from served.json). */
  function modelClassOf(icao, risk, arm) {
    if (arm === 'C') return 'clim';
    const m = AWR.data['static/models'];
    const c = m && m.cells && m.cells[`${icao}|${risk}`];
    const cls = (c && c[arm]) || (arm === 'B' ? 'b' : 'a0');
    return cls === 'a0' && risk === 'fog' ? 'a0fog' : cls; // the A0 of fog is the L1 model of phase 3, not the wind procedure of phase 7
  }
  AWR.modelClassOf = modelClassOf;
  AWR.armName = (icao, risk, arm) => t({ phase2: 'summary.model.phase2', a0: 'summary.model.a0', a0fog: 'summary.model.a0fog', b: 'summary.model.improved', clim: 'arm.C' }[modelClassOf(icao, risk, arm)]);
  /**
   * What the surface file says of a day besides the probability: the hours of highest risk (``tile.peak_h``, ``tile.windows_h``), the expected
   * peak crosswind or tailwind of the members against the limit of the event (``members.day_peak``, uncorrected members), and the words for
   * the ratio to the climatology (``tile.clim_band``).  Lines ``{k, text, tag?, title?}``; nothing is made up: a missing field gives no line.
   */
  /**
   * "ECMWF 30 % · NOAA 10 %": the share of the raw members of each model that meet the event (``members.by_model``).  It is the spread of the ensembles, NOT a confidence interval (the
   * intervals are those of the Model performance tab).  At the slider hour (``idx``) where that hour has members, else for the day.  Lines ``[{k, text, tag?, title, cls?}]``; none when the file
   * has no members of either model.  A tag marks the models in disagreement (more than 25 points apart).
   */
  AWR.agreementLines = function (cv, dayIdx, idx) {
    const bm = cv && cv.risk === 'wind' && cv.block.members && cv.block.members.by_model;
    if (!bm) return [];
    const pick = (m) => {
      if (!m) return { frac: null, n: 0 };
      if (idx !== undefined && idx >= 0 && m.frac[idx] !== null && m.frac[idx] !== undefined) return { frac: m.frac[idx], n: m.n[idx], hour: true };
      const f = m.day_frac ? m.day_frac[dayIdx] : null;
      return f === null || f === undefined ? { frac: null, n: 0 } : { frac: f, n: m.day_n[dayIdx], hour: false };
    };
    const a = pick(bm.ifs), b = pick(bm.gefs);
    if (a.frac === null && b.frac === null) return [];
    const fmt = (x) => (x.frac === null ? '\u2013' : AWR.pct(x.frac));
    const perDay = !(a.hour || b.hour);
    const tip = [['ifs', a], ['gefs', b]].map(([k, x]) => (x.frac === null ? `${t('members.by_model.' + k)}: ${t('members.by_model.none')}` : t('members.by_model.line', { model: t('members.by_model.' + k), pct: AWR.pct(x.frac), n: x.n }))).join(' | ')
      + (perDay ? ` (${t('members.by_model.day')})` : '') + '. ' + t('members.by_model.note');
    const disagree = a.frac !== null && b.frac !== null && Math.abs(a.frac - b.frac) > 0.25;
    return [{ k: 'agree', text: t('members.by_model.short', { a: fmt(a), b: fmt(b) }) + (perDay ? ` (${t('members.by_model.day')})` : ''), tag: disagree ? t('members.by_model.disagree') : null, title: tip },
      { k: 'agree_note', text: t('members.by_model.note'), cls: 'muted small', title: t('members.by_model.title') }];
  };

  AWR.dayLines = function (cv, dayIdx, idx) {
    if (!cv) return [];
    const lines = [];
    const tl = AWR.tileOf(cv.block, cv.arm, dayIdx, AWR.day().leads);
    const init = AWR.day().init_time, win = AWR.windowParts(tl.windows_h, init ? new Date(Date.parse(init)).getUTCHours() : 0);
    if (win.length) { // leads are hours after the pass: the clock hour is (pass hour + lead) in UTC
      const short = (w) => (w.single ? `${w.a} UTC` : `${w.a}-${w.b} UTC`);
      lines.push({ k: 'window', title: t('tile.window.note', { frac: 10 }),
        text: win.map((w, i) => (i ? short(w) : w.single ? t('tile.window.at', { a: w.a }) : t('tile.window.range', { a: w.a, b: w.b }))).join('; ') });
    }
    const dp = cv.risk === 'wind' && cv.block.members && cv.block.members.day_peak ? cv.block.members.day_peak.find((r) => r.day === dayIdx) : null;
    if (dp && dp.n > 0 && dp.med !== null && dp.p90 !== null) {
      lines.push({ k: 'peak', text: t('peak.' + dp.quantity, { med: AWR.num(dp.med, 0), high: AWR.num(dp.p90, 0), limit: dp.limit_kt === null ? '' : AWR.num(dp.limit_kt, 0) }),
        tag: t('peak.tag'), title: t('peak.basis.' + dp.basis) + ' ' + t('peak.scope.' + dp.scope) });
    }
    const note = t('tile.clim.note', { above: AWR.num(CLIM_ABOVE, 1), below: AWR.num(CLIM_BELOW, 2) });
    if (tl.clim_band) lines.push({ k: 'clim', text: t('tile.clim.' + tl.clim_band), title: note });
    const usual = AWR.tileOf(cv.block, 'C', dayIdx, AWR.day().leads).max_p; // the usual frequency of the season: a description of the day, not a comparison of models
    if (usual !== null && usual !== undefined) lines.push({ k: 'usual', text: t('tile.clim.usual', { p: AWR.pct(usual, usual < 0.1 ? 1 : 0) }), title: note });
    lines.push(...AWR.agreementLines(cv, dayIdx, idx));
    return lines;
  };

  const airportName = (icao) => AWR.airportMeta(icao).name || icao;
  const dayOfSlider = () => Math.min(2, Math.floor(AWR.state.h / 24));

  function statusOf(cv) {
    if (!cv || cv.seal.kind === 'reference') return { icon: '–', cls: 'none', key: 'summary.status.none' };
    return STATUS[cv.seal.labelKey] || STATUS.no_evidence;
  }

  // ------------------------------------------------------------------ the probability cell: only the number
  function tipOf(cv, icao, risk, tile, whenKey, dayIdx) {
    const p = tile.max_p;
    const head = `<p class="tip-h"><b>${AWR.esc(icao)}</b> · ${AWR.esc(airportName(icao))} · ${AWR.esc(AWR.riskName(icao, risk))} · ${AWR.esc(t(whenKey))}</p>`;
    const val = p === null || p === undefined ? AWR.esc(t('app.no_data'))
      : `<b>${AWR.esc(t('tile.prob', { p: AWR.pct(p) }))}</b>`;
    const extra = AWR.dayLines(cv, dayIdx).map((l) => `<p class="xl${l.cls ? ' ' + AWR.esc(l.cls) : ''}"${l.title ? ` title="${AWR.esc(l.title)}"` : ''}>${AWR.esc(l.text)}${l.tag ? ` <span class="xtag" title="${AWR.esc(l.title)}">${AWR.esc(l.tag)}</span>` : ''}</p>`).join('');
    return `${head}<p>${val}</p>${extra}<p class="muted">${AWR.esc(t('airport.event', { event: cv.block.event_id }))} · ${AWR.esc(t('arm.shown', { arm: AWR.armName(icao, risk, cv.arm) }))}</p>${AWR.sealHtml(cv, false)}`;
  }

  function probCell(icao, risk, dayIdx, whenKey, current) {
    const cv = AWR.cellView(icao, risk);
    if (!cv) {
      const a = AWR.day().airports[icao];
      const reason = a && a.status === 'no_data' && a.reason ? a.reason : t('app.not_in_manifest');
      const el = h('span', { class: 'tile nodata' + (current ? ' now' : ''), 'aria-label': `${icao}, ${AWR.riskName(icao, risk)}, ${t(whenKey)}: ${t('app.no_data')}`, text: '–' });
      AWR.tip.bind(el, () => `<p class="tip-h"><b>${AWR.esc(icao)}</b> · ${AWR.esc(AWR.riskName(icao, risk))}</p><p>${AWR.esc(t('app.no_data'))}: ${AWR.esc(reason)}</p>`);
      return el;
    }
    const tl = AWR.tileOf(cv.block, cv.arm, dayIdx, AWR.day().leads);
    const p = tl.max_p === undefined ? null : tl.max_p;
    const cls = AWR.sem(p);
    const el = h('button', {
      type: 'button', class: `tile sem-${cls}` + (current ? ' now' : ''), title: p === null ? null : AWR.pctExact(p) || null,
      'aria-label': p === null ? `${icao}, ${AWR.riskName(icao, risk)}, ${t(whenKey)}: ${t('app.no_data')}`
        : t('tile.aria', { airport: icao, risk: AWR.riskName(icao, risk), when: t(whenKey), p: AWR.pct(p), cls: t('legend.class.' + cls), seal: t(statusOf(cv).key) }),
    }, h('span', { html: AWR.shapeSvg(cls, 16) }), h('b', { class: 't-p', text: p === null ? '–' : AWR.pct(p) }), p === null ? null : h('span', { class: 't-pc', text: '%' }));
    el.dataset.key = `${icao}|${risk}|${dayIdx}`;
    if (p !== null) el.dataset.p = String(p);
    AWR.tip.bind(el, () => tipOf(cv, icao, risk, { max_p: p, x_clim: tl.x_clim }, whenKey, dayIdx));
    return el;
  }

  function statusCell(icao, risk) {
    const cv = AWR.cellView(icao, risk);
    const st = statusOf(cv);
    const el = h('span', { class: `vs vs-${st.cls}`, 'aria-label': `${icao}, ${AWR.riskName(icao, risk)}: ${t(st.key)}` }, h('span', { 'aria-hidden': 'true', text: st.icon }));
    if (cv) AWR.tip.bind(el, () => `<p class="tip-h"><b>${AWR.esc(icao)}</b> · ${AWR.esc(AWR.riskName(icao, risk))}: ${AWR.esc(t(st.key))}</p>${AWR.sealHtml(cv, false)}`);
    else { el.setAttribute('tabindex', '-1'); el.classList.add('vs-none'); }
    return el;
  }

  // ------------------------------------------------------------------ the table of the 12 airports
  function airportTable() {
    const cur = dayOfSlider();
    const head1 = h('tr', {}, h('th', { rowspan: '2', scope: 'col', class: 'ap-col', text: t('table.airport') }),
      h('th', { colspan: '4', scope: 'colgroup', class: 'grp', text: t('summary.head.wind') }),
      h('th', { colspan: '2', scope: 'colgroup', class: 'grp', text: t('summary.head.fog') }));
    const head2 = h('tr', {}, ...DAY_KEYS.map((k, i) => h('th', { scope: 'col', class: i === cur ? 'now' : '', text: t(k) })),
      h('th', { scope: 'col', class: 'vs-h', text: t('summary.col.status') }), h('th', { scope: 'col', text: t('night.next') }), h('th', { scope: 'col', class: 'vs-h', text: t('summary.col.status') }));
    const body = AWR.AIRPORTS.map((icao) => h('tr', { 'data-icao': icao },
      h('th', { scope: 'row', class: 'ap-col' }, h('button', { type: 'button', class: 'apbtn', title: t('airport.select') + ': ' + (AWR.publicCopy() ? AWR.cityOf(icao) : icao), onclick: () => AWR.setState({ screen: 'airport', ap: icao }, true) },
        ...(AWR.publicCopy() ? [h('b', { class: 'apcity', text: AWR.cityOf(icao) }), h('span', { class: 'apcode', text: icao })] // the city first, the code small and muted
          : [h('b', { text: icao }), h('span', { class: 'apname', text: airportName(icao) })]))),
      ...DAY_KEYS.map((k, i) => h('td', { class: i === cur ? 'now' : '' }, probCell(icao, 'wind', i, k, i === cur))),
      h('td', { class: 'vs-c' }, statusCell(icao, 'wind')),
      h('td', {}, probCell(icao, 'fog', 0, 'night.next', false)),
      h('td', { class: 'vs-c' }, statusCell(icao, 'fog'))));
    return h('table', { class: 'grid main', id: 'ap-table' }, h('caption', { class: 'sr-only', text: t('table.caption') }), h('thead', {}, head1, head2), h('tbody', {}, body));
  }

  function modelLine() {
    const groups = { phase2: {}, a0: {}, a0fog: {}, b: {}, clim: {} };
    for (const icao of AWR.AIRPORTS) for (const risk of ['wind', 'fog']) {
      const cv = AWR.cellView(icao, risk);
      if (!cv) continue;
      const g = modelClassOf(icao, risk, cv.arm);
      (groups[g][risk] = groups[g][risk] || []).push(icao);
    }
    const text = (g) => ['wind', 'fog'].filter((r) => groups[g][r]).map((r) => `${AWR.nameCodes(groups[g][r].join(', '))} (${t('risk.' + r)})`).join('; ');
    const rows = [['phase2', 'summary.model.phase2'], ['a0', 'summary.model.a0'], ['a0fog', 'summary.model.a0fog'], ['b', 'summary.model.improved'], ['clim', 'summary.model.clim']].filter(([g]) => text(g));
    return h('div', { class: 'modelline' }, AWR.staticModelNote(), h('p', { class: 'small', text: t('summary.calibrated') }),
      h('ul', {}, rows.map(([g, k]) => h('li', {}, h('b', { text: t(k) + ': ' }), text(g)))));
  }

  // ------------------------------------------------------------------ the en-route strip (by zone, P8)
  function thresholdsText(key, zone) {
    const th = AWR.thresholds();
    return zone ? t(key, { green: AWR.num(th.zoneGreenBelow * 100, 0), red: AWR.num(th.zoneRedFrom * 100, 0) })
      : t(key, { green: AWR.num(th.greenBelow * 100, 0), red: AWR.num(th.redFrom * 100, 0) });
  }

  function zoneTile(zoneRow, risk, zoneName, dayIdx) {
    const rows = zoneRow && zoneRow[risk];
    const r = rows && rows.find((x) => x.day === dayIdx);
    const share = r ? r.area_share : null;
    const cls = AWR.zone(share);
    const el = h('span', { class: `tile small sem-${cls}` + (dayIdx === dayOfSlider() ? ' now' : ''),
      'aria-label': `${t(zoneName)}, ${t('risk.' + risk)}, ${t(DAY_KEYS[dayIdx])}: ${share === null ? t('app.no_data') : AWR.pct(share) + ' %'}`, title: share === null ? null : AWR.pctExact(share) || null },
    h('span', { html: AWR.shapeSvg(cls, 12) }), h('b', { text: share === null ? '–' : AWR.pct(share) }), share === null ? null : h('span', { class: 't-pc', text: '%' }));
    AWR.tip.bind(el, () => `<p class="tip-h"><b>${AWR.esc(t(zoneName))}</b> · ${AWR.esc(t('risk.' + risk))} · ${AWR.esc(t(DAY_KEYS[dayIdx]))}</p>`
      + `<p>${AWR.esc(share === null ? t('app.no_data') : t('zones.strip.share', { p: AWR.pct(share) }))}${r && r.worst_level ? ' · ' + AWR.esc(levelLabel(risk, r.worst_level)) : ''}</p>`
      + `<p class="muted">${AWR.esc(thresholdsText('zones.strip.legend', true))}</p>`);
    return el;
  }

  function zoneStrip(upper) {
    const wrap = h('section', { class: 'strip', 'aria-labelledby': 'strip-h' }, h('h2', { id: 'strip-h', text: t('zones.strip.title') }));
    const cur = dayOfSlider();
    const head1 = h('tr', {}, h('th', { rowspan: '2', scope: 'col', text: '' }), ...UPPER.map(([, k]) => h('th', { colspan: '3', scope: 'colgroup', class: 'grp', text: t(k) })));
    const head2 = h('tr', {}, ...UPPER.flatMap(() => DAY_KEYS.map((k, i) => h('th', { scope: 'col', class: i === cur ? 'now' : '', text: t(k) }))));
    const rows = ZONES.map(([zone, zk]) => h('tr', {}, h('th', { scope: 'row', class: 'ap-col', text: t(zk) }),
      ...UPPER.flatMap(([risk]) => [0, 1, 2].map((i) => h('td', {}, zoneTile(upper && upper.zones[zone], risk, zk, i))))));
    wrap.appendChild(h('table', { class: 'grid zones' }, h('thead', {}, head1, head2), h('tbody', {}, rows)));
    wrap.appendChild(h('p', { class: 'muted small', text: thresholdsText('zones.strip.legend', true) }));
    return wrap;
  }

  /** The compact «En route» card: the Peninsula and the Balearics, three days, one row of chips per hazard (the full strip, with the Canaries, is in the details). */
  function routeCard(upper) {
    const row = upper && upper.zones && upper.zones.iberia_baleares, d = AWR.day(), cur = dayOfSlider();
    const dayName = (i) => (d ? AWR.alerts.clock(d.init_time, i * 24, AWR.state.lang).day.split(' ')[0] : t(DAY_KEYS[i]));
    const chip = (risk, i) => {
      const r = row && row[risk] && row[risk].find((x) => x.day === i), share = r ? r.area_share : null, cls = AWR.zone(share);
      const el = h('span', { class: `zc sem-${cls}` + (i === cur ? ' now' : ''), 'aria-label': `${t('risk.' + risk)}, ${t(DAY_KEYS[i])}: ${share === null ? t('app.no_data') : AWR.pct(share) + ' %'}` },
        h('i', { text: dayName(i) }), h('b', { text: share === null ? '–' : AWR.pct(share) }));
      AWR.tip.bind(el, () => `<p class="tip-h"><b>${AWR.esc(t('risk.' + risk))}</b> · ${AWR.esc(t(DAY_KEYS[i]))}</p><p>${AWR.esc(share === null ? t('app.no_data') : t('zones.strip.share', { p: AWR.pct(share) }))}${r && r.worst_level ? ' · ' + AWR.esc(levelLabel(risk, r.worst_level)) : ''}</p><p class="muted">${AWR.esc(thresholdsText('zones.strip.legend', true))}</p>`);
      return el;
    };
    return h('section', { class: 'routecard', 'aria-labelledby': 'rc-h' },
      h('h2', { id: 'rc-h', text: t('board.route') }), h('span', { class: 'muted rc-sub', text: t('board.route.sub') }),
      h('div', { class: 'rc-grid' }, UPPER.map(([risk, k]) => h('div', { class: 'rc-col' }, h('b', { text: t(k) }), h('div', { class: 'rc-chips' }, [0, 1, 2].map((i) => chip(risk, i)))))));
  }

  // ------------------------------------------------------------------ legend and notes
  function legend() {
    const th = AWR.thresholds();
    const band = (cls) => h('li', { class: 'lg' }, h('span', { class: `chip sem-${cls}`, html: AWR.shapeSvg(cls, 14) }),
      h('span', { text: cls === 'none' ? t('legend.none') : `${t('legend.class.' + cls)}: ` + (cls === 'green' ? t('legend.green', { p: AWR.num(th.greenBelow * 100, 0) })
        : cls === 'amber' ? t('legend.amber', { lo: AWR.num(th.greenBelow * 100, 0), hi: AWR.num(th.redFrom * 100, 0) }) : t('legend.red', { p: AWR.num(th.redFrom * 100, 0) })) }));
    const stat = ['demonstrated', 'procedure_verified', 'worse', 'nr'].map((k) => h('li', { class: 'lg' }, h('span', { class: `vs vs-${STATUS[k].cls}`, 'aria-hidden': 'true', text: STATUS[k].icon }), h('span', { text: t(STATUS[k].key + '.long') })));
    return h('section', { class: 'legend', 'aria-label': t('legend.title') }, h('h2', { text: t('legend.title') }),
      h('ul', {}, ['green', 'amber', 'red', 'none'].map(band)), h('ul', { class: 'status-legend' }, stat),
      h('ul', { class: 'cases-legend small', 'aria-label': t('summary.cases') }, // the four ways of having no number: told apart by shape and by words
        h('li', {}, h('b', { class: 'case-low', text: '<1 %' }), ' ', t('summary.case.low')),
        h('li', {}, h('b', { class: 'case-nodata', text: '\u2013' }), ' ', t('summary.case.nodata')),
        h('li', {}, h('i', { class: 'case-hatch', 'aria-hidden': 'true' }), ' ', t('summary.case.hatch')),
        h('li', {}, h('i', { class: 'case-noprod', 'aria-hidden': 'true' }), ' ', t('summary.case.noprod'))),
      h('p', { class: 'muted small', text: t('legend.shapes') }),
      h('p', { class: 'small', text: thresholdsText('label.presentation_thresholds', false) }),
      h('p', { class: 'muted small', text: t('a11y.color_not_alone') }));
  }

  function notes() {
    const block = (title, lines) => h('div', { class: 'note-block' }, h('h3', { text: title }), h('ul', {}, lines.filter(Boolean).map((l) => (typeof l === 'string' ? h('li', { text: l }) : l))));
    const ap = (icaos, text) => h('li', {}, h('b', { text: icaos + ': ' }), text);
    return h('section', { class: 'notes', 'aria-label': t('summary.notes') }, h('h2', { text: t('summary.notes') }),
      block(t('risk.wind'), [t('label.wind_a0'), t('label.aip_backwards'), t('label.lead_range_wind')]),
      block(t('risk.fog'), [t('label.next_night'), t('label.fog_reportable'), ap('LEMG', t('label.lemg_no_skill')), ap('LEZL', t('label.lezl_descriptive'))]),
      block(t('risk.icing'), [h('li', {}, AWR.expBadge('icing')), t('label.icing_us'), t('label.icing_fraction'), t('label.us_only')]),
      block(t('risk.turbulence'), [h('li', {}, AWR.expBadge('turbulence')), t('label.turb_us'), t('label.turb_fraction')]),
      block(t('risk.contrails'), [t('label.modelled_exposure')]),
      h('p', { class: 'small', text: t('label.twelve_of_14') }));
  }

  // ------------------------------------------------------------------ map
  /**
   * The nowcast behind the map at the slider hour, or ``null`` (then the map is the daily model, exactly as before).  Only when the last emission
   * is at most 90 min old (browser clock) and the hour of the slider is one of its six leads, t0+1 h..t0+6 h by whole hours.  The two models are
   * never blended: with this view every mark takes its numbers from the emission, ``null`` included.
   */
  const NC_HOUR = 3600000, NC_MAX_AGE_MIN = 90;
  function nowcastView(now) {
    const p = AWR.data['nowcast/latest'], d = AWR.day();
    if (!p || !p.airports || !d || !d.init_time) return null;
    const t0 = Date.parse(p.t0), valid = Date.parse(d.init_time) + AWR.state.h * NC_HOUR;
    if (!Number.isFinite(t0) || !Number.isFinite(valid)) return null;
    const age = ((now === undefined ? AWR.now() : now) - t0) / 60000;
    if (!(age <= NC_MAX_AGE_MIN)) return null;
    const lead = (Math.floor(valid / NC_HOUR) - Math.floor(t0 / NC_HOUR));
    if (lead < 1 || lead > 6) return null;
    return { p, t0, lead, valid, age, level: AWR.nowcast.freshness(age) };
  }
  AWR.mapNowcast = nowcastView;

  /** What the map shows for one airport at the slider hour: the wind cell of the day and the fog cell of the next night, and the surface wind. */
  function markState(icao) {
    const d = AWR.day(), day = dayOfSlider();
    const nv = nowcastView();
    const cell = (risk, dayIdx) => {
      if (nv) { // the nowcast of that lead: a missing case is no data, never filled from the daily model
        const a = nv.p.airports[icao], e = a && a[risk] ? a[risk][nv.lead - 1] : null;
        if (!e || e.p === null || e.p === undefined) return { cls: 'none', p: null, x: null, src: e ? e.served : null, valid: e ? e.valid : null };
        return { cls: AWR.sem(e.p), p: e.p, x: e.x_clim === undefined ? null : e.x_clim, src: e.served, valid: e.valid };
      }
      const cv = AWR.cellView(icao, risk);
      if (!cv) return { cls: 'none', p: null, x: null };
      const tl = AWR.tileOf(cv.block, cv.arm, dayIdx, d.leads);
      const p = tl.max_p === undefined ? null : tl.max_p;
      return { cls: AWR.sem(p), p, x: tl.x_clim || null, band: tl.clim_band || null };
    };
    const wind = cell('wind', day), fog = cell('fog', 0);
    const worst = [wind, fog].filter((c) => c.p !== null).sort((x, y) => y.p - x.p)[0] || { cls: 'none', p: null };
    let arrow = null;
    const cv = AWR.cellView(icao, 'wind');
    const idx = AWR.leadIndex(d.leads, AWR.state.h);
    if (cv && cv.block.members && idx >= 0) arrow = { dir: cv.block.members.dir_deg[idx], kt: cv.block.members.speed_kt.med[idx] };
    return { wind, fog, worst, arrow, nowcast: nv };
  }
  AWR.mapMark = markState;

  const hhmm = (ms) => new Date(ms).toISOString().slice(11, 16);
  /** Where a nowcast value comes from, for the tooltips and the card: N* or persistence, and the valid hour. */
  const ncSource = (c, nv) => (nv && c.src ? t('summary.nowcast.map_src', { src: t('summary.nowcast.src.' + c.src), time: hhmm(c.valid ? Date.parse(c.valid) : nv.valid) }) : '');

  const runwayPairs = (icao) => AWR.pairRunways((((AWR.data['static/runways'] || {}).airports || {})[icao] || {}).ends || []);
  /** 64 px on a wide map, 56 on a narrower one, 46 on a phone; in the Canary inset, which is small, 38 and 28 on a phone. */
  const markSize = (inset) => (mapState && mapState.map && mapState.map.getContainer ? Math.min(AWR.runwaymark.sizeFor(mapState.map.getContainer().clientWidth), inset ? (mapState.map.getContainer().clientWidth < 520 ? 28 : 38) : 64) : 64);

  /** One airport mark: a disc with its runways (runwaymark.js), the code and the numbers under it.  Choosing it flies into the airport. */
  function buildMark(icao, size) {
    const disc = AWR.runwaymark.disc(runwayPairs(icao), size);
    const el = h('button', { type: 'button', class: 'mk2', 'data-icao': icao },
      h('span', { class: 'halo' }), h('span', { class: 'badge' }, disc.svg),
      h('span', { class: 'mk2-l' }, h('span', { class: 'nm' }, AWR.publicCopy() ? h('b', { class: 'code' }, h('span', { class: 'ln', text: AWR.cityOf(icao) }), h('span', { class: 'lc', text: icao })) : h('b', { class: 'code', text: icao }), h('span', { class: 'kt' })), h('span', { class: 'pcs' })), h('span', { class: 'mk-hover' }));
    el._disc = disc; el._size = size; el.style.setProperty('--disc', size + 'px');
    el.addEventListener('click', (ev) => { ev.stopPropagation(); flyInto(icao); });
    return el;
  }

  /** Choosing an airport flies the camera to its runways (about 1.2 s) and opens the airport screen on that view; reduced motion: at once. */
  function flyInto(icao) {
    const m = AWR.airportMeta(icao), ms = mapState;
    const go = () => { AWR.setState({ screen: 'airport', ap: icao }, true); if (!calmMotion()) root.setTimeout(() => { const m2 = document.getElementById('ap-map'); if (m2) m2.scrollIntoView({ block: 'nearest' }); }, 80); };
    const calmMotion = () => !AWR.motion || !AWR.motion.enabled();
    const map = ms && (m.zone === 'canarias' && ms.inset ? ms.inset : ms.map);
    const calm = !AWR.motion || !AWR.motion.enabled();
    if (!map || map.flat || calm || !Number.isFinite(m.lon) || ms.flying) { go(); return; }
    ms.flying = true;
    const stage = document.getElementById('sum-stage');
    if (stage) stage.classList.add('flying');
    AWR.arrive = { icao, center: [m.lon, m.lat], zoom: 13, at: Date.now() };
    let done = false;
    const end = () => { if (done) return; done = true; if (AWR.flightStillWanted(AWR.state.screen, ms, mapState)) go(); };
    map.once('moveend', end);
    setTimeout(end, 1700);
    map.flyTo({ center: [m.lon, m.lat], zoom: 13, duration: 1200, curve: 1.3, essential: true });
  }

  /** The small label over the map while the marks show the nowcast (hidden otherwise). */
  function paintNowcastLabel(nv) {
    const el = document.getElementById('map-nowcast');
    if (!el) return;
    el.hidden = !nv;
    el.className = 'map-nowcast small' + (nv ? ' age-' + nv.level : '');
    el.textContent = nv ? t('nowcast.label.line', { time: hhmm(nv.t0) }) : '';
  }

  function refreshMarkers(animate) {
    paintNowcastLabel(nowcastView());
    if (!mapState) return;
    const pal = AWR.palette();
    const colour = (cls) => (pal && pal.semaphore && pal.semaphore[cls] ? pal.semaphore[cls].fill : '#7d8995');
    for (const [icao, el] of Object.entries(mapState.markers)) {
      const size = markSize(AWR.airportMeta(icao).zone === 'canarias');
      if (el._size !== size) { const fresh = buildMark(icao, size); el.replaceChildren(...fresh.childNodes); el._disc = fresh._disc; el._size = size; el.style.setProperty('--disc', size + 'px'); }
      const st = markState(icao);
      const wind = st.arrow && Number.isFinite(st.arrow.dir) && Number.isFinite(st.arrow.kt) ? st.arrow : null;
      el._disc.set({ ring: { cls: st.wind.cls, p: st.wind.p, color: colour(st.wind.cls) }, fog: st.fog.p === null ? null : { cls: st.fog.cls, p: st.fog.p, color: colour(st.fog.cls) }, wind });
      el.classList.toggle('pulse', st.wind.cls === 'red');
      const lab = el.querySelector('.mk2-l');
      lab.querySelector('.kt').textContent = wind ? ' ' + AWR.num(wind.kt, 0) + ' kt' : '';
      const pcs = lab.querySelector('.pcs');
      pcs.replaceChildren();
      for (const [c, risk] of [[st.wind, 'wind'], [st.fog, 'fog']]) if (c.p !== null && c.p >= 0.1) pcs.appendChild(h('span', { class: `pc sem-${c.cls} ${risk}`, html: (risk === 'fog' ? '<i class="fg" aria-hidden="true">≋</i>' : AWR.shapeSvg(c.cls, 10)) + `<b>${AWR.esc(AWR.pct(c.p))}</b>%` }));
      el.querySelector('.mk-hover').innerHTML = `<b>${AWR.esc(icao)}</b>`
        + `<span>${AWR.esc(AWR.windName(icao))}: ${st.wind.p === null ? '–' : AWR.esc(AWR.pct(st.wind.p)) + ' %'}</span>`
        + `<span>${AWR.esc(t('risk.fog'))}: ${st.fog.p === null ? '–' : AWR.esc(AWR.pct(st.fog.p)) + ' %'}</span>`
        + (wind ? `<span>${AWR.esc(t('airport.wind_arrow', { speed: AWR.num(wind.kt, 0), dir: AWR.num(wind.dir, 0) }))}</span>` : '')
        + (st.nowcast ? `<span class="muted">${AWR.esc(ncSource(st.wind.src ? st.wind : st.fog, st.nowcast))}</span>` : '');
      el.setAttribute('aria-label', `${icao}: ${AWR.windName(icao)} ${st.wind.p === null ? t('app.no_data') : AWR.pct(st.wind.p) + ' %'}; ${t('risk.fog')} ${st.fog.p === null ? t('app.no_data') : AWR.pct(st.fog.p) + ' %'}`
        + (wind ? `; ${t('airport.wind_arrow', { speed: AWR.num(wind.kt, 0), dir: AWR.num(wind.dir, 0) })}` : '') + '. ' + t('maps.open_airport'));
    }
    void animate;
  }

  // ------------------------------------------------------------------ the base map: land clearly lighter than sea, a visible coast, few labels
  const LAND = '#2c4663', SEA = '#030710', COAST = '#9cc6ee';
  const COAST_BOX = [-20, 25.5, 6, 46]; // the box the embedded coastline is clipped to (awr.panel.site.COAST_BOX)
  const KEEP_LABELS = /^place_country_/;
  /** After every style load: land lighter than sea, countries only; without tiles (or before they come) our own land and coast from ``static/coast``. */
  function styleBase(map) {
    const st = map.getStyle();
    if (!st) return;
    const online = !!(st.sources && st.sources.openmaptiles);
    const has = (id) => !!map.getLayer(id);
    const paint = (id, k, v) => { if (has(id)) map.setPaintProperty(id, k, v); };
    const coast = AWR.data['static/coast'];
    const poly = coast && AWR.runwaymark ? AWR.runwaymark.landPolygons(coast, COAST_BOX) : null;
    if (online) {
      paint('background', 'background-color', LAND); // the tiles have the coast of the whole world; our own land (cut at its box) is only for the map without network
      paint('water', 'fill-color', SEA);
      for (const id of ['landcover_wood', 'landuse_park']) paint(id, 'fill-color', '#243a52');
      for (const id of ['boundary_country_z0-4', 'boundary_country_z5-']) if (has(id)) { paint(id, 'line-color', '#5f7f9f'); map.setFilter(id, ['all', ['==', ['get', 'admin_level'], 2], ['!=', ['get', 'maritime'], 1]]); } // no borders drawn on the sea
      paint('boundary_state', 'line-color', '#34495f');
      for (const l of st.layers) {
        if (l.type !== 'symbol') continue;
        if (/^place_/.test(l.id) && !KEEP_LABELS.test(l.id)) map.setLayoutProperty(l.id, 'visibility', 'none');
        else if (/^place_/.test(l.id)) { paint(l.id, 'text-color', '#8aa2bb'); paint(l.id, 'text-halo-color', '#0a121c'); }
        else if (l.id === 'water_name') paint(l.id, 'text-color', '#46607a');
      }
    }
    if (online || !poly || map.getSource('own-coast')) return;
    map.addSource('own-coast', { type: 'geojson', data: coast });
    map.addSource('own-land', { type: 'geojson', data: poly });
    map.setPaintProperty('bg', 'background-color', SEA);
    map.addLayer({ id: 'own-land', type: 'fill', source: 'own-land', paint: { 'fill-color': LAND, 'fill-antialias': true } });
    map.addLayer({ id: 'own-coast-glow', type: 'line', source: 'own-coast', layout: { 'line-join': 'round' }, paint: { 'line-color': COAST, 'line-width': 5, 'line-blur': 4, 'line-opacity': 0.22 } });
    map.addLayer({ id: 'own-coast-line', type: 'line', source: 'own-coast', layout: { 'line-join': 'round' }, paint: { 'line-color': COAST, 'line-width': 1.1, 'line-opacity': 0.75 } });
  }

  const IBERIA = [[-9.9, 35.7], [4.9, 44.1]];
  const CANARIAS = [[-16.6, 27.9], [-15.35, 28.5]]; // the three airports; the discs and the codes under them fit in the padding
  const insetPad = (frame) => (frame.clientWidth < 200 ? { top: 22, bottom: 44, left: 38, right: 34 } : { top: 32, bottom: 60, left: 60, right: 56 });

  function addMarkers(map, icaos) {
    for (const icao of icaos) {
      const m = AWR.airportMeta(icao);
      if (!Number.isFinite(m.lon)) continue;
      const el = buildMark(icao, markSize(m.zone === 'canarias'));
      if (map.flat) map.add(el, m.lon, m.lat);
      else { el._mk = new root.maplibregl.Marker({ element: el }).setLngLat([m.lon, m.lat]).addTo(map); el._map = map; }
      mapState.markers[icao] = el;
    }
    if (!map.flat) { map.on('zoomend', () => spreadMarks(map)); map.on('resize', () => spreadMarks(map)); spreadMarks(map); }
  }

  /** Marks closer than their discs are pushed apart on screen (with a leader to the true position); recomputed at every zoom and resize. */
  function spreadMarks(map) {
    const els = Object.values((mapState && mapState.markers) || {}).filter((e) => e._map === map);
    if (!els.length) return;
    const P = els.map((e) => { const q = map.project(e._mk.getLngLat()); return { e, x: q.x, y: q.y, dx: 0, dy: 0, r: e._size / 2 + 3 }; });
    for (let it = 0; it < 60; it++) {
      for (let i = 0; i < P.length; i++) for (let j = i + 1; j < P.length; j++) {
        const a = P[i], b = P[j];
        let vx = b.x + b.dx - a.x - a.dx, vy = b.y + b.dy - a.y - a.dy;
        const d = Math.hypot(vx, vy / 1.8) || 0.01, need = a.r + b.r + 2;
        if (d >= need) continue;
        const k = (need - d) / 2 / d;
        if (d < 0.5) { vx = 1; vy = 0; }
        a.dx -= vx * k; a.dy -= vy * k; b.dx += vx * k; b.dy += vy * k;
      }
      for (const p of P) { const m = Math.hypot(p.dx, p.dy), cap = p.r * 2.2; if (m > cap) { p.dx *= cap / m; p.dy *= cap / m; } }
    }
    for (const p of P) {
      const dx = Math.round(p.dx), dy = Math.round(p.dy), moved = Math.hypot(dx, dy) > 2;
      p.e._mk.setOffset([moved ? dx : 0, moved ? dy : 0]);
      let lead = p.e.querySelector('.lead');
      if (!moved) { if (lead) lead.remove(); continue; }
      if (!lead) { lead = h('i', { class: 'lead', 'aria-hidden': 'true' }, h('u', {})); p.e.prepend(lead); }
      const len = Math.hypot(dx, dy);
      lead.style.width = len + 'px';
      lead.style.transform = `rotate(${Math.atan2(-dy, -dx)}rad)`;
    }
    schedulePlace(); // the legend and the inset keep clear of the marks where they stand now
  }

  /**
   * The background of the map: the altitude, at cruise.  On by default: wind particles and the zones of the risk (turbulence, or icing for
   * climb and descent) at one flight level, both faint so that the airport marks (the surface) stay in front.  The zones are T11's
   * ``AWR.zoneLayer`` with the ``danger`` profile (nothing below 10 %, a faint stain to 40 %, stronger fill and contour from 40 %); the particles
   * are ``AWR.windLayer``.  Both follow the slider; one control: the chip, the risk, the level and an off button.
   */
  const CRUISE_RISKS = [['turbulence', 'risk.turbulence'], ['icing', 'risk.icing']];
  const CRUISE_DEFAULT = { turbulence: 340, icing: 140 };

  function cruiseLevels(risk) {
    const up = AWR.upper();
    const all = up && AWR.up ? AWR.up.levelsOf(up, risk) : [];
    const sel = risk === 'turbulence' ? all.filter((l) => [300, 340, 390].includes(l)) : all.filter((l) => l >= 100 && l <= 240);
    return sel.length ? sel : all;
  }

  function cruisePick(risk, want) {
    const lv = cruiseLevels(risk);
    if (!lv.length) return null;
    if (want !== undefined && lv.includes(want)) return want;
    const d = CRUISE_DEFAULT[risk];
    return lv.reduce((best, l) => (Math.abs(l - d) < Math.abs(best - d) ? l : best), lv[0]);
  }

  function dropBackground() {
    if (!mapState || !mapState.cr) return;
    for (const k of ['zones', 'wind']) {
      const hd = mapState.cr[k];
      if (hd && hd.remove) { try { hd.remove(); } catch (e) { /* the map is gone */ } }
      mapState.cr[k] = null;
    }
  }

  /** (Re)build the two layers for the risk and level in ``mapState.cr``: the old ones are removed first, one set at a time. */
  function applyBackground() {
    const cr = mapState && mapState.cr, up = AWR.upper();
    if (!cr) return;
    dropBackground();
    cr.ticket = (cr.ticket || 0) + 1;
    if (!cr.on || !up || cr.level === null) return;
    const h0 = AWR.state.h;
    // DOM marks sit above the map canvas, so the layers are always under their halos; the particles are dimmed in CSS
    if (AWR.zoneLayer) cr.zones = AWR.zoneLayer(mapState.map, { upper: up, risk: cr.risk, level: cr.level, h: h0, opacity: 70, day: AWR.state.day, profile: 'danger' });
    if (AWR.windLayer && cr.level >= 240) {
      // the particles start once the base map has drawn (or after a short wait): their loop must never keep MapLibre from loading its tiles
      const ticket = (cr.ticket = (cr.ticket || 0) + 1), level = cr.level, map = mapState.map;
      whenIdle(map, () => {
        if (!mapState || mapState.cr !== cr || cr.ticket !== ticket || !cr.on || cr.wind) return;
        cr.wind = AWR.windLayer(map, { upper: up, fl: level, h: AWR.state.h, ramp: AWR.wind.RAMP, tau: 0.8 });
      });
    }
  }

  /** ``fn`` once the map has finished drawing (``idle``), at most ``ms`` later. */
  function whenIdle(map, fn, ms) {
    let done = false;
    const go = () => { if (!done) { done = true; fn(); } };
    root.setTimeout(go, ms || 3500);
    if (map.loaded && map.loaded() && !(map.isMoving && map.isMoving())) root.setTimeout(go, 300); else map.once('idle', () => root.setTimeout(go, 150));
  }

  function cruiseSetHour(hr) {
    const cr = mapState && mapState.cr;
    if (!cr) return;
    if (cr.zones && cr.zones.setHour) cr.zones.setHour(hr); // the layers cross-fade (GSAP) when the hour changes
    if (cr.wind && cr.wind.setHour) cr.wind.setHour(hr);
  }

  /** The children of the legend (never ``null``: ``replaceChildren`` would print it).  The marks, the moving wind aloft with its ramp, the two heights. */
  function legendKids(cr, fl) {
    const on = !!(cr && cr.available && cr.on);
    const km = on && cr.level !== null && cr.level !== undefined && cr.risk !== 'contrails' ? Math.round((cr.level * 30.48) / 1000 / 0.1) / 10 : null;
    const ramp = (AWR.wind && AWR.wind.RAMP) || [];
    const kids = [];
    if (on && cr.level >= 240) {
      kids.push(h('p', { class: 'lg-wind' }, h('b', { text: t('maps.wind_aloft', { km: km === null ? '10' : AWR.num(km, 0) }) })),
        h('div', { class: 'lg-ramp', 'aria-hidden': 'true', style: ramp.length ? `background:linear-gradient(90deg,${ramp.join(',')})` : null }),
        h('div', { class: 'lg-ticks small' }, ...['0', '40', '80', '110+ kt'].map((x) => h('span', { text: x }))),
        h('p', { class: 'lg-aloft', text: t('maps.legend.aloft', { fl }) }));
    }
    kids.push(h('details', { class: 'lg-more' }, h('summary', { text: t('maps.legend.key') }), h('p', { class: 'lg-marks', text: t('maps.legend.disc') }),
      on ? h('p', { text: t(cr.risk === 'icing' ? 'summary.legend.bg_icing' : 'summary.legend.bg_turb', { fl }) }) : null));
    if (on) kids.push(AWR.expBadge ? AWR.expBadge(cr.risk) : null);
    return kids.filter(Boolean);
  }
  AWR.mapLegendKids = legendKids;

  function renderCruise() {
    const box = document.getElementById('cruise-box');
    if (!box || !mapState) return;
    const cr = mapState.cr, fl = cr.level === null ? '' : AWR.up.levelText(cr.risk, cr.level);
    const seg = (items, cur, onpick, label) => h('div', { class: 'segs small', role: 'group', 'aria-label': label },
      items.map(([key, text]) => h('button', { type: 'button', class: 'seg' + (key === cur ? ' on' : ''), 'aria-pressed': key === cur ? 'true' : 'false', text, onclick: () => onpick(key) })));
    const set = (patch) => { Object.assign(cr, patch); applyBackground(); renderCruise(); };
    let kids;
    if (!cr.available) kids = [h('span', { class: 'chip-t muted', text: t('summary.bg.noupper') })];
    else if (!cr.on) kids = [h('span', { class: 'chip-t muted', text: t('summary.cruise.off') }), h('button', { type: 'button', class: 'zoombtn', text: t('summary.cruise.turnon'), onclick: () => set({ on: true }) })];
    else {
      kids = [h('span', { class: 'chip-t' }, h('i', { class: 'dot', 'aria-hidden': 'true' }), t(cr.risk === 'icing' ? 'summary.cruise.chip_icing' : 'summary.cruise.chip', { fl })),
        seg(CRUISE_RISKS.map(([k, l]) => [k, t(l)]), cr.risk, (k) => set({ risk: k, level: cruisePick(k) }), t('summary.bg.label')),
        seg(cruiseLevels(cr.risk).map((l) => [l, AWR.up.levelText(cr.risk, l)]), cr.level, (l) => set({ level: l }), t('enroute.level')),
        h('button', { type: 'button', class: 'zoombtn', text: t('summary.cruise.turnoff'), onclick: () => set({ on: false }) })];
    }
    box.replaceChildren(...kids);
    const lg = document.getElementById('maplegend-body');
    if (lg) lg.replaceChildren(...legendKids(cr, fl));
    const note = cr.available && cr.on && AWR.up.refreshNote(AWR.upper());
    if (lg && note) lg.appendChild(h('p', { class: 'up-refresh', text: note }));
    schedulePlace(); // the chip and the legend change size with the background
  }

  /**
   * The key of the map: marks and background.  On a desktop it is the always-open card it has been; on a phone it is a «Legend» chip that opens the same
   * text over the map when touched.  The text goes into ``#maplegend-body`` (renderCruise).
   */
  function legendBox(...body) {
    const wrap = h('div', { class: 'maplegend', id: 'maplegend' });
    const btn = h('button', { type: 'button', class: 'legend-btn', 'aria-expanded': 'false', 'aria-controls': 'maplegend-body', text: 'ⓘ ' + t('legend.title') });
    btn.addEventListener('click', () => {
      const open = !wrap.classList.contains('open');
      wrap.classList.toggle('open', open);
      btn.setAttribute('aria-expanded', open ? 'true' : 'false');
      btn.textContent = (open ? '× ' : 'ⓘ ') + t('legend.title');
      placeOverlays();
    });
    wrap.append(btn, h('div', { class: 'legend-body', id: 'maplegend-body' }, ...body));
    return wrap;
  }

  /**
   * The Canary inset and the legend sit in a corner of the map that holds no airport mark.  The corners are tried in a fixed order; each trial
   * measures the real boxes of the marks (badge and code) against the inset, the legend and the background chip, and the first corner pair with
   * no overlap wins (then a smaller inset, then the pair with the fewest overlaps).  Runs after the first fit, on every resize and when the legend opens.
   * Only the initial view is guarded: a person who pans or zooms moves the marks on purpose.
   */
  const SLOTS = [['br', 'bl'], ['bl', 'br'], ['br', 'tl'], ['bl', 'tr'], ['tl', 'br'], ['tr', 'bl'], ['tl', 'bl'], ['tr', 'br']];
  const rectOf = (e) => { const r = e.getBoundingClientRect(); return { l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width, h: r.height }; };
  const hit = (a, b, pad) => a.w > 0 && b.w > 0 && a.l < b.r + pad && a.r > b.l - pad && a.t < b.b + pad && a.b > b.t - pad;
  function overlayHits(stage, inset, legend, cruise) {
    const marks = [];
    stage.querySelectorAll('.mk2').forEach((m) => { if (inset && inset.contains(m)) return; m.querySelectorAll('.badge, .mk2-l').forEach((x) => marks.push(rectOf(x))); });
    const boxes = [inset, legend, cruise].filter(Boolean).map((e) => ({ e, r: rectOf(e) }));
    let n = 0;
    for (const { e, r } of boxes) if (e !== cruise) for (const m of marks) if (hit(r, m, 4)) n += 1;
    if (cruise) for (const m of marks) if (hit(rectOf(cruise), m, 2)) n += 1;
    if (inset && legend && hit(rectOf(inset), rectOf(legend), 6)) n += 1;
    if (inset && cruise && hit(rectOf(inset), rectOf(cruise), 6)) n += 1;
    if (legend && cruise && hit(rectOf(legend), rectOf(cruise), 6)) n += 1;
    return n;
  }
  function placeOverlays() {
    const stage = document.getElementById('sum-stage');
    if (!stage) return;
    const inset = stage.querySelector('.inset'), legend = stage.querySelector('.maplegend'), cruise = document.getElementById('cruise-box');
    let best = null;
    for (const compact of [false, true]) {
      stage.toggleAttribute('data-compact', compact);
      for (const [a, b] of SLOTS) {
        stage.setAttribute('data-inset', a);
        stage.setAttribute('data-legend', b);
        const n = overlayHits(stage, inset, legend, cruise);
        if (best === null || n < best.n) best = { n, a, b, compact };
        if (n === 0) return;
      }
    }
    stage.toggleAttribute('data-compact', best.compact);
    stage.setAttribute('data-inset', best.a);
    stage.setAttribute('data-legend', best.b);
  }
  let overlayTimer = 0;
  const schedulePlace = () => { root.cancelAnimationFrame(overlayTimer); overlayTimer = root.requestAnimationFrame(() => { overlayTimer = root.requestAnimationFrame(placeOverlays); }); };

  function cruiseControl(box) { // ``box``: ``{stage, cruiseHost}`` of buildMap
    const meta = AWR.meta();
    const hasUpper = !!(meta && meta.files && meta.files.upper) && !!AWR.up;
    mapState.cr = { on: true, risk: 'turbulence', level: null, available: hasUpper, zones: null, wind: null };
    box.cruiseHost.appendChild(h('div', { class: 'cruise', id: 'cruise-box', role: 'group', 'aria-label': t('summary.bg.label') }));
    box.stage.appendChild(legendBox());
    renderCruise();
    if (!hasUpper) return;
    const my = gen;
    AWR.load('days/' + AWR.state.day + '/upper').then(() => {
      if (my !== gen || !mapState) return;
      const cr = mapState.cr;
      cr.level = cruisePick('turbulence');
      if (cr.level === null) { cr.risk = 'icing'; cr.level = cruisePick('icing'); }
      applyBackground();
      renderCruise();
    }).catch(() => { if (mapState) { mapState.cr.available = false; renderCruise(); } });
  }

  /**
   * A flat map for when WebGL is not there (a capture without a GPU, an old browser): the embedded coastline as SVG and the same marks, placed by
   * a plain projection that keeps the proportions.  It has the three things the marks need: ``add(el, lon, lat)``, ``card(body, lon, lat)`` and
   * ``remove()``.  No altitude layers (they are MapLibre layers): the marks, the table and the cards are all there.
   */
  function flatMap(el, bounds) {
    const NS = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('class', 'flat-coast');
    svg.setAttribute('aria-hidden', 'true');
    el.appendChild(svg);
    const items = [];
    let project = null;
    const k = Math.cos(((bounds[0][1] + bounds[1][1]) / 2) * Math.PI / 180);
    function layout() {
      const W = el.clientWidth || 600, H = el.clientHeight || 400;
      const dx = (bounds[1][0] - bounds[0][0]) * k, dy = bounds[1][1] - bounds[0][1];
      const sc = Math.min(W / dx, H / dy) * 0.94, ox = (W - dx * sc) / 2, oy = (H - dy * sc) / 2;
      project = (lon, lat) => ({ x: ox + (lon - bounds[0][0]) * k * sc, y: oy + (bounds[1][1] - lat) * sc });
      svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
      const coast = AWR.data['static/coast'];
      svg.replaceChildren();
      for (const f of (coast && coast.features) || []) {
        const d = f.geometry.coordinates.map(([lo, la], i) => { const p = project(lo, la); return (i ? 'L' : 'M') + p.x.toFixed(1) + ' ' + p.y.toFixed(1); }).join('');
        const path = document.createElementNS(NS, 'path');
        path.setAttribute('d', d);
        svg.appendChild(path);
      }
      for (const it of items) { const p = project(it.lon, it.lat); it.el.style.left = p.x + 'px'; it.el.style.top = p.y + 'px'; }
    }
    const ro = typeof ResizeObserver === 'function' ? new ResizeObserver(layout) : null;
    if (ro) ro.observe(el);
    AWR.tryLoad('static/coast').then(layout);
    layout();
    return {
      flat: true,
      add(m, lon, lat) { m.style.position = 'absolute'; el.appendChild(m); items.push({ el: m, lon, lat }); layout(); },
      remove() { if (ro) ro.disconnect(); },
    };
  }

  /** The room the Iberian peninsula gets inside the map: a phone keeps a thin margin so that the marks stay legible. */
  const fitPadding = (el) => (el.clientWidth < 520 ? { top: 22, bottom: 30, left: 20, right: 6 } : { top: 40, bottom: 40, left: 64, right: 30 });

  function buildMap(box) {
    const el = h('div', { class: 'map big', id: 'sum-map', role: 'region', 'aria-label': t('a11y.map') });
    // stage: the map and what sits on it (inset, legend); cruise: the background controls, over the map on a desktop and under it on a phone
    const stage = h('div', { class: 'mapstage', id: 'sum-stage', 'data-inset': 'br', 'data-legend': 'bl' }, el);
    const cruiseHost = h('div', { class: 'cruise-host' });
    box.appendChild(h('p', { class: 'map-nowcast small', id: 'map-nowcast', hidden: true, role: 'status' }));
    box.appendChild(h('div', { class: 'mapbox' }, stage, cruiseHost));
    box.appendChild(AWR.attribution());
    let map = AWR.makeMap(el, { center: [-3.5, 40], zoom: 5 }, (m) => styleBase(m));
    if (!map && AWR.state.map) { // no WebGL: the flat map; with ``map=0`` (tests) there is no map at all, as before
      el.querySelectorAll('.map-note').forEach((n) => n.remove());
      el.classList.add('flat');
      map = flatMap(el, IBERIA);
      mapState = { map, inset: null, markers: {}, popup: null, cr: null };
      addMarkers(map, AWR.AIRPORTS.filter((i) => AWR.airportMeta(i).zone !== 'canarias'));
      const frame = h('div', { class: 'inset flat' }, h('div', { class: 'inset-map', id: 'sum-inset' }), h('p', { class: 'inset-t', text: t('zone.canarias') }));
      stage.appendChild(frame);
      mapState.inset = flatMap(frame.firstChild, CANARIAS);
      addMarkers(mapState.inset, AWR.AIRPORTS.filter((i) => AWR.airportMeta(i).zone === 'canarias'));
      stage.appendChild(legendBox(h('p', { text: t('summary.legend.marks') }), h('p', { text: t('app.offline_gl') })));
      refreshMarkers(false);
      if (AWR.motion) AWR.motion.enter(el.querySelectorAll('.mk2 .badge'), { y: 0, scale: 0.4, amount: 0.5, delay: 0.25 });
      if (root.ResizeObserver) new root.ResizeObserver(schedulePlace).observe(el);
      schedulePlace();
      return;
    }
    if (!map) return;
    mapState = { map, inset: null, markers: {}, popup: null, cr: null };
    AWR.tryLoad('static/coast').then(() => { for (const m of [map, mapState && mapState.inset]) if (m && m.isStyleLoaded && m.isStyleLoaded()) styleBase(m); }).catch(() => {});
    map.fitBounds(IBERIA, { padding: fitPadding(el), animate: false });
    addMarkers(map, AWR.AIRPORTS.filter((i) => AWR.airportMeta(i).zone !== 'canarias'));
    // the Canary Islands are 1,700 km away: a framed inset, as on the maps of Spain, keeps their three airports apart
    const frame = h('div', { class: 'inset' }, h('div', { class: 'inset-map', id: 'sum-inset' }), h('p', { class: 'inset-t', text: t('zone.canarias') }));
    stage.appendChild(frame);
    const inset = AWR.makeMap(frame.firstChild, { center: [-16.1, 28.2], zoom: 7 }, (m) => styleBase(m));
    if (inset) {
      mapState.inset = inset;
      inset.fitBounds(CANARIAS, { padding: insetPad(frame), animate: false });
      addMarkers(inset, AWR.AIRPORTS.filter((i) => AWR.airportMeta(i).zone === 'canarias'));
      inset.on('resize', () => inset.fitBounds(CANARIAS, { padding: insetPad(frame), animate: false }));
    }
    const zoomed = () => el.classList.toggle('zoomed', map.getZoom() >= 6.4); // the percentages appear on the marks with zoom
    map.on('zoom', zoomed);
    // a turn of the phone or a window resize refits the peninsula, unless a person has already moved the map
    let moved = false;
    map.on('dragstart', () => { moved = true; });
    map.on('zoomstart', (ev) => { if (ev.originalEvent) moved = true; });
    map.on('resize', () => { if (!moved) map.fitBounds(IBERIA, { padding: fitPadding(el), animate: false }); schedulePlace(); });
    cruiseControl({ stage, cruiseHost });
    refreshMarkers(false);
    if (AWR.motion) AWR.motion.enter(el.querySelectorAll('.mk2 .badge'), { y: 0, scale: 0.4, amount: 0.5, delay: 0.25 }); // not the marker itself: MapLibre positions it with its transform
    map.once('idle', schedulePlace);
    schedulePlace();
  }

  // ------------------------------------------------------------------ screen
  let board = null, renderedDay = -1;
  function fillLeft(sum, first) {
    AWR.tip.hide();
    const left = sum.querySelector('.sum-left'), below = sum.querySelector('.below-main');
    renderedDay = dayOfSlider();
    const table = h('div', { class: 'table-wrap' }, airportTable());
    board = AWR.alerts.card(table);
    left.replaceChildren(h('h2', { class: 'sr-only', text: t('tab.summary') }), board.el);
    const st = sum.querySelector('.sum-title'), d = AWR.day();
    if (st) st.replaceChildren(h('p', { class: 'st-h', text: board.title }), h('p', { class: 'muted st-sub', text: d ? t('board.forecast', { date: AWR.longDate(d.init_time.slice(0, 10), AWR.state.lang) }) : '' }));
    below.replaceChildren(h('div', { class: 'below-a' }, modelLine(), legend()), h('div', { class: 'below-b' }, h('div', { id: 'strip-slot' }), notes()));
    fillStrip(AWR.upper());
    const tiles = Array.from(left.querySelectorAll('#ap-table button.tile'));
    const now = {};
    tiles.forEach((el) => { if (el.dataset.p !== undefined) now[el.dataset.key] = Number(el.dataset.p); });
    if (AWR.motion && !first) tiles.forEach((el) => { if (el.dataset.key in now && el.dataset.key in lastP) AWR.motion.count(el.querySelector('.t-p'), lastP[el.dataset.key], now[el.dataset.key], (v) => AWR.pct(v)); });
    lastP = now;
  }

  function fillStrip(upper) {
    const slot = document.getElementById('strip-slot'), rc = document.getElementById('route-slot');
    if (slot) slot.replaceChildren(zoneStrip(upper));
    if (rc) rc.replaceChildren(routeCard(upper));
  }

  function loadUpper(my) {
    const meta = AWR.meta();
    if (!meta || !meta.files || !meta.files.upper) return;
    AWR.load('days/' + AWR.state.day + '/upper').then(() => { if (my === gen) fillStrip(AWR.upper()); }).catch(() => {});
  }

  /**
   * The 0-6 h closed test in the Summary tab (compact): the overall reading of each hazard and the six principal contrasts, literally those of
   * ``static/nowverif`` (the block the Verification tab draws in full); nothing is computed here.  ``null`` for anything but opened / pending /
   * unavailable.  The formats are those of nowverif.js (``AWR.nowverif.fmt``).
   */
  AWR.nowSummarySection = function () {
    const data = AWR.data['static/nowverif'];
    if (!data || !['opened', 'pending', 'unavailable'].includes(data.state)) return null;
    const f = (AWR.nowverif && AWR.nowverif.fmt) || {};
    const fin = (v) => typeof v === 'number' && Number.isFinite(v);
    const num = f.num || ((v, d) => (fin(v) ? AWR.num(v, d) : '–'));
    const interval = f.interval || ((lo, hi, d) => (fin(lo) && fin(hi) ? `${AWR.num(lo, d)} … ${AWR.num(hi, d)}` : '–'));
    const verdict = f.verdict || ((v) => String(v));
    const sec = h('section', { class: 'sum-nowcast', 'data-state': data.state }, h('h2', { text: t('summary.nowcast.title') }));
    if (data.state !== 'opened') {
      if (AWR.staticDay() && data.state === 'pending') return null; // the closed test is done: «test pending» would be wrong in the saved example
      sec.appendChild(h('p', { class: 'small muted', text: t(data.state === 'pending' ? 'nowcast.label.pending' : 'summary.nowcast.unavailable') }));
      return sec;
    }
    const success = data.success || {};
    const readings = ['wind', 'fog'].filter((hz) => success[hz]).map((hz) => {
      const s = success[hz];
      return h('li', { text: `${t('risk.' + hz)}: ${t('nowverif.success.' + s.reading)} · ${t('nowverif.col.bss_p')}: ${num(s.bss_vs_P, 3)} · ${t('summary.nowcast.vs_p')}: ${verdict(s.against_P)} · ${t('summary.nowcast.vs_rival')}: ${verdict(s.against_rival)}` });
    });
    const rows = (data.principal || []).map((r) => h('tr', {},
      h('th', { scope: 'row', text: `${r.contrast_id} · ${t('risk.' + r.hazard)}: ${t('nowverif.series.N')} − ${t('nowverif.series.' + r.comparator)}` }),
      h('td', { text: num(r.estimate, 5) }), h('td', { text: interval(r.ci_lo, r.ci_hi, 5) }), h('td', { text: num(r.p_adj, 4) }), h('td', { text: verdict(r.verdict) })));
    const go = (ev) => {
      ev.preventDefault();
      AWR.setState({ screen: 'verification' }, true);
      setTimeout(() => { const el = document.getElementById('v-nowcast'); if (el) el.scrollIntoView(); }, 250);
    };
    sec.append(
      h('p', { class: 'small', text: t('nowcast.label.test') }),
      h('p', { class: 'small muted', text: t('nowcast.label.research') }),
      h('ul', { class: 'labels' }, readings),
      h('div', { class: 'nv-scroll' }, h('table', { class: 'grid vtable nv-principal' },
        h('thead', {}, h('tr', {}, ['nowverif.col.contrast', 'nowverif.col.diff', 'perf.interval', 'nowverif.col.p_adj', 'nowverif.col.verdict'].map((k) => h('th', { scope: 'col', text: t(k) })))),
        h('tbody', {}, rows))),
      h('p', { class: 'small' }, h('a', { href: '#v-nowcast', onclick: go, text: t('summary.nowcast.open') })));
    return sec;
  };

  function fillNowcast(sum, my) {
    AWR.tryLoad('static/nowverif').then(() => {
      if (my !== gen) return;
      const old = sum.querySelector('.sum-nowcast');
      if (old) old.remove();
      const el = AWR.nowSummarySection();
      if (el) sum.querySelector('.sum-more-in').appendChild(el);
    });
  }

  /**
   * While the Summary is mounted: ``latest.js`` again every minute (the reloader of the nowcast screen), then the marks, the label and the open card
   * are redrawn, so an emission that arrives, or one that passes 90 min, changes the map without any interaction.  ``env`` as the reloader's, less ``paint``.
   */
  const CLOCK_MS = 30000;
  function watchNowcast(env, my) {
    const paint = () => {
      if (my !== gen) return;
      refreshMarkers(false);
    };
    let pending = null; // one download at a time: a poll that finds one in flight waits for it
    const insert = (url) => {
      if (!pending) pending = env.insert(url).finally(() => { pending = null; });
      return pending;
    };
    const loader = AWR.nowcast.reloader({
      ...env, insert, paint, reloadPage: () => {}, // a stale emission is shown as such; the map never reloads the page
      t0: () => { const p = AWR.data['nowcast/latest']; return p ? Date.parse(p.t0) : null; },
    });
    const clock = env.setInterval(paint, CLOCK_MS); // the 90 min expiry follows the clock, not the download
    loader.start();
    return { refresh: loader.refresh, stop() { env.clearInterval(clock); loader.stop(); } };
  }
  AWR.mapNowcastWatch = watchNowcast;

  AWR.registerScreen('summary', {
    render(view) {
      gen += 1;
      const sum = h('div', { class: 'summary' }, h('div', { class: 'sum-title' }), h('div', { class: 'sum-right' }), h('div', { class: 'sum-left' }), h('div', { class: 'sum-route', id: 'route-slot' }), h('div', { class: 'sum-below' }, h('details', { class: 'sum-more' }, h('summary', { text: t('board.details') }), h('div', { class: 'sum-more-in' }, h('div', { class: 'below-main' })))));
      view.appendChild(sum);
      fillLeft(sum, true);
      buildMap(sum.querySelector('.sum-right'));
      loadUpper(gen);
      const my = gen;
      fillNowcast(sum, my);
      // (a public copy holds no 0-6 h emission, so nothing is polled)
      if (mapWatch) mapWatch.stop(); // no emission yet: the map stays the daily model until one arrives
      if (!AWR.publicCopy()) mapWatch = watchNowcast({ setInterval: (fn, ms) => root.setInterval(fn, ms), clearInterval: (id) => root.clearInterval(id), insert: (url) => AWR.nowcast.insert(url), now: () => AWR.now() }, my);
      AWR.load('static/models').then(() => { if (my === gen) { const ml = sum.querySelector('.modelline'); if (ml) ml.replaceWith(modelLine()); } }).catch(() => {});
    },
    update(view, changed) {
      const sum = view.querySelector('.summary');
      if (!sum) return;
      if (changed.length && changed.every((k) => k === 'h') && board && dayOfSlider() === renderedDay) { // the slider inside the same day: the line of the board moves, nothing else is redrawn
        board.hour();
        refreshMarkers();
        cruiseSetHour(AWR.state.h);
        return;
      }
      if (changed.some((k) => ['h', 'model', 'cand'].includes(k)) || changed.length === 0) {
        fillLeft(sum);
        refreshMarkers();
        cruiseSetHour(AWR.state.h); // the layers follow the slider
      }
    },
    destroy() {
      gen += 1;
      if (mapWatch) mapWatch.stop();
      mapWatch = null;
      lastP = {};
      if (mapState) {
        dropBackground();
        for (const m of [mapState.map, mapState.inset]) if (m) { try { m.remove(); } catch (e) { /* gone */ } }
      }
      mapState = null;
    },
  });
})(typeof window !== 'undefined' ? window : globalThis);
