// What the pill in the top bar says of the call.
import { expect, test } from 'bun:test';
import { callWords, mutedWords, noteOf } from './hud.js';

const call = { session: 'ready', start: 100, end: null, mode: 'voice', voice: 'Kore' };
const open = { call, model: 'M', now: 165 };

test.each([
  ['an open call', open, 'live · 01:05', 'live'],
  ['a call still connecting', { ...open, call: { ...call, session: 'connecting' } }, 'connecting · 01:05', 'warn'],
  ['the engine gone under an open call', { ...open, away: true }, 'waiting for the engine', 'warn'],
  ['the engine gone while muted', { ...open, away: true, muted: true }, 'waiting for the engine', 'warn'],
  ['muted', { ...open, muted: true, wake: { word: 'citadel', fault: null } }, 'muted · say “citadel” to wake it', 'muted'],
  ['a call that ended', { ...open, call: { ...call, end: 160 } }, 'no call', 'idle'],
  ['a line being opened', { line: 'opening' }, 'opening the call…', 'warn'],
])('%s', (_, given, text, cls) => {
  const said = callWords(given);
  expect([said.text, said.cls]).toEqual([text, cls]);
});

test('the open call names its model and voice on hover', () => {
  expect(callWords(open).title).toBe('voice · M · Kore');
});

test.each([
  [{ word: 'Citadel', fault: null }, 'muted · say “Citadel” to wake it'],
  [{ word: 'Atlas', fault: null }, 'muted · say “Atlas” to wake it'],
  [{ word: '', fault: null }, 'muted · press Unmute'],
  [{ word: 'Citadel', fault: 'no microphone model' }, 'muted · press Unmute'],
  [undefined, 'muted · press Unmute'],
  [null, 'muted · press Unmute'],
])('muted with wake %p reads %p', (wake, text) => {
  expect(mutedWords(wake).text).toBe(text);
});

test('a fault is the muted words’ tooltip', () => {
  expect(mutedWords({ word: 'Citadel', fault: 'no microphone model' }).title).toBe('The wake word cannot be heard: no microphone model');
});

const problem = (more) => ({ kind: 'error', where: 'fleet', over: false, last: 1000, ...more });
const lanes = (waiting) => ({ focused: 'main', lanes: [{ id: 'main', waiting: 9 }, { id: 'b', waiting }] });
test.each([
  ['nothing', [], 0, ''],
  ['one of now', [problem()], 0, 'a problem'],
  ['two', [problem(), problem({ where: 'machine', last: 0 })], 2, '2 problems'], // an unreachable machine stays one however long
  ['one that is over', [problem({ over: true })], 0, ''],
  ['an old one', [problem({ last: 500 })], 0, ''],
  ['news in another conversation', [], 2, '2 waiting'],
])('beside Mute with %s', (_, lines, waiting, text) => {
  expect(noteOf({ lines, lanes: lanes(waiting) }, 1100)).toBe(text);
});
