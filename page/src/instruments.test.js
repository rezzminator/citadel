// The instruments' pure half: what each counts and where each may stand.
import { expect, test } from 'bun:test';
import { fleetOf, heardOf, machinesOf, modelsOf, needsOf, sentOf, shortAge, slotsOf, spreadOf, workOf } from './instruments.js';

const NOW = 2_000_000_000;
const rows = new Map(
  [
    ['m:a', { id: 'm:a', name: 'alpha', project: 'atlas', machine: 'm', state: 'working', since: NOW - 600 }],
    ['m:b', { id: 'm:b', name: 'beta', project: 'atlas', machine: 'm', state: 'working', since: NOW - 30 }],
    ['m:c', { id: 'm:c', name: 'gamma', project: 'quill', machine: 'm', state: 'waiting', since: NOW - 120 }],
    ['n:d', { id: 'n:d', name: 'delta', project: 'quill', machine: 'n', state: 'error', since: NOW - 7200 }],
    ['n:e', { id: 'n:e', name: 'eta', project: 'quill', machine: 'n', state: 'idle', since: null }],
    ['n:f', { id: 'n:f', name: 'phi', project: 'quill', machine: 'n', state: 'dead', since: NOW - 90000 }],
  ],
);

test.each([[5, 'now'], [240, '4m'], [7300, '2h'], [3 * 86400, '3d'], [30 * 86400, '4w'], [200 * 86400, '6mo'], [Infinity, ''], [null, '']])('an idle time of %s reads %s', (s, words) => {
  expect(shortAge(s)).toBe(words);
});

test('the fleet counts each chat once, and a machine counts only its live chats', () => {
  const fleet = fleetOf(rows);
  expect([fleet.working, fleet.waiting, fleet.stalled, fleet.idle, fleet.ended, fleet.total]).toEqual([2, 1, 1, 1, 1, 6]);
  expect([...fleet.machines]).toEqual([['m', 3], ['n', 2]]);
  expect(machinesOf(rows)).toEqual([
    { name: 'm', working: 2, waiting: 1, stalled: 0, failed: 0, idle: 0, live: 3 },
    { name: 'n', working: 0, waiting: 0, stalled: 1, failed: 1, idle: 1, live: 2 },
  ]);
  const models = new Map([['a', { state: 'idle', model: 'claude-x-1' }], ['b', { state: 'working', model: 'maker/x-1' }], ['c', { state: 'dead', model: 'y' }], ['d', { state: 'idle' }]]);
  expect(modelsOf(models)).toEqual([{ name: 'x-1', n: 2 }]);
});

test('the spread counts the idle alone: not the ones at work, nor the ended, nor those whose idle time nobody knows', () => {
  expect(spreadOf(rows, NOW).filter((b) => b.n)).toEqual([{ label: '<5m', n: 1 }, { label: '<6h', n: 1 }]);
});

test('who needs him: waiting and stopped on an error, the longest first', () => {
  expect(needsOf(rows, NOW).map((c) => c.name)).toEqual(['delta', 'gamma']);
});

test('who is at work: the longest at it first', () => {
  expect(workOf(rows, NOW).map((c) => c.name)).toEqual(['alpha', 'beta']);
});

test('what was heard and sent stands newest first, under the chat’s name even after it left the fleet', () => {
  const heard = heardOf(new Map([['m:a', { head: 'done', t: NOW - 60 }], ['m:gone', { head: 'late', t: NOW - 5 }]]), rows, NOW);
  expect(heard.map((x) => [x.name, x.words])).toEqual([['gone', 'late'], ['alpha', 'done']]);
  const sent = sentOf(new Map([['m:b', [{ text: 'one', t: NOW - 90 }, { text: 'two', t: NOW - 10 }]]]), rows, NOW);
  expect(sent.map((x) => x.words)).toEqual(['two', 'one']);
});

const overlap = (a, b) => a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;

test.each([
  ['a laptop', { x: 378, y: 50, w: 1134, h: 858 }, 1],
  ['a very wide screen', { x: 594, y: 66, w: 4526, h: 1286 }, 1.35],
])('on %s every instrument stands inside the free ground and none over another', (_, free, z) => {
  const slots = Object.values(slotsOf(free, { needs: 6, limit: true, chats: 200, idle: 90, work: 45, heard: 9, sent: 9, z }));
  expect(slots.length).toBeGreaterThanOrEqual(4);
  for (const [i, a] of slots.entries()) {
    expect([a.x >= free.x, a.y >= free.y, a.x + a.w <= free.x + free.w, a.y + a.h <= free.y + free.h]).toEqual([true, true, true, true]);
    for (const b of slots.slice(i + 1)) expect(overlap(a, b)).toBe(false);
  }
});

test('an instrument with nothing to say has no place, and a small window has none at all', () => {
  const free = { x: 378, y: 50, w: 1134, h: 858 };
  expect(Object.keys(slotsOf(free, {}))).toEqual([]);
  expect(Object.keys(slotsOf({ x: 0, y: 0, w: 390, h: 500 }, { needs: 3, limit: true, chats: 9 }))).toEqual([]);
});

test('"Needs you" grows a line for each name too long for one, and keeps its row count', () => {
  const free = { x: 378, y: 50, w: 1134, h: 858 };
  const has = { needs: 6, chats: 20, needNames: ['short', 'x'.repeat(45), 'short too'], widthOf: (name) => name.length * 6.4 };
  const plain = slotsOf(free, { ...has, widthOf: undefined }).needs;
  const tall = slotsOf(free, has).needs;
  expect([plain.rows, tall.rows]).toEqual([4, 4]);
  expect(tall.h - plain.h).toBe(17);
  expect(tall.y + tall.h).toBe(plain.y + plain.h);
});

test('on a wide screen every machine stands under the list at work, however long that list is', () => {
  for (const work of [1, 19, 45, 200]) {
    const slots = slotsOf({ x: 594, y: 80, w: 4526, h: 1234 }, { chats: 200, work, machines: 2, z: 1.35 });
    expect([work, slots.machines?.rows]).toEqual([work, 2]);
  }
});

test('a column list grows by its wrapped names and by the line that says how many are left out', () => {
  const free = { x: 594, y: 80, w: 4526, h: 1234 };
  const names = ['x'.repeat(60), ...Array(6).fill('short')];
  const has = { work: 7, workNames: names, widthOf: (name) => name.length * 6.4 };
  const height = (given) => Object.values(slotsOf(free, given)).map(({ h, rows }) => [Math.round(h), rows]);
  expect(height(has)).toEqual([[211, 7]]); // 40 + 7 rows of 22 + a second line of 17
  expect(height({ heard: 7 })).toEqual([[474, 7]]);
  expect(height({ heard: 8 })).toEqual([[492, 7]]); // and 18 for "and 1 more"
});
