/* Phase 7 panel, task T10: the frame of the site.
 *
 * Classic script, no modules, one global ``AWR`` (``file://`` forbids ES modules and fetch of local files, plan 2.3).
 * Data files are ``.js`` files that assign ``AWR.data["days/20261215/surface"] = {...}``; they are loaded with <script> tags.
 *
 * This file has two halves:
 *   1. pure functions (state in the URL, number and time formats, grid decoding, colour classes, wind barbs, runway sketch);
 *      they need no DOM and are tested with ``node --test`` (tests/js/core.test.js);
 *   2. the frame: data loading, the two languages, the lead slider (0-72 h), the tabs, the tooltip and the map helper.
 *
 * The other screens register themselves with ``AWR.registerScreen(name, {render, update, destroy})``.
 */
(function (root) {
  'use strict';
  const AWR = (root.AWR = root.AWR || {});
  AWR.data = AWR.data || {};
  AWR.screens = AWR.screens || {};
  AWR.SCHEMA = 1;

  /**
   * Is this page a public copy?  ``<html data-static="2026-12-09">`` (the saved example) or ``<html data-public="2026-12-28">`` (the daily copy) is written by
   * ``scripts/publish_live_panel.py`` (the one function that makes both) and by nothing else: the live panel never has either.  ``data-tabs`` lists the screens the copy holds.
   * ``{mode: 'static' | 'public', date}`` or ``null``.  Every public behaviour (model B on opening, the notice, no staleness text, the opening hour, the names of the
   * airports) asks THIS function; only the saved-example wording asks for ``mode === 'static'`` as well.
   */
  const publicCopy = () => {
    const el = typeof document !== 'undefined' && document.documentElement ? document.documentElement : null;
    if (!el) return null;
    for (const [attr, mode] of [['data-static', 'static'], ['data-public', 'public']]) {
      const d = el.getAttribute(attr);
      if (d && /^\d{4}-\d{2}-\d{2}$/.test(d)) return { mode, date: d };
    }
    return null;
  };
  const ALL_SCREENS = ['summary', 'airport', 'flight', 'works', 'nowcast', 'history', 'scoreboard'];
  /** The screens that were merged: ``s=route`` is the Flight screen, ``s=enroute`` its map view, ``s=verification`` and ``s=how`` the details of «Does it work?» (``[screen, part]``). */
  const LEGACY = { route: ['flight', null], enroute: ['flight', 'map'], verification: ['works', 'res'], how: ['works', 'how'] };
  /** The screens of this page: all of them, or (public copy) the ones ``data-tabs`` lists; a tab that is not in the copy is not shown and its link goes to the summary. */
  const SCREENS = (() => {
    const el = typeof document !== 'undefined' && document.documentElement ? document.documentElement : null;
    const want = el && publicCopy() ? String(el.getAttribute('data-tabs') || '').split(',').filter((x) => ALL_SCREENS.includes(x)) : [];
    return want.length ? ALL_SCREENS.filter((x) => want.includes(x)) : ALL_SCREENS;
  })();
  const AIRPORTS = ['LEMD', 'LEMG', 'LEBL', 'LEPA', 'LEAL', 'GCLP', 'GCTS', 'GCXO', 'LEVC', 'LEZL', 'LEBB', 'LEIB'];
  const RISKS = ['wind', 'fog'];
  const LANGS = ['en', 'es'];
  const MAX_H = 72;
  const NBSP = ' ';
  const OPEN_H = publicCopy() ? 36 : 24; // a public copy opens at +36 h (noon tomorrow): at +24 h it is midnight UTC and the runway wind is not computed
  const DEFAULTS = { screen: 'summary', ap: 'LEMD', risk: 'wind', h: OPEN_H, lang: 'en', day: null, model: 'default', cand: 0, pres: 0, map: 1, part: null };
  const HASH_KEYS = { s: 'screen', ap: 'ap', r: 'risk', h: 'h', l: 'lang', d: 'day', m: 'model', c: 'cand', p: 'pres', map: 'map', nh: 'at', v: 'view', w: 'part' }; // ``nh``: the hour chosen on the 0-6 h screen (no default: it follows the clock); ``v``: the route inside «How it works» (no default either: its screen follows it with ``AWR.onHash``)
  // long names that people type are accepted too: ``#lang=es&tab=route`` is ``#l=es&s=route`` (the page writes the short ones)
  const HASH_ALIASES = { lang: 'l', tab: 's', screen: 's', airport: 'ap', risk: 'r', hour: 'h', day: 'd', model: 'm', compare: 'm' };
  const THRESHOLDS = { greenBelow: 0.1, redFrom: 0.4, zoneGreenBelow: 0.05, zoneRedFrom: 0.25 };
  /**
   * The visible badge of the experimental layers («Experimental over Spain — verified only with US pilot reports», label ``label.experimental_spain`` of
   * awr.panel.labels): icing and turbulence carry it wherever they are drawn, outside any fold; the other risks get ``null``.
   */
  const EXPERIMENTAL_RISKS = ['icing', 'turbulence'];
  function expBadge(risk, extra) {
    if (!EXPERIMENTAL_RISKS.includes(risk)) return null;
    return AWR.h('span', { class: 'exp-badge' + (extra ? ' ' + extra : ''), role: 'note', 'data-risk': risk, text: AWR.t('label.experimental_spain') });
  }

  Object.assign(AWR, { SCREENS, AIRPORTS, RISKS, LANGS, MAX_H, DEFAULTS, THRESHOLDS });

  // =================================================================== the static copy
  /**
   * ``<html data-static="2026-12-09">`` is written by the exporter (``scripts/export_pages_demo.py``) and by nothing else: the live panel never
   * has it.  In that mode the page is a saved example: no «data are N h old», no age chips, gauges or «Expired», and the clock of the 0-6 h
   * screens stands 20 min after the emission, as it did when the copy was saved.
   */
  const STATIC_CLOCK_MS = 20 * 60000;
  AWR.publicCopy = publicCopy;
  AWR.staticDay = () => { const c = publicCopy(); return c && c.mode === 'static' ? c.date : null; };
  /** ``2026-12-09`` as the language writes it: «9 December 2026», «9 de diciembre de 2026». */
  AWR.longDate = (iso, lang) => {
    const d = new Date(iso + 'T00:00:00Z');
    if (Number.isNaN(d.getTime())) return iso;
    return new Intl.DateTimeFormat(lang === 'es' ? 'es-ES' : 'en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' }).format(d);
  };
  /** The clock of the panel: the browser's, or (static copy) 20 min after the emission of the saved 0-6 h file. */
  AWR.now = () => {
    if (!AWR.staticDay()) return Date.now();
    const p = AWR.data['nowcast/latest'];
    const t0 = p && p.t0 ? Date.parse(p.t0) : NaN;
    return Number.isFinite(t0) ? t0 + STATIC_CLOCK_MS : Date.parse(AWR.staticDay() + 'T12:00:00Z');
  };
  /** One line, once per screen that chooses a model: the saved example opens on the new model and says why the live panel does not. */
  AWR.staticModelNote = () => (publicCopy() ? AWR.h('p', { class: 'static-model-note small', role: 'note', text: AWR.t('app.static.model') }) : null);
  AWR.savedExample = () => AWR.t('app.static.saved', { date: AWR.longDate(AWR.staticDay(), AWR.state.lang) });

  /**
   * For a reader who does not know the ICAO codes (public copies only): the city first, the code after it, wherever an airport is named inside a sentence.
   * ``cityOf`` is the name of ``static/airports`` up to the hyphen («Madrid-Barajas» -> «Madrid»); a code on its own in a table or a pill is drawn by its screen.
   */
  const cityOf = (icao) => {
    const a = ((AWR.data['static/airports'] || {}).airports || {})[icao];
    return a && a.name ? String(a.name).split('-')[0].replace(' de Mallorca', '') : icao;
  };
  AWR.cityOf = cityOf;
  function nameCodes(text) {
    if (!publicCopy() || typeof text !== 'string') return text;
    return text.replace(/\b(?:LE|GC)[A-Z]{2}\b/g, (c, off, all) => (AIRPORTS.includes(c) && all[off + c.length] !== ')' && all.slice(Math.max(0, off - 2), off) !== ' (' ? `${cityOf(c)} (${c})` : c));
  }
  AWR.nameCodes = nameCodes;
  /** The text of an airport in a list: «LEBL · Barcelona-El Prat», or on a public copy the city first, «Barcelona-El Prat · LEBL». */
  AWR.apOption = (icao) => { const a = ((AWR.data['static/airports'] || {}).airports || {})[icao], n = a && a.name ? a.name : icao; return publicCopy() && n ? `${n} · ${icao}` : `${icao} · ${n}`; };

  // =================================================================== state in the URL
  function clampInt(v, lo, hi, dflt) {
    const n = Number.parseInt(v, 10);
    return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : dflt;
  }

  /** ``"#s=airport&ap=LEBL&h=30"`` -> a complete, valid state (anything unknown or invalid falls back to its default). */
  /** A patch for ``setState`` with a screen that was merged (``verification``, ``how``, ``route``, ``enroute``) turned into the screen and part that carry it, so no tab is left unselected. */
  function resolveLegacy(patch) {
    const m = patch && typeof patch.screen === 'string' ? LEGACY[patch.screen] : null;
    if (!m) return patch;
    return Object.assign({}, patch, { screen: m[0], part: patch.part !== undefined ? patch.part : m[1] });
  }
  function parseHash(hash) {
    const st = Object.assign({}, DEFAULTS);
    const text = String(hash || '').replace(/^#/, '');
    let legacyPart = null;
    for (const part of text.split('&')) {
      if (!part) continue;
      const eq = part.indexOf('=');
      const k = eq < 0 ? part : part.slice(0, eq);
      let v = eq < 0 ? '' : part.slice(eq + 1);
      try { v = decodeURIComponent(v); } catch (e) { continue; }
      const name = HASH_KEYS[HASH_ALIASES[k] || k];
      if (!name) continue;
      if (name === 'screen') { const m = LEGACY[v], to = m ? m[0] : v; if (SCREENS.includes(to)) { st.screen = to; if (m) legacyPart = m[1]; } }
      else if (name === 'part') { if (['map', 'res', 'how'].includes(v)) st.part = v; }
      else if (name === 'ap' && AIRPORTS.includes(v)) st.ap = v;
      else if (name === 'risk' && RISKS.includes(v)) st.risk = v;
      else if (name === 'h') st.h = clampInt(v, 0, MAX_H, DEFAULTS.h);
      else if (name === 'lang' && LANGS.includes(v)) st.lang = v;
      else if (name === 'day' && /^\d{8}$/.test(v)) st.day = v;
      else if (name === 'at') { if (/^\d{8}T\d{4}$/.test(v)) st.at = v; }
      else if (name === 'view') { if (/^[a-z0-9_]+(\/[a-z0-9_]+)?$/.test(v)) st.view = v; } // the route inside the «How it works» screen (``wind``, ``wind/v5``); the screen checks it against its file
      else if (name === 'model') st.model = v === 'alt' ? 'alt' : 'default'; // ``m=alt``: the other model of the airport screen (one click); older links with m=A0, m=C, m=new or f=<cell>: ignored (f is no key any more)
      else if (name === 'cand' || name === 'pres' || name === 'map') st[name] = v === '1' ? 1 : 0;
    }
    if (!st.part && legacyPart) st.part = legacyPart;
    return st;
  }

  /** The inverse: only what differs from the default, in a fixed order (a video or a screenshot can be repeated). */
  function formatHash(state) {
    const out = [];
    for (const [k, name] of Object.entries(HASH_KEYS)) {
      const v = state[name];
      if (v === undefined || v === null || v === DEFAULTS[name]) continue;
      if (name === 'part' && !['flight', 'works'].includes(state.screen)) continue;
      if (name === 'view' && (!v || state.screen !== 'works')) continue; // the route belongs to that screen only
      out.push(k + '=' + encodeURIComponent(String(v)));
    }
    return out.join('&');
  }

  // =================================================================== numbers, times, text
  function sig3(v) {
    if (!Number.isFinite(v)) return '';
    if (v === 0) return '0';
    const dec = Math.max(0, 2 - Math.floor(Math.log10(Math.abs(v))));
    return Number(v).toFixed(dec);
  }

  function groupDigits(digits, sep) {
    let out = '';
    while (digits.length > 3) { out = sep + digits.slice(-3) + out; digits = digits.slice(0, -3); }
    return digits + out;
  }

  /** A number as the language writes it: ``1,234.5`` in English, ``1 234,5`` in Spanish (the minus is U+2212, as in awr.panel.i18n). */
  function fmtNumber(x, lang, decimals) {
    if (!Number.isFinite(x)) return '';
    const d = decimals === undefined ? 1 : decimals;
    const text = Math.abs(x).toFixed(d);
    const dot = text.indexOf('.');
    const whole = dot < 0 ? text : text.slice(0, dot);
    const frac = dot < 0 ? '' : text.slice(dot + 1);
    const neg = x < 0 && Number(text) !== 0;
    const sign = neg ? '−' : '';
    if (lang === 'es') return sign + groupDigits(whole, NBSP) + (frac ? ',' + frac : '');
    return sign + groupDigits(whole, ',') + (frac ? '.' + frac : '');
  }

  /** A probability in [0, 1] as a percentage number (no sign: the texts carry the ``%``). */
  function fmtPctNumber(p, lang, decimals) { return fmtNumber(100 * p, lang, decimals === undefined ? 0 : decimals); }

  /**
   * The probability as shown on the panel: the percentage number, but where it would round to zero it says "<1" (or "<0,1" with one decimal): a calibrated probability is almost never
   * exactly 0, and a visible "0 %" would claim that it is.  The exact value goes in a tooltip (:func:`fmtPctExact`).
   */
  function fmtPctLabel(p, lang, decimals) {
    const d = decimals === undefined ? 0 : decimals;
    if (Number(Math.abs(100 * p).toFixed(d)) === 0) return '<' + fmtNumber(10 ** -d, lang, d);
    return fmtPctNumber(p, lang, d);
  }

  /** The exact value for a tooltip, only where :func:`fmtPctLabel` shows "<1": ``'0,3 %'`` (empty otherwise). */
  function fmtPctExact(p, lang, decimals) {
    const d = decimals === undefined ? 0 : decimals;
    if (Number(Math.abs(100 * p).toFixed(d)) !== 0) return '';
    const a = Math.abs(100 * p);
    return fmtNumber(100 * p, lang, a === 0 ? 0 : a < 0.01 ? 4 : a < 0.1 ? 3 : 2) + ' %';
  }

  const DAYS = { en: ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'], es: ['dom', 'lun', 'mar', 'mié', 'jue', 'vie', 'sáb'] };
  const MONTHS = {
    en: ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'],
    es: ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'],
  };
  const pad2 = (n) => String(n).padStart(2, '0');

  /** ``init + h`` hours (``init`` an ISO UTC time ``2026-12-15T00:00:00Z``) as ``Wed 16 Dec 00:00`` (UTC; the caller adds "UTC"). */
  function fmtValid(initIso, h, lang) {
    const d = new Date(Date.parse(initIso) + h * 3600000);
    if (Number.isNaN(d.getTime())) return '';
    const l = lang === 'es' ? 'es' : 'en';
    return `${DAYS[l][d.getUTCDay()]} ${d.getUTCDate()} ${MONTHS[l][d.getUTCMonth()]} ${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}`;
  }

  function fmtDate(yyyymmdd) { return /^\d{8}$/.test(yyyymmdd) ? `${yyyymmdd.slice(0, 4)}-${yyyymmdd.slice(4, 6)}-${yyyymmdd.slice(6)}` : String(yyyymmdd || ''); }

  function esc(s) {
    return String(s === undefined || s === null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  /** ``{name}`` placeholders. */
  function fill(text, params) {
    return String(text).replace(/\{(\w+)\}/g, (m, k) => (params && Object.prototype.hasOwnProperty.call(params, k) ? params[k] : m));
  }

  // =================================================================== grids (the display domain)
  function b64bytes(b64) {
    let bin;
    if (typeof atob === 'function') bin = atob(b64);
    else bin = Buffer.from(b64, 'base64').toString('binary'); // node
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  /** A ``pct`` grid (0-100 = %, 255 = no data) as a Float32Array of fractions with NaN where there is no data (``schema.decode_pct``). */
  function decodePct(b64, nlat, nlon) {
    const raw = b64bytes(b64);
    if (raw.length !== nlat * nlon) throw new Error(`grid has ${raw.length} bytes, expected ${nlat * nlon}`);
    const out = new Float32Array(raw.length);
    for (let i = 0; i < raw.length; i++) {
      const b = raw[i];
      if (b === 255) out[i] = NaN;
      else if (b > 100) throw new Error(`grid byte ${b} is neither a percentage nor the no-data code`);
      else out[i] = b / 100;
    }
    return out;
  }

  /** A ``signed`` grid (whole knots, ``v + 127``, 255 = no data) as a Float32Array of knots (``schema.decode_signed``). */
  function decodeSigned(b64, nlat, nlon) {
    const raw = b64bytes(b64);
    if (raw.length !== nlat * nlon) throw new Error(`grid has ${raw.length} bytes, expected ${nlat * nlon}`);
    const out = new Float32Array(raw.length);
    for (let i = 0; i < raw.length; i++) {
      const b = raw[i];
      if (b === 255) out[i] = NaN;
      else if (b > 254) throw new Error(`signed grid byte ${b} is out of range`);
      else out[i] = b - 127;
    }
    return out;
  }

  // =================================================================== traffic light
  /** Class of a probability: ``green`` below 10 %, ``amber`` from 10 to 40 %, ``red`` from 40 %, ``none`` without a product (plan 3.1, P3). */
  function semClass(p, th) {
    const t = th || THRESHOLDS;
    if (p === null || p === undefined || Number.isNaN(p)) return 'none';
    if (p < t.greenBelow) return 'green';
    if (p < t.redFrom) return 'amber';
    return 'red';
  }

  /** The same three classes for the en-route strip: share of the area with the product at or above 0.5 (plan 3.1, P8). */
  function zoneClass(share, th) {
    const t = th || THRESHOLDS;
    if (share === null || share === undefined || Number.isNaN(share)) return 'none';
    if (share < t.zoneGreenBelow) return 'green';
    if (share < t.zoneRedFrom) return 'amber';
    return 'red';
  }

  const SHAPES = { green: 'circle', amber: 'triangle', red: 'square', none: 'dash' };
  /** The traffic-light shape as SVG markup (24x24, ``currentColor``): the colour is never alone (plan 6.2). */
  function shapeSvg(cls, size) {
    const s = size || 14;
    const shape = SHAPES[cls] || 'dash';
    const body = shape === 'circle' ? '<circle cx="12" cy="12" r="9"/>'
      : shape === 'triangle' ? '<path d="M12 3 L22 21 L2 21 Z"/>'
        : shape === 'square' ? '<rect x="4" y="4" width="16" height="16"/>'
          : '<rect x="3" y="10.5" width="18" height="3"/>';
    return `<svg class="shape shape-${shape}" width="${s}" height="${s}" viewBox="0 0 24 24" aria-hidden="true" fill="currentColor">${body}</svg>`;
  }

  // =================================================================== leads
  /** Index of the last lead at or before ``h`` (the slider hour); -1 before the first scored lead. */
  /**
   * The runs of ``windows_h`` (leads in hours after the pass, ``[first, last]``) as UTC clock hours of the valid day: ``{a, b, single}`` with two-digit
   * strings.  A run of one lead is ``single`` ("around 15 UTC"); nothing (empty list) when the file has none: no line is shown.
   */
  function windowParts(runs, passHour) {
    const base = Number.isFinite(passHour) ? passHour : 0;
    const hh = (lead) => String((((base + lead) % 24) + 24) % 24).padStart(2, '0');
    return (Array.isArray(runs) ? runs : []).filter((r) => Array.isArray(r) && r.length === 2 && Number.isFinite(r[0]) && Number.isFinite(r[1]))
      .map(([a, b]) => ({ a: hh(a), b: hh(b), single: a === b }));
  }

  function leadIndex(leads, h) {
    let idx = -1;
    for (let i = 0; i < leads.length; i++) { if (leads[i] <= h) idx = i; else break; }
    return idx;
  }

  /**
   * The next hour of the 72 h film after ``h``: ``step`` hours on (1 by default; more with reduced motion), skipping the hours for which ``ok(hour)`` is false (a lead
   * with no product), and ``null`` when it runs past ``max``.  The hours of each hazard keep their own horizons: nothing is invented for the ones that have no product.
   */
  function playNext(h, max, step, ok) {
    for (let n = h + Math.max(1, step || 1); n <= max; n += 1) if (!ok || ok(n)) return n;
    return null;
  }

  // =================================================================== wind barbs (5, 10 and 50 kt)
  /** Wind speed in kt to the barb it is drawn with: calm (a circle) below 2.5 kt, else rounded to 5 kt: 50 = pennant, 10 = full, 5 = half. */
  function barbSpec(kt) {
    if (!Number.isFinite(kt) || kt < 0) return null;
    if (kt < 2.5) return { calm: true, kt: 0, pennants: 0, full: 0, half: 0 };
    const r = Math.max(5, Math.round(kt / 5) * 5);
    const pennants = Math.floor(r / 50);
    const rem = r - 50 * pennants;
    return { calm: false, kt: r, pennants, full: Math.floor(rem / 10), half: rem % 10 >= 5 ? 1 : 0 };
  }

  /**
   * SVG path data of a barb in a local frame: the station is at (0, 0), the staff goes up (north) to (0, -len), and the
   * feathers hang on its tip towards the right (the northern-hemisphere convention).  Rotate it by the direction the wind
   * comes FROM (clockwise from north) to put it on the map.  Returns ``{staff, feathers, pennants, calm}``.
   */
  function barbPath(kt, len, feather, gap) {
    const spec = barbSpec(kt);
    if (!spec) return null;
    const L = len || 40, F = feather || 16, G = gap || 6;
    if (spec.calm) return { spec, calm: 'M-5 0a5 5 0 1 0 10 0a5 5 0 1 0 -10 0', staff: '', feathers: '', pennants: '' };
    let y = -L;
    let pennants = '', feathers = '';
    for (let i = 0; i < spec.pennants; i++) { pennants += `M0 ${y}L${F} ${y}L0 ${y + G}Z`; y += G + 1; }
    if (spec.pennants) y += 2;
    for (let i = 0; i < spec.full; i++) { feathers += `M0 ${y}L${F} ${y - G}`; y += G; }
    if (spec.half) {
      if (!spec.pennants && !spec.full) y += G; // a lone half barb is set in from the tip so that it reads as 5 kt
      feathers += `M0 ${y}L${F / 2} ${y - G / 2}`;
    }
    return { spec, calm: '', staff: `M0 0L0 ${-L}`, feathers, pennants };
  }

  // =================================================================== runway sketch
  const EARTH_R = 6371008.8;
  /** Local metres east (x) and north (y) of ``(lat0, lon0)`` (small area: equirectangular). */
  function localXY(lat, lon, lat0, lon0) {
    const rad = Math.PI / 180;
    return { x: EARTH_R * (lon - lon0) * rad * Math.cos(lat0 * rad), y: EARTH_R * (lat - lat0) * rad };
  }

  const angDiff = (a, b) => Math.abs((((a - b) % 360) + 540) % 360 - 180); // 0..180

  /** The designator of the opposite end: ``06L`` <-> ``24R``, ``02`` <-> ``20``, ``36`` <-> ``18`` (number + 18, sides swapped). */
  function reciprocal(des) {
    const m = /^(\d{1,2})([LRC]?)$/.exec(String(des));
    if (!m) return null;
    let n = (Number(m[1]) + 18) % 36;
    if (n === 0) n = 36;
    const side = m[2] === 'L' ? 'R' : m[2] === 'R' ? 'L' : m[2];
    return String(n).padStart(2, '0') + side;
  }

  /**
   * The reciprocal ends of a runway file, paired.  First by designator (06L with 24R, 02 with 20); the ends left over are paired by
   * geometry: bearings that differ by 180 +- 8 deg, nearest first, each end used once.  Ends without a position are dropped.
   * Returns ``[[a, b], ...]`` and ``[[a], ...]`` for the unpaired ones.
   */
  function pairRunways(ends) {
    const ok = ends.filter((e) => Number.isFinite(e.lat) && Number.isFinite(e.lon) && Number.isFinite(e.brg));
    const used = new Set();
    const pairs = [];
    const byDes = new Map(ok.map((e, i) => [e.d, i]));
    ok.forEach((e, i) => {
      if (used.has(i)) return;
      const j = byDes.get(reciprocal(e.d));
      if (j === undefined || j === i || used.has(j) || Math.abs(angDiff(e.brg, ok[j].brg) - 180) > 8) return;
      used.add(i); used.add(j);
      pairs.push([e, ok[j]]);
    });
    const cands = [];
    for (let i = 0; i < ok.length; i++) {
      for (let j = i + 1; j < ok.length; j++) {
        if (used.has(i) || used.has(j) || Math.abs(angDiff(ok[i].brg, ok[j].brg) - 180) > 8) continue;
        const p = localXY(ok[j].lat, ok[j].lon, ok[i].lat, ok[i].lon);
        cands.push({ i, j, d: Math.hypot(p.x, p.y) });
      }
    }
    cands.sort((a, b) => a.d - b.d || a.i - b.i || a.j - b.j);
    for (const c of cands) {
      if (used.has(c.i) || used.has(c.j) || c.d > 9000) continue;
      used.add(c.i); used.add(c.j);
      pairs.push([ok[c.i], ok[c.j]]);
    }
    ok.forEach((e, i) => { if (!used.has(i)) pairs.push([e]); });
    return pairs;
  }

  /**
   * Layout of the runway sketch, north up, to scale (one scale for both axes).  ``ends`` are the entries of ``static/runways``:
   * ``{d, brg, lat, lon, len, w}``.  Returns ``{scale (px per m), runways: [{ends: [{d, x, y}], w}], centre}`` in SVG pixels
   * (``y`` grows downwards, so a point further north has a smaller ``y``).
   */
  function sketchLayout(ends, width, height, margin) {
    const m = margin === undefined ? 36 : margin;
    const pairs = pairRunways(ends);
    const all = pairs.flat();
    if (!all.length) return { scale: 0, runways: [], centre: { x: width / 2, y: height / 2 } };
    const lat0 = all.reduce((s, e) => s + e.lat, 0) / all.length;
    const lon0 = all.reduce((s, e) => s + e.lon, 0) / all.length;
    const pts = pairs.map((pr) => pr.map((e) => Object.assign({ e }, localXY(e.lat, e.lon, lat0, lon0))));
    const xs = pts.flat().map((p) => p.x), ys = pts.flat().map((p) => p.y);
    const spanX = Math.max(...xs) - Math.min(...xs), spanY = Math.max(...ys) - Math.min(...ys);
    const cx = (Math.max(...xs) + Math.min(...xs)) / 2, cy = (Math.max(...ys) + Math.min(...ys)) / 2;
    const span = Math.max(spanX, spanY, 200);
    const scale = Math.min((width - 2 * m) / Math.max(spanX, 1), (height - 2 * m) / Math.max(spanY, 1), (Math.min(width, height) - 2 * m) / 400);
    const sc = Math.min(scale, Math.max(width, height) / span);
    const runways = pts.map((pr) => ({
      w: pr[0].e.w || pr[1] && pr[1].e.w || null,
      ends: pr.map((p) => ({ d: p.e.d, brg: p.e.brg, x: width / 2 + (p.x - cx) * sc, y: height / 2 - (p.y - cy) * sc })),
    }));
    return { scale: sc, runways, centre: { x: width / 2, y: height / 2 } };
  }

  /** A "nice" length (m) for the scale bar that fits in ``maxPx`` pixels. */
  function scaleBar(scale, maxPx) {
    if (!(scale > 0)) return { m: 0, px: 0 };
    const opts = [100, 200, 250, 500, 1000, 2000, 5000];
    let best = opts[0];
    for (const o of opts) if (o * scale <= maxPx) best = o;
    return { m: best, px: best * scale };
  }

  // =================================================================== the model switch and the seals (pure)
  /**
   * Which arm a block of the surface file shows: the one the data say is the default (the latest model B where it exists, E-6 and the served
   * arm elsewhere).  Nothing in the URL or the screen chooses another one: there is no "compare with" and no per-cell switch any more
   * (older ``m=`` and ``f=`` links are ignored); the second argument is kept for the callers that still pass it and is not read.
   */
  function shownArm(block) {
    if (!block) return null;
    // the saved example opens every cell on the new model B, except a cell whose own day says it opens on climatology (C); the rule, the seals and the live panel are untouched
    if (AWR.publicCopy() && block.default_arm !== 'C' && Array.isArray(block.arms) && block.arms.includes('B')) return 'B';
    return block.default_arm;
  }

  /** The arm the model-switch table of a cell points to (Verification and Scoreboard compare models; it never changes the arm shown): from the latest model B to the previous model, from anything else to B (climatology when there is no B). */
  function switchArm(block) {
    if (block.default_arm === 'B') return block.arms.includes('A0') ? 'A0' : block.arms.includes('C') ? 'C' : 'B';
    return block.arms.includes('B') ? 'B' : block.default_arm;
  }

  const CANDIDATE_TEST_KEY = { 'demostrada': 'demonstrated', 'no demostrada': 'not_demonstrated', 'peor': 'worse', 'n/r': 'nr' };
  const FIELD1_VARIANT = {
    'demostrada (test cerrado)': 'demonstrated_closed',
    'demostrada (ventana prospectiva)': 'demonstrated_prospective',
    'confirmada': 'confirmed',
    'procedimiento verificado': 'procedure_verified',
    'no demostrada': 'not_demonstrated',
    'peor que la climatología': 'worse',
    'n/r': 'nr',
    'sensibilidad (sin recibo previo)': 'sensitivity',
  };
  const FIELD2_KEY = { 'demostrada': 'demonstrated', 'no aplica: se sirve el titular': 'not_applicable', 'no aplica: modelo entregado por la fase anterior': 'previous_phase' };

  /**
   * The seal of the arm shown in a cell of ``static/seals``: ``{kind, labelKey, variant, posthoc}``.
   * ``served``: the arm the cell was sealed for; ``candidate``: B with the verdict of its test (never a figure);
   * ``reference``: climatology, which has no seal; ``unsealed``: a cell without an entry in ``cells.json``.
   */
  function sealOf(cell, arm, opt) {
    if (arm === 'C') return { kind: 'reference', labelKey: null, variant: null, posthoc: !!(cell && cell.posthoc) };
    if (!cell) return { kind: 'unsealed', labelKey: 'no_evidence', variant: null, posthoc: false };
    if (arm === cell.served_arm) {
      const note = cell.field1_note === 'sin evidencia propia' ? 'no_evidence' : cell.label_key;
      return { kind: 'served', labelKey: note, variant: cell.label_key === 'no_evidence' ? 'no_evidence' : FIELD1_VARIANT[cell.field1] || cell.label_key, posthoc: !!cell.posthoc };
    }
    if (opt && opt.label_key && arm !== 'C') {
      return { kind: 'candidate', labelKey: opt.label_key, variant: FIELD1_VARIANT[opt.field1] || null, posthoc: false, test: null };
    }
    const cand = cell.candidate;
    if (cand && cand.arm === arm) {
      const key = CANDIDATE_TEST_KEY[cand.test] || 'no_evidence';
      return { kind: 'candidate', labelKey: key, variant: null, posthoc: !!cell.posthoc, test: cand.test };
    }
    return { kind: 'unsealed', labelKey: 'no_evidence', variant: null, posthoc: false };
  }

  /** CSS class suffix of a seal (``seal-not-demonstrated``): the palette has five styles; a cell with no evidence uses the dashed one. */
  function sealClass(seal) {
    if (!seal || seal.kind === 'reference') return 'seal-ref';
    const k = seal.labelKey;
    if (k === 'no_evidence') return 'seal-not-demonstrated';
    return 'seal-' + String(k).replace(/_/g, '-');
  }

  /** Per-day tile of an arm: from the file's ``tiles`` when it has them, else computed from the series (same rule). */
  function tileOf(block, arm, day, leads) {
    if (!block) return { max_p: null, x_clim: null };
    const rows = block.tiles && block.tiles[arm];
    if (rows) { const r = rows.find((x) => x.day === day); if (r) return r; }
    if (Array.isArray(block.p && block.p[arm]) && leads) {
      const vals = block.p[arm].filter((v, i) => v !== null && Math.floor(leads[i] / 24) === day);
      const m = vals.length ? Math.max(...vals) : null;
      const c = (block.p.C || []).find((v) => v);
      return { day, max_p: m, x_clim: m === null || !c ? null : Math.round((m / c) * 100) / 100 };
    }
    if (typeof (block.p && block.p[arm]) === 'number' && day === 0) {
      const v = block.p[arm], c = block.p.C;
      return { day: 0, max_p: v, x_clim: v === null || !c ? null : Math.round((v / c) * 100) / 100 };
    }
    return { max_p: null, x_clim: null };
  }

  Object.assign(AWR, {
    parseHash, resolveLegacy, formatHash, sig3, playNext, fmtNumber, fmtPctNumber, fmtPctLabel, fmtPctExact, fmtValid, fmtDate, esc, fill, decodePct, decodeSigned,
    semClass, zoneClass, shapeSvg, leadIndex, windowParts, reciprocal, barbSpec, barbPath, localXY, pairRunways, sketchLayout, scaleBar,
    shownArm, switchArm, sealOf, sealClass, tileOf, FIELD1_VARIANT, FIELD2_KEY, EXPERIMENTAL_RISKS, expBadge,
  });

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = AWR;
    return; // node: the pure half only
  }

  // =================================================================== the frame (browser only)
  const state = Object.assign({}, DEFAULTS);
  AWR.state = state;
  const listeners = {};
  AWR.on = (name, fn) => { (listeners[name] = listeners[name] || []).push(fn); };
  AWR.emit = (name, arg) => { (listeners[name] || []).forEach((fn) => fn(arg)); };

  /** DOM builder: ``h('div', {class: 'x', onclick: fn}, 'text', child)``; ``html`` sets innerHTML (always escaped by the caller). */
  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === undefined || v === null || v === false) continue;
      if (k === 'html') el.innerHTML = v;
      else if (k === 'text') el.textContent = v;
      else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
      else if (k === 'class') el.className = v;
      else el.setAttribute(k, v === true ? '' : String(v));
    }
    for (const kid of kids.flat()) {
      if (kid === undefined || kid === null || kid === false) continue;
      el.appendChild(typeof kid === 'string' ? document.createTextNode(kid) : kid);
    }
    return el;
  }
  AWR.h = h;
  /** ``replaceChildren`` without the pieces that are not there: the browser would write them as the word «null». */
  AWR.fill = (el, ...kids) => el.replaceChildren(...kids.filter((k) => k !== null && k !== undefined && k !== false));

  // ----------------------------------------------------------------- text and numbers in the current language
  AWR.t = function (key, params) {
    const bundle = AWR.data['static/i18n'] || {};
    const text = (bundle[state.lang] && bundle[state.lang][key]) ?? (bundle.en && bundle.en[key]);
    return text === undefined ? key : nameCodes(fill(text, params));
  };
  AWR.has = (key) => !!(AWR.data['static/i18n'] && AWR.data['static/i18n'][state.lang] && AWR.data['static/i18n'][state.lang][key] !== undefined);
  AWR.num = (x, d) => fmtNumber(x, state.lang, d);
  AWR.pct = (p, d) => fmtPctLabel(p, state.lang, d);
  AWR.pctExact = (p, d) => fmtPctExact(p, state.lang, d); // the exact value for a tooltip when the label says "<1"
  AWR.palette = () => AWR.data['static/palette'] || null;
  AWR.thresholds = () => { const p = AWR.palette(); return p && p.thresholds ? { greenBelow: p.thresholds.green_below, redFrom: p.thresholds.red_from, zoneGreenBelow: p.thresholds.zone_green_below, zoneRedFrom: p.thresholds.zone_red_from } : THRESHOLDS; };
  AWR.sem = (p) => semClass(p, AWR.thresholds());
  AWR.zone = (s) => zoneClass(s, AWR.thresholds());

  // ----------------------------------------------------------------- data loading (script tags: file:// forbids fetch)
  const loading = {};
  AWR.load = function (key) {
    if (AWR.data[key] !== undefined) return Promise.resolve(AWR.data[key]);
    if (loading[key]) return loading[key];
    loading[key] = new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = 'data/' + key + '.js';
      s.async = true;
      s.onload = () => {
        const obj = AWR.data[key];
        if (obj === undefined) return reject(new Error(AWR.t('app.error.load', { file: s.src })));
        if (obj && obj.schema !== undefined && obj.schema !== AWR.SCHEMA) return reject(new Error(AWR.t('app.error.schema', { file: key })));
        resolve(obj);
      };
      s.onerror = () => { delete loading[key]; reject(new Error(AWR.t('app.error.load', { file: 'data/' + key + '.js' }))); };
      document.head.appendChild(s);
    });
    return loading[key];
  };
  AWR.tryLoad = (key) => AWR.load(key).catch(() => null);

  AWR.day = () => AWR.data['days/' + state.day + '/surface'] || null;
  AWR.meta = () => AWR.data['days/' + state.day + '/meta'] || null;
  AWR.upper = () => AWR.data['days/' + state.day + '/upper'] || null;
  AWR.airportMeta = (icao) => ((AWR.data['static/airports'] || {}).airports || {})[icao] || { icao, name: icao };
  AWR.sealCell = (icao, risk) => {
    const s = AWR.data['static/seals'];
    return s ? s.cells.find((c) => c.cell === `${icao}|${risk}`) || null : null;
  };
  /** The seal of an arm other than the served one, when the seals file carries the model-switch table (``seals.model_switch_table``). */
  AWR.switchOption = (icao, risk, arm) => {
    const s = AWR.data['static/seals'];
    const row = AWR.switchRow(icao, risk);
    return row ? row.options.find((o) => o.arm === arm) || null : null;
  };
  /** The row of the model-switch table (``seals.switch``) of a cell: its default arm, its options and its post-hoc texts (E-3, E-6). */
  AWR.switchRow = (icao, risk) => {
    const s = AWR.data['static/seals'];
    return s && s.switch && s.switch.cells ? s.switch.cells.find((c) => c.cell === `${icao}|${risk}`) || null : null;
  };
  AWR.block = (icao, risk) => {
    const d = AWR.day();
    const a = d && d.airports[icao];
    return a && a.status === 'ok' ? a[risk] || null : null;
  };
  /** The state of one cell at the slider hour: shown arm, seal, probability series. */
  /**
   * The alternative model of a wind or fog cell, from the declared table (``switch_arm`` of ``posthoc.json`` through ``seals.switch``): V5 (B) where the sealed rule
   * serves A0, the previous model A0 where it serves B.  ``null`` where the cell has no entry (LEMD, LEMG) or the arm is not in the file.
   */
  AWR.altArm = (icao, risk, block) => {
    const b0 = block || AWR.block(icao, risk);
    const row = AWR.switchRow(icao, risk);
    if (AWR.publicCopy() && b0 && row && shownArm(b0) !== 'C') { // saved example: the one click goes to the model the sealed rule serves, when it is not the one on screen
      const served = row.served_by_rule;
      if (served && served !== 'C' && served !== shownArm(b0) && b0.arms.includes(served)) return served;
    }
    const alt = row && row.posthoc ? row.posthoc.switch_arm : null;
    if (alt === 'C') return null; // climatology is no model: the E-6 entry of LEMG fog (default B) offers no selector
    const b = block || AWR.block(icao, risk);
    return alt && b && b.arms.includes(alt) && alt !== b.default_arm ? alt : null;
  };
  /**
   * How the alternative is labelled, derived from the seal of its own hash (never typed per airport): where the alternative is B (the sealed rule serves A0),
   * ``better`` when the closed test shows B better than A0 (verdict of the contrast B-A0 demonstrated), else ``neutral``; ``previous`` where it is A0.
   */
  AWR.altKind = (icao, risk, alt) => {
    if (alt !== 'B') return 'previous';
    const o = AWR.switchOption(icao, risk, 'B');
    return o && o.improvement_vs_A0 === 'demostrada' ? 'better' : 'neutral';
  };
  AWR.cellView = (icao, risk) => {
    const block = AWR.block(icao, risk);
    if (!block) return null;
    let arm = shownArm(block);
    const alt = AWR.state.model === 'alt' && AWR.state.screen === 'airport' && icao === AWR.state.ap && risk === AWR.state.risk ? AWR.altArm(icao, risk, block) : null;
    if (alt) arm = alt;
    const cell = AWR.sealCell(icao, risk);
    return { icao, risk, block, arm, cell, seal: sealOf(cell, arm, AWR.switchOption(icao, risk, arm)), posthoc: !!(block.posthoc || (cell && cell.posthoc)) };
  };

  // ----------------------------------------------------------------- state changes
  let screenName = null;
  function setHashSilently(fragment) {
    try { history.replaceState(null, '', fragment ? '#' + fragment : location.pathname + location.search); } catch (e) { location.hash = fragment; }
  }

  /** ``AWR.setState({h: 30})``: merge, write the URL, and update what depends on it.  ``push`` adds a history entry (screens). */
  AWR.setState = function (patch, push) {
    patch = resolveLegacy(patch); // one place: an old screen name from any caller becomes the screen that carries it
    if (patch.screen && patch.screen !== state.screen && patch.part === undefined && state.part) patch = Object.assign({}, patch, { part: null });
    if (patch.screen && patch.screen !== 'works' && patch.view === undefined && state.view) patch = Object.assign({}, patch, { view: '' }); // leaving «How it works» drops its route
    const before = Object.assign({}, state);
    if (state.model === 'alt' && patch.model === undefined && ((patch.ap !== undefined && patch.ap !== state.ap) || (patch.risk !== undefined && patch.risk !== state.risk) || (patch.screen !== undefined && patch.screen !== state.screen))) patch = Object.assign({}, patch, { model: 'default' }); // the alternative is chosen for the cell on screen: another cell or screen opens on its default
    Object.assign(state, patch);
    const changed = Object.keys(patch).filter((k) => before[k] !== state[k]);
    if (!changed.length) return;
    const frag = formatHash(state);
    if (push) { try { history.pushState(null, '', '#' + frag); } catch (e) { location.hash = frag; } } else setHashSilently(frag);
    afterChange(changed, before);
  };

  function afterChange(changed, before) {
    if (changed.includes('lang')) { document.documentElement.lang = state.lang; buildChrome(); }
    if (changed.includes('pres')) {
      document.body.classList.toggle('pres', !!state.pres);
      const b = document.querySelector('.pres-btn');
      if (b) b.setAttribute('aria-pressed', state.pres ? 'true' : 'false');
    }
    if (changed.includes('day')) { loadDay().then(() => renderScreen(true), (e) => { if (before.day) state.day = before.day; showError(e); }); return; }
    if (changed.some((k) => ['h', 'lang', 'model', 'cand'].includes(k))) updateSlider();
    if (changed.includes('screen') || changed.includes('lang')) renderScreen(true);
    else renderScreen(false, changed);
    AWR.emit('state', { changed, before });
  }

  // Screens that keep their own keys in the fragment (the en-route screens: ``lay``, ``fl``, ``from``, ``to``...) register a hook: it is given the
  // fragment, takes what concerns it and says whether that changed what is on screen.
  const hashHooks = [];
  AWR.onHash = (fn) => { hashHooks.push(fn); };
  const KEY_NAMES = new Set([...Object.keys(HASH_KEYS), ...Object.keys(HASH_ALIASES)]);
  /** The keys of the fragment that are not the frame's (they belong to a screen): written back as they are when the frame corrects the fragment. */
  const foreignKeys = (hash) => String(hash || '').replace(/^#/, '').split('&').filter((p) => p && !KEY_NAMES.has(p.split('=')[0])).join('&');
  /** The day a fragment asks for: its own when the site has it, else (no ``d``, or a date the site does not have) the latest, as at the start. */
  function dayOf(asked) {
    const idx = AWR.data['days/index'];
    if (!idx || !Array.isArray(idx.days)) return asked || state.day;
    return asked && idx.days.includes(asked) ? asked : idx.latest;
  }

  window.addEventListener('hashchange', () => {
    const hash = location.hash;
    const next = parseHash(hash);
    next.day = dayOf(next.day);
    const extras = hashHooks.map((fn) => fn(hash)).some(Boolean); // before the frame writes the fragment back with the extras it knows
    const patch = {};
    for (const k of Object.keys(DEFAULTS)) if (next[k] !== state[k]) patch[k] = next[k];
    const changed = Object.keys(patch);
    if (next.day !== parseHash(hash).day) setHashSilently([formatHash(Object.assign({}, parseHash(hash), { day: next.day })), foreignKeys(hash)].filter(Boolean).join('&')); // the fragment names a day the site does not have
    if (changed.length) {
      const before = Object.assign({}, state);
      Object.assign(state, patch);
      afterChange(changed, before);
    }
    if (extras && !changed.some((k) => ['day', 'screen', 'lang'].includes(k))) renderScreen(true); // the extra keys changed with the screen open
  });
  window.addEventListener('popstate', () => window.dispatchEvent(new Event('hashchange')));

  // ----------------------------------------------------------------- screens
  AWR.registerScreen = (name, impl) => { AWR.screens[name] = impl; };

  function renderScreen(full, changed) {
    const view = document.getElementById('view');
    if (!view) return;
    const impl = AWR.screens[state.screen];
    if (screenName !== state.screen || full) {
      const prev = AWR.screens[screenName];
      if (prev && prev.destroy) prev.destroy();
      view.replaceChildren();
      screenName = state.screen;
      updateTabs();
      if (!impl) { view.appendChild(h('p', { class: 'pending', text: AWR.t('app.screen_pending') })); return; }
      try { impl.render(view); } catch (e) { showError(e); }
      return;
    }
    if (!impl) return;
    try {
      if (impl.update) impl.update(view, changed || []);
      else { impl.destroy && impl.destroy(); view.replaceChildren(); impl.render(view); }
    } catch (e) { showError(e); }
  }
  AWR.rerender = () => renderScreen(true);

  function showError(e) {
    const view = document.getElementById('view');
    if (view) view.replaceChildren(h('p', { class: 'error', role: 'alert', text: String(e && e.message || e) }));
    noteError(e && e.message || e);
    if (root.console) console.error(e);
  }
  AWR.showError = showError;

  // ----------------------------------------------------------------- tooltip: on hover and focus, pinned by click (video, keyboard)
  const tip = { el: null, pinned: null, owner: null };
  function tipEl() {
    if (!tip.el) {
      tip.el = h('div', { class: 'tip', role: 'tooltip', id: 'tip', hidden: true });
      document.body.appendChild(tip.el);
    }
    return tip.el;
  }
  function placeTip(anchor) {
    const el = tipEl();
    el.hidden = false;
    const r = anchor.getBoundingClientRect();
    const w = el.offsetWidth, hh = el.offsetHeight;
    let x = Math.min(Math.max(8, r.left), window.innerWidth - w - 8);
    let y = r.bottom + 6;
    if (y + hh > window.innerHeight - 8) y = Math.max(8, r.top - hh - 6);
    el.style.left = x + window.scrollX + 'px';
    el.style.top = y + window.scrollY + 'px';
  }
  AWR.tip = {
    /** ``bind(el, () => html)``: ``html`` must be built with ``AWR.esc`` for any data. */
    bind(el, build) {
      el.setAttribute('tabindex', el.getAttribute('tabindex') || '0');
      el.setAttribute('aria-describedby', 'tip');
      const show = () => { if (tip.pinned && tip.pinned !== el) return; tipEl().innerHTML = build(); tip.owner = el; placeTip(el); };
      const hide = () => { if (tip.pinned === el) return; if (tip.owner === el) { tipEl().hidden = true; tip.owner = null; } };
      el.addEventListener('mouseenter', show);
      el.addEventListener('focus', show);
      el.addEventListener('mouseleave', hide);
      el.addEventListener('blur', hide);
      el.addEventListener('click', (ev) => {
        if (ev.target.closest && ev.target.closest('a,button,select,input') && ev.target !== el) return;
        if (tip.pinned === el) { tip.pinned = null; el.classList.remove('pinned'); hide(); return; }
        if (tip.pinned) tip.pinned.classList.remove('pinned');
        show(); tip.pinned = el; el.classList.add('pinned');
      });
    },
    hide() { if (tip.el) tip.el.hidden = true; if (tip.pinned) tip.pinned.classList.remove('pinned'); tip.pinned = null; tip.owner = null; },
  };
  document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') AWR.tip.hide(); });

  // ----------------------------------------------------------------- seal text (tile tooltip and the fixed panel)
  AWR.sealLabel = (seal) => {
    if (!seal || seal.kind === 'reference') return '';
    return AWR.t('seal.' + seal.labelKey) + (seal.posthoc ? ' ' + AWR.t('seal.post_hoc') : '');
  };

  function figuresOf(cell) {
    const out = {};
    for (const f of cell.figures || []) {
      const dot = f.name.lastIndexOf('.');
      const contrast = f.name.slice(0, dot), name = f.name.slice(dot + 1);
      (out[contrast] = out[contrast] || []).push({ name, value: f.value, source: f.source, column: f.column });
    }
    return out;
  }

  /** The body of a seal as HTML: every figure with its file and column (plan 4.1).  ``arm`` is the arm shown. */
  /** ``measured`` is a text or a ``{en, es}`` pair: the one of the language on screen. */
  AWR.measuredText = (m) => (!m ? '' : typeof m === 'string' ? m : (m[state.lang] || m.en || Object.values(m).join(' · ')));

  AWR.sealHtml = function (cv, full) {
    const cell = cv.cell, seal = cv.seal, t = AWR.t;
    if (cell && seal.kind === 'served' && cell.hover && cell.hover[state.lang]) { // the text built from the figures of the seal (awr.panel.seals.hover_text)
      const lines = String(cell.hover[state.lang]).split('\n').map((l) => `<p>${esc(l)}</p>`).join('');
      return `<div class="hover-text${full ? ' full' : ''}">${lines}</div>`;
    }
    const rows = [];
    const dl = (k, v) => rows.push(`<dt>${esc(k)}</dt><dd>${v}</dd>`);
    if (seal.kind === 'reference') {
      dl(t('seal.title'), esc(t('arm.C')));
    } else if (seal.kind === 'candidate') {
      dl(t('seal.title'), `${esc(AWR.sealLabel(seal))} <span class="muted">(${esc(t('seal.candidate'))})</span>`);
      if (seal.test) dl(t('seal.candidate'), esc(`B · ${seal.test === 'sin test: pendiente de la ventana' ? t('seal.no_test') : t('seal.' + seal.labelKey)}`));
    }
    if (cell && seal.kind === 'served') {
      const f2 = FIELD2_KEY[cell.field2];
      let variant = seal.variant && AWR.has('seal.variant.' + seal.variant) ? t('seal.variant.' + seal.variant) : t('seal.' + seal.labelKey);
      if (/\{\w+\}/.test(variant)) variant = t('seal.' + seal.labelKey); // a variant with placeholders is written by the hover text
      dl(t('seal.field1'), esc(variant + (seal.posthoc ? ' ' + t('seal.post_hoc') : '')));
      dl(t('seal.field2'), esc(f2 && AWR.has('seal.field2.' + f2) ? t('seal.field2.' + f2) : cell.field2));
      if (cell.field1_note) dl(t('seal.note'), esc(cell.field1_note === 'sin evidencia propia' ? t('seal.no_evidence') : cell.field1_note));
      if (cell.measured) dl(t('seal.measured'), esc(AWR.measuredText(cell.measured)));
      const figs = figuresOf(cell);
      const evid = (cell.evidence || []);
      const names = new Set([...evid.map((e) => e.contrast), ...Object.keys(figs)]);
      if (names.size) {
        const items = [];
        for (const c of names) {
          const e = evid.find((x) => x.contrast === c) || {};
          const fl = (figs[c] || []).map((f) => {
            const label = { estimate: t('seal.estimate'), ci_lo: t('seal.interval') + ' lo', ci_hi: t('seal.interval') + ' hi', p_holm: t('seal.holm'), n_cases: t('seal.cases'), units_with: t('seal.units_event'), units_without: t('seal.units_no_event') }[f.name] || f.name;
            const val = Number.isFinite(f.value) ? (Number.isInteger(f.value) && /^(n_|units)/.test(f.name) ? AWR.num(f.value, 0) : AWR.num(Number(sig3(f.value)), Math.max(0, (sig3(f.value).split('.')[1] || '').length))) : esc(f.value);
            return `<li><span>${esc(label)}</span> <b>${esc(val)}</b> <span class="src">${esc(t('seal.source', { file: f.source, column: f.column || '' }))}</span></li>`;
          }).join('');
          const verdict = { 'demostrada': t('seal.demonstrated'), 'no demostrada': t('seal.not_demonstrated'), 'peor': t('seal.worse'), 'n/r': t('seal.nr') }[e.verdict] || e.verdict || '';
          items.push(`<li class="ev"><b>${esc(c)}</b> ${esc(verdict)}${e.opened ? ' <span class="muted">' + esc(e.opened) + '</span>' : ''}<ul>${fl}</ul></li>`);
        }
        dl(t('seal.evidence'), `<ul class="evidence">${items.join('')}</ul>`);
      }
      if (cell.climatology_frequency !== undefined && cell.climatology_frequency !== null) dl(t('seal.climatology'), esc(AWR.pct(cell.climatology_frequency, 1) + ' %'));
      dl(t('seal.hash'), `<code>${esc(String(cell.served_inference_sha256 || '').slice(0, 12))}</code> · ${esc(cell.served_arm)}`);
      if (cell.candidate) dl(t('seal.candidate'), `${esc(cell.candidate.arm)} <code>${esc(String(cell.candidate.inference_sha256 || '').slice(0, 12))}</code> · ${esc(cell.candidate.test === 'sin test: pendiente de la ventana' ? t('seal.no_test') : t('seal.' + (CANDIDATE_TEST_KEY[cell.candidate.test] || 'no_evidence')))}`);
    } else if (!cell) {
      dl(t('seal.evidence'), esc(t('seal.no_evidence')));
    }
    return `<dl class="seal-dl${full ? ' full' : ''}">${rows.join('')}</dl>`;
  };

  // ----------------------------------------------------------------- the map (MapLibre, online base map; embedded coast offline)
  const BASE_STYLE = 'https://tiles.openfreemap.org/styles/dark';
  const FIRST_PAINT_MS = 8000;

  function fallbackStyle() {
    const coast = AWR.data['static/coast'];
    const style = { version: 8, sources: {}, layers: [{ id: 'bg', type: 'background', paint: { 'background-color': '#0b1118' } }] };
    if (coast) {
      style.sources.coast = { type: 'geojson', data: coast };
      style.layers.push({ id: 'coast', type: 'line', source: 'coast', paint: { 'line-color': '#6f8fae', 'line-width': 1.4 } });
    }
    return style;
  }

  // A map is "idle" when its style, tiles and sources have all loaded and it has drawn the last frame.  A capture (screenshot, video,
  // test) that does not wait for it shows a blank map: tiles arrive after ``data-ready``.  ``<body data-maps-idle>`` is ``0`` while any
  // map is loading and ``1`` when all are idle (absent on screens without a map); each map container carries ``data-map-idle`` too.
  const mapsBusy = new Set();
  function trackIdle(map, container) {
    const sync = () => { document.body.setAttribute('data-maps-idle', mapsBusy.size ? '0' : '1'); };
    const busy = () => { mapsBusy.add(map); container.setAttribute('data-map-idle', '0'); sync(); };
    const idle = () => { mapsBusy.delete(map); container.setAttribute('data-map-idle', '1'); sync(); };
    busy();
    map.on('idle', idle);
    map.on('dataloading', busy);
    map.on('movestart', busy);
    map.on('remove', () => { mapsBusy.delete(map); sync(); });
  }
  AWR.trackIdle = trackIdle; // for screens that build their own map (the airport orthophoto)
  AWR.mapsIdle = () => !document.body.hasAttribute('data-maps-idle') || document.body.getAttribute('data-maps-idle') === '1';

  /**
   * A MapLibre map with the online dark base map; if it does not load (no network) the embedded coastline replaces it and a notice is
   * shown.  ``onStyle(map)`` runs after every style load (also after the fallback), where the screen adds its own layers.
   * Returns ``null`` when maps are off (``map=0`` in the URL, used by the tests) or MapLibre is missing.
   */
  AWR.fallbackStyle = () => fallbackStyle(); // for screens that build their own map
  AWR.makeMap = function (container, opts, onStyle) {
    if (!state.map || !root.maplibregl) return null;
    let map;
    try {
      map = new root.maplibregl.Map({ container, style: BASE_STYLE, center: opts.center, zoom: opts.zoom, attributionControl: false, minZoom: opts.minZoom || 3, maxZoom: opts.maxZoom || 16, dragRotate: false, pitchWithRotate: false });
    } catch (e) {
      container.appendChild(h('p', { class: 'map-note', text: AWR.t('app.offline') }));
      return null;
    }
    map.addControl(new root.maplibregl.NavigationControl({ showCompass: false }), 'top-left');
    trackIdle(map, container);
    // the base style asks for sprites it does not ship: an empty image keeps the console clean
    map.on('styleimagemissing', (ev) => { if (!map.hasImage(ev.id)) map.addImage(ev.id, { width: 1, height: 1, data: new Uint8Array(4) }); });
    let loaded = false, fell = false;
    const fallback = () => {
      if (fell || loaded) return;
      fell = true;
      container.classList.add('offline');
      container.appendChild(h('p', { class: 'map-note', text: AWR.t('app.offline') }));
      const swap = () => { try { map.setStyle(fallbackStyle()); } catch (e) { /* the map is already gone */ } };
      if (AWR.data['static/coast'] !== undefined) swap(); else AWR.tryLoad('static/coast').then(swap); // the coast may still be on its way
    };
    map.on('style.load', () => { if (!fell) loaded = true; onStyle && onStyle(map); });
    map.on('error', (ev) => { if (!loaded && ev && ev.error) fallback(); });
    setTimeout(() => { if (!loaded) fallback(); }, FIRST_PAINT_MS);
    return map;
  };

  /** The attribution the base map's terms ask for: always visible, with its links (also on the offline fallback). */
  AWR.attribution = function () {
    const text = AWR.t('label.map_attribution');
    const links = { OpenFreeMap: 'https://openfreemap.org', OpenMapTiles: 'https://www.openmaptiles.org/', OpenStreetMap: 'https://www.openstreetmap.org/copyright', 'Natural Earth': 'https://www.naturalearthdata.com/' };
    let html = esc(text);
    for (const [name, url] of Object.entries(links)) html = html.replace(name, `<a href="${url}" target="_blank" rel="noopener noreferrer">${name}</a>`);
    return h('p', { class: 'map-attrib', html });
  };

  // ----------------------------------------------------------------- the lead slider (0-72 h)
  function sliderValueText() {
    const d = AWR.day();
    const init = d && d.init_time;
    const idx = d ? leadIndex(d.leads, state.h) : -1;
    const main = AWR.t('slider.value', { h: state.h, time: init ? fmtValid(init, state.h, state.lang) : '' });
    return idx < 0 ? main + ' · ' + AWR.t('slider.no_product') : main;
  }
  function updateSlider() {
    const out = document.getElementById('slider-out');
    const inp = document.getElementById('slider');
    if (inp && Number(inp.value) !== state.h) inp.value = state.h;
    if (out) out.textContent = sliderValueText();
    if (inp) inp.setAttribute('aria-valuetext', sliderValueText());
  }


  // ----------------------------------------------------------------- the 72 h film: play/pause and speed (1x, 2x) beside the slider
  const film = { on: false, speed: 1, timer: null, ui: null };
  const reducedMotion = () => !!(root.matchMedia && root.matchMedia('(prefers-reduced-motion: reduce)').matches);
  /** The first hour that has a product on the screen that is open: the surface leads for the airports, the upper-air leads for the route screens. */
  function filmOk(hour) {
    if (state.screen === 'flight') {
      const up = AWR.data[`days/${state.day}/upper`];
      const ls = up && up.layers ? up.layers.map((l) => l.lead_h) : [];
      return !ls.length || hour >= Math.min(...ls);
    }
    const d = AWR.day();
    return !d || !d.leads || leadIndex(d.leads, hour) >= 0;
  }
  function filmPaint() {
    if (!film.ui) return;
    film.ui.play.textContent = film.on ? '⏸' : '▶';
    film.ui.play.setAttribute('aria-pressed', film.on ? 'true' : 'false');
    film.ui.play.setAttribute('aria-label', AWR.t(film.on ? 'slider.pause' : 'slider.play'));
    film.ui.play.title = AWR.t(film.on ? 'slider.pause' : 'slider.play');
    film.ui.speed.textContent = film.speed + '×';
    film.ui.speed.setAttribute('aria-label', AWR.t('slider.speed', { x: film.speed }));
    document.body.setAttribute('data-playing', film.on ? '1' : '0');
  }
  function filmStop() {
    film.on = false;
    if (film.timer) { clearTimeout(film.timer); film.timer = null; }
    filmPaint();
  }
  function filmTick() {
    film.timer = null;
    if (!film.on) return;
    const next = playNext(state.h, MAX_H, reducedMotion() ? 3 : 1, filmOk); // reduced motion: jumps of 3 h, and every transition is already off (motion.js)
    if (next === null) { filmStop(); return; }
    AWR.setState({ h: next });
    film.timer = setTimeout(filmTick, (reducedMotion() ? 1100 : 650) / film.speed);
  }
  function filmToggle() {
    if (film.on) { filmStop(); return; }
    if (state.h >= MAX_H) AWR.setState({ h: playNext(-1, MAX_H, 1, filmOk) ?? 0 }); // at the end: start again from the first hour with a product
    film.on = true;
    filmPaint();
    film.timer = setTimeout(filmTick, 250);
  }
  AWR.film = { toggle: filmToggle, stop: filmStop, isPlaying: () => film.on, setSpeed: (x) => { film.speed = x === 2 ? 2 : 1; filmPaint(); } };
  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', () => { if (document.hidden) filmStop(); });

  /** ``data-more`` on the tab row says which sides still hide tabs («l», «r»): the CSS fades those edges (phones scroll the row). */
  function syncTabsMore() {
    const tabs = document.getElementById('tabs');
    if (!tabs) return;
    if (!(root.matchMedia && root.matchMedia('(max-width: 760px)').matches)) { tabs.removeAttribute('data-more'); return; } // the fade is a phone thing (and the DOM of a desktop stays the same from load to load)
    const l = tabs.scrollLeft > 4, r = tabs.scrollLeft + tabs.clientWidth < tabs.scrollWidth - 4;
    tabs.setAttribute('data-more', (l ? 'l' : '') + (r ? 'r' : ''));
  }
  function updateTabs() {
    const tabs = document.getElementById('tabs');
    document.body.setAttribute('data-screen', state.screen); // CSS: a phone hides the lead slider on the screens that do not use it
    document.querySelectorAll('#tabs [role=tab]').forEach((b) => {
      const on = b.dataset.screen === state.screen;
      b.setAttribute('aria-selected', on ? 'true' : 'false');
      if (on) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current');
      b.tabIndex = on ? 0 : -1;
      if (on && tabs && tabs.scrollWidth > tabs.clientWidth + 1) { // the active tab comes into view, centred, inside the row only (the page does not move)
        tabs.scrollTo({ left: Math.max(0, b.offsetLeft - (tabs.clientWidth - b.offsetWidth) / 2), behavior: 'auto' }); // instant: the fade state is then the same from load to load
      }
    });
    syncTabsMore();
  }

  function switchEl(id, label, checked, onchange, note) {
    const input = h('input', { type: 'checkbox', id, checked: checked ? true : null, role: 'switch', 'aria-label': AWR.t('a11y.switch', { name: label }) });
    input.checked = !!checked;
    input.addEventListener('change', () => onchange(input.checked));
    return h('label', { class: 'switch', for: id, title: note || null }, input, h('span', { class: 'switch-track', 'aria-hidden': 'true' }), h('span', { class: 'switch-label', text: label }));
  }
  AWR.switchEl = switchEl;

  function buildChrome() {
    const t = AWR.t;
    const header = document.getElementById('top');
    if (!header) return;
    const meta = AWR.meta();
    const idx = AWR.data['days/index'] || { days: [] };
    const age = meta ? (Date.now() - Date.parse(meta.generated_at)) / 3600000 : null;
    const stale = !AWR.publicCopy() && meta && (meta.stale_hours > 0 || (age !== null && age > 30)) ? Math.round(meta.stale_hours > 0 ? meta.stale_hours : age) : null;
    const daySel = h('select', { id: 'day-select', 'aria-label': t('app.day') },
      ...idx.days.map((d) => h('option', { value: d, text: fmtDate(d), selected: d === state.day ? true : null })));
    daySel.value = state.day || '';
    daySel.addEventListener('change', () => AWR.setState({ day: daySel.value }));
    const langBtn = (l) => h('button', { type: 'button', class: 'lang' + (state.lang === l ? ' on' : ''), 'aria-pressed': state.lang === l ? 'true' : 'false', lang: l, text: l.toUpperCase(), title: t('app.lang.' + l), onclick: () => AWR.setState({ lang: l }) });
    header.replaceChildren(
      h('div', { class: 'brand' }, h('h1', { text: t('app.title') }), h('p', { class: 'sub', text: t('app.subtitle') })),
      h('div', { class: 'passinfo' },
        meta ? h('span', { class: 'pass', text: t('app.pass', { date: fmtDate(meta.pass_date), time: meta.init_time.slice(11, 16) }) }) : null,
        stale !== null ? h('span', { class: 'stale', role: 'status', text: t('app.stale', { hours: stale }) }) : null,
        AWR.staticDay() ? h('span', { class: 'saved-chip', text: AWR.savedExample() }) : null,
        idx.days.length > 1 ? daySel : null),
      h('div', { class: 'tools' },
        h('div', { class: 'langs', role: 'group', 'aria-label': t('app.language') }, langBtn('en'), langBtn('es')),
        h('button', { type: 'button', class: 'pres-btn secondary', title: t('app.presentation_mode'), 'aria-pressed': state.pres ? 'true' : 'false', text: '▢', onclick: () => AWR.setState({ pres: state.pres ? 0 : 1 }) })));

    const tabs = document.getElementById('tabs');
    tabs.setAttribute('aria-label', t('a11y.tabs'));
    tabs.replaceChildren(...SCREENS.map((s) => h('button', { type: 'button', role: 'tab', class: 'tab' + (AWR.screens[s] ? '' : ' unbuilt'), 'data-screen': s, text: t('tab.' + s), onclick: () => AWR.setState({ screen: s }, true) })));
    tabs.onkeydown = (ev) => {
      const i = SCREENS.indexOf(state.screen);
      const j = ev.key === 'ArrowRight' ? Math.min(SCREENS.length - 1, i + 1) : ev.key === 'ArrowLeft' ? Math.max(0, i - 1) : i;
      if (j !== i) { ev.preventDefault(); AWR.setState({ screen: SCREENS[j] }, true); const b = tabs.querySelector(`[data-screen=${SCREENS[j]}]`); b && b.focus(); }
    };
    if (!tabs.dataset.watching) { tabs.dataset.watching = '1'; tabs.addEventListener('scroll', syncTabsMore, { passive: true }); root.addEventListener('resize', syncTabsMore); }
    updateTabs();

    // a public copy says what it is in one line, in the language on screen, and leads back to the project page
    let note = document.getElementById('snapshot-notice');
    const copy = AWR.publicCopy();
    if (copy) {
      if (!note) { note = h('div', { id: 'snapshot-notice', class: 'snapshot-notice', role: 'note' }); header.before(note); }
      const day = AWR.longDate(copy.date, state.lang);
      // the daily copy says plainly when its forecast is more than 36 h old at viewing time (the Mac was off); the saved example is a fixed example
      const old = copy.mode === 'public' && Date.now() - Date.parse(copy.date + 'T00:00:00Z') > 36 * 3600000;
      const key = copy.mode === 'static' ? 'app.static.notice' : old ? 'app.public.old' : 'app.public.banner';
      note.classList.toggle('old', !!old);
      note.replaceChildren(h('a', { class: 'about-link', href: '../index.html', text: t('app.static.about') }), h('span', { text: t(key, { day }) }));
    } else if (note) note.remove();

    const bar = document.getElementById('sliderbar');
    const input = h('input', { type: 'range', id: 'slider', min: '0', max: String(MAX_H), step: '1', value: String(state.h), 'aria-label': t('a11y.slider'), 'aria-valuemin': '0', 'aria-valuemax': String(MAX_H) });
    input.addEventListener('input', () => { filmStop(); AWR.setState({ h: Number(input.value) }); }); // moving the slider by hand stops the film
    const playBtn = h('button', { type: 'button', class: 'play-btn', onclick: filmToggle }), speedBtn = h('button', { type: 'button', class: 'speed-btn secondary', onclick: () => AWR.film.setSpeed(film.speed === 1 ? 2 : 1) });
    film.ui = { play: playBtn, speed: speedBtn };
    filmPaint();
    const ticks = h('div', { class: 'ticks', 'aria-hidden': 'true' }, ...[0, 12, 24, 36, 48, 60, 72].map((v) => h('span', { style: `left:${(v / MAX_H) * 100}%`, text: '+' + v })));
    bar.replaceChildren(
      h('label', { for: 'slider', class: 'slider-label', text: t('slider.label') }),
      h('div', { class: 'film', role: 'group', 'aria-label': t('slider.film') }, playBtn, speedBtn),
      h('div', { class: 'slider-wrap' }, h('div', { class: 'noprod', style: `width:${(9 / MAX_H) * 100}%`, title: t('slider.no_product') }), input, ticks),
      h('output', { id: 'slider-out', class: 'slider-out', for: 'slider' }));
    updateSlider();

    const skip = document.querySelector('.skip');
    if (skip) skip.textContent = t('app.skip_to_content');
    const foot = document.getElementById('foot');
    AWR.fill(foot, h('p', { class: 'footer-text', text: t('label.footer') }), AWR.publicCopy() ? h('p', { class: 'footer-text footer-credits', text: t('app.public.credits') }) : null); // a public copy credits the forecast data in full
  }
  AWR.buildChrome = buildChrome;

  document.addEventListener('keydown', (ev) => {
    if (ev.target && /^(INPUT|SELECT|TEXTAREA)$/.test(ev.target.tagName) && ev.target.type !== 'range' && ev.target.type !== 'checkbox') return;
    if (ev.key === 'p' || ev.key === 'P') { if (!ev.metaKey && !ev.ctrlKey) AWR.setState({ pres: state.pres ? 0 : 1 }); }
  });

  // ----------------------------------------------------------------- errors: counted on <body data-errors>, so that a test (or a person) can see them
  AWR.errors = [];
  const noteError = (what) => {
    AWR.errors.push(String(what));
    if (document.body) document.body.setAttribute('data-errors', String(AWR.errors.length));
  };
  window.addEventListener('error', (ev) => {
    if (ev.target && ev.target.getAttribute && ev.target.getAttribute('data-optional')) return; // a file that may well not be there (0-6 h)
    noteError(ev.target && ev.target.src ? 'load ' + ev.target.src : ev.message);
  }, true);
  window.addEventListener('unhandledrejection', (ev) => noteError(ev.reason && ev.reason.message || ev.reason));

  // ----------------------------------------------------------------- boot
  async function loadDay() {
    const d = state.day;
    if (!d) return;
    await Promise.all([AWR.load('days/' + d + '/meta'), AWR.load('days/' + d + '/surface')]);
    buildChrome();
  }

  AWR.boot = async function () {
    Object.assign(state, parseHash(location.hash));
    document.documentElement.lang = state.lang;
    document.body.classList.toggle('pres', !!state.pres);
    const view = document.getElementById('view');
    try {
      await Promise.all(['static/i18n', 'static/palette', 'static/airports', 'static/runways', 'static/seals', 'static/models', 'static/devfigs', 'static/testfigs', 'static/vsraw', 'days/index'].map((k) => AWR.load(k)));
      const idx = AWR.data['days/index'];
      if (!state.day || !idx.days.includes(state.day)) state.day = idx.latest;
      buildChrome();
      if (state.day) await loadDay();
      renderScreen(true);
      AWR.tryLoad('static/coast');
      if (!AWR.errors.length) document.body.setAttribute('data-errors', '0');
      document.body.setAttribute('data-ready', '1');
    } catch (e) {
      showError(e);
      document.body.setAttribute('data-ready', 'error');
    }
  };

  window.addEventListener('DOMContentLoaded', () => { AWR.boot(); });
})(typeof window !== 'undefined' ? window : globalThis);
