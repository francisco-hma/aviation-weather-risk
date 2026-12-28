/* Phase 8 panel, task T14: the «Next 6 h» screen and the 72 h line (plan 8.1-8.3, 8.5; data: docs/nowcast_panel_data.md).
 *
 * The line joins two things that are never blended: the nowcast at t0+1..t0+6 of the last emission and, after the last of them, the
 * daily model B per hour.  Its slider runs over absolute valid times, from the hour of the browser clock.  ``latest.js`` is inserted
 * again every 60 s (``file://`` forbids fetch); if that does not bring data, the page is reloaded every 5 min (the state is in the #).
 *
 * The pure half (``AWR.nowcast``) needs no DOM and is tested with ``node --test`` (tests/js/nowcast.test.js).
 */
(function (root) {
  'use strict';
  const AWR = (root.AWR = root.AWR || {});

  const MIN = 60000, HOUR = 3600000;
  const LEADS = [1, 2, 3, 4, 5, 6];
  const AMBER_MIN = 45, RED_MIN = 90;
  const RELOAD_MS = MIN, PAGE_MS = 5 * MIN;

  // =================================================================== the line (pure)
  const floorHour = (t) => Math.floor(t / HOUR) * HOUR;
  const freshness = (ageMin) => (ageMin > RED_MIN ? 'red' : ageMin > AMBER_MIN ? 'amber' : 'fresh');
  /** ``20270112T1620`` (UTC), the form of the chosen hour in the #. */
  const stamp = (t) => new Date(t).toISOString().slice(0, 16).replace(/[-:]/g, '');
  const stampMs = (s) => (/^\d{8}T\d{4}$/.test(s || '') ? Date.parse(`${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}T${s.slice(9, 11)}:${s.slice(11)}:00Z`) : NaN);

  /**
   * The line of one airport and hazard as seen at ``now`` (ms): the nowcast points, the daily points that are drawn (after the splice
   * at t0+6 h; all of them when the emission is older than 90 min) and the stops of the slider: every whole hour from that of the
   * clock to the end of the daily run (of the nowcast, if it goes further), with a value or not.
   */
  function line(payload, icao, risk, now) {
    const t0 = Date.parse(payload.t0);
    const age = (now - t0) / MIN;
    const level = freshness(age);
    const dim = level === 'red';
    const splice = t0 + LEADS[LEADS.length - 1] * HOUR;
    const cells = payload.airports[icao][risk];
    const nowcast = LEADS.map((lead, i) => {
      const c = cells[i], t = t0 + lead * HOUR;
      return { t, lead, p: c ? c.p : null, served: c ? c.served : null, x_clim: c ? c.x_clim : null, past: t < now };
    });
    const src = payload.line;
    const all = src ? src.hours.map((iso, i) => { const t = Date.parse(iso); return { t, p: src.series[icao][risk][i], past: t < now }; }) : [];
    const daily = all.filter((x) => dim || x.t > splice);
    const end = Math.max(splice, all.length ? all[all.length - 1].t : splice);
    const stops = [];
    for (let t = floorHour(now); t <= floorHour(end); t += HOUR) stops.push(t);
    return { t0, age, level, dim, splice, end, now, nowcast, daily, stops, run: src ? src.runs[risk] : null };
  }

  /** The stop shown: the one asked for if the slider still has it, else the first (the hour of the clock). */
  const stopAt = (model, at) => (model.stops.includes(at) ? at : model.stops.length ? model.stops[0] : null);

  /** What the position of the hour ``at`` holds: the nowcast point inside that hour, with its own time, and the daily point of the hour. */
  const valuesAt = (model, at) => ({ nowcast: model.nowcast.find((x) => floorHour(x.t) === at) || null, daily: model.daily.find((x) => x.t === at) || null });

  /** Runs of consecutive hours with a value: a null or a missing hour ends a run (nothing is bridged). */
  function segments(points) {
    const out = [];
    let run = null, prev = null;
    for (const x of points) {
      if (x.p === null || x.p === undefined) { run = null; prev = null; continue; }
      if (!run || x.t - prev > HOUR) { run = []; out.push(run); }
      run.push(x);
      prev = x.t;
    }
    return out;
  }

  /** The nice top of a probability axis: the first of a fixed ladder that holds the largest value. */
  const niceTop = (values) => [0.1, 0.2, 0.4, 0.6, 0.8, 1].find((v) => v >= Math.max(0, ...values)) || 1;

  /**
   * What the «next 6 h» picture shows, from the points of ``line()``: the axis top, the peak (largest probability, the earliest of equals),
   * the trend (first against last value: up or down by at least one percentage point, else flat) and, per lead, the climatological
   * frequency behind the value (p / x_clim, only where both are known and positive).  Display only: nothing here is a result.
   */
  function profile(points) {
    const have = points.filter((x) => x.p !== null && x.p !== undefined);
    const peak = have.reduce((best, x) => (best === null || x.p > best.p ? x : best), null);
    let trend = null;
    if (have.length > 1) {
      const d = have[have.length - 1].p - have[0].p;
      trend = d >= 0.01 ? 'up' : d <= -0.01 ? 'down' : 'flat';
    }
    const clim = points.map((x) => (x.p > 0 && x.x_clim > 0 ? x.p / x.x_clim : null));
    const top = niceTop(have.map((x) => x.p));
    return { top, peak, trend, clim: clim.map((v) => (v !== null && v <= top ? v : null)) }; // a mark above the axis is not drawn
  }

  /** The freshness of an emission as a bar: 0 % when new, 100 % at the 90 min expiry, and the minutes left (0 once expired). */
  const gauge = (ageMin) => ({ pct: Math.min(100, Math.max(0, (100 * ageMin) / RED_MIN)), left: Math.max(0, Math.ceil(RED_MIN - ageMin)), level: freshness(ageMin) });

  // =================================================================== the reload of latest.js (pure: the timers and the DOM are given)
  /**
   * ``env``: ``setInterval, clearInterval, insert(url) -> Promise, now(), t0() (ms or null), paint(), reloadPage()``.
   * The page reload is armed while the script fails, or loads with data older than 45 min (a cache that ignores ``?v=``).
   */
  function reloader(env) {
    let tick = null, page = null, alive = false;
    const arm = () => { if (page === null) page = env.setInterval(env.reloadPage, PAGE_MS); };
    const disarm = () => { if (page !== null) env.clearInterval(page); page = null; };
    const refresh = () => env.insert('data/nowcast/latest.js?v=' + env.now()).then(() => {
      if (!alive) return;
      const t0 = env.t0();
      if (t0 === null || env.now() - t0 > AMBER_MIN * MIN) arm(); else disarm();
      env.paint();
    }, () => { if (alive) { arm(); env.paint(); } });
    return {
      refresh,
      start() { alive = true; tick = env.setInterval(refresh, RELOAD_MS); return refresh(); },
      stop() { alive = false; if (tick !== null) env.clearInterval(tick); tick = null; disarm(); },
    };
  }

  /** The credit of an image: the key of its text and its year, or the attribution of the data for a source without one. */
  const credit = (image) => (image.source === 'eumetview' ? { key: 'nowcast.credit.eumetview', params: { year: image.slot_end.slice(0, 4) } } : { text: image.attribution });

  const nowcast = (AWR.nowcast = { freshness, line, stopAt, valuesAt, segments, reloader, stamp, stampMs, credit, profile, gauge, niceTop });

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = nowcast;
    return; // node: the pure half only
  }

  // =================================================================== the screen (browser only)
  const h = AWR.h, t = (k, p) => AWR.t(k, p);
  const SVGNS = 'http://www.w3.org/2000/svg';
  const W = 960, H = 240, M = { l: 46, r: 12, t: 12, b: 34 };
  let ui = null; // {view, body, loader, chart}
  let latest = null; // the last good latest.js

  const svg = (tag, attrs, ...kids) => {
    const el = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null) el.setAttribute(k, String(v));
    for (const k of kids.flat()) if (k) el.appendChild(typeof k === 'string' ? document.createTextNode(k) : k);
    return el;
  };
  const clock = (time) => new Date(time).toISOString().slice(11, 16);
  const when = (time) => AWR.fmtValid(new Date(time).toISOString(), 0, AWR.state.lang);
  const pct = (p) => (p === null || p === undefined ? '–' : AWR.pct(p) + ' %');
  const num = (v, d) => (v === null || v === undefined ? '–' : AWR.num(v, d));

  /** ``latest.js`` once more.  A missing file is not an error of the page: there may be no emission yet. */
  function insert(url) {
    return new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = url;
      s.setAttribute('data-optional', '1');
      s.onload = () => {
        s.remove();
        const obj = AWR.data['nowcast/latest'];
        if (!obj || obj.schema !== AWR.SCHEMA) return reject(new Error(t('app.error.schema', { file: 'nowcast/latest' })));
        latest = obj;
        resolve(obj);
      };
      s.onerror = () => { s.remove(); reject(new Error(t('app.error.load', { file: 'data/nowcast/latest.js' }))); };
      document.head.appendChild(s);
    });
  }

  nowcast.insert = insert; // the one loader of ``latest.js``; the map of the Summary reuses it

  // ------------------------------------------------------------------ header
  /** A thin bar: how much of the 90 min life of the emission has gone (green, amber after 45 min, red after 90). */
  function gaugeBar(model) {
    const g = gauge(model.age);
    const text = g.left > 0 ? t('nowcast.gauge', { left: AWR.num(g.left, 0) }) : t('nowcast.gauge_over');
    return h('div', { class: `nc-gauge gauge-${g.level}`, role: 'img', 'aria-label': text },
      h('div', { class: 'nc-gauge-track' }, h('div', { class: 'nc-gauge-fill', style: `width:${g.pct.toFixed(1)}%` })),
      h('span', { class: 'nc-gauge-text small', text }));
  }

  function header(p, model) {
    const sat = p.satellite === 'msg_l2', stat = !!AWR.staticDay();
    return h('div', { class: 'nc-head' },
      h('p', { class: 'nc-status' },
        h('span', { class: 'nc-chip', text: t('nowcast.emission', { time: when(p.t0) }) }),
        // the saved example has no age and no gauge: one chip says it is a saved example, and the closed test is what counts as evidence
        stat ? h('span', { class: 'nc-chip nc-saved', text: AWR.savedExample() })
          : h('span', { class: `nc-chip nc-age age-${model.level}`, role: 'status', text: t('nowcast.age', { minutes: AWR.num(Math.max(0, Math.floor(model.age)), 0) }) }),
        h('span', { class: 'nc-chip', text: sat ? t('nowcast.sat_ok') : t('nowcast.sat_none') })),
      stat ? null : gaugeBar(model),
      sat ? null : h('p', { class: 'nc-note', text: t('nowcast.label.no_satellite') }),
      h('p', { class: 'nc-note', text: p.evidence === 'test_pending' && !stat ? t('nowcast.label.pending') : t('nowcast.label.test') }),
      h('p', { class: 'muted small', text: t('nowcast.label.research') }));
  }

  function pickers() {
    const st = AWR.state;
    const sel = h('select', { id: 'nc-ap', 'aria-label': t('airport.select') }, AWR.AIRPORTS.map((i) => h('option', { value: i, text: AWR.apOption(i), selected: i === st.ap ? true : null })));
    sel.value = st.ap;
    sel.addEventListener('change', () => AWR.setState({ ap: sel.value }));
    const riskBtn = (r) => h('button', { type: 'button', class: 'seg' + (st.risk === r ? ' on' : ''), 'data-risk': r, 'aria-pressed': st.risk === r ? 'true' : 'false', text: t('risk.' + r), onclick: () => AWR.setState({ risk: r }) });
    return h('div', { class: 'ap-head' }, sel, h('div', { class: 'segs', role: 'group' }, riskBtn('wind'), riskBtn('fog')));
  }

  // ------------------------------------------------------------------ the next 6 hours: one bar per lead
  const LW = 960, LH = 230, LM = { l: 46, r: 12, t: 26, b: 40 };

  function leadSection(model) {
    const pr = profile(model.nowcast);
    const top = pr.top, th = AWR.thresholds();
    const Y = (v) => LM.t + (LH - LM.t - LM.b) * (1 - v / top);
    const slot = (LW - LM.l - LM.r) / LEADS.length, bw = Math.min(88, slot * 0.62);
    const title = t('nowcast.lead_title', { ap: AWR.state.ap, risk: t('risk.' + AWR.state.risk) });
    const s = svg('svg', { class: 'chart nc-lead-chart' + (model.dim ? ' dim' : ''), viewBox: `0 0 ${LW} ${LH}`, role: 'img', 'aria-label': title });
    s.appendChild(svg('title', {}, title));
    for (const v of [0, top / 2, top]) {
      s.appendChild(svg('line', { class: 'grid', x1: LM.l, x2: LW - LM.r, y1: Y(v), y2: Y(v) }));
      s.appendChild(svg('text', { class: 'tick', x: LM.l - 6, y: Y(v) + 4, 'text-anchor': 'end' }, AWR.num(100 * v, 0) + ' %'));
    }
    for (const [v, cls] of [[th.greenBelow, 'amber'], [th.redFrom, 'red']]) if (v < top) s.appendChild(svg('line', { class: `thr thr-${cls}`, x1: LM.l, x2: LW - LM.r, y1: Y(v), y2: Y(v) }));
    model.nowcast.forEach((x, i) => {
      const cx = LM.l + slot * (i + 0.5), g = svg('g', { class: 'nc-lead' + (x.past ? ' past' : ''), 'data-lead': x.lead });
      if (x.p === null || x.p === undefined) {
        g.appendChild(svg('text', { class: 'tick', x: cx, y: Y(0) - 8, 'text-anchor': 'middle' }, '–'));
      } else {
        const y = Y(x.p), hgt = Math.max(2, Y(0) - y);
        g.appendChild(svg('rect', { class: `nc-bar sem-${AWR.sem(x.p)}`, x: cx - bw / 2, y: Y(0) - hgt, width: bw, height: hgt, rx: 4 }, svg('title', {}, `${pct(x.p)} · ${clock(x.t)} UTC`)));
        g.appendChild(svg('text', { class: 'nc-bar-label', x: cx, y: Math.min(Y(0) - hgt, pr.clim[i] === null ? Infinity : Y(pr.clim[i])) - 8, 'text-anchor': 'middle' }, AWR.pct(x.p) + ' %')); // above the bar and above the climatology mark
        if (pr.clim[i] !== null) g.appendChild(svg('line', { class: 'nc-clim', x1: cx - bw / 2 - 6, x2: cx + bw / 2 + 6, y1: Y(pr.clim[i]), y2: Y(pr.clim[i]) }, svg('title', {}, `${t('nowcast.clim_mark')}: ${AWR.pct(pr.clim[i])} %`)));
      }
      g.appendChild(svg('text', { class: 'tick', x: cx, y: LH - 20, 'text-anchor': 'middle' }, clock(x.t)));
      g.appendChild(svg('text', { class: 'tick nc-lead-k', x: cx, y: LH - 6, 'text-anchor': 'middle' }, x.past ? t('nowcast.past') : `+${x.lead} h`));
      s.appendChild(g);
    });
    const peak = pr.peak ? h('span', { class: `nc-chip nc-peak sem-${AWR.sem(pr.peak.p)}`, text: t('nowcast.peak', { p: AWR.pct(pr.peak.p), time: clock(pr.peak.t), lead: pr.peak.lead }) }) : null;
    const trend = pr.trend ? h('span', { class: `nc-chip nc-trend trend-${pr.trend}`, text: t('nowcast.trend.' + pr.trend) }) : null;
    return h('section', { class: 'nc-block nc-leadbox' },
      h('h3', { text: title }),
      h('p', { class: 'nc-status' }, peak, trend),
      h('ul', { class: 'chart-legend' },
        h('li', {}, h('span', { class: 'nc-swatch nc-swatch-bar' }), h('span', { text: t('nowcast.lead_bar') })),
        h('li', {}, h('span', { class: 'nc-swatch nc-swatch-clim' }), h('span', { text: t('nowcast.clim_mark') }))),
      s);
  }

  // ------------------------------------------------------------------ the 72 h line
  function chart(model) {
    const from = Math.min(floorHour(model.t0), floorHour(model.now));
    const to = Math.max(model.end, floorHour(model.now) + HOUR);
    const values = [...model.nowcast, ...model.daily].map((x) => x.p).filter((v) => v !== null && v !== undefined);
    const top = [0.1, 0.2, 0.4, 0.6, 0.8, 1].find((v) => v >= Math.max(0, ...values)) || 1;
    const X = (time) => M.l + ((time - from) / (to - from)) * (W - M.l - M.r);
    const Y = (p) => M.t + (H - M.t - M.b) * (1 - p / top);
    const s = svg('svg', { class: 'chart nc-chart', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': t('nowcast.line_title') });
    s.appendChild(svg('title', {}, t('nowcast.line_title')));
    for (const v of [0, top / 2, top]) {
      s.appendChild(svg('line', { class: 'grid', x1: M.l, x2: W - M.r, y1: Y(v), y2: Y(v) }));
      s.appendChild(svg('text', { class: 'tick', x: M.l - 6, y: Y(v) + 4, 'text-anchor': 'end' }, AWR.num(100 * v, 0) + ' %'));
    }
    const th = AWR.thresholds();
    for (const [v, cls] of [[th.greenBelow, 'amber'], [th.redFrom, 'red']]) if (v < top) s.appendChild(svg('line', { class: `thr thr-${cls}`, x1: M.l, x2: W - M.r, y1: Y(v), y2: Y(v) }));
    const step = (to - from > 48 * HOUR ? 12 : 6) * HOUR;
    for (let time = Math.ceil(from / step) * step; time <= to; time += step) {
      s.appendChild(svg('line', { class: time % (24 * HOUR) === 0 ? 'day' : 'grid', x1: X(time), x2: X(time), y1: M.t, y2: H - M.b }));
      s.appendChild(svg('text', { class: 'tick', x: X(time), y: H - 18, 'text-anchor': 'middle' }, time % (24 * HOUR) === 0 ? when(time).slice(0, -6) : clock(time)));
    }
    if (model.now > from) {
      const width = X(Math.min(model.now, to)) - M.l;
      s.appendChild(svg('rect', { class: 'nc-past', x: M.l, y: M.t, width, height: H - M.t - M.b }));
      if (width > 40) s.appendChild(svg('text', { class: 'tick', x: M.l + 4, y: M.t + 12 }, t('nowcast.past')));
    }
    const draw = (points, cls) => {
      for (const run of segments(points)) {
        if (run.length > 1) s.appendChild(svg('path', { class: cls, d: run.map((x, i) => `${i ? 'L' : 'M'}${X(x.t).toFixed(1)} ${Y(x.p).toFixed(1)}`).join('') }));
        else s.appendChild(svg('circle', { class: cls + ' nc-lone', cx: X(run[0].t), cy: Y(run[0].p), r: 2.5 }));
      }
    };
    draw(model.daily, 'nc-daily');
    const part = svg('g', { class: 'nc-part' + (model.dim ? ' dim' : '') });
    for (const run of segments(model.nowcast)) if (run.length > 1) part.appendChild(svg('path', { class: 'nc-line', d: run.map((x, i) => `${i ? 'L' : 'M'}${X(x.t).toFixed(1)} ${Y(x.p).toFixed(1)}`).join('') }));
    for (const x of model.nowcast) if (x.p !== null) part.appendChild(svg('circle', { class: `nc-dot sem-${AWR.sem(x.p)}${x.past ? ' past' : ''}`, cx: X(x.t), cy: Y(x.p), r: 4 }));
    s.appendChild(part);
    s.appendChild(svg('line', { class: 'nc-splice', x1: X(model.splice), x2: X(model.splice), y1: M.t, y2: H - M.b }));
    const cursor = svg('line', { class: 'cursor', y1: M.t, y2: H - M.b });
    s.appendChild(cursor);
    return { svg: s, place(time) { cursor.setAttribute('visibility', time === null ? 'hidden' : 'visible'); if (time !== null) { cursor.setAttribute('x1', X(time)); cursor.setAttribute('x2', X(time)); } } };
  }

  function readout(model, at) {
    if (at === null) return [h('p', { text: t('slider.no_product') })];
    const row = (label, point) => {
      if (!point) return null;
      const cls = AWR.sem(point.p);
      return h('p', { class: 'nc-value' }, h('span', { class: `tile small ${point.p === null ? 'nodata' : 'sem-' + cls}` }, h('span', { html: AWR.shapeSvg(cls, 12) }), h('b', { text: pct(point.p) })),
        h('span', { text: `${label} · ${clock(point.t)} UTC` }), point.past ? h('span', { class: 'nc-pasttag', text: t('nowcast.past') }) : null);
    };
    const values = valuesAt(model, at);
    return [h('p', {}, h('b', { text: when(at) + ' UTC' })), row(t('nowcast.part.nowcast'), values.nowcast), row(t('nowcast.part.daily'), values.daily)];
  }

  /** The slider moved: only the cursor and the readout change, so that a drag goes on. */
  function place() {
    const c = ui && ui.chart;
    if (!c) return;
    const at = stopAt(c.model, stampMs(AWR.state.at));
    c.place(at);
    c.out.replaceChildren(...readout(c.model, at).filter(Boolean));
    if (at !== null) {
      c.input.value = String(c.model.stops.indexOf(at));
      c.input.setAttribute('aria-valuetext', when(at) + ' UTC');
    }
  }

  function lineSection(model) {
    const c = chart(model);
    const input = h('input', { type: 'range', id: 'nc-slider', min: '0', max: String(Math.max(0, model.stops.length - 1)), step: '1', 'aria-label': t('a11y.slider'), disabled: model.stops.length ? null : true });
    input.addEventListener('input', () => AWR.setState({ at: stamp(model.stops[Number(input.value)]) }));
    const out = h('div', { class: 'nc-readout', 'aria-live': 'polite' });
    ui.chart = { model, place: c.place, input, out };
    return h('section', { class: 'nc-block nc-linebox' },
      h('h3', { text: `${t('nowcast.line_title')} · ${AWR.state.ap} · ${t('risk.' + AWR.state.risk)}` }),
      h('ul', { class: 'chart-legend' },
        h('li', {}, h('span', { class: 'nc-swatch nc-swatch-now' }), h('span', { class: `nc-age age-${model.level}`, text: t('nowcast.label.line', { time: clock(model.t0) }) })),
        model.run ? h('li', {}, h('span', { class: 'nc-swatch nc-swatch-daily' }), h('span', { text: `${t('nowcast.label.daily')} · ${t('nowcast.run', { time: when(model.run) })}` })) : null),
      c.svg, input, out);
  }

  // ------------------------------------------------------------------ the table: 12 airports x 6 hours, wind and fog
  const sealWord = (v) => (v === 'not_applicable' ? t('nowcast.seal.not_applicable') : t('seal.' + v));

  function sealCell(seal) {
    if (!seal) return h('td', { class: 'nc-seal muted small', text: '–' });
    return h('td', { class: 'nc-seal small' },
      h('span', { text: t('nowcast.seal.vs_p', { verdict: sealWord(seal.vs_p) }) }),
      h('span', { text: t('nowcast.seal.vs_db', { verdict: sealWord(seal.vs_db) }) }),
      seal.vs_p === 'worse' ? h('strong', { text: t('nowcast.label.persistence') }) : null);
  }

  function valueCell(point, seal) {
    const cls = AWR.sem(point.p);
    const sealed = seal && point.p !== null ? ' ' + AWR.sealClass({ kind: 'served', labelKey: seal.vs_p }) : '';
    const tile = point.p === null ? h('span', { class: 'tile small nodata', text: '–' })
      : h('span', { class: `tile small sem-${cls}${sealed}`, title: AWR.pctExact(point.p) || null }, h('span', { html: AWR.shapeSvg(cls, 12) }), h('b', { text: AWR.pct(point.p) }), h('span', { class: 't-pc', text: '%' }));
    return h('td', { class: point.past ? 'past' : null }, tile, point.x_clim === null ? null : h('span', { class: 'nc-x', text: '×' + AWR.num(point.x_clim, 1) }));
  }

  /** Six small bars on one scale for the whole table, so that rows can be compared at a glance. */
  function shapeCell(points, top) {
    const w = 8, gap = 3, hgt = 26;
    const s = svg('svg', { class: 'nc-shape', viewBox: `0 0 ${points.length * (w + gap)} ${hgt}`, width: points.length * (w + gap), height: hgt, 'aria-hidden': 'true' });
    points.forEach((x, i) => {
      if (x.p === null || x.p === undefined) { s.appendChild(svg('rect', { class: 'nc-shape-none', x: i * (w + gap), y: hgt - 2, width: w, height: 2 })); return; }
      const v = Math.max(2, (hgt * x.p) / top);
      s.appendChild(svg('rect', { class: `nc-shape-bar sem-${AWR.sem(x.p)}`, x: i * (w + gap), y: hgt - v, width: w, height: v, rx: 1.5 }));
    });
    return h('td', { class: 'nc-shape-cell' }, s);
  }

  function table(p, risk, now) {
    const t0 = Date.parse(p.t0);
    const head = h('tr', {}, h('th', { class: 'ap-col', text: t('airport.select') }),
      LEADS.map((k) => { const time = t0 + k * HOUR; return h('th', { class: time < now ? 'past' : null }, h('span', { text: clock(time) }), h('span', { class: 'nc-lead', text: time < now ? t('nowcast.past') : `+${k} h` })); }),
      h('th', { class: 'nc-shape-col', text: t('nowcast.shape') }),
      p.evidence === 'test_opened' ? h('th', { text: t('airport.seal_panel') }) : null);
    const hi = niceTop(AWR.AIRPORTS.flatMap((i) => p.airports[i][risk].map((c) => (c ? c.p : null)).filter((v) => v !== null)));
    const rows = AWR.AIRPORTS.map((icao) => {
      const model = line(p, icao, risk, now), seal = p.airports[icao].seal[risk];
      return h('tr', { 'data-icao': icao, class: icao === AWR.state.ap ? 'on' : null },
        h('th', { scope: 'row' }, h('button', { type: 'button', class: 'nc-ap', title: AWR.airportMeta(icao).name, text: icao, onclick: () => AWR.setState({ ap: icao, risk }) })),
        model.nowcast.map((point) => valueCell(point, seal)),
        shapeCell(model.nowcast, hi),
        p.evidence === 'test_opened' ? sealCell(seal) : null);
    });
    return h('div', { class: 'nc-scroll' }, h('table', { class: 'grid nc-table', 'data-risk': risk }, h('caption', { text: `${t('risk.' + risk)} · ${t('nowcast.x_clim')}` }), h('thead', {}, head), h('tbody', {}, rows)));
  }

  // ------------------------------------------------------------------ last METAR, images, model inputs
  function metarSection(p) {
    const reports = p.airports[AWR.state.ap].metar;
    const box = h('section', { class: 'nc-block nc-metar' }, h('h3', { text: `${t('nowcast.metar')} · ${AWR.state.ap}` }));
    if (!reports.length) { box.appendChild(h('p', { class: 'muted', text: t('nowcast.no_metar') })); return box; }
    const last = reports[reports.length - 1];
    box.appendChild(h('p', { class: 'nc-raw' }, h('code', { text: last.raw })));
    box.appendChild(h('p', { class: 'muted small', text: t('nowcast.metar_times', { observed: when(last.observed_at), received: when(last.received_at) }) }));
    const head = h('tr', {}, h('th', { text: t('nowcast.observed') }), h('th', { text: t('nowcast.received') }),
      last.wind.map((w) => h('th', { text: t('nowcast.wind_head', { bearing: AWR.num(w.runway_true_deg, 0) }) })),
      h('th', { text: t('nowcast.visibility') }), h('th', { text: t('nowcast.ceiling') }), h('th', { text: 'METAR' }));
    const rows = reports.slice().reverse().map((r) => h('tr', {}, h('th', { scope: 'row', text: clock(r.observed_at) }), h('td', { text: clock(r.received_at) }),
      r.wind.map((w) => h('td', { text: `${num(w.crosswind_kt, 0)} / ${num(w.tailwind_kt, 0)}` })),
      h('td', { text: num(r.visibility_m, 0) }), h('td', { text: num(r.ceiling_ft, 0) }), h('td', {}, h('code', { text: r.raw }))));
    box.appendChild(h('div', { class: 'nc-scroll' }, h('table', { class: 'grid nc-strip' }, h('caption', { text: t('nowcast.strip') }), h('thead', {}, head), h('tbody', {}, rows))));
    return box;
  }

  function imageSection(p) {
    const box = h('section', { class: 'nc-block' }, h('h3', { text: t('nowcast.images') }));
    if (!p.images.length) { box.appendChild(h('p', { class: 'muted', text: t('nowcast.no_images') })); return box; }
    box.appendChild(h('div', { class: 'nc-images' }, p.images.map((i) => h('figure', {},
      h('img', { src: i.file, alt: t('nowcast.zone.' + i.zone), 'data-optional': '1' }),
      h('figcaption', { class: 'small' }, h('b', { text: t('nowcast.zone.' + i.zone) }), ` · ${when(i.slot_end)} UTC · ${credit(i).text || t(credit(i).key, credit(i).params)}`)))));
    box.appendChild(h('p', { class: 'muted small', text: t('nowcast.label.view_only') }));
    return box;
  }

  function inputsSection(p) {
    const sat = p.airports[AWR.state.ap].satellite;
    return h('section', { class: 'nc-block' }, h('h3', { text: `${t('nowcast.inputs')} · ${AWR.state.ap}` }),
      h('p', { class: 'muted small', text: t('nowcast.label.l2') }),
      sat.missing ? h('p', { class: 'nc-note', text: t('nowcast.label.no_satellite') })
        : [h('p', { class: 'small', text: t('nowcast.slot', { time: when(sat.slot_end) }) }),
          h('dl', { class: 'nc-features' }, Object.entries(sat.features).map(([k, v]) => h('div', {}, h('dt', { text: k }), h('dd', { text: num(v, Number.isInteger(v) ? 0 : 2) }))))]);
  }

  // ------------------------------------------------------------------ the screen
  function paint() {
    if (!ui) return;
    const focused = document.activeElement && ui.view.contains(document.activeElement) ? document.activeElement.id : null;
    ui.chart = null;
    const p = latest;
    if (!p) { ui.body.replaceChildren(h('p', { class: 'pending', role: 'status', text: t('nowcast.none') }), h('p', { class: 'muted small', text: t('nowcast.label.research') })); return; }
    const now = AWR.now();
    const model = line(p, AWR.state.ap, AWR.state.risk, now);
    ui.body.replaceChildren(header(p, model), pickers(), leadSection(model), lineSection(model),
      h('section', { class: 'nc-block nc-tables' }, h('h3', { text: t('tab.nowcast') }), table(p, 'wind', now), table(p, 'fog', now)),
      metarSection(p), imageSection(p), inputsSection(p));
    place();
    if (focused) { const el = document.getElementById(focused); if (el) el.focus(); }
  }

  nowcast.refresh = () => (ui ? ui.loader.refresh() : Promise.resolve());

  AWR.registerScreen('nowcast', {
    render(view) {
      const body = h('div', { class: 'nowcast' });
      view.appendChild(body);
      if (AWR.film) AWR.film.stop();
      document.body.classList.add('nc-open'); // the slider of the daily pass is not the one of this screen
      const loader = reloader({
        setInterval: (fn, ms) => root.setInterval(fn, ms), clearInterval: (id) => root.clearInterval(id), insert, paint,
        now: () => AWR.now(), t0: () => (latest ? Date.parse(latest.t0) : null), reloadPage: () => root.location.reload(),
      });
      ui = { view, body, loader, chart: null };
      if (latest) paint();
      loader.start();
    },
    update(view, changed) {
      if (changed.length && changed.every((k) => k === 'at')) place();
      else if (changed.some((k) => k === 'ap' || k === 'risk' || k === 'at')) paint();
    },
    destroy() {
      if (ui) ui.loader.stop();
      document.body.classList.remove('nc-open');
      ui = null;
    },
  });
})(typeof window !== 'undefined' ? window : globalThis);
