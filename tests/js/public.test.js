// Public copies (<html data-public> and <html data-static>): one helper answers "is this a public copy?"; the tabs, the opening hour, the model
// on opening and the names of the airports follow it.  Run: node --test tests/js/public.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const CORE = path.resolve(__dirname, '..', '..', 'awr', 'panel', 'web', 'js', 'core.js');
const load = (attrs) => {
  delete require.cache[CORE];
  delete globalThis.AWR;
  if (attrs) {
    // enough of a browser for core.js to load all the way: the page flags are read from <html> at load time
    global.document = { documentElement: { getAttribute: (k) => (k in attrs ? attrs[k] : null) }, addEventListener() {}, getElementById: () => null, querySelector: () => null, querySelectorAll: () => [] };
    global.window = globalThis;
    global.addEventListener = () => {};
    global.matchMedia = () => ({ matches: false });
  } else {
    delete global.document; delete global.window; delete global.addEventListener; delete global.matchMedia;
  }
  const exported = require(CORE);
  return attrs ? globalThis.AWR : exported; // in a browser core.js puts AWR on the window; without one it exports it
};
const TABS = 'summary,airport,enroute,route,verification,how';

test('the live panel is not a public copy: every tab, +24 h on opening, the default arm of the data', () => {
  const AWR = load(null);
  assert.equal(AWR.publicCopy(), null);
  assert.equal(AWR.staticDay(), null);
  assert.equal(AWR.SCREENS.length, 9);
  assert.equal(AWR.DEFAULTS.h, 24);
  assert.equal(AWR.shownArm({ default_arm: 'A0', arms: ['A0', 'B', 'C'] }), 'A0');
  assert.equal(AWR.nameCodes('LEBL in fog'), 'LEBL in fog');
});

for (const [attr, mode] of [['data-public', 'public'], ['data-static', 'static']]) {
  test(`${attr}: one helper, the listed tabs only, +36 h on opening and model B`, () => {
    const AWR = load({ [attr]: '2026-12-28', 'data-tabs': TABS });
    assert.deepEqual(AWR.publicCopy(), { mode, date: '2026-12-28' });
    assert.equal(AWR.staticDay(), mode === 'static' ? '2026-12-28' : null); // the saved-example wording only
    assert.deepEqual(AWR.SCREENS, TABS.split(','));
    assert.equal(AWR.DEFAULTS.h, 36);
    assert.equal(AWR.parseHash('').h, 36);
    assert.equal(AWR.parseHash('#h=24').h, 24);
    assert.equal(AWR.formatHash(AWR.parseHash('')), ''); // the opening hour is the default: no # needed
    for (const gone of ['nowcast', 'history', 'scoreboard']) assert.equal(AWR.parseHash(`#s=${gone}`).screen, 'summary'); // a link to a tab that is not there opens the summary
    assert.equal(AWR.parseHash('#s=airport').screen, 'airport');
    assert.equal(AWR.shownArm({ default_arm: 'A0', arms: ['A0', 'B', 'C'] }), 'B');
    assert.equal(AWR.shownArm({ default_arm: 'C', arms: ['A0', 'B', 'C'] }), 'C'); // a cell that opens on climatology keeps it
  });
}

test('a flag that is not a date is no flag, and a missing data-tabs keeps every tab', () => {
  assert.equal(load({ 'data-public': 'yesterday' }).publicCopy(), null);
  assert.equal(load({ 'data-public': '2026-12-28' }).SCREENS.length, 9);
});

test('city first, then the code, wherever an airport is named inside a sentence (public copies only)', () => {
  const AWR = load({ 'data-public': '2026-12-28', 'data-tabs': TABS });
  AWR.data['static/airports'] = { airports: { LEBL: { name: 'Barcelona-El Prat' }, LEPA: { name: 'Palma de Mallorca' }, LEMD: { name: 'Madrid-Barajas' } } };
  assert.equal(AWR.cityOf('LEBL'), 'Barcelona');
  assert.equal(AWR.cityOf('LEPA'), 'Palma');
  assert.equal(AWR.nameCodes('LEMD in fog and LEBL, LEPA'), 'Madrid (LEMD) in fog and Barcelona (LEBL), Palma (LEPA)');
  assert.equal(AWR.nameCodes('Madrid (LEMD) stays'), 'Madrid (LEMD) stays'); // not named twice
  assert.equal(AWR.nameCodes('ICAO XXXX'), 'ICAO XXXX');
  assert.equal(AWR.apOption('LEBL'), 'Barcelona-El Prat · LEBL'); // lists: the name first
  const live = load(null);
  live.data['static/airports'] = AWR.data['static/airports'];
  assert.equal(live.apOption('LEBL'), 'LEBL · Barcelona-El Prat'); // the live panel: the code first, as ever
});
