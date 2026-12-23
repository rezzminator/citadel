// A length of time reads as the owner would say it, rounding carried into the next unit.
import { expect, test } from 'bun:test';
import { span, tickEvery } from './dom.js';

test('a span rounds before it splits into units', () => {
  const cases = [[9.94, '9.9 s'], [59.4, '59 s'], [59.6, '1 m 00 s'], [119.4, '1 m 59 s'], [119.7, '2 m 00 s'], [3599.6, '1 h 0 m'], [7169, '1 h 59 m'], [7199, '2 h 0 m']];
  for (const [seconds, said] of cases) expect([seconds, span(seconds)]).toEqual([seconds, said]);
});

test('a clock axis keeps its marks far enough apart, whatever the record spans', () => {
  for (const seconds of [20, 120, 3600, 86400, 7 * 86400, 366 * 86400]) {
    const every = tickEvery(seconds, 1300);
    expect([seconds, (every / seconds) * 1300 >= 96 || every === 10]).toEqual([seconds, true]);
    expect([seconds, seconds / every <= 1300 / 96]).toEqual([seconds, true]);
  }
  expect(tickEvery(120, 1300)).toBe(10);
});
