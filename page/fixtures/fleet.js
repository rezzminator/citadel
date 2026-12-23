// Writes what the page shows with ?fixture=1: fleet.jsonl, an invented fleet of 45 chats in 9 projects, a call about it
// and two minutes of its life; and history.json, its three days before that. Run: bun fixtures/fleet.js
const T0 = 1798000000;
const HOUR = 3600, DAY = 86400, MIN = 60;
let seed = 11;
const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
// name, state (w working, a waits, f finished and not looked at, i idle, q quiet, e error, d dead), for how long
const FLEET = {
  harbour: [['tide tables', 'w', 12 * MIN], ['map tiles for the northern trail', 'a', 4 * MIN], ['night build', 'w', 95], ['search index', 'f', 12 * MIN], ['refunds', 'i', 5 * HOUR], ['door codes', 'i', 2 * DAY], ['menu photos', 'i', DAY], ['seat map', 'q', 38 * MIN], ['voice notes', 'i', 3 * HOUR], ['old import', 'd', 6 * DAY]],
  storefront: [['checkout is slow on the second visit', 'w', 140], ['summer catalogue import', 'i', 2 * HOUR], ['tax rounding', 'f', 3 * MIN], ['search synonyms', 'i', DAY], ['refund emails', 'i', 4 * DAY], ['image sizes', 'w', 3 * HOUR], ['wishlist sharing', 'i', 6 * HOUR], ['old coupon table', 'd', 9 * DAY]],
  'field notes': [['offline sync conflicts', 'w', 9 * MIN], ['handwriting to text', 'i', 7 * HOUR], ['trail photos', 'f', 45 * MIN], ['photo captions', 'i', DAY], ['export to print', 'i', 2 * DAY], ['rain gauge', 'i', 11 * HOUR]],
  lighthouse: [['nightly backups', 'w', 6 * MIN], ['disk space on the build box', 'i', 9 * HOUR], ['rotate the keys', 'a', 21 * MIN], ['launch agents cleanup', 'i', 3 * DAY], ['tunnel drops after sleep', 'e', HOUR]],
  atlas: [['draw the river names along their course', 'w', 40], ['border label overlaps', 'i', 55 * MIN], ['projection picker', 'i', 5 * DAY], ['hillshade cache', 'i', 3 * HOUR], ['legend', 'i', 8 * HOUR]],
  orchard: [['frost alarm', 'i', HOUR], ['irrigation schedule', 'w', 70], ['harvest forecast by row', 'f', 2 * HOUR], ['soil sensor drift', 'i', 2 * DAY]],
  lantern: [['reading lamp firmware', 'i', 4 * HOUR], ['dimming curve', 'w', 4 * MIN], ['battery estimate jumps at nine percent', 'i', DAY]],
  'signal box': [['points interlock proof', 'i', 2 * HOUR], ['timetable parser', 'i', 6 * DAY], ['night service', 'w', 25 * MIN]],
  quill: [['sonnet meter checker', 'i', 13 * HOUR]],
};
const STATE = { w: 'working', a: 'waiting', f: 'idle', i: 'idle', q: 'quiet', e: 'error', d: 'dead' };
const rows = new Map();
for (const [project, chats] of Object.entries(FLEET)) for (const [name, s, since] of chats) {
  rows.set(name, { id: `here:${name}`, machine: 'here', name, state: STATE[s], dir: `~/projects/${project}`, project, engine: 'cc', model: 'some-model', last_prompt: `Go on with ${name}.`, since: T0 - since, work: 1000000, ...(s === 'f' ? { seen: false } : s === 'i' ? { seen: true } : {}) });
}

// -- the three days before --
const from = T0 - 3 * DAY, chats = {}, answers = [];
// he works from noon to early morning: a turn is the likelier the later it is in his day
const awake = (t) => { const h = ((t - T0) / HOUR + 4.4 + 240) % 24; return h > 12 || h < 5 ? 1 : 0.12; };
const live = (row, begin, end) => {
  const stretches = [];
  let t = begin;
  while (t < end) {
    const turn = Math.exp(rnd() * 3.4 + 3), rest = Math.exp(rnd() * 5.6 + 3) / awake(t);
    if (t + turn >= end) break;
    stretches.push([Math.round(t), Math.round(t + turn), 'working', true]);
    if (rnd() < 0.2) answers.push([Math.round(t + turn), row.id, `The step on ${row.name} is done and its checks pass.`]);
    t += turn;
    stretches.push([Math.round(t), Math.round(Math.min(end, t + rest)), 'idle', true]);
    t += rest;
  }
  if (stretches.length) stretches.at(-1)[1] = Math.round(end);
  chats[row.id] = { name: row.name, project: row.project, machine: row.machine, stretches };
  return stretches;
};
for (const row of rows.values()) {
  const now = row.state === 'idle' && row.seen === false ? 'unseen' : row.state;
  live(row, Math.max(from, row.since - 3 * DAY * rnd()), Math.max(from, row.since)).push([Math.round(row.since), null, now, true]);
}
for (const [i, name] of ['first draft', 'colour proofs', 'ferry times', 'crate sizes', 'bell schedule', 'pump curve', 'shelf plan', 'route finder', 'paper sizes', 'ink order', 'kiln log', 'spine text'].entries()) {
  const begin = from + rnd() * 2.4 * DAY;
  live({ id: `here:${name}`, name, project: ['harbour', 'atlas', 'quill', 'orchard'][i % 4], machine: 'here' }, begin, begin + DAY * (0.1 + rnd() * 0.5));
}
answers.sort((a, b) => a[0] - b[0]);
await Bun.write(new URL('./history.json', import.meta.url), `${JSON.stringify({ from, seq: 0, gaps: [[T0 - 1.9 * DAY, T0 - 1.86 * DAY]], chats, answers, orders: [] })}\n`);

// -- the call, and two minutes --
const out = [];
const put = (t, kind, fields) => out.push({ t: T0 + t, kind, ...fields });
put(0, 'engine.start', { version: '0', pid: 1, port: 0 });
put(0, 'fleet.snapshot', { chats: [...rows.values()] });
put(0, 'quota', { adapter: 'invented', provider: 'Somewhere', model: 'some-model', meters: [{ limit: 'minute', label: 'Tokens a minute', counts: 'tokens', seconds: 60, published: 65000, line: 65000, basis: 'published', basis_t: null, highest: 41000, highest_t: T0, used: 21400, steps: [[T0 + 30, 9000], [T0 + 58, 0]], hold: null, source: '' }] });
put(0, 'fleet.links', { links: [{ from: 'here:tide tables', to: 'here:night build', kind: 'call', count: 2, last: T0 - 900, text: 'The tables are in, build on them.' }], hour: {}, unplaced: 0, gone: [], fault: null });
put(0, 'call.start', { call: 'c', lane: 'main', mode: 'audio', model: 'some-model', voice: 'Kore', adapter: 'invented', context: 128000, trigger: 0 });
put(0.1, 'session.state', { call: 'c', state: 'ready', detail: null });
let turns = 0;
// words as they come: his whole sentence, then the answer a few words at a time
const talk = (t, asked, said) => {
  turns += 1;
  put(t, 'user.speaking', { call: 'c', on: true });
  put(t + 2.2, 'user.speaking', { call: 'c', on: false });
  put(t + 2.4, 'user.words', { call: 'c', turn: turns, text: asked, add: asked, final: true });
  put(t + 3, 'voice.speaking', { call: 'c', turn: turns, on: true });
  const words = said.split(' ');
  for (let i = 3; i < words.length + 3; i += 3) put(t + 3 + i * 0.28, 'voice.words', { call: 'c', turn: turns, text: words.slice(0, i).join(' '), add: words.slice(i - 3, i).join(' ') });
  put(t + 3.4 + words.length * 0.28, 'voice.speaking', { call: 'c', turn: turns, on: false });
};
const turn = (t, name, change) => {
  const row = { ...rows.get(name), since: T0 + t, ...change };
  rows.set(name, row);
  put(t, 'fleet.change', { chat: row.id, row, changed: ['state'] });
};
let deed = 0;
const does = (t, tool, name, args) => {
  deed += 1;
  put(t, 'deed.start', { call: 'c', deed, tool, args, chat: name ? rows.get(name).id : null });
  put(t + 1.2, 'deed.end', { call: 'c', deed, tool, ok: true, seconds: 1.2, result: 'done', full: null, error: null });
};
const order = (t, name) => {
  does(t, 'chat_send', name, { chat: name, prompt: 'Go on from where you stopped, and say when it is done.' });
  turn(t + 5, name, { state: 'working', seen: undefined });
};
// a minute: one light comes, a look over the fleet, a question and an order go, then three come together
const story = (t) => {
  turn(t + 4, 'night build', { state: 'idle', seen: false });
  talk(t + 12, 'What is soil sensor drift waiting for? If nothing, let it go on.', 'Nothing. It stopped two days ago, after the second calibration run. I am telling it to go on now, and I will say when it is done.');
  does(t + 14.6, 'fleet', null, {});
  does(t + 16, 'chat_read', 'soil sensor drift', { chat: 'soil sensor drift', what: 'last' });
  order(t + 22, 'soil sensor drift');
  put(t + 30, 'fleet.links', { links: [{ from: 'here:tide tables', to: 'here:night build', kind: 'call', count: 3, last: T0 + t + 30, text: 'Checked: the third table was off by an hour.' }], hour: {}, unplaced: 0, gone: [], fault: null });
  turn(t + 38, 'checkout is slow on the second visit', { state: 'waiting' });
  turn(t + 39, 'nightly backups', { state: 'idle', seen: false });
  turn(t + 40, 'draw the river names along their course', { state: 'error' });
  put(t + 48, 'error', { where: 'tool', text: 'The nightly backups host answered too late. I keep trying.' });
  order(t + 54, 'map tiles for the northern trail');
  put(t + 60, 'error', { where: 'tool', text: 'The nightly backups host answered too late. I keep trying.', over: true });
};
story(0);
turn(66, 'night build', { state: 'working', seen: undefined });
turn(66.1, 'checkout is slow on the second visit', { state: 'working' });
turn(66.2, 'nightly backups', { state: 'working', seen: undefined });
turn(66.3, 'draw the river names along their course', { state: 'working' });
turn(66.4, 'soil sensor drift', { state: 'idle', seen: true });
turn(66.5, 'map tiles for the northern trail', { state: 'waiting' });
// a project comes and goes
const guest = { id: 'here:first light', machine: 'here', name: 'first light', state: 'working', dir: '~/projects/heron', project: 'heron', engine: 'cc', model: 'some-model', last_prompt: null, since: T0 + 74, work: 1 };
put(74, 'fleet.change', { chat: guest.id, row: guest, changed: ['new'] });
put(96, 'fleet.change', { chat: guest.id, row: null, changed: ['gone'] });
story(100);
// the quiet between is part of it: the player skips what holds no event
const last = out.at(-1).t - T0;
for (let t = 2; t < last; t += 3) out.push({ t: T0 + t, kind: 'still' });
out.sort((a, b) => a.t - b.t);
await Bun.write(new URL('./fleet.jsonl', import.meta.url), `${out.map((e, i) => JSON.stringify({ seq: i + 1, ...e })).join('\n')}\n`);
console.log(out.length, 'events,', rows.size, 'chats');
