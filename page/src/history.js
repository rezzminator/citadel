// history.js: what every chat was doing, through the days on record. No DOM, no network.
//
// - along(age): where a moment `age` seconds ago stands on a chat's strip, 0 (now) to 1 (two weeks ago). The scale is
//   logarithmic, because a turn lasts a minute and a chat rests for days, and both have to be seen.
// - History: load(view) takes GET /api/history, note(ev) keeps it true with every event;
//   pieces(chat, now, width) is a strip, at(t) the fleet of a past moment, busy(from, to, n) how many worked,
//   chance(chat, seconds) how many of its turns last longer than that, since(row) when its state was seen to begin,
//   watched(t) whether an engine ran then.

import { standing } from './fleet.js';

export const REACH = 14 * 86400;
const UNIT = 60; // the first minute takes as much room as each doubling after it
const FLEET = 20; // a chat's own turns count against this many of the fleet's: fitted on 60 % of the turns on record, held on the rest

export const along = (age) => Math.min(1, Math.log1p(Math.max(0, age) / UNIT) / Math.log1p(REACH / UNIT));

export class History {
  constructor() {
    this.seq = -1; // the last event it holds
    this.from = null;
    this.gaps = [];
    this.chats = new Map(); // id -> {name, project, machine, stretches: [[began, ended or null, state, whole]]}
    this.answers = [];
    this.orders = [];
    this.turns = null; // the fleet's whole turns in seconds, ascending; null = to be counted again
  }

  load(view) {
    this.from = view.from;
    this.gaps = view.gaps;
    this.chats = new Map(Object.entries(view.chats));
    this.answers = view.answers;
    this.orders = view.orders;
    this.seq = view.seq;
    this.turns = null;
  }

  /** The chat with the most stretches on record: the strip that shows best what a strip is. */
  fullest() {
    let most = null;
    for (const [id, chat] of this.chats) if (!most || chat.stretches.length > this.chats.get(most).stretches.length) most = id;
    return most;
  }

  /** An event, live or replayed; one the loaded history already holds changes nothing. */
  note(ev) {
    if (ev.seq <= this.seq) return;
    this.seq = ev.seq;
    if (ev.kind === 'fleet.snapshot') {
      const now = new Set(ev.chats.map((row) => row.id));
      for (const [id, kept] of this.chats) if (!now.has(id)) this.close(kept, ev.t, false);
      for (const row of ev.chats) this.stand(row, ev.t);
    } else if (ev.kind === 'fleet.change') {
      if (ev.row) this.stand(ev.row, ev.t);
      else if (this.chats.has(ev.chat)) this.close(this.chats.get(ev.chat), ev.t, false);
    } else if (ev.kind === 'chat.renamed' && this.chats.has(ev.chat)) {
      this.rename(ev.chat, ev.now, ev.t);
    } else if (ev.kind === 'chat.answered') this.answers.push([ev.t, ev.chat, ev.head]);
    else if (ev.kind === 'deed.start' && ev.tool === 'chat_send' && ev.chat) this.orders.push([ev.t, ev.chat, String(ev.args.prompt ?? '')]);
    this.from ??= ev.t ?? null;
  }

  // The new name may be listed already: the chat that runs under it goes on, and what the old one did stands before.
  rename(was, id, t) {
    const old = this.chats.get(was), there = this.chats.get(id);
    this.chats.delete(was);
    if (there?.stretches.at(-1)?.[1] === null) this.close(old, t, false);
    const stretches = [...old.stretches, ...(there?.stretches ?? [])].sort((a, b) => (a[1] === null) - (b[1] === null) || a[0] - b[0]);
    this.chats.set(id, { ...old, ...there, name: id.slice(id.indexOf(':') + 1), stretches });
    for (const list of [this.answers, this.orders]) for (const one of list) if (one[1] === was) one[1] = id;
  }

  stand(row, t) {
    if (!this.chats.has(row.id)) this.chats.set(row.id, { stretches: [] });
    const kept = this.chats.get(row.id), state = row.state === 'idle' && row.seen === false ? 'unseen' : row.state;
    Object.assign(kept, { name: row.name, project: row.project, machine: row.machine });
    const since = row.since != null && row.since <= t ? row.since : null;
    let last = kept.stretches.at(-1), seen = t;
    if (last?.[1] === null) {
      const same = last[2] === state, again = same && state === 'working' && since !== null && since > last[0] + 1; // a new turn on the heels of the last
      if (!same || again) {
        this.close(kept, again ? since : t, true);
        kept.stretches.push([again ? since : t, null, state, true]);
        return;
      }
      if (last[3] || since === null || since > last[0] + 1) return;
      [seen] = kept.stretches.pop(); // since when it stands so was not known at first
      last = kept.stretches.at(-1);
    }
    if (last?.[2] === state && since !== null && since <= last[1]) {
      last[3] = Math.abs(since - last[0]) < 2; // it stood so before nobody watched, and stands so still
      last[1] = null;
      return;
    }
    const whole = since !== null && since >= (last?.[1] ?? 0);
    kept.stretches.push([whole ? since : seen, null, state, whole]);
  }

  close(kept, t, seen) {
    const last = kept.stretches.at(-1);
    if (!last || last[1] !== null) return;
    last[1] = t;
    last[3] = last[3] && seen;
    this.turns = null;
  }

  /** A chat's strip as seen at `now`: [{x, w, look}] in a strip `width` wide, the present first. Too thin a piece joins its neighbour. */
  pieces(id, now, width) {
    const out = [];
    for (const [began, ended, state] of (this.chats.get(id)?.stretches ?? []).toReversed()) {
      if (began > now) continue;
      const look = standing(state), x = width * along(now - Math.min(ended ?? now, now)), end = width * along(now - began);
      if (look === 'idle' || look === 'ended') continue;
      const last = out.at(-1);
      if (last && last.look === look && x - (last.x + last.w) < 1) last.w = Math.max(last.w, end - last.x);
      else out.push({ x, w: end - x, look });
    }
    return out;
  }

  /** The fleet as it stood at `t`: rows like the engine's, each with the state it was in and since when. */
  at(t) {
    const rows = [];
    for (const [id, { name, project, machine, stretches }] of this.chats) {
      const s = stretches.findLast(([began, ended]) => began <= t && (ended ?? Infinity) > t);
      if (s) rows.push({ id, name, project, machine, state: s[2], since: s[0] });
    }
    return rows;
  }

  /** When the state a chat is in now was seen to begin; null when nobody saw it. */
  since(row) {
    const last = this.chats.get(row.id)?.stretches.at(-1);
    return last && last[1] === null && last[3] && standing(last[2]) === standing(row.state, row.seen) ? last[0] : null;
  }

  watched(t) {
    return !this.gaps.some(([a, b]) => t >= a && t < (b ?? Infinity));
  }

  /** How many chats worked in each of `n` equal parts of from..to, on average; -1 where nobody watched the whole part. */
  busy(from, to, n) {
    const out = new Float32Array(n), step = (to - from) / n;
    const spread = (a, b, add) => {
      for (let i = Math.max(0, Math.floor((a - from) / step)); i < n && from + i * step < b; i += 1) out[i] += add * (Math.min(b, from + (i + 1) * step) - Math.max(a, from + i * step)) / step;
    };
    for (const { stretches } of this.chats.values()) for (const [began, ended, state] of stretches) if (state === 'working') spread(began, ended ?? to, 1);
    for (const [a, b] of this.gaps) for (let i = Math.max(0, Math.ceil((a - from) / step)); i < n && from + (i + 1) * step <= (b ?? to); i += 1) out[i] = -1;
    return out;
  }

  /** The share of a chat's turns that last longer than `seconds`, its own weighed against the fleet's; null without a record. */
  chance(id, seconds) {
    const whole = ({ stretches }) => stretches.filter((s) => s[3] && s[1] !== null && s[2] === 'working').map((s) => s[1] - s[0]);
    this.turns ??= [...this.chats.values()].flatMap(whole).sort((a, b) => a - b);
    if (this.turns.length < FLEET) return null;
    const longer = (list) => list.filter((s) => s > seconds).length;
    const own = this.chats.has(id) ? whole(this.chats.get(id)) : [];
    return (longer(own) + FLEET * longer(this.turns) / this.turns.length) / (own.length + FLEET);
  }
}
