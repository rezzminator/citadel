// The chronicle's pure parts: which system lines fold together, and when a line shows its time.
import { expect, test } from 'bun:test';
import { groupLines, problemHead, quiet, stamp, wentWrong } from './chronicle.js';
import { clock } from './dom.js';

const L = (id, kind, more = {}) => ({ id, kind, ...more });

test.each([
  ['nothing', [], []],
  ['words alone', [L('u1', 'user'), L('v1', 'voice')], [['u1'], ['v1']]],
  ['one system line stays as it is', [L('u1', 'user'), L('c1', 'call', { on: true }), L('v1', 'voice')], [['u1'], ['c1'], ['v1']]],
  ['three in a row fold', [L('c1', 'call', { on: true }), L('s1', 'session', { state: 'ready' }), L('a1', 'anchor'), L('u1', 'user')], [['c1', 's1', 'a1'], ['u1']]],
  ['a word between makes two runs', [L('k1', 'compact'), L('a1', 'anchor'), L('v1', 'voice'), L('k2', 'compact')], [['k1', 'a1'], ['v1'], ['k2']]],
  ['a remembered and a forgot line fold with the system notes', [L('m1', 'remembered'), L('a1', 'anchor'), L('m2', 'remembered'), L('o1', 'order')], [['m1', 'a1', 'm2'], ['o1']]],
  ['a lost session is no quiet line', [L('c1', 'call'), L('s1', 'session', { state: 'lost' }), L('a1', 'anchor')], [['c1'], ['s1'], ['a1']]],
  ['a problem is no quiet line', [L('a1', 'anchor'), L('f1', 'error'), L('a2', 'anchor')], [['a1'], ['f1'], ['a2']]],
  ['deeds and resets do not fold', [L('d1', 'deed'), L('d2', 'deed'), L('z1', 'reset'), L('z2', 'reset')], [['d1'], ['d2'], ['z1'], ['z2']]],
])('%s', (_, lines, want) => {
  expect(groupLines(lines)).toEqual(want);
});

test.each([
  ['call', {}, true],
  ['session', { state: 'ready' }, true],
  ['session', { state: 'lost' }, false],
  ['user', {}, false],
  ['order', {}, false],
  ['remembered', {}, true],
  ['error', {}, false],
])('a %s line %p is quiet: %p', (kind, more, want) => {
  expect(quiet(L('x', kind, more))).toBe(want);
});

test.each([
  [null, 1000, true],
  [1000, 1030, false],
  [1000, 1119, false],
  [1000, 1120, true],
])('a time last shown at %p, a line at %p shows its own: %p', (last, t, want) => {
  expect(stamp(last, t)).toBe(want);
});

test.each([
  ['the plain sentence the engine wrote', { error: 'NOT delivered to alpha.', result: 'NOT delivered to alpha: Traceback {"code": 1}' }, 'NOT delivered to alpha.'],
  ['a raw error of an older journal', { error: "The chat layer failed: exit 1. {'code': 429}", result: 'x' }, 'The chat layer failed: exit 1.'],
])('a failed tool\'s card shows %s', (_, it, want) => {
  expect(wentWrong(it)).toBe(want);
});

test.each([
  [{ count: 1, over: false }, 'a problem'],
  [{ count: 3, over: false }, `a problem · 3 times, last ${clock(100).slice(0, 5)}`],
  [{ count: 1, over: true }, 'a problem · over'],
])('a problem line %p is headed %p', (more, want) => {
  expect(problemHead({ last: 100, ...more })).toBe(want);
});
