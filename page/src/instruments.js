// The instruments at the ground's corners. Each shows what the store holds and nothing else: one with nothing
// to say is not drawn.

import { called } from './dom.js';
import { idleFor, kindOf } from './layout.js';
import { tightest } from './store.js';

/** A chat's idle time as two or three characters: "now", "4m", "3h", "12d", "5w". */
export function shortAge(s) {
  if (s === Infinity || s == null || Number.isNaN(s)) return '';
  if (s < 60) return 'now';
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  if (s < 14 * 86400) return `${Math.floor(s / 86400)}d`;
  if (s < 120 * 86400) return `${Math.floor(s / (7 * 86400))}w`;
  return `${Math.floor(s / (30.44 * 86400))}mo`;
}

/** The fleet in numbers. */
export function fleetOf(rows) {
  const out = { working: 0, waiting: 0, stalled: 0, failed: 0, idle: 0, ended: 0, total: 0, machines: new Map() };
  const names = ['idle', 'working', 'waiting', 'ended', 'stalled'];
  for (const row of rows.values()) {
    const kind = kindOf(row.state);
    out[names[kind]] += 1;
    if (row.state === 'error') out.failed += 1; // counted in stalled too
    out.total += 1;
    const machine = row.machine ?? 'this machine';
    out.machines.set(machine, (out.machines.get(machine) ?? 0) + (kind === 3 ? 0 : 1));
  }
  return out;
}

const BINS = [['now', 60], ['<5m', 300], ['<1h', 3600], ['<6h', 21600], ['<1d', 86400], ['<1w', 604800], ['older', Infinity]];

/** How long the live chats that are not at work have been idle, in bins that widen with time. Unknown times are left out. */
export function spreadOf(rows, now) {
  const bins = BINS.map(([label]) => ({ label, n: 0 }));
  for (const row of rows.values()) {
    if (kindOf(row.state) === 3 || kindOf(row.state) === 1) continue;
    const age = idleFor(row, now);
    if (age === Infinity) continue;
    bins[BINS.findIndex(([, top]) => age < top || top === Infinity)].n += 1;
  }
  return bins;
}

/** The chats that wait on him, the longest waiting first. */
export function needsOf(rows, now) {
  return [...rows.values()]
    .filter((r) => kindOf(r.state) === 2 || r.state === 'error')
    .map((r) => ({ id: r.id, name: r.name, project: r.project ?? '', error: r.state === 'error', age: idleFor(r, now) }))
    .sort((a, b) => (b.age === Infinity ? -1 : b.age) - (a.age === Infinity ? -1 : a.age) || a.name.localeCompare(b.name));
}

/** The chats at work now, the longest at it first. */
export function workOf(rows, now) {
  return [...rows.values()]
    .filter((r) => kindOf(r.state) === 1)
    .map((r) => ({ id: r.id, name: r.name, project: r.project ?? '', age: r.since == null ? Infinity : Math.max(0, now - r.since) }))
    .sort((a, b) => (b.age === Infinity ? -1 : b.age) - (a.age === Infinity ? -1 : a.age) || a.name.localeCompare(b.name));
}

/** Each machine's chats by what they are doing. */
export function machinesOf(rows) {
  const by = new Map();
  for (const row of rows.values()) {
    const name = row.machine ?? 'this machine';
    const m = by.get(name) ?? { name, working: 0, waiting: 0, stalled: 0, failed: 0, idle: 0, live: 0 };
    by.set(name, m);
    const kind = kindOf(row.state);
    if (kind === 3) continue;
    m[['idle', 'working', 'waiting', 'ended', 'stalled'][kind]] += 1;
    if (row.state === 'error') m.failed += 1;
    m.live += 1;
  }
  return [...by.values()].sort((a, b) => b.live - a.live || a.name.localeCompare(b.name));
}

/** How many live chats run on each model; a chat that names none is left out. */
export function modelsOf(rows) {
  const by = new Map();
  for (const row of rows.values()) {
    if (kindOf(row.state) === 3 || !row.model) continue;
    const name = String(row.model).split('/').at(-1).replace(/^claude-/, '');
    by.set(name, (by.get(name) ?? 0) + 1);
  }
  return [...by].map(([name, n]) => ({ name, n })).sort((a, b) => b.n - a.n || a.name.localeCompare(b.name));
}

const nameOf = (rows, id) => rows.get(id)?.name ?? called(id); // a chat the fleet no longer lists

/** What the chats last answered, and what was last sent to them: newest first. */
export function heardOf(answers, rows, now) {
  return [...answers]
    .map(([id, a]) => ({ id, name: nameOf(rows, id), words: a.head ?? '', t: a.t, age: Math.max(0, now - a.t) }))
    .sort((a, b) => b.t - a.t);
}

export function sentOf(sent, rows, now) {
  return [...sent]
    .flatMap(([id, list]) => list.map((s) => ({ id, name: nameOf(rows, id), words: s.text ?? '', t: s.t, age: Math.max(0, now - s.t) })))
    .sort((a, b) => b.t - a.t);
}

const TALLY = 22; // a one-line row's height, as style.css draws it
const STORY = 62; // a name over two lines of what was said
const LINE = 17; // one more line of a wrapped name
const NEED_BESIDE = 77; // the lamp, the age and the gaps beside a name in "Needs you"
const HEAD_BOX = 134; // the two top instruments, their last line allowed to take two
const MACHINE = 46; // a machine's name over its bar

/**
 * Where each instrument may stand in the free area: a corner each, and on a very wide one two whole columns.
 * `z` is how much larger the page is drawn there; every size grows with it.
 */
export function slotsOf(free, { needs = 0, needNames = [], workNames = [], widthOf, limit = false, chats = 0, idle = 0, work = 0, heard = 0, sent = 0, machines = 0, models = 0, z = 1 } = {}) {
  if (free.w / z < 620 || free.h / z < 420) return {};
  const wide = free.w / z > 2200;
  const m = 14 * z;
  const w = (wide ? 390 : free.w / z > 1000 ? 248 : 212) * z;
  const left = free.x + m;
  const right = free.x + free.w - m - w;
  const top = free.y + 6 * z;
  const bottom = free.y + free.h - 8 * z;
  const gap = 12 * z;
  const out = {};
  if (chats) out.fleet = { x: left, y: top, w, h: HEAD_BOX * z };
  if (limit) out.limit = { x: right, y: top, w, h: HEAD_BOX * z };
  if (idle) out.spread = { x: right, y: bottom - 128 * z, w, h: 128 * z };
  // a long name takes a second line rather than being cut
  const room = w - NEED_BESIDE * z;
  const wrapped = (names, rows) => (widthOf ? names.slice(0, rows).reduce((sum, name) => sum + Math.max(0, Math.ceil(widthOf(name) / room) - 1), 0) * LINE : 0);
  if (needs) {
    const rows = Math.min(needs, wide ? 10 : 4);
    const h = (40 + rows * TALLY + wrapped(needNames, rows) + (needs > rows ? 18 : 0)) * z;
    out.needs = { x: left, y: bottom - h, w, h, rows };
  }
  if (!wide) return out;
  // the columns between the corners, filled only as far as there is something to say
  const under = (slot) => (slot ? slot.y + slot.h + gap : top);
  const column = (name, x, from, to, n, row, most = n, names = []) => {
    const tall = (rows) => 40 + rows * row + wrapped(names, rows) + (n > rows ? 18 : 0);
    let rows = Math.min(n, most);
    while (rows > 0 && tall(rows) + 2 > (to - from) / z) rows -= 1;
    if (rows < 1) return from;
    const h = tall(rows) * z;
    out[name] = { x, y: from, w, h, rows };
    return from + h + gap;
  };
  const low = (out.needs?.y ?? bottom) - gap;
  const floorRight = (out.spread?.y ?? bottom) - gap;
  // the at-work list leaves room under it for the machines
  const after = column('work', left, under(out.fleet), low - (machines ? (60 + Math.min(machines, 4) * MACHINE) * z + gap : 0), work, TALLY, work, workNames);
  column('machines', left, after, low, machines, MACHINE, 4);
  const next = column('heard', right, under(out.limit), floorRight - (models ? (60 + Math.min(models, 6) * TALLY) * z : 0), heard, STORY, 7);
  const last = column('sent', right, next, floorRight - (models ? (60 + Math.min(models, 6) * TALLY) * z : 0), sent, STORY, 6);
  column('models', right, last, floorRight, models, TALLY, 6);
  return out;
}

const h = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

const svg = (tag, attrs) => {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
};

const short = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e4 ? `${Math.round(n / 1e3)}k` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : `${Math.round(n)}`);
const span = (s) => (s < 90 ? `${Math.ceil(s)}s` : s < 5400 ? `${Math.round(s / 60)}m` : `${Math.round(s / 3600)}h`);

export class Instruments {
  constructor(root, { onPick } = {}) {
    this.root = root;
    this.onPick = onPick;
    this.boxes = {};
    this.shown = {};
    root.addEventListener('click', (ev) => {
      // the dial opens what the top bar's limit button opens
      if (ev.target.closest?.('.gadget.limit')) return document.getElementById('b-limit')?.click();
      const chat = ev.target.closest?.('[data-chat]')?.dataset.chat;
      if (chat !== undefined) this.onPick?.(chat);
    });
  }

  box(name, title) {
    let node = this.boxes[name];
    if (node) return node;
    node = h('section', `gadget ${name}`);
    node.append(h('h3', '', title), h('div', 'body'));
    this.root.append(node);
    this.boxes[name] = node;
    return node;
  }

  /** Draws what the slots ask for; `hidden` names those a project's plate has taken the ground of. */
  render(state, now, slots, hidden = new Set(), z = 1) {
    const facts = {};
    if (slots.fleet) facts.fleet = fleetOf(state.rows);
    if (slots.spread) facts.spread = spreadOf(state.rows, now);
    if (slots.needs) facts.needs = needsOf(state.rows, now);
    if (slots.limit) facts.limit = tightest(state.quota, now);
    if (slots.work) facts.work = workOf(state.rows, now);
    if (slots.heard) facts.heard = heardOf(state.answers, state.rows, now);
    if (slots.sent) facts.sent = sentOf(state.sent, state.rows, now);
    if (slots.machines) facts.machines = machinesOf(state.rows);
    if (slots.models) facts.models = modelsOf(state.rows);
    // the dial says the limit: the top bar does not say it a second time
    document.body.classList.toggle('dialled', Boolean(slots.limit && !hidden.has('limit') && facts.limit));
    for (const [name, node] of Object.entries(this.boxes)) node.hidden = !slots[name] || hidden.has(name);
    for (const [name, slot] of Object.entries(slots)) {
      if (hidden.has(name)) continue;
      const node = this.box(name, { fleet: 'Fleet', limit: 'Limit', spread: 'Idle for', needs: 'Needs you', work: 'At work', heard: 'Heard back', sent: 'You sent', machines: 'Machines', models: 'Models in use' }[name]);
      node.hidden = false;
      // the two top instruments are only as tall as what they say; the place kept for them is the most they need
      node.style.cssText = `zoom:${z};left:${slot.x / z}px;top:${slot.y / z}px;width:${slot.w / z}px;${name === 'fleet' || name === 'limit' ? 'max-' : ''}height:${slot.h / z}px`;
      const inner = { w: slot.w / z, h: slot.h / z, rows: slot.rows };
      const said = JSON.stringify([facts[name], inner], (k, v) => (v instanceof Map ? [...v] : k === 'age' ? shortAge(v) : k === 't' ? undefined : v));
      if (this.shown[name] === said) continue;
      this.shown[name] = said;
      node.lastChild.replaceChildren(...this[name](facts[name], inner));
    }
  }

  fleet(f) {
    const cell = (n, label, cls) => {
      const c = h('div', `count ${cls}${n ? '' : ' none'}`);
      c.append(h('b', '', String(n)), h('span', '', label));
      return c;
    };
    const row = h('div', 'counts');
    row.append(cell(f.working, 'working', 'k1'), cell(f.waiting, 'waiting', 'k2'), cell(f.idle, 'idle', 'k0'), cell(f.stalled, 'stalled', f.failed ? 'k4 failed' : 'k4'));
    const under = h('p', 'sub', `${f.total} chat${f.total === 1 ? '' : 's'}${f.ended ? ` · ${f.ended} ended` : ''} · ${[...f.machines].map(([m, n]) => `${m} ${n}`).join(' · ')}`);
    under.title = under.textContent;
    return [row, under];
  }

  limit(tight) {
    if (!tight) return [h('p', 'sub', '')];
    const { m, v } = tight;
    const left = m.line ? v.left / m.line : 0;
    const share = 1 - left;
    const tone = v.held || left < 0.15 ? 'red' : left < 0.4 ? 'amber' : 'ok';
    const dial = svg('svg', { viewBox: '0 0 100 62', class: `dial ${tone}` });
    const arc = (from, to, cls) => {
      const p = (t) => [50 - 44 * Math.cos(Math.PI * t), 52 - 44 * Math.sin(Math.PI * t)];
      const [x0, y0] = p(from);
      const [x1, y1] = p(to);
      return svg('path', { d: `M${x0} ${y0} A44 44 0 0 1 ${x1} ${y1}`, class: cls });
    };
    dial.append(arc(0, 1, 'track'));
    if (share > 0.004) dial.append(arc(0, share, 'fill'));
    for (let i = 0; i <= 10; i += 1) {
      const a = Math.PI * (i / 10);
      dial.append(svg('line', { x1: 50 - 37 * Math.cos(a), y1: 52 - 37 * Math.sin(a), x2: 50 - (i % 5 ? 34 : 31) * Math.cos(a), y2: 52 - (i % 5 ? 34 : 31) * Math.sin(a), class: 'tick' }));
    }
    const words = h('div', `big ${tone}`);
    words.append(h('b', '', v.held ? span(v.held) : `${Math.round(left * 100)}%`), h('span', '', v.held ? 'held' : 'left'));
    const sub = h('p', 'sub', `${short(v.used)} of ${short(m.line)} · ${m.label}${v.back ? ` · +${short(v.back)} in ${span(v.next)}` : ''}`);
    sub.title = sub.textContent;
    const row = h('div', 'gauge-row');
    row.append(dial, words);
    return [row, sub];
  }

  spread(bins) {
    const max = Math.max(1, ...bins.map((b) => b.n));
    const row = h('div', 'bins');
    for (const b of bins) {
      const col = h('div', `bin${b.n ? '' : ' none'}`);
      const bar = h('i');
      bar.style.height = `${b.n ? 5 + (b.n / max) * 53 : 2}px`;
      col.append(h('b', '', b.n ? String(b.n) : ''), bar, h('span', '', b.label));
      row.append(col);
    }
    return [row];
  }

  // as many as the slot has rows for, and how many are left out
  first(list, { rows }, draw) {
    const out = list.slice(0, rows).map(draw);
    if (list.length > rows) out.push(h('p', 'sub', `and ${list.length - rows} more`));
    return out;
  }

  work(list, slot) {
    return this.needs(list, slot);
  }

  machines(list, slot) {
    return this.first(list, slot, (m) => {
      const box = h('div', 'machine');
      const head = h('p', 'head');
      head.append(h('span', '', m.name), h('em', '', `${m.working} working · ${m.live} live`));
      const bar = h('div', 'share');
      for (const [kind, n] of [['k1', m.working], ['k2', m.waiting], ['k4 failed', m.failed], ['k4', m.stalled - m.failed], ['k0', m.idle]]) {
        if (!n) continue;
        const part = h('i', kind);
        part.style.flexGrow = String(n);
        bar.append(part);
      }
      box.append(head, bar);
      return box;
    });
  }

  models(list, slot) {
    const max = Math.max(1, ...list.map((m) => m.n));
    return this.first(list, slot, (m) => {
      const row = h('div', 'model');
      const bar = h('i');
      bar.style.width = `${(m.n / max) * 100}%`;
      const track = h('b');
      track.append(bar);
      row.append(h('span', '', m.name), track, h('em', '', String(m.n)));
      row.title = `${m.name}: ${m.n}`;
      return row;
    });
  }

  heard(list, slot) {
    return this.stories(list, slot);
  }

  sent(list, slot) {
    return this.stories(list, slot);
  }

  stories(list, slot) {
    return this.first(list, slot, (c) => {
      const b = h('button', 'story');
      b.dataset.chat = c.id;
      b.title = `${c.name}: ${c.words}`;
      b.append(h('span', '', c.name), h('em', '', shortAge(c.age)), h('p', '', c.words));
      return b;
    });
  }

  needs(list, slot) {
    return this.first(list, slot, (c) => {
      const b = h('button', `need${c.error ? ' failed' : c.error === undefined ? ' going' : ''}`);
      b.dataset.chat = c.id;
      b.title = `${c.name} · ${c.project}`;
      b.append(h('i'), h('span', '', c.name), h('em', '', shortAge(c.age)));
      return b;
    });
  }
}
