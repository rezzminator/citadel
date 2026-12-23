import asyncio
from types import SimpleNamespace

import pytest

from citadel import compaction, remember
from citadel.journal import Journal
from citadel.ledger import Ledger
from citadel.memories import Memories
from citadel.memory import Memory

NOTHING = {"add": [], "edit": [], "remove": [], "next": ""}
SAID = "My brother Tomas looks after the servers."


@pytest.fixture
def engine(tmp_path):
    """An engine whose text model answers `answers["memories"]` to the look for memories; an exception is raised."""
    journal, asked, answers = Journal(tmp_path / "journal"), [], {"memories": {"write": []}, "frontier": NOTHING}

    async def text(key, system, user, schema, think=None):
        which = "memories" if schema is remember.SCHEMA else "frontier"
        asked.append((which, user))
        if isinstance(answers[which], Exception):
            raise answers[which]
        return answers[which]

    return SimpleNamespace(
        journal=journal, memory=Memory(journal, tmp_path / "memory"), memories=Memories(journal, tmp_path / "memories"),
        ledger=Ledger(journal, tmp_path / "ledger.json"), fleet=SimpleNamespace(rows=lambda: {}), adapter=SimpleNamespace(text=text),
        key="k", call=SimpleNamespace(id="c-1", window=1), asked=asked, answers=answers,
    )


def say(engine, *lines):
    for n, line in enumerate(lines):
        engine.journal.append("user.typed", call="c-1", turn=n, text=line)


def item(**changed):
    return {"quote": SAID, "name": "Server keeper", "line": "His brother Tomas looks after the servers.", "text": "Ask Tomas about the servers.", "about": "", **changed}


def errors(engine):
    return [(e["where"], e["text"], e.get("over", False)) for e in engine.journal.read() if e["kind"] == "error"]


def looked(engine):
    return [user for which, user in engine.asked if which == "memories"]


def test_a_compaction_writes_the_memories_the_voice_missed_and_its_wake_holds_them(engine):
    engine.memories.write("Demo day", "The demo is on Friday.", "At ten.")
    engine.memories.write("Old plan", "He wants weeks.")
    engine.memories.forget("Old plan")
    say(engine, SAID)
    engine.answers["memories"] = {"write": [item()]}
    wake = asyncio.run(compaction.run(engine, "main"))
    assert "- Server keeper: His brother Tomas looks after the servers.\n- Demo day: The demo is on Friday." in wake
    written = [(e["name"], e["by"]) for e in engine.journal.read() if e["kind"] == "memory.write"]
    assert written[-1] == ("Server keeper", "compaction")
    [user] = looked(engine)
    assert "The demo is on Friday.\n\nAt ten." in user
    assert user.endswith(f"\n\nForgotten at his word:\n- Old plan: He wants weeks.\n\nThe transcript:\nHe: {SAID}")


@pytest.mark.parametrize(
    ("changed", "kept"),
    [
        ({}, True),
        ({"quote": "My brother Anton looks after them."}, False),  # nobody said it
        ({"quote": "Your brother looks after the servers."}, False),  # only the voice did
        ({"quote": "servers"}, False),
        ({"name": "Old plan"}, False),  # he had it forgotten
        ({"text": "The password is bluehorse"}, False),
        ({"name": "Servers"}, False),
    ],
)
def test_an_item_is_written_only_on_his_or_a_chats_own_words(engine, changed, kept):
    engine.memories.write("Old plan", "He wants weeks.")
    engine.memories.forget("Old plan")
    transcript = f"He: {SAID}\nYou: Your brother looks after the servers."
    assert remember.apply(engine.memories, {"write": [item(**changed)]}, transcript, set()) == int(kept)
    assert [one.name for one in engine.memories.all()[0]] == (["Server keeper"] if kept else [])


def test_only_a_memory_shown_whole_is_corrected(engine):
    engine.memories.write("Server keeper", "His sister looks after the servers.", "Details.")
    assert remember.apply(engine.memories, {"write": [item()]}, f"He: {SAID}", set()) == 0
    assert engine.memories.get("Server keeper").text == "Details."
    assert remember.apply(engine.memories, {"write": [item()]}, f"He: {SAID}", {"server-keeper"}) == 1
    assert engine.memories.get("Server keeper").text == "Ask Tomas about the servers."


def test_a_look_that_fails_is_journaled_never_stops_the_compaction_and_reads_the_same_words_next_time(engine):
    say(engine, SAID)
    engine.answers["memories"] = RuntimeError("429 quota")
    assert "CITADEL WAKE" in asyncio.run(compaction.run(engine, "main"))
    failed = ("memories", "My notes of this talk are not updated yet: something went wrong. I try again by myself.")
    assert errors(engine) == [(*failed, False)]
    engine.answers["memories"] = {"write": []}
    say(engine, "And by year.")
    asyncio.run(compaction.run(engine, "main"))
    assert errors(engine) == [(*failed, False), (*failed, True)]
    say(engine, "Thanks.")
    asyncio.run(compaction.run(engine, "main"))
    assert [user.partition("The transcript:\n")[2] for user in looked(engine)[1:]] == [f"He: {SAID}\nHe: And by year.", "He: Thanks."]


def test_a_slow_look_does_not_hold_the_compaction(engine, monkeypatch):
    monkeypatch.setattr(remember, "SETTLE", 0.01)
    say(engine, SAID)

    async def run():
        gate, quick = asyncio.Event(), engine.adapter.text

        async def slow(key, system, user, schema, think=None):
            if schema is remember.SCHEMA:
                await gate.wait()
            return await quick(key, system, user, schema, think)

        engine.adapter.text = slow
        engine.answers["memories"] = {"write": [item()]}
        wake = await compaction.run(engine, "main")
        looks = [remember.start(engine, "main"), remember.start(engine, "main")]  # one is under way: no second reads the same words
        gate.set()
        await asyncio.gather(*looks)
        return wake

    assert "Server keeper" not in asyncio.run(run())
    assert engine.memories.get("Server keeper").line == "His brother Tomas looks after the servers."
    assert len(looked(engine)) == 1


def test_nothing_said_before_the_lane_was_started_over_is_read(engine):
    say(engine, "Hello.")
    asyncio.run(compaction.run(engine, "main"))
    say(engine, SAID)
    engine.memory.reset("main")
    say(engine, "Good morning to you.")
    asyncio.run(compaction.run(engine, "main"))
    assert looked(engine)[1].endswith("The transcript:\nHe: Good morning to you.")
