// sheet.js: the one panel that stands in the light: a chat, past calls, the memory, the voices, the limits, and
// how to read the page. It opens on the side away from what was clicked and holds one thing at a time.

import { h, fill, clock, day, span, count, called } from './dom.js';
import { byLane, context, frontierOf, gone, meter, SECTIONS } from './store.js';
import { memoriesPanel, memoriesOf } from './memories.js';
import { along, REACH } from './history.js';
import { ago, lostOf, read } from './fleet.js';
import { asks } from './high.js';

const MARKS = [[0, 'now'], [600, '10 min'], [3600, '1 h'], [6 * 3600, '6 h'], [86400, '1 day'], [REACH, '2 weeks']];
const PICK_MS = 600; // a pick of a voice waits this long for the next click: each one sent reconnects an open call
const SAID = { goals: 'Goals', decisions: 'Decisions', findings: 'Findings', done: 'Done', waiting: 'Waiting' };

/** The first words of an answer as a sentence: without its markup, and with an ellipsis where it was cut. */
export const opening = (head) => {
  const text = head.replace(/\*\*|__|`|^#+ /g, '').replace(/\s+/g, ' ').trim();
  return /[.!?…:)”"]$/.test(text) ? text : `${text}…`;
};

/** The signs of the page: [the look whose colour it has, whether it is a standing lamp, what it is, what it means]. */
const SIGNS = [
  ['working', false, 'A pale strip under a name', 'The chat works. The strip grows as long as this turn lasts.'],
  ['long', false, 'An amber strip', 'It works longer than nine in ten turns of its kind do.'],
  ['waiting', true, 'A red lamp', 'It waits for you.'],
  ['failed', true, 'A broken crimson lamp', 'It failed, or went quiet in the middle of its work.'],
  ['done', true, 'A green lamp', 'It finished and you have not looked at it.'],
];

export class Sheet {
  // `door`: {store, api, live, history, act, links(), now(), past(), sound}; past(): whether he looks back
  constructor(root, door) {
    this.root = root;
    this.door = door;
    this.name = null;
  }

  /** Opens `name` (more, chat, calls, memory, voice, limits, key); `what` is a chat's id. */
  open(name, what = null) {
    if (!this.root.contains(document.activeElement)) this.back = document.activeElement; // from panel to panel the first opener stays
    this.name = name;
    this.what = what;
    this.live = this.was = {}; // what the open panel asked the engine for, and what stands until it answers again
    this.unheard = null; // why the last sample did not play
    this.root.hidden = false;
    this.draw();
    this.root.querySelector('.body').scrollTop = 0;
    this.root.focus({ preventScroll: true });
  }

  close() {
    this.name = this.what = null;
    this.quiet();
    this.root.hidden = true;
    if (this.back?.isConnected) this.back.focus({ preventScroll: true });
  }

  draw() {
    if (!this.name) return;
    const [title, under, body] = this[this.name]();
    const top = this.root.querySelector('.body')?.scrollTop ?? 0;
    const controls = () => [...this.root.querySelectorAll('button, a')], at = controls().indexOf(document.activeElement);
    this.root.setAttribute('aria-label', title);
    fill(this.root,
      h('div', { class: 'head' }, h('div', {}, h('h2', {}, title), under ? h('p', { class: 'dim' }, under) : null),
        h('div', {}, this.name !== 'more' && this.name !== 'chat' ? h('button', { onclick: () => this.open('more') }, 'Back') : null, h('button', { title: 'Close (Esc)', onclick: () => this.door.act.shut() }, 'Close'))),
      h('div', { class: 'body' }, body));
    this.root.querySelector('.body').scrollTop = top;
    if (at >= 0) (controls()[at] ?? this.root).focus({ preventScroll: true });
  }

  /** Asks the engine afresh; what it said before stands until it answers. */
  refresh() {
    if (!this.name) return;
    this.was = this.live;
    this.live = {};
    this.draw();
  }

  /** Four times a second: the limits move with the clock. */
  tick() {
    if (this.name !== 'limits') return;
    const fresh = h('div', {}, this.limits()[2]), body = this.root.querySelector('.body');
    if (body.innerHTML !== fresh.innerHTML) body.replaceChildren(...fresh.childNodes);
  }

  // Asks the engine once for what the panel needs, and draws it again when the answer is there.
  ask(key, path) {
    if (key in this.live) return this.live[key];
    const { api, live } = this.door, asked = this.live;
    asked[key] = this.was[key] ?? null;
    if (!live && !api.key) return null;
    const put = (got) => {
      asked[key] = got;
      if (this.live === asked) this.draw();
    };
    api.get(path).then(put, (err) => put({ failed: err.message }));
    return asked[key];
  }

  rows(items) {
    return h('ul', { class: 'rows' }, items.map((one) => h('li', {}, one)));
  }

  more() {
    const { act, sound, live } = this.door;
    const go = (name, title, says) => h('button', { onclick: () => this.open(name) }, h('span', {}, title), h('small', {}, says));
    return ['More', null, this.rows([
      go('calls', 'Past calls', 'what was said, played back'),
      go('memory', 'Memory', 'orders, goals, what it remembers'),
      live ? go('voice', 'Voice', 'who speaks, and on what') : null,
      go('limits', 'Limits', 'what is used, when it comes back'),
      h('button', { 'aria-pressed': String(sound.on), onclick: () => { act.sound(); this.draw(); } }, h('span', {}, 'Sound'), h('small', {}, sound.on ? 'on (S)' : 'off (S)')),
      go('key', 'How to read this page', 'every light and what it means (?)'),
    ].filter(Boolean))];
  }

  chat() {
    const { store, history, act, links } = this.door, id = this.what, { state } = store, now = this.door.now(), past = this.door.past(), live = this.door.live && !past;
    const row = (past ? null : state.rows.get(id)) ?? history.at(now).find((one) => one.id === id);
    if (!row) return [called(id), past ? 'It was not open then.' : 'It is not open any more.', this.before(id)];
    const c = read(row, now, history, !past && state.rows.has(id) ? lostOf(state) : null), got = live ? this.ask('chat', `/api/chat?id=${encodeURIComponent(id)}`) : null;
    const says = { working: c.long ? `It ${asks(c)}.` : c.time === null ? 'It works.' : `It has worked for ${ago(c.time)}.`, idle: c.time === null ? 'It rests.' : `It has rested for ${ago(c.time)}.`, ended: 'It ended.', lost: 'Its machine does not answer.' }[c.look] ?? `It ${asks(c)}.`;
    const chance = c.look === 'working' && !c.long && c.time !== null ? history.chance(id, c.time) : null;
    const pre = (title, text) => (text ? [h('h3', {}, title), h('pre', {}, text)] : null);
    const wrote = links().filter((l) => (l.from === id || l.to === id) && l.from !== 'citadel' && l.to !== 'citadel');
    const kept = memoriesOf(state, id), sent = (state.sent.get(id) ?? []).filter((s) => s.t <= now), gist = state.gists.get(id);
    return [c.name, [c.project, c.machine, row.model].filter(Boolean).join(' · '), [
      h('p', {}, says, chance !== null && chance < 0.95 ? ` ${Math.round(chance * 100)} in 100 of its turns last longer.` : null),
      this.strip(id, now),
      live && !gone(row.state) ? h('button', { class: 'push', 'aria-pressed': String(state.watches.has(id)), title: 'Citadel says its next answer aloud', onclick: async () => { await act.watch(id, !store.state.watches.has(id)); this.draw(); } }, state.watches.has(id) ? 'It will be told aloud' : 'Tell me when it answers') : null,
      live ? h('button', { class: 'push', title: 'Citadel knows which chat you mean by “this chat”', onclick: () => act.talk(true) }, 'Talk about it') : null,
      got?.failed ? h('p', { class: 'bad' }, `Its last answer could not be read: ${got.failed}`) : null,
      past ? null : pre('Its last answer', got && !got.failed ? got.last || 'It has not finished an answer yet.' : live && !got ? 'Reading it…' : state.answers.has(id) ? opening(state.answers.get(id).head) : null),
      pre('What it was asked last', row.last_prompt),
      past ? null : pre('What Citadel keeps of it', gist?.text),
      kept.length ? [h('h3', {}, 'Memories about it'), h('ul', {}, kept.map((one) => h('li', {}, h('p', {}, one.line))))] : null,
      sent.length ? [h('h3', {}, 'What Citadel sent it'), h('ul', { class: 'rows' }, sent.toReversed().slice(0, 8).map((s) => h('li', {}, h('p', {}, s.text, ' ', h('time', {}, day(s.t))))))] : null,
      wrote.length && !past ? [h('h3', {}, 'Chats it wrote with, this last day'), h('ul', { class: 'rows' }, wrote.map((l) => h('li', {}, h('p', {}, h('b', {}, l.from === id ? `to ${called(l.to)}` : `from ${called(l.from)}`), ` ${l.kind === 'spawn' ? 'started it' : `${count(l.count)} ${l.count === 1 ? 'message' : 'messages'}`}. `, l.text ?? '', ' ', h('time', {}, l.last ? clock(l.last).slice(0, 5) : '')))))] : null,
      this.before(id),
    ]];
  }

  // its strip again, large and with its scale named
  strip(id, now) {
    const pieces = this.door.history.pieces(id, now, 1000);
    return h('div', { class: 'strip', role: 'img', 'aria-label': 'When it worked, now at the left, two weeks ago at the right' },
      pieces.map((p) => h('i', { style: `left:${p.x / 10}%;width:${p.w / 10}%;--look:var(--${p.look});opacity:${p.x < 0.6 ? 1 : 0.55}` })),
      MARKS.map(([age, says]) => h('span', { style: `left:${along(age) * 100}%` }, says)));
  }

  before(id) {
    const told = this.door.history.answers.filter((a) => a[1] === id && a[0] <= this.door.now()).slice(-12).toReversed();
    return told.length ? [h('h3', {}, 'What it answered before'), h('ul', { class: 'rows' }, told.map(([t, , head]) => h('li', {}, h('p', {}, opening(head), ' ', h('time', {}, day(t))))))] : null;
  }

  calls() {
    const { state } = this.door.store, got = this.ask('calls', '/api/calls');
    const body = !got ? h('p', { class: 'dim' }, this.door.live ? 'Reading them…' : 'Past calls need the engine.') : got.failed ? h('p', { class: 'bad' }, got.failed) : byLane(got, state.lanes.lanes).map((group) => [
      h('h3', {}, group.name),
      this.rows(group.calls.map((c) => h('a', { href: `?replay=${encodeURIComponent(c.call)}`, target: '_blank', rel: 'noopener' }, h('span', {}, day(c.start)), h('small', {}, `${c.end ? span(c.end - c.start) : 'open'} · ${count(c.turns)} said · ${count(c.deeds)} done`)))),
    ]);
    return ['Past calls', 'A click plays one back in a window of its own: its words and deeds, no sound.', body?.length === 0 ? h('p', {}, 'No call was made yet.') : body];
  }

  memory() {
    const { store, api, act, live } = this.door, { state } = store, lane = state.lanes.focused, own = frontierOf(state, lane), whole = context(state);
    const list = (items) => h('ul', { class: 'rows' }, items.map((text) => h('li', {}, h('p', {}, text))));
    const sections = SECTIONS.filter((s) => own[s].size), who = (id) => h('button', { class: 'who', onclick: () => act.pick(id) }, called(id));
    return ['Memory', 'What it carries from one call to the next.', [
      state.usage && whole ? [h('h3', {}, 'This call'), h('div', { class: 'gauge' }, h('i', { style: `width:${Math.min(100, (state.usage.window / whole) * 100)}%` })), h('p', { class: 'dim' }, `${count(state.usage.window)} of ${count(whole)} tokens in mind.`)] : null,
      live && state.call?.end === null ? h('button', { class: 'push', onclick: () => act.anchor() }, 'Give it its memory again') : null,
      h('h3', {}, 'Standing orders'),
      state.orders.size ? list([...state.orders.values()]) : h('p', { class: 'dim' }, 'None. Tell it what always holds.'),
      own.next ? [h('h3', {}, 'What comes next here'), h('p', {}, own.next)] : null,
      sections.map((s) => [h('h3', {}, `${SAID[s]} of this conversation`), list([...own[s].values()].map((i) => (i.title ? `${i.title}: ${i.text}` : i.text)))]),
      state.watches.size ? [h('h3', {}, 'Waiting to tell you'), h('ul', { class: 'rows' }, [...state.watches].map((id) => h('li', {}, h('p', {}, who(id)))))] : null,
      state.gists.size ? [h('h3', {}, 'What it last said about each chat it read'), h('ul', { class: 'rows' }, [...state.gists].map(([id, gist]) => h('li', {}, h('p', {}, who(id), `: ${gist.text}`))))] : null,
      h('h3', {}, 'Memories'),
      (this.live.kept ??= memoriesPanel(state, live ? api : null)), // the same one while the rest is drawn again: an opened memory stays open
    ]];
  }

  voice() {
    const { store, act, api } = this.door, s = store.state.settings;
    if (!s) return ['Voice', null, h('p', { class: 'dim' }, 'The engine has not named its voices.')];
    const { call } = store.state;
    const change = async (what) => {
      const later = await act.settings(what);
      // a voice alone changes now: it keeps the note of a model still pending; the note holds for the call it was said on
      if (later || !what.voice) this.later = later && { text: later, call: store.state.call?.id };
      this.draw();
    };
    // a voice is sent once he stops clicking
    const take = (id) => {
      this.picked = id;
      clearTimeout(this.picking);
      this.picking = setTimeout(async () => {
        await change({ voice: id });
        if (this.picked === id) this.picked = null;
        this.draw();
      }, PICK_MS);
      this.draw();
    };
    const hear = async (id) => {
      const stop = this.hearing === id;
      this.quiet();
      this.unheard = null;
      if (!stop) {
        const player = (this.player = new Audio());
        this.hearing = id;
        this.draw();
        try {
          const blob = await (await api.request('GET', `/api/voice?voice=${encodeURIComponent(id)}`)).blob();
          if (this.player !== player) return; // another was asked for, or the panel closed
          player.src = URL.createObjectURL(blob);
          player.onended = () => {
            this.quiet();
            this.draw();
          };
          await player.play();
        } catch (err) {
          if (this.player !== player) return;
          this.quiet();
          this.unheard = `${id} could not be heard: ${err.message}`;
        }
      }
      this.draw();
    };
    const voice = this.picked ?? s.voice;
    const pick = (now, id, title, says, onclick) => h('button', { class: now === id ? 'on' : '', 'aria-pressed': String(now === id), onclick }, h('span', {}, title), h('small', {}, now === id ? 'speaks now' : says ?? ''));
    return ['Voice', s.label ?? s.adapter, [
      this.later && call?.end === null && call.id === this.later.call ? h('p', { class: 'note', role: 'status' }, this.later.text) : null,
      this.unheard ? h('p', { class: 'bad', role: 'status' }, this.unheard) : null,
      h('h3', {}, 'A click takes the voice, Hear plays a sample'),
      h('ul', { class: 'rows voices' }, (s.voices ?? []).map((v) => h('li', {}, pick(voice, v.id, v.id, v.word, () => take(v.id)), h('button', { 'aria-label': `${this.hearing === v.id ? 'Stop' : 'Hear'} ${v.id}`, onclick: () => hear(v.id) }, this.hearing === v.id ? 'Stop' : 'Hear')))),
      (s.models ?? []).length > 1 ? [h('h3', {}, 'Model'), this.rows(s.models.map((m) => pick(s.model, m.id, m.label, `${count(m.context)} tokens`, () => change({ model: m.id }))))] : null,
      (s.adapters ?? []).length > 1 ? [h('h3', {}, 'Provider'), this.rows(s.adapters.map((a) => pick(s.adapter, a, a, '', () => change({ adapter: a }))))] : null,
    ]];
  }

  // the sample that plays, stopped and let go
  quiet() {
    this.player?.pause();
    if (this.player?.src) URL.revokeObjectURL(this.player.src);
    this.player = this.hearing = null;
  }

  limits() {
    const { state } = this.door.store, now = this.door.live ? Date.now() / 1000 : this.door.now(), meters = state.quota?.meters ?? [];
    return ['Limits', state.quota ? `${state.quota.provider}, ${String(state.quota.model).replace('models/', '')}` : null, meters.length ? meters.map((m) => {
      const v = meter(m, now), what = m.counts ?? 'units';
      return [
        h('h3', {}, m.label),
        h('div', { class: 'gauge' }, h('i', { style: `width:${Math.min(100, m.line ? (v.used / m.line) * 100 : 0)}%` })),
        h('p', {}, v.used > m.line ? `${count(v.used)} ${what} used, above the ${m.basis === 'refused' ? 'line of' : 'published'} ${count(m.line)}.` : `${count(v.left)} ${what} left of ${count(m.line)}.`),
        v.held ? h('p', { class: 'bad' }, `The provider said to wait ${ago(v.held)}.`) : v.back ? h('p', { class: 'dim' }, `${count(v.back)} come back in ${ago(v.next)}, all of it in ${ago(v.clear)}.`) : null,
        m.basis === 'refused' ? h('p', { class: 'dim' }, `The provider publishes ${count(m.published)}; at ${clock(m.basis_t).slice(0, 5)} it refused at ${count(m.line)}, so that counts.`) : null,
      ];
    }) : h('p', { class: 'dim' }, 'The engine names no limit for this model.')];
  }

  key() {
    const keys = [['T', 'the conversation'], ['/', 'type to Citadel'], ['M', 'mute, or wake it'], ['S', 'sound'], ['← →', 'the conversation before or after'], ['Alt 1…9', 'a conversation by its place'], ['Space', 'play the days on record, or stop'], ['Esc', 'let go, step back']];
    return ['How to read this page', 'The land is one cut through the ground. Every glow is a light that stands for something.', [
      h('dl', { class: 'signs' }, SIGNS.map(([look, lamp, sign, says]) => [h('dt', {}, h('i', { class: lamp ? `lamp ${look}` : '', style: `--look:var(--${look})` }), sign), h('dd', {}, says)])),
      h('h3', {}, 'The strip under every name'),
      h('p', {}, 'When the chat worked. Now is at the left, two weeks ago at the right; the first hours take the most room, because most happens there.'),
      this.strip(this.door.history.fullest(), this.door.now()),
      h('h3', {}, 'The tower'),
      h('p', {}, 'Citadel’s voice. While it speaks its stones part and the light in it is the sound itself. A thin line means it listens to you. While it is muted the stones stand closed on an ember, and it hears only its name. A click mutes or wakes it.'),
      h('p', {}, 'The light above it is you, as loud as you are heard.'),
      h('h3', {}, 'Lights that travel'),
      h('p', {}, 'Down from the tower: an order or a question to that chat. Up to the tower: that chat finished, waits, failed or ended, and its way stays lit for a while. From name to name: one chat wrote to another. A line sinking through every hall: Citadel looks over all of them.'),
      h('h3', {}, 'The bars at the foot'),
      h('p', {}, 'How many chats worked, through all the days on record. Drag along them and the whole land shows that moment, its sky too.'),
      h('h3', {}, 'Keys'),
      h('ul', { class: 'rows' }, keys.map(([k, what]) => h('li', {}, h('p', {}, h('b', {}, k), ` ${what}`)))),
    ]];
  }
}
