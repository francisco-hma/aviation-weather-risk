/* Phase 7 panel, task T10: the life of the airport map: wind streaks, the crosswind arrow against the limit, the class of each runway end, the fog veil.
 * Only what the surface file has (median wind, p10-p90, gust, crosswind and tailwind per end), raw members, never corrected.  Pure half first
 * (``node --test tests/js/airfield.test.js`` and ``airfield_gauge.test.js``), then the browser half. */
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

  /** Streak speed on screen: proportional to the knots, not to the scale of the map. */
  A.PX_PER_KT = 14;
  /** How many streaks for a canvas of ``w`` x ``h`` px: more of them as the wind grows (about a third of the density at a calm, 1.9 times at 20 kt). */
  A.streakCount = (w, h, kt) => Math.round(Math.min(420, Math.max(14, (w * h) / 4300 * (0.35 + Math.min(1.55, (kt || 0) / 13)))));

  /** Class of a runway end: the worse of its crosswind and (from 0.5 kt of tail wind) tailwind against the limits; ``none`` without value or limit. */
  A.endClass = function (block, idx, day, d) {
    const q = block && block.members && block.members.ends && block.members.ends[d];
    if (!q || idx < 0 || !q.xw || q.xw.med[idx] === null || q.xw.med[idx] === undefined) return 'none';
    const order = ['red', 'amber', 'ok', 'none'];
    const cx = A.limitClass(Math.abs(q.xw.med[idx]), q.xw.p90 ? Math.abs(q.xw.p90[idx]) : NaN, A.limitOf(block, day, 'crosswind'));
    const tw = q.tw && q.tw.med ? q.tw.med[idx] : null;
    const ct = Number.isFinite(tw) && tw >= 0.5 ? A.limitClass(tw, q.tw.p90[idx], A.limitOf(block, day, 'tailwind')) : 'none';
    return order.find((c) => c === cx || c === ct);
  };

  /** The main runway: the longest of the event's runways (the airport's rule looks at them), else the longest. ``pairs`` as ``AWR.pairRunways``; ``ev`` a Set of designators. */
  A.mainPair = function (pairs, ev) {
    const len = (pr) => Math.max(...pr.map((e) => e.len || 0));
    const full = pairs.filter((pr) => pr.length === 2);
    const evs = full.filter((pr) => pr.some((e) => ev && ev.has(e.d)));
    const pool = evs.length ? evs : full;
    return pool.reduce((b, pr) => (!b || len(pr) > len(b) ? pr : b), null);
  };

  /** The cross arrow: ``toward`` where the push goes, ``len`` = crosswind x scale (shrunk to fit ``maxPx``), ``limitLen`` the tick (``null`` without a limit), ``cls`` against the limit. */
  A.gauge = function (dirFrom, brg, xw, limit, p90, base, maxPx) {
    const x = Math.abs(xw), lim = limit > 0 ? limit : null;
    const k = Math.min(base, maxPx / Math.max(1, x, lim ? lim * 1.05 : 0));
    return { toward: A.crossBearing(dirFrom, brg), len: x * k, limitLen: lim === null ? null : lim * k, cls: A.limitClass(x, p90, lim), kt: x, k };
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

  /** Wind streaks in the map's own container (runway labels stay in front): parallel, bright head and fading tail; speed, length and density grow with the wind, gusts are brief pulses; reduced motion: still arrows. ``{set, destroy}``. */
  A.streaks = function (host, sizer) {
    const box = sizer || host; // the element whose size the canvas takes (the map's container; its canvas container has none)
    const canvas = document.createElement('canvas');
    canvas.className = 'af-wind';
    canvas.setAttribute('aria-hidden', 'true');
    host.appendChild(canvas);
    const ctx = canvas.getContext('2d');
    const st = { w: 0, h: 0, dpr: 1, dir: 0, kt: 0, p10: 0, p90: 0, gust: null, on: false, raf: 0, last: 0, parts: [], dead: false, tw: null, visible: true, flip: 0, t: 0, nextGust: 2.2, gustAt: -9, load: 1, ema: 16 };
    const rnd = Math.random;
    const phone = () => !!(root.matchMedia && root.matchMedia('(max-width: 760px)').matches);

    const wanted = () => A.streakCount(st.w, st.h, st.kt);
    function resize() {
      const r = box.getBoundingClientRect();
      st.dpr = Math.min(2, root.devicePixelRatio || 1);
      st.w = Math.max(1, Math.round(r.width)); st.h = Math.max(1, Math.round(r.height));
      canvas.width = Math.round(st.w * st.dpr); canvas.height = Math.round(st.h * st.dpr);
      canvas.style.width = st.w + 'px'; canvas.style.height = st.h + 'px';
      if (reducedMotion()) drawArrows();
    }
    function spawn(anywhere) {
      return { x: rnd() * st.w, y: rnd() * st.h, f: rnd(), age: anywhere ? rnd() : 0, life: 1.7 + rnd() * 1.7, ph: rnd() * 6.28, wob: 1 + rnd() * 2.4 };
    }
    const SEG = 6;

    function frame(now) {
      if (st.dead) return;
      st.raf = requestAnimationFrame(frame);
      if (document.hidden || !st.visible) { st.last = now; return; }
      if (phone() && (st.flip ^= 1)) return; // 30 frames a second on a phone
      const dt = Math.min(0.06, (now - (st.last || now)) / 1000);
      st.last = now;
      st.ema += (dt * 1000 - st.ema) * 0.08;
      if (st.ema > 38) st.load = Math.max(0.5, st.load * 0.97); else if (st.ema < 22) st.load = Math.min(1, st.load * 1.01);
      ctx.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
      ctx.clearRect(0, 0, st.w, st.h);
      if (!st.on || !(st.kt > 0.2)) return;
      st.t += dt;
      // gusts: a brief pulse every few seconds, as strong as the gust the members give (none when the file gives no gust)
      if (st.t > st.nextGust) { st.gustAt = st.t; st.nextGust = st.t + 3 + rnd() * 3; }
      const u = (st.t - st.gustAt) / 0.9, bump = u >= 0 && u <= 1 ? Math.sin(Math.PI * u) ** 2 : 0;
      const gr = st.gust !== null && st.gust > st.kt ? Math.min(2.2, st.gust / st.kt) : 1;
      const boost = 1 + (gr - 1) * bump;
      const n = Math.round(wanted() * st.load);
      while (st.parts.length < n) st.parts.push(spawn(true));
      const v = A.vec(wrap(st.dir + 180)), nx = -v.y, ny = v.x; // the wind blows towards dir + 180
      const paths = Array.from({ length: SEG }, () => new Path2D()), heads = new Path2D();
      let bright = 0.9 + 0.1 * bump;
      for (let i = 0; i < n; i++) {
        const p = st.parts[i];
        const kt = st.p10 + (st.p90 - st.p10) * p.f;
        const sp = Math.max(0.5, kt) * A.PX_PER_KT * boost;
        p.x += v.x * sp * dt; p.y += v.y * sp * dt; p.age += dt / p.life;
        const L = Math.min(150, 20 + sp * 0.6);
        if (p.age >= 1 || p.x < -L || p.y < -L || p.x > st.w + L || p.y > st.h + L) { Object.assign(p, spawn(false)); continue; }
        const a = Math.sin(Math.PI * p.age) ** 0.7;
        const w = Math.sin(p.ph + st.t * 0.9) * p.wob; // a slight sideways drift: flowing, still parallel
        const hx = p.x + nx * w, hy = p.y + ny * w;
        for (let k = 0; k < SEG; k++) {
          const f0 = (SEG - k) / SEG, f1 = (SEG - k - 1) / SEG; // from the tail (k = 0) to the head
          paths[k].moveTo(hx - v.x * L * f0, hy - v.y * L * f0); paths[k].lineTo(hx - v.x * L * f1, hy - v.y * L * f1);
        }
        if (a > 0.25) { heads.moveTo(hx + 1.9, hy); heads.arc(hx, hy, 1.9, 0, 6.3); }
      }
      ctx.lineCap = 'round';
      for (let k = 0; k < SEG; k++) {
        const q = (k + 1) / SEG;
        ctx.strokeStyle = `rgba(214,240,255,${(bright * q ** 1.7 * 0.92).toFixed(3)})`;
        ctx.lineWidth = 1.1 + 1.7 * q;
        ctx.stroke(paths[k]);
      }
      ctx.fillStyle = 'rgba(255,255,255,.95)';
      ctx.fill(heads);
    }

    function drawArrows() { // reduced motion: a still grid of clear arrows, longer for a stronger wind
      ctx.setTransform(st.dpr, 0, 0, st.dpr, 0, 0);
      ctx.clearRect(0, 0, st.w, st.h);
      if (!st.on || !(st.kt > 0.2)) return;
      const v = A.vec(wrap(st.dir + 180)), L = Math.min(46, 14 + st.kt * 2.4);
      ctx.lineCap = 'round'; ctx.lineJoin = 'round';
      for (const [col, wd] of [['rgba(4,10,18,.85)', 5], ['rgba(226,246,255,.95)', 2.6]]) {
        ctx.strokeStyle = col; ctx.lineWidth = wd;
        for (let x = 70; x < st.w; x += 150) for (let y = 60; y < st.h; y += 125) {
          const x1 = x + v.x * L, y1 = y + v.y * L, nx = -v.y, ny = v.x;
          ctx.beginPath(); ctx.moveTo(x - v.x * L, y - v.y * L); ctx.lineTo(x1, y1);
          ctx.moveTo(x1 - v.x * 9 + nx * 6, y1 - v.y * 9 + ny * 6); ctx.lineTo(x1, y1); ctx.lineTo(x1 - v.x * 9 - nx * 6, y1 - v.y * 9 - ny * 6);
          ctx.stroke();
        }
      }
    }

    const ro = typeof ResizeObserver === 'function' ? new ResizeObserver(resize) : null;
    if (ro) ro.observe(box);
    const io = typeof IntersectionObserver === 'function' ? new IntersectionObserver((es) => { st.visible = es.some((e) => e.isIntersecting); }) : null;
    if (io) io.observe(canvas);
    resize();
    if (!reducedMotion()) st.raf = requestAnimationFrame(frame);

    return {
      set(w) {
        if (st.dead) return;
        if (!w) { st.on = false; if (reducedMotion()) drawArrows(); return; }
        const first = !st.on;
        st.on = true;
        const to = { kt: w.kt, p10: w.p10, p90: w.p90 };
        st.gust = Number.isFinite(w.gust) ? w.gust : null;
        let d = wrap(w.dir - st.dir); if (d > 180) d -= 360;
        const target = st.dir + d;
        if (first || !motionOn()) { Object.assign(st, to, { dir: wrap(target) }); if (reducedMotion()) drawArrows(); return; }
        if (st.tw) st.tw.kill();
        st.tw = g().to(st, Object.assign(to, { dir: target, duration: 0.7, ease: 'power3.out', onComplete: () => { st.dir = wrap(st.dir); } }));
      },
      destroy() { st.dead = true; cancelAnimationFrame(st.raf); if (st.tw) st.tw.kill(); if (ro) ro.disconnect(); if (io) io.disconnect(); canvas.remove(); },
    };
  };

  /** The crosswind arrow of the main runway, at right angles to it, with the limit as a tick on the same line and «11 kt crosswind» beside it. ``{set(spec), destroy}``. */
  A.crossGauge = function (map) {
    const host = map.getContainer();
    const svg = svgEl('svg', { class: 'af-gauge', 'aria-hidden': 'true' });
    host.appendChild(svg);
    let spec = null;
    const draw = () => {
      svg.replaceChildren();
      if (!spec) return;
      const p = map.project([spec.lon, spec.lat]), v = A.vec(spec.toward), n = { x: -v.y, y: v.x };
      const g0 = svgEl('g', { transform: `translate(${p.x.toFixed(1)} ${p.y.toFixed(1)})`, class: 'gauge cls-' + spec.cls });
      const L = spec.len, tip = { x: v.x * L, y: v.y * L };
      const head = `M${tip.x + v.x * 4} ${tip.y + v.y * 4} L${tip.x - v.x * 9 + n.x * 7} ${tip.y - v.y * 9 + n.y * 7} L${tip.x - v.x * 9 - n.x * 7} ${tip.y - v.y * 9 - n.y * 7} Z`;
      const labels = []; // the texts, placed after the lines so that they can step aside from the runway numbers
      if (spec.limitLen !== null) { // the limit: a tick across the line, with its value
        const q = { x: v.x * spec.limitLen, y: v.y * spec.limitLen };
        for (const c of ['tick case', 'tick']) g0.appendChild(svgEl('line', { class: c, x1: q.x - n.x * 11, y1: q.y - n.y * 11, x2: q.x + n.x * 11, y2: q.y + n.y * 11 }));
        if (spec.limitLabel) labels.push({ cls: 'tl', at: [[q.x + n.x * 20, q.y + n.y * 20 + 4], [q.x - n.x * 20, q.y - n.y * 20 + 4], [q.x + v.x * 8, q.y + v.y * 26]].map(([x, y]) => ({ x, y, a: 'middle' })), texts: [spec.limitLabel] });
      }
      g0.appendChild(svgEl('line', { class: 'shaft case', x1: 0, y1: 0, x2: tip.x, y2: tip.y }));
      g0.appendChild(svgEl('path', { class: 'hd case', d: head }));
      g0.appendChild(svgEl('line', { class: 'shaft', x1: 0, y1: 0, x2: tip.x, y2: tip.y }));
      g0.appendChild(svgEl('path', { class: 'hd', d: head }));
      g0.appendChild(svgEl('circle', { class: 'orig', cx: 0, cy: 0, r: 4.5 }));
      // the words sit beside the middle of the arrow, on the side away from the limit's value
      const mid = Math.max(L * 0.5, 30);
      const beyond = { x: tip.x + v.x * 16, y: tip.y + v.y * 16 + (v.y > 0.35 ? 12 : v.y < -0.35 ? -16 : 0), a: v.x > 0.35 ? 'start' : v.x < -0.35 ? 'end' : 'middle' };
      const side = v.x > 0 ? { x: host.clientWidth - p.x - 6, a: 'end' } : { x: 6 - p.x, a: 'start' }; // a narrow map: the words end at its edge, above or under the arrow
      labels.unshift({ cls: 'lab', at: [beyond, ...[-44, 36].map((d) => Object.assign({ y: tip.y + d }, side)), { x: v.x * mid - n.x * 30, y: v.y * mid - n.y * 30, a: 'middle' }, { x: v.x * mid + n.x * 30, y: v.y * mid + n.y * 30, a: 'middle' },
      ...[48, -48, 66, -66].flatMap((d) => [0.35, 0.8].map((f) => ({ x: v.x * L * f + n.x * d, y: v.y * L * f + n.y * d, a: 'middle' })))], texts: [spec.label, spec.word] });
      svg.appendChild(g0);
      const bs = svg.getBoundingClientRect(), plates = Array.from(host.querySelectorAll('.rwl')).map((e) => e.getBoundingClientRect());
      const taken = Array.from(g0.querySelectorAll('.tick.case, .hd.case')).map((e) => e.getBoundingClientRect()); // the words keep clear of the limit's tick and of the arrow head
      const hits = (r) => plates.concat(taken).some((q) => r.left < q.right + 3 && r.right > q.left - 3 && r.top < q.bottom + 3 && r.bottom > q.top - 3)
        || r.left < bs.left + 2 || r.right > bs.right - 2 || r.top < bs.top + 2 || r.bottom > bs.bottom - 2;
      for (const lb of labels) {
        let placed = null;
        for (const { x, y, a } of lb.at) {
          const t = svgEl('text', { class: lb.cls, x, y, 'text-anchor': a }, svgEl('tspan', { class: lb.cls === 'lab' ? 'big' : '' }, lb.texts[0]), lb.texts[1] ? svgEl('tspan', { class: 'wd', x, dy: '1.3em' }, lb.texts[1]) : null);
          g0.appendChild(t);
          const r = t.getBoundingClientRect();
          if (!hits(r)) { placed = { t, r }; break; }
          t.remove();
          if (!placed) placed = null;
        }
        if (!placed && lb.cls === 'lab') { // the arrow's words are never dropped: at the edge of the map, over whatever is there
          const { x, y, a } = lb.at[1];
          const t = svgEl('text', { class: lb.cls, x, y, 'text-anchor': a }, svgEl('tspan', { class: 'big' }, lb.texts[0]), svgEl('tspan', { class: 'wd', x, dy: '1.3em' }, lb.texts[1]));
          g0.appendChild(t); placed = { t, r: t.getBoundingClientRect() };
        }
        if (placed) taken.push(placed.r);
      }
    };
    map.on('move', draw);
    map.on('resize', draw);
    map.on('idle', draw); // the runway numbers are in place by then: the words step aside from them
    return { set(s) { spec = s; draw(); }, destroy() { try { map.off('move', draw); map.off('resize', draw); map.off('idle', draw); } catch (e) { /* gone */ } svg.remove(); } };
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
