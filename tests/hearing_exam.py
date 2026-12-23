"""The hearing's exam: spoken sentences go the owner's whole way (a browser's microphone, the page, WebRTC, the engine,
the real voice model), and each must be heard and answered.

    uv run python tests/hearing_exam.py [PART …] [--port 4811] [--runs 1] [--respect FOLDER]

Every part, or only those named (see PARTS), `--runs` times over, each run on a fresh engine and browser; it stops at the
first run that fails. It opens real sessions on the owner's key (about 85,000 tokens and 13 minutes for all parts), so pytest does not collect
it: run it after a change to the page's line, citadel/hearing.py, citadel/voice.py or the adapter. The sentences are
macOS voices written to files and never played aloud; the browser is headless with its sound off, and its microphone is
the exam's own. The voice runs on a short instruction without tools: what is examined is the hearing, tests/exam.py
examines the answers. The page must be built (`bun run build` in page/).

Prints for each sentence whether it was heard, the words, and the seconds from its end to the first sound of the answer
in the page; the last lines of a run count them, its tokens and its context window. Exits 1 when a sentence was missed
or a broken microphone was not named. The window is the exam's own and small, because every turn is billed the whole
context; CITADEL_WINDOW_TOKENS sets another.

CITADEL_EXAM_BROWSER names a Chromium browser (default: Brave, then Chrome); CITADEL_EXAM_KEEP a new folder that keeps
each run's journal and engine log; CITADEL_EXAM_WHOLE=1 gives the voice its own instruction and tools.

The exam shares the key's quota with the owner's own engine and can break his call. `--respect FOLDER` names that
engine's journal folder (default: this machine's, when it has one): no run starts, and no further sentence is said, while the last call there has not ended.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import websockets
from owner_call import journalled, owners_journal, respect

from citadel import adapter as adapters
from citadel.state import state_dir

WINDOW = 2000  # tokens: the context window the exam's sessions slide at
RATE = 16000
ROOM = -66  # dB: the hiss of a quiet room, under everything but the silent microphone
VOICE = -30  # dB: a voice at its usual distance
MICROPHONE = "Exam Microphone"
LIMIT = 30  # seconds one call outside this process may take
BROWSERS = ("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
SPEAKERS = ("Daniel", "Samantha", "Karen", "Moira", "Rishi")
INSTRUCTION = "You are Citadel, a voice assistant in a hearing test. Answer every sentence at once, in one short sentence of at most eight words."
ANSWER_SECONDS = 12  # what is waited for the first sound of an answer
SENTENCES = (
    "Which chats are working right now?",
    "Do you see which chat is in which project?",
    "What did the payments chat say?",
    "Tell me a colour that goes well with blue.",
    "How many days are in a week?",
    "I think it did a fantastic job.",
    "What is the capital of France?",
    "Name one animal that can fly.",
    "Is the build finished yet?",
    "Please remember that the demo is on Friday.",
    "What comes after Tuesday?",
    "How do you spell the word garden?",
    "Can you hear me well today?",
    "Which is bigger, a cat or a horse?",
    "Give me one word for a small house.",
    "Which season comes after winter?",
    "Is it warmer in summer or in winter?",
    "What do bees make?",
    "Tell me something short about the moon.",
    "Thank you, that is all for now.",
)

# The page's microphone: a hiss, a voice and a roar mixed as the exam says, behind the browser's own getUserMedia; and
# an ear on what the page plays, for the first sound of an answer.
MICROPHONE_JS = """(() => {
  const ctx = new AudioContext(), out = ctx.createMediaStreamDestination(), noise = {};
  const label = %(label)s;
  const exam = window.exam = { onset: null, ended: null }; // in the audio clock's seconds
  // The answer is timed on the audio thread: the page's timers stand still for seconds on a busy machine.
  const timer = ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([`registerProcessor('loud', class extends AudioWorkletProcessor {
    process([[wave]]) {
      if (wave && Math.hypot(...wave) / Math.sqrt(wave.length) > 0.003) this.port.postMessage(currentTime);
      return true;
    }
  })`], { type: 'text/javascript' })));
  navigator.mediaDevices.getUserMedia = async () => {
    const track = out.stream.getAudioTracks()[0].clone();
    exam.track = track;
    Object.defineProperty(track, 'label', { value: label });
    return new MediaStream([track]);
  };
  navigator.mediaDevices.enumerateDevices = async () => [{ deviceId: 'default', kind: 'audioinput', label, groupId: 'exam' }];
  const play = (b64, loop) => {
    const raw = new Int16Array(Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)).buffer);
    const source = ctx.createBufferSource();
    source.buffer = ctx.createBuffer(1, raw.length, %(rate)d);
    source.buffer.getChannelData(0).set(Float32Array.from(raw, (v) => v / 32768));
    source.loop = loop;
    source.connect(out);
    source.start(ctx.currentTime);
    return source;
  };
  exam.noise = (name, b64) => {
    noise[name]?.stop();
    noise[name] = b64 ? play(b64, true) : null;
  };
  exam.say = (b64) => new Promise((done) => {
    exam.onset = exam.ended = null;
    const source = play(b64, false);
    exam.ended = ctx.currentTime + source.buffer.duration;
    source.onended = done;
  });
  exam.unplug = () => {
    exam.track.stop();
    exam.track.dispatchEvent(new Event('ended')); // stop() fires none, a pulled plug does
  };
  const Peer = window.RTCPeerConnection;
  window.RTCPeerConnection = class extends Peer {
    constructor(...args) {
      super(...args);
      this.addEventListener('track', async ({ track }) => {
        if (track.kind !== 'audio') return;
        await timer;
        const ear = new AudioWorkletNode(ctx, 'loud');
        ear.port.onmessage = ({ data }) => {
          if (exam.ended !== null && exam.onset === null && data > exam.ended) exam.onset = data;
        };
        ctx.createMediaStreamSource(new MediaStream([track])).connect(ear);
      });
    }
  };
})()"""


def level_of(sound: np.ndarray) -> float:
    return 20 * np.log10(np.sqrt(np.mean(sound**2)) + 1e-9)


def at(sound: np.ndarray, level: float) -> str:
    """`sound` at `level` dB, as the base64 PCM16 the page's microphone takes."""
    louder = sound * 10 ** ((level - level_of(sound)) / 20)
    return base64.b64encode((np.clip(louder, -1, 1) * 32767).astype("<i2").tobytes()).decode()


def spoken(folder: Path, text: str, speaker: str) -> np.ndarray:
    """The sentence in a macOS voice, cut to its first and last sound."""
    file = folder / "said.wav"
    for tries_left in (1, 0):  # `say` has written its file and then never exited
        try:
            subprocess.run(["say", "-v", speaker, "-o", str(file), f"--data-format=LEI16@{RATE}", text], check=True, timeout=LIMIT)
            break
        except subprocess.TimeoutExpired:
            if not tries_left:
                raise SystemExit(f"`say` did not end within {LIMIT} s, twice, for the sentence {text!r}") from None
    with wave.open(str(file)) as said:
        sound = np.frombuffer(said.readframes(said.getnframes()), "<i2") / 32768
    loud = np.flatnonzero(np.abs(sound) > 0.02 * np.abs(sound).max())
    return sound[loud[0] : loud[-1] + 1]


def hiss(seconds: int = 4) -> np.ndarray:
    return np.random.default_rng(1).normal(size=RATE * seconds)


def hum(seconds: int = 4) -> np.ndarray:
    """A mains hum with its overtones: the roar of a microphone turned up too far."""
    t = np.arange(RATE * seconds) / RATE
    return sum(np.sin(2 * np.pi * 50 * k * t) / k for k in range(1, 20)) + 0.05 * hiss(seconds)


def words_of(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def matches(said: str, heard: str) -> bool:
    """Whether at least half of the sentence's words were heard."""
    wanted, got = words_of(said), set(words_of(heard))
    return sum(word in got for word in wanted) * 2 >= len(wanted)


# -- the engine, in its own process so that it can be restarted -------------------------------------------------------


def engine_run(state: str, token: str, port: int) -> None:
    import uvicorn
    from exam import Chats

    from citadel import news, tools, voice
    from citadel.server import Engine, app_make, log_setup

    async def nothing_new(*_: object, **__: object) -> dict:
        return {"add": [], "edit": [], "remove": [], "next": ""}

    if not os.environ.get("CITADEL_EXAM_WHOLE"):  # set: his own instruction and tools, at ten times the tokens
        voice.instruction = lambda orders: INSTRUCTION
        tools.offered = lambda: []
    news.keyboard = SimpleNamespace(chat_at=lambda: None)  # as the tests: no look at which chat he types in
    log_setup(Path(state) / "engine.log")
    engine = Engine(Path(state), port, token=token, chats=Chats())
    engine.adapter.text = nothing_new  # no compaction: the voice model alone is asked
    uvicorn.Server(uvicorn.Config(app_make(engine), host="127.0.0.1", port=port, log_config=None, timeout_graceful_shutdown=1)).run()


async def until(found, what: str, seconds: float) -> object:
    """What `found` answers once it is true; TimeoutError naming `what`."""
    deadline = time.monotonic() + seconds
    while True:
        answer = await found()
        if answer:
            return answer
        if time.monotonic() > deadline:
            raise TimeoutError(f"{what} did not happen within {seconds:g} s")
        await asyncio.sleep(0.05)


class Browser:
    """One tab of a headless browser over its DevTools socket."""

    def __init__(self, folder: Path, devtools: int) -> None:
        self.folder, self.devtools, self.n = folder, devtools, 0

    async def __aenter__(self) -> Browser:
        found = os.environ.get("CITADEL_EXAM_BROWSER") or next((b for b in BROWSERS if Path(b).exists()), None)
        if not found:
            raise SystemExit("no browser: set CITADEL_EXAM_BROWSER to a Chromium browser")
        self.process = subprocess.Popen(
            [found, "--headless=new", "--mute-audio", f"--user-data-dir={self.folder / 'browser'}", f"--remote-debugging-port={self.devtools}", "--autoplay-policy=no-user-gesture-required", "--window-size=1512,982", "--no-first-run", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        await self._attach(await until(self._tab, "the browser starting", 60))
        return self

    async def tab(self) -> Browser:
        """Another tab of the same browser."""
        made = Browser(self.folder, self.devtools)
        request = urllib.request.Request(f"http://127.0.0.1:{self.devtools}/json/new?about:blank", method="PUT")
        await made._attach(json.load(await asyncio.to_thread(urllib.request.urlopen, request, timeout=LIMIT)))
        return made

    async def _attach(self, tab: dict) -> None:
        self.socket = await websockets.connect(tab["webSocketDebuggerUrl"], max_size=50_000_000)
        await self.command("Page.enable")
        await self.command("Page.addScriptToEvaluateOnNewDocument", source=MICROPHONE_JS % {"label": json.dumps(MICROPHONE), "rate": RATE})

    async def __aexit__(self, *_: object) -> None:
        await self.socket.close()
        self.process.terminate()
        self.process.wait(20)

    async def _tab(self) -> dict | None:
        with contextlib.suppress(OSError):
            tabs = json.load(await asyncio.to_thread(urllib.request.urlopen, f"http://127.0.0.1:{self.devtools}/json", timeout=LIMIT))
            return next((tab for tab in tabs if tab["type"] == "page"), None)

    async def command(self, method: str, **params: object) -> dict:
        self.n += 1
        try:
            async with asyncio.timeout(LIMIT):  # over the whole wait: events keep arriving while an answer never does
                await self.socket.send(json.dumps({"id": self.n, "method": method, "params": params}))
                while (answer := json.loads(await self.socket.recv())).get("id") != self.n:
                    pass
        except TimeoutError:
            raise RuntimeError(f"{method}: no answer within {LIMIT} s: {str(params)[:200]}") from None
        if "error" in answer:
            raise RuntimeError(f"{method}: {answer['error']}")
        return answer["result"]

    async def run(self, js: str) -> object:
        found = await self.command("Runtime.evaluate", expression=js, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in found:
            raise RuntimeError(f"the page: {found['exceptionDetails'].get('exception', {}).get('description')}")
        return found["result"].get("value")


class Exam:
    def __init__(self, folder: Path, browser: Browser, port: int, respected: Path | None) -> None:
        self.folder, self.browser, self.port, self.respected = folder, browser, port, respected
        self.window = os.environ.get("CITADEL_WINDOW_TOKENS") or ("" if os.environ.get("CITADEL_EXAM_WHOLE") else str(WINDOW))  # empty: his own calls' window
        self.state, self.token = folder / "state", f"exam-{os.getpid()}"
        self.state.mkdir()
        self.engine: subprocess.Popen | None = None
        self.rows: list[tuple[bool, bool, float | None]] = []  # heard, answered, seconds
        self.faults = 0  # a broken microphone not named, or a well one accused

    # -- the engine --

    async def engine_start(self) -> None:
        if await self._serving():
            raise SystemExit(f"port {self.port} is taken: another exam or engine runs there")
        env = {**os.environ, "CITADEL_WAKE_WORD": "0", "CITADEL_LOG_DIR": str(self.state), "CITADEL_PFM_DB": str(self.state / "no-pfm.db"), "CITADEL_WINDOW_TOKENS": self.window}
        env.setdefault("CITADEL_KEY_FILE", str(state_dir() / f"{os.environ.get('CITADEL_ADAPTER') or adapters.DEFAULT}.key"))  # the owner's own: the exam's state folder is new
        self.engine = subprocess.Popen([sys.executable, __file__, "--engine", str(self.state), self.token, str(self.port)], env=env)
        await until(self._serving, "the engine starting", 90)

    async def _serving(self) -> bool:
        with contextlib.suppress(OSError):
            return (await asyncio.to_thread(urllib.request.urlopen, f"http://127.0.0.1:{self.port}/", timeout=LIMIT)).status == 200
        return False

    def engine_stop(self) -> None:
        if self.engine:
            self.engine.terminate()
            self.engine.wait(30)
            self.engine = None

    def events(self) -> list[dict]:
        return journalled(self.state / "journal")

    def seq(self) -> int:
        return max((e["seq"] for e in self.events()), default=0)

    async def ready(self, after: int) -> None:
        """The voice's session of a call opened after event `after` takes input."""

        async def ready() -> bool:
            states = [e["state"] for e in self.events() if e["kind"] == "session.state" and e["seq"] > after]
            return bool(states) and states[-1] == "ready"

        await until(ready, "the call opening", 60)

    # -- the page --

    async def open(self) -> None:
        await self.browser.command("Page.navigate", url=f"http://127.0.0.1:{self.port}/#k={self.token}")
        await self.noise("room", hiss(), ROOM)
        await self.ready(0)

    async def noise(self, name: str, sound: np.ndarray | None, level: float = 0) -> None:
        async def there() -> bool:
            return bool(await self.browser.run("Boolean(window.exam)"))

        await until(there, "the page loading", 30)
        await self.browser.run(f"exam.noise({json.dumps(name)}, {json.dumps(None if sound is None else at(sound, level))})")

    async def warning(self) -> str:
        """What the page says is wrong with his microphone, or nothing."""
        return str(await self.browser.run("document.querySelector('#hearing .warning')?.textContent ?? ''"))

    def missed(self, what: str) -> None:
        self.faults += 1
        print(f"MISSED         {what}", flush=True)

    async def named(self, what: str, word: str) -> None:
        """The page names the microphone and what is wrong with it."""

        async def named() -> str | None:
            said = await self.warning()
            return said if MICROPHONE in said and word in said else None

        began = time.monotonic()
        try:
            said = await until(named, f"the page naming {what}", 12)
            print(f"named   {time.monotonic() - began:4.1f}s  {what}: {said}", flush=True)
        except TimeoutError:
            self.missed(f"{what}: the page said {await self.warning()!r}")

    async def cleared(self) -> None:
        async def clear() -> bool:
            return not await self.warning()

        try:
            await until(clear, "the page's warning going", 12)
        except TimeoutError:
            self.missed(f"the microphone is well again, the page still says {await self.warning()!r}")

    async def say(self, text: str, level: float = VOICE) -> None:
        respect(self.respected)
        sound = spoken(self.folder, text, SPEAKERS[len(self.rows) % len(SPEAKERS)])
        before = self.seq()
        await self.browser.run(f"exam.say({json.dumps(at(sound, level))})")

        async def onset() -> float | None:
            return await self.browser.run("exam.onset && exam.onset - exam.ended")

        async def finished() -> bool:
            return next((not e["on"] for e in reversed(self.events()) if e["kind"] == "voice.speaking" and e["seq"] > before), False)

        seconds = None
        with contextlib.suppress(TimeoutError):
            seconds = await until(onset, "an answer", ANSWER_SECONDS)
            await until(finished, "the answer's end", 30)
        turns = {(e["call"], e["turn"]): e["text"] for e in self.events() if e["kind"] == "user.words" and e["seq"] > before}
        words = " ".join(turns.values())
        heard = matches(text, words)
        self.rows.append((heard, seconds is not None, seconds))
        print(f"{'heard ' if heard else 'MISSED'} {'%5.1fs' % seconds if seconds is not None else 'NO ANSWER'}  {text}\n        words: {words!r}", flush=True)

    # -- the parts --

    async def sentences(self) -> None:
        """twenty different sentences in one call"""
        for text in SENTENCES:
            await self.say(text)

    async def reload(self) -> None:
        """the first sentence after a reload with no click"""
        before = self.seq()
        await self.browser.command("Page.reload")
        await self.noise("room", hiss(), ROOM)
        await self.ready(before)
        await self.say("Did you hear me after the reload?")

    async def restart(self) -> None:
        """the first sentence after the engine restarted under the open page"""
        before = self.seq()
        await self.browser.run("exam.before = true")
        self.engine_stop()
        await self.engine_start()

        async def renewed() -> bool:
            return bool(await self.browser.run("Boolean(window.exam) && !exam.before"))

        await until(renewed, "the page reloading itself", 60)
        await self.noise("room", hiss(), ROOM)
        await self.ready(before)
        await self.say("Did you hear me after the restart?")

    async def quiet(self) -> None:
        """a quiet voice, -45 dB"""
        for text in ("What is the largest ocean?", "Is my voice loud enough for you?"):
            await self.say(text, level=-45)

    async def noisy(self) -> None:
        """a steady noise under the voice"""
        await self.noise("fan", hum(), -40)
        for text in ("Do you see which chat is in which project?", "Which month comes before June?"):
            await self.say(text)
        await self.noise("fan", None)

    async def roar(self) -> None:
        """a microphone that roars is named, then recovers"""
        await self.noise("roar", hum(), -9)
        await self.named("a roaring microphone", "roar")
        await self.noise("roar", None)
        await self.cleared()
        await self.say("Is the noise gone now?")

    async def dead(self) -> None:
        """a microphone that gives nothing is named, then recovers"""
        await self.noise("room", None)
        await self.named("a silent microphone", "no sound")
        await self.noise("room", hiss(), ROOM)
        await self.cleared()
        await self.say("Is the microphone back now?")

    async def stuck(self) -> None:
        """a microphone that went silent is opened again by the page, with no click"""
        await self.browser.run("exam.stuck = exam.track, exam.stuck.enabled = false")

        async def opened() -> bool:
            return bool(await self.browser.run("exam.track !== exam.stuck"))

        await until(opened, "the page opening the microphone again", 30)
        await self.cleared()
        await self.say("Did the silent microphone come back?")

    async def unplugged(self) -> None:
        """a microphone that was unplugged is replaced, with no click"""
        await self.browser.run("exam.unplug()")
        await self.say("Did you switch to the other microphone?")

    async def tabs(self) -> None:
        """two tabs, muted then not: they never take the line from each other, and he is heard"""
        await self.press(True)
        other = await self.browser.tab()
        lines = self.offers()
        await other.command("Page.navigate", url=f"http://127.0.0.1:{self.port}/#k={self.token}")
        await asyncio.sleep(10)  # time enough for a fight: it took a new line every half second
        if self.offers() - lines:
            self.missed(f"two muted tabs opened {self.offers() - lines} lines in 10 s")
        before = self.seq()
        await self.press(False)
        await self.ready(before)
        await self.say("Do you hear me with two tabs open?")
        await other.command("Page.close")
        await other.socket.close()

    def offers(self) -> int:
        return (self.state / "engine.log").read_text(encoding="utf-8").count('"POST /api/offer')

    async def press(self, muted: bool) -> None:
        """The mute button pressed, and what it leaves."""

        async def reads() -> bool:
            return await self.browser.run("citadel.store.state.lanes.muted") is muted  # the button itself is not drawn in a hidden tab

        await self.browser.run("document.getElementById('mute-key').click()")
        await until(reads, "the mute button working", 15)

    async def mute(self) -> None:
        """a sentence after mute and unmute by the button"""
        await self.press(True)
        before = self.seq()
        await self.press(False)
        await self.ready(before)
        await self.say("Do you hear me again after the mute?")

    async def busy(self) -> None:
        """sentences while every core of the machine is taken"""
        load = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(os.cpu_count() or 4)]
        try:
            for text in ("Can you hear me on a busy machine?", "What colour is the grass outside?"):
                await self.say(text)
        finally:
            for one in load:
                one.kill()
                one.wait(LIMIT)

    async def silence(self) -> None:
        """a sentence after seven minutes without one, in which nothing was wrong"""
        before = self.seq()
        for _ in range(42):  # 420 s, longer than the three closings Google and pipecat once ended a silent call with
            respect(self.respected)  # he may open a call while nothing is said here
            await asyncio.sleep(10)
        for event in self.events():
            if event["seq"] > before and event["kind"] == "hearing" and event["state"] != "well":
                self.missed(f"an alarm while nobody spoke: {event['text']}")
            if event["seq"] > before and event["kind"] == "session.state":
                self.missed(f"the session while nobody spoke: {event['state']} {event['detail'] or ''}")
        await self.say("Are you still there after this long silence?")

    def close(self) -> bool:
        for event in self.events():
            if event["kind"] == "error":
                print("error:", event["text"])
        spent = sum(e.get("tokens") or 0 for e in self.events() if e["kind"] == "usage")
        seconds = [s for _, _, s in self.rows if s is not None]
        took = f"; first sound of the answer: median {statistics.median(seconds):.1f} s, longest {max(seconds):.1f} s" if seconds else ""
        n = len(self.rows)
        print(f"{spent} tokens in {f"a window of {self.window}" if self.window else "his own calls' window"}{took}; microphones wrongly judged: {self.faults}")
        print(f"heard {sum(h for h, _, _ in self.rows)} of {n}, answered {sum(a for _, a, _ in self.rows)} of {n}")
        return not self.faults and all(h and a for h, a, _ in self.rows)


PARTS = {name: getattr(Exam, name) for name in ("sentences", "reload", "restart", "quiet", "noisy", "roar", "dead", "stuck", "unplugged", "tabs", "mute", "busy", "silence")}


async def sit(parts: list[str], port: int, run: int, respected: Path | None) -> bool:
    """One run; whether all of it passed."""
    with tempfile.TemporaryDirectory(prefix="citadel-hearing-", ignore_cleanup_errors=True) as made:
        folder = Path(os.environ.get("CITADEL_EXAM_KEEP") or made) / f"run-{run}"
        folder.mkdir(parents=True)
        async with Browser(folder, port + 1000) as browser:
            exam = Exam(folder, browser, port, respected)
            try:
                await exam.engine_start()
                await exam.open()
                for name in parts or PARTS:
                    print(f"-- {name}: {PARTS[name].__doc__}", flush=True)
                    await PARTS[name](exam)
            finally:
                passed = exam.close()
                exam.engine_stop()
            return passed


def main() -> int:
    parser = argparse.ArgumentParser(description="Speaks to Citadel through its page and checks that it hears.")
    parser.add_argument("part", nargs="*", help=f"of {', '.join(PARTS)}; none: all")
    parser.add_argument("--port", type=int, default=4811, help="the engine's port; the browser's is 1000 above it")
    parser.add_argument("--runs", type=int, default=1, help="how many times over; the first failed run is the last")
    parser.add_argument("--respect", type=Path, default=owners_journal(), help="the journal folder of the owner's engine (default: this machine's, when it has one): no live run while a call is open there")
    asked = parser.parse_args()
    if unknown := [name for name in asked.part if name not in PARTS]:
        parser.error(f"no part {unknown[0]!r}; the parts are {', '.join(PARTS)}")
    for run in range(1, asked.runs + 1):
        respect(asked.respect)
        print(f"== run {run} of {asked.runs}", flush=True)
        if not asyncio.run(sit(asked.part, asked.port, run, asked.respect)):
            print(f"stopped: run {run} of {asked.runs} failed")
            return 1
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--engine"]:
        engine_run(sys.argv[2], sys.argv[3], int(sys.argv[4]))
    else:
        sys.exit(main())
