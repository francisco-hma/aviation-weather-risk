/* Phase 7 panel, task T11: the route between two airports.
 *
 * The great circle is computed here, in the browser, from the same grids as the en-route map (nothing is precomputed): points every 25 km
 * and the nearest 0.5 deg cell of each.  The screen has four parts:
 *   - a strip "what the aircraft meets": takeoff (crosswind of the origin), climb (icing), cruise (turbulence and contrails) and arrival
 *     (fog and crosswind of the destination); a click sends the map and the section to that phase;
 *   - the map: soft zones and moving wind (enroute.js, wind.js) and the route;
 *   - one vertical section of the risk chosen above, distance by altitude, interpolated between levels, with the profile of a typical
 *     aircraft (climb and descent 3:1, about 300 ft per NM, cruise level chosen) and the wind along the track where there is wind.
 * A great circle is not an ATS route and the profile is not a flight plan (labels ``great_circle`` and ``route.profile``); the section is
 * one valid hour only.  The surface percentages are the cells the summary already serves (same arm as the model switch): nothing new.
 *
 * The same great-circle functions exist in Python in tests/test_panel_route.py and a test compares them on five pairs.
 * Pure half first (no DOM; ``node --test tests/js/route.test.js``), then the screen.  Needs enroute.js and wind.js (``AWR.up``, ``AWR.wind``).
 */
(function (root) {
  'use strict';
  const AWR = (root.AWR = root.AWR || {});
  AWR.data = AWR.data || {};
  AWR.screens = AWR.screens || {};
  const UP = (AWR.up = AWR.up || {});
  const R = (AWR.route = AWR.route || {});

  const EARTH_KM = 6371.0088; // mean radius, as core.js (6371008.8 m)
  const STEP_KM = 25; // plan 3.4
  const CLIMB_FL_PER_KM = 3 / 1.852; // 300 ft per nautical mile = 3 flight levels per NM
  const FL_MAX = 450;
  const rad = Math.PI / 180;

  // =================================================================== pure: the great circle
  /** Distance in km on a sphere of the mean Earth radius. */
  function haversineKm(lat1, lon1, lat2, lon2) {
    const dlat = (lat2 - lat1) * rad, dlon = (lon2 - lon1) * rad;
    const a = Math.sin(dlat / 2) ** 2 + Math.cos(lat1 * rad) * Math.cos(lat2 * rad) * Math.sin(dlon / 2) ** 2;
    return 2 * EARTH_KM * Math.asin(Math.min(1, Math.sqrt(a)));
  }

  /** The point at the fraction ``f`` (0-1) of the great circle from (lat1, lon1) to (lat2, lon2), by spherical interpolation: ``{lat, lon}``. */
  function gcPoint(lat1, lon1, lat2, lon2, f) {
    const delta = haversineKm(lat1, lon1, lat2, lon2) / EARTH_KM;
    if (delta < 1e-12) return { lat: lat1, lon: lon1 };
    const a = Math.sin((1 - f) * delta) / Math.sin(delta), b = Math.sin(f * delta) / Math.sin(delta);
    const x = a * Math.cos(lat1 * rad) * Math.cos(lon1 * rad) + b * Math.cos(lat2 * rad) * Math.cos(lon2 * rad);
    const y = a * Math.cos(lat1 * rad) * Math.sin(lon1 * rad) + b * Math.cos(lat2 * rad) * Math.sin(lon2 * rad);
    const z = a * Math.sin(lat1 * rad) + b * Math.sin(lat2 * rad);
    return { lat: Math.atan2(z, Math.hypot(x, y)) / rad, lon: Math.atan2(y, x) / rad };
  }

  /** Initial course in degrees from true north, 0-360. */
  function bearingDeg(lat1, lon1, lat2, lon2) {
    const dl = (lon2 - lon1) * rad;
    const y = Math.sin(dl) * Math.cos(lat2 * rad);
    const x = Math.cos(lat1 * rad) * Math.sin(lat2 * rad) - Math.sin(lat1 * rad) * Math.cos(lat2 * rad) * Math.cos(dl);
    return (((Math.atan2(y, x) / rad) % 360) + 360) % 360;
  }

  /** The route as points about ``stepKm`` apart, both ends included: ``{km (total), step (actual), points: [{km, lat, lon}]}``. */
  function routeSamples(a, b, stepKm) {
    const total = haversineKm(a.lat, a.lon, b.lat, b.lon);
    const n = Math.max(1, Math.ceil(total / (stepKm || STEP_KM)));
    const points = [];
    for (let i = 0; i <= n; i++) {
      const p = gcPoint(a.lat, a.lon, b.lat, b.lon, i / n);
      points.push({ km: (total * i) / n, lat: p.lat, lon: p.lon });
    }
    return { km: total, step: total / n, points };
  }

  /** The cell of every point of the route: ``[{i, j} | null]`` (the nearest grid cell; ``null`` outside the domain). */
  function cellsAlong(domain, points) { return points.map((p) => UP.cellIndex(domain, p.lat, p.lon)); }

  // =================================================================== pure: the profile of a typical aircraft
  /**
   * Where the typical profile climbs and descends: ``{kC, kD, peak}`` in km and flight levels: top of climb at ``kC``, top of descent at ``kD``,
   * highest level ``peak``.  Climb and descent at 3:1 (300 ft per NM) from the elevation of the origin ``e0`` and down to that of the destination
   * ``e1`` (flight levels, default 0: sea level); on a route too short to reach ``cruise`` the profile is a triangle that peaks where the climb
   * from ``e0`` meets the descent to ``e1``.
   */
  function profileShape(total, cruise, e0, e1) {
    const a = e0 || 0, b = e1 || 0;
    const climb = Math.max(0, cruise - a) / CLIMB_FL_PER_KM, descent = Math.max(0, cruise - b) / CLIMB_FL_PER_KM;
    if (climb + descent >= total) {
      const x = Math.min(total, Math.max(0, (total + (b - a) / CLIMB_FL_PER_KM) / 2));
      return { kC: x, kD: x, peak: a + CLIMB_FL_PER_KM * x };
    }
    return { kC: climb, kD: total - descent, peak: cruise };
  }

  /** The flight level of the profile at ``km`` of a route of ``total`` km (it starts at the elevation of the origin and ends at that of the destination). */
  function profileAlt(km, total, cruise, e0, e1) {
    const a = e0 || 0, b = e1 || 0;
    return Math.max(Math.min(a, b), Math.min(cruise, a + CLIMB_FL_PER_KM * km, b + CLIMB_FL_PER_KM * (total - km)));
  }

  /** The levels of a section from the lowest altitude up: ``[{level, fl, values, field, hatched, unverified}]`` (``model.rows`` has the highest first). */
  function rowsAsc(model) {
    return model.rows.slice().reverse().map((r) => Object.assign({ fl: UP.flOf(model.risk, r.level) }, r));
  }

  /**
   * The value at flight level ``fl`` from the values of each level at one place: linear in altitude between the two levels around ``fl``;
   * ``NaN`` above the highest or below the lowest level (never extrapolated).  A risk with a single level covers 10 FL around it.
   */
  function verticalValue(rows, vals, fl) {
    const n = rows.length;
    if (!n) return NaN;
    if (n === 1) return Math.abs(fl - rows[0].fl) <= 10 ? vals[0] : NaN;
    if (fl < rows[0].fl || fl > rows[n - 1].fl) return NaN;
    let k = 0;
    while (k < n - 2 && fl > rows[k + 1].fl) k++;
    const a = vals[k], b = vals[k + 1];
    const f = (fl - rows[k].fl) / (rows[k + 1].fl - rows[k].fl);
    if (a !== a && b !== b) return NaN;
    if (a !== a) return f > 0.5 ? b : NaN;
    if (b !== b) return f < 0.5 ? a : NaN;
    return a + (b - a) * f;
  }

  /**
   * The section of one risk at slider hour ``h``: one row per level, the highest first.  ``rows[k].values[n]`` is the value of the nearest cell of
   * point ``n`` (NaN: no data or outside the domain); ``rows[k].field`` is ``null`` when the file has no field within 3 h of ``h`` for that level
   * (nothing is drawn, never extrapolated).  ``outside``: some level is at a lead outside the verified range.
   */
  function sectionModel(upper, risk, h, points) {
    const dom = upper.domain;
    const cells = cellsAlong(dom, points);
    const rows = UP.levelsOf(upper, risk).slice().reverse().map((level) => {
      const field = UP.fieldAt(upper, risk, level, h);
      const values = new Float32Array(points.length).fill(NaN);
      if (field) cells.forEach((c, n) => { if (c) values[n] = field.grid[c.i * dom.nlon + c.j]; });
      return { level, field, layer: field ? field.layer : null, hatched: field ? field.hatched : false, values };
    });
    const first = rows.find((r) => r.field);
    return { risk, lead: first ? first.field.lead : null, rows, outside: rows.some((r) => r.field && r.field.unverified), cells };
  }

  /** Largest value of a risk between two distances along the route at the altitude of ``altFn(km)``; ``null`` when none of the points has data. */
  function maxAlong(model, route, fromKm, toKm, altFn) {
    const rows = rowsAsc(model);
    if (!rows.length || rows.every((r) => !r.field)) return null;
    let best = null;
    route.points.forEach((p, i) => {
      if (p.km < fromKm - 1e-9 || p.km > toKm + 1e-9) return;
      const v = verticalValue(rows, rows.map((r) => r.values[i]), altFn(p.km));
      if (v === v && (best === null || v > best)) best = v;
    });
    return best;
  }

  /** The values of the climb (icing), cruise (turbulence, contrails) phases of the profile: ``{icing, turbulence, contrails}`` (fractions or ``null``). */
  function phaseValues(models, route, cruise) {
    const shape = profileShape(route.km, cruise, route.e0, route.e1);
    const alt = (km) => profileAlt(km, route.km, cruise, route.e0, route.e1);
    const cruiseFrom = shape.kC, cruiseTo = shape.kD;
    const atPeak = cruiseFrom === cruiseTo;
    const cruiseAlt = atPeak ? () => shape.peak : () => cruise;
    const nearMiddle = (lo, hi) => (atPeak ? [route.km / 2 - route.step / 2 - 1e-6, route.km / 2 + route.step / 2 + 1e-6] : [lo, hi]);
    const [c0, c1] = nearMiddle(cruiseFrom, cruiseTo);
    return {
      icing: maxAlong(models.icing, route, 0, shape.kC, alt),
      turbulence: maxAlong(models.turbulence, route, c0, c1, cruiseAlt),
      contrails: maxAlong(models.contrails, route, c0, c1, cruiseAlt),
    };
  }

  /**
   * The wind along the track at the aircraft's altitude: ``[{i, km, alt, kt, u, v}]`` for every ``every``-th point of the route where the profile is
   * between the lowest and the highest flight level with wind (FL240-FL450); ``kt`` is positive for a tail wind.  Below FL240 nothing is made up.
   */
  function windAlong(upper, route, h, cruise, every) {
    const W = AWR.wind;
    const lv = W.levels(upper);
    const fields = lv.map((l) => W.fieldAt(upper, l, h));
    const out = [];
    const o1 = [0, 0], o2 = [0, 0];
    for (let i = 0; i < route.points.length; i += every || 1) {
      const p = route.points[i];
      const alt = profileAlt(p.km, route.km, cruise, route.e0, route.e1);
      if (!lv.length || alt < lv[0] || alt > lv[lv.length - 1]) continue;
      let k = 0;
      while (k < lv.length - 2 && alt > lv[k + 1]) k++;
      const fa = fields[k], fb = fields[k + 1] || fa;
      if (!fa || !fb) continue;
      if (!W.sample(fa, p.lat, p.lon, o1) || !W.sample(fb, p.lat, p.lon, o2)) continue;
      const f = lv.length > 1 && lv[k + 1] !== lv[k] ? Math.min(1, Math.max(0, (alt - lv[k]) / (lv[k + 1] - lv[k]))) : 0;
      const u = o1[0] + (o2[0] - o1[0]) * f, v = o1[1] + (o2[1] - o1[1]) * f;
      const q = route.points[Math.min(route.points.length - 1, i + 1)], pr = route.points[Math.max(0, i - 1)];
      const course = bearingDeg(pr.lat, pr.lon, q.lat, q.lon);
      out.push({ i, km: p.km, alt, kt: W.alongCourse(u, v, course), u, v });
    }
    return out;
  }

  /** A readable axis step (km) giving at most ``max`` ticks. */
  function niceStep(total, max) {
    for (const s of [10, 20, 25, 50, 100, 200, 250, 500, 1000]) if (total / s <= (max || 8)) return s;
    return 1000;
  }

  // =================================================================== pure: the terrain under the section (static/terrain, ETOPO 2022)
  const M_TO_FL = 3.28084 / 100; // metres to flight levels
  const PIN_KM = 10; // within this distance of an airport the terrain is pinned to the aerodrome elevation (the grid is the highest cell of a 0.05 degree box)
  const terrainCache = new WeakMap();

  function bytesOf(b64) {
    if (typeof atob === 'function') { const bin = atob(b64); const out = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i); return out; }
    return new Uint8Array(Buffer.from(b64, 'base64')); // node
  }

  /** ``static/terrain`` as ``{domain, z: Int16Array}`` (metres, row 0 the northern row, int16 little endian), decoded once. */
  function decodeTerrain(file) {
    if (!file || file.available === false || !file.z) return null; // the ETOPO subset was not downloaded: no terrain
    let t = terrainCache.get(file);
    if (!t) {
      const b = bytesOf(file.z), n = b.length >> 1, z = new Int16Array(n);
      for (let i = 0; i < n; i++) z[i] = (b[2 * i] | (b[2 * i + 1] << 8)) << 16 >> 16;
      if (n !== file.domain.nlat * file.domain.nlon) throw new Error(`terrain has ${n} cells, expected ${file.domain.nlat * file.domain.nlon}`);
      t = { domain: file.domain, z };
      terrainCache.set(file, t);
    }
    return t;
  }

  /** Bilinear elevation (m) at (lat, lon); 0 outside the grid.  ``awr.panel.terrain.sample_m`` is the Python reference. */
  function elevationAt(t, lat, lon) {
    const d = t.domain;
    const gi = (d.lat_max - lat) / d.step, gj = (lon - d.lon_min) / d.step;
    if (!(gi >= 0 && gi <= d.nlat - 1 && gj >= 0 && gj <= d.nlon - 1)) return 0;
    const i0 = Math.min(d.nlat - 2, Math.floor(gi)), j0 = Math.min(d.nlon - 2, Math.floor(gj));
    const fi = gi - i0, fj = gj - j0, k = i0 * d.nlon + j0;
    return (1 - fi) * (1 - fj) * t.z[k] + (1 - fi) * fj * t.z[k + 1] + fi * (1 - fj) * t.z[k + d.nlon] + fi * fj * t.z[k + d.nlon + 1];
  }

  /**
   * The terrain along the route every ``stepKm`` (default 4): ``{step, km: Float32Array, m: Float32Array}``.  Within 10 km of each airport the
   * terrain is blended into the elevation of the aerodrome (``e0m``, ``e1m``), so that the profile starts and ends on the ground.
   */
  function terrainProfile(t, a, b, e0m, e1m, stepKm) {
    const total = haversineKm(a.lat, a.lon, b.lat, b.lon);
    const n = Math.max(1, Math.ceil(total / (stepKm || 4)));
    const km = new Float32Array(n + 1), m = new Float32Array(n + 1);
    for (let i = 0; i <= n; i++) {
      const f = i / n, p = gcPoint(a.lat, a.lon, b.lat, b.lon, f);
      km[i] = total * f;
      let v = elevationAt(t, p.lat, p.lon);
      const w0 = Math.min(1, km[i] / PIN_KM), w1 = Math.min(1, (total - km[i]) / PIN_KM);
      v = e0m * (1 - w0) + v * w0;
      v = e1m * (1 - w1) + v * w1;
      m[i] = Math.max(v, 0);
    }
    return { step: total / n, km, m };
  }

  /** Terrain (m) at ``km`` of a ``terrainProfile`` (linear between its points). */
  function terrainAtKm(tp, km) {
    const x = Math.min(tp.km.length - 1, Math.max(0, km / tp.step)), i = Math.min(tp.km.length - 2, Math.floor(x));
    return tp.km.length < 2 ? tp.m[0] : tp.m[i] + (tp.m[i + 1] - tp.m[i]) * (x - i);
  }

  /** The smallest height (m) of the typical profile above the terrain along the route: negative if the profile would cut the terrain. */
  function minClearance(tp, total, cruise, e0, e1) {
    let worst = Infinity;
    for (let i = 0; i < tp.km.length; i++) worst = Math.min(worst, profileAlt(tp.km[i], total, cruise, e0, e1) / M_TO_FL - tp.m[i]);
    return worst;
  }

  /**
   * The typical profile kept above the terrain: the 3:1 climb and descent, raised where the terrain would cut it to ``clearM`` (default 305 m,
   * 1 000 ft) above the ground; the clearance grows from nothing at the airports (the profile starts and ends on the aerodrome) to its full value
   * 10 km away.  Flight levels at every point of the terrain profile ``tp``.
   */
  function profileOverTerrain(tp, total, cruise, e0, e1, clearM) {
    const c = (clearM === undefined ? 305 : clearM) * M_TO_FL;
    const out = new Float32Array(tp.km.length);
    for (let i = 0; i < out.length; i++) {
      const ramp = Math.min(1, Math.min(tp.km[i], total - tp.km[i]) / PIN_KM);
      out[i] = Math.max(profileAlt(tp.km[i], total, cruise, e0, e1), tp.m[i] * M_TO_FL + c * ramp);
    }
    return out;
  }

  Object.assign(R, { EARTH_KM, STEP_KM, CLIMB_FL_PER_KM, FL_MAX, haversineKm, gcPoint, bearingDeg, routeSamples, cellsAlong, profileShape, profileAlt, rowsAsc,
    verticalValue, sectionModel, maxAlong, phaseValues, windAlong, niceStep,
    M_TO_FL, PIN_KM, profileOverTerrain, decodeTerrain, elevationAt, terrainProfile, terrainAtKm, minClearance });

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = R;
    return; // node: the pure half only
  }

  // =================================================================== browser: the screen
  const h = AWR.h;
  const t = (k, p) => AWR.t(k, p);
  const tx = UP.tx;
  // geometry of the section (viewBox units)
  const SW = 960, SH = 330, ML = 52, MR = 16, MT = 14, MB = 30, PW = SW - ML - MR, PH = SH - MT - MB;
  let ui = null;

  const xOf = (km, total) => ML + (km / total) * PW;
  const yOf = (fl) => MT + (1 - fl / FL_MAX) * PH;

  function coordsOf(icao) {
    const m = AWR.airportMeta(icao);
    return Number.isFinite(m.lat) && Number.isFinite(m.lon) ? { lat: m.lat, lon: m.lon } : null;
  }

  function computeRoute() {
    const ex = UP.ex;
    const a = coordsOf(ex.from), b = coordsOf(ex.to);
    if (!a || !b || ex.from === ex.to) return null;
    const m0 = AWR.airportMeta(ex.from).elev_m || 0, m1 = AWR.airportMeta(ex.to).elev_m || 0;
    const r = Object.assign({ a, b, bearing: bearingDeg(a.lat, a.lon, b.lat, b.lon), e0m: m0, e1m: m1, e0: m0 * M_TO_FL, e1: m1 * M_TO_FL }, routeSamples(a, b, STEP_KM));
    const t = decodeTerrain(AWR.data['static/terrain']);
    r.terrain = t ? terrainProfile(t, a, b, m0, m1) : null;
    return r;
  }

  function models() {
    const up = AWR.upper();
    const m = {};
    for (const r of UP.RISKS) m[r] = sectionModel(up, r, AWR.state.h, ui.route.points);
    return m;
  }

  // ------------------------------------------------------------------ the strip: what the aircraft meets
  const PH_ICONS = {
    takeoff: '<path d="M3 19h18"/><path d="M5 15l14-5"/><path d="M15 10l-2-4"/>',
    climb: '<path d="M4 18l16-12"/><path d="M14 6h6v6"/>',
    cruise: '<path d="M3 12h18"/><path d="M15 7l6 5-6 5"/>',
    arrival: '<path d="M4 6l16 12"/><path d="M14 18h6v-6"/>',
  };
  const phIcon = (id) => `<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${PH_ICONS[id]}</svg>`;

  /**
   * The percentage the summary serves for a surface cell, with the arm of the model switch: the day's maximum of the day the aircraft departs
   * (wind: the day of the slider hour; fog: the next night).  ``null`` when the airport has no data in the pass of the day.
   */
  function surfaceP(icao, risk) {
    const cv = AWR.cellView(icao, risk);
    if (!cv) return null;
    const d = AWR.day();
    const day = risk === 'wind' ? Math.min(2, Math.floor(AWR.state.h / 24)) : 0;
    const tl = AWR.tileOf(cv.block, cv.arm, day, d.leads);
    return tl && tl.max_p !== undefined && tl.max_p !== null ? tl.max_p : null;
  }

  function phaseList() {
    const m = ui.models, pv = phaseValues(m, ui.route, UP.ex.cr);
    return [
      { id: 'takeoff', where: UP.ex.from, items: [{ key: 'ph.xwind', p: surfaceP(UP.ex.from, 'wind') }] },
      { id: 'climb', items: [{ key: 'risk.icing', p: pv.icing }] },
      { id: 'cruise', items: [{ key: 'risk.turbulence', p: pv.turbulence }, { key: 'risk.contrails', p: pv.contrails }] },
      { id: 'arrival', where: UP.ex.to, items: [{ key: 'ph.fog', p: surfaceP(UP.ex.to, 'fog') }, { key: 'ph.xwind', p: surfaceP(UP.ex.to, 'wind') }] },
    ];
  }

  function valueChip(item) {
    const p = item.p;
    const cls = AWR.sem(p === null || p === undefined ? null : p);
    return h('span', { class: `ph-val sem-${cls}`, title: tx(item.key) + (p === null || p === undefined || !AWR.pctExact(p) ? '' : ' · ' + AWR.pctExact(p)) },
      h('span', { class: 'ph-shape', html: AWR.shapeSvg(cls, 12) }),
      h('b', { class: 'ph-num', text: p === null || p === undefined ? '–' : AWR.pct(p, 0) }),
      h('span', { class: 'ph-pct', text: p === null || p === undefined ? '' : '%' }),
      h('span', { class: 'ph-name', text: tx(item.key) }));
  }

  function buildStrip() {
    const list = phaseList();
    const box = ui.slots.strip;
    box.replaceChildren(...list.map((ph) => h('button', { type: 'button', class: 'ph' + (ui.phase === ph.id ? ' on' : ''), 'data-phase': ph.id, 'aria-pressed': ui.phase === ph.id ? 'true' : 'false',
      onclick: () => focusPhase(ph.id) },
    h('span', { class: 'ph-icon', html: phIcon(ph.id) }),
    h('span', { class: 'ph-head' }, h('span', { class: 'ph-title', text: tx('ph.' + ph.id) }), ph.where ? h('span', { class: 'ph-where mono', text: ph.where }) : null),
    h('span', { class: 'ph-vals' }, ph.items.map(valueChip)),
    ...ph.items.map((it) => AWR.expBadge(String(it.key).replace('risk.', ''), 'sm')))));
    box.setAttribute('role', 'group');
    box.setAttribute('aria-label', tx('ph.strip'));
  }

  /** The km range of a phase: ``[from, to]`` of the profile. */
  function phaseRange(id) {
    const r = ui.route, s = profileShape(r.km, UP.ex.cr, r.e0, r.e1);
    return { takeoff: [0, Math.min(r.km, r.step * 2)], climb: [0, s.kC], cruise: [s.kC, s.kD], arrival: [r.km - Math.min(r.km, r.step * 2), r.km] }[id].map((v) => Math.max(0, Math.min(r.km, v)));
  }
  const phaseCentre = (id) => { const [a, b] = phaseRange(id); return (a + b) / 2; };
  const indexAt = (km) => Math.max(0, Math.min(ui.route.points.length - 1, Math.round(km / ui.route.step)));

  function focusPhase(id) {
    if (!ui.route) return;
    ui.phase = ui.phase === id ? null : id;
    buildStrip();
    paintPhaseBand();
    if (!ui.phase) return;
    setCursor(indexAt(phaseCentre(id)));
    const map = ui.ctl && ui.ctl.map;
    if (!map) return;
    const [a, b] = phaseRange(id);
    const pts = ui.route.points.filter((p) => p.km >= a - 1e-6 && p.km <= b + 1e-6);
    const dur = UP.motion() ? 700 : 0;
    if (id === 'takeoff' || id === 'arrival' || pts.length < 2) {
      const mid = ui.route.points[indexAt(phaseCentre(id))];
      const c = id === 'arrival' ? ui.route.b : id === 'takeoff' ? ui.route.a : mid;
      map.flyTo({ center: [c.lon, c.lat], zoom: id === 'cruise' || id === 'climb' ? 7 : 8.2, duration: dur, essential: true });
    } else {
      const lons = pts.map((p) => p.lon), lats = pts.map((p) => p.lat);
      map.fitBounds([[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]], { padding: 90, duration: dur, maxZoom: 7 });
    }
  }

  // ------------------------------------------------------------------ the vertical section
  function sectionField(model) {
    const rows = rowsAsc(model);
    const n = ui.route.points.length;
    const nx = Math.min(560, Math.max(90, Math.ceil(ui.route.km / 5))), ny = 150;
    const field = new Float32Array(nx * ny).fill(NaN);
    if (!rows.length) return { field, nx, ny, rows };
    const col = new Float32Array(rows.length);
    for (let cx = 0; cx < nx; cx++) {
      const s = Math.min(n - 1, ((cx + 0.5) / nx) * (n - 1));
      const i0 = Math.min(n - 2, Math.floor(s)), f = s - i0;
      for (let k = 0; k < rows.length; k++) {
        const a = rows[k].values[i0], b = rows[k].values[i0 + 1];
        col[k] = a !== a ? (b !== b ? NaN : b) : b !== b ? a : a + (b - a) * f;
      }
      for (let cy = 0; cy < ny; cy++) field[cy * nx + cx] = verticalValue(rows, col, FL_MAX * (1 - (cy + 0.5) / ny));
    }
    return { field, nx, ny, rows };
  }

  function paintSectionCanvas(canvas, sf) {
    canvas.width = sf.nx; canvas.height = sf.ny;
    const ctx = canvas.getContext('2d');
    const img = ctx.createImageData(sf.nx, sf.ny);
    const stops = UP.stops();
    for (let k = 0; k < sf.field.length; k++) {
      const v = sf.field[k];
      if (!(v >= 0)) continue;
      const a = UP.zoneAlpha(v);
      if (a <= 0) continue;
      const c = UP.colorAt(v, stops);
      img.data[k * 4] = c[0]; img.data[k * 4 + 1] = c[1]; img.data[k * 4 + 2] = c[2]; img.data[k * 4 + 3] = Math.round(a * 255 * (UP.ex.op / 100));
    }
    ctx.putImageData(img, 0, 0);
  }

  function arrowPath(x, y, kt) {
    const L = Math.min(38, 12 + 0.45 * Math.abs(kt)), dir = kt >= 0 ? 1 : -1;
    const x0 = x - (dir * L) / 2, x1 = x + (dir * L) / 2;
    return `M${x0.toFixed(1)} ${y}H${x1.toFixed(1)}M${(x1 - dir * 5).toFixed(1)} ${y - 4}L${x1.toFixed(1)} ${y}L${(x1 - dir * 5).toFixed(1)} ${y + 4}`;
  }

  function buildSection() {
    const route = ui.route, total = route.km;
    const risk = UP.ex.lay;
    const model = ui.models[risk];
    const sf = sectionField(model);
    ui.sf = sf;
    const box = ui.slots.section;
    const cruise = UP.ex.cr;
    const shape = profileShape(total, cruise, route.e0, route.e1);

    const canvas = h('canvas', { class: 'rt-canvas', 'aria-hidden': 'true', style: `left:${(ML / SW) * 100}%;top:${(MT / SH) * 100}%;width:${(PW / SW) * 100}%;height:${(PH / SH) * 100}%` });
    paintSectionCanvas(canvas, sf);

    const svg = UP.svg('svg', { viewBox: `0 0 ${SW} ${SH}`, class: 'rt-svg', role: 'group', tabindex: '0', 'aria-label': `${t('risk.' + risk)}. ${tx('route.profile')}` });
    const defs = UP.svg('defs', {}, UP.svg('pattern', { id: 'rt-hatch', width: 7, height: 7, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)' }, UP.svg('line', { class: 'hatchline', x1: 0, y1: 0, x2: 0, y2: 7 })));
    svg.appendChild(defs);
    // frame and altitude grid
    svg.appendChild(UP.svg('rect', { class: 'frame', x: ML, y: MT, width: PW, height: PH }));
    for (const fl of [0, 100, 200, 300, 400]) {
      svg.appendChild(UP.svg('line', { class: 'gridline', x1: ML, x2: ML + PW, y1: yOf(fl), y2: yOf(fl) }));
      svg.appendChild(UP.svg('text', { x: ML - 6, y: yOf(fl) + 4, 'text-anchor': 'end' }, fl === 0 ? '0' : 'FL' + fl));
    }
    const step = niceStep(total, 8);
    for (let km = 0; km <= total + 1e-6; km += step) {
      svg.appendChild(UP.svg('line', { class: 'tickline', x1: xOf(km, total), x2: xOf(km, total), y1: MT + PH, y2: MT + PH + 4 }));
      svg.appendChild(UP.svg('text', { x: xOf(km, total), y: SH - 8, 'text-anchor': 'middle' }, String(km)));
    }
    svg.appendChild(UP.svg('text', { x: ML - 8, y: SH - 8, 'text-anchor': 'end', class: 'unit' }, 'km'));
    // hatch: a lead outside the verified range (the whole section) and the least supported level (its band)
    const rows = sf.rows;
    if (model.outside) svg.appendChild(UP.svg('rect', { x: ML, y: MT, width: PW, height: PH, fill: 'url(#rt-hatch)', 'pointer-events': 'none' }));
    else if (rows.length > 1) {
      const least = UP.LEAST_SUPPORTED[risk];
      const i = rows.findIndex((r) => r.level === least);
      if (i === 0) svg.appendChild(UP.svg('rect', { x: ML, y: yOf((rows[0].fl + rows[1].fl) / 2), width: PW, height: yOf(rows[0].fl - 1) - yOf((rows[0].fl + rows[1].fl) / 2) + 6, fill: 'url(#rt-hatch)', 'pointer-events': 'none' }));
      else if (i === rows.length - 1) svg.appendChild(UP.svg('rect', { x: ML, y: yOf(rows[i].fl) - 6, width: PW, height: yOf((rows[i - 1].fl + rows[i].fl) / 2) - yOf(rows[i].fl) + 6, fill: 'url(#rt-hatch)', 'pointer-events': 'none' }));
    }
    // contours at the bands of the panel
    for (const lv of UP.BANDS) {
      const segs = UP.isoSegments(sf.field, sf.nx, sf.ny, lv);
      if (!segs.length) continue;
      const sx = PW / sf.nx, sy = PH / sf.ny;
      const d = segs.map((s) => `M${(ML + (s[0] + 0.5) * sx).toFixed(1)} ${(MT + (s[1] + 0.5) * sy).toFixed(1)}L${(ML + (s[2] + 0.5) * sx).toFixed(1)} ${(MT + (s[3] + 0.5) * sy).toFixed(1)}`).join('');
      svg.appendChild(UP.svg('path', { class: 'iso iso-' + Math.round(lv * 100), d }));
    }
    // the terrain: a dark silhouette from sea level up to the elevation, to scale (the highest cell of each 0.05 degree box)
    if (route.terrain) {
      const tp = route.terrain;
      const d = ['M' + xOf(0, total).toFixed(1) + ' ' + yOf(0).toFixed(1)];
      for (let i = 0; i < tp.km.length; i++) d.push('L' + xOf(tp.km[i], total).toFixed(1) + ' ' + yOf(tp.m[i] * M_TO_FL).toFixed(1));
      d.push('L' + xOf(total, total).toFixed(1) + ' ' + yOf(0).toFixed(1) + 'Z');
      svg.appendChild(UP.svg('path', { class: 'terrain', d: d.join('') }));
    }
    // the phase band (set by a click on the strip) and the profile
    ui.phaseBand = UP.svg('rect', { class: 'phase-band', x: ML, y: MT, width: 0, height: PH, 'pointer-events': 'none' });
    svg.appendChild(ui.phaseBand);
    let pts = [[0, route.e0], [shape.kC, shape.peak], [shape.kD, shape.peak], [total, route.e1]].map(([km, fl]) => `${xOf(km, total).toFixed(1)} ${yOf(fl).toFixed(1)}`);
    ui.overTerrain = null;
    if (route.terrain) { // raised where the terrain would cut it
      ui.overTerrain = profileOverTerrain(route.terrain, total, cruise, route.e0, route.e1);
      pts = Array.from(ui.overTerrain, (fl, i) => `${xOf(route.terrain.km[i], total).toFixed(1)} ${yOf(fl).toFixed(1)}`);
    }
    const dProfile = 'M' + pts.join('L');
    svg.appendChild(UP.svg('path', { class: 'profile-casing', d: dProfile }));
    svg.appendChild(UP.svg('path', { class: 'profile', d: dProfile }));
    // wind along the track
    const wa = AWR.wind ? windAlong(AWR.upper(), route, AWR.state.h, cruise, Math.max(1, Math.round(110 / route.step))) : [];
    ui.windAlong = wa;
    wa.forEach((w, n) => {
      svg.appendChild(UP.svg('path', { class: 'wind-arrow', d: arrowPath(xOf(w.km, total), yOf(w.alt) - 13, w.kt) }));
      if (n % 2 === 0) svg.appendChild(UP.svg('text', { class: 'wind-num', x: xOf(w.km, total), y: yOf(w.alt) - 22, 'text-anchor': 'middle' }, (w.kt >= 0 ? '+' : '−') + AWR.num(Math.abs(w.kt), 0)));
    });
    // cursor
    ui.curLine = UP.svg('line', { class: 'cur', y1: MT, y2: MT + PH });
    ui.curDot = UP.svg('circle', { class: 'cur-dot', r: 4.5 });
    ui.curRing = UP.svg('circle', { class: 'cur-ring', r: 6 });
    svg.appendChild(ui.curLine); svg.appendChild(ui.curRing); svg.appendChild(ui.curDot);
    const at = (ev) => {
      const r = svg.getBoundingClientRect();
      const sx = ((ev.clientX - r.left) / r.width) * SW, sy = ((ev.clientY - r.top) / r.height) * SH;
      ui.curFl = Math.max(0, Math.min(FL_MAX, (1 - (sy - MT) / PH) * FL_MAX)); // the pointer picks the altitude; the keys go back to the aircraft's
      return indexAt(Math.min(total, Math.max(0, ((sx - ML) / PW) * total)));
    };
    svg.addEventListener('mousemove', (ev) => { if (!ui.pinned) setCursor(at(ev)); });
    svg.addEventListener('click', (ev) => { ui.pinned = !ui.pinned; setCursor(at(ev)); });
    svg.addEventListener('keydown', (ev) => {
      const d = { ArrowLeft: -1, ArrowRight: 1, PageUp: -10, PageDown: 10, Home: -1e6, End: 1e6 }[ev.key];
      if (!d) return;
      ev.preventDefault();
      ui.curFl = null;
      setCursor(ui.cursor + d);
    });
    ui.readout = h('p', { class: 'rt-readout', 'aria-live': 'off' });
    const plot = h('div', { class: 'rt-plot' }, canvas, svg);
    const cruiseSegs = h('div', { class: 'segs', role: 'group', 'aria-label': tx('route.cruise') }, UP.CRUISE_LEVELS.map((fl) => h('button', { type: 'button', class: 'seg' + (fl === cruise ? ' on' : ''), 'aria-pressed': fl === cruise ? 'true' : 'false', text: 'FL' + fl,
      onclick: () => { UP.ex.cr = fl; UP.writeHash(); routeChanged(true); } })));
    const head = h('div', { class: 'rt-sec-head' }, h('h2', { text: `${t('risk.' + risk)}` }), AWR.expBadge(risk), h('span', { class: 'muted' }, tx('route.cruise')), cruiseSegs,
      h('span', { class: 'rt-note muted', text: tx('route.profile') }));
    box.replaceChildren(head, plot, ui.readout, tableTwin(model, rows));
    drawCursor();
    paintPhaseBand();
  }

  function tableTwin(model, rows) {
    const pts = ui.route.points, every = Math.max(1, Math.round(100 / ui.route.step));
    const asc = rows.slice().reverse();
    const body = [];
    for (let i = 0; i < pts.length; i += every) {
      body.push(h('tr', {}, h('th', { scope: 'row', text: AWR.num(pts[i].km, 0) }), ...asc.map((r) => h('td', { text: Number.isFinite(r.values[i]) ? AWR.pct(r.values[i], 0) + ' %' : '–' }))));
    }
    const head = h('tr', {}, h('th', { scope: 'col', text: tx('route.table_km') }), ...asc.map((r) => h('th', { scope: 'col', text: UP.levelText(model.risk, r.level) })));
    return h('details', { class: 'table-view' }, h('summary', { text: tx('up.table') }), h('table', {}, h('thead', {}, head), h('tbody', {}, body)));
  }

  function paintPhaseBand() {
    if (!ui || !ui.phaseBand || !ui.route) return;
    if (!ui.phase) { ui.phaseBand.setAttribute('width', 0); return; }
    const [a, b] = phaseRange(ui.phase);
    const x0 = xOf(a, ui.route.km), x1 = xOf(Math.max(b, a + ui.route.step), ui.route.km);
    ui.phaseBand.setAttribute('x', x0); ui.phaseBand.setAttribute('width', Math.max(2, x1 - x0));
  }

  function setCursor(i) {
    if (!ui.route) return;
    ui.cursor = Math.max(0, Math.min(ui.route.points.length - 1, i));
    drawCursor();
  }

  function drawCursor() {
    if (!ui || !ui.route || !ui.curLine) return;
    const r = ui.route, p = r.points[ui.cursor];
    const x = xOf(p.km, r.km);
    const acAlt = ui.overTerrain && r.terrain ? ui.overTerrain[Math.min(ui.overTerrain.length - 1, Math.round(p.km / r.terrain.step))] : profileAlt(p.km, r.km, UP.ex.cr, r.e0, r.e1);
    const alt = ui.curFl === null || ui.curFl === undefined ? acAlt : ui.curFl;
    ui.curRing.setAttribute('cx', x); ui.curRing.setAttribute('cy', yOf(alt));
    ui.curRing.setAttribute('visibility', ui.curFl === null || ui.curFl === undefined ? 'hidden' : 'visible');
    ui.curLine.setAttribute('x1', x); ui.curLine.setAttribute('x2', x);
    ui.curDot.setAttribute('cx', x); ui.curDot.setAttribute('cy', yOf(acAlt));
    const model = ui.models[UP.ex.lay];
    const rows = rowsAsc(model);
    const v = verticalValue(rows, rows.map((q) => q.values[ui.cursor]), alt);
    const name = `${t('risk.' + UP.ex.lay)} FL${String(Math.round(alt)).padStart(3, '0')}`;
    let s = Number.isFinite(v) ? tx('route.cursor', { km: AWR.num(p.km, 0), level: name, value: AWR.pct(v, 0) }) : tx('route.cursor_none', { km: AWR.num(p.km, 0), level: name });
    const w = (ui.curFl === null || ui.curFl === undefined ? ui.windAlong || [] : []).reduce((best, q) => (!best || Math.abs(q.km - p.km) < Math.abs(best.km - p.km) ? q : best), null);
    if (w && Math.abs(w.km - p.km) <= route_step_tol()) s += ' · ' + tx('route.cursor_wind', { kt: (w.kt >= 0 ? '+' : '−') + AWR.num(Math.abs(w.kt), 0), kind: tx(w.kt >= 0 ? 'route.tail' : 'route.head') });
    if (r.terrain) s += ' · ' + tx('route.elevation', { m: AWR.num(Math.round(terrainAtKm(r.terrain, p.km)), 0) });
    ui.readout.textContent = s;
    const map = ui.ctl && ui.ctl.map;
    if (map && map.getSource && map.getSource('route-cur')) map.getSource('route-cur').setData({ type: 'FeatureCollection', features: [{ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: [p.lon, p.lat] } }] });
  }
  const route_step_tol = () => Math.max(60, ui.route.step * 3);

  // ------------------------------------------------------------------ the map
  function routeGeo() {
    if (!ui.route) return { type: 'FeatureCollection', features: [] };
    return { type: 'FeatureCollection', features: [{ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: ui.route.points.map((p) => [p.lon, p.lat]) } }] };
  }

  function addRouteLayers(map) {
    map.addSource('route', { type: 'geojson', data: routeGeo() });
    map.addLayer({ id: 'route-halo', type: 'line', source: 'route', paint: { 'line-color': UP.cssVar('bg', '#0b1118'), 'line-width': 6 } });
    map.addLayer({ id: 'route-line', type: 'line', source: 'route', paint: { 'line-color': UP.cssVar('text', '#e6edf3'), 'line-width': 2.4 } });
    map.addSource('route-cur', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
    map.addLayer({ id: 'route-cur', type: 'circle', source: 'route-cur', paint: { 'circle-radius': 5.5, 'circle-color': UP.cssVar('accent', '#56b4e9'), 'circle-stroke-color': UP.cssVar('text', '#e6edf3'), 'circle-stroke-width': 2 } });
    drawCursor();
  }

  function placeMarkers() {
    const map = ui.ctl && ui.ctl.map;
    if (!map || !root.maplibregl) return;
    (ui.markers || []).forEach((m) => m.remove());
    ui.markers = [];
    if (!ui.route) return;
    for (const [icao, c] of [[UP.ex.from, ui.route.a], [UP.ex.to, ui.route.b]]) {
      ui.markers.push(new root.maplibregl.Marker({ element: h('div', { class: 'up-mk', text: icao }) }).setLngLat([c.lon, c.lat]).addTo(map));
    }
  }

  function refreshMap(fit) {
    const map = ui.ctl && ui.ctl.map;
    if (!map) return;
    if (map.getSource && map.getSource('route')) map.getSource('route').setData(routeGeo());
    placeMarkers();
    if (fit && ui.route) {
      const lons = ui.route.points.map((p) => p.lon), lats = ui.route.points.map((p) => p.lat);
      map.fitBounds([[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]], { padding: 80, duration: 0, maxZoom: 7 });
    }
  }

  /** The pointer on the map moves the cursor of the section to the nearest point of the route (within 40 px). */
  function onMapProbe(ll) {
    const map = ui.ctl && ui.ctl.map;
    if (!map || !ll || !ui.route || ui.pinned) return;
    const q = map.project(ll);
    let best = -1, bd = 40 * 40;
    ui.route.points.forEach((p, i) => { const s = map.project([p.lon, p.lat]); const d = (s.x - q.x) ** 2 + (s.y - q.y) ** 2; if (d < bd) { bd = d; best = i; } });
    if (best >= 0) setCursor(best);
  }

  // ------------------------------------------------------------------ the screen
  function paintInfo() {
    const r = ui.route;
    const box = ui.slots.info;
    if (!r) { box.replaceChildren(h('p', { class: 'up-status', role: 'status', text: t('route.same') })); return; }
    box.replaceChildren(
      h('p', { class: 'up-now', text: AWR.publicCopy() ? `${AWR.cityOf(UP.ex.from)} → ${AWR.cityOf(UP.ex.to)}` : `${UP.ex.from} → ${UP.ex.to}` }),
      h('p', { class: 'up-when mono', text: `${t('route.distance', { km: AWR.num(r.km, 0) })} · ${tx('route.bearing', { deg: AWR.num(r.bearing, 0) })}` }));
  }

  function airportSelect(id, key, labelKey) {
    const sel = h('select', { id, 'aria-label': t(labelKey) }, AWR.AIRPORTS.map((i) => h('option', { value: i, text: AWR.apOption(i), selected: i === UP.ex[key] ? true : null })));
    sel.value = UP.ex[key];
    sel.addEventListener('change', () => { UP.ex[key] = sel.value; UP.writeHash(); routeChanged(true); });
    return h('label', { class: 'fld', for: id }, t(labelKey), sel);
  }

  /** The route or the cruise level changed: everything that depends on them is redrawn (the map itself is not rebuilt). */
  function routeChanged(fit) {
    ui.route = computeRoute();
    ui.cursor = ui.route ? Math.floor(ui.route.points.length / 2) : 0;
    ui.pinned = false;
    ui.phase = null;
    paintHead();
    paintInfo();
    hourChanged();
    refreshMap(fit);
  }

  /** The hour (or the model switch) changed: the strip and the section are recomputed; the map swaps its zones and wind, it is not rebuilt. */
  function hourChanged() {
    if (!ui.route) { ui.slots.strip.replaceChildren(); ui.slots.section.replaceChildren(); return; }
    ui.models = models();
    buildStrip();
    buildSection();
    if (ui.ctl) ui.ctl.update();
  }

  function paintHead() {
    const swap = h('button', { type: 'button', class: 'step', 'aria-label': tx('route.swap'), title: tx('route.swap'), text: '⇄', onclick: () => {
      const a = UP.ex.from; UP.ex.from = UP.ex.to; UP.ex.to = a; UP.writeHash(); routeChanged(true);
    } });
    ui.slots.head.replaceChildren(airportSelect('route-from', 'from', 'route.from'), swap, airportSelect('route-to', 'to', 'route.to'),
      ...UP.layerControls(AWR.upper(), { opacity: true, groupLabel: t('enroute.layer') }, (what) => {
        if (what === 'risk' || what === 'level' || what === 'wind') paintHead();
        if (what === 'risk') buildSection(); // the section is of the risk chosen above
        ui.ctl && ui.ctl.update();
      }));
  }

  function build() {
    const slots = { head: h('div', { class: 'up-head' }), info: h('div', {}), strip: h('div', { class: 'ph-strip' }), section: h('section', { class: 'rt-section' }) };
    ui.slots = slots;
    ui.route = computeRoute();
    ui.cursor = ui.route ? Math.floor(ui.route.points.length / 2) : 0;
    const mapEl = h('div', { class: 'map', id: 'route-map', role: 'region', 'aria-label': t('a11y.map') });
    const side = h('aside', { class: 'up-side' }, slots.info, UP.legend(), UP.notes('route'));
    ui.view.replaceChildren(h('div', { class: 'up' }, slots.head, slots.strip, h('div', { class: 'up-cols rt-cols' }, h('div', { class: 'up-mapbox' }, mapEl, AWR.attribution()), side), slots.section));
    paintHead();
    paintInfo();
    ui.ctl = UP.overlayMap(mapEl, { center: [-6, 36], zoom: 4.2, cfg: UP.viewModel, onStyle: addRouteLayers, onProbe: onMapProbe });
    refreshMap(true);
    hourChanged();
    if (AWR.motion && AWR.motion.enter) AWR.motion.enter([slots.strip, slots.info], { y: 6 });
  }

  function message(view, text) {
    view.replaceChildren(h('div', { class: 'up' }, h('p', { class: 'up-status', role: 'status', text }), UP.notes('route')));
  }

  AWR.registerScreen('route', {
    render(view) {
      UP.begin('route');
      ui = { view, gen: (ui ? ui.gen : 0) + 1, ctl: null, slots: null, route: null, models: null, cursor: 0, pinned: false, phase: null, markers: [] };
      const gen = ui.gen;
      const meta = AWR.meta();
      if (meta && meta.files && meta.files.upper === null) { message(view, tx('up.no_upper')); return; }
      const go = () => AWR.tryLoad('static/terrain').then(() => { if (ui && ui.gen === gen) build(); }); // the terrain is optional: without it the section has none
      if (AWR.upper()) { go(); return; }
      view.replaceChildren(h('p', { class: 'loading', text: t('app.loading') }));
      AWR.load('days/' + AWR.state.day + '/upper').then(go, () => { if (ui && ui.gen === gen) message(view, tx('up.no_upper')); });
    },
    update(view, changed) {
      if (!ui || !ui.slots) return;
      if (changed.some((k) => k === 'h' || k === 'model')) hourChanged();
    },
    destroy() {
      if (ui && ui.ctl && ui.ctl.destroy) ui.ctl.destroy();
      UP.end('route');
      ui = null;
    },
  });
})(typeof window !== 'undefined' ? window : globalThis);
