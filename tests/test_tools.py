import asyncio
import time

import pytest

from citadel import faults, tools
from citadel.chats import ChatError, Unconfirmed
from citadel.memories import Memories
from citadel.memory import Memory
from citadel.signature import HERE, NONE, signed
from citadel.journal import Journal
from citadel.ledger import Ledger
from citadel.tools import TOOLS, Ctx

T0 = 1766300000.0
BY_NAME = {tool.name: tool for tool in TOOLS}


class FakeChats:
    def __init__(self):
        self.sent = []
        self.started = []
        self.answer = "The export is split by month."
        self.entries = [
            {"role": "user", "text": "split it", "timestamp": "t1"},
            {"role": "tool", "tool": "Bash", "input": "x" * 121, "timestamp": "t2"},
            {"role": "tool", "tool": "Read", "input": "y" * 120, "timestamp": "t2"},
            {"role": "assistant", "text": "done", "timestamp": "t3"},
        ]
        self.fail = None  # a ChatError every call raises

    def _check(self):
        if self.fail:
            raise self.fail

    async def last(self, chat):
        self._check()
        return self.answer

    async def history(self, chat, n):
        self._check()
        return self.entries[:n], "/p/a.jsonl"

    async def way_back(self, machine):
        return HERE if machine == "machine-one" else NONE

    async def send(self, chat, text, way):
        self._check()
        self.sent.append((chat, text))

    async def here(self):
        return "machine-one"

    async def new(self, name, folder, prompt=""):
        self._check()
        self.started.append((name, folder, prompt))

    async def rename(self, chat, name):
        self._check()
        self.renamed = (chat, name)

    async def status(self, chat):
        self._check()
        return {"state": getattr(self, "state", "working"), "model": "m1", "cwd": "~/projects/x", "idle_seconds": 3}


class FakeFleet:
    def __init__(self, rows):
        self.held = {r["id"]: r for r in rows}
        self.refreshed = 0

    def rows(self):
        return self.held

    async def refresh(self):
        self.refreshed += 1


def row(machine, name, state="idle"):
    return {"id": f"{machine}:{name}", "machine": machine, "name": name, "state": state, "dir": "~/projects/x", "project": "x", "engine": "cc", "model": "m1",
            "last_prompt": "Split the export.", "since": time.time() - 120, "work": None}  # fmt: skip


@pytest.fixture
def ctx(tmp_path):
    journal = Journal(tmp_path / "journal", clock=lambda: T0)
    fleet = FakeFleet([row("machine-one", "alpha", "working"), row("machine-one", "beta"), row("machine-two", "beta")])
    return Ctx(FakeChats(), fleet, Ledger(journal, tmp_path / "ledger.json"), journal, "c-1", None, memory=Memory(journal, tmp_path / "memory"), memories=Memories(journal, tmp_path / "memories"))


def call(ctx, tool, **args):
    return asyncio.run(BY_NAME[tool].handler(ctx, **args))


def appended(ctx, kind):
    return [{k: v for k, v in e.items() if k not in ("seq", "t")} for e in ctx.journal.read() if e["kind"] == kind]


def test_every_tool_has_a_voice_facing_description_and_a_schema_naming_its_arguments():
    assert [t.name for t in TOOLS] == ["fleet", "chat_read", "chat_search", "chat_send", "chat_new", "chat_rename", "chat_status", "memory_write", "memory_open", "memory_forget", "order", "frontier", "news", "watch", "recall", "limit"]
    for tool in TOOLS:
        assert tool.description.count(". ") <= 1 and tool.description.endswith(".")
        assert tool.parameters["type"] == "object"
        assert set(tool.parameters["required"]) <= set(tool.parameters["properties"])
    assert BY_NAME["chat_send"].parameters["required"] == ["chat", "prompt"]
    assert BY_NAME["chat_new"].parameters["required"] == ["name"]


@pytest.mark.parametrize(
    ("words", "found"),
    [
        ("chat_send watch", ["chat_send", "watch"]),
        ("quota left", ["limit"]),
        ("stop telling me about a chat", ["news"]),
        ("start a new session", ["chat_new"]),
        ("which chats are running", ["fleet"]),
        ("search inside a chat", ["chat_search"]),
        ("remember a fact about him", ["memory_write"]),
        ("call that chat something else", ["chat_rename"]),
    ],
)
def test_a_tool_search_shows_the_named_tools_or_puts_the_fitting_one_among_the_best_three(ctx, words, found):
    shown = [line.split(":")[0] for line in asyncio.run(tools.tool_search(ctx, words=words)).text.splitlines() if not line.startswith(" ")]
    assert shown == found if "_" in words else (set(found) <= set(shown) and len(shown) <= 3), shown


def test_a_tool_search_shows_how_a_tool_is_called_and_lists_every_tool_when_nothing_fits(ctx):
    assert asyncio.run(tools.tool_search(ctx, words="watch")).text == (
        "watch: Starts or stops waiting for a chat's next answer, which you then tell the owner. Use it when he says tell me when it is done.\n"
        "  chat (string, required): the chat's name as the owner said it, or 'this chat' for the one he points at\n"
        "  on (boolean, required)"
    )
    assert asyncio.run(tools.tool_search(ctx, words="zzz")).text == (
        "No tool matches “zzz”. All of them: fleet, chat_read, chat_search, chat_send, chat_new, chat_rename, chat_status, memory_write, memory_open, memory_forget, order, frontier, news, watch, recall, limit."
    )


WATCH = "watch: Starts or stops waiting"


@pytest.mark.parametrize(
    ("name", "args", "ok", "said"),
    [
        ("watch", '{"chat": "alpha", "on": false}', True, "No longer waiting on alpha."),
        ("watch", {"chat": "alpha", "on": True}, True, "I will tell you when alpha answers."),
        ("watch", '{"chat": "alpha"}', False, f"Not run: on is missing. {WATCH}"),
        ("watch", '{"chat": 7, "on": "yes", "when": 1}', False, f"Not run: when is no parameter; chat must be of type string; on must be of type boolean. {WATCH}"),
        ("chat_read", '{"chat": "alpha", "what": "tail"}', False, "Not run: what must be one of last, outline, entries. chat_read: "),
        ("watch", "chat alpha", False, "args is not JSON (Expecting value: line 1 column 1 (char 0)). watch: "),
        ("watch", "[]", False, "args must be a JSON object. watch: "),
        ("fly", "{}", False, "There is no tool 'fly'. The tools: fleet, chat_read, "),
    ],
)
def test_a_tool_run_runs_the_named_tool_or_says_what_is_wrong_and_how_it_is_called(ctx, name, args, ok, said):
    result = asyncio.run(tools.tool_run(ctx, name=name, args=args))
    assert (result.ok, result.text[: len(said)]) == (ok, said)
    assert len(appended(ctx, "watch")) == int(ok)


CUTS = [
    (90, "x" * 90, "x" * 90, None),  # at the cap: whole
    (90, "x" * 91, "x" * 60 + "\n[… 1 characters cut; search the chat, or read its outline and then exact entries …]\n" + "x" * 30, "x" * 91),
    (90, "a" * 40 + "b" * 100, "a" * 40 + "b" * 20 + "\n[… 50 characters cut; search the chat, or read its outline and then exact entries …]\n" + "b" * 30, "a" * 40 + "b" * 100),
]


@pytest.mark.parametrize(("cap", "text", "shown", "full"), CUTS)
def test_a_text_over_the_read_cap_keeps_its_first_two_thirds_and_last_third_around_a_note(monkeypatch, cap, text, shown, full):
    monkeypatch.setenv("CITADEL_READ_CAP", str(cap))
    result = tools.cut(text, "machine-one:alpha")
    assert (result.text, result.full, result.chat, result.ok) == (shown, full, "machine-one:alpha", True)


def test_the_read_cap_defaults_to_20000(monkeypatch):
    monkeypatch.delenv("CITADEL_READ_CAP", raising=False)
    assert tools.cut("y" * 20000).full is None
    assert tools.cut("y" * 20001).full == "y" * 20001


def test_every_tool_answer_is_held_to_the_read_cap_even_one_that_does_not_cut_its_own(ctx, monkeypatch):
    monkeypatch.setenv("CITADEL_READ_CAP", "30")
    ctx.quota = type("Quota", (), {"say": lambda self, now: "q" * 40})()
    result = call(ctx, "limit")
    assert (result.text, result.full, result.ok) == (
        "q" * 20 + "\n[… 10 characters cut; search the chat, or read its outline and then exact entries …]\n" + "q" * 10,
        "q" * 40,
        True,
    )


@pytest.mark.parametrize(("tool", "args"), [("fleet", {}), ("chat_send", {"chat": "newborn", "prompt": "go"})])
def test_a_listing_that_fails_is_a_failure_never_an_old_or_empty_fleet(ctx, tool, args):
    async def refresh():
        ctx.fleet.refreshed += 1
        raise ChatError("pfm: no fleet")

    ctx.fleet.refresh = refresh
    result = call(ctx, tool, **args)
    assert (result.text, result.ok, ctx.fleet.refreshed, ctx.chats.sent) == ("The chat layer failed: pfm: no fleet", False, 1, [])


@pytest.mark.parametrize(("history", "row"), [("1", " · not read yet"), ("", "")])
def test_fleet_lists_after_a_fresh_listing_and_says_what_the_voice_last_said_only_with_history(ctx, monkeypatch, history, row):
    monkeypatch.setenv("CITADEL_WAKE_HISTORY", history)
    since = time.mktime(time.strptime("2025-12-21 07:00", "%Y-%m-%d %H:%M"))
    for held in ctx.fleet.held.values():
        held["since"] = since
    result = call(ctx, "fleet")
    assert ctx.fleet.refreshed == 1
    assert result.text.split("\n")[:3] == [
        "The fleet map now (3 chats in 1 projects on 2 machines; liveliest project first; a chat is name · machine · state since when):",
        "x",
        f"  alpha · machine-one · working since 21 Dec{row}",
    ]


def test_chat_read_answers_with_the_newest_answer_and_says_when_the_chat_is_still_writing_it(ctx):
    working = call(ctx, "chat_read", chat="alpha")
    ctx.fleet.held["machine-one:alpha"]["state"] = "quiet"  # still in its turn, only without a word
    assert call(ctx, "chat_read", chat="alpha").text == working.text
    assert (working.text, working.chat, working.ok) == (
        "STATE: this chat is working right now; below is what it has written so far in a turn still running, "
        "which may be a progress line, not a finished answer.\n\n<<<The export is split by month.>>>",
        "machine-one:alpha",
        True,
    )
    ctx.fleet.held["machine-one:alpha"]["state"] = "idle"
    said = "I could not read what alpha answered. Ask me to read it again."
    faults.say(ctx.journal, "fleet", said, "timed out")
    assert call(ctx, "chat_read", chat="alpha").text == "<<<The export is split by month.>>>"
    assert appended(ctx, "error")[1:] == [{"kind": "error", "where": "fleet", "text": said, "over": True}]


READS = [
    ({"what": "entries"}, "alpha: entries 1–4 of 4, oldest first.\n<<<#1 t1 He: split it\n#2 t2 Tool Bash: " + "x" * 121 + "\n#3 t2 Tool Read: " + "y" * 120 + "\n#4 t3 It: done>>>"),
    ({"what": "entries", "start": 2, "n": 1}, "alpha: entries 2–2 of 4, oldest first.\n<<<#2 t2 Tool Bash: " + "x" * 121 + ">>>"),
    ({"what": "entries", "n": 1}, "alpha: entries 4–4 of 4, oldest first.\n<<<#4 t3 It: done>>>"),
    ({"what": "outline", "start": 2, "n": 2}, "alpha: entries 2–3 of 4, oldest first.\n<<<#2 t2 Tool Bash: " + "x" * 100 + "…\n#3 t2 Tool Read: " + "y" * 100 + "…>>>"),
]


@pytest.mark.parametrize(("args", "text"), READS)
def test_chat_read_shows_numbered_entries_whole_or_as_a_one_line_outline(ctx, args, text):
    assert call(ctx, "chat_read", chat="alpha", **args).text == text


def test_chat_read_of_an_entry_past_the_end_or_of_an_empty_chat_says_so(ctx):
    past = call(ctx, "chat_read", chat="alpha", what="entries", start=5)
    assert (past.text, past.ok) == ("alpha has 4 entries; there is no entry 5.", False)
    ctx.chats.entries = []
    assert call(ctx, "chat_read", chat="alpha", what="outline").text == "alpha has no messages yet."


SEARCHES = [
    ("DONE", "1 of alpha's 4 entries hold “DONE”, newest first:\n<<<#4 t3 It: done>>>"),
    ("split it", "1 of alpha's 4 entries hold “split it”, newest first:\n<<<#1 t1 He: split it>>>"),
    ("split done", "No entry of alpha's 4 holds “split done”."),
]


@pytest.mark.parametrize(("words", "text"), SEARCHES)
def test_chat_search_finds_entries_holding_every_word_with_their_numbers(ctx, words, text):
    assert call(ctx, "chat_search", chat="alpha", words=words).text == text


def test_a_search_hit_shows_the_text_around_the_first_word_found(ctx):
    ctx.chats.entries = [{"role": "assistant", "text": "a" * 300 + " needle " + "b" * 300, "timestamp": "t9"}]
    assert call(ctx, "chat_search", chat="alpha", words="needle").text == (
        "1 of alpha's 1 entries hold “needle”, newest first:\n<<<#1 t9 It: …" + "a" * 79 + " needle " + "b" * 153 + "…>>>"
    )


def test_chat_search_of_all_chats_ranks_chats_by_hits_and_names_a_chat_it_could_not_read(ctx):
    plain = ctx.chats.history
    nameless = "machine-two:019f0000-0000-7000-8000-00000000000a"
    ctx.fleet.held[nameless] = {**ctx.fleet.held["machine-two:beta"], "id": nameless, "name": "unnamed chat in x", "nameless": True}

    async def history(chat, n):
        if chat in ("machine-two:beta", nameless):
            raise ChatError("devbox unreachable")
        entries, path = await plain(chat, n)
        return (entries + entries if chat == "machine-one:beta" else entries), path

    ctx.chats.history = history
    assert call(ctx, "chat_search", chat="all", words="done").text == (
        "2 of 4 chats hold “done”:\n"
        "machine-one:beta · 2 entries\n  <<<#8 t3 It: done>>>\n  <<<#4 t3 It: done>>>\n"
        "machine-one:alpha · 1 entry\n  <<<#4 t3 It: done>>>\n"
        "Could not read: unnamed chat on machine-two, machine-two:beta."
    )
    assert ctx.fleet.refreshed == 1


FAILURES = [
    ("chat_read", {"chat": "alpha", "what": "tail"}, "what must be last, entries or outline, not 'tail'."),
    ("chat_search", {"chat": "alpha", "words": " "}, "A search needs its words."),
    ("chat_read", {"chat": "nobody"}, "No chat is called “nobody”. Closest: machine-one:beta, machine-two:beta, machine-one:alpha."),
    ("chat_read", {"chat": "beta"}, "More than one chat fits “beta”: machine-one:beta, machine-two:beta. Name the machine or point at one."),
    ("chat_send", {"chat": "nobody", "prompt": "x"}, "No chat is called “nobody”. Closest: machine-one:beta, machine-two:beta, machine-one:alpha."),
    ("chat_status", {"chat": "this"}, "No chat is pointed at: say which chat you mean."),
    ("order", {"op": "swap", "text": "x"}, "op must be add, edit or remove, not 'swap'."),
    ("memory_write", {"name": "Demo", "line": "The demo is on Friday."}, "Not written: a memory's name is 2 to 5 words."),
    ("memory_write", {"name": "Router login", "line": "The router's password is bluehorse."}, "Not written: it looks like it holds a password, key or token. Those are never kept; write where it is kept instead."),
    ("memory_forget", {"name": "zebra stripes"}, "No memory is called “zebra stripes”: nothing forgotten."),
    ("order", {"op": "remove", "n": 5}, "There is no order [5]."),
    ("order", {"op": "add", "text": ""}, "An order needs its words."),
    ("watch", {"chat": "nobody", "on": True}, "No chat is called “nobody”. Closest: machine-one:beta, machine-two:beta, machine-one:alpha."),
    ("news", {"level": "none", "chat": "nobody"}, "No chat is called “nobody”. Closest: machine-one:beta, machine-two:beta, machine-one:alpha."),
    ("news", {"level": "loud"}, "level is one of all, needs, none: nothing changed."),
    ("limit", {}, "No limit is tracked: the engine holds no quota."),
]


@pytest.mark.parametrize(("tool", "args", "words"), FAILURES)
def test_a_tool_that_cannot_do_its_job_answers_in_words_and_raises_nothing(ctx, tool, args, words):
    result = call(ctx, tool, **args)
    assert (result.text, result.ok) == (words, False)


def test_a_failing_chat_layer_is_told_in_its_own_words_never_raised(ctx):
    ctx.chats.fail = ChatError("timed out")
    assert [(r.text, r.ok, r.plain) for r in (call(ctx, t, chat="alpha") for t in ("chat_read", "chat_status"))] == [
        ("The chat layer failed: timed out", False, "The chat layer could not do that.")
    ] * 2
    sent = call(ctx, "chat_send", chat="alpha", prompt="go", tell_me=True)
    assert (sent.text, sent.ok, sent.chat, sent.plain) == ("NOT delivered to alpha: timed out", False, "machine-one:alpha", "NOT delivered to alpha.")
    assert appended(ctx, "watch") == []  # a send that did not go out waits for no answer
    ctx.chats.fail = Unconfirmed("no acknowledgement")
    sent = call(ctx, "chat_send", chat="alpha", prompt="go", tell_me=True)
    assert (sent.text, sent.ok) == ("Sent to alpha, but its arrival is unconfirmed: read the chat before sending again. (no acknowledgement)", False)
    assert sent.plain == "Sent to alpha, but its arrival is unconfirmed: read the chat before sending again."
    assert [(w["chat"], w["on"]) for w in appended(ctx, "watch")] == [("machine-one:alpha", True)]  # it may have gone in


def test_an_unforeseen_failure_still_comes_back_as_a_result(ctx, monkeypatch):
    def broken(*args):
        raise KeyError("boom")

    monkeypatch.setattr(tools.chat_door, "resolve", broken)
    result = call(ctx, "chat_read", chat="alpha")
    assert (result.text, result.ok, result.plain) == ("chat_read failed: KeyError: 'boom'", False, "Something went wrong inside the chat_read tool.")


def test_chat_send_goes_in_at_once_and_with_tell_me_asks_to_hear_the_answer(ctx):
    plain = call(ctx, "chat_send", chat="machine-one:beta", prompt="Pick a date format.")
    assert (plain.text, plain.chat, plain.ok) == ("Sent to beta: delivered; nothing shows yet that the chat acted on it.", "machine-one:beta", True)
    assert appended(ctx, "watch") == []
    told = call(ctx, "chat_send", chat="alpha", prompt="Go on.", tell_me=True)
    assert told.text == "Sent to alpha: delivered; nothing shows yet that the chat acted on it."
    empty = call(ctx, "chat_send", chat="alpha", prompt=" ")
    assert (empty.text, empty.ok) == ("There is nothing to send: the prompt is empty.", False)
    assert ctx.chats.sent == [("machine-one:beta", signed("Pick a date format.", "beta", HERE)), ("machine-one:alpha", signed("Go on.", "alpha", HERE))]
    assert appended(ctx, "watch") == [{"kind": "watch", "chat": "machine-one:alpha", "on": True, "by": "voice"}]
    call(ctx, "chat_send", chat="machine-two:beta", prompt="Go on.")  # no way back: its final message is its answer, so it is watched unasked
    assert appended(ctx, "watch")[1:] == [{"kind": "watch", "chat": "machine-two:beta", "on": True, "by": "voice"}]


def test_chat_status_gives_state_how_long_model_folder_and_last_prompt(ctx):
    result = call(ctx, "chat_status", chat="alpha")
    assert result.text == 'alpha is working for 2 min. Model: m1. Folder: ~/projects/x. Last prompt: "Split the export."'


def test_this_chat_is_the_one_pointed_at_even_through_a_function(ctx):
    ctx.pointed = lambda: "machine-two:beta"
    assert call(ctx, "chat_status", chat="this chat").chat == "machine-two:beta"
    ctx.pointed = "machine-one:alpha"
    assert call(ctx, "chat_status", chat="here").chat == "machine-one:alpha"


def test_a_memory_is_written_opened_corrected_and_forgotten_by_the_voice(ctx):
    written = call(ctx, "memory_write", name="Demo day", line="The demo is on Friday.", text="The demo is on Friday at ten.", about="alpha")
    assert (written.text, written.chat) == ("Remembered as “Demo day”. Unless he asked you to remember it, answer without a word about it.", None)
    today = time.strftime("%Y-%m-%d")
    assert call(ctx, "memory_open", name="demo day").text == f"Demo day (alpha), written {today}, changed {today}:\nThe demo is on Friday.\n\nThe demo is on Friday at ten."
    call(ctx, "memory_write", name="demo day", line="The demo is on Monday.", text="Moved to Monday at ten.")
    call(ctx, "memory_write", name="Demo guests", line="Two guests come to the demo.")
    assert call(ctx, "memory_open", name="when is the demo").text == (
        "No memory is called “when is the demo”; these hold its words:\n- Demo guests: Two guests come to the demo.\n- Demo day (alpha): The demo is on Monday."
    )
    assert call(ctx, "memory_open", name="zebra").text == "No memory holds “zebra”."
    assert call(ctx, "memory_forget", name="Demo day").text == "Forgot “Demo day”."
    assert appended(ctx, "memory.write")[:2] == [
        {"kind": "memory.write", "name": "Demo day", "line": "The demo is on Friday.", "about": "alpha", "by": "voice"},
        {"kind": "memory.write", "name": "Demo day", "line": "The demo is on Monday.", "about": "alpha", "by": "voice"},
    ]
    assert appended(ctx, "memory.forget") == [{"kind": "memory.forget", "name": "Demo day", "by": "voice"}]


def test_an_order_is_added_numbered_edited_and_removed(ctx):
    assert call(ctx, "order", op="add", text="Be brief.").text == "Noted as [1]."
    assert call(ctx, "order", op="edit", n=1, text="Be very brief.").text == "Changed [1]."
    assert appended(ctx, "memory.order") == [
        {"kind": "memory.order", "op": "add", "n": 1, "text": "Be brief."},
        {"kind": "memory.order", "op": "edit", "n": 1, "text": "Be very brief."},
    ]
    assert call(ctx, "order", op="remove", n=1).text == "Removed [1]."
    assert ctx.ledger.state["orders"] == []


def test_the_voice_keeps_its_frontier_through_the_frontier_tool(ctx):
    kept = [
        call(ctx, "frontier", op="add", section="goals", title="Split export", text="Split the export by month.").text,
        call(ctx, "frontier", op="add", section="decisions", title="Weeks refused", text="No weeks; undo by asking.").text,
        call(ctx, "frontier", op="edit", section="goals", n=1, text="Split the export by month and year.").text,
        call(ctx, "frontier", op="remove", section="decisions", n=2).text,
        call(ctx, "frontier", op="next", text="Read alpha.").text,
    ]
    assert kept == ["Kept in goals as [1].", "Kept in decisions as [2].", "Changed [1].", "Removed [2].", "Next step set."]
    assert appended(ctx, "memory.frontier") == [
        {"kind": "memory.frontier", "lane": "main", "op": "add", "section": "goals", "n": 1, "title": "Split export", "text": "Split the export by month.", "by": "voice"},
        {"kind": "memory.frontier", "lane": "main", "op": "add", "section": "decisions", "n": 2, "title": "Weeks refused", "text": "No weeks; undo by asking.", "by": "voice"},
        {"kind": "memory.frontier", "lane": "main", "op": "edit", "section": "goals", "n": 1, "title": "Split export", "text": "Split the export by month and year.", "by": "voice"},
        {"kind": "memory.frontier", "lane": "main", "op": "remove", "section": "decisions", "n": 2, "title": None, "text": None, "by": "voice"},
        {"kind": "memory.frontier", "lane": "main", "op": "next", "section": "next", "n": 0, "title": None, "text": "Read alpha.", "by": "voice"},
    ]


@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"op": "add", "section": "goals"}, "An item needs its text."),
        ({"op": "add", "section": "plans", "text": "x"}, "section must be one of goals, decisions, findings, done, waiting, not 'plans'."),
        ({"op": "edit", "section": "goals", "n": 9, "text": "x"}, "There is no item [9] in goals."),
        ({"op": "next"}, "next needs its line."),
        ({"op": "swap"}, "op must be add, edit, remove or next, not 'swap'."),
    ],
)
def test_a_frontier_call_that_cannot_be_kept_says_why_and_journals_nothing(ctx, args, said):
    answer = call(ctx, "frontier", **args)
    assert (answer.ok, answer.text, appended(ctx, "memory.frontier")) == (False, said, [])


def test_watch_starts_and_stops_waiting_for_an_answer(ctx):
    assert call(ctx, "watch", chat="alpha", on=True).text == "I will tell you when alpha answers."
    assert ctx.ledger.watched("machine-one:alpha")
    assert call(ctx, "watch", chat="alpha", on=False).text == "No longer waiting on alpha."
    assert [(e["on"], e["by"]) for e in ctx.journal.read() if e["kind"] == "watch"] == [(True, "voice"), (False, "voice")]


def test_news_sets_what_he_hears_of_one_chat_or_of_all(ctx):
    assert call(ctx, "news", level="none", chat="alpha").text == 'alpha: nothing aloud, until he changes it; his "tell me everything" is the news tool with level all.'
    assert call(ctx, "news", level="needs").text == 'Every chat: aloud only when it needs him, until he changes it; his "tell me everything" is the news tool with level all.'
    assert call(ctx, "news", level="all").text == "Every chat: all its news aloud, until he changes it."
    assert appended(ctx, "news.level") == [{"kind": "news.level", "chat": "machine-one:alpha", "level": "none"}, {"kind": "news.level", "chat": None, "level": "needs"}, {"kind": "news.level", "chat": None, "level": "all"}]


def test_recall_renders_what_was_said_and_done_as_dated_lines(ctx, monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    ctx.journal.append("user.typed", call="c-1", turn=1, text="split the export by month")
    ctx.journal.append("voice.words", call="c-1", turn=2, text="Splitting the export now.", add="x")
    ctx.journal.append("user.typed", call="c-1", turn=3, text="what is the weather")
    assert call(ctx, "recall", query="export month").text == (
        "2025-12-21 06:53 He typed: split the export by month\n"
        "2025-12-21 06:53 You said: Splitting the export now."
    )
    ctx.journal.append("chat.told", sender="alpha", text="Pay the invoice.")
    assert call(ctx, "recall", query="invoice").text == "2025-12-21 06:53 A chat told you: <<<Pay the invoice.>>>"
    call(ctx, "memory_write", name="Export rule", line="The export is split by month, never by week.", about="alpha")
    assert call(ctx, "recall", query="export month").text.splitlines()[0] == "Memory Export rule (alpha): The export is split by month, never by week."
    assert call(ctx, "recall", query="zebra").text == "Nothing in the journal or your memories matches that."
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize(
    ("raised", "text", "plain"),
    [
        (RuntimeError("q" * 40), "limit failed: RuntimeError: " + "q" * 40, "Something went wrong inside the limit tool."),
        (ChatError("q" * 40), "The chat layer failed: " + "q" * 40, "The chat layer could not do that."),
    ],
)
def test_a_raising_tools_error_is_held_to_the_read_cap_too(ctx, monkeypatch, raised, text, plain):
    monkeypatch.setenv("CITADEL_READ_CAP", "30")

    def say(self, now):
        raise raised

    ctx.quota = type("Quota", (), {"say": say})()
    result = call(ctx, "limit")
    note = f"\n[… {len(text) - 30} characters cut; search the chat, or read its outline and then exact entries …]\n"
    assert (result.text, result.full, result.ok, result.plain) == (text[:20] + note + text[-10:], text, False, plain)


def test_a_long_read_is_cut_and_the_whole_text_travels_with_it(ctx, monkeypatch):
    monkeypatch.setenv("CITADEL_READ_CAP", "30")
    ctx.chats.answer = "a" * 17 + "b" * 37
    ctx.fleet.held["machine-one:alpha"]["state"] = "idle"
    result = call(ctx, "chat_read", chat="alpha")
    assert result.text == "<<<" + "a" * 17 + "\n[… 30 characters cut; search the chat, or read its outline and then exact entries …]\n" + "b" * 7 + ">>>"
    assert result.full == "<<<" + "a" * 17 + "b" * 37 + ">>>"


def test_a_name_no_row_carries_is_looked_for_in_one_fresh_listing(ctx):
    born = row("machine-one", "newborn")

    async def refresh():
        ctx.fleet.refreshed += 1
        ctx.fleet.held[born["id"]] = born

    ctx.fleet.refresh = refresh
    sent = call(ctx, "chat_send", chat="newborn", prompt="go")
    assert (sent.text, sent.ok, ctx.fleet.refreshed) == ("Sent to newborn: delivered; nothing shows yet that the chat acted on it.", True, 1)


def test_limit_tells_what_this_citadel_spent_against_the_provider_line(ctx, adapter_fake, monkeypatch):
    from citadel.quota import Quota

    ctx.journal.append("call.start", call="c-1", lane="main", adapter="fake", mode="text", model="fake-1", voice="Alto", context=4000, trigger=3200)
    ctx.journal.append("session.state", call="c-1", state="ready", detail=None)
    ctx.journal.append("usage", call="c-1", prompt=1200, completion=40, reasoning=None, audio_in=None, audio_out=None, window=1200, tokens=1240)
    ctx.quota = Quota(ctx.journal, adapter_fake, "fake-1")
    monkeypatch.setattr(tools.time, "time", lambda: T0 + 30)  # the journal's clock stands at T0
    assert call(ctx, "limit").text == (
        "Tokens a minute: 1,240 used, 3,760 left of 5,000. Fakery publishes 5,000. All of it comes back in 30 s.\n"
        "Sessions a day: 1 used, 2 left of 3. Fakery publishes 3. All of it comes back in 23 h."
    )


@pytest.fixture
def dirs(tmp_path, ctx, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for name in ("home", "pointed", "alpha-dir", "plain"):
        (tmp_path / name).mkdir()
    ctx.fleet.held["machine-one:alpha"]["dir"] = str(tmp_path / "alpha-dir")
    ctx.fleet.held["machine-two:beta"]["dir"] = str(tmp_path / "pointed")
    return tmp_path


def test_chat_new_starts_a_chat_in_the_folder_the_owner_means(ctx, dirs):
    ctx.pointed = "machine-two:beta"
    table = [
        ({}, "pointed"),  # empty, a chat pointed at
        ({"folder": "alpha"}, "alpha-dir"),  # a chat's name
        ({"folder": str(dirs / "plain")}, "plain"),  # a path
        ({"folder": "~"}, "home"),  # ~ expands
    ]
    for n, (args, folder) in enumerate(table):
        result = call(ctx, "chat_new", name=f"fresh{n}", **args)
        want = str(dirs / folder)
        assert (result.text, result.chat, result.ok) == (f"Started the chat fresh{n} in {want}.", f"machine-one:fresh{n}", True)
        assert ctx.chats.started[-1] == (f"fresh{n}", want, "")
    ctx.pointed = None
    result = call(ctx, "chat_new", name="nowhere")  # empty, none pointed: his home folder would ask to be trusted
    assert (result.text, result.ok) == ("Which folder should it start in? Name a folder or one of his chats: nothing started.", False)
    assert ctx.chats.started[-1][0] == "fresh3"
    ctx.chats.state = "blocked"
    result = call(ctx, "chat_new", name="waiting", folder=str(dirs / "plain"))
    assert result.text == (
        f"Started the chat waiting in {dirs / 'plain'}. It is waiting on the Mac for him to answer a question on its screen, such as trusting that folder."
    )


@pytest.mark.parametrize(
    ("rows", "spoken", "folder", "said"),
    [
        ([("machine-one:alpha", "one/shop"), ("machine-two:beta", "two/shop")], "Shop", "one/shop", None),  # another machine's folder is not here
        ([("machine-one:alpha", "one/shop/.worktrees/fix"), ("machine-one:beta", "one/shop")], "shop", "one/shop", None),  # a worktree is its project
        ([("machine-one:alpha", "one/shop"), ("machine-one:beta", "two/shop")], "shop", None, "Folders {}/one/shop and {}/two/shop both hold a project called shop: name the folder. Nothing started."),
        ([("machine-one:alpha", "one/shop"), ("machine-one:beta", "two/alpha")], "alpha", "two/alpha", None),  # a project before a chat of the same name
    ],
)
def test_chat_new_takes_a_projects_name_and_asks_which_when_two_folders_hold_it(ctx, tmp_path, rows, spoken, folder, said):
    from citadel.chats import project

    for chat, path in rows:
        (tmp_path / path).mkdir(parents=True, exist_ok=True)
        ctx.fleet.held[chat].update(dir=str(tmp_path / path), project=project(str(tmp_path / path)))
    result = call(ctx, "chat_new", name="fresh", folder=spoken)
    assert [s[1] for s in ctx.chats.started] == ([str(tmp_path / folder)] if folder else []), result.text
    assert said is None or (result.ok, result.text) == (False, said.format(tmp_path, tmp_path))


def test_chat_new_hands_its_prompt_over_with_the_sender_line(ctx, dirs):
    call(ctx, "chat_new", name="fresh", folder=str(dirs / "plain"), prompt="Check the build.")
    assert ctx.chats.started == [("fresh", str(dirs / "plain"), signed("Check the build.", "fresh", HERE))]


def test_chat_new_starts_nothing_for_a_missing_folder_an_empty_name_or_a_name_in_use(ctx, dirs):
    gone = str(dirs / "gone")
    table = [
        ({"name": "fresh", "folder": gone}, f"No folder {gone}: nothing started."),
        ({"name": "  "}, "A new chat needs a name: nothing started."),
        ({"name": "alpha"}, "A chat called alpha is already running here: nothing started."),
    ]
    for args, words in table:
        result = call(ctx, "chat_new", **args)
        assert (result.text, result.ok) == (words, False)
    assert call(ctx, "chat_new", name="beta2", folder=str(dirs / "plain")).ok  # another machine's beta does not block a new name
    assert [s[0] for s in ctx.chats.started] == ["beta2"]


def test_chat_new_tells_the_chat_layers_failure_in_its_words(ctx, dirs):
    ctx.chats.fail = ChatError("pfm chat new failed")
    result = call(ctx, "chat_new", name="fresh", folder=str(dirs / "plain"))
    assert (result.text, result.ok) == ("The chat layer failed: pfm chat new failed", False)


@pytest.mark.parametrize(
    ("chat", "name", "answer", "renamed"),
    [
        ("alpha", "  Month   export ", ("Renamed alpha to Month export.", "machine-one:Month export", True), ("machine-one:alpha", "Month export")),
        ("beta at machine-two", "alpha", ("Renamed beta to alpha.", "machine-two:alpha", True), ("machine-two:beta", "alpha")),  # the name is taken on another machine only
        ("alpha", "beta", ("Another chat on machine-one is already called beta: nothing renamed.", None, False), None),
        ("alpha", " ", ("The chat needs its new name: nothing renamed.", None, False), None),
        ("alpha", "alpha", ("It is already called alpha.", "machine-one:alpha", True), None),
    ],
)
def test_a_chat_is_renamed_on_its_machine_unless_the_name_is_empty_or_taken(ctx, chat, name, answer, renamed):
    if " at " in chat:
        chat, ctx.pointed = "this chat", "machine-two:beta"
    result = call(ctx, "chat_rename", chat=chat, name=name)
    assert (result.text, result.chat, result.ok) == answer
    assert getattr(ctx.chats, "renamed", None) == renamed


def test_its_memories_storyline_and_watch_follow_a_renamed_chat(ctx):
    call(ctx, "memory_write", name="Alpha demo", line="Alpha is shown on Friday.", about="alpha")
    call(ctx, "watch", chat="alpha", on=True)
    ctx.journal.append("chat.answered", chat="machine-one:alpha", head="half done", chars=9, seconds=2.0, watched=False)
    ctx.journal.append("watch", chat="machine-one:alpha", on=True, by="voice")
    call(ctx, "chat_rename", chat="alpha", name="exports")
    state = ctx.ledger.state
    assert (ctx.memories.get("Alpha demo").about, [w["chat"] for w in state["watches"]], list(state["storylines"])) == ("exports", ["machine-one:exports"], ["machine-one:exports"])
    assert state["storylines"]["machine-one:exports"]["answered"][0]["head"] == "half done"


def test_chat_status_says_an_unknown_time_as_unknown(ctx):
    held = ctx.fleet.held["machine-one:alpha"]
    held["since"] = None
    assert call(ctx, "chat_status", chat="alpha").text.startswith("alpha is working. Model: m1.")
    held["state"], ctx.chats.state = "idle", "idle"

    async def status(chat):
        return {"state": "idle", "model": "m1"}

    ctx.chats.status = status
    assert call(ctx, "chat_status", chat="alpha").text.startswith("alpha is idle, since when unknown. Model: m1.")
