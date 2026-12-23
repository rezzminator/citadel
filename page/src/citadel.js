// The citadel on the page: it reads the fleet, lays it out (layout.js), stands the keep in the middle (keep.js),
// draws the ramparts of time (ground.js), writes each project as a plate with its chats, sets the instruments in
// the corners (instruments.js), and takes his hand: drag, wheel, a click on a project or a chat.
// Without graphics the same plates and lines stand on a drawn plan, and every control still works.

import { arrange, heartBlocks, idleFor, messageOf, metrics, onWall, quartersOf, rowsOf, scaleOf, WORD_AT } from './layout.js';
import { Ground, Links } from './ground.js';
import { Instruments, shortAge, slotsOf, fleetOf, modelsOf, needsOf, spreadOf, workOf } from './instruments.js';
import { Keep, moodOf } from './keep.js';
import { FLAT_WIDE, flatKeepSvg } from './flatkeep.js';
import { context, heeded, tightest } from './store.js';

const LOOK_AGAIN_MS = 15000; // time passes: the ramparts and the plates are placed again
const GLIDE = 7; // 1/s, how fast the view reaches where it is going

const el = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

const KEPT_KEY = 'citadel.places';
const KEPT_SIZES = 6; // view sizes whose places are remembered
const FACES = ['600 13px "Saira Semi Condensed"', '500 13px "Saira Semi Condensed"', '600 13px "Saira Condensed"', '400 13px Michroma']; // what measure() asks for
const STATE_WORDS = ['idle', 'working', 'waits on you', 'dead', 'quiet'];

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
    this.hits = new Map(); // chat id -> the last message to or from it
    this.layout = null;
    this.signature = '';
    this.looked = 0;
    this.dirty = true;
    this.state = null;
    this.ink = document.createElement('canvas').getContext('2d');
    this.ground = new Ground(canvas);
    const keepCanvas = document.getElementById('keep');
    const linkCanvas = document.getElementById('links');
    Object.assign(this, { keepCanvas, linkCanvas });
    this.links = new Links(linkCanvas, { calm });
    try {
      this.keep3 = new Keep(keepCanvas, { calm, onFault: (said) => this.fallback(said) });
    } catch (err) {
      console.warn('the 3D view could not start:', err);
      this.keep3 = null;
      this.fallback('No 3D view: the browser gave no WebGL.');
    }
    keepCanvas.addEventListener('webglcontextlost', (ev) => {
      ev.preventDefault();
      this.fallback('No 3D view: the browser lost its drawing context.');
    });
    keepCanvas.addEventListener('webglcontextrestored', () => {
      if (!this.lost) return; // it was never drawn: the flat keep stays, and the word on it
      document.body.classList.remove('flat');
      this.keep3 = this.lost;
      this.keep3.revive();
      this.shown();
      this.dirty = true;
      this.onFault(null);
    });
    this.walls = el('div', 'walls');
    this.plan = el('div', 'plan');
    this.quarters = el('div', 'quarters');
    this.caption = el('div', 'caption');
    this.caption.append(el('b'), el('span', 'gauge'));
    this.gauge = this.caption.lastChild;
    const panels = el('div', 'gadgets');
    tags.replaceChildren(this.walls, this.plan, this.quarters, this.caption, panels);
    this.instruments = new Instruments(panels, { onPick: (chat) => this.onPick(chat) });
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
    this.lost = this.keep3;
    this.keep3 = null;
    document.body.classList.add('flat');
    this.dirty = true;
    queueMicrotask(() => this.onFault(`${said} Names and controls still work.`));
  }

  measure = (text, kind) => {
    const f = this.font;
    const title = kind === 'quarter';
    // the same stacks as style.css: whatever face the page falls back to, the measure falls back to it too
    const wall = kind === 'wall';
    const size = wall ? 13 * scaleOf(this.screen.w, this.screen.h) : title ? f : f + 1;
    this.ink.font = `${title || wall ? 600 : 500} ${size}px ${wall ? '"Saira Condensed"' : '"Saira Semi Condensed"'}, system-ui, sans-serif`;
    this.ink.letterSpacing = title ? `${f * 0.12}px` : wall ? `${size * 0.14}px` : '0px';
    return Math.ceil(this.ink.measureText(title || wall ? text.toUpperCase() : text).width) + 2;
  };

  handle(ev, state, isLive) {
    this.state = state;
    if (ev.kind === 'reset' || ev.kind.startsWith('fleet.') || ev.kind === 'chat.renamed' || ev.kind === 'point') this.looked = 0;
    if (!isLive) return;
    const message = messageOf(ev, state.rows, (e) => heeded(state, e));
    if (!message) return;
    if (this.layout === null) return;
    this.send(message);
    this.canvas.dataset.message = `${message.out ? 'out' : 'in'} ${message.chat}`;
    this.hits.set(message.chat, { kind: message.out ? 'sent' : 'spoke', at: performance.now() });
    const name = this.names?.get(message.chat);
    if (name) {
      name.classList.remove('sent', 'spoke');
      void name.offsetWidth; // the animation starts again
      this.flashName(name, message.chat);
    }
  }

  // a name lit by its last message; a redrawn name carries on where the old one was
  flashName(name, chat) {
    const hit = this.hits.get(chat);
    if (!hit) return;
    const age = (performance.now() - hit.at) / 1000;
    if (age > 7) return void this.hits.delete(chat);
    name.style.animationDelay = `${-age.toFixed(2)}s`;
    name.classList.add(hit.kind);
  }

  send(message) {
    const spot = this.spots?.get(message.chat);
    if (!spot) {
      this.pending = { ...message, at: performance.now() }; // a chat just started: its line runs once it has a place
      return;
    }
    this.links.add(message);
    const c = this.layout.frame.heart;
    this.keep3?.flash((Math.atan2(spot.y - c.y, spot.x - c.x) * 180) / Math.PI);
  }

  // the two ends of a chat's line on screen: the keep's rim facing it, and the chat's lamp
  ends = (chat) => {
    const spot = this.spots?.get(chat);
    if (!spot) return null;
    const { k, x, y } = this.view;
    const c = this.layout.frame.heart;
    const to = { x: spot.x * k + x, y: spot.y * k + y };
    const from = { x: c.x * k + x, y: c.y * k + y };
    const a = Math.atan2(to.y - from.y, to.x - from.x);
    return { chat: to, keep: { x: from.x + Math.cos(a) * c.r * k * 0.95, y: from.y + Math.sin(a) * c.r * k * 0.7 } };
  };

  /** -1 (left of the view) to 1: where a chat's light stands, for its bell. */
  pan(chat) {
    const spot = this.spots?.get(chat);
    if (!spot) return 0;
    const x = spot.x * this.view.k + this.view.x;
    return Math.max(-1, Math.min(1, ((x - this.free.x) / this.free.w) * 2 - 1));
  }

  resize(w, h, free, cover = 0) {
    const same = this.sized && w === this.screen.w && h === this.screen.h && ['x', 'y', 'w', 'h'].every((k) => free[k] === this.free[k]);
    if (same) return this.uncover(cover);
    this.sized = true;
    this.cover = cover;
    this.screen = { w, h };
    this.free = free;
    // names, the keep and the beams never run out over the bars and the panel when the view is dragged or zoomed
    const clip = `inset(${free.y}px ${Math.max(0, w - free.x - free.w)}px ${Math.max(0, h - free.y - free.h)}px ${free.x}px)`;
    for (const node of [this.tags, this.keepCanvas.parentElement, this.linkCanvas]) node.style.clipPath = clip;
    this.view = { k: 1, x: 0, y: 0 };
    this.goal = { k: 1, x: 0, y: 0 };
    this.slid = 0;
    this.focus = null;
    this.dirty = true;
  }

  // A panel over the view's right side: the held chat is slid out from under it, and back once it is gone.
  uncover(cover) {
    if (cover === this.cover && this.held === this.slidFor) return;
    this.cover = cover;
    this.slidFor = this.held;
    if (this.slid) this.goal = { ...this.goal, x: this.goal.x + this.slid };
    this.slid = 0;
    const spot = this.spots?.get(this.held);
    if (cover && spot) {
      const right = spot.x * this.goal.k + this.goal.x + this.measure(this.state.rows.get(this.held)?.name ?? '', 'chat') + this.font * 2.4;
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
    const z = scaleOf(this.screen.w, this.screen.h);
    const wide = this.free.w / z > 2200;
    this.font = Math.round((wide ? 17 : Math.max(13, Math.min(17, this.free.h / z / 64))) * z);
    const fleet = fleetOf(this.state.rows);
    const asking = needsOf(this.state.rows, now);
    const needs = asking.length;
    const limit = Boolean(tightest(this.state.quota, now));
    const working = workOf(this.state.rows, now);
    const has = {
      needs, limit, z,
      chats: fleet.total,
      idle: spreadOf(this.state.rows, now).reduce((n, b) => n + b.n, 0),
      work: working.length,
      heard: this.state.answers.size,
      sent: [...this.state.sent.values()].reduce((n, list) => n + list.length, 0),
      machines: fleet.machines.size,
      models: modelsOf(this.state.rows).length,
    };
    const signature = JSON.stringify([
      this.free, this.font, this.focus, needs, limit, has.idle > 0, has.work, has.heard, has.sent, has.machines, has.models,
      quarters.map((q) => [q.key, q.chats.map((c) => [c.id, c.name, c.kind])]),
      quarters.map((q) => (q.age < 120 ? 0 : Math.round(Math.log(q.age) * 6))),
    ]);
    const due = t - (this.built ?? 0) > LOOK_AGAIN_MS;
    if (!this.dirty && signature === this.signature && !due) {
      this.tick(now);
      return;
    }
    this.dirty = false;
    this.signature = signature;
    this.built = t;
    // where each project stood in a view of this size, across reloads; in a new size, where it stands now
    const size = JSON.stringify([this.free, this.font]);
    const kept = this.kept.get(size);
    const previous = kept ?? (this.layout ? new Map(this.layout.places.map((p) => [p.key, p])) : [...this.kept.values()].at(-1));
    // the rows of "Needs you" are 14px whatever the names on the plates are
    const widthOf = (name) => (this.measure(name, 'chat') * 14 * z) / (this.font + 1);
    this.slots = slotsOf(this.free, { ...has, needNames: asking.map((n) => n.name), workNames: working.map((w) => w.name), widthOf });
    const whole = (l) => l.places.filter((p) => p.mode === 'full').length;
    const lay = () => {
      const options = { previous, focus: this.focus, font: this.font, measure: this.measure, word: { w: 236 * z, h: 60 * z } };
      // the instruments keep their corners unless a name would be lost for them
      let layout = arrange(quarters, this.free, { ...options, blocks: Object.values(this.slots) });
      if (whole(layout) < layout.places.length) {
        const bare = arrange(quarters, this.free, options);
        if (whole(bare) > whole(layout)) layout = bare;
      }
      return layout;
    };
    let layout = lay();
    // a wide screen sets its names large; before any name is given up they go back to the smallest reading size
    const roomy = this.font;
    const least = Math.round(13 * z);
    if (whole(layout) < layout.places.length && roomy > least) {
      this.font = least;
      const small = lay();
      if (whole(small) > whole(layout)) layout = small;
      else this.font = roomy;
    }
    this.layout = layout;
    const over = (a, b) => a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;
    this.hidden = new Set(Object.entries(this.slots).filter(([, s]) => layout.places.some((p) => over(s, { x: p.x - p.w / 2, y: p.y - p.h / 2, w: p.w, h: p.h }))).map(([n]) => n));
    if (this.focus === null && this.layout.places.length) this.remember(size, kept);
    this.draw_(now);
  }

  remember(size, was) {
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

  draw_(now) {
    const { places, walls, frame } = this.layout;
    const m = metrics(this.font);
    this.tags.style.setProperty('--name', `${this.font}px`);
    this.spots = new Map();
    this.names = new Map();
    this.ages = [];
    const keep = new Map([...this.quarters.children].map((node) => [node.dataset.key, node]));
    for (const q of places) {
      let node = keep.get(q.key);
      if (!node) {
        node = el('section', 'quarter');
        node.dataset.key = q.key;
        this.quarters.append(node);
      }
      keep.delete(q.key);
      node.classList.toggle('gone', q.key === this.focus); // the plate gone to may lie over the keep and its word
      const live = q.chats.filter((c) => c.kind !== 3).length;
      const hot = q.chats.some((c) => c.kind === 2) ? ' waits' : q.chats.some((c) => c.kind === 1) ? ' busy' : '';
      const plate = el('div', `plate${hot}`);
      plate.dataset.project = q.key;
      plate.at = { x: q.x - q.w / 2, y: q.y - q.h / 2 };
      plate.box = { w: q.w, h: q.h };
      const head = el('button', 'project', q.name);
      head.dataset.project = q.key;
      head.title = `Go to ${q.name}`;
      head.at = { x: q.x - q.w / 2 + m.pad, y: q.y - q.h / 2 + m.head / 2 + 1 };
      head.span = [0, this.measure(q.name, 'quarter')];
      const count = el('span', 'count', String(live));
      count.title = `${live} live chat${live === 1 ? '' : 's'}`;
      count.at = { x: q.x + q.w / 2 - m.pad, y: head.at.y };
      count.right = true;
      const rows = [plate, head, count];
      const spots = rowsOf(q, this.font);
      for (const spot of spots) {
        this.spots.set(spot.chat.id, { x: spot.x, y: spot.y, q: q.key });
        const lamp = el('i', `lamp k${spot.chat.kind}${spot.chat.state === 'error' ? ' failed' : ''}`);
        lamp.at = { x: spot.x + (spot.named && q.mode === 'full' ? m.pad - 1 : 0), y: spot.y };
        lamp.dataset.chat = spot.chat.id;
        lamp.title = `${spot.chat.name} · ${spot.chat.state === 'error' ? 'stopped on an error' : STATE_WORDS[spot.chat.kind]}`;
        rows.push(lamp);
        if (!spot.named) continue;
        const name = el('button', `name k${spot.chat.kind}${spot.chat.state === 'error' ? ' failed' : ''}${spot.chat.id === this.held ? ' held' : ''}`, spot.chat.name);
        name.dataset.chat = spot.chat.id;
        name.title = lamp.title;
        this.names.set(spot.chat.id, name);
        this.flashName(name, spot.chat.id);
        rows.push(name);
        name.at = { x: spot.nameX + 1, y: spot.nameY ?? spot.y };
        name.span = [0, this.measure(spot.chat.name, 'chat') + 4];
        if (q.mode === 'full') {
          const age = el('em', `age k${spot.chat.kind}`);
          age.at = { x: q.x + q.w / 2 - m.pad, y: spot.y };
          age.right = true;
          this.ages.push({ node: age, id: spot.chat.id });
          rows.push(age);
        }
      }
      node.replaceChildren(...rows);
      node.at = q;
    }
    for (const node of keep.values()) node.remove();
    this.walls.replaceChildren(
      ...walls.map((wall) => {
        const label = el('span', `wall${wall.outer ? ' outer' : ''}`, wall.words);
        label.at = this.plaque(wall, frame, places);
        label.middle = true;
        return label;
      }),
    );
    this.drawPlan(frame);
    this.tick(now);
    this.shown();
    if (this.pending && this.spots.has(this.pending.chat)) {
      const { at, ...message } = this.pending;
      this.pending = null;
      if (performance.now() - at < 4000) this.send(message);
    }
  }

  // the small facts that move with the clock: each chat's idle time, and the instruments
  tick(now) {
    if (!this.layout) return;
    for (const { node, id } of this.ages ?? []) {
      const row = this.state.rows.get(id);
      if (!row) continue;
      const words = row.state === 'working' ? 'busy' : shortAge(idleFor(row, now));
      if (node.textContent !== words) node.textContent = words;
    }
    this.instruments.render(this.state, now, this.slots ?? {}, this.hidden, scaleOf(this.screen.w, this.screen.h));
  }

  // Where a rampart says its time: on the road where it crosses it, one under the other, so they read as one
  // scale; failing that, anywhere along the rampart clear of every plate.
  plaque(wall, frame, places) {
    const w = this.measure(wall.words, 'wall') + 18;
    const blocks = [...heartBlocks(frame), ...Object.entries(this.slots ?? {}).filter(([n]) => !this.hidden?.has(n)).map(([, s]) => s)];
    const clear = (p) =>
      !places.some((q) => Math.abs(p.x - q.x) < (q.w + w) / 2 + 4 && Math.abs(p.y - q.y) < q.h / 2 + 12) &&
      !blocks.some((b) => p.x + w / 2 > b.x && p.x - w / 2 < b.x + b.w && p.y > b.y - 8 && p.y < b.y + b.h + 8);
    for (const deg of [90, 82, 98, 74, 106, 66, 114, 270, 282, 258, 56, 124, 300, 240, 45, 135, 315, 225, 0, 180]) {
      const p = onWall(frame, wall.rho, (deg * Math.PI) / 180);
      if (p.x - w / 2 > this.free.x && p.x + w / 2 < this.free.x + this.free.w && p.y < this.free.y + this.free.h - 8 && clear(p)) return p;
    }
    return onWall(frame, wall.rho, Math.PI / 2);
  }

  // The flat keep that stands in when the graphics fail: the same plates and ramparts, and a drawn octagon.
  drawPlan(frame) {
    this.plan.replaceChildren();
    if (this.keep3) return;
    const c = el('i', 'flatkeep');
    c.innerHTML = flatKeepSvg(); // drawn here from fixed geometry: nothing of the fleet's goes into it
    c.at = { x: frame.heart.x, y: frame.heart.y };
    c.size = frame.heart.r * FLAT_WIDE;
    this.plan.append(c);
  }

  // Every name goes where the view now shows its light.
  moved() {
    const { k, x, y } = this.view;
    const f = this.free;
    const set = (node) => {
      if (!node.at) return;
      const sx = node.at.x * k + x;
      const sy = node.at.y * k + y;
      if (node.box) {
        const w = node.box.w * k;
        const h = node.box.h * k;
        node.style.width = `${w.toFixed(1)}px`;
        node.style.height = `${h.toFixed(1)}px`;
        node.style.transform = `translate(${sx.toFixed(1)}px, ${sy.toFixed(1)}px)`;
        return;
      }
      node.style.transform = `translate(${sx.toFixed(1)}px, ${sy.toFixed(1)}px) translate(${node.right ? '-100%' : node.middle ? '-50%' : '0px'}, ${node.top ? '0px' : '-50%'})`;
      // moved or zoomed past the view's edge, a name is left out rather than cut
      if (node.span) node.style.visibility = sx + node.span[0] < f.x || sx + node.span[1] > f.x + f.w - (this.cover ?? 0) || sy - 9 < f.y || sy + 9 > f.y + f.h ? 'hidden' : '';
    };
    for (const node of this.quarters.children) for (const child of node.children) set(child);
    for (const node of this.walls.children) set(node);
    for (const node of this.plan.children) {
      set(node);
      node.style.width = `${node.size * k}px`;
      node.style.height = `${(node.size * k * 1.9) / 2.6}px`;
      node.style.transform += ' translate(-50%, 0px)';
    }
    const c = this.layout?.frame.heart;
    if (c) {
      this.caption.at = { x: c.x, y: c.y + c.r * WORD_AT };
      this.caption.top = true;
      this.caption.middle = true;
      set(this.caption);
    }
  }

  select(chat) {
    this.held = chat;
    for (const [id, node] of this.names ?? []) node.classList.toggle('held', id === chat);
  }

  // Goes to a project: its plate takes the middle of the view, with every name on it.
  go(key) {
    this.focus = key;
    this.slid = 0; // the goal set here is no longer a slid one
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
    // never so close that a tall plate runs out of the view
    const k = Math.max(1, Math.min(Math.max(1.25, Math.min(1.9, (f.w * 0.55) / q.w, (f.h * 0.6) / q.h)), (f.w * 0.98) / q.w, (f.h * 0.98) / q.h));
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
      if (ev.button !== 0 || ev.target.closest?.('.gadgets')) return;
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
      if (k === 1) this.slid = 0;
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

  // the ground and the keep follow the view
  shown() {
    this.moved();
    if (!this.layout) return;
    const { view, screen, free } = this;
    const { frame, walls } = this.layout;
    this.ground.draw({ screen, free, view, frame, walls });
    const c = frame.heart;
    this.keep3?.place(c.x * view.k + view.x, c.y * view.k + view.y, c.r, view.k);
  }

  /** `away`: the engine does not answer, so nothing it said of the call still holds. */
  draw(dt, signal, now, away = false) {
    this.now = now;
    this.settle(now);
    const { view, goal } = this;
    const near = Math.abs(goal.k - view.k) < 0.002 && Math.abs(goal.x - view.x) < 0.3 && Math.abs(goal.y - view.y) < 0.3;
    if (view.k !== goal.k || view.x !== goal.x || view.y !== goal.y) {
      const a = near || this.calm ? 1 : 1 - Math.exp(-dt * GLIDE);
      this.view = { k: view.k + (goal.k - view.k) * a, x: view.x + (goal.x - view.x) * a, y: view.y + (goal.y - view.y) * a };
      this.shown();
    }
    this.sound(signal, away);
    this.links.draw(dt, this.screen, this.ends);
    this.keep3?.draw(dt);
  }

  // The keep carries the call: who speaks, how loud, and how much of its memory is in use.
  sound(signal, away) {
    const state = this.state;
    if (!state) return;
    const muted = Boolean(state.lanes?.muted) && !away;
    const awake = Boolean(state.call && state.call.end === null) && !muted && !away;
    const size = context(state);
    const share = state.usage && size ? Math.min(1, state.usage.window / size) : null;
    const who = signal.userLevel > signal.voiceLevel ? 'user' : 'voice';
    const spectrum = who === 'user' ? signal.user : signal.voice;
    const level = who === 'user' ? signal.userLevel : signal.voiceLevel;
    const mood = moodOf({ muted, awake, voice: signal.voiceLevel, user: signal.userLevel });
    // a breath between words does not shut the keep
    const t = performance.now();
    if (mood === 'citadel' || mood === 'you') this.spoke = { mood, t };
    const held = this.spoke && !muted && t - this.spoke.t < 700 ? this.spoke.mood : mood;
    this.keep3?.set({ mood: held, spectrum, level, share });
    const words = share === null ? '' : `memory ${Math.round(share * 100)}%`;
    this.gauge.classList.toggle('full', share > 0.8);
    if (this.gauge.textContent !== words) this.gauge.textContent = words;
    const said = away ? 'No engine' : { asleep: 'Asleep', dark: 'No call', awake: 'Listening', citadel: 'Citadel', you: 'You' }[held];
    if (this.caption.firstChild.textContent !== said) this.caption.firstChild.textContent = said;
    this.caption.dataset.mood = held;
    this.canvas.dataset.heart = muted ? 'muted' : awake ? 'awake' : 'dark';
    this.tags.dataset.mood = held;
  }
}

