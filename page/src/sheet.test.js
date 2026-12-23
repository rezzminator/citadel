// The panel: what it tells of a chat now and then, what it asks the engine again, and which keys and samples act.
import { afterAll, beforeAll, expect, test } from 'bun:test';
import { History } from './history.js';
import { High } from './high.js';
import { Sheet } from './sheet.js';
import { blank } from './store.js';

// the little of a browser it touches
class Node {
  kids = [];
  style = { setProperty() {} };
  scrollTop = 0;
  constructor(tag) { this.tag = tag; }
  setAttribute(name, value) { this[name] = value; }
  addEventListener(name, fn) { this[`on${name}`] = fn; }
  append(...kids) { this.kids.push(...kids); }
  replaceChildren(...kids) { this.kids = kids; }
  get children() { return this.kids; }
  get all() { return this.kids.flatMap((k) => (k instanceof Node ? [k, ...k.all] : [])); }
  get textContent() { return this.kids.map((k) => k?.textContent ?? String(k)).join(''); }
  set textContent(text) { this.kids = [text]; }
  contains(one) { return one === this || this.all.includes(one); }
  get isConnected() { return true; }
  querySelector(at) { return this.all.find((k) => `.${k.className}` === at) ?? null; }
  querySelectorAll() { return this.all.filter((k) => k.tag === 'button' || k.tag === 'a'); }
  focus() { document.activeElement = this; }
}
const was = ['document', 'Audio'].map((n) => [n, Object.getOwnPropertyDescriptor(globalThis, n)]);
let players;
beforeAll(() => {
  const byId = {};
  globalThis.document = { activeElement: null, createElement: (tag) => new Node(tag), getElementById: (id) => (byId[id] ??= new Node('p')) };
  globalThis.Audio = class {
    constructor() { players.push(this); }
    async play() { this.playing = true; }
    pause() { this.playing = false; }
  };
});
afterAll(() => {
  for (const [name, had] of was) had ? Object.defineProperty(globalThis, name, had) : delete globalThis[name];
});

const settled = () => Bun.sleep(0);
function open(name, what, { past = false, now = 1000, live = true, api = {}, settings } = {}) {
  players = [];
  const asked = [], state = { ...blank(), settings }, history = new History();
  state.rows.set('here:pears', { id: 'here:pears', machine: 'here', project: 'orchard', state: 'working', since: 900, model: 'm', last_prompt: 'prune them' });
  history.load({ from: 0, seq: 1, gaps: [], chats: { 'here:pears': { name: 'pears', project: 'orchard', machine: 'here', stretches: [[100, 900, 'idle', true], [900, null, 'working', true]] } }, answers: [], orders: [] });
  const door = { store: { state }, live, history, links: () => [], now: () => now, past: () => past, sound: { on: true },
    api: { key: 'k', get: async (path) => (asked.push(path), api.get?.(path) ?? {}), request: async (_, path) => (asked.push(path), { blob: async () => new Blob([path]) }) },
    act: { settings: async (what) => (asked.push(what), null), shut() {}, watch() {}, talk() {} } };
  const sheet = new Sheet(new Node('aside'), door);
  sheet.open(name, what);
  const press = (text) => sheet.root.querySelectorAll().find((b) => (b['aria-label'] ?? b.textContent) === text).onclick();
  return { sheet, state, asked, press, text: () => sheet.root.textContent };
}

test('a chat is told as it stands now, and looking back as it stood then', () => {
  expect(open('chat', 'here:pears').text()).toContain('It has worked for 1 min.');
  const then = open('chat', 'here:pears', { past: true, now: 700 });
  expect(then.text()).toContain('It has rested for 10 min.');
  expect(then.text()).not.toContain('prune them'); // that came later
  expect(then.asked).toEqual([]);
  expect(open('chat', 'here:pears', { past: true, now: 50 }).text()).toContain('It was not open then.');
});

test('a chat that answers is asked again, and its last words stand until the new ones come', async () => {
  const said = ['the first', '', 'the third'];
  const { sheet, asked, text } = open('chat', 'here:pears', { api: { get: () => ({ last: said.shift() }) } });
  const read = () => /Its last answer(.*)What it was/.exec(text())[1];
  expect(read()).toBe('Reading it…');
  await settled();
  expect(read()).toBe('the first');
  sheet.refresh();
  expect(read()).toBe('the first');
  await settled();
  expect(read()).toBe('It has not finished an answer yet.');
  expect(asked).toEqual(['/api/chat?id=here%3Apears', '/api/chat?id=here%3Apears']);
});

test('a control keeps the focus when the panel is drawn again, and closing gives it back to what opened it', () => {
  const opener = (document.activeElement = new Node('button')), { sheet, press } = open('more');
  sheet.root.querySelectorAll()[1].focus();
  sheet.draw();
  expect(document.activeElement).toBe(sheet.root.querySelectorAll()[1]);
  press('Limitswhat is used, when it comes back');
  sheet.close();
  expect(document.activeElement).toBe(opener);
});

test('a limit learnt from a refusal is told as one', () => {
  const { sheet, state } = open('limits');
  state.quota = { provider: 'P', model: 'models/x', meters: [{ label: 'tokens a minute', counts: 'tokens', used: 90, line: 80, published: 100, basis: 'refused', basis_t: 0, steps: [], hold: null }] };
  sheet.draw();
  expect(sheet.root.textContent).toContain('90 tokens used, above the line of 80.');
  expect(sheet.root.textContent).toContain('The provider publishes 100; at ');
});

const VOICES = { voice: 'Ash', adapter: 'a', model: 'm', voices: ['Ash', 'Elm', 'Oak'].map((id) => ({ id, word: 'warm' })) };
test('the voice clicked last is sent, once, when the clicks stop', async () => {
  const { asked, press } = open('voice', null, { settings: VOICES });
  press('Elmwarm');
  press('Oakwarm');
  expect(asked).toEqual([]);
  const by = Date.now() + 3000;
  while (!asked.length && Date.now() < by) await Bun.sleep(20);
  expect(asked).toEqual([{ voice: 'Oak' }]);
});

test('one sample plays at a time, and Stop and closing end it; hearing takes no voice', async () => {
  const { sheet, asked, press } = open('voice', null, { settings: VOICES });
  press('Hear Elm');
  press('Hear Oak');
  await settled();
  expect(players.map((p) => Boolean(p.playing))).toEqual([false, true]);
  press('Stop Oak');
  expect(players[1].playing).toBe(false);
  press('Hear Ash');
  await settled();
  sheet.close();
  expect(players.map((p) => Boolean(p.playing))).toEqual([false, false, false]);
  expect(asked).toEqual(['Elm', 'Oak', 'Ash'].map((id) => `/api/voice?voice=${id}`));
});

test('a chat that needs him keeps its button while its words change', () => {
  const picked = [], high = new High({ onPick: (id) => picked.push(id) }), c = (id, time) => ({ id, name: id, project: 'orchard', look: 'waiting', since: 0, time });
  high.chats([c('pears', 5)], null);
  const [entry] = high.needs.children;
  high.chats([c('pears', 6), c('figs', 1)], null);
  expect(high.needs.children[0]).toBe(entry);
  expect(high.needs.children.map((li) => li.textContent)).toEqual(['pearsorchard· waits for you, 6 s', 'figsorchard· waits for you, 1 s']);
  entry.children[0].onclick();
  expect(picked).toEqual(['pears']);
  high.chats([], 100, false);
  expect(high.rest.textContent).toBe('Nobody watched then.');
});
