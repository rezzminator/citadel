// The app's icon: Citadel speaking at dusk over three halls: one works, one finished, one waits. See icon.html.
import { Light, EARTH, AIR, LAMP, SKY, STONE, SPARK, STRIDE } from '../src/light.js';
import { skyAt } from '../src/sky.js';

const W = 206, GROUND = 104, AXIS = W / 2, black = [0, 0, 0], open = [1, 0.97, 0.92];
const list = [], put = (x, y, w, h, c, round, kind, level = 1) => list.push(x, y, w, h, ...c, round, kind, level);

put(-50, -50, W + 100, W + 100, black, 0, SKY);
put(-300, GROUND, W + 600, 400, black, 0, EARTH);
for (const [i, half] of [82, 56, 34].entries()) put(AXIS - half, GROUND - 6 * (i + 1), half * 2, 10, black, 0, EARTH);
const crown = GROUND - 18, top = 22, stones = 4, gap = 3.4, tall = (crown - top - gap * (stones - 1)) / stones;
for (let i = 0; i < stones; i += 1) for (const x of [AXIS - 23, AXIS + 8]) put(x, top + i * (tall + gap), 15, tall, [0.012, 0.011, 0.011], 1, STONE);
put(AXIS - 9, crown - 1, 18, W, open, 0, AIR, 0.26);
const halls = [[AXIS - 9 - 74, 118, 68, [1, 0.557, 0.227], 2.6], [AXIS + 15, 118, 68, [0.159, 0.871, 0.481], 1.6], [AXIS - 9 - 74, 156, 68, [1, 0.069, 0.012], 4], [AXIS + 15, 156, 68, [1, 0.557, 0.227], 1.6]];
for (const [x, y, w, c, level] of halls) {
  put(x, y, w, 30, open, 2, AIR, 0.22);
  put(x < AXIS ? x + w - 1 : x - 7, y + 5, 8, 14, open, 0, AIR, 0.26);
  put(x + 8, y + 21, w - 24, 3.4, c, 1, LAMP, level);
}
put(AXIS - 2, top + 3, 4, crown - top - 5, [1, 0.86, 0.66], 2, SPARK, 5);
const sparks = [0.15, 0.4, 0.65, 0.9].map((k) => ({ x: AXIS, y: top + (crown - top) * k, r: 5, color: [6, 4.6, 3] }));

const light = new Light(document.querySelector('canvas'));
light.resize(W, W, 4);
const draw = (left) => {
  light.frame(new Float32Array(list), list.length / STRIDE, { ...skyAt(18.7), ground: GROUND }, sparks, null);
  if (left) requestAnimationFrame(() => draw(left - 1));
};
draw(8);
