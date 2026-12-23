// Everything around the view that is not the chronicle: the top bar, the panels it opens
// (voices, past calls, memory, the key to the picture), one chat's readout, and the timeline.

import { h, clock, day, span, tickEvery, timer, count, parts, called, fill } from './dom.js';
import { context, meter, tightest, gone, frontierOf, SECTIONS, byLane } from './store.js';
import { mutedWords } from './deck.js';
import { kindOf } from './layout.js';
import { memoriesOf, memoriesPanel } from './memories.js';

const ROWS = [4, 18, 32]; // the timeline's rows (you, citadel, deeds), px from its top: one a 14 px label row
const VOICE_QUIET_MS = 600; // a voice pick waits this long for the next click before the engine is asked

const KEY = [
  ['heart', 'the keep in the middle: Citadel. Its core burns teal while the voice speaks and amber while you do; muted, it rests warm and closed'],
  ['gauge', 'the lit segments on its crown: how much of the voice’s memory is in use'],
  ['channel', 'the light standing round its foot: the sound of whoever is speaking'],
  ['slab', 'a panel with a name: a project. It stands by its freshest chat’s last activity, the freshest nearest the keep'],
  ['ring', 'an eight-sided line: a round time. Everything inside it was active more recently than that'],
  ['ring outer', 'the outermost line: the longest any chat has been idle'],
  ['lamp k1', 'a name on a panel is a chat. A teal light: working'],
  ['lamp k2', 'gold: waits on you'],
  ['lamp failed', 'red: stopped on an error'],
  ['lamp k4', 'slate: at work, without a word for a while'],
  ['lamp k0', 'unlit: idle'],
  ['lamp k3', 'a small square: dead, lost or killed'],
  ['line teal', 'a beam from the keep: a message to that chat'],
  ['line ivory', 'a beam toward the keep: the chat speaking back'],
  ['slab', 'the panels at the edges: the fleet by state, who needs you, how long chats have been idle, and the voice’s rate limit'],
];

/** The pill's words for the call: {text, cls, title}. `at`: the moment looked back at, `away`: the engine does not answer. */
export function callWords({ at = null, player = null, away = false, live = true, muted = false, wake = null, call = null, model = '', line = 'closed', now = 0 }) {
  if (at !== null) return { text: `looking back at ${clock(at)} · click to return to now`, cls: 'back', title: '' };
  if (player) return { text: `${player.playing ? '▶ playing' : '❚❚ paused'} · ${clock(player.now)} · space to ${player.playing ? 'pause' : 'play'}`, cls: 'back', title: '' };
  if (away) return { text: 'waiting for the engine', cls: 'warn', title: 'The engine does not answer, so nothing is known of the call.' };
  if (muted && live) return { ...mutedWords(wake), cls: 'muted' };
  if (call && call.end === null) {
    const ready = call.session === 'ready';
    return { text: `${ready ? 'live' : call.session} · ${timer(now - call.start)} · ${call.mode === 'text' ? 'typed' : 'voice'} · ${model} · ${call.voice}`, cls: ready ? 'live' : 'warn', title: '' };
  }
  if (line === 'opening') return { text: 'opening the call…', cls: 'warn', title: '' };
  return { text: 'no call', cls: 'idle', title: '' };
}

export class Hud {
  constructor({ store, api, mode, act }) {
    Object.assign(this, { store, api, mode, act });
    const $ = (id) => document.getElementById(id);
    this.el = { engine: $('engine'), pill: $('pill'), mute: $('b-mute'), voice: $('b-voice'), sound: $('b-sound'), calls: $('b-calls'), more: $('b-more'), menu: $('menu'), memory: $('b-memory'), limit: $('b-limit'), key: $('b-key'), pop: $('pop'), readout: $('readout'), time: $('timeline'), timeinfo: $('timeinfo'), banner: $('banner'), signal: $('signal'), say: $('say') };
    this.conn = { word: mode === 'live' ? 'connecting' : mode, detail: null };
    this.line = 'closed';
    this.settings = null;
    this.voices = { audio: new Audio(), urls: new Map(), state: new Map(), said: new Map(), later: null, playing: null, pick: null, timer: null };
    this.voices.audio.onended = () => this.voiceStop();
    this.chat = null;
    this.popped = null;
    const e = this.el;
    e.mute.onclick = () => act.mute();
    e.sound.onclick = () => act.sound();
    e.voice.onclick = () => this.pop('voice');
    e.calls.onclick = () => this.pop('calls');
    e.memory.onclick = () => this.pop('memory');
    e.limit.onclick = () => this.pop('limit');
    e.key.onclick = () => this.pop('key');
    // the fold: opened by its one button, closed by choosing from it or by any press elsewhere
    const unfold = (open) => {
      e.menu.classList.toggle('open', open);
      e.more.setAttribute('aria-expanded', String(open));
    };
    e.more.onclick = () => unfold(!e.menu.classList.contains('open'));
    e.menu.addEventListener('click', () => unfold(false));
    // the press that closes it does nothing else: the view behind stays where it is
    document.addEventListener('pointerdown', (ev) => {
      if (!e.menu.classList.contains('open') || ev.target.closest('#more')) return;
      unfold(false);
      ev.stopPropagation();
    }, { capture: true });
    this.unfold = unfold;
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
      e.mute.hidden = true;
      e.voice.hidden = true;
    }
    document.addEventListener('pointerdown', (ev) => {
      if (this.popped && !e.pop.contains(ev.target) && !ev.target.closest('nav, .gadget.limit')) this.pop(null); // the dial is the limit's button too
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
    // a fault that stays (the graphics) comes back once a passing notice is over
    if (!text && this.standing) [text, bad] = [this.standing, true];
    this.el.banner.hidden = !text;
    this.el.banner.className = bad ? 'bad' : '';
    this.el.banner.textContent = text ?? '';
  }

  // The top bar and the timeline, from the state as it is now. `now` = the view's clock in seconds.
  render(state, now, signal, sound, player, away = false) {
    const e = this.el;
    this.now = now;
    e.engine.textContent = this.mode === 'fixture' ? 'an invented call' : this.mode === 'replay' ? 'a recorded call' : this.conn.word === 'live' ? `engine ${state.engine?.version ?? ''}` : this.conn.word === 'connecting' ? 'reaching the engine…' : 'engine not reachable';
    const call = state.call;
    const open = call && call.end === null;
    const muted = state.lanes.muted;
    const pill = callWords({ at: this.store.at !== null ? state.t : null, player, away, live: this.mode === 'live', muted, wake: state.wake, call, model: call ? this.modelLabel(state, call.model) : '', line: this.line, now });
    e.pill.textContent = pill.text;
    e.pill.className = pill.cls;
    e.pill.title = pill.title;
    e.pill.onclick = this.store.at !== null ? () => this.act.seek(null) : player ? () => player.toggle() : null;
    e.mute.textContent = muted ? 'Unmute' : 'Mute';
    e.mute.className = muted ? 'hot' : '';
    e.mute.setAttribute('aria-pressed', String(muted));
    e.sound.textContent = sound.on ? 'Sound on' : 'Sound off';
    e.voice.textContent = `Voice: ${call && open ? call.voice : this.settings?.voice ?? '…'}`;
    const size = context(state);
    const used = state.usage && size ? state.usage.window / size : 0;
    e.memory.textContent = `Memory ${state.usage && size ? `${(used * 100).toFixed(used < 0.1 ? 1 : 0)}%` : '—'} · ${state.orders.size} orders · ${state.memories.size} memories`;
    this.limit(state, now);
    if (this.popped === 'memory') {
      const shown = e.pop.querySelector('.frontier');
      const kept = this.frontier(state);
      if (shown && shown.outerHTML !== kept.outerHTML) shown.replaceWith(kept); // only when it moved: a title being read on hover stays
    }
    const realU = signal.real('user');
    const realV = signal.real('voice');
    e.signal.textContent = realU && realV ? 'the heart lights with both voices’ real audio' : realV || realU ? `the heart lights with ${realV ? 'the voice’s' : 'your'} real audio; the other side is drawn from its words` : 'no audio here: the heart lights with the words as they arrive';
    this.timeline(state, now, player);
  }

  // The model's name as the engine's settings give it; the id itself when they do not know it.
  modelLabel(state, id) {
    return state.settings?.models?.find((m) => m.id === id)?.label ?? String(id);
  }

  // The Limit button: the tightest meter, ticking with the clock; the open panel is drawn again with it.
  limit(state, now) {
    const b = this.el.limit;
    const tight = tightest(state.quota, now);
    b.hidden = !tight;
    if (!tight) {
      if (this.popped === 'limit') this.pop(null);
      return;
    }
    const { m, v } = tight;
    const share = m.line ? v.left / m.line : 0;
    b.textContent = v.held ? `Limit held ${span(v.held)}` : `Limit ${count(v.left)} left${v.back ? ` · +${count(v.back)} in ${span(v.next)}` : ''}`;
    b.className = v.held || share < 0.15 ? 'red' : share < 0.4 ? 'amber' : '';
    if (this.popped === 'limit') this.limitPanel(this.el.pop, state, now);
  }

  // The focused lane's frontier: each section's numbered titles (the text on hover), then its next line.
  frontier(state) {
    const kept = frontierOf(state, state.lanes.focused);
    return h('div', { class: 'frontier' }, SECTIONS.filter((s) => kept[s].size).map((s) => h('section', { class: s }, h('h4', {}, `${s[0].toUpperCase()}${s.slice(1)} (${kept[s].size})`), h('ul', {}, [...kept[s]].map(([n, item]) => h('li', { title: item.text }, h('i', {}, `[${n}]`), item.title))))), kept.next ? h('p', { class: 'note next' }, `Next: ${kept.next}`) : null, SECTIONS.every((s) => !kept[s].size) && !kept.next ? h('p', { class: 'note' }, 'The voice has kept nothing in this conversation yet.') : null);
  }

  limitPanel(box, state, now) {
    const q = state.quota;
    const sentence = (m) => {
      const clockAt = m.basis_t ? clock(m.basis_t) : '';
      const by = `${q.provider} publishes ${count(m.published)} ${m.label}.`;
      if (m.basis === 'refused') return `${by} At ${clockAt} it refused at ${count(m.line)}, so Citadel measures against that until it lets more through.`;
      if (m.highest) return `${by} Citadel measures against that; the most that ever passed is ${count(m.highest)}, which is not a limit.`;
      return `${by} Citadel measures against that until ${q.provider} refuses below it.`;
    };
    const each = (q?.meters ?? []).map((m) => {
      const v = meter(m, now);
      const scale = Math.max(m.line, m.published) || 1;
      const pct = (n) => `${Math.min(100, (n / scale) * 100).toFixed(2)}%`;
      return h('section', { class: 'meter' },
        h('h4', {}, m.label),
        h('div', { class: 'bar' },
          h('i', { class: 'fill', style: `width:${pct(v.used)}` }),
          m.line < scale ? h('i', { class: 'mark line', title: `line ${count(m.line)}`, style: `left:${pct(m.line)}` }) : null,
          h('i', { class: 'mark', title: `published ${count(m.published)}`, style: `left:${pct(m.published)}` })),
        h('p', {}, `${count(v.used)} used · ${count(v.left)} left · line ${count(m.line)} (the mark: ${count(m.published)} published)`),
        v.held ? h('p', { class: 'bad' }, `${q.provider} said to wait: held ${span(v.held)} more`) : null,
        h('p', {}, v.back ? `${count(v.back)} ${v.back === 1 ? `${m.counts.slice(0, -1)} comes` : `${m.counts} come`} back in ${span(v.next)}; all of it in ${span(v.clear)}` : 'Nothing is waiting to come back.'),
        h('p', { class: 'note' }, sentence(m)),
        h('p', { class: 'note' }, `Source: ${m.source}`));
    });
    fill(box,
      h('h3', {}, q ? `${q.provider}’s limits` : 'Limits'),
      each,
      h('p', { class: 'note' }, 'The count is what this Citadel spent; other programs using the same key are not in it.'),
      this.store.at !== null || this.mode !== 'live' ? h('p', { class: 'note' }, `Shown as it stood at ${clock(now)}.`) : null);
  }

  timeline(state, now, player) {
    const cv = this.el.time;
    const ratio = (window.devicePixelRatio || 1) * (Number(document.documentElement.style.getPropertyValue('--z')) || 1);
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
      g.fillRect(x(a), y, Math.max(1.5, x(b) - x(a)), 6);
    };
    g.fillStyle = 'rgba(214,226,244,0.07)';
    for (const y of ROWS) g.fillRect(0, y + 2, w, 1);
    const open = { user: null, voice: null };
    const deeds = new Map();
    for (const ev of events) {
      if (ev.kind === 'user.speaking' || ev.kind === 'voice.speaking') {
        const who = ev.kind === 'user.speaking' ? 'user' : 'voice';
        if (ev.on) open[who] = ev.t;
        else if (open[who] !== null) {
          bar(open[who], ev.t, who === 'user' ? ROWS[0] : ROWS[1], who === 'user' ? '#ffa347' : '#35ebcf');
          open[who] = null;
        }
      } else if (ev.kind === 'user.typed') bar(ev.t, ev.t, ROWS[0], '#ffa347');
      else if (ev.kind === 'deed.start') deeds.set(ev.deed, ev.t);
      else if (ev.kind === 'deed.end') bar(deeds.get(ev.deed) ?? ev.t, ev.t, ROWS[2], ev.ok ? '#c9d3e0' : '#ff6a5e');
      else if (ev.kind === 'chat.answered' || (ev.kind === 'error' && !ev.over) || ev.kind === 'memory.anchor') {
        g.fillStyle = ev.kind === 'error' ? '#ff6a5e' : ev.kind === 'chat.answered' ? '#ffd386' : '#6e87a6';
        g.fillRect(x(ev.t) - 0.75, 2, 1.5, hgt - 4);
      }
    }
    // the clock under the rows: a mark at every round moment, far enough apart to read
    const every = tickEvery(this.t1 - this.t0, w);
    const offset = new Date(this.t0 * 1000).getTimezoneOffset() * 60;
    g.font = "600 13px 'Saira Condensed', 'Saira Semi Condensed', sans-serif";
    g.textBaseline = 'alphabetic';
    for (let t = Math.ceil((this.t0 - offset) / every) * every + offset; t <= this.t1; t += every) {
      const px = Math.round(x(t)) + 0.5;
      g.fillStyle = 'rgba(132, 214, 236, 0.14)';
      g.fillRect(px - 0.5, 0, 1, hgt - 15);
      g.fillStyle = 'rgba(132, 214, 236, 0.6)';
      g.fillRect(px - 0.5, hgt - 15, 1, 4);
      const said = every >= 86400 ? day(t).slice(0, -6) : every < 60 ? clock(t) : clock(t).slice(0, 5);
      const width = g.measureText(said).width;
      g.fillStyle = '#8fb8c4';
      if (px + 4 + width <= w) g.fillText(said, px + 4, hgt - 3); // a time that would not fit is left out, never shoved
    }
    // and a small one at each fifth between them
    g.fillStyle = 'rgba(132, 214, 236, 0.22)';
    for (let t = Math.ceil((this.t0 - offset) / (every / 5)) * (every / 5) + offset; t <= this.t1; t += every / 5) g.fillRect(Math.round(x(t)), hgt - 15, 1, 2);
    const head = player ? player.now : this.store.at !== null ? state.t : end ? end.t : now;
    g.fillStyle = '#ffffff';
    g.fillRect(x(head) - 1, 0, 2, hgt);
    this.el.timeinfo.textContent = `${clock(this.t0)} — ${clock(this.t1)} · ${span(this.t1 - this.t0)}${player ? ' · silences over 4 s are skipped' : ''}${player || this.store.at !== null ? ` · the limit shown is how it stood at ${clock(now)}` : ''}`;
  }

  // The voice panel: each voice with its word and a play button, then the models. The engine's /api/state
  // names them all; a voice's sample is fetched once (the engine makes it on the first ask) and kept.
  voicePanel(box) {
    const v = this.voices;
    const s = this.settings;
    const again = () => {
      if (this.popped !== 'voice') return;
      this.popped = null;
      this.pop('voice');
    };
    this.voiceAgain = again;
    const call = this.store.state.call;
    const shown = v.pick ?? (call && call.end === null ? call.voice : s?.voice); // the row on: the pick not yet sent, else the open call's voice (what the pill says)
    const send = async (change) => {
      const later = await this.act.settings(change);
      // a voice alone changes now: it keeps the note of a model still pending; the note holds for the call it was said on
      if (later || !change.voice) [v.later, v.laterCall] = [later, this.store.state.call?.id ?? null];
    };
    const choose = async (change) => {
      if (!change.voice) {
        await send(change);
        return again();
      }
      // a voice is sent once the owner stops clicking: each send reconnects the call
      v.pick = change.voice;
      clearTimeout(v.timer);
      v.timer = setTimeout(async () => {
        await send(change);
        v.pick = null;
        again();
      }, VOICE_QUIET_MS);
      again();
    };
    const row = (voice) => {
      const state = v.state.get(voice.id) ?? 'idle';
      const play = h('button', { class: `play ${state}`, 'aria-label': state === 'playing' ? `Stop ${voice.id}` : `Play ${voice.id}`, disabled: state === 'working', onclick: () => this.voicePlay(voice.id) }, { idle: '▶', working: '…', playing: '■', failed: '▶' }[state]);
      return h('li', { class: `voice${voice.id === shown ? ' on' : ''}` },
        h('div', { class: 'pick', tabindex: '0', role: 'button', 'aria-pressed': voice.id === shown ? 'true' : 'false', onclick: () => choose({ voice: voice.id }), onkeydown: (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); choose({ voice: voice.id }); } } },
          h('b', {}, voice.id), h('span', {}, voice.word), state === 'working' ? h('em', {}, 'making its sample…') : null),
        play,
        v.said.get(voice.id) ? h('p', { class: 'fail', role: 'alert' }, v.said.get(voice.id)) : null);
    };
    if (!s) return fill(box, h('h3', {}, 'The voice'), h('p', { class: 'note' }, 'The engine has not answered yet.'));
    fill(box,
      h('h3', {}, `The voice · ${s.label}`),
      h('p', { class: 'note' }, 'Press ▶ to hear a voice; click its row to choose it. An open call changes voice within a few seconds.'),
      v.later && this.store.state.call?.end === null && this.store.state.call.id === v.laterCall ? h('p', { class: 'note later' }, v.later) : null,
      h('ul', { class: 'voices' }, (s.voices ?? []).map(row)),
      s.models?.length ? h('h4', {}, 'The model') : null,
      h('div', { class: 'grid wide' }, (s.models ?? []).map((m) => h('button', { class: m.id === s.model ? 'on' : '', onclick: () => choose({ model: m.id }) }, h('b', {}, m.label), h('span', {}, `${count(m.context)} tokens of memory`)))),
    );
  }

  voiceStop() {
    const v = this.voices;
    v.audio.pause();
    if (v.playing) v.state.set(v.playing, 'idle');
    v.playing = null;
    this.voiceAgain?.();
  }

  async voicePlay(id) {
    const v = this.voices;
    const was = v.playing;
    this.voiceStop();
    if (was === id) return;
    v.said.delete(id);
    if (!v.urls.has(id)) {
      v.state.set(id, 'working');
      this.voiceAgain?.();
      try {
        v.urls.set(id, URL.createObjectURL(await (await this.api.request('GET', `/api/voice?voice=${encodeURIComponent(id)}`)).blob()));
      } catch (err) {
        v.state.set(id, 'failed');
        v.said.set(id, err.message);
        this.voiceAgain?.();
        return;
      }
    }
    v.audio.src = v.urls.get(id);
    v.playing = id;
    v.state.set(id, 'playing');
    this.voiceAgain?.();
    try {
      await v.audio.play();
    } catch (err) {
      v.playing = null;
      v.state.set(id, 'failed');
      v.said.set(id, `The browser would not play it: ${err.message}`);
      this.voiceAgain?.();
    }
  }

  pop(which) {
    const box = this.el.pop;
    this.popped = which === this.popped ? null : which;
    box.hidden = this.popped === null;
    if (box.hidden) return;
    const state = this.store.state;
    const name = (chat) => h('b', { class: 'chat', onclick: () => (this.pop(null), this.act.pick(chat)) }, called(chat));
    if (which === 'key') {
      fill(box, h('h3', {}, 'What the citadel shows'), h('ul', { class: 'key' }, KEY.map(([mark, text]) => h('li', {}, h('i', { class: mark }), text))), h('p', { class: 'note' }, 'Keys: / type to the voice · ← → the conversation before or after · Alt+1…9 a conversation · space play or pause a recording · M mute or unmute · S sound · drag to move · wheel to zoom · click a project to go to it · Esc back · ? this panel'));
    } else if (which === 'memory') {
      const u = state.usage;
      fill(box, 
        h('h3', {}, 'What the voice remembers'),
        this.frontier(state),
        h('p', { class: 'note' }, u ? `Its window holds ${count(u.window)}${context(state) ? ` of ${count(context(state))}` : ''} tokens. Past about four fifths the oldest turns drop out; Citadel then gives it this memory again (${state.anchors} time${state.anchors === 1 ? '' : 's'} so far).` : 'No turn has been counted yet in this call.'),
        h('h4', {}, `Standing orders (${state.orders.size})`),
        h('ul', {}, [...state.orders].map(([n, text]) => h('li', {}, h('i', {}, `[${n}]`), text))),
        memoriesPanel(state, this.mode === 'live' ? this.api : null),
        h('h4', {}, `What it last said about each chat it read (${state.gists.size})`),
        h('ul', {}, [...state.gists].map(([chat, gist]) => h('li', {}, name(chat), `: ${gist.text}`))),
        h('h4', {}, `Waiting to tell you (${state.watches.size})`),
        h('ul', {}, [...state.watches].map((chat) => h('li', {}, name(chat)))),
        this.mode === 'live' ? h('button', { onclick: () => this.act.anchor() }, 'Give the voice its memory again now') : null,
      );
    } else if (which === 'limit') {
      this.limitPanel(box, state, this.now);
    } else if (which === 'voice') {
      this.voicePanel(box);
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
          const row = (c) => h('a', { class: 'row', href: link(`?replay=${encodeURIComponent(c.call)}`) }, h('b', {}, day(c.start)), h('span', {}, `${c.end ? span(c.end - c.start) : 'open now'} · ${c.mode === 'text' ? 'typed' : 'voice'} · ${c.turns} turns · ${c.deeds} deeds`));
          const groups = byLane(calls, this.store.state.lanes.lanes);
          fill(box, h('h3', {}, `Past calls (${calls.length})`), back, calls.length ? null : h('p', { class: 'note' }, 'No call has been recorded yet.'), ...groups.map((g) => [h('h4', { class: 'lane', title: g.name }, `${g.name} · ${g.calls.length}`), ...g.calls.map(row)]));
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
    const [machine, name] = [parts(chat)[0], called(chat)];
    const gist = state.gists.get(chat);
    const memories = memoriesOf(state, chat);
    const sent = state.sent.get(chat) ?? [];
    const answer = state.answers.get(chat);
    const whole = h('pre', { class: 'whole' }, this.mode === 'live' ? 'Reading its last answer…' : answer ? `${answer.head}\n\n(a recording keeps the first 600 characters of an answer)` : 'This recording holds no answer of this chat.');
    const watched = state.watches.has(chat);
    const kids = [
      h('button', { class: 'close', onclick: () => this.act.pick(null), title: 'Let go (Esc)' }, '×'),
      h('h2', {}, name),
      h('p', { class: `state k${kindOf(row.state)}` }, h('i', { class: 'dot' }), `${row.since != null ? `${row.state} for ${span(Math.max(0, now - row.since))}` : row.state === 'working' ? row.state : `${row.state}, since when unknown`} · ${machine}`),
      h('p', { class: 'note' }, [row.dir, row.engine, row.model, row.work != null ? `${count(Math.round(row.work / 1024))} KB of transcript` : 'transcript size not readable from here'].filter(Boolean).join(' · ')),
      h('p', { class: 'note' }, 'While this chat is held, “this chat” means it when you speak.'),
      this.mode === 'live' && !gone(row.state) ? h('button', { class: watched ? 'on' : '', onclick: () => this.act.watch(chat, !watched) }, watched ? 'The voice will tell you its next answer · stop' : 'Tell me its next answer') : null,
      gist ? h('section', {}, h('h4', {}, `What the voice last said about it · ${clock(gist.t)}`), h('p', { class: 'words' }, gist.text)) : h('section', {}, h('h4', {}, 'The voice has not read this chat yet')),
      memories.length ? h('section', {}, h('h4', {}, 'The voice’s memories of it'), h('ul', {}, memories.map((one) => h('li', {}, one.line)))) : null,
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
