/* Phase 7 panel, task T10: the life of the airport sheet: wind over the orthophoto, the compass, the components at each runway end, the fog veil.
 *
 * Only what the surface file has: the median wind direction and speed of the members at the slider hour, the speed p10-p90 and gust, and
 * the crosswind and tailwind of each end of the event (median and p10-p90).  Everything raw (uncorrected members) and said so.  The wind is ONE
 * vector for the whole airport (no spatial variation is made up); the particles take their speed from the p10-p90 of the members.  The
 * direction has no spread in the file, so none is drawn.
 *
 * Pure half first (angles, components, limit colours; ``node --test tests/js/airfield.test.js``), then the browser half: a canvas of fine
 * streaks (GSAP smooths the change of hour; with ``prefers-reduced-motion`` static arrows instead), the compass, the arrows at the ends,
 * and the fog veil.
 */
(function (root) {
  'use strict';
  const AWR = root.AWR;
  if (!AWR) return;
  const A = (AWR.airfield = AWR.airfield || {});

  const rad = (d) => (d * Math.PI) / 180;
  const wrap = (d) => (((d % 360) + 360) % 360);

  // =================================================================== pure
  /** Screen vector (x right, y down, north up) of a compass bearing in degrees. */
  A.vec = (bearing) => ({ x: Math.sin(rad(bearing)), y: -Math.cos(rad(bearing)) });

  /**
   * The wind against a runway end that is landed on heading ``brg`` (degrees true); the wind comes FROM ``dirFrom``.  ``along`` > 0 is a tail wind,
   * < 0 a head wind; ``cross`` > 0 is a wind from the right.  ``toward`` is the bearing the wind blows towards.
   */
  A.against = function (dirFrom, kt, brg) {
    const d = rad(wrap(dirFrom - brg));
    return { head: kt * Math.cos(d), cross: kt * Math.sin(d), along: -kt * Math.cos(d), toward: wrap(dirFrom + 180) };
  };

  /** The bearing the cross arrow of an end points to (the way the cross component blows): from the right blows to the left of the heading. */
  A.crossBearing = (dirFrom, brg) => wrap(brg + (Math.sin(rad(wrap(dirFrom - brg))) >= 0 ? -90 : 90));

  /**
   * ``red`` when the median is at or over the limit of the event, ``amber`` when the p90 reaches it or the median is within 30 % of it,
   * ``none`` when the file gives no limit (nothing is made up), else ``ok``.
   */
  A.limitClass = function (med, p90, limit) {
    if (!(limit > 0) || !Number.isFinite(med)) return 'none';
    if (med >= limit) return 'red';
    if ((Number.isFinite(p90) && p90 >= limit) || med >= 0.7 * limit) return 'amber';
    return 'ok';
  };

  /** The wind of the slider hour from a block of the surface file: ``{dir, kt, p10, p90, gust}`` or ``null`` before the first lead. */
  A.windAt = function (block, idx) {
    const m = block && block.members;
    if (!m || idx < 0 || !Number.isFinite(m.dir_deg[idx]) || !Number.isFinite(m.speed_kt.med[idx])) return null;
    const g = m.gust_kt && Number.isFinite(m.gust_kt.med[idx]) ? m.gust_kt.med[idx] : null;
    return { dir: m.dir_deg[idx], kt: m.speed_kt.med[idx], p10: m.speed_kt.p10[idx], p90: m.speed_kt.p90[idx], gust: g };
  };

  /** Opacity of the fog veil for the probability of the night: nothing at 0 %, a thin veil from 1 %, at most 0.88. */
  A.fogOpacity = (p) => (!(p >= 0.005) ? 0 : Math.min(0.88, 0.2 + 1.1 * p));

  /** The limit of the event for a quantity on a day (``members.day_peak``), or ``null`` when the file does not give it. */
  A.limitOf = function (block, day, quantity) {
    const dp = block && block.members && block.members.day_peak;
    const r = dp && dp.find((x) => x.day === day && x.quantity === quantity);
    return r && Number.isFinite(r.limit_kt) ? r.limit_kt : null;
  };

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = A;
    return; // node: the pure half only
  }

  // =================================================================== browser
  const g = () => root.gsap;
  const reducedMotion = () => !!(root.matchMedia && root.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const motionOn = () => !!g() && !reducedMotion();
  const NS = 'http://www.w3.org/2000/svg';
  const svgEl = (tag, attrs, ...kids) => {
    const el = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null) el.setAttribute(k, String(v));
    for (const k of kids.flat()) if (k) el.appendChild(typeof k === 'string' ? document.createTextNode(k) : k);
    return el;
  };
  const PX_PER_KT = 15; // streak speed on screen: proportional to the knots, not to the scale of the map

  /**
   * The streaks over the map: a canvas laid over the container.  ``set({dir, kt, p10, p90})`` changes the wind (tweened); ``null`` stops them.
   * With reduced motion a grid of static arrows is drawn instead.  Returns ``{set, destroy}``.
   */
  A.streaks = function (host) {
    const canvas = document.createElement('canvas');
    canvas.className = 'af-wind';
    canvas.setAttribute('aria-hidden', 'true');
    host.appendChild(canvas);
    const ctx = canvas.getContext('2d');
    const st = { w: 0, h: 0, dpr: 1, dir: 0, kt: 0, p10: 0, p90: 0, on: false, raf: 0, last: 0, parts: [], dead: false, tw: null };
    const rnd = Math.random;

    function resize() {
      const r = host.getBoundingClientRect();
      st.dpr = Math.min(2, root.devicePixelRatio || 1);
      st.w = Math.max(1, Math.round(r.width)); st.h = Math.max(1, Math.round(r.height));
      canvas.width = Math.round(st.w * st.dpr); canvas.height = Math.round(st.h * st.dpr);
      canvas.style.width = st.w + 'px'; canvas.style.height = st.h + 'px';
      const n = Math.round((st.w * st.h) / 4500);
      while (st.parts.length < n) st.parts.push(spawn(true));
      st.parts.length = n;
      if (reducedMotion()) drawArrows();
    }

    // each streak takes its speed between the p10 and the p90 of the members: the only spread the file has
    function spawn(anywhere) {
      return { x: rnd() * st.w, y: rnd() * st.h, f: rnd(), age: anywhere ? rnd() : 0, life: 1.6 + rnd() * 1.8 };
    }

    function frame(now) {
      if (st.dead) return;
      st.raf = requestAnimationFrame(frame);
      const dt = Math.min(0.05, (now - (st.last || now)) / 1000);
      st.last = now;
      ctx.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
      ctx.clearRect(0, 0, st.w, st.h);
      if (!st.on || !(st.kt > 0.2)) return;
      const v = A.vec(wrap(st.dir + 180)); // the wind blows towards dir + 180
      ctx.lineCap = 'round';
      for (const p of st.parts) {
        const kt = st.p10 + (st.p90 - st.p10) * p.f;
        const sp = Math.max(0.3, kt) * PX_PER_KT;
        p.x += v.x * sp * dt; p.y += v.y * sp * dt; p.age += dt / p.life;
        if (p.age >= 1 || p.x < -40 || p.y < -40 || p.x > st.w + 40 || p.y > st.h + 40) { Object.assign(p, spawn(false)); continue; }
        const a = Math.sin(Math.PI * p.age) * 0.9;
        const len = Math.min(54, 10 + sp * 0.3);
        ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(p.x - v.x * len, p.y - v.y * len);
        ctx.strokeStyle = `rgba(8,14,22,${(a * 0.55).toFixed(3)})`; ctx.lineWidth = 3.4; ctx.stroke(); // a dark edge: legible on the pale orthophoto too
        ctx.strokeStyle = `rgba(255,255,255,${a.toFixed(3)})`; ctx.lineWidth = 1.7; ctx.stroke();
      }
    }

    function drawArrows() { // reduced motion: a still grid of arrows, longer for a stronger wind
      ctx.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
      ctx.clearRect(0, 0, st.w, st.h);
      if (!st.on || !(st.kt > 0.2)) return;
      const v = A.vec(wrap(st.dir + 180)), L = Math.min(40, 10 + st.kt * 2.2);
      ctx.strokeStyle = 'rgba(255,255,255,.7)'; ctx.lineWidth = 1.6; ctx.lineCap = 'round';
      for (let x = 70; x < st.w; x += 130) for (let y = 60; y < st.h; y += 110) {
        const x1 = x + v.x * L, y1 = y + v.y * L, nx = -v.y, ny = v.x;
        ctx.beginPath(); ctx.moveTo(x - v.x * L, y - v.y * L); ctx.lineTo(x1, y1);
        ctx.moveTo(x1, y1); ctx.lineTo(x1 - v.x * 7 + nx * 4.5, y1 - v.y * 7 + ny * 4.5);
        ctx.moveTo(x1, y1); ctx.lineTo(x1 - v.x * 7 - nx * 4.5, y1 - v.y * 7 - ny * 4.5);
        ctx.stroke();
      }
    }

    const ro = typeof ResizeObserver === 'function' ? new ResizeObserver(resize) : null;
    if (ro) ro.observe(host);
    resize();
    if (!reducedMotion()) st.raf = requestAnimationFrame(frame);

    return {
      set(w) {
        if (st.dead) return;
        if (!w) { st.on = false; if (reducedMotion()) drawArrows(); return; }
        const first = !st.on;
        st.on = true;
        const to = { kt: w.kt, p10: w.p10, p90: w.p90 };
        // the direction turns by the short way
        let d = wrap(w.dir - st.dir); if (d > 180) d -= 360;
        const target = st.dir + d;
        if (first || !motionOn()) { Object.assign(st, to, { dir: wrap(target) }); if (reducedMotion()) drawArrows(); return; }
        if (st.tw) st.tw.kill();
        st.tw = g().to(st, Object.assign(to, { dir: target, duration: 0.7, ease: 'power3.out', onComplete: () => { st.dir = wrap(st.dir); } }));
      },
      destroy() { st.dead = true; cancelAnimationFrame(st.raf); if (st.tw) st.tw.kill(); if (ro) ro.disconnect(); canvas.remove(); },
    };
  };

  /** The compass in a corner of the map: the wind arrow, the axes of the runways, the knots large, the gust and the spread of the speed. */
  A.compass = function (host) {
    const box = document.createElement('div');
    box.className = 'af-compass';
    box.setAttribute('role', 'img');
    host.appendChild(box);
    const R = 62, C = 74;
    let lastDir = null;
    return {
      /** ``runways``: ``[{ends: [{d, brg}], ev}]``; ``w``: ``A.windAt`` or ``null``. */
      set(runways, w, text) {
        box.style.display = '';
        const svg = svgEl('svg', { viewBox: `0 0 ${2 * C} ${2 * C}`, width: 2 * C, height: 2 * C, 'aria-hidden': 'true' });
        svg.appendChild(svgEl('circle', { class: 'ring', cx: C, cy: C, r: R }));
        for (const [i, lab] of ['N', 'E', 'S', 'W'].entries()) {
          const v = A.vec(i * 90);
          svg.appendChild(svgEl('line', { class: 'ctick', x1: C + v.x * (R - 4), y1: C + v.y * (R - 4), x2: C + v.x * R, y2: C + v.y * R }));
          if (i === 0) svg.appendChild(svgEl('text', { class: 'clab', x: C, y: C - R - 4, 'text-anchor': 'middle' }, lab));
        }
        for (const rw of runways) { // the axes of the runways, through the centre
          const b = rw.ends[0].brg, v = A.vec(b);
          svg.appendChild(svgEl('line', { class: 'axis' + (rw.ev ? ' ev' : ''), x1: C - v.x * (R - 8), y1: C - v.y * (R - 8), x2: C + v.x * (R - 8), y2: C + v.y * (R - 8) }));
          for (const e of rw.ends) {
            const ve = A.vec(e.brg);
            svg.appendChild(svgEl('text', { class: 'dlab' + (rw.ev ? ' ev' : ''), x: C + ve.x * (R - 15), y: C + ve.y * (R - 15) + 3, 'text-anchor': 'middle' }, e.d.replace(/[LRC]$/, '')));
          }
        }
        let wind = null;
        if (w) { // from the edge it comes from, through the centre, to the far side
          const v = A.vec(w.dir);
          const tail = { x: C + v.x * (R - 4), y: C + v.y * (R - 4) }, head = { x: C - v.x * 22, y: C - v.y * 22 }, n = { x: -v.y, y: v.x };
          wind = svgEl('g', { class: 'wind' },
            svgEl('line', { class: 'shaft', x1: tail.x, y1: tail.y, x2: head.x, y2: head.y }),
            svgEl('path', { class: 'head', d: `M${head.x} ${head.y} L${head.x + v.x * 13 + n.x * 7} ${head.y + v.y * 13 + n.y * 7} L${head.x + v.x * 13 - n.x * 7} ${head.y + v.y * 13 - n.y * 7} Z` }),
            svgEl('circle', { class: 'tailpt', cx: tail.x, cy: tail.y, r: 3.2 }));
          if (motionOn() && lastDir !== null) { // the arrow turns by the short way to the new direction
            let d = wrap(w.dir - lastDir); if (d > 180) d -= 360;
            g().fromTo(wind, { rotation: -d, svgOrigin: `${C} ${C}` }, { rotation: 0, svgOrigin: `${C} ${C}`, duration: 0.6, ease: 'power3.out' });
          }
          lastDir = w.dir;
        } else lastDir = null;
        if (wind) svg.appendChild(wind);
        box.replaceChildren(svg, ...text);
        box.setAttribute('aria-label', text.map((n) => n.textContent).join('. '));
      },
      hide() { box.style.display = 'none'; lastDir = null; },
      destroy() { box.remove(); },
    };
  };

  /**
   * The wind components at each active end of the event: a cross arrow perpendicular to the runway and an arrow along it (head or tail), each with its
   * value in knots, red over the limit of the event and amber near it.  Placed a little inside the threshold; DOM markers of the map.
   * ``ends``: ``[{d, brg, lat, lon, ux, uy}]`` (``ux, uy``: outward on screen).  Returns ``{set(cv, idx, day), destroy()}``.
   */
  A.endArrows = function (map, ends) {
    const marks = ends.map((e) => {
      const el = document.createElement('div');
      el.className = 'af-end';
      const mk = new root.maplibregl.Marker({ element: el, offset: [-e.ux * 56, -e.uy * 56] }).setLngLat([e.lon, e.lat]).addTo(map);
      return { e, el, mk };
    });
    const arrow = (v, len, cls) => {
      const x0 = 0, y0 = 0, x1 = v.x * len, y1 = v.y * len, n = { x: -v.y, y: v.x };
      const head = `M${x1 + v.x * 3} ${y1 + v.y * 3} L${x1 - v.x * 6 + n.x * 5} ${y1 - v.y * 6 + n.y * 5} L${x1 - v.x * 6 - n.x * 5} ${y1 - v.y * 6 - n.y * 5} Z`;
      return svgEl('g', { class: 'cmp ' + cls },
        svgEl('line', { class: 'case', x1: x0, y1: y0, x2: x1, y2: y1 }), svgEl('line', { class: 'ln', x1: x0, y1: y0, x2: x1, y2: y1 }),
        svgEl('path', { class: 'case hd', d: head }), svgEl('path', { class: 'hd', d: head }));
    };
    const worst = (a, b) => ['red', 'amber', 'ok', 'none'].find((c) => c === a || c === b) || 'none';
    return {
      /**
       * One compact chip per active end: ``⟂8 ↓3 kt`` (cross, then tail ``↓`` or head ``↑``) and the two arrows; the detail on hover.  The numbers are
       * those of the file for the event, which counts GUSTS: the median of the members at the slider hour, as the compass's "gusts" line says.
       */
      set(cv, idx, day, lead) {
        const w = A.windAt(cv && cv.block, idx);
        for (const { e, el } of marks) {
          const q = cv && cv.block.members && cv.block.members.ends && cv.block.members.ends[e.d];
          if (!w || !q || q.xw.med[idx] === null || q.xw.med[idx] === undefined) { el.replaceChildren(); el.removeAttribute('title'); continue; }
          const xw = q.xw.med[idx], tw = q.tw.med[idx];
          const ag = A.against(w.dir, w.gust !== null ? w.gust : w.kt, e.brg); // the event counts gusts: the head wind is the same wind, projected
          const tail = tw >= 0.5, along = tail ? tw : Math.max(0, ag.head);
          const cx = A.limitClass(xw, q.xw.p90[idx], A.limitOf(cv.block, day, 'crosswind')), ct = tail ? A.limitClass(tw, q.tw.p90[idx], A.limitOf(cv.block, day, 'tailwind')) : 'ok';
          const S = 120, c = S / 2;
          const svg = svgEl('svg', { viewBox: `0 0 ${S} ${S}`, width: S, height: S, 'aria-hidden': 'true' });
          const g0 = svgEl('g', { transform: `translate(${c} ${c - 8})` });
          g0.appendChild(arrow(A.vec(A.crossBearing(w.dir, e.brg)), 12 + Math.min(16, xw * 0.9), 'x ' + cx));
          g0.appendChild(arrow(A.vec(tail ? e.brg : wrap(e.brg + 180)), 12 + Math.min(16, along * 0.9), 'a ' + ct));
          g0.appendChild(svgEl('circle', { class: 'orig', cx: 0, cy: 0, r: 2.6 }));
          svg.appendChild(g0);
          svg.appendChild(svgEl('text', { class: 'chip tx ' + worst(cx, ct), x: c, y: c + 30, 'text-anchor': 'middle' }, `⟂${AWR.num(xw, 0)} ${tail ? '↓' : '↑'}${AWR.num(along, 0)} kt`));
          el.replaceChildren(svg);
          el.title = AWR.t(tail ? 'airfield.tip' : 'airfield.tip_hw', { d: e.d, x: AWR.num(xw, 0), xl: AWR.num(q.xw.p10[idx], 0), xh: AWR.num(q.xw.p90[idx], 0), kind: AWR.t(tail ? 'airfield.kind.tw' : 'airfield.kind.hw'), v: AWR.num(along, 0), h: lead });
          if (motionOn() && g()) g().fromTo(svg, { opacity: 0.35 }, { opacity: 1, duration: 0.35, ease: 'power2.out', overwrite: 'auto', clearProps: 'opacity' });
        }
      },
      destroy() { marks.forEach((m) => m.mk.remove()); },
    };
  };
  
  /** The fog veil over the orthophoto: soft drifting banks whose opacity follows the probability of the night; nothing at 0 %. */
  A.fogVeil = function (host) {
    const veil = document.createElement('div');
    veil.className = 'af-fog';
    veil.setAttribute('aria-hidden', 'true');
    const noise = fogTexture();
    for (const [i, sz] of [[0, 520], [1, 760]]) {
      const bank = document.createElement('div');
      bank.className = 'bank b' + i;
      bank.style.backgroundImage = `url(${noise})`;
      bank.style.backgroundSize = sz + 'px ' + sz + 'px';
      veil.appendChild(bank);
    }
    host.appendChild(veil);
    let drift = [];
    const start = () => {
      if (!motionOn() || drift.length) return;
      const banks = veil.querySelectorAll('.bank');
      drift = [g().to(banks[0], { x: 90, y: -30, duration: 46, ease: 'sine.inOut', repeat: -1, yoyo: true }),
        g().to(banks[1], { x: -120, y: 24, duration: 62, ease: 'sine.inOut', repeat: -1, yoyo: true })];
    };
    return {
      set(p) {
        const o = A.fogOpacity(p);
        if (motionOn()) { g().to(veil, { opacity: o, duration: 0.6, ease: 'power2.out', overwrite: 'auto' }); if (o > 0) start(); } else veil.style.opacity = String(o);
      },
      destroy() { drift.forEach((d) => d.kill()); veil.remove(); },
    };
  };

  let fogUrl = null;
  /** A tileable soft noise (sum of a few waves) as a PNG: white with a varying alpha. */
  function fogTexture() {
    if (fogUrl) return fogUrl;
    const N = 128, cv = document.createElement('canvas');
    cv.width = cv.height = N;
    const ctx = cv.getContext('2d'), img = ctx.createImageData(N, N);
    for (let y = 0; y < N; y++) for (let x = 0; x < N; x++) {
      const a = (x / N) * 2 * Math.PI, b = (y / N) * 2 * Math.PI;
      const v = 0.5 + 0.22 * Math.sin(a * 2 + Math.cos(b * 3)) + 0.2 * Math.sin(b * 2 + 1.3 * Math.sin(a * 3)) + 0.12 * Math.sin(a * 5 + b * 4);
      const al = Math.max(0, Math.min(1, (v - 0.26) * 2.6)) ** 1.1;
      const o = (y * N + x) * 4;
      img.data[o] = 214; img.data[o + 1] = 223; img.data[o + 2] = 235; img.data[o + 3] = Math.round(al * 235);
    }
    ctx.putImageData(img, 0, 0);
    fogUrl = cv.toDataURL('image/png');
    return fogUrl;
  }
})(typeof window !== 'undefined' ? window : globalThis);
