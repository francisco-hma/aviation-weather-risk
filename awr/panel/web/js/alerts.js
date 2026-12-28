/* The airport board of the Summary: which airports have a warning, when, and the 72 h curve of each; also the wording of the airport headline.
 * Pure half first (``node --test tests/js/alerts.test.js``), then the browser half.  Nothing is computed that the surface file does not hold:
 * the classes are those of the presentation thresholds (``AWR.thresholds``), a lead without a product is a gap, never a zero. */
(function (root) {
  'use strict';
  const AWR = root.AWR;
  if (!AWR) return;
  const A = (AWR.alerts = AWR.alerts || {});
  const SURE = 0.9; // «almost certain» of the headline wording
  A.MAX_ROWS = 6;

  // =================================================================== pure
  const hh = (n) => String(((n % 24) + 24) % 24).padStart(2, '0');
  const fin = (v) => typeof v === 'number' && Number.isFinite(v);
  /** Clock time (UTC) of a lead: ``{day: 'vie 18', hour: '09', ms}``; ``init`` is the ISO time of the pass. */
  A.clock = (init, lead, lang) => {
    const ms = Date.parse(init) + lead * 3600000, d = new Date(ms);
    const wd = new Intl.DateTimeFormat(lang === 'es' ? 'es-ES' : 'en-GB', { weekday: 'short', timeZone: 'UTC' }).format(d).replace('.', '');
    return { ms, day: `${wd} ${d.getUTCDate()}`, hour: hh(d.getUTCHours()), dayN: Math.floor(ms / 86400000) };
  };
  /** «sáb 19, 09 h», «sáb 19, 09-18 h» or «sáb 19 09 h - dom 20 00 h»; ``t`` is ``AWR.t``. */
  A.whenText = (a, b, init, lang, t) => {
    const x = A.clock(init, a, lang), y = A.clock(init, b, lang);
    if (a === b) return t('board.when.one', { d: x.day, a: x.hour });
    if (x.dayN === y.dayN) return t('board.when.same', { d: x.day, a: x.hour, b: y.hour });
    return t('board.when.span', { d: x.day, a: x.hour, to: y.day, b: y.hour });
  };
  /** The series of a block as ``[{lead, p}]``; ``p`` is ``null`` where the file has no value. */
  A.series = (block, arm, leads) => {
    const v = block && block.p && block.p[arm];
    if (!Array.isArray(v)) return null;
    return leads.map((lead, i) => ({ lead, p: fin(v[i]) ? v[i] : null }));
  };
  A.peak = (series) => {
    let best = null;
    series.forEach((s, i) => { if (s.p !== null && (best === null || s.p > best.p)) best = { i, lead: s.lead, p: s.p }; });
    return best;
  };
  /** The run of consecutive leads at ``th.greenBelow`` or above around index ``i``: ``{a, b, ai, bi}`` (leads and indices), ``null`` if that lead is below. */
  A.run = (series, i, th) => {
    const ok = (k) => series[k] && series[k].p !== null && series[k].p >= th.greenBelow;
    if (!ok(i)) return null;
    let a = i, b = i;
    while (ok(a - 1)) a -= 1;
    while (ok(b + 1)) b += 1;
    return { a: series[a].lead, b: series[b].lead, ai: a, bi: b };
  };
  /** What the wind event of an airport limits, the one rule of every label: Barcelona's day rule has a crosswind and a tailwind limit (``wind``), Palma and Ibiza are tailwind events, the rest follow the quantity of the day peak (crosswind when the file has none). */
  A.quantityOf = (block, dayPeak) => {
    const id = block && block.event_id;
    if (id === 'aip_lebl_dia') return 'wind';
    if (id === 'aip_lepa_cola' || id === 'aip_leib_cola') return 'tailwind';
    return dayPeak && ['crosswind', 'tailwind', 'wind'].includes(dayPeak.quantity) ? dayPeak.quantity : 'crosswind';
  };
  /** Wording class of a probability: ``sure``, ``likely``, ``possible`` or ``unlikely`` (the two inner cuts are the presentation thresholds). */
  A.band = (p, th) => (p >= SURE ? 'sure' : p >= th.redFrom ? 'likely' : p >= th.greenBelow ? 'possible' : 'unlikely');
  /** The leads a label goes on: the highest peak always, then the ones from 20 % that are at least 5 leads from a chosen one; at most three. */
  A.labels = (series) => {
    const done = [];
    const order = series.map((s, i) => i).filter((i) => series[i].p !== null).sort((x, y) => series[y].p - series[x].p);
    for (const i of order) {
      const p = series[i].p;
      if (done.length === 3 || (done.length && p < 0.2) || p < 0.01 || done.some((j) => Math.abs(i - j) < 5)) continue;
      done.push(i);
    }
    return done;
  };
  /** Night bands (17-07 UTC) of the axis as lead intervals clipped to ``[w0, w1]``. */
  A.nights = (passHour, w0, w1) => {
    const out = [];
    for (let n = -1; n <= 4; n += 1) {
      const a = Math.max(n * 24 + 17 - passHour, w0), b = Math.min(n * 24 + 31 - passHour, w1);
      if (b > a) out.push([a, b]);
    }
    return out;
  };
  /** Segments of a series (a gap breaks it): ``[{pts: [[x, y]], d, area}]``, a smooth curve through the points. */
  A.segments = (series, X, Y, base) => {
    const segs = [];
    let cur = null;
    for (const s of series) {
      if (s.p === null) { cur = null; continue; }
      if (!cur) { cur = []; segs.push(cur); }
      cur.push([X(s.lead), Y(s.p)]);
    }
    return segs.map((pts) => {
      let d = `M${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)}`;
      for (let i = 1; i < pts.length; i += 1) {
        const [x0, y0] = pts[i - 1], [x1, y1] = pts[i], m = (x0 + x1) / 2;
        d += ` C${m.toFixed(1)} ${y0.toFixed(1)} ${m.toFixed(1)} ${y1.toFixed(1)} ${x1.toFixed(1)} ${y1.toFixed(1)}`;
      }
      const last = pts[pts.length - 1];
      return { pts, d, area: pts.length > 1 ? `${d} L${last[0].toFixed(1)} ${base} L${pts[0][0].toFixed(1)} ${base} Z` : null };
    });
  };
  /** The airport of the file: its wind series and peak, the window around the peak, the expected peak wind of that day and the fog of the next night. */
  A.rowOf = (icao, day, o) => {
    const a = day.airports[icao];
    if (!a || a.status !== 'ok') return null;
    const th = o.th, wb = a.wind, arm = wb ? o.arm(wb) : null;
    const series = wb ? A.series(wb, arm, day.leads) : null;
    const peak = series ? A.peak(series) : null;
    const win = peak ? A.run(series, peak.i, th) : null;
    const dp = wb && wb.members && Array.isArray(wb.members.day_peak) && peak ? wb.members.day_peak.find((r) => r.day === Math.min(2, Math.floor(peak.lead / 24))) : null;
    const fb = a.fog, farm = fb ? o.arm(fb) : null, fp = fb && fb.p && fin(fb.p[farm]) ? fb.p[farm] : null;
    const usual = peak && wb.p.C && fin(wb.p.C[peak.i]) ? wb.p.C[peak.i] : null;
    const fog = fp === null ? null : { p: fp, cls: AWR.semClass(fp, th), start: fb.night_start, end: fb.night_end, usual: fin(fb.p.C) ? fb.p.C : null };
    const windRed = !!peak && peak.p >= th.redFrom, fogRed = !!fog && fog.p >= th.redFrom;
    const top = Math.max(peak ? peak.p : 0, fogRed ? fog.p : 0);
    return { icao, arm, series, peak, win, dayPeak: dp && dp.n > 0 && fin(dp.med) ? dp : null, usual, fog, windRed, fogRed, alert: windRed || fogRed, top };
  };
  /** Everything the board needs: ``alerts`` and ``rest`` sorted by probability, ``near`` (the three highest when nobody has a warning). */
  A.collect = (day, o) => {
    const rows = o.icaos.map((i) => A.rowOf(i, day, o)).filter(Boolean);
    const by = (x, y) => y.top - x.top || (x.icao < y.icao ? -1 : 1);
    // an airport with neither a wind series nor a fog value cannot be assessed: it is named apart, never counted as low
    const ok = rows.filter((r) => r.peak || r.fog), nodata = o.icaos.filter((i) => !ok.some((r) => r.icao === i));
    const alerts = ok.filter((r) => r.alert).sort(by), rest = ok.filter((r) => !r.alert).sort(by);
    return { alerts, rest, nodata, near: alerts.length ? [] : rest.filter((r) => r.peak).slice(0, 3) };
  };
  /** The lead nearest to the horizontal fraction ``f`` (0..1) of the axis. */
  A.nearest = (series, f, w0, w1) => {
    const lead = w0 + f * (w1 - w0);
    let best = 0;
    series.forEach((s, i) => { if (Math.abs(s.lead - lead) < Math.abs(series[best].lead - lead)) best = i; });
    return best;
  };

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = A;
    return; // node: the pure half only
  }

  // =================================================================== browser: the board
  const h = AWR.h, t = (k, p) => AWR.t(k, p);
  const SVGNS = 'http://www.w3.org/2000/svg';
  const sv = (tag, attrs, ...kids) => {
    const el = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null) el.setAttribute(k, String(v));
    for (const k of kids.flat()) if (k) el.appendChild(k);
    return el;
  };
  const pctTxt = (p) => `${AWR.pct(p)} %`;
  /** The name of the wind risk of an airport, capitalised, from the same rule as the headline: «Crosswind», «Tailwind» or «Wind». */
  AWR.windName = (icao) => t('risk.wind.' + A.quantityOf(AWR.block(icao, 'wind'), null));
  /** The name of a risk at an airport (the wind one follows its event). */
  AWR.riskName = (icao, risk) => (risk === 'wind' ? AWR.windName(icao) : t('risk.' + risk));
  const nameOf = (icao) => (AWR.publicCopy() ? AWR.cityOf(icao) : icao);
  const PLOT_H = 36, TOP = 13;
  let uid = 0;

  /** The lead of the first hour of the night of a fog block, for opening the airport there. */
  const nightLead = (fog, init) => Math.max(0, Math.min(AWR.MAX_H, Math.round((Date.parse(fog.start) - Date.parse(init)) / 3600000) || 0));
  const fogDay = (fog, init) => A.clock(init, Math.max(0, (Date.parse(fog.start) - Date.parse(init)) / 3600000), AWR.state.lang).day;

  function open(row, risk) {
    const d = AWR.day();
    if (risk === 'fog') AWR.setState({ screen: 'airport', ap: row.icao, risk: 'fog', h: nightLead(row.fog, d.init_time) }, true);
    else AWR.setState({ screen: 'airport', ap: row.icao, risk: 'wind', h: row.peak ? row.peak.lead : AWR.state.h }, true);
  }

  /** The axis (days and hours), drawn at the pixel width of the plots so that the text keeps its size on a phone. */
  function axisSvg(W, d, w0, w1) {
    const lang = AWR.state.lang;
    const X = (l) => ((l - w0) / (w1 - w0)) * W, stride = Math.max(1, Math.ceil(26 / (W / ((w1 - w0) / 3))));
    const s = sv('svg', { width: W, height: 32, viewBox: `0 0 ${W} 32`, 'aria-hidden': 'true', class: 'board-axis-svg' });
    let prev = null;
    d.leads.forEach((l, i) => {
      const c = A.clock(d.init_time, l, lang);
      if (prev === null || c.dayN !== prev) { s.appendChild(sv('text', { class: 'ax-day', x: Math.min(W - 40, X(l) + (i ? 5 : 0)), y: 12 }, document.createTextNode(c.day))); }
      prev = c.dayN;
      if (i % stride === 0 && (l - w0) % 3 === 0) s.appendChild(sv('text', { class: 'ax-h', x: X(l), y: 28, 'text-anchor': i === 0 ? 'start' : 'middle' }, document.createTextNode(c.hour)));
    });
    return s;
  }

  /** The curve of one airport: night bands, 40 % line, gradient by class, peak labels, gaps hatched. */
  function curveSvg(row, W, d, w0, w1) {
    const H = PLOT_H + TOP, X = (l) => ((l - w0) / (w1 - w0)) * W, Y = (p) => H - p * (H - TOP), th = AWR.thresholds();
    const id = 'bg' + (uid += 1), pass = new Date(Date.parse(d.init_time)).getUTCHours();
    const s = sv('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: 'board-curve', 'aria-hidden': 'true' });
    const lo = 1 - th.greenBelow, hi = 1 - th.redFrom;
    s.appendChild(sv('defs', {}, sv('linearGradient', { id, gradientUnits: 'userSpaceOnUse', x1: 0, x2: 0, y1: Y(1), y2: Y(0) },
      sv('stop', { offset: 0, class: 'g-top' }), sv('stop', { offset: hi, class: 'g-red' }), sv('stop', { offset: hi, class: 'g-amber' }),
      sv('stop', { offset: lo, class: 'g-amber2' }), sv('stop', { offset: lo, class: 'g-low' }), sv('stop', { offset: 1, class: 'g-low' }))));
    for (const [a, b] of A.nights(pass, w0, w1)) s.appendChild(sv('rect', { class: 'night', x: X(a), y: 0, width: X(b) - X(a), height: H }));
    for (const l of [24, 48, 72].map((n) => n - pass)) if (l > w0 && l < w1) s.appendChild(sv('line', { class: 'daysep', x1: X(l), x2: X(l), y1: 0, y2: H }));
    const series = row.series || []; // fog without a wind block: no curve, the rest of the row is drawn as usual
    series.forEach((p, i) => {
      if (p.p === null) { const x0 = i ? (X(series[i - 1].lead) + X(p.lead)) / 2 : X(p.lead), x1 = i < series.length - 1 ? (X(p.lead) + X(series[i + 1].lead)) / 2 : X(p.lead); s.appendChild(sv('rect', { class: 'gap', x: x0, y: 0, width: Math.max(2, x1 - x0), height: H })); }
    });
    s.appendChild(sv('line', { class: 'thr', x1: 0, x2: W, y1: Y(th.redFrom), y2: Y(th.redFrom) }));
    for (const seg of A.segments(series, X, Y, H)) {
      if (seg.area) s.appendChild(sv('path', { class: 'area', d: seg.area, fill: `url(#${id})` }));
      s.appendChild(seg.pts.length > 1 ? sv('path', { class: 'edge', d: seg.d }) : sv('circle', { class: 'dot1', cx: seg.pts[0][0], cy: seg.pts[0][1], r: 3 }));
    }
    for (const i of A.labels(series)) {
      const x = Math.min(W - 18, Math.max(18, X(series[i].lead)));
      s.appendChild(sv('text', { class: 'pk', x, y: Math.max(11, Y(series[i].p) - 5), 'text-anchor': 'middle' }, document.createTextNode(pctTxt(series[i].p))));
    }
    return s;
  }

  function rowEl(row, d) {
    const init = d.init_time, lang = AWR.state.lang, pk = row.peak;
    const win = row.win ? A.whenText(row.win.a, row.win.b, init, lang, t)
      : pk ? t('board.peak', { p: AWR.pct(pk.p), when: A.whenText(pk.lead, pk.lead, init, lang, t) }) : '';
    const dp = row.dayPeak;
    const wind = dp ? t('board.wind', { kt: AWR.num(dp.med, 0), q: t('board.q.' + dp.quantity), limit: dp.limit_kt === null ? '–' : AWR.num(dp.limit_kt, 0) }) : '';
    const fogLine = row.fogRed ? t('board.fog.line', { d: fogDay(row.fog, init) }) : '';
    const aria = [nameOf(row.icao), win, pk ? t('board.aria.peak', { p: AWR.pct(pk.p) }) : '', wind, fogLine ? `${fogLine}, ${AWR.pct(row.fog.p)} %` : ''].filter(Boolean).join('. ');
    const go = row.windRed || !row.fogRed ? () => open(row, 'wind') : () => open(row, 'fog');
    const nm = AWR.publicCopy() ? [h('b', { class: 'al-city', text: AWR.cityOf(row.icao) }), h('span', { class: 'al-code', text: row.icao })] : [h('b', { class: 'al-city', text: row.icao }), h('span', { class: 'al-code', text: AWR.airportMeta(row.icao).name || '' })];
    const fogChip = row.fog && row.fog.cls === 'amber' ? h('span', { class: 'fog-chip sem-amber', title: t('board.fog.line', { d: fogDay(row.fog, init) }) }, h('i', { 'aria-hidden': 'true', text: '≋' }), t('board.fog.chip', { p: AWR.pct(row.fog.p) })) : null;
    const head = h('button', { type: 'button', class: 'al-open', 'aria-label': aria, onclick: go },
      h('span', { class: 'al-name' }, ...nm), h('span', { class: 'al-when', text: win }), fogChip, h('span', { class: 'al-wind', title: dp ? t('board.wind.tip', { q: t('board.q.' + dp.quantity) }) : null, text: wind }), h('span', { class: 'al-go', 'aria-hidden': 'true', text: '›' }));
    const plot = h('div', { class: 'al-plot' });
    const li = h('li', { class: 'al-row' + (row.windRed ? ' red' : '') + (row.fogRed && !row.windRed ? ' fogonly' : ''), 'data-icao': row.icao }, head, plot,
      row.fogRed ? h('button', { type: 'button', class: 'al-fog sem-red', onclick: () => open(row, 'fog') }, h('i', { 'aria-hidden': 'true', text: '≋' }), h('b', { text: fogLine }), h('span', { text: pctTxt(row.fog.p) })) : null);
    li._row = row; li._plot = plot;
    return li;
  }

  /** Hover and touch on a curve: the hour and the probability of the nearest lead, with a hairline. */
  function wirePlot(li, d, w0, w1) {
    const plot = li._plot, row = li._row, cross = h('i', { class: 'al-cross', hidden: true }), tip = h('span', { class: 'al-tip', hidden: true });
    plot.addEventListener('click', (ev) => { if (ev.pointerType === 'mouse' || ev.pointerType === undefined) li.querySelector('.al-open').click(); });
    if (!row.series) return; // no wind block: nothing to read under the pointer
    plot.append(cross, tip);
    const show = (ev) => {
      const r = plot.getBoundingClientRect(), f = Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width)), i = A.nearest(row.series, f, w0, w1), s = row.series[i];
      const x = ((s.lead - w0) / (w1 - w0)) * 100, c = A.clock(d.init_time, s.lead, AWR.state.lang);
      cross.hidden = false; tip.hidden = false; cross.style.left = x + '%'; tip.style.left = Math.min(86, Math.max(14, x)) + '%';
      tip.textContent = s.p === null ? t('board.hover.none', { when: `${c.day} ${c.hour} h` }) : t('board.hover', { when: `${c.day} ${c.hour} h`, p: pctTxt(s.p) });
    };
    const hide = () => { cross.hidden = true; tip.hidden = true; };
    plot.addEventListener('pointermove', show); plot.addEventListener('pointerdown', show); plot.addEventListener('pointerleave', hide);
  }

  /** The names of the airports without a warning, with the number where it is not low (a wind peak or fog from 10 %). */
  function lowLine(rest, th) {
    if (!rest.length) return null;
    const items = rest.map((r) => {
      const bits = [];
      if (r.peak && r.peak.p >= th.greenBelow) bits.push(pctTxt(r.peak.p));
      if (r.fog && r.fog.p >= th.greenBelow) bits.push(t('board.fog.chip', { p: AWR.pct(r.fog.p) }));
      return h('button', { type: 'button', class: 'low-ap', onclick: () => AWR.setState({ screen: 'airport', ap: r.icao, risk: 'wind', h: r.peak ? r.peak.lead : AWR.state.h }, true) }, nameOf(r.icao), bits.length ? h('span', { class: 'low-n', text: ' ' + bits.join(' · ') }) : null);
    });
    const kids = [];
    items.forEach((el, i) => { if (i) kids.push(', '); kids.push(el); });
    return h('p', { class: 'board-low' }, h('i', { class: 'low-dot', 'aria-hidden': 'true' }), h('span', {}, h('b', { text: t('board.low') + ' ' }), ...kids));
  }

  /** «No data: Madrid, Málaga»: the airports the file has nothing to assess for. */
  function noDataLine(icaos) {
    if (!icaos.length) return null;
    return h('p', { class: 'board-low board-nodata' }, h('i', { class: 'low-dot nodata-dot', 'aria-hidden': 'true' }), h('span', {}, h('b', { text: t('board.nodata') + ' ' }), icaos.map(nameOf).join(', ')));
  }

  // =================================================================== browser: the top of the airport screen
  /** One figure: the number big, its words under it. */
  const fig = (value, unit, text, title) => h('div', { class: 'fig', title: title || null }, h('div', { class: 'fig-v' }, value, unit ? h('span', { class: 'fig-u', text: ' ' + unit }) : null), h('div', { class: 'fig-t', text }));

  /** Bars every 3 h in the class colours, the hour of the slider marked, the usual frequency as a thin line; a click moves the slider. */
  function hourly(row, cv, d, th) {
    const plot = h('div', { class: 'hy-plot' });
    const n = d.leads.length, pk = row.peak, ymax = Math.max(0.4, pk ? pk.p : 0), usual = cv.block.p.C;
    const draw = () => {
      const W = Math.max(240, plot.clientWidth || 520), BH = 104, TOPH = 16, H = BH + TOPH, slot = W / n, bw = Math.max(4, slot * 0.72);
      const Y = (p) => TOPH + BH * (1 - p / ymax), cur = AWR.leadIndex(d.leads, AWR.state.h);
      const s = sv('svg', { width: W, height: H + 34, viewBox: `0 0 ${W} ${H + 34}`, class: 'hy-svg', role: 'img', 'aria-label': t('airport.hourly') + (pk ? ', ' + t('board.aria.peak', { p: AWR.pct(pk.p) }) : '') });
      s.appendChild(sv('line', { class: 'thr', x1: 0, x2: W, y1: Y(th.redFrom), y2: Y(th.redFrom) }));
      let prev = null;
      row.series.forEach((p, i) => {
        const x = i * slot + (slot - bw) / 2, c = A.clock(d.init_time, p.lead, AWR.state.lang), when = `${c.day}, ${c.hour} h`;
        const cls = p.p === null ? 'none' : AWR.semClass(p.p, th), ht = p.p === null ? 3 : Math.max(2, (p.p / ymax) * BH);
        const r = sv('rect', { class: `hb hb-${cls === 'green' ? 'low' : cls}` + (i === cur ? ' cur' : ''), x, y: H - ht, width: bw, height: ht, rx: 2, tabindex: null },
          sv('title', {}, document.createTextNode(p.p === null ? t('airport.hourly.none', { when }) : t('airport.hourly.bar', { when, p: AWR.pct(p.p) }))));
        r.addEventListener('click', () => AWR.setState({ h: p.lead }));
        s.appendChild(sv('rect', { class: 'hb-hit', x: i * slot, y: 0, width: slot, height: H, onclick: null }));
        s.lastChild.addEventListener('click', () => AWR.setState({ h: p.lead }));
        s.appendChild(r);
        const stride = Math.max(1, Math.ceil(26 / slot));
        if (i % stride === 0) s.appendChild(sv('text', { class: 'ax-h' + (i === cur ? ' cur' : ''), x: i * slot + slot / 2, y: H + 14, 'text-anchor': 'middle' }, document.createTextNode(c.hour)));
        if (prev === null || c.dayN !== prev) s.appendChild(sv('text', { class: 'ax-day', x: i * slot + (i ? 2 : 0), y: H + 30 }, document.createTextNode(c.day)));
        prev = c.dayN;
      });
      if (Array.isArray(usual)) {
        const pts = usual.map((p, i) => (fin(p) ? `${(i * slot + slot / 2).toFixed(1)} ${Y(p).toFixed(1)}` : null));
        let dd = '', pen = false;
        for (const q of pts) { if (q === null) { pen = false; continue; } dd += (pen ? 'L' : 'M') + q; pen = true; }
        s.appendChild(sv('path', { class: 'usual', d: dd }));
      }
      if (pk) s.appendChild(sv('text', { class: 'pk', x: Math.min(W - 18, Math.max(18, pk.i * slot + slot / 2)), y: Math.max(11, Y(pk.p) - 5), 'text-anchor': 'middle' }, document.createTextNode(pctTxt(pk.p))));
      plot.replaceChildren(s);
    };
    let last = 0;
    const settle = () => { if (plot.clientWidth && plot.clientWidth !== last) { last = plot.clientWidth; draw(); } };
    if (root.ResizeObserver) new root.ResizeObserver(() => root.requestAnimationFrame(settle)).observe(plot);
    root.setTimeout(settle, 0);
    draw();
    return h('section', { class: 'hourly', 'aria-labelledby': 'hy-h' }, h('div', { class: 'hy-head' }, h('h3', { id: 'hy-h', text: t('airport.hourly') }), h('span', { class: 'muted', text: t('airport.hourly.sub') })), plot,
      h('p', { class: 'hy-key small muted' }, h('i', { class: 'k-usual', 'aria-hidden': 'true' }), t('airport.hourly.usual'), h('i', { class: 'k-thr', 'aria-hidden': 'true' }), t('board.key.thr', { p: AWR.pct(th.redFrom) })));
  }

  /**
   * What the airport screen says first: the headline (airport, window, one sentence from the probability of the peak), three figures and, for wind, the hour by hour.
   * It all describes the peak of the 72 h; ``fogBar`` draws the bar of the night for the fog view (the same structure, a night instead of hours).
   */
  A.top = (cv, fogBar) => {
    const d = AWR.day(), th = AWR.thresholds(), icao = AWR.state.ap, lang = AWR.state.lang, init = d.init_time, wind = cv.risk === 'wind';
    const row = A.rowOf(icao, d, { th, arm: (b) => (b === cv.block ? cv.arm : AWR.shownArm(b)) });
    const name = AWR.airportMeta(icao).name || icao, usualP = (p) => AWR.pct(p);
    const pk = wind ? row && row.peak : row && row.fog, p = wind ? pk && pk.p : pk && pk.p;
    if (!row || p === null || p === undefined) return h('div', { class: 'aptop' }, h('section', { class: 'headcard' }, h('p', { class: 'hc-top', text: name }), h('h2', { class: 'hc-title', text: t('app.no_data') })));
    const cls = AWR.semClass(p, th), band = A.band(p, th), q = A.quantityOf(cv.block, row.dayPeak); // Barcelona's day rule has a crosswind and a tailwind limit, Palma and Ibiza a tailwind one
    const nightD = wind ? '' : fogDay(row.fog, init), c0 = wind ? null : A.clock(init, Math.max(0, (Date.parse(row.fog.start) - Date.parse(init)) / 3600000), lang);
    const win = wind ? (row.win ? A.whenText(row.win.a, row.win.b, init, lang, t) : A.whenText(pk.lead, pk.lead, init, lang, t)) : t('board.fog.line', { d: nightD });
    const title = wind ? t('airport.head.' + band, { q: t('airport.head.q.' + q) }) : t('airport.head.fog.' + band, { d: nightD });
    const dp = row.dayPeak, usual = wind ? row.usual : row.fog.usual;
    const figs = wind ? [
      fig(AWR.pct(p), '%', t('airport.fig.p', { when: A.whenText(pk.lead, pk.lead, init, lang, t) })),
      fig(dp ? AWR.num(dp.med, 0) : '–', dp ? 'kt' : '', dp ? t('airport.fig.kt', { q: t('board.q.' + dp.quantity), limit: dp.limit_kt === null ? '–' : AWR.num(dp.limit_kt, 0) }) : t('app.no_data'), t('airport.fig.kt.tip')),
      fig(usual === null || usual === undefined ? '–' : usualP(usual), usual === null || usual === undefined ? '' : '%', t('airport.fig.usual'))]
      : [fig(AWR.pct(p), '%', t('airport.fig.p.fog', { d: nightD })),
        fig(usual === null || usual === undefined ? '–' : usualP(usual), usual === null || usual === undefined ? '' : '%', t('airport.fig.usual')),
        fig(`${c0.hour}–${A.clock(init, (Date.parse(row.fog.end) - Date.parse(init)) / 3600000, lang).hour}`, '', t('airport.fig.night'))];
    return h('div', { class: 'aptop' },
      h('section', { class: `headcard sem-${cls}`, 'aria-labelledby': 'hc-h' }, h('p', { class: 'hc-top', text: `${name} · ${win}` }), h('h2', { class: 'hc-title', id: 'hc-h', text: title }), h('p', { class: 'hc-scope small muted', text: t('airport.scope') })),
      h('div', { class: 'figs' }, figs),
      wind ? hourly(row, cv, d, th) : h('section', { class: 'hourly' }, h('h3', { text: t('airport.night') }), fogBar()));
  };

  /**
   * The card «N airports with a warning».  ``table``: the element of the 12-airport grid, collapsed until the button is pressed.
   * Returns ``{el, hour}``; ``hour()`` moves the line of the slider.
   */
  A.card = (table) => {
    const d = AWR.day(), th = AWR.thresholds();
    const data = A.collect(d, { icaos: AWR.AIRPORTS, th, arm: AWR.shownArm });
    const w0 = d.leads[0], w1 = d.leads[d.leads.length - 1];
    const none = !data.alerts.length, nothing = none && !data.rest.length, shown = none ? data.near : data.alerts;
    const n = data.alerts.length;
    const body = h('div', { class: 'board-body' });
    const axis = h('div', { class: 'board-axis' });
    const list = h('ol', { class: 'board-rows' });
    const now = h('i', { class: 'board-now', 'aria-hidden': 'true' });
    const rows = shown.map((r) => rowEl(r, d));
    let showAll = false;
    const paintRows = () => { rows.forEach((li, i) => { li.hidden = !showAll && i >= A.MAX_ROWS; }); };
    list.append(...rows);
    paintRows();
    body.append(axis, list, now);
    const more = n > A.MAX_ROWS ? h('button', { type: 'button', class: 'board-btn', 'aria-expanded': 'false', text: t('board.more', { n: n - A.MAX_ROWS }),
      onclick: () => { showAll = !showAll; paintRows(); more.setAttribute('aria-expanded', String(showAll)); more.textContent = showAll ? t('board.less') : t('board.more', { n: n - A.MAX_ROWS }); } }) : null;
    const wrap = h('div', { class: 'twelve', id: 'twelve', hidden: true }, table);
    const all = h('button', { type: 'button', class: 'board-btn', 'aria-expanded': 'false', 'aria-controls': 'twelve', text: t('board.twelve'),
      onclick: () => { wrap.hidden = !wrap.hidden; all.setAttribute('aria-expanded', String(!wrap.hidden)); all.textContent = wrap.hidden ? t('board.twelve') : t('board.twelve.hide'); } });
    const keyLine = h('p', { class: 'board-key small muted' }, h('i', { class: 'k-night', 'aria-hidden': 'true' }), t('board.key.night'), h('i', { class: 'k-thr', 'aria-hidden': 'true' }), t('board.key.thr', { p: AWR.pct(th.redFrom) }), h('i', { class: 'k-now', 'aria-hidden': 'true' }), t('board.key.now'));
    const title = nothing ? t('board.title.nodata') : none ? t('board.title.none') : t(n === 1 ? 'board.title.one' : 'board.title.n', { n });
    const el = h('section', { class: 'board', 'aria-labelledby': 'board-h' },
      h('header', { class: 'board-head' }, h('h2', { id: 'board-h', text: title }),
        nothing ? null : h('span', { class: 'muted', text: t(none ? 'board.sub.none' : 'board.sub') })),
      body, lowLine(data.rest.filter((r) => !shown.includes(r)), th), noDataLine(data.nodata),
      h('div', { class: 'board-foot' }, keyLine, more, all), wrap);
    const draw = () => {
      const W = Math.max(240, Math.round((rows[0] ? rows[0]._plot : list).clientWidth || list.clientWidth - 36 || 560));
      axis.replaceChildren(axisSvg(W, d, w0, w1));
      rows.forEach((li) => { const old = li._plot.querySelector('svg'); const s = curveSvg(li._row, W, d, w0, w1); if (old) old.replaceWith(s); else li._plot.prepend(s); });
    };
    rows.forEach((li) => wirePlot(li, d, w0, w1));
    const hour = () => {
      const f = (AWR.state.h - w0) / (w1 - w0);
      now.hidden = !(f >= 0 && f <= 1);
      now.style.setProperty('--f', String(Math.max(0, Math.min(1, f))));
    };
    hour();
    let last = 0;
    const settle = () => { const w = list.clientWidth; if (w && w !== last) { last = w; draw(); } };
    if (root.ResizeObserver) new root.ResizeObserver(() => root.requestAnimationFrame(settle)).observe(list);
    root.setTimeout(settle, 0);
    return { el, hour, draw, title };
  };
})(typeof window !== 'undefined' ? window : globalThis);
