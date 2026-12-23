// The page's entry: reads how it was opened, builds the parts, and runs the frame loop.
//
//   /#k={token}            live: the engine's events as they happen
//   /?replay={call}#k=…    a recorded call, played back
//   /?fixture=1            the invented call shipped with the page; needs no engine

import { scaleOf } from './layout.js';
import './style.css';
import { Store, seed } from './store.js';
import { Api, live, leftOver, lineHeard, Outage, Player, lines } from './feed.js';
import { Citadel } from './citadel.js';
import { Chronicle } from './chronicle.js';
import { Deck } from './deck.js';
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
    layout();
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
const chronicle = new Chronicle($('convo'), { onChat: (chat) => act.pick(chat) });
const deck = new Deck($('deck'), {
  live: mode === 'live',
  calm,
  // the ring came to rest on a card: that lane is the focus, said to the engine once
  async onSettle(lane) {
    if (mode !== 'live' || lane === store.state.lanes.focused) return;
    deck.sent(lane);
    if (!(await act.focus(lane))) {
      deck.pending = null;
      deck.go(store.state.lanes.lanes.findIndex((l) => l.id === store.state.lanes.focused));
    }
  },
  onAdd: () => act.add(),
  onRename: (lane, name) => act.rename(lane, name),
  onClose: (lane) => act.close(lane),
  onReset: (lane) => act.reset(lane),
  onHosted: () => chronicle.bottom(true),
});
// the last line spoken in each lane, kept for the cards at the sides
if (mode === 'live') {
  try {
    for (const [lane, said] of Object.entries(JSON.parse(localStorage.getItem(SAID_KEY) ?? '{}'))) deck.said.set(lane, said);
  } catch (err) {
    console.warn('the kept last lines could not be read:', err);
  }
}
function remember(lane, said) {
  const was = deck.said.get(lane);
  if (was?.who === said?.who && was?.text === said?.text) return;
  if (said) deck.said.set(lane, said);
  else deck.said.delete(lane);
  if (mode === 'live') localStorage.setItem(SAID_KEY, JSON.stringify(Object.fromEntries(deck.said)));
}
try {
  scene = new Citadel($('stage'), $('tags'), { calm, onPick: (chat) => act.pick(chat), onFault: (words) => {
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
  if (ev.kind === 'reset' || arrived) deck.host(shown);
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
  if (ev.kind === 'lanes') paintDeck();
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

function layout() {
  const w = innerWidth;
  const h = innerHeight;
  const tall = w / h < 0.8;
  document.documentElement.style.setProperty('--z', String(scaleOf(w, h)));
  document.body.classList.toggle('tall', tall);
  const top = $('top').getBoundingClientRect().bottom;
  const chron = $('deck').getBoundingClientRect();
  const foot = $('foot').getBoundingClientRect();
  const read = $('readout').hidden ? 0 : $('readout').getBoundingClientRect().width;
  // the readout lies over the citadel rather than squeezing it: nothing is placed again when a chat is opened
  const free = tall ? { x: 0, y: top, w, h: chron.top - top } : { x: chron.right, y: top, w: w - chron.right, h: foot.top - top };
  scene?.resize(w, h, free, tall ? 0 : read);
}
addEventListener('resize', layout);
// on a tall screen the header takes a second row once its buttons have their words
const edges = new ResizeObserver(layout);
for (const id of ['top', 'foot']) edges.observe($(id));

addEventListener('keydown', (ev) => {
  sound.wake();
  const typing = ev.target instanceof HTMLInputElement;
  if (ev.key === 'Escape') {
    if (typing) ev.target.blur();
    else if ($('menu').classList.contains('open')) hud.unfold(false);
    else if (hud.popped) hud.pop(null);
    else {
      if (held) act.pick(null);
      scene?.home();
    }
    return;
  }
  // Alt+1…9 focuses a tab; on a Mac, Option turns the key into another character, so the physical key is read.
  const digit = ev.altKey && !ev.metaKey && !ev.ctrlKey ? /^Digit([1-9])$/.exec(ev.code)?.[1] : null;
  if (digit && mode === 'live') {
    ev.preventDefault();
    if (store.state.lanes.lanes[Number(digit) - 1]) deck.go(Number(digit) - 1);
    return;
  }
  if (typing || ev.metaKey || ev.ctrlKey || ev.altKey) return;
  if (ev.key === 'ArrowLeft' || ev.key === 'ArrowRight') {
    ev.preventDefault();
    deck.step(ev.key === 'ArrowLeft' ? -1 : 1);
    return;
  }
  if (ev.key === '/') {
    ev.preventDefault();
    $('say').querySelector('input').focus();
  } else if (ev.key === ' ' && player) {
    ev.preventDefault();
    player.toggle();
  } else if (ev.key === 'm' || ev.key === 'M') act.mute();
  else if (ev.key === 's' || ev.key === 'S') act.sound();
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
  meter.show(reading(hearing, { live: mode === 'live' && hud.conn.word === 'live', muted: store.state.lanes.muted, denied: !!line?.denied, gone: line?.open || unheard === null ? 0 : (Date.now() - unheard) / 1000 }));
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

// No card before the engine's state is in: a hand on the blank one's cards would be thrown away when the real
// ones arrive (or worse, land as a focus nobody chose), and the ring would visibly turn from the wrong card.
// the engine is known not to answer: what it last said of the call holds no more
const away = () => mode === 'live' && (outage.since !== null || hud.conn.word === 'refused');
function paintDeck() {
  if (!store.loaded) return;
  const call = store.state.call;
  deck.render(store.state, { callLane: call && call.end === null && !store.state.lanes.muted ? call.lane : null, wake: store.state.wake, away: away() });
}
paintDeck();

let before = performance.now();
let painted = 0;
function frame(at) {
  const dt = Math.min(0.1, (at - before) / 1000);
  before = at;
  player?.tick(dt);
  scene?.draw(dt, signal.read(dt), now(), away());
  signal.hush = mode === 'live' && store.state.lanes.muted;
  if (at - painted > 250) {
    painted = at;
    hud.render(store.state, now(), signal, sound, player, away());
    paintDeck();
  }
  requestAnimationFrame(frame);
}

layout();
start().then(() => {
  layout();
  requestAnimationFrame(frame);
});
if (mode === 'live' && key) report(window, (body, leaving) => api.request('POST', '/api/window', body, leaving).then(() => true, () => false)); // the next start opens the window here
window.citadel = { store, scene, deck, player: () => player }; // for looking inside from the console
