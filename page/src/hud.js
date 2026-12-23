// The few words over the picture that are not the talk: the call's state, Mute and More, what More opens
// (voices, past calls, memory, the limit, the key to the picture), one chat's readout, and the call's time.

import { h, clock, day, span, tickEvery, timer, count, parts, called, fill } from './dom.js';
import { context, meter, tightest, gone, frontierOf, SECTIONS, byLane } from './store.js';
import { idleFor, moodOf } from './realm.js';
import { memoriesOf, memoriesPanel } from './memories.js';

const ROWS = [2, 8, 14]; // the timeline's rows (you, citadel, deeds), px from its top
const VOICE_QUIET_MS = 600; // a voice pick waits this long for the next click before the engine is asked
const TINT = { user: '#ffc77c', voice: '#c9a8ff', deed: '#8ff0e6', bad: '#ff8d7c', faint: 'rgba(214, 200, 247, 0.16)', word: '#bfb4da' };

const KEY = [
  ['tower', 'the tower is Citadel. Its violet glass brightens while the voice speaks'],
  ['isle', 'an island is a project, a house on it is a chat. Each keeps its place'],
  ['working', 'every window lit and sparks rising: working'],
  ['waits', 'a tall flame and rings of light: it waits for you'],
  ['fresh', 'a teal lantern over the roof: finished, and you have not looked yet. It goes out once you do'],
  ['idle', 'one or two windows: idle, with how long'],
  ['stalled', 'red failing light under smoke: stalled, or stopped on an error'],
  ['ended', 'a ruin: ended'],
  ['up', 'a light travelling to the tower: that chat has something to tell'],
  ['down', 'a light travelling down: the citadel orders that chat'],
];

// Fills a panel; one drawn again while he reads keeps his place in it.
function sheet(box, ...kids) {
  const was = box.querySelector('.scroll')?.scrollTop ?? 0;
  const body = h('div', { class: 'scroll' });
  fill(body, ...kids);
  box.replaceChildren(body);
  body.scrollTop = was;
}

// What the page says while muted, from GET /api/state's `wake` ({word, fault}; absent = no word).
export function mutedWords(wake) {
  const word = wake?.word ?? '';
  if (wake?.fault) return { text: 'muted · press Unmute', title: `The wake word cannot be heard: ${wake.fault}` };
  if (!word) return { text: 'muted · press Unmute', title: 'The wake word is off: only Unmute (or M) wakes the call.' };
  return { text: `muted · say “${word}” to wake it`, title: `Nothing goes to Google while muted: this Mac listens for “${word}” alone. Unmute (or M) wakes it too.` };
}

/** What asks for his eye beside Mute: the problems of now, else news waiting in another conversation; '' = nothing. */
export function noteOf(state, now) {
  const problems = state.lines.filter((l) => l.kind === 'error' && !l.over && (l.where === 'machine' || now - l.last < 600)).length;
  if (problems) return problems === 1 ? 'a problem' : `${problems} problems`;
  const waiting = state.lanes.lanes.filter((l) => l.id !== state.lanes.focused).reduce((n, l) => n + (l.waiting ?? 0), 0);
  return waiting ? `${waiting} waiting` : '';
}

/** What the page says of the call: {text, cls, title}; `text` stays short, the rest is on hover and under More. */
export function callWords({ at = null, player = null, away = false, live = true, muted = false, wake = null, call = null, model = '', line = 'closed', now = 0 }) {
  if (at !== null) return { text: `looking back at ${clock(at)} · click to return to now`, cls: 'back', title: '' };
  if (player) return { text: `${player.playing ? '▶ playing' : '❚❚ paused'} · ${clock(player.now)} · space to ${player.playing ? 'pause' : 'play'}`, cls: 'back', title: '' };
  if (away) return { text: 'waiting for the engine', cls: 'warn', title: 'The engine does not answer, so nothing is known of the call.' };
  if (muted && live) return { ...mutedWords(wake), cls: 'muted' };
  if (call && call.end === null) {
    const ready = call.session === 'ready';
    return { text: `${ready ? 'live' : call.session} · ${timer(now - call.start)}`, cls: ready ? 'live' : 'warn', title: `${call.mode === 'text' ? 'typed' : 'voice'} · ${model} · ${call.voice}` };
  }
  if (line === 'opening') return { text: 'opening the call…', cls: 'warn', title: '' };
  return { text: 'no call', cls: 'idle', title: '' };
}

export class Hud {
  constructor({ store, api, mode, act }) {
    Object.assign(this, { store, api, mode, act });
    const $ = (id) => document.getElementById(id);
    this.el = { engine: $('engine'), pill: $('pill'), mute: $('b-mute'), voice: $('b-voice'), sound: $('b-sound'), calls: $('b-calls'), more: $('b-more'), menu: $('menu'), memory: $('b-memory'), limit: $('b-limit'), key: $('b-key'), pop: $('pop'), readout: $('readout'), time: $('timeline'), timeinfo: $('timeinfo'), banner: $('banner'), say: $('say'), note: $('b-note'), talk: $('b-talk') };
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
    e.talk.onclick = () => act.talk();
    e.note.onclick = () => act.talk(true);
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
    // the press that closes it does nothing else: no chat behind it is picked or let go
    let spent = false;
    document.addEventListener('pointerdown', (ev) => {
      spent = false;
      if (!e.menu.classList.contains('open') || ev.target.closest('#menu, #b-more')) return;
      unfold(false);
      ev.stopPropagation();
      spent = Boolean(ev.target.closest('#stage, #tags'));
    }, { capture: true });
    document.addEventListener('click', (ev) => {
      if (spent) ev.stopPropagation();
      spent = false;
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
      if (this.popped && !e.pop.contains(ev.target) && !ev.target.closest('nav, #menu')) this.pop(null);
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
    const call = state.call;
    const open = call && call.end === null;
    const muted = state.lanes.muted;
    const pill = callWords({ at: this.store.at !== null ? state.t : null, player, away, live: this.mode === 'live', muted, wake: state.wake, call, model: call ? this.modelLabel(state, call.model) : '', line: this.line, now });
    e.pill.textContent = pill.text;
    e.pill.className = pill.cls === 'live' && state.speaking.voice ? 'live speaks' : pill.cls === 'live' && state.speaking.user ? 'live hears' : pill.cls;
    e.pill.title = pill.title;
    const reached = this.mode === 'fixture' ? 'an invented call' : this.mode === 'replay' ? 'a recorded call' : this.conn.word === 'live' ? `engine ${state.engine?.version ?? ''}` : this.conn.word === 'connecting' ? 'reaching the engine…' : 'engine not reachable';
    e.engine.textContent = [pill.cls === 'live' ? pill.title : null, reached, player ? null : signal.real('voice') || signal.real('user') ? 'the tower moves with the real sound' : null].filter(Boolean).join(' · ');
    // the microphone's warning stands with the talk, which gives way to a panel
    const note = this.deaf && document.body.classList.contains('reading') ? 'you are not heard' : noteOf(state, now);
    e.note.hidden = !note;
    e.note.textContent = note;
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
    if (e.time.offsetParent) this.timeline(state, now, player);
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
    this.el.more.classList.toggle('red', b.className === 'red'); // the limit is behind More: it shows there when it runs out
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
    sheet(box,
      h('h3', {}, q ? `${q.provider}’s limits` : 'Limits'),
      each,
      h('p', { class: 'note' }, 'The count is what this Citadel spent; other programs using the same key are not in it.'),
      this.store.at !== null || this.mode !== 'live' ? h('p', { class: 'note' }, `Shown as it stood at ${clock(now)}.`) : null);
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
      g.fillRect(x(a), y, Math.max(1.5, x(b) - x(a)), 4);
    };
    g.fillStyle = TINT.faint;
    for (const y of ROWS) g.fillRect(0, y + 1.5, w, 1);
    const open = { user: null, voice: null };
    const deeds = new Map();
    for (const ev of events) {
      if (ev.kind === 'user.speaking' || ev.kind === 'voice.speaking') {
        const who = ev.kind === 'user.speaking' ? 'user' : 'voice';
        if (ev.on) open[who] = ev.t;
        else if (open[who] !== null) {
          bar(open[who], ev.t, who === 'user' ? ROWS[0] : ROWS[1], TINT[who]);
          open[who] = null;
        }
      } else if (ev.kind === 'user.typed') bar(ev.t, ev.t, ROWS[0], TINT.user);
      else if (ev.kind === 'deed.start') deeds.set(ev.deed, ev.t);
      else if (ev.kind === 'deed.end') bar(deeds.get(ev.deed) ?? ev.t, ev.t, ROWS[2], ev.ok ? TINT.deed : TINT.bad);
      else if (ev.kind === 'chat.answered' || (ev.kind === 'error' && !ev.over) || ev.kind === 'memory.anchor') {
        g.fillStyle = ev.kind === 'error' ? TINT.bad : ev.kind === 'chat.answered' ? TINT.user : TINT.faint;
        g.fillRect(x(ev.t) - 0.75, 2, 1.5, hgt - 4);
      }
    }
    // the clock under the rows: a mark at every round moment, far enough apart to read
    const every = tickEvery(this.t1 - this.t0, w);
    const offset = new Date(this.t0 * 1000).getTimezoneOffset() * 60;
    g.font = "500 12px 'Avenir Next Condensed', 'Avenir Next', sans-serif";
    g.textBaseline = 'alphabetic';
    for (let t = Math.ceil((this.t0 - offset) / every) * every + offset; t <= this.t1; t += every) {
      const px = Math.round(x(t)) + 0.5;
      g.fillStyle = TINT.faint;
      g.fillRect(px - 0.5, 0, 1, hgt - 15);
      g.fillStyle = TINT.word;
      g.fillRect(px - 0.5, hgt - 15, 1, 4);
      const said = every >= 86400 ? day(t).slice(0, -6) : every < 60 ? clock(t) : clock(t).slice(0, 5);
      const width = g.measureText(said).width;
      g.fillStyle = TINT.word;
      if (px + 4 + width <= w) g.fillText(said, px + 4, hgt - 3); // a time that would not fit is left out, never shoved
    }
    // and a small one at each fifth between them
    g.fillStyle = TINT.faint;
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
    if (!s) return sheet(box, h('h3', {}, 'The voice'), h('p', { class: 'note' }, 'The engine has not answered yet.'));
    sheet(box,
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
    document.body.classList.toggle('reading', !box.hidden || !this.el.readout.hidden);
    if (box.dataset.panel !== which) box.replaceChildren(); // the same one drawn again keeps its place
    box.dataset.panel = which;
    if (box.hidden) return;
    const state = this.store.state;
    const name = (chat) => h('b', { class: 'chat', onclick: () => (this.pop(null), this.act.pick(chat)) }, called(chat));
    if (which === 'key') {
      sheet(box, h('h3', {}, 'What the picture shows'), h('ul', { class: 'key' }, KEY.map(([mark, text]) => h('li', {}, h('i', { class: mark }), text))), h('p', { class: 'note' }, 'Keys: M mute or unmute · T the talk · / type to the voice · ← → the conversation before or after · Alt+1…9 a conversation · S sound · space play or pause a recording · Esc let go · ? this. A click on a house or its name holds that chat.'));
    } else if (which === 'memory') {
      const u = state.usage;
      sheet(box, 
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
      sheet(box, h('h3', {}, 'Past calls'), h('p', { class: 'note' }, 'Loading…'));
      const link = (query) => `${location.pathname}${query}${location.hash}`;
      const back = this.mode === 'live' ? null : h('a', { class: 'row', href: link('') }, h('b', {}, '← back to now'));
      if (this.mode === 'fixture') {
        sheet(box, h('h3', {}, 'Past calls'), back, h('p', { class: 'note' }, 'This is the invented call; past calls need the engine.'));
        return;
      }
      this.api.get('/api/calls').then(
        (calls) => {
          if (this.popped !== 'calls') return;
          const row = (c) => h('a', { class: 'row', href: link(`?replay=${encodeURIComponent(c.call)}`) }, h('b', {}, day(c.start)), h('span', {}, `${c.end ? span(c.end - c.start) : 'open now'} · ${c.mode === 'text' ? 'typed' : 'voice'} · ${c.turns} turns · ${c.deeds} deeds`));
          const groups = byLane(calls, this.store.state.lanes.lanes);
          sheet(box, h('h3', {}, `Past calls (${calls.length})`), back, calls.length ? null : h('p', { class: 'note' }, 'No call has been recorded yet.'), ...groups.map((g) => [h('h4', { class: 'lane', title: g.name }, `${g.name} · ${g.calls.length}`), ...g.calls.map(row)]));
        },
        (err) => sheet(box, h('h3', {}, 'Past calls'), h('p', { class: 'note bad' }, err.message)),
      );
    }
  }

  // One chat's readout; null closes it. Shown from what the page knows at once, then the engine's whole answer.
  select(chat, now) {
    const box = this.el.readout;
    if (chat !== this.chat) box.replaceChildren(); // another chat is read from its top
    this.chat = chat;
    const row = chat ? this.store.state.rows.get(chat) : null;
    box.hidden = !row;
    document.body.classList.toggle('reading', !box.hidden || this.popped !== null);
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
      h('h2', {}, name),
      h('p', { class: `state ${moodOf(row)}` }, `${moodOf(row) === 'fresh' ? 'finished, not looked at yet' : row.state}${row.since != null ? ` for ${span(row.state === 'working' ? Math.max(0, now - row.since) : idleFor(row, now))}` : row.state === 'working' ? '' : ', since when unknown'} · ${machine}`),
      h('p', { class: 'note' }, [row.dir, row.engine, row.model, row.work != null ? `${count(Math.round(row.work / 1024))} KB of transcript` : 'transcript size not readable from here'].filter(Boolean).join(' · ')),
      h('p', { class: 'note' }, 'While this chat is held, “this chat” means it when you speak.'),
      this.mode === 'live' && !gone(row.state) ? h('button', { class: watched ? 'on' : '', onclick: () => this.act.watch(chat, !watched) }, watched ? 'The voice will tell you its next answer · stop' : 'Tell me its next answer') : null,
      gist ? h('section', {}, h('h4', {}, `What the voice last said about it · ${clock(gist.t)}`), h('p', { class: 'words' }, gist.text)) : h('section', {}, h('h4', {}, 'The voice has not read this chat yet')),
      memories.length ? h('section', {}, h('h4', {}, 'The voice’s memories of it'), h('ul', {}, memories.map((one) => h('li', {}, one.line)))) : null,
      sent.length ? h('section', {}, h('h4', {}, `Sent to it by the voice (${sent.length})`), ...sent.slice(-3).map((s) => h('pre', {}, `${clock(s.t)}  ${s.text}`))) : null,
      row.last_prompt ? h('section', {}, h('h4', {}, 'Its last prompt, first 200 characters'), h('pre', {}, row.last_prompt)) : null,
      h('section', {}, h('h4', {}, 'Its last finished answer'), whole),
    ];
    sheet(box, ...kids);
    box.prepend(h('button', { class: 'close', onclick: () => this.act.pick(null), title: 'Let go (Esc)', 'aria-label': 'Let go of this chat' }, '×'));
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
