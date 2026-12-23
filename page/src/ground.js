// The flat half of the picture: the ground, the ramparts that mark time, and the lines a message runs along.
// Thin, exact strokes; nothing moves here except a message on its way.

import { ringOf } from './layout.js';

const TAU = Math.PI * 2;

function fit(canvas, w, h) {
  const ratio = Math.min(2, devicePixelRatio || 1);
  const pw = Math.round(w * ratio);
  const ph = Math.round(h * ratio);
  if (canvas.width !== pw || canvas.height !== ph) {
    canvas.width = pw;
    canvas.height = ph;
    canvas.style.width = `${w}px`;
    canvas.style.height = `${h}px`;
  }
  const g = canvas.getContext('2d');
  g.setTransform(ratio, 0, 0, ratio, 0, 0);
  g.clearRect(0, 0, w, h);
  return g;
}

const DEPTH = 0.72; // the floor's foreshortening, as the keep's camera sees it

function floor(g, c, r, frame, k, free) {
  const step = Math.max(34, Math.min(84, r * 0.2));
  const line = (x0, y0, x1, y1) => {
    g.beginPath();
    g.moveTo(x0, y0);
    g.lineTo(x1, y1);
    g.stroke();
  };
  g.lineWidth = 1;
  const grid = (size, major, origin, low, high, draw) => {
    for (let i = Math.ceil((low - origin) / size); origin + i * size <= high; i += 1) {
      g.strokeStyle = i % major ? 'rgba(132, 214, 236, 0.085)' : 'rgba(150, 228, 248, 0.2)';
      draw(Math.round(origin + i * size) + 0.5);
    }
  };
  grid(step, 4, c.x, free.x, free.x + free.w, (x) => line(x, free.y, x, free.y + free.h));
  grid(step * DEPTH, 4, c.y, free.y, free.y + free.h, (y) => line(free.x, y, free.x + free.w, y));
  // the eight ways out, from the keep's foot to the outer rampart's corners
  g.strokeStyle = 'rgba(150, 228, 248, 0.2)';
  for (const p of ringOf(frame, 1.04)) {
    const x = c.x + (p.x - frame.heart.x) * k;
    const y = c.y + (p.y - frame.heart.y) * k;
    const d = Math.hypot(x - c.x, y - c.y) || 1;
    const from = Math.min(0.9, (r * 1.45) / d);
    line(c.x + (x - c.x) * from, c.y + (y - c.y) * from, x, y);
  }
  // only near the keep is the floor seen
  g.save();
  g.globalCompositeOperation = 'destination-in';
  g.translate(c.x, c.y);
  const wide = Math.min(2.6, frame.ax / frame.ay);
  g.scale(wide, 1);
  const far = frame.ay * k * 1.25;
  const fade = g.createRadialGradient(0, 0, 0, 0, 0, far);
  fade.addColorStop(0, 'rgba(0,0,0,1)');
  fade.addColorStop(0.45, 'rgba(0,0,0,0.72)');
  fade.addColorStop(1, 'rgba(0,0,0,0.08)');
  g.fillStyle = fade;
  g.fillRect(-c.x / wide - free.w, -c.y - free.h, free.w * 3, free.h * 3);
  g.restore();
}

const path = (g, points) => {
  g.beginPath();
  points.forEach((p, i) => (i ? g.lineTo(p.x, p.y) : g.moveTo(p.x, p.y)));
  g.closePath();
};

export class Ground {
  constructor(canvas) {
    this.canvas = canvas;
  }

  draw({ screen, free, view, frame, walls }) {
    const g = fit(this.canvas, screen.w, screen.h);
    if (!frame) return;
    const { k } = view;
    const at = (p) => ({ x: p.x * k + view.x, y: p.y * k + view.y });
    const c = at(frame.heart);
    const r = frame.heart.r * k;
    g.save();
    g.beginPath();
    g.rect(free.x, free.y, free.w, free.h);
    g.clip();

    // the floor it stands on: a fine grid, foreshortened as the keep is, and the eight ways out, both fading
    // away from the middle. Drawn first, masked, and the keep's light then laid under them.
    floor(g, c, r, frame, k, free);
    g.globalCompositeOperation = 'destination-over';

    // the light the keep throws on the ground
    const reach = Math.max(frame.ax, frame.ay) * 1.2 * k;
    const lamp = g.createRadialGradient(c.x, c.y, 0, c.x, c.y, reach);
    lamp.addColorStop(0, 'rgba(24, 92, 112, 0.42)');
    lamp.addColorStop(0.3, 'rgba(12, 56, 72, 0.3)');
    lamp.addColorStop(0.7, 'rgba(6, 30, 42, 0.14)');
    lamp.addColorStop(1, 'rgba(4, 16, 24, 0)');
    g.save();
    g.translate(c.x, c.y);
    g.scale(Math.min(1.9, frame.ax / frame.ay), 1);
    g.translate(-c.x, -c.y);
    g.fillStyle = lamp;
    g.fillRect(c.x - reach, c.y - reach, reach * 2, reach * 2);
    g.restore();
    g.globalCompositeOperation = 'source-over';

    // the ramparts, each a time: terraces a shade darker outward, a line, a stud at each corner
    const rings = walls.map((w) => ({ ...w, pts: ringOf(frame, w.rho).map(at) }));
    for (const ring of [...rings].reverse()) {
      path(g, ring.pts);
      g.fillStyle = 'rgba(70, 170, 200, 0.018)';
      g.fill();
    }
    for (const ring of rings) {
      path(g, ring.pts);
      g.lineWidth = ring.outer ? 1.6 : 1;
      g.strokeStyle = ring.outer ? 'rgba(126, 226, 244, 0.6)' : 'rgba(120, 218, 242, 0.36)';
      g.stroke();
      g.fillStyle = ring.outer ? '#9cf0fb' : 'rgba(140, 222, 240, 0.65)';
      for (const p of ring.pts) g.fillRect(p.x - 2, p.y - 2, 4, 4);
    }
    g.restore();
  }
}

const COLORS = { out: [96, 246, 214], in: [255, 204, 112] };
const RUN = 1.1; // s for the head to cross
const STAY = 7; // s the faint line stays

export class Links {
  constructor(canvas, { calm = false } = {}) {
    Object.assign(this, { canvas, calm, links: [] });
  }

  add(link) {
    this.links = this.links.filter((l) => !(l.chat === link.chat && l.out === link.out));
    this.links.push({ ...link, age: 0 });
  }

  get busy() {
    return this.links.length > 0;
  }

  /** `ends(chat)` gives the screen ends of a chat's line, or null when it stands nowhere. */
  draw(dt, screen, ends) {
    if (!this.links.length && !this.dirty) return;
    const g = fit(this.canvas, screen.w, screen.h);
    for (const l of this.links) l.age += dt;
    this.links = this.links.filter((l) => l.age < STAY);
    this.dirty = this.links.length > 0;
    g.globalCompositeOperation = 'lighter';
    for (const l of this.links) {
      const e = ends(l.chat);
      if (!e) continue;
      const [a, b] = l.out ? [e.keep, e.chat] : [e.chat, e.keep];
      const lift = Math.min(90, Math.hypot(b.x - a.x, b.y - a.y) * 0.18);
      const m = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 - lift };
      const point = (t) => ({ x: (1 - t) * (1 - t) * a.x + 2 * (1 - t) * t * m.x + t * t * b.x, y: (1 - t) * (1 - t) * a.y + 2 * (1 - t) * t * m.y + t * t * b.y });
      const [r, gr, bl] = COLORS[l.out ? 'out' : 'in'];
      const head = this.calm ? 1 : Math.min(1, l.age / RUN);
      const fade = Math.max(0, 1 - Math.max(0, l.age - RUN) / (STAY - RUN));
      g.lineCap = 'round';
      const trace = (from, to, width, alpha) => {
        g.beginPath();
        for (let i = 0; i <= 28; i += 1) {
          const p = point(from + ((to - from) * i) / 28);
          if (i) g.lineTo(p.x, p.y);
          else g.moveTo(p.x, p.y);
        }
        g.lineWidth = width;
        g.strokeStyle = `rgba(${r}, ${gr}, ${bl}, ${alpha})`;
        g.stroke();
      };
      // the beam: a soft sheath, a body and a white-hot core, so it reads across the room
      trace(0, head, 11, 0.09 * fade);
      trace(0, head, 4.5, 0.3 * fade);
      trace(0, head, 1.8, 0.95 * fade);
      const bead = (t, radius, alpha) => {
        const p = point(t);
        const spot = g.createRadialGradient(p.x, p.y, 0, p.x, p.y, radius);
        spot.addColorStop(0, `rgba(255,255,255,${alpha})`);
        spot.addColorStop(0.22, `rgba(${r}, ${gr}, ${bl}, ${0.75 * alpha})`);
        spot.addColorStop(1, `rgba(${r}, ${gr}, ${bl}, 0)`);
        g.fillStyle = spot;
        g.fillRect(p.x - radius, p.y - radius, radius * 2, radius * 2);
      };
      if (!this.calm) {
        if (l.age < RUN + 0.35) {
          trace(Math.max(0, head - 0.22), head, 6, 0.5);
          bead(head, 24, 1);
        } else if (l.age < 4.2) {
          // two packets keep running the way the words went
          for (const lag of [0, 0.5]) bead(((l.age - RUN) / 1.2 + lag) % 1, 11, 0.9 * fade);
        }
      }
      bead(1 * head, 10, 0.8 * fade); // where it stands
      // where it lands, a ring opens
      if (l.age > RUN && l.age < RUN + 0.9 && !this.calm) {
        const t = (l.age - RUN) / 0.9;
        g.beginPath();
        g.arc(b.x, b.y, 4 + t * 30, 0, TAU);
        g.lineWidth = 2;
        g.strokeStyle = `rgba(${r}, ${gr}, ${bl}, ${0.8 * (1 - t)})`;
        g.stroke();
      }
    }
    g.globalCompositeOperation = 'source-over';
  }
}
