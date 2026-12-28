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

test('no optional piece reaches replaceChildren or append, which would write the word «null»', () => {
  const fs = require('node:fs'), path = require('node:path'), dir = path.resolve(__dirname, '..', '..', 'awr', 'panel', 'web', 'js'), bad = [];
  for (const f of fs.readdirSync(dir).filter((x) => x.endsWith('.js'))) {
    const s = fs.readFileSync(path.join(dir, f), 'utf8');
    for (const m of s.matchAll(/\.(replaceChildren|append)\(/g)) {
      let depth = 1, top = '';
      for (let i = m.index + m[0].length; depth && i < s.length; i++) { if (')]}'.includes(s[i])) depth -= 1; else if (depth === 1) top += s[i]; if ('([{'.includes(s[i])) depth += 1; }
      if (/\bnull\b|&&/.test(top)) bad.push(`${f}:${s.slice(0, m.index).split('\n').length}`);
    }
  }
  assert.deepEqual(bad, []);
});
