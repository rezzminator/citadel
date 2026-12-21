// The deck's pure parts: where a drag lands, the armed reset, the muted words, the spring and the ring.
import { expect, test } from 'bun:test';
import { Deck, land, press, armedFor, mutedWords, spring, geometry, place , wheeled } from './deck.js';

test.each([
  // x, v (cards/s), n, the card it rests on
  [0, 0, 5, 0],
  [0.4, 0, 5, 0],
  [0.6, 0, 5, 1],
  [0.2, 3, 5, 1], // a flick carries it on
  [1.3, -2, 5, 1],
  [1.3, -4, 5, 0],
  [3.9, 10, 5, 4], // never past the last card
  [-0.8, -6, 5, 0], // nor before the first
  [2, 0, 1, 0],
  [0, 0, 0, 0],
])('a release at %p moving %p of %p cards rests on %p', (x, v, n, want) => {
  expect(land(x, v, n)).toBe(want);
});

test.each([
  // armed before, lane pressed, now, armed after, sent
  [null, 'a', 1000, { lane: 'a', until: 4000 }, false],
  [{ lane: 'a', until: 4000 }, 'a', 2500, null, true],
  [{ lane: 'a', until: 4000 }, 'a', 4000, { lane: 'a', until: 7000 }, false], // too late: armed again
  [{ lane: 'a', until: 4000 }, 'b', 2500, { lane: 'b', until: 5500 }, false], // another card's button arms that one
])('reset pressed with %p on %p at %p', (armed, lane, now, after, sent) => {
  expect(press(armed, lane, now)).toEqual({ armed: after, send: sent });
});

test.each([
  [{ lane: 'a', until: 4000 }, 'a', 3999, true],
  [{ lane: 'a', until: 4000 }, 'a', 4000, false],
  [{ lane: 'a', until: 4000 }, 'b', 1000, false],
  [null, 'a', 0, false],
])('armed %p reads for %p at %p as %p', (armed, lane, now, want) => {
  expect(armedFor(armed, lane, now)).toBe(want);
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

test('the spring comes to rest on its target and overshoots it at most a little', () => {
  let [x, v] = [0, 0];
  let most = 0;
  for (let i = 0; i < 120; i += 1) {
    [x, v] = spring(x, v, 1, 1 / 60);
    most = Math.max(most, x);
  }
  expect(Math.abs(x - 1)).toBeLessThan(0.001);
  expect(most).toBeLessThan(1.06);
  expect(most).toBeGreaterThan(1);
});

test.each([
  // deck width, card width, whether a side card shows too little to be read but down its spine;
  // a neighbour’s near edge stands 14–40 px right of the centred card’s edge
  [700, 567, true],
  [1080, 780, true],
  [1312, 780, true], // 239.8 px of a neighbour shows: still a spine
  [1313, 780, false],
  [2355, 780, false],
])('a deck %p px wide holds cards %p px wide, spined %p', (width, W, spine) => {
  const g = geometry(width);
  expect(g.spine).toBe(spine);
  expect(Math.round(g.W * 10) / 10).toBe(W);
  const n = place(1, g);
  const near = n.x - (g.W / 2) * Math.cos(n.a);
  expect(near - g.W / 2).toBeGreaterThan(13);
  expect(near - g.W / 2).toBeLessThan(41);
});

test.each([
  [0, 0, 0, 1],
  [1, 1, -1, 0.62],
  [-1, -1, -1, 0.62],
  [2, 1, -1, 0.24],
])('a card %p places from the centre stands right %p, back %p, at opacity %p', (d, right, back, fade) => {
  const p = place(d, geometry(700));
  expect(Math.sign(Math.round(p.x)) || 0).toBe(right);
  expect(Math.sign(Math.round(p.z)) || 0).toBe(back);
  expect(p.fade).toBeCloseTo(fade, 6);
});

// layout() over stand-in cards: the ring jumps from the first card to the fourth, leaving the first out of sight
test('a card the ring leaves out of sight is no longer the centred one, nor reachable', () => {
  const slot = () => {
    const on = new Set();
    const attrs = {};
    const el = { style: {}, classList: { contains: (c) => on.has(c), toggle: (c, want) => (want ? on.add(c) : on.delete(c)) }, setAttribute: (k, v) => (attrs[k] = v) };
    return { el, head: {}, body: {}, attrs };
  };
  const slots = new Map(['a', 'b', 'c', 'd'].map((key) => [key, slot()]));
  const deck = { geo: geometry(700), order: ['a', 'b', 'c', 'd'], slots, x: 0, markDot() {} };
  const read = (key) => {
    const s = slots.get(key);
    return [s.el.classList.contains('centre'), s.head.inert, s.body.inert, s.attrs['aria-hidden']];
  };
  Deck.prototype.layout.call(deck);
  expect(read('a')).toEqual([true, false, false, 'false']);
  // past the neighbour a card is turned so far that its words would be too small to read: it stands blank
  const back = () => ['a', 'b', 'c', 'd'].map((key) => slots.get(key).el.classList.contains('back'));
  expect(back()).toEqual([false, false, true, true]);
  deck.x = 3;
  Deck.prototype.layout.call(deck);
  expect(read('d')).toEqual([true, false, false, 'false']);
  expect(read('a')).toEqual([false, true, true, 'true']);
});

// from card, where the wheel left the ring, px between cards, cards -> the card it rests on
test.each([
  [4, 4 - 120 / 760, 760, 10, 3], // one notch of a tilt or shift wheel
  [4, 4 + 120 / 760, 760, 10, 5],
  [4, 4 + 49 / 760, 760, 10, 4], // a brush of the trackpad
  [4, 4 + 51 / 760, 760, 10, 5],
  [4, 6.2, 760, 10, 6], // a long swipe lands where it got to
  [0, -0.16, 760, 10, 0], // nothing before the first card
  [9, 9.16, 760, 10, 9], // or past the last
])('a wheel gesture from card %d left at %d rests on card %#', (from, target, step, n, rests) => {
  expect(wheeled(from, target, step, n)).toBe(rests);
});
