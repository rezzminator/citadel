// The page's entry: reads how it was opened, builds the parts, and runs the frame loop.
//
//   /#k={token}            live: the engine's events as they happen
//   /?replay={call}#k=…    a recorded call, played back
//   /?fixture=1            the invented fleet shipped with the page; needs no engine

import './style.css';
import { Store, seed } from './store.js';
import { Api, live, leftOver, lineHeard, Outage, Player, lines } from './feed.js';
import { History } from './history.js';
import { lostOf, needs, read } from './fleet.js';
import { Scene } from './scene.js';
import { High } from './high.js';
import { Lanes } from './lanes.js';
import { Sheet } from './sheet.js';
import { Record } from './record.js';
import { Chronicle } from './chronicle.js';
import { Sound } from './sound.js';
import { Meter, reading } from './hearing.js';
import { Signal, Line } from './voice.js';
import { report } from './window.js';
import { NARROW } from './plan.js';

const query = new URLSearchParams(location.search);
// The key is kept for every tab of this browser, so a plain http://127.0.0.1:4711 tab works too; a restart rotates it.
const key = new URLSearchParams(location.hash.slice(1)).get('k') ?? localStorage.getItem('citadel.key');
if (key) localStorage.setItem('citadel.key', key);
const mode = query.has('fixture') ? 'fixture' : query.has('replay') ? 'replay' : 'live';
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;

const $ = (id) => document.getElementById(id);
const store = new Store();
const history = new History();
const api = new Api(key);
const sound = new Sound();
const signal = new Signal();
let player = null;
let line = null;
let record = null;
let links = []; // who wrote to whom in the last day
let past = null; // the moment looked back to; null = now
let held = null; // the chat whose panel is open
let opening = false; // the page's line is on its way
let conn = 'connecting'; // connecting, live, down or refused
let refused = null; // when the engine turned this page away
let called = false; // the page has looked once whether it is the one to open a line
let met = null; // the call that was open as the page came up: {call, at}
const outage = new Outage(); // the engine gone, and what the banner says of it
let feed = null; // the live feed: { stop, reload }
let shown = null; // the lane whose conversation the page shows
let hearing = null; // what the engine hears of his microphone; its level is null while no page's line reaches it
let unheard = null; // when that began
let mutedWas = null; // lanes.muted as the last event left it: true -> false chimes
const SAID_KEY = 'citadel.said';
const PLACES_KEY = 'citadel.halls';

function banner(text, calmly = false) {
  $('banner').hidden = !text;
  $('banner').textContent = text ?? '';
  $('banner').classList.toggle('calm', calmly);
}
// what an action failed with, said for a while
function failed(err) {
  if (outage.since) return; // the outage's own banner stands
  banner(err.message);
  setTimeout(() => outage.since || banner(null), 9000);
}

const act = {
  // Mute puts the call to sleep and keeps it asleep, across a reload and a restart: nothing goes to Google, and the
  // page's line stays open to the engine, which listens on this Mac for the wake word alone. Unmuting wakes it on
  // that line; a line is opened only when none is.
  async mute() {
    if (mode !== 'live') return;
    const muted = !store.state.lanes.muted;
    if ((await send('/api/mute', { muted })) && !muted && !line?.open) await act.call();
  },
  // The tower: with no call open and nothing muted it opens one, else it mutes and wakes.
  tower() {
    if (mode !== 'live') return; // a recording opens no line
    const { call, lanes } = store.state;
    return !lanes.muted && !(call && call.end === null) && !line?.open ? act.call() : act.mute();
  },
  focus: (lane) => send('/api/focus', { lane }),
  talk(open = $('talk').hidden) {
    if (open && sheet.name) sheet.close(); // a chat he holds stays held: “this chat” is what he talks about
    $('talk').hidden = !open;
    if (open) {
      chronicle.bottom(true);
      if (!$('talk').contains(document.activeElement)) $('talk').focus({ preventScroll: true });
    }
    stand();
  },
  open(name, what) {
    $('talk').hidden = true;
    sheet.open(name, what);
    stand();
  },
  shut() {
    if (sheet.name) sheet.close();
    if (held) act.pick(null);
    stand();
  },
  // Opens the page's audio line: the engine puts it on the focused lane.
  async call() {
    const ctx = sound.wake();
    if (line?.open) return;
    line ??= new Line(api, signal, ctx, (word, detail) => {
      opening = word === 'opening';
      const banned = lineHeard(word, !!outage.since);
      if (banned !== undefined) banner(banned === null ? null : detail);
    });
    await line.start();
    // A call the page opened by itself may have no click behind it yet: the browser holds
    // its sound until the first one, so the first click or key anywhere lets it out.
    if (ctx.state === 'suspended' && !line.denied) { // a refused microphone keeps its own banner
      banner('Click anywhere to hear Citadel.', true);
      const free = () => {
        ctx.resume();
        line.speaker.play().catch(() => {});
        banner(null);
      };
      addEventListener('pointerdown', free, { once: true });
      addEventListener('keydown', free, { once: true });
    }
  },
  sound() {
    sound.wake();
    sound.toggle();
  },
  anchor: () => send('/api/anchor'),
  watch: (chat, on) => send('/api/watch', { chat, on }),
  // Sends only what changed, out of adapter, model and voice; returns the engine's note when the change
  // applies from the next call, else null.
  async settings(change) {
    const was = store.state.settings ?? {}, body = Object.fromEntries(Object.entries(change).filter(([k, v]) => v !== was[k]));
    if (!Object.keys(body).length) return null;
    let answer;
    try {
      answer = await api.post('/api/settings', body);
    } catch (err) {
      failed(err);
      return null;
    }
    try {
      const { settings } = await api.get('/api/state');
      seed(store.state, { settings });
      if (store.base) store.base.settings = settings;
    } catch (err) {
      console.warn('the settings were saved; reading them back failed:', err);
      Object.assign(store.state.settings, body);
    }
    return typeof answer.later === 'string' ? answer.later : null;
  },
  // Holds a chat: its panel opens, and the engine learns that "this chat" means it.
  pick(chat) {
    held = chat;
    scene.select(chat);
    if (mode === 'live') send('/api/point', { chat });
    if (chat) act.open('chat', chat);
    else if (sheet.name === 'chat') sheet.close();
    stand();
  },
};

async function send(path, body, method = 'POST') {
  try {
    await api.request(method, path, body ?? (method === 'POST' ? {} : undefined));
    return true;
  } catch (err) {
    failed(err);
    return false;
  }
}

// -- the parts --

// where the projects and chats stand, kept so a reload moves nobody
const kept = {
  read(name) {
    try {
      return JSON.parse(localStorage.getItem(name) ?? 'null');
    } catch (err) {
      console.warn(`${name} could not be read:`, err);
      return null;
    }
  },
  write(name, what) {
    try {
      localStorage.setItem(name, JSON.stringify(what));
    } catch (err) {
      console.warn(`${name} could not be kept:`, err);
    }
  },
};
const now = () => (player ? player.now : past ?? Date.now() / 1000);
const high = new High({ onPick: (chat) => act.pick(chat) });
const lanes = new Lanes($('lanes'), $('acts'), {
  live: mode === 'live',
  onFocus: act.focus,
  onAdd: () => send('/api/lanes', { name: `Lane ${store.state.lanes.lanes.length + 1}` }),
  onEdit: (lane) => (act.talk(true), lanes.rename(lane)),
  onRename: (lane, name) => send(`/api/lanes/${encodeURIComponent(lane)}`, { name }, 'PATCH'),
  onClose: (lane) => send(`/api/lanes/${encodeURIComponent(lane)}`, undefined, 'DELETE'),
  onReset: (lane) => send(`/api/lanes/${encodeURIComponent(lane)}/reset`),
  onHide: () => act.talk(false),
});
const chronicle = new Chronicle($('talk'), { onChat: (chat) => act.pick(chat) });
const sheet = new Sheet($('sheet'), { store, api, live: mode === 'live', history, act, links: () => links, now, past: () => past !== null, sound });
const scene = new Scene($('stage'), $('seats'), {
  calm,
  history,
  places: mode === 'live' ? { read: () => kept.read(PLACES_KEY), write: (what) => kept.write(PLACES_KEY, what) } : null,
  onPick: (chat) => act.pick(chat === held && sheet.name === 'chat' ? null : chat),
  onLayout: stand,
  onScroll: below,
});
const meter = new Meter($('hearing'));

// Where the words, the tower's button and the open panel stand, in the light's own measure.
function stand() {
  const p = scene?.plan;
  if (!p) return;
  const root = document.documentElement.style, narrow = p.width < NARROW, world = $('world').style;
  world.zoom = scene.u;
  for (const [name, px] of Object.entries({ w: p.width, h: p.height, axis: p.axis, ground: p.ground, crown: p.crown, bed: p.bed, left: p.left, right: p.right })) root.setProperty(`--${name}`, `${px}px`);
  document.body.classList.toggle('narrow', narrow);
  const wide = Math.min(460, p.width - 20), seat = held && p.seats.get(held);
  const left = seat ? seat.x + seat.w / 2 > p.axis : false;
  const x = narrow ? 10 : left ? Math.max(12, p.axis - 420 - wide) : Math.min(p.width - wide - 12, p.axis + 420);
  root.setProperty('--wide', `${wide}px`);
  root.setProperty('--x', `${x}px`);
  const open = sheet.name !== null || !$('talk').hidden;
  scene.sheet = open ? { x, y: 52, w: wide, h: $(sheet.name ? 'sheet' : 'talk').offsetHeight } : null;
  // what went wrong with the page is told beside the panel, never over it
  const [from, to] = !open || narrow ? [0, p.width] : x > p.width - x - wide ? [0, x] : [x + wide, p.width];
  root.setProperty('--mid', `${(from + to) / 2}px`);
  root.setProperty('--free', `${to - from}px`);
  scene.stale = scene.wet = true;
  // Words that would show through the panel give way to it; whether he is heard moves into the conversation.
  for (const id of ['state', 'words']) {
    const el = $(id);
    el.classList.toggle('under', open && el.offsetLeft < x + wide && el.offsetLeft + el.offsetWidth > x);
  }
  if ($('talk').hidden) $('words').append($('hearing'));
  else $('say').before($('hearing'));
  $('talk-key').setAttribute('aria-expanded', String(!$('talk').hidden));
  $('more-key').setAttribute('aria-expanded', String(sheet.name !== null && sheet.name !== 'chat'));
  record?.place(narrow ? 66 : 92, p.width - (narrow ? 122 : 168));
}

// How many chats stand further down than the window shows, in the colour of the most pressing of them.
function below() {
  const hidden = scene.below(), [first] = needs(hidden), says = `${hidden.length} more below`;
  $('below').hidden = !hidden.length;
  if ($('below').textContent !== says) $('below').textContent = says;
  $('below').style.setProperty('--look', first ? `var(--${first.look})` : 'transparent');
}
$('below').onclick = () => $('seats').scrollBy({ top: $('seats').clientHeight * 0.8, behavior: calm ? 'auto' : 'smooth' });

new ResizeObserver(stand).observe($('sheet')); // it is as tall as what it holds

if (mode !== 'live') {
  for (const el of $('say').children) el.disabled = true;
  $('say').querySelector('input').placeholder = 'A recording: sending is off.';
}
$('talk-key').onclick = () => act.talk();
$('mute-key').onclick = () => act.mute();
$('more-key').onclick = () => (sheet.name && sheet.name !== 'chat' ? act.shut() : act.open('more'));
$('tower').onclick = () => act.tower();
$('say').onsubmit = (ev) => {
  ev.preventDefault();
  const field = $('say').querySelector('input'), text = field.value.trim();
  if (!text) return;
  field.value = '';
  send('/api/say', { text }).then((ok) => {
    if (!ok && !field.value) field.value = text; // his words are not lost with the engine
  });
};

// the last line spoken in each lane, kept for the lanes' names
if (mode === 'live') for (const [lane, said] of Object.entries(kept.read(SAID_KEY) ?? {})) lanes.said.set(lane, said);
function remember(lane, said) {
  const was = lanes.said.get(lane);
  if (was?.who === said?.who && was?.text === said?.text) return;
  if (said) lanes.said.set(lane, said);
  else lanes.said.delete(lane);
  if (mode === 'live') kept.write(SAID_KEY, Object.fromEntries(lanes.said));
}

// -- what happens --

store.on((ev, state, isLive) => {
  signal.note(ev);
  if (isLive) history.note(ev);
  if (ev.kind === 'reset') links = store.events.findLast((one) => one.kind === 'fleet.links')?.links ?? store.base?.fleet?.links?.links ?? [];
  else if (ev.kind === 'fleet.links') links = ev.links;
  if (isLive && leftOver(ev, met, Date.now())) {
    met = null;
    act.call();
  }
  // Another lane's conversation: shown afresh, from the call the switch opened (or none, when no call runs).
  const arrived = ev.kind === 'call.start' ? ev.lane : ev.kind === 'lanes' && !(state.call && state.call.end === null) ? ev.focused : null;
  if (isLive && arrived && shown !== null && arrived !== shown) feed?.reload();
  if (ev.kind === 'reset' || arrived) shown = state.call && state.call.end === null ? state.call.lane : state.lanes.focused;
  chronicle.lane = shown;
  chronicle.handle(ev, state, isLive);
  scene.handle(ev, state, isLive, links);
  if (isLive) sound.handle(ev, state, (chat) => scene.pan(chat));
  // unmuted, here, on another page or by the wake word: a short chime
  if (ev.kind === 'reset') mutedWas = state.lanes.muted;
  else if (ev.kind === 'lanes') {
    if (isLive && mutedWas === true && ev.muted === false) {
      sound.wake();
      sound.chime();
    }
    mutedWas = ev.muted;
  }
  if (ev.kind === 'memory.reset') remember(ev.lane, null);
  else if (shown && (ev.kind === 'reset' || ev.kind === 'user.words' || ev.kind === 'user.typed' || ev.kind === 'voice.words')) {
    const last = state.lines.findLast((l) => (l.kind === 'user' || l.kind === 'voice') && l.text);
    if (last) remember(shown, { who: last.kind, text: last.text.slice(-320) });
  }
  if (ev.kind === 'chat.renamed') {
    if (ev.chat === held) scene.select((held = ev.now));
    if (ev.chat === sheet.what) sheet.what = ev.now;
  }
  const anew = ev.kind === 'reset' || ev.kind === 'fleet.snapshot';
  if (sheet.name === 'chat') {
    if (anew || (ev.chat === held && ev.kind === 'fleet.change') || ev.kind === 'chat.renamed') sheet.refresh();
    else if (ev.chat === held && (ev.kind === 'memory.gist' || ev.kind === 'watch')) sheet.draw();
  } else if (sheet.name === 'memory') {
    if (ev.kind === 'reset' || ev.kind === 'memory.write' || ev.kind === 'memory.forget') sheet.refresh();
    else if (ev.kind.startsWith('memory.') || ev.kind === 'watch') sheet.draw();
  }
  if (ev.kind === 'fleet.change' || ev.kind === 'fleet.snapshot' || ev.kind === 'reset') census();
});

/** The fleet of the moment on show, given to the land and to the words over it. */
function census() {
  if (!store.loaded) return;
  const t = now(), lost = past === null ? lostOf(store.state) : null, rows = past === null ? [...store.state.rows.values()] : history.at(past);
  const chats = rows.map((row) => read(row, t, history, lost));
  scene.past = past !== null;
  scene.cast(chats);
  below();
  high.chats(chats, past, past === null || history.watched(past));
}

function look(t) {
  const back = t === null && past !== null;
  past = t;
  document.body.classList.toggle('past', past !== null);
  census();
  if (back) scene.resize(innerWidth, innerHeight); // a fuller past may have made it smaller
}

addEventListener('resize', () => scene.resize(innerWidth, innerHeight));

addEventListener('keydown', (ev) => {
  sound.wake();
  const typing = ev.target instanceof HTMLInputElement && ev.target.type !== 'range';
  if (ev.key === 'Escape') {
    if (typing && ev.target.value) ev.target.blur();
    else if (sheet.name) act.shut();
    else if (!$('talk').hidden) act.talk(false);
    else if (held) act.pick(null);
    else if (past !== null) record.look(null);
    return;
  }
  // Alt+1…9 focuses a tab; on a Mac, Option turns the key into another character, so the physical key is read.
  const digit = ev.altKey && !ev.metaKey && !ev.ctrlKey ? /^Digit([1-9])$/.exec(ev.code)?.[1] : null;
  if (digit && mode === 'live') {
    ev.preventDefault();
    if (lanes.go(Number(digit) - 1)) act.talk(true); // which conversation hears him now is shown
    return;
  }
  if (typing || ev.metaKey || ev.ctrlKey || ev.altKey) return;
  const ranging = ev.target instanceof HTMLInputElement;
  if (!ranging && (ev.key === 'ArrowLeft' || ev.key === 'ArrowRight')) {
    if (lanes.step(ev.key === 'ArrowLeft' ? -1 : 1)) {
      ev.preventDefault();
      act.talk(true);
    }
    return;
  }
  if (ev.key === '/') {
    ev.preventDefault();
    act.talk(true);
    $('say').querySelector('input').focus();
  } else if (ev.key === ' ' && !(ev.target instanceof HTMLButtonElement)) {
    ev.preventDefault();
    record?.toggle();
  } else if (ev.key === 'm' || ev.key === 'M') act.mute();
  else if (ev.key === 's' || ev.key === 'S') act.sound();
  else if (ev.key === 't' || ev.key === 'T') act.talk();
  else if (ev.key === '?') act.open('key');
});
addEventListener('pointerdown', () => sound.wake(), { once: true });

// The engine hears no page: this one opens its line, muted or not. While another page's line reaches the engine this
// one stays away, so two pages never take the line from each other; when that page goes, this one takes over.
const UNHEARD_MS = 1000;
function keepLine() {
  meterPaint();
  if (line?.open || line?.denied || !called || conn !== 'live' || unheard === null || Date.now() - unheard < UNHEARD_MS) return;
  unheard = Date.now(); // one try at a time, the next after as long again
  act.call();
}

function meterPaint() {
  meter.show(reading(hearing, { live: mode === 'live' && conn === 'live', muted: store.state.lanes.muted, denied: !!line?.denied, gone: line?.open || unheard === null ? 0 : (Date.now() - unheard) / 1000 }));
}

// The days on record, laid under what happened since they were asked for.
async function recall() {
  try {
    history.load(await api.get('/api/history'));
    for (const ev of store.events) history.note(ev);
  } catch (err) {
    console.warn('the days on record could not be read; the strips begin now:', err);
  }
  record.counted = 0;
  census();
}

async function start() {
  if (mode === 'live') {
    record = new Record($('record'), { history, onLook: look });
    if (!key) {
      banner('This page was opened without its key. Start it with the command `citadel`, which opens it with one.');
      store.load([]);
      return;
    }
    feed = await live(store, api, (word, detail) => {
      conn = word;
      if (word === 'refused') {
        refused = Date.now();
        // A restart opened a fresh page with the new key: this one closes itself (a window the browser will not let close keeps the banner).
        if (localStorage.getItem('citadel.key') === key) localStorage.removeItem('citadel.key');
        window.close();
        banner('This tab has no current key: open Citadel from Spotlight, or run `uv run citadel up`.');
      } else if (word === 'down') {
        const [text, needsHim] = outage.down(Date.now(), detail);
        banner(text, !needsHim);
      } else if (word === 'live') {
        outage.back();
        banner(null);
        recall();
      }
    }, () => location.reload(), (view) => {
      if (view.level !== null) unheard = null;
      else unheard ??= Date.now();
      hearing = view;
      line?.microphone?.heard(view);
      // Opening Citadel is the call: the page opens its line by itself, unless another page's line is open. Muted, the
      // line is the wake word's ear on this Mac, and nothing goes to Google. A call already open is remembered: it may
      // be this page's own from before a reload, which the engine hangs up (leftOver).
      if (!called) {
        called = true;
        const { call } = store.state;
        if (call?.end === null) met = { call: call.id, at: Date.now() };
        if (view.level === null) act.call();
      }
      meterPaint();
    });
    setInterval(keepLine, 1000);
    return;
  }
  try {
    const events = mode === 'fixture' ? lines(await (await fetch('./fixture.jsonl')).text()) : await api.call(query.get('replay'));
    if (events.length === 0) throw new Error('that call holds no events');
    if (mode === 'fixture') history.load(await (await fetch('./history.json')).json());
    player = new Player(store, events);
    for (const ev of events) history.note(ev);
    if (mode === 'replay') {
      api.get('/api/history').then((view) => {
        if (view.from === null || view.from > player.start) return; // the call is older than the record: its own events stay
        history.load(view);
        census();
      }, (err) => console.warn('the days on record could not be read:', err));
      api.get('/api/state').then((s) => store.load(store.events, { settings: s.settings, ...(store.state.rows.size ? {} : { fleet: s.fleet }) }), (err) => console.warn('the settings could not be read:', err));
    }
    record = new Record($('record'), { history, onLook: look, player });
    if (query.has('at')) player.seek(player.start + Number(query.get('at')));
    else player.play();
  } catch (err) {
    banner(`The recording could not be read: ${err.message}`);
    store.load([]);
  }
}

// the engine is known not to answer: what it last said of the call holds no more
const away = () => (mode === 'live' ? outage.since ?? refused : null);

let before = performance.now();
let painted = 0;
let asked = 0;
let broken = false; // the picture failed plainly too: nothing draws it any more
let told = null; // the moment the open chat's panel tells of
function frame(at) {
  asked = 0;
  const dt = Math.min(0.1, (at - before) / 1000);
  before = at;
  player?.tick(dt);
  scene.record = record?.tick(dt, Date.now() / 1000) ?? null;
  if (record?.playing || player?.playing) scene.stale = true;
  picture(dt);
  signal.hush = mode === 'live' && store.state.lanes.muted;
  if (at - painted > 250) {
    painted = at;
    words();
  }
  go();
}

function words() {
  const { state } = store, muted = mode === 'live' && state.lanes.muted, open = Boolean(state.call && state.call.end === null);
  document.body.classList.toggle('away', away() !== null);
  document.body.classList.toggle('muted', muted);
  const mute = $('mute-key'), says = muted ? 'Unmute' : 'Mute';
  mute.hidden = mode !== 'live';
  if (mute.textContent !== says) mute.textContent = says;
  const tower = mode !== 'live' ? 'The voice' : muted ? 'Wake Citadel (M)' : open ? 'Mute Citadel (M)' : 'Open a call';
  if ($('tower').title !== tower) $('tower').title = tower;
  $('tower').setAttribute('aria-label', tower);
  if (!store.loaded) return;
  census();
  lanes.render(state.lanes);
  sheet.tick();
  if (sheet.name === 'chat' && told !== past) sheet.refresh();
  told = past;
  high.words(state, player ? player.now : Date.now() / 1000, { mode, opening, away: away() && away() / 1000 });
  // what a panel stands over is told on the conversation's button
  const under = $('words').classList.contains('under') && $('talk').hidden, deaf = !$('hearing').hidden && $('hearing').classList.contains('bad');
  const talks = under && deaf ? 'You are not heard' : under && $('trouble').textContent ? 'A problem' : 'Talk';
  if ($('talk-key').textContent !== talks) $('talk-key').textContent = talks;
  $('talk-key').classList.toggle('bad', talks !== 'Talk');
}

// A fault in the light takes the light away: never the names, the words and the controls.
function picture(dt) {
  if (broken) return;
  const { state } = store, open = Boolean(state.call && state.call.end === null);
  const view = {
    signal: signal.read(dt), now: now(), open, muted: mode === 'live' && state.lanes.muted, speaking: state.speaking.voice || signal.voiceLevel > 0.04,
    connecting: opening || (open && state.call.session !== 'ready'), working: state.running.size > 0, away: away() !== null,
  };
  try {
    scene.draw(dt, view);
  } catch (err) {
    console.error('the picture failed:', err);
    broken = scene.flat;
    if (broken) banner('The picture stopped. The words and every control still work; reload the page to bring it back.');
    else scene.flatten();
  }
}
// nothing is drawn while the window is hidden
function go() {
  if (!asked && !document.hidden) asked = requestAnimationFrame(frame);
}
document.addEventListener('visibilitychange', () => {
  cancelAnimationFrame(asked);
  asked = 0;
  before = performance.now();
  go();
});

document.fonts.load('500 16px "Ysabeau Office"').catch((err) => console.warn('the letters could not be loaded:', err)).then(() => {
  scene.ink.fitted.clear(); // names written before their letters came are fitted and written again
  scene.wet = scene.stale = true;
});
scene.resize(innerWidth, innerHeight);
start().then(() => {
  stand();
  if (mode === 'replay') act.talk(true); // a past call is its words
  go();
});
if (mode === 'live' && key) report(window, (body, leaving) => api.request('POST', '/api/window', body, leaving).then(() => true, () => false)); // the next start opens the window here
window.citadel = { store, scene, history, player: () => player }; // for looking inside from the console
