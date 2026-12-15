'use strict';
// node --test for the extension's pure helpers (spec 032, research R14).
// Run by tests/unit/test_ide_extension.py; never packed into the .vsix.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const { parseList, title, plan, endQuestion, termArgv } = require(path.join(__dirname, '..', 'sync.js'));

test('parseList keeps contract lines only, sorted and unique', () => {
  const out = parseList('3\n1 build\n2 a.b_c-d\n1 again\n\nnot a line\n4 bad name\n12345\n5 \n007\n');
  assert.deepEqual(out, [
    { n: 1, name: 'build' },
    { n: 2, name: 'a.b_c-d' },
    { n: 3, name: '' },
    { n: 5, name: '' },
    { n: 7, name: '' },
  ]);
});

test('parseList refuses names that are too long or hold other characters', () => {
  assert.deepEqual(parseList(`1 ${'x'.repeat(33)}\n2 $(rm)\n3 ok\n`), [{ n: 3, name: 'ok' }]);
  assert.deepEqual(parseList(''), []);
  assert.deepEqual(parseList(undefined), []);
});

test('title is the number, then the name when set', () => {
  assert.equal(title({ n: 2, name: '' }), '2');
  assert.equal(title({ n: 2, name: 'build' }), '2 build');
});

test('plan creates, removes and retitles to match the live terminals', () => {
  const live = parseList('1\n2 build\n4\n');
  const shown = new Map([[1, '1'], [2, '2'], [3, '3']]);
  assert.deepEqual(plan(live, shown, new Set(), new Set()), {
    create: [{ n: 4, name: '' }],
    remove: [3],
    retitle: [{ n: 2, name: 'build' }],
  });
});

test('plan leaves pending and held numbers alone', () => {
  const live = parseList('1\n2\n3\n');
  const out = plan(live, new Map(), new Set([2]), new Set([3]));
  assert.deepEqual(out.create, [{ n: 1, name: '' }]);
});

test('plan removes everything when no terminal is live', () => {
  const out = plan([], new Map([[5, '5'], [2, '2 x']]), new Set(), new Set());
  assert.deepEqual(out, { create: [], remove: [2, 5], retitle: [] });
});

test('plan is empty when the panel already matches', () => {
  const live = parseList('1\n2 x\n');
  assert.deepEqual(plan(live, new Map([[1, '1'], [2, '2 x']]), new Set(), new Set()), {
    create: [],
    remove: [],
    retitle: [],
  });
});

test('endQuestion names a well-formed program only', () => {
  assert.equal(endQuestion(5, 'sleep\n'), 'End terminal 5 (sleep) everywhere?');
  assert.equal(endQuestion(5, ''), 'End terminal 5 everywhere?');
  assert.equal(endQuestion(5, undefined), 'End terminal 5 everywhere?');
  assert.equal(endQuestion(5, 'a b'), 'End terminal 5 everywhere?');
  assert.equal(endQuestion(5, '<script>'), 'End terminal 5 everywhere?');
});

test('termArgv accepts a non-empty array of non-empty strings only', () => {
  assert.deepEqual(termArgv('["sh","/opt/remo/x/remo-term","--project","a b"]'), [
    'sh',
    '/opt/remo/x/remo-term',
    '--project',
    'a b',
  ]);
  for (const bad of [undefined, '', 'nope', '{}', '[]', '[""]', '[1]', '["a",null]', '["a\\u0000b"]']) {
    assert.equal(termArgv(bad), null, String(bad));
  }
});
