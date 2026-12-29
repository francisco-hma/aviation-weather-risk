/* Landing page: language, charts (every number comes from data.js, written by scripts/render_readme.py) and the four drawings. */
(() => {
  const D = window.AWR_STORY, root = document.documentElement, q = new URLSearchParams(location.search);
  const $ = (s, el = document) => el.querySelector(s), $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const T = {
    en: { x: "What the forecast said", y: "How often it happened", raw: "Raw forecast", own: "My model", perfect: "perfect", said: "said", was: "happened",
      raw_ref: "Against the raw forecast", stay_ref: "Against “the next hours will be like now”", usual_ref: "Against “what is usual on this date”",
      md: "Wind, Madrid", mg: "Wind, Málaga", now_w: "Wind, next 6 h", now_f: "Fog, next 6 h", iagos: "Contrail conditions, on airliners", sound: "Contrail conditions, on balloons", fog: "Fog, Madrid",
      fc: "Forecast, on average", ob: "Measured by the aircraft", limit: "limit", hit: "It was right", false_alarm: "False alarm", bars: "forecast", gust: "gust" },
    es: { x: "Lo que decía el pronóstico", y: "Cuántas veces ocurrió", raw: "Pronóstico en bruto", own: "Mi modelo", perfect: "perfecto", said: "decía", was: "ocurrió",
      raw_ref: "Frente al pronóstico en bruto", stay_ref: "Frente a «las próximas horas serán como ahora»", usual_ref: "Frente a «lo normal en esta fecha»",
      md: "Viento, Madrid", mg: "Viento, Málaga", now_w: "Viento, próximas 6 h", now_f: "Niebla, próximas 6 h", iagos: "Condiciones de estelas, en aviones", sound: "Condiciones de estelas, en globos", fog: "Niebla, Madrid",
      fc: "Pronóstico, de media", ob: "Medido por los aviones", limit: "límite", hit: "Acertó", false_alarm: "Falsa alarma", bars: "pronóstico", gust: "racha" },
  };
  let lang = "en";
  const pct = (x, d = 0) => x.toFixed(d).replace(".", lang === "es" ? "," : ".") + "\u00a0%";
  const NS = "http://www.w3.org/2000/svg";
  const el = (p, tag, a = {}, text) => { const n = document.createElementNS(NS, tag); for (const k in a) n.setAttribute(k, a[k]); if (text != null) n.textContent = text; p.append(n); return n; };

  function reliability() {
    const t = T[lang], svg = $("#rel"), W = Math.min(560, Math.max(300, $(".plot").clientWidth)), H = Math.round(W * .82), L = 52, R = 12, TP = 12, B = 52;
    svg.replaceChildren(); svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
    const X = (v) => L + v * (W - L - R), Y = (v) => H - B - v * (H - B - TP);
    for (const v of [0, .25, .5, .75, 1]) {
      el(svg, "line", { x1: X(0), x2: X(1), y1: Y(v), y2: Y(v), stroke: "var(--line)" });
      el(svg, "text", { x: L - 8, y: Y(v) + 5, "text-anchor": "end" }, pct(v * 100));
      el(svg, "text", { x: X(v), y: H - B + 22, "text-anchor": v === 1 ? "end" : "middle" }, pct(v * 100));
    }
    el(svg, "text", { x: X(.5), y: H - 6, "text-anchor": "middle" }, t.x);
    el(svg, "text", { x: X(0) + 8, y: TP + 14 }, "↑ " + t.y);
    el(svg, "line", { x1: X(0), y1: Y(0), x2: X(1), y2: Y(1), stroke: "var(--ref)", "stroke-dasharray": "3 5" });
    const path = (pts) => pts.map(([a, b], i) => `${i ? "L" : "M"}${X(a).toFixed(1)} ${Y(b).toFixed(1)}`).join("");
    for (const [k, c] of [["raw", "var(--raw)"], ["own", "var(--own)"]]) {
      el(svg, "path", { d: path(D.curves[k]), fill: "none", stroke: c, "stroke-width": 3, "stroke-linejoin": "round", "stroke-linecap": "round" });
      const [a, b] = D.marks[k];
      el(svg, "circle", { cx: X(a), cy: Y(b), r: 6.5, fill: c, stroke: "var(--card)", "stroke-width": 2.5 });
    }
    const low = X(1) - X(0) < 300; // on a phone the name goes under the curve, set from the right edge
    el(svg, "text", { x: low ? X(1) : X(.70), y: low ? Y(.27) : Y(.49), class: "on", "text-anchor": low ? "end" : "start" }, t.raw); if (!low) el(svg, "line", { x1: X(.665), x2: X(.69), y1: Y(.505), y2: Y(.505), stroke: "var(--raw)", "stroke-width": 3 });
    el(svg, "text", { x: X(.57), y: Y(.80), class: "on", "text-anchor": "end" }, t.own); el(svg, "line", { x1: X(.58), x2: X(.605), y1: Y(.815), y2: Y(.815), stroke: "var(--own)", "stroke-width": 3 });
    el(svg, "text", { x: X(.14), y: Y(.20), transform: `rotate(${-Math.atan2(Y(0) - Y(1), X(1) - X(0)) * 180 / Math.PI} ${X(.14)} ${Y(.20)})`, style: "font-size:13px" }, t.perfect);
    const tip = $(".tip"), box = $(".plot"), dot = el(svg, "circle", { r: 5, fill: "var(--text)", visibility: "hidden" });
    const hit = el(svg, "rect", { x: L, y: TP, width: W - L - R, height: H - B - TP, fill: "transparent" });
    hit.onpointermove = (e) => {
      const r = svg.getBoundingClientRect(), s = W / r.width, px = (e.clientX - r.left) * s, py = (e.clientY - r.top) * s;
      let best = null;
      for (const k of ["raw", "own"]) for (const p of D.curves[k]) { const d = Math.hypot(X(p[0]) - px, Y(p[1]) - py); if (!best || d < best.d) best = { d, k, p }; }
      dot.setAttribute("cx", X(best.p[0])); dot.setAttribute("cy", Y(best.p[1])); dot.setAttribute("visibility", "visible");
      tip.textContent = `${t[best.k]}: ${t.said} ${pct(best.p[0] * 100)}, ${t.was} ${pct(best.p[1] * 100)}`; tip.hidden = false;
      const w = tip.offsetWidth / 2, bw = box.clientWidth;
      tip.style.left = Math.min(bw - w, Math.max(w, X(best.p[0]) / s)) + "px"; tip.style.top = Y(best.p[1]) / s + "px";
    };
    hit.onpointerleave = () => { tip.hidden = true; dot.setAttribute("visibility", "hidden"); };
  }

  function bars() {
    const t = T[lang], box = $("#bars"), max = 66; box.replaceChildren();
    for (const g of D.bars) {
      const h = document.createElement("h4"); h.textContent = t[g.ref]; box.append(h);
      for (const [k, v, lo, hi] of g.rows) {
        const r = document.createElement("div"); r.className = "row";
        const end = Math.max(v, hi ?? 0), w = (x) => (100 * x / max).toFixed(2) + "%";
        r.innerHTML = `<span></span><div class="track"><i style="width:${w(v)}"></i>${lo == null ? "" : `<s style="left:${w(lo)};width:${w(hi - lo)}"></s>`}<b style="left:calc(${w(end)} + 8px)"></b></div>`;
        $("span", r).textContent = t[k]; $("b", r).textContent = pct(v);
        r.title = lo == null ? pct(v) : `${pct(v)} (${pct(lo)} – ${pct(hi)})`; box.append(r);
      }
    }
  }

  function pair() {
    const t = T[lang], box = $("#ctr"); box.replaceChildren();
    for (const [k, v, c] of [["fc", D.contrail.forecast, "var(--own)"], ["ob", D.contrail.observed, "var(--ref)"]]) {
      const d = document.createElement("div"); d.innerHTML = `<span><em style="font-style:normal"></em><strong></strong></span><i style="width:${v * 4}%;background:${c}"></i>`;
      $("em", d).textContent = t[k]; $("strong", d).textContent = pct(v); box.append(d);
    }
  }

  function cases() {  // the two days of results/phase7/panel/cases.json: only the hours that are scored
    const t = T[lang], box = $("#cases"), W = 500, H = 178, base = 116, top = 92; box.replaceChildren();
    for (const c of D.cases) {
      const d = document.createElement("div"), good = c.id === "hit"; d.className = "day"; d.innerHTML = "<em></em><h3></h3>";
      $("em", d).textContent = t[c.id]; $("em", d).style.color = good ? "#5fd3a8" : "#ffb98a";
      $("h3", d).textContent = new Date(c.day + "T12:00:00Z").toLocaleDateString(lang === "es" ? "es-ES" : "en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
      const svg = el(d, "svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": c.rows.map((r) => `${r.h} h: ${t.bars} ${pct(r.p * 100)}, ${t.gust} ${r.gust} kt`).join("; ") }), bw = W / c.rows.length;
      c.rows.forEach((r, i) => {
        const x = (i + .5) * bw, h = Math.max(3, r.p * top), hot = r.p >= .4, mid = r.p >= .1;
        el(svg, "rect", { style: `--b:${i}`, x: i * bw + 4, y: base - h, width: bw - 8, height: h, rx: 5, fill: hot ? "#d95f0e" : mid ? "#e0a100" : "var(--rail)" });
        el(svg, "text", { x, y: base - h - 7, "text-anchor": "middle", class: "on" }, r.p > .99 ? ">\u200999\u00a0%" : pct(r.p * 100));
        el(svg, "text", { x, y: base + 18, "text-anchor": "middle", style: "font-size:13px" }, `${String(r.h).padStart(2, "0")} h`);
        el(svg, "circle", { cx: x, cy: base + 43, r: 15, fill: r.over ? "#d95f0e" : "#12303a", stroke: r.over ? "#ffb27a" : "#2f7f74", "stroke-width": 1.5 });
        el(svg, "text", { x, y: base + 48, "text-anchor": "middle", class: "on" }, r.gust);
      });
      box.append(d);
    }
  }

  function drawings() {  // illustrations of the method, not data
    const t = T[lang]; let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647, gauss = () => (rnd() + rnd() + rnd() + rnd() - 2);
    const a = $("#s1"); a.replaceChildren(); const lim = 58;
    for (let i = 0; i < 82; i++) {
      const g = gauss(), h = gauss(); let p = "M14 104", over = false;
      for (let k = 1; k <= 12; k++) { const f = k / 12, y = 104 - 30 * f - g * 38 * f - h * 9 * Math.sin(k * .9 + g * 3) * f; if (k > 7 && y < lim) over = true; p += `L${14 + 232 * f} ${y.toFixed(1)}`; }
      el(a, "path", { d: p, fill: "none", stroke: over ? "var(--raw)" : "var(--faint)", "stroke-opacity": over ? .75 : .45, "stroke-width": 1.1 });
    }
    el(a, "line", { x1: 14, x2: 246, y1: lim, y2: lim, stroke: "var(--text)", "stroke-dasharray": "4 4" }); el(a, "text", { x: 14, y: lim - 8, class: "on", style: "font-size:13px" }, t.limit);
    const b = $("#s2"); b.replaceChildren();
    const g2 = el(b, "g", { transform: "rotate(-24 130 82)" }); el(g2, "rect", { x: 22, y: 69, width: 216, height: 26, rx: 3, fill: "var(--tarmac)" });
    for (let i = 0; i < 7; i++) el(g2, "rect", { x: 54 + i * 24, y: 81, width: 13, height: 2.5, fill: "#fff" });
    for (const x of [28, 224]) for (let i = 0; i < 4; i++) el(g2, "rect", { x, y: 72 + i * 5.6, width: 9, height: 2.6, fill: "#fff" });
    const arrow = (p, x1, y1, x2, y2, c, w) => { const an = Math.atan2(y2 - y1, x2 - x1); el(p, "line", { x1, y1, x2: x2 - 7 * Math.cos(an), y2: y2 - 7 * Math.sin(an), stroke: c, "stroke-width": w, "stroke-linecap": "round" });
      el(p, "path", { d: `M${x2} ${y2}L${x2 - 13 * Math.cos(an - .45)} ${y2 - 13 * Math.sin(an - .45)}L${x2 - 13 * Math.cos(an + .45)} ${y2 - 13 * Math.sin(an + .45)}Z`, fill: c }); };
    arrow(g2, 72, 12, 130, 68, "var(--ref)", 3); arrow(g2, 130, 12, 130, 68, "var(--raw)", 4); el(g2, "line", { x1: 72, x2: 130, y1: 12, y2: 12, stroke: "var(--ref)", "stroke-dasharray": "3 4" });
    const c = $("#s3"); c.replaceChildren(); const X = (v) => 22 + v * 2.16;
    el(c, "line", { x1: X(0), x2: X(100), y1: 92, y2: 92, stroke: "var(--rail)", "stroke-width": 6, "stroke-linecap": "round" });
    const [rp, ro] = D.marks.raw.map((v) => v * 100);
    el(c, "path", { d: `M${X(rp)} 80C${X(rp)} 44 ${X(ro)} 44 ${X(ro)} 74`, fill: "none", stroke: "var(--text)", "stroke-width": 2 }); el(c, "path", { d: `M${X(ro)} 80l-5 -9h10z`, fill: "var(--text)" });
    el(c, "circle", { cx: X(rp), cy: 92, r: 9, fill: "var(--raw)" }); el(c, "circle", { cx: X(ro), cy: 92, r: 9, fill: "var(--own)" });
    el(c, "text", { x: X(rp), y: 124, "text-anchor": "middle", class: "on" }, pct(rp)); el(c, "text", { x: X(ro), y: 124, "text-anchor": "middle", class: "on" }, pct(ro));
    const d = $("#s4"); d.replaceChildren();
    el(d, "line", { x1: 48, x2: 212, y1: 78, y2: 78, stroke: "var(--rail)", "stroke-width": 3 });
    el(d, "circle", { cx: 48, cy: 78, r: 26, fill: "var(--own)" }); el(d, "rect", { x: 38, y: 75, width: 20, height: 15, rx: 3, fill: "#06101a" }); el(d, "path", { d: "M42 75v-5a6 6 0 0 1 12 0v5", fill: "none", stroke: "#06101a", "stroke-width": 3 });
    el(d, "circle", { cx: 212, cy: 78, r: 26, fill: "var(--card)", stroke: "var(--text)", "stroke-width": 2.5 }); el(d, "path", { d: "M201 79l8 8 15 -17", fill: "none", stroke: "var(--text)", "stroke-width": 3.5, "stroke-linecap": "round", "stroke-linejoin": "round" });
    for (const x of [100, 130, 160]) el(d, "circle", { cx: x, cy: 78, r: 4, fill: "var(--ref)" });
  }

  function setLang(l) {
    lang = l === "es" ? "es" : "en"; root.lang = lang; root.dataset.lang = lang;
    $$("[data-set]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.set === lang)));
    $$("[data-v]").forEach((n) => { const v = D.text[n.dataset.v]; n.textContent = (typeof v === "object" ? v[lang] : v).replaceAll(" ", "\u00a0"); });
    for (const page of ["panel/index.html", "live/index.html"]) {  // the saved example, and the daily copy of the branch ``live``
      $$(`a[href^="${page}"]`).forEach((a) => { a.href = `${page}#s=summary&l=${lang}`; });
    }
    $("[data-pdf]").href = `summary.${lang}.pdf`;
    const vid = $("[data-tour]"), src = `img/tour.${lang}.mp4`;
    if (vid.getAttribute("src") !== src) { vid.poster = `img/tour.${lang}.jpg`; vid.src = src; if (!matchMedia("(prefers-reduced-motion: reduce)").matches) vid.play().catch(() => {}); }
    cases(); reliability(); bars(); pair(); drawings(); root.dataset.ready = "1"; dispatchEvent(new CustomEvent("awr:lang", { detail: lang }));
  }
  $$("[data-set]").forEach((b) => b.addEventListener("click", () => setLang(b.dataset.set)));
  let last = innerWidth; addEventListener("resize", () => { if (innerWidth !== last) { last = innerWidth; reliability(); } });
  if (q.get("card")) root.dataset.card = q.get("card");
  setLang(q.get("lang") || ((navigator.language || "").toLowerCase().startsWith("es") ? "es" : "en"));
})();
