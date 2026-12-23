// The keep's pure half: the mood it takes from the call, and the reading of its baked mesh.
import { expect, test } from 'bun:test';
import { decode, MOODS, moodOf, POSED } from './keep.js';

test.each([
  [{ muted: true, awake: true, voice: 0.9 }, 'asleep'],
  [{ muted: false, awake: true, voice: 0.5, user: 0.2 }, 'citadel'],
  [{ muted: false, awake: true, voice: 0.2, user: 0.5 }, 'you'],
  [{ muted: false, awake: true, voice: 0.01 }, 'awake'],
  [{ muted: false, awake: false }, 'dark'],
])('%o wears the mood %s', (call, mood) => {
  expect(moodOf(call)).toBe(mood);
  expect(MOODS[mood]).toBeDefined();
});

test('muted is the warm resting mood, lit and closed', () => {
  expect(MOODS.asleep.open).toBe(0);
  expect(MOODS.asleep.glow).toBeGreaterThanOrEqual(1);
});

test('the baked mesh reads back, and a sliver with no direction is given one', () => {
  const pos = new Int16Array([32767, 0, 0, 0, 32767, 0, 0, 0, -32767]);
  const nor = new Int8Array([0, 127, 0, 0, 0, 0, 0, 127, 0]);
  const ao = new Uint8Array([255, 127, 0]);
  const idx = new Uint16Array([0, 1, 2]);
  const chunks = [pos, nor, ao, idx];
  let at = 0;
  const offsets = chunks.map((c) => {
    at = Math.ceil(at / c.BYTES_PER_ELEMENT) * c.BYTES_PER_ELEMENT;
    const from = at;
    at += c.byteLength;
    return from;
  });
  const [p, n, a, i] = offsets;
  const head = new TextEncoder().encode(JSON.stringify([{ name: 'tri', nv: 3, ni: 3, scale: 2, pos: p, nor: n, ao: a, idx: i, count: 1, step: 0 }]));
  const size = Math.ceil(head.length / 4) * 4;
  const buffer = new ArrayBuffer(4 + size + at);
  new DataView(buffer).setUint32(0, size, true);
  new Uint8Array(buffer, 4, size).fill(32);
  new Uint8Array(buffer, 4, head.length).set(head);
  chunks.forEach((c, k) => new Uint8Array(buffer, 4 + size + offsets[k], c.byteLength).set(new Uint8Array(c.buffer)));
  const [part] = decode(buffer);
  expect([...part.position.slice(0, 3)]).toEqual([2, 0, 0]);
  expect([...part.normal.slice(3, 6)]).toEqual([0, 127, 0]);
  expect(part.color[0]).toBe(1);
  expect([...part.index]).toEqual([0, 1, 2]);
});

test('the shipped mesh holds every piece the keep moves or lights', async () => {
  const parts = decode(await Bun.file(new URL('./keep.bin', import.meta.url)).arrayBuffer());
  expect(POSED.filter((name) => !parts.some((part) => part.name === name))).toEqual([]);
  expect(parts.filter((part) => part.index.some((i) => i >= part.position.length / 3)).map((part) => part.name)).toEqual([]);
  expect(parts.length).toBeGreaterThan(POSED.length);
});
