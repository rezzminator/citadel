// The talk beside the tower: it comes when there is talk or a problem, shows the running words, and withdraws.
// Opened by hand it holds the whole conversation, the other conversations (lanes), the typing field and the call's time.
//
// - wakes(ev, state), staysFor(ev): whether an event brings the words up, and for how many seconds they stay.
// - Talk: the lanes' names (focus, add, rename, close, start over) and the coming and going of the words.
// - press, armedFor: the start-over button, which acts on its second press.

import { h, fill } from './dom.js';
import { heeded } from './store.js';

export const ARM_MS = 3000; // a start-over button stays armed this long
const REST = 250; // ms after the last step before the engine hears of it: a focus moves the call, so none is asked for on the way
const HELD = 4000; // ms a focus asked for waits for the engine's word
const STAY = 14; // seconds the words stand once the talk is over
const STAY_PROBLEM = 40;
const TALK = new Set(['user.words', 'user.typed', 'voice.words', 'interrupt', 'deed.start', 'deed.end', 'chat.told']);

/** Whether an event is talk, or a problem beginning; one that ends is none. */
export function wakes(ev, state) {
  if (ev.kind === 'error') return !ev.over;
  if (ev.kind === 'fleet.fault') return ev.error !== null;
  if (ev.kind === 'chat.answered') return heeded(state, ev);
  return TALK.has(ev.kind);
}

export const staysFor = (ev) => (ev.kind === 'error' || ev.kind === 'fleet.fault' ? STAY_PROBLEM : STAY);

// A first press arms the button for ARM_MS; a second press on the same lane in that time sends.
export function press(armed, lane, now) {
  if (armedFor(armed, lane, now)) return { armed: null, send: true };
  return { armed: { lane, until: now + ARM_MS }, send: false };
}

export const armedFor = (armed, lane, now) => Boolean(armed && armed.lane === lane && now < armed.until);

export class Talk {
  // `live` false (a recording): no adding, renaming, closing or starting over.
  constructor(root, { live, onFocus, onAdd, onRename, onClose, onReset, onOpen = () => {} }) {
    Object.assign(this, { root, live, onFocus, onAdd, onRename, onClose, onReset, onOpen, open: false, until: 0, armed: null, drawn: null });
    this.said = new Map(); // lane -> {who, text}: the last line spoken there that this page saw
    this.head = root.querySelector('#lanes');
    this.list = root.querySelector('#lines');
  }

  /** Opened by his hand, or closed. */
  show(open = !this.open) {
    this.open = open;
    this.until = 0;
    this.root.classList.toggle('open', open);
    if (open) this.root.classList.remove('passing');
    this.onOpen(open);
  }

  /** An event as it happens: after the chronicle wrote it. */
  handle(ev, state) {
    if (!wakes(ev, state)) {
      if (!this.root.classList.contains('passing')) this.settle();
      return;
    }
    const now = performance.now() / 1000;
    if (/words|typed/.test(ev.kind)) this.list.querySelector('.now')?.classList.add('fresh'); // a line begun before the words were called up
    if (ev.kind === 'error' || ev.kind === 'fleet.fault') {
      const again = state.lines.findLast((l) => l.kind === 'error' && l.last === ev.t);
      if (again) this.list.querySelector(`[data-line="${again.id}"]`)?.classList.add('fresh');
    }
    this.until = Math.max(this.until, now + staysFor(ev));
    if (!this.open) this.root.classList.add('passing');
  }

  // What was said stays in the history: only newer words show the next time they pass.
  settle() {
    for (const el of this.list.querySelectorAll('.fresh')) el.classList.remove('fresh');
  }

  /** Four times a second: withdraws once nobody speaks, nothing runs and nobody reads. */
  tick(state) {
    const now = performance.now() / 1000;
    const busy = state.speaking.user || state.speaking.voice || state.running.size > 0 || this.root.matches(':hover');
    if (busy && this.root.classList.contains('passing')) this.until = Math.max(this.until, now + 4);
    if (this.root.classList.contains('passing') && now > this.until) {
      this.root.classList.remove('passing');
      setTimeout(() => this.root.classList.contains('passing') || this.settle(), 1300); // once they have faded
    }
  }

  /** The conversations by name; only when something of them changed. */
  render(state) {
    const { lanes, focused } = state.lanes;
    if (this.head.querySelector('input')) return; // never under a name being edited
    const now = Date.now();
    if (this.asked && (this.asked.id === focused || now > this.asked.until)) this.asked = null;
    const drawn = JSON.stringify([lanes, focused, this.armed && armedFor(this.armed, this.armed.lane, now) ? this.armed.lane : null]);
    const said = (l) => {
      const last = this.said.get(l.id);
      return `${l.waiting ? `${l.waiting} waiting for this conversation` : `${l.memory ?? 0} kept in memory`}${last ? ` · ${last.who === 'user' ? 'You' : 'Citadel'} said: ${last.text}` : ''}`;
    };
    const titles = lanes.map((l, i) => `${said(l)}${i < 9 ? ` · Alt+${i + 1}` : ''}${this.live ? ' · double-click to rename' : ''}`);
    if (drawn === this.drawn) {
      // words only change what a name says on hover: the button itself stays under his hand
      this.head.querySelectorAll('.lane').forEach((el, i) => el.title !== titles[i] && (el.title = titles[i]));
      return;
    }
    this.drawn = drawn;
    this.focused = focused;
    this.ids = lanes.map((l) => l.id);
    fill(this.head,
      lanes.map((l, i) => {
        const on = l.id === focused;
        const name = h('button', { class: on ? 'lane on' : 'lane', 'aria-pressed': String(on), title: titles[i], onclick: () => on || this.onFocus(l.id), ondblclick: () => this.live && this.rename(name, l) }, l.name, l.waiting ? h('sup', {}, String(l.waiting)) : null);
        return name;
      }),
      this.live ? h('button', { class: 'act', title: 'A new conversation, with a memory of its own', 'aria-label': 'A new conversation', onclick: () => this.onAdd() }, '+') : null,
      this.live ? this.acts(lanes.find((l) => l.id === focused), lanes.length, now) : null,
      h('button', { class: 'act close', title: 'Let the words go (T or Esc)', 'aria-label': 'Close the talk', onclick: () => this.show(false) }, '×'));
  }

  acts(lane, count, now) {
    if (!lane) return null;
    const armed = armedFor(this.armed, lane.id, now);
    return [
      h('button', { class: 'act', title: `Rename ${lane.name}`, 'aria-label': `Rename ${lane.name}`, onclick: () => this.rename(this.head.querySelector('.lane.on'), lane) }, 'rename'),
      h('button', { class: armed ? 'act armed' : 'act', title: 'Start this conversation over: its memory and waiting news go', onclick: () => this.reset(lane.id) }, armed ? 'press again to start over' : 'start over'),
      count > 1 ? h('button', { class: 'act', title: `Close ${lane.name}: its calls stay under Past calls`, onclick: () => this.onClose(lane.id) }, 'close it') : null,
    ];
  }

  reset(lane) {
    const got = press(this.armed, lane, Date.now());
    this.armed = got.armed;
    this.drawn = null;
    if (got.send) this.onReset(lane);
  }

  // The conversation before or after the focused one, or the one just asked for; whether there is one.
  step(d) {
    return this.go((this.ids ?? []).indexOf(this.asked?.id ?? this.focused) + d);
  }

  go(i) {
    const id = this.ids?.[i];
    if (!this.live || !id || id === (this.asked?.id ?? this.focused)) return false;
    this.asked = { id, until: Date.now() + HELD };
    clearTimeout(this.resting);
    this.resting = setTimeout(async () => {
      if (id !== this.focused && (await this.onFocus(id)) === false) this.asked = null;
    }, REST);
    return true;
  }

  // The name edited in place: Enter keeps it, Escape or leaving drops it.
  rename(el, lane) {
    if (!el) return;
    const input = h('input', { value: lane.name, maxlength: '40', 'aria-label': 'Conversation name' });
    let done = false;
    const finish = (keep) => {
      if (done) return;
      done = true;
      const name = input.value.trim();
      input.replaceWith(el);
      this.drawn = null;
      if (keep && name && name !== lane.name) this.onRename(lane.id, name);
    };
    input.onkeydown = (ev) => {
      ev.stopPropagation();
      if (ev.key === 'Enter') finish(true);
      else if (ev.key === 'Escape') finish(false);
    };
    input.onblur = () => finish(false);
    el.replaceWith(input);
    input.select();
  }
}
