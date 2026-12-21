"""One call: the voice pipeline around Gemini Live, and its frames turned into events.

- Call: one call, text or audio; say, tell, anchor, apply, close.
- Tap: the observer that turns the pipeline's frames into journal events, each once.
- deed: the wrapper every tool handler runs inside: deed.start, the handler, deed.end.
- Reply: waits until the voice's reply to a typed line has ended and no deed runs (ask).
- window_slid, quota_words: the two judgements a call makes on what the service reports.
- session_check: one Live session opens and closes (`citadel check`).

Pipecat 1.19.0 is pinned; `Live` hooks four private methods of its Gemini Live service, named there.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from loguru import logger
from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    ErrorFrame,
    Frame,
    InputTextRawFrame,
    InterruptionFrame,
    LLMMessagesAppendFrame,
    LLMRunFrame,
    LLMThoughtTextFrame,
    MetricsFrame,
    TranscriptionFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    TTSTextFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.metrics.metrics import LLMUsageMetricsData
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.google.gemini_live.llm import ContextWindowCompressionParams, GeminiLiveLLMService
from pipecat.workers.runner import WorkerRunner

from citadel import key

HERE = Path(__file__).parent
MODEL = "models/gemini-4-live"
VOICE = "Charon"
MODELS = ["models/gemini-4-live", "models/gemini-live-1"]
VOICES = ["Charon", "Puck", "Kore", "Fenrir", "Aoede", "Leda", "Orus", "Zephyr"]
QUOTA = "Google's free limit is used up: "
TOLD = "[citadel] "  # voice.md: a message starting so comes from the command center, not from him
NEAR = 0.9  # a window this share of the trigger or more may slide
SLIDE = 0.8  # the window slid when a turn's prompt tokens fall to this share of the turn before or less
DOWN, UP = FrameDirection.DOWNSTREAM, FrameDirection.UPSTREAM


def env_int(name: str, default: int | None) -> int | None:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


def quota_words(text: str) -> bool:
    """Whether an error from Google says the free limit is used up."""
    low = text.lower()
    return "resource_exhausted" in low or "429" in low or "quota" in low


TRIGGER = 104857  # Google's default: the window slides at 80% of the model's 131,072 tokens


def window_slid(before: int | None, now: int, trigger: int = TRIGGER) -> bool:
    """Whether the model's window slid between two turns: it fell by a fifth or more from near the trigger.
    A turn with tool calls reports the sum of its passes, so a fall far below the trigger is no slide."""
    return bool(before) and before >= trigger * NEAR and now <= before * SLIDE


class Tap(BaseObserver):
    """Frames become events. Every frame is seen once per hop (and some are pushed both ways), so each
    event comes from one (role, frame type, direction) row below; `roles` maps processors to role names."""

    def __init__(self, journal: Any, call: str, mode: str, on_fatal: Callable[[str], None] | None = None):
        super().__init__()
        self.journal, self.call, self.mode = journal, call, mode
        self.roles: dict[Any, str] = {}
        self.on_fatal = on_fatal or (lambda reason: None)
        self.turn = 0
        self.user: str | None = None  # the open utterance's words, None when none is open
        self.voice: str | None = None  # the open voice turn's words
        self._seen: deque[int] = deque(maxlen=256)
        if mode == "audio":  # the voice is heard when the transport plays it
            opening: Callable[[Any], None] = self._voice_turn
            speaking = {("out", BotStartedSpeakingFrame, DOWN): True, ("out", BotStoppedSpeakingFrame, DOWN): False}
        else:  # no transport: the service's own start and stop of a reply
            opening = lambda frame: (self._voice_turn(frame), self._speaking(True))  # noqa: E731
            speaking = {("llm", TTSStoppedFrame, DOWN): False}
        self._rows: dict[tuple[str, type, FrameDirection], Callable[[Any], None]] = {
            ("llm", TranscriptionFrame, UP): self._user_words,
            ("llm", TTSStartedFrame, DOWN): opening,
            ("llm", TTSTextFrame, DOWN): self._voice_words,
            **{row: (lambda frame, on=on: self._speaking(on)) for row, on in speaking.items()},
            ("llm", InterruptionFrame, DOWN): self._interrupt,
            ("llm", LLMThoughtTextFrame, DOWN): self._thought,
            ("llm", MetricsFrame, DOWN): self._usage,
            ("vad", VADUserStartedSpeakingFrame, DOWN): lambda frame: self._append("user.speaking", on=True),
            ("vad", VADUserStoppedSpeakingFrame, DOWN): lambda frame: self._append("user.speaking", on=False),
        }

    async def on_push_frame(self, data: FramePushed) -> None:
        self.frame(self.roles.get(data.source), data.frame, data.direction)

    def frame(self, role: str | None, frame: Frame, direction: FrameDirection) -> None:
        if isinstance(frame, ErrorFrame):  # passed along by every processor on its way up: once, by id
            if frame.id not in self._seen:
                self._seen.append(frame.id)
                self._error(frame)
            return
        row = self._rows.get((role, type(frame), direction))
        if row:
            row(frame)

    def typed(self, text: str) -> None:
        self._user_final()
        self.turn += 1
        self._append("user.typed", turn=self.turn, text=text)

    def _append(self, kind: str, **fields: Any) -> None:
        self.journal.append(kind, call=self.call, **fields)

    def _user_words(self, frame: TranscriptionFrame) -> None:
        add = frame.text.strip()
        if not add:
            return
        if self.user is None:
            self.turn += 1
            self.user = ""
        self.user = f"{self.user} {add}" if self.user else add
        self._append("user.words", turn=self.turn, text=self.user, add=add, final=False)

    def _user_final(self) -> None:
        if self.user is not None:
            self._append("user.words", turn=self.turn, text=self.user, add="", final=True)
            self.user = None

    def _voice_turn(self, frame: Frame) -> None:
        self._user_final()
        self.turn += 1
        self.voice = ""

    def _voice_words(self, frame: TTSTextFrame) -> None:
        if self.voice is None:
            self._voice_turn(frame)
        self.voice = (self.voice or "") + frame.text
        self._append("voice.words", turn=self.turn, text=self.voice, add=frame.text)

    def _speaking(self, on: bool) -> None:
        self._append("voice.speaking", turn=self.turn, on=on)
        if not on:
            self.voice = None

    def _interrupt(self, frame: InterruptionFrame) -> None:
        if self.voice is not None:  # every start of his speech interrupts; only one during a voice turn cuts the voice off
            self._append("interrupt", turn=self.turn)

    def _thought(self, frame: LLMThoughtTextFrame) -> None:
        self._append("voice.thought", turn=self.turn, text=frame.text)

    def _usage(self, frame: MetricsFrame) -> None:
        for data in frame.data:
            if isinstance(data, LLMUsageMetricsData):
                use = data.value
                self._append(
                    "usage",
                    prompt=use.prompt_tokens,
                    completion=use.completion_tokens,
                    reasoning=use.reasoning_tokens,
                    audio_in=use.input_audio_tokens,
                    audio_out=use.output_audio_tokens,
                    window=use.prompt_tokens,
                )

    def _error(self, frame: ErrorFrame) -> None:
        said = key.redact(str(frame.error))
        quota = quota_words(said)
        self.journal.append("error", where="voice", text=f"{QUOTA}{said}" if quota else said)
        if quota or frame.fatal:
            self.on_fatal("quota" if quota else "error")


async def deed(journal: Any, call: str, n: int, tool: Any, ctx: Any, args: dict, chat: str | None) -> Any:
    """Runs one tool's handler between deed.start and deed.end; returns its Result-like answer's text."""
    journal.append("deed.start", call=call, deed=n, tool=tool.name, args=args, chat=chat)
    began = time.monotonic()
    try:
        result = await tool.handler(ctx, **args)
        ok, text, full = bool(getattr(result, "ok", True)), result.text, result.full
        error = None if ok else text
    except Exception as failure:  # a handler raises nothing by contract; one that does still ends its deed
        logger.exception(f"tool {tool.name} raised")
        ok, full, error = False, None, key.redact(str(failure)) or type(failure).__name__
        text = f"The {tool.name} tool failed: {error}"
    seconds = round(time.monotonic() - began, 3)
    journal.append("deed.end", call=call, deed=n, tool=tool.name, ok=ok, seconds=seconds, result=text, full=full, error=error)
    return text


_finishing: set[asyncio.Task] = set()


async def finish(work: Any) -> Any:
    """Awaits `work` so that cancelling the waiter leaves it running to its end: the owner's interruption
    cancels a tool's waiter, and a send cut off halfway would leave a chat in an unknown state."""
    task = asyncio.ensure_future(work)
    _finishing.add(task)
    task.add_done_callback(_finishing.discard)
    return await asyncio.shield(task)


class Reply:
    """The voice's reply to one typed line: ended when a voice turn has ended after the last deed,
    no deed runs, the voice is silent, and nothing of the call happened for `settle` seconds."""

    def __init__(self, journal: Any, call: str, settle: float = 1.5):
        self.call, self.settle = call, settle
        self.turns: dict[int, str] = {}
        self.deeds: dict[int, dict[str, Any]] = {}
        self.running = 0
        self.speaking = False
        self.ended = False  # a voice turn ended and no deed ended after it
        self.ended_call: str | None = None
        self._loop = asyncio.get_running_loop()
        self._moved = asyncio.Event()
        self._stop = journal.subscribe(self._on)

    def _on(self, event: dict[str, Any]) -> None:
        if event.get("call") != self.call:
            return
        kind = event["kind"]
        if kind == "voice.words":
            self.turns[event["turn"]] = event["text"]
        elif kind == "voice.speaking":
            self.speaking = event["on"]
            self.ended = self.ended or not event["on"]
            if event["on"]:
                self.ended = False
        elif kind == "deed.start":
            self.running += 1
            self.deeds[event["deed"]] = {"tool": event["tool"], "chat": event["chat"], "ok": None, "seconds": None}
            self.ended = False
        elif kind == "deed.end":
            self.running -= 1
            self.deeds.setdefault(event["deed"], {"tool": event["tool"], "chat": None}).update(ok=event["ok"], seconds=event["seconds"])
            self.ended = False
        elif kind == "call.end":
            self.ended_call = event["reason"]
        self._loop.call_soon_threadsafe(self._moved.set)

    def done(self) -> bool:
        return self.ended_call is not None or (self.ended and not self.running and not self.speaking)

    async def wait(self, timeout: float) -> dict[str, Any]:
        """{"spoken", "deeds", "call"} once the reply has ended; raises TimeoutError after `timeout`."""
        try:
            async with asyncio.timeout(timeout):
                while True:
                    self._moved.clear()
                    if self.done():
                        try:
                            await asyncio.wait_for(self._moved.wait(), self.settle)
                            continue  # something moved within the settle time: judge again
                        except TimeoutError:
                            break
                    await self._moved.wait()
        finally:
            self._stop()
        return self.answer()

    def answer(self) -> dict[str, Any]:
        spoken = " ".join(text.strip() for _, text in sorted(self.turns.items()) if text.strip())
        return {"spoken": spoken, "deeds": list(self.deeds.values()), "call": self.call}


class Live(GeminiLiveLLMService):
    """Gemini Live with its session state reported, a quota error final at once, and a reconfigure."""

    def __init__(self, *, on_state: Callable[[str, str | None], None], **kwargs: Any):
        super().__init__(**kwargs)
        self._on_state = on_state
        self.seeded = asyncio.Event()

    async def _connect(self, session_resumption_handle: str | None = None):  # pipecat private
        if not self._session:
            self._on_state("connecting", None)
        await super()._connect(session_resumption_handle)

    async def _handle_session_ready(self, session):  # pipecat private
        await super()._handle_session_ready(session)
        self._on_state("ready", None)
        if self._ready_for_realtime_input:
            self.seeded.set()

    async def _create_initial_response(self, for_reconnect: bool = False):  # pipecat private
        await super()._create_initial_response(for_reconnect)
        if self._ready_for_realtime_input:
            self.seeded.set()

    async def _handle_connection_error(self, error: Exception) -> bool:  # pipecat private
        said = key.redact(str(error))
        if quota_words(said):  # ruling 2: never retried
            self._on_state("lost", said)
            await self.push_error(error_msg=said, exception=error, force_treat_as_permanent=True)
            return False
        again = await super()._handle_connection_error(error)
        self._on_state("reconnecting" if again else "lost", said)
        return again

    async def reconfigure(self, model: str | None, voice: str | None) -> None:
        """A new model or voice takes a new session; the resumption handle carries the conversation."""
        delta = self.Settings()
        if model:
            delta.model = model
        if voice:
            delta.voice = voice
        await self._update_settings(delta)
        await self._reconnect()


def instruction(orders: list[dict[str, Any]]) -> str:
    """The system instruction: voice.md, then the standing orders."""
    text = (HERE / "voice.md").read_text(encoding="utf-8")
    if orders:
        text += "\n\n# Standing orders, his words, binding\n\n" + "\n".join(f"[{o['n']}] {o['text']}" for o in orders)
    return text


_ids: dict[str, int] = {}  # the second's id -> calls opened in it


def _call_id() -> str:
    """c-YYYYmmdd-HHMMSS, with -2, -3 … for another call opened within the same second."""
    base = "c-" + time.strftime("%Y%m%d-%H%M%S")
    n = _ids[base] = _ids.get(base, 0) + 1
    if len(_ids) > 64:
        _ids.clear()
        _ids[base] = n
    return base if n == 1 else f"{base}-{n}"


class Call:
    """One call. `engine` holds journal, ledger, fleet, chats, key, settings ({"model", "voice"}),
    pointed, and on_call_closed(call)."""

    def __init__(self, engine: Any, mode: str):
        self.engine, self.mode = engine, mode
        self.id = _call_id()
        self.model, self.voice = engine.settings["model"], engine.settings["voice"]
        self.closed = False
        self.deeds = 0
        self.running = 0
        self.voice_on = self.user_on = False
        self.window: int | None = None
        self.slid = False
        self.idle_seconds = env_int("CITADEL_TEXT_IDLE", 120)
        self._idle: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()
        self.tap = Tap(engine.journal, self.id, mode, on_fatal=self._fatal)

    @classmethod
    async def open_text(cls, engine: Any) -> Call:
        call = cls(engine, "text")
        await call._open(None)
        return call

    @classmethod
    async def open_audio(cls, engine: Any, connection: Any) -> Call:
        call = cls(engine, "audio")
        await call._open(connection)
        return call

    # -- opening -----------------------------------------------------------------------------------

    def _wake(self) -> str:
        rows = list(self.engine.fleet.rows().values())
        return TOLD + self.engine.ledger.wake(rows, env_int("CITADEL_WAKE_CHARS", 24000))

    def _tools(self) -> ToolsSchema:
        from citadel import tools

        schemas = []
        for tool in tools.TOOLS:
            params = tool.parameters or {}
            schemas.append(
                FunctionSchema(
                    name=tool.name,
                    description=tool.description,
                    properties=params.get("properties", {}),
                    required=params.get("required", []),
                )
            )
            # Blocking: declared to keep talking while a tool runs, the model called the tool again and answered twice.
            self.llm.register_function(tool.name, self._runner_of(tool))
        return ToolsSchema(standard_tools=schemas)

    def _runner_of(self, tool: Any) -> Callable[[Any], Any]:
        async def run(params: Any) -> None:
            args = dict(params.arguments or {})
            self.deeds += 1
            n, ctx = self.deeds, self._ctx()
            work = asyncio.ensure_future(self._deed(n, tool, ctx, args))
            try:
                text = await finish(work)
            except asyncio.CancelledError:
                # His interruption settled the call as cancelled for the model, yet the deed runs to its end:
                # the model hears how it ended, so a send that went out is not sent again.
                work.add_done_callback(lambda done: self._told_after_cut(tool.name, done))
                raise
            await params.result_callback(text)

        return run

    async def _deed(self, n: int, tool: Any, ctx: Any, args: dict) -> Any:
        return await deed(self.engine.journal, self.id, n, tool, ctx, args, await self._chat_of(tool.name, ctx, args))

    def _told_after_cut(self, name: str, done: asyncio.Future) -> None:
        if not self.closed and not done.cancelled() and done.exception() is None:
            self._spawn(self.tell(f"The {name} call his interruption cut off ran to its end: {done.result()}"))

    def _ctx(self) -> Any:
        from citadel import tools

        e = self.engine
        return tools.Ctx(chats=e.chats, fleet=e.fleet, ledger=e.ledger, journal=e.journal, call=self.id, pointed=lambda: e.pointed)

    async def _chat_of(self, name: str, ctx: Any, args: dict) -> str | None:
        """The chat a deed is about, for deed.start: the same resolve the tool runs (its one fresh listing
        included, so the tool finds the row it lists), or None; a note without a chat is on no chat."""
        from citadel import tools

        if "chat" not in args or (name == "note" and not args["chat"]):
            return None
        try:
            return await tools.resolve(ctx, str(args["chat"] or ""))
        except Exception:
            return None

    async def _open(self, connection: Any) -> None:
        journal = self.engine.journal
        journal.append("call.start", call=self.id, mode=self.mode, model=self.model, voice=self.voice)
        try:
            await self._start(connection)
        except BaseException:
            if not hasattr(self, "_run"):  # it failed before running: close cannot end it, so the call ends here
                self.closed = True
                if hasattr(self, "_unsubscribe"):
                    self._unsubscribe()
                journal.append("call.end", call=self.id, reason="could not open")
            raise

    async def _start(self, connection: Any) -> None:
        e, journal = self.engine, self.engine.journal
        e.fleet.snapshot()
        wake = self._wake()
        trigger = env_int("CITADEL_WINDOW_TOKENS", None)
        self.trigger = trigger or TRIGGER
        settings = GeminiLiveLLMService.Settings(
            model=self.model,
            voice=self.voice,
            context_window_compression=ContextWindowCompressionParams(enabled=True, trigger_tokens=trigger),
        )
        thinking = os.environ.get("CITADEL_THINKING", "").strip()
        if thinking:
            settings.thinking = {"thinking_level": thinking}
        self.llm = Live(
            api_key=e.key,
            system_instruction=instruction(e.ledger.state["orders"]),
            settings=settings,
            inference_on_context_initialization=False,
            on_state=self._state,
        )
        self.llm._tools_from_init = self._tools()  # registered on the service: the session starts with them, no reconnect
        context = LLMContext(messages=[{"role": "user", "content": wake}])
        pair = LLMContextAggregatorPair(context)
        self.tap.roles[self.llm] = "llm"
        if connection is None:
            stages = [pair.user(), self.llm, pair.assistant()]
        else:
            from pipecat.transports.base_transport import TransportParams
            from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport

            transport = SmallWebRTCTransport(
                webrtc_connection=connection,
                params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
            )
            vad = VADProcessor(vad_analyzer=SileroVADAnalyzer())
            self.tap.roles[transport.output()] = "out"
            self.tap.roles[vad] = "vad"
            stages = [transport.input(), vad, pair.user(), self.llm, transport.output(), pair.assistant()]

            @transport.event_handler("on_client_disconnected")
            async def gone(transport: Any, client: Any) -> None:
                self._spawn(self.close("disconnected"))

        self.worker = PipelineWorker(
            Pipeline(stages),
            params=PipelineParams(enable_metrics=True, enable_usage_metrics=True),
            observers=[self.tap],
            enable_rtvi=connection is not None,  # the page's client waits for RTVI's bot-ready
            idle_timeout_secs=None,
        )
        self._unsubscribe = journal.subscribe(self._on_event)
        journal.append("memory.anchor", call=self.id, reason="start", chars=len(wake), window=None)
        self.runner = WorkerRunner(handle_sigint=False)
        self._run = asyncio.ensure_future(self.runner.run(self.worker))
        self._run.add_done_callback(lambda task: self._spawn(self.close("ended")))
        await self.worker.queue_frames([LLMRunFrame()])
        if connection is None:
            try:
                await asyncio.wait_for(self.llm.seeded.wait(), 30)
            except TimeoutError:
                await self.close("no session")
                raise RuntimeError("the Gemini Live session did not open within 30 seconds; see engine.log") from None
            self._touch()

    def _state(self, state: str, detail: str | None) -> None:
        if not self.closed:
            self.engine.journal.append("session.state", call=self.id, state=state, detail=detail)

    def _fatal(self, reason: str) -> None:
        self._spawn(self.close(reason))

    def _spawn(self, coroutine: Any) -> None:
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # -- what the call watches -----------------------------------------------------------------------

    def _on_event(self, event: dict[str, Any]) -> None:
        if event.get("call") != self.id:
            return
        kind = event["kind"]
        if kind == "usage":
            self.slid = self.slid or window_slid(self.window, event["window"], self.trigger)
            self.window = event["window"]
        elif kind == "deed.start":
            self.running += 1
        elif kind == "deed.end":
            self.running -= 1
        elif kind == "voice.speaking":
            self.voice_on = event["on"]
        elif kind == "user.speaking":
            self.user_on = event["on"]
        if self.slid and not (self.running or self.voice_on or self.user_on or self.closed):
            self.slid = False
            self._spawn(self.anchor("window"))

    def _touch(self) -> None:
        """A text call closes itself after CITADEL_TEXT_IDLE seconds without input."""
        if self.mode != "text":
            return
        if self._idle:
            self._idle.cancel()

        async def idle() -> None:
            await asyncio.sleep(self.idle_seconds)
            while self.running or self.voice_on:  # a deed or a reply still under way is no silence
                await asyncio.sleep(1)
            await self.close("idle")

        self._idle = asyncio.ensure_future(idle())

    # -- what the engine does with it ------------------------------------------------------------------

    async def say(self, text: str) -> None:
        """A typed line enters the call as his turn, and the voice answers it."""
        self._touch()
        self.tap.typed(text)
        await self.worker.queue_frames([InputTextRawFrame(text=text)])

    async def tell(self, text: str) -> None:
        """News the voice passes on at its next idle moment."""
        self._touch()
        await self.worker.queue_frames([LLMMessagesAppendFrame(messages=[{"role": "user", "content": TOLD + text}], run_llm=True)])

    async def anchor(self, reason: str = "manual") -> None:
        """A fresh wake, given as context the model reads without answering."""
        if self.closed:
            return
        wake = self._wake()
        await self.worker.queue_frames([LLMMessagesAppendFrame(messages=[{"role": "user", "content": wake}], run_llm=False)])
        self.engine.journal.append("memory.anchor", call=self.id, reason=reason, chars=len(wake), window=self.window)

    async def apply(self, model: str | None = None, voice: str | None = None) -> None:
        """Another model or voice on the open call."""
        await self.llm.reconfigure(model, voice)
        self.model, self.voice = model or self.model, voice or self.voice

    async def close(self, reason: str) -> None:
        if self.closed:
            return
        self.closed = True
        if self._idle and self._idle is not asyncio.current_task():
            self._idle.cancel()
        if not self._run.done():
            with contextlib.suppress(Exception):
                await self.worker.cancel()
                await asyncio.wait_for(asyncio.shield(self._run), 10)
        self.tap._user_final()
        self._unsubscribe()
        self.engine.journal.append("call.end", call=self.id, reason=reason)
        self.engine.on_call_closed(self)


async def session_check(api_key: str, model: str) -> None:
    """Opens one Live session and closes it; raises what Google answered."""
    from google import genai
    from google.genai.types import LiveConnectConfig, Modality
    from pipecat.services.google.utils import gemini_api_http_options

    client = genai.Client(api_key=api_key, http_options=gemini_api_http_options(None))
    async with client.aio.live.connect(model=model, config=LiveConnectConfig(response_modalities=[Modality.AUDIO])):
        pass
