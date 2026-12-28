/* Phase 7 panel, task T10: the airport detail (plan 3.2).
 *
 * Probability curves by hour (shown arm, climatology, and the candidate B dashed when asked), a to-scale sketch of the runways
 * from the AIP file with the wind arrow and the crosswind and tailwind of each end of the event, a wind barb on the map, the fog bar
 * of the next night, and the seal panel (never only on hover).  Everything is read from the files of the site.
 */
(function (root) {
  'use strict';
  const AWR = root.AWR;
  if (!AWR || typeof document === 'undefined') return;
  const h = AWR.h, t = (k, p) => AWR.t(k, p);
  const SVGNS = 'http://www.w3.org/2000/svg';
  const AIRPORT_LABELS = { // labels specific to an airport (labels.AIRPORT_LABELS): shown where the airport is the one on screen
    wind: {}, // E-3 (GCLP, GCXO) is superseded by the latest-model default: its labels are on the Verification screen only
    fog: { LEMG: ['lemg_no_skill'], LEZL: ['lezl_descriptive'] }, // LEMD fog is V800 like the others now: no LVP note on the sheet
  };
  let ui = null; // {view, map, gen}

  const svg = (tag, attrs, ...kids) => {
    const el = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null) el.setAttribute(k, String(v));
    for (const k of kids.flat()) if (k) el.appendChild(typeof k === 'string' ? document.createTextNode(k) : k);
    return el;
  };

  const runwaysOf = (icao) => (((AWR.data['static/runways'] || {}).airports || {})[icao] || {}).ends || [];

  // ------------------------------------------------------------------ the value at the slider hour
  function atHour(cv) {
    const d = AWR.day();
    const idx = AWR.leadIndex(d.leads, AWR.state.h);
    return { d, idx, lead: idx < 0 ? null : d.leads[idx] };
  }

  function bigTile(cv, p, xClim) {
    const cls = AWR.sem(p);
    return h('div', { class: `tile big sem-${cls}`, role: 'group', title: p === null ? null : AWR.pctExact(p) || null, 'aria-label': p === null ? t('app.no_data') : t('tile.prob', { p: AWR.pct(p) }) },
      h('span', { html: AWR.shapeSvg(cls, 24) }), h('b', { class: 't-p', text: p === null ? '–' : AWR.pct(p) }), p === null ? null : h('span', { class: 't-pc', text: '%' }),
);
  }

  // ------------------------------------------------------------------ curves by hour
  /** A round axis: the step (in %) is 1, 2, 5, 10, 20, 25 or 50, with at most five intervals, and the top is a multiple of it. */
  function niceAxis(v) {
    const pct = Math.max(5, v * 100);
    const step = [1, 2, 5, 10, 20, 25, 50].find((st) => Math.ceil(pct / st) <= 5) || 50;
    const n = Math.max(2, Math.ceil(pct / step - 1e-9));
    return { max: (n * step) / 100, step: step / 100, n };
  }

  function polyline(points) {
    let dpath = '', pen = false;
    for (const p of points) {
      if (p === null) { pen = false; continue; }
      dpath += (pen ? 'L' : 'M') + p[0].toFixed(1) + ' ' + p[1].toFixed(1);
      pen = true;
    }
    return dpath;
  }

  function curves(cv) {
    const d = AWR.day(), W = 640, H = 270, m = { l: 46, r: 16, t: 16, b: 38 };
    const iw = W - m.l - m.r, ih = H - m.t - m.b;
    const arms = [cv.arm];
    if (cv.arm !== 'C' && cv.block.arms.includes('C')) arms.push('C');
    const all = arms.flatMap((a) => cv.block.p[a]).filter((v) => v !== null && v !== undefined);
    const ax = niceAxis(Math.max(0.05, ...all, 0)), ymax = ax.max;
    const X = (hr) => m.l + (hr / AWR.MAX_H) * iw, Y = (p) => m.t + ih * (1 - p / ymax);
    const s = svg('svg', { class: 'chart', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': t('airport.curves') + ' ' + AWR.state.h + ' h' });
    s.appendChild(svg('title', {}, t('airport.curves')));
    for (let i = 0; i <= ax.n; i++) { // y grid, at round values
      const v = ax.step * i;
      s.appendChild(svg('line', { class: 'grid', x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v) }));
      s.appendChild(svg('text', { class: 'tick', x: m.l - 6, y: Y(v) + 4, 'text-anchor': 'end' }, AWR.num(100 * v, 0) + ' %')); // an axis scale: 0 % is the origin, not a probability
    }
    const th = AWR.thresholds();
    for (const [v, cls] of [[th.greenBelow, 'amber'], [th.redFrom, 'red']]) if (v < ymax) {
      s.appendChild(svg('line', { class: `thr thr-${cls}`, x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v) }));
    }
    for (let hr = 0; hr <= AWR.MAX_H; hr += 12) { // x axis
      s.appendChild(svg('line', { class: hr % 24 === 0 ? 'day' : 'grid', x1: X(hr), x2: X(hr), y1: m.t, y2: m.t + ih }));
      s.appendChild(svg('text', { class: 'tick', x: X(hr), y: H - 20, 'text-anchor': 'middle' }, '+' + hr));
    }
    const noprod = X(d.leads[0]) - X(0);
    s.appendChild(svg('rect', { class: 'noprod', x: X(0), y: m.t, width: noprod, height: ih }));
    for (const arm of arms.slice().reverse()) {
      const pts = cv.block.p[arm].map((v, i) => (v === null || v === undefined ? null : [X(d.leads[i]), Y(v)]));
      const shown = arm === cv.arm;
      s.appendChild(svg('path', { class: `ln ln-${arm.toLowerCase()}${shown ? ' shown' : ''}${!shown && arm === 'A0' ? ' refline' : ''}`, d: polyline(pts) }));
    }
    const cursor = svg('line', { class: 'cursor', y1: m.t, y2: m.t + ih });
    const dots = svg('g', {});
    const place = () => { // the hour moves: only the cursor and the dots move, so a drag on the chart keeps its pointer
      const { idx } = atHour(cv);
      cursor.setAttribute('x1', X(AWR.state.h)); cursor.setAttribute('x2', X(AWR.state.h));
      dots.replaceChildren();
      if (idx >= 0) for (const arm of arms) {
        const v = cv.block.p[arm][idx];
        if (v !== null && v !== undefined) dots.appendChild(svg('circle', { class: `dot dot-${arm.toLowerCase()}`, cx: X(d.leads[idx]), cy: Y(v), r: 4 }));
      }
    };
    s.appendChild(cursor);
    s.appendChild(dots);
    place();
    const hit = svg('rect', { class: 'hit', x: m.l, y: m.t, width: iw, height: ih });
    const pick = (ev) => {
      const r = s.getBoundingClientRect();
      const x = ((ev.clientX - r.left) / r.width) * W;
      AWR.setState({ h: Math.max(0, Math.min(AWR.MAX_H, Math.round(((x - m.l) / iw) * AWR.MAX_H))) });
    };
    hit.addEventListener('pointerdown', (ev) => { hit.setPointerCapture(ev.pointerId); pick(ev); });
    hit.addEventListener('pointermove', (ev) => { if (ev.buttons) pick(ev); });
    s.appendChild(hit);
    return { svg: s, arms, place };
  }

  function legendRow(cv) {
    const name = (arm) => AWR.armName(AWR.state.ap, cv.risk, arm);
    const tag = h('span', { class: 'reftag', text: t('airport.ref') });
    const item = (cls, text, ref) => h('li', {}, h('span', { class: `swatch ${cls}` }), h('span', { text }), ref ? tag.cloneNode(true) : null);
    const items = [item(`ln-${cv.arm.toLowerCase()} shown`, t('arm.shown', { arm: name(cv.arm) }), false)];
    if (cv.arm !== 'C') items.push(item('ln-c', t('airport.clim_ref'), true));
    return h('ul', { class: 'chart-legend' }, items);
  }

  // ------------------------------------------------------------------ fog: the bar of the next night
  function fogPanel(cv) {
    const f = cv.block, p = f.p[cv.arm], c = f.p.C, b = f.p.B;
    const cmpP = 0;
    const scale = Math.max(0.1, ...[p, c, cmpP].filter((v) => v !== null && v !== undefined)) * 1.15;
    const bar = h('div', { class: 'fogbar', role: 'img', 'aria-label': t('airport.fog_bar') },
      h('div', { class: `fill sem-${AWR.sem(p)}`, style: `width:${Math.min(100, (100 * (p || 0)) / scale)}%` }),
      c !== null && c !== undefined ? h('div', { class: 'mark c', style: `left:${Math.min(100, (100 * c) / scale)}%`, title: t('arm.C') + ' ' + AWR.pct(c, 1) + ' %' }) : null,
      null);
    const xClim = c ? p / c : null;
    return h('div', { class: 'fog' },
      h('h3', { text: t('airport.fog_bar') }),
      h('p', { class: 'muted small', text: `${t('night.next')}: ${AWR.fmtValid(f.night_start, 0, AWR.state.lang)} – ${AWR.fmtValid(f.night_end, 0, AWR.state.lang).slice(-5)} UTC` }),
      h('div', { class: 'fogrow' }, bigTile(cv, p === undefined ? null : p, xClim && Number.isFinite(xClim) ? xClim : null), bar),
      legendRow(cv),
      h('div', { id: 'fog-prev', class: 'fogprev' }));
  }

  function fillPreviousNights(icao, my) {
    const idx = AWR.data['days/index'] || {};
    const months = ((idx.obs || {})[icao] || []).slice(-2);
    if (!months.length) return;
    Promise.all(months.map((mo) => AWR.tryLoad(`obs/${icao}/${mo}`))).then((files) => {
      if (!ui || ui.gen !== my) return;
      const slot = document.getElementById('fog-prev');
      if (!slot) return;
      const pass = AWR.state.day;
      const nights = [];
      for (const f of files) if (f && f.fog) f.fog.nights.forEach((n, i) => nights.push({ n, label: f.fog.label[i] }));
      const before = nights.filter((x) => x.n.replace(/-/g, '') < pass).slice(-10);
      if (!before.length) return;
      slot.replaceChildren(h('h4', { text: t('airport.fog_previous') + ' (' + t('history.observed') + ')' }),
        h('ul', { class: 'nights' }, before.map((x) => h('li', { class: x.label === 1 ? 'ev' : x.label === 0 ? 'no' : 'na', title: `${x.n}: ${x.label === 1 ? t('history.event_yes') : x.label === 0 ? t('history.event_no') : t('history.not_observed')}` },
          h('span', { class: 'sq' }), h('span', { class: 'nd', text: x.n.slice(5) })))));
    });
  }

  // ------------------------------------------------------------------ runway sketch
  // The ends the event looks at are those ``static/runways`` publishes (``event_ends``): the block of members may carry every end of the airport
  // (the numbers of the ones the event does not evaluate are not those of the event and are not highlighted, labelled or tabulated as such).
  const eventEnds = (cv) => new Set(cv && cv.risk === 'wind' ? (((AWR.data['static/runways'] || {}).airports || {})[AWR.state.ap] || {}).event_ends || [] : []);

  function compass(cx, cy, dir) {
    const g = svg('g', { class: 'compass', transform: `translate(${cx} ${cy})` });
    g.appendChild(svg('circle', { r: 30, class: 'ring' }));
    g.appendChild(svg('text', { class: 'tick', y: -34, 'text-anchor': 'middle' }, 'N'));
    if (dir !== null && dir !== undefined && Number.isFinite(dir)) {
      // the arrow points where the wind goes: the wind comes FROM ``dir``
      g.appendChild(svg('g', { transform: `rotate(${dir + 180})` }, svg('path', { class: 'warrow', d: 'M0 22 L0 -20 M-7 -11 L0 -22 L7 -11' })));
    }
    return g;
  }

  function sketch(cv) {
    const W = 400, H = 330;
    const ends = runwaysOf(AWR.state.ap);
    const s = svg('svg', { class: 'sketch', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': t('airport.sketch') });
    s.appendChild(svg('title', {}, t('airport.sketch')));
    if (!ends.length) { s.appendChild(svg('text', { x: W / 2, y: H / 2, 'text-anchor': 'middle', class: 'tick' }, t('airport.no_runways'))); return s; }
    const lay = AWR.sketchLayout(ends, W, H, 46);
    const ev = eventEnds(cv);
    const wind = windAt(cv);
    for (const rw of lay.runways) {
      const w = Math.max(4, (rw.w || 45) * lay.scale);
      if (rw.ends.length === 2) {
        const [a, b] = rw.ends;
        s.appendChild(svg('line', { class: 'rwy' + (ev.has(a.d) || ev.has(b.d) ? ' ev' : ''), x1: a.x, y1: a.y, x2: b.x, y2: b.y, 'stroke-width': w }));
        s.appendChild(svg('line', { class: 'cl', x1: a.x, y1: a.y, x2: b.x, y2: b.y }));
      }
      rw.ends.forEach((e, i) => {
        const o = rw.ends[1 - i] || e;
        let vx = e.x - o.x, vy = e.y - o.y; const n = Math.hypot(vx, vy) || 1; vx /= n; vy /= n;
        const isEv = ev.has(e.d);
        if (isEv) s.appendChild(svg('circle', { class: 'thr-ev', cx: e.x, cy: e.y, r: 5 }));
        s.appendChild(svg('text', { class: 'rwlabel' + (isEv ? ' ev' : ''), x: e.x + vx * 16, y: e.y + vy * 16 + 4, 'text-anchor': 'middle' }, e.d));
      });
    }
    s.appendChild(compass(44, 44, wind ? wind.dir : null));
    const bar = AWR.scaleBar(lay.scale, 120);
    if (bar.m) {
      s.appendChild(svg('line', { class: 'scale', x1: 16, x2: 16 + bar.px, y1: H - 14, y2: H - 14 }));
      s.appendChild(svg('text', { class: 'tick', x: 16, y: H - 20 }, bar.m >= 1000 ? bar.m / 1000 + ' km' : bar.m + ' m'));
    }
    return s;
  }

  function windAt(cv) {
    if (!cv || cv.risk !== 'wind' || !cv.block.members) return null;
    const { idx } = atHour(cv);
    if (idx < 0) return null;
    const m = cv.block.members;
    return { idx, speed: m.speed_kt.med[idx], dir: m.dir_deg[idx], gust: m.gust_kt.med[idx], m };
  }

  function barbSvg(kt, dir, size) {
    const p = AWR.barbPath(kt, 42, 16, 6);
    const s = svg('svg', { class: 'barb', width: size, height: size, viewBox: '-56 -56 112 112', role: 'img', 'aria-label': t('airport.barb') });
    if (!p) return s;
    const g = svg('g', { transform: `rotate(${dir || 0})`, class: 'barbg' });
    if (p.calm) g.appendChild(svg('path', { d: p.calm, class: 'bline' }));
    else {
      g.appendChild(svg('path', { d: p.staff, class: 'bline' }));
      if (p.feathers) g.appendChild(svg('path', { d: p.feathers, class: 'bline' }));
      if (p.pennants) g.appendChild(svg('path', { d: p.pennants, class: 'bfill' }));
      g.appendChild(svg('circle', { r: 2.5, class: 'bfill' }));
    }
    s.appendChild(g);
    return s;
  }

  function endsTable(cv) {
    const w = windAt(cv);
    const m = cv.block.members;
    if (!m || !m.ends) return null;
    const idx = w ? w.idx : -1;
    const ev = eventEnds(cv);
    const rows = Object.entries(m.ends).filter(([des]) => ev.has(des)).map(([des, e]) => {
      const cell = (key, q) => (idx < 0 || q.med[idx] === null || q.med[idx] === undefined ? '–'
        : t(key, { median: AWR.num(q.med[idx], 0), lo: AWR.num(q.p10[idx], 0), hi: AWR.num(q.p90[idx], 0) }));
      return h('tr', {}, h('th', { scope: 'row', text: t('airport.runway_end', { end: des }) }), h('td', { text: cell('airport.crosswind', e.xw) }), h('td', { text: cell('airport.tailwind', e.tw) }));
    });
    return h('table', { class: 'grid ends' }, h('caption', { text: t('airport.event_ends') }), h('tbody', {}, rows));
  }

  // ------------------------------------------------------------------ the map: PNOA orthophoto of the IGN, runways and barb on top
  // WMTS of the IGN (GoogleMapsCompatible, JPEG, to level 19), read 2026-12-02: AccessConstraints "CC BY 4.0 scne.es", no key.  Loaded
  // as a raster source of MapLibre 5.24.1: it works from file://.  If it fails the map falls back to the dark base map, then to nothing.
  const PNOA = 'https://www.ign.es/wmts/pnoa-ma?request=getTile&layer=OI.OrthoimageCoverage&TileMatrixSet=GoogleMapsCompatible&TileMatrix={z}&TileRow={y}&TileCol={x}&format=image/jpeg';
  const DARK = 'https://tiles.openfreemap.org/styles/dark';
  const BLANK = { version: 8, sources: {}, layers: [{ id: 'bg', type: 'background', paint: { 'background-color': '#0b1118' } }] };
  const pnoaStyle = () => ({ version: 8, sources: { pnoa: { type: 'raster', tiles: [PNOA], tileSize: 256, maxzoom: 19 } },
    layers: [{ id: 'bg', type: 'background', paint: { 'background-color': '#0b1118' } }, { id: 'pnoa', type: 'raster', source: 'pnoa' }] });

  function barbImage(kt) {
    const L = 34, pad = 12, size = 2 * (L + pad) * 2; // pixelRatio 2
    const c = document.createElement('canvas');
    c.width = c.height = size;
    const g = c.getContext('2d');
    g.scale(2, 2);
    g.translate(L + pad, L + pad);
    const p = AWR.barbPath(kt, L, 14, 5);
    g.lineJoin = 'round'; g.lineCap = 'round';
    const draw = (stroke, width) => {
      g.strokeStyle = stroke; g.fillStyle = stroke; g.lineWidth = width;
      if (p.calm) g.stroke(new Path2D(p.calm));
      else {
        g.stroke(new Path2D(p.staff));
        if (p.feathers) g.stroke(new Path2D(p.feathers));
        if (p.pennants) g.fill(new Path2D(p.pennants));
      }
    };
    draw('#0b1118', 6); draw('#ffffff', 2.6);
    return g.getImageData(0, 0, size, size);
  }

  /** Colour of the runways of the event: the band of the probability of the event at the slider hour (the event is the airport's, not each runway's). */
  function eventColor(cv) {
    if (!cv || cv.risk !== 'wind') return null;
    const { idx } = atHour(cv);
    const p = idx < 0 ? null : cv.block.p[cv.arm][idx];
    const pal = AWR.palette();
    const cls = AWR.sem(p);
    return { cls, fill: pal && pal.semaphore ? pal.semaphore[cls].fill : '#7d8995' };
  }

  /** The end of the paved runway behind a displaced threshold: the threshold moved outwards along the runway by its displacement. */
  function paved(e, o) {
    const d = Number(e.disp) || 0;
    if (!d) return [e.lon, e.lat];
    const q = AWR.localXY(e.lat, e.lon, o.lat, o.lon), n = Math.hypot(q.x, q.y) || 1, R = 6371008.8, rad = Math.PI / 180;
    return [e.lon + ((q.x / n) * d) / (R * Math.cos(e.lat * rad)) / rad, e.lat + ((q.y / n) * d) / R / rad];
  }

  function runwayFeatures(cv) {
    const ev = eventEnds(cv);
    const pairs = AWR.pairRunways(runwaysOf(AWR.state.ap));
    return pairs.filter((pr) => pr.length === 2).map((pr) => {
      const isEv = ev.has(pr[0].d) || ev.has(pr[1].d);
      return { type: 'Feature', properties: { ev: isEv ? 1 : 0, name: pr[0].d + '/' + pr[1].d },
        geometry: { type: 'LineString', coordinates: [paved(pr[0], pr[1]), paved(pr[1], pr[0])] } };
    });
  }

  function barbFeature(cv) {
    const m = AWR.airportMeta(AWR.state.ap), w = windAt(cv);
    if (!w || !Number.isFinite(m.lon)) return { type: 'FeatureCollection', features: [] };
    const spec = AWR.barbSpec(w.speed);
    return { type: 'FeatureCollection', features: spec ? [{ type: 'Feature', properties: { dir: w.dir, img: 'barb-' + Math.min(100, spec.kt) }, geometry: { type: 'Point', coordinates: [m.lon, m.lat] } }] : [] };
  }

  function addMapLayers(map) {
    const cv = ui.cv;
    for (let kt = 0; kt <= 100; kt += 5) if (!map.hasImage('barb-' + kt)) map.addImage('barb-' + kt, barbImage(kt), { pixelRatio: 2 });
    const lat = AWR.airportMeta(AWR.state.ap).lat || 40;
    const mpp = (z) => (78271.517 * Math.cos((lat * Math.PI) / 180)) / 2 ** z; // metres per pixel
    // zoom may only be the input of a top-level interpolate: the minimum width is applied to each stop
    const px = (m) => ['interpolate', ['exponential', 2], ['zoom'], ...[10, 14, 16, 18, 20].flatMap((z) => [z, Math.max(4, m / mpp(z))])];
    map.addSource('rwy', { type: 'geojson', data: { type: 'FeatureCollection', features: runwayFeatures(cv) } });
    map.addLayer({ id: 'rwy-case', type: 'line', source: 'rwy', layout: { 'line-cap': 'butt' }, paint: { 'line-color': '#0b1118', 'line-width': px(54) } });
    const col = eventColor(cv);
    // the runways of the event take the colour of the band of the probability at the slider hour, and change to it smoothly (paint transition)
    map.addLayer({ id: 'rwy-other', type: 'line', source: 'rwy', filter: ['==', ['get', 'ev'], 0], layout: { 'line-cap': 'butt' }, paint: { 'line-color': '#d8e1ea', 'line-width': px(46), 'line-opacity': 0.7 } });
    map.addLayer({ id: 'rwy-ev', type: 'line', source: 'rwy', filter: ['==', ['get', 'ev'], 1], layout: { 'line-cap': 'butt' }, paint: { 'line-color': col ? col.fill : '#d8e1ea', 'line-color-transition': { duration: 520, delay: 0 }, 'line-width': px(46), 'line-opacity': 0.88 } });
    map.addSource('barb', { type: 'geojson', data: barbFeature(cv) });
    map.addLayer({ id: 'barb', type: 'symbol', source: 'barb', layout: { 'icon-image': ['get', 'img'], 'icon-rotate': ['get', 'dir'], 'icon-rotation-alignment': 'map', 'icon-allow-overlap': true, 'icon-anchor': 'center' } });
    paintEndLabels();
  }

  /** The designator of each runway end, next to its threshold and joined to it by a short guide line, as on an aerodrome chart.  Labels
   *  that would overlap on screen are pushed apart (recomputed at every zoom); the guide line follows, so each label stays tied to its end. */
  const LABEL_DIST = 17;

  function paintEndLabels() {
    const map = ui && ui.map;
    if (!map) return;
    (ui.labels || []).forEach((m) => m.remove());
    ui.labels = [];
    const ev = eventEnds(ui.cv);
    for (const pr of AWR.pairRunways(runwaysOf(AWR.state.ap))) {
      pr.forEach((e, i) => {
        let ux = 0, uy = -1;
        if (pr.length === 2) {
          const o = pr[1 - i], q = AWR.localXY(e.lat, e.lon, o.lat, o.lon), n = Math.hypot(q.x, q.y) || 1;
          ux = q.x / n; uy = -q.y / n; // outward, in screen coordinates
        }
        const line = h('i', { class: 'rwl-line' });
        const text = h('span', { class: 'rwl' + (ev.has(e.d) ? ' ev' : ''), text: e.d });
        const wrap = h('div', { class: 'rwl-wrap' }, line, text);
        const mk = new root.maplibregl.Marker({ element: wrap }).setLngLat([e.lon, e.lat]).addTo(map);
        Object.assign(mk, { _u: [ux, uy], _ll: [e.lon, e.lat], _line: line, _text: text });
        ui.labels.push(mk);
      });
    }
    spreadLabels();
  }

  function spreadLabels() {
    const map = ui && ui.map, ls = (ui && ui.labels) || [];
    if (!map) return;
    const pos = ls.map((m) => { const p = map.project(m._ll); return { x: p.x + m._u[0] * LABEL_DIST, y: p.y + m._u[1] * LABEL_DIST }; });
    const shift = ls.map(() => [0, 0]);
    for (let pass = 0; pass < 8; pass++) {
      for (let i = 0; i < ls.length; i++) for (let j = i + 1; j < ls.length; j++) {
        const dx = pos[j].x + shift[j][0] - pos[i].x - shift[i][0], dy = pos[j].y + shift[j][1] - pos[i].y - shift[i][1];
        if (Math.abs(dx) < 36 && Math.abs(dy) < 18) { // overlap: push them apart
          const sy = dy >= 0 ? 1 : -1, sx = dx >= 0 ? 1 : -1;
          shift[i][1] -= sy * 6; shift[j][1] += sy * 6; shift[i][0] -= sx * 8; shift[j][0] += sx * 8;
        }
      }
    }
    ls.forEach((m, i) => {
      const x = m._u[0] * LABEL_DIST + shift[i][0], y = m._u[1] * LABEL_DIST + shift[i][1];
      const len = Math.hypot(x, y);
      m._text.style.transform = `translate(calc(${x}px - 50%), calc(${y}px - 50%))`;
      m._line.style.width = `${Math.max(0, len - 9)}px`;
      m._line.style.transform = `rotate(${Math.atan2(y, x)}rad)`;
    });
  }

  // ------------------------------------------------------------------ the life of the sheet: streaks, compass, arrows at the ends, fog veil
  function initFx(el) {
    const A = AWR.airfield;
    if (!A || !A.streaks) return;
    ui.fx = { streaks: A.streaks(el), compass: A.compass(el), fog: A.fogVeil(el), arrows: null, arrowsKey: null, cap: null };
  }

  function destroyFx() {
    if (!ui || !ui.fx) return;
    for (const k of ['streaks', 'compass', 'arrows', 'fog']) if (ui.fx[k] && ui.fx[k].destroy) ui.fx[k].destroy();
    if (ui.fx.cap) ui.fx.cap.remove();
    ui.fx = null;
  }

  function refreshFx() {
    const fx = ui && ui.fx, cv = ui && ui.cv, A = AWR.airfield;
    if (!fx || !A || !ui.map) return;
    const st = AWR.state;
    const dropArrows = () => { if (fx.arrows) { fx.arrows.destroy(); fx.arrows = null; fx.arrowsKey = null; } };
    if (!cv) { fx.streaks.set(null); fx.compass.hide(); fx.fog.set(0); dropArrows(); return; }
    const { idx } = atHour(cv), day = Math.min(2, Math.floor(st.h / 24)); // only the LIMIT of the event is read with it (the same on every day; +72 h has no row of its own), never a daily text
    if (fx.cap) { fx.cap.remove(); fx.cap = null; }
    if (cv.risk === 'wind') {
      const w = A.windAt(cv.block, idx), ev = eventEnds(cv);
      fx.streaks.set(w);
      fx.fog.set(0);
      const pairs = AWR.pairRunways(runwaysOf(st.ap));
      const runways = pairs.map((pr) => ({ ends: pr.map((e) => ({ d: e.d, brg: e.brg })), ev: pr.some((e) => ev.has(e.d)) }));
      const text = w ? [h('p', { class: 'kt' }, h('b', { text: AWR.num(w.kt, 0) }), h('span', { text: ' kt' })),
        w.gust !== null ? h('p', { class: 'sm', text: t('airfield.gust', { g: AWR.num(w.gust, 0) }) }) : null,
        h('p', { class: 'sm', text: t('airfield.range', { a: AWR.num(w.p10, 0), b: AWR.num(w.p90, 0) }) }),
        h('p', { class: 'sm', text: t('airfield.comp_note') }),
        h('p', { class: 'sm' }, h('span', { class: 'xtag', text: t('peak.tag'), title: t('peak.basis.members_raw') }))].filter(Boolean) : [h('p', { class: 'sm', text: t('slider.no_product') })];
      fx.compass.set(runways, w, text);
      const key = `${st.ap}|${st.risk}`;
      if (fx.arrowsKey !== key) {
        dropArrows();
        const ends = [];
        for (const pr of pairs) pr.forEach((e, i) => {
          if (!ev.has(e.d) || pr.length !== 2) return;
          const o = pr[1 - i], q = AWR.localXY(e.lat, e.lon, o.lat, o.lon), n = Math.hypot(q.x, q.y) || 1;
          ends.push({ d: e.d, brg: e.brg, lat: e.lat, lon: e.lon, ux: q.x / n, uy: -q.y / n });
        });
        fx.arrows = A.endArrows(ui.map, ends);
        fx.arrowsKey = key;
      }
      fx.arrows.set(cv, idx, day, idx < 0 ? '' : AWR.day().leads[idx]);
    } else { // fog: the veil follows the probability of the night; no wind is drawn
      fx.streaks.set(null); fx.compass.hide(); dropArrows();
      const p = typeof cv.block.p[cv.arm] === 'number' ? cv.block.p[cv.arm] : null;
      fx.fog.set(p || 0);
      fx.cap = h('p', { class: 'af-fogcap', text: t('airfield.fog', { p: p === null ? '–' : AWR.pct(p) }) });
      ui.map.getContainer().appendChild(fx.cap);
    }
  }

  function refreshMap() {
    const map = ui && ui.map;
    if (!map || !map.getSource || !map.getSource('barb')) return;
    map.getSource('barb').setData(barbFeature(ui.cv));
    map.getSource('rwy').setData({ type: 'FeatureCollection', features: runwayFeatures(ui.cv) });
    const col = eventColor(ui.cv);
    if (map.getLayer('rwy-ev')) map.setPaintProperty('rwy-ev', 'line-color', col ? col.fill : '#d8e1ea');
    paintEndLabels();
  }

  /** The attribution of the IGN (CC BY 4.0 scne.es, visible at the foot of the map) and, as fallback, that of the dark base map. */
  function attributionEl() {
    const text = AWR.esc(t('map.pnoa_attribution'))
      .replace('PNOA', '<a href="https://pnoa.ign.es/" target="_blank" rel="noopener noreferrer">PNOA</a>')
      .replace('CC BY 4.0 scne.es', '<a href="https://www.scne.es/" target="_blank" rel="noopener noreferrer">CC BY 4.0 scne.es</a>');
    return h('div', { class: 'attribs' }, h('p', { class: 'map-attrib', html: text }), (() => { const a = AWR.attribution(); a.classList.add('muted'); return a; })());
  }

  function buildMap(box) {
    const m = AWR.airportMeta(AWR.state.ap);
    const el = h('div', { class: 'map', id: 'ap-map', role: 'region', 'aria-label': t('a11y.map') });
    box.replaceChildren(el, attributionEl(), h('p', { class: 'muted small', text: t('label.runway_sketch') }));
    ui.map = null;
    if (!AWR.state.map || !root.maplibregl || !Number.isFinite(m.lon)) return;
    const ends = runwaysOf(AWR.state.ap).filter((e) => Number.isFinite(e.lon));
    const pts = runwayFeatures(ui.cv).flatMap((f) => f.geometry.coordinates);
    const lons = ends.map((e) => e.lon).concat(m.lon, pts.map((q) => q[0])), lats = ends.map((e) => e.lat).concat(m.lat, pts.map((q) => q[1]));
    let map;
    try {
      map = new root.maplibregl.Map({ container: el, style: pnoaStyle(), bounds: [[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]], fitBoundsOptions: { padding: 56, maxZoom: 16 },
        attributionControl: false, minZoom: 9, maxZoom: 18.5, dragRotate: false, pitchWithRotate: false });
    } catch (e) { el.appendChild(h('p', { class: 'map-note', text: t('app.offline') })); return; }
    ui.map = map;
    ui.base = 'pnoa';
    initFx(el);
    map.addControl(new root.maplibregl.NavigationControl({ showCompass: false }), 'top-left');
    if (AWR.trackIdle) AWR.trackIdle(map, el);
    map.on('styleimagemissing', (ev) => { if (!map.hasImage(ev.id)) map.addImage(ev.id, { width: 1, height: 1, data: new Uint8Array(4) }); });
    map.on('style.load', () => { if (ui && ui.map === map) addMapLayers(map); });
    map.on('zoomend', spreadLabels);
    let tiles = 0, fails = 0;
    const fall = () => { // PNOA -> dark base map -> nothing
      if (!ui || ui.map !== map) return;
      if (ui.base === 'pnoa') { ui.base = 'dark'; el.classList.add('dark'); map.setStyle(DARK); }
      else if (ui.base === 'dark') { ui.base = 'none'; map.setStyle(AWR.fallbackStyle ? AWR.fallbackStyle() : BLANK); } // the embedded coast, as on the other maps
    };
    map.on('data', (ev) => { if (ev.sourceId === 'pnoa' && ev.tile) tiles += 1; });
    map.on('error', (ev) => {
      if (ev && ev.sourceId === 'pnoa') { fails += 1; if (!tiles && fails >= 3) fall(); } else if (ui && ui.base === 'dark' && !map.isStyleLoaded()) fall();
    });
    setTimeout(() => { if (!tiles && ui && ui.map === map && ui.base === 'pnoa') fall(); }, 9000);
  }

  /** The plain headline of a seal.  «n/r» (fewer events than the minimum in the closed test) says so in words instead of «pending»: it is not a verdict and must not read as one. */
  function headlineKey(cv, st) {
    if (cv.risk === 'fog' && cv.seal && cv.seal.labelKey === 'nr') return 'seal.headline.nr';
    return { 'summary.status.verified': 'seal.headline.verified', 'summary.status.procedure': 'seal.headline.procedure', 'summary.status.pending': 'seal.headline.pending',
      'summary.status.worse': 'seal.headline.worse', 'summary.status.none': 'seal.headline.none' }[st.key];
  }

  // ------------------------------------------------------------------ the seal panel (simple: the state, what was measured, and the figures on demand)
  function sealPanel(cv) {
    const box = h('aside', { class: 'seal-panel', 'aria-label': t('airport.seal_panel') }, h('h2', { text: t('airport.seal_panel') }));
    if (!cv) { box.appendChild(h('p', { class: 'muted', text: t('seal.no_evidence') })); return box; }
    const st = AWR.verifStatus(cv);
    const headline = headlineKey(cv, st);
    // the plain headline and one line (the model shown); the label of the seal, the measured figure, why this model and the evidence are folded
    box.appendChild(h('div', { class: `vs-row vs-${st.cls}` }, h('span', { class: 'vs big', 'aria-hidden': 'true', text: st.icon }), h('div', {},
      h('p', { class: 'vs-title', text: t(headline) }),
      h('p', { class: 'muted small', text: t('arm.shown', { arm: AWR.armName(AWR.state.ap, cv.risk, cv.arm) }) }))));
    const more = h('details', { class: 'howto seal-more' }, h('summary', { text: t('seal.more') }));
    const base = cv.seal.kind === 'reference' ? t('arm.C') : t('seal.' + cv.seal.labelKey);
    if (!t(headline).toLowerCase().includes(base.toLowerCase())) more.appendChild(h('p', { class: 'muted small', text: AWR.sealLabel(cv.seal) || base }));
    if (cv.cell && cv.cell.measured) more.appendChild(h('p', { class: 'small', text: AWR.measuredText(cv.cell.measured) }));
    const row = AWR.switchRow ? AWR.switchRow(AWR.state.ap, AWR.state.risk) : null;
    if (row && row.posthoc && row.posthoc.texts) { // why this model is the one on screen (latest model; E-6), in the words of the declared table
      const tx = row.posthoc.texts[AWR.state.lang] || row.posthoc.texts.en;
      more.appendChild(h('div', { class: 'e3' }, h('p', { class: 'e3-h', text: cv.arm === row.posthoc.switch_arm ? t('alt.group') : (tx.title || row.posthoc.amendment || '') }), h('p', { text: cv.arm === row.posthoc.switch_arm ? tx.switch : tx.default })));
    }
    const det = h('div', { class: 'seal-evidence' }, h('h3', { class: 'small', text: t('seal.evidence') }));
    det.insertAdjacentHTML('beforeend', AWR.sealHtml(cv, true));
    more.appendChild(det);
    more.appendChild(h('h3', { class: 'small', text: t('seal.how_to_read') }));
    more.appendChild(h('p', { class: 'small', text: t('seal.how_to_read.body') }));
    box.appendChild(more);
    return box;
  }

  // ------------------------------------------------------------------ labels
  /**
   * The line on the model on screen under the value.  Wind: nothing for A0 (its own label ``wind_a0`` follows), one line for B.  Fog: one line for A0 and one
   * for B; B says whether it is the model shown by default or was chosen as an alternative, so the note is true in each case.
   */
  function modelNote(cv, cls, risk) {
    if (!cv) return null;
    const alt = cv.arm !== AWR.shownArm(cv.block);
    if (risk === 'wind') return cls !== 'a0' ? h('li', { text: t('model.note.' + cls + (cls === 'b' && alt ? '_alt' : '')) }) : null;
    if (cls === 'a0fog') return h('li', { text: t('model.note.a0_fog' + (alt ? '_alt' : '')) });
    if (cls === 'b') return h('li', { text: t('model.note.b_fog' + (alt ? '_alt' : '')) });
    return null;
  }

  function labelIds(risk, icao, cls) {
    const common = ['runway_sketch'];
    // the note on the model is the one of the model on screen: the frozen procedure A0 has its label, the others have their own line
    const byRisk = risk === 'wind' ? [...(cls === 'a0' ? ['wind_a0'] : []), 'aip_backwards', 'lead_range_wind'] : ['next_night'];
    const own = (AIRPORT_LABELS[risk] || {})[icao] || [];
    return [...common, ...byRisk, ...own];
  }

  // ------------------------------------------------------------------ the screen
  function header() {
    const st = AWR.state;
    const sel = h('select', { id: 'ap-select', 'aria-label': t('airport.select') }, AWR.AIRPORTS.map((i) => h('option', { value: i, text: AWR.apOption(i), selected: i === st.ap ? true : null })));
    sel.value = st.ap;
    sel.addEventListener('change', () => AWR.setState({ ap: sel.value }));
    const step = (dir) => () => AWR.setState({ ap: AWR.AIRPORTS[(AWR.AIRPORTS.indexOf(st.ap) + dir + AWR.AIRPORTS.length) % AWR.AIRPORTS.length] });
    const riskBtn = (r) => h('button', { type: 'button', class: 'seg' + (st.risk === r ? ' on' : ''), 'aria-pressed': st.risk === r ? 'true' : 'false', text: t('risk.' + r), onclick: () => AWR.setState({ risk: r }) });
    return h('div', { class: 'ap-head' }, h('button', { type: 'button', class: 'step', 'aria-label': '‹', text: '‹', onclick: step(-1) }), sel,
      h('button', { type: 'button', class: 'step', 'aria-label': '›', text: '›', onclick: step(1) }),
      h('div', { class: 'segs', role: 'group', 'aria-label': t('airport.select') }, riskBtn('wind'), riskBtn('fog')));
  }

  /** The event in plain words, with its code small and its exact definition (what was measured) on hover. */
  function eventEl(cv) {
    return h('p', { class: 'event', title: cv.cell ? AWR.measuredText(cv.cell.measured) : null },
      h('b', { text: t('airport.event.' + cv.risk) }), AWR.publicCopy() ? null : h('span', { class: 'event-code', text: cv.block.event_id })); // no internal identifier on a public copy
  }

  function readoutEl(cv) {
    const { idx, lead } = atHour(cv);
    const p = idx < 0 ? null : cv.block.p[cv.arm][idx];
    const c = idx < 0 ? null : (cv.block.p.C || [])[idx];
    const xClim = p !== null && c ? p / c : null;
    const day = Math.floor(AWR.state.h / 24); // the valid day of the hour shown: +72 h is the first hour of day 3, which has no daily file (no daily line, never the one of day 2)
    // besides the number: the hours of highest risk, the expected peak against the limit (uncorrected members) and the words for the climatology
    const extra = AWR.dayLines(cv, day, idx).map((l) => h('p', { class: 'xl' + (l.cls ? ' ' + l.cls : ''), title: l.title }, l.text, l.tag ? h('span', { class: 'xtag', text: l.tag, title: l.title }) : null));
    return h('div', { class: 'readout', 'data-p': p === null ? '' : String(p) }, bigTile(cv, p, xClim),
      h('div', { class: 'ro-text' }, h('p', { text: idx < 0 ? t('slider.no_product') : t('slider.value', { h: lead, time: AWR.fmtValid(AWR.day().init_time, lead, AWR.state.lang) }) }),
        // an hour outside the window the wind model covers at this airport: said in words, not as two dashes
        idx >= 0 && p === null && cv.risk === 'wind' ? h('p', { class: 'muted no-hour', text: t('airport.no_hour', { time: String((AWR.day().valid_times || [])[idx] || '').slice(11, 16) || '' }) }) : null,
        ...extra));
  }

  /** The seal of the model shown, next to the value (not in a tooltip): its icon and plain headline, e.g. «Worse than climatology in the test». */
  function valueSealEl(cv) {
    const st = AWR.verifStatus(cv);
    const headline = headlineKey(cv, st);
    return h('div', { class: `value-seal vs-${st.cls}`, 'data-seal': st.cls },
      h('span', { class: `vs vs-${st.cls}`, 'aria-hidden': 'true', text: st.icon }),
      h('span', { class: 'vs-title', text: t(headline) }),
      h('span', { class: 'muted small', text: ' · ' + t('arm.shown', { arm: AWR.armName(AWR.state.ap, cv.risk, cv.arm) }) }));
  }

  /**
   * One click between the model the sealed rule serves and its alternative (wind): the buttons say which is which, and under the alternative the label
   * derived from the seal of its own hash (``AWR.altKind``): «post hoc: better in the closed test, not verified blind» only where the closed test shows B
   * better than A0, else «post hoc alternative, not verified blind».  Where the alternative is the previous model A0 it is only for comparison.
   */
  function modelToggleEl(cv) {
    const alt = AWR.altArm(AWR.state.ap, cv.risk);
    const def = AWR.shownArm(cv.block); // the arm the page opens on (the new model B in the saved example)
    if (!alt) return null;
    const row = AWR.switchRow(AWR.state.ap, cv.risk);
    const served = row ? row.served_by_rule : def; // the tag «sealed rule» goes on the arm the rule serves, which is not always the default (LEMD fog)
    const onAlt = cv.arm === alt;
    const kind = AWR.altKind(AWR.state.ap, cv.risk, alt);
    const nameOf = (arm) => (arm === 'B' ? t(cv.risk === 'fog' ? 'alt.n7' : 'alt.v5') : AWR.armName(AWR.state.ap, cv.risk, arm));
    const btn = (arm, on, tag) => h('button', { type: 'button', class: 'seg' + (on ? ' on' : ''), 'aria-pressed': on ? 'true' : 'false', 'data-arm': arm,
      text: nameOf(arm) + (tag ? ' · ' + tag : ''), onclick: () => AWR.setState({ model: arm === alt ? 'alt' : 'default' }) });
    return h('div', { class: 'model-toggle', role: 'group', 'aria-label': t('alt.group') },
      h('div', { class: 'segs' }, btn(def, !onAlt, def === served ? t('alt.sealed_rule') : null), btn(alt, onAlt, alt === served ? t('alt.sealed_rule') : null)),
      h('p', { class: 'alt-label small', 'data-alt': kind, text: t('alt.' + kind) }));
  }

  function paintSketch(cv) {
    const colB = ui.slots.b;
    colB.replaceChildren();
    const w = windAt(cv);
    if (w) {
      colB.appendChild(h('div', { class: 'windrow' }, barbSvg(w.speed, w.dir, 96),
        h('div', {}, h('p', { text: t('airport.wind_arrow', { speed: AWR.num(w.speed, 0), dir: AWR.num(w.dir, 0) }) }), h('p', { class: 'muted small', text: t('airport.barb') }))));
      const tb = endsTable(cv);
      if (tb) colB.appendChild(tb);
    }
    colB.appendChild(h('details', { class: 'howto' }, h('summary', { text: t('airport.sketch') }), sketch(cv)));
  }

  function paint(onlyHour) {
    const st = AWR.state;
    const cv = AWR.cellView(st.ap, st.risk);
    ui.cv = cv;
    const a = AWR.day().airports[st.ap];
    const colA = ui.slots.a, colC = ui.slots.c;
    if (onlyHour && cv && st.risk === 'wind' && ui.chart) { // the slider moved: the chart stays, so that a drag on it goes on
      const next = readoutEl(cv);
      const prevP = ui.readout.dataset.p === '' ? null : Number(ui.readout.dataset.p);
      ui.readout.replaceWith(next);
      ui.readout = next;
      const nowP = next.dataset.p === '' ? null : Number(next.dataset.p);
      if (AWR.motion) AWR.motion.count(next.querySelector('.t-p'), prevP, nowP, (v) => AWR.pct(v));
      ui.chart.place();
      paintSketch(cv);
      refreshMap();
      refreshFx();
      return;
    }
    colA.replaceChildren();
    ui.chart = null;
    ui.readout = null;
    let legendShown = true;
    if (!cv) {
      legendShown = false;
      const reason = a && a.status === 'no_data' ? a.reason : t('app.not_in_manifest');
      colA.appendChild(h('p', { class: 'nodata-msg', role: 'status', text: `${t('app.no_data')}: ${reason || t('app.not_in_manifest')}` }));
    } else if (st.risk === 'wind') {
      const c2 = curves(cv);
      ui.chart = c2;
      ui.readout = readoutEl(cv);
      colA.appendChild(eventEl(cv));
      colA.appendChild(ui.readout);
      colA.appendChild(valueSealEl(cv));
      const tog = modelToggleEl(cv);
      if (tog) colA.appendChild(tog);
      if (AWR.staticModelNote()) colA.appendChild(AWR.staticModelNote());
      colA.appendChild(h('h3', { text: t('airport.curves') }));
      colA.appendChild(c2.svg);
      colA.appendChild(legendRow(cv));
    } else {
      colA.appendChild(eventEl(cv));
      colA.appendChild(fogPanel(cv));
      colA.appendChild(valueSealEl(cv));
      const togFog = modelToggleEl(cv);
      if (togFog) colA.appendChild(togFog);
      if (AWR.staticModelNote()) colA.appendChild(AWR.staticModelNote());
      fillPreviousNights(st.ap, ui.gen);
    }
    // labels of this airport and risk
    const cls = cv ? AWR.modelClassOf(st.ap, st.risk, cv.arm) : 'a0';
    const ids = labelIds(st.risk, st.ap, cls);
    colA.appendChild(h('ul', { class: 'labels' }, modelNote(cv, cls, st.risk), ids.filter((i) => i !== 'runway_sketch').map((i) => h('li', { text: t('label.' + i) }))));
    paintSketch(cv);
    colC.replaceChildren(sealPanel(cv));
    refreshMap();
    refreshFx();
  }

  AWR.airportMap = () => (ui && ui.map) || null; // for tests and screenshots

  AWR.registerScreen('airport', {
    render(view) {
      ui = { view, gen: (ui ? ui.gen : 0) + 1, map: null, cv: null, slots: {}, chart: null, readout: null };
      const a = h('section', { class: 'col-a' }), b = h('section', { class: 'col-b' }), c = h('section', { class: 'col-c' });
      const mapBox = h('div', { class: 'mapbox' });
      const attrib = h('div', { class: 'attrib-slot' });
      ui.slots = { a, b, c, attrib, mapBox };
      view.appendChild(h('div', { class: 'airport' }, header(), h('div', { class: 'ap-cols' }, h('div', { class: 'col-left' }, mapBox, b), h('div', { class: 'col-right' }, a, c))));
      ui.cv = AWR.cellView(AWR.state.ap, AWR.state.risk);
      buildMap(mapBox);
      paint();
      if (AWR.motion) AWR.motion.enter([ui.slots.a, ui.slots.c, ui.slots.b], { y: 10, amount: 0.25 });
    },
    update(view, changed) {
      if (!ui) return;
      if (changed.includes('ap') || changed.includes('risk')) {
        ui.gen += 1;
        const keepMap = !changed.includes('ap') && ui.map;
        if (!keepMap && ui.map) { destroyFx(); try { ui.map.remove(); } catch (e) { /* gone */ } ui.map = null; }
        const wrap = view.querySelector('.ap-head');
        if (wrap) wrap.replaceWith(header());
        ui.cv = AWR.cellView(AWR.state.ap, AWR.state.risk);
        if (!keepMap) buildMap(ui.slots.mapBox);
      }
      paint(changed.length > 0 && changed.every((k) => k === 'h'));
    },
    destroy() {
      if (ui && ui.map) { destroyFx(); try { ui.map.remove(); } catch (e) { /* gone */ } }
      ui = null;
    },
  });
})(typeof window !== 'undefined' ? window : globalThis);
