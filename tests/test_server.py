import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import citadel
from citadel.server import Engine, app_make

TOKEN = "page-token-for-tests"
CALL = "c-test"


class FakeFleet:
    def snapshot(self):
        pass

    async def listed(self):
        pass

    async def run(self):
        await asyncio.Event().wait()

    def rows(self):
        return {}

    def failures(self):
        return []


class FakeLedger:
    state = {"orders": [], "notes": [], "storylines": {}, "watches": [], "last_turns": []}

    def wake(self, rows, budget, history=True, closing=False):
        return "The fleet is quiet."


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
    return Engine(tmp_path, 4719, token=TOKEN, chats=object(), fleet=FakeFleet(), ledger=FakeLedger())


@pytest.mark.parametrize(
    "headers, status, field",
    [({"X-Citadel-Key": TOKEN}, 200, ("seq", 1)), ({}, 403, ("detail", "the page token is missing or wrong")), ({"X-Citadel-Key": "wrong"}, 403, ("detail", "the page token is missing or wrong"))],
)
def test_a_route_needs_the_page_token(engine, headers, status, field):
    with TestClient(app_make(engine)) as client:
        answer = client.get("/api/state", headers=headers)
    name, value = field
    assert (answer.status_code, answer.json()[name]) == (status, value)


def test_the_events_socket_needs_the_page_token(engine):
    with TestClient(app_make(engine)) as client:
        with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect("/api/events?since=0"):
            pass
        with client.websocket_connect(f"/api/events?since=1&k={TOKEN}") as socket:
            hello = receive(socket)
    assert refused.value.code == 1008
    assert hello == {"hello": {"seq": 1, "version": citadel.__version__}}


def test_the_events_socket_replays_since_then_continues_live(engine):
    engine.journal.append("point", chat="mac:alpha")
    engine.journal.append("point", chat="mac:beta")
    with TestClient(app_make(engine)) as client, client.websocket_connect(f"/api/events?since=1&k={TOKEN}") as socket:
        got = [receive(socket) for _ in range(3)]  # engine.start was appended as seq 3
        engine.journal.append("watch", chat="mac:beta", on=True, by="page")
        got.append(receive(socket))
    assert [g.get("hello") or (g["seq"], g["kind"]) for g in got] == [
        {"seq": 3, "version": citadel.__version__},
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
    assert started == {"kind": "call.start", "call": answer["call"], "adapter": "fake", "mode": "text", "model": "fake-1", "voice": "Alto", "context": 4000, "trigger": 3200}
    assert [e for e in events if e["kind"] == "usage"] == [
        {"kind": "usage", "call": answer["call"], "prompt": 1200, "completion": 40, "reasoning": None, "audio_in": None, "audio_out": None, "window": 1200, "tokens": 1240}
    ]
    metered = [[(m["limit"], m["used"]) for m in e["meters"]] for e in events if e["kind"] == "quota"]
    assert metered[-1] == [("tokens-minute", 1240), ("sessions-day", 1)]
    assert [(m["limit"], m["used"]) for m in state["quota"]["meters"]] == [("tokens-minute", 1240), ("sessions-day", 1)]
    assert (state["settings"]["adapter"], state["settings"]["voices"]) == ("fake", [{"id": "Alto", "word": "warm"}, {"id": "Bass", "word": "deep"}])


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
        (TimeoutError(), 502, "TimeoutError"),
        (RuntimeError("over the fake tokens"), 502, "Fakery's free limit is used up: over the fake tokens"),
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
    from citadel.server import CARRY_ON, carry_on_take

    (tmp_path / CARRY_ON).touch()
    assert (carry_on_take(tmp_path), carry_on_take(tmp_path)) == (True, False)
