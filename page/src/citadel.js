// The citadel on the page: it reads the fleet, lays it out (layout.js), has it built (fortress.js), writes every
// name where its house stands, and takes his hand: drag, wheel, a click on a project or a chat.
// Without graphics the same names stand on a drawn plan, and every control still works.

import { arrange, housesOf, messageOf, onWall, quartersOf, towerBlocks } from './layout.js';
import { Fortress } from './fortress.js';
import { context, heeded } from './store.js';

const LOOK_AGAIN_MS = 15000; // time passes: the walls and the baileys are placed again
const GLIDE = 7; // 1/s, how fast the view reaches where it is going

const el = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

const KEPT_KEY = 'citadel.places';
const KEPT_SIZES = 6; // view sizes whose places are remembered
const FACES = ["600 13px Cinzel", "500 13px 'IBM Plex Sans Variable'"];

function readKept() {
  try {
    return new Map(JSON.parse(localStorage.getItem(KEPT_KEY) ?? '[]').map(([at, places]) => [at, new Map(places)]));
  } catch (err) {
    console.warn('the kept places could not be read:', err);
    return new Map();
  }
}

export class Citadel {
  constructor(canvas, tags, { calm = false, onPick, onFault = () => {} } = {}) {
    Object.assign(this, { canvas, tags, calm, onPick, onFault });
    this.free = { x: 0, y: 0, w: innerWidth, h: innerHeight };
    this.screen = { w: innerWidth, h: innerHeight };
    this.view = { k: 1, x: 0, y: 0 };
    this.goal = { k: 1, x: 0, y: 0 };
    this.focus = null; // the project he went to
    this.held = null;
    this.places = new Map();
    this.layout = null;
    this.signature = '';
    this.looked = 0;
    this.dirty = true;
    this.state = null;
    this.signalState = '';
    this.ink = document.createElement('canvas').getContext('2d');
    try {
      this.fortress = new Fortress(canvas, { calm });
    } catch (err) {
      console.warn('the 3D view could not start:', err);
      this.fortress = null;
      this.fallback('No 3D view: the browser gave no WebGL.');
    }
    canvas.addEventListener('webglcontextlost', (ev) => {
      ev.preventDefault();
      this.fallback('No 3D view: the browser lost its drawing context.');
    });
    canvas.addEventListener('webglcontextrestored', () => {
      document.body.classList.remove('flat');
      this.fortress = this.lost;
      this.dirty = true;
      this.onFault(null);
    });
    this.walls = el('div', 'walls');
    this.plan = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    this.plan.setAttribute('class', 'plan');
    this.quarters = el('div', 'quarters');
    this.gauge = el('div', 'gauge');
    tags.replaceChildren(this.plan, this.walls, this.quarters, this.gauge);
    this.hand();
    this.kept = readKept();
    // the names are measured in the page's own faces: nothing is placed until they are in
    Promise.all(FACES.map((face) => document.fonts.load(face)))
      .catch((err) => console.warn('the faces did not load; names are measured in the system font:', err))
      .finally(() => {
        this.lettered = true;
        this.dirty = true;
      });
  }

  fallback(said) {
    this.lost = this.fortress;
    this.fortress = null;
    document.body.classList.add('flat');
    this.dirty = true;
    queueMicrotask(() => this.onFault(`${said} Names and controls still work.`));
  }

  measure = (text, kind) => {
    const f = this.font;
    // the same stacks as style.css: whatever face the page falls back to, the measure falls back to it too
    this.ink.font = kind === 'quarter' ? `600 ${f * 1.04}px Cinzel, serif` : `500 ${f}px 'IBM Plex Sans Variable', system-ui, sans-serif`;
    this.ink.letterSpacing = kind === 'quarter' ? `${f * 0.14}px` : '0px';
    return Math.ceil(this.ink.measureText(kind === 'quarter' ? text.toUpperCase() : text).width) + 2;
  };

  handle(ev, state, isLive) {
    this.state = state;
    if (ev.kind === 'reset' || ev.kind.startsWith('fleet.') || ev.kind === 'chat.renamed' || ev.kind === 'point') this.looked = 0;
    if (ev.kind === 'reset' && !isLive) return;
    if (!isLive) return;
    const message = messageOf(ev, state.rows, (e) => heeded(state, e));
    if (!message) return;
    if (this.layout === null) return;
    if (!this.fortress?.message(message.chat, message.out)) this.pending = { ...message, at: performance.now() };
    this.canvas.dataset.message = `${message.out ? 'out' : 'in'} ${message.chat}`;
    const name = this.names?.get(message.chat);
    if (name) {
      name.classList.remove('sent', 'spoke');
      void name.offsetWidth; // the animation starts again
      name.classList.add(message.out ? 'sent' : 'spoke');
    }
  }

  /** -1 (left of the view) to 1: where a chat's house stands, for its bell. */
  pan(chat) {
    const house = this.spots?.get(chat);
    if (!house) return 0;
    const x = house.x * this.view.k + this.view.x;
    return Math.max(-1, Math.min(1, ((x - this.free.x) / this.free.w) * 2 - 1));
  }

  resize(w, h, free, cover = 0) {
    const same = this.sized && w === this.screen.w && h === this.screen.h && ['x', 'y', 'w', 'h'].every((k) => free[k] === this.free[k]);
    if (same) return this.uncover(cover);
    this.sized = true;
    this.cover = cover;
    this.screen = { w, h };
    this.free = free;
    this.fortress?.setSize(w, h, Math.min(devicePixelRatio, 2));
    this.plan.setAttribute('viewBox', `0 0 ${w} ${h}`);
    // names never run out over the bars and the panel when the view is dragged or zoomed
    this.tags.style.clipPath = `inset(${free.y}px ${Math.max(0, w - free.x - free.w)}px ${Math.max(0, h - free.y - free.h)}px ${free.x}px)`;
    this.view = { k: 1, x: 0, y: 0 };
    this.goal = { k: 1, x: 0, y: 0 };
    this.focus = null;
    this.dirty = true;
  }

  // A panel over the view's right side: the held chat is slid out from under it, and back once it is gone.
  uncover(cover) {
    if (cover === this.cover) return;
    this.cover = cover;
    if (this.slid) this.goal = { ...this.goal, x: this.goal.x + this.slid };
    this.slid = 0;
    const house = this.spots?.get(this.held);
    if (cover && house) {
      const right = house.x * this.goal.k + this.goal.x + this.measure(this.state.rows.get(this.held)?.name ?? '', 'chat') + this.font * 2.4;
      this.slid = Math.max(0, right - (this.free.x + this.free.w - cover));
      this.goal = { ...this.goal, x: this.goal.x - this.slid };
    }
    this.moved();
  }

  // Places the citadel again when what stands in it changed, or time has moved it.
  settle(now) {
    const t = performance.now();
    if (!this.dirty && t - this.looked < 500) return;
    this.looked = t;
    if (!this.lettered || !this.state || this.free.w < 80 || this.free.h < 80) return;
    const quarters = quartersOf(this.state.rows, now);
    this.font = Math.max(12.5, Math.min(17, this.free.h / 68));
    const signature = JSON.stringify([
      this.free, this.font, this.focus,
      quarters.map((q) => [q.key, q.chats.map((c) => [c.id, c.name, c.kind])]),
      quarters.map((q) => (q.age < 120 ? 0 : Math.round(Math.log(q.age) * 6))),
    ]);
    const due = t - (this.built ?? 0) > LOOK_AGAIN_MS;
    if (!this.dirty && signature === this.signature && !due) return;
    this.dirty = false;
    this.signature = signature;
    this.built = t;
    // where each project stood in a view of this size, across reloads; in a new size, where it stands now
    const size = JSON.stringify([this.free, this.font]);
    const kept = this.kept.get(size);
    const previous = kept ?? (this.layout ? new Map(this.layout.places.map((p) => [p.key, p])) : [...this.kept.values()].at(-1));
    this.layout = arrange(quarters, this.free, { previous, focus: this.focus, font: this.font, measure: this.measure });
    if (this.focus === null && this.layout.places.length) this.keep(size, kept);
    this.draw_();
  }

  keep(size, was) {
    const places = new Map(was);
    for (const { key, theta, rho, want } of this.layout.places) places.set(key, { theta, rho, want });
    const changed = JSON.stringify([...places]) !== JSON.stringify([...(was ?? [])]);
    if (!changed) return;
    this.kept.delete(size);
    this.kept.set(size, places);
    for (const old of [...this.kept.keys()].slice(0, -KEPT_SIZES)) this.kept.delete(old);
    try {
      localStorage.setItem(KEPT_KEY, JSON.stringify([...this.kept].map(([at, m]) => [at, [...m]])));
    } catch (err) {
      console.warn('the places could not be kept; a reload may move the projects:', err);
    }
  }

  draw_() {
    const { places, walls, frame } = this.layout;
    this.fortress?.build(this.layout, this.font);
    this.tags.style.setProperty('--name', `${this.font}px`);
    this.spots = new Map();
    this.names = new Map();
    const keep = new Map([...this.quarters.children].map((node) => [node.dataset.key, node]));
    for (const q of places) {
      let node = keep.get(q.key);
      if (!node) {
        node = el('section', 'quarter');
        node.dataset.key = q.key;
        this.quarters.append(node);
      }
      keep.delete(q.key);
      const head = el('button', 'project', q.name);
      head.dataset.project = q.key;
      head.title = `Go to ${q.name}`;
      const rows = [head];
      const houses = housesOf(q, this.font);
      for (const house of houses) {
        this.spots.set(house.chat.id, { x: house.x, y: house.y, q: q.key });
        if (!house.named) continue;
        const name = el('button', `name k${house.chat.kind}${house.chat.id === this.held ? ' held' : ''}`, house.chat.name);
        name.dataset.chat = house.chat.id;
        name.title = `${house.chat.name} · ${['idle', 'working', 'waits on you', 'dead', 'quiet'][house.chat.kind]}`;
        this.names.set(house.chat.id, name);
        rows.push(name);
        name.at = { x: house.nameX, y: house.nameY ?? house.y };
        name.span = [0, this.measure(house.chat.name, 'chat') + 4];
      }
      if (!this.fortress) {
        for (const house of houses) {
          const dot = el('i', `house k${house.chat.kind}`);
          dot.at = { x: house.x, y: house.y };
          rows.push(dot);
        }
      }
      head.at = { x: q.x, y: q.y - q.h / 2 + this.font * 0.98 };
      const wide = this.measure(q.name, 'quarter') + this.font;
      head.span = [-wide / 2, wide / 2];
      node.replaceChildren(...rows);
      node.at = q;
    }
    for (const node of keep.values()) node.remove();
    this.walls.replaceChildren(
      ...walls.map((wall) => {
        const label = el('span', `wall${wall.outer ? ' outer' : ''}`, wall.words);
        label.at = this.plaque(wall, frame, places, walls);
        return label;
      }),
    );
    this.drawPlan(frame, places, walls);
    this.moved();
    if (this.pending && performance.now() - this.pending.at < 4000 && this.fortress?.message(this.pending.chat, this.pending.out)) this.pending = null;
  }

  // Where a wall says its time: on the road where it crosses it, one under the other, so they read as one scale;
  // failing that, anywhere along the wall clear of every bailey.
  plaque(wall, frame, places) {
    const w = this.measure(wall.words, 'chat') + 16;
    const clear = (p) =>
      !places.some((q) => Math.abs(p.x - q.x) < (q.w + w) / 2 + 4 && Math.abs(p.y - q.y) < q.h / 2 + 12) &&
      !towerBlocks(frame).some((b) => p.x + w / 2 > b.x && p.x - w / 2 < b.x + b.w && p.y > b.y - 8 && p.y < b.y + b.h + 8);
    for (const deg of [90, 82, 98, 74, 106, 66, 114, 270, 282, 258, 56, 124, 300, 240, 45, 135, 315, 225, 0, 180]) {
      const p = onWall(frame, wall.rho, (deg * Math.PI) / 180);
      if (p.x - w / 2 > this.free.x && p.x + w / 2 < this.free.x + this.free.w && p.y < this.free.y + this.free.h - 8 && clear(p)) return p;
    }
    return onWall(frame, wall.rho, Math.PI / 2);
  }

  // The flat plan that stands in when the graphics fail.
  drawPlan(frame, places, walls) {
    this.plan.replaceChildren();
    if (this.fortress) return;
    const shape = (tag, attrs) => {
      const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
      for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
      this.plan.append(node);
    };
    for (const wall of walls) {
      const points = Array.from({ length: 180 }, (_, i) => onWall(frame, wall.rho, (i / 180) * Math.PI * 2));
      shape('polygon', { points: points.map((p) => `${p.x},${p.y}`).join(' '), class: 'ring' });
    }
    for (const q of places) shape('rect', { x: q.x - q.w / 2, y: q.y - q.h / 2, width: q.w, height: q.h, rx: 8, class: 'bailey' });
    // the tower, drawn: a broad foot, the shaft, a crenellated gallery, the lantern and its spire
    const t = frame.tower;
    const at = (dx, up) => `${(t.x + t.half * dx).toFixed(1)} ${(t.y - t.height * up).toFixed(1)}`;
    const half = [[0.95, 0], [0.95, 0.09], [0.5, 0.09], [0.42, 0.62], [0.62, 0.66], [0.62, 0.72], [0.5, 0.72], [0.5, 0.69], [0.36, 0.69], [0.36, 0.72], [0.3, 0.72], [0.3, 0.86], [0.42, 0.86], [0, 1]];
    const outline = [...half, ...half.slice(0, -1).reverse().map(([x, y]) => [-x, y])];
    shape('path', { d: `M${outline.map(([x, y]) => at(x, y)).join('L')}Z`, class: 'keep' });
    shape('path', { d: `M${at(-0.16, 0)}V${t.y - t.height * 0.07}Q${at(0, 0.11)} ${at(0.16, 0.07)}V${t.y}Z`, class: 'door' });
  }

  // Every name goes where the view now shows its house.
  moved() {
    const { k, x, y } = this.view;
    const f = this.free;
    const set = (node) => {
      if (!node.at) return;
      const sx = node.at.x * k + x;
      const sy = node.at.y * k + y;
      node.style.transform = `translate(${sx.toFixed(1)}px, ${sy.toFixed(1)}px) translate(var(--shift, 0px), -50%)`;
      // moved or zoomed past the view's edge, a name is left out rather than cut
      if (node.span) node.style.visibility = sx + node.span[0] < f.x || sx + node.span[1] > f.x + f.w - (this.cover ?? 0) || sy - 9 < f.y || sy + 9 > f.y + f.h ? 'hidden' : '';
    };
    for (const node of this.quarters.children) for (const child of node.children) set(child);
    for (const node of this.walls.children) set(node);
    this.plan.style.transform = `translate(${x}px, ${y}px) scale(${k})`;
    const tower = this.fortress?.towerAt;
    if (tower) {
      const p = this.fortress.screen(tower.gaugeFoot);
      this.gauge.at = { x: p.x, y: p.y + 10 };
      set(this.gauge);
    }
  }

  select(chat) {
    this.held = chat;
    for (const [id, node] of this.names ?? []) node.classList.toggle('held', id === chat);
  }

  // Goes to a project: its bailey takes the middle of the view, with every name on it.
  go(key) {
    this.focus = key;
    this.dirty = true;
    if (key === null) {
      this.goal = { k: 1, x: 0, y: 0 };
      return;
    }
    this.signature = '';
    this.looked = 0;
    this.settle(this.now);
    const q = this.layout?.places.find((p) => p.key === key);
    if (!q) return;
    const f = this.free;
    const k = Math.max(1.25, Math.min(1.9, (f.w * 0.55) / q.w, (f.h * 0.6) / q.h));
    this.goal = { k, x: f.x + f.w / 2 - q.x * k, y: f.y + f.h / 2 - q.y * k };
  }

  /** Escape: back to the whole citadel. False when already there. */
  home() {
    if (this.focus === null && this.goal.k === 1 && !this.goal.x && !this.goal.y) return false;
    this.go(null);
    return true;
  }

  hand() {
    let drag = null;
    const down = (ev) => {
      if (ev.button !== 0) return;
      drag = { x: ev.clientX, y: ev.clientY, from: { ...this.view }, moved: false, target: ev.target };
    };
    const move = (ev) => {
      if (!drag) return;
      const dx = ev.clientX - drag.x;
      const dy = ev.clientY - drag.y;
      if (!drag.moved && Math.hypot(dx, dy) < 5) return;
      drag.moved = true;
      this.goal = { k: drag.from.k, x: drag.from.x + dx, y: drag.from.y + dy };
      this.view = { ...this.goal };
      this.shown();
    };
    const up = (ev) => {
      if (!drag) return;
      const { moved, target } = drag;
      drag = null;
      if (moved) return;
      const chat = target.closest?.('[data-chat]')?.dataset.chat;
      const project = target.closest?.('[data-project]')?.dataset.project;
      if (chat !== undefined) this.onPick(chat);
      else if (project !== undefined) this.go(project);
      else this.tapped(ev.clientX, ev.clientY);
    };
    const wheel = (ev) => {
      ev.preventDefault();
      const k = Math.max(1, Math.min(3.5, this.goal.k * Math.exp(-ev.deltaY * 0.0016)));
      const s = k / this.goal.k;
      this.goal = k === 1 ? { k: 1, x: 0, y: 0 } : { k, x: ev.clientX - (ev.clientX - this.goal.x) * s, y: ev.clientY - (ev.clientY - this.goal.y) * s };
    };
    for (const node of [this.canvas, this.tags]) {
      node.addEventListener('pointerdown', down);
      node.addEventListener('wheel', wheel, { passive: false });
    }
    addEventListener('pointermove', move);
    addEventListener('pointerup', up);
    addEventListener('pointercancel', () => (drag = null));
    this.canvas.addEventListener('pointermove', (ev) => {
      if (drag) return;
      this.canvas.style.cursor = this.under(ev.clientX, ev.clientY) ? 'pointer' : 'grab';
    });
  }

  under(sx, sy) {
    if (!this.layout) return null;
    const x = (sx - this.view.x) / this.view.k;
    const y = (sy - this.view.y) / this.view.k;
    for (const [id, s] of this.spots) if (Math.abs(x - s.x) < this.font * 0.8 && Math.abs(y - s.y) < this.font * 0.75) return { chat: id };
    const q = this.layout.places.find((p) => Math.abs(x - p.x) < p.w / 2 && Math.abs(y - p.y) < p.h / 2);
    return q ? { project: q.key } : null;
  }

  tapped(sx, sy) {
    const hit = this.under(sx, sy);
    if (hit?.chat !== undefined) this.onPick(hit.chat);
    else if (hit) this.go(hit.project);
  }

  shown() {
    this.fortress?.setView(this.view);
    this.moved();
  }

  draw(dt, signal, now) {
    this.now = now;
    this.settle(now);
    const { view, goal } = this;
    const near = Math.abs(goal.k - view.k) < 0.002 && Math.abs(goal.x - view.x) < 0.3 && Math.abs(goal.y - view.y) < 0.3;
    if (view.k !== goal.k || view.x !== goal.x || view.y !== goal.y) {
      const a = near || this.calm ? 1 : 1 - Math.exp(-dt * GLIDE);
      this.view = { k: view.k + (goal.k - view.k) * a, x: view.x + (goal.x - view.x) * a, y: view.y + (goal.y - view.y) * a };
      this.shown();
    }
    this.sound(signal);
    this.fortress?.draw(dt);
  }

  // The tower carries the call: who speaks, how loud, and how much of its memory is in use.
  sound(signal) {
    const state = this.state;
    if (!state) return;
    const muted = Boolean(state.lanes?.muted);
    const awake = Boolean(state.call && state.call.end === null) && !muted;
    const size = context(state);
    const share = state.usage && size ? Math.min(1, state.usage.window / size) : 0;
    const who = signal.userLevel > signal.voiceLevel ? 'user' : 'voice';
    const spectrum = who === 'user' ? signal.user : signal.voice;
    this.fortress?.sound({ spectrum, level: who === 'user' ? signal.userLevel : signal.voiceLevel, who, awake, muted, share, voice: signal.voiceLevel, user: signal.userLevel });
    const words = state.usage && size ? `memory ${Math.round(share * 100)}%` : 'memory —';
    if (this.gauge.textContent !== words) this.gauge.textContent = words;
    this.canvas.dataset.tower = muted ? 'muted' : awake ? 'awake' : 'dark';
  }
}
