// Writes spire.jsonl: an invented fleet of 45 chats in 9 projects, a call about it, and two minutes of its life. Run: bun fixtures/spire.js
const T0 = 1798000000;
const HOUR = 3600, DAY = 86400, MIN = 60;
// name, state (w working, a waits, f finished and not looked at, i idle, q quiet, e error, d dead), idle for
const FLEET = {
  '.professor': [['rebuild the release gate for macOS runners', 'w', 0], ['prompt law audit', 'f', 12 * MIN], ['handoff compaction frontier keeps its goals', 'a', 4 * MIN], ['engine sync mirrors', 'i', 5 * HOUR], ['fence journey on linux', 'w', 0], ['changelog wording', 'i', 2 * DAY], ['statusline rows', 'i', DAY], ['leak gate false positives', 'q', 38 * MIN], ['plugin marketplace', 'i', 3 * HOUR], ['spec interview v2', 'd', 6 * DAY]],
  'lighthouse': [['nightly backups', 'w', 0], ['disk space on the build box', 'i', 9 * HOUR], ['rotate the ssh keys', 'a', 21 * MIN], ['launch agents cleanup', 'i', 3 * DAY], ['tunnel drops after sleep', 'e', HOUR]],
  'storefront': [['checkout is slow on the second visit', 'w', 0], ['summer catalogue import', 'i', 2 * HOUR], ['tax rounding', 'f', 3 * MIN], ['search synonyms', 'i', DAY], ['refund emails', 'i', 4 * DAY], ['image sizes', 'w', 0], ['wishlist sharing', 'i', 6 * HOUR], ['old coupon table', 'd', 9 * DAY]],
  'field-notes': [['offline sync conflicts', 'w', 0], ['handwriting to text', 'i', 7 * HOUR], ['map tiles for the northern trail', 'f', 45 * MIN], ['photo captions', 'i', DAY], ['export to print', 'i', 2 * DAY], ['tide tables', 'i', 11 * HOUR]],
  'atlas': [['draw the river names along their course', 'w', 0], ['border label overlaps', 'a', 55 * MIN], ['projection picker', 'i', 5 * DAY], ['hillshade cache', 'i', 3 * HOUR], ['legend', 'i', 8 * HOUR]],
  'orchard': [['frost alarm', 'i', HOUR], ['irrigation schedule', 'w', 0], ['harvest forecast by row', 'f', 2 * HOUR], ['soil sensor drift', 'i', 2 * DAY]],
  'lantern': [['reading lamp firmware', 'i', 4 * HOUR], ['dimming curve', 'w', 0], ['battery estimate jumps at nine percent', 'i', DAY]],
  'signal-box': [['points interlock proof', 'q', 2 * HOUR], ['timetable parser', 'i', 6 * DAY], ['night service', 'w', 0]],
  'quill': [['sonnet meter checker', 'i', 13 * HOUR]],
};
const STATE = { w: 'working', a: 'waiting', f: 'idle', i: 'idle', q: 'quiet', e: 'error', d: 'dead' };
const rows = new Map();
for (const [project, chats] of Object.entries(FLEET)) for (const [name, s, idle] of chats) {
  const id = `here:${name}`;
  rows.set(name, { id, machine: 'here', name, state: STATE[s], dir: `~/projects/${project}`, project, engine: 'cc', model: 'some-model', last_prompt: null, since: T0 - idle - (idle ? 20 : 240), work: 1000000, ...(s === 'f' ? { seen: false } : s === 'i' ? { seen: true } : {}) });
}
const out = [];
const put = (t, kind, fields) => out.push({ seq: out.length + 1, t: T0 + t, kind, ...fields });
put(0, 'engine.start', { version: '0', pid: 1, port: 0 });
put(0, 'fleet.snapshot', { chats: [...rows.values()] });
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
  put(t, 'fleet.change', { chat: row.id, row });
};
let deed = 0;
const order = (t, name) => {
  deed += 1;
  put(t, 'deed.start', { call: 'c', deed, tool: 'chat_send', args: { chat: name, prompt: 'go on' }, chat: rows.get(name).id });
  put(t + 1, 'deed.end', { call: 'c', deed, tool: 'chat_send', ok: true, seconds: 1, result: 'sent', full: null, error: null });
  turn(t + 8, name, { state: 'working', seen: undefined });
};
// the first minute: one light comes, an order goes, then three come together
const story = (t) => {
  turn(t + 6, 'fence journey on linux', { state: 'idle', seen: false });
  talk(t + 14, 'What is soil sensor drift waiting for? If nothing, let it go on.', 'Nothing. It stopped two days ago after the second calibration run. I am telling it to go on now, and I will say when it is done.');
  order(t + 20, 'soil sensor drift');
  turn(t + 36, 'checkout is slow on the second visit', { state: 'waiting' });
  turn(t + 36.4, 'nightly backups', { state: 'idle', seen: false });
  turn(t + 36.8, 'draw the river names along their course', { state: 'error' });
  put(t + 48, 'error', { where: 'tool', text: 'The nightly backups host answered too late. I keep trying.' });
  put(t + 60, 'error', { where: 'tool', text: 'The nightly backups host answered too late. I keep trying.', over: true });
  order(t + 56, 'handoff compaction frontier keeps its goals');
};
story(0);
turn(66, 'fence journey on linux', { state: 'working', seen: undefined });
turn(66.1, 'checkout is slow on the second visit', { state: 'working' });
turn(66.2, 'nightly backups', { state: 'working', seen: undefined });
turn(66.3, 'draw the river names along their course', { state: 'working' });
turn(66.4, 'soil sensor drift', { state: 'idle', seen: true });
turn(66.5, 'handoff compaction frontier keeps its goals', { state: 'waiting' });
// a place comes and goes
const guest = { id: 'here:first light', machine: 'here', name: 'first light', state: 'working', dir: '~/projects/heron', project: 'heron', engine: 'cc', model: 'some-model', last_prompt: null, since: T0 + 74, work: 1, };
put(74, 'fleet.change', { chat: guest.id, row: guest });
put(96, 'fleet.change', { chat: guest.id, row: null });
story(100);
// the quiet between is part of it: the player skips what holds no event
const last = out.at(-1).t - T0;
for (let t = 2; t < last; t += 3) out.push({ t: T0 + t, kind: 'still' });
out.sort((a, b) => a.t - b.t).forEach((e, i) => (e.seq = i + 1));
await Bun.write(new URL('./spire.jsonl', import.meta.url), `${out.map((e) => JSON.stringify(e)).join('\n')}\n`);
console.log(out.length, 'events,', [...rows.values()].length, 'chats');
