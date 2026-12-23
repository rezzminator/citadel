// A chat's light from its house to the tower, on the view itself; without graphics it draws names and lights alone.
import { afterAll, beforeAll, expect, test } from 'bun:test';
import { Store } from './store.js';

// the little of a browser the view touches
class Node {
  constructor() {
    Object.assign(this, { kids: [], dataset: {}, style: {}, classList: { add() {}, toggle() {}, remove() {} }, offsetWidth: 120, offsetHeight: 34, className: '', own: '' });
  }
  set textContent(text) { [this.own, this.kids] = [text, []]; }
  get textContent() { return this.own + this.kids.map((k) => (k instanceof Node ? k.textContent : k)).join(''); }
  setAttribute(name, value) { if (name.startsWith('data-')) this.dataset[name.slice(5)] = value; }
  append(...kids) { this.kids.push(...kids); }
  prepend(...kids) { this.kids.unshift(...kids); }
  replaceChildren(...kids) { this.kids = kids; }
  addEventListener() {}
  contains() { return false; }
  remove() {}
  getContext(kind) { return kind === '2d' ? { measureText: (text) => ({ width: text.length * 46 }) } : null; }
}
const before = {};
let Spire;
beforeAll(async () => {
  for (const [name, value] of Object.entries({ document: { createElement: () => new Node(), body: new Node(), hidden: false }, innerWidth: 1080, innerHeight: 1890 })) {
    before[name] = Object.getOwnPropertyDescriptor(globalThis, name);
    globalThis[name] = value;
  }
  ({ Spire } = await import('./spire.js'));
});
afterAll(() => {
  for (const [name, was] of Object.entries(before)) was ? Object.defineProperty(globalThis, name, was) : delete globalThis[name];
});

const row = (name, state = 'working', more = {}) => ({ id: `m:${name}`, machine: 'm', name, project: 'orchard', state, since: 0, ...more });
const NAMES = ['frost alarm', 'irrigation schedule', 'soil sensor drift'];

function opened({ muted = false, places = null, names = NAMES } = {}) {
  const store = new Store();
  const view = new Spire(new Node(), new Node(), { places });
  store.on((ev, state, isLive) => view.handle(ev, state, isLive));
  view.resize(1080, 1890);
  store.load([{ seq: 1, t: 1, kind: 'lanes', lanes: [], focused: 'main', muted }, { seq: 2, t: 1, kind: 'fleet.snapshot', chats: names.map((n) => row(n)) }]);
  let seq = 2;
  const push = (ev) => store.push({ seq: (seq += 1), t: 2, ...ev });
  const run = (seconds, look = () => {}) => {
    for (let t = 0; t < seconds; t += 0.05) {
      view.draw(0.05, null, 2);
      look(t);
    }
  };
  run(0.5);
  return { view, push, run };
}
test.each([[false], [true]])('a chat that finishes sends its name up to the tower in 6 to 8 seconds, muted: %p', (muted) => {
  const { view, push, run } = opened({ muted });
  push({ kind: 'fleet.change', chat: 'm:frost alarm', row: row('frost alarm', 'idle', { seen: false }) });
  run(0.1);
  const one = view.heralds[0];
  const { x, y } = view.homes.get('m:frost alarm');
  expect(Math.hypot(one.spot.x - x, one.spot.y - y)).toBeLessThan(80); // it sets out from its own house
  const words = new Set();
  run(9, () => one.in || words.add(one.node.textContent));
  expect([...words]).toEqual(['frost alarmhas finished']);
  expect(one.in - one.at).toBeGreaterThanOrEqual(6);
  expect(one.in - one.at).toBeLessThanOrEqual(8);
  expect(Math.hypot(one.spot.x - view.at.crown.x, one.spot.y - view.at.crown.y)).toBeLessThan(0.01);
  expect(view.souls.get('m:frost alarm').node.className).toBe('soul fresh');
});

test('three at once all fly, each under its own name', () => {
  const { view, push, run } = opened();
  for (const name of NAMES) push({ kind: 'fleet.change', chat: `m:${name}`, row: row(name, 'waiting') });
  const flown = new Set();
  run(4, () => view.heralds.forEach((one) => flown.add(one.node.textContent)));
  expect([...flown].sort()).toEqual(NAMES.map((n) => `${n}waits for you`));
});

test('an order to a chat only now being started waits for its house and flies down to it', () => {
  const { view, push, run } = opened();
  push({ kind: 'deed.start', call: 'c', deed: 'd', tool: 'chat_new', args: { name: 'dew alarm' } });
  run(3);
  expect([view.heralds.length, view.queue.length]).toEqual([0, 1]);
  push({ kind: 'fleet.change', chat: 'm:dew alarm', row: row('dew alarm') });
  run(9);
  const { x, y } = view.homes.get('m:dew alarm');
  const [one] = view.heralds;
  expect([one.chat, one.node.textContent]).toEqual(['m:dew alarm', 'dew alarmthe citadel orders']);
  expect(Math.hypot(one.spot.x - x, one.spot.y - y)).toBeLessThan(80);
});

test('a chat that dies out of the fleet, and one that tells right after an order, are both heard', () => {
  const { view, push, run } = opened();
  push({ kind: 'fleet.change', chat: 'm:frost alarm', row: null });
  push({ kind: 'chat.halted', chat: 'm:frost alarm', how: 'died', text: '' });
  push({ kind: 'deed.start', call: 'c', deed: 'd', tool: 'chat_send', chat: 'm:soil sensor drift' });
  push({ kind: 'chat.told', sender: 'soil sensor drift', text: 'dry' });
  const flown = new Set();
  run(4, () => view.heralds.forEach((one) => flown.add(one.node.textContent)));
  expect([...flown].sort()).toEqual(['frost alarmhas ended', 'soil sensor drifttells you', 'soil sensor driftthe citadel orders']);
});

test('nothing is drawn, and nothing breaks, while the painting for a new shape of window is not here', () => {
  const { view, run } = opened();
  let arrive;
  const asked = [];
  const blank = view.painter;
  view.painter = { has: (name) => name === 'up', load: (name) => (asked.push(name), new Promise((done) => (arrive = done))) };
  view.resize(1512, 982);
  run(1);
  expect([asked, view.world, view.realm]).toEqual([['wide'], null, null]);
  view.resize(0, 0); // folded away
  expect(view.screen).toEqual({ w: 1512, h: 982 });
  view.painter = blank;
  arrive();
});

test('he looked at it: its lantern goes out and nothing travels', () => {
  const { view, push, run } = opened();
  push({ kind: 'fleet.change', chat: 'm:frost alarm', row: row('frost alarm', 'idle', { seen: false }) });
  run(14);
  push({ kind: 'fleet.change', chat: 'm:frost alarm', row: row('frost alarm', 'idle', { seen: true }) });
  run(2);
  expect(view.souls.get('m:frost alarm').node.className).toBe('soul idle');
  expect([view.heralds.length, view.queue.length]).toEqual([0, 0]);
});

test('a reload puts everybody back where they stood', () => {
  let kept = null;
  const places = { read: () => kept, write: (what) => (kept = JSON.parse(JSON.stringify(what))) };
  const first = opened({ places });
  first.push({ kind: 'fleet.change', chat: 'm:frost alarm', row: null });
  first.run(1);
  first.push({ kind: 'fleet.change', chat: 'm:winter pruning', row: row('winter pruning') }); // takes the empty seat, the first
  first.run(1);
  const stood = ({ view }) => [...view.homes].map(([id, o]) => [id, o.x, o.y]);
  const was = stood(first);
  expect(was.map(([id]) => id)).toEqual(['m:winter pruning', 'm:irrigation schedule', 'm:soil sensor drift']);
  expect(stood(opened({ places, names: ['irrigation schedule', 'soil sensor drift', 'winter pruning'] }))).toEqual(was);
});
