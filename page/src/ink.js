// ink.js: the words that stand in the halls, written on one canvas the light then falls on.
// Red holds a name at its own strength, green a project's name, which is carved and lit by its edges.
// Ink.write(...) draws them all again; Ink.plain writes the same words in colour, for a browser without the light.

const FACE = '"Ysabeau Office", system-ui, sans-serif';
const TONES = { awake: 1, held: 1, idle: 0.8, ended: 0.7 };
const PLAIN = { awake: '#f3ede2', held: '#ffffff', idle: '#b9b1a5', ended: '#8d857b', title: '#a89c8c' };

const LAMP_ROOM = 14; // what a standing lamp takes from the front of a name

export class Ink {
  constructor(plain = false) {
    this.canvas = document.createElement('canvas');
    this.g = this.canvas.getContext('2d');
    this.plain = plain;
    this.fitted = new Map(); // name + width -> the name as it fits
  }

  resize(width, height, dpr) {
    this.canvas.width = Math.round(width * dpr);
    this.canvas.height = Math.round(height * dpr);
    this.width = width;
    this.dpr = dpr;
  }

  paint(tone, strength) {
    this.g.fillStyle = this.plain ? PLAIN[tone] ?? PLAIN.idle : tone === 'title' ? '#0f0' : `rgb(${Math.round(255 * strength)} 0 0)`;
  }

  /** `text` cut to `width` with an ellipsis, by the font in force. */
  fit(text, width) {
    const key = `${this.g.font} ${Math.round(width)} ${text}`;
    if (!this.fitted.has(key)) {
      if (this.fitted.size > 2000) this.fitted.clear();
      let cut = text;
      if (this.g.measureText(text).width > width) {
        let lo = 0, hi = text.length;
        while (lo < hi) {
          const mid = (lo + hi + 1) >> 1;
          if (this.g.measureText(`${text.slice(0, mid).trimEnd()}…`).width <= width) lo = mid;
          else hi = mid - 1;
        }
        cut = lo ? `${text.slice(0, lo).trimEnd()}…` : '';
      }
      this.fitted.set(key, cut);
    }
    return this.fitted.get(key);
  }

  /** The halls' names and each seat's: `halls` and `seats` stand where they are drawn, between `top` and `foot`, none of them under the open `sheet`. */
  write(halls, seats, { top, foot, held, sheet }) {
    const { g, dpr } = this;
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, this.width, this.canvas.height / dpr);
    g.save();
    g.beginPath();
    g.rect(0, top, this.width, foot - top);
    g.clip();
    g.textBaseline = 'alphabetic';
    g.globalCompositeOperation = this.plain ? 'source-over' : 'lighter';
    g.letterSpacing = '3px';
    g.font = `640 20px ${FACE}`;
    this.paint('title');
    for (const { project, x, y, w } of halls) if (y < foot && y + 60 > top) g.fillText(this.fit(project.toUpperCase(), w - 32), x + 16, y + 27);
    g.letterSpacing = '0px';
    for (const { chat, x, y, w, h } of seats) {
      if (y > foot || y + h < top) continue;
      const tone = chat.id === held ? 'held' : chat.look === 'ended' || chat.look === 'lost' ? 'ended' : chat.look === 'idle' ? 'idle' : 'awake';
      const line = y + h - 15, lamp = ['waiting', 'failed', 'stalled', 'done'].includes(chat.look) ? LAMP_ROOM : 0;
      g.font = `500 12.5px ${FACE}`;
      const meta = g.measureText(chat.says).width;
      this.paint(tone, TONES[tone] * 0.95);
      g.fillText(chat.says, x + w - meta, line);
      g.font = `${tone === 'idle' || tone === 'ended' ? 460 : 580} 16px ${FACE}`;
      this.paint(tone, TONES[tone]);
      g.fillText(this.fit(chat.name, w - meta - lamp - 12), x + lamp, line);
    }
    g.restore();
    if (sheet) g.clearRect(sheet.x, sheet.y, sheet.w, sheet.h);
    return this.canvas;
  }
}
