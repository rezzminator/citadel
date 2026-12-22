import { expect, test } from 'bun:test';
import { readFileSync } from 'node:fs';
import { arrange, heartBlocks, kindOf, messageOf, onWall, OUTER, quartersOf, roadOf, rowsOf, STAR } from './layout.js';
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
  ['the same as when it was placed: it stays on that spot', 0, [0.8, 0.3]],
  ['just inside the step a wall is searched by: it stays', -0.019, [0.8, 0.3]],
  ['moved on by more than a step: it is placed again, on the same side', -0.021, [0.9, 0.3]],
])('a project whose time asks %s', (_, drift, [rho, theta]) => {
  const rows = fleet([2], [HOUR]);
  const [first] = arrange(quartersOf(rows, NOW), VIEW, { font: 12.8, measure }).places;
  const kept = new Map([[first.key, { theta: 0.3, rho: 0.8, want: first.want + drift }]]);
  const [again] = arrange(quartersOf(rows, NOW), VIEW, { font: 12.8, measure, previous: kept }).places;
  expect([Math.round(again.rho * 10) / 10, Math.round(again.theta * 10) / 10]).toEqual([rho, theta]);
});

test('the road from the heart outward is left open, so the walls read as one scale of time', () => {
  const layout = arrange(quartersOf(fleet(SIZES, AGES), NOW), VIEW, { font: 12.8, measure });
  const road = roadOf(layout.frame, 12.8);
  expect(layout.places.filter((p) => overlap(box(p), road)).map((p) => p.name)).toEqual([]);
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

test('the ramparts are a star fort: a point at a given rho lies on the outline, so inside and outside stay true', () => {
  const frame = { x: 100, y: 50, ax: 400, ay: 200 };
  for (let i = 0; i < 360; i += 1) {
    const p = onWall(frame, 0.5, (i / 360) * Math.PI * 2);
    const q = onWall(frame, 1, (i / 360) * Math.PI * 2);
    expect(q.x - 100).toBeCloseTo((p.x - 100) * 2, 6);
    expect(Math.abs(q.x - 100)).toBeLessThanOrEqual(400.001);
    expect(Math.abs(q.y - 50)).toBeLessThanOrEqual(200.001);
  }
  const reach = (deg) => Math.hypot((onWall(frame, 1, (deg * Math.PI) / 180).x - 100) / 400, (onWall(frame, 1, (deg * Math.PI) / 180).y - 50) / 200);
  const salient = STAR.reduce((a, b) => (Math.hypot(a.x, a.y) > Math.hypot(b.x, b.y) ? a : b));
  expect(Math.hypot(salient.x, salient.y)).toBeGreaterThan(reach(90) * 1.15);
});

test('the conversation takes at most 30 % of a 1512 window and up, and its speech stays 13 px or more', () => {
  const css = readFileSync(new URL('./style.css', import.meta.url), 'utf8');
  const value = (name) => new RegExp(`\\n\\s*${name}:\\s*([^;]+);`).exec(css)[1];
  // one clamp(low, middle, high) of px and vw, as these two are written
  const at = (rule, width) => {
    const [low, middle, high] = /^clamp\((.*)\)$/
      .exec(rule)[1]
      .split(',')
      .map((part) => part.split('+').reduce((sum, term) => sum + (term.trim().endsWith('vw') ? (parseFloat(term) * width) / 100 : parseFloat(term)), 0));
    return Math.min(high, Math.max(low, middle));
  };
  expect(css).toContain('#convo { flex: 1; min-height: 0; display: flex; flex-direction: column; font-size: var(--read);');
  expect(value('--read')).toBe('var(--u)');
  for (const width of [1512, 1920, 2560, 5120]) expect(at(value('--col'), width) / width).toBeLessThanOrEqual(0.3);
  for (const width of [390, 1080, 1512, 5120]) expect(at(value('--u'), width)).toBeGreaterThanOrEqual(13);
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
