/* Phase 7 panel, task T11: the two map layers of the upper air, reusable on any MapLibre map of the panel.
 *
 *   const zones = AWR.zoneLayer(map, { upper, risk: 'icing', level: 100, h: 24, opacity: 85, day: '20261215' });
 *   zones.setHour(36);  zones.setLevel(140);  zones.setLevel(300, 'turbulence');  zones.setOpacity(60);  zones.remove();
 *
 *   const wind = AWR.windLayer(map, { upper, fl: 300, h: 24 });
 *   wind.setHour(36);  wind.setLevel(340);  wind.setLevel(null) (stops it);  wind.remove();
 *
 * ``upper`` is the object of ``days/D/upper`` (``AWR.upper()``); ``h`` the slider hour; ``level`` a level of the file (a flight level, or hPa for
 * contrails); ``fl`` a flight level.  Both layers work before or after the style has loaded (and again after the offline fallback replaces
 * it), draw under the labels of the base map, and never extrapolate: an hour or a level without a field draws nothing.
 *   - ``zoneLayer``: soft translucent zones with thin contours at 10 % and 40 %, a GSAP cross-fade when the hour or the level changes, hatched
 *     where the lead is outside the verified range.  ``before`` is the id of the layer to draw under (default: the first label).
 *     Also ``set({risk, level, h, opacity})`` to change several at once and ``field()`` for the field now shown.
 *   - ``windLayer``: moving particles (wind.js) over the mean ensemble wind of that flight level; nothing below FL240 (``hasWind`` is false);
 *     with ``prefers-reduced-motion`` wind barbs instead.  The edge of the domain fades out.
 * The en-route screen is built on these two (``AWR.up.overlayMap``).  Needs enroute.js and wind.js; browser only.
 */
(function (root) {
  'use strict';
  const AWR = root.AWR;
  if (!AWR || typeof document === 'undefined') return;
  const UP = AWR.up;

  const g = () => root.gsap;
  const motion = () => !!g() && !(root.matchMedia && root.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const BLANK = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==';
  const EMPTY = { type: 'FeatureCollection', features: [] };
  const SIDES = ['a', 'b'];
  let serial = 0;

  // ------------------------------------------------------------------ caches shared by every zone layer
  const imageCache = new Map(), isoCache = new Map();
  const lru = (m, max) => { if (m.size > max) m.delete(m.keys().next().value); };
  function zoneUrl(key, build) {
    if (imageCache.has(key)) return imageCache.get(key);
    const px = build();
    const cv = document.createElement('canvas');
    cv.width = px.width; cv.height = px.height;
    cv.getContext('2d').putImageData(new ImageData(px.data, px.width, px.height), 0, 0);
    const url = cv.toDataURL('image/png');
    imageCache.set(key, url); lru(imageCache, 80);
    return url;
  }
  function isoData(key, build) {
    if (!isoCache.has(key)) { isoCache.set(key, build()); lru(isoCache, 80); }
    return isoCache.get(key);
  }

  // ================================================================== the soft zones
  AWR.zoneLayer = function (map, opts) {
    const o = Object.assign({ risk: 'icing', level: null, h: 24, opacity: 85, day: '', upper: null, before: null, profile: '' }, opts);
    const id = 'zl' + (++serial);
    const st = { front: null, tween: null, key: null, dead: false, field: null };
    const lay = (kind, s) => `${id}-${kind}-${s}`;

    function ensure() {
      if (st.dead || !map.getStyle() || map.getSource(lay('img', 'a'))) return;
      st.key = null; st.front = null; st.tween = null;
      const coords = UP.imageCoordinates(o.upper.domain);
      const layers = map.getStyle().layers || [];
      // the road, rail and building layers of the base map are noise under the colours at this scale
      for (const l of layers) if (l.type !== 'symbol' && /(road|bridge|tunnel|rail|aeroway|building|path|highway|transit)/i.test(l.id) && map.getLayoutProperty(l.id, 'visibility') !== 'none') map.setLayoutProperty(l.id, 'visibility', 'none');
      const before = o.before || (layers.find((l) => l.type === 'symbol') || {}).id;
      for (const s of SIDES) {
        map.addSource(lay('img', s), { type: 'image', url: BLANK, coordinates: coords });
        map.addLayer({ id: lay('img', s), type: 'raster', source: lay('img', s), paint: { 'raster-opacity': 0, 'raster-resampling': 'linear', 'raster-fade-duration': 0 } }, before);
        map.addSource(lay('iso', s), { type: 'geojson', data: EMPTY });
        map.addLayer({ id: lay('isoc', s), type: 'line', source: lay('iso', s), layout: { 'line-join': 'round' }, paint: { 'line-color': UP.cssVar('bg', '#0b1118'), 'line-width': ['case', ['>=', ['get', 'lv'], 0.3], 3.4, 2.6], 'line-opacity': 0 } }, before);
        map.addLayer({ id: lay('isol', s), type: 'line', source: lay('iso', s), layout: { 'line-join': 'round' }, paint: { 'line-color': UP.cssVar('text', '#e6edf3'), 'line-width': ['case', ['>=', ['get', 'lv'], 0.3], 1.7, 1], 'line-opacity': 0 } }, before);
      }
      draw(true);
    }
    const setSide = (s, t) => {
      if (st.dead || !map.getLayer(lay('img', s))) return;
      map.setPaintProperty(lay('img', s), 'raster-opacity', t * (o.opacity / 100));
      map.setPaintProperty(lay('isoc', s), 'line-opacity', t * 0.55);
      map.setPaintProperty(lay('isol', s), 'line-opacity', t * 0.9);
    };

    /** Show the field of the current risk, level and hour: write it to the hidden side and cross-fade (or switch at once without motion). */
    function draw(force) {
      if (st.dead || !map.getSource(lay('img', 'a'))) return;
      const f = o.level === null || o.level === undefined ? null : UP.fieldAt(o.upper, o.risk, o.level, o.h);
      st.field = f;
      const key = f ? [o.day, f.key, f.hatched ? 1 : 0, o.profile || ''].join('|') : null;
      if (key === st.key && !force) { if (st.front && !st.tween) setSide(st.front, 1); return; }
      st.key = key;
      if (st.tween) { st.tween.progress(1).kill(); st.tween = null; }
      const front = st.front, back = front === 'a' ? 'b' : 'a';
      if (f) {
        const url = zoneUrl(key, () => UP.renderSoft(f.grid, f.domain, UP.stops(), f.hatched, undefined, o.profile));
        map.getSource(lay('img', back)).updateImage({ url, coordinates: UP.imageCoordinates(f.domain) });
        map.getSource(lay('iso', back)).setData(isoData(key, () => UP.isoGeo(f.grid, f.domain, o.profile === 'danger' ? [UP.BANDS[1]] : UP.BANDS)));
        setSide(back, 0);
      }
      const target = f ? back : null;
      st.front = target;
      if (!motion()) { if (front) setSide(front, 0); if (target) setSide(target, 1); return; }
      const m = { t: 0 };
      st.tween = g().to(m, {
        t: 1, duration: 0.5, ease: 'power2.inOut',
        onUpdate: () => { if (front) setSide(front, 1 - m.t); if (target) setSide(target, m.t); },
        onComplete: () => { if (front) setSide(front, 0); if (target) setSide(target, 1); st.tween = null; },
      });
    }

    const onStyle = () => ensure();
    map.on('style.load', onStyle);
    if (map.isStyleLoaded()) ensure(); else map.once('load', ensure);

    return {
      setHour(h) { o.h = h; draw(); },
      setLevel(level, risk) { o.level = level; if (risk) o.risk = risk; draw(); },
      setOpacity(p) { o.opacity = p; if (st.front && !st.tween) setSide(st.front, 1); },
      set(patch) { Object.assign(o, patch); draw(); if (patch && patch.opacity !== undefined && st.front && !st.tween) setSide(st.front, 1); },
      ensure,
      field: () => st.field,
      remove() {
        if (st.dead) return;
        st.dead = true;
        if (st.tween) st.tween.kill();
        map.off('style.load', onStyle);
        try {
          for (const s of SIDES) {
            for (const k of ['img', 'isoc', 'isol']) if (map.getLayer(lay(k, s))) map.removeLayer(lay(k, s));
            for (const k of ['img', 'iso']) if (map.getSource(lay(k, s))) map.removeSource(lay(k, s));
          }
        } catch (e) { /* the map is already gone */ }
      },
    };
  };

  // ================================================================== the moving wind
  function barbImage(kt) {
    const L = 20, pad = 8, size = 2 * (L + pad) * 2; // pixelRatio 2
    const c = document.createElement('canvas');
    c.width = c.height = size;
    const ctx = c.getContext('2d');
    ctx.scale(2, 2);
    ctx.translate(L + pad, L + pad);
    const p = AWR.barbPath(kt, L, 9, 4);
    ctx.lineJoin = 'round'; ctx.lineCap = 'round';
    const draw = (stroke, width) => {
      ctx.strokeStyle = stroke; ctx.fillStyle = stroke; ctx.lineWidth = width;
      if (p.calm) ctx.stroke(new Path2D(p.calm));
      else {
        ctx.stroke(new Path2D(p.staff));
        if (p.feathers) ctx.stroke(new Path2D(p.feathers));
        if (p.pennants) ctx.fill(new Path2D(p.pennants));
      }
    };
    draw(UP.cssVar('bg', '#0b1118'), 3.4); draw(UP.cssVar('text', '#e6edf3'), 1.4);
    return ctx.getImageData(0, 0, size, size);
  }
  const BARB_MAX = 150;

  AWR.windLayer = function (map, opts) {
    const o = Object.assign({ fl: null, h: 24, upper: null, color: null, ramp: null, tau: 0 }, opts);
    const id = 'wl' + (++serial);
    const st = { engine: null, dead: false, field: null };
    const reduced = () => !!(AWR.wind && AWR.wind.reduced && AWR.wind.reduced());

    function ensureBarbs() {
      if (st.dead || !map.getStyle() || map.getSource(id + '-barb')) return;
      for (let kt = 0; kt <= BARB_MAX; kt += 5) if (!map.hasImage('up-barb-' + kt)) map.addImage('up-barb-' + kt, barbImage(kt), { pixelRatio: 2 });
      map.addSource(id + '-barb', { type: 'geojson', data: EMPTY });
      map.addLayer({ id: id + '-barb', type: 'symbol', source: id + '-barb', layout: { 'icon-image': ['get', 'img'], 'icon-rotate': ['get', 'dir'], 'icon-rotation-alignment': 'map', 'icon-allow-overlap': true, 'icon-anchor': 'center' } });
      apply();
    }

    function apply() {
      if (st.dead) return;
      const f = o.fl === null || o.fl === undefined ? null : AWR.wind.fieldAt(o.upper, o.fl, o.h);
      st.field = f;
      if (reduced()) { // reduced motion: barbs every 2 degrees, no animation
        if (!map.getSource(id + '-barb')) return;
        const feats = [];
        if (f) for (const p of UP.barbPoints(f.domain, f.u, f.v, 4)) feats.push({ type: 'Feature', properties: { dir: p.dir, img: 'up-barb-' + Math.min(BARB_MAX, Math.round(p.kt / 5) * 5) }, geometry: { type: 'Point', coordinates: [p.lon, p.lat] } });
        map.getSource(id + '-barb').setData({ type: 'FeatureCollection', features: feats });
        return;
      }
      if (!st.engine) st.engine = AWR.wind.attach(map, { color: o.color || UP.cssVar('text', '#e6edf3'), ramp: o.ramp || null, tau: o.tau || 0 });
      st.engine.setField(f, true);
    }

    const onStyle = () => { if (reduced()) ensureBarbs(); };
    map.on('style.load', onStyle);
    if (reduced()) { if (map.isStyleLoaded()) ensureBarbs(); else map.once('load', ensureBarbs); }
    apply();

    return {
      setHour(h) { o.h = h; apply(); },
      /** A flight level (or ``null`` to stop); a level the file has no wind for (below FL240) draws nothing. */
      setLevel(fl) { o.fl = fl; apply(); },
      set(patch) { Object.assign(o, patch); apply(); },
      get hasWind() { return !!st.field; },
      field: () => st.field,
      remove() {
        if (st.dead) return;
        st.dead = true;
        if (st.engine) st.engine.destroy();
        map.off('style.load', onStyle);
        try { if (map.getLayer(id + '-barb')) map.removeLayer(id + '-barb'); if (map.getSource(id + '-barb')) map.removeSource(id + '-barb'); } catch (e) { /* gone */ }
      },
    };
  };
})(typeof window !== 'undefined' ? window : globalThis);
