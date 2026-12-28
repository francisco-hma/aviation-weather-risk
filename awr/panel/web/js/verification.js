/* Phase 7 panel, task T12: the Verification tab (plan 3.7).
 *
 * ``static/verification`` (``awr.panel.verification``) is a list of ``table`` and ``text`` blocks, each with the files it was made from.
 * A cell, a column or a text is a string (the same in both languages) or ``{en, es}``: it is resolved with the language of the page.
 * The ``text`` blocks that come from the READMEs are GitHub Markdown, drawn here with a minimal renderer (paragraphs, bullets, tables,
 * quotes, ``**bold**``, ``*italic*`` and ``code``); everything is escaped first, so a text can never add markup.
 * The page also lists the mandatory labels of each risk (plan 4.3).  No figure is typed here: all of them are in the file.
 *
 * The pure half (``AWR.verification``) is tested in tests/js/switches.test.js.
 */
(function (root) {
  'use strict';
  const AWR = (root.AWR = root.AWR || {});

  /** Every ``{en, es}`` object replaced by its text in ``lang`` (``awr.panel.verification.for_lang``). */
  function resolve(obj, lang) {
    if (Array.isArray(obj)) return obj.map((v) => resolve(v, lang));
    if (obj && typeof obj === 'object') {
      const keys = Object.keys(obj);
      if (keys.length === 2 && keys.includes('en') && keys.includes('es')) return obj[lang === 'es' ? 'es' : 'en'];
      const out = {};
      for (const k of keys) out[k] = resolve(obj[k], lang);
      return out;
    }
    return obj;
  }

  const esc = (s) => String(s === undefined || s === null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  /** ``**bold**``, ``*italic*`` and ```code``` over TEXT THAT IS ALREADY ESCAPED (code spans are cut out first: nothing inside is touched). */
  function inline(escaped) {
    const codes = [];
    let s = escaped.replace(/`([^`]+)`/g, (m, c) => { codes.push(c); return `\u0000${codes.length - 1}\u0000`; });
    s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>').replace(/(^|[^*\w])\*([^*\s][^*]*)\*(?![*\w])/g, '$1<em>$2</em>');
    return s.replace(/\u0000(\d+)\u0000/g, (m, i) => `<code>${codes[Number(i)]}</code>`);
  }

  const splitRow = (line) => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());
  const isSep = (line) => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(line);

  /** Minimal Markdown to HTML (see the header).  Unknown syntax stays as plain, escaped text. */
  function markdown(text) {
    const lines = String(text === undefined || text === null ? '' : text).split('\n');
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) { i++; continue; }
      if (/^\s*\|/.test(line) && i + 1 < lines.length && isSep(lines[i + 1])) {
        const head = splitRow(line);
        i += 2;
        const body = [];
        while (i < lines.length && /^\s*\|/.test(lines[i])) body.push(splitRow(lines[i++]));
        out.push('<table class="md-table"><thead><tr>' + head.map((c) => `<th scope="col">${inline(esc(c))}</th>`).join('') + '</tr></thead><tbody>'
          + body.map((r) => '<tr>' + r.map((c) => `<td>${inline(esc(c))}</td>`).join('') + '</tr>').join('') + '</tbody></table>');
      } else if (/^\s*[-*]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) items.push(lines[i++].replace(/^\s*[-*]\s+/, ''));
        out.push('<ul>' + items.map((c) => `<li>${inline(esc(c))}</li>`).join('') + '</ul>');
      } else if (/^\s*>/.test(line)) {
        const paras = [[]];
        while (i < lines.length && /^\s*>/.test(lines[i])) {
          const c = lines[i++].replace(/^\s*>\s?/, '');
          if (c.trim()) paras[paras.length - 1].push(c.trim()); else paras.push([]);
        }
        out.push('<blockquote>' + paras.filter((p) => p.length).map((p) => `<p>${inline(esc(p.join(' ')))}</p>`).join('') + '</blockquote>');
      } else {
        const para = [];
        while (i < lines.length && lines[i].trim() && !/^\s*(\||[-*]\s|>)/.test(lines[i])) para.push(lines[i++].trim());
        if (!para.length) { para.push(lines[i++].trim()); } // a line that starts like a block but is not one
        out.push(`<p>${inline(esc(para.join(' ')))}</p>`);
      }
    }
    return out.join('\n');
  }

  /** A table cell as text: ``null`` is a dash, numbers are printed as they are (the file already formats them). */
  const cellText = (c) => (c === null || c === undefined ? '–' : String(c));

  /** The blocks of the file for a language: ``{id, type, title_key, sources, columns, rows, text}`` with every ``{en, es}`` resolved. */
  function blocks(file, lang) { return file && Array.isArray(file.blocks) ? resolve(file.blocks, lang) : []; }

  AWR.verification = { resolve, markdown, inline, cellText, blocks };

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = AWR.verification;
    return; // node: the pure half only
  }

  // =================================================================== the screen (browser only)
  const h = AWR.h, t = (k, p) => AWR.t(k, p);
  // The tab shows only the numbers of the final model (the headline figures, the matrix, the altitude part) and, folded, the mandatory labels of each risk
  // (labels.REQUIRED["verification"]).  The protocol, the contrasts and the history are in the repository (README and docs/), not here.
  const COMMON = ['twelve_of_14', 'descriptive_not_test', 'provisional_box'];
  const BY_RISK = {
    wind: ['wind_a0', 'aip_backwards', 'lead_range_wind'],
    fog: ['next_night', 'fog_reportable', 'approx_lvp', 'lemg_no_skill', 'lezl_descriptive'],
    icing: ['experimental_spain', 'icing_us', 'us_only', 'icing_fraction', 'icing_fl050', 'outside_lead'],
    turbulence: ['experimental_spain', 'turb_us', 'us_only', 'turb_fraction', 'turb_fl450', 'outside_lead'],
    contrails: ['modelled_exposure', 'issr_station', 'outside_lead'],
  };
  let gen = 0;

  /** The folded notes: the common labels and, per risk, its own (a short list each). */
  function notesEl() {
    const item = (i) => h('li', { text: t('label.' + i) });
    return h('details', { class: 'vnotes cmp-more', id: 'v-notes' }, h('summary', { text: t('verif.notes') }),
      h('ul', { class: 'labels' }, COMMON.map(item)),
      ...Object.keys(BY_RISK).map((risk) => h('div', { class: 'vrisk', 'data-risk': risk }, h('h3', { text: t('risk.' + risk) }), h('ul', { class: 'labels' }, BY_RISK[risk].map(item)))));
  }

  function indexEl() {
    const go = (id) => (ev) => { ev.preventDefault(); const el = document.getElementById(id); if (el) el.scrollIntoView(); };
    const link = (id, text) => h('li', {}, h('a', { href: '#' + id, onclick: go(id) }, text));
    return h('nav', { class: 'vindex', 'aria-label': t('tab.verification') }, h('ul', {},
      link('v-figures', t('verif.idx_figures')), link('v-wind', t('risk.wind')), link('v-fog', t('risk.fog')), link('v-alt', t('verif.idx_alt')), link('v-reliability', t('perf.idx')), link('v-nowcast', t('nowverif.idx')), link('v-notes', t('verif.notes'))));
  }

  async function paint(view, g) {
    if (!AWR.data['static/perf']) await AWR.tryLoad('static/perf'); // the reliability and the skill by lead window (results/phase7/panel/perf_final.json)
    if (!AWR.data['static/nowverif']) await AWR.tryLoad('static/nowverif'); // the 0-6 h block (nowverif.js)
    if (g !== gen) return;
    view.replaceChildren(h('div', { class: 'verification' },
      h('h1', { class: 'screen-title', text: t('tab.verification') }), AWR.staticModelNote(), indexEl(),
      AWR.compareSection ? AWR.compareSection() : null, AWR.perfSection ? AWR.perfSection() : null, AWR.nowVerifSection ? AWR.nowVerifSection() : null, notesEl(),
      h('p', { class: 'small muted vdocs', text: t('verif.docs_line') })));
  }

  AWR.registerScreen('verification', {
    render(view) { gen += 1; paint(view, gen).catch((e) => AWR.showError(e)); },
    update(view, changed) {
      if (changed.length && changed.every((k) => k === 'h' || k === 'model' || k === 'cand')) return; // nothing here depends on them
      gen += 1;
      paint(view, gen).catch((e) => AWR.showError(e));
    },
    destroy() { gen += 1; },
  });
})(typeof window !== 'undefined' ? window : globalThis);
