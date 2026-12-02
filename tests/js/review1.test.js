// Phase 7 panel: the pure half of the fixes of the independent review (pass 1).  Run: node --test tests/js/review1.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const JS = path.resolve(__dirname, '..', '..', 'awr', 'panel', 'web', 'js');
require(path.join(JS, 'core.js'));
require(path.join(JS, 'wind.js'));
const UP = require(path.join(JS, 'enroute.js'));

test('the probe names the lead of the layer it reads: the slider hour only where two leads are blended in time', () => {
  // 24 and 36 h are 12 h apart: no blending, the nearest lead within 3 h is read as it is
  assert.equal(UP.probeLead({ field: { lead: 24, leads: [24, 24] }, h: 27 }), 24);
  assert.equal(UP.probeLead({ field: { lead: 36, leads: [36, 36] }, h: 34 }), 36);
  // 24 and 30 h are 6 h apart: blended, the value is the one of the slider hour
  assert.equal(UP.probeLead({ field: { lead: 24, leads: [24, 30] }, h: 27 }), 27);
  assert.equal(UP.probeLead({ field: null, h: 27 }), 27);
});
