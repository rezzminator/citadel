// The days on record: every stretch a chat stood in, kept true by the events, and what is read out of them.
import { expect, test } from 'bun:test';
import { along, History, REACH } from './history.js';

const row = (id, state, more = {}) => ({ id, name: id.slice(5), project: 'orchard', machine: 'here', state, seen: true, ...more });
const change = (seq, t, id, state, more) => ({ seq, t, kind: 'fleet.change', chat: id, row: state && row(id, state, more) });
const loaded = (chats, more = {}) => {
  const history = new History();
  history.load({ from: 0, seq: 10, gaps: [], chats, answers: [], orders: [], ...more });
  return history;
};
const chat = (...stretches) => ({ name: 'a', project: 'orchard', machine: 'here', stretches });

test('now stands at the left, two weeks ago at the right, and the first hour takes more than a third', () => {
  expect([along(-5), along(0), along(REACH), along(REACH * 2)]).toEqual([0, 0, 1, 1]);
  expect(along(3600)).toBeCloseTo(0.4148, 3);
});

test('events close one stretch and open the next; one the record already holds changes nothing', () => {
  const history = loaded({ 'here:a': chat([100, null, 'working', true]) });
  history.note(change(10, 150, 'here:a', 'idle')); // the record was read after it
  history.note(change(11, 200, 'here:a', 'idle', { seen: false }));
  history.note(change(12, 300, 'here:a', 'working'));
  history.note(change(13, 400, 'here:a', 'working', { since: 390 })); // another turn at once
  history.note({ seq: 14, t: 450, kind: 'chat.renamed', chat: 'here:a', now: 'here:pears' });
  history.note(change(15, 500, 'here:pears', null));
  expect([...history.chats]).toEqual([['here:pears', { name: 'pears', project: 'orchard', machine: 'here', stretches: [
    [100, 200, 'working', true], [200, 300, 'unseen', true], [300, 390, 'working', true], [390, 500, 'working', false],
  ] }]]);
});

test('a chat renamed onto one already listed: that one works on, and what was done, answered and ordered comes along', () => {
  const history = loaded({ 'here:a': chat([100, 200, 'working', true], [200, null, 'dead', true]), 'here:b': chat([150, null, 'working', true]) }, { answers: [[200, 'here:a', 'done']], orders: [[90, 'here:a', 'go']] });
  history.note({ seq: 11, t: 210, kind: 'chat.renamed', chat: 'here:a', now: 'here:b' });
  history.note(change(12, 300, 'here:b', 'idle'));
  expect([...history.chats].map(([id, c]) => [id, c.stretches])).toEqual([['here:b', [[100, 200, 'working', true], [200, 210, 'dead', false], [150, 300, 'working', true], [300, null, 'idle', true]]]]);
  expect([history.answers, history.orders]).toEqual([[[200, 'here:b', 'done']], [[90, 'here:b', 'go']]]);
});

test('a running chat renamed to a name used before goes on, the older work before its own', () => {
  const history = loaded({ 'here:a': chat([500, null, 'working', true]), 'here:b': chat([100, 200, 'idle', true]) });
  history.note({ seq: 11, t: 600, kind: 'chat.renamed', chat: 'here:a', now: 'here:b' });
  expect(history.chats.get('here:b').stretches).toEqual([[100, 200, 'idle', true], [500, null, 'working', true]]);
});

test('a beginning told later corrects the stretch; until then nobody knows since when', () => {
  const history = loaded({ 'here:a': chat([100, 200, 'working', false]), 'here:b': chat([100, 200, 'idle', true]) });
  const since = (id, state) => history.since(row(id, state));
  for (const id of ['here:a', 'here:b', 'here:c']) history.note({ ...change(undefined, 300, id, 'working', { since: null }), seq: history.seq + 1 });
  expect([since('here:a', 'working'), since('here:b', 'working'), since('here:nobody', 'working')]).toEqual([null, null, null]);
  history.note(change(20, 303, 'here:a', 'working', { since: 100 })); // it went on while nobody watched
  history.note(change(21, 303, 'here:b', 'working', { since: 250 }));
  expect(['a', 'b', 'c'].map((id) => history.chats.get(`here:${id}`).stretches)).toEqual([[[100, null, 'working', true]], [[100, 200, 'idle', true], [250, null, 'working', true]], [[300, null, 'working', false]]]);
  expect([since('here:a', 'working'), since('here:b', 'working'), since('here:b', 'idle')]).toEqual([100, 250, null]);
});

test.each([[99, true], [100, false], [199, false], [200, true], [300, false]])('at %i somebody watched: %p', (t, want) => {
  expect(loaded({}, { gaps: [[100, 200], [300, null]] }).watched(t)).toBe(want);
});

test('a snapshot closes the chats it no longer names', () => {
  const history = loaded({ 'here:a': chat([100, null, 'idle', true]) });
  history.note({ seq: 11, t: 200, kind: 'fleet.snapshot', chats: [row('here:b', 'working', { since: 150 })] });
  expect([...history.chats].map(([id, c]) => [id, c.stretches])).toEqual([['here:a', [[100, 200, 'idle', false]]], ['here:b', [[150, null, 'working', true]]]]);
});

test('a past moment has the chats that stood then, in the state they were in', () => {
  const history = loaded({ 'here:a': chat([100, 200, 'working', true], [200, null, 'unseen', true]), 'here:b': { ...chat([250, null, 'idle', true]), name: 'b' } });
  const at = (t) => history.at(t).map((r) => [r.id, r.state, r.since]);
  expect([at(99), at(150), at(200), at(300)]).toEqual([[], [['here:a', 'working', 100]], [['here:a', 'unseen', 200]], [['here:a', 'unseen', 200], ['here:b', 'idle', 250]]]);
});

test('a strip shows work and news, the present first, never rest', () => {
  const history = loaded({ 'here:a': chat([100, 200, 'working', true], [200, 800, 'idle', true], [800, 1000, 'error', true], [1000, null, 'working', true]) });
  const pieces = history.pieces('here:a', 1060, 1000).map((p) => [p.look, Math.round(p.x), Math.round(p.w)]);
  expect(pieces).toEqual([['working', 0, 70], ['failed', 70, 99], ['working', 275, 10]]);
  expect(history.pieces('here:nobody', 1060, 1000)).toEqual([]);
});

test('how many worked is an average over each part, and unknown where nobody watched', () => {
  const history = loaded({ 'here:a': chat([0, 150, 'working', true]), 'here:b': chat([100, 200, 'working', true], [200, null, 'idle', true]) }, { gaps: [[200, 300]] });
  expect([...history.busy(0, 400, 4)]).toEqual([1, 1.5, -1, 0]);
});

test('a chat’s own turns weigh against twenty of the fleet’s, and too short a record says nothing', () => {
  const turns = (seconds, n, from = 0) => Array.from({ length: n }, (_, i) => [from + i * 1000, from + i * 1000 + seconds, 'working', true]);
  expect(loaded({ 'here:a': chat(...turns(60, 19)) }).chance('here:a', 30)).toBeNull();
  const history = loaded({ 'here:a': chat(...turns(600, 20)), 'here:b': chat(...turns(60, 60)) });
  expect(history.chance('here:a', 300)).toBe((20 + 20 * 0.25) / 40);
  expect(history.chance('here:new', 300)).toBe(0.25);
});
