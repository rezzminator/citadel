// flat.js: the same rectangles as light.js, painted plainly on a 2D canvas, for a browser that cannot work out
// the light. Everything stands where it stood and says the same: earth, halls, lamps, strips and names.

import { EARTH, AIR, LAMP, SKY, STONE, SPARK, STRIDE } from './light.js';

const film = (c) => Math.round(255 * Math.min(1, Math.max(0, c)) ** (1 / 2.2));
const rgb = (r, g, b) => `rgb(${film(r)} ${film(g)} ${film(b)})`;
const GROUND = { [EARTH]: '#14110f', [AIR]: '#262019', [STONE]: '#3a332b' };

export class Flat {
  constructor(canvas) {
    this.canvas = canvas;
    this.g = canvas.getContext('2d');
    if (!this.g) throw new Error('This browser can draw nothing.');
  }

  resize(width, height, dpr) {
    Object.assign(this, { width, height, dpr, ink: null });
    this.canvas.width = Math.round(width * dpr);
    this.canvas.height = Math.round(height * dpr);
  }

  frame(list, count, sky, sparks, ink) {
    const { g, dpr } = this;
    this.ink = ink ?? this.ink;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    for (let i = 0; i < count; i += 1) {
      const [x, y, w, h, r, gr, b, round, kind, level] = list.subarray(i * STRIDE, (i + 1) * STRIDE);
      if (kind === SKY) {
        const fall = g.createLinearGradient(0, 0, 0, sky.ground);
        fall.addColorStop(0, rgb(...sky.high));
        fall.addColorStop(1, rgb(...sky.low));
        g.fillStyle = fall;
      } else if (kind === LAMP || kind === SPARK) {
        const k = Math.min(level, 1 / Math.max(r, gr, b)); // as bright as its colour goes, never past it
        g.fillStyle = rgb(r * k, gr * k, b * k);
      } else g.fillStyle = GROUND[kind];
      if (round > 0) {
        g.beginPath();
        g.roundRect(x, y, w, h, Math.min(round, w / 2, h / 2));
        g.fill();
      } else g.fillRect(x, y, w, h);
    }
    if (this.ink) {
      g.setTransform(1, 0, 0, 1, 0, 0);
      g.drawImage(this.ink, 0, 0);
    }
  }
}
