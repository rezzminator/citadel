import { expect, test } from 'bun:test';
import { leftOver, lineHeard, live, Outage } from './feed.js';
import { Store } from './store.js';

test('an engine that comes back alone is a calm banner, one that needs him is red with the reason', () => {
  const calm = ['Citadel is coming back… the call carries on by itself.', false];
  const gone = ['Citadel has not come back for a minute. Open Citadel from Spotlight; `uv run citadel status` says why.', true];
  const outage = new Outage();
  expect([0, 20000, 59999, 60000].map((at) => outage.down(1000 + at))).toEqual([calm, calm, calm, gone]);
  outage.back();
  expect(outage.down(90000)).toEqual(calm);
  expect(outage.down(91000, 'no API key')).toEqual(['no API key', true]);
  expect(outage.down(92000)).toEqual(['no API key', true]); // the keeper steps aside while it tries again
  outage.back();
  expect(outage.down(93000)).toEqual(calm);
});

test('a line that opens clears the banner, one that fails says why unless the engine is gone, one that closes leaves the reopening to the page the engine hears', () => {
  expect(['open', 'failed', 'closed', 'opening'].map((word) => lineHeard(word, false))).toEqual([null, 'detail', undefined, undefined]);
  expect(['open', 'failed', 'closed', 'opening'].map((word) => lineHeard(word, true))).toEqual([null, undefined, undefined, undefined]);
});

test('a reloaded page that meets its own old call opens a new one when the engine hangs that up', () => {
  const end = { kind: 'call.end', call: 'c-1', reason: 'disconnected' };
  const met = { call: 'c-1', at: 1000 };
  expect(leftOver(end, met, 3000)).toBe(true);
  expect(leftOver(end, met, 41000)).toBe(true); // the old page went without a goodbye
  expect(leftOver(end, null, 3000)).toBe(false); // the page opened its own call already
  expect(leftOver({ ...end, call: 'c-2' }, met, 3000)).toBe(false);
  expect(leftOver({ ...end, reason: 'ended by you' }, met, 3000)).toBe(false);
  expect(leftOver({ kind: 'fleet.change' }, met, 3000)).toBe(false);
  expect(leftOver(end, met, 70000)).toBe(false); // another window's call, closed later: this one stays silent
});

// The engine as `live` meets it: its state at `seq`, one open call, and sockets the test speaks through.
function engine() {
  const made = { seq: 10, sockets: [], held: null, fails: false };
  made.api = {
    async get(path) {
      const seq = made.seq;
      if (path === '/api/calls') return [{ call: 'c-1', lane: 'main', reason: null }];
      await made.held;
      if (made.fails) throw new Error('HTTP 500');
      return { seq, call: { call: 'c-1' }, lanes: { lanes: [{ id: 'main', name: 'Citadel', waiting: 0, memory: 0 }], focused: 'main', muted: false } };
    },
    call: async () => [{ seq: 3, t: 3, kind: 'call.start', call: 'c-1', lane: 'main' }],
    socket() {
      const ws = { close: () => ws.onclose() };
      made.sockets.push(ws);
      return ws;
    },
  };
  made.says = (data) => made.sockets.at(-1).onmessage({ data: JSON.stringify(data) });
  return made;
}

async function until(met, what) {
  for (let i = 0; i < 300; i += 1) {
    if (met()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`never happened: ${what}`);
}

test('a lane read again keeps what the socket brought meanwhile, and one that cannot be read starts a new socket', async () => {
  const store = new Store();
  const heard = [];
  const met = engine();
  const feed = await live(store, met.api, (word) => heard.push(word));
  await until(() => met.sockets.length === 1, 'the first socket');
  met.says({ hello: { pid: 1 } });
  let free;
  met.held = new Promise((r) => (free = r));
  const again = feed.reload();
  met.says({ seq: 11, t: 11, kind: 'user.typed', call: 'c-1', turn: 1, text: 'and the build?' });
  free();
  await again;
  expect(store.events.map((ev) => ev.seq)).toEqual([3, 11]);
  expect(store.state.lines.map((l) => l.text)).toEqual([undefined, 'and the build?']);
  expect(heard).toEqual(['connecting', 'live']);
  met.fails = true;
  await feed.reload();
  met.fails = false;
  met.seq = 11;
  await until(() => met.sockets.length === 2, 'a new socket after the failed read');
  met.says({ hello: { pid: 1 } });
  expect(heard).toEqual(['connecting', 'live', 'down', 'connecting', 'live']);
  feed.stop();
});
