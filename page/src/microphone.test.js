import { expect, test } from 'bun:test';
import { Microphone, name } from './microphone.js';

// A browser's devices: every opening gives a new track of the Mac's chosen input.
function bench() {
  const media = new EventTarget();
  const seen = { asked: [], named: [], sent: [], now: 0 };
  let chosen = 'Desk Microphone';
  media.getUserMedia = async (want) => {
    seen.asked.push(want.audio);
    if (seen.refuse) throw new Error('refused');
    const track = Object.assign(new EventTarget(), { label: `Default - ${chosen} (1b3f:2008)`, enabled: true, muted: false, readyState: 'live', stop: () => (track.readyState = 'ended') });
    return { getAudioTracks: () => [track] };
  };
  media.enumerateDevices = async () => [{ kind: 'audioinput', deviceId: 'default', label: `Default - ${chosen} (1b3f:2008)` }];
  const mic = new Microphone((said) => seen.named.push(said), media, () => seen.now);
  mic.registerTrackCallbacks((track) => seen.sent.push(track));
  return { mic, media, seen, plug: (label) => (chosen = label) };
}
const settle = () => new Promise((done) => setTimeout(done, 0));

test('the microphone is the one the Mac uses now, without the browser touching its volume', async () => {
  const { mic, seen } = bench();
  await mic.initialize();
  expect(seen.asked).toEqual([{ deviceId: { ideal: 'default' }, echoCancellation: true, noiseSuppression: false, autoGainControl: false }]);
  expect([seen.named, mic.tracks().local.audio]).toEqual([['Desk Microphone'], seen.sent[0]]);
});

const silent = { state: 'silent', level: -120 };
const CASES = [
  // [what happens, the microphones opened in all]
  ['nothing', () => {}, ['Desk Microphone']],
  ['its track ends', ({ mic }) => mic.track.dispatchEvent(new Event('ended')), ['Desk Microphone', 'Desk Microphone']],
  ['the Mac changes to another', ({ media, plug }) => (plug('Headset'), media.dispatchEvent(new Event('devicechange'))), ['Desk Microphone', 'Headset']],
  ['a device it does not use comes', ({ media }) => media.dispatchEvent(new Event('devicechange')), ['Desk Microphone']],
  ['the engine hears nothing just after it opened', ({ mic, seen }) => ((seen.now = 9999), mic.heard(silent)), ['Desk Microphone']],
  ['the engine hears nothing for long', ({ mic, seen }) => ((seen.now = 10000), mic.heard(silent), mic.heard(silent)), ['Desk Microphone', 'Desk Microphone']],
  ['the engine hears a quiet room for long', ({ mic, seen }) => ((seen.now = 10000), mic.heard({ state: 'well', level: -66 })), ['Desk Microphone']],
  ['the call ends, then its track', async ({ mic }) => { const { track } = mic; await mic.disconnect(); track.dispatchEvent(new Event('ended')); }, ['Desk Microphone']],
];
for (const [what, happens, opened] of CASES) {
  test(`${what}: ${opened.length > 1 ? 'opened again' : 'left alone'}`, async () => {
    const all = bench();
    await all.mic.initialize();
    await happens(all);
    await settle();
    await settle();
    expect(all.seen.named).toEqual(opened);
    expect(all.seen.sent.map((track) => track.readyState)).toEqual(all.mic.track ? [...opened.slice(1).map(() => 'ended'), 'live'] : ['ended']);
  });
}

test('a refused microphone fails the call, and muting reaches the track of the next one too', async () => {
  const { mic, seen } = bench();
  seen.refuse = true;
  await expect(mic.initialize()).rejects.toThrow('refused');
  seen.refuse = false;
  mic.enableMic(false);
  await mic.connect();
  expect([mic.isMicEnabled, mic.track.enabled]).toEqual([false, false]);
});

test('a microphone is called what the owner calls it', () => {
  expect(['Default - Desk Audio Device (1b3f:2008)', 'Built-in Microphone (Built-in)', ''].map(name)).toEqual(['Desk Audio Device', 'Built-in Microphone (Built-in)', null]);
});
