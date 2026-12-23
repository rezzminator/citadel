// scene.js: the land as it stands this moment. It turns the fleet, the call and what happens into rectangles and
// lights (light.js works out how they shine), and it keeps what moves: a light on its way, stones that part.
//
//   the tower     the voice: its live sound is the blade of light in it; its stones part while it speaks, close while muted
//   a light above him, as loud as the engine hears him
//   a hall        a project; a name on its ledge is a chat, the strip under it its last two weeks, now at the left
//   a light that  goes down: an order, a question. One that climbs: a chat that finished, waits, stalled or ended.
//   travels       One from name to name: a chat that wrote to another.

import { Light, EARTH, AIR, LAMP, SKY, STONE, SPARK, SPARKS, STRIDE } from './light.js';
import { Flat } from './flat.js';
import { Ink } from './ink.js';
import { plan, zoom, route, between } from './plan.js';
import { standing } from './fleet.js';
import { along } from './history.js';
import { skyAt, hourOf } from './sky.js';
import { h, fill } from './dom.js';

const lin = (hex) => [1, 3, 5].map((i) => (parseInt(hex.slice(i, i + 2), 16) / 255) ** 2.2);
// each state's light: its colour, how strongly its strip shines, its standing lamp (height, strength)
const LOOK = {
  working: { color: lin('#ffc583'), strip: 1.5 },
  long: { color: lin('#ff9a45'), strip: 2.1 },
  waiting: { color: lin('#ff4a1c'), strip: 3.4, lamp: 18, shine: 11 },
  failed: { color: lin('#ff2f5a'), strip: 1.5, lamp: 16, shine: 5 },
  stalled: { color: lin('#ff2f5a'), strip: 0.9, lamp: 16, shine: 2.4 },
  done: { color: lin('#6ff0b8'), strip: 1.1, lamp: 9, shine: 3 },
  ended: { color: lin('#8c93a8'), strip: 0 },
  lost: { color: lin('#8c93a8'), strip: 0 },
  idle: { color: lin('#ffc583'), strip: 0 },
};
const GOLD = lin('#ffe2ba'), PALE = [1, 0.86, 0.66], HIS = [0.5, 0.72, 1];
const OPEN_AIR = [1, 0.97, 0.92], HALL = 0.1, WAY = 0.4; // the most light the air of a hall and of a way shows, so names stay readable and colours stay
const STONES = 7, BARS = 32;
const TRACE = 6, GLINT = 2.2; // seconds a way stays lit after a light passed, and a name after one reached it
const REST_MS = 100, STILL_MS = 2000; // between two frames when only lamps breathe, and when nothing does
const NEW_S = 60; // seconds within which the first message ever seen still counts as just written
const LOST_MS = 3000; // a graphics context gone this long is painted without
const AT_ONCE = 6; // lights travelling with shadows of their own

const NEWS = new Set(['waiting', 'failed', 'stalled', 'done', 'ended']);
const LOOKS_IN = new Set(['chat_read', 'chat_status', 'chat_search']);
const SPEAKS_TO = new Set(['chat_send', 'chat_new', 'chat_rename', 'watch']);
const ease = (k) => k * k * (3 - 2 * k);
const toward = (v, to, dt, seconds) => (Math.abs(to - v) < 0.002 ? to : v + (to - v) * (1 - Math.exp((-3 * dt) / seconds)));

export class Scene {
  // `places`: {read(), write(what)} keeps where everyone stands; `onLayout(plan, zoom)` hears where the words go,
  // `onScroll()` that the halls moved under them.
  constructor(canvas, seats, { calm = false, places = null, history, onPick, onLayout, onScroll }) {
    Object.assign(this, { canvas, box: seats, calm, places, history, onPick, onLayout, onScroll });
    this.kept = places?.read() ?? { order: [], seats: {}, columns: {} };
    this.chats = new Map(); // id -> the chat as fleet.js reads it
    this.halls = [];
    this.stood = new Map(); // project -> where its hall stands while it moves to its place
    this.looks = new Map(); // id -> the state it was last seen in, live
    this.motes = [];
    this.traces = [];
    this.glints = new Map(); // id -> {left, color}
    this.link = new Map(); // from + to -> when the last message was
    this.plane = null; // the look over the whole fleet: how far down it is, 0 to 1
    this.parted = 0;
    this.shut = 0; // the tower closes while he is muted
    this.him = 0;
    this.pointer = null;
    this.held = null;
    this.sheet = null; // a panel's box: the light falls around it
    this.record = null; // {bars, cursor}: the days on record, drawn in the bedrock
    this.u = 1;
    this.time = 0;
    this.drawn = -Infinity;
    this.stale = true;
    this.list = new Float32Array(2000 * STRIDE);
    this.begin();
    this.box.addEventListener('scroll', () => {
      this.stale = this.wet = true;
      this.onScroll();
    }, { passive: true });
    addEventListener('pointermove', (ev) => {
      this.pointer = { x: ev.clientX / this.u, y: ev.clientY / this.u, at: performance.now() };
    }, { passive: true });
    document.documentElement.addEventListener('pointerleave', () => (this.pointer = null));
  }

  begin() {
    const flat = (why) => {
      console.warn('the light cannot be worked out here, so the page is painted plainly:', why);
      this.flatten();
    };
    try {
      this.light = new Light(this.canvas);
      this.ink = new Ink();
    } catch (err) {
      return flat(err);
    }
    this.canvas.addEventListener('webglcontextlost', (ev) => {
      if (this.flat) return;
      ev.preventDefault();
      this.light = null;
      setTimeout(() => this.light ?? flat('its context was lost and did not come back'), LOST_MS);
    });
    this.canvas.addEventListener('webglcontextrestored', () => {
      if (this.flat) return;
      try {
        this.light = new Light(this.canvas);
        this.size();
      } catch (err) {
        flat(err);
      }
    });
  }

  /** The same land without the light. */
  flatten() {
    const plain = this.canvas.cloneNode();
    this.canvas.replaceWith(plain);
    this.canvas = plain;
    this.light = new Flat(plain);
    this.ink = new Ink(true);
    this.flat = true;
    if (this.width) this.size();
  }

  resize(width, height) {
    Object.assign(this, { width, height });
    this.u = zoom(width, height, this.halls, this.kept.columns);
    this.stood.clear();
    this.size();
    this.place();
  }

  size() {
    const { width, height, u } = this, dpr = devicePixelRatio * u;
    this.light?.resize(width / u, height / u, dpr); // none while its context is lost
    this.ink.resize(width / u, height / u, dpr);
    this.stale = this.wet = true;
  }

  // -- who stands where --

  /** The chats of this moment, as fleet.js reads them. A project and a chat keep their place while others come and go. */
  cast(chats) {
    const by = Map.groupBy(chats, (c) => c.project), kept = this.kept, seats = {};
    const known = new Set(kept.order);
    const fresh = [...by.keys()].filter((p) => !known.has(p)).sort((a, b) => by.get(b).length - by.get(a).length || a.localeCompare(b));
    const order = [...kept.order, ...fresh].filter((p) => by.has(p) || this.past);
    for (const p of order) {
      const here = new Set((by.get(p) ?? []).map((c) => c.id)), row = (kept.seats[p] ?? []).map((id) => (here.has(id) ? id : null));
      const placed = new Set(row);
      // a newcomer takes an empty seat, else a new one; those with something to say stand first the first time
      const press = (c) => (c.look === 'idle' ? 1 : c.look === 'ended' || c.look === 'lost' ? 2 : 0);
      for (const c of (by.get(p) ?? []).filter((one) => !placed.has(one.id)).sort((a, b) => press(a) - press(b) || a.name.localeCompare(b.name))) {
        const free = row.indexOf(null);
        if (free < 0) row.push(c.id);
        else row[free] = c.id;
      }
      while (row.length && row.at(-1) === null) row.pop();
      seats[p] = row;
    }
    const says = JSON.stringify(chats.map((c) => [c.id, c.name, c.look, c.says, c.long]));
    this.chats = new Map(chats.map((c) => [c.id, c]));
    const halls = order.filter((p) => seats[p].length).map((project) => ({ project, chats: seats[project] }));
    const moved = JSON.stringify(halls) !== JSON.stringify(this.halls);
    if (moved) {
      this.halls = halls;
      if (!this.past) Object.assign(this.kept, { order, seats: { ...kept.seats, ...seats } });
      this.place();
    }
    if (moved || says !== this.says) {
      this.says = says;
      this.wet = this.stale = true;
      this.name();
    }
  }

  place() {
    if (!this.width) return;
    let p = this.lay();
    if (p.tall > p.deep && this.u > 1) {
      this.u = zoom(this.width, this.height, this.halls, this.kept.columns);
      this.size();
      p = this.lay();
    }
    this.plan = p;
    if (!this.past) {
      this.kept.columns = p.columns;
      this.places?.write(this.kept);
    }
    this.onLayout(p, this.u);
    this.name();
    this.wet = this.stale = true;
  }

  lay() {
    return plan({ width: this.width / this.u, height: this.height / this.u, halls: this.halls, kept: this.kept.columns });
  }

  /** A button over every seat: what a click, a key and a screen reader find. */
  name() {
    const p = this.plan;
    if (!p) return;
    const was = new Map([...this.box.querySelectorAll('button')].map((el) => [el.dataset.chat, el]));
    const kids = [];
    for (const hall of p.halls) for (const seat of p.seats.values()) {
      const c = seat.hall === hall ? this.chats.get(seat.id) : null;
      if (!c) continue;
      const el = was.get(c.id) ?? h('button', { 'data-chat': c.id, onclick: () => this.onPick(c.id) });
      const say = `${c.name}, ${c.project}: ${{ working: 'working, ', idle: 'at rest, ' }[c.look] ?? ''}${c.says}`;
      if (el.title !== c.name) el.title = c.name;
      if (el.getAttribute('aria-label') !== say) el.setAttribute('aria-label', say);
      el.setAttribute('aria-pressed', String(c.id === this.held));
      el.style.cssText = `left:${seat.x - 8}px;top:${seat.y - p.ground}px;width:${seat.w + 16}px;height:${seat.h}px`;
      kids.push(el);
    }
    this.end ??= h('i'); // it holds the box as tall as the halls reach
    this.end.style.top = `${p.tall + 12}px`;
    if (kids.length + 1 !== this.box.children.length || kids.some((el, i) => this.box.children[i] !== el)) {
      const at = document.activeElement;
      fill(this.box, kids, this.end);
      if (kids.includes(at)) at.focus({ preventScroll: true }); // whoever comes or goes, his place in the list stays
    }
  }

  /** The seat of a chat where it is drawn now, or null. */
  seat(id) {
    const s = this.plan?.seats.get(id);
    if (!s || !this.chats.has(id)) return null;
    const at = this.stood.get(s.hall.project) ?? s.hall, dx = at.x - s.hall.x, dy = at.y - s.hall.y - this.scroll;
    return { ...s, x: s.x + dx, y: s.y + dy, hall: { ...s.hall, x: at.x, y: at.y - this.scroll, w: at.w, h: at.h } };
  }

  get scroll() {
    return this.box.scrollTop;
  }

  /** The chats that stand below what the stage shows. */
  below() {
    const { plan: p } = this;
    return p ? [...p.seats.values()].filter((s) => s.y + s.h / 2 - this.scroll > p.height - p.bed && this.chats.has(s.id)).map((s) => this.chats.get(s.id)) : [];
  }

  /** Where a chat stands from left (-1) to right (1), for its bell. */
  pan(id) {
    const s = this.plan?.seats.get(id);
    return s ? ((s.x + s.w / 2) / this.plan.width) * 2 - 1 : 0;
  }

  select(id) {
    this.held = id;
    this.wet = this.stale = true;
    this.name();
    const s = id && this.plan?.seats.get(id);
    if (!s) return;
    const y = s.y - this.plan.ground;
    if (y < this.scroll || y + s.h > this.scroll + this.plan.deep) this.box.scrollTo({ top: y - this.plan.deep / 2, behavior: this.calm ? 'auto' : 'smooth' });
  }

  // -- what happens --

  /** An event as it happens: which light it sends, and where. `links`: who wrote to whom, as it stands after it. */
  handle(ev, state, live, links) {
    this.stale = true;
    if (ev.kind === 'reset') {
      this.motes = [];
      this.traces = [];
      this.plane = null;
      this.looks = new Map([...state.rows].map(([id, row]) => [id, standing(row.state, row.seen)]));
      this.link = new Map();
      this.join(links);
      return;
    }
    if (ev.kind === 'fleet.snapshot') this.looks = new Map(ev.chats.map((row) => [row.id, standing(row.state, row.seen)]));
    if (ev.kind === 'chat.renamed') {
      for (const seats of Object.values(this.kept.seats)) if (seats.includes(ev.chat)) seats[seats.indexOf(ev.chat)] = ev.now;
      for (const held of [this.looks, this.glints]) if (held.has(ev.chat)) held.set(ev.now, held.get(ev.chat));
    }
    if (ev.kind === 'fleet.change') {
      const was = this.looks.get(ev.chat), now = ev.row ? standing(ev.row.state, ev.row.seen) : null;
      if (now) this.looks.set(ev.chat, now);
      else this.looks.delete(ev.chat);
      if (live && was && now && was !== now) {
        if (NEWS.has(now)) this.send({ chat: ev.chat, up: true, color: LOOK[now].color });
        else if (was === 'working' && now === 'idle') this.send({ chat: ev.chat, up: true, color: GOLD, soft: true });
        else if (now === 'working') this.glint(ev.chat, GOLD);
      }
    }
    if (ev.kind === 'fleet.links') {
      // a pair that never wrote before counts from the last message of all; with none before it, an hour-old one is no news
      const was = this.link, newest = was.size ? Math.max(...was.values()) : ev.t - NEW_S;
      this.join(ev.links);
      const wrote = new Map(ev.links.map((l) => [`${l.from} ${l.to}`, l]));
      for (const [key, { from, to }] of wrote) if (live && this.link.get(key) > (was.get(key) ?? newest) && from !== to && from !== 'citadel' && to !== 'citadel') this.send({ chat: to, from, color: GOLD, soft: true });
    }
    if (!live) return;
    if (ev.kind === 'deed.start') {
      if (ev.tool === 'fleet') this.plane = 0;
      else if (ev.chat && LOOKS_IN.has(ev.tool)) this.send({ chat: ev.chat, color: HIS, back: true, soft: true });
      else if (ev.chat && SPEAKS_TO.has(ev.tool)) this.send({ chat: ev.chat, color: GOLD });
    }
  }

  // When each pair last wrote: a pair has a link for every kind of message, the newest counts.
  join(links) {
    this.link = new Map(this.link);
    for (const { from, to, last } of links) this.link.set(`${from} ${to}`, Math.max(last, this.link.get(`${from} ${to}`) ?? 0));
  }

  send(mote) {
    if (this.past || document.hidden) return;
    if (this.calm) return this.glint(mote.chat, mote.color);
    if (this.motes.length < 24) this.motes.push({ ...mote, way: 0, came: 0 });
  }

  glint(id, color) {
    this.glints.set(id, { left: GLINT, color });
  }

  /** The way a light takes now: its corners, and their distances from the start. */
  way(m) {
    const to = this.seat(m.chat), from = m.from && this.seat(m.from);
    if (!to || (m.from && !from)) return null;
    const p = { ...this.plan }, top = p.ground + 14, foot = p.height - p.bed - 6;
    const clip = ([x, y], i, all) => (y > p.ground && i > 0 ? [x, Math.min(foot, Math.max(all.length > 4 && i < 3 ? y : top, y))] : [x, y]);
    let points = (from ? between(p, from, to) : route(p, to)).map(clip);
    if (m.up) points = points.toReversed();
    const far = [0];
    for (let i = 1; i < points.length; i += 1) far.push(far[i - 1] + Math.hypot(points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1]));
    return { points, far };
  }

  static along({ points, far }, d) {
    // the mean of three points on the way rounds its corners off
    const one = (at) => {
      const s = Math.min(Math.max(at, 0), far.at(-1)), i = Math.max(1, far.findIndex((f) => f >= s)), k = (s - far[i - 1]) / Math.max(1e-3, far[i] - far[i - 1]);
      return points[i - 1].map((v, c) => v + (points[i][c] - v) * k);
    };
    const [a, b, c] = [one(d - 16), one(d), one(d + 16)];
    return [(a[0] + b[0] + c[0]) / 3, (a[1] + b[1] + c[1]) / 3];
  }

  /** Moves everything on by `dt` seconds; whether anything moves at all. */
  move(dt, view) {
    let busy = false;
    for (const m of this.motes) {
      const way = this.way(m);
      if (!way) {
        m.done = true;
        continue;
      }
      const long = way.far.at(-1), seconds = m.up ? Math.min(7, Math.max(4, long / 190)) : Math.min(5, Math.max(2.4, long / 280));
      m.way += dt / seconds;
      const k = m.back && m.way > 1 ? Math.max(0, 1 - Math.max(0, m.way - 1.35)) : Math.min(1, m.way);
      m.at = Scene.along(way, ease(k) * long);
      if (!m.came && m.way >= 1) {
        m.came = 1;
        if (m.up) this.flare = { left: 1.6, color: m.color };
        else this.glint(m.chat, m.color);
      }
      if (m.up && m.way < dt / seconds * 1.5) this.glint(m.chat, m.color);
      if (m.way >= (m.back ? 2.35 : 1)) {
        m.done = true;
        this.traces.push({ ...m, left: TRACE });
      }
      busy = true;
    }
    this.motes = this.motes.filter((m) => !m.done);
    for (const held of [this.traces, [...this.glints.values()], this.flare ? [this.flare] : []]) for (const one of held) {
      one.left -= dt;
      busy = true;
    }
    this.traces = this.traces.filter((one) => one.left > 0);
    for (const [id, one] of this.glints) if (one.left <= 0) this.glints.delete(id);
    if (this.flare?.left <= 0) this.flare = null;
    if (this.plane !== null) {
      this.plane = this.calm || this.plane > 1 ? null : this.plane + dt / 3.6;
      busy = true;
    }
    const part = view.speaking && !view.muted ? 1 : 0, him = view.muted || view.away ? 0 : view.signal.userLevel;
    if (part !== this.parted || view.signal.voiceLevel > 0.02) busy = true;
    this.parted = this.calm ? part : toward(this.parted, part, dt, part ? 0.9 : 1.6);
    const shut = view.muted ? 1 : 0;
    if (shut !== this.shut) busy = true;
    this.shut = this.calm ? shut : toward(this.shut, shut, dt, 1.2);
    this.him = toward(this.him, him < 0.03 ? 0 : him, dt, 0.25);
    if (this.him > 0.01) busy = true;
    const first = this.stood.size === 0;
    for (const hall of this.plan.halls) {
      const at = this.stood.get(hall.project);
      if (!at) this.stood.set(hall.project, this.calm || first ? { ...hall } : { ...hall, h: 0 });
      else if (['x', 'y', 'w', 'h'].some((k) => at[k] !== hall[k])) {
        for (const k of ['x', 'y', 'w', 'h']) at[k] = this.calm ? hall[k] : Math.abs(hall[k] - at[k]) < 0.3 ? hall[k] : toward(at[k], hall[k], dt, 0.8);
        busy = this.wet = true;
      }
    }
    if (this.stood.size > this.plan.halls.length) for (const project of this.stood.keys()) if (!this.plan.halls.some((one) => one.project === project)) this.stood.delete(project);
    if (this.pointer && performance.now() - this.pointer.at < 400) busy = true;
    return busy;
  }

  // -- the picture --

  put(x, y, w, h, c, round, kind, level = 1) {
    if (this.n * STRIDE + STRIDE > this.list.length) {
      const more = new Float32Array(this.list.length * 2);
      more.set(this.list);
      this.list = more;
    }
    this.list.set([x, y, w, h, c[0], c[1], c[2], round, kind, level], this.n * STRIDE);
    this.n += 1;
  }

  /** One frame when one is due. `view`: {signal, now, muted, open, connecting, speaking, working, away}. */
  draw(dt, view) {
    if (!this.plan || !this.light) return false;
    this.time += dt;
    const at = performance.now(), busy = this.move(dt, view);
    const lamps = !this.calm && !this.past && this.plan.halls.length > 0;
    if (!busy && !this.stale && at - this.drawn < (lamps ? REST_MS : STILL_MS)) return false;
    this.drawn = at;
    this.stale = false;
    this.build(view);
    const ink = this.wet ? this.write() : null;
    this.wet = false;
    this.light.frame(this.list, this.n, { ...skyAt(hourOf(view.now)), ground: this.plan.ground }, this.sparks, ink);
    return busy;
  }

  write() {
    const p = this.plan, seats = [];
    for (const id of p.seats.keys()) {
      const s = this.seat(id);
      if (s) seats.push({ ...s, chat: this.chats.get(id) });
    }
    return this.ink.write(p.halls.map((one) => ({ ...(this.stood.get(one.project) ?? one), project: one.project, y: (this.stood.get(one.project) ?? one).y - this.scroll })), seats, { top: p.ground + 10, foot: p.height - p.bed, held: this.held, sheet: this.sheet });
  }

  build(view) {
    const p = this.plan, { width: W, height: H, ground, crown, axis, tower } = p, foot = H - p.bed, top = ground + 10;
    const calm = this.calm, t = this.time, black = [0, 0, 0];
    this.n = 0;
    const sparks = (this.sparks = []);
    const within = (x, y, w, h, c, round, kind, level) => {
      const a = Math.max(y, top), b = Math.min(y + h, foot);
      if (b > a) this.put(x, a, w, b - a, c, round, kind, level);
    };

    this.put(-50, -50, W + 100, H + 100, black, 0, SKY);
    this.put(-400, ground, W + 800, H + 400, black, 0, EARTH);
    for (const r of p.terraces) this.put(r.x, r.y, r.w, r.h + 4, black, 0, EARTH);

    // the tower: two piers of stones that part while the voice speaks
    const open = ease(this.parted), gap = 1 + 9 * open, part = 14 * open - (tower.slit / 2 - 0.8) * ease(this.shut), stone = (tower.h - gap * (STONES - 1)) / STONES;
    for (let i = 0; i < STONES; i += 1) for (const s of [0, 1]) this.put(s ? tower.x + tower.w - tower.pier + part : tower.x - part, tower.y + i * (stone + gap), tower.pier, stone, [0.012, 0.011, 0.011], 1, STONE);

    // the ways: shaft, concourse, and the funnel under the tower
    for (const w of p.wells) this.put(w.x, w.y - 2, w.w, Math.min(foot, Math.max(w.y + 20, w.foot - this.scroll)) - w.y + 2, OPEN_AIR, 0, AIR, WAY);
    const deep = ground - crown + 12, steps = Math.ceil(deep / 2);
    for (let i = 0; i < steps; i += 1) {
      const half = tower.slit / 2 + (p.wells[0].w / 2 - tower.slit / 2) * ease(i / (steps - 1));
      this.put(axis - half, crown - 1 + (i * deep) / steps, half * 2, deep / steps + 0.5, OPEN_AIR, 0, AIR, WAY);
    }
    if (p.concourse) this.put(p.concourse.x, p.concourse.y, p.concourse.w, p.concourse.h, OPEN_AIR, 0, AIR, WAY);
    for (const hall of p.halls) {
      const at = this.stood.get(hall.project) ?? hall, y = at.y - this.scroll;
      within(at.x, y, at.w, at.h, OPEN_AIR, 2, AIR, HALL);
      within(hall.door.x - 2, y + 6, hall.door.w + 4, Math.min(hall.door.h, Math.max(0, at.h - 6)), OPEN_AIR, 0, AIR, WAY);
    }

    // the voice, live: its spectrum stands along the blade, low notes at the foot
    const blade = { y: tower.y + 6, h: tower.h - 12 }, level = (i) => (view.muted ? 0 : (view.signal.voice[i * 2] + view.signal.voice[i * 2 + 1]) / 510);
    const groups = new Float32Array(8);
    if (open > 0.01) for (let i = 0; i < BARS; i += 1) {
      const v = Math.min(1, level(i) * 1.5) ** 1.2;
      groups[i >> 2] += v / 4;
      this.put(axis - 1 - 9 * v, blade.y + blade.h * (1 - (i + 1) / BARS), 2 + 18 * v, blade.h / BARS - 1.5, PALE, 0, SPARK, (1 + 4 * v) * open);
    }
    groups.forEach((v, i) => v > 0.01 && sparks.push({ x: axis, y: blade.y + blade.h * (1 - (i + 0.5) / 8), r: 5, color: [1, 0.8, 0.54].map((c) => c * Math.min(0.75, v) * 200 * open) }));
    // between its words: a line of light while a call is open, an ember at the foot while it only waits for its name
    if (!view.away) {
      const wait = view.connecting && !calm ? 0.45 + 0.35 * Math.sin(t * 3) : 1;
      if (view.open && !view.muted) this.put(axis - 0.8, blade.y, 1.6, blade.h, PALE, 0, LAMP, 1.5 * wait * (1 - open));
      const work = view.working && !calm ? 1 + 0.6 * Math.sin(t * 5) : 1, flare = this.flare ? this.flare.left / 1.6 : 0;
      const c = flare > 0 ? PALE.map((v, k) => v * 0.45 * (1 - flare) + this.flare.color[k] * flare) : lin('#ffb070');
      this.put(axis - 2, tower.y + tower.h - 8, 4, 6, c, 2, LAMP, (view.muted && !calm ? 5 + 1.2 * Math.sin(t * 0.9) : 6) * work + 20 * flare);
    }
    if (this.him > 0.01) {
      const v = Math.min(1, this.him * 1.6), r = 4 + 5 * v, y = Math.max(16, tower.y - 26);
      this.put(axis - r, y - r, r * 2, r * 2, HIS, r, SPARK, 3 + 6 * v);
      sparks.push({ x: axis, y, r: 7, color: HIS.map((c) => c * 13 * v) });
    }

    this.seats(within, view);
    this.lights(sparks);
    this.bedrock(view);
    if (this.sheet) this.put(this.sheet.x, this.sheet.y, this.sheet.w, this.sheet.h, black, 6, EARTH); // a slab of the same earth, lit at its edges
    if (this.pointer && this.pointer.y > ground && this.pointer.y < foot && !this.flat) sparks.push({ x: this.pointer.x, y: this.pointer.y, r: 7, color: lin('#ffd9a8').map((c) => c * 4) });
    if (sparks.length > SPARKS) sparks.length = SPARKS;
  }

  // every chat: its ledge, the strip of its days, and the lamp of one that wants him
  seats(within, view) {
    const t = this.time, seen = this.calm || this.past;
    let i = 0;
    for (const id of this.plan.seats.keys()) {
      const s = this.seat(id), c = this.chats.get(id);
      i += 1;
      if (!s) continue;
      const strip = s.y + s.h - 8;
      within(s.x, strip + 2.5, s.w, 1.5, [0, 0, 0], 0, STONE, 1);
      const glint = this.glints.get(id), bright = glint ? glint.left / GLINT : 0;
      const look = LOOK[c.long ? 'long' : c.look], breath = seen ? 1 : 1 + 0.12 * Math.sin((t * 2 * Math.PI) / 5 + i * 2.4);
      // what it does now, as long as it has lasted; then the days before
      const now = look.strip ? Math.max(3, along(c.time ?? 0) * s.w) : 0;
      if (now) within(s.x, strip, now - 0.8, 2.5, look.color, 0, LAMP, look.strip * breath * Math.min(1, 70 / now) ** 0.6);
      for (const one of this.history.pieces(id, view.now, s.w)) {
        const from = Math.max(one.x, now), own = LOOK[one.look];
        if (one.x + one.w > now) within(s.x + from, strip, Math.max(1.1, one.x + one.w - from - 0.7), 2.5, own.color, 0, LAMP, Math.min(own.strip, 2) * (0.17 * Math.exp(-(from / s.w) * 3) + 0.035));
      }
      if (look.lamp) {
        const beat = seen || c.look === 'done' ? 1 : c.look === 'waiting' ? 0.8 + 0.2 * Math.sin(t * 1.9 + i) : c.look === 'failed' && Math.sin(t * 7 + i) * Math.sin(t * 2.3) > 0.86 ? 0.25 : 1;
        const broken = c.look === 'failed' || c.look === 'stalled' ? 3 : 1, y = strip - 3 - look.lamp;
        for (let b = 0; b < broken; b += 1) within(s.x, y + (b * (look.lamp + 1.5)) / broken, 4, look.lamp / broken - (broken > 1 ? 1.5 : 0), look.color, 1, LAMP, look.shine * beat);
      }
      if (bright > 0) within(s.x, strip - 0.5, s.w, 3, glint.color, 0, LAMP, 2.6 * bright * bright);
      if (id === this.held) within(s.x - 9, s.y + 6, 2.5, s.h - 10, GOLD, 1, LAMP, 4);
    }
  }

  // what travels, and the ways it leaves lit behind it
  lights(sparks) {
    const line = (way, color, strength, from = 0, to = 1) => {
      const { points, far } = way, long = far.at(-1);
      for (let i = 1; i < points.length; i += 1) {
        const a = Math.max(far[i - 1], from * long), b = Math.min(far[i], to * long);
        if (b <= a) continue;
        const at = (d) => points[i - 1].map((v, c) => v + (points[i][c] - v) * ((d - far[i - 1]) / Math.max(1e-3, far[i] - far[i - 1])));
        const [x0, y0] = at(a), [x1, y1] = at(b);
        this.put(Math.min(x0, x1) - 0.6, Math.min(y0, y1) - 0.6, Math.abs(x1 - x0) + 1.2, Math.abs(y1 - y0) + 1.2, color, 0, SPARK, strength);
      }
    };
    const held = this.held && this.way({ chat: this.held });
    if (held) line(held, GOLD, 0.05);
    for (const one of this.traces) {
      const way = this.way(one);
      if (way) line(way, one.color, 0.16 * (one.left / TRACE) ** 1.5);
    }
    for (const [i, m] of this.motes.entries()) {
      if (!m.at) continue;
      const way = this.way(m), [x, y] = m.at, soft = m.soft ? 0.6 : 1;
      if (way) line(way, m.color, 0.12, 0, m.back && m.way > 1 ? 1 : ease(Math.min(1, m.way)));
      this.put(x - 3.5, y - 3.5, 7, 7, m.color, 3.5, SPARK, 9 * soft);
      if (i < AT_ONCE) sparks.push({ x, y, r: 6, color: m.color.map((c) => c * 13 * soft) });
    }
    if (this.plane !== null) {
      const p = this.plan, y = p.ground + 10 + (p.height - p.bed - p.ground - 10) * ease(Math.min(1, this.plane));
      for (const hall of p.halls) if (y > hall.y - this.scroll && y < hall.y - this.scroll + hall.h) this.put(hall.x, y, hall.w, 1.6, HIS, 0, LAMP, 2.2);
    }
  }

  // the bedrock: how many chats worked, through all the days on record; the lit bar is the moment on show
  bedrock() {
    const rec = this.record;
    if (!rec?.bars) return;
    const p = this.plan, floor = p.height - 34, most = Math.max(4, ...rec.bars), step = rec.w / rec.bars.length;
    this.put(rec.x - 10, p.height - p.bed + 8, rec.w + 20, floor - (p.height - p.bed) - 6, OPEN_AIR, 2, AIR, HALL);
    const here = rec.cursor === null ? rec.bars.length - 1 : Math.min(rec.bars.length - 1, Math.floor(rec.cursor * rec.bars.length));
    rec.bars.forEach((v, i) => {
      if (v <= 0.02) return;
      const tall = 2 + (v / most) * 28, past = i <= here;
      this.put(rec.x + i * step, floor - tall, Math.max(1, step - 1), tall, LOOK.working.color, 0, LAMP, i === here ? 4 : past ? 0.32 : 0.05);
    });
    if (rec.cursor !== null) this.put(rec.x + rec.cursor * rec.w - 0.8, p.height - p.bed + 9, 1.6, floor - (p.height - p.bed) - 10, HIS, 0, LAMP, 5);
  }
}
