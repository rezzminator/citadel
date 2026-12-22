import { expect, test } from 'bun:test';
import { quoted } from './faces.js';

test.each([
  ['src:url(a)format(woff2-variations);unicode-range:U+460-52f', 'src:url(a)format("woff2-variations");unicode-range:U+460-52f'],
  ['src:url(a)format(woff2),url(b)format(woff)', 'src:url(a)format(woff2),url(b)format(woff)'],
  ['src:url(a)format("woff2-variations")', 'src:url(a)format("woff2-variations")'],
])('a face the minifier left unreadable is quoted again: %s', (built, read) => {
  expect(quoted(built)).toBe(read);
});
