// The page's state is a fold of the journal: the invented call must fold to what it says,
// looking back must equal folding only that far, and every chat must get a place on the wall.
import { expect, test } from 'bun:test';
import { readFileSync } from 'node:fs';
import { Store, blank, fold, context, gone, heeded, meter, tightest } from './store.js';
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
  expect(state.seq).toBe(310);
  expect(state.lines.length).toBe(40);
  expect(state.lines[4]).toMatchObject({ id: 'u:c-20261221-173000:1', kind: 'user', typed: false, text: 'Which chats are working right now?', final: true });
  expect(state.lines[5]).toMatchObject({ id: 'd:c-20261221-173000:1', kind: 'deed', tool: 'fleet', running: false, ok: true, seconds: 0.9 });
  expect(state.rows.size).toBe(30);
  expect([...state.orders]).toEqual([[1, 'Answer in one or two short sentences.'], [3, 'Tell him when a chat has waited on him for more than five minutes.']]);
  expect([...state.gists.keys()]).toEqual(['here:beta', 'here:zeta']);
  expect([...state.sent.keys()]).toEqual(['here:beta']);
  expect(state.call).toMatchObject({ id: 'c-20261221-173000', voice: 'Ember', adapter: 'some-adapter', context: 131072, trigger: 104857, end: 1766338332.646, reason: 'hangup' });
  expect(state.usage.window).toBe(8800);
  expect(state.running.size).toBe(0);
});

test('events pushed one by one show what the same events loaded at once show', () => {
  const store = new Store();
  for (const ev of events) store.push(ev);
  expect(store.state.lines.length).toBe(40);
  expect(shown(store.state)).toBe(shown(loaded(events).state));
});

test('looking back shows the fold of the events up to that moment, and returning shows them all', () => {
  const store = loaded(events);
  store.seek(120);
  expect(store.state.seq).toBe(120);
  expect(store.state.lines.length).toBe(14);
  expect(shown(store.state)).toBe(shown(loaded(events.filter((ev) => ev.seq <= 120)).state));
  store.push({ ...events[309], seq: 311 }); // an event arriving while looking back is kept, not shown
  expect(store.state.seq).toBe(120);
  store.seek(null);
  expect(store.state.seq).toBe(311);
});

test('looking back at a call written before calls carried their context reads it from the settings', () => {
  const older = events.map((ev) => {
    if (ev.kind !== 'call.start') return ev;
    const { context: _c, trigger: _t, ...rest } = ev;
    return rest;
  });
  const store = new Store();
  store.load(older, { settings: { models: [{ id: 'models/some-live', label: 'Some Live', context: 4242, trigger: 3000 }] } });
  store.seek(120);
  expect(store.state.call.context).toBeUndefined();
  expect(store.state.rows.size).toBeGreaterThan(0); // its own fleet folded, so the engine's is not laid over it
  expect(context(store.state)).toBe(4242);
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
  expect(state.seq).toBe(310);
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

// m: used and steps as the engine wrote them at t = 100; line 1000
const m = { line: 1000, used: 700, steps: [[110, 500], [120, 300], [130, 0]], hold: null };
test.each([
  ['nothing has come back yet', 100, { used: 700, left: 300, back: 200, next: 10, clear: 30, held: 0 }],
  ['one second before the first step', 109, { used: 700, left: 300, back: 200, next: 1, clear: 21, held: 0 }],
  ['exactly at the first step it has returned', 110, { used: 500, left: 500, back: 200, next: 10, clear: 20, held: 0 }],
  ['one second after the first step', 111, { used: 500, left: 500, back: 200, next: 9, clear: 19, held: 0 }],
  ['exactly at the last step', 130, { used: 0, left: 1000, back: 0, next: 0, clear: 0, held: 0 }],
  ['after the last step', 131, { used: 0, left: 1000, back: 0, next: 0, clear: 0, held: 0 }],
])('meter: %s', (_, now, want) => {
  expect(meter(m, now)).toEqual(want);
});

test.each([
  ['used above the line leaves nothing', { ...m, line: 600 }, 100, { used: 700, left: 0, back: 200, next: 10, clear: 30, held: 0 }],
  ['held counts down', { ...m, hold: 123 }, 100, { used: 700, left: 300, back: 200, next: 10, clear: 30, held: 23 }],
  ['a hold that ends exactly now is over', { ...m, hold: 100 }, 100, { used: 700, left: 300, back: 200, next: 10, clear: 30, held: 0 }],
])('meter: %s', (_, one, now, want) => {
  expect(meter(one, now)).toEqual(want);
});

test('the tightest meter is the one closest to its line', () => {
  const quota = { meters: [{ ...m, limit: 'a' }, { limit: 'b', line: 20, used: 19, steps: [], hold: null }, { limit: 'c', line: 10, used: 1, steps: [], hold: null }] };
  expect(tightest(quota, 100).m.limit).toBe('b');
  expect(tightest(quota, 100).v).toEqual({ used: 19, left: 1, back: 0, next: 0, clear: 0, held: 0 });
  expect(tightest({ meters: [] }, 100)).toBe(null);
  expect(tightest(null, 100)).toBe(null);
});

test('the last quota event is the state, and the fixture reaches its passed line', () => {
  const { state } = loaded(events);
  expect(state.quota).toMatchObject({ adapter: 'some-adapter', provider: 'Somewhere', model: 'models/some-live' });
  expect(state.quota.meters.map((x) => [x.limit, x.published, x.line, x.basis, x.used])).toEqual([['tokens-minute', 30000, 60996, 'passed', 24619], ['sessions-day', 20, 20, 'published', 2]]);
  const at = meter(state.quota.meters[0], 1766338375.083);
  expect(at).toMatchObject({ used: 17249, left: 43747, back: 8171, held: 0 });
  expect(at.next).toBeCloseTo(5.131, 3);
  expect(at.clear).toBeCloseTo(16.063, 3);
});

test('a call without its own context takes its model’s from the settings', () => {
  const state = blank();
  fold(state, { kind: 'call.start', call: 'c-1', mode: 'audio', model: 'm-2', voice: 'v', t: 1 });
  expect(context(state)).toBe(0);
  state.settings = { models: [{ id: 'm-1', context: 100 }, { id: 'm-2', context: 200 }] };
  expect(context(state)).toBe(200);
  fold(state, { kind: 'call.start', call: 'c-2', mode: 'audio', model: 'm-2', voice: 'v', t: 2, context: 300, trigger: 250 });
  expect(context(state)).toBe(300);
});

// an answer is words and a bell only when the owner asked about its chat
const answered = (state, chat, extra = {}) => fold(state, { kind: 'chat.answered', seq: state.seq + 1, t: 5, chat, head: 'h', chars: 1, seconds: 1, watched: false, ...extra });
const deedOn = (state, tool, chat, deed) => fold(state, { kind: 'deed.start', call: 'c-1', seq: state.seq + 1, t: 4, deed, tool, args: {}, chat });
test.each([
  ['nobody asked', [], false],
  ['the event says watched', [{ watched: true }], true],
  ['the voice read it', [['chat_read', 'here:a']], true],
  ['the voice checked it', [['chat_status', 'here:a']], true],
  ['the voice sent to it', [['chat_send', 'here:a']], true],
  ['the voice read another chat', [['chat_read', 'here:b']], false],
  ['the voice only noted on it', [['note', 'here:a']], false],
  ['a watch is on', [{ watch: true }], true],
])('an answer on a chat where %s', (_, steps, shown) => {
  const state = blank();
  fold(state, { kind: 'call.start', call: 'c-1', mode: 'audio', model: 'm', voice: 'v', t: 1 });
  let extra = {};
  steps.forEach((step, i) => {
    if (Array.isArray(step)) deedOn(state, step[0], step[1], i + 1);
    else if (step.watch) fold(state, { kind: 'watch', chat: 'here:a', on: true, seq: 9, t: 3 });
    else extra = step;
  });
  const before = state.lines.length;
  answered(state, 'here:a', extra);
  expect(state.lines.length - before).toBe(shown ? 1 : 0);
  expect(heeded(state, { chat: 'here:a', ...extra })).toBe(shown);
  expect(state.answers.get('here:a').head).toBe('h'); // its tower hears of it either way
});

test('a new call forgets which chats the voice touched', () => {
  const state = blank();
  fold(state, { kind: 'call.start', call: 'c-1', mode: 'audio', model: 'm', voice: 'v', t: 1 });
  deedOn(state, 'chat_read', 'here:a', 1);
  fold(state, { kind: 'call.start', call: 'c-2', mode: 'audio', model: 'm', voice: 'v', t: 9 });
  expect(heeded(state, { chat: 'here:a' })).toBe(false);
});

test('the engine’s limits and settings are laid over the state', () => {
  const state = blank();
  const api = { quota: { adapter: 'a', provider: 'P', model: 'm', meters: [] }, settings: { label: 'L' } };
  const store = new Store();
  store.load([], api);
  expect(store.state.quota).toEqual(api.quota);
  expect(store.state.settings).toEqual({ label: 'L' });
  expect(state.quota).toBe(null);
});
