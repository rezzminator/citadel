// lanes.js: the conversations by name at the top edge, and what can be done with the open one at the head of its panel.
//
// - press, armedFor: the start-over button, which acts on its second press.
// - Lanes: focus, step (arrows), add, rename in place, start over, close.

import { h, fill } from './dom.js';

const ARM_MS = 3000; // a start-over button stays armed this long
const REST = 250; // ms after the last step before the engine hears of it: a focus moves the call, so none is asked for on the way
const HELD = 4000; // ms a focus asked for waits for the engine's word

// A first press arms the button for ARM_MS; a second press on the same lane in that time sends.
export function press(armed, lane, now) {
  if (armedFor(armed, lane, now)) return { armed: null, send: true };
  return { armed: { lane, until: now + ARM_MS }, send: false };
}

export const armedFor = (armed, lane, now) => Boolean(armed && armed.lane === lane && now < armed.until);

export class Lanes {
  // `live` false (a recording): no adding, renaming, closing or starting over. `onEdit(lane)`: a double-click asks to rename that one.
  constructor(tabs, acts, { live, onFocus, onAdd, onEdit, onRename, onClose, onReset, onHide }) {
    Object.assign(this, { tabs, acts, live, onFocus, onAdd, onEdit, onRename, onClose, onReset, onHide });
    this.armed = null;
    this.asked = null; // {id, until}: the lane stepped to, until the engine moves there
    this.said = new Map(); // lane -> {who, text}: the last line spoken there that this page saw
  }

  /** Only when something of them changed, and never under a name being edited. */
  render({ lanes, focused }) {
    if (this.acts.querySelector('input')) return;
    const now = Date.now();
    if (this.asked && (this.asked.id === focused || now > this.asked.until)) this.asked = null;
    const armed = armedFor(this.armed, focused, now);
    const drawn = JSON.stringify([lanes, focused, armed]);
    const title = (l, i) => {
      const last = this.said.get(l.id);
      return `${l.waiting ? `${l.waiting} waiting for this conversation` : `${l.memory ?? 0} kept in memory`}${last ? ` · ${last.who === 'user' ? 'You' : 'Citadel'} said: ${last.text}` : ''}${i < 9 ? ` · Alt+${i + 1}` : ''}`;
    };
    if (drawn === this.drawn) {
      // words only change what a name says on hover: the button itself stays under his hand
      for (const [i, l] of lanes.entries()) if (this.tabs.children[i].title !== title(l, i)) this.tabs.children[i].title = title(l, i);
      return;
    }
    this.drawn = drawn;
    this.focused = focused;
    this.ids = lanes.map((l) => l.id);
    fill(this.tabs,
      lanes.map((l, i) => h('button', { class: l.id === focused ? 'on' : '', 'aria-pressed': String(l.id === focused), title: title(l, i), onclick: () => this.live && l.id !== focused && this.onFocus(l.id), ondblclick: () => this.live && this.onEdit(l) }, l.name, l.waiting ? h('sup', {}, String(l.waiting)) : null)),
      this.live ? h('button', { title: 'A new conversation, with a memory of its own', 'aria-label': 'A new conversation', onclick: () => this.onAdd() }, '+') : null);
    const lane = lanes.find((l) => l.id === focused);
    const act = (text, title, onclick, more = '') => h('button', { class: `act ${more}`, title, onclick }, text);
    fill(this.acts,
      h('h2', {}, lane?.name ?? 'The conversation'),
      this.live && lane ? [
        act('Rename', `Rename ${lane.name}`, () => this.rename()),
        act(armed ? 'Press again to start over' : 'Start over', 'Its memory and waiting news go; its calls stay under Past calls', () => this.reset(lane.id), armed ? 'armed' : ''),
        lanes.length > 1 ? act('Close it', `Close ${lane.name}: its calls stay under Past calls`, () => this.onClose(lane.id)) : null,
      ] : null,
      act('Hide', 'Hide the words (T or Esc)', () => this.onHide(), 'close'));
    this.lane = lane;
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
  rename(lane = this.lane) {
    const at = this.acts.querySelector('h2');
    if (!at || !lane || at.querySelector('input')) return;
    const input = h('input', { value: lane.name, maxlength: '40', 'aria-label': 'Conversation name' });
    let done = false;
    const finish = (keep) => {
      if (done) return;
      done = true;
      const name = input.value.trim();
      at.textContent = this.lane?.name ?? '';
      this.drawn = null;
      if (keep && name && name !== lane.name) this.onRename(lane.id, name);
    };
    input.onkeydown = (ev) => {
      ev.stopPropagation();
      if (ev.key === 'Enter') finish(true);
      else if (ev.key === 'Escape') finish(false);
    };
    input.onblur = () => finish(false);
    fill(at, input);
    input.select();
  }
}
