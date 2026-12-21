"""A voice adapter that needs no provider: its service answers each typed line with one spoken turn and
its usage, the way a live service does. Tests register it through the adapter registry's seam
(`conftest.adapter_fake`), so every caller meets it exactly as it meets a real adapter."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from pipecat.frames.frames import (
    ErrorFrame,
    InputTextRawFrame,
    LLMContextFrame,
    StartFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    TTSTextFrame,
)
from pipecat.metrics.metrics import LLMTokenUsage
from pipecat.services.llm_service import LLMService

from citadel.adapter import Adapter, Limit, Model, Refusal, Voice

SOURCE = "the test's own numbers"
TOKENS = Limit("tokens-minute", "tokens a minute", "tokens", 5000, 60, SOURCE)
SESSIONS = Limit("sessions-day", "sessions a day", "sessions", 3, 86400, SOURCE)
TURNS = Limit("turns-hour", "turns an hour", "turns", 10, 3600, SOURCE)
PROMPT, COMPLETION = 1200, 40  # what every answer costs
REFUSE = "refuse"  # a typed line starting with this is refused for the token limit


class Service(LLMService):
    def __init__(self, *, voice: str, on_state: Any):
        super().__init__()
        self.voice = voice
        self._on_state = on_state
        self.seeded = asyncio.Event()

    def can_generate_metrics(self) -> bool:
        return True  # as a live service does: its usage reaches the pipeline as a MetricsFrame

    async def process_frame(self, frame: Any, direction: Any) -> None:
        await super().process_frame(frame, direction)
        if isinstance(frame, LLMContextFrame):
            return  # a live session holds its own context: the opening context only seeds it
        await self.push_frame(frame, direction)
        if isinstance(frame, StartFrame):
            self._on_state("connecting", None)
            self._on_state("ready", None)
            self.seeded.set()
        elif isinstance(frame, InputTextRawFrame):
            await self._answer(frame.text)

    async def _answer(self, text: str) -> None:
        if text.startswith(REFUSE):
            await self.push_frame(ErrorFrame(error="429 over the fake tokens limit, retry in 12s"))
            return
        await self.push_frame(TTSStartedFrame())
        await self.push_frame(TTSTextFrame(text=f"Heard: {text}", text_type="sentence"))
        await self.start_llm_usage_metrics(
            LLMTokenUsage(prompt_tokens=PROMPT, completion_tokens=COMPLETION, total_tokens=PROMPT + COMPLETION)
        )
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

    def service(self, *, key: str, model: str, voice: str, instruction: str, tools: Any, trigger: int | None, vocabulary: list[str], on_state: Any) -> Any:
        service = Service(voice=voice, on_state=on_state)
        service.vocabulary = vocabulary
        return service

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
