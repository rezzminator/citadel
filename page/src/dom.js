// Small things every DOM-building file needs. Text always enters the page as text, never as HTML:
// a chat's answer is somebody else's words on a page that can send prompts.

// h('div', {class: 'x', onclick: fn}, 'text', node, …): one element.
export function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(props ?? {})) {
    if (value === false || value == null) continue;
    if (name.startsWith('on')) el.addEventListener(name.slice(2), value);
    else if (name === 'class') el.className = value;
    else el.setAttribute(name, value === true ? '' : value);
  }
  el.append(...kids.flat(Infinity).filter((k) => k != null && k !== false));
  return el;
}

// Replaces what `el` holds; a part that is null or false is left out, like h()'s.
export function fill(el, ...kids) {
  el.replaceChildren(...kids.flat(Infinity).filter((k) => k != null && k !== false));
}

const two = (n) => String(n).padStart(2, '0');

// 17:30:41, local time.
export function clock(t) {
  const d = new Date(t * 1000);
  return `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}`;
}

// 21 Dec 17:30
export function day(t) {
  const d = new Date(t * 1000);
  return `${d.getDate()} ${d.toLocaleString('en', { month: 'short' })} ${two(d.getHours())}:${two(d.getMinutes())}`;
}

// The time between two marks on a clock axis `width` px wide: the smallest round step that leaves 96 px for a label,
// whole days past the last of them, so a long record never draws a solid band of marks.
export function tickEvery(seconds, width) {
  const least = (96 / Math.max(1, width)) * seconds;
  return [10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14400, 43200, 86400].find((step) => step >= least) ?? Math.ceil(least / 86400) * 86400;
}

// 0.7 s · 1 m 35 s · 2 h 5 m
export function span(seconds) {
  if (seconds == null) return '';
  if (seconds < 10) return `${seconds.toFixed(1)} s`;
  const s = Math.round(seconds);
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} m ${two(s % 60)} s`;
  const m = Math.round(seconds / 60);
  return `${Math.floor(m / 60)} h ${m % 60} m`;
}

// 02:14, a running call's length.
export const timer = (seconds) => `${two(Math.floor(seconds / 60))}:${two(Math.floor(seconds % 60))}`;

export const count = (n) => Number(n).toLocaleString('en');

// A chat id as its two parts: 'machine-two:alpha' -> ['machine-two', 'alpha']; a colon in the name stays.
const labels = new Map(); // chat id -> the engine's label of a chat without a name, kept after it is gone
const HANDLE = /^(seat:.+|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i;

export function learn(row) {
  if (row?.nameless) labels.set(row.id, row.name);
}

// The words for a chat: its name, of one without a name its label, never pfm's id.
export function called(id) {
  const name = parts(id)[1];
  return labels.get(id) ?? (HANDLE.test(name) ? 'unnamed chat' : name);
}

export function parts(id) {
  const at = id.indexOf(':');
  return at < 0 ? ['', id] : [id.slice(0, at), id.slice(at + 1)];
}
