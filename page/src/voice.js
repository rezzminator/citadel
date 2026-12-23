// The audio line to the engine, and the signal the view is drawn from.
//
// - Signal: the two voices' spectra and loudness, each frame. From the real audio when the page
//   holds it; otherwise rebuilt from the events (words arriving, who is speaking), and it says which.
// - Line: the call's audio over WebRTC through Pipecat's browser client: microphone out, voice in.

import { PipecatClient } from '@pipecat-ai/client-js';
import { SmallWebRTCTransport } from '@pipecat-ai/small-webrtc-transport';
import { Microphone } from './microphone.js';

export const BANDS = 64; // the bands of each voice's spectrum

const SHAPE = Float32Array.from({ length: BANDS }, (_, b) => {
  const bump = (at, wide) => Math.exp(-(((b - at) / wide) ** 2));
  return 0.9 * bump(3, 2.5) + 0.7 * bump(10, 4) + 0.45 * bump(22, 6) + 0.2 * bump(40, 10);
});

export class Signal {
  constructor() {
    this.user = new Uint8Array(BANDS);
    this.voice = new Uint8Array(BANDS);
    this.userLevel = 0;
    this.voiceLevel = 0;
    this.taps = { user: null, voice: null };
    this.energy = { user: 0, voice: 0 };
    this.on = { user: false, voice: false };
    this.raw = new Uint8Array(128);
    this.clock = 0;
    this.hush = false; // muted: his side stays dark, whatever the microphone hears (the engine listens only for the word)
  }

  // True when this side is drawn from real audio.
  real(who) {
    return this.taps[who] !== null;
  }

  attach(ctx, track, who) {
    this.detach(who);
    const source = ctx.createMediaStreamSource(new MediaStream([track]));
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 256;
    analyser.smoothingTimeConstant = 0.72;
    source.connect(analyser);
    this.taps[who] = { source, analyser };
  }

  detach(who) {
    this.taps[who]?.source.disconnect();
    this.taps[who] = null;
  }

  // The events that stand in for audio the page does not hold (a replay, a typed call).
  note(ev) {
    if (ev.kind === 'reset') this.on = { user: false, voice: false };
    else if (ev.kind === 'user.speaking') this.on.user = ev.on;
    else if (ev.kind === 'voice.speaking') this.on.voice = ev.on;
    else if (ev.kind === 'user.words' && ev.add) this.energy.user = Math.min(1, this.energy.user + 0.35 + ev.add.length / 20);
    else if (ev.kind === 'voice.words' && ev.add) this.energy.voice = Math.min(1, this.energy.voice + 0.35 + ev.add.length / 20);
    else if (ev.kind === 'interrupt' || ev.kind === 'call.end') this.on.voice = false;
  }

  read(dt) {
    this.clock += dt;
    for (const who of ['user', 'voice']) {
      const out = this[who];
      const tap = this.taps[who];
      let sum = 0;
      if (who === 'user' && this.hush) {
        out.fill(0);
        this.userLevel = 0;
        this.energy.user = 0;
        continue;
      }
      if (tap) {
        tap.analyser.getByteFrequencyData(this.raw);
        for (let b = 0; b < BANDS; b += 1) {
          out[b] = this.raw[b];
          sum += this.raw[b];
        }
        this[`${who}Level`] = Math.min(1, (sum / BANDS / 255) * 2.2);
      } else {
        const e = this.energy[who] * Math.exp(-dt * 6);
        this.energy[who] = Math.max(e, this.on[who] ? 0.22 : 0);
        const k = who === 'user' ? 1.7 : 1;
        for (let b = 0; b < BANDS; b += 1) {
          const wob = 0.6 + 0.4 * Math.sin(this.clock * (5 + (b % 7)) * k + b * 1.7);
          out[b] = Math.min(255, 255 * this.energy[who] * SHAPE[b] * wob);
          sum += out[b];
        }
        this[`${who}Level`] = Math.min(1, (sum / BANDS / 255) * 3.2);
      }
    }
    return this;
  }
}

export class Line {
  // `onState(word, detail)`: 'opening', 'open', 'closed', 'failed' (detail = why, in plain words).
  constructor(api, signal, ctx, onState) {
    this.api = api;
    this.signal = signal;
    this.ctx = ctx;
    this.onState = onState;
    this.client = null;
    this.denied = false; // the browser refused the microphone: only he can change that
    this.microphone = null;
    this.speaker = new Audio();
    this.speaker.autoplay = true;
  }

  get open() {
    return this.client !== null;
  }

  async start() {
    if (this.client) return;
    this.onState('opening');
    const microphone = (this.microphone = new Microphone((name, track) => {
      this.signal.attach(this.ctx, track, 'user');
      this.api.post('/api/microphone', { name }).catch((err) => console.warn('the engine was not told the microphone:', err));
    }));
    const transport = new SmallWebRTCTransport({ mediaManager: microphone, webrtcRequestParams: { endpoint: `${this.api.origin}/api/offer`, headers: this.api.headers() } });
    const client = new PipecatClient({
      transport,
      enableMic: true,
      enableCam: false,
      callbacks: {
        onTrackStarted: (track, participant) => {
          if (track.kind !== 'audio' || participant?.local) return;
          this.speaker.srcObject = new MediaStream([track]);
          this.speaker.play().catch(() => {});
          this.signal.attach(this.ctx, track, 'voice');
        },
        onDisconnected: () => {
          if (this.client === client) this.ended('closed');
        },
        onError: (message) => {
          if (this.client === client) this.ended('failed', String(message?.data?.message ?? message?.data?.error ?? 'The call reported an error.'));
        },
      },
    });
    this.client = client;
    try {
      await client.connect();
      if (this.client === client) this.onState('open');
    } catch (err) {
      if (this.client !== client) return;
      const denied = (this.denied = err?.name === 'NotAllowedError' || /permission|denied/i.test(String(err?.message)));
      this.ended('failed', denied ? 'The browser refused the microphone. Open the ⋮ menu in this window’s title bar, go to this page’s site settings, allow Microphone, then reload the page. If Brave asks, choose to allow it on every visit, not “Allow this time”.' : `The call could not be opened: ${err?.message ?? err}`);
    }
  }

  ended(word, detail) {
    const client = this.client;
    this.client = null;
    this.signal.detach('user');
    this.signal.detach('voice');
    this.speaker.srcObject = null;
    client?.disconnect().catch(() => {});
    this.onState(word, detail);
  }

  async stop() {
    if (this.client) this.ended('closed');
  }

}
