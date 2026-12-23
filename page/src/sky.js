// sky.js: the sky over the land by his own clock: night, a red dawn, a dim day, a red dusk. Pure.
// skyAt(hour) gives light.js its colours: what the sky is painted in (high, low), the light it sends into the ground,
// and its haze: how much of the light that crosses it can be seen. By day that is little, so the words over it stay readable.

const NIGHT = { zenith: [0.010, 0.014, 0.028], horizon: [0.022, 0.026, 0.042], sun: [0, 0, 0], aim: [0, -1, 0.1], high: [0.0035, 0.0045, 0.009], low: [0.012, 0.014, 0.024], haze: [1] };
const DUSK = { zenith: [0.03, 0.035, 0.07], horizon: [0.22, 0.10, 0.07], sun: [3.4, 1.35, 0.5], aim: [-0.94, -0.34, 0.10], high: [0.008, 0.011, 0.030], low: [0.07, 0.032, 0.028], haze: [0.6] };
const DAY = { zenith: [0.16, 0.20, 0.27], horizon: [0.26, 0.26, 0.26], sun: [2.2, 2.0, 1.7], aim: [0.3, -0.95, 0.12], high: [0.013, 0.020, 0.034], low: [0.030, 0.036, 0.046], haze: [0.22] };
const DAWN = { ...DUSK, sun: [2.8, 1.3, 0.62], aim: [0.94, -0.34, 0.10], low: [0.062, 0.033, 0.032] };
const HOURS = [[0, NIGHT], [5.2, NIGHT], [7, DAWN], [9.5, DAY], [16, DAY], [18.7, DUSK], [20.6, NIGHT], [24, NIGHT]];
const EARTH = { soil: [0.0065, 0.0054, 0.0050], bounce: 0.55, gain: 1 };

export function skyAt(hour) {
  const i = HOURS.findIndex(([h]) => h > hour), [a, from] = HOURS[i - 1], [b, to] = HOURS[i];
  const k = (hour - a) / (b - a), s = k * k * (3 - 2 * k), out = { ...EARTH };
  for (const key of Object.keys(from)) out[key] = from[key].map((v, c) => v + (to[key][c] - v) * s);
  const [x, y] = out.aim, far = Math.hypot(x, y);
  out.aim = [x / far, y / far, out.aim[2]];
  out.haze = out.haze[0];
  return out;
}

/** The hour of a moment (seconds) on his own clock, 0 to 24. */
export function hourOf(t) {
  const d = new Date(t * 1000);
  return d.getHours() + d.getMinutes() / 60 + d.getSeconds() / 3600;
}
