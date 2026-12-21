// The page's entry: reads how it was opened, builds the parts, and runs the frame loop.
//
//   /#k={token}            live: the engine's events as they happen
//   /?replay={call}#k=…    a recorded call, played back
//   /?fixture=1            the invented call shipped with the page; needs no engine

import './style.css';
import { Store, seed } from './store.js';
import { Api, live, Player, lines } from './feed.js';
import { Scene } from './scene.js';
import { Chronicle } from './chronicle.js';
import { Hud } from './hud.js';
import { Sound } from './sound.js';
import { Signal, Line } from './voice.js';
import { report } from './window.js';

const query = new URLSearchParams(location.search);
// The key is kept for every tab of this browser, so a plain http://127.0.0.1:4711 tab works too; a restart rotates it.
const key = new URLSearchParams(location.hash.slice(1)).get('k') ?? localStorage.getItem('citadel.key');
if (key) localStorage.setItem('citadel.key', key);
const mode = query.has('fixture') ? 'fixture' : query.has('replay') ? 'replay' : 'live';
const RELOAD_MS = 20000; // an engine gone for less is a restart, not a fault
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
let called = false; // the page has started its own call once
let down = null; // when the engine stopped answering
let feed = null; // the live feed: { stop, reload }
let shown = null; // the lane whose conversation the view shows

const act = {
  // Mute ends the focused lane's session and keeps it ended, across a reload and a restart; unmuting opens it again.
  async mute() {
    if (mode !== 'live') return;
    if (!store.state.lanes.muted) {
      await line?.stop();
      await send('/api/mute', { muted: true });
    } else if (await send('/api/mute', { muted: false })) await act.call();
  },
  focus: (lane) => send('/api/focus', { lane }),
  add: () => send('/api/lanes', { name: `Lane ${store.state.lanes.lanes.length + 1}` }),
  rename: (lane, name) => send(`/api/lanes/${encodeURIComponent(lane)}`, { name }, 'PATCH'),
  close: (lane) => send(`/api/lanes/${encodeURIComponent(lane)}`, undefined, 'DELETE'),
  // Opens the page's audio line: the engine puts it on the focused lane.
  async call() {
    const ctx = sound.wake();
    if (line?.open) return;
    line ??= new Line(api, signal, ctx, (word, detail) => {
      hud.line = word;
      if (word === 'failed') hud.banner(detail);
      else if (word === 'open') hud.banner(null);
    });
    await line.start();
    // A call the page opened by itself may have no click behind it yet: the browser holds
    // its sound until the first one, so the first click or key anywhere lets it out.
    if (ctx.state === 'suspended') {
      hud.banner('Click anywhere to hear Citadel.');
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
    hud.banner(err.message);
    setTimeout(() => hud.banner(null), 9000);
    return false;
  }
}

const hud = new Hud({ store, api, mode, act });
const chronicle = new Chronicle($('chronicle'), { onChat: (chat) => act.pick(chat) });
try {
  scene = new Scene($('stage'), $('tags'), { calm, onHover: () => {}, onPick: (chat) => act.pick(chat) });
} catch (err) {
  hud.banner(`The 3D view could not start in this browser (${err.message}). The words and controls below still work.`);
}

// The view's clock: the wall clock when live, the recording's own time otherwise.
const now = () => (player ? player.now : store.at !== null ? store.state.t : Date.now() / 1000);

store.on((ev, state, isLive) => {
  signal.note(ev);
  chronicle.handle(ev, state, isLive);
  scene?.handle(ev, state, isLive);
  if (isLive) sound.handle(ev, state, (chat) => scene?.pan(chat) ?? 0);
  if (ev.kind === 'reset' && state.call?.end === null && !line?.open) hud.line = 'closed';
  if (isLive && ev.kind === 'lanes' && ev.muted && line?.open) line.stop(); // muted on another page
  // Another lane's conversation: shown afresh, from the call the switch opened (or none, when no call runs).
  const arrived = ev.kind === 'call.start' ? ev.lane : ev.kind === 'lanes' && !(state.call && state.call.end === null) ? ev.focused : null;
  if (isLive && arrived && shown !== null && arrived !== shown) feed?.reload();
  if (ev.kind === 'reset' || arrived) shown = state.call && state.call.end === null ? state.call.lane : state.lanes.focused;
  const touches = ev.kind === 'reset' || ev.kind === 'fleet.snapshot' || ev.kind === 'fleet.fault' || ((ev.kind === 'fleet.change' || ev.kind === 'memory.gist' || ev.kind === 'watch') && ev.chat === held);
  if (held && touches) hud.select(held, now());
});

function layout() {
  const w = innerWidth;
  const h = innerHeight;
  const tall = w / h < 0.8;
  document.body.classList.toggle('tall', tall);
  const top = $('top').getBoundingClientRect().bottom;
  const chron = $('chronicle').getBoundingClientRect();
  const foot = $('foot').getBoundingClientRect();
  const read = $('readout').hidden ? 0 : $('readout').getBoundingClientRect().width;
  const free = tall ? { x: 0, y: top, w, h: chron.top - top } : { x: chron.right, y: top, w: w - chron.right - read, h: foot.top - top };
  scene?.resize(w, h, free);
}
addEventListener('resize', layout);

addEventListener('keydown', (ev) => {
  sound.wake();
  const typing = ev.target instanceof HTMLInputElement;
  if (ev.key === 'Escape') {
    if (typing) ev.target.blur();
    else if (hud.popped) hud.pop(null);
    else if (held) act.pick(null);
    return;
  }
  // Alt+1…9 focuses a tab; on a Mac, Option turns the key into another character, so the physical key is read.
  const digit = ev.altKey && !ev.metaKey && !ev.ctrlKey ? /^Digit([1-9])$/.exec(ev.code)?.[1] : null;
  if (digit && mode === 'live') {
    ev.preventDefault();
    const lane = store.state.lanes.lanes[Number(digit) - 1];
    if (lane) act.focus(lane.id);
    return;
  }
  if (typing || ev.metaKey || ev.ctrlKey || ev.altKey) return;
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

async function start() {
  if (mode === 'live') {
    if (!key) {
      hud.banner('This page was opened without its key. Start it with the command `citadel`, which opens it with one.');
      store.load([]);
      return;
    }
    feed = live(store, api, (word, detail) => {
      hud.conn = { word, detail };
      if (word === 'refused') {
        // A restart opened a fresh page with the new key: this one closes itself (a window the browser will not let close keeps the banner).
        if (localStorage.getItem('citadel.key') === key) localStorage.removeItem('citadel.key');
        window.close();
        hud.banner('This tab has no current key: open Citadel from Spotlight, or run `uv run citadel up`.');
      }
      else if (word === 'down') {
        down ??= Date.now();
        if (Date.now() - down < RELOAD_MS) hud.banner('Loading a new build… the call carries on by itself.', false);
        else hud.banner('The engine is not answering. Start it with `citadel`; this page reconnects by itself.');
      } else if (word === 'live') {
        down = null;
        hud.banner(null);
        api.get('/api/state').then((s) => (hud.settings = s.settings), () => {});
        // Opening Citadel is the call: the page starts one by itself, once, unless one is open or he muted.
        if (!called) {
          called = true;
          if (!store.state.lanes.muted && !(store.state.call && store.state.call.end === null)) act.call();
        }
      }
    }, () => location.reload());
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

let before = performance.now();
let painted = 0;
function frame(at) {
  const dt = Math.min(0.1, (at - before) / 1000);
  before = at;
  player?.tick(dt);
  scene?.draw(dt, signal.read(dt), now());
  if (at - painted > 250) {
    painted = at;
    hud.render(store.state, now(), signal, sound, player);
  }
  requestAnimationFrame(frame);
}

layout();
start().then(() => {
  layout();
  requestAnimationFrame(frame);
});
if (mode === 'live' && key) report(window, (body) => api.request('POST', '/api/window', body).catch(() => {})); // the next start opens the window here
window.citadel = { store, scene, player: () => player }; // for looking inside from the console
