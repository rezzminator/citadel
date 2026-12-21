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
    async def run(self):
        await asyncio.Event().wait()

    def rows(self):
        return {}

    def failures(self):
        return []


class FakeLedger:
    state = {"orders": [], "notes": [], "storylines": {}, "watches": [], "last_turns": []}


class FakeCall:
    """A text call whose voice answers every typed line with one deed and one spoken turn."""

    id, mode, model, voice, window = CALL, "text", "models/gemini-4-live", "Charon", None

    def __init__(self, journal):
        self.journal = journal

    async def say(self, text):
        j = self.journal
        j.append("user.typed", call=CALL, turn=1, text=text)
        j.append("deed.start", call=CALL, deed=1, tool="fleet", args={}, chat=None)
        j.append("deed.end", call=CALL, deed=1, tool="fleet", ok=True, seconds=0.25, result="alpha", full=None, error=None)
        j.append("voice.words", call=CALL, turn=2, text="Alpha is running.", add="Alpha is running.")
        j.append("voice.speaking", call=CALL, turn=2, on=False)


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
def engine(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-tests")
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


def test_ask_answers_what_the_voice_said_and_did(engine, monkeypatch):
    async def text_call():
        return FakeCall(engine.journal)

    monkeypatch.setattr(engine, "text_call", text_call)
    with TestClient(app_make(engine)) as client:
        answer = client.post("/api/ask", json={"text": "which chats run?"}, headers={"X-Citadel-Key": TOKEN})
    assert answer.json() == {
        "spoken": "Alpha is running.",
        "deeds": [{"tool": "fleet", "chat": None, "ok": True, "seconds": 0.25}],
        "call": CALL,
    }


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
