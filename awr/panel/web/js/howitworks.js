/* Panel, «How it works» screen (id ``how``): the whole system drawn in three depths, from ``static/how_<lang>`` (awr/panel/data/how_it_works.json).
 *
 * Presentation only.  Every sentence, number and verdict comes from that file (made by scripts/render_how_it_works.py); this script only draws
 * and navigates: level 1 = the overview (one row per hazard), level 2 = the step-by-step path of one hazard, level 3 = the architecture of one
 * model, drawn from its real parameters (a parameter that the file does not carry is not drawn).  Words of the drawings («inputs», «sum»…) are
 * interface texts (``how.*`` in the dictionaries); their numbers are the file's.
 *
 * The route is the key ``v`` of the fragment: ``#s=how`` (level 1), ``#s=how&v=wind`` (2), ``#s=how&v=wind/v5`` (3).
 * The pure half (``AWR.how``) needs no DOM and is tested with ``node --test`` (tests/js/howitworks.test.js).
 */
(function (root) {
  'use strict';
  const AWR = (root.AWR = root.AWR || {});
  const how = (AWR.how = AWR.how || {});

  // =================================================================== pure half: route, validation, text layout
  /** Parameters a drawing needs, by type of glyph: a model without one of them is reported by ``validate`` (and its glyph is not drawn). */
  const GLYPHS = {
    mlp: ['inputs', 'hidden', 'outputs'],
    boost: ['inputs', 'trees', 'depth'],
    boost_leaves: ['inputs', 'trees_wind', 'trees_fog'],
    stages: ['inputs', 'stages', 'depth', 'trees'],
    logit: [],
    gru: ['steps', 'step_inputs', 'static_inputs', 'hidden', 'outputs'],
    proc: ['window_days', 'min_days', 'clip_low', 'clip_high'],
    mean: [],
  };
  const KNOWN_CLASSES = ['ok', 'partial', 'bad', 'retro', 'neutral', 'unverified'];

  const hazardIds = (doc) => doc.rows.map((r) => r.id);
  const modelIds = (doc) => Object.keys(doc.models);

  /** ``"wind/v5"`` -> ``{level: 3, hazard: 'wind', model: 'wind/v5'}``; anything the document does not have falls back (to the hazard, then to the overview). */
  function parseView(v, doc) {
    const s = String(v || '').replace(/^\/+|\/+$/g, '');
    if (!s) return { level: 1, hazard: null, model: null };
    const [hz] = s.split('/');
    if (!hazardIds(doc).includes(hz)) return { level: 1, hazard: null, model: null };
    if (s !== hz && doc.models[s] && doc.models[s].hazard === hz) return { level: 3, hazard: hz, model: s };
    return { level: 2, hazard: hz, model: null };
  }
  /** Every route of the screen: the overview (''), each hazard, each model. */
  const viewList = (doc) => ['', ...hazardIds(doc), ...modelIds(doc)];
  /** The parent of a route (one step back in the breadcrumbs). */
  function parentView(v, doc) {
    const p = parseView(v, doc);
    return p.level === 3 ? p.hazard : '';
  }
  /** Breadcrumbs: ``[{view, label}]``; the last one is the page itself.  ``label`` is taken from the document (hazard name, model title). */
  function crumbs(v, doc, rootLabel) {
    const p = parseView(v, doc);
    const out = [{ view: '', label: rootLabel }];
    if (p.hazard) out.push({ view: p.hazard, label: doc.rows.find((r) => r.id === p.hazard).name });
    if (p.model) out.push({ view: p.model, label: doc.models[p.model].title });
    return out;
  }
  /** The glyph type of a model, or ``null`` when it is not one the screen can draw. */
  const glyphKind = (model) => (model && Object.prototype.hasOwnProperty.call(GLYPHS, model.type) ? model.type : null);
  /** The parameters of a model's glyph that are not in its ``arch`` (those elements are not drawn). */
  const missingParams = (model) => (glyphKind(model) ? GLYPHS[model.type].filter((k) => !model.arch || model.arch[k] === undefined) : null);
  const archValue = (model, key) => (model.arch && model.arch[key] ? model.arch[key].value : undefined);

  /** Every empty (or blank) text of the document, as a path; the drawing never shows an empty box. */
  function emptyTexts(node, path = '') {
    const out = [];
    if (typeof node === 'string') { if (!node.trim()) out.push(path); }
    else if (Array.isArray(node)) node.forEach((x, i) => out.push(...emptyTexts(x, `${path}[${i}]`)));
    else if (node && typeof node === 'object') for (const k of Object.keys(node)) out.push(...emptyTexts(node[k], path ? `${path}.${k}` : k));
    return out;
  }

  /** What would stop the screen from drawing a document: ``[]`` when it is all right. */
  function validate(doc) {
    const bad = [];
    for (const k of ['glossary', 'howto', 'rows', 'pipelines', 'models', 'caveats', 'windows']) if (!doc[k]) bad.push(`missing ${k}`);
    if (bad.length) return bad;
    bad.push(...emptyTexts(doc).map((p) => `empty text ${p}`));
    if (doc.rows.length !== 6) bad.push(`rows: ${doc.rows.length}, expected 6`);
    const hz = hazardIds(doc);
    for (const r of doc.rows) {
      if (!doc.pipelines[r.id]) bad.push(`no pipeline for ${r.id}`);
      for (const b of r.verdict.badges) if (!KNOWN_CLASSES.includes(b.class)) bad.push(`${r.id}: unknown badge class ${b.class}`);
      for (const m of r.models) if (m.id && !doc.models[m.id]) bad.push(`${r.id}: model ${m.id} is not described`);
      if (r.combination && !doc.models[r.combination.id]) bad.push(`${r.id}: combination ${r.combination.id} is not described`);
    }
    for (const [id, m] of Object.entries(doc.models)) {
      if (!glyphKind(m)) bad.push(`${id}: no glyph for type ${m.type}`);
      else for (const k of missingParams(m)) bad.push(`${id}: parameter ${k} missing`);
      if (!hz.includes(m.hazard)) bad.push(`${id}: unknown hazard ${m.hazard}`);
      if (!m.table || !m.table.length) bad.push(`${id}: no table`);
    }
    for (const [h, p] of Object.entries(doc.pipelines)) {
      const steps = [];
      for (const it of p.flow) (it.lanes ? it.lanes.flatMap((l) => l.steps) : [it]).forEach((s) => steps.push(s));
      for (const s of steps) for (const g of s.go) if (!doc.models[g]) bad.push(`${h}: step ${s.n} goes to ${g}, which is not described`);
    }
    return bad;
  }

  /** Greedy line breaking with an injected width function (the screen passes a canvas measure; node tests pass an estimate). */
  function wrapLines(text, maxW, size, bold, measure) {
    const out = [];
    String(text).replace(/EE\. UU\./g, 'EE. UU.').split('\n').forEach((par) => {
      let cur = '';
      par.split(' ').forEach((w) => {
        const t = cur ? cur + ' ' + w : w;
        if (!cur || measure(t, size, bold) <= maxW) cur = t; else { out.push(cur); cur = w; }
      });
      out.push(cur);
    });
    return out;
  }
  /** «lines of the table of leads»: the proportional length of a bar. */
  const barLen = (v, max, full) => (max > 0 ? Math.max(2, Math.round((v / max) * full)) : 0);
  /** The label of the i-th of ``n`` steps of the GRU: ``t-k`` and ``t0`` (a count, no unit: the unit is in the model's table). */
  const stepLabel = (i, n) => (i === n - 1 ? 't0' : `t−${n - 1 - i}`);
  /** ``0.05`` -> ``0,05`` in Spanish. */
  const num = (v, lang) => (lang === 'es' ? String(v).replace('.', ',') : String(v));
  /** A date of the windows as shown: ``2026-12-03T00:00:00Z`` -> ``2026-12-03``; other forms as they are. */
  const dateShown = (s) => String(s).replace(/T00:00:00Z$/, '');
  /** «**bold** text» -> ``[{b: true, s: 'bold'}, {b: false, s: ' text'}]`` (the plain-words rows of the file carry that markup). */
  function boldParts(text) {
    return String(text).split('**').map((s, i) => ({ b: i % 2 === 1, s })).filter((p) => p.s !== '');
  }

  Object.assign(how, { GLYPHS, KNOWN_CLASSES, parseView, viewList, parentView, crumbs, glyphKind, missingParams, archValue, emptyTexts, validate, wrapLines, barLen, stepLabel, num, dateShown, boldParts, hazardIds, modelIds });

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = how;
    return; // node: the pure half only
  }

  // =================================================================== drawing primitives (colours are the panel's CSS variables: the theme in force wins)
  const NS = 'http://www.w3.org/2000/svg';
  const h = AWR.h;
  const t = AWR.t;
  const K = {
    txt: 'var(--text)', mut: 'var(--text-muted)', line: 'var(--hw-line)', card: 'var(--hw-card)', card2: 'var(--hw-card2)',
    inp: 'var(--hw-inp)', inpF: 'var(--hw-inpf)', inpT: 'var(--hw-inpt)', node: 'var(--hw-node)', ink: 'var(--hw-ink)', web: 'var(--hw-web)',
    warn: 'var(--hw-warn)', warnF: 'var(--hw-warnf)', warnT: 'var(--hw-warnt)',
  };
  const CLS = { ok: 'ok', partial: 'par', bad: 'bad', retro: 'retro', neutral: 'na', unverified: 'na' };
  const el = (p, tag, a = {}, txt) => {
    const e = document.createElementNS(NS, tag);
    for (const k in a) e.setAttribute(k, a[k]);
    if (txt !== undefined && txt !== null) e.textContent = txt;
    p.appendChild(e);
    return e;
  };
  let cv = null, family = '';
  const ensureCanvas = () => {
    if (!cv) { cv = document.createElement('canvas').getContext('2d'); family = getComputedStyle(document.body).fontFamily || 'sans-serif'; }
    return cv;
  };
  /** Width of a text at a size, with 4 % to spare (a webfont that arrives late, a different rasteriser): a text never overflows its box. */
  const tw = (s, size, b) => { const c = ensureCanvas(); c.font = `${b ? '700 ' : '400 '}${size}px ${family}`; return c.measureText(s).width * 1.04; };
  const wrap = (txt, w, size, b) => wrapLines(txt, w, size, b, tw);
  const TH = (txt, w, s = 12, b = false, lh) => wrap(txt, w, s, b).length * (lh || Math.round(s * 1.35));
  /** Text with measured line breaks; (x, y) is the top-left corner (or the anchor); returns the height used. */
  function T(g, txt, x, y, o = {}) {
    const s = o.s || 12, lh = o.lh || Math.round(s * 1.35);
    const L = wrap(txt, o.w || 99999, s, o.b);
    L.forEach((l, i) => el(g, 'text', { x, y: y + Math.round(s * 0.88) + i * lh, 'font-size': s, 'font-weight': o.b ? 700 : 400, fill: o.fill || K.txt, 'text-anchor': o.a || 'start' }, l));
    return L.length * lh;
  }
  function defs(svg) {
    const d = el(svg, 'defs', {});
    [['ar', K.mut], ['arw', K.warn]].forEach(([id, c]) => {
      const m = el(d, 'marker', { id, viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 8, markerHeight: 8, orient: 'auto-start-reverse' });
      el(m, 'path', { d: 'M0 0L10 5L0 10z', fill: c });
    });
  }
  function arrow(g, x1, y1, x2, y2, o = {}) {
    const d = o.curve ? `M${x1} ${y1}C${(x1 + x2) / 2} ${y1} ${(x1 + x2) / 2} ${y2} ${x2} ${y2}` : `M${x1} ${y1}L${x2} ${y2}`;
    return el(g, 'path', { d, fill: 'none', stroke: o.color || K.mut, 'stroke-width': o.w || 1.8, 'stroke-dasharray': o.dash ? '6 4' : '0', 'marker-end': `url(#${o.mk || 'ar'})` });
  }
  const line = (g, x1, y1, x2, y2, c = K.web, w = 1, op = 1) => el(g, 'line', { x1, y1, x2, y2, stroke: c, 'stroke-width': w, opacity: op });
  const rr = (g, x, y, w, hh, o = {}) => el(g, 'rect', Object.assign({ x, y, width: w, height: hh, rx: o.rx === undefined ? 8 : o.rx, fill: o.fill || K.card, stroke: o.stroke || K.line, 'stroke-width': o.sw || 1.3 }, o.dash ? { 'stroke-dasharray': '6 4' } : {}));
  const circ = (g, cx, cy, r, o = {}) => el(g, 'circle', { cx, cy, r, fill: o.fill || K.card, stroke: o.stroke || K.node, 'stroke-width': o.sw || 1.4 });
  function chip(g, x, y, w, txt, o = {}) {
    const L = wrap(txt, w - 14, 12), hh = L.length * 16 + 10;
    rr(g, x, y, w, hh, { rx: 8, fill: K.card, stroke: o.stroke || K.line, sw: 1.3, dash: o.dash });
    L.forEach((l, i) => el(g, 'text', { x: x + 7, y: y + 5 + 11 + i * 16, 'font-size': 12, fill: K.txt }, l));
    return hh;
  }
  /** The text of a verdict badge: its short subject (when it has one) and the verdict, «Madrid (phase 3): success». */
  const badgeText = (b) => (b.subject ? `${b.subject}: ${b.text}` : b.text);
  /** A verdict badge in a box of width ``w``: the colour is the class of the file; returns its height. */
  function badge(g, cls, txt, x, y, w) {
    const c = CLS[cls] || 'na', L = wrap(txt, w - 14, 12, true), hh = L.length * 16 + 8;
    g = el(g, 'g', { class: 'hw-badge', 'data-class': cls });
    el(g, 'rect', { x, y, width: w, height: hh, rx: 5, class: `hw-bd hw-bd-${c}`, 'stroke-width': 1.3 });
    L.forEach((l, i) => el(g, 'text', { x: x + 7, y: y + 4 + 11 + i * 16, 'font-size': 12, 'font-weight': 700, class: `hw-bt hw-bt-${c}` }, l));
    return hh;
  }

  // ----------------------------------------------------------------- glyphs
  /** A binary tree of depth ``d`` (no values in the nodes); ``ill``: dashed, only illustrative. */
  function tree(g, cx, top, w, hh, d, o = {}) {
    const rn = Math.max(2.4, Math.min(7, w / (2 ** d) / 2.6)), dy = hh / d;
    const pos = (L, i) => [cx - w / 2 + (i + 0.5) * w / 2 ** L, top + L * dy];
    for (let L = 0; L < d; L++) for (let i = 0; i < 2 ** L; i++) { const [a, b] = pos(L, i); [0, 1].forEach((k) => { const [c2, d2] = pos(L + 1, 2 * i + k); line(g, a, b, c2, d2, K.web, o.lw || 1.3); }); }
    for (let L = 0; L <= d; L++) for (let i = 0; i < 2 ** L; i++) {
      const [a, b] = pos(L, i);
      if (L < d) circ(g, a, b, rn, { sw: o.lw || 1.3 });
      else el(g, 'rect', { x: a - rn, y: b - rn, width: rn * 2, height: rn * 2, rx: 1.5, fill: K.card2, stroke: K.node, 'stroke-width': o.lw || 1.3 });
    }
  }
  const sigmoidBox = (g, x, cy) => {
    rr(g, x, cy - 20, 44, 40, { rx: 6, fill: K.card2, stroke: K.node });
    const pts = [];
    for (let i = 0; i <= 20; i++) { const u = -5 + i * 0.5; pts.push(`${x + 6 + i * 1.6},${cy + 12 - 1 / (1 + Math.exp(-u)) * 24}`); }
    el(g, 'polyline', { points: pts.join(' '), fill: 'none', stroke: K.ink, 'stroke-width': 1.6 });
  };
  /** Σ → sigmoid → p, starting at x (the left of the sum node); returns the right end. */
  function sumTail(g, x, cy, lab, mini) {
    if (mini) { circ(g, x + 9, cy, 9, { stroke: K.ink }); el(g, 'text', { x: x + 9, y: cy + 4.5, 'text-anchor': 'middle', 'font-size': 12, fill: K.txt }, 'Σ'); arrow(g, x + 20, cy, x + 32, cy); circ(g, x + 41, cy, 8, { stroke: K.ink, sw: 1.2 }); return x + 50; }
    circ(g, x + 20, cy, 20, { stroke: K.ink }); el(g, 'text', { x: x + 20, y: cy + 6, 'text-anchor': 'middle', 'font-size': 18, fill: K.txt }, 'Σ');
    arrow(g, x + 42, cy, x + 64, cy); sigmoidBox(g, x + 66, cy); arrow(g, x + 112, cy, x + 132, cy);
    circ(g, x + 147, cy, 14, { stroke: K.txt }); el(g, 'text', { x: x + 147, y: cy + 5, 'text-anchor': 'middle', 'font-size': 14, 'font-weight': 700, fill: K.txt }, 'p');
    if (lab) {
      T(g, t('how.g.sum'), x + 20, cy + 26, { s: 12, w: 96, fill: K.mut, a: 'middle' });
      T(g, t('how.g.sigmoid'), x + 88, cy + 26, { s: 12, w: 80, fill: K.mut, a: 'middle' });
      T(g, t('how.g.prob'), x + 147, cy + 26, { s: 12, w: 90, fill: K.mut, a: 'middle' });
    }
    return x + 162;
  }
  /** Columns of nodes of a perceptron; cols = [{n, kind: 'in'|'hid'|'out'}]. */
  function mlpNodes(g, x, y, W, H, cols, mini) {
    const nc = cols.length, r = mini ? 3.4 : 9, mx = mini ? 5 : 8, padx = mini ? 8 : 40;
    const xs = cols.map((_, i) => x + padx + i * ((W - 2 * padx) / Math.max(1, nc - 1)));
    const yc = y + H / 2;
    const pts = cols.map((c) => {
      const shown = Math.min(c.n, mx), sp = Math.min(mini ? 11 : 34, (H - 10) / shown), ys = [];
      for (let i = 0; i < shown; i++) ys.push(yc + (i - (shown - 1) / 2) * sp);
      return { ys, more: c.n > mx };
    });
    for (let ci = 0; ci < nc - 1; ci++) pts[ci].ys.forEach((a) => pts[ci + 1].ys.forEach((b) => line(g, xs[ci], a, xs[ci + 1], b, K.web, 1, 0.55)));
    cols.forEach((c, ci) => {
      const sty = c.kind === 'in' ? { fill: K.inpF, stroke: K.inp } : c.kind === 'out' ? { fill: K.card2, stroke: K.txt } : { fill: K.card, stroke: K.node };
      pts[ci].ys.forEach((yy) => circ(g, xs[ci], yy, r, Object.assign({ sw: mini ? 1 : 1.5 }, sty)));
      if (pts[ci].more && !mini) el(g, 'text', { x: xs[ci], y: pts[ci].ys[pts[ci].ys.length - 1] + 26, 'text-anchor': 'middle', 'font-size': 20, fill: K.mut }, '⋮');
    });
    return { xs, pts, r };
  }
  const mlpCols = (m) => {
    const hid = [].concat(how.archValue(m, 'hidden') === undefined ? [] : how.archValue(m, 'hidden'));
    return [{ n: how.archValue(m, 'inputs'), kind: 'in' }, ...hid.map((n) => ({ n, kind: 'hid' })), { n: how.archValue(m, 'outputs'), kind: 'out' }];
  };

  /** Mini glyph (130 x 66 or the box given): the shape of the model, with no text and no number. */
  function mini(g, m, x, y, w, hh) {
    const type = m ? how.glyphKind(m) : 'proc';
    if (type === 'boost') {
      const d = how.archValue(m, 'depth'), tw0 = (w - 50) / 2.5;
      tree(g, x + tw0 / 2, y + 4, Math.min(tw0 - 8, 54), hh - 10, d, { lw: 1 });
      tree(g, x + tw0 * 1.5, y + 4, Math.min(tw0 - 8, 54), hh - 10, d, { lw: 1 });
      el(g, 'text', { x: x + tw0 * 2.25, y: y + hh * 0.55, 'text-anchor': 'middle', 'font-size': 18, fill: K.mut }, '···');
      sumTail(g, x + w - 52, y + hh * 0.45, false, true);
    } else if (type === 'stages') {
      const n = how.archValue(m, 'stages'), sw = (w - 8) / n - 8;
      for (let i = 0; i < n; i++) { const sx = x + 4 + i * (sw + 8); rr(g, sx, y + 2, sw, hh - 4, { rx: 5, fill: K.card2 }); tree(g, sx + sw / 2, y + 9, Math.min(sw - 10, 36), hh - 22, how.archValue(m, 'depth'), { lw: 1 }); if (i < n - 1) arrow(g, sx + sw + 1, y + hh / 2, sx + sw + 7, y + hh / 2, { w: 1.1 }); }
    } else if (type === 'mlp') {
      mlpNodes(g, x, y, w, hh, mlpCols(m).map((c) => ({ n: Math.min(c.n, 7), kind: c.kind })), true);
    } else if (type === 'logit') {
      const cy = y + hh / 2, n = 7, sp = Math.min(8, (hh - 6) / n);
      for (let i = 0; i < n; i++) { const yy = cy + (i - (n - 1) / 2) * sp; line(g, x + 14, yy, x + w * 0.5, cy, K.web, 1, 0.6); rr(g, x + 4, yy - 2.6, 8, 5.2, { rx: 2, fill: K.inpF, stroke: K.inp, sw: 0.9 }); }
      sumTail(g, x + w * 0.5 - 9, cy, false, true);
    } else if (type === 'gru') {
      const k = 5, cw = (w - 10) / k;
      for (let i = 0; i < k; i++) { const cx = x + 5 + i * cw; rr(g, cx + 3, y + 2, cw - 10, 12, { rx: 3, fill: K.inpF, stroke: K.inp, sw: 1 }); rr(g, cx + 3, y + 22, cw - 10, hh - 30, { rx: 5, fill: K.card, stroke: K.node, sw: 1.2 }); line(g, cx + cw / 2 - 2, y + 14, cx + cw / 2 - 2, y + 22, K.web, 1); if (i < k - 1) arrow(g, cx + cw - 7, y + 22 + (hh - 30) / 2, cx + cw + 2, y + 22 + (hh - 30) / 2, { w: 1.1 }); }
    } else if (type === 'boost_leaves') {
      const k = 6, bw0 = (w - 16) / k;
      for (let i = 0; i < k; i++) rr(g, x + 8 + i * bw0, y + hh - 6 - (18 + ((i * 7) % 20)), bw0 - 5, 18 + ((i * 7) % 20), { rx: 2, fill: K.inpF, stroke: K.inp, sw: 1 });
      line(g, x + 6, y + hh - 5, x + w - 6, y + hh - 5, K.web, 1);
    } else if (type === 'mean') {
      circ(g, x + w / 2, y + hh / 2, Math.min(hh / 2 - 2, 24), { fill: K.card2, stroke: K.ink, sw: 1.8 });
      el(g, 'text', { x: x + w / 2, y: y + hh / 2 + 4, 'text-anchor': 'middle', 'font-size': 12, 'font-weight': 700, fill: K.txt }, t('how.g.mean'));
    } else { // proc, rule: three anonymous steps
      const n = 3, bh = (hh - 8 - (n - 1) * 5) / n;
      rr(g, x + 4, y + 1, w - 8, hh - 2, { rx: 6, fill: K.card2, stroke: K.mut, sw: 1 });
      for (let i = 0; i < n; i++) { rr(g, x + 12, y + 5 + i * (bh + 5), w - 24, bh, { rx: 3, fill: K.card, stroke: K.web, sw: 1 }); if (i < n - 1) arrow(g, x + w / 2, y + 5 + i * (bh + 5) + bh, x + w / 2, y + 5 + (i + 1) * (bh + 5), { w: 1 }); }
    }
  }

  /** The shape of the output (no colours of probability, no values). */
  function outGlyph(g, kind, x, y, w, hh) {
    const S = K.ink, F = K.card2;
    if (kind === 'grid') { const c = 8, r = 3, cw = (w - (c - 1) * 3) / c, rh = (hh - (r - 1) * 3) / r; for (let j = 0; j < r; j++) for (let i = 0; i < c; i++) rr(g, x + i * (cw + 3), y + j * (rh + 3), cw, rh, { rx: 2, fill: F, stroke: S, sw: 1 }); }
    else if (kind === 'one') rr(g, x + w * 0.3, y + hh * 0.15, w * 0.4, hh * 0.7, { rx: 5, fill: F, stroke: S, sw: 1.3 });
    else if (kind === 'levels') { const n = 5, rh = (hh - (n - 1) * 4) / n; for (let j = 0; j < n; j++) rr(g, x + w * 0.1, y + j * (rh + 4), w * 0.8, rh, { rx: 3, fill: F, stroke: S, sw: 1.2 }); }
    else if (kind === 'grid32') { const c = 2, r = 3, cw = (w * 0.7 - 3) / c, rh = (hh - (r - 1) * 3) / r; for (let j = 0; j < r; j++) for (let i = 0; i < c; i++) rr(g, x + w * 0.15 + i * (cw + 3), y + j * (rh + 3), cw, rh, { rx: 3, fill: F, stroke: S, sw: 1.2 }); }
    else if (kind === 'leadsgrid') { const cw = (w - 5 * 4) / 6; for (let i = 0; i < 6; i++) rr(g, x + i * (cw + 4), y + hh * 0.1, cw, hh * 0.8, { rx: 3, fill: F, stroke: S, sw: 1.2 }); }
  }

  // =================================================================== level 1: the whole system
  const CL = { dat: [14, 136], var: [172, 140], mod: [332, 384], out: [736, 150], ver: [904, 106], vrd: [1022, 230] };
  const VW = 1264;
  const hazardColor = (id) => `var(--hw-h-${id})`;

  function link(g, label, fn) {
    g.setAttribute('class', (g.getAttribute('class') || '') + ' hw-hit');
    g.setAttribute('role', 'link'); g.setAttribute('tabindex', '0'); g.setAttribute('aria-label', label);
    g.addEventListener('click', (e) => { e.stopPropagation(); fn(); });
    g.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); e.stopPropagation(); fn(); } });
  }

  function level1(doc, go) {
    const wrapEl = h('div', { class: 'hw-svgwrap' });
    const svg = el(wrapEl, 'svg', { viewBox: `0 0 ${VW} 1000`, class: 'hw-svg', role: 'img', 'aria-label': t('how.l1.aria') });
    defs(svg);
    const heads = [['dat', 'DATA'], ['var', 'VARIABLES'], ['mod', 'MODEL'], ['out', 'OUTPUT'], ['ver', 'VERIFIED'], ['vrd', 'VERDICT']];
    heads.forEach(([k, id]) => {
      const lab = t('how.col.' + k);
      const w = CL[k][1] + (k === 'ver' ? 8 : 0);
      wrap(lab, w, 12, true).forEach((p, i) => el(svg, 'text', { x: CL[k][0], y: 16 + i * 15, 'font-size': 12, 'font-weight': 700, fill: K.mut, 'letter-spacing': 0.5 }, p));
      void id;
    });
    let Y = 44;
    doc.rows.forEach((row) => {
      const g = el(svg, 'g', {});
      const top = Y, c0 = top + 36;
      let maxH = 0;
      // DATA
      let yy = c0;
      row.data.forEach((d) => { yy += chip(g, CL.dat[0], yy, CL.dat[1], d, { stroke: hazardColor(row.id) }) + 6; });
      maxH = Math.max(maxH, yy - c0);
      // VARIABLES
      let vh = 10;
      const vg = el(g, 'g', {});
      row.variables.forEach((v) => {
        el(vg, 'text', { x: CL.var[0] + 10, y: c0 + vh + 22, 'font-size': 24, 'font-weight': 700, fill: K.inpT }, v.big);
        const th = T(vg, v.text, CL.var[0] + 10, c0 + vh + 30, { s: 12, w: CL.var[1] - 20, fill: K.mut });
        vh += 30 + th + 10;
      });
      const vbox = rr(g, CL.var[0], c0, CL.var[1], vh + 2, { rx: 8 });
      g.insertBefore(vbox, vg);
      maxH = Math.max(maxH, vh + 2);
      // MODEL
      const mods = row.models, stack = mods.some((m) => m.kind === 'rule');
      const centers = [];
      let mh = 0, modRight = CL.mod[0] + CL.mod[1];
      const combW = row.combination ? 66 : 0, avail = CL.mod[1] - (combW ? combW + 6 : 0);
      const modBox = (m, bx, by, bw, bh, stackMode) => {
        const gg = el(g, 'g', {});
        const doc3 = m.id ? doc.models[m.id] : null;
        rr(gg, bx, by, bw, bh, { fill: K.card, stroke: hazardColor(row.id), sw: 1.4, dash: m.kind === 'rule' });
        if (stackMode) {
          mini(gg, doc3, bx + 8, by + 8, 104, bh - 16);
          const th = T(gg, m.title, bx + 122, by + 8, { s: 12, b: true, w: bw - 130 });
          T(gg, m.sub, bx + 122, by + 8 + th + 2, { s: 12, w: bw - 130, fill: K.mut });
        } else {
          mini(gg, doc3, bx + 6, by + 8, bw - 12, 58);
          const th = T(gg, m.title, bx + bw / 2, by + 72, { s: 12, b: true, a: 'middle', w: bw - 12 });
          T(gg, m.sub, bx + bw / 2, by + 72 + th + 1, { s: 12, a: 'middle', w: bw - 12, fill: K.mut });
        }
        if (m.id) link(gg, `${m.title}`, () => go(m.id));
        return gg;
      };
      const boxH = (m, bw, stackMode) => (stackMode ? 100 : 8 + 60 + 8 + TH(m.title, bw - 12, 12, true) + TH(m.sub, bw - 12, 12) + 10);
      let modEndX = CL.mod[0] + CL.mod[1];
      if (stack) {
        const bw = CL.mod[1] - 20;
        let y2 = c0;
        mods.forEach((m) => {
          const bh = Math.max(100, 16 + TH(m.title, bw - 130, 12, true) + TH(m.sub, bw - 130, 12) + 8);
          modBox(m, CL.mod[0], y2, bw, bh, true);
          centers.push(y2 + bh / 2); y2 += bh + 12;
        });
        mh = y2 - c0 - 12 + 4;
        modEndX = CL.mod[0] + bw;
      } else {
        const n = mods.length, cols = n > 3 ? 2 : n, gap = 8;
        const bw = Math.min(n === 1 ? 190 : 999, (avail - gap * (cols - 1)) / cols);
        const rowsN = Math.ceil(n / cols);
        let ytop = c0;
        const heights = [];
        for (let r = 0; r < rowsN; r++) { let bh = 0; for (let k = 0; k < cols && r * cols + k < n; k++) bh = Math.max(bh, boxH(mods[r * cols + k], bw, false)); heights.push(bh); }
        mods.forEach((m, i) => { const r = Math.floor(i / cols), k = i % cols, by = ytop + heights.slice(0, r).reduce((a, b) => a + b + gap, 0); modBox(m, CL.mod[0] + k * (bw + gap), by, bw, heights[r], false); centers.push(by + 30); });
        mh = heights.reduce((a, b) => a + b, 0) + gap * (rowsN - 1) + 4;
        modEndX = CL.mod[0] + cols * bw + gap * (cols - 1) + 2;
        if (row.combination) {
          const cx = CL.mod[0] + avail + 6 + combW / 2, cy = c0 + 34, yl = c0 + heights[0] + 7;
          mods.forEach((_, i) => line(g, CL.mod[0] + i * (bw + gap) + bw / 2, c0 + heights[0], CL.mod[0] + i * (bw + gap) + bw / 2, yl, K.mut, 1.4));
          line(g, CL.mod[0] + bw / 2, yl, cx, yl, K.mut, 1.4); line(g, cx, yl, cx, cy + 25, K.mut, 1.4);
          const gg = el(g, 'g', {});
          circ(gg, cx, cy, 25, { fill: K.card2, stroke: K.ink, sw: 1.8 });
          el(gg, 'text', { x: cx, y: cy + 4, 'text-anchor': 'middle', 'font-size': 12, 'font-weight': 700, fill: K.txt }, t('how.g.mean'));
          link(gg, row.combination.title, () => go(row.combination.id));
          const ch = T(g, row.combination.title, cx, yl + 4, { s: 12, b: true, a: 'middle', w: 100 });
          T(g, row.combination.sub, cx, yl + 4 + ch, { s: 12, a: 'middle', w: 100, fill: K.mut });
          modEndX = cx + 27;
          mh = Math.max(mh, heights[0] + 4 + 4 + ch + TH(row.combination.sub, 100, 12) + 8);
        }
      }
      T(g, t('how.arch_tag'), CL.mod[0], c0 + mh + 2, { s: 12, fill: K.mut, w: CL.mod[1] });
      mh += 18;
      maxH = Math.max(maxH, mh);
      // OUTPUT
      const o = row.output, ow = CL.out[1], gh = 44;
      const labTxt = o.panel_dashed ? doc.glossary.unverified_spain : null;
      const th0 = TH(o.caption, ow - 16, 12, true) + TH(o.sub, ow - 16, 12);
      const boxHt = 8 + gh + 6 + th0 + (labTxt ? 4 + TH(labTxt, ow - 16, 12, true) : 0) + 10;
      const outY = stack ? c0 + 6 : c0;
      const og = el(g, 'g', {});
      rr(og, CL.out[0], outY, ow, boxHt, { fill: o.panel_dashed ? K.warnF : K.card, stroke: o.panel_dashed ? K.warn : K.line, sw: o.panel_dashed ? 2 : 1.3, dash: o.panel_dashed });
      outGlyph(og, o.kind, CL.out[0] + 14, outY + 8, ow - 28, gh);
      let tt = T(og, o.caption, CL.out[0] + 8, outY + 8 + gh + 6, { s: 12, b: true, w: ow - 16 });
      tt += T(og, o.sub, CL.out[0] + 8, outY + 8 + gh + 6 + tt, { s: 12, w: ow - 16, fill: K.mut });
      if (labTxt) T(og, labTxt, CL.out[0] + 8, outY + 8 + gh + 6 + tt + 4, { s: 12, b: true, w: ow - 16, fill: K.warnT });
      maxH = Math.max(maxH, outY + boxHt - c0);
      const oc = outY + 8 + gh / 2;
      // arrows: data -> variables -> model -> output
      if (stack) centers.forEach((cy, i) => arrow(g, modEndX + 2, cy, CL.out[0] - 3, oc, { w: 1.8, mk: mods[i].kind === 'rule' ? 'arw' : 'ar', color: mods[i].kind === 'rule' ? K.warn : K.mut, curve: true }));
      else arrow(g, modEndX, c0 + 34, CL.out[0] - 3, oc, { w: 1.8, curve: true });
      arrow(g, CL.dat[0] + CL.dat[1] + 2, c0 + 30, CL.var[0] - 3, c0 + 30, { w: 1.8 });
      arrow(g, CL.var[0] + CL.var[1] + 2, c0 + 30, CL.mod[0] - 3, c0 + 30, { w: 1.8 });
      // VERIFIED WITH
      let vy = c0;
      row.verified_with.forEach((v) => { vy += chip(g, CL.ver[0], vy, CL.ver[1], v, { stroke: hazardColor(row.id), dash: true }) + 6; });
      maxH = Math.max(maxH, vy - c0);
      arrow(g, CL.ver[0] - 2, c0 + 14, CL.out[0] + ow + 3, oc, { dash: true, w: 1.5, curve: true, color: K.mut });
      // VERDICT
      let vv = c0;
      row.verdict.badges.forEach((b) => { vv += badge(g, b.class, badgeText(b), CL.vrd[0], vv, CL.vrd[1]) + 6; });
      vv += T(g, row.verdict.line, CL.vrd[0], vv + 2, { s: 12, w: CL.vrd[1], fill: K.mut }) + 4;
      maxH = Math.max(maxH, vv - c0);
      // caution
      const cy2 = c0 + maxH + 4, cth = TH('⚠ ' + row.caution, VW - 60, 12, true);
      const rowH = (cy2 - top) + cth + 16;
      const bg = el(g, 'g', {});
      g.insertBefore(bg, g.firstChild);
      el(bg, 'rect', { class: 'hw-rowbg', x: 4, y: top, width: VW - 8, height: rowH, rx: 12, fill: K.card2, stroke: K.line, 'stroke-width': 1.3 });
      el(bg, 'rect', { x: 4, y: top, width: 6, height: rowH, rx: 3, fill: hazardColor(row.id) });
      const title = el(g, 'text', { x: CL.dat[0], y: top + 24, 'font-size': 16, 'font-weight': 700, fill: K.txt }, row.name + '  ▸');
      title.setAttribute('class', 'hw-rowtitle');
      line(g, CL.dat[0], cy2 - 2, VW - 20, cy2 - 2, K.line, 1);
      T(g, '⚠ ' + row.caution, CL.dat[0], cy2 + 3, { s: 12, b: true, w: VW - 60, fill: K.warnT });
      g.dataset.row = row.id;
      // the whole row opens the path of the hazard; the hit rectangle is behind the boxes, which have their own links
      const hit = el(bg, 'rect', { x: 4, y: top, width: VW - 8, height: rowH, rx: 12, fill: 'transparent' });
      void hit;
      g.setAttribute('class', 'hw-row');
      g.setAttribute('role', 'link'); g.setAttribute('tabindex', '0'); g.setAttribute('aria-label', row.name);
      g.addEventListener('click', () => go(row.id));
      g.addEventListener('keydown', (e) => { if (e.target === g && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); go(row.id); } });
      Y += rowH + 10;
    });
    svg.setAttribute('viewBox', `0 0 ${VW} ${Y}`);
    return wrapEl;
  }

  // =================================================================== level 3: the architecture of one model
  const archTag = (g, x, y) => {
    const lab = t('how.arch_tag'), w = tw(lab, 12, true) + 18;
    rr(g, x - w, y, w, 24, { rx: 12, fill: K.card2, stroke: K.mut, sw: 1 });
    el(g, 'text', { x: x - w / 2, y: y + 16, 'text-anchor': 'middle', 'font-size': 12, 'font-weight': 700, fill: K.mut }, lab);
  };
  const inBox = (g, x, y, w, hh, n, label) => {
    rr(g, x, y, w, hh, { rx: 8, fill: K.inpF, stroke: K.inp, sw: 1.4 });
    el(g, 'text', { x: x + w / 2, y: y + hh / 2 + 2, 'text-anchor': 'middle', 'font-size': 26, 'font-weight': 700, fill: K.inpT }, String(n));
    T(g, label, x + w / 2, y + hh / 2 + 12, { s: 12, a: 'middle', w: w - 12, fill: K.inpT });
  };
  const loneLabel = (g, txt, x, y, o = {}) => T(g, txt, x, y, Object.assign({ s: 12, fill: K.mut }, o));

  const DRAW = {};
  DRAW.boost = (g, m, ctx) => {
    const d = how.archValue(m, 'depth'), n = how.archValue(m, 'trees'), inputs = how.archValue(m, 'inputs'), lr = how.archValue(m, 'learning_rate');
    const y0 = 36, H = 330;
    inBox(g, 10, y0 + 60, 150, 100, inputs, t('how.g.inputs'));
    arrow(g, 164, y0 + 110, 200, y0 + 110);
    const R = 1264 - 200 - 205, k = 3, slots = k + 1.5, tw0 = R / slots;
    let cx = 200 + tw0 / 2;
    const th = H - 60;
    for (let i = 0; i < k; i++) { tree(g, cx, y0 + 8, Math.min(tw0 - 40, 150), th - 30, d); loneLabel(g, t('how.g.tree', { n: i + 1 }), cx, y0 + th - 4, { a: 'middle' }); cx += tw0; }
    el(g, 'text', { x: cx - tw0 * 0.1 + tw0 * 0.25, y: y0 + th * 0.4, 'text-anchor': 'middle', 'font-size': 30, fill: K.mut }, '···'); cx += tw0 * 0.5;
    tree(g, cx, y0 + 8, Math.min(tw0 - 40, 150), th - 30, d); loneLabel(g, t('how.g.tree', { n }), cx, y0 + th - 4, { a: 'middle' });
    sumTail(g, 1264 - 206, y0 + th * 0.4, true);
    const line1 = t('how.g.boost_line', { trees: n, depth: d, lr: lr === undefined ? '' : how.num(lr, ctx.lang) });
    T(g, lr === undefined ? t('how.g.boost_line2', { trees: n, depth: d }) : line1, 200, y0 + H, { s: 13, b: true, w: 1000 });
    return y0 + H + 30;
  };
  DRAW.stages = (g, m, ctx) => {
    const y0 = 36, n = how.archValue(m, 'stages'), trees = m.arch.trees, d = how.archValue(m, 'depth'), inputs = how.archValue(m, 'inputs');
    const H = 300;
    inBox(g, 10, y0 + 70, 150, 100, inputs, t('how.g.inputs'));
    arrow(g, 164, y0 + 120, 196, y0 + 120);
    const sw = (1264 - 196 - 230 - (n - 1) * 30) / n;
    trees.forEach((tr, i) => {
      const sx = 200 + i * (sw + 30);
      rr(g, sx, y0, sw, H - 20, { rx: 10, fill: K.card2, stroke: K.line });
      const ref = String(tr.ref).split('.').pop().toUpperCase();
      el(g, 'text', { x: sx + sw / 2, y: y0 + 22, 'text-anchor': 'middle', 'font-size': 13, 'font-weight': 700, fill: K.txt }, t('how.g.stage', { k: i + 1, name: ref }));
      tree(g, sx + sw * 0.28, y0 + 50, Math.min(sw * 0.36, 90), 120, d); tree(g, sx + sw * 0.72, y0 + 50, Math.min(sw * 0.36, 90), 120, d);
      el(g, 'text', { x: sx + sw / 2, y: y0 + 120, 'text-anchor': 'middle', 'font-size': 22, fill: K.mut }, '···');
      T(g, t('how.g.trees_n', { n: tr.value }), sx + sw / 2, y0 + H - 78, { s: 14, b: true, a: 'middle', w: sw - 10 });
      T(g, t('how.g.depth_n', { n: d }), sx + sw / 2, y0 + H - 54, { s: 12, a: 'middle', w: sw - 10, fill: K.mut });
      if (i < n - 1) arrow(g, sx + sw + 3, y0 + 120, sx + sw + 27, y0 + 120);
    });
    const px = 200 + n * sw + (n - 1) * 30 + 14;
    arrow(g, px - 12, y0 + 120, px + 4, y0 + 120, { w: 1.6 });
    circ(g, px + 24, y0 + 120, 18, { stroke: K.ink }); el(g, 'text', { x: px + 24, y: y0 + 127, 'text-anchor': 'middle', 'font-size': 20, fill: K.txt }, '×');
    arrow(g, px + 44, y0 + 120, px + 78, y0 + 120); circ(g, px + 93, y0 + 120, 15, { stroke: K.txt }); el(g, 'text', { x: px + 93, y: y0 + 125, 'text-anchor': 'middle', 'font-size': 14, 'font-weight': 700, fill: K.txt }, 'p');
    void ctx;
    return y0 + H + 4;
  };
  DRAW.mlp = (g, m, ctx) => {
    const y0 = 20, H = 400, cols = mlpCols(m), emb = how.archValue(m, 'embedding'), seeds = how.archValue(m, 'seeds');
    const hasHidden = cols.length > 2;
    const inner = mlpNodes(g, 130, y0 + 60, hasHidden ? 780 : 480, H - 120, cols, false);
    cols.forEach((c, ci) => {
      const lab = c.kind === 'in' ? t('how.g.inputs_n', { n: c.n }) : c.kind === 'out' ? t('how.g.outputs_n', { n: c.n }) : t('how.g.neurons_n', { n: c.n });
      T(g, lab, inner.xs[ci], y0 + H - 44, { s: 12, b: true, a: 'middle', w: 150 });
      if (c.kind === 'hid') T(g, t('how.g.hidden_k', { k: ci }), inner.xs[ci], y0 + H - 26, { s: 12, a: 'middle', w: 150, fill: K.mut });
    });
    if (emb !== undefined) {
      rr(g, inner.xs[0] - 130, y0 + 2, 260, 34, { rx: 8, fill: K.inpF, stroke: K.inp });
      T(g, t('how.g.embedding', { n: emb }), inner.xs[0], y0 + 11, { s: 12, a: 'middle', b: true, fill: K.inpT, w: 250 });
      line(g, inner.xs[0], y0 + 36, inner.xs[0], y0 + 56, K.inp, 1.4);
    }
    if (!hasHidden) T(g, t('how.g.linear'), inner.xs[0] + 160, y0 + 8, { s: 12, b: true, fill: K.mut, w: 420 });
    if (seeds !== undefined) loneLabel(g, t('how.g.seeds', { n: seeds }), inner.xs[inner.xs.length - 1] - 100, y0 + H + 6, { s: 12 });
    void ctx;
    return y0 + H + 34;
  };
  DRAW.logit = (g, m, ctx) => {
    const y0 = 36;
    const inputs = how.archValue(m, 'inputs'), coef = how.archValue(m, 'coefficients'), abs = how.archValue(m, 'absence'), ridge = how.archValue(m, 'ridge');
    const n = inputs !== undefined ? inputs : coef, show = Math.min(n, 15), sp = 22, sx = 330, cy = y0 + 30 + (show - 1) / 2 * sp;
    for (let i = 0; i < show; i++) { const yy = cy + (i - (show - 1) / 2) * sp; line(g, 40, yy, sx - 22, cy, K.web, 1, 0.6); rr(g, 24, yy - 6, 16, 12, { rx: 2, fill: K.inpF, stroke: K.inp, sw: 1.2 }); }
    if (n > show) el(g, 'text', { x: 32, y: cy + (show - 1) / 2 * sp + 24, 'text-anchor': 'middle', 'font-size': 18, fill: K.mut }, '⋮');
    sumTail(g, sx - 20, cy, true);
    T(g, inputs !== undefined ? t('how.g.inputs_n', { n }) : t('how.g.coeffs_n', { n }), 24, cy + (show - 1) / 2 * sp + 46, { s: 13, b: true, fill: K.inpT, w: 300 });
    let yy = cy + (show - 1) / 2 * sp + 74;
    if (abs !== undefined) yy += T(g, t('how.g.absence_n', { n: abs }), 24, yy, { s: 12, fill: K.mut, w: 600 }) + 4;
    if (ridge !== undefined) yy += T(g, t('how.g.ridge', { n: how.num(ridge, ctx.lang) }), 24, yy, { s: 12, fill: K.mut, w: 600 }) + 4;
    return yy + 14;
  };
  DRAW.boost_leaves = (g, m, ctx) => {
    const y0 = 36, inputs = how.archValue(m, 'inputs'), tw_ = how.archValue(m, 'trees_wind'), tf = how.archValue(m, 'trees_fog');
    const lr = how.archValue(m, 'learning_rate'), lw = how.archValue(m, 'max_leaf_nodes_wind'), lf = how.archValue(m, 'max_leaf_nodes_fog'), ms = how.archValue(m, 'min_samples_leaf');
    inBox(g, 10, y0 + 40, 150, 100, inputs, t('how.g.inputs'));
    arrow(g, 164, y0 + 90, 204, y0 + 90);
    const x0 = 210, W = 1264 - x0 - 10, LW = 100, cw = (W - LW) / tw_.length, mx = Math.max(...tw_, ...tf);
    rr(g, x0, y0, W, 236, { rx: 10, fill: K.card2, stroke: K.line });
    tw_.forEach((_, i) => el(g, 'text', { x: x0 + LW + i * cw + cw / 2, y: y0 + 24, 'text-anchor': 'middle', 'font-size': 13, 'font-weight': 700, fill: K.txt }, t('how.g.lead', { k: i + 1 })));
    [[t('how.g.wind'), tw_, y0 + 40], [t('how.g.fog'), tf, y0 + 140]].forEach(([lab, arr, yy]) => {
      T(g, lab, x0 + 14, yy + 34, { s: 13, b: true, w: LW - 20 });
      arr.forEach((v, i) => {
        const bx = x0 + LW + i * cw + 10, bw = cw - 20, bh = 70, len = how.barLen(v, mx, bh);
        rr(g, bx, yy, bw, bh, { rx: 4, fill: K.card, stroke: K.line, sw: 1 });
        el(g, 'rect', { x: bx, y: yy + bh - len, width: bw, height: len, rx: 3, fill: K.inpF, stroke: K.inp, 'stroke-width': 1.2 });
        el(g, 'text', { x: bx + bw / 2, y: yy + bh + 18, 'text-anchor': 'middle', 'font-size': 13, 'font-weight': 700, fill: K.txt }, String(v));
      });
    });
    T(g, t('how.g.leaves_line', { lr: how.num(lr, ctx.lang), lw, lf, ms }), x0, y0 + 248, { s: 13, b: true, w: W });
    return y0 + 300;
  };
  DRAW.gru = (g, m) => {
    const y0 = 36, W = 1244, x = 10, T0 = how.archValue(m, 'steps'), sv = how.archValue(m, 'step_inputs'), ns = how.archValue(m, 'static_inputs');
    const hid = how.archValue(m, 'hidden'), outs = how.archValue(m, 'outputs'), seeds = how.archValue(m, 'seeds');
    const LW = 170, RW = 330, cw = (W - LW - RW) / T0, bw = cw - 8, yA = y0 + 34, yB = y0 + 112, hA = 40, hB = 44;
    if (seeds !== undefined) [16, 8].forEach((d) => rr(g, x + LW - 8 + d, yB - 10 - d * 0.5, T0 * cw + 8, hB + 20, { rx: 10, fill: 'none', stroke: K.line, sw: 1.3 }));
    T(g, t('how.g.gru_in'), x, yA - 2, { s: 12, b: true, fill: K.inpT, w: LW - 12 });
    T(g, t('how.g.gru_cells', { n: hid }), x, yB - 4, { s: 12, b: true, w: LW - 12 });
    T(g, t('how.g.gru_state'), x, yB + 34, { s: 12, fill: K.mut, w: LW - 12 });
    for (let i = 0; i < T0; i++) {
      const cx = x + LW + i * cw;
      rr(g, cx, yA, bw, hA, { rx: 5, fill: K.inpF, stroke: K.inp, sw: 1.3 });
      el(g, 'text', { x: cx + bw / 2, y: yA + hA / 2 + 5, 'text-anchor': 'middle', 'font-size': 13, 'font-weight': 700, fill: K.inpT }, String(sv));
      el(g, 'text', { x: cx + bw / 2, y: y0 + 16, 'text-anchor': 'middle', 'font-size': 12, fill: K.mut }, how.stepLabel(i, T0));
      arrow(g, cx + bw / 2, yA + hA, cx + bw / 2, yB, { w: 1.4 });
      rr(g, cx, yB, bw, hB, { rx: 8, fill: K.card, stroke: K.node, sw: 1.5 });
      el(g, 'text', { x: cx + bw / 2, y: yB + hB / 2 + 5, 'text-anchor': 'middle', 'font-size': 12, 'font-weight': 700, fill: K.txt }, 'GRU');
      if (i < T0 - 1) arrow(g, cx + bw + 1, yB + hB / 2, cx + cw - 1, yB + hB / 2, { w: 1.4 });
    }
    if (seeds !== undefined) loneLabel(g, t('how.g.seeds', { n: seeds }), x + LW, yB + hB + 30, { s: 12 });
    const rx = x + LW + T0 * cw + 20, lastR = x + LW + (T0 - 1) * cw + bw, RWd = W - (rx - x) - 2;
    arrow(g, lastR + 2, yB + hB / 2, rx - 2, yB + hB / 2, { w: 1.6 });
    rr(g, rx, yB - 8, 150, 60, { rx: 8, fill: K.card, stroke: K.node });
    T(g, t('how.g.gru_final'), rx + 75, yB - 1, { s: 12, b: true, a: 'middle', w: 140 });
    T(g, t('how.g.values_n', { n: hid }), rx + 75, yB + 20, { s: 12, a: 'middle', fill: K.mut, w: 140 });
    const sx2 = rx + 170, sw2 = W - (sx2 - x) - 2 + 0;
    rr(g, sx2, yB - 30, sw2, 82, { rx: 8, fill: K.inpF, stroke: K.inp, sw: 1.3 });
    T(g, t('how.g.static_n', { n: ns }), sx2 + sw2 / 2, yB - 12, { s: 12, b: true, a: 'middle', fill: K.inpT, w: sw2 - 16 });
    const yC = yB + 92;
    arrow(g, rx + 75, yB + 52, rx + 75, yC, { w: 1.5 }); arrow(g, sx2 + sw2 / 2, yB + 52, sx2 + sw2 / 2, yC, { w: 1.5 });
    rr(g, rx, yC, RWd, 44, { rx: 8, fill: K.card, stroke: K.ink, sw: 1.5 });
    T(g, t('how.g.gru_join', { h: hid, s: ns, o: outs }), rx + RWd / 2, yC + 6, { s: 12, b: true, a: 'middle', w: RWd - 16 });
    const yD = yC + 70;
    arrow(g, rx + RWd / 2, yC + 44, rx + RWd / 2, yD, { w: 1.5 });
    const ow = (RWd - 12) / outs;
    for (let k = 0; k < outs; k++) {
      const ox = rx + 4 + k * ow;
      rr(g, ox, yD, ow - 6, 34, { rx: 6, fill: K.card2, stroke: K.txt, sw: 1.4 });
      el(g, 'text', { x: ox + (ow - 6) / 2, y: yD + 22, 'text-anchor': 'middle', 'font-size': 12, 'font-weight': 700, fill: K.txt }, t('how.g.lead', { k: k + 1 }));
    }
    T(g, t('how.g.gru_out', { n: outs }), rx + 4, yD + 42, { s: 12, fill: K.mut, w: RWd - 8 });
    return yD + 90;
  };
  DRAW.proc = (g, m, ctx) => {
    const y0 = 40, bw = 380, bh = 110, xs = [10, 442, 874];
    const win = how.archValue(m, 'window_days'), mn = how.archValue(m, 'min_days'), lo = how.archValue(m, 'clip_low'), hi = how.archValue(m, 'clip_high');
    const pw = tw(t('how.g.procedure'), 12, true) + 24;
    rr(g, 10, 4, pw, 26, { rx: 13, fill: K.card2, stroke: K.mut });
    T(g, t('how.g.procedure'), 10 + pw / 2, 9, { s: 12, b: true, a: 'middle', fill: K.mut });
    const tx = [[t('how.g.a0_1'), t('how.g.a0_1b', { n: win })], [t('how.g.a0_2'), t('how.g.a0_2b', { n: mn })], [t('how.g.a0_3'), t('how.g.a0_3b', { lo: how.num(lo, ctx.lang), hi: how.num(hi, ctx.lang) })]];
    tx.forEach(([a, b], i) => {
      rr(g, xs[i], y0, bw, bh, { rx: 10, fill: K.card, stroke: K.line });
      T(g, a, xs[i] + 16, y0 + 14, { s: 14, b: true, w: bw - 32 });
      T(g, b, xs[i] + 16, y0 + 50, { s: 14, w: bw - 32 });
      if (i < 2) arrow(g, xs[i] + bw + 4, y0 + bh / 2, xs[i + 1] - 4, y0 + bh / 2);
    });
    return y0 + bh + 30;
  };
  DRAW.mean = (g, m, ctx) => {
    const doc = ctx.doc, y0 = 24;
    const mem = how.archValue(m, 'members');
    const ids = mem ? mem.map((x) => `${m.hazard}/${String(x).toLowerCase()}`).filter((id) => doc.models[id])
      : Object.keys(doc.models).filter((id) => doc.models[id].hazard === m.hazard && doc.models[id].type !== 'mean' && id !== ctx.id && !/\/e$/.test(id));
    const bw = 300, gap = 22, bh = 150;
    ids.forEach((id, i) => {
      const yy = y0 + i * (bh + gap), mm = doc.models[id];
      rr(g, 10, yy, bw, bh, { rx: 10, fill: K.card2, stroke: K.line });
      mini(g, mm, 20, yy + 10, bw - 20, 90);
      T(g, mm.title, 10 + bw / 2, yy + 106, { s: 12, b: true, a: 'middle', w: bw - 20 });
      arrow(g, 10 + bw + 4, yy + bh / 2, 520, y0 + (ids.length * (bh + gap) - gap) / 2, { curve: true });
    });
    const cy = y0 + (ids.length * (bh + gap) - gap) / 2;
    circ(g, 560, cy, 40, { fill: K.card2, stroke: K.ink, sw: 1.8 });
    el(g, 'text', { x: 560, y: cy + 4, 'text-anchor': 'middle', 'font-size': 13, 'font-weight': 700, fill: K.txt }, t('how.g.mean'));
    arrow(g, 602, cy, 700, cy);
    const leads = how.archValue(m, 'leads');
    rr(g, 704, cy - 70, 260, 140, { rx: 10, fill: K.card });
    outGlyph(g, leads ? 'leadsgrid' : 'one', 730, cy - 58, 210, 50);
    T(g, leads ? t('how.g.leads_n', { n: leads }) : t('how.g.mean_out'), 834, cy + 6, { s: 12, b: true, a: 'middle', w: 240 });
    return y0 + ids.length * (bh + gap) + 6;
  };

  /** The path the panel shows when it is not the model's: the dashed lane of the hazard's pipeline (icing, turbulence), drawn under the model. */
  function panelLane(g, doc, m, y) {
    let lane = null;
    for (const it of doc.pipelines[m.hazard].flow) if (it.lanes) for (const l of it.lanes) if (l.dashed) lane = l;
    if (!lane) return y;
    const W = 1244, n = lane.steps.length, bw = Math.min(330, (W - 360) / n - 40);
    const hh = 150;
    rr(g, 10, y, W, hh, { rx: 10, fill: 'none', stroke: K.warn, sw: 1.8, dash: true });
    T(g, lane.title, 24, y + 10, { s: 13, b: true, fill: K.warnT, w: W - 40 });
    T(g, lane.sub, 24, y + 30, { s: 12, fill: K.mut, w: W - 40 });
    lane.steps.forEach((s, i) => {
      const bx = 24 + i * (bw + 40);
      const th = TH(s.name, bw - 16, 12, true), bh2 = Math.max(46, th + 20);
      rr(g, bx, y + 94 - bh2 / 2, bw, bh2, { rx: 8, fill: K.card });
      T(g, s.name, bx + bw / 2, y + 94 - th / 2, { s: 12, b: true, a: 'middle', w: bw - 16 });
      if (i < n - 1) arrow(g, bx + bw + 3, y + 94, bx + bw + 37, y + 94);
    });
    const ox = 24 + n * (bw + 40) + 10;
    arrow(g, ox - 44, y + 94, ox, y + 94);
    rr(g, ox, y + 50, 250, 88, { rx: 10, fill: K.warnF, stroke: K.warn, sw: 2, dash: true });
    outGlyph(g, 'levels', ox + 20, y + 58, 210, 34);
    T(g, doc.glossary.unverified_spain, ox + 125, y + 100, { s: 12, b: true, a: 'middle', fill: K.warnT, w: 230 });
    return y + hh + 10;
  }

  function level3(doc, id, go) {
    const m = doc.models[id], ctx = { doc, id, lang: AWR.state.lang };
    const box = h('div', { class: 'hw-l3' });
    box.appendChild(h('h2', { class: 'hw-h2', style: `--hz:${hazardColor(m.hazard)}`, text: m.title }));
    box.appendChild(h('p', { class: 'hw-sub', text: m.sub }));
    const wrapEl = h('div', { class: 'hw-svgwrap' });
    box.appendChild(wrapEl);
    const svg = el(wrapEl, 'svg', { class: 'hw-svg', role: 'img', 'aria-label': t('how.l3.aria', { title: m.title }) });
    defs(svg);
    const g = el(svg, 'g', {});
    let H = DRAW[how.glyphKind(m)](g, m, ctx);
    if (how.glyphKind(m) !== 'mean') archTag(g, 1254, 4);
    H = panelLane(g, doc, m, H);
    svg.setAttribute('viewBox', `0 0 ${VW} ${H + 6}`);
    const tb = h('table', { class: 'hw-tbl' });
    m.table.forEach((r) => tb.appendChild(h('tr', null, h('th', { scope: 'row', text: r.label }), h('td', { text: r.text }))));
    box.appendChild(tb);
    box.appendChild(h('div', { class: 'hw-no' }, h('b', { text: t('how.not_this') + ' ' }), m.not_this));
    void go;
    return box;
  }

  // =================================================================== level 2: the path of one hazard (HTML: the text flows by itself)
  function goButton(doc, id, go) {
    const m = doc.models[id];
    const s = document.createElementNS(NS, 'svg');
    s.setAttribute('viewBox', '0 0 130 66'); s.setAttribute('class', 'hw-mini'); s.setAttribute('aria-hidden', 'true');
    defs(s);
    mini(s, m, 4, 4, 122, 58);
    const a = h('a', { class: 'hw-gob', href: '#', title: t('how.see_inside') },
      h('span', null, h('b', { text: '▸ ' + t('how.see_inside') + ': ' + m.title }), h('small', { text: t('how.arch_tag') })));
    a.prepend(s);
    a.addEventListener('click', (e) => { e.preventDefault(); go(id); });
    return a;
  }
  function stepEl(doc, st, go) {
    const sb = h('div', { class: 'hw-sb' }, h('b', { text: st.name }), h('p', { text: st.text }));
    if (st.chips && st.chips.length) sb.appendChild(h('div', { class: 'hw-nums' }, st.chips.map((c) => h('span', { class: 'hw-chip', text: c.text }))));
    if (st.go && st.go.length) sb.appendChild(h('div', { class: 'hw-gos' }, st.go.map((id) => goButton(doc, id, go))));
    return h('div', { class: 'hw-step' }, h('span', { class: 'hw-n', text: String(st.n) }), sb);
  }
  const down = () => h('div', { class: 'hw-down', 'aria-hidden': 'true', text: '▼' });
  function richText(text) {
    return boldParts(text).map((p) => (p.b ? h('b', { text: p.s }) : p.s));
  }
  function level2(doc, hz, go) {
    const row = doc.rows.find((r) => r.id === hz), P = doc.pipelines[hz];
    const box = h('div', { class: 'hw-l2' });
    box.appendChild(h('h2', { class: 'hw-h2', style: `--hz:${hazardColor(hz)}`, text: t('how.l2.title', { name: row.name }) }));
    box.appendChild(h('p', { class: 'hw-sub', text: P.intro }));
    box.appendChild(h('div', { class: 'hw-caution', role: 'note', text: '⚠ ' + P.caution }));
    const flow = h('div', { class: 'hw-flow' });
    P.flow.forEach((it, i) => {
      if (i > 0) flow.appendChild(down());
      if (!it.lanes) { flow.appendChild(stepEl(doc, it, go)); return; }
      const lanes = h('div', { class: 'hw-lanes', style: `grid-template-columns:repeat(${it.lanes.length},minmax(0,1fr))` });
      it.lanes.forEach((l) => {
        const c = h('div', { class: 'hw-lane' + (l.dashed ? ' dashed' : '') + (l.dotted ? ' dotted' : '') }, h('h4', { text: l.title }), h('small', { text: l.sub }));
        l.steps.forEach((st, j) => { if (j > 0) c.appendChild(down()); c.appendChild(stepEl(doc, st, go)); });
        lanes.appendChild(c);
      });
      flow.appendChild(lanes);
    });
    box.appendChild(flow);
    const ids = how.modelIds(doc).filter((k) => doc.models[k].hazard === hz);
    if (ids.length) box.appendChild(h('div', { class: 'hw-gobar' }, h('b', { text: t('how.see_each') + ' ▸ ' }), ids.map((k) => h('a', { class: 'hw-gob', href: '#', text: doc.models[k].title, onclick: (e) => { e.preventDefault(); go(k); } }))));
    const verd = h('div', { class: 'hw-verd' }, h('b', { text: t('how.verdict') }));
    row.verdict.badges.forEach((b) => verd.appendChild(h('p', null, h('span', { class: `hw-tg hw-tg-${CLS[b.class] || 'na'}`, text: badgeText(b) }))));
    P.verdict.detail.forEach((d) => {
      if (d.text !== undefined) {
        const un = d.text === doc.glossary.unverified_spain;
        verd.appendChild(h('p', { class: 'hw-plain' }, un ? h('span', { class: 'hw-tg hw-tg-na', text: d.text }) : richText(d.text)));
      } else {
        verd.appendChild(h('p', { class: 'hw-detail' }, h('b', { text: d.what }), ' · ', h('span', { class: 'hw-mut', text: d.against + ': ' }), d.result, ' · ', h('span', { class: 'hw-tg hw-tg-na', text: d.verdict }), ' ', h('span', { class: 'hw-mut', text: '· ' + d.scope })));
      }
    });
    box.appendChild(verd);
    return box;
  }

  // =================================================================== the guide «how to read it», cautions, windows
  function legendGlyph(key) {
    const s = document.createElementNS(NS, 'svg');
    s.setAttribute('viewBox', '0 0 46 16'); s.setAttribute('class', 'hw-lgsvg'); s.setAttribute('aria-hidden', 'true');
    defs(s);
    if (key === 'solid_arrow') arrow(s, 2, 8, 42, 8, { w: 1.8 });
    else if (key === 'dashed_arrow') arrow(s, 2, 8, 42, 8, { w: 1.6, dash: true });
    else if (key === 'dashed_box') rr(s, 2, 1.5, 42, 13, { rx: 3, fill: K.warnF, stroke: K.warn, sw: 1.8, dash: true });
    else if (key === 'colours') { rr(s, 2, 1.5, 20, 13, { rx: 3, fill: K.inpF, stroke: K.inp, sw: 1.4 }); rr(s, 24, 1.5, 20, 13, { rx: 3, fill: K.card, stroke: K.node, sw: 1.4 }); }
    else if (key === 'clickable') el(s, 'text', { x: 23, y: 13, 'text-anchor': 'middle', 'font-size': 14, 'font-weight': 700, fill: K.inpT }, '▸');
    else return null;
    return s;
  }
  function guide(doc) {
    const H = doc.howto;
    const split = (txt) => { const i = txt.indexOf(':'); return i < 0 ? [txt, ''] : [txt.slice(0, i), txt.slice(i + 1).trim()]; };
    const sym = h('div', null, h('h5', { text: t('how.guide.symbols') }), H.symbols.map((s) => h('div', { class: 'hw-lg' }, legendGlyph(s.key) || h('span', { class: 'hw-lgsvg' }), h('span', { text: s.text }))));
    const ver = h('div', null, h('h5', { text: t('how.guide.verdict') }),
      H.verdict_legend.map((v) => { const [a, b] = split(v.text); return h('p', null, h('span', { class: `hw-tg hw-tg-${CLS[v.class] || 'na'}`, text: a }), b ? ' ' + b : ''); }),
      H.terms.map((x) => h('p', { class: 'hw-mut', text: x.text })));
    const cols = h('div', null, h('h5', { text: t('how.guide.columns') }), h('p', { text: H.columns }), h('p', { text: H.levels }));
    const fixed = h('div', { class: 'hw-fixed' }, h('b', { text: H.fixed }), ' ', h('span', { class: 'hw-mut', text: H.fixed_extra }));
    return h('details', { class: 'hw-guide', open: true }, h('summary', { text: t('how.guide.title') }), h('div', { class: 'hw-guide-in' }, sym, ver, cols, fixed));
  }
  function extras(doc) {
    const out = h('div', { class: 'hw-extras' });
    out.appendChild(h('h3', { text: t('how.windows') }));
    const tb = h('table', { class: 'hw-tbl hw-win' });
    for (const w of Object.values(doc.windows)) {
      const cells = Object.keys(w).filter((k) => k !== 'label' && k !== 'status').map((k) => h('span', { class: 'hw-wk' }, h('span', { class: 'hw-mut', text: t('how.win.' + k) + ': ' }), how.dateShown(w[k])));
      tb.appendChild(h('tr', null, h('th', { scope: 'row', text: w.label }), h('td', null, cells, h('span', { class: 'hw-tg hw-tg-na', text: w.status }))));
    }
    out.appendChild(tb);
    out.appendChild(h('h3', { text: t('how.caveats') }));
    Object.entries(doc.caveats).filter(([, v]) => v !== doc.howto.fixed).forEach(([, v]) => out.appendChild(h('div', { class: 'hw-caution', role: 'note', text: '⚠ ' + v })));
    return out;
  }

  // =================================================================== the screen
  let ui = null;
  const hrefOf = (view) => '#' + AWR.formatHash(Object.assign({}, AWR.state, { view }));
  const go = (view) => AWR.setState({ view }, true);

  function crumbsEl(doc) {
    const c = how.crumbs(AWR.state.view, doc, t('how.system'));
    const nav = h('nav', { class: 'hw-crumbs', 'aria-label': t('how.crumbs') });
    c.forEach((x, i) => {
      if (i) nav.appendChild(document.createTextNode(' › '));
      if (i < c.length - 1) nav.appendChild(h('a', { href: hrefOf(x.view), text: x.label, onclick: (e) => { e.preventDefault(); go(x.view); } }));
      else nav.appendChild(h('span', { 'aria-current': 'page', text: x.label }));
    });
    return nav;
  }

  function paintBody(doc) {
    const body = ui.body;
    body.replaceChildren();
    const p = how.parseView(AWR.state.view, doc);
    body.appendChild(crumbsEl(doc));
    if (p.level > 1) body.appendChild(h('a', { class: 'hw-back', href: hrefOf(how.parentView(AWR.state.view, doc)), text: '← ' + t('how.back'), onclick: (e) => { e.preventDefault(); go(how.parentView(AWR.state.view, doc)); } }));
    const stage = h('div', { class: 'hw-stage' });
    body.appendChild(stage);
    if (p.level === 1) { stage.appendChild(level1(doc, go)); body.appendChild(extras(doc)); }
    else if (p.level === 2) stage.appendChild(level2(doc, p.hazard, go));
    else stage.appendChild(level3(doc, p.model, go));
    ui.root.setAttribute('data-how-level', String(p.level));
    ui.root.setAttribute('data-how-view', AWR.state.view || '');
    ui.root.setAttribute('data-how-ready', '1');
  }

  /**
   * The saved example opens on the new model, so a sentence that says what «the panel» opens with describes the live panel: those sentences (and only those)
   * say «the live panel» / «el panel en directo».  A copy of the document; the file is not touched.
   */
  function liveWording(node) {
    if (typeof node === 'string') {
      if (!/opens on|shows it by default|abre en|lo muestra por defecto/.test(node)) return node;
      return node.replace(/\b(T|t)he panel\b/g, '$1he live panel').replace(/\b(E|e)l panel\b/g, '$1l panel en directo');
    }
    if (Array.isArray(node)) return node.map(liveWording);
    if (node && typeof node === 'object') return Object.fromEntries(Object.entries(node).map(([k, v]) => [k, liveWording(v)]));
    return node;
  }

  async function paint() {
    const mine = ui;
    ui.root.removeAttribute('data-how-ready');
    const obj = await AWR.load('static/how_' + AWR.state.lang);
    if (root.document.fonts && root.document.fonts.load) { try { await Promise.all([root.document.fonts.load('12px Geist'), root.document.fonts.load('700 12px Geist')]); } catch (e) { /* the system font is measured instead */ } }
    if (ui !== mine) return;
    const doc = AWR.staticDay() ? liveWording(obj.doc) : obj.doc;
    const bad = how.validate(doc);
    if (bad.length) throw new Error('how it works: ' + bad.slice(0, 3).join('; '));
    ui.doc = doc;
    ui.header.replaceChildren(h('h1', { class: 'screen-title', text: doc.howto.title }), h('p', { class: 'hw-intro', text: t('how.intro') }), AWR.staticModelNote(), guide(doc));
    paintBody(doc);
  }

  // the browser's back button changes only the fragment: the frame hands it to the screen, which says whether the route changed
  AWR.onHash = AWR.onHash || (() => {});
  AWR.onHash((hash) => {
    if (AWR.state.screen !== 'works') return false;
    const next = AWR.parseHash(hash).view || '';
    if (next === (AWR.state.view || '')) return false;
    AWR.state.view = next;
    return true;
  });

  AWR.registerScreen('how', {
    render(view) {
      document.body.classList.add('how-open');
      if (AWR.film) AWR.film.stop();
      const rootEl = h('div', { class: 'how' });
      ui = { root: rootEl, header: h('div', { class: 'hw-head' }), body: h('div', { class: 'hw-body' }), doc: null };
      rootEl.append(ui.header, ui.body);
      view.appendChild(rootEl);
      paint().catch((e) => AWR.showError(e));
    },
    update(view, changed) {
      if (!ui || !ui.doc) return;
      if (changed.includes('view')) { paintBody(ui.doc); window.scrollTo(0, 0); }
    },
    destroy() { document.body.classList.remove('how-open'); ui = null; },
  });
})(typeof window !== 'undefined' ? window : globalThis);
