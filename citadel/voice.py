"""One call: the voice pipeline around the adapter's service, and its frames turned into events.

- Call: one call, text or audio, on one lane at a time; say, tell, anchor, map_give, apply, move (to another lane), close;
  an audio call can sleep (muted: no session, the ear alone listens) and wake as a new call on the same line.
  It compacts its lane's memory and starts the session afresh when the window passes CITADEL_COMPACT_AT.
- Gate: drops what the voice says after it called `stop_talking`, until he speaks.
- Tap: the observer that turns the pipeline's frames into journal events, each once.
- deed: the wrapper every tool handler runs inside: deed.start, the handler, deed.end.
- Reply: waits until the voice's reply to a typed line has ended and no deed runs (ask).
- window_slid: the judgement a call makes on the prompt tokens the service reports.
- quota_said: the words that open an error the provider gave for its limit.

Nothing here names a provider: the call takes its service, models and limits from the engine's adapter.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from loguru import logger
from pipecat.adapters.llm.schemas.function_schema import FunctionSchema
from pipecat.adapters.llm.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    ErrorFrame,
    Frame,
    FunctionCallResultProperties,
    InputTextRawFrame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMMessagesAppendFrame,
    LLMRunFrame,
    LLMThoughtTextFrame,
    MetricsFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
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
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.workers.runner import WorkerRunner

from citadel import adapter as adapters
from citadel import babble, faults, key
from citadel.ear import Ear
from citadel.hearing import Listener, Louder, turns
from citadel.ledger import TOLD, history_on
from citadel.state import map_always

HERE = Path(__file__).parent
NEAR = 0.9  # a window this share of the trigger or more may slide
SLIDE = 0.8  # the window slid when a turn's prompt tokens fall to this share of the turn before or less
DOWN, UP = FrameDirection.DOWNSTREAM, FrameDirection.UPSTREAM


def env_int(name: str, default: int | None) -> int | None:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


VOCABULARY_MAX = 100
ROLES = ("gitter", "foreman", "lander", "speccer", "pcm", "documenter", "tracer", "reviewer")
COMPACT_SHARE = 0.7  # CITADEL_COMPACT_AT's default: this share of the model's context
ECHO_WORDS = 5  # a shorter line that repeats the voice may well be his
COMPACT_RUNS = 3  # usage reports in a row at or past the line: one turn's figure spikes after a tool read and falls back
COMPACT_RETRY = 60  # seconds after a failed compaction before the next try
QUIET_WAIT = 30  # seconds a compaction or a switch waits for neither side to speak
SEED_WAIT = 30  # seconds a new session has to take input
ANSWER_SECONDS = 8.0  # seconds after his last word before a voice that began nothing is asked again
UNHEARD_SETTLE = 0.25  # seconds for an interruption or a tool call to show before a silent answer is asked for again
SAY_AGAIN = "Your last answer reached him without sound. Say the same words again, aloud, now; call no tool for it."
MAP_AGAIN = "The fleet changed. Take this in silently; it replaces every earlier map.\n"
STOP, MUTE = "stop_talking", "mute"
BABBLE_SECONDS = 60  # the least time between two sessions started afresh for cut words
SPOKEN = (TTSStartedFrame, TTSAudioRawFrame, TTSTextFrame, TTSStoppedFrame)


def heard_back(line: str, said: str, least: int = ECHO_WORDS) -> bool:
    """Whether a line taken as his is the voice's own words, word for word: `least` or more, in its order."""
    his, its = (" ".join(re.findall(r"[\w']+", text.casefold())) for text in (line, said))
    return len(his.split()) >= least and f" {his} " in f" {its} "


def quota_said(adapter: Any) -> str:
    """The words that open an error the provider gave for its limit."""
    return f"{adapter.provider}'s free limit is used up: "


def window_slid(before: int | None, now: int, trigger: int) -> bool:
    """Whether the model's window slid between two turns: it fell by a fifth or more from near the trigger.
    A turn with tool calls reports the sum of its passes, so a fall far below the trigger is no slide."""
    return bool(before) and before >= trigger * NEAR and now <= before * SLIDE


class Gate(FrameProcessor):
    """Right after the service: while `shut`, nothing the voice says goes further."""

    def __init__(self) -> None:
        super().__init__()
        self.shut = False

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if not (self.shut and direction is DOWN and isinstance(frame, SPOKEN)):
            await self.push_frame(frame, direction)


class Tap(BaseObserver):
    """Frames become events. Every frame is seen once per hop (and some are pushed both ways), so each
    event comes from one (role, frame type, direction) row below; `roles` maps processors to role names.
    `adapter` reads the service's usage and recognises a refusal; words the shut `gate` drops are no event."""

    def __init__(self, journal: Any, call: str, mode: str, adapter: Any, on_fatal: Callable[[str], None] | None = None, gate: Gate | None = None):
        super().__init__()
        self.gate = gate
        self.journal, self.call, self.mode, self.adapter = journal, call, mode, adapter
        self.roles: dict[Any, str] = {}
        self.on_fatal = on_fatal or (lambda reason: None)
        self.on_unsaid: Callable[[int, float], None] = lambda chars, seconds: None
        self._sound, self._chars = 0.0, 0  # seconds of audio and characters of the service's open reply
        self._open = self._cut = False  # whether a reply is open, and whether it is the rest of one he cut off
        self.cuts = 0  # interruptions so far
        self.turn = 0
        self.user: str | None = None  # the open utterance's words, None when none is open
        self.voice: str | None = None  # the open voice turn's words
        self.said = ""  # the last voice turn's words, whole
        self._seen: deque[int] = deque(maxlen=256)
        if mode == "audio":  # the voice is heard when the transport plays it
            opening: Callable[[Any], None] = lambda frame: (self._reply_opens(), self._voice_turn(frame))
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
            **({("llm", TTSAudioRawFrame, DOWN): self._audio, ("llm", LLMFullResponseEndFrame, DOWN): self._reply_ends} if mode == "audio" else {}),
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
        if role == "llm" and isinstance(frame, SPOKEN) and self.gate and self.gate.shut:
            return
        row = self._rows.get((role, type(frame), direction))
        if row:
            row(frame)

    def typed(self, text: str) -> None:
        self._user_final()
        self.asked()
        self.turn += 1
        self._append("user.typed", turn=self.turn, text=text)

    def _append(self, kind: str, **fields: Any) -> None:
        self.journal.append(kind, call=self.call, **fields)

    def silence(self) -> None:
        """Ends the open voice turn where no transport reports its stop."""
        if self.mode != "audio" and self.voice is not None:
            self._speaking(False)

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
            if heard_back(self.user, self.said):
                self._append("user.echo", turn=self.turn, text=self.user)
            else:
                self._append("user.words", turn=self.turn, text=self.user, add="", final=True)
            self.user = None

    def _voice_turn(self, frame: Frame) -> None:
        self._user_final()
        self.turn += 1
        self.voice = ""

    def _reply_opens(self) -> None:
        self._sound, self._chars, self._open = 0.0, 0, True

    def asked(self) -> None:
        """Something new is asked: words still without audio came after the reply before, and are none of the next one's
        (the service opens a reply for them and leaves it open)."""
        if not self._sound:
            self._chars = 0

    def _audio(self, frame: TTSAudioRawFrame) -> None:
        self._sound += len(frame.audio) / 2 / frame.num_channels / frame.sample_rate

    def _reply_ends(self, frame: LLMFullResponseEndFrame) -> None:
        """The service's end of a reply, all its audio in: its words are judged by it. An interruption sends no such
        frame, and what the service still sends of the reply he cut off is judged by nothing."""
        if not self._cut and babble.unsaid(self._chars, self._sound):
            self.on_unsaid(self._chars, self._sound)
        self._sound, self._chars, self._open, self._cut = 0.0, 0, False, False

    def _voice_words(self, frame: TTSTextFrame) -> None:
        if self.voice is None:
            self._voice_turn(frame)
        self.voice = self.said = (self.voice or "") + frame.text
        self._chars += len(frame.text)
        self._append("voice.words", turn=self.turn, text=self.voice, add=frame.text)

    def _speaking(self, on: bool) -> None:
        self._append("voice.speaking", turn=self.turn, on=on)
        if not on:
            self.voice = None

    def _interrupt(self, frame: InterruptionFrame) -> None:
        if self.voice is not None:  # every start of his speech interrupts; only one during a voice turn cuts the voice off
            self._append("interrupt", turn=self.turn)
        self.cuts += 1
        self._cut, self._open = self._cut or self._open, False

    def _thought(self, frame: LLMThoughtTextFrame) -> None:
        self._append("voice.thought", turn=self.turn, text=frame.text)

    def _usage(self, frame: MetricsFrame) -> None:
        for data in frame.data:
            if isinstance(data, LLMUsageMetricsData):
                self._cut = self._cut and self._open  # the service's turn is over: with nothing open, no rest of a cut reply follows
                spent = self.adapter.spent(data.value)
                self._append("usage", **spent, tokens=self.adapter.tokens(spent))

    def _error(self, frame: ErrorFrame) -> None:
        said = key.redact(str(frame.error))
        refusal = self.adapter.refusal(said)
        quota = refusal is not None
        if quota:
            sentence = f"I had to stop: {faults.cause(self.adapter, said)}. Open the call again in a little while."
        elif frame.fatal:
            sentence = f"The call ended: {faults.cause(self.adapter, said)}. Open it again to go on."
        else:
            sentence = f"The voice stumbled: {faults.cause(self.adapter, said)}. I carry on."
        faults.say(self.journal, "voice", sentence, said, **({"refusal": {"limit": refusal.limit, "retry": refusal.retry}} if quota else {}))
        if quota or frame.fatal:
            self.on_fatal("quota" if quota else "error")


async def deed(journal: Any, call: str, n: int, tool: Any, ctx: Any, args: dict, chat: str | None) -> Any:
    """Runs one tool's handler between deed.start and deed.end; returns its Result-like answer's text."""
    journal.append("deed.start", call=call, deed=n, tool=tool.name, args=args, chat=chat)
    began = time.monotonic()
    try:
        result = await tool.handler(ctx, **args)
        ok, text, full = bool(getattr(result, "ok", True)), result.text, result.full
        error = None if ok else getattr(result, "plain", None) or text  # the page's sentence; the voice gets `text`
    except Exception as failure:  # a handler raises nothing by contract; one that does still ends its deed
        logger.exception(f"tool {tool.name} raised")
        ok, full, error = False, None, f"Something went wrong inside the {tool.name} tool."
        text = f"The {tool.name} tool failed: {key.redact(str(failure)) or type(failure).__name__}"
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
            self.ended = event["tool"] == STOP  # silence is the whole reply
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


def instruction(orders: list[dict[str, Any]]) -> str:
    """The system instruction: voice.md, how the tools are reached when they sit behind the search, the standing orders."""
    from citadel import tools

    text = (HERE / "voice.md").read_text(encoding="utf-8")
    if tools.searched():
        text += "\n" + (HERE / "voice_tools.md").read_text(encoding="utf-8").replace("{tools}", "\n".join(f"  - `{tools.signature(tool)}`" for tool in tools.TOOLS))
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
    """One call. `engine` holds journal, ledger, fleet, chats, adapter, key, settings ({"adapter", "model",
    "voice"}), quota (or None), pointed, and on_call_closed(call). The call keeps the adapter it opened with."""

    def __init__(self, engine: Any, mode: str, lane: str = "main"):
        self.engine, self.mode, self.lane = engine, mode, lane
        self._babble: str | None = None  # the lane whose session holds cut words and is due afresh
        self._reseeded = float("-inf")
        self.id = _call_id()
        self.windows: deque[int] = deque(maxlen=COMPACT_RUNS)
        self._folding: asyncio.Task | None = None  # the compaction under way and the swap that follows it
        self._compact_failed = 0.0
        self._maps: dict[str, str | None] = {}  # lane → the fleet map its session holds, None when that is unknown
        self._contexts: dict[str, list] = {}  # lane → its context when the call left it, for a resumed session's later re-seed
        self.adapter = engine.adapter
        self.model, self.voice = engine.settings["model"], engine.settings["voice"]
        self._want, self._applying = self.voice, False  # the voice picked last, and whether a swap to it is under way
        self._model_figures()
        self.closed = False
        self.asleep = False  # muted: its line is open, no session is, and no call is on record
        self.ear: Ear | None = None
        self.listener: Listener | None = None
        self._ended = asyncio.Event()
        self._owed: tuple[int, float] | None = None  # (his turn, when) while no answer to it has begun
        self._user_off = 0.0  # when he last started or stopped speaking
        self._his = 0  # the turn of his latest words
        self._asked_again: int | None = None  # the turn of his for which a silent answer was asked for again
        self._stirred = 0  # counts what makes a silent answer not worth saying again
        self._tooled = False  # a tool ran since he last began to speak or typed
        self.deeds = 0
        self.running = 0
        self.voice_on = self.user_on = False
        self.window: int | None = None
        self.slid = False
        self.idle_seconds = env_int("CITADEL_TEXT_IDLE", 120)
        self._idle: asyncio.Task | None = None
        self._tasks: set[asyncio.Task] = set()
        self.gate = Gate()
        self.spoke = time.time()  # when either side last started or stopped speaking
        self.passing = False  # it holds a chat's words and he has not spoken since: no tool but STOP runs
        self.quiet = False  # he had it silenced and it has not spoken since: news waits
        self.returned = True  # he is back and nothing that waited for him was said yet: the first news is one summary
        self.tap = Tap(engine.journal, self.id, mode, self.adapter, on_fatal=self._fatal, gate=self.gate)
        self.tap.on_unsaid = self._unsaid

    @classmethod
    async def open_text(cls, engine: Any, lane: str = "main") -> Call:
        call = cls(engine, "text", lane)
        await call._open(None)
        return call

    @classmethod
    async def open_audio(cls, engine: Any, connection: Any, lane: str = "main", asleep: bool = False) -> Call:
        call = cls(engine, "audio", lane)
        call.asleep = asleep
        await call._open(connection)
        return call

    # -- opening -----------------------------------------------------------------------------------

    def _wake(self) -> str:
        from citadel import compaction

        closing, self.engine.carry_on = self.engine.carry_on, False  # only the first call after `citadel restart`
        return compaction.wake(self.engine, self.lane, closing=closing)

    async def _wake_fresh(self) -> str:
        """The wake of a lane's session that cannot resume, at once: its memory and the closing turns of its last
        call. When that call ended after the last compaction, the compaction runs beside the talk and the session
        is started afresh from it at a quiet moment."""
        from citadel import compaction
        from citadel import lanes as lane_door

        e = self.engine
        last = lane_door.last_call(e.journal, self.lane, before=self.id)
        if last and last["first_seq"] <= e.memory.view(self.lane)["reset_seq"]:  # he started the lane over since
            last = None
        if last and last["end"] and e.memory.view(self.lane)["compacted_t"] < last["end"]:
            self._fold()
        turns = lane_door.closing_turns(e.journal, self.lane, last) if last else []
        closing, e.carry_on = e.carry_on or bool(turns), False
        return compaction.wake(e, self.lane, closing=closing, turns=turns or None)

    def _tools(self) -> ToolsSchema:
        from citadel import tools

        schemas = []
        for tool in tools.offered():
            params = tool.parameters or {}
            schemas.append(
                FunctionSchema(
                    name=tool.name,
                    description=tool.description,
                    properties=params.get("properties", {}),
                    required=params.get("required", []),
                )
            )
        return ToolsSchema(standard_tools=schemas)

    def _handlers(self) -> None:
        from citadel import tools

        for tool in tools.offered():
            # Blocking: declared to keep talking while a tool runs, the model called the tool again and answered twice
            # (tests/exam.py: an order and a note each saved twice). STOP and MUTE are not: their own cut of the voice would cancel it.
            self.llm.register_function(tool.name, self._runner_of(tool), cancel_on_interruption=tool.name not in (STOP, MUTE))

    def _vocabulary(self) -> list[str]:
        """Names the voice must hear right: live chat names, machine names, then the Professor roles; CITADEL_VOCABULARY=0 sends none."""
        if os.environ.get("CITADEL_VOCABULARY", "").strip() == "0":
            return []
        rows = list(self.engine.fleet.rows().values())
        names = [str(row.get(field, "")).strip() for field in ("name", "machine") for row in rows]
        return list(dict.fromkeys(n for n in [*names, *ROLES] if n))[:VOCABULARY_MAX]

    def _runner_of(self, tool: Any) -> Callable[[Any], Any]:
        from citadel import tools

        door = tool

        async def run(params: Any) -> None:
            tool, args = self._behind(door, dict(params.arguments or {}))
            if self.passing and tool.name != STOP:
                tool = replace(tool, handler=tools.not_his)
            lane, call = self.lane, self.id
            self.deeds += 1
            n, ctx = self.deeds, self._ctx()
            work = asyncio.ensure_future(self._deed(n, tool, ctx, args))
            try:
                text = await finish(work)
            except asyncio.CancelledError:
                # His interruption settled the call as cancelled for the model, yet the deed runs to its end:
                # the model hears how it ended, so a send that went out is not sent again.
                work.add_done_callback(lambda done: self._told_after_cut(lane, tool.name, done))
                raise
            if self.id != call:  # he left the lane while it ran: that session no longer waits for this answer, so it is news there
                self.engine.lanes.wait(lane, f"{tool.name}: {text}")
                return
            if tool.name in (STOP, MUTE) and tool.handler is not tools.not_his:  # a refused mute mutes nothing; shut first, so nothing slips out; interrupt last, since it cancels a blocking tool_run not yet answered
                self.gate.shut = self.quiet = True
                self.tap.silence()
                await params.result_callback(text, properties=FunctionCallResultProperties(run_llm=False))
                await self.worker.queue_frames([InterruptionFrame()])  # what it was saying is cut
                if tool.name == MUTE:
                    self._spawn(self.engine.mute(True))
                return
            await params.result_callback(text)

        return run

    @staticmethod
    def _behind(door: Any, args: dict) -> tuple[Any, dict]:
        """The tool a `tool_run` names, so its deed is on record as itself; any other call, and a run that names
        its tool wrongly, as it came."""
        from citadel import tools

        if door.name == "tool_run":
            with contextlib.suppress(ValueError, TypeError):  # tool_run's own handler answers what is wrong
                return tools.picked(**args)
        return door, args

    async def _deed(self, n: int, tool: Any, ctx: Any, args: dict) -> Any:
        return await deed(self.engine.journal, self.id, n, tool, ctx, args, await self._chat_of(tool.name, ctx, args))

    def _told_after_cut(self, lane: str, name: str, done: asyncio.Future) -> None:
        """`lane`: where the deed ran; it waits there though the call has left it or closed since."""
        if done.cancelled() or done.exception() is not None:
            return
        self.engine.lanes.wait(lane, f"The {name} call his interruption cut off ran to its end: {done.result()}")

    def _ctx(self) -> Any:
        from citadel import tools

        e = self.engine
        return tools.Ctx(
            chats=e.chats, fleet=e.fleet, ledger=e.ledger, journal=e.journal, call=self.id, pointed=lambda: e.pointed, quota=e.quota,
            memory=e.memory, memories=e.memories, lane=self.lane,
        )

    async def _chat_of(self, name: str, ctx: Any, args: dict) -> str | None:
        """The chat a deed is about, for deed.start: the same resolve the tool runs (its one fresh listing
        included, so the tool finds the row it lists), or None."""
        from citadel import tools

        if "chat" not in args:
            return None
        try:
            return await tools.resolve(ctx, str(args["chat"] or ""))
        except Exception:
            return None

    def _journal_start(self) -> None:
        self.engine.journal.append(
            "call.start",
            call=self.id,
            lane=self.lane,
            mode=self.mode,
            adapter=self.adapter.name,
            model=self.model,
            voice=self.voice,
            context=self.context,
            trigger=self.trigger,
        )

    async def _open(self, connection: Any) -> None:
        journal = self.engine.journal
        if not self.asleep:
            self._journal_start()
        try:
            await self._start(connection)
        except BaseException:
            if not hasattr(self, "_run"):  # it failed before running: close cannot end it, so the call ends here
                self.closed = True
                self._ended.set()
                if hasattr(self, "_unsubscribe"):
                    self._unsubscribe()
                if not self.asleep:
                    journal.append("call.end", call=self.id, reason="could not open")
            raise

    async def _start(self, connection: Any) -> None:
        e, journal = self.engine, self.engine.journal
        await e.fleet.listed()
        e.fleet.snapshot()
        handle = None if self.asleep else e.lanes.handle_of(self.lane, self.model)
        wake = "" if handle or self.asleep else await self._wake_fresh()
        self.llm = self.adapter.service(
            key=e.key,
            model=self.model,
            voice=self.voice,
            instruction=instruction(e.ledger.state["orders"]),
            tools=self._tools(),  # given at start: the session opens with them, no reconnect
            trigger=env_int("CITADEL_WINDOW_TOKENS", None),
            vocabulary=self._vocabulary(),
            on_state=self._state,
            on_expired=self._expired,
            handle=handle,
        )
        self.llm.on_babble = self._babbled
        if self.asleep:
            await self.adapter.rest(self.llm)
        self._handlers()
        self.messages = LLMContext(messages=[{"role": "user", "content": wake}] if wake else [])  # a resumed session holds its own
        pair = LLMContextAggregatorPair(self.messages, user_params=turns())
        self.tap.roles[self.llm] = "llm"
        if connection is None:
            stages = [pair.user(), self.llm, self.gate, pair.assistant()]
        else:
            from pipecat.transports.base_transport import TransportParams
            from citadel.pace import SmallWebRTCTransport

            transport = SmallWebRTCTransport(
                webrtc_connection=connection,
                params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
            )
            self.ear = Ear(lambda: e.spotter, e.word_heard)
            if self.asleep:
                self.ear.sleep()
            self.listener = Listener(e.hearing, lambda: self.asleep or self.llm.seeded.is_set(), self._afresh)
            self.tap.roles[transport.output()] = "out"
            self.tap.roles[pair.user()] = "vad"
            stages = [transport.input(), self.listener, self.ear, pair.user(), Louder(), self.llm, self.gate, transport.output(), pair.assistant()]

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
        self._map_held(wake)
        if wake:
            journal.append("memory.anchor", call=self.id, reason="start", chars=len(wake), window=None)
        self.runner = WorkerRunner(handle_sigint=False)
        await self.runner.add_workers(self.worker)
        self._run = asyncio.ensure_future(self.runner.run())
        self._run.add_done_callback(lambda task: self._spawn(self.close("ended")))
        await self.worker.queue_frames([LLMRunFrame()])
        if not self.asleep:
            if handle:
                self._spawn(self._remind())
        if connection is None:
            try:
                await asyncio.wait_for(self.llm.seeded.wait(), 30)
            except TimeoutError:
                await self.close("no session")
                raise RuntimeError(f"the {self.adapter.label} session did not open within 30 seconds; see /tmp/citadel/engine.log") from None
            self._touch()

    def _state(self, state: str, detail: str | None) -> None:
        if not (self.closed or self.asleep):
            if detail:  # the provider's raw words: the log alone holds them
                logger.warning(key.redact(f"session {state}: {detail}"))
            self.engine.journal.append("session.state", call=self.id, state=state, detail=None)

    def _expired(self) -> None:
        if not (self.closed or self.asleep):
            self.engine.lanes.handle_drop(self.lane)  # refused: offered again by nothing, even if no new one follows
            self._spawn(self._afresh())

    async def _afresh(self) -> None:
        """A new session in place of one that could not resume: from the conversation the call holds, or, when only
        the lost session held it, from the lane's wake. Neither holds cut words, so a restart due for them is done too."""
        if self.closed or self.asleep:
            return
        if self._babble == self.lane:
            self._babble = None
        if self.messages.get_messages():
            self._map_held("")
            await self.adapter.resume(self.llm, instruction(self.engine.ledger.state["orders"]), None)
        else:
            await self._reseed(await self._wake_fresh())

    def _fatal(self, reason: str) -> None:
        self._spawn(self.close(reason))

    @property
    def owes(self) -> bool:
        return self._owed is not None

    def _spawn(self, coroutine: Any) -> None:
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # -- what the call watches -----------------------------------------------------------------------

    def _on_event(self, event: dict[str, Any]) -> None:
        if event.get("call") != self.id:
            return
        kind = event["kind"]
        self._owe(event)
        his = kind == "user.typed" or (kind == "user.words" and bool(event["add"]))
        if his:
            self._his = event["turn"]
        began = kind == "user.typed" or (kind == "user.speaking" and event["on"])
        if began or kind in ("deed.start", "deed.end"):
            self._tooled = not began
        if his or began or kind in ("deed.start", "call.end", "session.state"):
            self._stirred += 1
        if self.listener and kind in ("user.words", "voice.words", "voice.speaking", "deed.start"):
            self.listener.reacted()
        if kind == "user.typed" or (kind == "user.words" and event["add"] and not self._echoed(event["text"])):
            self.passing = False
        if kind == "usage":
            self.slid = self.slid or window_slid(self.window, event["window"], self.trigger)
            self.window = event["window"]
            self.windows.append(event["window"])
            if self._compact_due():
                self._fold()
        elif kind == "deed.start":
            self.running += 1
        elif kind == "deed.end":
            self.running -= 1
        elif kind == "voice.speaking":
            self.voice_on, self.spoke = event["on"], time.time()
            if not event["on"] and self.quiet and not self.gate.shut:  # it answered him: the silence is over, the news held in it is due
                self.quiet, self.returned = False, True
        elif kind == "user.speaking":
            self.user_on, self.spoke = event["on"], time.time()
            self._user_off = time.monotonic()
            if event["on"]:
                self.gate.shut = False
                self._spawn(self.map_give())  # as he starts: the session has it before his sentence ends
        if self.slid and not (self.running or self.voice_on or self.user_on or self.closed):
            self.slid = False
            self._spawn(self.anchor("window"))

    def _echoed(self, heard: str) -> bool:
        """Whether words taken as his may be the voice's own, come back by the microphone: a chat's words read aloud
        must not count as his go. While the voice speaks, one word of its own is enough."""
        return heard_back(heard, self.tap.said, 1 if self.voice_on else ECHO_WORDS)

    # -- an answer owed to him ----------------------------------------------------------------------

    def _owe(self, event: dict[str, Any]) -> None:
        """His words start the wait for an answer; the voice speaking or a tool starting ends it."""
        kind = event["kind"]
        if kind == "user.typed" or (kind == "user.words" and event["add"]):
            if self._owed is None or self._owed[0] != event["turn"]:
                self._owed = (event["turn"], time.monotonic())
                self._spawn(self._answered(event["turn"]))
        elif kind in ("voice.words", "deed.start", "call.end") or (kind == "voice.speaking" and event["on"]):
            self._owed = None

    async def _answered(self, turn: int) -> None:
        """The model at times ends a turn with nothing in it (a tool call it formed wrong): asked again, once a turn."""
        while self._owed and self._owed[0] == turn and not self.closed:
            await asyncio.sleep(0.25)
            if self._owed and self._owed[0] == turn and not self.user_on and time.monotonic() - max(self._owed[1], self._user_off) >= ANSWER_SECONDS:
                self._owed = None
                logger.warning(f"no answer came within {ANSWER_SECONDS:g} seconds; the voice was asked again")
                await self.tell("He spoke and you gave no answer. Answer his last words now, with a tool when they need one.")

    def _unsaid(self, chars: int, seconds: float) -> None:
        """The voice ended a turn whose words its audio cannot have said."""
        if self.hears:
            self._spawn(self._say_again(chars, seconds, (self._stirred, self.tap.cuts)))

    async def _say_again(self, chars: int, seconds: float, before: tuple[int, int]) -> None:
        """Asks for a silent answer once more, once a turn of his. Not when he spoke, cut it off, muted or hung up, the
        session was lost or replaced, nor for a turn that called a tool. A chat's words passed on are asked for too: he heard none of them."""
        await asyncio.sleep(UNHEARD_SETTLE)
        if self.closed or self.asleep or self.gate.shut or self.user_on or self.running or self._tooled or (self._stirred, self.tap.cuts) != before:
            return
        heard = f"{chars} characters with {seconds:.2f} s of audio"
        if self._asked_again == self._his:
            logger.warning(f"the answer had no sound again ({heard}); it was not asked for a second time")
            return
        self._asked_again = self._his
        logger.warning(f"the answer had no sound ({heard}); the voice was asked to say it again")
        await self.tell(SAY_AGAIN)

    # -- lanes and compaction ------------------------------------------------------------------------

    def _compact_due(self) -> bool:
        """Due when the last COMPACT_RUNS usage reports all reach the line (the lowest is the context the
        session carries; a single turn's figure rises with what a tool read and falls back), none is running,
        and the last failure is COMPACT_RETRY seconds old."""
        line = env_int("CITADEL_COMPACT_AT", None) or int(self.context * COMPACT_SHARE)
        full = len(self.windows) == COMPACT_RUNS and min(self.windows) >= line > 0
        return full and not self._compacting and not self.closed and time.time() - self._compact_failed >= COMPACT_RETRY

    async def _quiet(self, patient: bool = False) -> None:
        """Waits for neither side speaking, no deed running, and the session reacting to his last words: up to
        QUIET_WAIT seconds, or, `patient`, as long as it takes, an answer still owed to him waited for too."""
        deadline = float("inf") if patient else time.monotonic() + QUIET_WAIT
        while (self.voice_on or self.user_on or self.running or (self.listener and self.listener.owed) or (patient and self._owed)) and time.monotonic() < deadline:
            await asyncio.sleep(0.25)

    @property
    def _compacting(self) -> bool:
        return self._folding is not None and not self._folding.done()

    def _fold(self) -> None:
        """Starts the lane's compaction beside the talk, one at a time."""
        if not self._compacting:
            self._folding = asyncio.ensure_future(self._compact(self.lane))

    def _fold_stop(self) -> None:
        """He hung up or left: the session is no longer started afresh; the compaction runs on and is stored."""
        if self._folding:
            self._folding.cancel()
            self._folding = None

    async def _compact(self, lane: str) -> None:
        """The lane's memory compacted, then the session started afresh from the new wake at a quiet moment, what
        was said meanwhile kept. A failure is journaled by compaction.run; the session goes on as it was."""
        from citadel import compaction

        try:
            since = self.engine.memory.view(lane)["compacted_seq"]
            await asyncio.shield(compaction.fold(self.engine, lane))
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.llm.seeded.wait(), SEED_WAIT)
            await self._quiet(patient=True)
            if self.closed or self.asleep or self.lane != lane or not self.llm.seeded.is_set():
                return
            self.windows.clear()
            if self._babble == lane:  # the new session holds no cut words
                self._babble = None
            await self._reseed(compaction.caught_up(self.engine, lane, since))
        except compaction.CompactionFailed:
            self._compact_failed = time.time()
        except Exception:
            self._compact_failed = time.time()
            logger.exception(f"the session of lane {lane} was not started afresh after its compaction")

    async def _reseed(self, wake: str) -> None:
        """A new session behind the same pipeline, started from `wake` with no resumption handle."""
        self._map_held(wake)
        self.messages.set_messages([{"role": "user", "content": wake}])
        await self.adapter.resume(self.llm, instruction(self.engine.ledger.state["orders"]), None)
        self.engine.journal.append("memory.anchor", call=self.id, reason="fresh", chars=len(wake), window=self.window)

    def _babbled(self, cut: str, seconds: float) -> None:
        """Transcript text the audio could not have said, already dropped before the pipeline: journaled, and the
        session, which still holds it, is started afresh."""
        faults.say(self.engine.journal, "words", "I dropped some garbled text that was never said, and I am starting my session fresh.", f"cut {len(cut)} characters the audio could not have said ({seconds:.1f} s of it), beginning: {cut[:40]}")
        pending, self._babble = self._babble, self.lane
        if pending is None:
            self._spawn(self._refresh())

    async def _refresh(self) -> None:
        """A new session from a conversation without the babble, at a quiet moment, at most one a BABBLE_SECONDS."""
        from citadel import compaction

        while True:
            await asyncio.sleep(max(0.0, self._reseeded + BABBLE_SECONDS - time.monotonic()))
            await self._quiet()
            if time.monotonic() >= self._reseeded + BABBLE_SECONDS:
                break
        lane, self._babble = self._babble, None
        if self.closed or self.asleep or self.lane != lane:
            return  # `_afresh` replaced the session meanwhile, or `_keep` left the lane no handle: its next one starts from the wake anyway
        self._reseeded = time.monotonic()
        since = self.engine.memory.view(lane)["reset_seq"]
        lines = compaction.transcript(self.engine.journal, lane, since, {self.id: lane})
        spoken = [line for line in lines if line.startswith(("He:", "You:"))]
        await self._reseed(compaction.wake(self.engine, lane, closing=True, turns=compaction.newest(spoken, compaction.TURNS_CAP)))

    async def move(self, lane: str) -> None:
        """Takes the call to another lane behind the same pipeline: the leaving lane keeps its resumption handle,
        its call ends (reason `switched`), the arriving lane's call starts, resumed from its handle when
        that is fresh and on this model, else afresh; its waiting news follows from the queue."""
        if self.closed or lane == self.lane:
            return
        self._keep()
        self.end("switched")
        self.lane = lane
        await self.begin()

    def _handle(self) -> str | None:
        """The session's resumption handle; none while it holds cut words, so it is never resumed."""
        return None if self._babble == self.lane else self.adapter.handle(self.llm)

    def _keep(self) -> None:
        """What the lane's next session goes on from."""
        self.engine.lanes.handle_keep(self.lane, self._handle(), self.model)
        self._contexts[self.lane] = list(self.messages.get_messages())

    async def sleep(self) -> None:
        """Muted: the call on record ends and its session closes; the line stays open to the ear alone."""
        self.ear.sleep()  # first: from here nothing he says leaves this machine
        self.listener.rest()
        self.gate.shut = True
        self._keep()
        self.end("muted")
        self.asleep = True
        await self.worker.queue_frames([InterruptionFrame()])  # what it was saying is cut
        await self.adapter.rest(self.llm)

    async def wake(self, lane: str, by_word: bool) -> None:
        """A new call on `lane` behind the line that slept. By his word: what he said with it is his first turn, and
        the lane's waiting news follows the voice's answer to it."""
        self.asleep, self.lane = False, lane
        await self.begin(quiet=by_word)
        with contextlib.suppress(TimeoutError):  # a session that never opens ends the call by itself
            await asyncio.wait_for(self.llm.seeded.wait(), SEED_WAIT)
        if not self.asleep:  # muted again meanwhile
            await self.ear.open()

    def forget(self, lane: str) -> None:
        """Drops the conversation kept for a lane he left."""
        self._maps.pop(lane, None)
        self._contexts.pop(lane, None)

    def end(self, reason: str) -> None:
        """Ends the call on record while its pipeline stays; `begin` opens the next one behind it."""
        self._fold_stop()
        self.tap._user_final()
        self.engine.journal.append("call.end", call=self.id, reason=reason)

    async def begin(self, quiet: bool = False) -> None:
        """A new call on self.lane behind the running pipeline: resumed from the lane's handle, else afresh;
        `quiet`: news waits until the voice has answered him."""
        e, lane = self.engine, self.lane
        self.id = self.tap.call = _call_id()
        self.window, self.slid, self.voice_on, self.user_on = None, False, False, False
        self.running = 0  # a deed still under way ends under the id before
        self.gate.shut, self.quiet, self.returned = False, quiet, True
        self.windows.clear()
        self._journal_start()
        handle = e.lanes.handle_of(lane, self.model)
        if handle:
            self.messages.set_messages(self._contexts.get(lane, []))
            await self.adapter.resume(self.llm, instruction(e.ledger.state["orders"]), handle)
            self._spawn(self._remind())
        else:
            await self._reseed(await self._wake_fresh())
        self._touch()

    async def _remind(self) -> None:
        """A resumed session holds the memories as they stood when its lane was left: when one changed since, it is
        given their lines again, to read without answering."""
        lane = self.lane
        since = self.engine.lanes.get(lane)["handle_t"] or 0
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.llm.seeded.wait(), SEED_WAIT)
        if self.closed or self.asleep or self.lane != lane or not self.engine.memories.changed_since(since):
            return
        lines = self.engine.memories.index() or ["You hold no memory any more."]
        text = TOLD + "Your memories changed while this conversation rested; these lines replace the ones you held.\n" + "\n".join(lines)
        await self.worker.queue_frames([LLMMessagesAppendFrame(messages=[{"role": "user", "content": text}], run_llm=False)])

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
        self.gate.shut = False
        self.tap.typed(text)
        await self.map_give()
        await self.worker.queue_frames([InputTextRawFrame(text=text)])

    async def tell(self, text: str) -> None:
        """The command center speaks to the voice, which answers at once: never for news, which the queue (told.py) hands over."""
        self._touch()
        await self._tell(text)

    async def _tell(self, text: str) -> None:
        self.tap.asked()
        await self.worker.queue_frames([LLMMessagesAppendFrame(messages=[{"role": "user", "content": TOLD + text}], run_llm=True)])

    async def pass_on(self, text: str) -> None:
        """News for him, from the queue alone; until he speaks, no words in it can make the voice run a tool. It does not
        keep a text call open."""
        self.passing = True
        await self._tell(text)

    @property
    def hears(self) -> bool:
        """Whether what the voice says here reaches his ear: a typed call has no sound."""
        return self.mode == "audio" and not self.asleep

    def idle(self, seconds: float) -> bool:
        """Whether news can be told now without speaking over him or into work under way."""
        busy = self.voice_on or self.user_on or self.running or self._owed or self.gate.shut or self.quiet or self.asleep
        return not busy and not self.closed and self.llm.seeded.is_set() and time.time() - self.spoke >= seconds

    async def anchor(self, reason: str = "manual") -> None:
        """A fresh wake, given as context the model reads without answering."""
        if self.closed:
            return
        wake = self._wake()
        self._map_held(wake)
        await self.worker.queue_frames([LLMMessagesAppendFrame(messages=[{"role": "user", "content": wake}], run_llm=False)])
        self.engine.journal.append("memory.anchor", call=self.id, reason=reason, chars=len(wake), window=self.window)

    def _map(self) -> str:
        return self.engine.ledger.fleet_map(self.engine.fleet.rows(), history=history_on())

    def _map_held(self, wake: str) -> None:
        """Notes the map the lane's session got with `wake`; a wake that holds none, or cut it, leaves it unknown."""
        fleet = self._map() if wake else ""
        self._maps[self.lane] = fleet if fleet and fleet in wake else None

    async def map_give(self) -> None:
        """The fleet map into the lane's session when it differs from the one held there (CITADEL_MAP=always: each
        time), as context the voice reads without answering."""
        lane, fleet = self.lane, None if self.closed or self.asleep else self._map()
        held = self._maps.get(lane)
        if fleet is None or (fleet == held and not map_always()):
            return
        self._maps[lane] = fleet  # before the wait: his next start of speech must not send it twice
        text = TOLD + MAP_AGAIN + fleet
        if await self.adapter.inform(self.llm, text):
            self.engine.journal.append("memory.map", call=self.id, chars=len(text), window=self.window)
        elif self._maps.get(lane) == fleet:
            self._maps[lane] = held

    async def apply(self, model: str | None = None, voice: str | None = None) -> None:
        """Another voice on the open call; raises NextCall when the adapter cannot change it now, or for
        another model: the journal names a call's model once, at call.start, and the limit meter counts by it."""
        if voice:
            self._want = voice
            if not self._applying:  # one apply at a time: a pick made meanwhile replaces the one waiting, so the last wins
                self._applying = True
                try:
                    while self._want != self.voice and not (self.asleep or self.closed):  # muted meanwhile: a new session would hear him
                        pick = self._want
                        self._map_held("")  # the new session starts from the call's opening context
                        await self.adapter.reconfigure(self.llm, None, pick)
                        with contextlib.suppress(TimeoutError):  # the next swap waits for this session to take input: no two connects overlap
                            await asyncio.wait_for(self.llm.seeded.wait(), SEED_WAIT)
                        self.voice = pick
                        self.engine.journal.append("call.voice", call=self.id, voice=pick)
                finally:
                    self._applying, self._want = False, self.voice
        if model and model != self.model:
            raise adapters.NextCall(f"{model.removeprefix('models/')} answers from the next call")

    def _model_figures(self) -> None:
        """The context window and slide trigger of the model the call runs on; 0 for a model the adapter does not list."""
        found = self.adapter.model_of(self.model)
        self.context = found.context if found else 0
        self.trigger = env_int("CITADEL_WINDOW_TOKENS", None) or (found.trigger if found else 0)

    async def close(self, reason: str) -> None:
        """Ends the call for good; a second caller waits for the end the first one began."""
        if self.closed:
            await self._ended.wait()
            return
        self.closed = True
        self._fold_stop()
        try:
            if self._idle and self._idle is not asyncio.current_task():
                self._idle.cancel()
            if not self._run.done():
                with contextlib.suppress(Exception):
                    await self.worker.cancel()
                    await asyncio.wait_for(asyncio.shield(self._run), 10)
            self.tap._user_final()
            self._unsubscribe()
            if not self.asleep:
                if hasattr(self, "llm"):  # a call that failed before its service has no handle
                    self.engine.lanes.handle_keep(self.lane, self._handle(), self.model)
                self.engine.journal.append("call.end", call=self.id, reason=reason)
            self.engine.on_call_closed(self)
        finally:
            self._ended.set()
