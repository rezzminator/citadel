// What a chat's state means to him: in one word, in the line beside its name, and in the sentence over the land.
import { expect, test } from 'bun:test';
import { ago, headline, needs, read, standing } from './fleet.js';
import { asks, callSays } from './high.js';
import { opening } from './sheet.js';

test.each([
  ['working', true, 'working'], ['waiting', true, 'waiting'], ['blocked', true, 'waiting'], ['error', true, 'failed'], ['quiet', true, 'stalled'],
  ['idle', true, 'idle'], ['idle', false, 'done'], ['unseen', true, 'done'], ['dead', true, 'ended'], ['unknown', true, 'idle'],
])('%s, looked at %p, stands as %s', (state, seen, look) => {
  expect(standing(state, seen)).toBe(look);
});

test.each([[-3, '0 s'], [59, '59 s'], [60, '1 min'], [3599, '59 min'], [3600, '1 h'], [86399, '23 h'], [86400, '1 day'], [172800, '2 days']])('%i seconds are said as %s', (s, says) => {
  expect(ago(s)).toBe(says);
});

const row = (state, more = {}) => ({ id: 'attic:pears', project: 'orchard', machine: 'attic', state, seen: true, since: 1000, ...more });
const rarely = (chance, since = null) => ({ chance: () => chance, since: () => since });
test.each([
  [row('working'), rarely(0.1), null, 'working', false, '10 min'],
  [row('working'), rarely(0.09), null, 'working', true, '10 min, long'],
  [row('idle'), rarely(0), null, 'idle', false, '10 min'],
  [row('waiting'), rarely(0), null, 'waiting', false, 'waits for you'],
  [row('waiting'), rarely(0), new Set(['attic']), 'lost', false, 'out of reach'],
  [row('waiting'), rarely(0), new Set(['here']), 'waiting', false, 'waits for you'],
  [row('dead'), rarely(0), new Set(['attic']), 'ended', false, 'ended'],
  [row('working', { since: null }), rarely(0), null, 'working', false, ''],
  [row('working', { since: null }), rarely(0.1, 1300), null, 'working', false, '5 min'], // the record saw it begin
])('%o reads as it stands', (one, history, lost, look, long, says) => {
  const c = read(one, 1600, history, lost);
  expect([c.name, c.look, c.long, c.says]).toEqual(['pears', look, long, says]);
});

const chats = (...looks) => looks.map((look, i) => ({ id: `here:${i}`, look, since: 100 - i, time: 3600 }));
test('what is most pressing comes first, the longest wait first among equals, and rest is not listed', () => {
  expect(needs(chats('done', 'idle', 'waiting', 'working', 'failed', 'waiting', 'lost', 'stalled')).map((c) => c.id)).toEqual(['here:5', 'here:2', 'here:4', 'here:7', 'here:0']);
});

test.each([
  [[], 'No chat is open.', 'Ask Citadel to start one.'],
  [['idle', 'working', 'ended'], 'Nothing needs you.', '1 working · 1 at rest · 1 ended'],
  [['done', 'idle'], 'One finished for you.', '1 at rest'],
  [['waiting', 'done', 'lost'], 'One chat needs you.', '1 finished, not seen · 1 out of reach'],
  [['failed', 'stalled'], 'Two chats need you.', ''],
  [['lost', 'lost', 'idle'], 'Two chats are out of reach.', '1 at rest'],
  [Array(11).fill('waiting'), '11 chats need you.', ''],
])('%p is said in one sentence', (looks, title, rest) => {
  expect(headline(chats(...looks))).toEqual({ title, rest });
});

test.each([['waiting', 'waits for you, 1 h'], ['failed', 'failed 1 h ago'], ['stalled', 'went quiet 1 h ago'], ['done', 'finished 1 h ago']])('one that is %s asks for him with how long', (look, says) => {
  expect([asks({ look, time: 3600 }), asks({ look, time: null })]).toEqual([says, says.replace(/,? 1 h( ago)?$/, '')]);
});

const call = (more) => ({ start: 100, end: null, mode: 'voice', session: 'ready', voice: 'Ember', ...more });
const quota = (used) => ({ meters: [{ label: 'tokens a minute', line: 100, used, steps: [], hold: null }] });
const at = new Date(2026, 11, 21, 17, 30).getTime() / 1000;
test.each([
  [{ call: call() }, 'Listening.', 'On the line, 01:05'],
  [{ call: call(), quota: quota(80) }, 'Listening.', 'On the line, 01:05'],
  [{ call: call(), quota: quota(81) }, 'Listening.', 'On the line, 01:05 · 19% left of its tokens a minute'],
  [{ call: call({ mode: 'text' }) }, 'Reading what you type.', 'Typed call, 01:05'],
  [{ call: call({ session: 'reconnecting' }) }, 'The session broke. It is coming back.', 'On the line, 01:05'],
  [{ call: call({ session: 'lost', detail: 'Its key was refused.' }) }, 'The session is lost.', 'Its key was refused.'],
  [{ call: call({ end: 150 }) }, 'No call is open.', 'Click the tower to open one.'],
  [{ call: null, opening: true }, 'Opening the line…', ''],
  [{ call: call(), muted: true, wake: { word: 'citadel' } }, 'Muted. Say “Citadel” and speak.', ''],
  [{ call: call(), muted: true, wake: { word: 'citadel', fault: 'no model' } }, 'Muted.', 'Only the button unmutes: no model'],
  [{ call: call(), muted: true, away: at }, 'Citadel does not answer.', 'This is how it stood at 17:30.'],
])('%o is told beside the tower', (about, rest, line) => {
  expect(callSays({ mode: 'live', muted: false, ...about }, 165)).toEqual({ rest, line });
});

test.each([
  ['**Done.** All `4` checks pass.', 'Done. All 4 checks pass.'],
  ['## The share\n\n| Moment | Agains', 'The share | Moment | Agains…'],
])('an answer’s first words are told as a sentence', (head, says) => {
  expect(opening(head)).toBe(says);
});
