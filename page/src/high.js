// high.js: the words over the land. Left of the tower: whether anything needs him, and what. Right of it: what was
// said last, how the call stands, and what went wrong.
//
// - asks(chat), callSays(...): the sentences, pure.
// - High: writes them into the page, only what changed.

import { h, fill, clock, day, timer } from './dom.js';
import { ago, needs, headline } from './fleet.js';
import { meter, tightest } from './store.js';

const FRESH = 90; // seconds the last words stand before the call's own state takes their place
const NEAR = 0.2; // a limit with less than this left is told beside the call
const TROUBLE = 40; // seconds a problem is said here; the conversation keeps it

/** What a chat that wants something says of itself. */
export function asks(c) {
  const time = c.time === null ? null : ago(c.time);
  switch (c.look) {
    case 'waiting': return time ? `waits for you, ${time}` : 'waits for you';
    case 'failed': return time ? `failed ${time} ago` : 'failed';
    case 'stalled': return time ? `went quiet ${time} ago` : 'went quiet';
    default: return time ? `finished ${time} ago` : 'finished';
  }
}

/** How the call stands: {rest, line}: what the tower says when nobody speaks, and the small line under it. */
export function callSays({ call, muted, wake, opening, mode, away = null, quota = null }, now) {
  if (mode !== 'live') return { rest: 'A recorded call.', line: call ? `${day(call.start)}, ${call.voice}` : '' };
  if (away) return { rest: 'Citadel does not answer.', line: `This is how it stood at ${clock(away).slice(0, 5)}.` };
  if (muted) {
    const word = wake?.word ? wake.word[0].toUpperCase() + wake.word.slice(1) : '';
    if (wake?.fault) return { rest: 'Muted.', line: `Only the button unmutes: ${wake.fault}` };
    return { rest: word ? `Muted. Say “${word}” and speak.` : 'Muted.', line: '' };
  }
  if (!call || call.end !== null) return opening ? { rest: 'Opening the line…', line: '' } : { rest: 'No call is open.', line: 'Click the tower to open one.' };
  const tight = tightest(quota, now), left = tight ? tight.v.left / tight.m.line : 1;
  const held = Math.max(0, ...(quota?.meters ?? []).map((m) => meter(m, now).held));
  const limit = held ? ` · the provider said to wait ${ago(held)}` : left < NEAR ? ` · ${Math.floor(left * 100)}% left of its ${tight.m.label}` : '';
  const line = `${call.mode === 'text' ? 'Typed call' : 'On the line'}, ${timer(now - call.start)}${limit}`;
  if (call.session === 'lost') return { rest: 'The session is lost.', line: call.detail ?? line };
  if (call.session !== 'ready') return { rest: call.session === 'reconnecting' ? 'The session broke. It is coming back.' : 'Opening the line…', line };
  return { rest: call.mode === 'text' ? 'Reading what you type.' : 'Listening.', line };
}

export class High {
  constructor({ onPick }) {
    this.onPick = onPick;
    this.asking = new Map(); // id -> its entry in the list: it stays the same one under his hand while its words change
    for (const id of ['headline', 'rest', 'needs', 'his', 'said', 'trouble', 'call']) this[id] = document.getElementById(id);
  }

  say(el, text) {
    if (el.textContent !== text) el.textContent = text;
  }

  /** `past`: the moment looked back to, or null. `watched`: whether an engine ran then. */
  chats(chats, past, watched = true) {
    const { title, rest } = headline(chats);
    this.say(this.headline, past === null ? title : `${new Date(past * 1000).toLocaleDateString('en', { weekday: 'long' })}, ${clock(past).slice(0, 5)}`);
    this.say(this.rest, past !== null && !watched ? 'Nobody watched then.' : past !== null && !chats.length ? 'No chat was open.' : rest);
    const list = needs(chats), drawn = JSON.stringify(list.map((c) => [c.id, c.look, asks(c)]));
    if (drawn === this.drawn) return;
    this.drawn = drawn;
    const was = this.asking, at = document.activeElement;
    this.asking = new Map(list.map((c) => [c.id, was.get(c.id) ?? h('li', {}, h('button', { onclick: () => this.onPick(c.id) }, h('b'), h('span'), h('em')))]));
    for (const c of list) {
      const button = this.asking.get(c.id).children[0], [name, project, asked] = button.children;
      button.className = c.look === 'stalled' ? 'failed' : c.look;
      button.style.setProperty('--look', `var(--${c.look})`);
      this.say(name, c.name);
      this.say(project, c.project);
      this.say(asked, `· ${asks(c)}`);
    }
    const order = [...this.asking.values()];
    if (order.length === this.needs.children.length && order.every((el, i) => this.needs.children[i] === el)) return;
    fill(this.needs, order);
    if (order.some((el) => el.children[0] === at)) at.focus({ preventScroll: true });
  }

  words(state, now, about) {
    const last = (kind) => state.lines.findLast((l) => l.kind === kind && l.text);
    const his = last('user'), voice = last('voice'), says = callSays({ call: state.call, muted: state.lanes.muted, wake: state.wake, quota: state.quota, ...about }, now);
    const heard = this.fresh('user', his, now), told = this.fresh('voice', voice, now) || state.speaking.voice;
    this.say(this.his, his && (heard || told) ? his.text : '');
    const answered = voice && told && (!heard || voice.t >= his.t);
    this.say(this.said, answered ? voice.text : heard ? '' : says.rest);
    this.said.classList.toggle('full', this.said.scrollHeight > this.said.clientHeight + 2);
    this.say(this.call, says.line);
    const wrong = state.lines.findLast((l) => l.kind === 'error' && !l.over && now - l.last < TROUBLE);
    this.say(this.trouble, wrong?.text ?? '');
  }

  // Words stay as long after they last grew as they would after they came.
  fresh(who, line, now) {
    if (!line) return false;
    const seen = (this.seen ??= {}), key = `${line.id} ${line.text.length}`;
    if (seen[who]?.key !== key) seen[who] = { key, t: seen[who]?.key?.startsWith(`${line.id} `) ? now : line.t };
    return now - seen[who].t < FRESH && now >= line.t - 1;
  }
}
