// The view: the citadel on its crag, the black sea far below it, an island for every project and a house for every chat.
// The pictures are paintings (art/spire.py); realm.js says where things stand, paint.js lays them down. Without graphics
// the same names stand on the dark, each with a small mark for its state.

import upUrl from './spire/up.webp';
import wideUrl from './spire/wide.webp';
import isle1Url from './spire/isle1.webp';
import isle2Url from './spire/isle2.webp';
import isle3Url from './spire/isle3.webp';
import housesUrl from './spire/houses.webp';
import cloud0Url from './spire/cloud0.webp';
import cloud1Url from './spire/cloud1.webp';
import cloud2Url from './spire/cloud2.webp';
import boltsUrl from './spire/bolts.webp';
import { called, h } from './dom.js';
import { Blank, Painter } from './paint.js';
import { BREAKS, WORLDS, along, arrange, coastWays, idleFor, keptOf, lostOf, lot, messageOf, moodOf, newsOf, placesOf, sceneOf, seaOf, shortAge, wayTo } from './realm.js';
import { heeded } from './store.js';

const PAINTINGS = { up: upUrl, wide: wideUrl };

// The islands' own geometry in picture px (1536 x 1024): the feet of their rows, the middle and the width of their terraces.
const ISLES = {
  1: { feet: [470], mid: 765, span: 1210, cut: 930 },
  2: { feet: [335, 640], mid: 745, span: 1210, cut: 930 },
  3: { feet: [240, 405, 620], mid: 790, span: 1270, cut: 900 },
};

// the living buildings in the sheet, tall and broad mixed; the four ruins
const LIVING = [0, 4, 3, 1, 5, 7, 2, 6];
const TALL = [0.945, 0.852, 0.914, 0.934, 0.82, 0.922, 0.895, 0.902, 0.934, 0.902, 0.887, 0.91]; // a building's height in its cell of the sheet
const RUINS = [8, 9, 10, 11];

const WORDS = { working: '', waits: 'waits for you', fresh: 'finished', idle: '', stalled: 'stalled', ended: 'ended' };
const LIGHT = { working: [1, 0.72, 0.36], waits: [1, 0.78, 0.38], fresh: [0.46, 0.95, 0.92], stalled: [1, 0.24, 0.16], ended: [0.6, 0.62, 0.75], idle: [0.86, 0.72, 1], order: [0.92, 0.80, 1] };
const WAY_TINT = [0.76, 0.46, 1];

const FLIGHT = 7.4; // seconds a light takes between a house and the citadel
const APART = 1.1; // seconds between two that set out together
const MOVE = 3; // seconds the islands take to make room when a project comes or goes
const LINGER = 3.2; // seconds a name stays at the crown once its light is in

const ASIDE = [[0, 16], [0.05, 13], [0.10, 9], [0.14, 7.5]]; // [share of the painting off the edge, px between two ways]
const TELLING = { 'chat.told': ['tells you', 'fresh'], 'chat.answered': ['has answered', 'fresh'], 'chat.halted': ['has ended', 'ended'] };
const PATIENCE = 20; // seconds a light waits for its chat to get a house before it leaves without one

// a text's width at 1 px of the names' own type
const pen = document.createElement('canvas').getContext('2d');
const known = new Map();
const measure = (text) => {
  if (!known.has(text)) {
    if (known.size > 4000) known.clear();
    pen.font = "600 100px 'Avenir Next Condensed', 'Avenir Next', 'Helvetica Neue', sans-serif";
    known.set(text, pen.measureText(text).width / 100);
  }
  return known.get(text);
};

export class Spire {
  constructor(canvas, tags, { calm = false, places = null, onFault = () => {}, onPick = () => {} } = {}) {
    Object.assign(this, { canvas, tags, calm, onFault, places, state: null, screen: { w: 0, h: 0 }, clock: 0, spent: 0, pulse: 0, voice: 0, born: new Map(), was: new Map(), heralds: [], queue: [], ways: new Map(), seats: new Map(), hits: new Map(), homes: new Map(), lost: new Set(), dirty: true, nextBolt: 24, bolt: null, told: new Map(), held: null });
    this.names = h('div', { class: 'names' });
    this.flying = h('div', { class: 'flying' });
    this.word = h('p', { class: 'word', hidden: true });
    tags.replaceChildren(this.names, this.word, this.flying);
    this.painter = new Blank();
    try {
      this.painter = new Painter(canvas);
      canvas.addEventListener('webglcontextlost', () => this.bare('The graphics stopped. Reload the page to bring the citadel back; every chat and control still works.'));
      this.pictures();
    } catch (err) {
      console.warn('the painting could not start:', err);
      this.bare(`This browser cannot show the painting (${err.message}). Every chat and control still works.`);
    }
    const at = (ev) => ev.target.closest?.('[data-chat]')?.dataset.chat;
    this.names.addEventListener('click', (ev) => at(ev) && onPick(at(ev)));
    this.names.addEventListener('keydown', (ev) => {
      if ((ev.key !== 'Enter' && ev.key !== ' ') || !at(ev)) return;
      ev.preventDefault();
      ev.stopPropagation();
      onPick(at(ev));
    });
    canvas.addEventListener('click', (ev) => onPick(this.under(ev.clientX, ev.clientY)));
    canvas.addEventListener('pointermove', (ev) => (canvas.style.cursor = this.under(ev.clientX, ev.clientY) ? 'pointer' : ''));
  }

  // Without graphics: names and marks alone.
  bare(words) {
    this.painter = new Blank();
    this.ready = true;
    document.body.classList.add('painted', 'bare');
    this.dirty = true;
    this.onFault(words);
  }

  // the chat whose house stands under a point
  under(x, y) {
    const half = 34 * (this.s ?? 1);
    for (const [id, o] of this.homes) if (Math.abs(x - o.x) < half && y < o.y + 4 && y > o.y - 80 * this.s) return id;
    return null;
  }

  async pictures() {
    const p = this.painter;
    try {
      await Promise.all([this.need(sceneOf(innerWidth, innerHeight).world), p.load('isle1', isle1Url), p.load('isle2', isle2Url), p.load('isle3', isle3Url), p.load('houses', housesUrl), p.load('cloud0', cloud0Url), p.load('cloud1', cloud1Url), p.load('cloud2', cloud2Url), p.load('bolts', boltsUrl)]);
      this.ready = true;
      document.body.classList.add('painted');
    } catch (err) {
      this.unpainted(err);
    }
  }

  unpainted(err) {
    console.warn('a painting could not be loaded:', err);
    this.bare('The painting could not be loaded. Every chat and control still works; reload the page to try again.');
  }

  need(name) {
    this.asked ??= new Map();
    if (!this.asked.has(name)) this.asked.set(name, this.painter.load(name, PAINTINGS[name]));
    return this.asked.get(name);
  }

  resize(w, hh) {
    if ((w === this.screen.w && hh === this.screen.h) || w < 160 || hh < 160) return; // a window being folded away has no room to place anybody
    this.screen = { w, h: hh };
    this.aside = 0;
    this.realm = null; // a new window: everybody finds a place anew
    this.seats.clear();
    this.dirty = true;
    const { world } = sceneOf(w, hh);
    this.world = this.painter.has(world) ? world : null; // nothing is drawn until its painting is here
    if (!this.world) this.need(world).then(() => this.painter.has(sceneOf(this.screen.w, this.screen.h).world) && (this.world = sceneOf(this.screen.w, this.screen.h).world), (err) => this.unpainted(err));
  }

  handle(ev, state, isLive) {
    this.state = state;
    if (ev.kind === 'reset' || ev.kind === 'fleet.snapshot' || ev.kind === 'chat.renamed') this.dirty = true;
    if (ev.kind === 'fleet.change') {
      // a turn begun or ended moves nobody: its house and its words change where they stand
      const home = this.homes.get(ev.chat);
      const was = home?.row;
      if (!ev.row || !home || was.name !== ev.row.name || was.project !== ev.row.project) this.dirty = true;
      else {
        home.row = home.of.row = ev.row;
        this.write(ev.chat, this.now ?? ev.t);
      }
    }
    if (ev.kind === 'chat.renamed') {
      for (const kept of [this.was, this.born, this.told, this.hits]) if (kept.has(ev.chat)) {
        kept.set(ev.now, kept.get(ev.chat));
        kept.delete(ev.chat);
      }
      for (const one of [...this.queue, ...this.heralds]) if (one.chat === ev.chat) one.chat = ev.now;
      for (const held of this.seats.values()) if (held.includes(ev.chat) && !held.includes(ev.now)) held[held.indexOf(ev.chat)] = ev.now;
    }
    if (isLive) {
      const rows = ev.kind === 'fleet.change' && ev.row ? [ev.row] : ev.kind === 'fleet.snapshot' ? ev.chats : [];
      for (const row of rows) {
        const news = newsOf(this.was.get(row.id), row);
        if (!news) continue;
        this.told.set(row.id, performance.now());
        this.send(row.id, false, news, moodOf(row));
      }
      const message = messageOf(ev, state.rows, (e) => heeded(state, e));
      if (message?.out) this.send(message.chat, true, 'the citadel orders', 'order');
      // an answer and its row's change are one piece of news
      else if (message && (ev.kind !== 'chat.answered' || performance.now() - (this.told.get(message.chat) ?? -Infinity) > 12000)) this.send(message.chat, false, ...TELLING[ev.kind]);
    }
    if (ev.kind === 'reset' || ev.kind === 'fleet.snapshot') this.was = new Map(state.rows);
    else if (ev.kind === 'fleet.change') {
      if (ev.row) this.was.set(ev.chat, ev.row);
      else for (const kept of [this.was, this.born, this.told, this.hits]) kept.delete(ev.chat);
    }
  }

  /** Sends a chat's light on its way; those that come together follow each other, none is dropped. */
  send(chat, out, words, mood) {
    // while nobody looks, a chat's newest word stands for its older ones still waiting
    if (document.hidden) this.queue = this.queue.filter((one) => one.chat !== chat || one.out !== out);
    this.queue.push({ chat, out, words, mood, name: this.state.rows.get(chat)?.name ?? called(chat), since: this.spent });
  }

  spots({ world, box, horizon }) {
    const v = WORLDS[world];
    const at = ([x, y]) => ({ x: box[0] + x * box[2], y: box[1] + y * box[3] });
    return { world, box, at, pool: at(v.pool), gate: at(v.gate), lip: at([v.fall[0], v.fall[1]]), crown: at(v.glass), horizon };
  }

  // Who stood where before the page was loaded, for the same window; `places` ({read, write}) keeps it.
  recall() {
    const was = keptOf(this.places?.read(), this.screen.w, this.screen.h);
    if (!was) return null;
    this.seats = new Map(was.seats);
    Object.assign(this, { aside: was.aside, most: was.most });
    return { kit: was.kit, shelves: Array(was.shelves).fill(null), isles: was.isles.map(([key, shelf, rows]) => ({ place: { key }, shelf, rows })) };
  }

  remember() {
    const { kit, shelves, isles } = this.realm;
    if (kit) this.places?.write({ ...this.screen, aside: this.aside, most: this.most, kit, shelves: shelves.length, isles: isles.map((o) => [o.place.key, o.shelf, o.rows]), seats: [...this.seats] });
  }

  /** Places everything anew: only when a chat or a project comes, goes or is renamed, or the window changes. */
  place(now) {
    this.dirty = false;
    const { w, h: hh } = this.screen;
    const rows = this.state?.rows ?? new Map();
    const known = !this.realm?.isles.length && rows.size ? this.recall() : null;
    const places = placesOf(rows, this.seats);
    const count = places.reduce((n, q) => n + q.chats.length, 0);
    const before = this.realm;
    // the same window: those who live here stay where they are as far as they can; a fleet grown much smaller is laid out again
    const kept = (known ?? before) && count > this.most * 0.6 ? known ?? before : null;
    if (!kept) this.most = this.aside = 0;
    this.most = Math.max(this.most ?? 0, count);
    const how = { measure, scale: Math.min(1.35, Math.max(1, Math.min(w / 1512, hh / 982))), floor: w * hh >= 1484000 ? 13 : 10.5, kept };
    // a large fleet first draws the ways of light closer, then moves the painting aside
    for (; ; this.aside += 1) {
      const [aside, gap] = ASIDE[this.aside];
      this.gap = gap * how.scale;
      this.scene = sceneOf(w, hh, aside);
      this.realm = arrange(places, seaOf(this.scene, w, hh, places.length * this.gap), how);
      if (this.scene.world === 'up' || !places.length || (this.realm.kit?.t ?? 0) > 0.72 || this.aside === ASIDE.length - 1) break;
    }
    this.remember();
    this.at = this.spots(this.scene);
    const { pool, horizon } = this.at;
    if (before && !this.calm) {
      const old = new Map(before.isles.map((o) => [o.place.key, o]));
      for (const isle of this.realm.isles) {
        const o = old.get(isle.place.key);
        isle.from = o ? { x: o.x + o.w / 2 - isle.x - isle.w / 2, y: o.y - isle.y } : { x: 0, y: 0, fresh: true };
        if (o && Math.abs(isle.from.x) + Math.abs(isle.from.y) < 0.5) isle.from = null;
      }
      if (this.realm.isles.some((isle) => isle.from)) this.moved = this.spent; // else the ways of light stay as they are
    }
    this.s = this.realm.s;
    for (const way of this.ways.values()) this.painter.drop(way.ribbon);
    this.ways = new Map();
    this.homes = new Map();
    const ranks = [...this.realm.isles].sort((a, b) => a.x + a.w / 2 - b.x - b.w / 2);
    const rank = new Map(ranks.map((isle, i) => [isle, i - (ranks.length - 1) / 2]));
    const from = { x: pool.x, y: pool.y + 3 };
    const up = this.scene.world === 'up';
    const strands = up ? null : coastWays(this.realm, from, WORLDS.wide.coast.map(this.at.at), this.gap);
    for (const isle of this.realm.isles) {
      const pts = up ? wayTo(isle, this.realm.shelves, from, rank.get(isle)) : strands.get(isle);
      const near = Math.min(1, (isle.y - horizon) / (hh - horizon));
      this.ways.set(isle.place.key, { pts, ribbon: up ? this.painter.ribbon(pts, 13, 20 + near * 22) : this.painter.ribbon(pts, 11, 17) });
      for (const house of isle.houses) this.homes.set(house.row.id, { row: house.row, x: house.x, y: house.y, isle, of: house });
    }
    this.word.hidden = this.homes.size > 0;
    this.word.textContent = 'The water is still: no chat is running. A place rises here when one opens.';
    this.word.style.cssText = up ? `left:50%;top:${horizon + (hh - horizon) * 0.4}px` : `left:${(this.at.box[0] + this.at.box[2] * 0.5 + w) / 2}px;top:${horizon + (hh - horizon) * 0.35}px`;
    this.letter(now);
  }

  // names of chats and projects, written on the picture
  letter(now) {
    const { s, font, cw } = this.realm;
    const at = this.names.contains(document.activeElement) ? document.activeElement.dataset.chat : null;
    this.souls = new Map();
    this.names.style.fontSize = `${font}px`;
    this.names.replaceChildren(...this.realm.isles.map((isle) => {
      const { label } = isle;
      const parts = [h('b', { class: 'realm', title: isle.place.name, style: `left:${label.x + label.w / 2}px;top:${label.y}px;max-width:${label.w}px;font-size:${label.font}px` }, isle.place.name)];
      for (const o of isle.houses) {
        const age = h('i', {});
        const node = h('span', { 'data-chat': o.row.id, role: 'button', tabindex: '0', style: `left:${o.x}px;top:${o.y + 2}px;width:${cw - 6}px` }, h('u', { style: `width:${62 * s}px;height:${70 * s}px;margin-left:${-31 * s}px;top:${-72 * s}px` }), h('em', {}, ...o.row.name.split(BREAKS).flatMap((part, i) => (i ? [h('wbr'), part] : [part]))), age);
        this.souls.set(o.row.id, { node, age });
        parts.push(node);
      }
      return (isle.node = h('div', { class: 'isle' }, ...parts));
    }));
    for (const id of this.souls.keys()) this.write(id, now);
    if (at) this.souls.get(at)?.node.focus();
  }

  // a chat's state and its age, in words under its name
  write(id, now) {
    const soul = this.souls?.get(id);
    const row = this.homes.get(id)?.row;
    if (!soul || !row) return;
    const mood = moodOf(row);
    const text = this.lost.has(row.machine) ? 'out of reach' : mood === 'working' ? 'working' : [WORDS[mood], shortAge(idleFor(row, now))].filter(Boolean).join(' ');
    if (soul.age.textContent !== text) soul.age.textContent = text;
    const cls = `soul ${mood}${id === this.held ? ' held' : ''}${this.lost.has(row.machine) ? ' lost' : ''}`;
    if (soul.node.className !== cls) soul.node.className = cls;
  }

  /** The road between a chat's house and the crown, house first; one without a house begins at the pool. */
  road(one) {
    const { pool, lip, gate, crown } = this.at;
    const home = this.homes.get(one.chat);
    if (!home) return [{ x: pool.x + 90, y: pool.y + 60 }, pool, lip, gate, crown];
    const way = this.ways.get(home.isle.place.key);
    const roof = { x: home.x, y: home.y - 34 * this.s };
    const land = way.pts.at(-1);
    return [roof, { x: (roof.x + land.x) / 2, y: Math.min(roof.y, land.y) - 6 }, ...way.pts.slice().reverse(), pool, lip, gate, crown];
  }

  launch() {
    if (!this.queue.length || this.spent - (this.lastOut ?? -9) < APART) return;
    // one whose chat is only now being started waits for its house, and holds up nobody; until then it has a name alone
    for (const one of this.queue) if (!this.homes.has(one.chat)) one.chat = [...this.homes].find(([, o]) => o.row.name === one.chat)?.[0] ?? one.chat;
    const i = this.queue.findIndex((one) => this.homes.has(one.chat) || !one.out || this.spent - one.since > PATIENCE);
    if (i < 0) return;
    const [one] = this.queue.splice(i, 1);
    this.lastOut = one.at = this.spent;
    one.node = h('div', { class: `herald ${one.mood}` }, h('b', {}, this.state.rows.get(one.chat)?.name ?? one.name), h('i', {}, one.words));
    this.flying.append(one.node);
    one.size = { w: one.node.offsetWidth, h: one.node.offsetHeight };
    one.shade = h('div', { class: 'shade', style: `width:${one.size.w}px;height:${one.size.h}px` });
    this.flying.prepend(one.shade); // under every name, so no name darkens another
    this.heralds.push(one);
  }

  /** Marks the chat he holds, and only that one. */
  select(chat) {
    const was = this.held;
    this.held = chat;
    for (const id of [was, chat]) if (id) this.write(id, this.now);
  }

  pan(chat) {
    const home = this.homes.get(chat);
    return home ? Math.max(-1, Math.min(1, (home.x / this.screen.w) * 2 - 1)) : 0;
  }

  draw(dt, signal, now, away = false) {
    this.spent += dt;
    this.due = (this.due ?? 0) + dt;
    this.now = now;
    const bare = this.painter instanceof Blank;
    if (this.due < 1 / 31 || !this.ready || !(this.world || bare) || !this.state || !this.screen.w) return; // thirty pictures a second are enough for slow things
    const step = this.due;
    this.due = 0;
    this.clock += this.calm ? 0 : step;
    if (this.dirty) this.place(now);
    if (this.spent - (this.aged ?? -9) > 2) {
      this.aged = this.spent;
      this.lost = lostOf(this.state);
      for (const id of this.souls.keys()) this.write(id, now);
    }
    this.away = away;
    this.launch();
    this.pulse *= Math.exp(-step * 0.9);
    this.voice += ((this.calm ? 0 : signal?.voiceLevel ?? 0) - this.voice) * Math.min(1, step * 4); // its windows breathe with the voice
    this.paint(step);
  }

  storm(step) {
    if (this.calm) return 0;
    this.nextBolt -= step;
    if (this.nextBolt < 0) {
      this.bolt = { age: 0, which: Math.floor(Math.random() * 3), flip: Math.random() < 0.5, on: Math.random() < 0.6 ? 0 : 1 };
      this.nextBolt = 50 + Math.random() * 70;
    }
    if (!this.bolt) return 0;
    this.bolt.age += step;
    const a = this.bolt.age;
    if (a > 2.6) {
      this.bolt = null;
      return 0;
    }
    return (Math.exp(-a * 2.1) * (0.8 + 0.2 * Math.sin(a * 21))) * Math.min(1, a * 14);
  }

  paint(step) {
    const { painter: p, screen: { w, h: hh }, at } = this;
    const t = this.clock;
    const { box, pool, horizon } = at;
    const { world } = at;
    const up = world === 'up';
    const strike = this.storm(step);
    p.begin(w, hh, t);
    p.world(world, box, WORLDS[world], { pulse: Math.max(this.pulse, Math.min(0.8, this.voice * 1.4)), flash: strike * 0.42 });

    // lightning ends on the needle of one of the arms or of a lesser spire
    if (this.bolt && strike > 0.02) {
      const i = this.bolt.which;
      const mid = [0.165, 0.497, 0.833][i]; // where each painted bolt ends
      const to = at.at(WORLDS[world].strikes[this.bolt.on]);
      const high = (to.y + 30) / 0.94;
      const wide = high * 0.62;
      const u = [mid - 0.145, 0.08, mid + 0.145, 0.90];
      p.image('bolts', [to.x - wide / 2, -30, wide, high], { uv: this.bolt.flip ? [u[2], u[1], u[0], u[3]] : u, alpha: strike * 1.2, add: true });
      p.glow(0, [to.x - 90, to.y - 90, 180, 180], [0.55, 0.35, 1, strike * 0.6]);
    }

    // clouds crossing in front of the tower, one slower than the other
    const drift = (name, y, high, speed, from, alpha, tint, wide) => {
      const span = Math.max(w, box[2] + box[0]) + wide;
      const x = ((((from * span + t * speed) % span) + span) % span) - wide + Math.max(0, box[0]);
      p.image(name, [x, y, wide, high], { alpha, tint, kind: 2, seed: from * 9 });
    };
    const T = box[3];
    if (up) {
      drift('cloud1', T * 0.176, T * 0.052, 3.4, 0.30, 0.50, [0.62, 0.60, 0.92, 1], w * 0.92);
      drift('cloud0', T * 0.075, T * 0.034, 2.2, 0.72, 0.42, [0.72, 0.62, 0.95, 1], w * 0.9);
      drift('cloud0', T * 0.262, T * 0.034, 4.4, 0.02, 0.34, [0.6, 0.6, 0.95, 1], w * 0.8);
      drift('cloud2', T * 0.385, T * 0.050, 2.6, 0.55, 0.52, [0.95, 0.9, 1.05, 1], w * 1.3);
      drift('cloud2', T * 0.40, T * 0.046, -2.0, 0.15, 0.46, [0.95, 0.9, 1.1, 1], w * 1.2);
    } else {
      drift('cloud1', T * 0.37, T * 0.095, 3, 0.42, 0.45, [0.6, 0.58, 0.9, 1], w * 0.5);
      drift('cloud0', T * 0.10, T * 0.06, 2.2, 0.30, 0.40, [0.72, 0.62, 0.95, 1], w * 0.5);
      drift('cloud2', T * 0.79, T * 0.09, 2.4, 0.30, 0.55, [0.95, 0.9, 1.1, 1], w * 0.6);
      drift('cloud2', T * 0.225, T * 0.06, -1.8, 0.8, 0.5, [0.9, 0.9, 1.1, 1], w * 0.8);
    }

    // where the travellers are now, for the ways they run on
    const heads = new Map();
    for (const one of this.heralds) this.step(one, heads);

    p.glow(0, [pool.x - 130, pool.y - 34, 260, 74], [0.72, 0.42, 1, 0.34 + this.pulse * 0.3]);
    for (const isle of this.realm.isles) {
      if (isle.from) {
        const f = Math.min(1, (this.spent - this.moved) / MOVE);
        const e = 1 - f * f * (3 - 2 * f);
        isle.off = { x: isle.from.x * e, y: isle.from.y * e, a: isle.from.fresh ? f : 1 };
        isle.node.style.transform = f < 1 && !this.calm ? `translate(${isle.off.x.toFixed(1)}px,${isle.off.y.toFixed(1)}px)` : '';
        isle.node.style.opacity = isle.off.a;
        if (f >= 1) isle.from = isle.off = null;
      }
    }
    const settled = Math.min(1, (this.spent - (this.moved ?? -9)) / MOVE);
    // beside the citadel the ways to the farther islands run under the nearest ones
    const nearest = up ? -1 : this.realm.shelves.length - 1;
    const far = this.realm.isles.filter((isle) => isle.shelf !== nearest);
    const close = this.realm.isles.filter((isle) => isle.shelf === nearest);
    const ways = (isles) => isles.forEach((isle) => {
      const key = isle.place.key;
      const way = this.ways.get(key);
      const head = heads.get(key);
      p.way(way.ribbon, [...WAY_TINT, (up ? 0.86 : 0.74) * settled], head ? head.t : -1, head ? 1.25 : 0, 1);
    });
    for (const isles of [far, close]) {
      for (const isle of isles) this.island(isle, horizon, hh);
      ways(isles);
    }

    for (const isle of this.realm.isles) this.town(isle);

    // low mist over the near water, in front of the islands' feet
    const fog = (y, high, speed, from, alpha) => drift('cloud2', y, high, speed, from, alpha, [0.75, 0.85, 1.05, 1], Math.max(700, w * 0.9));
    for (let i = 0; i < 4; i += 1) fog(horizon + (hh - horizon) * (0.2 + i * 0.22), 90 + i * 14, (i % 2 ? -1 : 1) * (2 + i * 0.5), 0.13 + i * 0.29, 0.17);

    for (const one of this.heralds) this.show(one);
    this.settle();
  }

  island(isle0, horizon, hh) {
    const { painter: p, s } = this;
    const off = isle0.off ?? { x: 0, y: 0, a: 1 };
    const isle = { ...isle0, x: isle0.x + off.x, y: isle0.y + off.y };
    const kind = Math.min(3, isle.rows);
    const g = ISLES[kind];
    const near = Math.min(1, Math.max(0, (isle.y + isle.h * 0.5 - horizon) / (hh - horizon)));
    const feet = [isle.houses[0], isle.houses.at(-1)].map((o) => (o ? o.y + off.y : isle.y)); // of its first and its last row
    const kx = isle.w / g.span;
    const ky = kind === 1 ? Math.min(Math.max(kx * 0.80, 0.17), 0.25) : Math.max(0.1, (feet[1] - feet[0]) / (g.feet.at(-1) - g.feet[0]));
    const high = g.cut * ky;
    const box = [isle.x + isle.w / 2 - g.mid * kx, feet[0] - g.feet[0] * ky + 4 * s, 1536 * kx, high];
    const haze = 0.30 * (1 - near) ** 1.4;
    const flip = isle.shelf % 2 === 1 && kind !== 3;
    p.image(`isle${kind}`, flip ? [2 * (isle.x + isle.w / 2) - box[0] - box[2], box[1], box[2], box[3]] : box, { uv: flip ? [1, 0, 0, g.cut / 1024] : [0, 0, 1, g.cut / 1024], tint: [1.16, 1.16, 1.32, 1], haze, hazeC: [0.16, 0.17, 0.32], foot: 0.16, alpha: off.a });
    // mist where the rock meets the water
    p.image('cloud2', [box[0] - box[2] * 0.05, box[1] + high * 0.80, box[2] * 1.1, high * 0.20], { alpha: 0.42, tint: [0.8, 0.95, 1.15, 1], kind: 2, seed: isle.x });
    Object.assign(isle0, { near, haze });
  }

  town(isle) {
    const { painter: p, s } = this;
    const { near, haze } = isle;
    // the way's light on the landing
    p.glow(0, [isle.x + isle.w / 2 - 46, isle.y - 16, 92, 44], [0.70, 0.42, 1, 0.42]);
    const size = 88 * s * (0.92 + 0.12 * near);
    for (const o of isle.houses) this.house(isle.off ? { ...o, x: o.x + isle.off.x, y: o.y + isle.off.y } : o, size, this.away || this.lost.has(o.row.machine) ? 1.1 : haze);
  }

  house(o, size, haze) {
    const { painter: p, s, clock: t } = this;
    const id = o.row.id;
    const mood = moodOf(o.row);
    if (!this.born.has(id)) this.born.set(id, this.spent);
    const alpha = this.calm ? 1 : Math.min(1, (this.spent - this.born.get(id)) / 1.6);
    const n = lot(id);
    const sheet = mood === 'ended' ? RUINS[Math.floor(n * 4)] : LIVING[(Math.floor(lot(o.row.project ?? '', 2) * 8) + o.i * 3) % 8];
    const seed = n * 6.28;
    const { x, y } = o;
    const box = [x - size / 2, y - size + 3, size, size];
    const L = LIGHT[mood];
    const roof = y - size * TALL[sheet] + 2;
    const top = y - o.air + 3; // the words above it: no flame rises into them
    p.glow(5, [x - size * 0.52, y - size * 0.18, size * 1.04, size * 0.30], [0, 0, 0, 0.72]);
    if (mood === 'waits') p.glow(1, [x - 21 * s, Math.max(top, roof - 62 * s), 42 * s, y - Math.max(top, roof - 62 * s) - 4 * s], [...L, 0.95], seed);
    if (mood === 'stalled') p.glow(3, [x - 30 * s, Math.max(top, roof - 40 * s), 66 * s, 80 * s], [0.42, 0.34, 0.44, 0.95], seed);
    const lit = { working: 1.1, waits: 0.95, fresh: 0.72, idle: 0.40, stalled: -0.9, ended: 0 }[mood];
    const u = sheet % 4, v = Math.floor(sheet / 4);
    const dim = { working: 1.35, waits: 1.35, fresh: 1.25, idle: 1.05, stalled: 0.9, ended: 0.85 }[mood];
    p.image('houses', box, { uv: [u / 4, v / 3, (u + 1) / 4, (v + 1) / 3], kind: 1, lit, seed: n * 13, alpha, haze: haze * 0.45, hazeC: [0.13, 0.13, 0.25], tint: [0.90 * dim, 0.90 * dim, 1.12 * dim, 1] });
    if (mood === 'working') {
      p.glow(0, [x - size * 0.7, y - size * 0.34, size * 1.4, size * 0.55], [...L, 0.42 * alpha]);
      p.glow(4, [x - size * 0.42, Math.max(top - 6 * s, y - size * 1.45), size * 0.84, y - size * 0.3 - Math.max(top - 6 * s, y - size * 1.45)], [1, 0.74, 0.40, 0.95 * alpha], n * 17);
    } else if (mood === 'waits') {
      p.glow(0, [x - size * 0.8, y - size * 0.42, size * 1.6, size * 0.68], [...L, 0.62]);
      p.glow(0, [x - 14 * s, Math.max(top, roof - 20 * s), 28 * s, 28 * s], [1, 0.90, 0.66, 0.95]);
      p.glow(6, [x - size * 0.7, y - size * 0.26, size * 1.4, size * 0.5], [...L, 0.75], n);
    } else if (mood === 'fresh') {
      p.glow(2, [x - 17 * s, Math.max(top - 3 * s, roof - 27 * s), 34 * s, 34 * s], [...L, 1], seed);
      p.glow(0, [x - size * 0.6, y - size * 0.30, size * 1.2, size * 0.46], [...L, 0.30]);
    } else if (mood === 'stalled') p.glow(0, [x - size * 0.5, y - size * 0.32, size, size * 0.5], [...L, 0.26 + 0.12 * Math.sin(t * 1.1 + seed)]);
    if (id === this.held) p.glow(6, [x - size * 0.8, y - size * 0.32, size * 1.6, size * 0.6], [0.92, 0.84, 1, 1], 0.4);
    const hit = this.hits.get(id);
    if (hit !== undefined) {
      const f = (this.spent - hit) / 3.6;
      if (f > 1) this.hits.delete(id);
      else {
        const a = Math.sin(Math.min(1, f * 1.0) * Math.PI);
        p.glow(1, [x - 26 * s, y - 175 * s, 52 * s, 178 * s], [...LIGHT.order, a * 1.1], seed);
        p.glow(0, [x - size, y - size * 1.0, size * 2, size * 1.5], [...LIGHT.order, a * 0.6]);
        p.glow(6, [x - size, y - size * 0.4, size * 2, size * 0.72], [...LIGHT.order, a], 0);
      }
    }
  }

  // where a traveller is at this moment
  step(one, heads) {
    const road = this.road(one);
    const f = Math.min(1, (this.spent - one.at) / FLIGHT);
    const e = f < 0.5 ? 2 * f * f * 0.6 + f * 0.4 : 1 - (2 * (1 - f) * (1 - f) * 0.6 + (1 - f) * 0.4); // slow to leave, slow to arrive
    one.f = f;
    one.spot = along(road, one.out ? 1 - e : e);
    const key = this.homes.get(one.chat)?.isle.place.key;
    const way = this.ways.get(key);
    // its share of the way itself, for the light it draws along it
    let best = 1e9, bi = 0;
    way?.pts.forEach((q, i) => {
      const d = (q.x - one.spot.x) ** 2 + (q.y - one.spot.y) ** 2;
      if (d < best) [best, bi] = [d, i];
    });
    if (best < 900) heads.set(key, { t: bi / (way.pts.length - 1) });
    if (f >= 1 && !one.in) {
      one.in = this.spent;
      if (one.out) this.hits.set(one.chat, this.spent);
      else this.pulse = 1;
    }
    if (one.out && f < 0.04) this.pulse = Math.max(this.pulse, 0.55);
    if (one.in && this.spent - one.in > LINGER) one.over = true;
  }

  show(one) {
    if (one.over) return;
    const { painter: p } = this;
    const { x, y } = one.spot;
    const c = LIGHT[one.mood] ?? LIGHT.idle;
    const a = one.in ? Math.max(0, 1 - (this.spent - one.in) / 1.4) : Math.min(1, one.f * 14);
    if (a > 0) {
      p.glow(0, [x - 74, y - 74, 148, 148], [...c, 0.34 * a]);
      p.glow(7, [x - 30, y - 30, 60, 60], [...c, a]);
    }
  }

  // the travellers' names: beside their light, never over each other
  settle() {
    for (const one of this.heralds) if (one.over) [one.node, one.shade].forEach((n) => n.remove());
    this.heralds = this.heralds.filter((o) => !o.over);
    const { w } = this.screen;
    const laid = [];
    for (const one of this.heralds) {
      const { w: nw, h: nh } = one.size;
      // a name keeps its side while there is room; it changes sides before it is pushed down
      const fits = (side) => (side > 0 ? one.spot.x + 26 + nw < w - 8 : one.spot.x - 26 - nw > 8);
      const at = (side) => (side > 0 ? one.spot.x + 24 : one.spot.x - 24 - nw);
      const clash = (px, py) => laid.find((o) => px < o.x + o.w + 14 && px + nw + 14 > o.x && py < o.y + o.h + 4 && py + nh + 4 > o.y);
      let y = one.spot.y - nh / 2;
      one.side ??= fits(1) ? 1 : -1;
      if (!fits(one.side) && fits(-one.side)) one.side *= -1;
      if (clash(at(one.side), y) && fits(-one.side) && !clash(at(-one.side), y)) one.side *= -1;
      const x = Math.max(8, Math.min(w - nw - 8, at(one.side)));
      for (let i = 0; i < 12; i += 1) {
        const hit = clash(x, y);
        if (!hit) break;
        y = hit.y + hit.h + 5;
      }
      laid.push({ x, y, w: nw, h: nh });
      one.px = one.px === undefined ? x : one.px + (x - one.px) * 0.3;
      one.py = one.py === undefined ? y : one.py + (y - one.py) * 0.3;
      const fade = one.in ? Math.min(1, (LINGER - (this.spent - one.in)) / 0.9) : Math.min(1, one.f * 16);
      for (const n of [one.node, one.shade]) {
        n.style.transform = `translate(${one.px.toFixed(1)}px,${one.py.toFixed(1)}px)`;
        n.style.opacity = fade.toFixed(3);
      }
    }
  }
}
