import copy
import json
import time

import pytest

from citadel import chats
from citadel import ledger as ledger_door
from citadel.journal import Journal
from citadel.ledger import Ledger, ago

T0 = 1766300000.0  # 2025-12-21 07:33:20 UTC


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture(autouse=True)
def utc(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def journal(tmp_path, clock):
    return Journal(tmp_path / "journal", clock=clock)


@pytest.fixture
def ledger(journal, tmp_path):
    return Ledger(journal, tmp_path / "ledger.json")


def deed(journal, clock, call, n, tool, args, chat, ok=True, advance=1.0):
    journal.append("deed.start", call=call, deed=n, tool=tool, args=args, chat=chat)
    clock.t += advance
    journal.append("deed.end", call=call, deed=n, tool=tool, ok=ok, seconds=advance, result="r", full=None, error=None)


def answered(journal, chat, head="done", chars=4):
    journal.append("chat.answered", chat=chat, head=head, chars=chars, seconds=5.0, watched=False)


def test_ago_names_the_largest_whole_unit():
    assert [ago(s) for s in (-5, 0, 59, 60, 119, 3599, 3600, 86399, 86400, 200000)] == [
        "0 s", "0 s", "59 s", "1 min", "1 min", "59 min", "1 h", "23 h", "1 d", "2 d",
    ]  # fmt: skip


def test_orders_are_numbered_edited_and_removed_by_number(journal, ledger, clock):
    journal.append("memory.order", op="add", n=1, text="Be brief.")
    journal.append("memory.order", op="add", n=2, text="Say names first.")
    assert ledger.next_n == 3
    clock.t += 10
    journal.append("memory.order", op="edit", n=1, text="Be very brief.")
    journal.append("memory.order", op="remove", n=2, text=None)
    journal.append("memory.order", op="edit", n=9, text="no such order")
    assert ledger.state["orders"] == [{"n": 1, "t": T0, "text": "Be very brief."}]
    assert ledger.next_n == 3


def test_a_journal_and_a_saved_ledger_from_before_the_memories_still_load(tmp_path):
    (tmp_path / "journal").mkdir()
    old = [
        {"seq": 1, "t": T0, "kind": "memory.order", "op": "add", "n": 1, "text": "Be brief."},
        {"seq": 2, "t": T0, "kind": "memory.note", "op": "add", "n": 2, "chat": "machine-one:alpha", "text": "Split by month."},
    ]
    (tmp_path / "journal" / "2025-12-21.jsonl").write_text("".join(json.dumps(event) + "\n" for event in old))
    (tmp_path / "ledger.json").write_text(json.dumps({**ledger_door._empty(), "seq": 2, "notes": [{"n": 2, "t": T0, "chat": None, "text": "Split by month."}]}))
    loaded = Ledger(Journal(tmp_path / "journal"), tmp_path / "ledger.json").state
    assert (loaded["seq"], loaded["orders"]) == (2, [{"n": 1, "t": T0, "text": "Be brief."}])


def test_a_sent_prompt_joins_its_storyline_and_a_read_clears_what_was_unheard(journal, ledger, clock):
    deed(journal, clock, "c-1", 1, "chat_send", {"chat": "alpha", "prompt": "Split the export."}, "machine-one:alpha")
    deed(journal, clock, "c-1", 2, "chat_send", {"chat": "alpha", "prompt": "failed one"}, "machine-one:alpha", ok=False)
    deed(journal, clock, "c-1", 3, "fleet", {}, None)
    journal.append("call.end", call="c-1", reason="hangup")  # never opened: no effect
    answered(journal, "machine-one:alpha")
    assert ledger.state["storylines"] == {
        "machine-one:alpha": {
            "gist": None,
            "sent": [{"t": T0 + 1.0, "call": "c-1", "text": "Split the export."}],
            "answered": [{"t": T0 + 3.0, "head": "done", "chars": 4}],
            "read_at": None,
            "unheard": 1,
        }
    }
    clock.t += 5
    deed(journal, clock, "c-1", 4, "chat_read", {"chat": "alpha"}, "machine-one:alpha")
    story = ledger.state["storylines"]["machine-one:alpha"]
    assert (story["read_at"], story["unheard"]) == (T0 + 9.0, 0)


def test_an_answer_while_a_call_is_open_is_not_unheard(journal, ledger):
    answered(journal, "machine-one:alpha")
    journal.append("call.start", call="c-1", lane="main", mode="text", adapter="a", model="m", voice="v", context=4000, trigger=3200)
    answered(journal, "machine-one:alpha")
    journal.append("call.end", call="c-1", reason="hangup")
    answered(journal, "machine-one:alpha")
    assert ledger.state["storylines"]["machine-one:alpha"]["unheard"] == 2
    assert ledger.state["call"] is None


@pytest.mark.parametrize(("kind", "keep"), [("sent", 20), ("answered", 10), ("turns", 12)])
def test_lists_keep_the_last_n_and_no_more(journal, ledger, clock, kind, keep):
    def add(i):
        if kind == "sent":
            deed(journal, clock, "c-1", i, "chat_send", {"prompt": f"x{i}"}, "machine-one:alpha")
        elif kind == "answered":
            answered(journal, "machine-one:alpha", head=f"x{i}")
        else:
            journal.append("user.typed", call="c-1", turn=i, text=f"x{i}")

    def held():
        if kind == "turns":
            return [t["text"] for t in ledger.state["last_turns"]]
        story = ledger.state["storylines"]["machine-one:alpha"]
        return [x["text"] if kind == "sent" else x["head"] for x in story[kind]]

    for i in range(1, keep):
        add(i)
    assert held() == [f"x{i}" for i in range(1, keep)]
    add(keep)
    assert held() == [f"x{i}" for i in range(1, keep + 1)]
    add(keep + 1)
    assert held() == [f"x{i}" for i in range(2, keep + 2)]


def test_last_turns_hold_his_final_words_his_typing_and_the_whole_of_each_voice_turn(journal, ledger):
    journal.append("user.words", call="c-1", turn=1, text="which", add="which", final=False)
    journal.append("user.words", call="c-1", turn=1, text="which chats", add=" chats", final=True)
    journal.append("voice.words", call="c-1", turn=2, text="Two", add="Two")
    journal.append("voice.words", call="c-1", turn=2, text="Two are running", add=" are running")
    journal.append("user.typed", call="c-1", turn=3, text="read alpha")
    journal.append("voice.words", call="c-1", turn=4, text="Alpha is done", add="Alpha is done")
    assert ledger.state["last_turns"] == [
        {"who": "owner", "text": "which chats"},
        {"who": "voice", "text": "Two are running"},
        {"who": "owner", "text": "read alpha"},
        {"who": "voice", "text": "Alpha is done"},
    ]


def test_a_watch_is_kept_once_per_chat_until_it_is_turned_off(journal, ledger, clock):
    journal.append("watch", chat="machine-one:alpha", on=True, by="voice")
    clock.t += 5
    journal.append("watch", chat="machine-one:alpha", on=True, by="page")
    journal.append("watch", chat="machine-one:beta", on=True, by="voice")
    assert ledger.state["watches"] == [
        {"chat": "machine-one:alpha", "t": T0 + 5, "by": "page"},
        {"chat": "machine-one:beta", "t": T0 + 5, "by": "voice"},
    ]
    assert (ledger.watched("machine-one:alpha"), ledger.watched("machine-one:gamma")) == (True, False)
    journal.append("watch", chat="machine-one:alpha", on=False, by="page")
    assert ledger.watched("machine-one:alpha") is False


def test_a_voice_turn_after_reads_leaves_a_gist_for_each_chat_it_read(journal, ledger, clock):
    journal.append("call.start", call="c-1", lane="main", mode="audio", adapter="a", model="m", voice="v", context=4000, trigger=3200)
    deed(journal, clock, "c-1", 1, "chat_read", {"chat": "alpha"}, "machine-one:alpha")
    journal.append("voice.words", call="c-1", turn=2, text="Alpha is done.", add="Alpha is done.")
    journal.append("voice.speaking", call="c-1", turn=2, on=True)
    journal.append("voice.speaking", call="c-1", turn=2, on=False)
    deed(journal, clock, "c-1", 2, "chat_read", {"chat": "alpha"}, "machine-one:alpha")
    deed(journal, clock, "c-1", 3, "chat_read", {"chat": "beta"}, "machine-one:beta")
    deed(journal, clock, "c-1", 4, "chat_read", {"chat": "alpha"}, "machine-one:alpha")
    journal.append("voice.words", call="c-1", turn=4, text="Both are done.", add="Both are done.")
    journal.append("voice.speaking", call="c-1", turn=4, on=False)
    journal.append("voice.speaking", call="c-1", turn=4, on=False)  # a turn that ends twice gists nothing more
    gists = [(e["chat"], e["text"], e["turn"], e["shared"]) for e in journal.read() if e["kind"] == "memory.gist"]
    assert gists == [
        ("machine-one:alpha", "Alpha is done.", 2, False),
        ("machine-one:alpha", "Both are done.", 4, True),
        ("machine-one:beta", "Both are done.", 4, True),
    ]
    assert ledger.state["storylines"]["machine-one:beta"]["gist"] == {"t": T0 + 4.0, "call": "c-1", "text": "Both are done.", "shared": True}


def test_a_voice_turn_after_no_read_leaves_no_gist(journal, ledger, clock):
    deed(journal, clock, "c-1", 1, "chat_send", {"prompt": "x"}, "machine-one:alpha")
    deed(journal, clock, "c-1", 2, "chat_read", {"chat": "alpha"}, "machine-one:alpha", ok=False)
    journal.append("voice.words", call="c-1", turn=2, text="Sent.", add="Sent.")
    journal.append("voice.speaking", call="c-1", turn=2, on=False)
    assert [e["kind"] for e in journal.read() if e["kind"] == "memory.gist"] == []


def test_a_watched_chats_answer_ends_the_watch_and_an_unwatched_answer_does_not(journal, ledger):
    journal.append("watch", chat="machine-one:alpha", on=True, by="voice")
    answered(journal, "machine-one:beta")
    assert ledger.watched("machine-one:alpha") is True
    answered(journal, "machine-one:alpha")
    ends = [e for e in journal.read() if e["kind"] == "watch" and not e["on"]]
    assert [(e["chat"], e["by"]) for e in ends] == [("machine-one:alpha", "engine")]
    assert ledger.watched("machine-one:alpha") is False


def record_a_session(journal, clock):
    """Everything the ledger reacts to, appended once; the ledger on this journal sees it live."""
    journal.append("memory.order", op="add", n=1, text="Be brief.")
    journal.append("fleet.fault", machine="machine-two", error="timed out")
    journal.append("call.start", call="c-1", lane="main", mode="audio", adapter="a", model="m", voice="v", context=4000, trigger=3200)
    journal.append("user.words", call="c-1", turn=1, text="read alpha and beta", add="read alpha and beta", final=True)
    deed(journal, clock, "c-1", 1, "chat_read", {"chat": "alpha"}, "machine-one:alpha")
    deed(journal, clock, "c-1", 2, "chat_read", {"chat": "beta"}, "machine-one:beta")
    journal.append("voice.words", call="c-1", turn=2, text="Alpha", add="Alpha")
    journal.append("voice.words", call="c-1", turn=2, text="Alpha is done, beta waits.", add=" is done, beta waits.")
    journal.append("voice.speaking", call="c-1", turn=2, on=False)
    deed(journal, clock, "c-1", 3, "chat_send", {"chat": "beta", "prompt": "Pick a date format."}, "machine-one:beta")
    journal.append("watch", chat="machine-one:beta", on=True, by="voice")
    answered(journal, "machine-one:beta", head="ISO", chars=3)
    journal.append("memory.order", op="edit", n=1, text="Be very brief.")
    journal.append("user.typed", call="c-1", turn=3, text="thanks")
    journal.append("call.end", call="c-1", reason="hangup")
    answered(journal, "machine-one:alpha", head="Next", chars=4)


def test_rebuild_replays_the_recorded_journal_into_the_state_observe_made_live(journal, ledger, clock, tmp_path):
    record_a_session(journal, clock)
    live = copy.deepcopy(ledger.state)
    assert live["storylines"]["machine-one:beta"]["gist"]["shared"] is True  # the live run did something worth equalling
    assert live["watches"] == []
    assert ledger.rebuild(journal) == live
    assert Ledger(journal, tmp_path / "other.json").state == live  # no file: rebuilt on start
    assert Ledger(journal, tmp_path / "ledger.json").state == live  # the saved file, read back


def test_a_saved_ledger_catches_up_on_the_events_after_its_last_one(journal, ledger, clock, tmp_path):
    journal.append("memory.order", op="add", n=1, text="Be brief.")
    saved = (tmp_path / "ledger.json").read_text()
    journal.append("memory.order", op="add", n=2, text="Say names first.")
    (tmp_path / "ledger.json").write_text(saved)  # the engine died before the second save
    assert [o["text"] for o in Ledger(journal, tmp_path / "ledger.json").state["orders"]] == ["Be brief.", "Say names first."]


def test_a_damaged_ledger_file_is_rebuilt_from_the_journal(journal, ledger, tmp_path):
    journal.append("memory.order", op="add", n=1, text="Be brief.")
    (tmp_path / "ledger.json").write_text("{not json")
    assert [o["text"] for o in Ledger(journal, tmp_path / "ledger.json").state["orders"]] == ["Be brief."]


def tell_a_story(journal, clock):
    journal.append("memory.order", op="add", n=1, text="Answer in one or two short sentences.")
    journal.append("memory.order", op="add", n=2, text="Say names first.")
    journal.append("call.start", call="c-1", lane="main", mode="audio", adapter="a", model="m", voice="v", context=4000, trigger=3200)
    clock.t = T0 + 100
    deed(journal, clock, "c-1", 1, "chat_send", {"chat": "alpha", "prompt": "Split the export."}, "machine-one:alpha")
    clock.t = T0 + 200
    deed(journal, clock, "c-1", 2, "chat_read", {"chat": "alpha"}, "machine-one:alpha")
    journal.append("voice.words", call="c-1", turn=2, text="Alpha finished the export and waits.", add="x")
    journal.append("voice.speaking", call="c-1", turn=2, on=False)
    journal.append("watch", chat="machine-one:beta", on=True, by="voice")
    journal.append("call.end", call="c-1", reason="hangup")
    answered(journal, "machine-one:alpha", head="Export done.", chars=2210)
    journal.append("fleet.fault", machine="machine-two", error="timed out")


def fleet_rows(now):
    def row(machine, name, project, state, since):
        return {"id": f"{machine}:{name}", "machine": machine, "name": name, "project": project, "state": state, "since": now - since}

    return {r["id"]: r for r in [row("machine-one", "alpha", "exporter", "working", 240), row("machine-one", "beta", None, "idle", 7200)]}


WAKE = """CITADEL WAKE, Sunday 2025-12-21 07:00
Standing orders, his words, binding:
[1] Answer in one or two short sentences.
[2] Say names first.
The fleet map now (2 chats in 1 projects on 2 machines; liveliest project first; a chat is name · machine · state since when):
machine-two could not be listed: timed out
exporter
  alpha · machine-one · working since 06:56 · You last said: "Alpha finished the export and waits."
(no folder)
  beta · machine-one · idle since 05:00 · not read yet
Storylines you worked on, newest first:
alpha (machine-one): you sent 06:55: "Split the export."; it answered 06:56 (2210 characters): "Export done."; you told him: "Alpha finished the export and waits."
Waiting on an answer he asked to hear: beta (since 06:56)
Answered while no call was open: alpha (1 answer)
The last call's closing turns, verbatim:
You: Alpha finished the export and waits."""

NO_TURNS = WAKE.replace("\nYou: Alpha finished the export and waits.", "\n(1 more: use recall)")
NO_FLEET_TAIL = """CITADEL WAKE, Sunday 2025-12-21 07:00
Standing orders, his words, binding:
[1] Answer in one or two short sentences.
[2] Say names first.
The fleet map now (2 chats in 1 projects on 2 machines; liveliest project first; a chat is name · machine · state since when):
machine-two could not be listed: timed out
exporter
  alpha · machine-one · working since 06:56 · You last said: "Alpha finished the export and waits."
(no folder)
(1 more: use recall)
Storylines you worked on, newest first:
(1 more: use recall)
Waiting on an answer he asked to hear: (1 more: use recall)
Answered while no call was open: (1 more: use recall)
The last call's closing turns, verbatim:
(1 more: use recall)"""
FLEET_CUT = """CITADEL WAKE, Sunday 2025-12-21 07:00
Standing orders, his words, binding:
[1] Answer in one or two short sentences.
[2] Say names first.
The fleet now: (6 more: use recall)
Storylines you worked on, newest first:
(1 more: use recall)
Waiting on an answer he asked to hear: (1 more: use recall)
Answered while no call was open: (1 more: use recall)
The last call's closing turns, verbatim:
(1 more: use recall)"""
EVERYTHING_CUT = FLEET_CUT.replace("[1] Answer in one or two short sentences.\n[2] Say names first.", "(2 more: use recall)")

CUTS = [
    (10_000, WAKE),
    (878, WAKE),  # the budget is the text's length
    (877, NO_TURNS),  # one under: the bottom section gives up its last line
    (700, NO_FLEET_TAIL),
    (410, FLEET_CUT),
    (409, EVERYTHING_CUT),
]


@pytest.mark.parametrize(("budget", "wanted"), CUTS)
def test_wake_renders_in_order_and_cuts_from_the_bottom_section_up_to_its_budget(journal, ledger, clock, budget, wanted):
    tell_a_story(journal, clock)
    now = T0 + 400
    text = ledger.wake(fleet_rows(now), budget, now=now)
    assert text == wanted
    assert len(text) <= budget


def test_a_cut_of_the_closing_turns_keeps_the_newest(journal, ledger):
    journal.append("user.typed", call="c-1", turn=1, text="Which chats run on every machine right now?")
    journal.append("voice.words", call="c-1", turn=2, text="Alpha runs.", add="x")
    whole = ledger.wake([], 10_000, now=T0 + 400)
    assert whole.endswith("The last call's closing turns, verbatim:\nHe: Which chats run on every machine right now?\nYou: Alpha runs."), whole
    cut = ledger.wake([], len(whole) - 1, now=T0 + 400)
    assert cut.endswith("The last call's closing turns, verbatim:\nYou: Alpha runs.\n(1 more: use recall)"), cut


def test_no_line_of_the_wake_or_the_links_names_a_chat_by_pfms_id(journal, ledger, monkeypatch):
    monkeypatch.setattr(chats, "_labels", {})
    uid, gone = "019f0000-0000-7000-8000-00000000000a", "019f0000-0000-7000-8000-00000000000b"
    journal.append("chat.answered", chat=f"mac:{uid}", head="done", chars=4, seconds=1.0, watched=False)
    journal.append("watch", chat=f"mac:{uid}", on=True, by="voice")
    links = fleet_links(("mac:seat:cc-1", "mac:talker", "call", 1, T0, "hi"))
    links["gone"] = [{"from": None, "to": "mac:talker", "from_name": gone, "to_name": "", "kind": "call", "count": 1, "last": T0 - 1, "text": "yo"}]
    journal.append("fleet.links", **links)
    text = ledger.wake([{"id": "mac:talker", "machine": "mac", "name": "talker", "project": "x", "state": "idle", "since": T0}], 10_000, now=T0, history=False)
    assert [line for line in text.splitlines() if "answer" in line.lower() or " sent " in line] == [
        "  unnamed chat sent talker 1 message, last 06:53: <<<hi>>>",
        "  unnamed chat (no longer listed) sent talker 1 message, last 06:53: <<<yo>>>",
        "Waiting on an answer he asked to hear: unnamed chat (since 06:53)",
        "Answered while no call was open: unnamed chat (1 answer)",
    ], text


def test_the_frontier_sits_after_the_standing_orders_and_turns_replace_the_closing_ones(journal, ledger):
    journal.append("memory.order", op="add", n=1, text="Be brief.")
    journal.append("user.typed", call="c-1", turn=1, text="ledger turn")
    text = ledger.wake([], 10_000, now=T0 + 400, closing=True, frontier=["Frontier:", "[1] Goal: Split."], turns=["He: lane turn"])
    assert text == (
        "CITADEL WAKE, Sunday 2025-12-21 07:00\nStanding orders, his words, binding:\n[1] Be brief.\nFrontier:\n[1] Goal: Split.\n"
        "The fleet map now (0 chats in 0 projects on 0 machines; liveliest project first; a chat is name · machine · state since when):\nThe last call's closing turns, verbatim:\nHe: lane turn"
    )


def test_an_empty_ledger_wakes_with_its_title_and_the_fleet_only(ledger):
    assert ledger.wake([], 10_000, now=T0 + 400) == "CITADEL WAKE, Sunday 2025-12-21 07:00\nThe fleet map now (0 chats in 0 projects on 0 machines; liveliest project first; a chat is name · machine · state since when):"


def test_a_gist_is_cut_to_140_characters_in_the_fleet_and_whole_in_the_storyline(journal, ledger, clock):
    journal.append("voice.words", call="c-1", turn=2, text="w" * 141, add="x")
    journal.append("deed.start", call="c-1", deed=1, tool="chat_read", args={}, chat="machine-one:alpha")
    journal.append("deed.end", call="c-1", deed=1, tool="chat_read", ok=True, seconds=1, result="r", full=None, error=None)
    journal.append("voice.speaking", call="c-1", turn=2, on=False)
    rows = fleet_rows(T0)
    text = ledger.wake(rows, 10_000, now=T0)
    assert f'You last said: "{"w" * 140}…"' in text
    assert f'you told him: "{"w" * 141}"' in text
    journal.append("memory.gist", chat="machine-one:beta", text="v" * 140, call="c-1", turn=3, shared=False)
    assert f'You last said: "{"v" * 140}"' in ledger.wake(rows, 10_000, now=T0)


def test_a_fresh_wake_holds_no_past_call(journal, ledger, clock):
    tell_a_story(journal, clock)
    now = T0 + 400
    text = ledger.wake(fleet_rows(now), 10_000, now=now, history=False)
    assert text == """CITADEL WAKE, Sunday 2025-12-21 07:00
Standing orders, his words, binding:
[1] Answer in one or two short sentences.
[2] Say names first.
The fleet map now (2 chats in 1 projects on 2 machines; liveliest project first; a chat is name · machine · state since when):
machine-two could not be listed: timed out
exporter
  alpha · machine-one · working since 06:56
(no folder)
  beta · machine-one · idle since 05:00
Waiting on an answer he asked to hear: beta (since 06:56)
Answered while no call was open: alpha (1 answer)""", text


def test_a_wake_after_a_restart_carries_on_only_the_last_calls_closing_turns(journal, ledger, clock):
    tell_a_story(journal, clock)
    now = T0 + 400
    text = ledger.wake(fleet_rows(now), 10_000, now=now, history=False, closing=True)
    assert text == """CITADEL WAKE, Sunday 2025-12-21 07:00
Standing orders, his words, binding:
[1] Answer in one or two short sentences.
[2] Say names first.
The fleet map now (2 chats in 1 projects on 2 machines; liveliest project first; a chat is name · machine · state since when):
machine-two could not be listed: timed out
exporter
  alpha · machine-one · working since 06:56
(no folder)
  beta · machine-one · idle since 05:00
Waiting on an answer he asked to hear: beta (since 06:56)
Answered while no call was open: alpha (1 answer)
The last call's closing turns, verbatim:
You: Alpha finished the export and waits.""", text


def fleet_links(*links, hour=(), unplaced=0, fault=None):
    held = [{"from": f, "to": to, "kind": kind, "count": n, "last": int(last), "text": text} for f, to, kind, n, last, text in links]
    return {"links": held, "hour": dict(hour), "unplaced": unplaced, "gone": [], "fault": fault}


def test_the_fleet_map_puts_the_liveliest_project_first_and_says_who_messaged_whom_in_the_last_hour(journal, ledger):
    now = T0 + 7200  # 08:53
    rows = [
        {"id": f"{machine}:{name}", "machine": machine, "name": name, "project": project, "state": state, "since": now - since}
        for machine, name, project, state, since in [
            ("mac", "talker", "quiet-site", "idle", 90000),
            ("mac", "builder", "busy-shop", "working", 60),
            ("mini", "helper", "busy-shop", "idle", 600),
            ("mini", "old", "busy-shop", "dead", 30),
            ("mac", "napper", "sleepy", "idle", 1200),
        ]
    ]
    journal.append(
        "fleet.links",
        **fleet_links(
            ("citadel", "mac:talker", "call", 2, now - 60, "x" * 61),
            ("mac:builder", "mini:helper", "spawn", 1, now - 3600, "Look at\nthe cart."),
            ("mini:helper", "mac:builder", "call", 1, now - 3601, "an hour and a second ago"),
            hour={"quiet-site": 2},
        ),
    )
    text = ledger.fleet_map(rows, now=now, history=False)
    assert text == (
        "The fleet map now (5 chats in 3 projects on 2 machines; liveliest project first; a chat is name · machine · state since when):\n"
        "quiet-site (2 messages this hour)\n  talker · mac · idle since 20 Dec\n"
        "busy-shop\n  builder · mac · working since 08:52\n  helper · mini · idle since 08:43\n  1 dead: old\n"
        "sleepy\n  napper · mac · idle since 08:33\n"
        "Messages between chats, last hour (counts over a day):\n"
        f'  Citadel sent talker 2 messages, last 08:52: <<<{"x" * 60}…>>>\n'
        '  builder started helper, last 07:53: <<<Look at the cart.>>>'
    ), text
    journal.append("fleet.links", **fleet_links(fault="pfm's message ledger is missing: /p/pfm.db"))
    assert ledger.fleet_map(rows, now=now, history=False).endswith("\nMessages between chats unknown: pfm's record of them could not be read.")


def test_a_map_of_25_chats_fits_2500_characters_its_oldest_links_giving_way(journal, ledger):
    now = T0 + 7200
    rows = [
        {"id": f"mac:chat-number-{i:02}", "machine": "mac", "name": f"chat-number-{i:02}", "project": f"project-{i % 8}", "state": "idle", "since": now - 60 * i}
        for i in range(25)
    ]
    bare = ledger.fleet_map(rows, now=now, history=False)
    journal.append("fleet.links", **fleet_links(*[("citadel", f"mac:chat-number-{i:02}", "call", 1, now - i, "w" * 200) for i in range(25)]))
    text = ledger.fleet_map(rows, now=now, history=False)
    shown = [line.split()[2] for line in text.splitlines() if line.startswith("  Citadel sent")]
    assert text.startswith(bare + "\nMessages between chats")
    assert 2500 - 120 < len(text) <= 2500, len(text)
    assert shown == [f"chat-number-{i:02}" for i in range(len(shown))] and 0 < len(shown) < 25
