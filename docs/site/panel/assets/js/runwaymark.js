/* Panel maps: the runway mark of an airport (runways to scale in a disc, a risk ring, a ground-wind arrow) and the offline land.
 * Pure half: ``node --test tests/js/runwaymark.test.js``.  Nothing is invented: runways from ``static/runways``, wind and probabilities as the map read them;
 * the arrow points where the wind GOES; no value, nothing drawn. */
(function (root) {
  'use strict';
  const AWR = root.AWR;
  if (!AWR) return;
  const R = (AWR.runwaymark = AWR.runwaymark || {});
  const rad = (d) => (d * Math.PI) / 180;
  const wrap = (d) => (((d % 360) + 360) % 360);

  // =================================================================== pure
  /** Smallest strip (px) and the gap between parallel strips. */
  R.MIN_STRIP = 3;
  R.PARALLEL_GAP = 5.2;
  /** The disc is 64 px on a desktop and 46 px on a phone (the map is narrower than this width). */
  R.sizeFor = (mapWidth) => (mapWidth < 520 ? 46 : mapWidth < 760 ? 56 : 64);
  /** Thickest ring (px) of a disc of ``size``. */
  R.ringMax = (size) => Math.round(size * 0.075 * 10) / 10;

  /** The runways inside a disc of ``size`` px: strips between the true thresholds (north up) scaled to fit, at least 3 px wide, parallel ones kept apart. ``{scale, inner, strips: [{ax, ay, bx, by, w, len, a, b, brg}]}``, y down from the centre. */
  R.layout = function (pairs, size, opts) {
    const o = Object.assign({ minW: R.MIN_STRIP, gap: R.PARALLEL_GAP }, opts);
    const inner = o.inner || size / 2 - R.ringMax(size) - 2.5;
    const segs = [];
    for (const pr of pairs || []) {
      if (pr.length === 2) segs.push({ a: pr[0], b: pr[1] });
      else if (pr.length === 1 && Number.isFinite(pr[0].len)) { // a lone end: the strip runs from it along its heading, as long as the file says
        const e = pr[0], v = { x: Math.sin(rad(e.brg)), y: Math.cos(rad(e.brg)) };
        const q = AWR.localXY(e.lat, e.lon, e.lat, e.lon);
        segs.push({ a: e, b: Object.assign({}, e, { _x: q.x + v.x * e.len, _y: q.y + v.y * e.len }) });
      }
    }
    if (!segs.length) return { scale: 0, inner, strips: [] };
    const all = segs.flatMap((s) => [s.a, s.b]);
    const lat0 = all.reduce((t, e) => t + e.lat, 0) / all.length, lon0 = all.reduce((t, e) => t + e.lon, 0) / all.length;
    const xy = (e) => (e._x !== undefined ? { x: e._x, y: e._y } : AWR.localXY(e.lat, e.lon, lat0, lon0));
    const pts = segs.map((s) => ({ s, p: xy(s.a), q: xy(s.b) }));
    const xs = pts.flatMap((t) => [t.p.x, t.q.x]), ys = pts.flatMap((t) => [t.p.y, t.q.y]);
    const cx = (Math.max(...xs) + Math.min(...xs)) / 2, cy = (Math.max(...ys) + Math.min(...ys)) / 2;
    const far = Math.max(...pts.flatMap((t) => [Math.hypot(t.p.x - cx, t.p.y - cy), Math.hypot(t.q.x - cx, t.q.y - cy)]), 50);
    const scale = inner / far;
    const strips = pts.map((t) => ({
      ax: (t.p.x - cx) * scale, ay: -(t.p.y - cy) * scale, bx: (t.q.x - cx) * scale, by: -(t.q.y - cy) * scale,
      w: Math.max(o.minW, (t.s.a.w || t.s.b.w || 0) * scale), len: Math.hypot(t.q.x - t.p.x, t.q.y - t.p.y) * scale,
      a: t.s.a.d, b: t.s.b.d, brg: t.s.a.brg,
    }));
    // parallel strips too close to tell apart: spread them across their axis
    for (let pass = 0; pass < 3; pass++) {
      for (let i = 0; i < strips.length; i++) for (let j = i + 1; j < strips.length; j++) {
        const A = strips[i], B = strips[j];
        const ha = Math.atan2(A.by - A.ay, A.bx - A.ax), hb = Math.atan2(B.by - B.ay, B.bx - B.ax);
        let dh = Math.abs(((ha - hb) * 180) / Math.PI) % 180; dh = Math.min(dh, 180 - dh);
        if (dh > 10) continue;
        const n = { x: -Math.sin(ha), y: Math.cos(ha) };
        const sep = ((B.ax + B.bx) / 2 - (A.ax + A.bx) / 2) * n.x + ((B.ay + B.by) / 2 - (A.ay + A.by) / 2) * n.y;
        if (Math.abs(sep) >= o.gap) continue;
        const push = (o.gap - Math.abs(sep)) / 2 * (sep >= 0 ? 1 : -1);
        A.ax -= n.x * push; A.bx -= n.x * push; A.ay -= n.y * push; A.by -= n.y * push;
        B.ax += n.x * push; B.bx += n.x * push; B.ay += n.y * push; B.by += n.y * push;
      }
    }
    return { scale, inner, strips };
  };

  /** The three steps of the ground-wind arrow: under 10 kt, 10 to 20 kt, over 20 kt (``step`` 1, 2, 3); no value, no arrow (``null``). */
  R.windStep = function (kt) {
    if (!Number.isFinite(kt) || kt < 0) return null;
    return kt < 10 ? 1 : kt <= 20 ? 2 : 3;
  };
  /** The arrow of one airport: ``toward`` is where the wind GOES (the opposite of «from»); ``len`` and ``width`` in px of a disc of ``size``. */
  R.windArrow = function (dirFrom, kt, size) {
    const step = R.windStep(kt);
    if (step === null || !Number.isFinite(dirFrom)) return null;
    const k = (size || 64) / 64;
    return { step, toward: wrap(dirFrom + 180), len: [0, 0.36, 0.62, 0.9][step] * (size || 64), width: [0, 1.7, 2.6, 3.6][step] * Math.max(0.8, k) };
  };
  /** Thickness of the risk ring: 2 px at no risk, up to the thickest at 60 % or more (the same scale as the halo it replaces). */
  R.ringWidth = function (p, size) {
    const max = R.ringMax(size || 64), min = Math.min(2, max);
    if (!Number.isFinite(p)) return min;
    return min + (max - min) * Math.min(1, Math.max(0, p / 0.6));
  };

  /** Land polygons from the clipped coastline: closed rings are islands; an open line is closed along the border of ``box`` keeping the land on its left. */
  R.landPolygons = function (coast, box) {
    const [x0, y0, x1, y1] = box, out = [];
    const onEdge = (p) => { // the edge a point is closest to, and its position along the perimeter (counter-clockwise from the lower-left corner)
      const d = [Math.abs(p[1] - y0), Math.abs(p[0] - x1), Math.abs(p[1] - y1), Math.abs(p[0] - x0)];
      const e = d.indexOf(Math.min(...d));
      const W = x1 - x0, H = y1 - y0;
      const t = e === 0 ? (p[0] - x0) : e === 1 ? W + (p[1] - y0) : e === 2 ? W + H + (x1 - p[0]) : 2 * W + H + (y1 - p[1]);
      return { e, t: Math.max(0, Math.min(2 * (W + H), t)) };
    };
    const corners = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]];
    const W = x1 - x0, H = y1 - y0, P = 2 * (W + H), cornerT = [0, W, W + H, 2 * W + H];
    for (const f of (coast && coast.features) || []) {
      const c = f.geometry && f.geometry.coordinates;
      if (!c || c.length < 3) continue;
      const a = c[0], b = c[c.length - 1];
      if (a[0] === b[0] && a[1] === b[1]) { out.push(c); continue; }
      const s = onEdge(a), e = onEdge(b);
      const ring = c.slice();
      const span = (s.t - e.t + P) % P || P; // walk counter-clockwise from the end back to the start
      for (let k = 0; k < 4; k++) { // the corners passed on the way, in order
        const rel = (cornerT[k] - e.t + P) % P;
        if (rel > 1e-9 && rel < span) ring.push({ rel, p: corners[k] });
      }
      const walk = ring.filter((q) => !Array.isArray(q)).sort((p, q) => p.rel - q.rel).map((q) => q.p);
      out.push(ring.filter((q) => Array.isArray(q)).concat(walk, [c[0]]));
    }
    return { type: 'FeatureCollection', features: out.map((r) => ({ type: 'Feature', properties: {}, geometry: { type: 'Polygon', coordinates: [r] } })) };
  };

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = R;
    return; // node: the pure half only
  }

  // =================================================================== browser
  const NS = 'http://www.w3.org/2000/svg';
  const svgEl = (tag, attrs, ...kids) => {
    const el = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null) el.setAttribute(k, String(v));
    for (const k of kids.flat()) if (k) el.appendChild(k);
    return el;
  };
  const f1 = (v) => (Math.round(v * 10) / 10).toString();

  /** The shape of a class inside a chip of radius ``r`` (circle, triangle, square or dash: the panel's code), drawn dark on the colour. */
  function glyph(cls, r) {
    const s = r * 0.52;
    if (cls === 'amber') return svgEl('path', { class: 'gl', d: `M0 ${f1(-s)} L${f1(s * 1.05)} ${f1(s * 0.8)} L${f1(-s * 1.05)} ${f1(s * 0.8)} Z` });
    if (cls === 'red') return svgEl('rect', { class: 'gl', x: f1(-s * 0.85), y: f1(-s * 0.85), width: f1(s * 1.7), height: f1(s * 1.7) });
    if (cls === 'none') return svgEl('rect', { class: 'gl', x: f1(-s), y: f1(-s * 0.2), width: f1(2 * s), height: f1(s * 0.4) });
    return svgEl('circle', { class: 'gl', cx: 0, cy: 0, r: f1(s * 0.9) });
  }

  /** One mark as an SVG: ``{svg, set({ring: {cls, p, color}, fog: {cls, p, color} | null, wind: {dir, kt} | null})}``. */
  R.disc = function (pairs, size) {
    const lay = R.layout(pairs, size), r = size / 2;
    const svg = svgEl('svg', { class: 'disc', width: size, height: size, viewBox: `${-r} ${-r} ${size} ${size}`, 'aria-hidden': 'true' });
    svg.appendChild(svgEl('circle', { class: 'bg', r: f1(r - 0.5) }));
    const rw = svgEl('g', { class: 'rw' });
    for (const s of lay.strips) {
      const p = { x1: f1(s.ax), y1: f1(s.ay), x2: f1(s.bx), y2: f1(s.by) };
      rw.appendChild(svgEl('line', Object.assign({ class: 'case', 'stroke-width': f1(s.w + 1.6) }, p)));
      rw.appendChild(svgEl('line', Object.assign({ class: 'strip', 'stroke-width': f1(s.w) }, p)));
      if (s.len >= 20) rw.appendChild(svgEl('line', Object.assign({ class: 'dash', 'stroke-width': '0.9', 'stroke-dasharray': '2.6 2.4' }, p)));
    }
    svg.appendChild(rw);
    const ring = svgEl('circle', { class: 'ring', r: f1(r - 1), fill: 'none' });
    svg.appendChild(ring);
    const wind = svgEl('g', { class: 'wind' });
    svg.appendChild(wind);
    const chipR = size >= 60 ? 7.2 : 6.2;
    const pip = svgEl('g', { class: 'chip pip', transform: `translate(0 ${f1(-(r - 1))})` });
    const fog = svgEl('g', { class: 'chip fogmark', transform: `translate(${f1(Math.sin(rad(135)) * (r - 1))} ${f1(-Math.cos(rad(135)) * (r - 1))})` });
    svg.append(pip, fog);
    return {
      svg, layout: lay,
      set(st) {
        const rg = st.ring || { cls: 'none', p: null, color: '#7d8995' };
        const wdt = R.ringWidth(rg.p, size);
        ring.setAttribute('stroke', rg.color); ring.setAttribute('stroke-width', f1(wdt)); ring.setAttribute('r', f1(r - 0.5 - wdt / 2));
        ring.setAttribute('class', 'ring sem-' + rg.cls);
        pip.replaceChildren(svgEl('circle', { class: 'cp sem-' + rg.cls, r: chipR, fill: rg.color }), glyph(rg.cls, chipR));
        fog.replaceChildren();
        if (st.fog) fog.append(svgEl('circle', { class: 'cp sem-' + st.fog.cls, r: chipR - 1.4, fill: st.fog.color }), glyph(st.fog.cls, chipR - 1.4),
          svgEl('path', { class: 'fl', d: `M${f1(-(chipR + 1))} ${f1(chipR + 3)} h${f1(2 * (chipR + 1))}` }));
        wind.replaceChildren();
        const a = st.wind ? R.windArrow(st.wind.dir, st.wind.kt, size) : null;
        if (a) {
          const L = a.len / 2, hd = 3 + a.step * 1.7;
          const d = `M0 ${f1(L)} L0 ${f1(-L)}`, head = `M${f1(-hd)} ${f1(-L + hd * 1.5)} L0 ${f1(-L - 0.5)} L${f1(hd)} ${f1(-L + hd * 1.5)} Z`;
          wind.appendChild(svgEl('g', { transform: `rotate(${f1(a.toward)})` },
            svgEl('g', { class: 'slide step' + a.step },
              svgEl('path', { class: 'wcase', d, 'stroke-width': f1(a.width + 2.6) }), svgEl('path', { class: 'wcase hd', d: head }),
              svgEl('path', { class: 'wl', d, 'stroke-width': f1(a.width) }), svgEl('path', { class: 'wl hd', d: head }))));
        }
      },
    };
  };
})(typeof window !== 'undefined' ? window : globalThis);
