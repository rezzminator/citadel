// The deck: one card a conversation (lane), standing on a ring around a centre and seen from the front.
// The centred card is the focused lane: it holds the chronicle and the typing field (#convo); the others
// stand dimmed at the sides with their name, the news waiting and the last line spoken there. Grab and drag
// it (mouse or finger, with inertia), wheel it sideways, press ←/→ or Alt+1…9, or use the arrows and dots:
// everything eases on one spring and snaps to the nearest card. The engine hears of a new focus once, when
// the ring has come to rest: never while it is held, never for a card it passes on the way.
//
// - land, wheeled, press, armedFor, mutedWords, spring, geometry, place: the pure parts, tested in deck.test.js.

import { h, fill } from './dom.js';

export const ARM_MS = 3000; // a reset button stays armed this long
const K = 150; // the spring's stiffness, 1/s²
const DAMP = 2 * Math.sqrt(K) * 0.8; // a little under critical: one soft overshoot, then rest
const THROW = 0.22; // a release looks this many seconds of its speed ahead
const INTENT = 6; // px a pointer travels before a press is a drag
const NOTCH = 50; // px of sideways wheel that asks for the next card
const HELD_MS = 4000; // a focus sent waits this long for the engine's word before the deck follows others again
const ADD = '+';
const CARD_MAX = 780; // px: a line of conversation longer than this is tiring to read
const READABLE = 240; // px of a side card it takes to read it across

// Where a wheel gesture that left card `from` rests, the ring now at `target`, cards `step` px apart out of `n`:
// where it got to, and at least the next card, since one notch of a mouse wheel is far short of half a card.
export function wheeled(from, target, step, n) {
  const to = Math.round(target);
  const notched = to === from && Math.abs(target - from) * step >= NOTCH ? from + Math.sign(target - from) : to;
  return land(notched, 0, n);
}

// Where a release at `x` (in cards) moving at `v` (cards a second) comes to rest, out of `n` cards.
export function land(x, v, n) {
  if (n <= 0) return 0;
  return Math.max(0, Math.min(n - 1, Math.round(x + v * THROW)));
}

// The reset button: a first press arms it for ARM_MS; a second press on the same lane in that time sends.
export function press(armed, lane, now) {
  if (armedFor(armed, lane, now)) return { armed: null, send: true };
  return { armed: { lane, until: now + ARM_MS }, send: false };
}

export const armedFor = (armed, lane, now) => Boolean(armed && armed.lane === lane && now < armed.until);

// What the page says while muted, from GET /api/state's `wake` ({word, fault}; absent = no word).
export function mutedWords(wake) {
  const word = wake?.word ?? '';
  if (wake?.fault) return { text: 'muted · press Unmute', title: `The wake word cannot be heard: ${wake.fault}` };
  if (!word) return { text: 'muted · press Unmute', title: 'The wake word is off: only Unmute (or M) wakes the call.' };
  return { text: `muted · say “${word}” to wake it`, title: `Nothing goes to Google while muted: this Mac listens for “${word}” alone. Unmute (or M) wakes it too.` };
}

// One step of the spring that carries the ring: [x, v] after `dt` seconds pulled toward `target`.
export function spring(x, v, target, dt) {
  const n = Math.max(1, Math.ceil(dt / (1 / 240)));
  const h = dt / n;
  for (let i = 0; i < n; i += 1) {
    v += (K * (target - x) - DAMP * v) * h;
    x += v * h;
  }
  return [x, v];
}

// The ring for a deck `width` px wide: card width W, ring radius R, the angle between two cards, and
// `step`, the px a card's centre moves sideways from the middle to the next place. A neighbour's near
// edge stands `gap` from the centred card's, so `peek` or more of it shows at each side. `spine`: so
// little of it shows that a side card is read down its spine (its name and news) instead of across.
export function geometry(width) {
  const peek = Math.max(36, Math.min(220, width * 0.075));
  const gap = Math.max(14, Math.min(40, width * 0.02));
  const W = Math.max(200, Math.min(width - 2 * (peek + gap), CARD_MAX));
  const theta = 0.42;
  const R = ((W / 2) * (1 + Math.cos(theta)) + gap) / Math.sin(theta);
  const left = (width - W) / 2;
  return { W, R, theta, step: R * Math.sin(theta), left, spine: left - gap < READABLE };
}

// Where a card `d` places from the centre stands: sideways x, depth z (negative = away), its turn a, its opacity.
export function place(d, g) {
  const a = d * g.theta;
  return { x: g.R * Math.sin(a), z: -g.R * (1 - Math.cos(a)), a, fade: Math.max(0, 1 - Math.abs(d) * 0.38) };
}

export class Deck {
  // `live` false (a recording): one card a lane, no adding, renaming, closing or reset.
  constructor(root, { live, calm, onSettle, onAdd, onRename, onClose, onReset, onHosted }) {
    Object.assign(this, { root, live, calm, onSettle, onAdd, onRename, onClose, onReset, onHosted });
    this.ring = root.querySelector('.ring');
    this.dotsEl = root.querySelector('.dots');
    this.convo = document.getElementById('convo');
    this.slots = new Map(); // card key (lane id, or ADD) -> {el, title, head, body, drawn}
    this.order = [];
    this.x = 0; // where the ring stands, in cards: 2.5 = halfway between the third and the fourth
    this.v = 0;
    this.target = 0;
    this.rested = null; // the card the ring last came to rest on
    this.press = null; // a pointer down on the deck, not yet a drag
    this.drag = null;
    this.dragEnd = 0;
    this.wheelTimer = null;
    this.armed = null;
    this.armTimer = null;
    this.pending = null; // {lane, until}: a focus sent and not yet heard back
    this.seen = null; // the focused lane as last read from the state
    this.hosted = null;
    this.said = new Map(); // lane -> {who, text}: the last line spoken there that this page saw
    this.state = null;
    this.extra = {};
    this.running = false;
    this.last = 0;
    this.geo = geometry(this.ring.clientWidth || 600);
    this.dotOn = -1;

    root.querySelector('.prev').onclick = () => this.step(-1);
    root.querySelector('.next').onclick = () => this.step(1);
    this.ring.addEventListener('pointerdown', (ev) => this.down(ev));
    this.ring.addEventListener('pointermove', (ev) => this.move(ev));
    this.ring.addEventListener('pointerup', (ev) => this.up(ev));
    this.ring.addEventListener('pointercancel', (ev) => this.up(ev));
    this.ring.addEventListener('wheel', (ev) => this.wheel(ev), { passive: false });
    // the click that ends a drag is not a click
    this.ring.addEventListener('click', (ev) => {
      if (performance.now() - this.dragEnd < 80) {
        ev.stopPropagation();
        ev.preventDefault();
      }
    }, true);
    new ResizeObserver(() => this.measure()).observe(this.ring);
  }

  get n() {
    return this.order.length;
  }

  measure() {
    this.geo = geometry(this.ring.clientWidth);
    this.ring.style.perspective = `${Math.round(this.ring.clientWidth * 2.4)}px`;
    for (const s of this.slots.values()) {
      s.el.style.width = `${this.geo.W}px`;
      s.el.style.left = `${this.geo.left}px`;
    }
    this.root.classList.toggle('spined', this.geo.spine);
    // how much of a neighbour shows: its spine takes that width
    this.ring.style.setProperty('--peek', `${Math.round(this.geo.left - 14)}px`);
    this.layout();
  }

  // The cards from the state: one a lane, then the card that adds one. Only what changed is drawn again.
  // `extra`: {callLane, wake, away: the engine does not answer}.
  render(state, extra) {
    this.state = state;
    this.extra = extra;
    const { lanes, focused } = state.lanes;
    const keys = [...lanes.map((l) => l.id), ...(this.live ? [ADD] : [])];
    if (keys.join('\n') !== this.order.join('\n')) this.reorder(keys);
    if (this.pending && (focused === this.pending.lane || Date.now() > this.pending.until)) this.pending = null;
    if (focused !== this.seen) {
      const first = this.seen === null;
      this.seen = focused;
      const at = keys.indexOf(focused);
      if (at >= 0 && first) this.jump(at);
      else if (at >= 0 && !this.pending && !this.drag) this.go(at);
    }
    for (const key of keys) this.draw(key);
    this.dots();
  }

  // The lanes changed: cards come and go, and the one at the centre stays there.
  reorder(keys) {
    const was = this.order;
    const centred = was[Math.round(this.target)];
    for (const [key, s] of this.slots) {
      if (keys.includes(key)) continue;
      if (s.body.contains(this.convo)) this.park();
      s.el.remove();
      this.slots.delete(key);
    }
    for (const key of keys) {
      if (this.slots.has(key)) continue;
      this.slots.set(key, this.make(key));
    }
    this.order = keys;
    const at = keys.indexOf(centred);
    if (centred !== undefined && at >= 0) {
      const shift = at - was.indexOf(centred);
      this.x += shift;
      this.target += shift;
      if (this.rested !== null) this.rested += shift;
    } else {
      this.target = Math.max(0, Math.min(keys.length - 1, Math.round(this.target)));
    }
    this.dotsEl.replaceChildren();
    this.dotOn = -1;
    this.root.classList.toggle('single', keys.length < 2);
    this.layout();
    this.kick();
  }

  // #convo waits out of sight while no card holds it.
  park() {
    this.root.append(this.convo);
    this.convo.hidden = true;
  }

  // The chronicle goes into `lane`'s card (the lane whose conversation it shows); the centred card when it has none.
  host(lane) {
    this.hosted = lane;
    if (this.state) for (const key of this.order) this.draw(key);
  }

  make(key) {
    const title = h('header', { class: 'title' });
    const head = h('div', { class: 'head' });
    const body = h('div', { class: 'body' });
    const spine = h('div', { class: 'spine', 'aria-hidden': 'true' });
    const el = h('section', { class: key === ADD ? 'slot add' : 'slot', 'aria-roledescription': 'card' }, title, h('div', { class: 'card' }, head, body), spine);
    el.style.width = `${this.geo.W}px`;
    el.style.left = `${this.geo.left}px`;
    // a card at the side comes to the centre on a click; what it holds waits until it is there
    el.addEventListener('click', (ev) => {
      const at = this.order.indexOf(key);
      if (at === Math.round(this.target) && Math.abs(this.x - at) < 0.5) return;
      ev.stopPropagation();
      ev.preventDefault();
      this.go(at);
    }, true);
    this.ring.append(el);
    return { el, title, head, body, spine, drawn: null };
  }

  // The lane the chronicle sits in: the hosted one when it has a card, else the card at the centre.
  holder() {
    return this.slots.has(this.hosted) && this.hosted !== ADD ? this.hosted : this.order[Math.round(this.target)] === ADD ? null : this.order[Math.round(this.target)];
  }

  draw(key) {
    const s = this.slots.get(key);
    if (!s || s.el.querySelector('.title input')) return; // never under a name being edited
    const state = this.state;
    const { lanes, focused, muted } = state.lanes;
    const now = Date.now();
    if (key === ADD) {
      if (s.drawn === 'add') return;
      s.drawn = 'add';
      fill(s.title, h('h2', {}, 'A new conversation'));
      fill(s.spine, h('b', {}, '+'), h('span', {}, 'New conversation'));
      fill(s.head);
      fill(s.body, h('button', { class: 'grow', onclick: () => this.onAdd() }, h('b', {}, '+'), h('span', {}, 'Start a new conversation'), h('small', {}, 'It opens here, with a memory of its own.')));
      return;
    }
    const lane = lanes.find((l) => l.id === key);
    if (!lane) return;
    const holds = this.holder() === key;
    const said = this.said.get(key) ?? null;
    const armed = armedFor(this.armed, key, now);
    const on = key === focused;
    const call = this.extra.callLane === key;
    const away = Boolean(this.extra.away) && on;
    const words = muted && on && !away ? mutedWords(this.extra.wake) : null;
    const drawn = JSON.stringify([lane, on, call, away, words, armed, holds, said, lanes.length > 1, this.live]);
    if (drawn === s.drawn) return;
    s.drawn = drawn;
    s.el.classList.toggle('focused', on);
    s.el.setAttribute('aria-label', lane.name);
    fill(s.spine, lane.waiting ? h('em', {}, String(lane.waiting)) : null, h('span', {}, lane.name));
    s.spine.title = said ? `${lane.name} · ${said.who === 'user' ? 'You said' : 'Citadel said'}: ${said.text}` : lane.name;

    const shown = lanes.length === 1 && lane.name === 'Citadel' ? 'Conversation' : lane.name; // the brand above says Citadel
    const name = h('h2', { title: this.live ? 'Double-click to rename' : shown, ondblclick: (ev) => this.live && (ev.stopPropagation(), this.rename(s, name, lane)) }, shown);
    fill(s.title,
      name,
      lane.waiting ? h('em', { title: `${lane.waiting} waiting for this conversation` }, String(lane.waiting)) : null,
      this.live ? h('button', { class: 'pencil', title: `Rename ${lane.name}`, 'aria-label': `Rename ${lane.name}`, onclick: (ev) => (ev.stopPropagation(), this.rename(s, name, lane)) }, '✎') : null);

    const state_ = words
      ? h('span', { class: 'state muted', title: words.title }, h('i', { class: 'dot' }), words.text)
      : away
        ? h('span', { class: 'state' }, h('i', { class: 'dot' }), 'waiting for the engine')
      : call
        ? h('span', { class: 'state live' }, h('i', { class: 'dot' }), 'on the call')
        : on
          ? h('span', { class: 'state' }, h('i', { class: 'dot' }), 'focused · no call open')
          : h('span', { class: 'state quiet' }, lane.memory ? `${lane.memory} kept in memory` : 'not on the call');
    fill(s.head,
      state_,
      this.live ? h('button', { class: armed ? 'reset armed' : 'reset', title: armed ? 'Click again within 3 s to start this conversation over' : 'Start this conversation over: its memory and waiting news go', onclick: (ev) => (ev.stopPropagation(), this.reset(key)) }, h('i', {}, '↺'), armed ? 'Start over?' : 'Start over') : null,
      this.live && lanes.length > 1 ? h('button', { class: 'x', title: `Close ${lane.name}`, 'aria-label': `Close ${lane.name}`, onclick: (ev) => (ev.stopPropagation(), this.onClose(key)) }, '×') : null);

    if (holds) {
      this.convo.hidden = false;
      if (s.body.firstChild !== this.convo || s.body.childNodes.length !== 1) {
        s.body.replaceChildren(this.convo);
        this.onHosted?.();
      }
    } else {
      fill(s.body, h('div', { class: 'preview' },
        h('p', { class: lane.waiting ? 'news on' : 'news' }, lane.waiting ? `${lane.waiting} new ${lane.waiting === 1 ? 'thing' : 'things'} waiting here` : 'Nothing new waiting'),
        said ? h('blockquote', { class: said.who }, h('span', {}, said.who === 'user' ? 'You said' : 'Citadel said'), h('p', {}, said.text)) : h('p', { class: 'quiet' }, 'No words from this conversation on this page yet.'),
        h('p', { class: 'hint' }, on ? 'Opening…' : 'Bring it to the centre to open it')));
    }
  }

  // The name edited in place: Enter keeps it, Escape or leaving drops it.
  rename(s, el, lane) {
    if (!s.el.classList.contains('centre')) return;
    const input = h('input', { value: lane.name, maxlength: '40', 'aria-label': 'Conversation name' });
    let done = false;
    const finish = (keep) => {
      if (done) return;
      done = true;
      const name = input.value.trim();
      input.replaceWith(el);
      s.drawn = null;
      if (keep && name && name !== lane.name) this.onRename(lane.id, name);
    };
    input.onkeydown = (ev) => {
      ev.stopPropagation();
      if (ev.key === 'Enter') finish(true);
      else if (ev.key === 'Escape') finish(false);
    };
    input.onblur = () => finish(false);
    input.onclick = (ev) => ev.stopPropagation();
    el.replaceWith(input);
    input.select();
  }

  reset(lane) {
    const got = press(this.armed, lane, Date.now());
    this.armed = got.armed;
    clearTimeout(this.armTimer);
    if (got.armed) this.armTimer = setTimeout(() => this.state && this.draw(lane), ARM_MS + 30);
    this.draw(lane);
    if (got.send) this.onReset(lane);
  }

  dots() {
    const box = this.dotsEl;
    if (box.childElementCount !== this.n) {
      box.replaceChildren(...this.order.map((key, i) => h('button', { class: key === ADD ? 'pip add' : 'pip', onclick: () => this.go(i) })));
      this.dotOn = -1;
    }
    const lanes = this.state?.lanes.lanes ?? [];
    [...box.children].forEach((b, i) => {
      const key = this.order[i];
      const name = key === ADD ? 'A new conversation' : lanes.find((l) => l.id === key)?.name ?? key;
      const label = i < 9 && key !== ADD ? `${name} · Alt+${i + 1}` : name;
      if (b.title !== label) {
        b.title = label;
        b.setAttribute('aria-label', label);
      }
      const waiting = lanes.find((l) => l.id === key)?.waiting;
      b.classList.toggle('news', Boolean(waiting));
    });
    this.markDot();
  }

  markDot() {
    const on = Math.round(Math.max(0, Math.min(this.n - 1, this.target)));
    if (on === this.dotOn) return;
    this.dotOn = on;
    [...this.dotsEl.children].forEach((b, i) => {
      b.classList.toggle('on', i === on);
      b.setAttribute('aria-current', i === on ? 'true' : 'false');
    });
  }

  // -- moving ------------------------------------------------------------------------------------

  go(i) {
    if (this.n === 0) return;
    const to = Math.max(0, Math.min(this.n - 1, i));
    if (this.calm) return this.jump(to, true);
    this.target = to;
    this.kick();
  }

  step(d) {
    this.go(Math.round(this.target) + d);
  }

  // Straight to card `i`: the first draw, and reduced motion (which fades instead of turning).
  jump(i, fade = false) {
    this.target = i;
    this.x = i;
    this.v = 0;
    if (fade) this.ring.animate([{ opacity: 0.15 }, { opacity: 1 }], { duration: 240, easing: 'ease-out' });
    this.layout();
    this.kick();
  }

  // A focus the deck sent: the engine's lanes events that still name another lane do not pull it back meanwhile.
  sent(lane) {
    this.pending = { lane, until: Date.now() + HELD_MS };
  }

  kick() {
    if (this.running) return;
    this.running = true;
    this.last = performance.now();
    requestAnimationFrame((t) => this.frame(t));
  }

  frame(t) {
    const dt = Math.min(0.05, Math.max(0, (t - this.last) / 1000));
    this.last = t;
    if (!this.drag) [this.x, this.v] = spring(this.x, this.v, this.target, dt);
    const still = !this.drag && !this.wheelTimer && Math.abs(this.x - this.target) < 0.0006 && Math.abs(this.v) < 0.004;
    if (still) {
      this.x = this.target;
      this.v = 0;
    }
    this.layout();
    // while the ring turns, side cards are read across; at rest a narrow one shows its spine
    this.root.classList.toggle('moving', !still);
    if (still) {
      this.running = false;
      this.rest();
      return;
    }
    requestAnimationFrame((t2) => this.frame(t2));
  }

  // The ring came to rest: the card at the centre is the focus, once.
  rest() {
    const at = Math.round(this.x);
    if (at === this.rested) return;
    this.rested = at;
    const key = this.order[at];
    if (this.state) for (const k of this.order) this.draw(k);
    if (key && key !== ADD) this.onSettle(key);
  }

  layout() {
    const g = this.geo;
    this.order.forEach((key, i) => {
      const s = this.slots.get(key);
      const d = i - this.x;
      // first, for every card: one the ring jumped past sight must not stay the centred, reachable one
      const centre = Math.abs(d) < 0.5;
      if (s.centre !== centre) {
        s.centre = centre;
        s.el.classList.toggle('centre', centre);
        s.head.inert = !centre;
        s.body.inert = !centre;
        s.el.setAttribute('aria-hidden', String(!centre));
      }
      const far = Math.abs(d) > 2.05;
      s.el.style.visibility = far ? 'hidden' : '';
      s.el.classList.toggle('before', d < 0);
      s.el.classList.toggle('back', Math.abs(d) > 1.5); // blank: turned this far, its words shrink past reading
      if (far) return;
      const p = place(d, g);
      s.el.style.transform = Math.abs(d) < 0.0006 ? 'none' : `translate3d(${p.x.toFixed(2)}px,0,${p.z.toFixed(2)}px) rotateY(${p.a.toFixed(4)}rad)`;
      s.el.style.opacity = p.fade.toFixed(3);
      s.el.style.zIndex = String(100 - Math.round(Math.abs(d) * 10));
    });
    this.markDot();
  }

  // -- the hand ----------------------------------------------------------------------------------

  down(ev) {
    if ((ev.pointerType === 'mouse' && ev.button !== 0) || ev.target.closest('input, textarea, pre, .title input')) return;
    this.press = { id: ev.pointerId, step: this.geo.step * (this.ring.currentCSSZoom ?? 1), x0: ev.clientX, y0: ev.clientY, start: this.x, moving: false, trail: [[ev.timeStamp, ev.clientX]] };
  }

  move(ev) {
    const p = this.press;
    if (!p || ev.pointerId !== p.id) return;
    const dx = ev.clientX - p.x0;
    const dy = ev.clientY - p.y0;
    if (!p.moving) {
      if (Math.abs(dx) < INTENT && Math.abs(dy) < INTENT) return;
      if (Math.abs(dy) >= Math.abs(dx) || this.n < 2) {
        this.press = null; // up and down is the words' own scrolling
        return;
      }
      p.moving = true;
      p.x0 = ev.clientX - Math.sign(dx) * INTENT;
      this.drag = p;
      this.ring.setPointerCapture(ev.pointerId);
      getSelection()?.removeAllRanges();
      this.root.classList.add('grabbing');
      clearTimeout(this.wheelTimer);
      this.wheelTimer = null;
    }
    ev.preventDefault();
    const max = this.n - 1;
    let x = p.start - (ev.clientX - p.x0) / p.step; // the pointer moves in screen px, the page is drawn larger on a wide monitor
    if (x < 0) x /= 3; // past either end the ring gives a third as far
    else if (x > max) x = max + (x - max) / 3;
    this.x = x;
    p.trail.push([ev.timeStamp, ev.clientX]);
    while (p.trail.length > 2 && ev.timeStamp - p.trail[0][0] > 120) p.trail.shift();
    this.kick();
  }

  up(ev) {
    const p = this.press;
    if (!p || ev.pointerId !== p.id) return;
    this.press = null;
    if (!p.moving) return;
    this.drag = null;
    this.dragEnd = performance.now();
    this.root.classList.remove('grabbing');
    const [t0, x0] = p.trail[0];
    const span = (ev.timeStamp - t0) / 1000;
    const px = span > 0.005 && ev.type !== 'pointercancel' ? (ev.clientX - x0) / span : 0;
    this.v = Math.max(-12, Math.min(12, -px / p.step));
    this.target = land(this.x, this.v, this.n);
    if (this.calm) this.jump(this.target, true);
    this.kick();
  }

  // A sideways wheel or trackpad swipe moves the ring with it; when it stops, the ring snaps to a card.
  wheel(ev) {
    const d = Math.abs(ev.deltaX) > Math.abs(ev.deltaY) ? ev.deltaX : ev.shiftKey ? ev.deltaY : 0;
    if (!d || this.n < 2) return;
    ev.preventDefault();
    const px = ev.deltaMode === 1 ? d * 18 : ev.deltaMode === 2 ? d * this.geo.step : d;
    if (this.wheelTimer === null) this.wheelFrom = Math.round(this.target);
    this.target = Math.max(-0.25, Math.min(this.n - 0.75, this.target + px / this.geo.step));
    clearTimeout(this.wheelTimer);
    this.wheelTimer = setTimeout(() => {
      this.wheelTimer = null;
      this.go(wheeled(this.wheelFrom, this.target, this.geo.step, this.n));
    }, 140);
    if (this.calm) this.x = this.target;
    this.kick();
  }
}
