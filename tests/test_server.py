import asyncio
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import citadel
from citadel import compaction, news, voice
from citadel.events import EXAMPLES
from citadel.server import Engine, app_make

TOKEN = "page-token-for-tests"
CALL = "c-test"


class FakeFleet:
    machine = "mac"

    def snapshot(self):
        pass

    async def listed(self):
        pass

    async def run(self):
        await asyncio.Event().wait()

    def current(self, chat):
        return chat

    def rows(self):
        return {}

    def failures(self):
        return []


class FakeLinks:
    async def run(self):
        await asyncio.Event().wait()

    def view(self):
        return {"links": [], "hour": {}, "unplaced": 0, "fault": None}


class FakeLedger:
    state = {"orders": [], "storylines": {}, "watches": [], "last_turns": []}

    def watched(self, chat):
        return False

    def wake(self, rows, budget, history=True, closing=False, frontier=(), turns=None):
        return "\n".join([self.fleet, *frontier])

    fleet = "The fleet is quiet."

    def fleet_map(self, rows, now=None, history=True):
        return self.fleet


def receive(socket):
    """The socket's next message, or a failure after 5 seconds instead of a hung suite."""
    pool = ThreadPoolExecutor(1)
    try:
        return pool.submit(socket.receive_json).result(timeout=5)
    except TimeoutError:
        raise AssertionError("no message on the events socket within 5 seconds") from None
    finally:
        pool.shutdown(wait=False)


@pytest.fixture
def engine(tmp_path, monkeypatch, adapter_fake):
    monkeypatch.setenv("CITADEL_ADAPTER", "fake")
    return Engine(tmp_path, 4719, token=TOKEN, chats=object(), fleet=FakeFleet(), ledger=FakeLedger(), links=FakeLinks())


@pytest.mark.parametrize(
    "headers, status, field",
    [({"X-Citadel-Key": TOKEN}, 200, ("seq", 1)), ({}, 403, ("detail", "the page token is missing or wrong")), ({"X-Citadel-Key": "wrong"}, 403, ("detail", "the page token is missing or wrong"))],
)
def test_a_route_needs_the_page_token(engine, headers, status, field):
    with TestClient(app_make(engine)) as client:
        answer = client.get("/api/state", headers=headers)
    name, value = field
    assert (answer.status_code, answer.json()[name]) == (status, value)


def test_the_days_on_record_are_the_page_keys_alone_and_go_on_with_the_journal(engine):
    with TestClient(app_make(engine)) as client:
        refused = client.get("/api/history").status_code
        before = client.get("/api/history", headers={"X-Citadel-Key": TOKEN}).json()
        said = engine.journal.append("chat.answered", chat="here:map", head="done", chars=4, seconds=1.0, watched=False)
        after = client.get("/api/history", headers={"X-Citadel-Key": TOKEN}).json()
    assert (refused, before["answers"], after["answers"], after["seq"]) == (403, [], [[said["t"], "here:map", "done"]], said["seq"])


def test_the_events_socket_needs_the_page_token(engine):
    with TestClient(app_make(engine)) as client:
        with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect("/api/events?since=0"):
            pass
        with client.websocket_connect(f"/api/events?since=1&k={TOKEN}") as socket:
            hello = receive(socket)
    assert refused.value.code == 1008
    assert hello == {"hello": {"seq": 1, "version": citadel.__version__, "pid": os.getpid()}}


def test_the_events_socket_replays_since_then_continues_live(engine):
    engine.journal.append("point", chat="mac:alpha")
    engine.journal.append("point", chat="mac:beta")
    with TestClient(app_make(engine)) as client, client.websocket_connect(f"/api/events?since=1&k={TOKEN}") as socket:
        got = [receive(socket) for _ in range(3)]  # engine.start was appended as seq 3
        engine.journal.append("watch", chat="mac:beta", on=True, by="page")
        got.append(receive(socket))
    assert [g.get("hello") or (g["seq"], g["kind"]) for g in got] == [
        {"seq": 3, "version": citadel.__version__, "pid": os.getpid()},
        (2, "point"),
        (3, "engine.start"),
        (4, "watch"),
    ]


def test_ask_opens_a_text_call_on_the_adapter_and_meters_what_it_spent(engine):
    headers = {"X-Citadel-Key": TOKEN}
    with TestClient(app_make(engine)) as client:
        answer = client.post("/api/ask", json={"text": "which chats run?"}, headers=headers).json()
        state = client.get("/api/state", headers=headers).json()
    events = [{k: v for k, v in e.items() if k not in ("seq", "t")} for e in engine.journal.read()]
    started = next(e for e in events if e["kind"] == "call.start")
    assert answer == {"spoken": "Heard: which chats run?", "deeds": [], "call": started["call"]}
    assert started == {"kind": "call.start", "call": answer["call"], "lane": "main", "adapter": "fake", "mode": "text", "model": "fake-1", "voice": "Alto", "context": 4000, "trigger": 3200}
    assert [e for e in events if e["kind"] == "usage"] == [
        {"kind": "usage", "call": answer["call"], "prompt": 1200, "completion": 40, "reasoning": None, "audio_in": None, "audio_out": None, "window": 1200, "tokens": 1240}
    ]
    metered = [[(m["limit"], m["used"]) for m in e["meters"]] for e in events if e["kind"] == "quota"]
    assert metered[-1] == [("tokens-minute", 1240), ("sessions-day", 1)]
    assert [(m["limit"], m["used"]) for m in state["quota"]["meters"]] == [("tokens-minute", 1240), ("sessions-day", 1)]
    assert (state["settings"]["adapter"], state["settings"]["voices"]) == ("fake", [{"id": "Alto", "word": "warm"}, {"id": "Bass", "word": "deep"}])


@pytest.mark.parametrize(("search", "call_it"), [("", "call stop_talking {}"), ("1", 'call tool_run {"name": "stop_talking", "args": "{}"}')])
def test_a_silenced_voice_says_nothing_more_and_keeps_its_news_until_he_speaks_and_it_answers(engine, monkeypatch, search, call_it):
    monkeypatch.setenv("CITADEL_TOOL_SEARCH", search)
    headers = {"X-Citadel-Key": TOKEN}
    waiting = lambda: engine.lanes.view()["lanes"][0]["waiting"]  # noqa: E731
    with TestClient(app_make(engine)) as client:
        silenced = client.post("/api/ask", json={"text": call_it}, headers=headers).json()
        engine.journal.append("chat.answered", chat="mac:alpha", head="the build is green", chars=18, seconds=3.0, watched=True)
        during = (client.get("/api/state", headers=headers).json()["call"]["quiet"], waiting())
        told = []
        engine.call.pass_on = lambda text: _told(told, text, engine)
        spoken = client.post("/api/ask", json={"text": "and now?"}, headers=headers).json()["spoken"]
        poll(lambda: told, "the held news being told")
        after = (client.get("/api/state", headers=headers).json()["call"]["quiet"], waiting())
    assert silenced["spoken"] == "Heard:"  # what it said before the call stands; the goodbye after it is dropped
    assert [(d["tool"], d["ok"]) for d in silenced["deeds"]] == [("stop_talking", True)]
    assert (during, spoken, told, after) == ((True, 1), "Heard: and now?", ["Held for him until now: alpha answered: <<<the build is green>>>"], (False, 0))


@pytest.mark.parametrize("muted", [False, True])
def test_what_chats_did_while_muted_or_with_no_call_is_told_as_one_line_on_his_return(engine, muted, monkeypatch, adapter_fake):
    monkeypatch.setattr(news, "GATHER", 0.0)
    monkeypatch.setattr(voice.Call, "pass_on", lambda call, text: _told(told, text, engine))
    monkeypatch.setattr(adapter_fake, "informed", [])
    told, row = [], EXAMPLES["fleet.change"]["row"]
    headers = {"X-Citadel-Key": TOKEN}
    with TestClient(app_make(engine)) as client:

        def lands(kind, **fields):
            async def append():
                engine.journal.append(kind, **fields)
                await engine.teller.step()

            client.portal.call(append)

        if muted:  # the open call ends with the mute
            client.post("/api/ask", json={"text": "hello"}, headers=headers)
            client.post("/api/mute", json={"muted": True}, headers=headers)
        lands("chat.answered", chat="mac:alpha", head="the build is green", chars=18, seconds=3.0, watched=False)
        lands("chat.halted", chat="mac:beta", how="waits", text="By month or by week?")
        lands("fleet.change", chat="mac:gamma", row={**row, "machine": "mac", "name": "gamma", "state": "working"}, changed=["state"])
        assert (told, adapter_fake.informed) == ([], [])
        client.post("/api/mute", json={"muted": False}, headers=headers)
        client.post("/api/ask", json={"text": "hello"}, headers=headers)
        silent = lambda: [text for text in adapter_fake.informed if text.startswith(news.SILENT)]  # noqa: E731 - the changed fleet map is given the same way
        poll(silent, "the silent change being given")
        typed = list(told)  # a typed line opens a call without his ear: his summary is not used up
        monkeypatch.setattr(voice.Call, "hears", True)
        engine.call.returned = True
        poll(lambda: told, "the news being told")
    assert typed == []
    assert told == ["Held for him until now: beta waits on him: <<<By month or by week?>>>; alpha finished: <<<the build is green>>>"]
    assert silent() == ["[citadel] Silent: gamma · mac · working"]


@pytest.mark.parametrize(
    ("sent", "status", "answer"),
    [
        ({"voice": "Bass"}, 200, {"adapter": "fake", "model": "fake-1", "voice": "Bass", "later": None}),
        ({"model": "fake-2"}, 200, {"adapter": "fake", "model": "fake-2", "voice": "Alto", "later": None}),
        ({"voice": "Tenor"}, 400, {"detail": "voice must be one of ['Alto', 'Bass']"}),
        ({"adapter": "nobody"}, 400, {"detail": "adapter must be one of ['fake', 'gemini']"}),
    ],
)
def test_settings_change_what_the_next_call_runs_on_and_refuse_what_the_adapter_lacks(engine, sent, status, answer):
    with TestClient(app_make(engine)) as client:
        got = client.post("/api/settings", json=sent, headers={"X-Citadel-Key": TOKEN})
    assert (got.status_code, got.json()) == (status, answer)


def test_a_change_on_an_open_call_takes_the_voice_now_and_the_model_from_the_next_call(engine, monkeypatch):
    headers = {"X-Citadel-Key": TOKEN}
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key-for-tests")
    with TestClient(app_make(engine)) as client:
        client.post("/api/ask", json={"text": "which chats run?"}, headers=headers)
        changed = client.post("/api/settings", json={"model": "fake-2", "voice": "Bass"}, headers=headers).json()
        during = client.get("/api/state", headers=headers).json()["quota"]["model"]
        heard = (engine.call.model, engine.call.voice, engine.call.llm.voice)

        async def broken(service, model, voice):
            raise RuntimeError("the session would not reconnect")

        with monkeypatch.context() as patched:
            patched.setattr(engine.adapter, "reconfigure", broken)
            failed = client.post("/api/settings", json={"voice": "Alto"}, headers=headers).json()
        client.post("/api/hangup", headers=headers)
        after = client.get("/api/state", headers=headers).json()["quota"]["model"]
        client.post("/api/ask", json={"text": "and now?"}, headers=headers)
        moved = client.post("/api/settings", json={"adapter": "gemini"}, headers=headers).json()["later"]
        kept = client.post("/api/settings", json={"voice": engine.adapter.voices[-1].id}, headers=headers).json()["later"]
        still = (engine.call.model, engine.call.voice)
    assert changed == {"adapter": "fake", "model": "fake-2", "voice": "Bass", "later": "fake-2 answers from the next call"}
    assert (during, heard, after) == ("fake-1", ("fake-1", "Bass", "Bass"), "fake-2")
    assert failed == {"adapter": "fake", "model": "fake-2", "voice": "Alto", "later": "the open call could not change (the session would not reconnect); it applies from the next call"}
    assert (moved, kept, still) == ("Gemini Live answers from the next call", "Gemini Live answers from the next call", ("fake-2", "Alto"))


@pytest.mark.parametrize(("open_call", "ended"), [("c-dead", [{"kind": "call.end", "call": "c-dead", "reason": "engine died"}]), (None, [])])
def test_a_call_the_engine_before_died_with_ends_at_the_next_start(engine, monkeypatch, open_call, ended):
    monkeypatch.setattr(engine.ledger, "state", {**FakeLedger.state, "call": open_call}, raising=False)
    with TestClient(app_make(engine)):
        pass
    kinds = [{k: v for k, v in e.items() if k not in ("seq", "t")} for e in engine.journal.read()]
    assert kinds[0]["kind"] == "engine.start", kinds
    assert [e for e in kinds if e["kind"] == "call.end"] == ended


@pytest.mark.parametrize(
    ("line", "logged"),
    [
        (f'127.0.0.1:5 - "WebSocket /api/events?since=4&k={TOKEN}" [accepted]', '127.0.0.1:5 - "WebSocket /api/events?since=4&k=[token]" [accepted]'),
        (f"GET /api/events?k={TOKEN}&since=4 key fake-key-for-tests", "GET /api/events?k=[token]&since=4 key [key]"),
        ("GET /api/state 200", "GET /api/state 200"),
    ],
)
def test_a_log_line_hides_the_page_token_and_the_key(engine, line, logged):
    from citadel.server import log_line

    assert log_line(line) == logged


def test_a_voice_sample_is_made_once_and_kept(engine):
    calls = []

    async def sample(*, key, model, voice, text):
        calls.append((voice, text))
        return b"RIFFfake-wav"

    engine.adapter.sample = sample
    headers = {"X-Citadel-Key": TOKEN}
    with TestClient(app_make(engine)) as client:
        first = client.get("/api/voice", params={"voice": "Bass"}, headers=headers)
        second = client.get("/api/voice", params={"voice": "Bass"}, headers=headers)
        unknown = client.get("/api/voice", params={"voice": "Nobody"}, headers=headers)
    assert (first.status_code, first.headers["content-type"], first.content) == (200, "audio/wav", b"RIFFfake-wav")
    assert (second.status_code, second.content) == (200, b"RIFFfake-wav")
    assert calls == [("Bass", "Good evening, my friend. I am Bass, and the citadel is listening.")]
    assert (unknown.status_code, unknown.json()["detail"]) == (400, "voice must be one of ['Alto', 'Bass']")


@pytest.mark.parametrize(
    ("failure", "status", "detail"),
    [
        (NotImplementedError("the fake adapter has no voice samples"), 501, "the fake adapter has no voice samples"),
        (TimeoutError(), 502, "The voice sample cannot be played: Fakery cannot be reached right now."),
        (RuntimeError("over the fake tokens"), 502, "The voice sample cannot be played: Fakery's free limit is used up for now."),
    ],
)
def test_a_voice_sample_that_cannot_be_made_says_why(engine, failure, status, detail):
    async def sample(*, key, model, voice, text):
        raise failure

    engine.adapter.sample = sample
    with TestClient(app_make(engine)) as client:
        got = client.get("/api/voice", params={"voice": "Alto"}, headers={"X-Citadel-Key": TOKEN})
    assert (got.status_code, got.json()["detail"]) == (status, detail)
    assert not (engine.state / "voices" / "fake" / "Alto.wav").exists()


def test_settings_naming_an_adapter_that_does_not_load_are_refused_with_its_error(engine, monkeypatch):
    from importlib.metadata import EntryPoint

    from citadel import adapter as adapters

    registered = adapters._points
    broken = EntryPoint(name="broken", value="fake_adapter:Nobody", group=adapters.GROUP)
    monkeypatch.setattr(adapters, "_points", lambda: {**registered(), "broken": broken})
    with TestClient(app_make(engine)) as client:
        got = client.post("/api/settings", json={"adapter": "broken"}, headers={"X-Citadel-Key": TOKEN})
    assert (got.status_code, got.json()["detail"]) == (
        400,
        "the voice adapter 'broken' failed to load: module 'fake_adapter' has no attribute 'Nobody'",
    )
    assert engine.settings["adapter"] == "fake"


def test_the_restart_mark_is_taken_once(tmp_path):
    from citadel.state import carry_on_mark, carry_on_take

    carry_on_mark(tmp_path, "the-page-key")
    assert (carry_on_take(tmp_path), carry_on_take(tmp_path)) == ("the-page-key", None)
    (tmp_path / "engine.json").write_text('{"key": "a-killed-engines-key"}')  # killed outright: no mark
    assert carry_on_take(tmp_path) == "a-killed-engines-key"


def poll(condition, what, seconds=5.0):
    """Waits until `condition()` holds, or fails naming `what`."""
    import time as clock

    deadline = clock.monotonic() + seconds
    while not condition():
        if clock.monotonic() > deadline:
            raise AssertionError(f"{what} did not happen within {seconds} seconds")
        clock.sleep(0.02)


def test_lanes_keep_their_own_calls_swap_the_session_behind_one_pipeline_and_come_back_after_a_restart(engine, tmp_path, adapter_fake):
    headers = {"X-Citadel-Key": TOKEN}
    adapter_fake.resumes = []
    with TestClient(app_make(engine)) as client:
        first = client.post("/api/ask", json={"text": "remember alpha"}, headers=headers).json()["call"]
        pipeline = engine.call
        made = client.post("/api/lanes", json={"name": "Builds"}, headers=headers).json()
        lane = made["focused"]
        second = client.post("/api/ask", json={"text": "remember beta", "lane": lane}, headers=headers).json()["call"]
        engine.journal.append("watch", chat="mac:alpha", on=True, by="voice")
        back = client.post("/api/focus", json={"lane": "main"}, headers=headers).json()
        engine.journal.append("chat.answered", chat="mac:alpha", head="the build is green", chars=18, seconds=3.0, watched=True)
        waiting = client.get("/api/lanes", headers=headers).json()["lanes"][1]["waiting"]
        told = []
        engine.call.pass_on = lambda text: _told(told, text, engine)
        client.post("/api/focus", json={"lane": lane}, headers=headers)
        poll(lambda: told, "the waiting news being told")
        same = engine.call is pipeline
        client.post("/api/mute", json={"muted": True}, headers=headers)
    events = [e for e in engine.journal.read() if e["kind"] in ("call.start", "call.end")]
    calls = [(e["kind"], e.get("lane") or e["reason"]) for e in events]
    assert (made["lanes"][1]["name"], back["focused"], first != second, same) == ("Builds", "main", True, True)
    assert calls == [
        ("call.start", "main"),
        ("call.end", "switched"),
        ("call.start", lane),
        ("call.end", "switched"),
        ("call.start", "main"),
        ("call.end", "switched"),
        ("call.start", lane),
        ("call.end", "muted"),
    ]
    assert [handle for _, handle in adapter_fake.resumes] == [None, "h-1", "h-2"]  # the new lane afresh, then each back from the handle it left with
    assert (waiting, told) == (1, ["Held for him until now: alpha answered: <<<the build is green>>>"])
    again = Engine(tmp_path, 4719, token=TOKEN, chats=object(), fleet=FakeFleet(), ledger=FakeLedger(), links=FakeLinks())
    assert again.lanes.view() == {
        "lanes": [{"id": "main", "name": "Citadel", "waiting": 0, "memory": 0}, {"id": lane, "name": "Builds", "waiting": 0, "memory": 0}],
        "focused": lane,
        "muted": True,
    }


def test_a_call_whose_saved_session_is_gone_starts_from_the_wake_and_a_later_loss_from_its_own_conversation(engine, adapter_fake):
    adapter_fake.resumes = []
    headers = {"X-Citadel-Key": TOKEN}
    engine.memory.change("main", "add", "findings", title="Door", text="the door code is in the blue folder")
    engine.lanes.handle_keep("main", "gone", "fake-1")
    with TestClient(app_make(engine)) as client:
        answer = client.post("/api/ask", json={"text": "remember alpha"}, headers=headers).json()["spoken"]
        saved = engine.lanes.get("main")["handle"]  # the refused one is forgotten at once, not offered again
        opened, held = [handle for _, handle in adapter_fake.resumes], list(engine.call.messages.get_messages())
        client.portal.call(engine.call._expired)
        poll(lambda: len(adapter_fake.resumes) == 2, "the session after the second loss")
        kept = engine.call.messages.get_messages() == held
        client.post("/api/lanes", json={"name": "Builds"}, headers=headers)
        engine.lanes.handle_keep("main", "gone", "fake-1")  # the tab he left holds a session the service no longer knows
        client.post("/api/focus", json={"lane": "main"}, headers=headers)
        poll(lambda: [handle for _, handle in adapter_fake.resumes][-2:] == ["gone", None], "the tab coming back afresh")
        back = (engine.lanes.get("main")["handle"], "the door code is in the blue folder" in str(engine.call.messages.get_messages()))
    anchors = [e["reason"] for e in engine.journal.read() if e["kind"] == "memory.anchor"]
    assert (answer, saved, opened, anchors[0], kept, back) == ("Heard: remember alpha", None, [None], "fresh", True, (None, True))
    assert "the door code is in the blue folder" in str(held)


def test_the_session_gets_the_fleet_map_again_with_his_next_words_after_a_change_and_only_then(engine, adapter_fake, monkeypatch):
    adapter_fake.informed = informed = []
    headers = {"X-Citadel-Key": TOKEN}
    given = lambda text: voice.TOLD + voice.MAP_AGAIN + text  # noqa: E731

    with TestClient(app_make(engine)) as client:

        def ask(text="and now?"):
            client.post("/api/ask", json={"text": text}, headers=headers)
            return len(informed)

        counts = [ask()]  # the wake held it
        engine.ledger.fleet = "alpha moved to shop"
        counts += [ask(), ask()]  # changed: once, before his line
        client.portal.call(engine.call._expired)  # a new session from the opening context, which holds the first map
        poll(lambda: len(adapter_fake.resumes) and engine.call._maps["main"] is None, "the session after a loss")
        counts += [ask(), ask()]
        monkeypatch.setenv("CITADEL_MAP", "always")
        counts += [ask()]
        monkeypatch.setenv("CITADEL_MAP", "")
        engine.ledger.fleet = "beta too"
        engine.journal.append("user.speaking", call=engine.call.id, on=False)
        silent = len(informed)
        client.portal.call(lambda: engine.journal.append("user.speaking", call=engine.call.id, on=True))
        poll(lambda: len(informed) == 4, "the map at the start of his speech")
        engine.ledger.fleet = "refused"
        engine.call.llm.seeded.clear()
        ask()
        engine.call.llm.seeded.set()
        ask()
        events = [e for e in engine.journal.read() if e["kind"] == "memory.map"]
    assert (counts, silent) == ([0, 1, 1, 2, 2, 3], 3)
    assert informed == [given(text) for text in ["alpha moved to shop"] * 3 + ["beta too"] + ["refused"] * 2]  # one the session did not take is given again
    assert [e["chars"] for e in events] == [len(text) for text in informed[:4] + informed[5:]]


async def _told(told, text, engine=None):
    told.append(text)
    for on in (True, False) if engine else ():  # the voice says it
        engine.journal.append("voice.speaking", call=engine.call.id, turn=99, on=on)


def test_a_voice_that_gives_no_answer_is_asked_again_once_and_one_that_answers_never_is(engine, monkeypatch):
    monkeypatch.setattr(voice, "ANSWER_SECONDS", 0.3)
    headers = {"X-Citadel-Key": TOKEN}
    with TestClient(app_make(engine)) as client:
        client.post("/api/ask", json={"text": "hello"}, headers=headers)
        told = []
        engine.call.tell = lambda text: _told(told, text, engine)
        client.post("/api/say", json={"text": "nothing"}, headers=headers)
        poll(lambda: told, "the voice being asked again")
        client.post("/api/ask", json={"text": "and now?"}, headers=headers)  # its settle time outlasts the wait
    errors = [e["text"] for e in engine.journal.read() if e["kind"] == "error"]
    assert (told, errors) == (["He spoke and you gave no answer. Answer his last words now, with a tool when they need one."], [])


@pytest.mark.parametrize(
    ("method", "path", "sent", "status", "detail"),
    [
        ("post", "/api/ask", {"text": "hi", "lane": "l-nobody"}, 404, "no lane 'l-nobody'"),
        ("post", "/api/focus", {"lane": "l-nobody"}, 404, "no such lane"),
        ("post", "/api/focus", {}, 400, "lane must be text"),
        ("delete", "/api/lanes/main", None, 400, "the last tab cannot be closed"),
        ("patch", "/api/lanes/main", {"name": "x" * 41}, 400, "a tab's name is at most 40 characters"),
        ("patch", "/api/lanes/l-nobody", {"name": "x"}, 404, "no such lane"),
        ("post", "/api/lanes", {"name": ""}, 400, "a tab needs a name"),
        ("post", "/api/mute", {"muted": "yes"}, 400, "muted must be true or false"),
    ],
)
def test_a_lane_change_the_engine_refuses_says_why(engine, method, path, sent, status, detail):
    with TestClient(app_make(engine)) as client:
        got = client.request(method.upper(), path, json=sent, headers={"X-Citadel-Key": TOKEN})
        lanes = client.get("/api/lanes", headers={"X-Citadel-Key": TOKEN}).json()
    assert (got.status_code, got.json()["detail"], lanes["focused"], len(lanes["lanes"])) == (status, detail, "main", 1)


def test_closing_the_focused_lane_takes_the_call_to_its_left_neighbour_and_renaming_shows_in_the_tabs(engine):
    headers = {"X-Citadel-Key": TOKEN}
    with TestClient(app_make(engine)) as client:
        lane = client.post("/api/lanes", json={"name": "Builds"}, headers=headers).json()["focused"]
        client.post("/api/ask", json={"text": "hello"}, headers=headers)
        renamed = client.patch("/api/lanes/main", json={"name": "Home"}, headers=headers).json()
        closed = client.delete(f"/api/lanes/{lane}", headers=headers).json()
        call_lane = engine.call.lane
        client.post("/api/hangup", headers=headers)
    assert [one["name"] for one in renamed["lanes"]] == ["Home", "Builds"]
    assert (closed, call_lane) == ({"lanes": [{"id": "main", "name": "Home", "waiting": 0, "memory": 0}], "focused": "main", "muted": False}, "main")
    assert engine.lanes.muted is True  # hanging up is muting


def test_a_window_past_the_line_compacts_the_lane_and_starts_its_session_afresh(engine, adapter_fake, monkeypatch):
    headers = {"X-Citadel-Key": TOKEN}
    monkeypatch.setenv("CITADEL_COMPACT_AT", "1200")  # every fake answer reports a window of 1200
    adapter_fake.resumes = []
    monkeypatch.setattr(type(adapter_fake), "answer", {"wishes": [{"n": 0, "title": "Ship lanes", "text": "tabs of conversations", "asked": 1, "shown": 0, "words": "", "says": "nothing"}], "remove": [], "next": ""})
    with TestClient(app_make(engine)) as client:
        for n in range(3):
            client.post("/api/ask", json={"text": f"turn {n}"}, headers=headers)
            if n == 1:
                after_two = list(adapter_fake.resumes)
        poll(lambda: adapter_fake.resumes, "the fresh session after compaction")
        compacted = next(e for e in engine.journal.read() if e["kind"] == "memory.compact")
        client.post("/api/hangup", headers=headers)
    assert after_two == []
    assert [handle for _, handle in adapter_fake.resumes] == [None]
    assert (compacted["lane"], compacted["window"], engine.call_view()) == ("main", 1200, None)
    assert engine.memory.lines("main") != []


class Refused(Exception):
    code = 429


def _due(engine, adapter_fake, monkeypatch, refusals):
    """A lane whose last call ended after its last compaction, the text call going through the real adapter's
    retry: `refusals` 429s, then the answer, held until the returned gate is set."""
    from citadel.adapter.gemini import Gemini

    asked, gate = [], threading.Event()

    class Models:
        async def generate_content(self, *, model, contents, config):
            asked.append(config.system_instruction)
            if config.system_instruction != compaction.SYSTEM:
                return SimpleNamespace(text='{"write": []}')
            if asked.count(compaction.SYSTEM) <= refusals:
                raise Refused("429 RESOURCE_EXHAUSTED. Please retry in 0.05s.")
            while not gate.is_set():
                await asyncio.sleep(0.01)
            wish = {"n": 0, "title": "Ship lanes", "text": "tabs of conversations", "asked": 1, "shown": 0, "words": "", "says": "nothing"}
            return SimpleNamespace(text=json.dumps({"wishes": [wish], "next": ""}))

    monkeypatch.setattr("google.genai.Client", lambda api_key: SimpleNamespace(aio=SimpleNamespace(models=Models())))
    monkeypatch.setattr(type(adapter_fake), "text", lambda self, *args, **more: Gemini().text(*args, **more))
    adapter_fake.resumes = []
    return asked, gate


@pytest.mark.parametrize("meanwhile", ["stays", "hangs_up", "switches", "calls_again", "resets", "engine_stops"])
def test_a_call_on_a_due_lane_opens_at_once_and_its_compaction_outlives_it(engine, adapter_fake, monkeypatch, meanwhile):
    headers = {"X-Citadel-Key": TOKEN}
    asked, gate = _due(engine, adapter_fake, monkeypatch, refusals=1)
    monkeypatch.setattr(engine.ledger, "wake", lambda rows, budget, history=True, closing=False, frontier=(), turns=None: "\n".join([*frontier, *(turns or [])]))
    held = ""
    with TestClient(app_make(engine)) as client:
        client.post("/api/ask", json={"text": "first call"}, headers=headers)
        client.post("/api/hangup", headers=headers)
        client.post("/api/mute", json={"muted": False}, headers=headers)
        engine.lanes.handle_drop("main")  # the provider's handle has run out: the lane starts from its wake
        adapter_fake.resumes = []
        answer = client.post("/api/ask", json={"text": "said meanwhile"}, headers=headers)  # the text call is still held
        assert (answer.status_code, answer.json()["spoken"], adapter_fake.resumes) == (200, "Heard: said meanwhile", [])
        poll(lambda: asked.count(compaction.SYSTEM) == 2, "the refused text call being asked again", 10)
        if meanwhile == "hangs_up":
            client.post("/api/hangup", headers=headers)
        elif meanwhile == "switches":
            client.post("/api/lanes", json={"name": "Builds"}, headers=headers)
        elif meanwhile == "calls_again":
            client.post("/api/hangup", headers=headers)
            engine.lanes.handle_drop("main")
            client.post("/api/ask", json={"text": "called again"}, headers=headers)
        elif meanwhile == "resets":
            client.post("/api/lanes/main/reset", headers=headers)
        if meanwhile != "engine_stops":
            gate.set()
            if meanwhile in ("stays", "calls_again"):
                poll(lambda: adapter_fake.resumes, "the fresh session after compaction", 10)
                held = engine.call.messages.get_messages()[0]["content"]
            elif meanwhile != "resets":
                poll(lambda: engine.memory.view("main")["compacted_seq"], "the compaction being stored", 10)
            time.sleep(0.3)
            client.post("/api/hangup", headers=headers)
    gate.set()
    events = list(engine.journal.read())
    assert [e["text"] for e in events if e["kind"] == "error"] == []
    compacted = [e for e in events if e["kind"] == "memory.compact"]
    stored = [item["text"].split(" Last heard")[0] for item in engine.memory.view("main")["goals"]]
    assert asked.count(compaction.SYSTEM) == 2  # the refusal and its retry: no second compaction over the same stretch
    fresh = [handle for _, handle in adapter_fake.resumes]
    if meanwhile in ("resets", "engine_stops"):
        assert (compacted, stored, fresh) == ([], [], [None] if meanwhile == "resets" else [])  # the reset's new, empty session
    else:
        assert (len(compacted), stored, fresh) == (1, ["tabs of conversations"], [] if meanwhile == "hangs_up" else [None])  # switches: the new lane's session
    if held:
        assert "Ship lanes: tabs of conversations" in held and "He: said meanwhile" in held


def test_the_memories_about_a_chat_follow_it_however_it_got_its_name(engine):
    engine.memories.write("Demo day", "The demo is on Friday.", about="unnamed chat")
    engine.journal.append("chat.renamed", chat="mac:019f0000-0000-7000-8000-00000000000a", now="mac:shop")
    assert engine.memories.get("Demo day").about == "shop"


def test_the_memories_are_listed_opened_and_forgotten_by_the_page_key_alone(engine):
    headers = {"X-Citadel-Key": TOKEN}
    engine.memories.write("Demo day", "The demo is on Friday.", "The demo is on Friday at ten.", "alpha")
    (engine.memories.directory / "torn.md").write_text("no header")
    with TestClient(app_make(engine)) as client:
        refused = [client.request(method, path).status_code for method, path in (("GET", "/api/memories"), ("GET", "/api/memory?name=Demo day"), ("DELETE", "/api/memory?name=Demo day"))]
        listed = client.get("/api/memories", headers=headers).json()
        seeded = client.get("/api/state", headers=headers).json()["memories"]
        opened = client.get("/api/memory", params={"name": "Demo day"}, headers=headers).json()
        near = client.delete("/api/memory", params={"name": "Demo"}, headers=headers)
        left = client.delete("/api/memory", params={"name": "Demo day"}, headers=headers).json()
        gone = client.get("/api/memory", params={"name": "Demo day"}, headers=headers)
    assert refused == [403, 403, 403]
    row = {"name": "Demo day", "line": "The demo is on Friday.", "about": "alpha", "t": listed["kept"][0]["t"]}
    broken = [{"file": "torn.md", "why": "it has no header between --- lines"}]
    assert listed == seeded == {"kept": [row], "broken": broken}
    assert opened == {**row, "text": "The demo is on Friday at ten."}
    assert (near.status_code, near.json()["detail"]) == (404, "no memory is called 'Demo'")
    assert left == {"kept": [], "broken": broken}
    assert gone.status_code == 404
    assert [(e["name"], e["by"]) for e in engine.journal.read() if e["kind"] == "memory.forget"] == [("Demo day", "page")]


@pytest.mark.parametrize("changed", [True, False])
def test_a_tab_come_back_to_is_given_the_memories_again_when_one_changed_meanwhile(engine, changed):
    headers = {"X-Citadel-Key": TOKEN}
    engine.memories.write("Demo day", "The demo is on Friday.")
    with TestClient(app_make(engine)) as client:
        client.post("/api/ask", json={"text": "hello"}, headers=headers)
        lane = client.post("/api/lanes", json={"name": "Builds"}, headers=headers).json()["focused"]
        client.post("/api/ask", json={"text": "hello", "lane": lane}, headers=headers)
        kept = engine.memories.get("Demo day")
        for stamp in ("written", "changed"):  # long before he left the first tab
            kept.head[stamp] = "2025-01-01T08:00:00+00:00"
        engine.memories._save(kept)
        if changed:
            engine.memories.write("Demo day", "The demo is on Monday.")
        call = engine.call
        client.post("/api/focus", json={"lane": "main"}, headers=headers)
        poll(lambda: not [t for t in call._tasks if t.get_coro().__name__ == "_remind"], "the reminder's end")
        client.post("/api/ask", json={"text": "when is it?"}, headers=headers)  # behind the reminder in the same queue
        held = [m["content"] for m in call.messages.get_messages() if isinstance(m, dict) and "Your memories changed" in str(m.get("content"))]
    lines = "[citadel] Your memories changed while this conversation rested; these lines replace the ones you held.\nYour memories, one line each, newest use first; memory_open gives the whole text:\n- Demo day: The demo is on Monday."
    assert held == ([lines] if changed else [])


def test_a_page_is_told_what_the_engine_hears_and_a_shell_is_not(engine):
    headers = {"X-Citadel-Key": TOKEN}
    with TestClient(app_make(engine)) as client:
        with client.websocket_connect(f"/api/events?since=9&k={TOKEN}&page=1") as page, client.websocket_connect(f"/api/events?since=9&k={TOKEN}") as shell:
            receive(page), receive(shell)  # each one's hello
            first = receive(page)
            assert client.post("/api/microphone", headers=headers, json={"name": 7}).status_code == 400
            named = client.post("/api/microphone", headers=headers, json={"name": "Desk Microphone"}).json()
            told = receive(page)
            engine.journal.append("point", chat=None)
            assert receive(shell)["kind"] == "point"
        state = client.get("/api/state", headers=headers).json()["hearing"]
    nothing = {"microphone": None, "level": None, "state": "well", "text": ""}
    assert first == {"hearing": nothing}
    assert (named, told, state) == ({**nothing, "microphone": "Desk Microphone"}, {"hearing": {**nothing, "microphone": "Desk Microphone"}}, {**nothing, "microphone": "Desk Microphone"})
