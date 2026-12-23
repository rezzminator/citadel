// The conversations at the top edge: the button that wants a second press, and stepping from one to the next.
import { afterAll, beforeAll, expect, test } from 'bun:test';
import { armedFor, Lanes, press } from './lanes.js';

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

// ---- the names, on the little of a browser they touch
class Node {
  kids = [];
  setAttribute(name, value) { this[name] = value; }
  append(...kids) { this.kids.push(...kids); }
  replaceChildren(...kids) { this.kids = kids; }
  addEventListener(name, fn) { this[`on${name}`] = fn; }
  get children() { return this.kids; }
  querySelector() { return null; }
}
const was = Object.getOwnPropertyDescriptor(globalThis, 'document');
beforeAll(() => (globalThis.document = { createElement: () => new Node() }));
afterAll(() => (was ? Object.defineProperty(globalThis, 'document', was) : delete globalThis.document));

function named(live = true) {
  const sent = [], lanes = new Lanes(new Node(), new Node(), { live, onFocus: (id) => (sent.push(id), true), onEdit: (lane) => sent.push(`rename ${lane.id}`) });
  const at = (focused) => lanes.render({ lanes: ['a', 'b', 'c'].map((id) => ({ id, name: `lane ${id}`, waiting: 0, memory: 0 })), focused });
  at('a');
  return { lanes, sent, at };
}

test('two quick steps ask for the second conversation on, once; past the end there is none', async () => {
  const { lanes, sent } = named();
  expect([lanes.step(1), lanes.step(1), lanes.step(1)]).toEqual([true, true, false]);
  const by = Date.now() + 3000;
  while (!sent.length && Date.now() < by) await Bun.sleep(20);
  expect(sent).toEqual(['c']);
});

test.each([[true, ['b', 'rename c']], [false, []]])('a click asks for a conversation and a double-click renames the one clicked; live %p', (live, asked) => {
  const { lanes, sent } = named(live);
  lanes.tabs.kids[0].onclick(); // it is the open one
  lanes.tabs.kids[1].onclick();
  lanes.tabs.kids[2].ondblclick();
  expect(sent).toEqual(asked);
});

test('the last words said show on hover, and the button under his hand stays the same one', () => {
  const { lanes, at } = named();
  const [before] = lanes.tabs.kids;
  lanes.said.set('a', { who: 'voice', text: 'the frost has passed' });
  at('a');
  const [button] = lanes.tabs.kids;
  expect(button).toBe(before);
  expect(button.title).toBe('0 kept in memory · Citadel said: the frost has passed · Alt+1');
  at('a');
  expect(lanes.tabs.kids[0]).toBe(button);
});
