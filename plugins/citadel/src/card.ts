// Citadel's one look in the transcript, for the owner's words and for the words said back to him: a round frame, the
// brand and a voiceprint set into its top edge, one line set into its bottom edge. Pure: a tree of plain nodes leaves,
// a Button naming nothing but its key; the hooks module gives it its press.

import type { Tell, TellState } from '../contract';
import type { VoiceMessage } from './message';

export type CardNode = { type: 'Box' | 'Text' | 'Button'; props: Record<string, string | number | boolean>; children?: (CardNode | string)[] };

/** The page's teal, which carries dark ink on any theme, and its deeper cut, which a bare line needs to be seen on a light one. */
const TEAL = '#2ef2d6', TEAL_LINE = '#12a896', INK = '#04110f';
const BRAND = ' C I T A D E L ';
/** The widest a card is drawn: past it a line is long to read. */
const CARD_MAX = 100;
/** The voiceprint's cells: the most, and the fewest that still read as one. */
const PRINT_MAX = 24, PRINT_MIN = 4;
const LEVELS = '▁▂▃▄▅▆▇█';
/** The longest reason the bottom edge holds; a longer one is a line of the card. */
const WHY_MAX = 40;

const text = (value: string, props: CardNode['props'] = {}): CardNode => ({ type: 'Text', props, children: [value] });
const box = (props: CardNode['props'], children: CardNode[]): CardNode => ({ type: 'Box', props, children });
export const HIDDEN: CardNode = box({ display: 'none' }, []);

/** The direction a text reads in, by its first letter that has one. */
function directionOf(value: string): 'rtl' | 'ltr' {
  const first = /\p{L}/u.exec(value)?.[0] ?? '';
  return /[\p{Script=Arabic}\p{Script=Hebrew}\p{Script=Syriac}\p{Script=Thaana}]/u.test(first) ? 'rtl' : 'ltr';
}

/** The words as a voice would draw them, a rise and fall a word: longer words rise higher, a longer text prints wider. Flat while nobody has heard them. */
export function voiceprint(words: string, room: number, isHeard: boolean): string {
  const samples = words.split(/\s+/).filter((w) => w !== '').flatMap((word) => {
    const letters = Array.from(word), size = Math.min(letters.length, 10), bars = 2 + Math.ceil(size / 2);
    const rise = (i: number): number => Math.sin((Math.PI * (i + 1)) / (bars + 1)) * size * 0.85 + (letters[i % letters.length]!.codePointAt(0)! % 3);
    return [0, ...Array.from({ length: bars }, (_, i) => Math.min(LEVELS.length - 1, Math.round(rise(i))))];
  }).slice(1);
  const wide = Math.min(PRINT_MAX, room, Math.max(PRINT_MIN, samples.length));
  if (wide < PRINT_MIN) return '';
  return Array.from({ length: wide }, (_, i) => LEVELS[isHeard ? samples[Math.floor((i * samples.length) / wide)] ?? 0 : 0]).join('');
}

type Edge = { words: string; props: CardNode['props']; key?: string };

/** The frame: `line` is its colour, `side` who speaks, `foot` the line in its bottom edge. It is as wide as what it holds, up to the row. */
function frame(columns: number, line: string, print: { words: string; isHeard: boolean }, side: string, foot: Edge, body: CardNode[]): CardNode {
  const width = Math.min(columns, CARD_MAX);
  const drawn = voiceprint(print.words, width - BRAND.length - side.length - 9, print.isHeard);
  const headCells = BRAND.length + (drawn === '' ? 0 : drawn.length + 1) + side.length + 2;
  const footText = text(` ${foot.words} `, foot.props);
  return box({ marginTop: 1, width, flexDirection: 'row' }, [
    box({ flexShrink: 1, flexDirection: 'column', minWidth: Math.min(width, Math.max(headCells, foot.words.length + 2) + 4) }, [
      box({ borderStyle: 'round', borderColor: line, flexDirection: 'column', paddingX: 2, paddingY: 1 }, body),
      box({ position: 'absolute', top: 0, left: 2, flexDirection: 'row' }, [
        text(BRAND, { backgroundColor: TEAL, color: INK, bold: true }),
        ...(drawn === '' ? [] : [text(` ${drawn}`, { color: print.isHeard ? TEAL_LINE : line })]),
        text(` ${side} `, { bold: true }),
      ]),
      box({ position: 'absolute', bottom: 0, left: 2 }, [foot.key === undefined ? footText : { type: 'Button', props: { key: foot.key, plain: true }, children: [footText] }]),
    ]),
  ]);
}

/** The owner's message: his words as the card, the note the model got with them behind a press. */
export function messageCard(message: VoiceMessage, columns: number, isOpen: boolean): CardNode {
  const foot = { key: 'note', words: isOpen ? '▾ the note the chat got with it' : '▸ the note the chat got with it', props: { dimColor: true } };
  return frame(columns, TEAL_LINE, { words: message.words, isHeard: true }, 'your voice', foot, [
    text(message.words, { bold: true, wrap: 'wrap', dir: directionOf(message.words) }),
    ...(isOpen ? [box({ marginTop: 1 }, [text(message.note, { dimColor: true, wrap: 'wrap' })])] : []),
  ]);
}

const FATE: Record<TellState | 'sending', { words: string; line: string; tone: CardNode['props'] }> = {
  sending: { words: '○ on its way to you', line: TEAL_LINE, tone: { dimColor: true } },
  unanswered: { words: '✕ no answer, you may not hear this', line: 'warning', tone: { color: 'warning', bold: true } },
  spoken: { words: '● said aloud', line: TEAL_LINE, tone: { color: TEAL_LINE, bold: true } },
  next: { words: '◐ at your next pause', line: 'warning', tone: { color: 'warning', bold: true } },
  waiting: { words: '○ waiting', line: 'warning', tone: { color: 'warning', bold: true } },
  refused: { words: '✕ not kept, you did not hear this', line: 'error', tone: { color: 'error', bold: true } },
};

/** What a chat says to him: the words as speech and their true state: the engine's word for it, or that the call still runs. */
export function tellCard(said: string, tell: Tell | 'sending', columns: number): CardNode {
  const { state, why } = typeof tell === 'string' ? { state: tell, why: '' } : { state: tell.state, why: tell.state === 'spoken' ? '' : tell.why }, fate = FATE[state];
  const isShort = why.length <= WHY_MAX && fate.words.length + why.length + 8 <= columns && (state === 'waiting' || state === 'next');
  return frame(columns, fate.line, { words: said, isHeard: state === 'spoken' }, 'to you', { words: why !== '' && isShort ? `${fate.words}: ${why}` : fate.words, props: fate.tone }, [
    text(`“${said}”`, { wrap: 'wrap', dir: directionOf(said) }),
    ...(why === '' || isShort ? [] : [box({ marginTop: 1 }, [text(why, { ...fate.tone, bold: false, wrap: 'wrap' })])]),
  ]);
}
