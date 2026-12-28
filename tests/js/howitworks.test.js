// «How it works» screen: the pure half of web/js/howitworks.js (route, validation of the document, text layout).  Run: node --test tests/js/howitworks.test.js
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const ROOT = path.resolve(__dirname, '..', '..');
const JS = path.join(ROOT, 'awr', 'panel', 'web', 'js');
const AWR = require(path.join(JS, 'core.js'));
const how = require(path.join(JS, 'howitworks.js'));
const DOC = JSON.parse(fs.readFileSync(path.join(ROOT, 'awr', 'panel', 'data', 'how_it_works.json'), 'utf8'));
const LANGS = ['en', 'es'];
const clone = (o) => JSON.parse(JSON.stringify(o));

test('the route: levels, fallbacks and the list of every view', () => {
  const d = DOC.en;
  assert.deepEqual(how.parseView('', d), { level: 1, hazard: null, model: null });
  assert.deepEqual(how.parseView(undefined, d), { level: 1, hazard: null, model: null });
  assert.deepEqual(how.parseView('wind', d), { level: 2, hazard: 'wind', model: null });
  assert.deepEqual(how.parseView('wind/v5', d), { level: 3, hazard: 'wind', model: 'wind/v5' });
  assert.deepEqual(how.parseView('now/d', d), { level: 3, hazard: 'now', model: 'now/d' });
  assert.deepEqual(how.parseView('/wind/', d), { level: 2, hazard: 'wind', model: null });
  // anything the document does not have falls back one level (never an error)
  assert.equal(how.parseView('nothing', d).level, 1);
  assert.equal(how.parseView('nothing/v5', d).level, 1);
  assert.deepEqual(how.parseView('wind/zzz', d), { level: 2, hazard: 'wind', model: null });
  assert.equal(how.parseView('fog/v5', d).level, 2); // a model of another hazard is not a model of this one
  const all = how.viewList(d);
  assert.equal(all[0], '');
  assert.equal(all.length, 1 + 6 + Object.keys(d.models).length);
  for (const v of all) assert.equal(how.parseView(v, d).level, v === '' ? 1 : v.includes('/') ? 3 : 2, v);
  assert.equal(how.parentView('wind/v5', d), 'wind');
  assert.equal(how.parentView('wind', d), '');
  assert.equal(how.parentView('', d), '');
});

test('the breadcrumbs name the document\'s own hazard and model', () => {
  const d = DOC.es;
  const c = how.crumbs('wind/v5', d, 'Sistema');
  assert.deepEqual(c.map((x) => x.view), ['', 'wind', 'wind/v5']);
  assert.equal(c[0].label, 'Sistema');
  assert.equal(c[1].label, d.rows[0].name);
  assert.equal(c[2].label, d.models['wind/v5'].title);
  assert.equal(how.crumbs('', d, 'Sistema').length, 1);
});

test('the key v of the fragment is read, written only on its own screen and never invented', () => {
  assert.equal(AWR.parseHash('#s=how&v=now/d&l=es').view, 'now/d');
  assert.equal(AWR.parseHash('#s=how&v=now%2Fd').view, 'now/d');
  assert.equal(AWR.parseHash('#s=how&v=wind').view, 'wind');
  assert.equal(AWR.parseHash('#s=how').view, undefined);
  assert.equal(AWR.parseHash('#s=how&v=../etc').view, undefined);
  assert.equal(AWR.parseHash('#s=how&v=a/b/c').view, undefined);
  assert.equal(AWR.parseHash('#s=how&v=Wind').view, undefined);
  assert.equal(AWR.parseHash('#s=how&v=wind').screen, 'works'); // the diagrams are folded into «Does it work?»
  assert.equal(AWR.parseHash('#s=how').part, 'how');
  assert.ok(AWR.SCREENS.includes('works'));
  const st = AWR.parseHash('#s=how&v=wind/v5&l=es');
  assert.equal(AWR.formatHash(st), 's=works&l=es&v=wind%2Fv5&w=how');
  assert.equal(AWR.parseHash('#' + AWR.formatHash(st)).view, 'wind/v5');
  // another screen never carries it
  assert.equal(AWR.formatHash(Object.assign({}, st, { screen: 'summary' })), 'l=es');
  // the other screens' fragments are what they were
  assert.equal(AWR.formatHash(AWR.parseHash('#s=airport&ap=LEMD&h=30')), 's=airport&ap=LEMD&h=30');
});

for (const lang of LANGS) {
  test(`the document (${lang}) is complete: validates, six rows, no empty text`, () => {
    const d = DOC[lang];
    assert.deepEqual(how.validate(d), []);
    assert.equal(d.rows.length, 6);
    assert.deepEqual(how.emptyTexts(d), []);
  });

  test(`every model of the document (${lang}) has a glyph the screen knows and all its parameters`, () => {
    const d = DOC[lang];
    for (const [id, m] of Object.entries(d.models)) {
      assert.ok(how.glyphKind(m), `${id}: type ${m.type}`);
      assert.deepEqual(how.missingParams(m), [], id);
      assert.ok(m.table.length >= 3 && m.not_this && m.title && m.sub, id);
    }
    for (const r of d.rows) for (const m of r.models) if (m.id) assert.ok(d.models[m.id], `${r.id}: ${m.id}`);
  });

  test(`the badges of every row (${lang}) have a colour class the screen knows`, () => {
    for (const r of DOC[lang].rows) {
      assert.ok(r.verdict.badges.length >= 1 && r.verdict.line, r.id);
      for (const b of r.verdict.badges) assert.ok(how.KNOWN_CLASSES.includes(b.class), `${r.id}: ${b.class}`);
    }
  });
}

test('the two languages have the same structure (same hazards, models, steps, glyph parameters)', () => {
  const sig = (d) => JSON.stringify([d.rows.map((r) => [r.id, r.models.map((m) => m.id || m.kind), r.output.kind, !!r.output.panel_dashed, r.verdict.badges.map((b) => b.class)]),
    Object.entries(d.models).map(([id, m]) => [id, m.type, JSON.stringify(Object.entries(m.arch).map(([k, v]) => [k, v.value]))]),
    Object.entries(d.pipelines).map(([k, p]) => [k, p.flow.length])]);
  assert.equal(sig(DOC.en), sig(DOC.es));
});

test('the dashed outputs are exactly icing and turbulence, and the unverified wording exists', () => {
  const dashed = DOC.en.rows.filter((r) => r.output.panel_dashed).map((r) => r.id);
  assert.deepEqual(dashed, ['ice', 'turb']);
  for (const l of LANGS) assert.ok(DOC[l].glossary.unverified_spain);
});

test('validate reports what would stop a drawing', () => {
  const a = clone(DOC.en);
  delete a.models['now/c'].arch.trees_wind;
  assert.ok(how.validate(a).some((p) => p.includes('now/c') && p.includes('trees_wind')));
  const b = clone(DOC.en);
  b.models['wind/v5'].type = 'transformer';
  assert.ok(how.validate(b).some((p) => p.includes('no glyph')));
  const c = clone(DOC.en);
  c.rows[0].verdict.badges[0].class = 'purple';
  assert.ok(how.validate(c).some((p) => p.includes('purple')));
  const d = clone(DOC.en);
  d.rows[1].caution = '   ';
  assert.ok(how.validate(d).some((p) => p.startsWith('empty text rows[1].caution')));
  const e = clone(DOC.en);
  e.rows.pop();
  assert.ok(how.validate(e).some((p) => p.includes('expected 6')));
  const f = clone(DOC.en);
  delete f.caveats;
  assert.deepEqual(how.validate(f), ['missing caveats']);
});

test('a parameter that the document does not carry is reported, so its element is not drawn', () => {
  const m = clone(DOC.en.models['now/c']);
  assert.ok(!('depth' in m.arch)); // the nowcast boosting has no depth: no tree is drawn for it
  assert.equal(how.glyphKind(m), 'boost_leaves');
  assert.deepEqual(how.GLYPHS.boost_leaves.includes('depth'), false);
  assert.equal(how.archValue(m, 'depth'), undefined);
  assert.equal(how.archValue(m, 'inputs'), 125);
});

test('text layout: lines never exceed the width, nothing is lost', () => {
  const measure = (s, size, bold) => s.length * size * (bold ? 0.6 : 0.5);
  const text = 'Verified only with US pilot reports; unverified over Spain. The panel shows a member fraction.';
  const lines = how.wrapLines(text, 200, 12, false, measure);
  assert.ok(lines.length > 1);
  for (const l of lines) assert.ok(measure(l, 12, false) <= 200 || !l.includes(' '), l);
  assert.equal(lines.join(' '), text);
  assert.deepEqual(how.wrapLines('a\nb', 500, 12, false, measure), ['a', 'b']);
  assert.deepEqual(how.wrapLines('averyveryverylongwordthatdoesnotfit', 20, 12, false, measure), ['averyveryverylongwordthatdoesnotfit']);
});

test('small helpers: bars, step labels, numbers in each language, dates, bold markup', () => {
  assert.equal(how.barLen(541, 541, 70), 70);
  assert.equal(how.barLen(0, 541, 70), 2);
  assert.equal(how.barLen(1, 0, 70), 0);
  assert.equal(how.stepLabel(11, 12), 't0');
  assert.equal(how.stepLabel(0, 12), 't−11');
  assert.equal(how.num(0.05, 'es'), '0,05');
  assert.equal(how.num(0.05, 'en'), '0.05');
  assert.equal(how.dateShown('2026-12-03T00:00:00Z'), '2026-12-03');
  assert.equal(how.dateShown('2026-12-10 00:50 UTC'), '2026-12-10 00:50 UTC');
  assert.deepEqual(how.boldParts('a **b** c'), [{ b: false, s: 'a ' }, { b: true, s: 'b' }, { b: false, s: ' c' }]);
});

test('the screen carries no content: no figure, verdict word or sentence of the document is written in the script', () => {
  const src = fs.readFileSync(path.join(JS, 'howitworks.js'), 'utf8');
  for (const lang of LANGS) {
    const d = DOC[lang];
    const needles = [d.rows[0].name, d.howto.fixed, d.rows[0].verdict.badges[0].text, d.models['wind/v5'].not_this.slice(0, 30), d.caveats.spain_unverified.slice(0, 30)];
    for (const n of needles) assert.ok(!src.includes(n), n);
  }
  for (const num of ['396', '221', '314', '541', '0.014561', '73,778']) assert.ok(!src.includes(num), num);
});
