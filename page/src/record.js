// record.js: the days on record, at the foot of the page: how many chats worked, a mark for every day, and the
// hand that looks back. In a recording it is the recording's own length, and the same hand moves through it.
//
// - marks(from, to, width): where the clock's marks stand, pure.
// - Record: the bars for scene.js, the marks, the moment under the pointer, playing and coming back.

import { h, fill, clock, tickEvery } from './dom.js';
import { ago } from './fleet.js';

const BAR = 6; // px a bar takes
const PLAYED = 45; // seconds the whole record takes when played
const LEAST = 600; // seconds on record before they are worth looking back through
const NOW = 60; // seconds from the newest moment that still count as now

/** [{x: 0..1, says, day}]: a mark at every round hour that fits, a day's name at its midnight. */
export function marks(from, to, width) {
  const every = tickEvery(to - from, width), out = [];
  const midnight = new Date(from * 1000);
  midnight.setHours(0, 0, 0, 0);
  for (let i = 0; ; i += 1) {
    const at = new Date(midnight); // counted on the wall clock, so a clock change moves no mark off its hour
    at.setSeconds(i * every);
    const t = at.getTime() / 1000, x = (t - from) / (to - from);
    if (t >= to) break;
    if (x * width < 24 || (1 - x) * width < 24) continue;
    const day = at.getHours() === 0 && at.getMinutes() === 0;
    out.push({ x, day, says: day ? `${at.toLocaleDateString('en', { weekday: 'short' })} ${at.getDate()}` : clock(t).slice(0, every < 60 ? 8 : 5) });
  }
  return out;
}

const moment = (t) => `${new Date(t * 1000).toLocaleDateString('en', { weekday: 'short' })} ${clock(t).slice(0, 5)}`;

export class Record {
  // `onLook(t)`: he looks at the land as it was at `t`; null = back to now. `player`: the recording's, or null.
  constructor(root, { history, onLook, player = null }) {
    Object.assign(this, { root, history, onLook, player });
    [this.input, this.marks, this.moment, this.play, this.back, this.days] = ['input', '#marks', '#moment', '#play', '#back', '#days'].map((at) => root.querySelector(at));
    this.past = null;
    this.playing = false;
    this.input.addEventListener('input', () => this.look(Number(this.input.value)));
    this.play.onclick = () => this.toggle();
    this.back.onclick = () => this.look(null);
    this.days.addEventListener('pointermove', (ev) => {
      const box = this.days.getBoundingClientRect();
      this.point((ev.clientX - box.left) / box.width);
    });
    this.days.addEventListener('pointerleave', () => (this.moment.textContent = ''));
  }

  /** The strip's place in the page's units. */
  place(x, w) {
    this.x = x;
    this.w = w;
    this.counted = 0;
  }

  /** Counts the bars again (every few seconds, and when the record changed) and writes the marks. */
  count(now) {
    const p = this.player;
    this.from = p ? p.start : this.history.from;
    this.to = p ? p.end : now;
    this.counted = performance.now();
    const some = this.from !== null && this.to - this.from > (p ? 1 : LEAST) && this.w > 40;
    this.bars = some ? this.history.busy(this.from, this.to, Math.floor(this.w / BAR)) : null;
    this.root.classList.toggle('empty', !some);
    if (!some) return;
    this.input.min = String(Math.floor(this.from));
    this.input.max = String(Math.ceil(this.to));
    this.input.step = p ? '1' : '60';
    if (this.past === null && !p) {
      this.input.value = this.input.max;
      this.input.setAttribute('aria-valuetext', 'now');
    }
    const drawn = marks(this.from, this.to, this.w), key = JSON.stringify(drawn.map((m) => [Math.round(m.x * this.w), m.says]));
    if (key !== this.written) fill(this.marks, drawn.map((m) => h('span', { class: m.day ? 'day' : '', style: `left:${m.x * 100}%` }, m.says)));
    this.written = key;
    this.play.title = p ? 'Play the recording (Space)' : `Play the last ${ago(this.to - this.from)} (Space)`;
  }

  point(x) {
    if (!this.bars || x < 0 || x > 1) return;
    const n = this.bars[Math.min(this.bars.length - 1, Math.floor(x * this.bars.length))], t = this.from + x * (this.to - this.from);
    this.moment.textContent = `${this.player ? clock(t) : moment(t)} · ${n < 0 ? 'nobody watched' : `${Math.round(n)} working`}`;
    this.moment.style.left = `${Math.min(1 - 80 / this.w, Math.max(80 / this.w, x)) * 100}%`;
  }

  look(t) {
    if (this.player) {
      this.player.seek(t ?? this.player.end);
      return;
    }
    this.past = t === null || t > this.to - NOW ? null : t;
    if (this.past === null) this.playing = false;
    this.input.value = String(this.past ?? this.input.max);
    this.input.setAttribute('aria-valuetext', this.past === null ? 'now' : moment(this.past));
    this.onLook(this.past);
  }

  toggle() {
    if (this.player) return this.player.toggle();
    if (!this.bars) return;
    this.playing = !this.playing;
    if (this.playing && this.past === null) this.look(this.from + 1);
  }

  /** Each frame: moves on while playing; {bars, cursor, x, w} for the scene. */
  tick(dt, now) {
    if (this.w && (performance.now() - this.counted > 10000 || !this.counted)) this.count(now);
    const p = this.player, playing = p ? p.playing : this.playing;
    if (!p && this.playing) this.look(this.past + (dt * (this.to - this.from)) / PLAYED);
    if (this.play.textContent !== (playing ? 'Stop' : 'Play')) this.play.textContent = playing ? 'Stop' : 'Play';
    if (!this.bars) return null;
    const at = p ? p.now : this.past;
    if (p) {
      this.input.value = String(p.now);
      this.input.setAttribute('aria-valuetext', clock(p.now));
    }
    return { bars: this.bars, x: this.x, w: this.w, cursor: at === null ? null : (at - this.from) / (this.to - this.from) };
  }
}
