// The page's state: the journal's events folded into one object. No DOM, no network.
//
// - Store: holds every event of the view, the state they fold to, and the listeners.
//   push(event) for a live event, load(events) for history, seek(seq) to look at an earlier moment.
// - fold(state, event): the one place an event changes the state.
// - seed(state, api): the engine's GET /api/state laid over the state (fleet and memory as they are now).

export const WINDOW_TOKENS = 131072; // the context window of every current Live model

const GONE = new Set(['dead', 'lost', 'killed', 'exited', 'stopped', 'ended']);
export const gone = (state) => GONE.has(state);

export function blank() {
  return {
    seq: 0,
    t: 0,
    engine: null,
    call: null, // {id, mode, model, voice, start, end, reason, session, detail}
    speaking: { user: false, voice: false },
    lines: [], // the chronicle, oldest first
    byId: new Map(), // line id -> line
    running: new Map(), // deed line id -> line, while the deed runs
    usage: null,
    usages: [], // {t, window} per turn, for the memory trace
    rows: new Map(), // chat id -> fleet row
    failures: new Map(), // machine -> error text
    orders: new Map(), // n -> text
    notes: new Map(), // n -> {chat, text}
    gists: new Map(), // chat -> {text, t, shared}
    answers: new Map(), // chat -> {t, head, chars, seconds}
    sent: new Map(), // chat -> [{t, text}]
    watches: new Set(),
    unheard: new Map(), // chat -> answers that arrived while no call was open
    point: null,
    anchors: 0,
    heard: 0, // when the owner last finished speaking or typing: the start of every lag
  };
}

function line(state, id, fields) {
  const made = { id, ...fields };
  state.lines.push(made);
  state.byId.set(id, made);
  return made;
}

const open = (state) => state.call !== null && state.call.end === null;

export function fold(state, ev) {
  state.seq = ev.seq ?? state.seq;
  state.t = ev.t ?? state.t;
  const c = ev.call;
  switch (ev.kind) {
    case 'engine.start':
      state.engine = { version: ev.version, pid: ev.pid, port: ev.port };
      break;
    case 'engine.stop':
      state.engine = null;
      break;
    case 'call.start':
      state.call = { id: c, mode: ev.mode, model: ev.model, voice: ev.voice, start: ev.t, end: null, reason: null, session: 'connecting', detail: null };
      state.speaking = { user: false, voice: false };
      state.usage = null;
      state.usages = [];
      line(state, `c:${c}`, { kind: 'call', t: ev.t, on: true, mode: ev.mode, model: ev.model, voice: ev.voice });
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
      if (!ev.on) state.heard = ev.t;
      break;
    case 'user.words':
    case 'user.typed': {
      const id = `u:${c}:${ev.turn}`;
      const typed = ev.kind === 'user.typed';
      const it = state.byId.get(id) ?? line(state, id, { kind: 'user', t: ev.t, typed });
      it.text = ev.text;
      it.final = typed || ev.final;
      if (it.final) state.heard = ev.t;
      break;
    }
    case 'voice.speaking':
      state.speaking.voice = ev.on;
      break;
    case 'voice.words': {
      const id = `v:${c}:${ev.turn}`;
      let it = state.byId.get(id);
      if (!it) {
        const lag = state.heard && ev.t - state.heard < 60 ? ev.t - state.heard : null;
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
      const it = line(state, id, { kind: 'deed', t: ev.t, tool: ev.tool, args: ev.args, chat: ev.chat, running: true, lag });
      state.running.set(id, it);
      break;
    }
    case 'deed.end': {
      const id = `d:${c}:${ev.deed}`;
      const it = state.byId.get(id) ?? line(state, id, { kind: 'deed', t: ev.t, tool: ev.tool, args: {}, chat: null, lag: null });
      Object.assign(it, { running: false, ok: ev.ok, seconds: ev.seconds, result: ev.result, full: ev.full, error: ev.error });
      state.running.delete(id);
      if (ev.ok && it.chat && ev.tool === 'chat_read') state.unheard.delete(it.chat);
      if (ev.ok && it.chat && ev.tool === 'chat_send') {
        const list = state.sent.get(it.chat) ?? [];
        list.push({ t: ev.t, text: String(it.args.prompt ?? '') });
        state.sent.set(it.chat, list.slice(-20));
      }
      break;
    }
    case 'usage':
      state.usage = { prompt: ev.prompt, completion: ev.completion, reasoning: ev.reasoning, audio_in: ev.audio_in, audio_out: ev.audio_out, window: ev.window };
      state.usages.push({ t: ev.t, window: ev.window });
      break;
    case 'memory.order':
      if (ev.op === 'remove') state.orders.delete(ev.n);
      else state.orders.set(ev.n, ev.text);
      line(state, `m:${ev.seq}`, { kind: 'memory', t: ev.t, what: 'order', op: ev.op, n: ev.n, chat: null, text: ev.text });
      break;
    case 'memory.note':
      if (ev.op === 'remove') state.notes.delete(ev.n);
      else state.notes.set(ev.n, { chat: ev.chat, text: ev.text });
      line(state, `m:${ev.seq}`, { kind: 'memory', t: ev.t, what: 'note', op: ev.op, n: ev.n, chat: ev.chat, text: ev.text });
      break;
    case 'memory.gist': {
      state.gists.set(ev.chat, { text: ev.text, t: ev.t, shared: ev.shared });
      const said = state.byId.get(`v:${ev.call}:${ev.turn}`);
      if (said && !said.gists.includes(ev.chat)) said.gists.push(ev.chat);
      break;
    }
    case 'memory.anchor':
      state.anchors += 1;
      line(state, `a:${ev.seq}`, { kind: 'anchor', t: ev.t, reason: ev.reason, chars: ev.chars, window: ev.window });
      break;
    case 'watch':
      if (ev.on) state.watches.add(ev.chat);
      else state.watches.delete(ev.chat);
      break;
    case 'point':
      state.point = ev.chat;
      break;
    case 'fleet.snapshot':
      state.rows = new Map(ev.chats.map((row) => [row.id, row]));
      state.failures = new Map(ev.failures.map((f) => [f.machine, f.error]));
      break;
    case 'fleet.change':
      if (ev.row) state.rows.set(ev.chat, ev.row);
      else state.rows.delete(ev.chat);
      break;
    case 'fleet.fault':
      if (ev.error === null) state.failures.delete(ev.machine);
      else state.failures.set(ev.machine, ev.error);
      line(state, `f:${ev.seq}`, { kind: 'fault', t: ev.t, machine: ev.machine, error: ev.error });
      break;
    case 'chat.answered':
      state.answers.set(ev.chat, { t: ev.t, head: ev.head, chars: ev.chars, seconds: ev.seconds });
      if (!open(state)) state.unheard.set(ev.chat, (state.unheard.get(ev.chat) ?? 0) + 1);
      line(state, `r:${ev.seq}`, { kind: 'answered', t: ev.t, chat: ev.chat, head: ev.head, chars: ev.chars, seconds: ev.seconds, watched: ev.watched });
      break;
    case 'chat.told':
      line(state, `o:${ev.seq}`, { kind: 'told', t: ev.t, sender: ev.sender, text: ev.text });
      break;
    case 'error':
      line(state, `x:${ev.seq}`, { kind: 'error', t: ev.t, where: ev.where, text: ev.text });
      break;
    default: // a kind this page does not know is kept in the list and changes nothing
  }
  return state;
}

// The engine's current fleet and memory laid over the state; the chronicle is left as it is.
export function seed(state, api) {
  if (!api) return state;
  if (api.engine) state.engine = api.engine;
  if (api.fleet) {
    state.rows = new Map((api.fleet.rows ?? []).map((row) => [row.id, row]));
    state.failures = new Map((api.fleet.failures ?? []).map((f) => [f.machine, f.error]));
  }
  const led = api.ledger;
  if (led) {
    state.orders = new Map((led.orders ?? []).map((o) => [o.n, o.text]));
    state.notes = new Map((led.notes ?? []).map((n) => [n.n, { chat: n.chat, text: n.text }]));
    state.watches = new Set((led.watches ?? []).map((w) => w.chat));
    // the ledger is the truth for what was not heard: its counts replace the folded ones
    state.unheard = new Map(Object.entries(led.storylines ?? {}).filter(([, story]) => story.unheard).map(([chat, story]) => [chat, story.unheard]));
    for (const [chat, story] of Object.entries(led.storylines ?? {})) {
      if (story.gist) state.gists.set(chat, { text: story.gist.text, t: story.gist.t, shared: story.gist.shared });
      if (story.sent?.length) state.sent.set(chat, story.sent.map((s) => ({ t: s.t, text: s.text })));
      const last = story.answered?.at(-1);
      if (last) state.answers.set(chat, { t: last.t, head: last.head, chars: last.chars, seconds: null });
    }
  }
  if (typeof api.seq === 'number') state.seq = Math.max(state.seq, api.seq);
  return state;
}

export class Store {
  constructor() {
    this.events = [];
    this.state = blank();
    this.base = null; // the /api/state the view started from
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
    this.events = events.slice();
    this.base = base;
    this.rebuild();
  }

  // One event as it happens.
  push(ev) {
    this.events.push(ev);
    if (this.at !== null) return; // looking at an earlier moment: kept, shown on return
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
    if (this.at !== null && state.rows.size === 0 && this.base) seed(state, { fleet: this.base.fleet });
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
