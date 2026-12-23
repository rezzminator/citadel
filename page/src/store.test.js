// The page's state is a fold of the journal: the invented call must fold to what it says,
// looking back must equal folding only that far, and every chat must get a place on the wall.
import { lostOf } from './realm.js';
import { expect, test } from 'bun:test';
import { readFileSync } from 'node:fs';
import { Store, blank, fold, context, frontierOf, gone, heeded, meter, seed, tightest, laneChain, byLane, plain } from './store.js';
import { called } from './dom.js';
import { memoriesOf } from './memories.js';

const path = new URL('../fixtures/journal.jsonl', import.meta.url).pathname;
const events = readFileSync(path, 'utf8').trim().split('\n').map((l) => JSON.parse(l));
const loaded = (list) => {
  const store = new Store();
  store.load(list);
  return store;
};
const shown = (state) => JSON.stringify([state.lines, [...state.rows], [...state.orders], [...state.memories], [...state.gists], [...state.sent], state.call, state.usage]);

test('the invented call folds to its chronicle, fleet and memory', () => {
  const { state } = loaded(events);
  expect(state.seq).toBe(312);
  expect(state.lines.length).toBe(39);
  expect(state.lines[4]).toMatchObject({ id: 'u:c-20261221-173000:1', kind: 'user', typed: false, text: 'Which chats are working right now?', final: true });
  expect(state.lines[5]).toMatchObject({ id: 'd:c-20261221-173000:1', kind: 'deed', tool: 'fleet', running: false, ok: true, seconds: 0.9 });
  expect(state.rows.size).toBe(30);
  expect([...state.orders]).toEqual([[1, 'Answer in one or two short sentences.'], [3, 'Tell him when a chat has waited on him for more than five minutes.']]);
  expect([...state.gists.keys()]).toEqual(['here:beta', 'here:zeta']);
  expect([...state.sent.keys()]).toEqual(['here:beta']);
  expect(state.call).toMatchObject({ id: 'c-20261221-173000', voice: 'Ember', adapter: 'some-adapter', context: 131072, trigger: 104857, end: 1766338332.646, reason: 'hangup' });
  expect(state.usage.window).toBe(7100); // the lowest of the last readings
  expect(state.running.size).toBe(0);
});

test('events pushed one by one show what the same events loaded at once show', () => {
  const store = new Store();
  for (const ev of events) store.push(ev);
  expect(store.state.lines.length).toBe(39);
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
    ledger: { orders: [{ n: 1, text: 'Answer briefly.' }], watches: [{ chat: 'here:beta' }], storylines: {} },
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
  expect(state.seq).toBe(312);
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
  ['the voice renamed it', [['chat_rename', 'here:a']], true],
  ['the voice read another chat', [['chat_read', 'here:b']], false],
  ['the voice only wrote a memory about it', [['memory_write', 'here:a']], false],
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
  expect(state.answers.get('here:a').head).toBe('h'); // its light in the citadel hears of it either way
});

test('a voice picked on the open call becomes the call’s voice, and another call’s pick changes nothing', () => {
  const state = blank();
  fold(state, { kind: 'call.start', call: 'c-1', mode: 'audio', model: 'm', voice: 'Puck', t: 1 });
  fold(state, { kind: 'call.voice', call: 'c-0', voice: 'Kore', t: 2 });
  expect(state.call.voice).toBe('Puck');
  fold(state, { kind: 'call.voice', call: 'c-1', voice: 'Zephyr', t: 3 });
  expect(state.call.voice).toBe('Zephyr');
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

test('the frontier folds per lane from its events, seeds from the engine and a compaction is one quiet line', () => {
  const state = blank();
  const kept = (op, section, n, title, text, lane = 'main') => ({ seq: n, t: 1, kind: 'memory.frontier', lane, op, section, n, title, text, by: 'voice' });
  for (const ev of [
    kept('add', 'goals', 1, 'Split export', 'By month.'),
    kept('add', 'findings', 2, 'Row count', '412 rows, from alpha.'),
    kept('edit', 'goals', 1, 'Split export', 'By month and year.'),
    kept('remove', 'findings', 2, null, null),
    kept('next', 'next', 0, null, 'Read alpha.'),
    kept('add', 'goals', 1, 'Other lane', 'Elsewhere.', 'l-2'),
    { seq: 9, t: 2, kind: 'memory.compact', lane: 'main', call: 'c-1', add: 3, edit: 2, remove: 1, window: 92400, chars: 9800 },
    { seq: 10, t: 3, kind: 'memory.compact', lane: 'main', call: 'c-1', add: 0, edit: 0, remove: 0, window: 92400, chars: 9800 },
  ]) fold(state, ev);
  expect([[...frontierOf(state, 'main').goals], [...frontierOf(state, 'main').findings], frontierOf(state, 'main').next]).toEqual([[[1, { title: 'Split export', text: 'By month and year.', by: 'voice' }]], [], 'Read alpha.']);
  expect(state.lines.filter((l) => l.kind === 'compact').map((l) => l.id)).toEqual(['k:9']);
  expect(frontierOf(state, 'l-2').goals.get(1).title).toBe('Other lane');
  expect(state.lines.at(-1)).toMatchObject({ id: 'k:9', kind: 'compact', add: 3, edit: 2, remove: 1, window: 92400, chars: 9800 });
  const seeded = seed(blank(), { frontier: { main: { goals: [{ n: 4, title: 'T', text: 'x', by: 'compaction' }], done: [], next: { text: 'Go.' } } } });
  expect([[...frontierOf(seeded, 'main').goals], frontierOf(seeded, 'main').next]).toEqual([[[4, { title: 'T', text: 'x', by: 'compaction' }]], 'Go.']);
});

test('the tabs follow the engine: seeded from its state, then each lanes event, and a call knows its lane', () => {
  const state = blank();
  seed(state, { lanes: { lanes: [{ id: 'main', name: 'Citadel', waiting: 0, memory: 2 }], focused: 'main', muted: true } });
  const seeded = structuredClone(state.lanes);
  fold(state, { seq: 1, t: 1, kind: 'lanes', lanes: [{ id: 'main', name: 'Citadel', waiting: 0, memory: 2 }, { id: 'l-1', name: 'Builds', waiting: 3, memory: 0 }], focused: 'l-1', muted: false });
  fold(state, { seq: 2, t: 2, kind: 'call.start', call: 'c-2', lane: 'l-1', mode: 'audio', model: 'm', voice: 'v', adapter: 'a', context: 1, trigger: 1 });
  fold(state, { seq: 3, t: 3, kind: 'call.start', call: 'c-3', mode: 'audio', model: 'm', voice: 'v', adapter: 'a', context: 1, trigger: 1 });
  expect(seeded).toEqual({ lanes: [{ id: 'main', name: 'Citadel', waiting: 0, memory: 2 }], focused: 'main', muted: true });
  expect(state.lanes).toEqual({ lanes: [{ id: 'main', name: 'Citadel', waiting: 0, memory: 2 }, { id: 'l-1', name: 'Builds', waiting: 3, memory: 0 }], focused: 'l-1', muted: false });
  expect([state.call.id, state.call.lane]).toEqual(['c-3', 'main']); // a call from before lanes is main's
});

test.each([
  ['an engine that names its word', { wake: { word: 'Citadel', fault: null } }, { word: 'Citadel', fault: null }],
  ['an engine whose word cannot be heard', { wake: { word: 'Citadel', fault: 'no model' } }, { word: 'Citadel', fault: 'no model' }],
  ['an engine with the word off', { wake: { word: '', fault: null } }, { word: '', fault: null }],
  ['an engine that does not say', {}, null],
])('the wake word from %s', (_, api, want) => {
  expect(seed(blank(), api).wake).toEqual(want);
});

// GET /api/calls rows, newest first
const CALLS = [
  { call: 'c-6', lane: 'main', reason: null },
  { call: 'c-5', lane: 'l-1', reason: 'switched' },
  { call: 'c-4', lane: 'main', reason: 'switched' },
  { call: 'c-3', lane: 'l-1', reason: 'switched' },
  { call: 'c-2', lane: 'main', reason: 'switched' },
  { call: 'c-1', lane: 'main', reason: 'hangup' },
  { call: 'c-0', lane: 'gone', reason: 'idle' },
];

test.each([
  ['main', 'c-6', ['c-2', 'c-4', 'c-6']], // back and forth: every stretch since he last hung up
  ['l-1', 'c-5', ['c-3', 'c-5']],
  ['main', 'c-1', ['c-1']],
  ['main', 'c-9', []], // a call the list does not hold yet
])('a lane’s conversation is its open call and the calls a switch left before it (%s %s)', (lane, current, chain) => {
  expect(laneChain(CALLS, lane, current)).toEqual(chain);
});

test('past calls group by tab in tab order, a closed tab’s calls last', () => {
  const groups = byLane(CALLS, [{ id: 'l-1', name: 'Builds' }, { id: 'main', name: 'Citadel' }, { id: 'l-2', name: 'Empty' }]);
  expect(groups.map((g) => [g.name, g.calls.map((c) => c.call)])).toEqual([
    ['Builds', ['c-5', 'c-3']],
    ['Citadel', ['c-6', 'c-4', 'c-2', 'c-1']],
    ['gone (closed)', ['c-0']],
  ]);
});

test('looking back keeps the tabs and Mute as they are now, not as they stood then', () => {
  const lanes = (muted, waiting) => ({ lanes: [{ id: 'main', name: 'Citadel', waiting, memory: 0 }, { id: 'l-1', name: 'Builds', waiting: 0, memory: 0 }], focused: 'l-1', muted });
  const store = new Store();
  store.load([{ seq: 4, t: 90, kind: 'lanes', ...lanes(false, 7) }, { seq: 5, t: 100, kind: 'user.typed', call: 'c-1', turn: 1, text: 'hi' }], { seq: 6, lanes: lanes(true, 0) });
  store.seek(4);
  expect(store.state.lanes).toEqual(lanes(true, 0));
  store.push({ seq: 7, t: 110, kind: 'lanes', ...lanes(false, 1) });
  expect(store.state.lanes).toEqual(lanes(false, 1));
  store.seek(5);
  expect([store.state.lanes, store.state.lines.map((l) => l.text)]).toEqual([lanes(false, 1), ['hi']]);
});

test('a store holds no real state until it is loaded: the talk names no conversation before that', () => {
  const store = new Store();
  expect(store.loaded).toBe(false);
  store.load([]);
  expect(store.loaded).toBe(true);
});

test('memories are folded by name, seeded from the engine, follow a renamed chat and leave a quiet line', () => {
  const state = blank();
  seed(state, { memories: { kept: [{ name: 'Demo day', line: 'The demo is on Friday.', about: 'alpha', t: 1 }], broken: [] } });
  fold(state, { seq: 2, t: 5, kind: 'memory.write', name: 'Demo day', line: 'The demo is on Monday.', about: 'alpha', by: 'voice' });
  fold(state, { seq: 3, t: 6, kind: 'memory.write', name: 'Coffee order', line: 'He drinks it black.', about: null, by: 'compaction' });
  fold(state, { seq: 4, t: 7, kind: 'chat.renamed', chat: 'here:Alpha', now: 'here:exports' });
  expect(memoriesOf(state, 'here:exports')).toEqual([{ name: 'Demo day', line: 'The demo is on Monday.', about: 'exports', t: 5 }]);
  fold(state, { seq: 5, t: 8, kind: 'memory.forget', name: 'Demo day', by: 'page' });
  expect([...state.memories.keys()]).toEqual(['Coffee order']);
  expect(state.lines.map((l) => [l.kind, l.text])).toEqual([
    ['remembered', 'remembered: The demo is on Monday.'],
    ['remembered', 'remembered: He drinks it black.'],
    ['remembered', 'forgot: Demo day'],
  ]);
});

test('the lag after him runs from when he stopped, and speech nobody asked for shows none', () => {
  const state = blank();
  let seq = 0;
  const say = (kind, t, more = {}) => fold(state, { kind, seq: ++seq, t, call: 'c', ...more });
  const lags = () => state.lines.filter((l) => l.kind === 'voice').map((l) => l.lag);
  say('user.speaking', 100, { on: false });
  // Google sends his words together with the answer
  say('user.words', 100.4, { turn: 1, text: 'Tell me more.', add: '', final: true });
  say('voice.words', 100.5, { turn: 2, text: 'Gladly.' });
  say('voice.words', 120, { turn: 3, text: 'A chat finished.' });
  say('user.speaking', 130, { on: false });
  say('news', 131, { text: 'n', aloud: true });
  say('voice.words', 132, { turn: 4, text: 'News.' });
  say('user.typed', 140, { turn: 5, text: 'and?' });
  say('voice.words', 141, { turn: 6, text: 'Yes.' });
  expect(lags()).toEqual([0.5, null, null, 1]);
});

test('a raw error of an older journal shows cut to its first sentence; a plain one shows whole', () => {
  const said = 'My notes of this talk are not updated yet: Google\'s free limit is used up for now. I try again by myself.';
  expect(plain(said)).toBe(said);
  expect(plain("compaction of lane main failed: ClientError: 429 RESOURCE_EXHAUSTED. {'error': {'code': 429}}")).toBe('compaction of lane main failed: ClientError: 429 RESOURCE_EXHAUSTED.');
  const state = fold(blank(), { seq: 1, t: 1, kind: 'error', where: 'fleet', text: 'Failed: x. {"a":1}' });
  expect(state.lines.at(-1).text).toBe('Failed: x.');
});

test('the memory gauge holds the lowest of the last three readings, so one spike after a tool read is not drawn', () => {
  const state = blank();
  let seq = 0;
  const read = (window) => {
    fold(state, { kind: 'usage', seq: ++seq, t: 100 + seq, call: 'c', prompt: 1, completion: 1, window });
    return state.usage.window;
  };
  expect([24327, 90948, 28924, 30000, 31000, 32000].map(read)).toEqual([24327, 24327, 24327, 28924, 28924, 30000]);
});

test('a nameless chat is called by its label, gone too, and its row moves when it gets a name', () => {
  const state = blank();
  const id = 'attic:019f0000-0000-7000-8000-00000000000a';
  fold(state, { seq: 1, t: 1, kind: 'fleet.change', chat: id, row: { id, machine: 'attic', name: 'unnamed chat in shop', nameless: true, state: 'idle' }, changed: ['new'] });
  expect(called(id)).toBe('unnamed chat in shop');
  expect(called('attic:019f0000-0000-7000-8000-00000000000f')).toBe('unnamed chat');
  expect(called('attic:beta')).toBe('beta');
  fold(state, { seq: 2, t: 2, kind: 'chat.renamed', chat: id, now: 'attic:shop' });
  expect([...state.rows.keys()]).toEqual([]);
  expect(called(id)).toBe('unnamed chat in shop');
});

test('a machine that cannot be reached is one problem line until it answers', () => {
  const state = blank();
  const faults = [['timed out', 1], [null, 2], ['raw {"x"}', 3], [null, 4]];
  fold(state, { kind: 'fleet.fault', seq: 9, t: 0, machine: 'attic', error: null }); // never told of: no line
  expect(state.lines).toEqual([]);
  const seen = faults.map(([error, t]) => {
    fold(state, { kind: 'fleet.fault', seq: t, t, machine: 'attic', error });
    return state.lines.map((l) => [l.text, l.count, l.over]);
  });
  const text = 'attic cannot be reached. I keep trying.';
  expect(seen).toEqual([[[text, 1, false]], [[text, 1, true]], [[text, 2, false]], [[text, 2, true]]]);
});

test('a machine that answers after the conversation was started over is reachable again', () => {
  const { state } = new Store();
  fold(state, { kind: 'fleet.fault', seq: 1, t: 1, machine: 'attic', error: 'timed out' });
  fold(state, { kind: 'memory.reset', seq: 2, t: 2, lane: state.lanes.focused });
  expect([...lostOf(state)]).toEqual(['attic']);
  fold(state, { kind: 'fleet.fault', seq: 3, t: 3, machine: 'attic', error: null });
  expect([...lostOf(state)]).toEqual([]);
});

test('a problem said again stays one line, and one that is over is no longer open', () => {
  let seq = 0;
  const state = blank();
  const come = (kind, t, more = {}) => fold(state, { kind, seq: ++seq, t, call: 'c', ...more });
  const problems = () => state.lines.filter((l) => l.kind === 'error').map((l) => [l.where, l.count, l.last, l.over]);
  const say = (where, t, over) => come('error', t, { where, text: `${where} trouble`, ...(over ? { over } : {}) });
  say('fleet', 1);
  say('fleet', 2);
  expect(problems()).toEqual([['fleet', 2, 2, false]]);
  say('fleet', 3, true);
  expect(problems()).toEqual([['fleet', 2, 2, true]]);
  come('news', 3, { text: 'n', aloud: false });
  come('chat.told', 3, { sender: 's', text: 'between' });
  say('fleet', 4);
  expect(state.lines.map((l) => l.kind)).toEqual(['told', 'error']); // back again: at the end
  expect(problems()).toEqual([['fleet', 3, 4, false]]);
  for (const [where, kind, more] of [
    ['voice', 'call.start', {}],
    ['voice', 'voice.words', { turn: 1, text: 'hi' }],
    ['words', 'voice.words', { turn: 2, text: 'hi' }],
    ['engine', 'lanes', { lanes: [], focused: 'main', muted: false }],
    ['compaction', 'memory.compact', { lane: 'main', add: 0, edit: 0, remove: 0 }],
    ['memories', 'engine.start', {}],
  ]) {
    say(where, 5);
    const open = () => state.lines.findLast((l) => l.kind === 'error' && l.where === where).over;
    expect([where, kind, open()]).toEqual([where, kind, false]);
    come(kind, 6, more);
    expect([where, kind, open()]).toEqual([where, kind, true]);
  }
  say('engine', 7);
  come('lanes', 8, { lanes: [], focused: 'main', muted: true });
  expect(state.lines.findLast((l) => l.where === 'engine').over).toBe(false);
});
