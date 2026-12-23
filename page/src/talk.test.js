// The words beside the tower: what brings them up and for how long, and the button that wants a second press.
import { afterAll, beforeAll, expect, test } from 'bun:test';
import { Store } from './store.js';
import { armedFor, press, staysFor, Talk, wakes } from './talk.js';

const { state } = new Store();
test.each([
  [{ kind: 'user.words' }, true, 14],
  [{ kind: 'voice.words' }, true, 14],
  [{ kind: 'deed.start' }, true, 14],
  [{ kind: 'chat.told' }, true, 14],
  [{ kind: 'error', where: 'fleet' }, true, 40],
  [{ kind: 'error', where: 'fleet', over: true }, false, 40],
  [{ kind: 'fleet.fault', error: 'timed out' }, true, 40],
  [{ kind: 'fleet.fault', error: null }, false, 40],
  [{ kind: 'fleet.change' }, false, 14],
])('%o brings the words up: %p, for %i s', (ev, up, seconds) => {
  expect([wakes(ev, state), staysFor(ev)]).toEqual([up, seconds]);
});

test.each([
  // armed before, lane pressed, now, armed after, sent
  [null, 'a', 1000, { lane: 'a', until: 4000 }, false],
  [{ lane: 'a', until: 4000 }, 'a', 2500, null, true],
  [{ lane: 'a', until: 4000 }, 'a', 4000, { lane: 'a', until: 7000 }, false], // too late: armed again
  [{ lane: 'a', until: 4000 }, 'b', 2500, { lane: 'b', until: 5500 }, false], // another lane's button arms that one
])('start over pressed with %p on %p at %p', (armed, lane, now, after, sent) => {
  expect(press(armed, lane, now)).toEqual({ armed: after, send: sent });
});

test.each([
  [{ lane: 'a', until: 4000 }, 'a', 3999, true],
  [{ lane: 'a', until: 4000 }, 'a', 4000, false],
  [{ lane: 'a', until: 4000 }, 'b', 1000, false],
  [null, 'a', 0, false],
])('armed %p reads for %p at %p as %p', (armed, lane, now, want) => {
  expect(armedFor(armed, lane, now)).toBe(want);
});

// ---- the conversations' names, on the little of a browser they touch
class Node {
  constructor() {
    const names = new Set();
    Object.assign(this, { kids: [], own: names, classList: { add: (n) => names.add(n), remove: (n) => names.delete(n), contains: (n) => names.has(n), toggle: (n, on) => (on ? names.add(n) : names.delete(n)) } });
  }
  setAttribute(name, value) { this[name] = value; }
  append(...kids) { this.kids.push(...kids); }
  replaceChildren(...kids) { this.kids = kids; }
  addEventListener() {}
  matches() { return false; }
  querySelector(at) { return at.startsWith('#') ? (this[at] ??= new Node()) : at === '.now' ? this.now ?? null : null; }
  querySelectorAll(at) { return this.kids.filter((k) => at === '.lane' && /^lane/.test(k.className)); }
}
const was = Object.getOwnPropertyDescriptor(globalThis, 'document');
beforeAll(() => (globalThis.document = { createElement: () => new Node() }));
afterAll(() => (was ? Object.defineProperty(globalThis, 'document', was) : delete globalThis.document));

const LANES = ['a', 'b', 'c'].map((id) => ({ id, name: `lane ${id}`, waiting: 0, memory: 0 }));
function talking() {
  const sent = [];
  const talk = new Talk(new Node(), { live: true, onFocus: (id) => (sent.push(id), true) });
  const at = (focused) => talk.render({ lanes: { lanes: LANES, focused } });
  at('a');
  return { talk, sent, at };
}

test('two quick steps ask for the second conversation on, once; past the end there is none', async () => {
  const { talk, sent } = talking();
  expect([talk.step(1), talk.step(1), talk.step(1)]).toEqual([true, true, false]);
  const by = Date.now() + 3000;
  while (!sent.length && Date.now() < by) await Bun.sleep(20);
  expect(sent).toEqual(['c']);
});

test('the last words said show on hover without the names being drawn again', () => {
  const { talk, at } = talking();
  const [button] = talk.head.kids.flat();
  talk.said.set('a', { who: 'voice', text: 'the frost has passed' });
  at('a');
  expect(talk.head.kids.flat()[0]).toBe(button);
  expect(button.title).toBe('0 kept in memory · Citadel said: the frost has passed · Alt+1 · double-click to rename');
});

test('a line begun before the words were called up shows with them', () => {
  const { talk } = talking();
  talk.list.now = new Node();
  talk.handle({ kind: 'voice.words' }, state);
  expect([talk.root.classList.contains('passing'), talk.list.now.classList.contains('fresh')]).toEqual([true, true]);
});
