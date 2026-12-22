// Where everything stands, in screen pixels: the pure half of the view, tested without a browser.
//
// The tower's foot is the middle. Around it run walls, each a time: the outermost is the longest-idle chat of the
// fleet, whatever that is. A project is one bailey, standing as far out as its freshest chat's last activity; its
// chats are the houses inside it, one to a row beside their names. Nothing overlaps.

export const kindOf = (state) =>
  state === 'working' ? 1 : state === 'waiting' || state === 'blocked' ? 2 : state === 'quiet' ? 4 : ['dead', 'lost', 'killed', 'exited', 'stopped', 'ended'].includes(state) ? 3 : 0;

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

/** Seconds since this chat last did anything; a working chat is doing it now. */
export const idleFor = (row, now) => (row.state === 'working' ? 0 : row.since == null ? Infinity : Math.max(0, now - row.since)); // Infinity: nobody knows since when

/** The round times a wall may stand for. */
export const ROUND = [
  [60, '1 minute'], [300, '5 minutes'], [900, '15 minutes'], [1800, '30 minutes'], [3600, '1 hour'], [10800, '3 hours'], [21600, '6 hours'], [43200, '12 hours'],
  [86400, '1 day'], [259200, '3 days'], [604800, '1 week'], [1209600, '2 weeks'], [2592000, '1 month'], [7776000, '3 months'], [15552000, '6 months'], [31536000, '1 year'],
];

export function ageWords(s) {
  const say = (n, unit) => `${n} ${unit}${n === 1 ? '' : 's'}`;
  if (s < 90) return 'a minute';
  if (s < 90 * 60) return say(Math.round(s / 60), 'minute');
  if (s < 36 * 3600) return say(Math.round(s / 3600), 'hour');
  if (s < 21 * 86400) return say(Math.round(s / 86400), 'day');
  if (s < 75 * 86400) return say(Math.round(s / (7 * 86400)), 'week');
  return say(Math.round(s / (30.44 * 86400)), 'month');
}

/**
 * The fleet as quarters: a chat belongs to its project's quarter; a dead chat keeps its house but lends its
 * quarter no freshness while a live sibling stands there.
 */
export function quartersOf(rows, now) {
  const by = new Map();
  for (const row of rows.values()) {
    const key = row.project ?? '';
    let q = by.get(key);
    if (!q) by.set(key, (q = { key, name: row.project ?? 'no project', chats: [], age: 0 }));
    q.chats.push({ id: row.id, name: row.name, state: row.state, kind: kindOf(row.state), age: idleFor(row, now) });
  }
  for (const q of by.values()) {
    q.chats.sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id)); // a chat keeps its row
    const alive = q.chats.filter((c) => c.kind !== 3);
    q.age = Math.min(...(alive.length ? alive : q.chats).map((c) => c.age));
  }
  return [...by.values()].sort((a, b) => a.age - b.age || b.chats.length - a.chats.length || a.name.localeCompare(b.name));
}

/** The longest any live chat has been idle: what the outermost wall stands for. */
export function longestIdle(quarters) {
  let max = 0;
  for (const q of quarters) for (const c of q.chats) if (c.kind !== 3 && c.age > max && c.age < Infinity) max = c.age;
  return max;
}

/** 0 at now, 1 at `max` seconds, logarithmic in between, so minutes and weeks are both readable. */
export function timeScale(max) {
  if (!(max > 0)) return (age) => (age === Infinity ? 1 : 0);
  const tau = clamp(max / 400, 120, 21600);
  const whole = Math.log1p(max / tau);
  return (age) => clamp(Math.log1p(Math.max(0, age) / tau) / whole, 0, 1);
}

// ---- the walls' shape: a rounded fortress, |x/ax|^N + |y/ay|^N = rho^N ------------------------

export const N = 2.6;
export const OUTER = 1.04; // the outermost wall's rho
const WIDEST = 2.7; // the walls' width to height, at most
const NOW_AT = 0.34;
const LONGEST_AT = 0.9;

export function onWall(frame, rho, theta) {
  const c = Math.cos(theta);
  const s = Math.sin(theta);
  return { x: frame.x + frame.ax * rho * Math.sign(c) * Math.abs(c) ** (2 / N), y: frame.y + frame.ay * rho * Math.sign(s) * Math.abs(s) ** (2 / N) };
}

export const rhoOf = (frame, x, y) => (Math.abs((x - frame.x) / frame.ax) ** N + Math.abs((y - frame.y) / frame.ay) ** N) ** (1 / N);

// ---- sizes ------------------------------------------------------------------------------------

export const metrics = (font) => ({ font, row: Math.round(font * 1.46), head: Math.round(font * 1.95), icon: Math.round(font * 2.1), pad: Math.round(font * 0.75), cell: Math.round(font * 1.45) });

/**
 * A quarter's block: `full` names every chat on its own row; `compact` stands them as a yard of houses and
 * names only the ones that wait on him.
 */
export function sizeOf(q, mode, font, measure) {
  const m = metrics(font);
  const head = measure(q.name, 'quarter') + m.pad;
  if (mode === 'full') {
    const names = Math.max(0, ...q.chats.map((c) => measure(c.name, 'chat')));
    return { w: Math.ceil(Math.max(head, names + m.icon) + m.pad * 2), h: m.head + q.chats.length * m.row + m.pad };
  }
  const cell = mode === 'compact' ? m.cell : Math.max(6, Math.round(m.cell * 0.55));
  const cols = Math.max(1, Math.ceil(Math.sqrt(q.chats.length * 2.4)));
  const rows = Math.ceil(q.chats.length / cols);
  const named = q.chats.filter((c) => c.kind === 2).slice(0, 3);
  const names = Math.max(0, ...named.map((c) => measure(c.name, 'chat') + m.icon));
  return { w: Math.ceil(Math.max(head, cols * cell, mode === 'compact' ? names : 0) + m.pad * 2), h: m.head + rows * cell + (mode === 'compact' ? named.length * m.row : 0) + m.pad, cols, cell };
}

/** Where each chat of a placed quarter stands: its house (x, y) and, when named, the name's left edge. */
export function housesOf(place, font) {
  const m = metrics(font);
  const left = place.x - place.w / 2 + m.pad;
  const top = place.y - place.h / 2 + m.head;
  if (place.mode === 'full') {
    return place.chats.map((c, i) => ({ chat: c, x: left + m.icon * 0.36, y: top + (i + 0.5) * m.row, named: true, nameX: left + m.icon }));
  }
  const { cols, cell } = place;
  const yard = place.chats.map((c, i) => ({ chat: c, x: left + (i % cols + 0.5) * cell, y: top + (Math.floor(i / cols) + 0.5) * cell, named: false }));
  if (place.mode !== 'compact') return yard;
  const under = top + Math.ceil(place.chats.length / cols) * cell;
  yard.filter((h) => h.chat.kind === 2).slice(0, 3).forEach((h, i) => Object.assign(h, { named: true, nameX: left + m.icon, nameY: under + (i + 0.5) * m.row }));
  return yard;
}

// ---- the frame: the middle, the walls' axes and the tower ------------------------------------------

export function frameOf(view) {
  const ay = (view.h / 2 - 16) / OUTER;
  // on a very wide screen it stays a fortress rather than stretching into a band
  const ax = Math.min((view.w / 2 - 6) / OUTER, ay * WIDEST);
  const frame = { x: view.x + view.w / 2, y: view.y + view.h / 2 - 2, ax, ay };
  const height = clamp(Math.min(view.h * 0.5, view.w * 0.62), 180, 760);
  const half = height * 0.2;
  const foot = { x: frame.x, y: frame.y + height * 0.24 };
  return { ...frame, tower: { x: foot.x, y: foot.y, height, half } };
}

/** What the tower covers on screen: its shaft and the works at its foot. */
export const towerBlocks = ({ tower: t }) => [
  { x: t.x - t.half * 0.74, y: t.y - t.height, w: t.half * 1.48, h: t.height },
  { x: t.x - t.half * 1.12, y: t.y - t.half * 0.95, w: t.half * 2.24, h: t.half * 1.45 },
];

/** The road from the tower's door out to the gate: the walls' times are read along it, so it is kept open. */
export const roadOf = ({ x, y, ay, tower: t }, font) => {
  const top = t.y + t.half * 0.5;
  return { x: x - font * 3.6, y: top, w: font * 7.2, h: Math.max(0, y + ay * OUTER - top) };
};

const overlaps = (a, b, gap) => a.x < b.x + b.w + gap && a.x + a.w + gap > b.x && a.y < b.y + b.h + gap && a.y + a.h + gap > b.y;
const box = (x, y, w, h) => ({ x: x - w / 2, y: y - h / 2, w, h });
const turn = (a, b) => Math.abs(((a - b + Math.PI * 3) % (Math.PI * 2)) - Math.PI);
const GOLDEN = Math.PI * (3 - Math.sqrt(5));
const STEP = 0.02; // how far apart the walls are searched

// One pass: every quarter as far out as its time asks, or the nearest free ground to it; fresher never outside staler.
function place(quarters, sizes, view, frame, scale, previous, gap, road) {
  const taken = road ? [...towerBlocks(frame), road] : towerBlocks(frame);
  const out = [];
  const names = quarters.map((q) => q.key).sort(); // a project's side of the tower goes by its name, so it is found where it was
  for (const q of quarters) {
    const size = sizes.get(q.key);
    const want = NOW_AT + (LONGEST_AT - NOW_AT) * scale(q.age);
    const fresher = out.filter((p) => p.age < q.age * 0.8 - 90);
    const floor = fresher.length ? Math.max(...fresher.map((p) => p.rho)) + 0.012 : 0.2;
    const before = previous?.get(q.key);
    const prefer = before?.theta ?? (Math.PI * 0.92 + names.indexOf(q.key) * GOLDEN) % (Math.PI * 2);
    const free = (rho, theta) => {
      const at = onWall(frame, rho, theta);
      const b = box(at.x, at.y, size.w, size.h);
      if (b.x < view.x + 4 || b.y < view.y + 2 || b.x + b.w > view.x + view.w - 4 || b.y + b.h > view.y + view.h - 20) return null;
      return taken.some((o) => overlaps(b, o, gap)) ? null : b;
    };
    // While its time asks what it asked when it was placed, a project keeps that very spot.
    let best = null;
    if (before && Math.abs(before.want - want) <= STEP && before.rho >= floor) {
      const b = free(before.rho, before.theta);
      if (b) best = { cost: -Infinity, want: before.want, rho: before.rho, theta: before.theta, box: b };
    }
    for (let rho = Math.max(0.2, floor); rho <= 1.3 && best?.cost !== -Infinity; rho += STEP) {
      const off = Math.abs(rho - want) * 9;
      if (best && rho > want && off >= best.cost) break;
      for (let k = 0; k < 120; k += 1) {
        const theta = (k / 120) * Math.PI * 2;
        const cost = off + turn(theta, prefer) * (before ? 1.1 : 0.3);
        if (best && cost >= best.cost) continue;
        const b = free(rho, theta);
        if (b) best = { cost, want, rho, theta, box: b };
      }
    }
    if (!best) return null;
    taken.push(best.box);
    out.push({ key: q.key, name: q.name, chats: q.chats, age: q.age, want: best.want, rho: best.rho, theta: best.theta, x: best.box.x + size.w / 2, y: best.box.y + size.h / 2, ...size });
  }
  return out;
}

/**
 * The whole fortress for this view. Names are given up only when they cannot all stand: the largest quarters turn
 * to yards first. `focus` is the project he went to, which keeps its names.
 */
export function arrange(quarters, view, { previous = null, focus = null, font = 12.5, measure }) {
  const frame = frameOf(view);
  const longest = longestIdle(quarters);
  const scale = timeScale(longest);
  const modes = new Map(quarters.map((q) => [q.key, 'full']));
  const shrink = [...quarters].filter((q) => q.key !== focus).sort((a, b) => b.chats.length - a.chats.length);
  const total = quarters.reduce((n, q) => n + q.chats.length, 0);
  // past what could ever fit by name, do not search for it
  if (total > 60) for (const q of shrink) modes.set(q.key, 'compact');
  if (total > 420) for (const q of shrink) modes.set(q.key, 'tiny');
  let steps = 0;
  for (;;) {
    const sizes = new Map(quarters.map((q) => [q.key, { ...sizeOf(q, modes.get(q.key), font, measure), mode: modes.get(q.key) }]));
    // a name is worth more than the road: it is given up before any name is
    for (const [gap, road] of [[14, roadOf(frame, font)], [6, roadOf(frame, font)], [6, null]]) {
      const places = place(quarters, sizes, view, frame, scale, previous, gap, road);
      if (places) return { frame, places, longest, walls: wallsOf(places, frame, longest, scale) };
    }
    const next = shrink.find((q) => modes.get(q.key) === 'full' && q.chats.length > 1) ?? shrink.find((q) => modes.get(q.key) === 'compact');
    if (!next || (steps += 1) > quarters.length * 2 + 4) break;
    modes.set(next.key, modes.get(next.key) === 'full' ? 'compact' : 'tiny');
  }
  // no ground at all (a sliver of a window): the quarters stand where they must, over each other
  const places = quarters.map((q, i) => {
    const size = sizeOf(q, 'tiny', font, measure);
    const rho = NOW_AT + (LONGEST_AT - NOW_AT) * scale(q.age);
    const theta = (i * GOLDEN) % (Math.PI * 2);
    return { key: q.key, name: q.name, chats: q.chats, age: q.age, rho, theta, ...onWall(frame, rho, theta), ...size, mode: 'tiny' };
  });
  return { frame, places, longest, walls: wallsOf(places, frame, longest, scale) };
}

/**
 * The walls: up to three round times between now and the longest idle, evenly spread, each with every fresher
 * quarter inside it and every staler one outside; then the outermost, the longest idle itself.
 */
export function wallsOf(places, frame, longest, scale) {
  const found = [];
  for (const [age, words] of ROUND) {
    if (age >= longest * 0.8) break;
    const inside = places.filter((p) => p.age < age);
    const outside = places.filter((p) => p.age >= age);
    const lo = Math.max(0.4, ...inside.map((p) => p.rho + 0.015));
    const hi = Math.min(OUTER - 0.1, ...outside.map((p) => p.rho - 0.015));
    if (lo > hi) continue;
    const rho = clamp(NOW_AT + (LONGEST_AT - NOW_AT) * scale(age) + 0.04, lo, hi);
    found.push({ age, words, rho, divides: inside.length && outside.length ? 1 : 0 });
  }
  const walls = [];
  for (const at of [0.56, 0.74, 0.89]) {
    const free = found.filter((w) => walls.every((o) => Math.abs(o.rho - w.rho) > 0.11 && o.age !== w.age) && OUTER - w.rho > 0.1);
    free.sort((a, b) => Math.abs(a.rho - at) - (a.divides * 0.05) - (Math.abs(b.rho - at) - b.divides * 0.05));
    if (free[0] && Math.abs(free[0].rho - at) < 0.14) walls.push(free[0]);
  }
  walls.sort((a, b) => a.rho - b.rho);
  const unknown = places.some((p) => p.chats.some((c) => c.kind !== 3 && c.age === Infinity));
  const words = !places.length ? 'no chats yet' : longest >= 1 ? `longest idle: ${ageWords(longest)}` : unknown ? 'idle since when unknown' : 'all at work now';
  return [...walls.map(({ age, words: w, rho }) => ({ age, words: w, rho })), { age: longest, words, rho: OUTER, outer: true }];
}

/** Which way a message runs, from the event that carries it: out of the tower to a chat, or back. */
export function messageOf(ev, rows, heeded = () => true) {
  const named = (name) => {
    if (!name) return null;
    if (rows.has(name)) return name;
    for (const row of rows.values()) if (row.name === name) return row.id;
    return null;
  };
  if (ev.kind === 'deed.start' && (ev.tool === 'chat_send' || ev.tool === 'chat_new')) {
    const chat = named(ev.chat) ?? named(ev.args?.chat) ?? named(ev.args?.name) ?? ev.chat;
    return chat ? { chat, out: true } : null;
  }
  if (ev.kind === 'chat.told') {
    const chat = named(ev.sender);
    return chat ? { chat, out: false } : null;
  }
  if (ev.kind === 'chat.answered' && heeded(ev)) return rows.has(ev.chat) ? { chat: ev.chat, out: false } : null;
  return null;
}
