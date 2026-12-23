"""Whether he is heard: what the engine receives from his microphone, judged, and the turns his voice makes in it.

- Hearing: the engine's one judgement of the microphone: its name, its level now, and its state (well, silent, roaring,
  quiet, deaf) with the words that say it, only while a call is open: a call's end clears it. Quiet takes several
  seconds of his speech below the line with no normal speech lately. The page's meter and `citadel status` show it; each
  change is journaled, and so is every minute's quietest and loudest level, which tells afterwards whether a voice arrived at all.
- Listener: the first stage of a call's pipeline. It measures what arrives, holds it while the session cannot take it,
  and says again to a new session what the old one did not react to.
- Louder: a quiet voice raised to where the voice model understands it.
- turns, Voice: his turns, and his speech in the audio, which makes them: Silero's judgement, whatever the volume, above the noise.

Levels are RMS in dB below full scale: a voice near a microphone lies at -20 to -40, a quiet room at -55 to -70.
"""

from __future__ import annotations

import asyncio
import copy
import os
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import numpy as np
from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    Frame,
    InputAudioRawFrame,
    StartFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.processors.aggregators.llm_response_universal import LLMUserAggregatorParams
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.turns.user_start import VADUserTurnStartStrategy
from pipecat.turns.user_stop import SpeechTimeoutUserTurnStopStrategy
from pipecat.turns.user_turn_strategies import UserTurnStrategies

STEP = 0.2  # seconds of audio in one level
LAST = 3.0  # seconds a silence or a roar lasts before it is named
MINUTE = 60.0  # seconds of sound in one `hearing.minute` event
OPENING = 10.0  # seconds a new line has to bring its first sound
NOTHING = -120.0  # the level of no audio at all
SILENT = -90.0  # never louder than this: no microphone in a room is so still
ROAR = -25.0  # never quieter than this: nobody speaks without a pause
QUIET = -52.0  # a voice below this is near the edge of what is understood
QUIET_SECONDS = 30  # how long that is said after his last quiet words, and quiet speech older than that adds up no more
QUIET_SPEECH = 4.0  # seconds of speech below QUIET before it is said
LATELY = 60.0  # seconds after speech at a normal level in which soft words mean nothing
FLOOR = -60.0  # a voice below this is not understood: measured with tests/hearing_exam.py's voices
ABOVE = 5.0  # dB his voice rises over the steady noise around it
NOISE_SECONDS = 5.0  # what the noise is judged by
WANTED = -26.0  # the level a quiet voice is raised to
RAISE = 30.0  # dB it is raised at most
SPEECH = 0.5  # seconds of speech an answer is owed to
REACT_SECONDS = 6.0  # a session writes the first words of a turn within about 1 s
KEEP = 30.0  # seconds of his words held for a session
BEFORE = 1.0  # seconds kept from before his voice was noticed


def silence_seconds() -> float:
    """The silence that ends his turn (CITADEL_SILENCE_MS)."""
    return int(os.environ.get("CITADEL_SILENCE_MS", "").strip() or 600) / 1000


def level_of(pcm: bytes) -> float:
    """The RMS level of 16-bit samples."""
    samples = np.frombuffer(pcm, np.int16).astype(np.float64)
    power = float(np.mean(samples**2)) if len(samples) else 0.0
    return max(NOTHING, 10 * np.log10(power / 32768**2)) if power else NOTHING


def seconds_of(frame: InputAudioRawFrame) -> float:
    return len(frame.audio) / (2 * frame.num_channels * frame.sample_rate)


class Hearing:
    """One an engine. `call()` is the id of the call that listens, None while none does (nothing is judged then)."""

    def __init__(self, journal: Any, call: Callable[[], str | None]) -> None:
        self._journal, self._call = journal, call
        self.microphone: str | None = None  # its name, as the page's browser gives it
        self.level: float | None = None  # None while no line is open
        self.state, self.text = "well", ""
        self._levels: deque[float] = deque(maxlen=round(LAST / STEP))
        self._quiet_t, self._quiet_speech, self._loud_t = 0.0, 0.0, float("-inf")
        self._judged_call: str | None = None  # the call the state is of
        self._minute: list[float] = []  # the levels since the last hearing.minute, all of one call and one microphone
        self._minute_call: str | None = None
        self._watchers: list[Callable[[dict[str, Any]], None]] = []

    def view(self) -> dict[str, Any]:
        over = self._call() is None or self._call() != self._judged_call
        return {"microphone": self.microphone, "level": self.level, "state": "well" if over else self.state, "text": "" if over else self.text}

    def subscribe(self, watcher: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        """`watcher` is given the view at every level (five a second); returns what ends it. None of it is journaled."""
        self._watchers.append(watcher)
        return lambda: self._watchers.remove(watcher)

    def named(self, microphone: str | None) -> None:
        """The page opened a microphone. What was wrong with the one before stands until this one's sound says otherwise."""
        self._minute_end()
        if microphone != self.microphone:
            self._quiet_speech, self._loud_t = 0.0, float("-inf")
        self.microphone = microphone
        self._levels.clear()
        self.text = self._words()
        self._tell()

    def opened(self) -> None:
        """A page's line is open, before its first sound."""
        self.level = NOTHING
        self._tell()

    def heard(self, level: float) -> None:
        """The level of the last STEP seconds."""
        self.level = round(level, 1)
        call = self._current()
        if call != self._minute_call or len(self._minute) >= round(MINUTE / STEP):
            self._minute_end()
        if call is None:
            self._levels.clear()
        else:
            self._minute_call = call
            self._minute.append(self.level)
            self._levels.append(level)
            if len(self._levels) == self._levels.maxlen and max(self._levels) <= SILENT:
                self._judge("silent")
            elif len(self._levels) == self._levels.maxlen and min(self._levels) >= ROAR:
                self._judge("roaring")
            elif (self.state == "silent" and level > SILENT) or (self.state == "roaring" and level < ROAR):
                self._judge("well")
            elif self.state == "quiet" and time.monotonic() - self._quiet_t > QUIET_SECONDS:
                self._judge("well")
        self._tell()

    def spoke(self, level: float, seconds: float) -> None:
        """He said something for `seconds`, at this level."""
        if self._current() is None or self.state in ("silent", "roaring"):
            return
        now = time.monotonic()
        if level >= QUIET:
            self._loud_t, self._quiet_speech = now, 0.0
            if self.state == "quiet":
                self._judge("well")
            return
        if now - self._quiet_t > QUIET_SECONDS:
            self._quiet_speech = 0.0
        self._quiet_t = now
        if now - self._loud_t < LATELY:
            return
        self._quiet_speech += seconds
        if self._quiet_speech >= QUIET_SPEECH:
            self._judge("quiet", level)

    def _current(self) -> str | None:
        """The call that listens now; what was judged in another one is forgotten."""
        call = self._call()
        if call != self._judged_call:
            self._judged_call, self.state, self.text, self._quiet_speech = call, "well", "", 0.0
            self._levels.clear()
        return call

    def deaf(self) -> None:
        self._current()
        self._judge("deaf")

    def answered(self) -> None:
        """The session reacted to him."""
        if self.state == "deaf":
            self._judge("well")

    def closed(self) -> None:
        self._minute_end()
        self.level = None
        self._levels.clear()
        self.state, self.text = "well", ""
        self._tell()

    def _minute_end(self) -> None:
        if self._minute:
            self._journal.append("hearing.minute", call=self._minute_call, microphone=self.microphone, quietest=min(self._minute), loudest=max(self._minute))
            self._minute.clear()
        self._minute_call = None

    def _judge(self, state: str, level: float | None = None) -> None:
        call = self._call()
        if state == self.state or call is None:
            return
        self.state = state
        self.text = self._words()
        self._journal.append("hearing", call=call, state=state, microphone=self.microphone, level=self.level if level is None else round(level, 1), text=self.text)

    def _words(self) -> str:
        """The state as he reads it."""
        mic = self.microphone or "The microphone"
        return {
            "well": "",
            "silent": f"{mic} gives no sound at all. Citadel keeps opening it again; check that it is plugged in and not muted, or pick another input in the Mac's Sound settings.",
            "roaring": f"{mic} gives one constant roar, and your voice drowns in it. Turn its input volume down, or unplug it and plug it in again.",
            "quiet": f"Your voice arrives too quietly from {mic}. Move closer, or turn its input volume up in the Mac's Sound settings.",
            "deaf": "Your voice arrives, but the voice model does not react to it. A new session is open: please say it again.",
        }[self.state]

    def _tell(self) -> None:
        view = self.view()
        for watcher in list(self._watchers):
            watcher(view)


class Listener(FrameProcessor):
    """`ready()`: whether the call's session takes his words now. `reopen()` puts a new session in place of one that
    does not react to him."""

    def __init__(self, hearing: Hearing, ready: Callable[[], bool], reopen: Callable[[], Any]) -> None:
        super().__init__()
        self._hearing, self._ready, self._reopen = hearing, ready, reopen
        self._piece, self._piece_seconds = bytearray(), 0.0
        self._quiet_ticks = 0  # STEPs without audio, one after another
        self._last: InputAudioRawFrame | None = None  # the last audio the line brought
        self._held: deque[InputAudioRawFrame] = deque()  # what waits for the session
        self._kept: deque[InputAudioRawFrame] = deque()  # his last words, and the breath before them
        self._speaking = False
        self._levels: list[float] = []  # while he speaks
        self._owed: asyncio.Task | None = None
        self._again = False  # his last words went to a new session already
        self._watch: asyncio.Task | None = None

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame):
            self._last, self._quiet_ticks = frame, 0
            self._measure(frame)
            self._keep(frame)
            self._held.append(frame)
            self._trim(self._held)
            while self._held and self._ready():
                await self.push_frame(self._held.popleft())
            return
        if isinstance(frame, StartFrame) and not self._watch:
            self._watch = self.create_task(self._watching())
            self._hearing.opened()
        elif isinstance(frame, (EndFrame, CancelFrame)):
            await self._stop()
        elif direction is FrameDirection.UPSTREAM and isinstance(frame, VADUserStartedSpeakingFrame):
            self._speaking, self._levels = True, []
            self._forgive()
        elif direction is FrameDirection.UPSTREAM and isinstance(frame, VADUserStoppedSpeakingFrame):
            self._speaking = False
            self._spoke()
        await self.push_frame(frame, direction)

    async def cleanup(self) -> None:
        await super().cleanup()
        await self._stop()

    async def _stop(self) -> None:
        for task in (self._watch, self._owed):
            if task:
                await self.cancel_task(task)
        if self._watch:
            self._hearing.closed()
        self._watch = self._owed = None

    def reacted(self) -> None:
        """The session wrote his words down, spoke, or ran a tool."""
        self._forgive()
        self._again = False
        self._hearing.answered()

    @property
    def owed(self) -> bool:
        """Whether he speaks, or the session has yet to react to what he said."""
        return self._speaking or self._owed is not None

    def rest(self) -> None:
        """The call is muted: no answer is owed any more, and what he said before is not said again."""
        self._forgive()
        self._speaking = self._again = False
        self._held.clear()
        self._kept = deque()  # another one: a reopening under way sees that its words are given up

    def _forgive(self) -> None:
        if self._owed:
            self._owed.cancel()
            self._owed = None

    def _measure(self, frame: InputAudioRawFrame) -> None:
        self._piece += frame.audio
        self._piece_seconds += seconds_of(frame)
        if self._piece_seconds >= STEP:
            level = level_of(bytes(self._piece))
            self._piece.clear()
            self._piece_seconds = 0.0
            if self._speaking:
                self._levels.append(level)
            self._hearing.heard(level)

    async def _watching(self) -> None:
        """A browser sends nothing at all for a silent microphone, so no audio is a level too. It counts turns of this
        loop, not seconds, since a machine under load holds both the loop and the audio up. A turn he left open when the
        line went still is given the silence that ends it."""
        opening = round(OPENING / STEP)
        while True:
            await asyncio.sleep(STEP)
            self._quiet_ticks += 1
            if self._quiet_ticks > 1 and (self._last or self._quiet_ticks > opening):
                self._hearing.heard(NOTHING)
            if self._speaking and self._last and self._quiet_ticks > round(LAST / STEP):
                rate, channels = self._last.sample_rate, self._last.num_channels
                await self.push_frame(InputAudioRawFrame(audio=bytes(2 * channels * int(rate * STEP)), sample_rate=rate, num_channels=channels))

    def _keep(self, frame: InputAudioRawFrame) -> None:
        self._kept.append(frame)
        self._trim(self._kept, KEEP if self._speaking or self._owed else BEFORE)

    @staticmethod
    def _trim(frames: deque[InputAudioRawFrame], seconds: float = KEEP) -> None:
        while len(frames) > 1 and len(frames) * seconds_of(frames[0]) > seconds:
            frames.popleft()

    def _spoke(self) -> None:
        if len(self._levels) * STEP < SPEECH:
            return
        self._hearing.spoke(level_loud(self._levels), max(0.0, len(self._levels) * STEP - silence_seconds()))  # the turn ends in that silence
        self._forgive()
        self._owed = asyncio.ensure_future(self._unanswered())

    async def _unanswered(self) -> None:
        await asyncio.sleep(REACT_SECONDS)
        self._owed = None
        if self._speaking or not self._ready():
            return
        if self._again:  # the new session does not react either
            self._again = False
            self._hearing.deaf()
            return
        self._again = True
        logger.warning(f"the session did not react to his words within {REACT_SECONDS:g} s: a new one hears them again")
        kept, said = self._kept, list(self._kept)
        try:
            await self._reopen()
        except Exception:
            logger.exception("the session that did not react could not be replaced")
            self._hearing.deaf()
            return
        if self._kept is kept:  # not muted meanwhile
            self._held.extendleft(reversed(said))  # the next audio takes them along once the session is ready


class Louder(FrameProcessor):
    """After the detector: sound whose loudest piece in the last seconds is below WANTED is raised to it. A louder one
    lowers the gain in the same frame, so nothing is cut off at the top."""

    def __init__(self) -> None:
        super().__init__()
        self._loudest: deque[tuple[float, float]] = deque()  # (level, seconds) of the pieces of the last NOISE_SECONDS

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame):
            self._loudest.append((level_of(frame.audio), seconds_of(frame)))
            while sum(seconds for _, seconds in self._loudest) > NOISE_SECONDS:
                self._loudest.popleft()
            gain = min(RAISE, WANTED - max(level for level, _ in self._loudest))
            if gain > 0:
                samples = np.frombuffer(frame.audio, np.int16) * 10 ** (gain / 20)
                frame = copy.copy(frame)  # the Listener keeps the one that came
                frame.audio = np.clip(samples, -32768, 32767).astype(np.int16).tobytes()
        await self.push_frame(frame, direction)


def level_loud(levels: list[float]) -> float:
    """The level of the voice in `levels`: its louder half, so its pauses do not count."""
    loud = sorted(levels)[len(levels) // 2 :]
    return float(10 * np.log10(np.mean(10 ** (np.array(loud) / 10))))


class Voice(SileroVADAnalyzer):
    """Silero's judgement without the volume bound it ships with (0.6, about -50 dB: a quiet voice was never heard),
    held against the noise around: sound no louder than the last seconds' floor is no speech of his, so a turn ends
    with his last word while a steady noise goes on."""

    def __init__(self) -> None:
        super().__init__(params=VADParams(min_volume=0.0, stop_secs=silence_seconds()))
        self._levels: deque[float] = deque(maxlen=round(NOISE_SECONDS / 0.032))  # one for each of Silero's windows

    def voice_confidence(self, buffer: bytes) -> float:
        self._levels.append(level_of(buffer))
        sure = super().voice_confidence(buffer)
        levels = list(self._levels)
        loud = max(levels[-10:])
        around = sorted(levels)[len(levels) // 10] if len(levels) >= 30 else NOTHING
        return sure if loud >= max(FLOOR, around + ABOVE) else 0.0


def turns() -> LLMUserAggregatorParams:
    """His turns, made by the one detector: they start with his voice and end with the silence after it. Without a
    detector of its own the aggregator runs a second one beside any other, and on a loaded machine, where the two drift
    apart, one sentence became two turns. Its own timer for a line gone still is off, the Listener ends such a turn: the
    timer counts seconds, so an engine that stood still for them cut his sentence in two and the answer off."""
    return LLMUserAggregatorParams(
        vad_analyzer=Voice(),
        audio_idle_timeout=0,
        user_turn_strategies=UserTurnStrategies(start=[VADUserTurnStartStrategy()], stop=[SpeechTimeoutUserTurnStopStrategy(user_speech_timeout=0, wait_for_transcript=False)]),
        empty_user_turn=None,
    )
