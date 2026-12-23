// The days at the foot of the page, and the sky each moment stands under.
import { expect, test } from 'bun:test';
import { marks } from './record.js';
import { skyAt } from './sky.js';

const at = (day, hour, minute = 0) => new Date(2026, 11, day, hour, minute).getTime() / 1000;

test('a day is named at its midnight, an hour by its clock, and none stands at the edge', () => {
  const got = marks(at(21, 18), at(22, 18), 600);
  expect(got.map((m) => [m.says, m.day, Math.round(m.x * 24)])).toEqual([['20:00', false, 2], ['Tue 22', true, 6], ['04:00', false, 10], ['08:00', false, 14], ['12:00', false, 18], ['16:00', false, 22]]);
  expect(marks(at(21, 18), at(22, 18), 260).map((m) => m.says)).toEqual(['Tue 22', '12:00']);
  expect(marks(at(21, 18), at(22, 0, 5), 600).map((m) => m.says)).toEqual(['19:00', '20:00', '21:00', '22:00', '23:00']); // midnight is too near the end
  expect(marks(at(21, 18), at(21, 18, 1), 600).map((m) => m.says)).toEqual(['18:00:10', '18:00:20', '18:00:30', '18:00:40', '18:00:50']);
});

test('a clock change moves no mark off its hour', () => {
  const zone = process.env.TZ;
  process.env.TZ = 'America/New_York';
  try {
    const on = (day, hour) => new Date(2026, 9, day, hour).getTime() / 1000; // the clock went back on 1 November
    expect(marks(on(31, 12), on(34, 12), 700).map((m) => m.says)).toEqual(['Sun 1', '12:00', 'Mon 2', '12:00', 'Tue 3']);
  } finally {
    if (zone === undefined) delete process.env.TZ;
    else process.env.TZ = zone;
  }
});

test('the sun comes from the right in the morning and from the left in the evening, and by night there is none', () => {
  const sun = (hour) => { const { sun: [red], aim: [x] } = skyAt(hour); return [red > 1, Math.sign(Math.round(x * 10))]; };
  expect([sun(7), sun(18.7)]).toEqual([[true, 1], [true, -1]]);
  expect([skyAt(0).sun, skyAt(3).sun, skyAt(23.99).sun]).toEqual([[0, 0, 0], [0, 0, 0], [0, 0, 0]]);
  expect([skyAt(12).haze, skyAt(1).haze]).toEqual([0.22, 1]);
});
