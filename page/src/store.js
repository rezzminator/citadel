// The page's state: the journal's events folded into one object. No DOM, no network.
//
// - Store: holds every event of the view, the state they fold to, and the listeners.
//   push(event) for a live event, load(events) for history, seek(seq) to look at an earlier moment.
// - fold(state, event): the one place an event changes the state.
// - seed(state, api): the engine's GET /api/state laid over the state (fleet, memory, limits and settings as they are now).
// - context(state), meter(m, now), tightest(quota, now), heeded(state, ev): what the page reads out of the state.
// - laneChain(calls, lane, current), byLane(calls, lanes): which calls make a lane's conversation, and Past calls by lane.

import { memoriesFold, memoriesOf, memoriesSeed } from './memories.js';
import { parts, learn } from './dom.js';

const GONE = new Set(['dead', 'lost', 'killed', 'exited', 'stopped', 'ended']);
export const gone = (state) => GONE.has(state);

export function blank() {
  return {
    seq: 0,
    t: 0,
    engine: null,
    call: null, // {id, lane, mode, model, voice, adapter, context, trigger, start, end, reason, session, detail}
    lanes: { lanes: [{ id: 'main', name: 'Citadel', waiting: 0, memory: 0 }], focused: 'main', muted: false }, // the tabs, as GET /api/lanes gives them
    wake: null, // the wake word while muted, from /api/state: {word ('' = off), fault}; null = not told
    quota: null, // the last `quota` event: {adapter, provider, model, meters}
    settings: null, // the engine's adapter, models and voices (from /api/state)
    touched: new Set(), // chats the voice read, checked or sent to on this call
    speaking: { user: false, voice: false },
    lines: [], // the chronicle, oldest first
    problems: new Map(), // where + sentence of a problem -> its one line's id
    byId: new Map(), // line id -> line
    running: new Map(), // deed line id -> line, while the deed runs
    usage: null,
    readings: [], // the last three `usage` windows
    rows: new Map(), // chat id -> fleet row
    frontier: new Map(), // lane -> {goals: Map(n -> item), decisions, findings, done, waiting, next: string | null}
    orders: new Map(), // n -> text
    memories: new Map(), // name -> {name, line, about, t}
    gists: new Map(), // chat -> {text, t, shared}
    answers: new Map(), // chat -> {t, head, chars, seconds}
    sent: new Map(), // chat -> [{t, text}]
    watches: new Set(),
    anchors: 0,
    heard: 0, // when the owner last finished speaking or typing: the start of every lag
    replied: false, // the voice has spoken since then, or had news to pass on instead
  };
}

function line(state, id, fields) {
  const made = { id, ...fields };
  state.lines.push(made);
  state.byId.set(id, made);
  return made;
}

// What shows that a problem is over, besides the engine saying so: event kind -> whether it ends one of `where`.
const ENDS = {
  'engine.start': () => true, // the engine that had it is gone
  'call.start': (where) => where === 'voice',
  'voice.words': (where) => where === 'voice' || where === 'words', // the voice speaks again
  lanes: (where, ev) => where === 'engine' && !ev.muted, // the engine's one problem: the wake word cannot unmute
  'memory.compact': (where) => where === 'compaction',
};

// A problem is one line, however often it comes; one that comes back after it was over moves to the end.
function problem(state, ev, where, text, over) {
  const key = `${where} ${text}`;
  const said = state.byId.get(state.problems.get(key));
  if (over) {
    // its line too when the conversation was started over meanwhile
    for (const one of state.lines) if (one.kind === 'error' && one.where === where && one.text === plain(text)) one.over = true;
  } else if (said) {
    if (said.over) state.lines.push(...state.lines.splice(state.lines.indexOf(said), 1));
    Object.assign(said, { count: said.count + 1, last: ev.t, over: false });
  } else {
    line(state, `x:${ev.seq}`, { kind: 'error', t: ev.t, where, text: plain(text), count: 1, last: ev.t, over: false });
    state.problems.set(key, `x:${ev.seq}`);
  }
}

function endProblems(state, ev) {
  const ends = ENDS[ev.kind];
  if (!ends) return;
  for (const id of state.problems.values()) {
    const it = state.byId.get(id);
    if (ends(it.where, ev)) it.over = true;
  }
}

export const SECTIONS = ['goals', 'decisions', 'findings', 'done', 'waiting'];

// A lane's frontier: its sections as maps of number -> {title, text, by}, kept in the state.
export function frontierOf(state, lane) {
  if (!state.frontier.has(lane)) state.frontier.set(lane, { ...Object.fromEntries(SECTIONS.map((s) => [s, new Map()])), next: null });
  return state.frontier.get(lane);
}

const TOUCH = new Set(['chat_read', 'chat_status', 'chat_send', 'chat_rename']);

// The context window of the call on show: its own record, else its model's in the settings; 0 when unknown.
export function context(state) {
  const call = state.call;
  if (!call) return 0;
  return call.context ?? state.settings?.models?.find((m) => m.id === call.model)?.context ?? 0;
}

// One meter at time `now` (seconds), read from its steps: [t, used_from_t] pairs, ascending.
export function meter(m, now) {
  let used = m.used;
  const ahead = [];
  for (const step of m.steps) {
    if (step[0] <= now) used = step[1];
    else ahead.push(step);
  }
  return {
    used,
    left: Math.max(0, m.line - used),
    back: ahead.length ? used - ahead[0][1] : 0,
    next: ahead.length ? ahead[0][0] - now : 0,
    clear: ahead.length ? ahead.at(-1)[0] - now : 0,
    held: m.hold && m.hold > now ? m.hold - now : 0,
  };
}

// The meter closest to its line at `now`: {m, v: meter(m, now)}, or null when there is none.
export function tightest(quota, now) {
  let best = null;
  for (const m of quota?.meters ?? []) {
    const v = meter(m, now);
    const share = m.line ? v.used / m.line : 0;
    if (!best || share > best.share) best = { m, v, share };
  }
  return best && { m: best.m, v: best.v };
}

// Whether an answer reaches the conversation and the bells: its chat is watched, or the voice read,
// checked or sent to it on this call. Any other answer shows on its line in the citadel only.
export const heeded = (state, ev) => Boolean(ev.watched) || state.watches.has(ev.chat) || state.touched.has(ev.chat);

export function fold(state, ev) {
  state.seq = ev.seq ?? state.seq;
  state.t = ev.t ?? state.t;
  const c = ev.call;
  endProblems(state, ev);
  switch (ev.kind) {
    case 'engine.start':
      state.engine = { version: ev.version, pid: ev.pid, port: ev.port };
      break;
    case 'engine.stop':
      state.engine = null;
      break;
    case 'call.start':
      state.call = { id: c, lane: ev.lane ?? 'main', mode: ev.mode, model: ev.model, voice: ev.voice, adapter: ev.adapter, context: ev.context, trigger: ev.trigger, start: ev.t, end: null, reason: null, session: 'connecting', detail: null };
      state.speaking = { user: false, voice: false };
      state.usage = null;
      state.readings = [];
      state.touched = new Set();
      line(state, `c:${c}`, { kind: 'call', t: ev.t, on: true, mode: ev.mode, model: ev.model, voice: ev.voice });
      break;
    case 'call.voice':
      if (state.call && state.call.id === c) state.call.voice = ev.voice;
      break;
    case 'call.end':
      if (state.call && state.call.id === c) {
        state.call.end = ev.t;
        state.call.reason = ev.reason;
      }
      state.speaking = { user: false, voice: false };
      for (const deed of state.running.values()) deed.running = false;
      state.running.clear();
      line(state, `e:${c}`, { kind: 'call', t: ev.t, on: false, reason: ev.reason });
      break;
    case 'session.state':
      if (state.call && state.call.id === c) {
        state.call.session = ev.state;
        state.call.detail = ev.detail;
      }
      if (ev.state !== 'connecting') line(state, `s:${ev.seq}`, { kind: 'session', t: ev.t, state: ev.state, detail: ev.detail });
      break;
    case 'user.speaking':
      state.speaking.user = ev.on;
      if (!ev.on) Object.assign(state, { heard: ev.t, replied: false });
      break;
    case 'user.words':
    case 'user.typed': {
      const id = `u:${c}:${ev.turn}`;
      const typed = ev.kind === 'user.typed';
      const it = state.byId.get(id) ?? line(state, id, { kind: 'user', t: ev.t, typed });
      it.text = ev.text;
      it.final = typed || ev.final;
      // his transcript arrives with the answer: only what he typed starts a lag here, speech did at user.speaking
      if (typed) Object.assign(state, { heard: ev.t, replied: false });
      break;
    }
    case 'voice.speaking':
      state.speaking.voice = ev.on;
      break;
    case 'voice.words': {
      const id = `v:${c}:${ev.turn}`;
      let it = state.byId.get(id);
      if (!it) {
        const lag = !state.replied && state.heard && ev.t - state.heard < 60 ? ev.t - state.heard : null;
        state.replied = true; // whatever it says after this answer, nobody asked for
        it = line(state, id, { kind: 'voice', t: ev.t, lag, cut: false, gists: [] });
      }
      it.text = ev.text;
      break;
    }
    case 'voice.thought':
      line(state, `t:${ev.seq}`, { kind: 'thought', t: ev.t, text: ev.text });
      break;
    case 'interrupt': {
      const it = state.byId.get(`v:${c}:${ev.turn}`);
      if (it) it.cut = true;
      state.speaking.voice = false;
      break;
    }
    case 'deed.start': {
      const id = `d:${c}:${ev.deed}`;
      const lag = state.heard && ev.t - state.heard < 60 ? ev.t - state.heard : null;
      if (ev.chat && TOUCH.has(ev.tool)) state.touched.add(ev.chat);
      if (ev.tool === 'stop_talking') state.heard = 0; // silence was the whole answer
      const it = line(state, id, { kind: 'deed', t: ev.t, tool: ev.tool, args: ev.args, chat: ev.chat, running: true, lag });
      state.running.set(id, it);
      break;
    }
    case 'deed.end': {
      const id = `d:${c}:${ev.deed}`;
      const it = state.byId.get(id) ?? line(state, id, { kind: 'deed', t: ev.t, tool: ev.tool, args: {}, chat: null, lag: null });
      Object.assign(it, { running: false, ok: ev.ok, seconds: ev.seconds, result: ev.result, full: ev.full, error: ev.error });
      state.running.delete(id);
      if (ev.ok && it.chat && ev.tool === 'chat_send') {
        const list = state.sent.get(it.chat) ?? [];
        list.push({ t: ev.t, text: String(it.args.prompt ?? '') });
        state.sent.set(it.chat, list.slice(-20));
      }
      break;
    }
    case 'usage':
      // one reading spikes after a tool read and falls back: the gauge holds the lowest of the last three, as compaction does
      state.readings = [...state.readings, ev.window].slice(-3);
      const held = Math.min(...state.readings);
      state.usage = { prompt: ev.prompt, completion: ev.completion, reasoning: ev.reasoning, audio_in: ev.audio_in, audio_out: ev.audio_out, window: held };
      break;
    case 'lanes':
      state.lanes = { lanes: ev.lanes, focused: ev.focused, muted: ev.muted };
      break;
    case 'memory.order':
      if (ev.op === 'remove') state.orders.delete(ev.n);
      else state.orders.set(ev.n, ev.text);
      line(state, `m:${ev.seq}`, { kind: 'order', t: ev.t, op: ev.op, n: ev.n, text: ev.text });
      break;
    case 'memory.write':
    case 'memory.forget':
      memoriesFold(state.memories, ev);
      line(state, `m:${ev.seq}`, { kind: 'remembered', t: ev.t, text: ev.kind === 'memory.write' ? `remembered: ${ev.line}` : `forgot: ${ev.name}` });
      break;
    case 'memory.gist': {
      state.gists.set(ev.chat, { text: ev.text, t: ev.t, shared: ev.shared });
      const said = state.byId.get(`v:${ev.call}:${ev.turn}`);
      if (said && !said.gists.includes(ev.chat)) said.gists.push(ev.chat);
      break;
    }
    case 'memory.frontier': {
      const kept = frontierOf(state, ev.lane);
      if (ev.op === 'next') kept.next = ev.text;
      else if (ev.op === 'remove') kept[ev.section].delete(ev.n);
      else kept[ev.section].set(ev.n, { title: ev.title, text: ev.text, by: ev.by });
      break;
    }
    case 'memory.compact':
      if (ev.add + ev.edit + ev.remove === 0) break; // a compaction that changed nothing leaves no line
      line(state, `k:${ev.seq}`, { kind: 'compact', t: ev.t, lane: ev.lane, add: ev.add, edit: ev.edit, remove: ev.remove, window: ev.window, chars: ev.chars });
      break;
    case 'memory.anchor':
      if (ev.reason === 'fresh') state.readings = []; // a new session: the old readings say nothing of it
      state.anchors += 1;
      line(state, `a:${ev.seq}`, { kind: 'anchor', t: ev.t, reason: ev.reason, chars: ev.chars, window: ev.window });
      break;
    case 'memory.reset': {
      state.frontier.delete(ev.lane);
      if (ev.lane === state.lanes.focused) state.problems.clear(); // the chronicle drops their lines
      line(state, `z:${ev.seq}`, { kind: 'reset', t: ev.t, lane: ev.lane });
      break;
    }
    case 'chat.renamed': {
      for (const kept of [state.gists, state.sent, state.answers]) {
        if (!kept.has(ev.chat)) continue;
        kept.set(ev.now, kept.get(ev.chat));
        kept.delete(ev.chat);
      }
      for (const kept of [state.watches, state.touched]) if (kept.delete(ev.chat)) kept.add(ev.now);
      for (const one of memoriesOf(state, ev.chat)) one.about = parts(ev.now)[1];
      if (state.rows.get(ev.chat)?.nameless) state.rows.delete(ev.chat); // its row comes again under the new id
      break;
    }
    case 'watch':
      if (ev.on) state.watches.add(ev.chat);
      else state.watches.delete(ev.chat);
      break;
    case 'fleet.snapshot':
      ev.chats.forEach(learn);
      state.rows = new Map(ev.chats.map((row) => [row.id, row]));
      break;
    case 'fleet.change':
      learn(ev.row);
      if (ev.row) state.rows.set(ev.chat, ev.row);
      else state.rows.delete(ev.chat);
      break;
    case 'fleet.fault':
      problem(state, ev, 'machine', `${ev.machine} cannot be reached. I keep trying.`, ev.error === null);
      break;
    case 'chat.answered':
      state.answers.set(ev.chat, { t: ev.t, head: ev.head, chars: ev.chars, seconds: ev.seconds });
      if (heeded(state, ev)) line(state, `r:${ev.seq}`, { kind: 'answered', t: ev.t, chat: ev.chat, head: ev.head, chars: ev.chars, seconds: ev.seconds, watched: ev.watched });
      break;
    case 'quota':
      state.quota = { adapter: ev.adapter, provider: ev.provider, model: ev.model, meters: ev.meters };
      break;
    case 'news':
      if (ev.aloud) state.heard = 0; // what it says next is its own
      break;
    case 'chat.told':
      line(state, `o:${ev.seq}`, { kind: 'told', t: ev.t, sender: ev.sender, text: ev.text });
      break;
    case 'error':
      problem(state, ev, ev.where, ev.text, ev.over);
      break;
    default: // a kind this page does not know is kept in the list and changes nothing
  }
  return state;
}

// Older journals hold a provider's raw error as the text: it shows cut to its first sentence.
const RAW = /[{}\n]|https?:|\b\w*(Error|Exception)\b|_[A-Z]{3,}/;
export function plain(text) {
  if (text.length <= 160 && !RAW.test(text)) return text;
  const first = text.split(/(?<=[.!?])\s|\n|\{/)[0].trim();
  return first.length > 120 ? `${first.slice(0, 119)}…` : first;
}

// The engine's current fleet and memory laid over the state; the chronicle is left as it is.
export function seed(state, api) {
  if (!api) return state;
  if (api.engine) state.engine = api.engine;
  api.fleet?.rows?.forEach(learn);
  if (api.fleet) state.rows = new Map((api.fleet.rows ?? []).map((row) => [row.id, row]));
  const led = api.ledger;
  if (led) {
    state.orders = new Map((led.orders ?? []).map((o) => [o.n, o.text]));
    state.watches = new Set((led.watches ?? []).map((w) => w.chat));
    for (const [chat, story] of Object.entries(led.storylines ?? {})) {
      if (story.gist) state.gists.set(chat, { text: story.gist.text, t: story.gist.t, shared: story.gist.shared });
      if (story.sent?.length) state.sent.set(chat, story.sent.map((s) => ({ t: s.t, text: s.text })));
      const last = story.answered?.at(-1);
      if (last) state.answers.set(chat, { t: last.t, head: last.head, chars: last.chars, seconds: null });
    }
  }
  for (const [lane, view] of Object.entries(api.frontier ?? {})) {
    const kept = frontierOf(state, lane);
    for (const section of SECTIONS) kept[section] = new Map((view[section] ?? []).map((i) => [i.n, { title: i.title, text: i.text, by: i.by }]));
    kept.next = view.next?.text ?? null;
  }
  if (api.memories) state.memories = memoriesSeed(api.memories);
  if (api.lanes) state.lanes = api.lanes;
  if (api.wake !== undefined) state.wake = api.wake;
  if (api.quota) state.quota = api.quota;
  if (api.settings) state.settings = api.settings;
  if (typeof api.seq === 'number') state.seq = Math.max(state.seq, api.seq);
  return state;
}

// The calls that make `lane`'s conversation up to `current` (GET /api/calls rows, newest first): `current`, then
// each older call of the lane for as long as the one after it was entered by a switch back to the lane; oldest first.
export function laneChain(calls, lane, current) {
  const own = calls.filter((c) => c.lane === lane);
  const at = own.findIndex((c) => c.call === current);
  if (at < 0) return [];
  const chain = [own[at]];
  for (const older of own.slice(at + 1)) {
    if (older.reason !== 'switched') break;
    chain.push(older);
  }
  return chain.reverse().map((c) => c.call);
}

// Past calls grouped by lane, in tab order; a closed lane's calls follow under its id. Each group: {lane, name, calls}.
export function byLane(calls, lanes) {
  const groups = new Map(lanes.map((l) => [l.id, { lane: l.id, name: l.name, calls: [] }]));
  for (const c of calls) {
    if (!groups.has(c.lane)) groups.set(c.lane, { lane: c.lane, name: `${c.lane} (closed)`, calls: [] });
    groups.get(c.lane).calls.push(c);
  }
  return [...groups.values()].filter((g) => g.calls.length);
}

export class Store {
  constructor() {
    this.events = [];
    this.state = blank();
    this.base = null; // the /api/state the view started from
    this.loaded = false; // nothing of the engine or the recording is in yet
    this.at = null; // null = following the newest event; else the seq being looked at
    this.listeners = new Set();
  }

  on(fn) {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  emit(ev, live) {
    for (const fn of this.listeners) fn(ev, this.state, live);
  }

  // History: events that happened before the page looked; shown, never animated.
  load(events, base = null) {
    this.loaded = true;
    this.events = events.slice();
    this.base = base;
    this.rebuild();
  }

  // One event as it happens.
  push(ev) {
    this.events.push(ev);
    if (this.at !== null) {
      if (ev.kind === 'lanes') this.state.lanes = { lanes: ev.lanes, focused: ev.focused, muted: ev.muted };
      return; // looking at an earlier moment: kept, shown on return
    }
    fold(this.state, ev);
    this.emit(ev, true);
  }

  // Look at the view as it was after `seq`; null returns to the newest event.
  seek(seq) {
    this.at = seq;
    this.rebuild();
  }

  rebuild() {
    const state = blank();
    // live, the engine's state is laid at the moment it was taken, so newer events fold on top of it
    const at = this.at === null && this.base && typeof this.base.seq === 'number' ? this.base.seq : null;
    let seeded = this.at !== null || !this.base;
    for (const ev of this.events) {
      if (this.at !== null && ev.seq > this.at) break;
      if (!seeded && at !== null && ev.seq > at) {
        seed(state, this.base);
        seeded = true;
      }
      fold(state, ev);
    }
    if (!seeded) seed(state, this.base);
    // an earlier moment keeps its folded fleet; the settings always come, as a call written before `context` needs its model's
    if (this.at !== null && this.base) seed(state, { settings: this.base.settings, ...(state.rows.size === 0 ? { fleet: this.base.fleet } : {}) });
    // the tabs and Mute are controls, not history: they stay as they are now
    if (this.at !== null && this.base?.lanes) {
      state.lanes = this.base.lanes;
      const newest = this.events.findLast((ev) => ev.kind === 'lanes' && ev.seq > this.base.seq);
      if (newest) fold(state, { kind: 'lanes', lanes: newest.lanes, focused: newest.focused, muted: newest.muted });
    }
    this.state = state;
    this.emit({ kind: 'reset' }, false);
  }

  // The events of the call on show: from its call.start to its call.end or the newest event.
  callEvents() {
    let from = 0;
    for (let i = this.events.length - 1; i >= 0; i -= 1) {
      if (this.events[i].kind === 'call.start') {
        from = i;
        break;
      }
    }
    return this.events.slice(from);
  }
}
