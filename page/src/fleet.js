// fleet.js: what a chat's state means to him, in one word and in a sentence. Pure.
//
// - standing(state, seen): the word everything on the page is drawn and said by.
// - lostOf(state): the machines that do not answer; what was last known of their chats may no longer hold.
// - read(row, now, history, lost): a chat as the page shows it: {id, name, project, look, for, long, says}.
// - needs(chats), headline(chats): who waits for him, and the one sentence over the land.

import { gone } from './store.js';
import { called, count } from './dom.js';

/** working · waiting (for him) · failed · stalled (went quiet in mid-work) · done (finished, not looked at) · idle · ended */
export function standing(state, seen) {
  if (state === 'working') return 'working';
  if (state === 'waiting' || state === 'blocked') return 'waiting';
  if (state === 'error') return 'failed';
  if (state === 'quiet') return 'stalled';
  if (state === 'unseen' || (state === 'idle' && seen === false)) return 'done';
  return gone(state) ? 'ended' : 'idle';
}

export const lostOf = (state) => new Set(state.lines.filter((l) => l.kind === 'error' && l.where === 'machine' && !l.over).map((l) => l.text.split(' cannot be reached')[0]));

const LONG = 0.1; // a turn longer than nine in ten of its kind

/** A duration as a chat's line says it: 40 s, 12 min, 3 h, 5 days. */
export function ago(seconds) {
  const s = Math.max(0, seconds);
  if (s < 60) return `${Math.round(s)} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  if (s < 86400) return `${Math.floor(s / 3600)} h`;
  const days = Math.floor(s / 86400);
  return days === 1 ? '1 day' : `${days} days`;
}

export function read(row, now, history, lost) {
  const known = standing(row.state, row.seen), look = known !== 'ended' && lost?.has(row.machine) ? 'lost' : known, since = row.since ?? history?.since(row) ?? null;
  const time = since === null ? null : Math.max(0, now - since);
  const chance = look === 'working' && time !== null ? history?.chance(row.id, time) ?? null : null;
  const long = chance !== null && chance < LONG, lasted = time === null ? '' : ago(time);
  const says = { working: long ? `${lasted}, long` : lasted, waiting: 'waits for you', failed: 'failed', stalled: 'went quiet', done: 'finished', idle: lasted, ended: 'ended', lost: 'out of reach' }[look];
  return { id: row.id, name: called(row.id), project: row.project ?? 'elsewhere', machine: row.machine, look, since, time, long, says };
}

const FIRST = ['waiting', 'failed', 'stalled', 'done'];

/** The chats that want something of him, the most pressing first, the longest wait first among equals. */
export function needs(chats) {
  return chats.filter((c) => FIRST.includes(c.look)).sort((a, b) => FIRST.indexOf(a.look) - FIRST.indexOf(b.look) || (a.since ?? 0) - (b.since ?? 0));
}

const WORDS = ['No', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine', 'Ten'];

/** {title, rest}: whether anything needs him, and how the others stand. */
export function headline(chats) {
  if (!chats.length) return { title: 'No chat is open.', rest: 'Ask Citadel to start one.' };
  const n = (...looks) => chats.filter((c) => looks.includes(c.look)).length;
  const need = n('waiting', 'failed', 'stalled'), done = n('done'), lost = n('lost');
  const word = (k) => WORDS[k] ?? count(k);
  const title = need ? `${word(need)} ${need === 1 ? 'chat needs' : 'chats need'} you.` : done ? `${word(done)} finished for you.` : lost ? `${word(lost)} ${lost === 1 ? 'chat is' : 'chats are'} out of reach.` : 'Nothing needs you.';
  const rest = [[n('working'), 'working'], need && [done, 'finished, not seen'], [n('idle'), 'at rest'], (need || done) && [lost, 'out of reach'], [n('ended'), 'ended']].filter((p) => p && p[0]).map(([k, what]) => `${count(k)} ${what}`);
  return { title, rest: rest.join(' · ') };
}
