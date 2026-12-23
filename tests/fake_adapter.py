"""A voice adapter that needs no provider: its service answers each typed line with one spoken turn and
its usage, the way a live service does. Tests register it through the adapter registry's seam
(`conftest.adapter_fake`), so every caller meets it exactly as it meets a real adapter."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from typing import Any

from pipecat.frames.frames import (
    ErrorFrame,
    FunctionCallFromLLM,
    FunctionCallResultFrame,
    InputTextRawFrame,
    LLMContextFrame,
    StartFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    TTSTextFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.metrics.metrics import LLMTokenUsage
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.llm_service import LLMService

from citadel.adapter import Adapter, Limit, Model, Refusal, Voice

SOURCE = "the test's own numbers"
TOKENS = Limit("tokens-minute", "tokens a minute", "tokens", 5000, 60, SOURCE)
SESSIONS = Limit("sessions-day", "sessions a day", "sessions", 3, 86400, SOURCE)
TURNS = Limit("turns-hour", "turns an hour", "turns", 10, 3600, SOURCE)
PROMPT, COMPLETION = 1200, 40  # what every answer costs
CALL = "call "  # "call {tool} {json}" calls the tool mid-reply, then talks on, as a live model may
SPOKEN = "his words"  # what every utterance on an audio line is transcribed as
NOTHING = "nothing"  # a typed line starting with this gets no answer, as a turn the model ends empty
GONE = "gone"  # a handle the service no longer takes
QUEUED = ('[citadel] The chat "', "[citadel] News: ", "[citadel] Held for him until now: ")  # how everything the queue hands over opens; a wake does not
REFUSE = "refuse"  # a typed line starting with this is refused for the token limit


class Service(LLMService):
    told: Callable[[str], str] | None = None  # given what the queue hands over, the line the voice answers as if typed; None: no answer

    def __init__(self, *, voice: str, on_state: Any, on_expired: Any, handle: str | None):
        super().__init__()
        self.voice = voice
        self._on_state, self._on_expired, self._handle = on_state, on_expired, handle
        self.resting = False
        self.seeded = asyncio.Event()
        self.listening = False

    def can_generate_metrics(self) -> bool:
        return True  # as a live service does: its usage reaches the pipeline as a MetricsFrame

    async def process_frame(self, frame: Any, direction: Any) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame):
            last = frame.context.get_messages()[-1]["content"] if frame.context.get_messages() else ""
            if self.told and last.startswith(QUEUED):
                await self._answer(self.told(last))
            return  # a live session holds its own context: the opening context only seeds it
        await self.push_frame(frame, direction)
        if isinstance(frame, StartFrame):
            if self.resting:
                return
            self._on_state("connecting", None)
            if self._handle == GONE:
                self._on_expired()
                return
            self._on_state("ready", None)
            self.seeded.set()
        elif isinstance(frame, InputTextRawFrame):
            await self._answer(frame.text)
        elif isinstance(frame, VADUserStartedSpeakingFrame):
            self.listening = self.seeded.is_set()  # a session that takes no input hears nothing
        elif isinstance(frame, VADUserStoppedSpeakingFrame) and self.listening:
            self.listening = False
            if self.adapter.deaf:
                return
            await self.push_frame(TranscriptionFrame(text=SPOKEN, user_id="", timestamp=""), FrameDirection.UPSTREAM)
            await self._answer(SPOKEN)

    async def _answer(self, text: str) -> None:
        if text.startswith(NOTHING):
            return
        if text.startswith(REFUSE):
            await self.push_frame(ErrorFrame(error="429 over the fake tokens limit, retry in 12s"))
            return
        await self.push_frame(TTSStartedFrame())
        if text.startswith(CALL):
            await self.push_frame(TTSTextFrame(text="Heard: ", text_type="sentence"))
            _, tool, args = text.split(" ", 2)
            self.answered = asyncio.Event()
            await self.run_function_calls([FunctionCallFromLLM(function_name=tool, tool_call_id="t-1", arguments=json.loads(args), context=None)])
            self.create_task(self._talk_on())
            return
        await self._sound(f"Heard: {text}")
        await self.push_frame(TTSTextFrame(text=f"Heard: {text}", text_type="sentence"))
        await self.start_llm_usage_metrics(
            LLMTokenUsage(prompt_tokens=PROMPT, completion_tokens=COMPLETION, total_tokens=PROMPT + COMPLETION)
        )
        await self.push_frame(TTSStoppedFrame())


    async def push_frame(self, frame: Any, direction: Any = FrameDirection.DOWNSTREAM) -> None:
        if isinstance(frame, FunctionCallResultFrame):
            self.answered.set()
        await super().push_frame(frame, direction)

    async def _sound(self, words: str) -> None:
        """Audio long enough to have carried `words`, as a live model's is: 500 samples a character, 0.2 s at least."""
        await self.push_frame(TTSAudioRawFrame(audio=b"\x10\x00" * max(4800, 500 * len(words)), sample_rate=24000, num_channels=1))

    async def _talk_on(self) -> None:
        await self.answered.wait()
        await self.push_frame(TTSStartedFrame())
        await self._sound("Understood, standing by.")
        await self.push_frame(TTSTextFrame(text="Understood, standing by.", text_type="sentence"))
        await self.push_frame(TTSStoppedFrame())


class Fake(Adapter):
    name = "fake"
    label = "Fake Voice"
    provider = "Fakery"
    key_env = "CITADEL_FAKE_KEY"
    models = (
        Model("fake-1", "Fake One", 4000, 3200, (TOKENS, SESSIONS)),
        Model("fake-2", "Fake Two", 8000, 6400, (TURNS,)),
    )
    voices = (Voice("Alto", "warm"), Voice("Bass", "deep"))
    model = "fake-1"
    voice = "Alto"
    answer: dict[str, Any] = {"add": [], "edit": [], "remove": [], "next": ""}  # what `text` answers; a test sets it
    texts: list[tuple[str, str, dict]] = []  # every text call: (system, user, schema)
    resumes: list[tuple[str, str | None]] = []  # every session swap: (instruction, handle)
    thinks: list[str | None] = []  # the thinking level of each text call
    deaf = False  # True: an open session does not react to his voice; the next one does
    seeds = True  # False: a resumed session takes no input until the test sets its `seeded`

    informed: list[str] = []  # every context given to the open session; a test empties it

    def service(self, *, key: str, model: str, voice: str, instruction: str, tools: Any, trigger: int | None, vocabulary: list[str], on_state: Any, on_expired: Any, handle: str | None = None) -> Any:
        service = Service(voice=voice, on_state=on_state, on_expired=on_expired, handle=handle)
        service.vocabulary = vocabulary
        service.adapter = self
        service.opened_with = handle
        return service

    def handle(self, service: Any) -> str | None:
        return f"h-{len(self.resumes) + 1}"  # a new one after every swap, as a live session's updates give

    async def rest(self, service: Any) -> None:
        service.seeded.clear()
        service.resting = True

    async def resume(self, service: Any, instruction: str, handle: str | None) -> None:
        service.resting = False
        self.resumes.append((instruction, handle))
        self.deaf = False
        if handle == GONE:
            service.seeded.clear()
            service._on_expired()
        elif self.seeds:
            service.seeded.set()

    async def inform(self, service: Any, text: str) -> bool:
        self.informed.append(text)
        return service.seeded.is_set()

    async def reconfigure(self, service: Any, model: str | None, voice: str | None) -> None:
        if model:
            service.model = model
        if voice:
            service.voice = voice

    def refusal(self, text: str) -> Refusal | None:
        if "over the fake" not in text:
            return None
        limit = "tokens-minute" if "tokens" in text else None
        found = re.search(r"retry in ([\d.]+)s", text)
        return Refusal(limit, float(found.group(1)) if found else None)

    async def check(self, key: str, model: str) -> None:
        return None

    async def sample(self, *, key: str, model: str, voice: str, text: str) -> bytes:
        return f"RIFF {voice}: {text}".encode()

    async def text(self, key: str, system: str, user: str, schema: dict[str, Any], think: str | None = None) -> dict[str, Any]:
        self.texts.append((system, user, schema))
        self.thinks.append(think)
        return self.answer
