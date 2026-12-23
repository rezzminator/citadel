// The page's entry: reads how it was opened, builds the parts, and runs the frame loop.
//
//   /#k={token}            live: the engine's events as they happen
//   /?replay={call}#k=…    a recorded call, played back
//   /?fixture=1            the invented call shipped with the page; needs no engine

import './style.css';
import { Store, seed } from './store.js';
import { Api, live, leftOver, lineHeard, Outage, Player, lines } from './feed.js';
import { Spire } from './spire.js';
import { Chronicle } from './chronicle.js';
import { Talk } from './talk.js';
import { sceneOf } from './realm.js';
import { Hud } from './hud.js';
import { Sound } from './sound.js';
import { Meter, reading } from './hearing.js';
import { Signal, Line } from './voice.js';
import { report } from './window.js';

const query = new URLSearchParams(location.search);
// The key is kept for every tab of this browser, so a plain http://127.0.0.1:4711 tab works too; a restart rotates it.
const key = new URLSearchParams(location.hash.slice(1)).get('k') ?? localStorage.getItem('citadel.key');
if (key) localStorage.setItem('citadel.key', key);
const mode = query.has('fixture') ? 'fixture' : query.has('replay') ? 'replay' : 'live';
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
document.body.classList.toggle('calm', calm);

const $ = (id) => document.getElementById(id);
const store = new Store();
const api = new Api(key);
const sound = new Sound();
const signal = new Signal();
let player = null;
let line = null;
let scene = null;
let held = null; // the chat whose readout is open
let called = false; // the page has looked once whether it is the one to open a line
let met = null; // the call that was open as the page came up: {call, at}
const outage = new Outage(); // the engine gone, and what the banner says of it
let feed = null; // the live feed: { stop, reload }
let shown = null; // the lane whose conversation the view shows
let hearing = null; // what the engine hears of his microphone; its level is null while no page's line reaches it
let unheard = null; // when that began
let mutedWas = null; // lanes.muted as the last event left it: true -> false chimes
const SAID_KEY = 'citadel.said';
const PLACES_KEY = 'citadel.places';

const act = {
  // Mute puts the call to sleep and keeps it asleep, across a reload and a restart: nothing goes to Google, and the
  // page's line stays open to the engine, which listens on this Mac for the wake word alone. Unmuting wakes it on
  // that line; a line is opened only when none is.
  async mute() {
    if (mode !== 'live') return;
    const muted = !store.state.lanes.muted;
    if ((await send('/api/mute', { muted })) && !muted && !line?.open) await act.call();
  },
  focus: (lane) => send('/api/focus', { lane }),
  reset: (lane) => send(`/api/lanes/${encodeURIComponent(lane)}/reset`),
  // The words and a panel share the free sky: calling up the one lets the other go.
  talk(open = document.body.classList.contains('reading') || !talk.open) {
    if (open) {
      hud.pop(null);
      if (held) act.pick(null);
    }
    talk.show(open);
  },
  add: () => send('/api/lanes', { name: `Lane ${store.state.lanes.lanes.length + 1}` }),
  rename: (lane, name) => send(`/api/lanes/${encodeURIComponent(lane)}`, { name }, 'PATCH'),
  close: (lane) => send(`/api/lanes/${encodeURIComponent(lane)}`, undefined, 'DELETE'),
  // Opens the page's audio line: the engine puts it on the focused lane.
  async call() {
    const ctx = sound.wake();
    if (line?.open) return;
    line ??= new Line(api, signal, ctx, (word, detail) => {
      hud.line = word;
      const banner = lineHeard(word, !!outage.since);
      if (banner !== undefined) hud.banner(banner === null ? null : detail);
    });
    await line.start();
    // A call the page opened by itself may have no click behind it yet: the browser holds
    // its sound until the first one, so the first click or key anywhere lets it out.
    if (ctx.state === 'suspended' && !line.denied) { // a refused microphone keeps its own banner
      hud.banner('Click anywhere to hear Citadel.', false); // calm: nothing is broken
      const free = () => {
        ctx.resume();
        line.speaker.play().catch(() => {});
        hud.banner(null);
      };
      addEventListener('pointerdown', free, { once: true });
      addEventListener('keydown', free, { once: true });
    }
  },
  sound() {
    sound.wake();
    sound.toggle();
  },
  say: (text) => send('/api/say', { text }),
  anchor: () => send('/api/anchor'),
  watch: (chat, on) => send('/api/watch', { chat, on }),
  // Sends only what changed, out of adapter, model and voice; returns the engine's note when the change
  // applies from the next call, else null.
  async settings(change) {
    const was = hud.settings ?? {};
    const body = Object.fromEntries(['adapter', 'model', 'voice'].filter((k) => change[k] != null && change[k] !== was[k]).map((k) => [k, change[k]]));
    if (!Object.keys(body).length) return null;
    let answer;
    try {
      answer = await api.post('/api/settings', body);
    } catch (err) {
      hud.banner(err.message);
      setTimeout(() => hud.banner(null), 9000);
      return null;
    }
    try {
      // the saved change's adapter, models and voices, for the panel and for the model figures the view reads
      const { settings } = await api.get('/api/state');
      seed(store.state, { settings });
      if (store.base) store.base.settings = settings;
      hud.settings = { ...settings, ...answer };
    } catch (err) {
      console.warn('the settings were saved; reading them back failed:', err);
      hud.settings = { ...was, ...answer };
    }
    return typeof answer.later === 'string' ? answer.later : null;
  },
  // Holds a chat: its readout opens, and the engine learns that "this chat" means it.
  pick(chat) {
    held = chat;
    hud.select(chat, now());
    scene?.select(chat);
    if (mode === 'live') send('/api/point', { chat });
    else store.push({ kind: 'point', chat, seq: store.state.seq, t: store.state.t });
  },
  // Looks at the call as it was at time `t`; null returns to now.
  seek(t) {
    if (player) {
      if (t !== null) player.seek(t);
      return;
    }
    if (t === null) store.seek(null);
    else store.seek(store.events.findLast((ev) => ev.t <= t)?.seq ?? 0);
  },
};

async function send(path, body, method = 'POST') {
  try {
    await api.request(method, path, body ?? (method === 'POST' ? {} : undefined));
    return true;
  } catch (err) {
    if (outage.since) return false; // the outage's own banner stands
    hud.banner(err.message);
    setTimeout(() => outage.since || hud.banner(null), 9000);
    return false;
  }
}

const hud = new Hud({ store, api, mode, act });
const chronicle = new Chronicle($('talk'), { onChat: (chat) => act.pick(chat) });
const talk = new Talk($('talk'), {
  live: mode === 'live',
  onFocus: (lane) => mode === 'live' && act.focus(lane),
  onAdd: () => act.add(),
  onRename: (lane, name) => act.rename(lane, name),
  onClose: (lane) => act.close(lane),
  onReset: (lane) => act.reset(lane),
  onOpen: () => chronicle.bottom(true),
});
// the last line spoken in each lane, kept for the lanes' names
if (mode === 'live') {
  try {
    for (const [lane, said] of Object.entries(JSON.parse(localStorage.getItem(SAID_KEY) ?? '{}'))) talk.said.set(lane, said);
  } catch (err) {
    console.warn('the kept last lines could not be read:', err);
  }
}
function remember(lane, said) {
  const was = talk.said.get(lane);
  if (was?.who === said?.who && was?.text === said?.text) return;
  if (said) talk.said.set(lane, said);
  else talk.said.delete(lane);
  if (mode === 'live') localStorage.setItem(SAID_KEY, JSON.stringify(Object.fromEntries(talk.said)));
}
// where the projects and chats stand, kept so a reload moves nobody
const places = {
  read() {
    try {
      return JSON.parse(localStorage.getItem(PLACES_KEY) ?? 'null');
    } catch (err) {
      console.warn('the kept places could not be read:', err);
      return null;
    }
  },
  write(what) {
    try {
      localStorage.setItem(PLACES_KEY, JSON.stringify(what));
    } catch (err) {
      console.warn('the places could not be kept:', err);
    }
  },
};
try {
  scene = new Spire($('stage'), $('tags'), { calm, places: mode === 'live' ? places : null, onPick: (chat) => (chat || held) && act.pick(chat === held ? null : chat), onFault: (words) => {
    hud.standing = words;
    hud.banner(words);
  } });
} catch (err) {
  console.warn('the view could not start:', err);
  hud.banner(`The view could not start in this browser (${err.message}). The words and controls still work.`);
}

// The view's clock: the wall clock when live, the recording's own time otherwise.
const now = () => (player ? player.now : store.at !== null ? store.state.t : Date.now() / 1000);

store.on((ev, state, isLive) => {
  signal.note(ev);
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
  if (isLive) talk.handle(ev, state);
  scene?.handle(ev, state, isLive);
  if (isLive) sound.handle(ev, state, (chat) => scene?.pan(chat) ?? 0);
  if (ev.kind === 'reset' && state.call?.end === null && !line?.open) hud.line = 'closed';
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
  if (held && ev.kind === 'chat.renamed' && ev.chat === held) {
    held = ev.now;
    scene?.select(held);
    hud.select(held, now());
  }
  const touches = ev.kind === 'reset' || ev.kind === 'fleet.snapshot' || ev.kind === 'fleet.fault' || ((ev.kind === 'fleet.change' || ev.kind === 'memory.gist' || ev.kind === 'watch') && ev.chat === held);
  if (held && touches) hud.select(held, now());
});

// The words keep to the free sky beside the tower; realm.js knows where that is.
function layout() {
  const { world, talk: sky, controls } = sceneOf(innerWidth, innerHeight);
  document.body.classList.toggle('up', world === 'up');
  const root = document.documentElement.style;
  for (const [name, px] of Object.entries({ x: sky.x, y: sky.y, w: sky.w, h: sky.h, controls: controls.w })) root.setProperty(`--sky-${name}`, `${px}px`);
  scene?.resize(innerWidth, innerHeight);
}
addEventListener('resize', layout);

addEventListener('keydown', (ev) => {
  sound.wake();
  const typing = ev.target instanceof HTMLInputElement;
  if (ev.key === 'Escape') {
    if (typing) ev.target.blur();
    else if ($('menu').classList.contains('open')) hud.unfold(false);
    else if (hud.popped) hud.pop(null);
    else if (held) act.pick(null);
    else talk.show(false);
    return;
  }
  // Alt+1…9 focuses a tab; on a Mac, Option turns the key into another character, so the physical key is read.
  const digit = ev.altKey && !ev.metaKey && !ev.ctrlKey ? /^Digit([1-9])$/.exec(ev.code)?.[1] : null;
  if (digit && mode === 'live') {
    ev.preventDefault();
    if (talk.go(Number(digit) - 1)) act.talk(true); // which conversation hears him now is shown
    return;
  }
  if (typing || ev.metaKey || ev.ctrlKey || ev.altKey) return;
  if (ev.key === 'ArrowLeft' || ev.key === 'ArrowRight') {
    ev.preventDefault();
    if (talk.step(ev.key === 'ArrowLeft' ? -1 : 1)) act.talk(true);
    return;
  }
  if (ev.key === '/') {
    ev.preventDefault();
    act.talk(true);
    $('say').querySelector('input').focus();
  } else if (ev.key === ' ' && player) {
    ev.preventDefault();
    player.toggle();
  } else if (ev.key === 'm' || ev.key === 'M') act.mute();
  else if (ev.key === 's' || ev.key === 'S') act.sound();
  else if (ev.key === 't' || ev.key === 'T') act.talk();
  else if (ev.key === '?') hud.pop('key');
});
addEventListener('pointerdown', () => sound.wake(), { once: true });

// The engine hears no page: this one opens its line, muted or not. While another page's line reaches the engine this
// one stays away, so two pages never take the line from each other; when that page goes, this one takes over.
const UNHEARD_MS = 1000;
function keepLine() {
  meterPaint();
  if (line?.open || line?.denied || !called || hud.conn.word !== 'live' || unheard === null || Date.now() - unheard < UNHEARD_MS) return;
  unheard = Date.now(); // one try at a time, the next after as long again
  act.call();
}

const meter = new Meter($('hearing'));
function meterPaint() {
  const read = reading(hearing, { live: mode === 'live' && hud.conn.word === 'live', muted: store.state.lanes.muted, denied: !!line?.denied, gone: line?.open || unheard === null ? 0 : (Date.now() - unheard) / 1000 });
  meter.show(read);
  hud.deaf = Boolean(read?.warning);
  $('talk').classList.toggle('deaf', hud.deaf); // not being heard is said even while the talk is away
}

async function start() {
  if (mode === 'live') {
    if (!key) {
      hud.banner('This page was opened without its key. Start it with the command `citadel`, which opens it with one.');
      store.load([]);
      return;
    }
    feed = await live(store, api, (word, detail) => {
      hud.conn = { word, detail };
      if (word === 'refused') {
        // A restart opened a fresh page with the new key: this one closes itself (a window the browser will not let close keeps the banner).
        if (localStorage.getItem('citadel.key') === key) localStorage.removeItem('citadel.key');
        window.close();
        hud.banner('This tab has no current key: open Citadel from Spotlight, or run `uv run citadel up`.');
      }
      else if (word === 'down') {
        hud.banner(...outage.down(Date.now(), detail));
      } else if (word === 'live') {
        outage.back();
        hud.banner(null);
        api.get('/api/state').then((s) => (hud.settings = s.settings), () => {});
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
    player = new Player(store, events);
    if (mode === 'replay') api.get('/api/state').then((s) => store.load(store.events, { settings: s.settings, ...(store.state.rows.size ? {} : { fleet: s.fleet }) }), () => {});
    if (query.has('at')) player.seek(player.start + Number(query.get('at')));
    else player.play();
  } catch (err) {
    hud.banner(`The recording could not be read: ${err.message}`);
    store.load([]);
  }
}

// the engine is known not to answer: what it last said of the call holds no more
const away = () => mode === 'live' && (outage.since !== null || hud.conn.word === 'refused');

let before = performance.now();
let painted = 0;
let asked = 0;
function frame(at) {
  asked = 0;
  const dt = Math.min(0.1, (at - before) / 1000);
  before = at;
  player?.tick(dt);
  picture(dt);
  signal.hush = mode === 'live' && store.state.lanes.muted;
  if (at - painted > 250) {
    painted = at;
    document.body.classList.toggle('away', away());
    hud.render(store.state, now(), signal, sound, player, away());
    if (store.loaded) talk.render(store.state);
    talk.tick(store.state);
  }
  go();
}
// A fault in the picture takes the paintings away, and at worst the names' movement: never the words and controls.
function picture(dt) {
  const heard = signal.read(dt);
  try {
    scene?.draw(dt, heard, now(), away());
  } catch (err) {
    console.error('the picture failed:', err);
    if (document.body.classList.contains('bare')) scene = null;
    else scene.bare('The picture stopped. Every chat and control still works; reload the page to bring it back.');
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

layout();
start().then(() => {
  layout();
  if (mode === 'replay') talk.show(true); // a past call is its words
  go();
});
if (mode === 'live' && key) report(window, (body, leaving) => api.request('POST', '/api/window', body, leaving).then(() => true, () => false)); // the next start opens the window here
window.citadel = { store, scene, talk, player: () => player }; // for looking inside from the console
