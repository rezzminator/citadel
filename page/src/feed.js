// Where the page's events come from: the engine (live), a recorded call (replay), or the fixture.
//
// - Api: the engine's HTTP routes and its event socket, every request carrying the page token.
// - live(store, api, status): history, then the socket, reconnecting for as long as the page is open;
//   returns { stop, reload }, reload() showing the focused lane's conversation afresh.
// - Outage: what the page says while the engine is gone: calm while it heals itself, red once it needs its owner.
// - Player: plays a recorded list of events on its own clock, with seek and speed.
// - lineHeard(word, down): what a change of the audio line does to the page's banner.
// - leftOver(ev, met, now): whether the call a fresh page found open was only the last page's, now hung up.
// - lines(text): a body of JSON lines as a list of events.

import { laneChain } from './store.js';

export const lines = (text) => text.split('\n').filter((l) => l.trim()).map((l) => JSON.parse(l));

export class ApiError extends Error {
  constructor(status, text) {
    super(text);
    this.status = status;
  }
}

export class Api {
  constructor(key, origin = location.origin) {
    this.key = key;
    this.origin = origin;
  }

  headers(extra = {}) {
    return new Headers({ 'X-Citadel-Key': this.key ?? '', ...extra });
  }

  // `leaving`: the page is closing, and the browser still sends it.
  async request(method, path, body, leaving = false) {
    let res;
    try {
      res = await fetch(this.origin + path, {
        method,
        keepalive: leaving,
        headers: this.headers(body === undefined ? {} : { 'Content-Type': 'application/json' }),
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch (err) {
      throw new ApiError(0, `The engine did not answer (${err.message}).`);
    }
    if (!res.ok) {
      const text = await res.text().catch(() => '');
      let said = text;
      try {
        said = JSON.parse(text).detail ?? text;
      } catch {
        /* the engine's plain words stay as they are */
      }
      throw new ApiError(res.status, typeof said === 'string' && said ? said : `HTTP ${res.status}`);
    }
    return res;
  }

  async get(path) {
    return (await this.request('GET', path)).json();
  }

  async post(path, body = {}) {
    const res = await this.request('POST', path, body);
    return res.headers.get('content-type')?.includes('json') ? res.json() : null;
  }

  async call(id) {
    return lines(await (await this.request('GET', `/api/calls/${encodeURIComponent(id)}`)).text());
  }

  socket(since) {
    const url = new URL('/api/events', this.origin);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    url.searchParams.set('since', String(since));
    url.searchParams.set('k', this.key ?? '');
    url.searchParams.set('page', '1');
    return new WebSocket(url);
  }
}

const GONE_MS = 60000; // a start that fails is explained by the keeper long before; past this not even the keeper answers

export class Outage {
  since = null; // when the engine stopped answering
  cause = null; // why it cannot come back alone, in the keeper's words (it answers 503 in the engine's place)

  // The banner for an engine that does not answer at `now`: its words, and whether it needs him.
  down(now, cause = null) {
    this.since ??= now;
    this.cause = cause ?? this.cause;
    if (this.cause) return [this.cause, true];
    if (now - this.since < GONE_MS) return ['Citadel is coming back… the call carries on by itself.', false];
    return ['Citadel has not come back for a minute. Open Citadel from Spotlight; `uv run citadel status` says why.', true];
  }

  back() {
    this.since = this.cause = null;
  }
}

// What a Line's `word` does to the banner: undefined leaves it, null clears it, 'detail' shows why. `down`: the engine is
// known to be gone, and the outage's own banner stands. A line that closed asks nothing: main.js's keepLine opens one
// when the engine hears no page, so two tabs never take it from each other.
export function lineHeard(word, down) {
  if (word === 'open') return null;
  return word === 'failed' && !down ? 'detail' : undefined;
}

// The call a page finds open as it comes up may be its own from before a reload, which the engine hangs up a moment
// later (half a minute, when the old page went without a goodbye): `ev` is that end, and the page opens its call again. `met`: {call, at} or null, ms.
export function leftOver(ev, met, now) {
  return met !== null && ev.kind === 'call.end' && ev.reason === 'disconnected' && ev.call === met.call && now - met.at < 60000;
}

// Fills the store from the engine and keeps it filled. `status(word, detail)` is told
// 'connecting', 'live', 'down' (engine unreachable; it keeps trying; `detail` is the cause when the keeper gave one, else null) or 'refused' (no valid token).
// `renewed()` is called once another engine answers than the first one met: the page's own code may be older than it.
// `heard(view)` is told what the engine hears of his microphone, five times a second while a line is open.
export async function live(store, api, status, renewed = () => {}, heard = () => {}) {
  let wait = 500;
  let pid = null;
  let stopped = false;
  let last = 0;
  let ws = null; // the open event socket

  // `again`: the socket stayed open, so events went on arriving while this read: they stay, on top of what it read.
  async function history(again = false) {
    const base = await api.get('/api/state');
    // Only the focused lane's open call shows, with the calls it switched back from; a closed call is reached through Past calls.
    const id = base.call?.call ?? base.call?.id ?? null;
    const lane = base.lanes?.focused ?? 'main';
    const ids = id ? laneChain(await api.get('/api/calls'), lane, id) : [];
    const seen = new Set();
    const past = (await Promise.all(ids.map((one) => api.call(one)))).flat().filter((ev) => ev.seq <= base.seq && !seen.has(ev.seq) && seen.add(ev.seq));
    const newer = again ? store.events.filter((ev) => ev.seq > base.seq) : [];
    if (again && store.base?.seq > base.seq) return base; // a later look is shown already
    store.at = null;
    store.load([...past, ...newer], base);
    last = Math.max(last, base.seq);
    return base;
  }

  async function run() {
    while (!stopped) {
      status('connecting');
      try {
        const base = await history();
        last = base.seq;
        await new Promise((resolve, reject) => {
          ws = api.socket(last);
          ws.onmessage = (msg) => {
            const data = JSON.parse(msg.data);
            if (data.hello) {
              pid ??= data.hello.pid;
              if (data.hello.pid !== pid) return renewed();
              status('live', data.hello);
              wait = 500;
              return;
            }
            if (data.hearing) return heard(data.hearing);
            if (data.seq <= last) return;
            last = data.seq;
            store.push(data);
          };
          ws.onclose = resolve;
          ws.onerror = () => reject(new ApiError(0, 'The event socket closed.'));
        });
      } catch (err) {
        if (err.status === 403) {
          status('refused', err.message);
          return;
        }
        status('down', err.status === 503 ? err.message : null);
      }
      if (stopped) return;
      status('down', null);
      await new Promise((r) => setTimeout(r, wait));
      wait = Math.min(wait * 2, 2000);
    }
  }

  run();
  return {
    stop: () => {
      stopped = true;
    },
    // one that fails starts over with a new socket, whose own history shows the lane
    reload: () =>
      history(true).catch((err) => {
        console.warn('the lane could not be read; connecting again:', err);
        ws?.close();
      }),
  };
}

// A recorded call on its own clock. Silences longer than `gap` seconds are crossed in one step,
// so the page never sits still; the timeline keeps the real times.
export class Player {
  constructor(store, events, { speed = 1, gap = 4 } = {}) {
    this.store = store;
    this.events = events;
    this.speed = speed;
    this.gap = gap;
    this.i = 0;
    this.playing = false;
    this.start = events[0]?.t ?? 0;
    this.end = events.at(-1)?.t ?? 0;
    this.now = this.start;
    this.onchange = () => {};
    store.at = null;
    store.load([], null);
  }

  play() {
    if (this.i >= this.events.length) this.seek(this.start);
    this.playing = true;
    this.onchange();
  }

  pause() {
    this.playing = false;
    this.onchange();
  }

  toggle() {
    if (this.playing) this.pause();
    else this.play();
  }

  // Called once a frame with the seconds since the last frame.
  tick(dt) {
    if (!this.playing) return;
    const next = this.events[this.i];
    if (!next) {
      this.pause();
      return;
    }
    this.now += dt * this.speed;
    if (next.t - this.now > this.gap) this.now = next.t - 1;
    while (this.i < this.events.length && this.events[this.i].t <= this.now) {
      this.store.push(this.events[this.i]);
      this.i += 1;
    }
  }

  seek(t) {
    this.now = Math.min(Math.max(t, this.start), this.end);
    this.i = this.events.findIndex((ev) => ev.t > this.now);
    if (this.i < 0) this.i = this.events.length;
    this.store.at = null;
    this.store.load(this.events.slice(0, this.i), null);
    this.onchange();
  }
}
