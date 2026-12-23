import { expect, test } from 'bun:test';
import { reading } from './hearing.js';

const view = (over) => ({ microphone: 'Desk Microphone', level: -42.5, state: 'well', text: '', ...over });
const line = (over) => ({ gone: 0, muted: false, live: true, ...over });
const nobody = { name: 'No microphone', share: 0, level: '', warning: 'Citadel does not hear you: no microphone is connected to it. The page is connecting one.' };

test('the meter shows what the engine receives, and says what is wrong with it', () => {
  const cases = [
    [view(), line(), { name: 'Desk Microphone', share: 0.5, level: '-42 dB', warning: '' }],
    [view({ level: -5 }), line(), { name: 'Desk Microphone', share: 1, level: '-5 dB', warning: '' }],
    [view({ level: -120, text: 'No sound.' }), line(), { name: 'Desk Microphone', share: 0, level: 'silence', warning: 'No sound.' }],
    [view({ microphone: null, level: -75 }), line(), { name: 'Microphone', share: 0, level: '-75 dB', warning: '' }],
    [view({ level: null }), line({ gone: 3.9 }), null],
    [view({ level: null }), line({ gone: 4 }), nobody],
    [view({ level: null }), line({ gone: 60, muted: true }), null],
    [view({ level: null }), line({ gone: 4, denied: true }), { ...nobody, warning: 'Citadel does not hear you: the browser refused the microphone to this page.' }],
    [view(), line({ live: false }), null], // a recording
    [null, line(), null], // the engine has said nothing yet
  ];
  for (const [seen, how, shown] of cases) expect(reading(seen, how)).toEqual(shown);
});
