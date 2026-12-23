// What Citadel sounds like under the voice: every sound is made here, in Web Audio, from nothing.
//
// reach = a deed starts · land = it ended well · fault = it failed · bell = a chat answered
// (each chat has its own note, rung from where its light stands) · fold = the voice was given its
// wake again · open / close = a call. A low hum holds for as long as a deed runs, so silence means
// nothing is happening. Everything drops to a third while either voice speaks.

import { heeded } from './store.js';

const SCALE = [0, 2, 4, 7, 9, 12, 14, 16, 19, 21]; // two octaves, five notes each
const hash = (text) => [...text].reduce((h, ch) => (h * 31 + ch.charCodeAt(0)) >>> 0, 7);

export class Sound {
  constructor() {
    this.ctx = null;
    this.on = localStorage.getItem('citadel.sound') !== 'off';
    this.duck = 1;
    this.hum = null;
  }

  // The first click or key on the page: browsers keep audio closed until then.
  wake() {
    if (this.ctx) {
      if (this.ctx.state === 'suspended') this.ctx.resume();
      return this.ctx;
    }
    const ctx = new AudioContext();
    this.ctx = ctx;
    this.out = ctx.createGain();
    this.out.gain.value = this.on ? 1 : 0;
    const squash = ctx.createDynamicsCompressor();
    this.out.connect(squash).connect(ctx.destination);
    this.dry = ctx.createGain();
    this.dry.connect(this.out);
    // A hall: noise dying away over two seconds, as the room every sound rings in.
    const len = ctx.sampleRate * 2.4;
    const hall = ctx.createBuffer(2, len, ctx.sampleRate);
    for (let ch = 0; ch < 2; ch += 1) {
      const data = hall.getChannelData(ch);
      for (let i = 0; i < len; i += 1) data[i] = (Math.random() * 2 - 1) * (1 - i / len) ** 3.2;
    }
    const room = ctx.createConvolver();
    room.buffer = hall;
    const wet = ctx.createGain();
    wet.gain.value = 0.32;
    this.dry.connect(room).connect(wet).connect(this.out);
    return ctx;
  }

  toggle() {
    this.on = !this.on;
    localStorage.setItem('citadel.sound', this.on ? 'on' : 'off');
    if (this.ctx) this.out.gain.setTargetAtTime(this.on ? 1 : 0, this.ctx.currentTime, 0.05);
    return this.on;
  }

  // Either voice is speaking: everything else steps back.
  speaking(on) {
    this.duck = on ? 0.3 : 1;
    if (this.ctx) this.dry.gain.setTargetAtTime(this.duck, this.ctx.currentTime, 0.12);
  }

  // One partial: a tone that swells in `attack` seconds and dies over `decay`.
  tone({ freq, to = freq, type = 'sine', gain = 0.1, attack = 0.005, decay = 0.3, at = 0, pan = 0 }) {
    const ctx = this.ctx;
    if (!ctx || !this.on) return;
    const t = ctx.currentTime + at;
    const osc = ctx.createOscillator();
    osc.type = type;
    osc.frequency.setValueAtTime(freq, t);
    if (to !== freq) osc.frequency.exponentialRampToValueAtTime(to, t + decay * 0.6);
    const amp = ctx.createGain();
    amp.gain.setValueAtTime(0.0001, t);
    amp.gain.exponentialRampToValueAtTime(gain, t + attack);
    amp.gain.exponentialRampToValueAtTime(0.0001, t + attack + decay);
    const where = ctx.createStereoPanner();
    where.pan.value = pan;
    osc.connect(amp).connect(where).connect(this.dry);
    osc.start(t);
    osc.stop(t + attack + decay + 0.05);
  }

  reach(inward) {
    const [a, b] = inward ? [880, 660] : [660, 880];
    this.tone({ freq: a, to: b, type: 'triangle', gain: 0.05, decay: 0.16 });
  }

  land(send) {
    this.tone({ freq: send ? 196 : 523, gain: send ? 0.12 : 0.05, decay: send ? 0.5 : 0.22 });
    this.tone({ freq: send ? 784 : 1046, gain: 0.03, decay: 0.5, at: 0.04 });
  }

  fault() {
    this.tone({ freq: 185, type: 'sawtooth', gain: 0.035, decay: 0.4 });
    this.tone({ freq: 196, type: 'sawtooth', gain: 0.035, decay: 0.4 });
  }

  // A chat's own bell: its note from its name, its side from where its light stands.
  bell(chat, pan, watched) {
    const [machine, ...name] = chat.split(':');
    const root = 392 * (hash(machine) % 2 ? 1 : 4 / 3);
    const f = root * 2 ** (SCALE[hash(name.join(':')) % SCALE.length] / 12);
    const loud = watched ? 0.11 : 0.06;
    [[1, 1], [2.76, 0.45], [5.4, 0.22], [8.93, 0.1]].forEach(([mult, share], i) => {
      this.tone({ freq: f * mult, gain: loud * share, attack: 0.002, decay: 2.4 / (1 + i * 0.7), pan });
    });
    if (watched) this.tone({ freq: f * 1.5, gain: 0.04, decay: 1.6, at: 0.18, pan });
  }

  fold() {
    this.tone({ freq: 440, to: 110, gain: 0.06, attack: 0.25, decay: 1.2 });
    this.tone({ freq: 110, to: 330, gain: 0.05, attack: 0.5, decay: 1.4, at: 0.5 });
  }

  // Unmuted: a short soft chime, two notes rising.
  chime() {
    this.tone({ freq: 659, type: 'sine', gain: 0.05, attack: 0.01, decay: 0.6 });
    this.tone({ freq: 988, type: 'sine', gain: 0.04, attack: 0.01, decay: 0.9, at: 0.11 });
  }

  call(opening) {
    const notes = opening ? [392, 523, 659, 784] : [784, 587, 392];
    notes.forEach((freq, i) => this.tone({ freq, type: 'triangle', gain: 0.06, decay: 0.7, at: i * 0.09 }));
  }

  // The hum that holds while a deed runs.
  working(on) {
    const ctx = this.ctx;
    if (!ctx) return;
    if (on && !this.hum) {
      const osc = ctx.createOscillator();
      osc.frequency.value = 98;
      const beat = ctx.createOscillator();
      beat.frequency.value = 3.1;
      const depth = ctx.createGain();
      depth.gain.value = 0.012;
      const amp = ctx.createGain();
      amp.gain.value = 0;
      amp.gain.setTargetAtTime(0.022, ctx.currentTime, 0.3);
      beat.connect(depth).connect(amp.gain);
      osc.connect(amp).connect(this.dry);
      osc.start();
      beat.start();
      this.hum = { osc, beat, amp };
    } else if (!on && this.hum) {
      const { osc, beat, amp } = this.hum;
      this.hum = null;
      amp.gain.setTargetAtTime(0, ctx.currentTime, 0.15);
      osc.stop(ctx.currentTime + 1);
      beat.stop(ctx.currentTime + 1);
    }
  }

  // One live event from the store. `pan(chat)` says where a chat's light stands, -1 to 1.
  handle(ev, state, pan) {
    switch (ev.kind) {
      case 'deed.start':
        this.reach(ev.tool === 'chat_read' || ev.tool === 'chat_status' || ev.tool === 'recall');
        break;
      case 'deed.end':
        if (ev.ok) this.land(ev.tool === 'chat_send');
        else this.fault();
        break;
      case 'chat.answered':
        if (heeded(state, ev)) this.bell(ev.chat, pan(ev.chat), ev.watched);
        break;
      case 'memory.anchor':
        if (ev.reason !== 'start') this.fold();
        break;
      case 'call.start':
        this.call(true);
        break;
      case 'call.end':
        this.call(false);
        break;
      case 'error':
      case 'fleet.fault':
        if (ev.kind === 'error' ? !ev.over : ev.error) this.fault();
        break;
      default:
    }
    this.working(state.running.size > 0);
    this.speaking(state.speaking.user || state.speaking.voice);
  }
}
