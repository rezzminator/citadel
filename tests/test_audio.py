"""The call as the owner has it: a real engine on a port, a real WebRTC line, recorded speech."""

import asyncio
import contextlib
import socket
import time
import wave
from pathlib import Path

import httpx
import uvicorn
import pytest
from microphone import RATE, Microphone, at_level, hiss, samples_of
from test_server import TOKEN, FakeFleet, FakeLedger, FakeLinks

from citadel import compaction, hearing, voice
from citadel.server import Engine, app_make
from citadel.told import handed_words

SPEECH = Path(__file__).parent / "fixtures" / "speech.wav"


@contextlib.asynccontextmanager
async def served(state):
    """An engine serving `state` on a free port, a client with its page key, and what stops the engine."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    engine = Engine(state, port, token=TOKEN, chats=object(), fleet=FakeFleet(), ledger=FakeLedger(), links=FakeLinks())
    server = uvicorn.Server(uvicorn.Config(app_make(engine), host="127.0.0.1", port=port, log_config=None, timeout_graceful_shutdown=1))
    running = asyncio.ensure_future(server.serve())

    async def stop():
        server.should_exit = True
        await running

    await until(lambda: server.started, "the engine serving", engine)
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", headers={"X-Citadel-Key": TOKEN}, timeout=20) as http:
        try:
            yield engine, http, stop
        finally:
            await stop()


async def until(holds, what, engine, seconds=15.0):
    deadline = asyncio.get_running_loop().time() + seconds
    while not holds():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"{what} did not happen within {seconds} s; the journal: {[(e['kind'], e.get('reason')) for e in engine.journal.read()][-12:]}")
        await asyncio.sleep(0.02)


def heard(engine):
    """Each spoken turn the voice answered: (its lane, his words, the voice's words)."""
    lanes, said, turns = {}, {}, []
    for event in engine.journal.read():
        if event["kind"] == "call.start":
            lanes[event["call"]] = event["lane"]
        elif event["kind"] == "user.words" and event["final"]:
            said[event["call"]] = event["text"]
        elif event["kind"] == "voice.words":
            turns.append((lanes[event["call"]], said.pop(event["call"], None), event["text"]))
    return turns


class Word:
    """The spotter's seam: hears the word in the first piece that comes after `said` is set."""

    said = False

    def reset(self):
        pass

    def hears(self, pcm):
        heard, self.said = self.said, False
        return heard


def test_his_speech_is_heard_and_answered_in_every_tab_through_switches_a_reset_mutes_and_restarts_and_never_while_muted(tmp_path, monkeypatch, adapter_fake):
    monkeypatch.setenv("CITADEL_ADAPTER", "fake")
    turn = ("his words", "Heard: his words")
    told, pass_on = [], voice.Call.pass_on
    monkeypatch.setattr("fake_adapter.Service.told", staticmethod(lambda text: "It is green."))  # the voice says a chat's message

    async def telling(call, text):
        told.append((text, len(heard(call.engine))))  # with how many answers he had heard by then
        await pass_on(call, text)

    monkeypatch.setattr(voice.Call, "pass_on", telling)

    quiet = tmp_path / "quiet.wav"  # longer than the ear keeps, so the word's replay holds nothing said before it
    with wave.open(str(quiet), "wb") as file:
        file.setparams((1, 2, RATE, 0, "NONE", ""))
        file.writeframes(bytes(2 * RATE * 2))

    async def speak(engine, microphone, word=False):
        before, played = len(heard(engine)), microphone.heard
        if word:  # muted: what he says goes nowhere, until the word
            await until(lambda: engine.asleep, "the line sleeping", engine)
            await microphone.say(SPEECH)
            assert (engine.call, len(heard(engine))) == (None, before)
            await microphone.say(quiet)
            adapter_fake.seeds = False  # the new session takes input only once he has finished: only the ear's replay can give it his words
            engine.spotter.said = True
            await microphone.say(SPEECH)
            await until(lambda: engine.call, "the word unmuting", engine)
            assert not told, f"news told before he was answered: {told}"
            adapter_fake.seeds = True
            engine.call.llm.seeded.set()
        else:
            await microphone.say(SPEECH)
        await until(lambda: len(heard(engine)) > before and not engine.call.voice_on, "an answer to his speech", engine)
        await until(lambda: microphone.heard > played, "the answer's audio reaching the page", engine)

    async def scene():
        async with served(tmp_path) as (engine, http, _):
            engine.spotter = Word()
            async with Microphone(http) as microphone:
                await until(lambda: engine.call, "the call opening", engine)
                await speak(engine, microphone)
                lane = (await http.post("/api/lanes", json={"name": "Builds"})).json()["focused"]
                await http.post("/api/focus", json={"lane": "main"})
                await http.post("/api/focus", json={"lane": lane})  # three switches at once, as a drag past a tab makes them
                await speak(engine, microphone)
                await http.post(f"/api/lanes/{lane}/reset")
                await speak(engine, microphone)
                await http.post("/api/mute", json={"muted": True})
                await http.post("/api/tell", json={"sender": "build", "text": "it is green"})  # lands while muted
                before = len(heard(engine))
                await speak(engine, microphone, word=True)
                await until(lambda: told, "the news that waited being told", engine)
                assert told == [(handed_words({"t": time.time(), "sender": "build", "text": "it is green"}), before + 1)]
                await until(lambda: len(heard(engine)) > before + 1 and not engine.call.voice_on, "the message being said", engine)
                told.clear()
                await http.post("/api/mute", json={"muted": True})
                await http.post("/api/focus", json={"lane": "main"})
                await http.post("/api/mute", json={"muted": False})  # the button, on the other tab
                await speak(engine, microphone)
                await http.post("/api/mute", json={"muted": True})
            async with Microphone(http) as microphone:  # a page opened while muted
                await speak(engine, microphone, word=True)
                await http.post("/api/mute", json={"muted": True})
        async with served(tmp_path) as (engine, http, stop), Microphone(http) as microphone:  # a restart while muted
            engine.spotter = Word()
            await speak(engine, microphone, word=True)
            await stop()  # with the page's line still open
            assert not told, f"a message already said was passed on again: {told}"
            return lane, heard(engine), [e["reason"] for e in engine.journal.read() if e["kind"] == "call.end"], [e["text"] for e in engine.journal.read() if e["kind"] == "error"]

    lane, turns, ends, errors = asyncio.run(scene())
    assert turns == [("main", *turn), (lane, *turn), (lane, *turn), (lane, *turn), (lane, None, "Heard: It is green."), ("main", *turn), ("main", *turn), ("main", *turn)]
    assert ends == ["switched", "switched", "switched", "reset", "muted", "muted", "muted", "muted", "engine stop"]
    assert errors == []


def stops(engine):
    return sum(e["kind"] == "user.speaking" and not e["on"] for e in engine.journal.read())


def hearings(engine):
    return [(e["state"], e["microphone"]) for e in engine.journal.read() if e["kind"] == "hearing"]


@pytest.mark.parametrize(
    ("level", "stall", "frozen", "judged"),
    [
        (-30, 0, 0, []),
        (-60, 0, 0, [("quiet", "Desk Microphone")]),  # the evening he was not heard: below the bound Silero ships with
        (-30, 1.5, 0, []),  # a loaded machine held the line up mid-sentence: still one turn
        (-30, 0, 1.5, []),  # and the engine
    ],
)
def test_his_sentence_is_one_turn_heard_and_answered_however_quiet_it_arrives(tmp_path, monkeypatch, adapter_fake, level, stall, frozen, judged):
    monkeypatch.setenv("CITADEL_ADAPTER", "fake")
    monkeypatch.setattr(hearing, "QUIET_SPEECH", 0.1)  # one faint sentence, of which the detector takes little, stands for the several seconds

    async def scene():
        async with served(tmp_path) as (engine, http, _), Microphone(http) as microphone:
            await http.post("/api/microphone", json={"name": "Desk Microphone"})
            microphone.track.room = hiss(-70)
            await until(lambda: engine.call and (engine.hearing.level or -120) > -90, "the room being heard", engine)
            said = at_level(samples_of(SPEECH), level)
            half = len(said) * 2 // 5  # inside a word
            await microphone.say(said[:half])
            microphone.track.stall = stall
            time.sleep(frozen)
            await microphone.say(said[half:])
            await until(lambda: engine.hearing.level < -60 and not engine.call.user_on, "the end of his speech", engine)
            await until(lambda: len(heard(engine)) == stops(engine) and not engine.call.voice_on, "an answer to every turn", engine)
            return heard(engine), hearings(engine)

    assert asyncio.run(scene()) == ([("main", "his words", "Heard: his words")], judged)


def test_a_line_that_goes_still_in_the_middle_of_a_word_ends_his_turn(tmp_path, monkeypatch, adapter_fake):
    monkeypatch.setenv("CITADEL_ADAPTER", "fake")
    monkeypatch.setattr(hearing, "LAST", 0.6)

    async def scene():
        async with served(tmp_path) as (engine, http, _), Microphone(http) as microphone:
            microphone.track.room = hiss(-70)
            await until(lambda: engine.call and (engine.hearing.level or -120) > -90, "the room being heard", engine)
            said = at_level(samples_of(SPEECH), -30)
            await microphone.say(said[: len(said) * 2 // 5])
            microphone.track.stall = 60
            await until(lambda: heard(engine), "an answer to what he said", engine)
            return heard(engine)

    assert asyncio.run(scene()) == [("main", "his words", "Heard: his words")]


def test_a_microphone_that_roars_or_dies_is_named_and_a_session_that_does_not_react_is_replaced(tmp_path, monkeypatch, adapter_fake):
    monkeypatch.setenv("CITADEL_ADAPTER", "fake")
    monkeypatch.setattr(hearing, "REACT_SECONDS", 0.5)

    async def scene():
        async with served(tmp_path) as (engine, http, _), Microphone(http) as microphone:
            await http.post("/api/microphone", json={"name": "Desk Microphone"})
            for room, state in ((hiss(-70), "well"), (hiss(-9), "roaring"), (hiss(-70), "well"), (hiss(-70) * 0, "silent"), (hiss(-70), "well")):
                microphone.track.room = room
                await until(lambda: (engine.hearing.state, (engine.hearing.level or -120) > -90) == (state, state != "silent"), f"the microphone judged {state}", engine)
            adapter_fake.deaf, before = True, len(adapter_fake.resumes)
            await microphone.say(SPEECH)
            await until(lambda: heard(engine), "his words said again to a new session", engine)
            view = (await http.get("/api/state")).json()["hearing"]
            return heard(engine), hearings(engine), len(adapter_fake.resumes) - before, (view["microphone"], view["state"], view["text"])

    turns, judged, sessions, view = asyncio.run(scene())
    assert turns == [("main", "his words", "Heard: his words")]
    assert judged == [(state, "Desk Microphone") for state in ("roaring", "well", "silent", "well")]
    assert (sessions, view) == (1, ("Desk Microphone", "well", ""))


def test_cut_words_and_a_session_that_does_not_react_at_once_end_in_one_fresh_session_that_hears_him(tmp_path, monkeypatch, adapter_fake):
    monkeypatch.setenv("CITADEL_ADAPTER", "fake")
    monkeypatch.setattr(hearing, "REACT_SECONDS", 0.5)

    async def scene():
        async with served(tmp_path) as (engine, http, _), Microphone(http) as microphone:
            microphone.track.room = hiss(-70)
            await until(lambda: engine.call and (engine.hearing.level or -120) > -90, "the room being heard", engine)
            adapter_fake.deaf, before = True, len(adapter_fake.resumes)
            await microphone.say(SPEECH)
            await until(lambda: stops(engine) == 1, "the end of his speech", engine)
            assert heard(engine) == []
            engine.call._babbled("nobody said this " * 20, 1.0)
            await until(lambda: heard(engine) and not (engine.call.voice_on or engine.call._tasks), "an answer, and every restart over", engine)
            return heard(engine), len(adapter_fake.resumes) - before, engine.call._handle() is not None

    assert asyncio.run(scene()) == ([("main", "his words", "Heard: his words")], 1, True)


def test_a_mute_before_the_session_reacted_opens_no_session_and_says_nothing_again(tmp_path, monkeypatch, adapter_fake):
    monkeypatch.setenv("CITADEL_ADAPTER", "fake")
    monkeypatch.setattr(hearing, "REACT_SECONDS", 1.0)

    listened = []

    class Loudness(Word):
        def hears(self, pcm):
            listened.append(hearing.level_of(pcm))
            return False

    async def scene():
        async with served(tmp_path) as (engine, http, _), Microphone(http) as microphone:
            microphone.track.room = hiss(-70)
            await until(lambda: engine.call and (engine.hearing.level or -120) > -90, "the room being heard", engine)
            adapter_fake.deaf, before = True, len(adapter_fake.resumes)
            await microphone.say(SPEECH)
            await until(lambda: stops(engine) == 1, "the end of his speech", engine)
            assert engine.call.listener.owed
            engine.spotter = Loudness()
            await http.post("/api/mute", json={"muted": True})
            await microphone.say(hiss(-70, 2))  # past the time the session had to react
            muted = (engine.call, engine.asleep.llm.resting, len(adapter_fake.resumes) - before, max(listened) < -60)  # the wake word's ear got the room, not his words again
            await http.post("/api/mute", json={"muted": False})
            await microphone.say(SPEECH)
            await until(lambda: heard(engine), "an answer once unmuted", engine)
            return muted, heard(engine)

    assert asyncio.run(scene()) == ((None, True, 0, True), [("main", "his words", "Heard: his words")])


def test_a_compaction_running_when_he_mutes_runs_to_its_end_and_is_stored_once(tmp_path, monkeypatch, adapter_fake):
    monkeypatch.setenv("CITADEL_ADAPTER", "fake")
    monkeypatch.setenv("CITADEL_COMPACT_AT", "1200")  # every answer of the fake costs 1200
    asked = []

    async def scene():
        gate = asyncio.Event()

        async def text(self, key, system, user, schema, think=None):
            if system != compaction.SYSTEM:
                return {"write": []}
            asked.append(user)
            await gate.wait()
            wish = {"n": 0, "title": "Ship lanes", "text": "tabs of conversations", "asked": 1, "shown": 0, "words": "", "says": "nothing"}
            return {"wishes": [wish], "next": ""}

        monkeypatch.setattr(type(adapter_fake), "text", text)
        async with served(tmp_path) as (engine, http, _), Microphone(http) as microphone:
            await until(lambda: engine.call, "the call opening", engine)
            for said in range(1, 4):
                await microphone.say(SPEECH)
                await until(lambda: len(heard(engine)) == said and not engine.call.voice_on, "an answer to his speech", engine)
            await until(lambda: asked, "the compaction starting", engine)
            await http.post("/api/mute", json={"muted": True})
            gate.set()
            await until(lambda: engine.memory.view("main")["compacted_seq"], "the compaction being stored", engine, 5.0)
            return [item["title"] for item in engine.memory.view("main")["goals"]], len(asked)

    assert asyncio.run(scene()) == (["Ship lanes"], 1)
