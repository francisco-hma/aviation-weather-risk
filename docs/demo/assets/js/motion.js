/* Phase 7 panel, task T10 (redesign): the motion of the panel, with GSAP 3.13 (vendored, assets/vendor/gsap.min.js).
 *
 * Motion says what changed and nothing else: a short staggered entrance of the cells when a screen opens, numbers that count to their new
 * value when the slider moves, a soft entrance of the airport sheet.  150-420 ms, exponential ease-out, transform and opacity only.
 * Hover and focus are CSS (app.css).  With ``prefers-reduced-motion`` (or without GSAP) every function is a no-op: nothing is ever
 * left hidden, because the entrances use ``from`` tweens that end in the real state and ``clearProps``.
 */
(function (root) {
  'use strict';
  const AWR = root.AWR;
  if (!AWR || typeof document === 'undefined') return;
  const g = root.gsap;
  const reduced = () => !!(root.matchMedia && root.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const on = () => !!g && !reduced();
  const EASE = 'expo.out'; // the same curve as --ease-out in app.css
  const DUR = { fast: 0.18, base: 0.32, slow: 0.5 };

  const M = AWR.motion = {
    enabled: on,
    /** Staggered entrance of ``els`` (cells, panels): 6 px up and in, 14 ms apart, never more than 0.6 s in total. */
    enter(els, opts) {
      const list = Array.from(els || []).filter(Boolean);
      if (!on() || !list.length) return;
      const o = opts || {};
      g.killTweensOf(list);
      list.forEach((e) => { e.style.transition = 'none'; }); // CSS transitions of hover must not fight the tween
      // Never hidden: the start is a pale, offset version of the final state (not ``visibility: hidden``), so a frozen clock (a capture with
      // virtual time, a slow requestAnimationFrame) still shows every cell; and a timer clears the tween's marks whatever happens to it.
      const done = () => { g.killTweensOf(list); list.forEach((e) => { e.style.removeProperty('opacity'); e.style.removeProperty('transform'); e.style.removeProperty('transition'); e.style.removeProperty('visibility'); }); };
      g.from(list, { opacity: 0.35, y: o.y === undefined ? 6 : o.y, scale: o.scale === undefined ? 1 : o.scale, duration: o.duration || DUR.base, ease: EASE, stagger: { amount: Math.min(o.amount || 0.45, 0.6) }, delay: o.delay || 0, clearProps: 'opacity,visibility,transform,transition' });
      setTimeout(done, 1500 + (o.delay || 0) * 1000);
    },
    /** A number that counts from ``from`` to ``to`` (fractions); ``format(v)`` writes it.  Falls back to writing the end value. */
    count(el, from, to, format) {
      if (!el) return;
      if (!on() || from === null || from === undefined || to === null || to === undefined || from === to) { el.textContent = format(to); return; }
      const o = { v: from };
      g.killTweensOf(o);
      el.textContent = format(from);
      g.to(o, { v: to, duration: DUR.base, ease: 'power3.out', onUpdate: () => { el.textContent = format(o.v); }, onComplete: () => { el.textContent = format(to); } });
    },
    /** A brief settle of an element whose content changed (the slider moved): 60 % to 100 % opacity. */
    settle(els) {
      if (!on()) return;
      const list = Array.from(els || []).filter(Boolean);
      if (!list.length) return;
      g.fromTo(list, { opacity: 0.55 }, { opacity: 1, duration: DUR.fast, ease: 'power2.out', overwrite: 'auto', clearProps: 'opacity' });
    },
    duration: DUR,
  };
})(typeof window !== 'undefined' ? window : globalThis);
