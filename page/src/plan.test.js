// Where everything stands: nothing covers anything, nobody moves for others, and every way of light ends at its chat.
import { expect, test } from 'bun:test';
import { between, columns, plan, route, zoom } from './plan.js';

const fleet = (...sizes) => sizes.map((n, p) => ({ project: `p${p}`, chats: Array.from({ length: n }, (_, i) => `here:p${p}-${i}`) }));
const cross = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

test.each([
  [390, 844, [11, 7, 3]],
  [900, 1000, [12, 10, 8, 2, 1]],
  [1202, 1310, [11, 7, 6, 7, 3, 2, 2, 2, 2, 1, 1, 1]],
  [1512, 982, [40, 30, 1]],
  [5120, 1440, [11, 7, 6, 7, 3, 2, 2, 2, 2, 1, 1, 1]],
])('on %i by %i no hall covers another, every chat stands in its own hall and all lie on the stage', (width, height, sizes) => {
  const halls = fleet(...sizes), p = plan({ width, height, halls });
  expect([p.halls.length, p.seats.size]).toEqual([sizes.length, sizes.reduce((a, b) => a + b)]);
  const boxes = [...p.halls, ...p.wells.map((w) => ({ project: 'shaft', x: w.x, y: w.y, w: w.w, h: w.foot - w.y }))];
  expect(boxes.flatMap((a, i) => boxes.slice(i + 1).filter((b) => cross(a, b)).map((b) => [a.project, b.project]))).toEqual([]);
  const seats = [...p.seats.values()];
  expect(seats.flatMap((a, i) => seats.slice(i + 1).filter((b) => cross(a, b)).map((b) => [a.id, b.id]))).toEqual([]);
  const outside = (s, b) => s.x < b.x || s.x + s.w > b.x + b.w + 0.01 || s.y < b.y || s.y + s.h > b.y + b.h + 0.01;
  expect(seats.filter((s) => outside(s, s.hall) || !halls.find((h) => h.project === s.hall.project).chats.includes(s.id)).map((s) => s.id)).toEqual([]);
  expect(p.halls.filter((h) => h.x < 0 || h.x + h.w > width || h.y < p.ground).map((h) => h.project)).toEqual([]);
});

test('a hall keeps its column when others come and go; a new one takes the shortest', () => {
  expect(columns(fleet(6, 4, 2), 2, 2)).toEqual({ p0: 0, p1: 1, p2: 1 });
  expect(columns([...fleet(6, 4, 2), { project: 'new', chats: ['here:x'] }], 2, 2, { p0: 1, p1: 1, p2: 1 })).toEqual({ p0: 1, p1: 1, p2: 1, new: 0 });
  expect(columns(fleet(1), 2, 2, { p0: 5 })).toEqual({ p0: 0 }); // that column is not there on this stage
  const halls = fleet(6, 4, 2), wide = plan({ width: 1202, height: 1310, halls }).columns, narrow = plan({ width: 390, height: 844, halls, kept: wide }).columns;
  expect(narrow).toEqual({ 1: { p0: 0, p1: 0, p2: 0 }, 2: { p0: 0, p1: 1, p2: 1 } }); // a phone's one column is not the wide window's
});

test.each([
  [fleet(2, 1), 1.4],
  [fleet(10, 10, 10, 10, 10, 10), 1.1],
  [fleet(40, 40, 40), 1], // these never fit: they scroll at their own size
])('the page is drawn as large as every hall still fits', (halls, u) => {
  expect(zoom(1920, 1080, halls)).toBe(u);
});

test('halls that all keep one side need more room than halls shared out', () => {
  const kept = { 2: Object.fromEntries(['p0', 'p1', 'p2', 'p3', 'p4', 'p5'].map((p) => [p, 0])) };
  expect([zoom(1920, 1080, fleet(3, 3, 3, 3, 3, 3)), zoom(1920, 1080, fleet(3, 3, 3, 3, 3, 3), kept)]).toEqual([1.4, 1.1]);
});

test('light goes from the tower to its chat, and from chat to chat without the tower', () => {
  const p = plan({ width: 1202, height: 1310, halls: fleet(6, 4, 2) }), seat = (id) => p.seats.get(id);
  const end = (s) => [s.x - 8, s.y + s.h - 14];
  const way = route(p, seat('here:p0-3'));
  expect([way[0], way.at(-1)]).toEqual([[p.axis, p.crown - 6], end(seat('here:p0-3'))]);
  for (const [a, b] of [['here:p0-0', 'here:p0-5'], ['here:p0-1', 'here:p1-2']]) {
    const across = between(p, { ...seat(a), hall: { ...seat(a).hall } }, seat(b)); // the scene hands over halls where they are drawn: copies
    expect([across[0], across.at(-1)]).toEqual([end(seat(a)), end(seat(b))]);
    expect(across.filter(([, y]) => y < p.ground)).toEqual([]);
    expect(across.some(([x]) => x === p.axis)).toBe(seat(a).hall !== seat(b).hall); // in one hall it never leaves it
  }
});
