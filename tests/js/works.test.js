'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const W = require(path.join(__dirname, '..', '..', 'awr', 'panel', 'web', 'js', 'works.js'));

test('bar classes and labels follow the presentation thresholds', () => {
  assert.deepEqual([0.05, 0.1, 0.39, 0.4, null].map(W.barClass), ['g', 'a', 'a', 'r', 'n']);
  assert.deepEqual([0.999, 0.004, 0.754].map(W.pLabel), ['>99', '<1', '75']);
});

test('the figures against the raw forecasts: model B where the cell has arms, the interval decides', () => {
  const cell = (pct, lo) => ({ available: true, by_arm: { A0: { pct_less_error: -50, ci: [-60, -40] }, B: { pct_less_error: pct, ci: [lo, pct + 5] } } });
  const cells = {
    'LEMD|wind': { available: true, vs_raw: { pct_less_error: 30, ci: [27, 32], period: '2022-2026' } },
    'LEMG|wind': { available: true, vs_raw: { pct_less_error: 16, ci: [14, 19], period: '2021-2026' } },
    'LEBL|wind': cell(22, 19), 'LEPA|wind': cell(5, -2), 'GCLP|wind': { available: false },
  };
  const f = W.rawFigures(cells, ['LEMD', 'LEMG', 'LEBL', 'LEPA', 'GCLP', 'LEAL']);
  assert.deepEqual(f, { madrid: 30, malaga: 16, madridPeriod: '2022-2026', malagaPeriod: '2021-2026', notClear: 2, total: 5 }); // LEPA straddles zero, GCLP has no comparison; LEAL has no cell
});
