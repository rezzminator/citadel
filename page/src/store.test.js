// The page's state is a fold of the journal: the invented call must fold to what it says,
// looking back must equal folding only that far, and every chat must get a place on the wall.
import { expect, test } from 'bun:test';
import { readFileSync } from 'node:fs';
import { Store, gone } from './store.js';
import { arrange, R_IN, R_OUT } from './towers.js';

const path = new URL('../fixtures/journal.jsonl', import.meta.url).pathname;
const events = readFileSync(path, 'utf8').trim().split('\n').map((l) => JSON.parse(l));
const loaded = (list) => {
  const store = new Store();
  store.load(list);
  return store;
};
const shown = (state) => JSON.stringify([state.lines, [...state.rows], [...state.orders], [...state.notes], [...state.gists], [...state.sent], state.call, state.usage]);

test('the invented call folds to its chronicle, fleet and memory', () => {
  const { state } = loaded(events);
  expect(state.seq).toBe(298);
  expect(state.lines.length).toBe(41);
  expect(state.lines[4]).toMatchObject({ id: 'u:c-20261221-173000:1', kind: 'user', typed: false, text: 'Which chats are working right now?', final: true });
  expect(state.lines[5]).toMatchObject({ id: 'd:c-20261221-173000:1', kind: 'deed', tool: 'fleet', running: false, ok: true, seconds: 0.9 });
  expect(state.rows.size).toBe(30);
  expect([...state.orders]).toEqual([[1, 'Answer in one or two short sentences.'], [3, 'Tell him when a chat has waited on him for more than five minutes.']]);
  expect([...state.gists.keys()]).toEqual(['here:beta', 'here:zeta']);
  expect([...state.sent.keys()]).toEqual(['here:beta']);
  expect(state.call).toMatchObject({ id: 'c-20261221-173000', voice: 'Charon', end: 1766338283.846, reason: 'hangup' });
  expect(state.usage.window).toBe(8800);
  expect(state.running.size).toBe(0);
});

test('events pushed one by one show what the same events loaded at once show', () => {
  const store = new Store();
  for (const ev of events) store.push(ev);
  expect(store.state.lines.length).toBe(41);
  expect(shown(store.state)).toBe(shown(loaded(events).state));
});

test('looking back shows the fold of the events up to that moment, and returning shows them all', () => {
  const store = loaded(events);
  store.seek(120);
  expect(store.state.seq).toBe(120);
  expect(store.state.lines.length).toBe(16);
  expect(shown(store.state)).toBe(shown(loaded(events.filter((ev) => ev.seq <= 120)).state));
  store.push({ ...events[297], seq: 299 }); // an event arriving while looking back is kept, not shown
  expect(store.state.seq).toBe(120);
  store.seek(null);
  expect(store.state.seq).toBe(299);
});

test('returning to now lays the engine state at its own moment and folds the newer events on top', () => {
  const base = {
    seq: 200,
    fleet: { rows: [{ id: 'here:beta', machine: 'here', name: 'beta', state: 'working' }], failures: [] },
    ledger: { orders: [{ n: 1, text: 'Answer briefly.' }], notes: [], watches: [{ chat: 'here:beta' }], storylines: { 'here:beta': { unheard: 2 } } },
  };
  const store = new Store();
  store.load(events, base);
  store.seek(120);
  store.seek(null);
  const { state } = store;
  expect([...state.rows.keys()]).toEqual(['here:beta', 'machine-two:xi', 'here:alpha']);
  expect(state.rows.get('here:beta').state).toBe('idle');
  expect([...state.orders]).toEqual([[1, 'Answer briefly.'], [3, 'Tell him when a chat has waited on him for more than five minutes.']]);
  expect([...state.watches]).toEqual([]);
  expect([...state.unheard]).toEqual([['here:beta', 2]]);
  expect(state.seq).toBe(298);
});

test('every chat gets a place inside its own machine’s stretch of the wall', () => {
  const rows = [...loaded(events).state.rows.values()];
  const { places, stretches } = arrange(rows);
  expect(stretches.map((s) => [s.name, s.rows.length])).toEqual([['here', 10], ['machine-two', 20]]);
  expect(stretches[0].a1).toBeLessThan(stretches[1].a0);
  expect(places.size).toBe(30);
  for (const row of rows) {
    const place = places.get(row.id);
    const stretch = stretches.find((s) => s.name === row.machine);
    expect(place.machine).toBe(row.machine);
    expect(place.a).toBeGreaterThan(stretch.a0);
    expect(place.a).toBeLessThan(stretch.a1);
    if (gone(row.state)) expect(place.r).toBe(R_OUT);
    else expect(Math.abs(place.r - R_IN)).toBeLessThanOrEqual(0.95);
  }
  const angles = rows.filter((r) => !gone(r.state)).map((r) => places.get(r.id).a);
  expect(new Set(angles).size).toBe(angles.length);
});

test('one chat alone stands in the middle of its stretch', () => {
  const row = { id: 'here:solo', machine: 'here', name: 'solo', state: 'idle', work: 1 };
  const { places, stretches } = arrange([row]);
  expect(places.get('here:solo')).toEqual({ a: (stretches[0].a0 + stretches[0].a1) / 2, r: R_IN, machine: 'here' });
});
