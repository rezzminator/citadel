import asyncio
import time

import pytest
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    ErrorFrame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    MetricsFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    TTSTextFrame,
    VADUserStartedSpeakingFrame,
)
from pipecat.metrics.metrics import LLMTokenUsage, LLMUsageMetricsData

from citadel import events, faults, voice
from citadel.journal import Journal
from citadel.signature import HERE
from citadel.tools import Result
from citadel.voice import DOWN, UP, Reply, Tap, deed, finish, window_slid

CALL = "c-test"


def bare(events):
    """Events without seq and t, which the journal stamps."""
    return [{k: v for k, v in event.items() if k not in ("seq", "t")} for event in events]


def heard(journal):
    return bare(journal.read(since=0))


def said(text):
    return TTSTextFrame(text=text, text_type="sentence")


def usage(prompt):
    value = LLMTokenUsage(prompt_tokens=prompt, completion_tokens=7, total_tokens=prompt + 7, reasoning_tokens=2, input_audio_tokens=0, output_audio_tokens=30)
    return MetricsFrame(data=[LLMUsageMetricsData(processor="llm", value=value)])


@pytest.mark.parametrize(
    "mode, frames, expected",
    [
        (
            "text",
            [
                ("llm", TranscriptionFrame(text="which chats", user_id="", timestamp=""), UP),
                ("llm", TranscriptionFrame(text="are running", user_id="", timestamp=""), UP),
                ("llm", TranscriptionFrame(text="are running", user_id="", timestamp=""), DOWN),  # the same words on their way down: no event
                ("llm", TTSStartedFrame(), DOWN),
                ("llm", said("Two"), DOWN),
                ("llm", said(" are."), DOWN),
                ("llm", usage(900), DOWN),
                ("llm", TTSStoppedFrame(), DOWN),
            ],
            [
                {"kind": "user.words", "call": CALL, "turn": 1, "text": "which chats", "add": "which chats", "final": False},
                {"kind": "user.words", "call": CALL, "turn": 1, "text": "which chats are running", "add": "are running", "final": False},
                {"kind": "user.words", "call": CALL, "turn": 1, "text": "which chats are running", "add": "", "final": True},
                {"kind": "voice.speaking", "call": CALL, "turn": 2, "on": True},
                {"kind": "voice.words", "call": CALL, "turn": 2, "text": "Two", "add": "Two"},
                {"kind": "voice.words", "call": CALL, "turn": 2, "text": "Two are.", "add": " are."},
                {"kind": "usage", "call": CALL, "prompt": 900, "completion": 7, "reasoning": 2, "audio_in": 0, "audio_out": 30, "window": 900, "tokens": 907},
                {"kind": "voice.speaking", "call": CALL, "turn": 2, "on": False},
            ],
        ),
        (
            "audio",
            [
                ("vad", VADUserStartedSpeakingFrame(), DOWN),
                ("llm", InterruptionFrame(), DOWN),  # his speech starting while the voice is silent cuts nothing
                ("llm", TTSStartedFrame(), DOWN),
                ("out", BotStartedSpeakingFrame(), DOWN),
                ("out", BotStartedSpeakingFrame(), UP),  # pushed both ways by the transport: one event
                ("llm", said("Yes."), DOWN),
                ("llm", InterruptionFrame(), DOWN),
                ("llm", TTSStoppedFrame(), DOWN),  # the service's end of turn is not what he hears in audio
                ("out", BotStoppedSpeakingFrame(), DOWN),
            ],
            [
                {"kind": "user.speaking", "call": CALL, "on": True},
                {"kind": "voice.speaking", "call": CALL, "turn": 1, "on": True},
                {"kind": "voice.words", "call": CALL, "turn": 1, "text": "Yes.", "add": "Yes."},
                {"kind": "interrupt", "call": CALL, "turn": 1},
                {"kind": "voice.speaking", "call": CALL, "turn": 1, "on": False},
            ],
        ),
    ],
)
def test_tap_turns_frames_into_events(tmp_path, adapter_fake, mode, frames, expected):
    journal = Journal(tmp_path)
    tap = Tap(journal, CALL, mode, adapter_fake)
    for role, frame, direction in frames:
        tap.frame(role, frame, direction)
    assert heard(journal) == expected, tmp_path


def test_tap_reports_an_error_once_and_ends_the_call_on_a_refusal(tmp_path, adapter_fake):
    journal = Journal(tmp_path)
    fatal = []
    tap = Tap(journal, CALL, "text", adapter_fake, on_fatal=fatal.append)
    passing = ErrorFrame(error="the socket closed")
    quota = ErrorFrame(error="429 over the fake tokens limit")
    for frame in (passing, passing, quota, quota):  # each seen again at the next processor up
        tap.frame("llm", frame, UP)
    assert heard(journal) == [
        {"kind": "error", "where": "voice", "text": "The voice stumbled: something went wrong. I carry on."},
        {"kind": "error", "where": "voice", "text": "I had to stop: Fakery's free limit is used up for now. Open the call again in a little while.", "refusal": {"limit": "tokens-minute", "retry": None}},
    ]
    assert fatal == ["quota"]
    seen = journal.last_seq
    for sentence in ("The voice stumbled: something went wrong. I carry on.", "The voice stumbled: something went wrong. I carry on.", "never said"):
        faults.over(journal, "voice", sentence)
    assert [(e["text"], e["over"]) for e in journal.read(since=seen)] == [("The voice stumbled: something went wrong. I carry on.", True)]
    assert [events.text_of(e) for e in journal.read(since=seen)] == [None]


class Tool:
    def __init__(self, handler):
        self.name, self.handler = "chat_read", handler


@pytest.mark.parametrize(
    "handler, answer, end",
    [
        (
            lambda ctx, **args: _result(Result("cut text", full="whole text", chat="mac:alpha")),
            "cut text",
            {"ok": True, "result": "cut text", "full": "whole text", "error": None},
        ),
        (
            lambda ctx, **args: _result(Result("alpha could not be read", ok=False)),
            "alpha could not be read",
            {"ok": False, "result": "alpha could not be read", "full": None, "error": "alpha could not be read"},
        ),
        (
            lambda ctx, **args: _raise(),
            "The chat_read tool failed: pfm vanished",
            {"ok": False, "result": "The chat_read tool failed: pfm vanished", "full": None, "error": "Something went wrong inside the chat_read tool."},
        ),
        (
            lambda ctx, **args: _result(Result("The chat layer failed: exit 1: Traceback", ok=False, plain="The chat layer could not do that.")),
            "The chat layer failed: exit 1: Traceback",
            {"ok": False, "result": "The chat layer failed: exit 1: Traceback", "full": None, "error": "The chat layer could not do that."},
        ),
    ],
)
def test_deed_wraps_a_handler_between_start_and_end(tmp_path, handler, answer, end):
    journal = Journal(tmp_path)
    args = {"chat": "alpha"}
    got = asyncio.run(deed(journal, CALL, 3, Tool(handler), None, args, "mac:alpha"))
    events = heard(journal)
    seconds = events[1].pop("seconds")
    assert got == answer
    assert events == [
        {"kind": "deed.start", "call": CALL, "deed": 3, "tool": "chat_read", "args": {"chat": "alpha"}, "chat": "mac:alpha"},
        {"kind": "deed.end", "call": CALL, "deed": 3, "tool": "chat_read", **end},
    ], tmp_path
    assert isinstance(seconds, float) and 0 <= seconds < 5, seconds


async def _result(result):
    return result


async def _raise():
    raise RuntimeError("pfm vanished")


def test_reply_ends_only_after_a_voice_turn_that_follows_the_last_deed(tmp_path):
    async def run():
        journal = Journal(tmp_path)
        reply = Reply(journal, CALL, settle=0.01)
        steps = [
            ("voice.speaking", {"turn": 1, "on": True}, False),
            ("voice.words", {"turn": 1, "text": "Let me look.", "add": "Let me look."}, False),
            ("deed.start", {"deed": 1, "tool": "fleet", "args": {}, "chat": None}, False),
            ("voice.speaking", {"turn": 1, "on": False}, False),  # spoke while the deed runs
            ("deed.end", {"deed": 1, "tool": "fleet", "ok": True, "seconds": 0.5, "result": "r", "full": None, "error": None}, False),
            ("voice.speaking", {"turn": 2, "on": True}, False),
            ("voice.words", {"turn": 2, "text": "Alpha runs.", "add": "Alpha runs."}, False),
            ("voice.speaking", {"turn": 2, "on": False}, True),
        ]
        seen = []
        for kind, fields, _ in steps:
            journal.append(kind, call=CALL, **fields)
            seen.append(reply.done())
        assert seen == [done for _, _, done in steps]
        return await reply.wait(2)

    assert asyncio.run(run()) == {
        "spoken": "Let me look. Alpha runs.",
        "deeds": [{"tool": "fleet", "chat": None, "ok": True, "seconds": 0.5}],
        "call": CALL,
    }


@pytest.mark.parametrize(
    "before, now, slid",
    [(None, 10, False), (1000, 801, False), (1000, 800, True), (1000, 799, True), (1000, 1200, False),
     (900, 400, True), (899, 400, False)],  # a fall from far below the trigger is a tool turn's summed passes
)  # fmt: skip
def test_window_slid_when_it_falls_by_a_fifth_from_near_the_trigger(before, now, slid):
    assert window_slid(before, now, trigger=1000) is slid


def test_finish_lets_the_work_end_when_its_waiter_is_cancelled():
    async def scene():
        gate, ended = asyncio.Event(), []

        async def work():
            await gate.wait()
            ended.append("sent")
            return "sent"

        waiter = asyncio.ensure_future(finish(work()))
        await asyncio.sleep(0)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        gate.set()
        for _ in range(3):
            await asyncio.sleep(0)
        return list(ended), await finish(work())

    assert asyncio.run(scene()) == (["sent"], "sent")


def test_a_deed_his_interruption_cut_off_runs_to_its_end_and_the_model_is_told_how(tmp_path, adapter_fake):
    """The chat a fresh listing found is the deed's chat, and a cancelled waiter still tells the outcome."""
    from types import SimpleNamespace

    from citadel import tools
    from citadel.voice import Call

    born = {"id": "machine-one:newborn", "machine": "machine-one", "name": "newborn", "state": "idle"}

    class Fleet:
        held: dict = {}

        def rows(self):
            return dict(self.held)

        async def refresh(self):
            self.held = {born["id"]: born}

    async def scene():
        gate, held = asyncio.Event(), []

        class Chats:
            async def way_back(self, machine):
                return HERE

            async def send(self, chat, text, way):
                await gate.wait()

        journal = Journal(tmp_path)
        engine = SimpleNamespace(
            adapter=adapter_fake, settings={"model": "fake-1", "voice": "Alto"}, journal=journal, chats=Chats(), fleet=Fleet(), ledger=None, pointed=None, quota=None, memory=None, memories=None,
            lanes=SimpleNamespace(wait=lambda lane, text: held.append((lane, text))),
        )
        call = Call(engine, "audio")
        answered = []

        async def result_callback(text):
            answered.append(text)

        params = SimpleNamespace(arguments={"chat": "newborn", "prompt": "go"}, result_callback=result_callback)
        waiter = asyncio.ensure_future(call._runner_of(next(t for t in tools.TOOLS if t.name == "chat_send"))(params))
        for _ in range(5):
            await asyncio.sleep(0)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        call.lane, call.closed = "l-20261221-120000", True  # he left the lane and hung up meanwhile
        gate.set()
        for _ in range(5):
            await asyncio.sleep(0)
        return held, answered, [e["chat"] for e in journal.read() if e["kind"] == "deed.start"]

    assert asyncio.run(scene()) == (
        [("main", "The chat_send call his interruption cut off ran to its end: Sent to newborn: delivered; nothing shows yet that the chat acted on it.")],
        [],
        ["machine-one:newborn"],
    )


def test_an_open_call_takes_another_voice_now_and_another_model_from_the_next_call(tmp_path, adapter_fake):
    from types import SimpleNamespace

    from citadel.adapter import NextCall
    from citadel.voice import Call

    engine = SimpleNamespace(adapter=adapter_fake, settings={"model": "fake-1", "voice": "Alto"}, journal=Journal(tmp_path))
    call = Call(engine, "audio")
    call.llm = adapter_fake.service(key="k", model="fake-1", voice="Alto", instruction="", tools=None, trigger=None, vocabulary=[], on_state=None, on_expired=None)
    with pytest.raises(NextCall) as told:
        asyncio.run(call.apply("fake-2", "Bass"))
    assert (str(told.value), call.model, call.voice, call.llm.voice) == ("fake-2 answers from the next call", "fake-1", "Bass", "Bass")
    assert [(e["kind"], e["call"], e["voice"]) for e in engine.journal.read(since=0) if e["kind"] == "call.voice"] == [("call.voice", call.id, "Bass")]


def test_voice_picks_made_during_a_swap_reconnect_once_for_the_last_one(tmp_path, adapter_fake, monkeypatch):
    from types import SimpleNamespace

    from citadel.voice import Call

    engine = SimpleNamespace(adapter=adapter_fake, settings={"model": "fake-1", "voice": "Alto"}, journal=Journal(tmp_path))
    call = Call(engine, "audio")
    call.llm = adapter_fake.service(key="k", model="fake-1", voice="Alto", instruction="", tools=None, trigger=None, vocabulary=[], on_state=None, on_expired=None)
    call.llm.seeded.set()  # the opening session takes input
    swaps = []

    async def slow(service, model, voice):  # a reconnect whose session takes input a moment later, in which more picks arrive
        swaps.append((voice, service.seeded.is_set()))  # a swap starting while the last session is not ready would overlap it
        service.seeded.clear()
        service.voice = voice
        asyncio.get_running_loop().call_later(0.05, service.seeded.set)

    monkeypatch.setattr(adapter_fake, "reconfigure", slow)

    async def picks():
        await asyncio.gather(call.apply(None, "Bass"), *[call.apply(None, v) for v in ("Zed", "Alto", "Bass2", "Final")])

    asyncio.run(picks())
    call.asleep = True  # muted: no session is opened for a pick
    asyncio.run(call.apply(None, "Zed"))
    assert (swaps, call.voice, call.llm.voice) == ([("Bass", True), ("Final", True)], "Final", "Final")
    assert [e["voice"] for e in engine.journal.read(since=0) if e["kind"] == "call.voice"] == ["Bass", "Final"]


def test_calls_opened_within_one_second_have_their_own_ids(monkeypatch):
    from citadel import voice

    monkeypatch.setattr(voice.time, "strftime", lambda fmt, *args: "20261221-120000")
    monkeypatch.setattr(voice, "_ids", {})
    assert [voice._call_id() for _ in range(3)] == ["c-20261221-120000", "c-20261221-120000-2", "c-20261221-120000-3"]


def _call(adapter, rows, journal):
    from types import SimpleNamespace

    from citadel.voice import Call

    fleet = SimpleNamespace(rows=lambda: rows)
    engine = SimpleNamespace(adapter=adapter, settings={"model": "fake-1", "voice": "Alto"}, fleet=fleet, journal=journal)
    return Call(engine, "text")


FLEET = {
    "m1:a": {"name": "alpha", "machine": "mac-one"},
    "m2:b": {"name": "beta", "machine": "mac-two"},
    "m1:c": {"name": "alpha", "machine": "mac-one"},
    "m1:d": {"name": "", "machine": "mac-one"},
}
ROLE_NAMES = ["gitter", "foreman", "lander", "speccer", "pcm", "documenter", "tracer", "reviewer"]


def test_the_vocabulary_a_call_hands_the_adapter_is_chats_then_machines_then_roles(adapter_fake, monkeypatch, tmp_path):
    monkeypatch.delenv("CITADEL_VOCABULARY", raising=False)
    assert _call(adapter_fake, FLEET, Journal(tmp_path))._vocabulary() == ["alpha", "beta", "mac-one", "mac-two", *ROLE_NAMES]


def test_the_vocabulary_is_cut_at_a_hundred_terms_and_off_when_the_env_says_zero(adapter_fake, monkeypatch, tmp_path):
    monkeypatch.delenv("CITADEL_VOCABULARY", raising=False)
    many = {f"m:{i}": {"name": f"chat{i}", "machine": "mac"} for i in range(150)}
    assert _call(adapter_fake, many, Journal(tmp_path))._vocabulary() == [f"chat{i}" for i in range(100)]
    monkeypatch.setenv("CITADEL_VOCABULARY", "0")
    assert _call(adapter_fake, many, Journal(tmp_path))._vocabulary() == []


ALL = {"fleet", "chat_read", "chat_search", "chat_send", "chat_new", "chat_rename", "chat_status", "memory_write", "memory_open", "memory_forget", "order", "frontier", "news", "watch", "recall", "limit"}


@pytest.mark.parametrize(
    ("search", "every", "background"),
    [("1", {"stop_talking", "mute", "tool_search", "tool_run"}, {"stop_talking", "mute"}), ("", ALL | {"stop_talking", "mute"}, {"stop_talking", "mute"})],
)
def test_a_call_offers_the_stop_the_mute_and_the_two_doors_or_every_tool_directly(adapter_fake, tmp_path, monkeypatch, search, every, background):
    from types import SimpleNamespace

    monkeypatch.setenv("CITADEL_TOOL_SEARCH", search)
    registered = {}
    call = _call(adapter_fake, {}, Journal(tmp_path))
    call.llm = SimpleNamespace(register_function=lambda name, run, cancel_on_interruption: registered.update({name: cancel_on_interruption}))
    call._handlers()
    assert {name for name, cancel in registered.items() if not cancel} == background
    assert (set(registered), {s.name for s in call._tools().standard_tools}) == (every, every)
    assert ("\n  - `watch(chat, on: true|false)`\n" in voice.instruction([])) == (search == "1")


@pytest.mark.parametrize(("switched", "answered", "waiting"), [(False, ["Sent to newborn: delivered; nothing shows yet that the chat acted on it."], []), (True, [], [("main", "chat_send: Sent to newborn: delivered; nothing shows yet that the chat acted on it.")])])
def test_a_deed_that_ends_after_he_left_its_lane_waits_in_that_lane(tmp_path, adapter_fake, switched, answered, waiting):
    from types import SimpleNamespace

    from citadel import tools
    from citadel.voice import Call

    born = {"id": "machine-one:newborn", "machine": "machine-one", "name": "newborn", "state": "idle"}

    async def scene():
        gate = asyncio.Event()

        class Chats:
            async def way_back(self, machine):
                return HERE

            async def send(self, chat, text, way):
                await gate.wait()

        held = []
        fleet = SimpleNamespace(rows=lambda: {born["id"]: born})
        lanes = SimpleNamespace(wait=lambda lane, text: held.append((lane, text)))
        engine = SimpleNamespace(
            adapter=adapter_fake, settings={"model": "fake-1", "voice": "Alto"}, journal=Journal(tmp_path), chats=Chats(), fleet=fleet, ledger=None, pointed=None, quota=None, memory=None, memories=None, lanes=lanes
        )
        call = Call(engine, "audio")
        got = []

        async def result_callback(text):
            got.append(text)

        params = SimpleNamespace(arguments={"chat": "newborn", "prompt": "go"}, result_callback=result_callback)
        runner = asyncio.ensure_future(call._runner_of(next(t for t in tools.TOOLS if t.name == "chat_send"))(params))
        for _ in range(5):
            await asyncio.sleep(0)
        if switched:
            call.lane, call.id = "l-20261221-120000", "c-after-the-switch"
        gate.set()
        await runner
        return got, held

    assert asyncio.run(scene()) == (answered, waiting)


@pytest.mark.parametrize(
    ("windows", "failed_ago", "due"),
    [
        ([1200, 1200, 1200], None, True),
        ([1199, 1200, 1200], None, False),  # one report under the line: a transient spike, not the context
        ([1200, 1200], None, False),
        ([1200, 1200, 1200], 59, False),
        ([1200, 1200, 1200], 60, True),
    ],
)
def test_compaction_is_due_when_three_reports_in_a_row_reach_the_line(adapter_fake, monkeypatch, windows, failed_ago, due):
    import time
    from types import SimpleNamespace

    from citadel.voice import Call

    monkeypatch.setenv("CITADEL_COMPACT_AT", "1200")
    call = Call(SimpleNamespace(adapter=adapter_fake, settings={"model": "fake-1", "voice": "Alto"}, journal=None), "audio")
    call.windows.extend(windows)
    if failed_ago is not None:
        call._compact_failed = time.time() - failed_ago
    assert call._compact_due() is due


def test_the_compaction_line_defaults_to_seventy_percent_of_the_context(adapter_fake, monkeypatch):
    from types import SimpleNamespace

    from citadel.voice import Call

    monkeypatch.delenv("CITADEL_COMPACT_AT", raising=False)
    call = Call(SimpleNamespace(adapter=adapter_fake, settings={"model": "fake-1", "voice": "Alto"}, journal=None), "audio")
    call.windows.extend([2799, 2800, 2800])  # fake-1's context is 4000
    below = call._compact_due()
    call.windows.append(2800)
    assert (below, call._compact_due()) == (False, True)


@pytest.mark.parametrize(("since_last", "waits"), [pytest.param(3600.0, False, id="at once"), pytest.param(10.0, True, id="one a minute")])
def test_a_cut_is_journaled_and_the_session_starts_afresh_without_it(tmp_path, adapter_fake, monkeypatch, since_last, waits):
    from types import SimpleNamespace

    from citadel import compaction
    from citadel.voice import Call

    journal = Journal(tmp_path)
    seeded = []
    memory = SimpleNamespace(view=lambda lane: {"reset_seq": 0})
    ledger = SimpleNamespace(state={"orders": []})
    engine = SimpleNamespace(adapter=adapter_fake, settings={"model": "fake-1", "voice": "Alto"}, journal=journal, memory=memory, ledger=ledger, call=None)
    monkeypatch.setattr(compaction, "wake", lambda engine, lane, closing, turns: "\n".join(turns))
    adapter_fake.resumes.clear()

    async def scene():
        call = Call(engine, "audio")
        call.llm = adapter_fake.service(key="k", model="fake-1", voice="Alto", instruction="", tools=None, trigger=None, vocabulary=[], on_state=None, on_expired=None)
        call.messages = SimpleNamespace(set_messages=seeded.append)
        call._map_held = lambda wake: None
        call._reseeded = time.monotonic() - since_last
        journal.append("call.start", call=call.id, mode="audio", adapter="fake", model="fake-1", voice="Alto", context=1, trigger=1, lane="main")
        journal.append("user.words", call=call.id, turn=1, text="Tell me more.", add="", final=True)
        journal.append("voice.words", call=call.id, turn=2, text="I will. update.", add=" update.")
        call._babbled("নদী " * 100, 4.1)
        await asyncio.sleep(0.05)
        for task in list(call._tasks):
            task.cancel()

    asyncio.run(scene())
    assert [(e["where"], e["text"]) for e in journal.read(since=0) if e["kind"] == "error"] == [
        ("words", "I dropped some garbled text that was never said, and I am starting my session fresh.")
    ]
    assert seeded == ([] if waits else [[{"role": "user", "content": "He: Tell me more.\nYou: I will. update."}]])
    assert len(adapter_fake.resumes) == (0 if waits else 1)


@pytest.mark.parametrize(
    ("line", "kind"),
    [
        ("I am monitoring the active sessions.", "user.echo"),
        ("monitoring the active sessions", "user.words"),  # four words: he may well say them himself
        ("I am monitoring the other sessions", "user.words"),
    ],
)
def test_the_voice_heard_back_is_not_kept_as_his_words(tmp_path, adapter_fake, line, kind):
    journal = Journal(tmp_path)
    tap = Tap(journal, CALL, "audio", adapter_fake)
    for role, frame, direction in (
        ("llm", TTSStartedFrame(), DOWN),
        ("llm", said("I am monitoring the active sessions and awaiting your next directive."), DOWN),
        ("out", BotStoppedSpeakingFrame(), DOWN),
        ("llm", TranscriptionFrame(line, "", "t"), UP),
        ("llm", TTSStartedFrame(), DOWN),
    ):
        tap.frame(role, frame, direction)
    assert [e["kind"] for e in journal.read(since=0) if e["kind"] == "user.echo" or e.get("final")] == [kind]


@pytest.mark.parametrize(
    ("speaking", "heard", "guarded"),
    [
        (True, "send the money", True),  # a chat's words read aloud, back through the microphone
        (True, "send it to beta", False),
        (False, "send the money", False),  # the voice is silent: three words of its own are his answer
        (False, "alpha says send the money now", True),
    ],
)
def test_a_chats_words_heard_back_are_not_his_go(tmp_path, adapter_fake, speaking, heard, guarded):
    from types import SimpleNamespace

    from citadel.voice import Call

    call = Call(SimpleNamespace(adapter=adapter_fake, settings={"model": "fake-1", "voice": "Alto"}, journal=Journal(tmp_path)), "audio")
    call.tap = SimpleNamespace(said="Alpha says: send the money now.")
    call.passing, call.voice_on, call._owe = True, speaking, lambda event: None
    call._on_event({"kind": "user.words", "call": call.id, "turn": 2, "text": heard, "add": heard, "final": False})
    assert call.passing is guarded


ENDS = [("llm", TTSStoppedFrame(), DOWN), ("llm", LLMFullResponseEndFrame(), DOWN)]  # an interruption sends the first alone
CUT = [("llm", TTSStoppedFrame(), DOWN), ("llm", InterruptionFrame(), DOWN)]
LATE = [("llm", TTSStartedFrame(), DOWN), ("llm", said(" in a week, my friend."), DOWN)]  # after the reply's end: the service opens another
SPENT = ("llm", MetricsFrame(data=[LLMUsageMetricsData(processor="llm", value=LLMTokenUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2))]), DOWN)


def voiced(words, seconds):
    """A voice turn as the service sends it: `seconds` of audio and `words`."""
    audio = TTSAudioRawFrame(audio=bytes(int(seconds * 24000) * 2), sample_rate=24000, num_channels=1)
    return [("llm", TTSStartedFrame(), DOWN), ("llm", audio, DOWN), ("llm", said(words), DOWN), *ENDS]


ASKS = [("llm", TranscriptionFrame(text="How many days?", user_id="", timestamp=""), UP)]
HE_STARTS = [("vad", VADUserStartedSpeakingFrame(), DOWN)]
WEEK = "There are seven days in a week."  # 31 characters: 0.62 s of audio is the least that can have carried them


@pytest.mark.parametrize(
    ("steps", "asked"),
    [
        pytest.param([*ASKS, *voiced(WEEK, 0.03)], 1, id="silent"),
        pytest.param([*ASKS, *voiced(WEEK, 2.0)], 0, id="good"),
        pytest.param([*ASKS, *voiced(WEEK, 0.62)], 0, id="as much as the audio can carry"),
        pytest.param([*ASKS, *voiced(WEEK, 0.6)], 1, id="a little less audio than that"),
        pytest.param([*ASKS, *voiced("Yes.", 0.5)], 0, id="short"),
        pytest.param([*ASKS, *voiced("Yes.", 0.04)], 1, id="short and silent"),
        pytest.param([*ASKS, *voiced(WEEK, 0.03), *HE_STARTS], 0, id="he started speaking"),
        pytest.param([*ASKS, *voiced(WEEK, 0.03)[:-2], *CUT], 0, id="interrupted"),
        pytest.param([*ASKS, *voiced(WEEK, 0.03), CUT[1]], 0, id="interrupted right after"),
        pytest.param([*ASKS, *voiced(WEEK, 2.0)[:-2], *CUT, *voiced(WEEK, 0.03)], 0, id="the rest of an answer he cut off"),
        pytest.param([*ASKS, *voiced(WEEK, 2.0)[:-2], *CUT, SPENT, *ASKS, *voiced(WEEK, 0.03)], 1, id="the answer after one he cut off"),
        pytest.param([*ASKS, *voiced(WEEK, 2.0), *LATE, *ENDS], 0, id="words after the end"),
        pytest.param([*ASKS, *voiced(WEEK, 2.0), *LATE, "typed", *voiced("Yes.", 0.3)[1:]], 0, id="words after the end, then a short answer"),
        pytest.param([*ASKS, *voiced(WEEK, 0.03)[:-2], "tool", *ENDS], 0, id="a tool in that turn"),
        pytest.param([*ASKS, "tool", *voiced(WEEK, 0.03)], 0, id="a tool before the answer"),
        pytest.param([*ASKS, *voiced(WEEK, 0.03), "session lost"], 0, id="the session lost"),
        pytest.param([*ASKS, *voiced(WEEK, 0.03), "muted"], 0, id="muted"),
        pytest.param([*ASKS, *voiced(WEEK, 0.03), "hung up"], 0, id="hung up"),
        pytest.param([*ASKS, *voiced(WEEK, 0.03), "wait", *voiced(WEEK, 0.03)], 1, id="silent a second time"),
        pytest.param([*ASKS, *voiced(WEEK, 0.03), "wait", *ASKS, *voiced(WEEK, 0.03)], 2, id="silent for his next turn too"),
    ],
)
def test_words_the_voice_never_sounded_are_asked_for_again_once_a_turn_of_his(tmp_path, adapter_fake, steps, asked):
    from types import SimpleNamespace

    from citadel.voice import Call

    journal = Journal(tmp_path)
    call = Call(SimpleNamespace(adapter=adapter_fake, settings={"model": "fake-1", "voice": "Alto"}, journal=journal), "audio")
    call._owe = lambda event: None
    call.map_give = lambda: asyncio.sleep(0)
    told = []

    async def tell(text):
        told.append(text)

    call.tell = tell

    async def scene():
        journal.subscribe(call._on_event)
        for step in steps:
            if step == "tool":
                journal.append("deed.start", call=call.id, deed=1, tool="chat_list", args={}, chat=None)
                journal.append("deed.end", call=call.id, deed=1, tool="chat_list", ok=True, seconds=0, result="", full=None, error=None)
            elif step == "typed":
                call.tap.typed("Sure?")
            elif step == "session lost":
                journal.append("session.state", call=call.id, state="reconnecting", detail=None)
            elif step == "muted":
                call.asleep = True
            elif step == "hung up":
                call.closed = True
            elif step == "wait":
                await asyncio.sleep(0.4)
            else:
                call.tap.frame(*step)
        await asyncio.sleep(0.4)

    asyncio.run(scene())
    assert told == ["Your last answer reached him without sound. Say the same words again, aloud, now; call no tool for it."] * asked, tmp_path
