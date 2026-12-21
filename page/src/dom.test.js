// A length of time reads as the owner would say it, rounding carried into the next unit.
import { expect, test } from 'bun:test';
import { span } from './dom.js';

test('a span rounds before it splits into units', () => {
  const cases = [[9.94, '9.9 s'], [59.4, '59 s'], [59.6, '1 m 00 s'], [119.4, '1 m 59 s'], [119.7, '2 m 00 s'], [3599.6, '1 h 0 m'], [7169, '1 h 59 m'], [7199, '2 h 0 m']];
  for (const [seconds, said] of cases) expect([seconds, span(seconds)]).toEqual([seconds, said]);
});
