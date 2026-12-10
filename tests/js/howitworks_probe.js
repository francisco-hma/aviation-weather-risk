/* Page probe of tests/test_how_it_works_web.py: copied next to index.html and loaded first.  It records console errors and network requests, and, once the
 * «How it works» screen is drawn, measures its SVG (font sizes, text outside its box, overlapping texts) and writes the result to <body data-probe>. */
(function () {
  'use strict';
  const R = { errors: [], net: [], ready: false };
  window.addEventListener('error', (e) => R.errors.push(String(e.message || e.target && e.target.src)), true);
  const ce = console.error;
  console.error = function () { R.errors.push(Array.prototype.join.call(arguments, ' ')); ce.apply(console, arguments); };
  const area = (b) => b.width * b.height;
  const inside = (b, r, tol) => b.x >= r.x - tol && b.y >= r.y - tol && b.x + b.width <= r.x + r.width + tol && b.y + b.height <= r.y + r.height + tol;
  function measure() {
    const out = { svgs: 0, texts: 0, minFont: 1e9, minEffective: 1e9, outside: [], overlaps: [], emptyRects: 0 };
    document.querySelectorAll('.how svg').forEach((svg) => {
      out.svgs += 1;
      const ctm = svg.getScreenCTM(), scale = ctm ? ctm.a : 1;
      const texts = [...svg.querySelectorAll('text')].filter((x) => x.textContent.trim());
      const rects = [...svg.querySelectorAll('rect')].filter((r) => r.getAttribute('fill') !== 'none' && r.getAttribute('fill') !== 'transparent' && !r.classList.contains('hw-rowbg')).map((r) => ({ x: +r.getAttribute('x'), y: +r.getAttribute('y'), width: +r.getAttribute('width'), height: +r.getAttribute('height') }));
      const vb = svg.viewBox.baseVal;
      const boxes = texts.map((tx) => ({ tx, b: tx.getBBox() }));
      boxes.forEach(({ tx, b }) => {
        out.texts += 1;
        const fs = parseFloat(tx.getAttribute('font-size'));
        out.minFont = Math.min(out.minFont, fs);
        out.minEffective = Math.min(out.minEffective, fs * scale);
        const label = tx.textContent.slice(0, 40);
        if (b.x < vb.x - 1 || b.y < vb.y - 1 || b.x + b.width > vb.x + vb.width + 1 || b.y + b.height > vb.y + vb.height + 1) out.outside.push(['viewbox', label]);
        const cx = b.x + b.width / 2, cy = b.y + b.height / 2;
        const cands = rects.filter((r) => cx >= r.x && cx <= r.x + r.width && cy >= r.y && cy <= r.y + r.height).sort((a, c) => area(a) - area(c));
        if (cands.length && !inside(b, cands[0], 2)) out.outside.push(['box', label, Math.round(b.x), Math.round(b.y), Math.round(b.width), Math.round(b.height), cands[0]]);
        // a text that crosses the edge of a box (half in, half out) is cut or hung over it
        rects.forEach((r) => {
          const w = Math.min(b.x + b.width, r.x + r.width) - Math.max(b.x, r.x), hh = Math.min(b.y + b.height, r.y + r.height) - Math.max(b.y, r.y);
          if (w > 2 && hh > 2 && !inside(b, r, 2) && !inside(r, b, 2)) out.outside.push(['straddle', label, Math.round(b.x), Math.round(b.y), r]);
        });
      });
      for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
        const a = boxes[i].b, c = boxes[j].b;
        const w = Math.min(a.x + a.width, c.x + c.width) - Math.max(a.x, c.x), hh = Math.min(a.y + a.height, c.y + c.height) - Math.max(a.y, c.y);
        if (w > 2 && hh > 4) out.overlaps.push([boxes[i].tx.textContent.slice(0, 30), boxes[j].tx.textContent.slice(0, 30)]);
      }
    });
    out.rows = [...document.querySelectorAll('.how g.hw-row')].map((g) => ({ row: g.dataset.row, badges: [...g.querySelectorAll('g.hw-badge')].map((b) => [...b.querySelectorAll('text')].map((x) => x.textContent).join(' ')), classes: [...g.querySelectorAll('g.hw-badge')].map((b) => b.dataset.class), name: g.querySelector('.hw-rowtitle').textContent }));
    const root = document.querySelector('.how');
    out.level = root.getAttribute('data-how-level'); out.view = root.getAttribute('data-how-view');
    out.scrollW = document.documentElement.scrollWidth; out.innerW = window.innerWidth;
    out.l3 = !!document.querySelector('.hw-l3'); out.tableRows = document.querySelectorAll('.hw-tbl tr').length;
    out.steps = document.querySelectorAll('.hw-step').length;
    out.cautions = document.querySelectorAll('.hw-caution').length;
    return out;
  }
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const seen = () => { const r = document.querySelector('.how'); return [r.getAttribute('data-how-level'), r.getAttribute('data-how-view'), location.hash]; };
  /** Navigation by hand: a row, then a model, then the browser's back button twice (the route lives in the fragment). */
  async function navigate() {
    const out = [seen()];
    document.querySelector('.how g.hw-row[data-row="ice"]').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await wait(400); out.push(seen());
    document.querySelector('.how .hw-gob').dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
    await wait(400); out.push(seen());
    out.push(!!document.querySelector('.hw-l3 svg'));
    history.back(); await wait(400); out.push(seen());
    history.back(); await wait(400); out.push(seen());
    return out;
  }
  let tries = 0;
  async function check() {
    const root = document.querySelector('.how[data-how-ready]');
    if (!root) { if (tries++ < 400) return void setTimeout(check, 50); R.timeout = true; return done(); }
    try { R.m = measure(); R.ready = true; if (/[#&]nav=1/.test(location.hash)) R.nav = await navigate(); } catch (e) { R.errors.push('probe: ' + e.message); }
    return done();
  }
  function done() {
    R.net = performance.getEntriesByType('resource').map((e) => e.name).filter((n) => !n.startsWith('file:'));
    R.errorsFrame = document.body.getAttribute('data-errors');
    document.body.setAttribute('data-probe', JSON.stringify(R));
  }
  window.addEventListener('load', () => setTimeout(check, 50));
})();
