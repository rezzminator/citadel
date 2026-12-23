// The picture's arithmetic: what a row looks like, which events send a light, and islands and names that never overlap.
import { expect, test } from 'bun:test';
import { arrange, coastWays, keptOf, lostOf, messageOf, moodOf, newsOf, placesOf, sceneOf, seaOf, shortAge, WORLDS } from './realm.js';

test.each([
  [{ state: 'working', seen: false }, 'working'],
  [{ state: 'waiting' }, 'waits'],
  [{ state: 'blocked', seen: false }, 'waits'],
  [{ state: 'idle', seen: false }, 'fresh'],
  [{ state: 'idle', seen: true }, 'idle'],
  [{ state: 'idle', seen: null }, 'idle'],
  [{ state: 'quiet' }, 'stalled'],
  [{ state: 'error' }, 'stalled'],
  [{ state: 'dead' }, 'ended'],
])('%o shows as %s', (row, mood) => {
  expect(moodOf(row)).toBe(mood);
});

test.each([
  // before, after, what its light says on the way to the tower
  [{ state: 'working' }, { state: 'idle', seen: false }, 'has finished'],
  [{ state: 'working' }, { state: 'waiting' }, 'waits for you'],
  [{ state: 'working' }, { state: 'error' }, 'stopped on an error'],
  [{ state: 'working' }, { state: 'quiet' }, 'has gone quiet'],
  [{ state: 'idle', seen: true }, { state: 'dead' }, 'has ended'],
  [{ state: 'idle', seen: false }, { state: 'idle', seen: true }, null], // he looked: the lantern goes out, nothing travels
  [{ state: 'idle', seen: true }, { state: 'working' }, null],
  [{ state: 'blocked' }, { state: 'idle', seen: false }, 'has finished'],
  [{ state: 'quiet' }, { state: 'idle', seen: false }, 'has finished'],
  [{ state: 'quiet' }, { state: 'working' }, null],
  [{ state: 'quiet' }, { state: 'error' }, 'stopped on an error'],
  [{ state: 'error' }, { state: 'idle' }, null],
  [{ state: 'idle', seen: true }, { state: 'idle', seen: false }, 'has finished'], // a whole turn between two readings
  [{ state: 'idle' }, { state: 'idle', seen: false }, null], // Herdr came back and says what it knew
  [undefined, { state: 'waiting' }, null], // first seen like this
  [{ state: 'working' }, null, null],
])('from %o to %o: %p', (was, row, words) => {
  expect(newsOf(was, row)).toBe(words);
});

const rows = new Map([['m:frost alarm', { id: 'm:frost alarm', name: 'frost alarm' }]]);
test.each([
  [{ kind: 'deed.start', tool: 'chat_send', chat: 'm:frost alarm' }, { chat: 'm:frost alarm', out: true }],
  [{ kind: 'deed.start', tool: 'chat_send', args: { chat: 'frost alarm' } }, { chat: 'm:frost alarm', out: true }],
  [{ kind: 'deed.start', tool: 'chat_new', args: { name: 'hail alarm' } }, { chat: 'hail alarm', out: true }], // not in the fleet yet
  [{ kind: 'deed.start', tool: 'chat_read', chat: 'm:frost alarm' }, null],
  [{ kind: 'chat.told', sender: 'frost alarm' }, { chat: 'm:frost alarm', out: false }],
  [{ kind: 'chat.halted', how: 'died', chat: 'm:dew alarm' }, { chat: 'm:dew alarm', out: false }], // it left the fleet before
  [{ kind: 'chat.halted', how: 'waits', chat: 'm:frost alarm' }, null], // its row says it
  [{ kind: 'chat.told', sender: 'nobody known' }, null],
  [{ kind: 'chat.answered', chat: 'm:frost alarm' }, { chat: 'm:frost alarm', out: false }],
])('%o runs %o', (ev, message) => {
  expect(messageOf(ev, rows)).toEqual(message);
});

test('an answer he did not ask for sends no light', () => {
  expect(messageOf({ kind: 'chat.answered', chat: 'm:frost alarm' }, rows, () => false)).toBe(null);
});

test.each([[59, 'now'], [60, '1m'], [59 * 60, '59m'], [3600, '1h'], [26 * 3600, '1d'], [8 * 86400, '1w'], [Infinity, '']])('%p seconds idle reads %p', (seconds, words) => {
  expect(shortAge(seconds)).toBe(words);
});

test('a machine is out of reach until it answers again', () => {
  const state = { lines: [{ kind: 'error', where: 'machine', text: 'shed cannot be reached. I keep trying.', over: false }, { kind: 'error', where: 'fleet', text: 'another trouble', over: false }] };
  expect([...lostOf(state)]).toEqual(['shed']);
  state.lines[0].over = true;
  expect([...lostOf(state)]).toEqual([]);
});

// ---- places ------------------------------------------------------------------------------------------------

const SIZES = [[1080, 1890], [1512, 982], [1200, 1339], [1000, 800], [2560, 1440], [5120, 1440]];
const USUAL = [10, 8, 6, 5, 5, 4, 3, 3, 1];
const CROWD = [12, 11, 9, 9, 7, 6, 5, 4, 4, 3, 3, 1];
const PLAIN = (p, c) => `chat ${c} of place ${p}`;
const LONG = 'a name of exactly forty-five characters, here';

function fleet(sizes, name = PLAIN) {
  const all = new Map();
  sizes.forEach((n, p) => {
    for (let c = 0; c < n; c += 1) all.set(`m:${p}/${c}`, { id: `m:${p}/${c}`, name: name(p, c), project: `place-${p}`, state: 'idle' });
  });
  return all;
}
const seaIn = (w, h, places) => seaOf(sceneOf(w, h, 0.14), w, h, places.length * 7.5);
const lay = (w, h, places, kept = null) => arrange(places, seaIn(w, h, places), { floor: w * h >= 1484000 ? 13 : 10.5, kept });
const cross = (a, b) => Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x) > 0.5 && Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y) > 0.5;

const CASES = SIZES.flatMap(([w, h]) => [[w, h, 'the usual fleet', USUAL, PLAIN], [w, h, 'a crowd', CROWD, PLAIN], [w, h, 'long names', USUAL, () => LONG]]);
test.each(CASES)('%i x %i, %s: everybody has a place, no name lies on another or leaves the window', (w, h, _, sizes, name) => {
  const { isles, font } = lay(w, h, placesOf(fleet(sizes, name)));
  const words = isles.flatMap((o) => [{ ...o.label, of: o.place.key }, ...o.houses.map((q) => ({ ...q.text, of: q.row.id }))]);
  expect(words.length).toBe(sizes.length + sizes.reduce((a, b) => a + b));
  const wrong = words.filter((a) => a.x < 0 || a.y < 0 || a.x + a.w > w || a.y + a.h > h).map((a) => `${a.of} outside`);
  words.forEach((a, i) => words.slice(i + 1).forEach((b) => cross(a, b) && wrong.push(`${a.of} on ${b.of}`)));
  expect(wrong).toEqual([]);
  if (w * h >= 1512 * 982 && sizes === USUAL) expect(font).toBeGreaterThanOrEqual(13);
});

const spots = (realm) => Object.fromEntries(realm.isles.flatMap((o) => o.houses.map((q) => [q.row.id, [Math.round(o.shelf), q.i]])));
test.each(SIZES)('%i x %i: a chat that comes or goes moves nobody else from their island, shelf or seat', (w, h) => {
  const seats = new Map();
  const all = fleet(USUAL);
  const first = lay(w, h, placesOf(all, seats));
  const before = spots(first);
  all.delete('m:0/3');
  const second = lay(w, h, placesOf(all, seats), first);
  const { 'm:0/3': gone, ...others } = before;
  expect(spots(second)).toEqual(others);
  all.set('m:0/new', { id: 'm:0/new', name: 'just opened', project: 'place-0', state: 'working' });
  expect(spots(lay(w, h, placesOf(all, seats), second))).toEqual({ ...others, 'm:0/new': gone }); // the empty seat is taken
});

test('a renamed chat, one gone and one new, stays in its own house though an earlier one stands empty', () => {
  const seats = new Map([['place-0', ['m:0/0', null, 'm:0/2', 'm:0/3']]]);
  const all = fleet([4]);
  all.delete('m:0/1');
  all.delete('m:0/2');
  all.set('m:0/new', { id: 'm:0/new', name: 'its new name', project: 'place-0', state: 'idle' });
  placesOf(all, seats);
  expect(seats.get('place-0')).toEqual(['m:0/0', null, 'm:0/new', 'm:0/3']);
});

const KEPT = { w: 1512, h: 982, aside: 1, most: 3, kit: { t: 1, s: 1, font: 13, cw: 120 }, shelves: 2, isles: [['orchard', 0, 1]], seats: [['orchard', ['m:a', null, 'm:b']]] };
test.each([
  ['whole', {}, true],
  ['of another window', { w: 1080 }, false],
  ['without a kit', { kit: {} }, false],
  ['an aside past the last', { aside: 4 }, false],
  ['an island on no shelf', { isles: [['orchard', 2, 1]] }, false],
  ['an island without rows', { isles: [['orchard', 0, null]] }, false],
  ['seats of another shape', { seats: { orchard: ['m:a'] } }, false],
  ['a chat in two seats', { seats: [['orchard', ['m:a', 'm:a']]] }, false],
])('places the browser kept, %s: used %p', (_, more, used) => {
  const was = { ...KEPT, ...more };
  expect(keptOf(was, 1512, 982)).toBe(used ? was : null);
});

test('a fleet of many more projects than a narrow window has room for is still laid out whole', () => {
  const places = placesOf(fleet(Array(60).fill(1)));
  expect(arrange(places, seaOf(sceneOf(760, 1000), 760, 1000, 60 * 7.5)).isles.length).toBe(60);
}, 20000);

test('an empty fleet is an empty sea', () => {
  expect(lay(1080, 1890, placesOf(new Map())).isles).toEqual([]);
});

test.each([[1512, 982], [2560, 1440], [5120, 1440]])('%i x %i: beside the coast the ways of light run apart', (w, h) => {
  const places = placesOf(fleet(USUAL));
  const scene = sceneOf(w, h, 0.14);
  const at = ([x, y]) => ({ x: scene.box[0] + x * scene.box[2], y: scene.box[1] + y * scene.box[3] });
  const ways = coastWays(lay(w, h, places), at(WORLDS.wide.pool), WORLDS.wide.coast.map(at), 7.5);
  const level = scene.box[3] * 0.5; // where each climbing way crosses the middle of the picture
  const xs = [...ways.values()].flatMap((pts) => {
    const i = pts.findIndex((p, n) => n && pts[n - 1].y >= level && p.y < level);
    return i < 0 ? [] : [pts[i].x];
  }).sort((a, b) => a - b);
  expect(xs.length).toBeGreaterThan(1);
  expect(xs.slice(1).filter((x, i) => x - xs[i] < 5)).toEqual([]);
});

test.each(SIZES)('%i x %i: the words and the controls stand clear of each other', (w, h) => {
  const { talk, controls } = sceneOf(w, h);
  expect(talk.x).toBeGreaterThanOrEqual(0);
  expect(talk.x + talk.w).toBeLessThanOrEqual(w - controls.w);
});
