import { expect, test } from 'bun:test';
import { bounds } from './window.js';

const win = (over) => ({ screenX: 1512, screenY: -40, outerWidth: 1200, outerHeight: 800, screen: { width: 2560, height: 1440 }, matchMedia: () => ({ matches: false }), ...over });

test('a window reports its position, its size and whether it fills its screen', () => {
  const cases = [
    [win({}), { x: 1512, y: -40, w: 1200, h: 800, fullscreen: false }],
    [win({ outerWidth: 2560, outerHeight: 1440 }), { x: 1512, y: -40, w: 2560, h: 1440, fullscreen: true }],
    [win({ matchMedia: () => ({ matches: true }) }), { x: 1512, y: -40, w: 1200, h: 800, fullscreen: true }],
    [win({ outerWidth: 2560, outerHeight: 1439 }), { x: 1512, y: -40, w: 2560, h: 1439, fullscreen: false }],
  ];
  for (const [given, said] of cases) expect(bounds(given)).toEqual(said);
});
