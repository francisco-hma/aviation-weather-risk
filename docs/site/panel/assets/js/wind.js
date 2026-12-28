/* Phase 7 panel, task T11 (second round): wind that moves.
 *
 * Particles with trails over the ensemble-mean wind (u, v in knots) of one flight level, like a wind map.  Nothing is made up: the
 * field is the one in ``days/D/upper`` (``upper_display.wind_layers``: only the flight levels of the CAT table, FL240 to FL450), bilinear in
 * space and linear in time between the two leads that bracket the slider hour (when they are 6 h apart or less).  Below FL240 there is no
 * wind and nothing is drawn.
 *
 * Pure half first (field of an hour, bilinear sample, tail wind; ``node --test tests/js/route.test.js``), then the particle engine:
 * a plain 2-D canvas laid over the map (a MapLibre custom layer would repaint the map every frame, and the map could never be "idle"
 * for a screenshot or a test).  Particles live in Web-Mercator world coordinates, so they stay on the ground when the map moves; the
 * canvas is projected with the map's centre and zoom (no rotation and no pitch on these maps).  Works from ``file://``.
 * With ``prefers-reduced-motion`` the screens draw wind barbs instead; this engine is then never started.
 */
(function (root) {
  'use strict';
  const AWR = (root.AWR = root.AWR || {});
  const W = (AWR.wind = AWR.wind || {});

  const KT_MS = 0.514444; // knots to m/s
  const EARTH_CIRC = 40075016.686; // metres around the equator
  const MAX_GAP_H = 6; // two leads further apart than this are not blended: the nearest one is used (within 3 h) or nothing
  const NEAREST_H = 3;
  const MIN_FL = 240; // the lowest flight level with wind in the file

  // =================================================================== pure: the field of an hour
  /** The flight levels that have wind in the file, ascending. */
  function levels(upper) {
    return [...new Set(((upper && upper.winds) || []).map((w) => w.level))].sort((a, b) => a - b);
  }

  const decoded = new WeakMap();
  function decode(upper, w) {
    let d = decoded.get(w);
    if (!d) {
      d = { u: AWR.decodeSigned(w.u, upper.domain.nlat, upper.domain.nlon), v: AWR.decodeSigned(w.v, upper.domain.nlat, upper.domain.nlon) };
      decoded.set(w, d);
    }
    return d;
  }

  /**
   * The wind of flight level ``level`` at slider hour ``h``: ``{domain, level, u, v, leads: [lo, hi], key}`` (Float32Arrays of knots, row 0
   * the northern row; NaN where there is no data), or ``null`` when the file has no wind at that exact level or no lead near ``h``.
   * Between two leads at most 6 h apart the field is the linear blend of both (so the jet moves hour by hour); otherwise the nearest
   * lead within 3 h.  Never extrapolated, never taken from another level.
   */
  function fieldAt(upper, level, h) {
    const ws = ((upper && upper.winds) || []).filter((w) => w.level === level).sort((a, b) => a.lead_h - b.lead_h);
    if (!ws.length) return null;
    let lo = null, hi = null;
    for (const w of ws) { if (w.lead_h <= h) lo = w; if (w.lead_h >= h && !hi) hi = w; }
    let a = null, b = null, f = 0;
    if (lo && hi && lo !== hi && hi.lead_h - lo.lead_h <= MAX_GAP_H) { a = lo; b = hi; f = (h - lo.lead_h) / (hi.lead_h - lo.lead_h); }
    else {
      const near = [lo, hi].filter(Boolean).sort((p, q) => Math.abs(p.lead_h - h) - Math.abs(q.lead_h - h) || p.lead_h - q.lead_h)[0];
      if (!near || Math.abs(near.lead_h - h) > NEAREST_H) return null;
      a = near; b = near;
    }
    const da = decode(upper, a), db = decode(upper, b);
    let u = da.u, v = da.v;
    if (a !== b) {
      u = new Float32Array(da.u.length); v = new Float32Array(da.v.length);
      for (let i = 0; i < u.length; i++) { u[i] = da.u[i] + (db.u[i] - da.u[i]) * f; v[i] = da.v[i] + (db.v[i] - da.v[i]) * f; }
    }
    return { domain: upper.domain, level, u, v, leads: [a.lead_h, b.lead_h], key: `${level}|${a.lead_h}|${b.lead_h}|${f.toFixed(3)}` };
  }

  /**
   * Bilinear sample at (lat, lon): writes ``out[0] = u``, ``out[1] = v`` (knots) and returns ``true``; ``false`` outside the grid or where
   * a corner has no data.
   */
  function sample(field, lat, lon, out) {
    const d = field.domain;
    const gi = (d.lat_max - lat) / d.step, gj = (lon - d.lon_min) / d.step;
    if (!(gi >= 0 && gi <= d.nlat - 1 && gj >= 0 && gj <= d.nlon - 1)) return false;
    const i0 = Math.min(d.nlat - 2, Math.floor(gi)), j0 = Math.min(d.nlon - 2, Math.floor(gj));
    const fi = gi - i0, fj = gj - j0;
    const k = i0 * d.nlon + j0, k2 = k + d.nlon;
    const w00 = (1 - fi) * (1 - fj), w01 = (1 - fi) * fj, w10 = fi * (1 - fj), w11 = fi * fj;
    const u = field.u[k] * w00 + field.u[k + 1] * w01 + field.u[k2] * w10 + field.u[k2 + 1] * w11;
    const v = field.v[k] * w00 + field.v[k + 1] * w01 + field.v[k2] * w10 + field.v[k2 + 1] * w11;
    if (u !== u || v !== v) return false;
    out[0] = u; out[1] = v;
    return true;
  }

  /** Wind component along a course (degrees from north): positive is a tail wind, negative a head wind (kt). */
  function alongCourse(u, v, courseDeg) {
    const c = (courseDeg * Math.PI) / 180;
    return u * Math.sin(c) + v * Math.cos(c);
  }

  /** One ramp for the speed of the wind aloft, dim blue to pale cyan to white (not the colours of the risks); the lower edge of each bin in kt. */
  const BINS = [0, 20, 40, 60, 80, 110];
  const RAMP = ['#3d63a6', '#4f8fd6', '#6fbff0', '#9fe3ff', '#d6f6ff', '#ffffff'];
  /** The bin of a speed (kt). */
  const binOf = (kt) => { let b = BINS.length - 1; while (b > 0 && kt < BINS[b]) b--; return b; };

  Object.assign(W, { BINS, RAMP, binOf, KT_MS, EARTH_CIRC, MAX_GAP_H, NEAREST_H, MIN_FL, levels, fieldAt, sample, alongCourse });

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = W;
    return; // node: the pure half only
  }

  // =================================================================== browser: the particles
  const reduced = () => !!(root.matchMedia && root.matchMedia('(prefers-reduced-motion: reduce)').matches);
  W.reduced = reduced;

  const SIM_RATE = 6000; // simulated seconds of wind per real second (the jet moves 1.5 h of air per second)
  const EDGE_DEG = 2; // degrees over which the wind fades out at the border of the domain
  const BIN_ALPHA = [0.2, 0.3, 0.45, 0.6, 0.78, 0.92];
  const BIN_WIDTH = [0.9, 1.0, 1.2, 1.4, 1.6, 1.9];
  const BOLD_ALPHA = [0.3, 0.36, 0.44, 0.52, 0.6, 0.68];
  const BOLD_WIDTH = [1.2, 1.3, 1.4, 1.5, 1.6, 1.7];
  const RAMP_SHARE = 0.24; // the Summary map: few and fine streaks, the wind is the background and the airports are what is read
  const mercY = (lat) => (1 - Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360)) / Math.PI) / 2;
  const latOfY = (my) => (Math.atan(Math.sinh(Math.PI * (1 - 2 * my))) * 180) / Math.PI;

  const hexRgb = (c) => { const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(String(c).trim()); return m ? [1, 2, 3].map((i) => parseInt(m[i], 16)) : [230, 237, 243]; };

  /**
   * ``attach(map, opts)``: a canvas over ``map``'s container with the particles; returns ``{setField(field), destroy()}``.
   * ``opts.color`` is the colour of the streaks (a design token, read by the caller).  ``setField(null)`` stops and clears.
   */
  W.attach = function (map, opts) {
    const o = opts || {};
    const host = map.getContainer();
    const canvas = document.createElement('canvas');
    canvas.className = 'up-wind';
    canvas.setAttribute('aria-hidden', 'true');
    host.appendChild(canvas);
    const ctx = canvas.getContext('2d');
    const rgb = hexRgb(o.color || '#e6edf3');
    const ramp = o.ramp ? o.ramp.map(hexRgb) : null; // one colour per speed bin (the Summary map), else the single colour
    const tau = o.tau || 0.3; // seconds a trail takes to fade: the same at any frame rate
    const A = ramp ? BOLD_ALPHA : BIN_ALPHA, Wd = ramp ? BOLD_WIDTH : BIN_WIDTH;
    const state = { load: 1, ema: 16, flip: 0, visible: true, cur: null, prev: null, mix: 1, raf: 0, last: 0, w: 0, h: 0, dpr: 1, n: 0, mx: null, my: null, age: null, tween: null, dead: false };
    const out = [0, 0], out2 = [0, 0];

    function resize() {
      const r = host.getBoundingClientRect();
      state.dpr = Math.min(2, root.devicePixelRatio || 1);
      state.w = Math.max(1, Math.round(r.width)); state.h = Math.max(1, Math.round(r.height));
      canvas.width = Math.round(state.w * state.dpr); canvas.height = Math.round(state.h * state.dpr);
      canvas.style.width = state.w + 'px'; canvas.style.height = state.h + 'px';
      ctx.setTransform(state.dpr, 0, 0, state.dpr, 0, 0);
      const n = Math.round(Math.min(5000, Math.max(1500, (state.w * state.h) / 420)));
      if (n !== state.n) {
        state.n = n; state.mx = new Float64Array(n); state.my = new Float64Array(n); state.age = new Int16Array(n);
        for (let i = 0; i < n; i++) respawn(i, true);
      }
    }

    function view() {
      const c = map.getCenter(), z = map.getZoom();
      return { ws: 512 * 2 ** z, cmx: (c.lng + 180) / 360, cmy: mercY(c.lat) };
    }

    function windAt(lat, lon, o2) {
      if (!state.cur) return false;
      if (!sample(state.cur, lat, lon, o2)) return false;
      if (state.prev && state.mix < 1) {
        if (!sample(state.prev, lat, lon, out2)) return true; // the old field did not cover it: the new one alone
        o2[0] = out2[0] + (o2[0] - out2[0]) * state.mix; o2[1] = out2[1] + (o2[1] - out2[1]) * state.mix;
      }
      return true;
    }

    /** 0 at the border of the grid to 1 at 2 deg inside it (smoothstep): the edge of the domain fades out instead of ending in a box. */
    function edge(lat, lon) {
      const d = state.cur.domain;
      const e = Math.min(lat - (d.lat_max - (d.nlat - 1) * d.step), d.lat_max - lat, lon - d.lon_min, d.lon_min + (d.nlon - 1) * d.step - lon);
      const t = Math.min(1, Math.max(0, e / EDGE_DEG));
      return t * t * (3 - 2 * t);
    }

    function respawn(i, anywhere) {
      const vw = view();
      for (let t = 0; t < 4; t++) {
        const sx = Math.random() * state.w, sy = Math.random() * state.h;
        const mx = vw.cmx + (sx - state.w / 2) / vw.ws, my = vw.cmy + (sy - state.h / 2) / vw.ws;
        state.mx[i] = mx; state.my[i] = my;
        if (!state.cur) break;
        const la = latOfY(my), lo = mx * 360 - 180;
        if (windAt(la, lo, out) && Math.random() < edge(la, lo)) break; // few particles are born near the border
      }
      state.age[i] = anywhere ? Math.floor(Math.random() * 90) : 0;
    }

    function clear() { ctx.clearRect(0, 0, state.w, state.h); }

    function frame(now) {
      state.raf = 0;
      if (state.dead || !state.cur) return;
      state.raf = root.requestAnimationFrame(frame);
      if (document.hidden) return;
      const dt = Math.min(0.1, state.last ? (now - state.last) / 1000 : 0.016);
      if (!state.visible || (map.isMoving && map.isMoving())) { state.last = now; return; } // nothing is drawn while the camera moves (the trails would only smear)
      // 30 frames a second on a phone (every other frame); and if frames take long (software rendering, a weak machine) the number of particles goes down
      if (state.slow && (state.flip ^= 1)) return;
      state.last = now;
      state.ema += (dt * 1000 - state.ema) * 0.1;
      if (state.ema > 40) state.load = Math.max(0.55, state.load * 0.97); else if (state.ema < 22) state.load = Math.min(1, state.load * 1.01);
      const vw = view();
      // fade the old streaks, then add the new segments
      ctx.globalCompositeOperation = 'destination-out';
      ctx.fillStyle = `rgba(0,0,0,${(1 - Math.exp(-dt / tau)).toFixed(4)})`;
      ctx.fillRect(0, 0, state.w, state.h);
      ctx.globalCompositeOperation = 'source-over';
      const paths = BINS.map(() => new Path2D());
      const T = SIM_RATE * dt;
      // fewer and fainter particles at low zoom, so that the labels of the base map stay readable; the jet still shows (it is the fast ones)
      const zf = Math.min(1, Math.max(0.4, (map.getZoom() - 3.5) / 2.5));
      const alphaMul = 0.6 + 0.4 * zf;
      const n = Math.round(state.n * zf * state.load * (ramp ? RAMP_SHARE : 1));
      for (let i = 0; i < n; i++) {
        const mx = state.mx[i], my = state.my[i];
        const lat = latOfY(my), lon = mx * 360 - 180;
        if (!windAt(lat, lon, out) || state.age[i] > 110) { respawn(i, false); continue; }
        const kt = Math.hypot(out[0], out[1]);
        const k = (T * KT_MS) / EARTH_CIRC / Math.cos((lat * Math.PI) / 180);
        const nmx = mx + out[0] * k, nmy = my - out[1] * k;
        const x0 = (mx - vw.cmx) * vw.ws + state.w / 2, y0 = (my - vw.cmy) * vw.ws + state.h / 2;
        const x1 = (nmx - vw.cmx) * vw.ws + state.w / 2, y1 = (nmy - vw.cmy) * vw.ws + state.h / 2;
        if (x1 < -20 || x1 > state.w + 20 || y1 < -20 || y1 > state.h + 20) { respawn(i, false); continue; }
        const b = binOf(kt);
        if (Math.random() < edge(lat, lon) * (kt < 15 ? zf : 1)) { paths[b].moveTo(x0, y0); paths[b].lineTo(x1, y1); } // slow wind thins out first
        state.mx[i] = nmx; state.my[i] = nmy; state.age[i]++;
      }
      ctx.lineCap = 'round';
      for (let b = 0; b < BINS.length; b++) {
        const c = ramp ? ramp[b] : rgb;
        ctx.strokeStyle = `rgba(${c[0]},${c[1]},${c[2]},${Math.min(1, A[b] * alphaMul).toFixed(3)})`;
        ctx.lineWidth = Wd[b];
        ctx.stroke(paths[b]);
      }
    }

    function start() { if (!state.raf && state.cur && !state.dead) { state.last = 0; state.raf = root.requestAnimationFrame(frame); } }

    const onMove = () => clear(); // the trails would smear across a pan or a zoom
    map.on('movestart', onMove); map.on('move', onMove); map.on('resize', () => { resize(); clear(); });
    resize();
    state.slow = !!(root.matchMedia && root.matchMedia('(max-width: 760px)').matches);
    const io = typeof root.IntersectionObserver === 'function' ? new root.IntersectionObserver((es) => { state.visible = es.some((e) => e.isIntersecting); if (!state.visible) clear(); }) : null;
    if (io) io.observe(host); // off screen: nothing is drawn

    return {
      canvas,
      /** A new field (or ``null``).  With ``animate`` the old and the new field blend over 0.6 s (GSAP), so the jet changes smoothly. */
      setField(field, animate) {
        if (state.dead) return;
        if (state.tween) { state.tween.kill(); state.tween = null; }
        if (!field) { state.cur = null; state.prev = null; state.mix = 1; if (state.raf) { root.cancelAnimationFrame(state.raf); state.raf = 0; } clear(); return; }
        const had = !!state.cur;
        if (state.cur && state.cur.key === field.key) return;
        state.prev = had ? state.cur : null;
        state.cur = field;
        state.mix = 1;
        if (had && animate && root.gsap) {
          state.mix = 0;
          const m = { v: 0 };
          state.tween = root.gsap.to(m, { v: 1, duration: 0.6, ease: 'power2.inOut', onUpdate: () => { state.mix = m.v; }, onComplete: () => { state.mix = 1; state.prev = null; state.tween = null; } });
        } else state.prev = null;
        if (!had) for (let i = 0; i < state.n; i++) respawn(i, true);
        start();
      },
      destroy() {
        state.dead = true;
        if (io) io.disconnect();
        if (state.tween) state.tween.kill();
        if (state.raf) root.cancelAnimationFrame(state.raf);
        try { map.off('movestart', onMove); map.off('move', onMove); } catch (e) { /* the map is gone */ }
        canvas.remove();
      },
    };
  };
})(typeof window !== 'undefined' ? window : globalThis);
