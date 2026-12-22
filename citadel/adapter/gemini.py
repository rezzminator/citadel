"""Google's Gemini Live as Citadel's voice: the only file that imports its Pipecat service.

Pipecat 1.19.0 is pinned; `Live` hooks four private methods of its Gemini Live service, named there.
Models, limits and voices as Google's pages state them; limits from Google's rate-limit page
(ai.google.dev/gemini-api/docs/rate-limits), read 2026-12-21.
"""

from __future__ import annotations

import asyncio
import json
import os
import io
import re
import wave
from collections.abc import Callable
from typing import Any

from google.genai.types import AudioTranscriptionConfig, Blob
from loguru import logger
from pipecat.frames.frames import TTSAudioRawFrame, TTSStartedFrame
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.async_tool_llm_extension import AsyncToolLLMExtension
from pipecat.services.google.gemini_live.llm import ContextWindowCompressionParams, GeminiLiveLLMService, GeminiVADParams

from citadel import babble, key
from citadel.adapter import Adapter, Limit, Model, Refusal, Voice

SOURCE = "Google's rate-limit page, read 2026-12-21"
TOKENS = Limit("tokens-minute", "tokens a minute", "tokens", 65000, 60, SOURCE)
CONTEXT = 131072
TRIGGER = 104857  # Google's default: the window slides at 80% of the context
TEXT_MODEL = "models/gemini-3.5-flash-lite"  # the cheapest model on the free tier that answers a JSON schema (client.models.list(), 2026-12-21); CITADEL_COMPACT_MODEL overrides
TEXT_PASSING = (429, 500, 503)  # answers a wait cures
TEXT_WAITS = (20.0, 40.0, 60.0)  # seconds, when the error names none
TEXT_GIVE_UP = 300.0  # seconds of waiting in all

# Google counts "requests"; one session opened is read as one request.
# shortcut: Google does not say whether a request is a session or a turn; sessions is the lenient reading, switch to turns if a refusal shows it.
MODELS = (
    Model("models/gemini-4-live", "Gemini 4 Live", CONTEXT, TRIGGER, (TOKENS,)),
    Model(
        "models/gemini-live-1",
        "Gemini Live 1",
        CONTEXT,
        TRIGGER,
        (
            TOKENS,
            Limit("sessions-minute", "sessions a minute", "sessions", 5, 60, SOURCE),
            Limit("sessions-day", "sessions a day", "sessions", 20, 86400, SOURCE),
        ),
    ),
)

# The 30 prebuilt studio voices and Google's one word for each, from its speech page
# (aistudio.google.com/docs/speech-generation#voices), read 2026-12-21. Live also takes an extended
# library of 2,000+ voices that the page names none of.
VOICES = tuple(
    Voice(name, word)
    for name, word in (
        ("Zephyr", "bright"),
        ("Puck", "upbeat"),
        ("Charon", "informative"),
        ("Kore", "firm"),
        ("Fenrir", "excitable"),
        ("Leda", "youthful"),
        ("Orus", "firm"),
        ("Aoede", "breezy"),
        ("Callirrhoe", "easy-going"),
        ("Autonoe", "bright"),
        ("Enceladus", "breathy"),
        ("Iapetus", "clear"),
        ("Umbriel", "easy-going"),
        ("Algieba", "smooth"),
        ("Despina", "smooth"),
        ("Erinome", "clear"),
        ("Algenib", "gravelly"),
        ("Rasalgethi", "informative"),
        ("Laomedeia", "upbeat"),
        ("Achernar", "soft"),
        ("Alnilam", "firm"),
        ("Schedar", "even"),
        ("Gacrux", "mature"),
        ("Pulcherrima", "forward"),
        ("Achird", "friendly"),
        ("Zubenelgenubi", "casual"),
        ("Vindemiatrix", "gentle"),
        ("Sadachbia", "lively"),
        ("Sadaltager", "knowledgeable"),
        ("Sulafat", "warm"),
    )
)

_RETRY = (
    re.compile(r"retry in\s+([\d.]+)\s*s", re.I),
    re.compile(r"retry_?delay\W+([\d.]+)\s*s", re.I),
)


SAMPLE_SECONDS = 30
SAMPLE_RATE = 24000  # Gemini Live's audio out, when a chunk's mime type names no rate
SAMPLE_INSTRUCTION = "Read the user's line aloud exactly as written. Say nothing else."


def wav_bytes(pcm: bytes, rate: int) -> bytes:
    """A WAV file (RIFF, PCM16 mono) around raw little-endian 16-bit samples."""
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(pcm)
    return out.getvalue()


PREROLL = 1.0  # seconds from before his voice was noticed that go with his turn: a quiet one is noticed late
STILL_HERE = 30.0  # seconds between two signs of life: Google closes a session that is sent nothing for two minutes
RESUME_WAIT = 3.0  # seconds Google keeps a dropped session bound before a resume is accepted


class Live(GeminiLiveLLMService):
    """Gemini Live with its session state reported and a refusal final at once."""

    def __init__(self, *, on_state: Callable[[str, str | None], None], on_expired: Callable[[], None], refusal: Callable[[str], Any], vocabulary: list[str], handle: str | None = None, **kwargs: Any):
        super().__init__(**kwargs)
        # pipecat tells a model with a non-blocking tool that every late result "is owed to the user", which made the voice
        # talk on unasked; voice.md alone says when it speaks.
        self._settings.extensions = [one for one in self._settings.extensions if not isinstance(one, AsyncToolLLMExtension)]
        self._sort_extensions()  # pipecat private
        self._session_resumption_handle = handle  # pipecat private: start() connects without one, so _connect takes it from here
        self._vocabulary = vocabulary
        self._on_state, self._on_expired, self._refusal = on_state, on_expired, refusal
        self.resting = False  # no session is wanted: nothing connects until Gemini.resume
        self.seeded = asyncio.Event()
        self.on_babble: Callable[[str, float], None] = lambda cut, seconds: None
        self._scripts: set[str] = set()
        self._spoken = babble.Turn(self._scripts)

    async def push_frame(self, frame: Any, direction: FrameDirection = FrameDirection.DOWNSTREAM) -> None:
        if isinstance(frame, TTSStartedFrame):
            self._spoken = babble.Turn(self._scripts)
        elif isinstance(frame, TTSAudioRawFrame):
            self._spoken.seconds += len(frame.audio) / 2 / frame.sample_rate
        await super().push_frame(frame, direction)

    async def _push_output_transcription_text_frames(self, text: str):  # pipecat private: the one way the voice's words leave the service
        kept, cut = self._spoken.words(text)
        if cut:
            self.on_babble(cut, self._spoken.seconds)
        if kept:
            await super()._push_output_transcription_text_frames(kept)

    async def _connect(self, session_resumption_handle: str | None = None):  # pipecat private
        if self.resting:
            return
        if not self._session:
            self._on_state("connecting", None)
        await super()._connect(session_resumption_handle or self._session_resumption_handle)

    async def _connection_task_handler(self, config):  # pipecat private: it hardcodes AudioTranscriptionConfig() on connect
        if self._vocabulary:
            config.input_audio_transcription = AudioTranscriptionConfig(custom_vocabulary=self._vocabulary)
        awake = asyncio.create_task(self._stay())
        try:
            await super()._connection_task_handler(config)
        finally:
            awake.cancel()

    async def _stay(self) -> None:
        """Keeps the session open while nobody speaks: his sound is sent only within his turns, and pipecat gives up at the
        third closing in a row, after some six minutes of silence. Google drops what comes between turns unheard."""
        while True:
            await asyncio.sleep(STILL_HERE)
            if self._session and self._ready_for_realtime_input and not (self._user_is_speaking or self.resting):
                try:
                    await self._session.send_realtime_input(audio=Blob(data=bytes(640), mime_type="audio/pcm;rate=16000"))
                except Exception as error:  # the connection's own loop sees the same closing and reconnects
                    logger.warning(f"the session took no sign of life: {key.redact(str(error))}")

    async def _handle_session_ready(self, session):  # pipecat private
        await super()._handle_session_ready(session)
        self._on_state("ready", None)
        if self._ready_for_realtime_input:
            self.seeded.set()

    async def _create_initial_response(self, for_reconnect: bool = False):  # pipecat private
        await super()._create_initial_response(for_reconnect)
        if self._ready_for_realtime_input:
            self.seeded.set()

    async def _handle_server_message(self, message):  # pipecat private
        reason = getattr(message.server_content, "turn_complete_reason", None)
        if reason:  # a turn ended early, such as MALFORMED_FUNCTION_CALL; the call asks again when nothing came of it
            logger.warning(f"the turn ended early: {reason}")
        await super()._handle_server_message(message)

    async def _handle_connection_error(self, error: Exception) -> bool:  # pipecat private
        said = key.redact(str(error))
        if self._refusal(said):  # a refusal is never retried
            self._on_state("lost", said)
            await self.push_error(error_msg=said, exception=error, force_treat_as_permanent=True)
            return False
        # Two refusals of the handle, which pipecat would send again until the third ends the call: "not found" (one
        # it never issued gets no more; an old one "not found or expired"), and "already connected", since Google keeps a session it dropped (1006) bound a few seconds. The
        # call then starts a fresh session from its conversation.
        held = "already connected to an existing client" in said
        if self._session_resumption_handle and (held or "session not found" in said):
            self._session_resumption_handle = None
            self._on_state("reconnecting", said)
            if held:
                await asyncio.sleep(RESUME_WAIT)
            self._on_expired()
            return False
        again = await super()._handle_connection_error(error)
        self._on_state("reconnecting" if again else "lost", said)
        return again


class Gemini(Adapter):
    name = "gemini"
    label = "Gemini Live"
    provider = "Google"
    key_env = "GEMINI_API_KEY"
    models = MODELS
    voices = VOICES
    model = "models/gemini-4-live"
    voice = "Charon"

    def service(self, *, key: str, model: str, voice: str, instruction: str, tools: Any, trigger: int | None, vocabulary: list[str], on_state: Any, on_expired: Any, handle: str | None = None) -> Any:
        settings = GeminiLiveLLMService.Settings(
            model=model,
            voice=voice,
            context_window_compression=ContextWindowCompressionParams(enabled=True, trigger_tokens=trigger),
            vad=GeminiVADParams(disabled=True),  # the call's own detector starts and ends his turns (citadel/hearing.py)
        )
        thinking = os.environ.get("CITADEL_THINKING", "").strip()
        if thinking:
            settings.thinking = {"thinking_level": thinking}
        return Live(
            api_key=key,
            system_instruction=instruction,
            settings=settings,
            user_audio_preroll_secs=PREROLL,
            tools=tools,
            inference_on_context_initialization=False,
            on_state=on_state,
            on_expired=on_expired,
            refusal=self.refusal,
            vocabulary=vocabulary,
            handle=handle,
        )

    def handle(self, service: Any) -> str | None:
        return service._session_resumption_handle  # pipecat private: kept fresh from each session_resumption_update

    async def rest(self, service: Any) -> None:
        service.resting = True
        service.seeded.clear()
        if service._session or service._connection_task:  # pipecat private
            await service._disconnect()  # pipecat private

    async def resume(self, service: Any, instruction: str, handle: str | None) -> None:
        service.resting = False
        service.seeded.clear()
        await service._update_settings(service.Settings(system_instruction=instruction))  # pipecat private
        service._sent_system_instruction = instruction  # pipecat private: the reconnect below sends it
        service._session_resumption_handle = handle  # pipecat private: with one the server restores the conversation, without one the context seeds it
        await service._reconnect()  # pipecat private
        if service._context:  # pipecat private: none has reached a session switched right after it opened, which has no tool call to forget
            await service._process_completed_function_calls(send_new_results=False)  # pipecat private: the disconnect forgot which tool calls were answered

    async def inform(self, service: Any, text: str) -> bool:
        if not service.seeded.is_set() or not service._session:  # pipecat private
            return False
        try:
            await service._session.send_client_content(turns={"role": "user", "parts": [{"text": text}]}, turn_complete=False)
        except Exception as error:  # the socket is going: its own loss is reported by the session, and the caller gives the text again
            logger.warning(f"the session did not take the context: {key.redact(str(error))}")
            return False
        return True

    async def reconfigure(self, service: Any, model: str | None, voice: str | None) -> None:
        """A new model or voice takes a new session, seeded from the pipeline's context: Google's session pages
        do not say a resumed session takes a changed speech_config voice, so no resumption handle is sent."""
        delta = service.Settings()
        if model:
            delta.model = model
        if voice:
            delta.voice = voice
        await service._update_settings(delta)  # pipecat private
        await self.resume(service, service._sent_system_instruction, None)  # pipecat private: the instruction the session already runs on

    def refusal(self, text: str) -> Refusal | None:
        low = text.lower()
        if not ("resource_exhausted" in low or re.search(r"\b429\b", low) or "quota" in low):
            return None
        if "token" in low:
            limit: str | None = "tokens-minute"
        elif "request" in low and re.search(r"per[ _]?day", low):  # "per day", "PerDay", "per_model_per_day"
            limit = "sessions-day"
        elif "request" in low:
            limit = "sessions-minute"
        else:
            limit = None
        retry = next((float(found.group(1)) for pattern in _RETRY if (found := pattern.search(text))), None)
        return Refusal(limit, retry)

    async def check(self, key: str, model: str) -> None:
        from google import genai
        from google.genai.types import LiveConnectConfig, Modality
        from pipecat.services.google.utils import gemini_api_http_options

        client = genai.Client(api_key=key, http_options=gemini_api_http_options(None))
        async with client.aio.live.connect(model=model, config=LiveConnectConfig(response_modalities=[Modality.AUDIO])):
            pass

    async def sample(self, *, key: str, model: str, voice: str, text: str) -> bytes:
        from google import genai
        from google.genai.types import (
            Content,
            LiveConnectConfig,
            Modality,
            Part,
            PrebuiltVoiceConfig,
            SpeechConfig,
            VoiceConfig,
        )
        from pipecat.services.google.utils import gemini_api_http_options

        config = LiveConnectConfig(
            response_modalities=[Modality.AUDIO],
            speech_config=SpeechConfig(voice_config=VoiceConfig(prebuilt_voice_config=PrebuiltVoiceConfig(voice_name=voice))),
            system_instruction=SAMPLE_INSTRUCTION,
        )
        client = genai.Client(api_key=key, http_options=gemini_api_http_options(None))
        pcm, rate = bytearray(), SAMPLE_RATE
        async with asyncio.timeout(SAMPLE_SECONDS):
            async with client.aio.live.connect(model=model, config=config) as session:
                await session.send_client_content(turns=Content(role="user", parts=[Part(text=text)]), turn_complete=True)
                done = False
                while not done:
                    async for message in session.receive():
                        content = message.server_content
                        if not content:
                            continue
                        for part in (content.model_turn.parts or []) if content.model_turn else []:
                            blob = part.inline_data
                            if blob and blob.data:
                                pcm += blob.data
                                found = re.search(r"rate=(\d+)", blob.mime_type or "")
                                rate = int(found.group(1)) if found else rate
                        if content.turn_complete:
                            done = True
                            break
                    else:
                        done = True  # the session ended without a turn_complete
        if not pcm:
            raise RuntimeError(f"{self.label} sent no audio for voice {voice}")
        return wav_bytes(bytes(pcm), rate)

    async def text(self, key: str, system: str, user: str, schema: dict[str, Any], think: str | None = None) -> dict[str, Any]:
        from google import genai
        from google.genai.types import GenerateContentConfig

        client = genai.Client(api_key=key)
        config = GenerateContentConfig(
            system_instruction=system, response_mime_type="application/json", response_json_schema=schema, temperature=0.2,
            thinking_config={"thinking_level": think} if think else None,
        )
        model = os.environ.get("CITADEL_COMPACT_MODEL") or TEXT_MODEL
        waited, tries = 0.0, 0
        while True:
            try:
                answer = await client.aio.models.generate_content(model=model, contents=user, config=config)
                break
            except Exception as error:
                if getattr(error, "code", None) not in TEXT_PASSING:
                    raise
                said = str(error)
                named = next((float(found.group(1)) for pattern in _RETRY if (found := pattern.search(said))), None)
                delay = TEXT_WAITS[min(tries, len(TEXT_WAITS) - 1)] if named is None else named
                if waited + delay > TEXT_GIVE_UP:
                    raise
                logger.info(f"{model} answered {error.code}; asked again in {delay:g} s")
                await asyncio.sleep(delay)
                waited, tries = waited + delay, tries + 1
        try:
            found = json.loads(answer.text or "")
        except ValueError as error:
            raise RuntimeError(f"{model} did not answer JSON: {(answer.text or '')[:200]!r}") from error
        if not isinstance(found, dict):
            raise RuntimeError(f"{model} answered {type(found).__name__}, not an object")
        return found
