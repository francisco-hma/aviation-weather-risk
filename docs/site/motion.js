/* Project page: the runways and the 82 forecasts over the photo of Barajas (numbers in scene.js, written by scripts/render_site_scene.py), the sheets that come
   apart while the page scrolls, and the airliner (plane.js) that flies across the page with the reader. Without motion (or in the ?card= modes) the page is the same, still. */
(() => {
  const S = window.AWR_SCENE, root = document.documentElement, NS = "http://www.w3.org/2000/svg", $ = (s, e = document) => e.querySelector(s), $$ = (s, e = document) => [...e.querySelectorAll(s)];
  if (!S) return;
  const el = (p, tag, a = {}, text) => { const n = document.createElementNS(NS, tag); for (const k in a) n.setAttribute(k, a[k]); if (text != null) n.textContent = text; p.append(n); return n; };
  const T = { en: { cross: "across", over: "over the limit", chance: "chance of passing the limit", of: "of 82 forecasts pass it", sealed: "Sealed on 18 December", later: "Marked in October 2027" },
    es: { cross: "cruzado", over: "por encima del límite", chance: "de probabilidad de superar el límite", of: "de 82 pronósticos lo superan", sealed: "Sellado el 18 de diciembre", later: "Se corrige en octubre de 2027" } };
  const live = !root.dataset.card && !matchMedia("(prefers-reduced-motion: reduce)").matches, clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x)), ease = (x) => x * x * (3 - 2 * x);
  const main = S.runways.find((r) => r.includes(S.main));

  // ------------------------------------------------------------------ what is drawn on the photo
  function runways(svg, t) {
    svg.replaceChildren();
    for (const [x1, y1, x2, y2] of S.runways) for (const c of ["rw edge", "rw", "rw mid"]) el(svg, "line", { class: c, x1, y1, x2, y2 });
    const mx = (main[0] + main[2]) / 2, my = (main[1] + main[3]) / 2, L = 300, lim = L * S.limit_kt / S.cross_kt;
    for (const [c, w] of [["#0b131d", 17], ["#ff5a36", 9]]) { el(svg, "line", { x1: mx, x2: mx + L - 18, y1: my, y2: my, stroke: c, "stroke-width": w }); el(svg, "path", { d: `M${mx + L + 10} ${my}l-34 -20v40z`, fill: c, stroke: c, "stroke-width": w === 17 ? 9 : 0 }); }
    el(svg, "line", { x1: mx + lim, x2: mx + lim, y1: my - 24, y2: my + 24, stroke: "#fff", "stroke-width": 5 });
    el(svg, "text", { class: "xw", x: mx + L + 26, y: my + 2 }, `${S.cross_kt} kt ${t.cross}`); el(svg, "text", { class: "xw", x: mx + L + 26, y: my + 40, style: "fill:#fff;font-size:26px" }, t.over);
    for (const [x1, y1, x2, y2, a, b] of S.runways) for (const [x, y, name, ox, oy] of [[x1, y1, a, x1 - x2, y1 - y2], [x2, y2, b, x2 - x1, y2 - y1]]) {
      const n = Math.hypot(ox, oy), [sx, sy] = { "36R": [-46, -20], "14L": [48, 0], "36L": [58, -14], "14R": [-44, 6] }[name] || [0, 0], px = x + 30 * ox / n + sx, py = y + 30 * oy / n + sy; el(svg, "rect", { class: "plate", x: px - 38, y: py - 21, width: 76, height: 42, rx: 10 }); el(svg, "text", { x: px, y: py + 9.5, "text-anchor": "middle" }, name);
    }
  }
  function members(svg) { // one arrow per forecast, in its own direction and as long as its gust; the places are only a grid
    svg.replaceChildren(); let seed = 11; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    S.members.forEach(([dir, kt, , over], i) => {
      const x = 110 + (i % 10) * 142 + (rnd() - .5) * 60, y = 100 + Math.floor(i / 10) * 126 + (rnd() - .5) * 50, len = kt * 3.4, a = (dir + 180) * Math.PI / 180, dx = Math.sin(a), dy = -Math.cos(a), c = over ? "#ffb35c" : "#7cc6f0";
      el(svg, "line", { x1: x - dx * len / 2, y1: y - dy * len / 2, x2: x + dx * len / 2, y2: y + dy * len / 2, stroke: c, "stroke-width": 6, "stroke-linecap": "round" });
      el(svg, "path", { d: "M0 0L-20 -11V11z", fill: c, transform: `translate(${x + dx * (len / 2 + 13)} ${y + dy * (len / 2 + 13)}) rotate(${Math.atan2(dy, dx) * 180 / Math.PI})` });
    });
  }
  function number(svg, t) {
    svg.replaceChildren(); const r = 330, len = 2 * Math.PI * r;
    el(svg, "circle", { cx: 750, cy: 470, r, fill: "rgb(8 14 22 / .82)", stroke: "#2b3b53", "stroke-width": 40 }); el(svg, "circle", { cx: 750, cy: 470, r, fill: "none", stroke: "#ff7a3c", "stroke-width": 40, "stroke-linecap": "round", "stroke-dasharray": `${len * S.p} ${len}`, transform: "rotate(-90 750 470)" });
    el(svg, "text", { x: 750, y: 530, "text-anchor": "middle", style: "fill:#fff;font-size:200px;font-weight:700;letter-spacing:-8px" }, `${Math.round(S.p * 100)}\u202f%`);
  }
  function seal(svg, t) {
    svg.replaceChildren(); el(svg, "rect", { x: 190, y: 870, width: 1120, height: 270, rx: 46, fill: "rgb(8 14 22 / .86)", stroke: "#56b4e9", "stroke-width": 6 });
    el(svg, "circle", { cx: 370, cy: 1005, r: 86, fill: "#56b4e9" }); el(svg, "rect", { x: 324, y: 993, width: 92, height: 70, rx: 12, fill: "#06101a" }); el(svg, "path", { d: "M340 993v-24a30 30 0 0 1 60 0v24", fill: "none", stroke: "#06101a", "stroke-width": 14 });
    el(svg, "text", { x: 510, y: 993, style: "fill:#fff;font-size:58px;font-weight:650" }, t.sealed); el(svg, "text", { x: 510, y: 1070, style: "fill:#a3b3c6;font-size:50px" }, t.later);
  }
  function touchdown() {
    const svg = $(".touchdown svg"); svg.replaceChildren(); el(svg, "rect", { x: 0, y: 14, width: 1120, height: 92, rx: 6, fill: "var(--tarmac)" }); for (const y of [20, 98.5]) el(svg, "rect", { x: 8, y, width: 1104, height: 1.5, fill: "#fff", opacity: .6 });
    for (let i = 0; i < 8; i++) for (const x of [18, 1038]) el(svg, "rect", { x, y: 26 + i * 9.2, width: 64, height: 4.2, fill: "#fff" });
    for (let i = 0; i < 15; i++) el(svg, "rect", { x: 150 + i * 56, y: 58, width: 32, height: 3.6, fill: "#fff" }); for (const x of [300, 780]) for (const y of [36, 72]) el(svg, "rect", { x, y, width: 46, height: 11, fill: "#fff", opacity: .85 });
  }
  let t = T.en;
  const draw = (lang) => { t = T[lang] || T.en; $$("[data-runways]").forEach((s) => runways(s, t)); members($("[data-members]")); number($("[data-number]"), t); seal($("[data-seal]"), t); if (live) { rises(); layout(); } };

  // ------------------------------------------------------------------ the wind over the photo of the title
  function wind() {
    const c = $("canvas[data-wind]"), g = c.getContext("2d"), dir = S.members.map((m) => m[0]).sort((a, b) => a - b)[41], a = (dir + 180) * Math.PI / 180, dx = Math.sin(a), dy = -Math.cos(a);
    let W = 0, H = 0, on = true, last = 0, P = [];
    const size = () => { const d = Math.min(2, devicePixelRatio || 1); W = c.offsetWidth; H = c.offsetHeight; c.width = W * d; c.height = H * d; g.setTransform(d, 0, 0, d, 0, 0); P = Array.from({ length: Math.round(W * H / 11000) }, () => [Math.random() * W, Math.random() * H, .6 + Math.random() * .8]); };
    const frame = (now) => {
      if (on) requestAnimationFrame(frame); const dt = Math.min(.05, (now - last) / 1000 || .016); last = now; g.clearRect(0, 0, W, H); g.lineCap = "round";
      for (const p of P) {
        const v = 210 * p[2], L = 62 * p[2]; p[0] += dx * v * dt; p[1] += dy * v * dt; if (p[0] - L > W || p[1] < -L || p[1] > H + L || p[0] < -L) { if (Math.random() < H / (W + H)) { p[0] = -4; p[1] = Math.random() * H * 1.3; } else { p[0] = Math.random() * W; p[1] = dy < 0 ? H + 4 : -4; } }
        const q = g.createLinearGradient(p[0] - dx * L, p[1] - dy * L, p[0], p[1]); q.addColorStop(0, "rgb(190 222 245 / 0)"); q.addColorStop(1, `rgb(214 236 252 / ${.3 + .35 * (p[2] - .6)})`); g.strokeStyle = q; g.lineWidth = 1.7;
        g.beginPath(); g.moveTo(p[0] - dx * L, p[1] - dy * L); g.lineTo(p[0], p[1]); g.stroke();
      }
    };
    size(); addEventListener("resize", size); for (let i = 0; i < 1; i++) frame(performance.now());
    if (!live) { on = false; return; }
    new IntersectionObserver(([e]) => { const was = on; on = e.isIntersecting; if (on && !was) requestAnimationFrame(frame); }).observe(c);
  }

  // ------------------------------------------------------------------ things that rise once when they come into view
  const seen = live && new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { e.target.classList.add("in"); seen.unobserve(e.target); } }), { threshold: .18 });
  function rises() {
    for (const g of [".figs > p", "#days > h2, #days > .under", ".day", "#try > *", "#results > h2", ".cards > .card", ".contrail > *", "#limits > h2", ".fails > div", "#author > h2, #author > p"]) $$(g).forEach((n, i) => { if (n.classList.contains("in")) return; n.classList.add("rise"); n.style.setProperty("--i", i); seen.observe(n); });
  }

  // ------------------------------------------------------------------ the sheets
  const how = $("#how"), sheets = $$(".sheet"), steps = $$(".steps li"); let step = -1;
  function apart(y, vh) {
    const top = how.offsetTop, p = clamp((y - top + 62) / (how.offsetHeight - vh + 62)), e = ease(clamp(p / .13)) * (1 - ease(clamp((p - .9) / .1)));
    $(".deck").style.setProperty("--e", e.toFixed(4));
    const s = Math.min(3, Math.floor(clamp((p - .08) / .8) * 4));
    if (s !== step) { step = s; steps.forEach((n, i) => n.classList.toggle("on", i === s)); sheets.forEach((n) => { const k = n.dataset.step; if (k == null) return; n.classList.toggle("on", +k === s); n.classList.toggle("off", +k > s); }); }
  }

  // ------------------------------------------------------------------ the airliner: off the runway of the title, across the page, round the sheets, onto the runway at the end
  let fly, craft, trail, draw3d, B = 0, table = [], STEP = 8, now = 0, goal = 0, face = 1, dirn = 1, raf = 0, then = 0, t0 = 0, t1 = 0;
  const hold = (y) => Math.min(y, t0) + Math.max(0, y - t1); // the scroll that moves the page: while the sheets are pinned, nothing moves
  function layout() {
    if (!fly) {
      fly = document.createElement("div"); fly.id = "fly"; fly.setAttribute("aria-hidden", "true"); trail = document.createElement("canvas"); craft = document.createElement("canvas"); fly.append(trail, craft); document.body.append(fly);
      try { draw3d = window.AWR_PLANE && window.AWR_PLANE(craft); } catch (e) { draw3d = 0; } /* a failing aircraft means no aircraft, the rest of the page works */ if (!draw3d) { fly.remove(); fly = null; draw3d = 0; }
    }
    if (!draw3d) { apart(scrollY, innerHeight); return; }
    const W = root.clientWidth, vh = innerHeight, d = Math.min(2, devicePixelRatio || 1), end = root.scrollHeight - vh, page = (n) => { const r = n.getBoundingClientRect(); return { l: r.left, r: r.right, t: r.top + scrollY, b: r.bottom + scrollY, w: r.width }; };
    B = clamp(W * .17, 118, 250); const side = B * 1.3 * 54 / 35; craft.width = craft.height = Math.round(side * d); craft.style.width = craft.style.height = `${side}px`; craft.dataset.side = side; trail.width = W * d; trail.height = vh * d;
    t0 = how.offsetTop - 62; t1 = t0 + how.offsetHeight - vh + 62;
    const air = $(".hero [data-runways]").getScreenCTM(), pt = (x, y) => [air.a * x + air.e, air.d * y + air.f + scrollY], a = pt(main[2], main[3]), b = pt(main[0], main[1]), mid = (a[1] + b[1]) / 2, RAD = Math.PI / 180;
    // keys: scroll, x, y in the window at that scroll, wingspan, camera height in degrees, height over the ground (0 on it), in front of the sheets
    const K = [], key = (y, x, wy, span, el, alt, front = 0) => K.push([y, x, wy + hold(y), span, el, alt, front]), wide = W > 960, L = wide ? B * .16 : -B * .05, R = W - L;
    key(0, a[0], a[1] - 8, B * .24, 88, 0); key(vh * .07, a[0], mid, B * .3, 86, .05); key(vh * .17, a[0] + (R - a[0]) * .3, mid - vh * .1 - vh * .12, B * .62, 66, .5); key(vh * .29, R - B * .5, vh * .32, B, 48, 1); key(vh * .42, R, vh * .56, B, 46, 1);
    const cross = (sel, x0, x1) => { const n = $(sel), g = page(n).t + parseFloat(getComputedStyle(n).paddingTop) * .5, m = (x0 + x1) / 2; key(g - vh * .8, x0, vh * .62, B, 46, 1); key(g - vh * .6, m + (x0 - m) * .55, vh * .6, B * 1.12, 40, 1); key(g - vh * .4, m + (x1 - m) * .55, vh * .4, B * 1.12, 40, 1); key(g - vh * .2, x1, vh * .42, B, 46, 1); };
    cross("#days", R, L); cross("#try", L, R);
    // twice round the sheets: the far half behind them, the near half in front, a little higher each time
    const st = $(".stage").getBoundingClientRect(), cx = st.left + st.width / 2, rx = Math.min(st.width * .46, wide ? 380 : W * .4), sh = (st.height || vh * .6), top = 62 + sh * .5, len = t1 - t0;
    key(t0 - vh * .1, R, vh * .3, B, 44, 1); key(t0 + len * .05, cx + rx * (wide ? 1.55 : 1), vh * .19, B * .8, 38, 1);
    for (let k = 2; k <= 16; k++) { const th = (k - .5) * Math.PI / 4.5, near = -Math.sin(th); key(t0 + len * (.03 + k * .0515), cx + rx * Math.cos(th), top + sh * (.14 - .2 * k / 17) + near * sh * .17, B * (.84 + near * .24), 34, 1, near > 0 ? 1 : 0); }
    key(t0 + len * .93, cx + rx * (wide ? 1.35 : .8), wide ? vh * .83 : top + sh * .3, B * .95, 40, 1, 1); key(t0 + len * .99, R, wide ? vh * .74 : top + sh * .1, B, 44, 1, 1);
    cross("#results", R, L); cross("#limits", L, R); cross("#author", R, L);
    // landing: the last third of a window of scroll belongs to it
    const last = end - vh * .34; let lim = last - 20; for (let i = K.length - 1; i >= 0 && K[i][0] > lim; i--) { K[i][0] = lim; lim -= 20; }
    const td = page($(".touchdown svg")), ty = (td.t + td.b) / 2 - len, land = (y, x, dy, span, el, alt) => K.push([y, x, ty - dy, span, el, alt, 0]);
    land(last, td.l - B * .3, vh * .16, B * .74, 50, .7); land(last + vh * .1, td.l + td.w * .12, vh * .035, B * .56, 56, .28); land(last + vh * .18, td.l + td.w * .32, 0, B * .5, 60, .0); land(end, td.l + td.w * .74, 0, B * .5, 60, 0);
    // one row per 8 px of scroll: cubic through the keys, then heading and bank from the path itself
    table = []; const N = K.length, slope = (i, c) => { if (!i || i === N - 1) return 0; const h0 = K[i][0] - K[i - 1][0], h1 = K[i + 1][0] - K[i][0], d0 = (K[i][c] - K[i - 1][c]) / h0, d1 = (K[i + 1][c] - K[i][c]) / h1; return (d0 * h1 + d1 * h0) / (h0 + h1); };
    let k = 0; for (let y = 0; y <= end + STEP; y += STEP) {
      while (k < N - 2 && y >= K[k + 1][0]) k++; const h = K[k + 1][0] - K[k][0], u = clamp((y - K[k][0]) / h), v = (c) => { const p = K[k][c], q = K[k + 1][c]; if (c > 2) return p + (q - p) * ease(u); const m0 = slope(k, c) * h, m1 = slope(k + 1, c) * h; return (2 * u ** 3 - 3 * u * u + 1) * p + (u ** 3 - 2 * u * u + u) * m0 + (3 * u * u - 2 * u ** 3) * q + (u ** 3 - u * u) * m1; };
      table.push([v(1), v(2), v(3), v(4) * RAD, v(5), u > .5 ? K[k + 1][6] : K[k][6], 0, 0, 0]);
    }
    let prev = Math.PI / 2; table.forEach((r, i) => { const q = table[Math.min(table.length - 1, i + 1)], o = table[Math.max(0, i - 1)], dx = q[0] - o[0], dy = -(q[1] - o[1]) / Math.sin(r[3]), v = Math.hypot(dx, dy); r[8] = v / 2; if (v > .8) { let h = Math.atan2(dy, dx); while (h - prev > Math.PI) h -= TAU; while (h - prev < -Math.PI) h += TAU; prev = h; } r[6] = prev; });
    const blur = (c, n) => { const v = table.map((r) => r[c]); table.forEach((r, i) => { let t = 0, w = 0; for (let q = -n; q <= n; q++) { const x = v[i + q]; if (x == null) continue; const g = n + 1 - Math.abs(q); t += x * g; w += g; } r[c] = t / w; }); };
    blur(6, 5); table.forEach((r, i) => { const q = table[Math.min(table.length - 1, i + 3)], o = table[Math.max(0, i - 3)]; let l = 0; for (let n = Math.max(0, i - 3); n < Math.min(table.length, i + 3); n++) l += table[n][8]; r[7] = r[4] < .1 ? 0 : clamp(-(q[6] - o[6]) / Math.max(l, 12) * r[2] * .85, -.75, .75); }); blur(7, 6);
    goal = now = clamp(scrollY, 0, end); apart(scrollY, vh); place();
  }
  const TAU = Math.PI * 2;
  const at = (y) => { const f = clamp(y / STEP, 0, table.length - 1.001), i = Math.floor(f), t = f - i, a = table[i], b = table[i + 1] || a; return a.map((v, c) => (c === 5 ? v : v + (b[c] - v) * t)); };
  function place() {
    const [x, c, span, elev, alt, front, h, roll] = at(now), y = c - hold(now), side = +craft.dataset.side, turn = Math.PI * (1 - face) / 2;
    craft.style.transform = `translate(${x - side / 2}px, ${y - side / 2}px) scale(${span / (side * 35 / 54)})`; fly.classList.toggle("front", front === 1);
    draw3d({ heading: h + turn, roll: roll * face + Math.sin(turn) * .6, pitch: alt > .02 && alt < .98 ? .07 : 0, elev, shade: .42 * (1 - Math.min(1, alt * 1.4)), alt: 1.5 + alt * 16 });
    const g = trail.getContext("2d"), d = trail.width / root.clientWidth, way = face >= 0 ? 1 : -1; g.setTransform(d, 0, 0, d, 0, 0); g.clearRect(0, 0, trail.width, trail.height); if (alt < .3) return;
    let l = 0, o = null; const max = B * 3.6, P = []; for (let q = now; q >= 0 && q < table.length * STEP && l < max; q -= STEP * way) { const r = at(q), v = [r[0], r[1] - hold(now), r[2], r[6], r[4], r[3]]; if (o) l += Math.hypot(v[0] - o[0], v[1] - o[1]); o = v; if (r[4] < .3) break; P.push([...v, l]); }
    g.lineCap = "butt"; for (const e of [-1, 1]) for (let i = 1; i < P.length; i++) { const p = P[i - 1], q = P[i], n = p[6], from = p[2] * .5; if (n < from) continue; const o1 = e * p[2] * .165, o2 = e * q[2] * .165, f = 1 - n / max; g.strokeStyle = `rgb(222 238 250 / ${(.42 * f * Math.min(1, (n - from) / 30) * Math.abs(face)).toFixed(3)})`; g.lineWidth = 1.5 + 6 * (1 - f); g.beginPath(); g.moveTo(p[0] + Math.sin(p[3]) * o1, p[1] + Math.cos(p[3]) * Math.sin(p[5]) * o1); g.lineTo(q[0] + Math.sin(q[3]) * o2, q[1] + Math.cos(q[3]) * Math.sin(q[5]) * o2); g.stroke(); }
  }
  function tick(ms) {
    raf = 0; const dt = Math.min(.05, Math.max(.001, (ms - then) / 1000)), d = goal - now; then = ms; if (Math.abs(d) > 6) dirn = Math.sign(d); now += Math.abs(d) < .3 ? d : d * (1 - Math.exp(-dt / .17)); face += clamp(dirn - face, -dt * 3.2, dt * 3.2); place();
    if (now !== goal || face !== dirn) raf = requestAnimationFrame(tick);
  }
  function scroll() { apart(scrollY, innerHeight); if (!draw3d) return; goal = clamp(scrollY, 0, root.scrollHeight - innerHeight); if (!raf) { then = performance.now(); raf = requestAnimationFrame(tick); } }

  touchdown(); if (live) { root.classList.add("live"); sheets.forEach((n, i) => n.style.setProperty("--k", i)); steps.forEach((n, i) => { n.dataset.n = `${i + 1} / 4`; }); }
  addEventListener("awr:lang", (e) => draw(e.detail)); draw(root.dataset.lang);
  wind();
  if (live) { addEventListener("scroll", scroll, { passive: true }); let w = 0; const again = () => { clearTimeout(w); w = setTimeout(layout, 120); }; addEventListener("resize", again); addEventListener("load", again); new ResizeObserver(again).observe($("#main")); document.fonts.ready.then(again); }
})();
