// The meter on the open conversation: the microphone's name and what the ENGINE receives from it, never the page's own
// copy of the sound, so a bar that moves with his voice proves the whole way. What is wrong is said beneath it.
//
// - reading(view, line): what the meter shows for the engine's view and the page's own line.
// - Meter: draws it into #hearing.

const [LOW, HIGH] = [-75, -10]; // dB at the bar's two ends

// `line`: {gone: seconds since the engine last heard any page, muted, live, denied: the browser refused this page the microphone}
export function reading(view, { gone, muted, live, denied }) {
  if (!live || !view) return null;
  if (view.level === null) {
    if (muted || gone < 4) return null;
    const why = denied ? 'the browser refused the microphone to this page.' : 'no microphone is connected to it. The page is connecting one.';
    return { name: 'No microphone', share: 0, level: '', warning: `Citadel does not hear you: ${why}` };
  }
  const share = Math.min(1, Math.max(0, (view.level - LOW) / (HIGH - LOW)));
  return { name: view.microphone ?? 'Microphone', share, level: view.level <= -90 ? 'silence' : `${Math.round(view.level)} dB`, warning: view.text };
}

export class Meter {
  constructor(root) {
    this.root = root;
    [this.name, this.bar, this.level, this.warning] = ['.name', '.bar i', '.level', '.warning'].map((at) => root.querySelector(at));
  }

  show(read) {
    this.root.hidden = !read;
    if (!read) return;
    this.name.textContent = read.name;
    this.bar.style.transform = `scaleX(${read.share.toFixed(3)})`;
    this.level.textContent = read.level;
    this.root.classList.toggle('bad', Boolean(read.warning));
    if (this.warning.textContent !== read.warning) this.warning.textContent = read.warning; // a screen reader speaks each change once
  }
}
