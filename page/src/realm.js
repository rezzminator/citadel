// Where everything stands, in screen pixels, and what a chat's row means. Pure: no DOM, tested without a browser.
//
// - moodOf, shortAge, idleFor, newsOf, messageOf, lostOf: a fleet row and an event, read for the picture.
// - sceneOf, seaOf: how a painting lies in the window, the free sky for words and the water for islands.
// - placesOf, arrange: the projects as islands, the chats as houses with their names; stable, never overlapping.
// - wayTo, coastWays, along: the ways of light.

import { gone } from './store.js';

/** What a chat's house shows: working · waits · fresh (finished, not looked at) · idle · stalled · ended */
export function moodOf(row) {
  if (row.state === 'working') return 'working';
  if (row.state === 'waiting' || row.state === 'blocked') return 'waits';
  if (row.state === 'quiet' || row.state === 'error') return 'stalled';
  if (gone(row.state)) return 'ended';
  return row.seen === false ? 'fresh' : 'idle';
}

export function shortAge(s) {
  if (!Number.isFinite(s)) return '';
  if (s < 60) return 'now';
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  if (s < 604800) return `${Math.floor(s / 86400)}d`;
  return `${Math.floor(s / 604800)}w`;
}

/** A steady number in 0..1 for a name: what makes one house differ from the next. */
export function lot(text, salt = 0) {
  let h = 2166136261 ^ salt;
  for (let i = 0; i < text.length; i += 1) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  h = Math.imul(h ^ (h >>> 15), 2246822507);
  return ((h ^ (h >>> 13)) >>> 0) / 4294967296;
}

/** Seconds since this chat last did anything; a working chat is doing it now. Infinity: nobody knows since when. */
export const idleFor = (row, now) => (row.state === 'working' ? 0 : row.since == null ? Infinity : Math.max(0, now - row.since));

/**
 * The projects with their chats, each chat on its own seat. `seats` (project -> [chat id | null]) is what was before and
 * is brought up to date here: a chat keeps its seat, one that goes leaves it empty, a new one takes an empty seat first.
 */
export function placesOf(rows, seats = new Map()) {
  const by = new Map();
  for (const row of rows.values()) {
    const key = row.project ?? '';
    if (!by.has(key)) by.set(key, []);
    by.get(key).push(row);
  }
  for (const key of seats.keys()) if (!by.has(key)) seats.delete(key);
  const places = [];
  for (const [key, chats] of by) {
    const byId = new Map(chats.map((row) => [row.id, row]));
    const before = seats.get(key) ?? [];
    let held = before.map((id) => (byId.has(id) ? id : null));
    const fresh = chats.filter((row) => !held.includes(row.id)).sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id));
    for (const row of fresh) {
      const left = held.findIndex((id, i) => id === null && before[i] !== null); // a renamed chat comes as one gone and one new
      const free = left < 0 ? held.indexOf(null) : left;
      if (free < 0) held.push(row.id);
      else held[free] = row.id;
    }
    while (held.at(-1) === null) held.pop();
    const empty = held.filter((id) => id === null).length;
    if (empty > 2 && empty * 3 > held.length) held = held.filter((id) => id !== null); // a deserted island draws together
    seats.set(key, held);
    places.push({ key, name: chats[0].project || 'no project', chats: held.map((id) => byId.get(id) ?? null) });
  }
  return places.sort((a, b) => a.chats.length - b.chats.length || a.name.localeCompare(b.name));
}

// ---- the two paintings and where they lie on the screen ----------------------------------------------------

// The fixed points of the two paintings, in shares of their width and height.
export const WORLDS = {
  up: { w: 2160, h: 3780, horizon: 0.434, gate: [0.4935, 0.333], fall: [0.5085, 0.339, 0.5185, 0.4335], pool: [0.5185, 0.4345], glass: [0.4685, 0.107], glassR: 0.06, tip: [0.459, 0.012], strikes: [[0.6675, 0.126], [0.3885, 0.057]] },
  wide: { w: 3024, h: 1968, horizon: 0.262, gate: [0.2405, 0.612], fall: [0.2425, 0.634, 0.2455, 0.847], pool: [0.2455, 0.849], glass: [0.233, 0.155], glassR: 0.035, tip: [0.232, 0.006], strikes: [[0.1185, 0.157], [0.3715, 0.297]], land: [0.375, 0.52, 0.79, 0.855], coast: [[0.30, 0.842], [0.40, 0.812], [0.465, 0.775], [0.478, 0.70], [0.452, 0.61], [0.417, 0.53], [0.394, 0.45], [0.385, 0.37], [0.386, 0.31]] },
};

/**
 * How the picture lies in a window: {world, box of the painting [x, y, w, h], horizon, talk and controls (the free sky)}.
 * `aside`: the share of the wide painting that moves off the left edge where a fleet needs the sea. A window wider than the painting sees more sea at its right.
 */
export function sceneOf(w, h, aside = 0) {
  const world = w / h < 0.72 ? 'up' : 'wide';
  const v = WORLDS[world];
  if (world === 'up') {
    const k = Math.max(w / v.w, h / v.h);
    const box = [(w - v.w * k) / 2, 0, v.w * k, v.h * k];
    const y = 16;
    return { world, box, horizon: v.horizon * box[3], talk: { x: 18, y, w: Math.round(w * 0.30) - 18, h: Math.round(box[3] * 0.292) - y }, controls: { w: Math.round(w * 0.29) } };
  }
  const high = h * Math.min(1.09, Math.max(1, w / h / (v.w / v.h)));
  const wide = (high * v.w) / v.h;
  const box = [-(w / h < 1.4 ? 0.14 : aside) * wide, 0, wide, high];
  const horizon = v.horizon * high;
  const controls = { w: Math.min(330, Math.round(w * 0.28)) };
  const x = Math.round(box[0] + 0.31 * wide);
  return { world, box, horizon, talk: { x, y: 14, w: Math.min(760, w - controls.w - 24 - x), h: Math.round(horizon) - 34 }, controls };
}

/** The water the islands may stand in: {x, y, w, h, left(y, tall): where it begins beside what stands from y down}. `lanes`: px kept free along the coast for the ways of light. */
export function seaOf({ world, box, horizon }, w, h, lanes = 0) {
  if (world === 'up') return { x: 10, y: horizon + 56, w: w - 20, h: h - horizon - 62, left: () => 10 };
  const at = (share, more = 0) => box[0] + box[2] * share + more;
  lanes = Math.min(lanes, Math.max(0, w * 0.83 - at(0.486))); // however many ways there are, the islands keep some water
  const top = horizon + 4;
  // over the shore's own foot the water begins at the pool; above it, right of the ways that climb along the coast
  const left = (y, tall = 0) => {
    if (y > box[3] * 0.70) return at(0.30);
    const low = Math.min(0.70, (y + tall) / box[3]);
    return at(coastAt(low) + 0.008, low > 0.45 ? lanes : lanes / 2);
  };
  return { x: at(0.30), y: top, w: w - at(0.30) - 6, h: h - top - 4, left };
}

// how far the coast (and its ways) reaches right at a height of the wide painting; it widens downwards
function coastAt(y) {
  const line = WORLDS.wide.coast.slice(3); // from the shore's tip up
  const i = line.findIndex((p) => p[1] <= y);
  if (i <= 0) return i < 0 ? line.at(-1)[0] : line[0][0];
  const [a, b] = [line[i], line[i - 1]];
  return a[0] + ((b[0] - a[0]) * (y - a[1])) / (b[1] - a[1]);
}

// ---- names on the picture ----------------------------------------------------------------------------------

/** Where a name may break onto its next line. */
export const BREAKS = /(?<=[\s_-])/;

/** How many lines a name takes in `width`, and the widest of them; `measure(text)` gives a text's width at 1 px of type. */
export function wrap(name, width, font, measure) {
  const words = name.split(BREAKS);
  let lines = 1, x = 0, most = 0;
  for (const word of words) {
    const long = measure(word.trimEnd()) * font * 1.015;
    const step = measure(word) * font * 1.015;
    if (x > 0 && x + long > width) {
      lines += 1;
      x = 0;
    }
    if (long > width) { // one word longer than the line is broken where the line ends
      const more = Math.ceil(long / (width * 0.96)) - 1;
      lines += more;
      most = width;
      x = long - more * width * 0.96;
    } else {
      most = Math.max(most, x + long);
      x += step;
    }
  }
  return { lines, w: Math.min(width, most) };
}

// the ways `n` houses can stand in rows
function shapes(n, most) {
  const out = [];
  for (let rows = 1; rows <= 6; rows += 1) {
    const cols = Math.ceil(n / rows);
    if (cols <= most && (rows === 1 || cols >= 2) && rows * cols - n < cols) out.push(rows);
  }
  return out.length ? out : [Math.ceil(n / most)];
}

/** How many houses stand in each row of `n` in `rows`: the fuller rows in the middle. */
export function rowsOf(n, rows) {
  const base = Math.floor(n / rows);
  const out = Array(rows).fill(base);
  const order = [...out.keys()].sort((a, b) => Math.abs(a - (rows - 1) / 2) - Math.abs(b - (rows - 1) / 2) || b - a);
  for (let i = 0; i < n - base * rows; i += 1) out[order[i % rows]] += 1;
  return out;
}

const HOUSE = 88; // px a house is high at scale 1
const LINE = 1.06; // a line of a name, in font sizes
const seeded = (n) => () => ((n = Math.imul(n ^ (n >>> 15), 2246822519) + 0x9e3779b9) >>> 0) / 4294967296;

// From the generous to the tight: houses shrink and names wrap closer; type stays at `floor` px or above.
const kitOf = (t, scale, floor) => ({ t, s: scale * t, font: Math.max(floor, 13.4 * scale * t), cw: 126 * scale * (0.54 + 0.46 * t) });

// One island in one of its shapes: its size and, row by row, how far below its top the houses' feet stand.
function islandOf(place, rows, kit, measure) {
  const { s, font, cw } = kit;
  const per = rowsOf(place.chats.length, rows);
  const names = place.chats.map((row) => (row ? wrap(row.name, cw - 6, font, measure) : { lines: 0, w: 0 }));
  const feet = [];
  let y = HOUSE * s * 0.74;
  let n = 0;
  per.forEach((count, r) => {
    feet.push(y);
    const tall = Math.max(...names.slice(n, n + count).map((q) => q.lines)) * font * LINE + font * LINE;
    n += count;
    y += tall + 4 + (r < per.length - 1 ? HOUSE * s * 0.5 : 0);
  });
  const w = Math.max(...per) * cw + 20 * s;
  const label = Math.min(w > 420 ? 19 : w > 250 ? 16.5 : 14.5, 22 * s + 4);
  return { place, rows, per, names, feet, label, low: y, w, h: y + label + 12 * s };
}

/**
 * The islands in `sea`: shelves from far to near, the smaller places far off and the larger near, no name over another.
 * `kept` is the arrangement before: while everybody fits, each place stays on its shelf, in its order.
 * Returns {s, font, cw, isles: [{place, x, y, w, h, shelf, rows, label: rect, houses: [{row, i, x, y, air, text: rect}]}], shelves, kit}.
 */
export function arrange(places, sea, { measure = (text) => text.length * 0.46, scale = 1, floor = 13, kept = null } = {}) {
  if (!places.length) return { s: scale, font: 13.4 * scale, cw: 126 * scale, isles: [], shelves: [], kit: null };
  if (kept?.kit) {
    const same = again(places, sea, kept, measure);
    if (same) return same;
  }
  // where even the tightest kit is too large, everything is drawn smaller alike: no chat is ever left out
  for (let zoom = 1; ; zoom *= 1.08) {
    const wide = zoom === 1 ? sea : { x: sea.x * zoom, y: sea.y * zoom, w: sea.w * zoom, h: sea.h * zoom, left: (y, tall) => sea.left(y / zoom, tall / zoom) * zoom };
    const found = search(places, wide, measure, zoom === 1 ? [1, 0.95, 0.9, 0.85, 0.8, 0.75, 0.7, 0.65, 0.6, 0.55, 0.5, 0.45, 0.4] : [0.4], scale, floor, kept);
    if (found) return zoom === 1 ? found : shrunk(found, zoom);
  }
}

function search(places, sea, measure, tight, scale, floor, kept) {
  const rand = seeded(20261223);
  const old = new Map((kept?.isles ?? []).map((o, rank) => [o.place.key, { rank, shelf: o.shelf, rows: o.rows }]));
  for (const t of tight) {
    const kit = kitOf(t, scale, floor);
    const gap = 14 * kit.s;
    const most = Math.max(2, Math.min(7, Math.floor((sea.x + sea.w - sea.left(sea.y) - 26) / kit.cw)));
    const options = places.map((place) => shapes(place.chats.length, most).map((rows) => islandOf(place, rows, kit, measure)));
    if (options.reduce((sum, all) => sum + Math.min(...all.map((o) => o.w * o.h)), 0) > sea.w * sea.h * 1.05) continue;
    let best = null;
    for (let round = 0; round < 5000; round += 1) {
      const items = places.map((place, i) => {
        const was = old.get(place.key);
        const it = (was && rand() < 0.9 && options[i].find((o) => o.rows === was.rows)) || options[i][Math.floor(rand() * options[i].length)];
        return { ...it, was, key: old.size ? (was ? was.rank + (rand() - 0.5) * 1.6 : rand() * old.size) : i + (rand() - 0.5) * 5 };
      }).sort((a, b) => a.key - b.key);
      // each goes on the first shelf with room for it, or opens the next
      const shelves = [];
      for (const it of items) {
        const sh = shelves.find((o) => o.room >= it.w + gap && o.h * 1.25 >= it.h);
        if (sh) {
          sh.items.push(it);
          sh.w += gap + it.w;
          sh.room -= gap + it.w;
          sh.h = Math.max(sh.h, it.h);
        } else {
          const y = shelves.length ? shelves.at(-1).y + shelves.at(-1).h : sea.y;
          shelves.push({ items: [it], w: it.w, h: it.h, y, room: sea.x + sea.w - sea.left(y, it.h) - it.w });
        }
      }
      let y = sea.y;
      for (const sh of shelves) {
        sh.y = y;
        y += sh.h;
      }
      if (!fits(shelves, sea)) continue;
      let cost = (y - sea.y) * 0.5;
      shelves.forEach((sh, at) => {
        for (const it of sh.items) cost += (sh.h - it.h) * 0.35 + (it.was ? Math.abs(it.was.shelf - at) * 90 + (it.was.rows === it.rows ? 0 : 70) : 0);
        cost += Math.max(0, sea.x + sea.w - sea.left(sh.y, sh.h) - sh.w) * 0.12;
      });
      if (!best || cost < best.cost) best = { cost, shelves };
    }
    if (!best) continue;
    // the largest of a shelf stands to one side, the next shelf's to the other
    best.shelves.forEach((sh, i) => sh.items.sort((a, b) => (old.size ? (a.was?.rank ?? a.key) - (b.was?.rank ?? b.key) : i % 2 ? a.w - b.w : b.w - a.w)));
    return stand(best.shelves, sea, kit);
  }
  return null;
}

// how far shelf `i` moves down when the room left over is shared out
const spareOf = (shelves, sea) => (sea.y + sea.h - shelves.at(-1).y - shelves.at(-1).h) / shelves.length;
const drop = (spare, i) => spare * (i + 0.35);

// Whether every shelf has the water it needs where it will stand.
function fits(shelves, sea) {
  const spare = spareOf(shelves, sea);
  return spare >= 0 && shelves.every((sh, i) => sh.w <= sea.x + sea.w - sea.left(sh.y + drop(spare, i), sh.h));
}

// The arrangement before, with the fleet as it is now; null when somebody no longer fits.
function again(places, sea, kept, measure) {
  const kit = kept.kit;
  const gap = 14 * kit.s;
  const now = new Map(places.map((place) => [place.key, place]));
  const shelves = kept.shelves.map((_, i) => ({ items: kept.isles.filter((o) => o.shelf === i && now.has(o.place.key)).map((o) => islandOf(now.get(o.place.key), Math.min(o.rows, now.get(o.place.key).chats.length), kit, measure)) })).filter((sh) => sh.items.length);
  if (!shelves.length) return null;
  const lay = () => {
    let y = sea.y;
    for (const sh of shelves) {
      sh.y = y;
      sh.h = Math.max(0, ...sh.items.map((it) => it.h));
      sh.w = sh.items.reduce((sum, it) => sum + it.w + gap, -gap);
      y += sh.h;
    }
    return fits(shelves, sea);
  };
  if (!lay()) return null;
  const known = new Set(kept.isles.map((o) => o.place.key));
  for (const place of places.filter((p) => !known.has(p.key))) {
    const all = shapes(place.chats.length, 5).map((rows) => islandOf(place, rows, kit, measure));
    const put = [...shelves, null].some((sh) => all.some((it) => {
      const to = sh ?? { items: [] };
      if (!sh) shelves.push(to);
      to.items.push(it);
      if (lay()) return true;
      to.items.pop();
      if (!sh) shelves.pop();
      lay();
      return false;
    }));
    if (!put) return null;
  }
  return stand(shelves.filter((sh) => sh.items.length), sea, kit);
}

// Shelves of islands as places on the screen: the room left over is shared out between them.
function stand(shelves, sea, kit) {
  const { s, font, cw } = kit;
  const spare = spareOf(shelves, sea);
  const isles = [];
  shelves.forEach((sh, i) => {
    sh.y += drop(spare, i);
    const from = sea.left(sh.y, sh.h);
    const slot = Math.max(0, sea.x + sea.w - from - sh.w) / (sh.items.length + 1);
    let x = from + slot;
    for (const it of sh.items) {
      const y = sh.y + (sh.h - it.h) * (0.25 + 0.5 * lot(it.place.key, 3));
      const isle = { place: it.place, x, y, w: it.w, h: it.h, shelf: i, rows: it.rows, houses: [] };
      let n = 0;
      it.per.forEach((count, r) => {
        for (let c = 0; c < count; c += 1, n += 1) {
          const row = it.place.chats[n];
          if (!row) continue;
          const hx = x + it.w / 2 + (c - (count - 1) / 2) * cw;
          const hy = y + it.feet[r] + (lot(row.id, 5) - 0.5) * 4 * s;
          const name = it.names[n];
          const w = Math.max(name.w, font * 6.2);
          isle.houses.push({ row, i: n, x: hx, y: hy, text: { x: hx - w / 2, y: hy + 2, w, h: (name.lines + 1) * font * LINE } });
        }
      });
      isle.label = { x, y: y + it.low + 2 * s, w: it.w, h: it.label, font: it.label };
      isles.push(isle);
      x += it.w + slot + 14 * s;
    }
    sh.gaps = gapsOf(isles.filter((o) => o.shelf === i), from, sea.x + sea.w);
  });
  // how high each house's flame may rise: up to the words above it, never into them
  const words = isles.flatMap((o) => [o.label, ...o.houses.map((q) => q.text)]);
  for (const isle of isles) for (const o of isle.houses) o.air = Math.min(...words.filter((q) => q.y + q.h <= o.y - HOUSE * s * 0.25 && q.x < o.x + 24 * s && q.x + q.w > o.x - 24 * s).map((q) => o.y - q.y - q.h), o.y);
  return { s, font, cw, isles, shelves: shelves.map(({ y, h, gaps }) => ({ y, h, gaps })), kit };
}

function shrunk(found, zoom) {
  const each = (o, keys) => keys.forEach((k) => (o[k] /= zoom));
  for (const isle of found.isles) {
    each(isle, ['x', 'y', 'w', 'h']);
    each(isle.label, ['x', 'y', 'w', 'h', 'font']);
    for (const o of isle.houses) {
      each(o, ['x', 'y', 'air']);
      each(o.text, ['x', 'y', 'w', 'h']);
    }
  }
  for (const sh of found.shelves) {
    each(sh, ['y', 'h']);
    sh.gaps = sh.gaps.map((x) => x / zoom);
  }
  each(found, ['s', 'font', 'cw']);
  return { ...found, kit: null }; // found again from the start each time: it is the last resort
}

// the open water beside and between the islands of one shelf
function gapsOf(isles, x0, x1) {
  const out = [];
  let x = x0;
  for (const isle of isles) {
    out.push((x + isle.x) / 2);
    x = isle.x + isle.w;
  }
  out.push((x + x1) / 2);
  return out;
}

/** The points a way of light runs through, from the pool to an island's landing, round the islands that stand between. */
export function wayTo(isle, shelves, pool, rank = 0) {
  const land = { x: isle.x + isle.w / 2, y: isle.y + 4 };
  const pts = [pool];
  for (let i = 0; i < isle.shelf; i += 1) {
    const sh = shelves[i];
    if (sh.y + sh.h < pool.y) continue;
    const t = (sh.y + sh.h / 2 - pool.y) / Math.max(1, land.y - pool.y);
    const want = pool.x + (land.x - pool.x) * Math.min(1, Math.max(0, t));
    const x = sh.gaps.reduce((a, b) => (Math.abs(b - want) < Math.abs(a - want) ? b : a));
    const lane = x + rank * 6; // ways that share a strait run side by side
    pts.push({ x: lane, y: sh.y + sh.h * 0.28 }, { x: lane, y: sh.y + sh.h * 0.55 }, { x: lane, y: sh.y + sh.h * 0.82 });
  }
  pts.push(land);
  return smoothed(pts);
}

/**
 * The ways where the sea lies beside the citadel, island -> points: each keeps its own strand `gap` px from the next, along
 * the `coast` (points from the pool up) and then over the shelf its island stands on, so no two run into one stream or cross.
 */
export function coastWays({ isles, shelves }, pool, coast, gap) {
  const out = new Map();
  // the farthest shelf hugs the coast; on a shelf the farthest island's way runs highest
  const order = [...isles].sort((a, b) => a.shelf - b.shelf || b.x - a.x);
  const sum = new Map();
  for (const o of isles) sum.set(o.shelf, (sum.get(o.shelf) ?? 0) + 1);
  const met = new Map();
  order.forEach((isle, j) => {
    const k = met.get(isle.shelf) ?? 0; // 0: the farthest of its shelf
    met.set(isle.shelf, k + 1);
    const land = { x: isle.x + isle.w / 2, y: isle.y + 4 };
    const up = (sum.get(isle.shelf) - 1 - k) * Math.min(7, gap);
    const top = shelves[isle.shelf].y + 7 - up;
    const pts = [pool];
    let x = pool.x;
    coast.forEach((c, i) => {
      if (c.y < top + 30) return;
      x = c.x + j * gap;
      pts.push({ x, y: c.y + j * gap * (i < 3 ? 0.42 : 0) });
    });
    const from = Math.min(land.x - 50, x + 46);
    pts.push({ x: from, y: top });
    const bends = Math.max(1, Math.round((land.x - from) / 120));
    for (let i = 1; i <= bends; i += 1) pts.push({ x: from + ((land.x - 40 - from) * i) / bends, y: top + (i % 2 ? 1 : -1) * Math.min(4, gap / 3) }); // water does not run by a ruler
    pts.push({ x: land.x, y: top + 3 }, land);
    out.set(isle, smoothed(pts));
  });
  return out;
}

// corners cut four times over: a curve that never swings past the points it was given
function smoothed(p) {
  let pts = p;
  for (let round = 0; round < 4; round += 1) {
    const out = [pts[0]];
    for (let i = 0; i < pts.length - 1; i += 1) {
      const a = pts[i], b = pts[i + 1];
      out.push({ x: a.x * 0.75 + b.x * 0.25, y: a.y * 0.75 + b.y * 0.25 }, { x: a.x * 0.25 + b.x * 0.75, y: a.y * 0.25 + b.y * 0.75 });
    }
    out.push(pts.at(-1));
    pts = out;
  }
  // points closer than this would fold a ribbon as wide as ours over itself
  const kept = [pts[0]];
  for (const q of pts.slice(1, -1)) if (Math.hypot(q.x - kept.at(-1).x, q.y - kept.at(-1).y) >= 6) kept.push(q);
  return [...kept, pts.at(-1)];
}

/** The point at `t` (0..1) of a line's length. */
export function along(pts, t) {
  let whole = 0;
  const len = [0];
  for (let i = 1; i < pts.length; i += 1) len.push((whole += Math.hypot(pts[i].x - pts[i - 1].x, pts[i].y - pts[i - 1].y)));
  const want = Math.min(1, Math.max(0, t)) * whole;
  let i = 1;
  while (i < pts.length - 1 && len[i] < want) i += 1;
  const f = (want - len[i - 1]) / Math.max(1e-6, len[i] - len[i - 1]);
  return { x: pts[i - 1].x + (pts[i].x - pts[i - 1].x) * f, y: pts[i - 1].y + (pts[i].y - pts[i - 1].y) * f };
}

/** What a changed row tells the citadel, or null: a turn finished, a question, a stall, a death. */
export function newsOf(was, row) {
  if (!was || !row) return null;
  const a = moodOf(was), b = moodOf(row);
  if (a === b && (row.state !== 'error' || was.state === 'error')) return null; // quiet and an error look alike, and are two pieces of news
  if (b === 'waits') return 'waits for you';
  if (b === 'stalled') return row.state === 'error' ? 'stopped on an error' : 'has gone quiet';
  if (b === 'ended') return 'has ended';
  if (b === 'working') return null;
  // a turn may end from a question or a silence too, or run whole between two readings: then only its lantern is new
  if (a === 'working' || a === 'waits' || was.state === 'quiet' || (a === 'idle' && was.seen === true)) return 'has finished';
  return null;
}

/** What a browser kept of an arrangement, or null when it is not whole: an older page wrote it, or something broke it. */
export function keptOf(was, w, h) {
  const whole = (n, from, to = Infinity) => Number.isInteger(n) && n >= from && n < to;
  if (was?.w !== w || was.h !== h || !whole(was.aside, 0, 4) || !whole(was.most, 1) || !whole(was.shelves, 1, 200)) return null;
  if (!['t', 's', 'font', 'cw'].every((k) => Number.isFinite(was.kit?.[k]) && was.kit[k] > 0)) return null;
  if (!Array.isArray(was.isles) || !was.isles.every((o) => Array.isArray(o) && typeof o[0] === 'string' && whole(o[1], 0, was.shelves) && whole(o[2], 1, 200))) return null;
  if (!Array.isArray(was.seats) || !was.seats.every((o) => Array.isArray(o) && typeof o[0] === 'string' && Array.isArray(o[1]) && o[1].every((id) => id === null || typeof id === 'string'))) return null;
  const ids = was.seats.flatMap((o) => o[1]).filter(Boolean);
  return new Set(ids).size === ids.length ? was : null;
}

/** Which way a message runs, from the event that carries it: out of the citadel to a chat, or back. */
export function messageOf(ev, rows, heeded = () => true) {
  const named = (name) => {
    if (!name) return null;
    if (rows.has(name)) return name;
    for (const row of rows.values()) if (row.name === name) return row.id;
    return null;
  };
  if (ev.kind === 'deed.start' && (ev.tool === 'chat_send' || ev.tool === 'chat_new')) {
    const chat = named(ev.chat) ?? named(ev.args?.chat) ?? named(ev.args?.name) ?? ev.chat ?? ev.args?.name;
    return chat ? { chat, out: true } : null;
  }
  if (ev.kind === 'chat.told') {
    const chat = named(ev.sender);
    return chat ? { chat, out: false } : null;
  }
  if (ev.kind === 'chat.halted' && ev.how === 'died') return { chat: ev.chat, out: false }; // it has left the fleet already
  if (ev.kind === 'chat.answered' && heeded(ev)) return rows.has(ev.chat) ? { chat: ev.chat, out: false } : null;
  return null;
}

/** The machines the engine says cannot be reached (it waits out a hiccup first): what is known of their chats is old. */
export const lostOf = (state) => new Set(state.lines.filter((l) => l.kind === 'error' && l.where === 'machine' && !l.over).map((l) => l.text.split(' cannot be reached')[0]));
