// The chronicle: the call as words. What he said, what the voice said, every deed with the whole
// text it carried, every answer that came in. One element per line of the store, kept in step.

import { h, clock, span, count, parts } from './dom.js';

const GLYPH = { fleet: '◎', chat_read: '↙', chat_search: '⌕', chat_send: '↗', chat_status: '◔', memory_write: '✎', order: '§', watch: '◉', recall: '↺', tool_search: '⌕', stop_talking: '∅' };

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
    case 'tool_search':
      return [[`looking for a tool: “${a.words ?? ''}”`], [`looked for a tool: “${a.words ?? ''}”`]];
    case 'recall':
      return [[`looking back for “${a.query ?? ''}”`], [`looked back for “${a.query ?? ''}”`]];
    default:
      return [[deed.tool], [deed.tool]];
  }
}

const block = (title, text) => h('section', {}, h('h4', {}, title), h('pre', {}, text));

export class Chronicle {
  constructor(root, { onChat }) {
    this.root = root;
    this.list = root.querySelector('#lines');
    this.newer = root.querySelector('#newer');
    this.onChat = onChat;
    this.els = new Map();
    this.done = 0;
    this.stick = true;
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

  handle(ev, state, live) {
    if (ev.kind === 'reset') {
      this.list.replaceChildren();
      this.els.clear();
      this.done = 0;
      if (state.lines.length === 0) this.list.append(h('div', { class: 'line empty' }, 'No call in this tab yet. Speak once it opens (Unmute first when muted), or type below.'));
    }
    const touched = { 'user.words': 'u', 'user.typed': 'u', 'voice.words': 'v', interrupt: 'v', 'memory.gist': 'v' }[ev.kind];
    if (touched) this.patch(state.byId.get(`${touched}:${ev.call}:${ev.turn}`), live);
    if (ev.kind === 'deed.end') this.patch(state.byId.get(`d:${ev.call}:${ev.deed}`), live);
    if (ev.kind === 'call.end') for (const el of this.list.querySelectorAll('.deed.run')) el.classList.replace('run', 'bad');
    if (this.done < state.lines.length && this.done === 0) this.list.querySelector('.empty')?.remove();
    for (; this.done < state.lines.length; this.done += 1) {
      const it = state.lines[this.done];
      if (this.els.has(it.id)) continue;
      const el = this.make(it);
      if (live) el.classList.add('fresh');
      this.els.set(it.id, el);
      this.list.append(el);
    }
    this.now?.classList.remove('now');
    const last = [...state.lines].reverse().find((l) => l.kind === 'user' || l.kind === 'voice');
    this.now = last ? this.els.get(last.id) : null;
    this.now?.classList.add('now');
    this.bottom(ev.kind === 'reset');
  }

  name(chat) {
    return chat ? h('b', { class: 'chat', onclick: (e) => (e.stopPropagation(), this.onChat(chat)) }, parts(chat)[1]) : null;
  }

  make(it) {
    const at = h('time', {}, clock(it.t));
    switch (it.kind) {
      case 'user':
      case 'voice': {
        const el = h('div', { class: `line said ${it.kind}` }, h('header', {}, h('i', {}, it.kind === 'user' ? (it.typed ? 'you, typed' : 'you') : 'power agent'), at, h('span', { class: 'lag' })), h('p', {}));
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
        return h('div', { class: 'line told' }, h('header', {}, h('i', {}, '✉'), h('b', {}, it.sender), ' asks Power Agent to tell you', at), h('p', {}, it.text));
      case 'error':
        return h('div', { class: 'line error' }, h('header', {}, h('i', {}, '!'), `failed: ${it.where}`, at), h('p', {}, it.text));
      case 'fault':
        return h('div', { class: `line small${it.error ? ' bad' : ''}` }, it.error ? `${it.machine} could not be listed: ${it.error}` : `${it.machine} answers again`, at);
      case 'order': {
        const did = { add: 'standing order', edit: 'order changed', remove: 'order dropped' }[it.op];
        return h('div', { class: 'line memory' }, h('header', {}, h('i', {}, '§'), `${did} [${it.n}]`, at), it.text ? h('p', {}, it.text) : null);
      }
      case 'remembered':
        return h('div', { class: 'line remembered' }, it.text, at);
      case 'compact':
        return h('div', { class: 'line small compact' }, `memory compacted · ${it.window == null ? '—' : count(it.window)} tokens → ${count(it.chars)} characters · +${it.add} ✎${it.edit} −${it.remove}`, at);
      case 'anchor': {
        const why = { start: 'the voice is given its starting memory', window: 'the oldest turns dropped out of the voice’s window, so its memory was given to it again', manual: 'memory given to the voice again, on request' }[it.reason];
        return h('div', { class: 'line small anchor' }, `${why} · ${count(it.chars)} characters`, at);
      }
      case 'session':
        return h('div', { class: `line small${it.state === 'lost' ? ' bad' : ''}` }, `session ${it.state}${it.detail ? `: ${it.detail}` : ''}`, at);
      case 'call':
        return h('div', { class: 'line rule' }, it.on ? `call opened · ${it.mode} · ${String(it.model).replace('models/', '')} · ${it.voice}` : `call closed · ${it.reason}`, at);
      default:
        return h('div', { class: 'line small' }, it.kind);
    }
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
    const [machine, name] = it.chat ? parts(it.chat) : ['', null];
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
    const carry = it.tool === 'chat_send' ? it.args.prompt : it.tool === 'order' ? it.args.text : it.running ? '' : it.ok ? it.result : it.error ?? it.result;
    el.querySelector('.carry').textContent = carry ?? '';
    const more = el.querySelector('.more');
    more.replaceChildren(block('what the voice asked for', JSON.stringify(it.args ?? {}, null, 2)));
    if (!it.running) more.append(block(it.ok ? 'what the voice received' : 'what went wrong', (it.ok ? it.result : it.error ?? it.result) ?? ''));
    if (it.full) more.append(block(`the whole text, uncut (${count(it.full.length)} characters; the voice received ${count(it.result.length)})`, it.full));
    if (it.lag != null) more.append(h('p', { class: 'note' }, `started ${it.lag.toFixed(1)} s after you finished speaking · ${clock(it.t)}`));
  }
}
