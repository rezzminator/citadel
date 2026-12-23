import { expect, test } from 'bun:test';
import { readFileSync } from 'node:fs';
import { arrange, heartBlocks, kindOf, messageOf, onWall, OUTER, quartersOf, roadOf, rowsOf, OCTAGON, scaleOf } from './layout.js';
import { blank, fold } from './store.js';

const NOW = 2_000_000_000;
const HOUR = 3600;
const measure = (text, kind) => text.length * (kind === 'quarter' ? 10 : 7) + 2;
const VIEW = { x: 438, y: 45, w: 1074, h: 869 }; // what a 1512x982 window leaves the citadel

// An invented fleet: `sizes` chats per project, each project as idle as `ages` says.
function fleet(sizes, ages, states = () => 'idle') {
  const projects = ['atlas', 'harbor', 'quill', 'ember', 'meadow', 'orchard', 'lantern', 'copper', 'juniper', 'saffron', 'willow'];
  const rows = new Map();
  let n = 0;
  sizes.forEach((size, p) => {
    for (let i = 0; i < size; i += 1) {
      const id = `x:${n}`;
      rows.set(id, { id, name: `chat ${n} about ${projects[(p + i) % projects.length]}`, project: projects[p % projects.length] + (p >= projects.length ? p : ''), state: states(n), since: NOW - ages[p % ages.length] - i * 60 });
      n += 1;
    }
  });
  return rows;
}

const SIZES = [7, 6, 5, 2, 2, 2, 1, 1, 1, 1, 1]; // 29 chats in 11 projects
const AGES = [0, 90, 1.5 * HOUR, 3 * HOUR, 23 * HOUR, 84 * HOUR, 107 * HOUR, 249 * HOUR, 314 * HOUR, 370 * HOUR, 415 * HOUR];
const box = (p) => ({ x: p.x - p.w / 2, y: p.y - p.h / 2, w: p.w, h: p.h });
const overlap = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

function crowded(layout) {
  const boxes = layout.places.map(box);
  const found = [];
  boxes.forEach((a, i) => {
    boxes.slice(i + 1).forEach((b, j) => overlap(a, b) && found.push(`${layout.places[i].name} on ${layout.places[i + 1 + j].name}`));
    heartBlocks(layout.frame).forEach((t) => overlap(a, t) && found.push(`${layout.places[i].name} on the heart`));
  });
  return found;
}

test('29 chats in 11 quarters: every name stands on its own row, nothing overlaps, nothing leaves the view', () => {
  const layout = arrange(quartersOf(fleet(SIZES, AGES), NOW), VIEW, { font: 12.8, measure });
  expect(layout.places.map((p) => p.mode)).toEqual(SIZES.map(() => 'full'));
  expect(crowded(layout)).toEqual([]);
  for (const place of layout.places) {
    const b = box(place);
    expect([b.x >= VIEW.x, b.y >= VIEW.y, b.x + b.w <= VIEW.x + VIEW.w, b.y + b.h <= VIEW.y + VIEW.h]).toEqual([true, true, true, true]);
    for (const row of rowsOf(place, 12.8)) {
      expect(row.named).toBe(true);
      expect(row.nameX + measure(row.chat.name, 'chat')).toBeLessThanOrEqual(b.x + b.w);
      expect(row.y).toBeGreaterThan(b.y);
      expect(row.y).toBeLessThan(b.y + b.h);
    }
  }
});

test('a quarter stands by its freshest chat: clearly fresher is never farther from the heart', () => {
  const { places } = arrange(quartersOf(fleet(SIZES, AGES), NOW), VIEW, { font: 12.8, measure });
  const out = places.flatMap((a) => places.filter((b) => a.age < b.age * 0.8 - 90 && a.rho >= b.rho).map((b) => `${a.name} outside ${b.name}`));
  expect(out).toEqual([]);
});

test('the same fleet in another order stands in the same places', () => {
  const rows = fleet(SIZES, AGES);
  const places = (given) => arrange(quartersOf(given, NOW), VIEW, { font: 12.8, measure }).places;
  expect(places(new Map([...rows].reverse()))).toEqual(places(rows));
});

test('a reloaded page, given the places it kept, stands every project where it was', () => {
  const rows = fleet(SIZES, AGES);
  const options = { font: 12.8, measure };
  // places with a past: a project that stood here before has since gone
  const before = arrange(quartersOf(fleet([...SIZES, 4], [...AGES, 30]), NOW), VIEW, options);
  const running = arrange(quartersOf(rows, NOW), VIEW, { ...options, previous: new Map(before.places.map((p) => [p.key, p])) });
  const kept = JSON.parse(JSON.stringify(running.places.map((p) => [p.key, { theta: p.theta, rho: p.rho, want: p.want }])));
  const reloaded = arrange(quartersOf(new Map([...rows].reverse()), NOW + 5), VIEW, { ...options, previous: new Map(kept) });
  const stands = (layout) => layout.places.map((p) => [p.key, p.x, p.y]);
  expect(stands(reloaded)).toEqual(stands(running));
});

test.each([
  ['the same as when it was placed: it stays on that spot', 0, [0.8, 0.5]],
  ['just inside the step a wall is searched by: it stays', -0.019, [0.8, 0.5]],
  ['moved on by more than a step: it is placed again, on the same side', -0.021, [0.9, 0.5]],
])('a project whose time asks %s', (_, drift, [rho, theta]) => {
  const rows = fleet([2], [HOUR]);
  const [first] = arrange(quartersOf(rows, NOW), VIEW, { font: 12.8, measure }).places;
  const kept = new Map([[first.key, { theta: 0.5, rho: 0.8, want: first.want + drift }]]);
  const [again] = arrange(quartersOf(rows, NOW), VIEW, { font: 12.8, measure, previous: kept }).places;
  expect([Math.round(again.rho * 10) / 10, Math.round(again.theta * 10) / 10]).toEqual([rho, theta]);
});

test('the road from the heart outward is left open, so the walls read as one scale of time', () => {
  const layout = arrange(quartersOf(fleet(SIZES, AGES), NOW), VIEW, { font: 12.8, measure });
  const road = roadOf(layout.frame, 12.8);
  expect(layout.places.filter((p) => overlap(box(p), road)).map((p) => p.name)).toEqual([]);
});

test('a project gone to keeps every name even among 200 chats, and no plate lies on another', () => {
  const quarters = quartersOf(fleet(Array(9).fill(22), AGES), NOW);
  // the laptop's free ground with the three corner instruments kept
  const free = { x: 378, y: 50, w: 1134, h: 858 };
  const blocks = [{ x: 392, y: 56, w: 248, h: 134 }, { x: 1250, y: 56, w: 248, h: 134 }, { x: 1250, y: 772, w: 248, h: 128 }];
  const options = { font: 13, measure, blocks, word: WORD };
  const whole = arrange(quarters, free, options);
  const previous = new Map(whole.places.map((p) => [p.key, p]));
  for (const { key } of quarters) {
    const layout = arrange(quarters, free, { ...options, previous, focus: key });
    const gone = layout.places.find((p) => p.key === key);
    expect([key, gone.mode, rowsOf(gone, 13).every((row) => row.named)]).toEqual([key, 'full', true]);
    const boxes = layout.places.map(box);
    expect(boxes.flatMap((a, i) => boxes.slice(i + 1).filter((b) => overlap(a, b)))).toEqual([]);
  }
});

test('200 chats still stand without overlapping', () => {
  const layout = arrange(quartersOf(fleet(Array(20).fill(10), AGES, (n) => (n % 17 === 5 ? 'waiting' : 'idle')), NOW), VIEW, { font: 12.8, measure });
  expect(layout.places.reduce((n, p) => n + p.chats.length, 0)).toBe(200);
  expect(crowded(layout)).toEqual([]);
});

test.each([
  [3 * HOUR, 'longest idle: 3 hours'],
  [35 * 86400, 'longest idle: 5 weeks'],
])('the outermost wall is the longest-idle chat (%i s), and says so', (longest, words) => {
  const rows = fleet([2, 1], [0, longest]);
  rows.set('x:dead', { id: 'x:dead', name: 'gone long ago', project: 'atlas', state: 'killed', since: NOW - longest * 10 });
  const { walls } = arrange(quartersOf(rows, NOW), VIEW, { font: 12.8, measure });
  expect(walls.at(-1)).toEqual({ age: longest, words, rho: OUTER, outer: true });
  const inner = walls.slice(0, -1);
  expect(inner.length).toBeGreaterThan(0);
  for (const [i, wall] of inner.entries()) {
    expect(wall.age).toBeLessThan(longest);
    expect(wall.rho).toBeLessThan(i + 1 < inner.length ? inner[i + 1].rho : OUTER);
    if (i) expect(wall.age).toBeGreaterThan(inner[i - 1].age);
  }
});

test('a message runs out of the heart to the chat it is sent to, and back from a chat that speaks', () => {
  const rows = new Map([['m:1', { id: 'm:1', name: 'alpha' }]]);
  expect(messageOf({ kind: 'deed.start', tool: 'chat_send', args: { chat: 'alpha' } }, rows)).toEqual({ chat: 'm:1', out: true });
  expect(messageOf({ kind: 'deed.start', tool: 'chat_new', args: { name: 'alpha' } }, rows)).toEqual({ chat: 'm:1', out: true });
  expect(messageOf({ kind: 'chat.told', sender: 'alpha', text: 'done' }, rows)).toEqual({ chat: 'm:1', out: false });
  expect(messageOf({ kind: 'chat.answered', chat: 'm:1' }, rows)).toEqual({ chat: 'm:1', out: false });
  expect(messageOf({ kind: 'chat.answered', chat: 'm:1' }, rows, () => false)).toBeNull();
  expect(messageOf({ kind: 'chat.told', sender: 'nobody here' }, rows)).toBeNull();
  expect(messageOf({ kind: 'deed.start', tool: 'chat_read', args: { chat: 'alpha' } }, rows)).toBeNull();
});

test('the ramparts are the keep’s own octagon: a point at a given rho lies on the outline, so inside and outside stay true', () => {
  const frame = { x: 100, y: 50, ax: 400, ay: 200 };
  for (let i = 0; i < 360; i += 1) {
    const p = onWall(frame, 0.5, (i / 360) * Math.PI * 2);
    const q = onWall(frame, 1, (i / 360) * Math.PI * 2);
    expect(q.x - 100).toBeCloseTo((p.x - 100) * 2, 6);
    expect(Math.abs(q.x - 100)).toBeLessThanOrEqual(400.001);
    expect(Math.abs(q.y - 50)).toBeLessThanOrEqual(200.001);
  }
  expect(OCTAGON).toHaveLength(8);
  // flat to the front, back and sides: the four flats reach exactly the frame's axes
  for (const [deg, x, y] of [[0, 500, 50], [90, 100, 250], [180, -300, 50], [270, 100, -150]]) {
    const p = onWall(frame, 1, (deg * Math.PI) / 180);
    expect(p.x).toBeCloseTo(x, 6);
    expect(p.y).toBeCloseTo(y, 6);
  }
});

test('the conversation takes at most 30 % of a 1512 window and up, and its speech stays 13 px or more', () => {
  const css = readFileSync(new URL('./style.css', import.meta.url), 'utf8');
  const value = (name) => new RegExp(`\\n\\s*${name}:\\s*([^;]+);`).exec(css)[1];
  // the column is clamp(low, 25vw / z, high) px, drawn z times as large: what it takes of the window
  const [, low, share, high] = /^clamp\((\d+)px, calc\((\d+)vw \/ var\(--z\)\), (\d+)px\)$/.exec(value('--col'));
  expect(value('--read')).toBe('var(--u)');
  expect(parseFloat(/^clamp\((\d+)px,/.exec(value('--u'))[1])).toBeGreaterThanOrEqual(13);
  for (const [width, height] of [[1512, 982], [1920, 1080], [2560, 1440], [5120, 1440]]) {
    const z = scaleOf(width, height);
    const used = Math.min(+high, Math.max(+low, (width * share) / 100 / z)) * z;
    expect(used / width).toBeLessThanOrEqual(0.3);
  }
});

test.each([
  ['beside a known one', 'idle', NOW - HOUR, HOUR, 'longest idle: 60 minutes'],
  ['alone', 'idle', null, Infinity, 'idle since when unknown'],
])('a chat idle since nobody knows when is never drawn as fresh: %s', (_, state, known, age, words) => {
  const rows = new Map([['m:1', { id: 'm:1', name: 'unseen', project: 'atlas', state, since: null }]]);
  if (known) rows.set('m:2', { id: 'm:2', name: 'seen', project: 'atlas', state: 'idle', since: known });
  const quarters = quartersOf(rows, NOW);
  expect([quarters[0].age, arrange(quarters, VIEW, { font: 12.8, measure }).walls.at(-1).words]).toEqual([age, words]);
  expect(quarters[0].chats.find((c) => c.id === 'm:1').age).toBe(Infinity);
});

test('a chat that ended leaves the picture', () => {
  const row = (id) => ({ id, name: id, project: 'atlas', state: 'working', since: NOW });
  const state = fold(blank(), { seq: 1, t: NOW, kind: 'fleet.snapshot', chats: [row('m:1'), row('m:2')], failures: [] });
  fold(state, { seq: 2, t: NOW, kind: 'fleet.change', chat: 'm:1', row: null });
  expect(quartersOf(state.rows, NOW).flatMap((q) => q.chats.map((c) => c.id))).toEqual(['m:2']);
});

test('each state of a chat has its light, one that stopped on an error is not drawn as idle', () => {
  expect(['working', 'waiting', 'blocked', 'dead', 'quiet', 'error', 'idle'].map(kindOf)).toEqual([1, 2, 2, 3, 4, 4, 0]);
});

test.each([
  ['the laptop', 1512, 982, 1],
  ['a smaller window', 1024, 700, 1],
  ['the very wide monitor', 5120, 1440, 1.35],
  ['a portrait monitor', 1080, 1920, 1],
])('the page is drawn at its own size on %s', (_, w, h, z) => {
  expect(scaleOf(w, h)).toBe(z);
});

// A busy day in shape: [chats, the freshest one's idle seconds, its longest name, its project's name], in letters.
const BUSY = [[11, 0, 41, 10], [7, 0, 46, 15], [6, 0, 27, 8], [6, 0, 10, 9], [3, 0, 30, 9], [3, 0, 35, 4], [2, 300, 7, 13], [2, 4400, 27, 15], [2, 65000, 7, 7], [1, 14500, 26, 11], [1, 52000, 7, 7], [1, 0, 8, 3], [1, 0, 11, 2]];
const WORD = { w: 236, h: 60 }; // what stands written under the keep
const LAPTOP = { x: 378, y: 52, w: 1020, h: 760 }; // a laptop window with its bars

test('a busy day keeps every name on a laptop window: the keep draws in before a name is given up', () => {
  const rows = new Map();
  BUSY.forEach(([chats, age, longest, project], p) => {
    for (let i = 0; i < chats; i += 1) {
      const id = `x:${p}.${i}`;
      rows.set(id, { id, name: (i ? `${i} ` : '').padEnd(i ? Math.round(longest * 0.6) : longest, 'n'), project: `p${p}`.padEnd(project, 'r'), state: 'idle', since: NOW - age - i * 60 });
    }
  });
  // the page's names are a condensed face: about 6.4 px a letter at this size
  const narrow = (text, kind) => text.length * (kind === 'quarter' ? 10 : 6.4) + 2;
  const layout = arrange(quartersOf(rows, NOW), LAPTOP, { font: 13, measure: narrow, word: WORD });
  expect(layout.places.map((p) => p.mode)).toEqual(layout.places.map(() => 'full'));
  expect(crowded(layout)).toEqual([]);
});
