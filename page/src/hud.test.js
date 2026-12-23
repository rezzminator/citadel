// What the pill in the top bar says of the call.
import { expect, test } from 'bun:test';
import { callWords } from './hud.js';

const call = { session: 'ready', start: 100, end: null, mode: 'voice', voice: 'Kore' };
const open = { call, model: 'M', now: 165 };

test.each([
  ['an open call', open, 'live · 01:05 · voice · M · Kore', 'live'],
  ['a call still connecting', { ...open, call: { ...call, session: 'connecting' } }, 'connecting · 01:05 · voice · M · Kore', 'warn'],
  ['the engine gone under an open call', { ...open, away: true }, 'waiting for the engine', 'warn'],
  ['the engine gone while muted', { ...open, away: true, muted: true }, 'waiting for the engine', 'warn'],
  ['muted', { ...open, muted: true, wake: { word: 'citadel', fault: null } }, 'muted · say “citadel” to wake it', 'muted'],
  ['a call that ended', { ...open, call: { ...call, end: 160 } }, 'no call', 'idle'],
  ['a line being opened', { line: 'opening' }, 'opening the call…', 'warn'],
])('%s', (_, given, text, cls) => {
  const said = callWords(given);
  expect([said.text, said.cls]).toEqual([text, cls]);
});
