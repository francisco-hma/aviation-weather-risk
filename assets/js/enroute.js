/* Phase 7 panel, task T11: the en-route map (icing, turbulence and contrails by flight level) and the pieces route.js shares.
 *
 * Classic script, no modules (``file://``).  Loaded after core.js, airport.js and wind.js; it registers the ``enroute`` screen.
 *   1. Pure half (no DOM; ``node --test tests/js/route.test.js``): the field of an hour, smoothing, the isolines at 10 % and 40 %, cells,
 *      the colour scale, the extra keys of the URL.
 *   2. Browser half: the map with soft zones (a translucent image, thin contours, a GSAP cross-fade when the hour changes), the particle
 *      wind of wind.js on top, the legend and the folded notes.
 *
 * The upper-air file (``days/D/upper``): ``domain`` (0.5 deg grid; grid row 0 is the NORTHERN row, ``upper_display.layer_grid``),
 * ``layers`` (risk, level, lead_h, verified, ``grid`` in pct), ``winds`` (u and v in kt at FL240-FL450).  Icing and turbulence are fractions
 * of ensemble members above a threshold, contrails are modelled exposure: the notes (plan 4.3) say so.  Colours and spacing are the tokens
 * of app.css; the rules of this screen are in screens.css.
 */
(function (root) {
  'use strict';
  const AWR = (root.AWR = root.AWR || {});
  AWR.data = AWR.data || {};
  AWR.screens = AWR.screens || {};
  const UP = (AWR.up = AWR.up || {});

  const RISKS = ['icing', 'turbulence', 'contrails'];
  const DEFAULT_LEVEL = { icing: 100, turbulence: 300, contrails: 250 };
  const LEAST_SUPPORTED = { icing: 50, turbulence: 450 }; // docs/icing.md 6.5, docs/turbulence.md 6.7
  const LEAD_TOL = 3; // hours: a field is drawn for a slider hour at most half a 6 h step away from its lead; never extrapolated
  const BLEND_GAP = 6; // two leads at most 6 h apart are blended in time; further apart, the nearest lead within 3 h
  const HPA_TO_FL = { 300: 300, 250: 340, 200: 390 }; // pressure altitude of the contrail levels
  const BANDS = [0.1, 0.4]; // the traffic-light bands of the whole panel (palette.GREEN_BELOW, RED_FROM)
  const FALLBACK_STOPS = ['#243c6e', '#444f6c', '#5e626e', '#767676', '#8f8a78', '#a99f73', '#c5b568', '#e2cd54', '#fee838'];
  const EXTRA_DEFAULTS = { lay: 'icing', fl: null, op: 85, wd: 1, from: 'LEMD', to: 'GCLP', cr: 350 };
  const CRUISE_LEVELS = [290, 330, 350, 370, 390];
  const AIRPORTS = ['LEMD', 'LEMG', 'LEBL', 'LEPA', 'LEAL', 'GCLP', 'GCTS', 'GCXO', 'LEVC', 'LEZL', 'LEBB', 'LEIB'];

  // The mandatory labels of plan 4.3 per screen and risk: the same table as awr.panel.labels.REQUIRED (a test compares them).  The footer is
  // the page's; the attribution is written under the map; the rest goes in the one folded "Notes" block of each screen.
  const RISK_LABELS = {
    icing: ['experimental_spain', 'icing_us', 'us_only', 'icing_fraction', 'icing_fl050', 'outside_lead'],
    turbulence: ['experimental_spain', 'turb_us', 'us_only', 'turb_fraction', 'turb_fl450', 'outside_lead'],
    contrails: ['modelled_exposure', 'issr_station', 'outside_lead'],
  };
  const LABELS = {
    enroute: Object.assign({ '*': ['map_attribution'] }, RISK_LABELS),
    route: Object.assign({ '*': ['map_attribution', 'great_circle'] }, RISK_LABELS),
  };
  function labelIds(screen, risk) {
    const t = LABELS[screen];
    return [...new Set([...(t['*'] || []), ...(risk ? t[risk] || [] : [])])];
  }

  // Texts this task needs and the dictionaries do not define yet (T9 can move them there); the dictionaries win where both define a key.
  const OWN_TEXT = {
    en: {
      'up.notes': 'Notes',
      'up.verification': 'Verification of the models',
      'up.wind': 'Wind',
      'up.no_wind': 'No upper wind below FL240',
      'up.no_field': 'No field for this hour',
      'up.no_upper': 'The upper-air file of this day is not written yet.',
      'up.refresh': 'refresh {hh} UTC: display only; verification refers to the 00 UTC run',
      'up.lines': 'Lines at 10 % and 40 %',
      'up.table': 'Table of values',
      'enroute.probe': '{risk}, {level}, +{lead} h: {value} %',
      'enroute.probe_none': '{risk}, {level}, +{lead} h: no data',
      'enroute.probe_hint': 'Point at the map to read a cell.',
      'enroute.wind_at': 'wind {dir}° {kt} kt',
      'route.swap': 'Swap origin and destination',
      'route.bearing': 'course {deg}°',
      'route.cursor': '{km} km, {level}: {value} %',
      'route.cursor_none': '{km} km, {level}: no data',
      'route.cursor_wind': 'wind along the track {kt} kt ({kind})',
      'route.tail': 'tail',
      'route.head': 'head',
      'route.profile': 'typical profile, not a flight plan',
      'route.elevation': 'elevation {m} m',
      'route.cruise': 'Cruise',
      'route.table_km': 'km',
      'route.wind_key': 'Arrows: wind along the track, tail to the right, head to the left (kt)',
      'ph.strip': 'What the aircraft meets',
      'ph.takeoff': 'Takeoff',
      'ph.climb': 'Climb',
      'ph.cruise': 'Cruise',
      'ph.arrival': 'Arrival',
      'ph.xwind': 'Crosswind',
      'ph.fog': 'Fog',
      'ph.none': 'no data',
    },
    es: {
      'up.notes': 'Notas',
      'up.verification': 'Verificación de los modelos',
      'up.wind': 'Viento',
      'up.no_wind': 'Sin viento en altura por debajo de FL240',
      'up.no_field': 'Sin campo para esta hora',
      'up.no_upper': 'El fichero de altura de este día aún no está escrito.',
      'up.refresh': 'actualización de las {hh} UTC: solo para mostrar; la verificación se refiere a la pasada de las 00 UTC',
      'up.lines': 'Líneas al 10 % y al 40 %',
      'up.table': 'Tabla de valores',
      'enroute.probe': '{risk}, {level}, +{lead} h: {value} %',
      'enroute.probe_none': '{risk}, {level}, +{lead} h: sin dato',
      'enroute.probe_hint': 'Apunta al mapa para leer una celda.',
      'enroute.wind_at': 'viento {dir}° {kt} kt',
      'route.swap': 'Intercambiar origen y destino',
      'route.bearing': 'rumbo {deg}°',
      'route.cursor': '{km} km, {level}: {value} %',
      'route.cursor_none': '{km} km, {level}: sin dato',
      'route.cursor_wind': 'viento a lo largo de la ruta {kt} kt ({kind})',
      'route.tail': 'cola',
      'route.head': 'cara',
      'route.profile': 'perfil típico, no un plan de vuelo',
      'route.elevation': 'elevación {m} m',
      'route.cruise': 'Crucero',
      'route.table_km': 'km',
      'route.wind_key': 'Flechas: viento a lo largo de la ruta, de cola a la derecha, de cara a la izquierda (kt)',
      'ph.strip': 'Lo que encuentra el avión',
      'ph.takeoff': 'Despegue',
      'ph.climb': 'Subida',
      'ph.cruise': 'Crucero',
      'ph.arrival': 'Llegada',
      'ph.xwind': 'Viento cruzado',
      'ph.fog': 'Niebla',
      'ph.none': 'sin dato',
    },
  };
  const fillText = (text, params) => String(text).replace(/\{(\w+)\}/g, (m, k) => (params && Object.prototype.hasOwnProperty.call(params, k) ? params[k] : m));
  /** The text of a key in the current language: the dictionaries first, then the table above. */
  function tx(key, params) {
    if (AWR.has && AWR.has(key)) return AWR.t(key, params);
    const lang = (AWR.state && AWR.state.lang) || 'en';
    const own = (OWN_TEXT[lang] && OWN_TEXT[lang][key]) ?? OWN_TEXT.en[key];
    return own === undefined ? (AWR.t ? AWR.t(key, params) : key) : fillText(own, params);
  }

  // =================================================================== pure: the extra keys of the URL
  /** ``lay=icing&fl=100&op=80&wd=0&from=LEMD&to=GCLP&cr=350``: only the keys present and valid (core.js ignores them; ``writeHash`` keeps them). */
  function parseExtra(hash) {
    const out = {};
    for (const part of String(hash || '').replace(/^#/, '').split('&')) {
      const eq = part.indexOf('=');
      if (eq < 0) continue;
      const k = part.slice(0, eq);
      let v;
      try { v = decodeURIComponent(part.slice(eq + 1)); } catch (e) { continue; }
      if (k === 'lay' && RISKS.includes(v)) out.lay = v;
      else if (k === 'fl' && /^\d{2,3}$/.test(v)) out.fl = Number(v);
      else if (k === 'op' && /^\d{1,3}$/.test(v)) out.op = Math.min(100, Math.max(10, Number(v)));
      else if (k === 'wd' && (v === '0' || v === '1')) out.wd = Number(v);
      else if ((k === 'from' || k === 'to') && AIRPORTS.includes(v)) out[k] = v;
      else if (k === 'cr' && /^\d{3}$/.test(v) && CRUISE_LEVELS.includes(Number(v))) out.cr = Number(v);
    }
    return out;
  }

  /** The inverse: what differs from the defaults, in a fixed order. */
  function formatExtra(ex) {
    const out = [];
    for (const k of Object.keys(EXTRA_DEFAULTS)) {
      const v = ex[k];
      if (v === undefined || v === null || v === EXTRA_DEFAULTS[k]) continue;
      out.push(k + '=' + encodeURIComponent(String(v)));
    }
    return out.join('&');
  }

  // =================================================================== pure: layers of the upper-air file
  const pressureLevel = (risk) => risk === 'contrails';
  /** The flight level of a level of the file (a contrail pressure level is turned into its pressure altitude). */
  const flOf = (risk, level) => (pressureLevel(risk) ? HPA_TO_FL[level] || 300 : level);

  /** The label of a file that holds layers of a refresh run (the latest one), or ``null``. */
  function refreshNote(upper) {
    const hour = Math.max(0, ...[...((upper && upper.layers) || []), ...((upper && upper.winds) || [])].map((x) => x.refresh || 0));
    return hour ? tx('up.refresh', { hh: String(hour).padStart(2, '0') }) : null;
  }

  /** The levels a risk has in the file, from the lowest altitude up (flight levels ascending; hPa descending). */
  function levelsOf(upper, risk) {
    const set = new Set();
    for (const ly of (upper && upper.layers) || []) if (ly.risk === risk) set.add(ly.level);
    return [...set].sort((a, b) => (pressureLevel(risk) ? b - a : a - b));
  }

  /** ``FL100`` or ``300 hPa``. */
  function levelText(risk, level) { return pressureLevel(risk) ? `${level} hPa` : 'FL' + String(level).padStart(3, '0'); }

  /** The level shown: the one asked for if the file has it, else the default of the risk, else the middle one. */
  function pickLevel(upper, risk, want) {
    const lv = levelsOf(upper, risk);
    if (!lv.length) return null;
    if (want !== null && want !== undefined && lv.includes(want)) return want;
    if (lv.includes(DEFAULT_LEVEL[risk])) return DEFAULT_LEVEL[risk];
    return lv[Math.floor(lv.length / 2)];
  }

  /** The layer (risk, level) whose lead is the nearest to the slider hour ``h``, within 3 h (ties: the earlier lead); ``null`` otherwise. */
  function layerFor(upper, risk, level, h) {
    let best = null;
    for (const ly of (upper && upper.layers) || []) {
      if (ly.risk !== risk || ly.level !== level) continue;
      const d = Math.abs(ly.lead_h - h);
      if (d > LEAD_TOL) continue;
      if (!best || d < best.d || (d === best.d && ly.lead_h < best.ly.lead_h)) best = { ly, d };
    }
    return best ? best.ly : null;
  }

  /** Hatched: a lead outside the verified range (``layer.verified`` from the file) or the least supported level of the risk. */
  function isHatched(risk, layer) {
    if (!layer) return false;
    return !layer.verified || LEAST_SUPPORTED[risk] === layer.level;
  }

  const gridCache = new WeakMap();
  /** The layer's grid as fractions (NaN = no data), decoded once. */
  function gridOf(upper, layer) {
    let g = gridCache.get(layer);
    if (!g) {
      g = AWR.decodePct(layer.grid, upper.domain.nlat, upper.domain.nlon);
      gridCache.set(layer, g);
    }
    return g;
  }

  /**
   * The field of a risk and level at slider hour ``h``: ``{grid, domain, lead (nearest), leads: [lo, hi], layer (nearest), hatched, key}`` or
   * ``null``.  Between two leads at most 6 h apart the grids are blended linearly in time (the zones move hour by hour); otherwise the
   * nearest lead within 3 h is used as it is.  Never extrapolated.  ``hatched`` when either lead is outside the verified range or the level
   * is the least supported one.
   */
  function fieldAt(upper, risk, level, h) {
    const ls = ((upper && upper.layers) || []).filter((ly) => ly.risk === risk && ly.level === level).sort((a, b) => a.lead_h - b.lead_h);
    if (!ls.length) return null;
    let lo = null, hi = null;
    for (const ly of ls) { if (ly.lead_h <= h) lo = ly; if (ly.lead_h >= h && !hi) hi = ly; }
    if (lo && hi && lo !== hi && hi.lead_h - lo.lead_h <= BLEND_GAP) {
      const f = (h - lo.lead_h) / (hi.lead_h - lo.lead_h);
      const a = gridOf(upper, lo), b = gridOf(upper, hi);
      const grid = new Float32Array(a.length);
      for (let i = 0; i < grid.length; i++) grid[i] = a[i] + (b[i] - a[i]) * f; // NaN stays NaN
      const near = f <= 0.5 ? lo : hi;
      const hatched = isHatched(risk, lo) || isHatched(risk, hi);
      return { grid, domain: upper.domain, lead: near.lead_h, leads: [lo.lead_h, hi.lead_h], layer: near, hatched, unverified: !lo.verified || !hi.verified, key: `${risk}|${level}|${lo.lead_h}|${hi.lead_h}|${f.toFixed(3)}` };
    }
    const layer = layerFor(upper, risk, level, h);
    if (!layer) return null;
    return { grid: gridOf(upper, layer), domain: upper.domain, lead: layer.lead_h, leads: [layer.lead_h, layer.lead_h], layer, hatched: isHatched(risk, layer), unverified: !layer.verified, key: `${risk}|${level}|${layer.lead_h}|${layer.lead_h}|0` };
  }

  // =================================================================== pure: cells, colours, smooth zones, contours
  /** ``{i, j}`` of the grid cell nearest to (lat, lon) (row 0 is the northern row); ``null`` more than half a cell outside the domain. */
  function cellIndex(domain, lat, lon) {
    const i = Math.round((domain.lat_max - lat) / domain.step) || 0;
    const j = Math.round((lon - domain.lon_min) / domain.step) || 0;
    if (!(i >= 0 && i < domain.nlat && j >= 0 && j < domain.nlon)) return null;
    return { i, j };
  }

  const hexRgb = (hex) => [1, 3, 5].map((k) => Number.parseInt(hex.slice(k, k + 2), 16));

  /** The one sequential scale (cividis stops of awr.panel.palette): a fraction in [0, 1] to ``[r, g, b]``. */
  function colorAt(p, stops) {
    const rgb = (stops || FALLBACK_STOPS).map(hexRgb);
    const x = Math.min(1, Math.max(0, p)) * (rgb.length - 1);
    const k = Math.min(rgb.length - 2, Math.floor(x));
    const f = x - k;
    return rgb[k].map((c, n) => Math.round(c + (rgb[k + 1][n] - c) * f));
  }

  const GREY_BLUE = [150, 168, 196];

  /** Opacity of a zone at fraction ``p``: nothing below 2 %, a soft veil at 10 %, nearly solid from 60 % (0-1). */
  function zoneAlpha(p, profile) {
    if (profile === 'danger') { // the summary map: nothing below 10 %, almost invisible up to 40 %, a clear fill and a marked contour from 40 %
      if (!(p >= 0.1)) return 0;
      return p < 0.4 ? 0.025 + 0.035 * ((p - 0.1) / 0.3) : Math.min(0.62, 0.34 + 0.28 * Math.min(1, (p - 0.4) / 0.4));
    }
    if (!(p >= 0.02)) return 0;
    return Math.min(0.94, 0.24 + 0.85 * Math.min(1, (p - 0.02) / 0.5));
  }

  const merc = (lat) => Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360));
  const unmerc = (y) => ((2 * Math.atan(Math.exp(y)) - Math.PI / 2) * 180) / Math.PI;

  /** The corners of the image (cell edges, not centres), clockwise from the top left, as MapLibre's image source wants them. */
  function imageCoordinates(domain) {
    const h = domain.step / 2;
    const w = domain.lon_min - h, e = domain.lon_max + h, n = domain.lat_max + h, s = domain.lat_min - h;
    return [[w, n], [e, n], [e, s], [w, s]];
  }

  /** Bilinear value of a grid at fractional cell coordinates (clamped to the grid); NaN corners are left out; NaN when all four are. */
  function bilinear(g, nlat, nlon, gi, gj) {
    const i0 = Math.min(nlat - 2, Math.max(0, Math.floor(gi))), j0 = Math.min(nlon - 2, Math.max(0, Math.floor(gj)));
    const fi = Math.min(1, Math.max(0, gi - i0)), fj = Math.min(1, Math.max(0, gj - j0));
    const k = i0 * nlon + j0;
    const v = [g[k], g[k + 1], g[k + nlon], g[k + nlon + 1]];
    const w = [(1 - fi) * (1 - fj), (1 - fi) * fj, fi * (1 - fj), fi * fj];
    let s = 0, ws = 0;
    for (let n = 0; n < 4; n++) if (v[n] === v[n]) { s += v[n] * w[n]; ws += w[n]; }
    return ws > 1e-9 ? s / ws : NaN;
  }

  /**
   * RGBA pixels of a field as soft zones: a bilinear surface (no blocks), colour from the scale and opacity growing with the value
   * (zero where there is almost no risk), faded to nothing over the last cell and a half of the domain so that it does not read as a
   * rectangle.  Rows are Web-Mercator so that the image lies exactly on the map; ``kx`` pixels per cell across.  ``hatched`` lays
   * diagonal stripes over it (full opacity in the stripes, a quarter between them): the lead is outside the verified range.
   */
  function renderSoft(values, domain, stops, hatched, kx, profile) {
    const k = kx || 8;
    const { nlat, nlon, step } = domain;
    const W = nlon * k;
    const latTop = domain.lat_max + step / 2, latBot = domain.lat_min - step / 2;
    const yTop = merc(latTop), yBot = merc(latBot);
    const pxPerRad = W / ((nlon * step * Math.PI) / 180);
    const H = Math.max(1, Math.round((yTop - yBot) * pxPerRad));
    const scale = H / (yTop - yBot);
    const data = new Uint8ClampedArray(W * H * 4);
    const colx = new Float32Array(W);
    for (let x = 0; x < W; x++) colx[x] = (x + 0.5) / k - 0.5; // cell-centre coordinates
    for (let r = 0; r < H; r++) {
      const lat = unmerc(yTop - (r + 0.5) / scale);
      const gi = (domain.lat_max - lat) / step;
      const ei = Math.min(gi + 0.5, nlat - 0.5 - gi);
      for (let x = 0; x < W; x++) {
        const gj = colx[x];
        const e = Math.min(ei, gj + 0.5, nlon - 0.5 - gj);
        if (e <= 0) continue;
        const v = bilinear(values, nlat, nlon, gi, gj);
        if (!(v >= 0)) continue;
        const te = Math.min(1, e / 4); // 4 cells = 2 deg: the border fades out smoothly
        let a = zoneAlpha(v, profile) * te * te * (3 - 2 * te);
        if (a <= 0) continue;
        if (hatched) a = (x + r) % 12 < 4 ? Math.min(1, a + 0.25) : a * 0.25;
        const c = profile === 'danger' && v < 0.4 ? GREY_BLUE : colorAt(v, stops); // below 40 %: a neutral bluish grey, not a warning colour
        const o = (r * W + x) * 4;
        data[o] = c[0]; data[o + 1] = c[1]; data[o + 2] = c[2]; data[o + 3] = Math.round(a * 255);
      }
    }
    return { width: W, height: H, data };
  }

  /** Line segments of the level ``level`` in a ``nx`` by ``ny`` field (marching squares, linear interpolation): ``[[x0, y0, x1, y1], ...]`` in grid units. */
  function isoSegments(v, nx, ny, level) {
    const segs = [];
    const fr = (p, q) => (q === p ? 0.5 : (level - p) / (q - p));
    for (let y = 0; y < ny - 1; y++) {
      for (let x = 0; x < nx - 1; x++) {
        const a = v[y * nx + x], b = v[y * nx + x + 1], c = v[(y + 1) * nx + x + 1], d = v[(y + 1) * nx + x];
        if (a !== a || b !== b || c !== c || d !== d) continue;
        const idx = (a >= level ? 8 : 0) | (b >= level ? 4 : 0) | (c >= level ? 2 : 0) | (d >= level ? 1 : 0);
        if (idx === 0 || idx === 15) continue;
        const T = [x + fr(a, b), y], Rr = [x + 1, y + fr(b, c)], B = [x + fr(d, c), y + 1], L = [x, y + fr(a, d)];
        const push = (p, q) => segs.push([p[0], p[1], q[0], q[1]]);
        const centre = (a + b + c + d) / 4 >= level;
        switch (idx) {
          case 1: case 14: push(L, B); break;
          case 2: case 13: push(B, Rr); break;
          case 3: case 12: push(L, Rr); break;
          case 4: case 11: push(T, Rr); break;
          case 5: if (centre) { push(T, L); push(B, Rr); } else { push(T, Rr); push(L, B); } break;
          case 6: case 9: push(T, B); break;
          case 7: case 8: push(L, T); break;
          case 10: if (centre) { push(L, B); push(T, Rr); } else { push(L, T); push(B, Rr); } break;
          default: break;
        }
      }
    }
    return segs;
  }

  /**
   * The contours of a field at ``levels`` (default the bands of the panel, 10 % and 40 %) as GeoJSON lines in lon/lat: the field is first
   * made 4 times finer with the same bilinear surface as the zones, so that the lines are smooth and meet the zones' edges.
   */
  function isoGeo(values, domain, levels, kc, inset_) {
    const k = kc || 4;
    const { nlat, nlon, step } = domain;
    const ny = (nlat - 1) * k + 1, nx = (nlon - 1) * k + 1;
    const fine = new Float32Array(nx * ny);
    for (let y = 0; y < ny; y++) for (let x = 0; x < nx; x++) fine[y * nx + x] = bilinear(values, nlat, nlon, y / k, x / k);
    const r3 = (n) => Math.round(n * 1000) / 1000;
    // A contour is never drawn on the border of the domain: where the data stop, a line along the border would only mark where they stop.
    // Segments with an end within ``inset`` degrees of the border are left out (the zones fade out over the same distance).
    const inset = inset_ === undefined ? 1.5 : inset_;
    const lon0 = domain.lon_min + inset, lon1 = domain.lon_min + (nlon - 1) * step - inset;
    const lat1 = domain.lat_max - inset, lat0 = domain.lat_max - (nlat - 1) * step + inset;
    const inside = (p) => p[0] >= lon0 && p[0] <= lon1 && p[1] >= lat0 && p[1] <= lat1;
    const features = [];
    for (const lv of levels || BANDS) {
      const coords = isoSegments(fine, nx, ny, lv).map((s) => [[r3(domain.lon_min + (s[0] * step) / k), r3(domain.lat_max - (s[1] * step) / k)], [r3(domain.lon_min + (s[2] * step) / k), r3(domain.lat_max - (s[3] * step) / k)]]).filter((seg) => inside(seg[0]) && inside(seg[1]));
      if (coords.length) features.push({ type: 'Feature', properties: { lv }, geometry: { type: 'MultiLineString', coordinates: coords } });
    }
    return { type: 'FeatureCollection', features };
  }

  /** Meteorological direction (degrees the wind comes FROM, clockwise from north) from the u (east) and v (north) components. */
  function windDirFrom(u, v) { return (((Math.atan2(-u, -v) * 180) / Math.PI) % 360 + 360) % 360; }

  /** Barb points every ``stride`` cells (stride 2 = 1 deg on the 0.5 deg grid): ``[{lat, lon, kt, dir}]``; cells without wind are skipped. */
  function barbPoints(domain, u, v, stride) {
    const s = stride || 2, out = [];
    for (let i = 0; i < domain.nlat; i += s) {
      for (let j = 0; j < domain.nlon; j += s) {
        const a = u[i * domain.nlon + j], b = v[i * domain.nlon + j];
        if (!Number.isFinite(a) || !Number.isFinite(b)) continue;
        out.push({ lat: domain.lat_max - i * domain.step, lon: domain.lon_min + j * domain.step, kt: Math.hypot(a, b), dir: windDirFrom(a, b) });
      }
    }
    return out;
  }

  /** The wind field of the level shown, or ``null`` when the file has no wind at that flight level (below FL240 nothing is made up). */
  function windFieldFor(upper, risk, level, h) {
    const W = AWR.wind;
    if (!W || level === null || level === undefined) return null;
    return W.fieldAt(upper, flOf(risk, level), h);
  }

  /** The lead the value of the probe belongs to: the slider hour when the field is blended in time between two leads, else the lead of the layer used (it may be up to ``LEAD_TOL`` h from the slider). */
  function probeLead(vm) {
    const f = vm.field;
    return f && f.leads[0] === f.leads[1] ? f.lead : vm.h;
  }

  Object.assign(UP, {
    probeLead, RISKS, DEFAULT_LEVEL, LEAST_SUPPORTED, LEAD_TOL, BLEND_GAP, HPA_TO_FL, BANDS, FALLBACK_STOPS, EXTRA_DEFAULTS, CRUISE_LEVELS, LABELS, AIRPORTS,
    parseExtra, formatExtra, labelIds, levelsOf, levelText, pickLevel, layerFor, fieldAt, isHatched, gridOf, flOf, cellIndex, hexRgb, colorAt, zoneAlpha,
    imageCoordinates, bilinear, renderSoft, isoSegments, isoGeo, windDirFrom, barbPoints, windFieldFor, merc, unmerc, tx, refreshNote,
  });

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = UP;
    return; // node: the pure half only
  }

  // =================================================================== browser: shared state and helpers
  const h = AWR.h;
  const SVGNS = 'http://www.w3.org/2000/svg';
  const g = () => root.gsap;
  const motion = () => !!g() && !(root.matchMedia && root.matchMedia('(prefers-reduced-motion: reduce)').matches);
  UP.motion = motion;
  UP.ex = Object.assign({}, EXTRA_DEFAULTS);
  UP.active = null; // the name of the screen of this file or route.js that is on screen: it owns the extra keys of the URL

  UP.svg = function (tag, attrs, ...kids) {
    const el = document.createElementNS(SVGNS, tag);
    for (const [k, v] of Object.entries(attrs || {})) if (v !== undefined && v !== null && v !== false) el.setAttribute(k, String(v));
    for (const kid of kids.flat()) if (kid !== undefined && kid !== null && kid !== false) el.appendChild(typeof kid === 'string' ? document.createTextNode(kid) : kid);
    return el;
  };

  /** The extra keys go back to the URL after every change (core.js rewrites the fragment with its own keys only). */
  UP.writeHash = function () {
    try {
      const frag = [AWR.formatHash(AWR.state), formatExtra(UP.ex)].filter(Boolean).join('&');
      history.replaceState(null, '', frag ? '#' + frag : location.pathname + location.search);
    } catch (e) { /* a sandboxed page: the state just does not reach the URL */ }
  };
  if (AWR.on) AWR.on('state', () => { if (UP.active) UP.writeHash(); });

  UP.begin = function (name) {
    UP.active = name;
    Object.assign(UP.ex, parseExtra(location.hash));
    UP.writeHash();
  };
  UP.end = function (name) { if (UP.active === name) UP.active = null; };

  /**
   * The fragment changed by hand (or by the back button) with an en-route screen open: ``lay``, ``fl``, ``op``, ``wd``, ``from``, ``to`` and ``cr`` are
   * read again, a key that was removed going back to its default.  ``true`` when something changed, so that the screen is drawn again.
   */
  UP.applyHash = function (hash) {
    if (!UP.active) return false;
    const next = Object.assign({}, EXTRA_DEFAULTS, parseExtra(hash));
    if (Object.keys(EXTRA_DEFAULTS).every((k) => next[k] === UP.ex[k])) return false;
    Object.assign(UP.ex, next);
    return true;
  };
  if (AWR.onHash) AWR.onHash(UP.applyHash);

  /** A design token of app.css (``--text``) as a colour string, for the places CSS cannot reach (canvas, map paint). */
  UP.cssVar = function (name, fallback) {
    const v = getComputedStyle(document.documentElement).getPropertyValue('--' + name).trim();
    return v || fallback;
  };
  UP.stops = () => { const p = AWR.palette && AWR.palette(); return p && p.layer_stops ? p.layer_stops : FALLBACK_STOPS; };

  /** The one folded "Notes" block of a screen: every mandatory label of plan 4.3 (the attribution is under the map). */
  UP.notes = function (screen) {
    const ids = [...new Set(RISKS.flatMap((r) => labelIds(screen, r)))].filter((id) => id !== 'map_attribution');
    return h('details', { class: 'up-notes' }, h('summary', { text: tx('up.notes') }), h('ul', { class: 'labels' }, ids.map((id) => h('li', { text: AWR.t('label.' + id) }))));
  };

  const ICON_SHIELD = '<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"><path d="M12 3l7 3v5c0 4.5-3 8-7 10-4-2-7-5.5-7-10V6z"/><path d="M9 12l2.2 2.2L15.5 10"/></svg>';

  /** The legend: the scale with its bands marked at 10 % and 40 %, a hatched swatch, and a small icon that goes to the Verification tab. */
  UP.legend = function (opts) {
    const t = AWR.t;
    const stops = UP.stops();
    const grad = `linear-gradient(to right, ${stops.map((_, i) => `var(--layer-${i})`).join(', ')})`;
    const link = h('button', { type: 'button', class: 'up-verif', title: tx('up.verification'), 'aria-label': tx('up.verification'), html: ICON_SHIELD, onclick: () => AWR.setState({ screen: 'verification' }, true) });
    return h('section', { class: 'up-legend', 'aria-label': t('legend.title') },
      h('div', { class: 'up-legend-head' }, h('h2', { text: t('legend.title') }), link),
      h('div', { class: 'up-expslot' }, opts && opts.noBadge ? null : AWR.expBadge(UP.ex.lay)),
      h('div', { class: 'up-bandticks', 'aria-hidden': 'true' }, BANDS.map((v) => h('span', { style: `left:${v * 100}%`, text: AWR.num(v * 100, 0) + ' %' }))),
      h('div', { class: 'up-colorbar', style: `background:${grad}`, role: 'img', 'aria-label': t('enroute.colorbar') },
        h('i', { style: `left:${BANDS[0] * 100}%` }), h('i', { style: `left:${BANDS[1] * 100}%` })),
      h('div', { class: 'up-colorticks', 'aria-hidden': 'true' }, [0, 100].map((v) => h('span', { style: `left:${v}%`, text: AWR.num(v, 0) + ' %' }))),
      h('p', { class: 'up-hatchrow' }, h('span', { class: 'up-hatchsw', 'aria-hidden': 'true' }), t('enroute.hatched')));
  };

  /** The legend is built once; its badge slot follows the layer chosen (icing and turbulence carry it, contrails do not). */
  function syncLegendBadge(risk) {
    if (typeof document === 'undefined') return;
    document.querySelectorAll('.up-legend .up-expslot').forEach((slot) => { const b = AWR.expBadge(risk); slot.replaceChildren(...(b && !slot.closest('.fl-card-map') ? [b] : [])); });
  }

  /** Risk buttons, level buttons, opacity and the wind switch.  ``on(what)`` is told what changed: ``risk``, ``level``, ``opacity``, ``wind``. */
  UP.layerControls = function (upper, opts, on) {
    const ex = UP.ex;
    const t = AWR.t;
    const risk = ex.lay;
    const riskBtn = (r) => h('button', { type: 'button', class: 'seg' + (risk === r ? ' on' : ''), 'aria-pressed': risk === r ? 'true' : 'false', text: t('risk.' + r),
      onclick: () => { if (ex.lay === r) return; ex.lay = r; ex.fl = null; UP.writeHash(); on('risk'); } });
    const levels = levelsOf(upper, risk);
    const level = pickLevel(upper, risk, ex.fl);
    const levelBtn = (lv) => h('button', { type: 'button', class: 'seg' + (lv === level ? ' on' : ''), 'aria-pressed': lv === level ? 'true' : 'false', text: levelText(risk, lv),
      onclick: () => { if (lv === level) return; ex.fl = lv; UP.writeHash(); on('level'); } });
    const kids = [h('div', { class: 'segs', role: 'group', 'aria-label': opts.groupLabel || t('enroute.layer') }, RISKS.map(riskBtn)),
      AWR.expBadge(risk),
      h('div', { class: 'segs', role: 'group', 'aria-label': t('enroute.level') }, levels.map(levelBtn))];
    const windLevels = AWR.wind ? AWR.wind.levels(upper) : [];
    const hasWind = level !== null && windLevels.includes(flOf(risk, level));
    if (!opts.simple) kids.push(AWR.switchEl('up-wind', tx('up.wind'), !!ex.wd, (v) => { ex.wd = v ? 1 : 0; UP.writeHash(); on('wind'); })); // the Flight screen says the wind in words
    if (!hasWind && !opts.simple) kids.push(h('span', { class: 'up-nowind muted', text: tx('up.no_wind') }));
    if (opts.opacity) {
      const op = h('input', { type: 'range', id: 'up-opacity', min: '10', max: '100', step: '5', value: String(ex.op), 'aria-label': t('enroute.opacity') });
      op.addEventListener('input', () => { ex.op = Number(op.value); UP.writeHash(); on('opacity'); });
      kids.push(h('label', { class: 'fld', for: 'up-opacity' }, t('enroute.opacity'), op));
    }
    const note = refreshNote(upper);
    if (note) kids.push(h('span', { class: 'up-refresh up-nowind muted', text: note }));
    syncLegendBadge(risk);
    return kids;
  };

  // =================================================================== browser: the map with the soft zones and the wind
  /**
   * A map with the base map, the soft zones (layers.js ``AWR.zoneLayer``) and the moving wind (``AWR.windLayer``).  ``opts.cfg()`` returns what to
   * draw now (``UP.viewModel`` shape: ``{upper, risk, level, h, opacity, day, windOn}``); call ``ctl.update()`` after it changes.  The map is never
   * rebuilt for a change of hour, level or risk.  ``opts.onStyle(map)`` adds the screen's own layers; ``opts.onProbe(lngLat | null, clicked)``
   * hears the pointer.  Returns ``{map, update, destroy, zones, wind}``; ``map`` is ``null`` when maps are off.
   */
  UP.overlayMap = function (container, opts) {
    const ctl = { map: null, zones: null, wind: null };
    function apply() {
      const map = ctl.map;
      if (!map || !ctl.zones) return;
      const vm = opts.cfg();
      ctl.zones.set({ risk: vm.risk, level: vm.level, h: vm.h, opacity: vm.opacity });
      ctl.wind.set({ fl: vm.windOn && vm.level !== null ? flOf(vm.risk, vm.level) : null, h: vm.h });
    }
    ctl.update = apply;
    const m = AWR.makeMap(container, { center: opts.center, zoom: opts.zoom, minZoom: 3 }, (map) => {
      if (!ctl.zones) { // first style load: create the layers; later style loads (the offline fallback) re-add them by themselves
        const vm = opts.cfg();
        ctl.zones = AWR.zoneLayer(map, { upper: vm.upper, risk: vm.risk, level: vm.level, h: vm.h, opacity: vm.opacity, day: vm.day });
        ctl.wind = AWR.windLayer(map, { upper: vm.upper, fl: null, h: vm.h });
      } else ctl.zones.ensure();
      opts.onStyle && opts.onStyle(map);
      apply();
    });
    ctl.map = m;
    UP.current = ctl; // for diagnostics from the console
    if (!m) return ctl;
    m.getCanvas().style.cursor = 'crosshair';
    m.on('mousemove', (ev) => opts.onProbe && opts.onProbe(ev.lngLat, false));
    m.on('mouseout', () => opts.onProbe && opts.onProbe(null, false));
    m.on('click', (ev) => opts.onProbe && opts.onProbe(ev.lngLat, true));
    ctl.destroy = () => {
      if (ctl.zones) ctl.zones.remove();
      if (ctl.wind) ctl.wind.remove();
      try { m.remove(); } catch (e) { /* gone */ }
      ctl.map = null;
    };
    return ctl;
  };

  // =================================================================== browser: the en-route screen
  let ui = null;

  UP.viewModel = function () {
    const up = AWR.upper();
    const ex = UP.ex;
    const risk = ex.lay;
    const level = pickLevel(up, risk, ex.fl);
    const hour = AWR.state.h;
    return { upper: up, risk, level, h: hour, field: level === null ? null : fieldAt(up, risk, level, hour), opacity: ex.op, day: AWR.state.day,
      windOn: !!ex.wd, windField: level === null ? null : windFieldFor(up, risk, level, hour) };
  };

  function probeText(vm, lngLat) {
    if (!vm.field || !lngLat) return tx('enroute.probe_hint');
    const c = cellIndex(vm.upper.domain, lngLat.lat, lngLat.lng);
    const names = { risk: AWR.t('risk.' + vm.risk), level: levelText(vm.risk, vm.level), lead: probeLead(vm) };
    if (!c) return tx('enroute.probe_none', names);
    const v = vm.field.grid[c.i * vm.upper.domain.nlon + c.j];
    let s = Number.isFinite(v) ? tx('enroute.probe', Object.assign(names, { value: AWR.pct(v, 0) })) : tx('enroute.probe_none', names);
    if (vm.windField && vm.windOn) {
      const o = [0, 0];
      if (AWR.wind.sample(vm.windField, lngLat.lat, lngLat.lng, o)) s += ' · ' + tx('enroute.wind_at', { dir: AWR.num(windDirFrom(o[0], o[1]), 0), kt: AWR.num(Math.hypot(o[0], o[1]), 0) });
    }
    return s;
  }

  UP.probeText = probeText; // for tests and screenshots

  function paintStatus() {
    const vm = UP.viewModel();
    ui.slots.now.textContent = vm.level === null ? AWR.t('risk.' + vm.risk) : `${AWR.t('risk.' + vm.risk)} · ${levelText(vm.risk, vm.level)}`;
    ui.slots.when.textContent = AWR.t('slider.value', { h: vm.h, time: AWR.fmtValid(vm.upper.init_time, vm.h, AWR.state.lang) }) + (vm.field ? '' : ' · ' + tx('up.no_field'));
    ui.slots.probe.textContent = probeText(vm, ui.lastProbe);
  }

  function paintHead() {
    ui.slots.head.replaceChildren(...UP.layerControls(AWR.upper(), { opacity: true, groupLabel: AWR.t('enroute.layer') }, (what) => {
      if (what === 'risk' || what === 'level' || what === 'wind') paintHead();
      paintStatus();
      ui.ctl && ui.ctl.update();
    }));
  }

  function build() {
    const view = ui.view;
    const slots = { head: h('div', { class: 'up-head' }), now: h('p', { class: 'up-now' }), when: h('p', { class: 'up-when' }), probe: h('p', { class: 'up-probe', 'aria-live': 'off' }) };
    ui.slots = slots;
    const mapEl = h('div', { class: 'map', id: 'up-map', role: 'region', 'aria-label': AWR.t('a11y.map') });
    const side = h('aside', { class: 'up-side' }, h('div', {}, slots.now, slots.when), slots.probe, UP.legend(), UP.notes('enroute'));
    view.replaceChildren(h('div', { class: 'up' }, slots.head, h('div', { class: 'up-cols' }, h('div', { class: 'up-mapbox' }, mapEl, AWR.attribution()), side)));
    paintHead();
    ui.ctl = UP.overlayMap(mapEl, {
      center: [-6.5, 36.5], zoom: 4.3, cfg: UP.viewModel,
      onProbe: (ll, clicked) => {
        if (clicked) ui.pinned = ll;
        else if (ui.pinned && ll) return; // a click pins the readout until the next click
        ui.lastProbe = ll || ui.pinned || null;
        ui.slots.probe.textContent = probeText(UP.viewModel(), ui.lastProbe);
      },
    });
    paintStatus();
    if (AWR.motion && AWR.motion.enter) AWR.motion.enter([slots.now.parentNode, slots.probe], { y: 6 });
  }

  function message(view, text) {
    view.replaceChildren(h('div', { class: 'up' }, h('p', { class: 'up-status', role: 'status', text }), UP.notes('enroute')));
  }

  AWR.registerScreen('enroute', {
    render(view) {
      UP.begin('enroute');
      ui = { view, gen: (ui ? ui.gen : 0) + 1, ctl: null, slots: null, lastProbe: null, pinned: null };
      const gen = ui.gen;
      const meta = AWR.meta();
      if (meta && meta.files && meta.files.upper === null) { message(view, tx('up.no_upper')); return; }
      if (AWR.upper()) { build(); return; }
      view.replaceChildren(h('p', { class: 'loading', text: AWR.t('app.loading') }));
      AWR.load('days/' + AWR.state.day + '/upper').then(() => { if (ui && ui.gen === gen) build(); }, () => { if (ui && ui.gen === gen) message(view, tx('up.no_upper')); });
    },
    update(view, changed) {
      if (!ui || !ui.slots) return;
      if (changed.includes('h')) { paintStatus(); ui.ctl && ui.ctl.update(); }
    },
    destroy() {
      if (ui && ui.ctl && ui.ctl.destroy) ui.ctl.destroy();
      UP.end('enroute');
      ui = null;
    },
  });
})(typeof window !== 'undefined' ? window : globalThis);
