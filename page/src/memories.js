// The memories: what the voice knows beyond one conversation, one line each, as the Memory panel and a
// chat's readout show them.
//
// - memoriesFold(map, ev), memoriesSeed(api): the store's memories, name -> {name, line, about, t}, from an event or from the engine.
// - memoriesOf(state, chat): those about one chat (machine:name).
// - memoriesPanel(state, api): the list, newest first; a click opens the full text, Forget acts on its second click. `api` null: a recording.

import { h, fill, parts, day } from './dom.js';

const ARMED_MS = 4000; // an armed Forget rests again after this long

export function memoriesFold(map, ev) {
  map.delete(ev.name);
  if (ev.kind === 'memory.write') map.set(ev.name, { name: ev.name, line: ev.line, about: ev.about, t: ev.t });
}

export const memoriesSeed = (api) => new Map((api.kept ?? []).map((one) => [one.name, one]));

export const memoriesOf = (state, chat) => [...state.memories.values()].filter((one) => one.about?.toLowerCase() === parts(chat)[1].toLowerCase());

const path = (name) => `/api/memory?name=${encodeURIComponent(name)}`;

function row(one, api, draw) {
  const text = h('pre', { hidden: true });
  const said = h('p', { class: 'note bad', hidden: true });
  const fail = (err) => {
    said.textContent = err.message;
    said.hidden = false;
  };
  const head = h('button', { class: 'memory', 'aria-expanded': 'false', onclick: async () => {
    if (text.hidden) {
      try {
        text.textContent = api ? (await api.get(path(one.name))).text : 'The full text needs the engine.';
      } catch (err) {
        fail(err);
        return;
      }
    }
    text.hidden = !text.hidden;
    head.setAttribute('aria-expanded', String(!text.hidden));
  } }, h('b', {}, one.name), one.about ? ` (${one.about})` : null, `: ${one.line}`);
  let timer = null;
  const rest = () => {
    clearTimeout(timer);
    timer = null;
    forget.textContent = 'Forget';
    forget.classList.remove('on');
  };
  const forget = h('button', { class: 'forget', onclick: async () => {
    if (timer === null) {
      forget.textContent = 'Click again to forget';
      forget.classList.add('on');
      timer = setTimeout(rest, ARMED_MS);
      return;
    }
    rest();
    try {
      const left = await (await api.request('DELETE', path(one.name))).json();
      draw(left.kept, left.broken);
    } catch (err) {
      fail(err);
    }
  } }, 'Forget');
  return h('li', {}, h('div', {}, head, h('time', {}, day(one.t)), api ? forget : null), text, said);
}

export function memoriesPanel(state, api) {
  const box = h('section', { class: 'memories' });
  const draw = (kept, broken) => fill(box,
    h('h4', {}, `Memories (${kept.length})`),
    kept.length ? h('ul', {}, [...kept].sort((a, b) => b.t - a.t).map((one) => row(one, api, draw))) : h('p', {}, 'The voice has written no memory yet.'),
    ...broken.map(({ file, why }) => h('p', { class: 'bad' }, `${file} is not read: ${why}`)));
  draw([...state.memories.values()], []);
  // a file he edited by hand, or an opening, is no event: the engine's own list replaces the folded one
  api?.get('/api/memories').then((now) => draw(now.kept, now.broken), (err) => box.append(h('p', { class: 'bad' }, `The memories could not be read afresh: ${err.message}`)));
  return box;
}
