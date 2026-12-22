// His microphone: the one the Mac's Sound settings name, opened by the page itself, and opened again when it breaks.
//
// - Microphone: what Pipecat's transport takes its audio from. Its own manager fetches a call machine from a CDN at
//   run time and opens the microphone it remembers, which need not be the one in use now.
//   `heard(view)` is told what the engine hears, so a microphone that gives nothing is opened again.
// - name(label): the microphone's name as the owner knows it.

const REOPEN_MS = 10000; // between two tries at a microphone that gives nothing
const RETRY_MS = 3000; // after a try the browser refused
const MUTED_MS = 2000; // a track the system holds back this long is opened again

// The Mac's own voice processing stays off: automatic gain turns the input volume of the device itself up and down,
// and noise suppression takes a quiet voice for noise. The engine levels nothing and needs neither.
const SOUND = { deviceId: { ideal: 'default' }, echoCancellation: true, noiseSuppression: false, autoGainControl: false };

export const name = (label) => label.replace(/^Default - /, '').replace(/ \([0-9a-f]{4}:[0-9a-f]{4}\)$/, '') || null;

export class Microphone {
  // `named(name, track)`: a microphone was opened. `media`: the browser's mediaDevices.
  constructor(named, media = navigator.mediaDevices, now = () => performance.now()) {
    Object.assign(this, { named, media, now });
    this.track = null;
    this.on = true;
    this.wanted = false; // from the call's opening to its end
    this.opening = null;
    this.tried = -Infinity;
    this.changed = () => this.check();
  }

  // -- what the transport asks of a media manager --

  setClientOptions() {}

  registerTrackCallbacks(started, stopped) {
    Object.assign(this, { started, stopped });
  }

  async initialize() {
    this.wanted = true;
    this.media.addEventListener?.('devicechange', this.changed);
    await this.open();
  }

  async connect() {
    if (!this.track) await this.initialize();
  }

  async disconnect() {
    this.wanted = false;
    this.media.removeEventListener?.('devicechange', this.changed);
    this.drop();
  }

  tracks() {
    return { local: this.track ? { audio: this.track } : {} };
  }

  enableMic(on) {
    this.on = on;
    if (this.track) this.track.enabled = on;
  }

  enableCam() {}
  enableScreenShare() {}
  updateMic() {}
  updateCam() {}
  updateSpeaker() {}

  get isMicEnabled() {
    return this.on;
  }

  isCamEnabled = false;
  isSharingScreen = false;
  supportsScreenShare = false;
  mediaSupport = { mic: true, cam: false, screenShare: false };
  selectedMic = {};
  selectedCam = {};
  selectedSpeaker = {};

  async getAllMics() {
    return (await this.media.enumerateDevices()).filter((one) => one.kind === 'audioinput');
  }

  getAllCams = async () => [];
  getAllSpeakers = async () => [];

  // -- opening, and opening again --

  // One opening at a time. Rejects when the browser refuses the microphone.
  open() {
    this.opening ??= this.take().finally(() => {
      this.opening = null;
    });
    return this.opening;
  }

  async take() {
    this.tried = this.now();
    const [track] = (await this.media.getUserMedia({ audio: SOUND })).getAudioTracks();
    if (!this.wanted) return track.stop();
    const before = this.track;
    this.track = track;
    track.enabled = this.on;
    track.addEventListener('ended', () => this.track === track && this.again());
    track.addEventListener('mute', () => setTimeout(() => this.track === track && track.muted && this.again(), MUTED_MS));
    this.started?.(track, 'audio'); // the transport puts it in the place of the one before
    before?.stop();
    this.named(name(track.label), track);
  }

  async again() {
    if (!this.wanted) return;
    try {
      await this.open();
    } catch (err) {
      console.warn('the microphone could not be opened again:', err);
      setTimeout(() => this.track?.readyState !== 'live' && this.again(), RETRY_MS);
    }
  }

  // The Mac's input changed, or a device came or went: the one in use follows it.
  async check() {
    const mics = await this.getAllMics();
    const chosen = mics.find((one) => one.deviceId === 'default') ?? mics[0];
    if (this.track && chosen && name(chosen.label) !== name(this.track.label)) await this.again();
  }

  heard(view) {
    if (view.state === 'silent' && this.now() - this.tried >= REOPEN_MS) this.again();
  }

  drop() {
    this.track?.stop();
    this.track = null;
  }
}
