// A step of the build, over the built styles: `bun src/faces.js dist`.
//
// - quoted(css): bun's minifier takes the quotes off format('woff2-variations'), which is no CSS keyword, so the
//   browser drops the whole source and the page falls back to the system font; this puts them back.

import { readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

export const quoted = (css) => css.replace(/format\((woff2?-variations|truetype-variations|opentype-variations)\)/g, 'format("$1")');

if (import.meta.main) {
  const dist = process.argv[2];
  const sheets = readdirSync(dist).filter((name) => name.endsWith('.css'));
  if (!sheets.length) throw new Error(`no built styles in ${dist}`);
  for (const name of sheets) writeFileSync(join(dist, name), quoted(readFileSync(join(dist, name), 'utf8')));
}
