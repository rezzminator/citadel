// Everything around the view that is not the chronicle: the top bar, the panels it opens
// (voices, past calls, memory, the key to the picture), one chat's readout, and the timeline.

import { h, clock, day, span, timer, count, parts, fill } from './dom.js';
import { WINDOW_TOKENS, gone } from './store.js';

// Google's own one-word description of each voice.
const VOICES = { Zephyr: 'bright', Puck: 'upbeat', Charon: 'informative', Kore: 'firm', Fenrir: 'excitable', Leda: 'youthful', Orus: 'firm', Aoede: 'breezy', Callirrhoe: 'easy-going', Autonoe: 'bright', Enceladus: 'breathy', Iapetus: 'clear', Umbriel: 'easy-going', Algieba: 'smooth', Despina: 'smooth', Erinome: 'clear', Algenib: 'gravelly', Rasalgethi: 'informative', Laomedeia: 'upbeat', Achernar: 'soft', Alnilam: 'firm', Schedar: 'even', Gacrux: 'mature', Pulcherrima: 'forward', Achird: 'friendly', Zubenelgenubi: 'casual', Vindemiatrix: 'gentle', Sadachbia: 'lively', Sadaltager: 'knowledgeable', Sulafat: 'warm' };

const KEY = [
  ['tower', 'a chat; its height is its transcript’s size (hatched: size not readable from here)'],
  ['dot k1', 'working'],
  ['dot k2', 'waits on you'],
  ['dot k0', 'idle'],
  ['dot k3', 'dead, lost or killed: the outer wall'],
  ['ring amber', 'dashed ring: you asked to hear its next answer'],
  ['beam', 'a deed: light runs the way the words run, out for a send, in for a read'],
  ['rings teal', 'rings leaving the Keep: how loud the voice was, last 8 s'],
  ['rings amber', 'rings entering by the gate: how loud you were'],
  ['arc', `arc around the Keep: the voice’s memory in use, of ${count(WINDOW_TOKENS)} tokens; the notch is where the oldest turns start to drop`],
];

export class Hud {
  constructor({ store, api, mode, act }) {
    Object.assign(this, { store, api, mode, act });
    const $ = (id) => document.getElementById(id);
    this.el = { engine: $('engine'), pill: $('pill'), call: $('b-call'), mic: $('b-mic'), voice: $('b-voice'), sound: $('b-sound'), calls: $('b-calls'), memory: $('b-memory'), key: $('b-key'), pop: $('pop'), readout: $('readout'), time: $('timeline'), timeinfo: $('timeinfo'), banner: $('banner'), signal: $('signal'), say: $('say') };
    this.conn = { word: mode === 'live' ? 'connecting' : mode, detail: null };
    this.line = 'closed';
    this.settings = null;
    this.chat = null;
    this.popped = null;
    const e = this.el;
    e.call.onclick = () => act.call();
    e.mic.onclick = () => act.mute();
    e.sound.onclick = () => act.sound();
    e.voice.onclick = () => this.pop('voice');
    e.calls.onclick = () => this.pop('calls');
    e.memory.onclick = () => this.pop('memory');
    e.key.onclick = () => this.pop('key');
    e.say.onsubmit = (ev) => {
      ev.preventDefault();
      const input = e.say.querySelector('input');
      const text = input.value.trim();
      if (!text) return;
      input.value = '';
      act.say(text);
    };
    if (mode !== 'live') {
      e.say.querySelector('input').disabled = true;
      e.say.querySelector('input').placeholder = 'A recording: sending is off.';
      e.call.hidden = true;
      e.mic.hidden = true;
      e.voice.hidden = true;
    }
    document.addEventListener('pointerdown', (ev) => {
      if (this.popped && !e.pop.contains(ev.target) && !ev.target.closest('nav')) this.pop(null);
    });
    const seekAt = (ev) => {
      const box = e.time.getBoundingClientRect();
      act.seek(this.t0 + ((ev.clientX - box.left) / box.width) * (this.t1 - this.t0));
    };
    e.time.onpointerdown = (ev) => {
      e.time.setPointerCapture(ev.pointerId);
      seekAt(ev);
      e.time.onpointermove = seekAt;
    };
    e.time.onpointerup = () => {
      e.time.onpointermove = null;
    };
  }

  banner(text, bad = true) {
    this.el.banner.hidden = !text;
    this.el.banner.className = bad ? 'bad' : '';
    this.el.banner.textContent = text ?? '';
  }

  // The top bar and the timeline, from the state as it is now. `now` = the view's clock in seconds.
  render(state, now, signal, sound, player) {
    const e = this.el;
    e.engine.textContent = this.mode === 'fixture' ? 'an invented call' : this.mode === 'replay' ? 'a recorded call' : this.conn.word === 'live' ? `engine ${state.engine?.version ?? ''}` : this.conn.word === 'connecting' ? 'reaching the engine…' : 'engine not reachable';
    const call = state.call;
    const open = call && call.end === null;
    let pill = 'no call';
    let cls = 'idle';
    if (this.store.at !== null) {
      pill = `looking back at ${clock(state.t)} · click to return to now`;
      cls = 'back';
    } else if (player) {
      pill = `${player.playing ? '▶ playing' : '❚❚ paused'} · ${clock(player.now)} · space to ${player.playing ? 'pause' : 'play'}`;
      cls = 'back';
    } else if (open) {
      const how = call.session === 'ready' ? 'live' : call.session;
      pill = `${how} · ${timer(now - call.start)} · ${call.mode === 'text' ? 'typed' : 'voice'} · ${String(call.model).replace('models/', '')} · ${call.voice}`;
      cls = call.session === 'ready' ? 'live' : 'warn';
    } else if (this.line === 'opening') {
      pill = 'opening the call…';
      cls = 'warn';
    }
    e.pill.textContent = pill;
    e.pill.className = cls;
    e.pill.onclick = this.store.at !== null ? () => this.act.seek(null) : player ? () => player.toggle() : null;
    const onCall = open || this.line === 'open' || this.line === 'opening';
    e.call.textContent = onCall ? 'Hang up' : 'Call';
    e.call.className = onCall ? 'hot' : 'go';
    e.mic.textContent = this.muted ? 'Mic off' : 'Mic on';
    e.mic.disabled = this.line !== 'open';
    e.mic.className = this.muted ? 'hot' : '';
    e.sound.textContent = sound.on ? 'Sound on' : 'Sound off';
    e.voice.textContent = `Voice: ${call && open ? call.voice : this.settings?.voice ?? '…'}`;
    const used = state.usage ? state.usage.window / WINDOW_TOKENS : 0;
    e.memory.textContent = `Memory ${state.usage ? `${(used * 100).toFixed(used < 0.1 ? 1 : 0)}%` : '—'} · ${state.orders.size} orders · ${state.notes.size} notes`;
    const realU = signal.real('user');
    const realV = signal.real('voice');
    e.signal.textContent = realU && realV ? 'the Keep moves to both voices’ real audio' : realV || realU ? `the Keep moves to ${realV ? 'the voice’s' : 'your'} real audio; the other side is drawn from its words` : 'no audio here: the Keep moves to the words as they arrive';
    this.timeline(state, now, player);
  }

  timeline(state, now, player) {
    const cv = this.el.time;
    const ratio = window.devicePixelRatio || 1;
    const w = cv.clientWidth;
    const hgt = cv.clientHeight;
    if (cv.width !== Math.round(w * ratio)) {
      cv.width = Math.round(w * ratio);
      cv.height = Math.round(hgt * ratio);
    }
    const g = cv.getContext('2d');
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.clearRect(0, 0, w, hgt);
    const events = player ? player.events : this.store.callEvents();
    const first = events.find((ev) => ev.kind === 'call.start') ?? events[0];
    if (!first) {
      this.el.timeinfo.textContent = '';
      return;
    }
    const last = events.at(-1);
    const end = events.find((ev) => ev.kind === 'call.end');
    this.t0 = first.t;
    this.t1 = Math.max(this.t0 + 20, end ? end.t : player ? last.t : now);
    const x = (t) => ((t - this.t0) / (this.t1 - this.t0)) * w;
    const bar = (a, b, y, color) => {
      g.fillStyle = color;
      g.fillRect(x(a), y, Math.max(1.5, x(b) - x(a)), 5);
    };
    g.fillStyle = 'rgba(120,160,190,0.14)';
    for (const y of [6, 17, 28]) g.fillRect(0, y + 2, w, 1);
    const open = { user: null, voice: null };
    const deeds = new Map();
    for (const ev of events) {
      if (ev.kind === 'user.speaking' || ev.kind === 'voice.speaking') {
        const who = ev.kind === 'user.speaking' ? 'user' : 'voice';
        if (ev.on) open[who] = ev.t;
        else if (open[who] !== null) {
          bar(open[who], ev.t, who === 'user' ? 6 : 17, who === 'user' ? '#ffa838' : '#2ef2d6');
          open[who] = null;
        }
      } else if (ev.kind === 'user.typed') bar(ev.t, ev.t, 6, '#ffa838');
      else if (ev.kind === 'deed.start') deeds.set(ev.deed, ev.t);
      else if (ev.kind === 'deed.end') bar(deeds.get(ev.deed) ?? ev.t, ev.t, 28, ev.ok ? '#d9f6ff' : '#ff4a3d');
      else if (ev.kind === 'chat.answered' || ev.kind === 'error' || ev.kind === 'memory.anchor') {
        g.fillStyle = ev.kind === 'error' ? '#ff4a3d' : ev.kind === 'chat.answered' ? '#ffd9a0' : '#8fb4d0';
        g.fillRect(x(ev.t) - 0.75, 2, 1.5, hgt - 4);
      }
    }
    const head = player ? player.now : this.store.at !== null ? state.t : end ? end.t : now;
    g.fillStyle = '#ffffff';
    g.fillRect(x(head) - 1, 0, 2, hgt);
    this.el.timeinfo.textContent = `${clock(this.t0)} — ${clock(this.t1)} · ${span(this.t1 - this.t0)}${player ? ' · silences over 4 s are skipped' : ''}`;
  }

  pop(which) {
    const box = this.el.pop;
    this.popped = which === this.popped ? null : which;
    box.hidden = this.popped === null;
    if (box.hidden) return;
    const state = this.store.state;
    const name = (chat) => h('b', { class: 'chat', onclick: () => (this.pop(null), this.act.pick(chat)) }, parts(chat)[1]);
    if (which === 'key') {
      fill(box, h('h3', {}, 'What the picture says'), h('ul', { class: 'key' }, KEY.map(([mark, text]) => h('li', {}, h('i', { class: mark }), text))), h('p', { class: 'note' }, 'Keys: / type to the voice · space play or pause a recording · M microphone · S sound · Esc let go of a chat · ? this panel'));
    } else if (which === 'memory') {
      const u = state.usage;
      fill(box, 
        h('h3', {}, 'What the voice remembers'),
        h('p', { class: 'note' }, u ? `Its window holds ${count(u.window)} of ${count(WINDOW_TOKENS)} tokens. Past about four fifths the oldest turns drop out; Citadel then gives it this memory again (${state.anchors} time${state.anchors === 1 ? '' : 's'} so far).` : 'No turn has been counted yet in this call.'),
        h('h4', {}, `Standing orders (${state.orders.size})`),
        h('ul', {}, [...state.orders].map(([n, text]) => h('li', {}, h('i', {}, `[${n}]`), text))),
        h('h4', {}, `Notes (${state.notes.size})`),
        h('ul', {}, [...state.notes].map(([n, note]) => h('li', {}, h('i', {}, `[${n}]`), note.chat ? [name(note.chat), ': '] : null, note.text))),
        h('h4', {}, `What it last said about each chat it read (${state.gists.size})`),
        h('ul', {}, [...state.gists].map(([chat, gist]) => h('li', {}, name(chat), `: ${gist.text}`))),
        h('h4', {}, `Waiting to tell you (${state.watches.size})`),
        h('ul', {}, [...state.watches].map((chat) => h('li', {}, name(chat)))),
        this.mode === 'live' ? h('button', { onclick: () => this.act.anchor() }, 'Give the voice its memory again now') : null,
      );
    } else if (which === 'voice') {
      const names = (this.settings?.voices ?? Object.keys(VOICES)).map((v) => (typeof v === 'string' ? v : v.name));
      const models = (this.settings?.models ?? []).map((m) => (typeof m === 'string' ? m : m.name));
      fill(box, 
        h('h3', {}, 'The voice'),
        h('p', { class: 'note' }, 'Pick one to hear it: an open call changes voice within a few seconds.'),
        h('div', { class: 'grid' }, names.map((v) => h('button', { class: v === this.settings?.voice ? 'on' : '', onclick: () => this.act.settings({ voice: v }) }, h('b', {}, v), h('span', {}, VOICES[v] ?? '')))),
        models.length ? h('h4', {}, 'The model') : null,
        h('div', { class: 'grid wide' }, models.map((m) => h('button', { class: m === this.settings?.model ? 'on' : '', onclick: () => this.act.settings({ model: m }) }, h('b', {}, m.replace('models/', ''))))),
      );
    } else if (which === 'calls') {
      fill(box, h('h3', {}, 'Past calls'), h('p', { class: 'note' }, 'Loading…'));
      const link = (query) => `${location.pathname}${query}${location.hash}`;
      const back = this.mode === 'live' ? null : h('a', { class: 'row', href: link('') }, h('b', {}, '← back to now'));
      if (this.mode === 'fixture') {
        fill(box, h('h3', {}, 'Past calls'), back, h('p', { class: 'note' }, 'This is the invented call; past calls need the engine.'));
        return;
      }
      this.api.get('/api/calls').then(
        (calls) => {
          if (this.popped !== 'calls') return;
          fill(box, h('h3', {}, `Past calls (${calls.length})`), back, calls.length ? null : h('p', { class: 'note' }, 'No call has been recorded yet.'), ...calls.map((c) => h('a', { class: 'row', href: link(`?replay=${encodeURIComponent(c.call)}`) }, h('b', {}, day(c.start)), h('span', {}, `${c.end ? span(c.end - c.start) : 'open now'} · ${c.mode === 'text' ? 'typed' : 'voice'} · ${c.turns} turns · ${c.deeds} deeds`))));
        },
        (err) => fill(box, h('h3', {}, 'Past calls'), h('p', { class: 'note bad' }, err.message)),
      );
    }
  }

  // One chat's readout; null closes it. Shown from what the page knows at once, then the engine's whole answer.
  select(chat, now) {
    const box = this.el.readout;
    this.chat = chat;
    const row = chat ? this.store.state.rows.get(chat) : null;
    box.hidden = !row;
    if (!row) return;
    const state = this.store.state;
    const [machine, name] = parts(chat);
    const gist = state.gists.get(chat);
    const notes = [...state.notes].filter(([, n]) => n.chat === chat);
    const sent = state.sent.get(chat) ?? [];
    const answer = state.answers.get(chat);
    const whole = h('pre', { class: 'whole' }, this.mode === 'live' ? 'Reading its last answer…' : answer ? `${answer.head}\n\n(a recording keeps the first 600 characters of an answer)` : 'This recording holds no answer of this chat.');
    const watched = state.watches.has(chat);
    const kids = [
      h('button', { class: 'close', onclick: () => this.act.pick(null), title: 'Let go (Esc)' }, '×'),
      h('h2', {}, name),
      h('p', { class: `state k${gone(row.state) ? 3 : row.state === 'working' ? 1 : row.state === 'waiting' || row.state === 'blocked' ? 2 : 0}` }, h('i', { class: 'dot' }), `${row.state} for ${span(Math.max(0, now - row.since))} · ${machine}`),
      h('p', { class: 'note' }, [row.dir, row.engine, row.model, row.work != null ? `${count(Math.round(row.work / 1024))} KB of transcript` : 'transcript size not readable from here'].filter(Boolean).join(' · ')),
      h('p', { class: 'note' }, 'While this chat is held, “this chat” means it when you speak.'),
      this.mode === 'live' && !gone(row.state) ? h('button', { class: watched ? 'on' : '', onclick: () => this.act.watch(chat, !watched) }, watched ? 'The voice will tell you its next answer · stop' : 'Tell me its next answer') : null,
      gist ? h('section', {}, h('h4', {}, `What the voice last said about it · ${clock(gist.t)}`), h('p', { class: 'serif' }, gist.text)) : h('section', {}, h('h4', {}, 'The voice has not read this chat yet')),
      notes.length ? h('section', {}, h('h4', {}, 'The voice’s notes'), h('ul', {}, notes.map(([n, note]) => h('li', {}, h('i', {}, `[${n}]`), note.text)))) : null,
      sent.length ? h('section', {}, h('h4', {}, `Sent to it by the voice (${sent.length})`), ...sent.slice(-3).map((s) => h('pre', {}, `${clock(s.t)}  ${s.text}`))) : null,
      row.last_prompt ? h('section', {}, h('h4', {}, 'Its last prompt, first 200 characters'), h('pre', {}, row.last_prompt)) : null,
      h('section', {}, h('h4', {}, 'Its last finished answer'), whole),
    ];
    fill(box, ...kids);
    if (this.mode !== 'live') return;
    this.api.get(`/api/chat?id=${encodeURIComponent(chat)}`).then(
      (got) => {
        if (this.chat === chat) whole.textContent = got.last || 'It has not finished an answer yet.';
      },
      (err) => {
        if (this.chat === chat) whole.textContent = `Its last answer could not be read: ${err.message}`;
      },
    );
  }
}
