import { expect, test } from 'bun:test';
import { lineHeard, Outage } from './feed.js';

test('an engine that comes back alone is a calm banner, one that needs him is red with the reason', () => {
  const calm = ['Citadel is coming back… the call carries on by itself.', false];
  const gone = ['Citadel has not come back for a minute. Open Citadel from Spotlight; `uv run citadel status` says why.', true];
  const outage = new Outage();
  expect([0, 20000, 59999, 60000].map((at) => outage.down(1000 + at))).toEqual([calm, calm, calm, gone]);
  outage.back();
  expect(outage.down(90000)).toEqual(calm);
  expect(outage.down(91000, 'no API key')).toEqual(['no API key', true]);
  expect(outage.down(92000)).toEqual(['no API key', true]); // the keeper steps aside while it tries again
  outage.back();
  expect(outage.down(93000)).toEqual(calm);
});

test('a line that fails or closes: the banner and the one reopening', () => {
  const page = { asleep: true, muted: true, down: false, live: true };
  const heard = (word, more) => lineHeard(word, { ...page, ...more });
  expect(heard('failed')).toEqual({ asleep: false, banner: 'detail', again: false });
  expect(heard('failed', { down: true })).toEqual({ asleep: false, banner: undefined, again: false });
  expect(heard('open', { asleep: false })).toEqual({ asleep: true, banner: null, again: false });
  expect(heard('open', { muted: false })).toEqual({ asleep: false, banner: null, again: false });
  expect(heard('closed')).toEqual({ asleep: false, banner: undefined, again: true });
  expect(heard('closed', { asleep: false })).toEqual({ asleep: false, banner: undefined, again: false });
  expect(heard('closed', { live: false })).toEqual({ asleep: false, banner: undefined, again: false });
  expect(heard('opening')).toEqual({ asleep: true, banner: undefined, again: false });
});
