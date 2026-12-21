// Everything around the view that is not the chronicle: the top bar, the panels it opens
// (voices, past calls, memory, the key to the picture), one chat's readout, and the timeline.

import { h, clock, day, span, timer, count, parts, fill } from './dom.js';
import { context, meter, tightest, gone, frontierOf, SECTIONS, byLane } from './store.js';

const VOICE_QUIET_MS = 600; // a voice pick waits this long for the next click before the engine is asked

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
  ['arc', 'arc around the Keep: the voice’s memory in use; the notch is where the oldest turns start to drop'],
];

export class Hud {
  constructor({ store, api, mode, act }) {
    Object.assign(this, { store, api, mode, act });
    const $ = (id) => document.getElementById(id);
    this.el = { engine: $('engine'), pill: $('pill'), mute: $('b-mute'), tabs: $('tabs'), voice: $('b-voice'), sound: $('b-sound'), calls: $('b-calls'), memory: $('b-memory'), limit: $('b-limit'), key: $('b-key'), pop: $('pop'), readout: $('readout'), time: $('timeline'), timeinfo: $('timeinfo'), banner: $('banner'), signal: $('signal'), say: $('say') };
    this.conn = { word: mode === 'live' ? 'connecting' : mode, detail: null };
    this.line = 'closed';
    this.settings = null;
    this.voices = { audio: new Audio(), urls: new Map(), state: new Map(), said: new Map(), later: null, playing: null, pick: null, timer: null };
    this.voices.audio.onended = () => this.voiceStop();
    this.chat = null;
    this.popped = null;
    const e = this.el;
    e.mute.onclick = () => act.mute();
    this.tabsKey = null; // what the tab bar was last drawn from
    e.sound.onclick = () => act.sound();
    e.voice.onclick = () => this.pop('voice');
    e.calls.onclick = () => this.pop('calls');
    e.memory.onclick = () => this.pop('memory');
    e.limit.onclick = () => this.pop('limit');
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
      e.mute.hidden = true;
      e.tabs.hidden = true;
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
    this.now = now;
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
      pill = `${how} · ${timer(now - call.start)} · ${call.mode === 'text' ? 'typed' : 'voice'} · ${this.modelLabel(state, call.model)} · ${call.voice}`;
      cls = call.session === 'ready' ? 'live' : 'warn';
    } else if (this.line === 'opening') {
      pill = 'opening the call…';
      cls = 'warn';
    }
    e.pill.textContent = pill;
    e.pill.className = cls;
    e.pill.onclick = this.store.at !== null ? () => this.act.seek(null) : player ? () => player.toggle() : null;
    const muted = state.lanes.muted;
    e.mute.textContent = muted ? 'Unmute' : 'Mute';
    e.mute.className = muted ? 'hot' : '';
    e.mute.setAttribute('aria-pressed', String(muted));
    e.mute.disabled = this.line === 'opening';
    if (this.mode === 'live') this.tabs(state, open && !muted);
    e.sound.textContent = sound.on ? 'Sound on' : 'Sound off';
    e.voice.textContent = `Voice: ${call && open ? call.voice : this.settings?.voice ?? '…'}`;
    const size = context(state);
    const used = state.usage && size ? state.usage.window / size : 0;
    e.memory.textContent = `Memory ${state.usage && size ? `${(used * 100).toFixed(used < 0.1 ? 1 : 0)}%` : '—'} · ${state.orders.size} orders · ${state.notes.size} notes`;
    this.limit(state, now);
    const realU = signal.real('user');
    const realV = signal.real('voice');
    e.signal.textContent = realU && realV ? 'the Keep moves to both voices’ real audio' : realV || realU ? `the Keep moves to ${realV ? 'the voice’s' : 'your'} real audio; the other side is drawn from its words` : 'no audio here: the Keep moves to the words as they arrive';
    this.timeline(state, now, player);
  }

  // The tab bar: one tab a lane (live dot on the focused unmuted one, waiting count, close), then `+`.
  // Drawn again only when the lanes change, and never under a name being edited.
  tabs(state, live) {
    const box = this.el.tabs;
    const key = JSON.stringify([state.lanes, live]);
    if (key === this.tabsKey || box.querySelector('input')) return;
    this.tabsKey = key;
    const { lanes, focused } = state.lanes;
    const tab = (lane, i) => {
      const on = lane.id === focused;
      const name = h('span', { class: 'name', ondblclick: (ev) => (ev.stopPropagation(), this.rename(name, lane)) }, lane.name);
      const pick = () => on || this.act.focus(lane.id);
      return h(
        'div',
        { class: on ? 'tab on' : 'tab', role: 'tab', 'aria-selected': String(on), tabindex: '0', title: i < 9 ? `${lane.name} · Alt+${i + 1} · double-click to rename` : lane.name, onclick: pick, onkeydown: (ev) => ev.key === 'Enter' && pick() },
        h('i', { class: on && live ? 'dot live' : 'dot' }),
        name,
        lane.waiting ? h('em', { title: `${lane.waiting} waiting for this tab` }, String(lane.waiting)) : null,
        lanes.length > 1 ? h('button', { class: 'x', title: `Close ${lane.name}`, 'aria-label': `Close ${lane.name}`, onclick: (ev) => (ev.stopPropagation(), this.act.close(lane.id)) }, '×') : null,
      );
    };
    fill(box, lanes.map(tab), h('button', { class: 'add', title: 'A new tab', 'aria-label': 'A new tab', onclick: () => this.act.add() }, '+'));
  }

  // A tab's name edited in place: Enter keeps it, Escape or leaving drops it.
  rename(el, lane) {
    const input = h('input', { value: lane.name, maxlength: '40', 'aria-label': 'Tab name' });
    let done = false;
    const finish = (keep) => {
      if (done) return;
      done = true;
      const name = input.value.trim();
      input.replaceWith(el);
      this.tabsKey = null;
      if (keep && name && name !== lane.name) this.act.rename(lane.id, name);
    };
    input.onkeydown = (ev) => {
      if (ev.key === 'Enter') finish(true);
      else if (ev.key === 'Escape') finish(false);
    };
    input.onblur = () => finish(false);
    input.onclick = (ev) => ev.stopPropagation();
    el.replaceWith(input);
    input.select();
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
    const kept = frontierOf(state, state.focused ?? 'main');
    return h('div', { class: 'frontier' }, SECTIONS.filter((s) => kept[s].size).map((s) => h('section', { class: s }, h('h4', {}, `${s[0].toUpperCase()}${s.slice(1)} (${kept[s].size})`), h('ul', {}, [...kept[s]].map(([n, item]) => h('li', { title: item.text }, h('i', {}, `[${n}]`), item.title))))), kept.next ? h('p', { class: 'note next' }, `Next: ${kept.next}`) : null, SECTIONS.every((s) => !kept[s].size) && !kept.next ? h('p', { class: 'note' }, 'The voice has kept nothing in this conversation yet.') : null);
  }

  limitPanel(box, state, now) {
    const q = state.quota;
    const sentence = (m) => {
      const clockAt = m.basis_t ? clock(m.basis_t) : '';
      const by = `${q.provider} publishes ${count(m.published)} ${m.label}.`;
      if (m.basis === 'passed') return `${by} At ${clockAt} it let ${count(m.line)} through, so Citadel measures against that until ${q.provider} refuses once.`;
      if (m.basis === 'refused') return `${by} At ${clockAt} it refused at ${count(m.line)}, so Citadel measures against that until it lets more through.`;
      return `${by} Citadel measures against that until ${q.provider} refuses or lets more through.`;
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
    const name = (chat) => h('b', { class: 'chat', onclick: () => (this.pop(null), this.act.pick(chat)) }, parts(chat)[1]);
    if (which === 'key') {
      fill(box, h('h3', {}, 'What the picture says'), h('ul', { class: 'key' }, KEY.map(([mark, text]) => h('li', {}, h('i', { class: mark }), text))), h('p', { class: 'note' }, 'Keys: / type to the voice · space play or pause a recording · M microphone · S sound · Esc let go of a chat · ? this panel'));
    } else if (which === 'memory') {
      const u = state.usage;
      fill(box, 
        h('h3', {}, 'What the voice remembers'),
        this.frontier(state),
        h('p', { class: 'note' }, u ? `Its window holds ${count(u.window)}${context(state) ? ` of ${count(context(state))}` : ''} tokens. Past about four fifths the oldest turns drop out; Citadel then gives it this memory again (${state.anchors} time${state.anchors === 1 ? '' : 's'} so far).` : 'No turn has been counted yet in this call.'),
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
      gist ? h('section', {}, h('h4', {}, `What the voice last said about it · ${clock(gist.t)}`), h('p', { class: 'words' }, gist.text)) : h('section', {}, h('h4', {}, 'The voice has not read this chat yet')),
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
