import asyncio
import json
from types import SimpleNamespace

import pytest

from citadel import compaction, memory
from citadel.compaction import CompactionFailed
from citadel.journal import Journal
from citadel.ledger import Ledger
from citadel.memories import Memories
from citadel.memory import Memory


@pytest.fixture
def journal(tmp_path):
    return Journal(tmp_path / "journal")


@pytest.fixture
def store(journal, tmp_path):
    return Memory(journal, tmp_path / "memory")


def frontier_events(journal):
    return [(e["lane"], e["op"], e["section"], e["n"], e["by"]) for e in journal.read() if e["kind"] == "memory.frontier"]


def test_items_are_numbered_per_lane_and_numbers_are_never_reused(store):
    assert store.change("main", "add", "goals", title="a", text="one") == 1
    assert store.change("main", "add", "findings", title="b", text="two") == 2
    store.change("main", "remove", "findings", 2)
    assert store.change("main", "add", "findings", title="c", text="three") == 3
    assert store.change("l-2", "add", "goals", title="d", text="other lane") == 1
    assert [(i["n"], i["by"]) for i in store.view("main")["goals"]] == [(1, "voice")]
    assert store.view("l-2")["goals"][0]["text"] == "other lane"


def test_the_frontier_reads_as_wake_lines_in_section_order_with_next_last(store):
    assert store.lines("main") == []
    store.change("main", "next", text="Read alpha.")
    store.change("main", "add", "done", title="Export", text="Split; the test passed.")
    store.change("main", "add", "goals", title="Split export", text="By month.")
    assert store.lines("main") == [
        "Your memory of this conversation, kept as he spoke (the frontier):",
        "Goals (what he wants done in this lane):",
        "[2] Split export: By month.",
        "Done (finished, with how it was verified):",
        "[1] Export: Split; the test passed.",
        "Next: Read alpha.",
    ]


def test_a_title_defaults_to_the_start_of_the_text_and_an_edit_keeps_what_it_is_not_given(store):
    store.change("main", "add", "goals", text="x" * 50)
    store.change("main", "edit", "goals", 1, text="new")
    item = store.view("main")["goals"][0]
    assert (item["title"], item["text"]) == ("x" * 30, "new")


def test_a_frontier_file_that_cannot_be_read_is_an_error_not_an_empty_frontier(store, tmp_path):
    (tmp_path / "memory").mkdir()
    (tmp_path / "memory" / "main.json").write_text("{torn")
    with pytest.raises(RuntimeError, match="the frontier of lane main cannot be read"):
        store.view("main")


def test_a_lane_id_that_would_leave_the_directory_is_refused(store):
    with pytest.raises(ValueError, match="no lane id"):
        store.view("../ledger")


def test_a_reset_empties_the_lane_sets_its_items_aside_and_marks_where_the_new_conversation_starts(store, journal, tmp_path):
    store.change("main", "add", "goals", title="Ship lanes", text="tabs of conversations")
    store.change("other", "add", "goals", title="Stay", text="another lane")
    store.reset("main")
    after = store.view("main")
    assert (store.lines("main"), after["compacted_seq"], after["reset_seq"], len(store.view("other")["goals"])) == ([], 2, 2, 1)
    aside = [json.loads(path.read_text())["goals"][0]["title"] for path in (tmp_path / "memory" / "reset").glob("main.*.json")]
    assert aside == ["Ship lanes"]
    assert [(e["lane"], e["items"]) for e in journal.read() if e["kind"] == "memory.reset"] == [("main", 1)]
    assert list(store.all()) == ["main", "other"]  # what was set aside is no lane


def test_apply_runs_the_ops_marks_the_seq_and_skips_what_is_gone(store, journal):
    store.change("main", "add", "goals", title="g", text="goal")
    store.change("main", "add", "findings", title="f", text="fact")
    counts = store.apply(
        "main",
        {
            "add": [{"section": "done", "title": "Done it", "text": "verified"}, {"section": "nowhere", "title": "x", "text": "y"}],
            "edit": [{"section": "goals", "n": 1, "title": "g2", "text": "goal 2"}, {"section": "goals", "n": 77, "title": "x", "text": "y"}],
            "remove": [{"section": "findings", "n": 2}, {"section": "findings", "n": 2}],
            "next": "Ship it.",
        },
        seq=41,
    )
    view = store.view("main")
    assert counts == {"add": 1, "edit": 1, "remove": 1}
    assert ([i["title"] for i in view["goals"]], view["findings"], [i["n"] for i in view["done"]], view["next"]["text"], view["compacted_seq"]) == (["g2"], [], [3], "Ship it.", 41)
    assert frontier_events(journal)[2:] == [
        ("main", "remove", "findings", 2, "compaction"),
        ("main", "edit", "goals", 1, "compaction"),
        ("main", "add", "done", 3, "compaction"),
        ("main", "next", "next", 0, "compaction"),
    ]


@pytest.mark.parametrize(("over", "removed"), [(0, 0), (1, 1)])
def test_a_frontier_over_the_cap_loses_its_oldest_done_items(store, over, removed):
    store.change("main", "add", "goals", title="g", text="goal")
    store.change("main", "add", "done", title="d", text="x")
    store.change("main", "edit", "done", 2, text="y" * (memory.CAP + over - store.chars("main") + 1))
    assert store.chars("main") == memory.CAP + over
    assert store.apply("main", {}, seq=1)["remove"] == removed
    assert (store.chars("main") <= memory.CAP, len(store.view("main")["done"]), store.view("main")["goals"][0]["text"]) == (True, 1 - removed, "goal")


# -- compaction ------------------------------------------------------------------------------------


class Engine:
    def __init__(self, journal, store, adapter, tmp_path, call=None):
        self.journal, self.memory, self.adapter, self.key, self.call = journal, store, adapter, "k", call
        self.fleet = SimpleNamespace(rows=lambda: {})
        self.ledger = Ledger(journal, tmp_path / "ledger.json")
        self.memories = Memories(journal, tmp_path / "memories")


@pytest.fixture
def engine(journal, store, adapter_fake, tmp_path):
    adapter_fake.texts.clear()
    adapter_fake.answer = {"add": [], "edit": [], "remove": [], "next": ""}
    return Engine(journal, store, adapter_fake, tmp_path, SimpleNamespace(id="c-1", window=92400))


def asked(engine):
    """The compaction's own text calls; the look for memories beside it is tests/test_remember.py's."""
    return [text for text in engine.adapter.texts if text[2] is compaction.SCHEMA]


def talk(journal, call, lane="main"):
    start = {"call": call, "lane": lane, "adapter": "fake", "mode": "text", "model": "fake-1", "voice": "Alto", "context": 4000, "trigger": 3200}
    journal.append("call.start", **start)
    journal.append("user.typed", call=call, turn=1, text="Split the export by month.")
    journal.append("deed.start", call=call, deed=1, tool="chat_read", args={"chat": "alpha"}, chat=None)
    journal.append("deed.end", call=call, deed=1, tool="chat_read", ok=True, seconds=0.1, result="alpha is idle", full=None, error=None)
    journal.append("voice.words", call=call, turn=2, text="Two", add="Two")
    journal.append("voice.words", call=call, turn=2, text="Two are idle.", add=" are idle.")
    journal.append("user.words", call=call, turn=3, text="partial", add="partial", final=False)
    journal.append("chat.answered", chat="alpha", head="The export is split by month: done.", chars=29, seconds=95.0, watched=True)
    journal.append("chat.told", sender="the Professor", text="Citadel restarts in 15 seconds.")


def test_the_transcript_is_the_lanes_heard_said_and_tool_lines(journal):
    talk(journal, "c-1")
    assert compaction.transcript(journal, "main", 0) == [
        "He: Split the export by month.",
        'Tool: chat_read {"chat": "alpha"} -> alpha is idle',
        "You: Two are idle.",
        "Chat: alpha answered: The export is split by month: done.",
        "News: the Professor told the voice: Citadel restarts in 15 seconds.",
    ]
    assert compaction.transcript(journal, "l-2", 0) == []


def test_the_transcript_sent_to_the_model_keeps_the_newest_lines_within_the_cap():
    lines = [f"line {i:03} " + "x" * 90 for i in range(10)]
    kept = compaction.newest(lines, 350)
    assert (len(kept), kept[-1][:8], kept[0][:8]) == (3, "line 009", "line 007")


def test_run_asks_the_text_model_once_applies_its_ops_and_returns_the_wake(engine, journal, store):
    talk(journal, "c-1")
    engine.adapter.answer = {
        "add": [{"section": "goals", "title": "Split export", "text": "Split the export by month."}],
        "edit": [],
        "remove": [],
        "next": "Read alpha.",
    }
    wake = asyncio.run(compaction.run(engine, "main"))
    [(system, user, _)] = asked(engine)
    assert system == compaction.SYSTEM
    assert user.startswith('Current frontier (JSON):\n{"goals": [], ') and user.endswith("News: the Professor told the voice: Citadel restarts in 15 seconds.")
    compacted = next(e for e in journal.read() if e["kind"] == "memory.compact")
    assert {k: v for k, v in compacted.items() if k not in ("seq", "t")} == {
        "kind": "memory.compact", "lane": "main", "call": "c-1", "add": 1, "edit": 0, "remove": 0, "window": 92400, "chars": store.chars("main"),
    }
    assert "Goals (what he wants done in this lane):\n[1] Split export: Split the export by month.\nNext: Read alpha." in wake
    assert wake.endswith("The last call's closing turns, verbatim:\nHe: Split the export by month.\nYou: Two are idle.")
    assert store.view("main")["compacted_seq"] == 9  # the journal's last event before the text call


def test_a_second_compaction_sends_only_what_came_after_the_first(engine, journal):
    talk(journal, "c-1")
    asyncio.run(compaction.run(engine, "main"))
    journal.append("user.typed", call="c-1", turn=4, text="And by year.")
    asyncio.run(compaction.run(engine, "main"))
    assert asked(engine)[1][1].endswith("Transcript since it was last updated:\nHe: And by year.")


def test_a_failed_text_call_is_journaled_and_raises_and_leaves_the_frontier_alone(engine, journal, store):
    async def refuse(key, system, user, schema):
        raise RuntimeError("429 quota")

    engine.adapter.text = refuse
    with pytest.raises(CompactionFailed, match="compaction of lane main failed: RuntimeError: 429 quota"):
        asyncio.run(compaction.run(engine, "main"))
    errors = [e for e in journal.read() if e["kind"] == "error"]
    assert [(e["where"], e["text"]) for e in errors] == [("compaction", "compaction of lane main failed: RuntimeError: 429 quota")]
    assert store.view("main")["compacted_seq"] == 0 and not [e for e in journal.read() if e["kind"] == "memory.compact"]


@pytest.mark.parametrize(
    "proof, shows, moved",
    [
        ("Chat: alpha answered: The export is split by month: done.", True, 1),
        ("The export is split by month: done.", True, 1),
        ("The export is split by month: done.", False, 0),  # the model's own check says it is no finish
        ("split by week and month", True, 0),  # words the transcript never held
        ("Two are idle.", True, 0),  # the voice's own line
        ("Citadel restarts in 15 seconds.", True, 0),  # quoted, but announces: no finishing word
        ("", True, 0),
        ("short", True, 0),
        ("He: Split the export by month.", True, 1),  # his own words close a goal without a finishing word
    ],
)
def test_a_goal_closes_only_on_words_quoted_from_the_transcript_and_moves_to_done(engine, journal, store, proof, shows, moved):
    talk(journal, "c-1")
    store.change("main", "add", "goals", title="Split export", text="Split the export by month.")
    check = [{"n": 1, "line": proof, "why": "w", "shows_finished": shows}, {"n": 9, "line": proof, "why": "w", "shows_finished": True}]
    engine.adapter.answer = {"check": check, "add": [], "edit": [], "remove": [{"section": "goals", "n": 1}], "close": [{"n": 1, "proof": proof}, {"n": 9, "proof": proof}], "next": ""}
    asyncio.run(compaction.run(engine, "main"))
    held = store.view("main")
    kept = [] if moved else [("Split export", "Split the export by month.")]
    done = [("Split export", f"Split the export by month. Closed on: {proof}")] if moved else []
    assert ([(g["title"], g["text"]) for g in held["goals"]], [(d["title"], d["text"]) for d in held["done"]]) == (kept, done)


def test_a_removal_outside_goals_needs_no_proof(engine, journal, store):
    talk(journal, "c-1")
    store.change("main", "add", "findings", title="Row count", text="412 rows.")
    engine.adapter.answer = {"add": [], "edit": [], "remove": [{"section": "findings", "n": 1}], "next": ""}
    asyncio.run(compaction.run(engine, "main"))
    assert store.view("main")["findings"] == []
