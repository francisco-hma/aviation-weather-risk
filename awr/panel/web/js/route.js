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

  /**
   * The points of the route that belong to each leg of the typical profile: ``{climb, cruise, descent}`` as lists of indices into ``route.points``.  The climb
   * is up to the top of climb, the descent from the top of descent; on a route too short to reach the cruise level the cruise is the one point nearest the peak.
   */
  function legIndices(route, cruise) {
    const s = profileShape(route.km, cruise, route.e0, route.e1), out = { climb: [], cruise: [], descent: [] };
    route.points.forEach((p, i) => {
      if (p.km <= s.kC + 1e-6) out.climb.push(i);
      if (s.kC !== s.kD && p.km >= s.kC - 1e-6 && p.km <= s.kD + 1e-6) out.cruise.push(i);
      if (p.km >= s.kD - 1e-6) out.descent.push(i);
    });
    if (s.kC === s.kD) out.cruise = [Math.max(0, Math.min(route.points.length - 1, Math.round(s.kC / route.step)))];
    return out;
  }

  /**
   * What each leg meets: ``{climb, cruise, descent}`` each ``{icing, turbulence, contrails}`` (fractions or ``null``).  A risk belongs to the leg whose trajectory
   * crosses it: it is read at every point of the leg, at the altitude the aircraft has there (``altFn(km)``, flight levels), and the largest value is kept.
   * Between two levels of the product the value is interpolated; above the highest or below the lowest level it is ``NaN`` (never the nearest level), so a leg that
   * flies outside a product's levels gets ``null`` for it.
   */
  function legValues(models, route, cruise, altFn) {
    const alt = altFn || ((km) => profileAlt(km, route.km, cruise, route.e0, route.e1));
    const idx = legIndices(route, cruise), out = {};
    for (const leg of Object.keys(idx)) {
      out[leg] = {};
      for (const risk of Object.keys(models)) {
        const rows = rowsAsc(models[risk]);
        let best = null;
        if (rows.some((r) => r.field)) {
          for (const i of idx[leg]) {
            const v = verticalValue(rows, rows.map((r) => r.values[i]), alt(route.points[i].km));
            if (v === v && (best === null || v > best)) best = v;
          }
        }
        out[leg][risk] = best;
      }
    }
    return out;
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

  // ------------------------------------------------------------------ the surface of the first and last leg
  const CRUISE_KMH = 800; // flight time of the arrival: great-circle km at this speed (the profile is typical, not a flight plan)
  const flightHours = (km) => (Number.isFinite(km) && km > 0 ? km / CRUISE_KMH : 0);
  /** The index of the lead used for ``hour``: ``before`` is the nearest lead at or before it (as the slider does), ``nearest`` the closest one, never past the last. ``-1``: none. */
  function legLeadIndex(leads, hour, mode) {
    if (!Array.isArray(leads) || !leads.length || !Number.isFinite(hour)) return -1;
    if (mode === 'before') return AWR.leadIndex(leads, hour);
    if (hour >= leads[leads.length - 1]) return leads.length - 1;
    let best = 0;
    leads.forEach((l, i) => { if (Math.abs(l - hour) < Math.abs(leads[best] - hour)) best = i; });
    return best;
  }
  /**
   * The probability of a surface block of the shown arm at forecast hour ``hour`` after the pass (``init`` is its ISO time): wind from the series at the lead chosen by ``mode``;
   * fog only when that hour falls inside the forecast night (``night_start``..``night_end``).  ``null`` where there is no value: it is read as «no data», never as «no warning».
   */
  function surfaceAtHour(block, arm, risk, leads, init, hour, mode) {
    if (!block || !block.p) return null;
    if (risk === 'fog') {
      const t0 = Date.parse(init) + hour * 3600000, a = Date.parse(block.night_start), b = Date.parse(block.night_end);
      if (!(a <= t0 && t0 <= b)) return null;
      const v = block.p[arm];
      return typeof v === 'number' && Number.isFinite(v) ? v : null;
    }
    const series = block.p[arm], i = legLeadIndex(leads, hour, mode);
    if (!Array.isArray(series) || i < 0) return null;
    const v = series[i];
    return typeof v === 'number' && Number.isFinite(v) ? v : null;
  }

  /** True when ``hour`` falls in the hours of a fog night (00-12 UTC) of a day the fog forecast does not cover: there is no figure, and the leg must say so. */
  function fogNotForecast(block, init, hour) {
    const t0 = Date.parse(init) + hour * 3600000, a = block ? Date.parse(block.night_start) : NaN, b = block ? Date.parse(block.night_end) : NaN;
    return new Date(t0).getUTCHours() < 12 && !(a <= t0 && t0 <= b);
  }

  // ------------------------------------------------------------------ the same flight at each cruise level (pure)
  /**
   * The whole flight at every cruise level of ``levels``: ``[{fl, cells, high, warn, km, gap}]``.  ``cells`` has one class per point of the route, the worst hazard met there at the
   * altitude of that profile (``r`` from ``th.redFrom``, ``a`` from ``th.greenBelow``, ``g`` below, ``n`` no value at all); ``high`` and ``warn`` are kilometres in red and in amber
   * or red.  ``gap``: the hazard of ``need`` that has no value somewhere at the cruise level, or ``null`` (outside the levels of its product), so that level cannot be called better.
   */
  function heightOptions(models, route, levels, th, need) {
    const risks = Object.keys(models), rows = Object.fromEntries(risks.map((r) => [r, rowsAsc(models[r])])), n = route.points.length;
    return levels.map((fl) => {
      const s = profileShape(route.km, fl, route.e0, route.e1), cells = [];
      let high = 0, warn = 0, gap = null;
      route.points.forEach((p, i) => {
        const alt = profileAlt(p.km, route.km, fl, route.e0, route.e1);
        let worst = null;
        for (const r of risks) {
          const v = verticalValue(rows[r], rows[r].map((x) => x.values[i]), alt);
          if (v === v) { if (worst === null || v > worst) worst = v; } else if (need.includes(r) && p.km >= s.kC && p.km <= s.kD) gap = r;
        }
        const cls = worst === null ? 'n' : worst >= th.redFrom ? 'r' : worst >= th.greenBelow ? 'a' : 'g';
        const len = route.km * (i === 0 || i === n - 1 ? 0.5 : 1) / Math.max(1, n - 1);
        if (cls === 'r') high += len;
        if (cls === 'r' || cls === 'a') warn += len;
        cells.push(cls);
      });
      return { fl, cells, high, warn, km: route.km, gap };
    });
  }
  /** The levels with the fewest kilometres in red, then in amber, among those without a gap (25 km of margin: more than one can be as good); empty when they are all alike or fewer than two can be compared. */
  function bestHeights(options) {
    const ok = options.filter((o) => !o.gap), least = (list, k) => { const m = Math.min(...list.map((o) => o[k])); return list.filter((o) => o[k] - m <= 25); };
    if (ok.length < 2) return [];
    const top = least(least(ok, 'high'), 'warn');
    return top.length === ok.length ? [] : top.map((o) => o.fl);
  }

  // ------------------------------------------------------------------ the field of a risk in the section (pure)
  const cubic = (a, b, c, d, f) => b + 0.5 * f * (c - a + f * (2 * a - 5 * b + 4 * c - d + f * (3 * (b - c) + d - a)));
  /**
   * The probability at each pixel of a ``w`` by ``ph`` section, rows from the top (``flTop`` flight levels) to the bottom (0): Catmull-Rom along the route and in height between
   * the levels of the product.  Only between the first and the last level (no levels invented above or below), and ``NaN`` wherever a level has no value at that place: a hole is
   * never painted as zero.  ``rows`` are the levels from the lowest up (``{fl, values}``), ``n`` the points of the route.
   */
  function riskField(rows, n, w, ph, flTop) {
    const out = new Float32Array(w * ph).fill(NaN), K = rows.length;
    if (K < 2 || n < 2) return out;
    const val = (v, i) => { const q = v[Math.max(0, Math.min(n - 1, i))]; return Number.isFinite(q) ? q : NaN; };
    const cols = new Float32Array(K * w).fill(NaN);
    for (let x = 0; x < w; x++) {
      const s = ((x + 0.5) / w) * (n - 1), i1 = Math.min(n - 2, Math.floor(s)), f = s - i1;
      for (let k = 0; k < K; k++) {
        const v = rows[k].values, p1 = val(v, i1), p2 = val(v, i1 + 1);
        if (!(p1 === p1 && p2 === p2)) continue; // one of the two points around has nothing: a gap here
        const p0 = val(v, i1 - 1), p3 = val(v, i1 + 2);
        cols[k * w + x] = Math.max(0, cubic(p0 === p0 ? p0 : p1, p1, p2, p3 === p3 ? p3 : p2, f));
      }
    }
    const lo = rows[0].fl, hi = rows[K - 1].fl;
    for (let y = 0; y < ph; y++) {
      const fl = (1 - (y + 0.5) / ph) * flTop;
      if (fl < lo || fl > hi) continue;
      let k = 0;
      while (k < K - 2 && fl > rows[k + 1].fl) k++;
      const f = (fl - rows[k].fl) / (rows[k + 1].fl - rows[k].fl), k0 = Math.max(0, k - 1), k3 = Math.min(K - 1, k + 2);
      for (let x = 0; x < w; x++) {
        const c1 = cols[k * w + x], c2 = cols[(k + 1) * w + x];
        if (!(c1 === c1 && c2 === c2)) continue;
        const c0 = cols[k0 * w + x], c3 = cols[k3 * w + x];
        out[y * w + x] = cubic(c0 === c0 ? c0 : c1, c1, c2, c3 === c3 ? c3 : c2, f);
      }
    }
    return out;
  }

  Object.assign(R, { heightOptions, bestHeights, fogNotForecast, riskField, CRUISE_KMH, flightHours, legLeadIndex, surfaceAtHour, EARTH_KM, STEP_KM, CLIMB_FL_PER_KM, FL_MAX, haversineKm, gcPoint, bearingDeg, routeSamples, cellsAlong, profileShape, profileAlt, rowsAsc,
    verticalValue, sectionModel, maxAlong, legIndices, legValues, windAlong, niceStep,
    M_TO_FL, PIN_KM, profileOverTerrain, decodeTerrain, elevationAt, terrainProfile, terrainAtKm, minClearance });

  if (typeof document === 'undefined') {
    if (typeof module !== 'undefined' && module.exports) module.exports = R;
    return; // node: the pure half only
  }

  // =================================================================== browser: the Flight screen
  const h = AWR.h;
  const t = (k, p) => AWR.t(k, p);
  const tx = UP.tx;
  const HUE = { turbulence: [242, 132, 26], icing: [64, 196, 255], contrails: [190, 140, 255] }; // one hue per hazard, two strengths each
  const DRAW = ['icing', 'turbulence', 'contrails'];
  const M_MAX = 14000; // metres at the top of the section (FL450 is 13 716 m)
  const flToM = (fl) => fl / M_TO_FL;
  const m100 = (fl) => Math.round(flToM(fl) / 100) * 100;
  let ui = null;

  const rgb = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;
  const city = (icao) => (AWR.publicCopy() ? AWR.cityOf(icao) : icao);
  const apLabel = (icao) => (AWR.publicCopy() ? AWR.cityOf(icao) : AWR.apOption(icao));
  const coordsOf = (icao) => { const m = AWR.airportMeta(icao); return Number.isFinite(m.lat) && Number.isFinite(m.lon) ? { lat: m.lat, lon: m.lon } : null; };

  function computeRoute() {
    const ex = UP.ex, a = coordsOf(ex.from), b = coordsOf(ex.to);
    if (!a || !b || ex.from === ex.to) return null;
    const m0 = AWR.airportMeta(ex.from).elev_m || 0, m1 = AWR.airportMeta(ex.to).elev_m || 0;
    const r = Object.assign({ a, b, bearing: bearingDeg(a.lat, a.lon, b.lat, b.lon), e0m: m0, e1m: m1, e0: m0 * M_TO_FL, e1: m1 * M_TO_FL }, routeSamples(a, b, STEP_KM));
    const tt = decodeTerrain(AWR.data['static/terrain']);
    r.terrain = tt ? terrainProfile(tt, a, b, m0, m1) : null;
    r.shape = profileShape(r.km, UP.ex.cr, r.e0, r.e1);
    r.over = r.terrain ? profileOverTerrain(r.terrain, r.km, UP.ex.cr, r.e0, r.e1) : null; // flight levels at every point of the terrain profile
    return r;
  }

  /** The flight level of the profile at ``km`` (raised over the terrain where it would cut it). */
  function altAt(km) {
    const r = ui.route;
    if (!r.over) return profileAlt(km, r.km, UP.ex.cr, r.e0, r.e1);
    const x = Math.min(r.over.length - 1, Math.max(0, km / r.terrain.step)), i = Math.min(r.over.length - 2, Math.floor(x));
    return r.over.length < 2 ? r.over[0] : r.over[i] + (r.over[i + 1] - r.over[i]) * (x - i);
  }

  function models() {
    const up = AWR.upper(), m = {};
    for (const r of UP.RISKS) m[r] = sectionModel(up, r, AWR.state.h, ui.route.points);
    return m;
  }

  /** Take-off: the airport at the hour of the slider.  Arrival: the airport at that hour plus the flight time (great-circle km at 800 km/h). */
  const surfaceHour = (arrival) => AWR.state.h + (arrival ? flightHours(ui.route && ui.route.km) : 0);
  /** The airport has a fog forecast, but not for the night the aircraft is there. */
  function fogGap(icao, arrival) {
    const cv = AWR.cellView(icao, 'fog');
    return !!cv && fogNotForecast(cv.block, AWR.day().init_time, surfaceHour(arrival));
  }
  function surfaceP(icao, risk, arrival) {
    const cv = AWR.cellView(icao, risk);
    if (!cv) return null;
    const d = AWR.day(), hour = surfaceHour(arrival);
    return surfaceAtHour(cv.block, cv.arm, risk, d.leads, d.init_time, hour, arrival ? 'nearest' : 'before');
  }

  // ------------------------------------------------------------------ the four legs
  function legCards() {
    const r = ui.route, lv = ui.legs;
    const aloft = (v) => DRAW.map((k) => ({ name: t('fl.r.' + k), p: v[k], risk: k }));
    const surf = (icao, arrival) => [{ name: AWR.windName(icao), p: surfaceP(icao, 'wind', arrival) }, { name: tx('ph.fog'), p: surfaceP(icao, 'fog', arrival) }];
    const peakM = AWR.num(m100(r.shape.peak), 0);
    return [
      { id: 'takeoff', head: city(UP.ex.from), items: surf(UP.ex.from), fogGap: fogGap(UP.ex.from, false) },
      { id: 'climb', head: t('fl.up_to', { m: peakM }), items: aloft(lv.climb) },
      { id: 'cruise', head: t('fl.at', { m: peakM }), items: aloft(lv.cruise) },
      { id: 'arrival', head: city(UP.ex.to), items: [...surf(UP.ex.to, true), ...aloft(lv.descent)], fogGap: fogGap(UP.ex.to, true) },
    ];
  }

  function chip(it) {
    const cls = AWR.sem(it.p);
    return h('span', { class: `fl-chip sem-${cls}`, title: it.name + (it.p !== null && AWR.pctExact(it.p) ? ' · ' + AWR.pctExact(it.p) : '') }, `${it.name} ${AWR.pct(it.p, 0)} %`);
  }

  function paintCards() {
    const lo = AWR.thresholds().greenBelow;
    ui.slots.cards.replaceChildren(...legCards().map((c) => {
      const shown = c.items.filter((i) => i.p !== null && i.p !== undefined && i.p >= lo).sort((a, b) => b.p - a.p);
      const any = c.items.some((i) => i.p !== null && i.p !== undefined);
      const chips = shown.length ? shown.map(chip) : [h('span', { class: 'fl-chip ' + (any ? 'sem-green' : 'sem-none'), text: any ? t('fl.none') : t('fl.nodata') })];
      if (c.fogGap) chips.push(h('span', { class: 'fl-chip sem-none', text: t('fl.fog.gap') }));
      return h('button', { type: 'button', class: 'fl-card', 'data-leg': c.id, onclick: () => { if (ui.view === 'side') setCursor(indexAt(legCentre(c.id))); } },
        h('span', { class: 'fl-card-k', text: t('fl.leg.' + c.id) }), h('b', { class: 'fl-card-h', text: c.head }), h('span', { class: 'fl-chips' }, chips));
    }));
  }

  function legCentre(id) {
    const r = ui.route, s = r.shape;
    return { takeoff: 0, climb: s.kC / 2, cruise: (s.kC + s.kD) / 2, arrival: r.km }[id];
  }
  const indexAt = (km) => Math.max(0, Math.min(ui.route.points.length - 1, Math.round(km / ui.route.step)));

  // ------------------------------------------------------------------ the cross-section
  const smooth = (x) => x * x * (3 - 2 * x);
  const ramp = (v, a, b) => (v <= a ? 0 : v >= b ? 1 : smooth((v - a) / (b - a)));

  /** One hazard drawn into ``img`` (RGBA, ``w`` by ``ph`` pixels): Catmull-Rom along the route and in height between the levels of the product, two strengths. */
  function drawRisk(img, w, ph, model, colour, route) {
    const field = riskField(rowsAsc(model).filter((r) => r.field), route.points.length, w, ph, M_MAX * M_TO_FL);
    for (let y = 0; y < ph; y++) {
      for (let x = 0; x < w; x++) {
        const v = field[y * w + x];
        if (!(v >= 0)) continue; // no value here: nothing is painted
        const a = ramp(v, 0.085, 0.115) * 0.4 + ramp(v, 0.37, 0.43) * 0.42;
        if (a <= 0.004) continue;
        const o = (y * w + x) * 4, a0 = img.data[o + 3] / 255, na = a + a0 * (1 - a);
        for (let c = 0; c < 3; c++) img.data[o + c] = (colour[c] * a + img.data[o + c] * a0 * (1 - a)) / na;
        img.data[o + 3] = na * 255;
      }
    }
  }

  function paintHazards(canvas, pw, ph, dpr) {
    const w = Math.round(pw * dpr), hh = Math.round(ph * dpr);
    canvas.width = w; canvas.height = hh;
    const ctx = canvas.getContext('2d'), img = ctx.createImageData(w, hh);
    for (const risk of DRAW) drawRisk(img, w, hh, ui.models[risk], HUE[risk], ui.route);
    ctx.putImageData(img, 0, 0);
  }

  /** The vertical bands (flight levels) the picture marks with stripes: a lead outside the verified range, or the least supported level of a risk. */
  function hatchBands() {
    const out = [];
    for (const risk of DRAW) {
      const m = ui.models[risk], rows = rowsAsc(m).filter((r) => r.field);
      if (!rows.length) continue;
      const g0 = rows.length > 1 ? rows[1].fl - rows[0].fl : 40, g1 = rows.length > 1 ? rows[rows.length - 1].fl - rows[rows.length - 2].fl : 40;
      if (m.outside) out.push([rows[0].fl - g0 / 2, rows[rows.length - 1].fl + g1 / 2]);
      else if (rows.length > 1) {
        const i = rows.findIndex((r) => r.level === UP.LEAST_SUPPORTED[risk]);
        if (i === 0) out.push([rows[0].fl - g0 / 2, rows[0].fl + g0 / 2]);
        else if (i === rows.length - 1 && i > 0) out.push([rows[i].fl - g1 / 2, rows[i].fl + g1 / 2]);
      }
    }
    return out;
  }

  function buildSide() {
    const route = ui.route, total = route.km, box = ui.slots.side;
    const W = Math.max(280, Math.floor(box.clientWidth || 900)), phone = W < 560;
    const PH = phone ? Math.round(W * 0.78) : Math.round(Math.min(400, Math.max(300, W * 0.31)));
    const BT = 8, BB = 30, SH = PH + BT + BB;
    ui.geo = { W, PH, BT };
    const X = (km) => (km / total) * W, Y = (m) => BT + (1 - m / M_MAX) * PH;
    const dpr = Math.min(1.5, root.devicePixelRatio || 1);
    const canvas = h('canvas', { class: 'fl-canvas', 'aria-hidden': 'true', style: `top:${BT}px;width:${W}px;height:${PH}px` });
    paintHazards(canvas, W, PH, dpr);
    const svg = UP.svg('svg', { class: 'fl-svg', viewBox: `0 0 ${W} ${SH}`, width: W, height: SH, role: 'slider', tabindex: '0', 'aria-label': t('fl.aircraft'), 'aria-valuemin': 0, 'aria-valuemax': Math.round(total) });
    svg.appendChild(UP.svg('defs', {}, UP.svg('pattern', { id: 'fl-hatch', width: 7, height: 7, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)' }, UP.svg('line', { class: 'hatchline', x1: 0, y1: 0, x2: 0, y2: 7 }))));
    for (const m of [3000, 6000, 9000, 12000]) {
      svg.appendChild(UP.svg('line', { class: 'gridline', x1: 0, x2: W, y1: Y(m), y2: Y(m) }));
      svg.appendChild(UP.svg('text', { class: 'ax', x: 8, y: Y(m) - 6 }, AWR.num(m, 0) + ' m'));
    }
    for (const [a, b] of hatchBands()) {
      const y0 = Y(flToM(Math.min(450, b))), y1 = Y(flToM(Math.max(0, a)));
      svg.appendChild(UP.svg('rect', { x: 0, y: y0, width: W, height: Math.max(0, y1 - y0), fill: 'url(#fl-hatch)', 'pointer-events': 'none' }));
    }
    if (route.terrain) {
      const tp = route.terrain, d = [`M0 ${Y(0)}`];
      for (let i = 0; i < tp.km.length; i++) d.push(`L${X(tp.km[i]).toFixed(1)} ${Y(tp.m[i]).toFixed(1)}`);
      d.push(`L${W} ${Y(0)}Z`);
      svg.appendChild(UP.svg('path', { class: 'terrain', d: d.join('') }));
    }
    const pts = route.over ? Array.from(route.over, (fl, i) => [X(route.terrain.km[i]), Y(flToM(fl))]) : [[0, route.e0], [route.shape.kC, route.shape.peak], [route.shape.kD, route.shape.peak], [total, route.e1]].map(([km, fl]) => [X(km), Y(flToM(fl))]);
    const dProfile = 'M' + pts.map((p) => `${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join('L');
    const good = heights().best;
    if (good.length && !good.includes(UP.ex.cr)) { // the same flight at the nearest level with less risk, as a dotted line
      const best = good.reduce((a, b) => (Math.abs(b - UP.ex.cr) < Math.abs(a - UP.ex.cr) ? b : a));
      const y = (km) => Y(flToM(profileAlt(km, route.km, best, route.e0, route.e1))).toFixed(1), s = profileShape(route.km, best, route.e0, route.e1);
      svg.appendChild(UP.svg('path', { class: 'profile-best', d: `M${[0, s.kC, s.kD, route.km].map((km) => `${X(km).toFixed(1)} ${y(km)}`).join('L')}` }));
    }
    svg.appendChild(UP.svg('path', { class: 'profile-casing', d: dProfile }));
    svg.appendChild(UP.svg('path', { class: 'profile', d: dProfile }));
    ui.curLine = UP.svg('line', { class: 'cur', y1: BT, y2: BT + PH });
    ui.plane = UP.svg('g', { class: 'plane' }, UP.svg('path', { d: 'M17 0c0-2.2-3.2-3.2-6.4-3.2H5.3L-3.2-15h-4.3l4.3 11.8h-7.4l-3.2-4.3h-3.2l2.1 7.5-2.1 7.5h3.2l3.2-4.3h7.4L-7.5 15h4.3L5.3 3.2h5.3C13.8 3.2 17 2.2 17 0z' }));
    svg.append(ui.curLine, ui.plane);
    svg.appendChild(UP.svg('text', { class: 'end', x: 2, y: SH - 8 }, city(UP.ex.from)));
    svg.appendChild(UP.svg('text', { class: 'mid', x: W / 2, y: SH - 8, 'text-anchor': 'middle' }, `${AWR.num(total, 0)} km`));
    svg.appendChild(UP.svg('text', { class: 'end', x: W - 2, y: SH - 8, 'text-anchor': 'end' }, city(UP.ex.to)));
    const at = (ev) => { const r = svg.getBoundingClientRect(); return indexAt(Math.min(total, Math.max(0, ((ev.clientX - r.left) / r.width) * total))); };
    let down = false;
    svg.addEventListener('pointerdown', (ev) => { down = true; if (ev.pointerType !== 'mouse' && svg.setPointerCapture) svg.setPointerCapture(ev.pointerId); setCursor(at(ev)); });
    svg.addEventListener('pointermove', (ev) => { if (ev.pointerType === 'mouse' || down) setCursor(at(ev)); });
    svg.addEventListener('pointerup', () => { down = false; });
    svg.addEventListener('pointercancel', () => { down = false; });
    svg.addEventListener('keydown', (ev) => {
      const d = { ArrowLeft: -1, ArrowRight: 1, PageUp: -10, PageDown: 10, Home: -1e6, End: 1e6 }[ev.key];
      if (!d) return;
      ev.preventDefault();
      setCursor(ui.cursor + d);
    });
    ui.readout = h('div', { class: 'fl-read', 'aria-live': 'off' });
    box.replaceChildren(h('div', { class: 'fl-plot', style: `width:${W}px;height:${SH}px` }, canvas, svg), ui.readout);
    drawCursor();
  }

  function setCursor(i) {
    if (!ui || !ui.route) return;
    ui.cursor = Math.max(0, Math.min(ui.route.points.length - 1, i));
    drawCursor();
  }

  function windSummary() {
    const r = ui.route, s = r.shape, wa = ui.wind.filter((w) => w.km >= s.kC - 1e-6 && w.km <= s.kD + 1e-6);
    if (!wa.length) return t('fl.wind.none');
    const mean = wa.reduce((a, w) => a + w.kt, 0) / wa.length;
    return mean < 0 ? t('fl.wind.head', { kt: AWR.num(Math.max(...wa.map((w) => -w.kt)), 0) }) : t('fl.wind.tail', { kt: AWR.num(Math.max(...wa.map((w) => w.kt)), 0) });
  }

  function drawCursor() {
    if (!ui || !ui.route || !ui.plane || !ui.geo) return;
    const r = ui.route, g = ui.geo, p = r.points[ui.cursor];
    const X = (km) => (km / r.km) * g.W, Y = (fl) => g.BT + (1 - flToM(fl) / M_MAX) * g.PH;
    const fl = altAt(p.km), x = X(p.km), y = Y(fl), q = Math.min(r.km, p.km + 30), o = Math.max(0, p.km - 30);
    const ang = (Math.atan2(Y(altAt(q)) - Y(altAt(o)), X(q) - X(o)) * 180) / Math.PI;
    ui.plane.setAttribute('transform', `translate(${x.toFixed(1)} ${y.toFixed(1)}) rotate(${ang.toFixed(1)})`);
    ui.curLine.setAttribute('x1', x); ui.curLine.setAttribute('x2', x);
    const parts = DRAW.slice().reverse().map((k) => {
      const m = ui.models[k], rows = rowsAsc(m), v = verticalValue(rows, rows.map((rw) => rw.values[ui.cursor]), fl);
      return { k, v: Number.isFinite(v) ? v : null };
    });
    const pos = t('fl.read', { km: AWR.num(p.km, 0), m: AWR.num(m100(fl), 0), fl: String(Math.round(fl)).padStart(3, '0') });
    const w = ui.wind.reduce((best, q2) => (!best || Math.abs(q2.km - p.km) < Math.abs(best.km - p.km) ? q2 : best), null);
    const ground = r.terrain ? t('fl.elev', { m: AWR.num(Math.round(terrainAtKm(r.terrain, p.km)), 0) }) : '';
    ui.readout.replaceChildren(h('b', { class: 'fl-pos', text: pos }),
      ...parts.map((x2) => h('span', { class: 'fl-val', 'data-risk': x2.k }, h('i', { style: `background:${rgb(HUE[x2.k], 1)}` }), `${t('fl.r.' + x2.k)} `, h('b', { text: x2.v === null ? '–' : `${AWR.pct(x2.v, 0)} %` }))),
      w && Math.abs(w.km - p.km) <= Math.max(60, r.step * 3) ? h('span', { class: 'fl-wind', text: `${w.kt >= 0 ? tx('route.tail') : tx('route.head')} ${AWR.num(Math.abs(w.kt), 0)} kt` }) : null,
      ground ? h('span', { class: 'fl-ground muted', text: ground }) : null);
    const svg = ui.plane.ownerSVGElement;
    svg.setAttribute('aria-valuenow', Math.round(p.km));
    svg.setAttribute('aria-valuetext', `${pos}. ${parts.map((x2) => `${t('fl.r.' + x2.k)} ${x2.v === null ? '–' : AWR.pct(x2.v, 0) + ' %'}`).join(', ')}`);
    const map = ui.ctl && ui.ctl.map;
    if (map && map.getSource && map.getSource('route-cur')) map.getSource('route-cur').setData({ type: 'FeatureCollection', features: [{ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: [p.lon, p.lat] } }] });
  }

  function tableTwin() {
    const pts = ui.route.points, every = Math.max(1, Math.round(100 / ui.route.step));
    const risk = UP.ex.lay, model = ui.models[risk], asc = rowsAsc(model).reverse();
    const body = [];
    for (let i = 0; i < pts.length; i += every) body.push(h('tr', {}, h('th', { scope: 'row', text: AWR.num(pts[i].km, 0) }), ...asc.map((r) => h('td', { text: Number.isFinite(r.values[i]) ? AWR.pct(r.values[i], 0) + ' %' : '–' }))));
    const head = h('tr', {}, h('th', { scope: 'col', text: `${tx('route.table_km')} · ${t('risk.' + risk)}` }), ...asc.map((r) => h('th', { scope: 'col', text: UP.levelText(risk, r.level) })));
    return h('details', { class: 'table-view' }, h('summary', { text: t('fl.table') + ' · ' + t('risk.' + risk) }), h('table', {}, h('thead', {}, head), h('tbody', {}, body)));
  }

  function cruiseSelector() {
    return h('div', { class: 'fl-cruise' }, h('span', { class: 'muted', text: t('fl.cruise_level') }),
      h('div', { class: 'segs', role: 'group', 'aria-label': t('fl.cruise_level') }, UP.CRUISE_LEVELS.map((fl) => h('button', { type: 'button', class: 'seg' + (fl === UP.ex.cr ? ' on' : ''), 'aria-pressed': fl === UP.ex.cr ? 'true' : 'false', text: `FL${fl}`, title: AWR.num(m100(fl), 0) + ' m',
        onclick: () => { UP.ex.cr = fl; UP.writeHash(); routeChanged(); } }))));
  }

  function sideCard() {
    const side = h('div', { class: 'fl-sidebox' });
    ui.slots.side = side;
    const key = h('div', { class: 'fl-key' }, DRAW.slice().reverse().map((k) => h('span', {}, h('i', { style: `background:${rgb(HUE[k], 1)}` }), t('risk.' + k))),
      ui.hatched ? h('span', { class: 'fl-hatch-key' }, h('i', { class: 'hs' }), t('fl.hatch')) : null);
    ui.slots.wind = h('p', { class: 'fl-windline' });
    ui.slots.key = key;
    return h('section', { class: 'fl-card-side', 'aria-label': t('fl.side.title') },
      h('div', { class: 'fl-side-head' }, h('h2', { text: t('fl.side.title') }), h('span', { class: 'muted fl-sub', text: t('fl.side.sub') }), cruiseSelector()),
      side, key, ui.slots.wind, h('p', { class: 'fl-exp' }, AWR.expBadge('icing')));
  }

  const heights = () => { const all = heightOptions(ui.models, ui.route, UP.CRUISE_LEVELS.slice().reverse(), AWR.thresholds(), ['turbulence', 'contrails']); return { all, best: bestHeights(all) }; };
  /** «At which height is there less risk?»: one strip per cruise level, coloured where the flight would meet a warning; a click flies there. */
  function paintHeights() {
    const box = ui.slots.body.querySelector('.fl-heights');
    if (!box) return;
    const { all, best } = heights();
    const runs = (cells) => { const out = []; for (const c of cells) { const l = out[out.length - 1]; if (l && l.c === c) l.n += 1; else out.push({ c, n: 1 }); } return out; };
    box.replaceChildren(h('h2', { text: t('fl.h.title') }), h('p', { class: 'muted fl-h-sub', text: !best.length ? t('fl.h.same') : t('fl.h.sub') }),
      h('div', { class: 'fl-h-rows', role: 'group', 'aria-label': t('fl.h.title') }, all.map((o) => {
        const on = o.fl === UP.ex.cr, words = o.gap ? t('fl.h.gap', { risk: t('fl.r.' + o.gap).toLowerCase() }) : t('fl.h.km', { km: AWR.num(Math.round(o.high / 10) * 10, 0) });
        return h('button', { type: 'button', class: 'fl-h' + (on ? ' on' : '') + (best.includes(o.fl) ? ' best' : ''), 'aria-pressed': on ? 'true' : 'false', 'data-fl': String(o.fl),
          onclick: () => { UP.ex.cr = o.fl; UP.writeHash(); routeChanged(); const b = ui.slots.body.querySelector(`.fl-h[data-fl="${o.fl}"]`); if (b) b.focus({ preventScroll: true }); } },
          h('span', { class: 'fl-h-name' }, h('b', { text: `${AWR.num(m100(o.fl), 0)} m` }), h('span', { class: 'muted', text: ` FL${o.fl}` })),
          h('span', { class: 'fl-h-strip', 'aria-hidden': 'true' }, runs(o.cells).map((r) => h('i', { class: 'c-' + r.c, style: `flex:${r.n}` }))),
          h('span', { class: 'fl-h-km' }, best.includes(o.fl) ? h('span', { class: 'fl-h-tag', text: t('fl.h.best') }) : null, h('span', { text: words })));
      })), h('p', { class: 'muted small fl-h-note', text: t('fl.h.note') }));
  }

  function paintSide() {
    if (!ui.slots.side || !ui.slots.side.isConnected) return;
    ui.wind = AWR.wind ? windAlong(AWR.upper(), ui.route, AWR.state.h, UP.ex.cr, Math.max(1, Math.round(60 / ui.route.step))) : [];
    ui.hatched = hatchBands().length > 0;
    const old = ui.slots.key;
    buildSide();
    const key = DRAW.slice().reverse().map((k) => h('span', {}, h('i', { style: `background:${rgb(HUE[k], 1)}` }), t('risk.' + k)));
    if (ui.hatched) key.push(h('span', { class: 'fl-hatch-key' }, h('i', { class: 'hs' }), t('fl.hatch')));
    old.replaceChildren(...key);
    ui.slots.wind.textContent = windSummary();
  }

  // ------------------------------------------------------------------ the map view
  const LAND = '#2c4663', SEA = '#030710', COAST = '#9cc6ee';
  function baseLook(map) {
    const st = map.getStyle();
    if (!st) return;
    const online = !!(st.sources && st.sources.openmaptiles);
    const has = (id) => !!map.getLayer(id), paint = (id, k, v) => { if (has(id)) map.setPaintProperty(id, k, v); };
    const coast = AWR.data['static/coast'], poly = coast && AWR.runwaymark ? AWR.runwaymark.landPolygons(coast, [-20, 25.5, 6, 46]) : null;
    if (online) { // the tiles have the coast of the whole world: our own land (cut at its box) is only for the map without network
      paint('background', 'background-color', LAND);
      paint('water', 'fill-color', SEA);
      for (const id of ['landcover_wood', 'landuse_park']) paint(id, 'fill-color', '#243a52');
      for (const id of ['boundary_country_z0-4', 'boundary_country_z5-']) if (has(id)) { paint(id, 'line-color', '#5f7f9f'); map.setFilter(id, ['all', ['==', ['get', 'admin_level'], 2], ['!=', ['get', 'maritime'], 1]]); } // no borders drawn on the sea
      if (has('boundary_state')) map.setLayoutProperty('boundary_state', 'visibility', 'none');
      for (const l of st.layers) if (l.type === 'symbol') { if (/^place_/.test(l.id) && !/^place_country_/.test(l.id)) map.setLayoutProperty(l.id, 'visibility', 'none'); else if (/^place_/.test(l.id)) { paint(l.id, 'text-color', '#8aa2bb'); paint(l.id, 'text-halo-color', '#0a121c'); } }
    }
    if (online || !poly || map.getSource('own-coast')) return;
    map.addSource('own-coast', { type: 'geojson', data: coast });
    map.addSource('own-land', { type: 'geojson', data: poly });
    map.setPaintProperty('bg', 'background-color', SEA);
    map.addLayer({ id: 'own-land', type: 'fill', source: 'own-land', paint: { 'fill-color': LAND, 'fill-antialias': true } });
    map.addLayer({ id: 'own-coast-line', type: 'line', source: 'own-coast', layout: { 'line-join': 'round' }, paint: { 'line-color': COAST, 'line-width': 1.1, 'line-opacity': 0.75 } });
  }

  const routeGeo = () => ({ type: 'FeatureCollection', features: ui.route ? [{ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: ui.route.points.map((p) => [p.lon, p.lat]) } }] : [] });

  function addRouteLayers(map) {
    baseLook(map);
    if (map.getSource('route')) return;
    map.addSource('route', { type: 'geojson', data: routeGeo() });
    map.addLayer({ id: 'route-halo', type: 'line', source: 'route', paint: { 'line-color': '#0b1118', 'line-width': 6 } });
    map.addLayer({ id: 'route-line', type: 'line', source: 'route', paint: { 'line-color': '#ffffff', 'line-width': 2.6 } });
  }

  function placeMarkers() {
    const map = ui.ctl && ui.ctl.map;
    if (!map || !root.maplibregl) return;
    (ui.markers || []).forEach((m) => m.remove());
    ui.markers = [[UP.ex.from, ui.route.a], [UP.ex.to, ui.route.b]].map(([icao, c]) => new root.maplibregl.Marker({ element: h('div', { class: 'up-mk', text: city(icao) }) }).setLngLat([c.lon, c.lat]).addTo(map));
  }

  function mapCard() {
    const mapEl = h('div', { class: 'map fl-map', role: 'region', 'aria-label': t('a11y.map') });
    const head = h('div', { class: 'up-head fl-maphead' });
    ui.slots.maphead = head;
    const paintHead = () => head.replaceChildren(...UP.layerControls(AWR.upper(), { simple: true, groupLabel: t('enroute.layer') }, (what) => { if (what === 'risk' || what === 'level') paintHead(); ui.ctl && ui.ctl.update(); }));
    paintHead();
    const card = h('section', { class: 'fl-card-map' }, h('div', { class: 'fl-side-head' }, h('h2', { text: t('fl.map.title') })), head, h('div', { class: 'up-mapbox' }, mapEl, AWR.attribution()), UP.legend({ noBadge: true }));
    ui.pendingMap = mapEl;
    return card;
  }

  function startMap() {
    if (!ui.pendingMap) return;
    const el = ui.pendingMap;
    ui.pendingMap = null;
    ui.ctl = UP.overlayMap(el, { center: [-6, 36], zoom: 4.2, cfg: () => Object.assign(UP.viewModel(), { windOn: false, windField: null }), onStyle: addRouteLayers });
    const map = ui.ctl.map;
    if (!map) return;
    const lons = ui.route.points.map((p) => p.lon), lats = ui.route.points.map((p) => p.lat);
    map.fitBounds([[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]], { padding: 60, duration: 0, maxZoom: 5.4 });
    placeMarkers();
  }

  // ------------------------------------------------------------------ the screen
  const dayText = () => {
    const up = AWR.upper(), d = new Date(Date.parse(up.init_time) + AWR.state.h * 3600000);
    const day = new Intl.DateTimeFormat(AWR.state.lang === 'es' ? 'es-ES' : 'en-GB', { weekday: 'long', day: 'numeric', month: 'long', timeZone: 'UTC' }).format(d);
    return `${day}, ${String(d.getUTCHours()).padStart(2, '0')} h UTC`;
  };

  function sel(id, key) {
    const s = h('select', { id, 'aria-label': t(key === 'from' ? 'route.from' : 'route.to') }, AWR.AIRPORTS.map((i) => h('option', { value: i, text: apLabel(i), selected: i === UP.ex[key] ? true : null })));
    s.value = UP.ex[key];
    s.addEventListener('change', () => { UP.ex[key] = s.value; UP.writeHash(); routeChanged(); });
    return s;
  }

  function paintHead() {
    const r = ui.route, map = AWR.state.part === 'map';
    const swap = h('button', { type: 'button', class: 'fl-swap', 'aria-label': tx('route.swap'), title: tx('route.swap'), text: '⇄', onclick: () => { const a = UP.ex.from; UP.ex.from = UP.ex.to; UP.ex.to = a; UP.writeHash(); routeChanged(); } });
    ui.slots.head.replaceChildren(h('div', { class: 'fl-title' }, sel('route-from', 'from'), swap, sel('route-to', 'to')),
      r ? h('span', { class: 'fl-when', text: `${dayText()} · ${t('route.distance', { km: AWR.num(r.km, 0) })}` }) : null,
      h('button', { type: 'button', class: 'fl-viewbtn secondary', text: map ? t('fl.view_side') : t('fl.view_map'), onclick: () => AWR.setState({ part: map ? null : 'map' }, true) }));
  }

  function paintBody() {
    if (ui.ctl && ui.ctl.destroy) ui.ctl.destroy();
    ui.ctl = null; ui.slots.side = null;
    if (!ui.route) { ui.slots.body.replaceChildren(h('p', { class: 'up-status', role: 'status', text: t('route.same') })); return; }
    const map = AWR.state.part === 'map';
    ui.view = map ? 'map' : 'side';
    ui.hatched = false;
    ui.slots.body.replaceChildren(map ? mapCard() : sideCard(), map ? null : h('section', { class: 'fl-heights card-like' }), h('div', { class: 'fl-more' }, UP.notes('route'), h('div', { class: 'fl-table' }), map ? null : AWR.attribution()));
    if (map) startMap(); else { paintSide(); paintHeights(); ui.slots.body.querySelector('.fl-table').replaceChildren(tableTwin()); }
  }

  function routeChanged() {
    ui.route = computeRoute();
    ui.cursor = ui.route ? Math.floor(ui.route.points.length / 2) : 0;
    paintHead();
    if (!ui.route) { ui.slots.cards.replaceChildren(); paintBody(); return; }
    ui.models = models(); ui.legs = legValues(ui.models, ui.route, UP.ex.cr, altAt);
    paintCards();
    paintBody();
  }

  function hourChanged() {
    if (!ui.route) return;
    ui.models = models(); ui.legs = legValues(ui.models, ui.route, UP.ex.cr, altAt);
    paintHead(); paintCards();
    if (ui.view === 'side') { paintSide(); paintHeights(); ui.slots.body.querySelector('.fl-table').replaceChildren(tableTwin()); } else ui.ctl && ui.ctl.update();
  }

  function build() {
    const slots = { head: h('div', { class: 'fl-head' }), cards: h('div', { class: 'fl-cards', role: 'group', 'aria-label': tx('ph.strip') }), body: h('div', { class: 'fl-body' }) };
    ui.slots = slots;
    ui.host.replaceChildren(h('div', { class: 'fl' }, slots.head, slots.cards, slots.body));
    routeChanged();
    if (AWR.motion && AWR.motion.enter) AWR.motion.enter([slots.cards], { y: 6 });
  }

  function message(host, text) { host.replaceChildren(h('div', { class: 'up' }, h('p', { class: 'up-status', role: 'status', text }), UP.notes('route'))); }

  let onResize = null, lastW = 0, timer = null;
  AWR.registerScreen('flight', {
    render(view) {
      UP.begin('flight');
      ui = { host: view, gen: (ui ? ui.gen : 0) + 1, ctl: null, slots: null, route: null, markers: [], cursor: 0, view: 'side' };
      const gen = ui.gen, meta = AWR.meta();
      if (meta && meta.files && meta.files.upper === null) { message(view, tx('up.no_upper')); return; }
      const go = () => AWR.tryLoad('static/terrain').then(() => { if (ui && ui.gen === gen) build(); });
      if (AWR.upper()) go(); else { view.replaceChildren(h('p', { class: 'loading', text: t('app.loading') })); AWR.load('days/' + AWR.state.day + '/upper').then(go, () => { if (ui && ui.gen === gen) message(view, tx('up.no_upper')); }); }
      lastW = 0;
      onResize = () => { clearTimeout(timer); timer = setTimeout(() => { const el = ui && ui.slots && ui.slots.side; if (el && el.isConnected && Math.abs(el.clientWidth - lastW) > 2 && ui.view === 'side') { lastW = el.clientWidth; paintSide(); } }, 150); };
      root.addEventListener('resize', onResize);
    },
    update(view, changed) {
      if (!ui || !ui.slots) return;
      if (changed.includes('part')) { paintHead(); paintBody(); return; }
      if (changed.some((k) => k === 'h' || k === 'model')) hourChanged();
    },
    destroy() {
      if (ui && ui.ctl && ui.ctl.destroy) ui.ctl.destroy();
      if (onResize) root.removeEventListener('resize', onResize);
      UP.end('flight');
      ui = null;
    },
  });
})(typeof window !== 'undefined' ? window : globalThis);
