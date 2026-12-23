// The chronicle: the call as words. What he said, what the voice said, every deed with the whole
// text it carried, every answer that came in. One element per line of the store, kept in step.

import { h, clock, span, count, parts, called } from './dom.js';
import { plain } from './store.js';

const GLYPH = { fleet: '◎', chat_read: '↙', chat_search: '⌕', chat_send: '↗', chat_status: '◔', chat_rename: '✐', memory_write: '✎', order: '§', watch: '◉', recall: '↺', tool_search: '⌕', stop_talking: '∅', mute: '⊘', chat_new: '✚', frontier: '✎', news: '◉', limit: '◔' };

// System lines: quiet, and folded into one when two or more follow each other.
export const quiet = (it) => it.kind === 'call' || it.kind === 'anchor' || it.kind === 'compact' || it.kind === 'remembered' || (it.kind === 'session' && it.state !== 'lost');

// The chronicle's lines as the page shows them: each id alone, or a run of quiet lines folded together.
export function groupLines(lines) {
  const out = [];
  let run = null;
  for (const it of lines) {
    if (quiet(it) && run && quiet(run.last)) run.ids.push(it.id);
    else out.push((run = { ids: [it.id] }).ids);
    run.last = it;
  }
  return out;
}

/** The head of a problem's one line: how often and when last, and whether it is over. */
export const problemHead = (it) => ['a problem', it.count > 1 ? `${it.count} times, last ${clock(it.last).slice(0, 5)}` : null, it.over ? 'over' : null].filter(Boolean).join(' · ');

// A time is shown when two minutes or more passed since the last one shown (every line carries its time on hover).
/** What a failed tool's card says: one plain sentence; an older journal's raw error is cut to its first. */
export const wentWrong = (it) => plain(it.error ?? it.result ?? '');

/** Why the voice was given its memory, by the reasons of `memory.anchor`. */
const ANCHORED = {
  start: 'the voice is given its starting memory',
  window: 'the oldest turns dropped out of the voice’s window, so its memory was given to it again',
  manual: 'memory given to the voice again, on request',
  fresh: 'the conversation went on in a fresh session, which was given its memory',
};

export const STAMP_S = 120;
export const stamp = (last, t) => last == null || t - last >= STAMP_S;

// What a deed is, in words: [while it runs, once it is done].
function phrase(deed, name) {
  const a = deed.args ?? {};
  const who = h('b', {}, name ?? a.chat ?? 'a chat');
  switch (deed.tool) {
    case 'fleet':
      return [['listing the fleet'], ['listed the fleet']];
    case 'chat_read':
      if (a.what === 'outline') return [['outlining ', who], ['outlined ', who, a.start ? ` from entry ${a.start}` : '']];
      if (a.what === 'entries') {
        const which = a.start ? `entries ${a.start}–${a.start + (a.n ?? 6) - 1}` : `last ${a.n ?? 6} entries`;
        return [['reading ', who, `'s ${which}`], ['read ', who, `'s ${which}`]];
      }
      return [['reading ', who, "'s last answer"], ['read ', who, "'s last answer"]];
    case 'chat_search': {
      const where = a.chat === 'all' ? h('b', {}, 'every chat') : who;
      return [['searching ', where, ` for “${a.words ?? ''}”`], ['searched ', where, ` for “${a.words ?? ''}”`]];
    }
    case 'chat_send':
      return [['sending to ', who], ['sent to ', who, a.tell_me ? ' · will say when it answers' : '']];
    case 'chat_status':
      return [['checking ', who], ['checked ', who]];
    case 'memory_write':
      return [['writing a memory'], [`wrote the memory “${a.name ?? ''}”`]];
    case 'memory_open':
      return [[`opening the memory “${a.name ?? ''}”`], [`opened the memory “${a.name ?? ''}”`]];
    case 'memory_forget':
      return [[`forgetting “${a.name ?? ''}”`], [`forgot “${a.name ?? ''}”`]];
    case 'order':
      if (a.op === 'remove') return [['dropping an order'], [`dropped order [${a.n}]`]];
      if (a.op === 'edit') return [['changing an order'], [`changed order [${a.n}]`]];
      return [['taking a standing order'], ['took a standing order']];
    case 'watch':
      return a.on === false ? [['letting go of ', who], ['stopped watching ', who]] : [['watching ', who], ['watching ', who, ' for its next answer']];
    case 'stop_talking':
      return [['going silent'], ['silent until you speak']];
    case 'chat_rename':
      return [['renaming ', who], ['renamed ', who, ' to ', h('b', {}, a.name ?? '…')]];
    case 'mute':
      return [['muting itself'], ['muted itself']];
    case 'tool_search':
      return [[`looking for a tool: “${a.words ?? ''}”`], [`looked for a tool: “${a.words ?? ''}”`]];
    case 'chat_new':
      return [['starting the chat ', h('b', {}, a.name ?? '…')], ['started the chat ', h('b', {}, a.name ?? '…')]];
    case 'frontier':
      return [['keeping this conversation’s memory'], ['kept this conversation’s memory', a.title ? `: ${a.title}` : '']];
    case 'news':
      return [['setting which news it says'], ['set the news of ', a.chat ? who : h('b', {}, 'every chat'), ` to “${a.level ?? ''}”`]];
    case 'limit':
      return [['reading the limit'], ['read the limit']];
    case 'recall':
      return [[`looking back for “${a.query ?? ''}”`], [`looked back for “${a.query ?? ''}”`]];
    default:
      return [[deed.tool], [deed.tool]];
  }
}

// A quiet line carries the few words its fold shows when it is the newest of the run.
const quietly = (el, say) => {
  el.dataset.say = say;
  return el;
};

const block = (title, text) => h('section', {}, h('h4', {}, title), h('pre', {}, text));

export class Chronicle {
  // `root` holds #lines and #newer. `lane`: the lane whose conversation it shows (a reset line of another lane stays out).
  constructor(root, { onChat }) {
    this.root = root;
    this.list = root.querySelector('#lines');
    this.newer = root.querySelector('#newer');
    this.onChat = onChat;
    this.lane = null;
    this.els = new Map();
    this.problems = new Map(); // line id -> its element: a problem's line changes as it recurs and ends
    this.done = 0;
    this.stick = true;
    this.tail = null; // the last thing appended: {el, quiet, fold}
    this.stampAt = null; // when the last time shown was
    this.list.addEventListener('scroll', () => {
      this.stick = this.list.scrollHeight - this.list.scrollTop - this.list.clientHeight < 90;
      if (this.stick) this.newer.hidden = true;
    });
    this.newer.addEventListener('click', () => this.bottom(true));
  }

  bottom(force) {
    if (force) this.stick = true;
    if (this.stick) {
      this.list.scrollTop = this.list.scrollHeight;
      this.newer.hidden = true;
    } else {
      this.newer.hidden = false;
    }
  }

  clear() {
    this.list.replaceChildren();
    this.problems.clear();
    this.tail = null;
    this.stampAt = null;
  }

  handle(ev, state, live) {
    if (ev.kind === 'reset') {
      this.clear();
      this.els.clear();
      this.done = 0;
    }
    const touched = { 'user.words': 'u', 'user.typed': 'u', 'voice.words': 'v', interrupt: 'v', 'memory.gist': 'v' }[ev.kind];
    if (touched) this.patch(state.byId.get(`${touched}:${ev.call}:${ev.turn}`), live);
    if (ev.kind === 'deed.end') this.patch(state.byId.get(`d:${ev.call}:${ev.deed}`), live);
    if (ev.kind === 'call.end') for (const el of this.list.querySelectorAll('.deed.run')) el.classList.replace('run', 'bad');
    for (; this.done < state.lines.length; this.done += 1) {
      const it = state.lines[this.done];
      if (this.els.has(it.id)) continue;
      // the lane started over: its older lines go; another lane's start-over is not this conversation's
      if (it.kind === 'reset') {
        if (it.lane && this.lane && it.lane !== this.lane) continue;
        this.clear();
      }
      const el = this.make(it);
      if (it.kind === 'error') el.dataset.line = it.id;
      if (live) el.classList.add('fresh');
      this.els.set(it.id, el);
      this.add(it, el);
    }
    for (const [id, el] of this.problems) this.problem(el, state.byId.get(id));
    if (!this.list.querySelector('.line:not(.empty)') && !this.list.querySelector('.empty')) this.list.append(h('div', { class: 'line empty' }, 'Nothing said in this conversation yet. Speak once the call opens (Unmute first when muted), or type here.'));
    else if (this.list.querySelector('.line:not(.empty)')) this.list.querySelector('.empty')?.remove();
    this.now?.classList.remove('now');
    const last = [...state.lines].reverse().find((l) => l.kind === 'user' || l.kind === 'voice');
    this.now = last ? this.els.get(last.id) : null;
    this.now?.classList.add('now');
    this.bottom(ev.kind === 'reset');
  }

  // Appends a line; quiet lines that follow each other fold into one, opened by a click.
  add(it, el) {
    const q = quiet(it);
    const tail = this.tail;
    if (q && tail?.quiet && tail.el.isConnected) {
      if (!tail.fold) {
        const inside = h('div', { class: 'inside' });
        const label = h('span', {});
        const fold = h('div', { class: 'line fold' }, h('button', { class: 'head', 'aria-expanded': 'false', onclick: (e) => e.currentTarget.setAttribute('aria-expanded', String(fold.classList.toggle('open'))) }, h('i', {}, '⋯'), label, h('em', {})), inside);
        tail.el.replaceWith(fold);
        inside.append(tail.el);
        tail.fold = { el: fold, inside, label, n: 1 };
      }
      const f = tail.fold;
      f.inside.append(el);
      f.n += 1;
      f.label.textContent = `${f.n} system notes`;
      f.el.querySelector('em').textContent = el.dataset.say ?? '';
      return;
    }
    this.list.append(el);
    this.tail = { el, quiet: q, fold: null };
  }

  // The time a line shows: always on hover, on the line only when two minutes passed since the last shown.
  at(t) {
    const show = stamp(this.stampAt, t);
    if (show) this.stampAt = t;
    return h('time', { title: clock(t), class: show ? '' : 'hush' }, clock(t).slice(0, 5));
  }

  name(chat) {
    return chat ? h('b', { class: 'chat', onclick: (e) => (e.stopPropagation(), this.onChat(chat)) }, called(chat)) : null;
  }

  make(it) {
    const at = this.at(it.t);
    switch (it.kind) {
      case 'user':
      case 'voice': {
        const el = h('div', { class: `line said ${it.kind}`, title: clock(it.t) }, h('header', {}, it.kind === 'user' ? h('i', {}, it.typed ? 'You, typed' : 'You') : h('i', { class: 'mark', role: 'img', 'aria-label': 'Citadel', title: 'Citadel' }), at, h('span', { class: 'lag' })), h('p', {}));
        el.text = '';
        this.words(el, it, false);
        return el;
      }
      case 'thought':
        return h('div', { class: 'line thought', onclick: (e) => e.currentTarget.classList.toggle('open') }, h('i', {}, 'thought'), h('p', {}, it.text));
      case 'deed': {
        const el = h('div', { class: 'line deed' }, h('button', { class: 'head', onclick: () => el.classList.toggle('open') }, h('i', { class: 'glyph' }, GLYPH[it.tool] ?? '·'), h('span', { class: 'what' }), h('span', { class: 'meta' })), h('p', { class: 'carry' }), h('div', { class: 'more' }));
        this.deed(el, it);
        return el;
      }
      case 'answered':
        return h('div', { class: `line answered${it.watched ? ' watched' : ''}`, onclick: () => this.onChat(it.chat) }, h('header', {}, h('i', {}, '◆'), this.name(it.chat), ' answered', h('span', { class: 'meta' }, `${parts(it.chat)[0]} · ${count(it.chars)} characters${it.seconds ? ` · worked ${span(it.seconds)}` : ''}`), at), h('p', {}, it.head));
      case 'told':
        return h('div', { class: 'line told' }, h('header', {}, h('i', {}, '✉'), h('b', {}, it.sender), ' asks Citadel to tell you', at), h('p', {}, it.text));
      case 'error': {
        const el = h('div', { class: 'line error' }, h('header', {}, h('i', {}, '!'), h('span', { class: 'what' }), at), h('p', {}, it.text));
        this.problem(el, it);
        this.problems.set(it.id, el);
        return el;
      }
      case 'order': {
        const did = { add: 'standing order', edit: 'order changed', remove: 'order dropped' }[it.op];
        return h('div', { class: 'line memory' }, h('header', {}, h('i', {}, '§'), `${did} [${it.n}]`, at), it.text ? h('p', {}, it.text) : null);
      }
      case 'remembered':
        return quietly(h('div', { class: 'line small remembered' }, it.text, at), it.text);
      case 'compact':
        return quietly(h('div', { class: 'line small compact' }, `memory compacted · ${it.window == null ? '—' : count(it.window)} tokens → ${count(it.chars)} characters · +${it.add} ✎${it.edit} −${it.remove}`, at), 'memory compacted');
      case 'anchor': {
        const why = ANCHORED[it.reason] ?? 'memory given to the voice again';
        return quietly(h('div', { class: 'line small anchor' }, `${why} · ${count(it.chars)} characters`, at), it.reason === 'start' ? 'memory given' : 'memory given again');
      }
      case 'session':
        return quietly(h('div', { class: `line small${it.state === 'lost' ? ' bad' : ''}` }, `session ${it.state}`, at), `session ${it.state}`);
      case 'call':
        return quietly(h('div', { class: 'line rule' }, it.on ? `call opened · ${it.mode} · ${String(it.model).replace('models/', '')} · ${it.voice}` : `call closed · ${it.reason}`, at), it.on ? 'call opened' : `call closed · ${it.reason}`);
      case 'reset':
        return h('div', { class: 'line rule restart' }, 'conversation started over', at);
      default:
        return h('div', { class: 'line small' }, it.kind);
    }
  }

  problem(el, it) {
    if (!it) return;
    el.querySelector('.what').textContent = problemHead(it);
    if (el.classList.contains('over') && !it.over && el.isConnected) { // it came back: the store moved it to the end too
      this.list.append(el);
      this.tail = { el, quiet: false, fold: null };
    }
    el.classList.toggle('over', it.over);
  }

  patch(it, live) {
    const el = it && this.els.get(it.id);
    if (!el) return;
    if (it.kind === 'deed') this.deed(el, it);
    else this.words(el, it, live);
  }

  // Words arrive a few at a time: each new piece fades in where the last one ended.
  words(el, it, live) {
    const p = el.querySelector('p');
    const text = it.text ?? '';
    if (text.startsWith(el.text) && el.text) {
      const add = text.slice(el.text.length);
      if (add) p.append(h('span', { class: live ? 'w' : '' }, add));
    } else {
      p.replaceChildren(h('span', { class: live ? 'w' : '' }, text));
    }
    el.text = text;
    el.classList.toggle('open', it.kind === 'user' && !it.final);
    if (it.kind === 'voice') {
      el.classList.toggle('cut', it.cut);
      const lag = el.querySelector('.lag');
      lag.replaceChildren(it.lag != null ? `${it.lag.toFixed(1)} s after you` : '', it.cut ? ' · you cut it off' : '', ...it.gists.flatMap((chat) => [' · kept as its memory of ', this.name(chat)]));
    }
  }

  deed(el, it) {
    const [machine, name] = it.chat ? [parts(it.chat)[0], called(it.chat)] : ['', null];
    const [running, finished] = phrase(it, name);
    el.className = `line deed ${it.running ? 'run' : it.ok ? 'ok' : 'bad'}${el.classList.contains('open') ? ' open' : ''}${el.classList.contains('fresh') ? ' fresh' : ''}`;
    const what = el.querySelector('.what');
    what.replaceChildren(...(it.running ? running : finished));
    const who = what.querySelector('b');
    if (who && it.chat) {
      who.className = 'chat';
      who.onclick = (e) => (e.stopPropagation(), this.onChat(it.chat));
    }
    el.querySelector('.meta').textContent = [machine, it.running ? 'running' : span(it.seconds), it.running || it.ok ? null : 'failed'].filter(Boolean).join(' · ');
    const carry = it.tool === 'chat_send' ? it.args.prompt : it.tool === 'order' ? it.args.text : it.running ? '' : it.ok ? it.result : wentWrong(it);
    el.querySelector('.carry').textContent = carry ?? '';
    const more = el.querySelector('.more');
    more.replaceChildren(block('what the voice asked for', JSON.stringify(it.args ?? {}, null, 2)));
    if (!it.running) more.append(block(it.ok ? 'what the voice received' : 'what went wrong', (it.ok ? it.result : wentWrong(it)) ?? ''));
    if (it.full && it.ok) more.append(block(`the whole text, uncut (${count(it.full.length)} characters; the voice received ${count(it.result.length)})`, it.full));
    if (it.lag != null) more.append(h('p', { class: 'note' }, `started ${it.lag.toFixed(1)} s after you finished speaking · ${clock(it.t)}`));
  }
}
