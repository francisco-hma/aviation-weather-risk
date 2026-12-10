// Phase 7 panel, task T12: tests of the pure half of web/js/{history,score,verification}.js and of the model switch.
// Run: node --test tests/js/switches.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..', '..');
const JS = path.join(ROOT, 'awr', 'panel', 'web', 'js');
const AWR = require(path.join(JS, 'core.js'));
const history = require(path.join(JS, 'history.js'));
const score = require(path.join(JS, 'score.js'));
const verification = require(path.join(JS, 'verification.js'));
const POSTHOC = JSON.parse(fs.readFileSync(path.join(ROOT, 'awr', 'panel', 'data', 'posthoc.json'), 'utf8'));
const SEALS_PATH = path.join(ROOT, 'results', 'phase7', 'panel', 'seals.json');
const haveSeals = fs.existsSync(SEALS_PATH);
const SEALS = haveSeals ? JSON.parse(fs.readFileSync(SEALS_PATH, 'utf8')) : null;
const servedByRule = (id) => SEALS.switch.cells.find((c) => c.cell === id).served_by_rule;
const real = { skip: haveSeals ? false : 'results/phase7/panel/seals.json is not there' };

// ---------------------------------------------------------------- the switch of the model: where it is, what it shows, what survives a reload
test('the switch exists in every airport and risk of the seals file, with the arms A0, B and the reference C', real, () => {
  assert.ok(SEALS.switch, 'seals.json has no switch block: run scripts/phase7_panel_inputs.py seals');
  const cells = SEALS.switch.cells;
  assert.ok(cells.length >= 20);
  for (const c of cells) {
    const arms = c.options.map((o) => o.arm).sort();
    assert.deepEqual(arms, ['A0', 'B', 'C'], c.cell);
    assert.equal(c.options.find((o) => o.arm === 'C').label_key, null, 'climatology has no seal');
    for (const o of c.options.filter((x) => x.arm !== 'C')) assert.ok(o.label_key, `${c.cell} ${o.arm} has a seal`);
  }
  const airports = new Set(cells.map((c) => c.zone));
  assert.equal(airports.size, 12, 'all 12 airports have the switch (P4)');
});

test('the default differs from the frozen rule only in the cells of the declared table (fog; wind follows the sealed rule)', real, () => {
  const declared = POSTHOC.cells.filter((c) => c.default_arm !== servedByRule(c.cell)).map((c) => c.cell).sort();
  assert.deepEqual(AWR.switches.differing(SEALS), declared);
  assert.ok(declared.every((id) => id.endsWith('|fog')), 'no wind cell differs from the sealed rule since 2026-12-10');
  assert.deepEqual(declared, ['LEMD|fog', 'LEMG|fog'], 'fog: only the two documented cells (E-6 at LEMG, LEMD left as it was) differ from the sealed rule');
  // the table is the only source of a different default; none is a post-hoc amendment now, and E-3 stays in the history of its two cells
  for (const id of declared) assert.equal(AWR.switches.row(SEALS, ...id.split('|')).posthoc.post_hoc, false, id); // GCLP fog (C, decided knowing the test) is history since 2026-12-10
  // wind: the default of every entry is the arm served.json serves (read from the seals file, which is built from it)
  for (const c of POSTHOC.cells.filter((x) => x.cell.endsWith('|wind'))) assert.equal(c.default_arm, servedByRule(c.cell), c.cell);
  for (const id of ['GCLP|wind', 'GCXO|wind']) {
    const old = AWR.switches.row(SEALS, ...id.split('|')).superseded;
    assert.deepEqual(old.map((o) => [o.amendment, o.status, o.superseded_by]).sort(), [['E-3', 'superseded', 'latest_model'], ['latest_model', 'superseded', 'frozen_rule_default']]);
  }
  assert.equal(POSTHOC.superseded.filter((c) => c.amendment === 'E-3').length, 2);
  for (const c of POSTHOC.cells) assert.equal(AWR.switches.row(SEALS, ...c.cell.split('|')).default_arm, c.default_arm, c.cell);
});

test('the arm shown follows the switch: the arm of the sealed rule by default in wind, the alternative on one click', real, () => {
  const gclp = AWR.switches.row(SEALS, 'GCLP', 'wind');
  assert.equal(AWR.switches.shownArm(gclp, 'default'), 'A0'); // decision of Francisco, 2026-12-10: the frozen rule serves A0 here
  assert.equal(AWR.switches.shownArm(gclp, 'new'), 'B');
  const lebl = AWR.switches.row(SEALS, 'LEBL', 'wind');
  assert.equal(lebl.served_by_rule, 'A0');
  assert.equal(AWR.switches.shownArm(lebl, 'default'), 'A0');
  const lepa = AWR.switches.row(SEALS, 'LEPA', 'wind');
  assert.equal(lepa.served_by_rule, 'B');
  assert.equal(AWR.switches.shownArm(lepa, 'default'), 'B');
  const lemd = AWR.switches.row(SEALS, 'LEMD', 'fog'); // LEMD fog: left as it was (B), the rule serves A0 but its A0 evidence is the LVP event
  assert.equal(AWR.switches.shownArm(lemd, 'default'), 'B');
  const gcFog = AWR.switches.row(SEALS, 'GCLP', 'fog'); // fog follows the sealed rule too: A0 (served), not climatology
  assert.equal(AWR.switches.shownArm(gcFog, 'default'), 'A0');
  assert.equal(AWR.switches.shownArm(AWR.switches.row(SEALS, 'GCXO', 'fog'), 'default'), 'B'); // the rule serves B at GCXO
  assert.equal(AWR.switches.shownArm(null, 'new'), null);
  // the arm a cell opens on is the one the surface file declares (``default_arm``): the same function core.js uses
  const block = { arms: ['A0', 'B', 'C'], served_arm: 'A0', default_arm: 'A0' };
  assert.equal(AWR.shownArm(block, 'default'), AWR.switches.shownArm(gclp, 'default'));
});

test('each declared cell says why in both languages, for the default and for the switch', real, () => {
  const gclp = AWR.switches.row(SEALS, 'GCLP', 'wind');
  assert.match(AWR.switches.notice(gclp, 'A0', 'en'), /the sealed rule serves here \(A0/);
  assert.match(AWR.switches.notice(gclp, 'A0', 'es'), /regla sellada aquí \(A0/);
  assert.match(AWR.switches.notice(gclp, 'B', 'en'), /V5 \(B\).*not the model served by the sealed rule/);
  assert.match(AWR.switches.notice(gclp, 'B', 'es'), /V5 \(B\).*no es el servido por la regla sellada/);
  assert.equal(AWR.switches.notice(AWR.switches.row(SEALS, 'LEMD', 'wind'), 'B', 'en'), null, 'no wording where the rule is the default');
  // every cell of the table: the default wording for the default arm, the switch wording for the other one, in both languages
  for (const c of POSTHOC.cells) {
    const row = AWR.switches.row(SEALS, ...c.cell.split('|'));
    for (const lang of ['en', 'es']) {
      assert.equal(AWR.switches.notice(row, c.default_arm, lang), c.texts[lang].default, c.cell);
      assert.equal(AWR.switches.notice(row, c.switch_arm, lang), c.texts[lang].switch, c.cell);
    }
  }
});

test('the state of the switches survives a reload of the URL (and an invalid value does not)', () => {
  const st = Object.assign({}, AWR.DEFAULTS, { screen: 'scoreboard', ap: 'GCXO', cand: 1, lang: 'es' });
  const frag = AWR.formatHash(st);
  assert.doesNotMatch(frag, /m=/); // the model shown does not depend on a comparison: nothing to write
  assert.deepEqual(AWR.parseHash('#' + frag), st);
  assert.equal(AWR.parseHash('#m=alt').model, 'alt'); // the one-click alternative of the airport screen
  assert.match(AWR.formatHash(Object.assign({}, AWR.DEFAULTS, { model: 'alt' })), /m=alt/);
  assert.equal(AWR.parseHash('#m=new').model, 'default'); // older links are ignored without breaking
  assert.equal(AWR.parseHash('#m=A0&m=C').model, 'default');
  // each screen of T12 is addressable
  for (const s of ['history', 'scoreboard', 'verification']) assert.equal(AWR.parseHash(`#s=${s}`).screen, s);
  assert.equal(AWR.parseHash('#m=old').model, 'default');
  assert.equal(AWR.formatHash(Object.assign({}, AWR.DEFAULTS, { model: 'default' })), '', 'the default is not written');
});

// ---------------------------------------------------------------- history: forecast against the METAR
const LEADS = [9, 12, 15];
const surface = { leads: LEADS, valid_times: ['2026-12-15T09:00:00Z', '2026-12-15T12:00:00Z', '2026-12-15T15:00:00Z'] };
const wind = {
  p: { A0: [0.1, 0.2, 0.3], C: [0.05, 0.05, 0.05] },
  members: { n: [82, 82, 82], speed_kt: { med: [5, 6, 7], p10: [3, 4, 5], p90: [8, 9, 10] }, gust_kt: {}, dir_deg: [] },
};
const obsWind = (label, n) => ({ wind: { valid_times: surface.valid_times, label, n_reports: n, speed_kt: [5, 6, 7], gust_kt: [null, null, null] } });

test('a day with no observation says so: no hour is turned into «no event»', () => {
  const rows = history.windRows(surface, wind, 'A0', [null]); // the month file does not exist yet
  assert.deepEqual(rows.map((r) => r.state), ['unobserved', 'unobserved', 'unobserved']);
  assert.deepEqual(history.windSummary(rows), { total: 3, observed: 0, events: 0 });
  const empty = history.windRows(surface, wind, 'A0', [{ icao: 'LEBL' }]); // a file with no wind block
  assert.ok(empty.every((r) => r.state === 'unobserved'));
  // the forecast is there all the same
  assert.deepEqual(rows.map((r) => r.p), [0.1, 0.2, 0.3]);
});

test('observed hours are paired with the forecast by valid time; a hour with fewer than 4 reports has no label', () => {
  const rows = history.windRows(surface, wind, 'A0', [obsWind([1, null, 0], [6, 2, 6])]);
  assert.deepEqual(rows.map((r) => r.state), ['event', 'unobserved', 'no_event']);
  assert.deepEqual(history.windSummary(rows), { total: 3, observed: 2, events: 1 });
  assert.deepEqual(rows.map((r) => r.speed), [5, 6, 7]);
  assert.deepEqual(rows[1].band, { p10: 4, med: 6, p90: 9 });
  // two months of observation (a pass that crosses the end of a month)
  assert.deepEqual(history.obsMonths(['2026-12-31T21:00:00Z', '2027-01-01T00:00:00Z', '2026-12-31T18:00:00Z']), ['2026-12', '2027-01']);
});

test('the arm shown is the one drawn: climatology when it is the arm asked for, with no model curve invented', () => {
  const rows = history.windRows(surface, wind, 'C', [null]);
  assert.deepEqual(rows.map((r) => r.p), [0.05, 0.05, 0.05]);
  const none = history.windRows(surface, wind, 'B', [null]); // the arm is not in the file
  assert.deepEqual(none.map((r) => r.p), [null, null, null]);
});

test('the fog night is read from the night of the pass, and an unusable night is «not yet observed»', () => {
  const fog = { night_start: '2026-12-16T00:00:00Z', night_end: '2026-12-16T12:00:00Z', p: { A0: 0.06, C: 0.04 } };
  const got = (label) => history.fogNight(fog, 'A0', [{ fog: { nights: ['2026-12-15', '2026-12-16'], label: [0, label], n_reports: [12, 9] } }]);
  assert.equal(got(1).state, 'event');
  assert.equal(got(0).state, 'no_event');
  assert.equal(got(null).state, 'unobserved');
  assert.equal(history.fogNight(fog, 'A0', [null]).state, 'unobserved');
  assert.equal(history.fogNight(fog, 'A0', [null]).night, '2026-12-16');
  assert.equal(history.fogNight(null, 'A0', [null]), null);
});

// ---------------------------------------------------------------- the scoreboard
const row = (icao, risk, arm, ev, non, bss) => ({ icao, risk, shown_arm: arm, n_cases: ev + non, n_events: ev, n_nonevents: non, brier_shown: 0.05, brier_c: 0.06, bss, sufficient: ev >= 20 && non >= 20 });
const fileOf = (rows) => ({ rows });

test('the BSS is shown only with 20 events and 20 non-events, whatever the file carries', () => {
  assert.equal(score.view(row('LEBL', 'wind', 'A0', 30, 400, 0.17), 20).bss, 0.17);
  assert.equal(score.view(row('LEPA', 'wind', 'A0', 4, 400, null), 20).bss, null);
  assert.equal(score.view(row('LEPA', 'wind', 'A0', 4, 400, null), 20).sufficient, false);
  // a file that carried a BSS below the minimum (it cannot validate, but the page does not trust it) shows none
  assert.equal(score.view(Object.assign(row('LEPA', 'wind', 'A0', 4, 400, 0.4), { sufficient: true }), 20).bss, null);
  assert.equal(score.view(null, 20), null);
});

test('the scoreboard file follows the switch: the default file, or B with the default as fallback', () => {
  assert.deepEqual(score.fileKeys('default'), ['score/provisional']);
  assert.deepEqual(score.fileKeys('new'), ['score/provisional_B', 'score/provisional']);
  const files = {
    'score/provisional': fileOf([row('LEBL', 'wind', 'A0', 30, 400, 0.17), row('GCLP', 'wind', 'C', 30, 400, 0)]),
    'score/provisional_B': fileOf([row('LEBL', 'wind', 'B', 30, 400, 0.2)]),
  };
  const dflt = score.pickRows('default', files);
  assert.equal(dflt.wind.LEBL.shown_arm, 'A0');
  assert.equal(dflt.wind.GCLP.shown_arm, 'C');
  const neu = score.pickRows('new', files);
  assert.equal(neu.wind.LEBL.shown_arm, 'B');
  assert.equal(neu.wind.GCLP.shown_arm, 'C', 'a cell with no B row keeps its default row and says which model it is');
  assert.equal(neu.wind.GCLP.file, 'score/provisional');
  // a missing B file does not break the page
  assert.equal(score.pickRows('new', { 'score/provisional': files['score/provisional'], 'score/provisional_B': null }).wind.LEBL.shown_arm, 'A0');
  assert.deepEqual(score.pickRows('default', {}), { wind: {}, fog: {} });
});

// ---------------------------------------------------------------- verification: languages and minimal Markdown
test('{en, es} objects are resolved by language everywhere in a block', () => {
  const blocks = [{ id: 'a', columns: [{ en: 'Hazard', es: 'Peligro' }, 'N'], rows: [[{ en: 'Wind', es: 'Viento' }, '12']], text: { en: 'one', es: 'uno' } }];
  assert.deepEqual(verification.blocks({ blocks }, 'es')[0].rows, [['Viento', '12']]);
  assert.deepEqual(verification.blocks({ blocks }, 'en')[0].columns, ['Hazard', 'N']);
  assert.equal(verification.blocks({ blocks }, 'es')[0].text, 'uno');
  assert.deepEqual(verification.blocks(null, 'en'), []);
  assert.equal(verification.resolve({ en: 'a', es: 'b', extra: 1 }, 'es').en, 'a', 'an object with more keys is not a translation');
});

test('the README Markdown is drawn: paragraphs, bullets, tables, quotes, bold, italic and code', () => {
  const md = verification.markdown;
  assert.equal(md('plain **bold** and *it* and `a*b*c`'), '<p>plain <strong>bold</strong> and <em>it</em> and <code>a*b*c</code></p>');
  assert.equal(md('- one\n- **two**\n\n- three'), '<ul><li>one</li><li><strong>two</strong></li></ul>\n<ul><li>three</li></ul>');
  const table = md('| A | B |\n|---|---|\n| 1 | `x` |\n| 2 | *y* |');
  assert.match(table, /<th scope="col">A<\/th><th scope="col">B<\/th>/);
  assert.match(table, /<td>1<\/td><td><code>x<\/code><\/td>/);
  assert.match(table, /<td>2<\/td><td><em>y<\/em><\/td>/);
  assert.equal(md('> quoted **text**\n> more'), '<blockquote><p>quoted <strong>text</strong> more</p></blockquote>');
  assert.equal(md('line one\nline two'), '<p>line one line two</p>');
  assert.equal(md(''), '');
});

test('the Markdown renderer never lets a text add markup', () => {
  const html = verification.markdown('<script>alert(1)</script> **b** [x](javascript:alert(1)) <img src=x onerror=alert(1)>');
  assert.ok(!/<script|<img|<a /i.test(html), html);
  assert.match(html, /&lt;script&gt;/);
  assert.match(verification.markdown('| <b>h</b> |\n|---|\n| <i>c</i> |'), /&lt;b&gt;h&lt;\/b&gt;/);
  assert.equal(verification.cellText(null), '–');
  assert.equal(verification.cellText(0), '0');
});
