// The land keeps everyone's place, and what happens sends its light. Drawn on nothing: only who stands where and what travels.
import { afterAll, beforeAll, expect, test } from 'bun:test';
import { Scene } from './scene.js';

const NAMES = ['document', 'addEventListener', 'devicePixelRatio'], was = NAMES.map((n) => [n, Object.getOwnPropertyDescriptor(globalThis, n)]);
const pen = new Proxy({}, { get: (_, name) => (name === 'measureText' ? (text) => ({ width: text.length * 8 }) : () => pen), set: () => true });
function element() {
  return { style: { cssText: '' }, dataset: {}, children: [], scrollTop: 0, setAttribute() {}, getAttribute: () => null, append() {}, addEventListener() {}, querySelectorAll: () => [], replaceChildren(...kids) { this.children = kids; }, cloneNode: element, replaceWith() {}, getContext: (kind) => (kind === '2d' ? pen : null) };
}
const warn = console.warn;
beforeAll(() => {
  console.warn = () => {}; // it says that it paints plainly here
  Object.defineProperty(globalThis, 'document', { configurable: true, value: { createElement: element, documentElement: element(), hidden: false } });
  Object.defineProperty(globalThis, 'addEventListener', { configurable: true, value: () => {} });
  Object.defineProperty(globalThis, 'devicePixelRatio', { configurable: true, value: 1 });
});
afterAll(() => {
  console.warn = warn;
  for (const [name, had] of was) had ? Object.defineProperty(globalThis, name, had) : delete globalThis[name];
});

const chat = (id, project = 'orchard', look = 'idle') => ({ id: `here:${id}`, name: id, project, look, says: '', time: 60 });
const history = { pieces: () => [] };
function land(more = {}) {
  const scene = new Scene(element(), element(), { history, onPick() {}, onLayout() {}, onScroll() {}, ...more });
  scene.resize(1202, 1310);
  return scene;
}
const seats = (scene) => scene.halls.map((h) => [h.project, h.chats]);

test('a chat keeps its seat while others come and go, a newcomer takes the free one, and a reload finds them there', () => {
  let kept = null;
  const places = { read: () => kept, write: (what) => (kept = structuredClone(what)) }, scene = land({ places });
  scene.cast([chat('pears'), chat('apples'), chat('plums', 'orchard', 'waiting'), chat('tides', 'harbour')]);
  expect(seats(scene)).toEqual([['orchard', ['here:plums', 'here:apples', 'here:pears']], ['harbour', ['here:tides']]]);
  scene.cast([chat('pears'), chat('plums'), chat('tides', 'harbour')]);
  expect(seats(scene)[0]).toEqual(['orchard', ['here:plums', null, 'here:pears']]);
  scene.cast([chat('pears'), chat('plums'), chat('figs', 'orchard', 'working'), chat('tides', 'harbour')]);
  const now = [['orchard', ['here:plums', 'here:figs', 'here:pears']], ['harbour', ['here:tides']]];
  expect(seats(scene)).toEqual(now);
  const again = land({ places });
  again.cast([chat('figs'), chat('pears'), chat('tides', 'harbour'), chat('plums')]);
  expect(seats(again)).toEqual(now);
});

test('looking back moves nobody for good', () => {
  const written = [], scene = land({ places: { read: () => null, write: (what) => written.push(JSON.stringify(what)) } });
  scene.cast([chat('pears'), chat('apples')]);
  const before = written.at(-1);
  scene.past = true;
  scene.cast([chat('old', 'attic')]);
  expect([written.at(-1), seats(scene)]).toEqual([before, [['attic', ['here:old']]]]);
  scene.past = false;
  scene.cast([chat('pears'), chat('apples'), chat('old', 'attic'), chat('hay', 'barn'), chat('straw', 'barn')]);
  expect(scene.halls.map((h) => h.project)).toEqual(['orchard', 'barn', 'attic']); // as if the attic were new: the larger first
});

const row = (state, seen = true) => ({ id: 'here:pears', state, seen });
const link = (last, from = 'here:apples') => ({ from, to: 'here:pears', last });
const change = (state, seen) => ({ kind: 'fleet.change', chat: 'here:pears', row: row(state, seen) });
const deed = (tool) => ({ kind: 'deed.start', tool, chat: 'here:pears', args: {} });
test.each([
  ['a chat that waits', change('waiting'), [['here:pears', 'up']]],
  ['a chat that finished', change('idle', false), [['here:pears', 'up']]],
  ['a chat that goes on', change('working'), []],
  ['an order', deed('chat_send'), [['here:pears', 'down']]],
  ['a question that comes back', deed('chat_read'), [['here:pears', 'down and back']]],
  ['a message between chats', { kind: 'fleet.links', links: [link(70)] }, [['here:pears', 'from here:apples']]],
  ['a first message between chats', { kind: 'fleet.links', links: [link(50), link(70, 'here:plums')] }, [['here:pears', 'from here:plums']]],
  ['a message told again', { kind: 'fleet.links', links: [link(50)] }, []],
  ['one message, of a pair that also wrote in another way before,', { kind: 'fleet.links', links: [link(70), link(40)] }, [['here:pears', 'from here:apples']]],
  ['a message to itself', { kind: 'fleet.links', links: [link(70, 'here:pears')] }, []],
  ['an old message of a pair not known', { kind: 'fleet.links', links: [link(50), link(40, 'here:plums')] }, []],
])('%s sends its light', (_, ev, lights) => {
  const scene = land(), state = { rows: new Map([['here:pears', row('working')]]) };
  scene.cast([chat('pears'), chat('apples'), chat('plums')]);
  scene.handle({ kind: 'reset' }, state, false, [link(50)]);
  scene.handle(ev, state, true, []);
  expect(scene.motes.map((m) => [m.chat, m.from ? `from ${m.from}` : m.up ? 'up' : m.back ? 'down and back' : 'down'])).toEqual(lights);
});

test('the first messages ever seen send a light only when just written', () => {
  const scene = land(), rows = new Map([['here:pears', row('working')]]);
  scene.cast([chat('pears'), chat('apples'), chat('plums')]);
  scene.handle({ kind: 'reset' }, { rows }, false, []);
  scene.handle({ kind: 'fleet.links', t: 1000, links: [link(995), link(400, 'here:plums')] }, { rows }, true, []);
  expect(scene.motes.map((m) => m.from)).toEqual(['here:apples']);
});

const VIEW = { now: 1000, signal: { voice: new Uint8Array(64), voiceLevel: 0, userLevel: 0 } };
test('a light travels to a chat of the same hall and arrives', () => {
  const scene = land();
  scene.cast([chat('pears'), chat('apples')]);
  scene.send({ chat: 'here:pears', from: 'here:apples', color: [1, 1, 1] });
  for (let i = 0; i < 100; i += 1) scene.draw(0.1, VIEW);
  expect([scene.motes, scene.traces]).toEqual([[], []]);
  expect(scene.n).toBeGreaterThan(0);
});

test('while the graphics context is lost the window can change its size and chats can come', () => {
  const scene = land();
  scene.light = null;
  scene.resize(1920, 1080);
  scene.cast(Array.from({ length: 200 }, (_, i) => chat(`c${i}`))); // too many for the size it stood at
  expect([scene.width, scene.u, scene.plan.seats.size, scene.draw(0.1, VIEW)]).toEqual([1920, 1, 200, false]);
});

test('the chats below what the window shows are counted', () => {
  const scene = land();
  scene.resize(1202, 700);
  scene.cast(Array.from({ length: 60 }, (_, i) => chat(`c${String(i).padStart(2, '0')}`)));
  // two columns of thirty, and nine rows of each in view
  expect([scene.below().length, scene.below()[0].id]).toEqual([42, 'here:c09']);
});
