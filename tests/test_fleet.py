import asyncio
import sqlite3
from types import SimpleNamespace

import pytest
from loguru import logger

from citadel import chats as chat_door
from citadel import fleet as fleet_module
from citadel import news as news_module
from citadel.chats import ChatError, Unanswered
from citadel.fleet import Fleet
from citadel.journal import Journal
from citadel.ledger import Ledger

T0 = 1766300000.0


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


class FakeChats:
    """The chat door as the watcher sees it: listings and reads scripted per test."""

    def __init__(self):
        self.listings = []  # each: (rows, failures) or a ChatError
        self.statuses = {}  # id -> status object or ChatError
        self.answers = {}  # id -> text or ChatError
        self.dialogs = {}  # id -> the question on its screen or ChatError
        self.lines = []  # what pfm's watcher prints
        self.herds = {}  # machine -> Herdr's readings there, or the ChatError it is lost with
        self.herded = []  # the machine of each reader of Herdr started
        self.ended = []  # the same of each that ended
        self.read = []  # ("status"|"last", id), in order

    async def list(self):
        listing = self.listings.pop(0) if len(self.listings) > 1 else self.listings[0]
        if isinstance(listing, ChatError):
            raise listing
        return listing

    async def status(self, chat):
        self.read.append(("status", chat))
        found = self.statuses.get(chat, ChatError("no status"))
        if isinstance(found, ChatError):
            raise found
        return found

    async def last(self, chat):
        self.read.append(("last", chat))
        found = self.answers[chat]
        if isinstance(found, ChatError):
            raise found
        return found

    async def here(self):
        return "machine-one"

    async def watching(self, quiet_seconds):
        for line in self.lines:
            yield line
        await asyncio.Event().wait()
        yield ""

    async def herd(self, machine):
        readings = self.herds.get(machine, ChatError("no Herdr runs there"))
        if isinstance(readings, ChatError):
            raise readings
        self.herded.append(machine)
        try:
            for reading in readings:
                yield reading
                await asyncio.sleep(0.01)
            await asyncio.Event().wait()
        finally:
            self.ended.append(machine)

    asks = staticmethod(chat_door.asks)

    async def dialog(self, chat):
        found = self.dialogs.get(chat)
        if isinstance(found, ChatError):
            raise found
        return found

    @staticmethod
    def work(status):
        return status.get("bytes")


def chat(machine, name, state="idle", prompt="p", dir="~/projects/x", project="x"):
    return {"id": f"{machine}:{name}", "machine": machine, "name": name, "state": state, "dir": dir, "project": project, "last_prompt": prompt}


def status(engine="cc", model="m1", size=100, idle=None, last="A done", **more):
    return {"engine": engine, "model": model, "bytes": size, "last": last, **more} | ({"idle_seconds": idle} if idle is not None else {})


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def chats():
    return FakeChats()


@pytest.fixture
def journal(tmp_path, clock):
    return Journal(tmp_path / "journal", clock=clock)


@pytest.fixture
def watcher(chats, journal, clock, tmp_path):
    return Fleet(chats, journal, Ledger(journal, tmp_path / "ledger.json"), clock=clock)


def events(journal, since=0):
    return [{k: v for k, v in e.items() if k not in ("seq", "t")} for e in journal.read(since)]


async def step(watcher, listing, chats=None):
    """One listing, and the reads it started."""
    chats = chats or watcher.chats
    chats.listings = [listing]
    await watcher.refresh()
    await watcher.settle()


def test_the_first_listing_is_one_snapshot_then_each_new_chat_gets_its_status_once(watcher, chats, journal):
    chats.statuses = {"machine-one:alpha": status(size=48211, idle=0), "machine-two:beta": ChatError("unreachable"), "machine-two:gamma": status(idle=300)}
    one, two, three = chat("machine-one", "alpha", "working"), chat("machine-two", "beta"), chat("machine-two", "gamma")
    asyncio.run(step(watcher, ([one, two, three], [])))
    first = {**one, "engine": None, "model": None, "since": None, "work": None}
    second = {**two, "engine": None, "model": None, "since": None, "work": None}
    third = {**three, "engine": None, "model": None, "since": None, "work": None}
    assert events(journal) == [
        {"kind": "fleet.snapshot", "chats": [first, second, third], "failures": []},
        {"kind": "fleet.change", "chat": "machine-one:alpha", "row": {**first, "engine": "cc", "model": "m1", "work": 48211}, "changed": ["engine", "model", "work"]},
        {"kind": "fleet.change", "chat": "machine-two:gamma", "row": {**third, "engine": "cc", "model": "m1", "since": T0 - 300}, "changed": ["engine", "model", "since"]},
    ]
    assert watcher.rows() == {"machine-one:alpha": {**first, "engine": "cc", "model": "m1", "work": 48211}, "machine-two:beta": second, "machine-two:gamma": {**third, "engine": "cc", "model": "m1", "since": T0 - 300}}
    asyncio.run(step(watcher, ([one, two, three], [])))
    assert sorted(chats.read) == [("status", "machine-one:alpha"), ("status", "machine-two:beta"), ("status", "machine-two:gamma")]  # no second read; no new event
    assert len(events(journal)) == 3


def test_a_chat_that_appears_changes_or_leaves_is_one_change_event(watcher, chats, journal, clock):
    alpha = chat("machine-one", "alpha")
    asyncio.run(step(watcher, ([alpha], [])))
    seen = journal.last_seq
    clock.t += 30
    beta = chat("machine-one", "beta", "working", dir="~/projects/y", project="y")
    asyncio.run(step(watcher, ([chat("machine-one", "alpha", "blocked", "new prompt", "~/projects/z", "z"), beta], [])))
    row = {"id": "machine-one:alpha", "machine": "machine-one", "name": "alpha", "state": "blocked", "dir": "~/projects/z", "project": "z", "last_prompt": "new prompt",
           "engine": None, "model": None, "since": T0 + 30, "work": None}  # fmt: skip
    new = {**beta, "engine": None, "model": None, "since": None, "work": None}
    assert events(journal, seen) == [
        {"kind": "fleet.change", "chat": "machine-one:alpha", "row": row, "changed": ["state", "dir", "project", "last_prompt"]},
        {"kind": "fleet.change", "chat": "machine-one:beta", "row": new, "changed": ["new"]},
        {"kind": "chat.halted", "chat": "machine-one:alpha", "how": "waits", "text": ""},
    ]
    seen = journal.last_seq
    asyncio.run(step(watcher, ([beta], [])))
    assert events(journal, seen) == [
        {"kind": "fleet.change", "chat": "machine-one:alpha", "row": None, "changed": []},
    ]
    assert list(watcher.rows()) == ["machine-one:beta"]


def test_a_state_keeps_its_since_until_the_state_changes(watcher, chats, journal, clock):
    chats.statuses = {"machine-one:alpha": status(idle=0)}
    asyncio.run(step(watcher, ([chat("machine-one", "alpha", "idle")], [])))
    clock.t += 50
    asyncio.run(step(watcher, ([chat("machine-one", "alpha", "idle", "other prompt")], [])))
    assert watcher.rows()["machine-one:alpha"]["since"] == T0
    clock.t += 50
    chats.statuses = {"machine-one:alpha": status(idle=70)}  # ended: its age is since its last answer, not since it ended
    asyncio.run(step(watcher, ([chat("machine-one", "alpha", "dead", "other prompt")], [])))
    assert watcher.rows()["machine-one:alpha"]["since"] == T0 + 30


ANSWERS = [
    ("working", "idle", True),
    ("working", "waiting", True),
    ("working", "dead", False),
    ("working", "blocked", False),
    ("idle", "working", False),
    ("idle", "waiting", False),
]


@pytest.mark.parametrize(("before", "after", "answers"), ANSWERS)
def test_a_chat_that_leaves_working_for_idle_or_waiting_has_answered(watcher, chats, journal, clock, before, after, answers):
    chats.answers = {"machine-one:alpha": "The export is split by month."}
    asyncio.run(step(watcher, ([chat("machine-one", "alpha", before)], [])))
    clock.t += 95
    asyncio.run(step(watcher, ([chat("machine-one", "alpha", after)], [])))
    found = [e for e in events(journal) if e["kind"] == "chat.answered"]
    wanted = [{"kind": "chat.answered", "chat": "machine-one:alpha", "head": "The export is split by month.", "chars": 29, "seconds": None, "watched": False}]  # its turn's start was never seen
    assert found == (wanted if answers else [])
    assert [e for e in events(journal) if e["kind"] == "error"] == []
    assert (("last", "machine-one:alpha") in chats.read) is answers


QUICK = [  # the listings after one of an idle chat with an old prompt: (state, last prompt) each
    ([("idle", "new"), ("idle", "new"), ("idle", "new")], [3.0]),  # prompted and answered between two listings
    ([("idle", "new"), ("working", "new"), ("idle", "new"), ("idle", "new")], [3.0]),  # seen working: answered once, by that
    ([("working", "new"), ("working", "new"), ("working", "new")], []),
    ([("idle", "first"), ("idle", "second"), ("idle", "second")], [3.0, 3.0]),  # a second prompt seen as the first is answered
]


@pytest.mark.parametrize(("listings", "answers"), QUICK)
def test_a_new_prompt_on_a_chat_that_stays_idle_has_been_answered(watcher, chats, journal, clock, listings, answers):
    chats.answers = {"machine-one:alpha": "mango"}
    asyncio.run(step(watcher, ([chat("machine-one", "alpha", "idle", prompt="old")], [])))
    for state, prompt in listings:
        clock.t += 3
        asyncio.run(step(watcher, ([chat("machine-one", "alpha", state, prompt=prompt)], [])))
    found = [{"chat": e["chat"], "seconds": e["seconds"]} for e in events(journal) if e["kind"] == "chat.answered"]
    assert found == [{"chat": "machine-one:alpha", "seconds": seconds} for seconds in answers]


@pytest.mark.parametrize(("last", "prompt", "answers"), [("A newer", "new", 1), ("A old", "new", 0), ("A newer", None, 0)])
def test_a_new_prompt_alone_is_an_answer_only_when_the_transcript_grew(watcher, chats, journal, last, prompt, answers):
    chats.answers = {"machine-one:alpha": "mango"}
    chats.statuses = {"machine-one:alpha": status(last="A old")}
    asyncio.run(step(watcher, ([chat("machine-one", "alpha", "idle", prompt="old")], [])))
    chats.statuses = {"machine-one:alpha": status(last=last)}
    for _ in range(2):
        asyncio.run(step(watcher, ([chat("machine-one", "alpha", "idle", prompt=prompt)], [])))
    assert [e["kind"] for e in events(journal)].count("chat.answered") == answers
    assert watcher.rows()["machine-one:alpha"]["last_prompt"] == prompt


def test_a_prompt_seen_before_a_chat_left_is_not_answered_when_it_returns(watcher, chats, journal, clock):
    chats.answers = {"machine-one:alpha": "mango"}
    alpha, other = chat("machine-one", "alpha", "idle", prompt="old"), chat("machine-one", "beta")
    for listing in ([alpha, other], [{**alpha, "last_prompt": "new"}, other], [other], [{**alpha, "last_prompt": "new"}, other], [{**alpha, "last_prompt": "new"}, other]):
        clock.t += 3
        asyncio.run(step(watcher, (listing, [])))
    assert [e for e in events(journal) if e["kind"] == "chat.answered"] == []
    assert sorted(watcher.rows()) == ["machine-one:alpha", "machine-one:beta"]


def test_an_answer_is_cut_to_600_characters_and_counted_whole(watcher, chats, journal):
    texts = {"a": "a" * 599, "b": "b" * 600, "c": "c" * 601}
    for name, text in texts.items():
        chats.answers[f"machine-one:{name}"] = text
    names = list(texts)
    asyncio.run(step(watcher, ([chat("machine-one", n, "working") for n in names], [])))
    asyncio.run(step(watcher, ([chat("machine-one", n, "idle") for n in names], [])))
    got = {e["chat"]: (len(e["head"]), e["chars"]) for e in events(journal) if e["kind"] == "chat.answered"}
    assert got == {"machine-one:a": (599, 599), "machine-one:b": (600, 600), "machine-one:c": (600, 601)}


def test_an_answer_the_owner_asked_to_hear_is_marked_watched_and_its_work_is_read_again(watcher, chats, journal, tmp_path):
    chats.statuses = {"machine-one:alpha": status(size=10)}
    chats.answers = {"machine-one:alpha": "done"}
    journal.append("watch", chat="machine-one:alpha", on=True, by="voice")
    asyncio.run(step(watcher, ([chat("machine-one", "alpha", "working")], [])))
    chats.statuses = {"machine-one:alpha": status(size=99)}
    seen = journal.last_seq
    asyncio.run(step(watcher, ([chat("machine-one", "alpha", "idle")], [])))
    kinds = [(e["kind"], e.get("watched", e.get("changed"))) for e in events(journal, seen)]
    assert kinds == [
        ("fleet.change", ["state"]),
        ("chat.answered", True),
        ("watch", None),  # the ledger ends the watch
        ("fleet.change", ["work"]),
    ]
    assert watcher.rows()["machine-one:alpha"]["work"] == 99


def test_an_answer_that_cannot_be_read_is_an_error_and_not_an_answer(watcher, chats, journal):
    chats.answers = {"machine-one:alpha": ChatError("timed out")}
    asyncio.run(step(watcher, ([chat("machine-one", "alpha", "working")], [])))
    seen = journal.last_seq
    asyncio.run(step(watcher, ([chat("machine-one", "alpha", "idle")], [])))
    assert [e["kind"] for e in events(journal, seen)] == ["fleet.change", "error", "chat.halted"]
    assert events(journal, seen)[1] == {"kind": "error", "where": "fleet", "text": "I could not read what alpha answered. Ask me to read it again."}
    assert events(journal, seen)[2] == {"kind": "chat.halted", "chat": "machine-one:alpha", "how": "unread", "text": ""}
    seen = journal.last_seq
    asyncio.run(step(watcher, ([], [])))  # the chat is gone, and with it what could be read again
    assert [(e["text"], e["over"]) for e in events(journal, seen) if e["kind"] == "error"] == [("I could not read what alpha answered. Ask me to read it again.", True)]


def told(journal, since=0):
    """What the journal says happened, each event as one short tuple."""
    short = []
    for e in events(journal, since):
        if e["kind"] == "fleet.change":
            short.append((e["chat"].partition(":")[2], e["changed"], e["row"] and e["row"]["state"]))
        elif e["kind"] == "chat.answered":
            short.append(("answered", e["chat"].partition(":")[2], e["seconds"]))
        elif e["kind"] == "chat.halted":
            short.append((e["how"], e["chat"].partition(":")[2], e["text"]))
        elif e["kind"] == "chat.renamed":
            short.append(("renamed", e["chat"], e["now"]))
    return short


CUT_ASKING = 'T AskUserQuestion|{"questions":[{"question":"Caf\\u00'  # pfm cut it inside an escape
ASKING = 'T AskUserQuestion|{"questions":[{"question":"By \\"month\\" or by week?","header":"x"},{"question":"And the ti'
CHANGED = ["state"]
HEARD = [  # (state in the first listing, status.last, watcher lines, what the journal tells)
    ("idle", "A done", ["WORKING"], [("alpha", CHANGED, "working")]),
    ("working", "A done", ["IDLE"], [("alpha", CHANGED, "idle"), ("answered", "alpha", None)]),
    ("idle", "A done", ["WORKING", "IDLE"], [("alpha", CHANGED, "working"), ("alpha", CHANGED, "idle"), ("answered", "alpha", 0.0)]),  # a turn shorter than a sample
    ("working", ASKING, ["IDLE"], [("alpha", CHANGED, "idle"), ("alpha", CHANGED, "blocked"), ("waits", "alpha", 'By "month" or by week? And the ti')]),
    ("working", CUT_ASKING, ["IDLE"], [("alpha", CHANGED, "idle"), ("alpha", CHANGED, "blocked"), ("waits", "alpha", "Caf")]),
    ("working", "U and now?", ["IDLE"], [("alpha", CHANGED, "idle"), ("alpha", CHANGED, "blocked"), ("waits", "alpha", "")]),  # no answer ever written
    ("working", "A [turn aborted: interrupted]", ["IDLE"], [("alpha", CHANGED, "idle")]),
    ("working", 'T Bash|{"command":"make"}', ["BLOCKED"], [("alpha", CHANGED, "blocked"), ("waits", "alpha", "a go for its Bash call")]),
    ("working", "A done", ["QUIET"], [("alpha", CHANGED, "quiet"), ("quiet", "alpha", "")]),
    ("working", "A done", ["IDLE error=api_error"], [("alpha", CHANGED, "error"), ("error", "alpha", "api_error")]),
    ("working", None, ["IDLE"], [("alpha", CHANGED, "idle")]),  # it stands before its first turn
    ("blocked", "A done", ["EXIT"], [("alpha", CHANGED, "dead")]),  # closed under his eyes
    ("working", "A done", ["EXIT"], [("alpha", CHANGED, "dead"), ("died", "alpha", "")]),
    ("idle", "A done", ["DEAD"], [("alpha", CHANGED, "dead")]),  # it was at rest: closed, not died
]


def say(watcher, *lines):
    for text in lines:
        watcher.heard(*chat_door.parse_watch(text))


SCREENS = [  # what the screen shows of a turn whose end the transcript does not hold, what he is told it waits for
    ("Red or blue?", "Red or blue?"),
    (ChatError("no pane"), ""),
]


@pytest.mark.parametrize(("line", "screen", "text"), [(line, *row) for line in ("IDLE", "BLOCKED") for row in SCREENS])
def test_a_question_the_transcript_does_not_hold_is_read_from_the_screen(watcher, chats, journal, quick, line, screen, text):
    chats.statuses, chats.dialogs = {"machine-one:alpha": status(last="U and now?")}, {"machine-one:alpha": screen}

    async def scene():
        await step(watcher, ([chat("machine-one", "alpha", "working")], []))
        watcher.listen("machine-one")
        say(watcher, "SEEN alpha working", f"{line} alpha")
        await watcher.settle()

    asyncio.run(scene())
    assert told(journal)[-1] == ("waits", "alpha", text)


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(fleet_module, "ASK_AGAIN", 0)


@pytest.mark.parametrize(("before", "last", "lines", "tells"), HEARD)
def test_a_watcher_line_is_one_event_and_the_listing_adds_none(watcher, chats, journal, clock, quick, before, last, lines, tells):
    chats.statuses, chats.answers = {"machine-one:alpha": status(last=last)}, {"machine-one:alpha": "done"}

    async def scene():
        await step(watcher, ([chat("machine-one", "alpha", before), chat("machine-two", "alpha")], []))
        watcher.listen("machine-one")
        say(watcher, f"SEEN alpha {before}")
        clock.t += 30
        seen = journal.last_seq
        say(watcher, *(word.replace(" ", " alpha ", 1) if " " in word else f"{word} alpha" for word in lines))
        await watcher.settle()
        state = watcher.rows()["machine-one:alpha"]["state"]
        for listed in ("idle", "working", state):  # whatever the listing says now, the watcher holds this chat
            if state not in ("dead", "blocked"):
                await step(watcher, ([chat("machine-one", "alpha", listed), chat("machine-two", "alpha")], []))
        return told(journal, seen)

    assert asyncio.run(scene()) == tells


def test_the_watcher_gone_and_back_tells_nothing_twice_and_what_changed_meanwhile_once(watcher, chats, journal, clock):
    chats.answers = {"machine-one:alpha": "done", "machine-one:beta": "done"}
    names = ("alpha", "beta", "gamma")
    listing = lambda *states: ([chat("machine-one", n, s) for n, s in zip(names, states)], [])  # noqa: E731

    async def scene():
        await step(watcher, listing("working", "working", "working"))
        watcher.listen("machine-one")
        say(watcher, "SEEN alpha working", "SEEN beta working", "SEEN gamma quiet")  # gamma was quiet before the engine: no news
        say(watcher, "IDLE alpha", "WORKING gamma", "QUIET gamma quiet_seconds=900")
        await watcher.settle()
        watcher.unheard()
        await step(watcher, listing("idle", "idle", "working"))  # beta finished while no watcher ran
        watcher.listen("machine-one")
        say(watcher, "SEEN alpha idle", "SEEN beta idle", "SEEN gamma quiet")
        await watcher.settle()

    asyncio.run(scene())
    assert [t for t in told(journal) if t[0] in ("answered", "quiet")] == [("quiet", "gamma", ""), ("answered", "alpha", None), ("answered", "beta", None)]


def test_a_chat_the_watcher_names_before_the_listing_does_keeps_its_lines(watcher, chats, journal):
    chats.answers = {"machine-one:beta": "done"}

    async def scene():
        await step(watcher, ([chat("machine-one", "alpha")], []))
        watcher.listen("machine-one")
        seen = journal.last_seq
        say(watcher, "SEEN beta working", "IDLE beta")
        await step(watcher, ([chat("machine-one", "alpha"), chat("machine-one", "beta", "working")], []))
        return told(journal, seen)

    assert asyncio.run(scene()) == [("beta", ["new"], "working"), ("beta", CHANGED, "idle"), ("answered", "beta", None)]


def test_the_running_fleet_hears_its_watcher(watcher, chats, journal):
    chats.answers, chats.listings = {"machine-one:alpha": "done"}, [([chat("machine-one", "alpha", "working")], [])]
    chats.lines = ["SEEN alpha working", "IDLE alpha"]

    async def scene():
        run = asyncio.ensure_future(watcher.run())
        try:
            for _ in range(500):
                if any(t[0] == "answered" for t in told(journal)):
                    break
                await asyncio.sleep(0.01)
        finally:
            run.cancel()

    asyncio.run(scene())
    assert told(journal)[-1] == ("answered", "alpha", None)


def agent(status, name="alpha", session=None, completion=None):
    """One agent as citadel/herdr.py reads it."""
    return {"session": session, "name": name, "status": status, "completion": completion}


HERDED = [  # (the state in the first listing, status, what comes then: Herdr's readings, watcher lines, None for Herdr out of reach; the journal)
    ("working", {}, [agent("working"), agent("done", completion=4), agent("idle", completion=4)], [("seen", "working", True), ("state seen", "idle", False), ("answered", ""), ("seen", "idle", True)]),
    ("idle", {}, [agent("done", completion=4)], [("seen", "idle", False)]),  # finished before the engine: a mark, no news
    ("idle", {}, [agent("idle", completion=4), agent("done", completion=6)], [("seen", "idle", True), ("seen", "idle", False), ("answered", "")]),  # a turn between two readings
    ("idle", {}, [agent("idle", completion=6), agent("idle", completion=2)], [("seen", "idle", True)]),  # Herdr started anew and counts anew
    ("working", {}, [agent("working"), agent("blocked")], [("seen", "working", True), ("state", "blocked", True), ("waits", "")]),
    ("blocked", {}, [agent("blocked")], [("seen", "blocked", True)]),
    ("idle", {}, [agent("blocked")], [("state seen", "blocked", True)]),  # it stood so when the engine started
    ("idle", {}, [agent("unknown")], []),
    ("dead", {}, [agent("idle")], []),
    ("working", {}, [agent("working"), "IDLE alpha", "BLOCKED alpha"], [("seen", "working", True)]),  # Herdr's word stands
    ("working", {}, [agent("working"), "SEEN alpha idle", "QUIET alpha", agent("working"), "WORKING alpha"], [("seen", "working", True), ("state", "quiet", True), ("quiet", ""), ("state", "working", True)]),
    ("working", {}, [agent("working"), "SEEN alpha idle", "QUIET alpha", agent("done")], [("seen", "working", True), ("state", "quiet", True), ("quiet", ""), ("state seen", "idle", False), ("answered", "")]),
    ("working", {}, [agent("working"), "EXIT alpha", agent("working")], [("seen", "working", True), ("state", "dead", True), ("died", ""), ("seen", "dead", None)]),
    (
        "working",
        {"state": "error", "error": "api_error"},
        [agent("working"), agent("done", completion=4), "IDLE alpha error=api_error", agent("done", completion=4)],
        [("seen", "working", True), ("state seen", "idle", False), ("state", "error", False), ("error", "api_error")],
    ),
    ("working", {"last": ASKING}, [agent("working"), agent("done", completion=4)], [("seen", "working", True), ("state seen", "idle", False), ("waits", 'By "month" or by week? And the ti')]),
    ("working", {}, [agent("working"), [agent("done", completion=4), agent("working")]], [("seen", "working", True), ("state seen", "idle", False), ("state seen", "working", True)]),  # it went on at once
    ("working", {}, [agent("working"), None], [("seen", "working", True), ("seen", "working", None)]),
    ("working", {}, [agent("working"), None, agent("idle", completion=4)], [("seen", "working", True), ("seen", "working", None), ("state seen", "idle", True), ("answered", "")]),
    (  # it finished, Herdr is lost, the listing calls it working: its end was told
        "working",
        {},
        [agent("working"), agent("done", completion=4), None, "WORKING alpha", agent("done", completion=4)],
        [("seen", "working", True), ("state seen", "idle", False), ("answered", ""), ("seen", "idle", None), ("state", "working", None), ("state seen", "idle", False)],
    ),
    ("idle", {}, [agent("idle"), None, agent("blocked")], [("seen", "idle", True), ("seen", "idle", None), ("state seen", "blocked", True), ("waits", "")]),  # it asked while Herdr was lost
    ("working", {}, [agent("working"), [agent("done", completion=4), agent("done", completion=5)]], [("seen", "working", True), ("state seen", "idle", False), ("answered", "")]),  # one answer read for two ends
]


@pytest.mark.parametrize(("state", "read", "then", "tells"), HERDED)
def test_herdr_decides_a_chats_state_and_whether_he_has_seen_it(watcher, chats, journal, quick, state, read, then, tells):
    chats.statuses, chats.answers = {ALPHA: status(last="A before")}, {ALPHA: "done"}
    listing = ([chat("machine-one", "alpha", state), chat("machine-two", "alpha", state)], [])
    read_last = chats.last

    async def last(chat):
        await asyncio.sleep(0)  # others go on while pfm is asked
        return await read_last(chat)

    chats.last = last

    async def scene():
        await step(watcher, listing)
        watcher.listen("machine-one")
        chats.statuses = {ALPHA: status(**{"last": "A done", **read})}
        seen = journal.last_seq
        for item in then:
            if isinstance(item, str):
                say(watcher, item)
            elif item is None:
                watcher.unherded("machine-one")
            else:
                for reading in item if isinstance(item, list) else [item]:
                    watcher.herded("machine-one", [reading])
            await watcher.settle()
            if item is not None and ALPHA in watcher._herd:  # whatever is listed now, Herdr holds this chat
                await step(watcher, ([chat("machine-one", "alpha", "working" if watcher.rows()[ALPHA]["state"] == "idle" else "idle"), listing[0][1]], []))
        return events(journal, seen)

    told = []
    for event in asyncio.run(scene()):
        if event["kind"] == "fleet.change" and event["changed"] in (["seen"], ["state"], ["state", "seen"]):
            told.append((" ".join(event["changed"]), event["row"]["state"], event["row"].get("seen")))
        elif event["kind"] != "fleet.change":
            told.append((event.get("how", "answered"), event.get("text", "")))
        assert event["chat"] == ALPHA
    assert told == tells


ALPHA = "machine-one:alpha"
MATCHED = [  # (the conversation's id of each chat, Herdr's agents, the chats held)
    ({"alpha": "s-1", "beta": "s-2"}, [agent("done", "beta", "s-1")], {"alpha": False}),  # the id before the name
    ({"alpha": "s-1"}, [agent("done", "alpha", "s-9")], {"alpha": False}),  # its conversation is a new one
    ({}, [agent("done"), agent("idle", "beta")], {"alpha": False, "beta": True}),
    ({}, [agent("done"), agent("idle")], {}),  # two of one name cannot be told apart
    ({"alpha": "s-1"}, [agent("done", "alpha", "s-1"), agent("idle", "alpha", "s-9")], {"alpha": False}),
    ({}, [agent("done", "gamma", "s-3")], {}),
]


@pytest.mark.parametrize(("sessions", "agents", "held"), MATCHED)
def test_an_agent_is_the_chat_of_its_conversation_else_of_its_name(watcher, chats, sessions, agents, held):
    chats.statuses = {f"machine-one:{name}": status(session_id=sessions.get(name)) for name in ("alpha", "beta")}
    watcher.herded("machine-one", agents)  # Herdr answers long before the first listing
    asyncio.run(step(watcher, ([chat("machine-one", "alpha"), chat("machine-one", "beta"), chat("machine-two", "alpha")], [])))
    assert {row["name"]: row["seen"] for row in watcher.rows().values() if "seen" in row} == held


def test_each_machine_has_its_own_reader_of_herdr_and_one_failing_leaves_the_others(watcher, chats, journal, monkeypatch):
    monkeypatch.setenv("CITADEL_FLEET_SECONDS", "0.01")
    one, two, three = (chat(f"machine-{n}", "alpha", "working") for n in ("one", "two", "three"))
    chats.answers = {"machine-two:alpha": "done", "machine-three:alpha": "done"}
    chats.listings, chats.lines = [([one, two, three], [])], ["SEEN alpha working"]
    chats.herds = {"machine-one": [[agent("working")]], "machine-two": [[agent("working")], [agent("done", completion=1)]], "machine-three": ChatError("no route")}

    async def until(condition):
        for _ in range(500):
            if condition():
                return
            await asyncio.sleep(0.01)
        raise AssertionError(f"not within 5 seconds: read {chats.herded}, rows {watcher.rows()}")

    async def scene():
        run = asyncio.ensure_future(watcher.run())
        states = lambda: [(row["state"], row.get("seen")) for row in watcher.rows().values()]  # noqa: E731
        try:
            await until(lambda: states() == [("working", True), ("idle", False), ("working", None)])
            chats.listings = [([one, two, {**three, "state": "idle"}], [])]  # the listing holds the machine Herdr is not read on
            await until(lambda: states()[2] == ("idle", None))
            chats.listings = [([one, three], [{"machine": "machine-two", "error": "timed out"}])]  # it cannot be listed: its Herdr is read on
            await until(lambda: watcher.failures() != [])
            assert (states()[1], chats.ended) == (("idle", False), [])
            chats.listings = [([one, three], [])]  # linked no more
            await until(lambda: chats.ended == ["machine-two"])
        finally:
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)

    asyncio.run(scene())
    assert (sorted(chats.ended), chats.herded.count("machine-one"), chats.herded.count("machine-two")) == (["machine-one", "machine-two"], 1, 1)
    assert [e for e in events(journal) if e["kind"] == "error"] == []


HANDLE = "machine-one:seat:cc-1"


def nameless(state):
    return {**chat("machine-one", "seat:cc-1", state), "nameless": True, "key": HANDLE}


def shop(state):
    return {**chat("machine-one", "shop", state), "key": HANDLE}


WENT = [("seat:cc-1", CHANGED, "working"), ("seat:cc-1", CHANGED, "idle"), ("answered", "seat:cc-1", 0.0)]
BY_HANDLE = [  # (the chat in the first listing, then watcher lines and later listings, what the journal tells)
    (nameless("idle"), ["WORKING (unnamed) id=seat:cc-1", "IDLE fix the crawler id=seat:cc-1"], WENT),
    (nameless("idle"), ["WORKING (unnamed)", "IDLE (unnamed)"], []),  # today's pfm: no row is found
    (None, ["WORKING (unnamed) id=seat:cc-1", nameless("idle")], [("seat:cc-1", ["new"], "idle"), ("seat:cc-1", CHANGED, "working")]),
    (None, ["WORKING (unnamed) id=seat:cc-1", shop("idle")], [("shop", ["new"], "idle"), ("shop", CHANGED, "working")]),  # named before it was listed
    (None, ["WORKING (unnamed) id=seat:cc-1", "EXIT (unnamed) id=seat:cc-1", nameless("idle")], [("seat:cc-1", ["new"], "idle")]),
    (shop("idle"), ["WORKING (unnamed) id=seat:cc-1"], [("shop", CHANGED, "working")]),  # a line older than its name
    (
        nameless("idle"),
        ["WORKING (unnamed) id=seat:cc-1", "IDLE shop", shop("working")],
        [("seat:cc-1", CHANGED, "working"), ("renamed", HANDLE, "machine-one:shop"), ("shop", ["name"], "working"), ("shop", CHANGED, "idle"), ("answered", "shop", 0.0)],
    ),
]


@pytest.mark.parametrize(("first", "then", "tells"), BY_HANDLE)
def test_a_line_with_an_id_is_of_the_chat_with_that_handle(watcher, chats, journal, first, then, tells):
    chats.statuses = {HANDLE: status(), "machine-one:shop": status()}
    chats.answers = {HANDLE: "done", "machine-one:shop": "done"}

    async def scene():
        await step(watcher, ([first] if first else [], []))
        watcher.listen("machine-one")
        seen = journal.last_seq
        for item in then:
            if isinstance(item, str):
                say(watcher, item)
                await watcher.settle()
            else:
                await step(watcher, ([item], []))
        await watcher.settle()
        return [t for t in told(journal, seen) if t[1] != ["engine", "model", "work"]]  # its status, read once

    assert asyncio.run(scene()) == tells


DISPUTES = [  # (the watcher's line, the listing's state, listed without a name, the disagreement a hang shows by)
    ("SEEN alpha idle", "working", False, ("machine-one:alpha", "idle", "working")),
    (None, "idle", False, ("machine-one:alpha", None, "idle")),  # it never named a chat it should see
    ("SEEN alpha working", "working", False, None),
    ("SEEN alpha quiet", "working", False, None),
    ("SEEN alpha idle", "unknown", False, None),
    (None, "dead", False, None),
    (None, "idle", True, None),  # today's pfm never names it by a handle
    ("SEEN (unnamed) idle", "working", True, None),
    ("SEEN (unnamed) idle id=alpha", "working", True, ("machine-one:alpha", "idle", "working")),
]


@pytest.mark.parametrize(("line", "listed", "without_name", "dispute"), DISPUTES)
def test_a_listing_that_contradicts_the_watcher_long_enough_is_a_hang(watcher, monkeypatch, line, listed, without_name, dispute):
    now = SimpleNamespace(monotonic=lambda: now.at, at=1000.0)
    watcher.chats.answers = {"machine-one:alpha": "done"}
    monkeypatch.setattr(fleet_module, "time", now)

    async def scene():
        row = chat("machine-one", "alpha", listed)
        if without_name:
            row.update(nameless=True, key="machine-one:alpha")
        listing = ([row, chat("machine-two", "alpha", "working")], [])
        await step(watcher, listing)
        watcher.listen("machine-one")
        if line:
            say(watcher, line)
        found = []
        for now.at in (1100.0, 1159.9, 1160.0):
            await step(watcher, listing)
            found.append(watcher.disputed(60, set()))
        return [*found, watcher.disputed(60, {dispute})]

    assert asyncio.run(scene()) == [None, None, dispute, None]


def test_a_chat_without_a_name_is_never_read_and_holds_up_no_other_chats_end(watcher, chats, journal):
    chats.statuses = {"machine-one:alpha": status(session_id="s-1")}
    nameless = "(unnamed x)"

    async def scene():
        await step(watcher, ([chat("machine-one", "alpha", "working"), chat("machine-one", nameless, "working")], []))
        seen = journal.last_seq
        chats.listings = [([chat("machine-one", nameless, "idle")], [])]
        await watcher.refresh()
        await asyncio.wait_for(watcher.settle(), 5)
        return told(journal, seen)

    assert asyncio.run(scene()) == [(nameless, CHANGED, "idle"), ("alpha", [], None), ("died", "alpha", "")]
    assert not [e for e in events(journal) if e["kind"] == "error"]


@pytest.mark.parametrize("by_tool", [False, True])
def test_a_nameless_chat_that_gets_a_name_stays_the_same_chat(watcher, chats, journal, by_tool):
    old, now = "machine-one:019f0000-0000-7000-8000-00000000000a", "machine-one:shop"
    before = {**chat("machine-one", old.partition(":")[2], "working"), "name": "unnamed chat in x", "nameless": True, "key": old}
    after = {**chat("machine-one", "shop", "working"), "key": old}
    chats.statuses = {old: status(), now: status()}

    async def scene():
        await step(watcher, ([before], []))
        watcher.listen("machine-one")
        assert watcher.disputed(0, set()) is None
        seen = journal.last_seq
        if by_tool:
            journal.append("chat.renamed", chat=old, now=now)
        await step(watcher, ([after], []))
        return [e for e in events(journal, seen) if e["kind"] in ("chat.renamed", "chat.halted", "fleet.change")]

    seen = asyncio.run(scene())
    assert [(e["chat"], e["now"]) for e in seen if e["kind"] == "chat.renamed"] == [(old, now)]
    assert not [e for e in seen if e["kind"] == "chat.halted" or (e["kind"] == "fleet.change" and (e["row"] is None or "new" in e["changed"]))]
    assert list(watcher.rows()) == [now]
    assert watcher.rows()[now]["id"] == now and watcher.rows()[now]["name"] == "shop" and "nameless" not in watcher.rows()[now]


@pytest.mark.parametrize("by_tool", [False, True])
def test_a_renamed_chat_is_renamed_once_and_did_not_die(watcher, chats, journal, by_tool):
    chats.statuses = {f"machine-one:{name}": status(session_id="s-1") for name in ("alpha", "beta")}

    async def scene():
        await step(watcher, ([chat("machine-one", "alpha", "working")], []))
        watcher.listen("machine-one")
        say(watcher, "SEEN alpha working")
        seen = journal.last_seq
        if by_tool:
            journal.append("chat.renamed", chat="machine-one:alpha", now="machine-one:beta")
        chats.listings = [([chat("machine-one", "beta", "working")], [])]
        say(watcher, "DEAD alpha", "SEEN beta working")
        await watcher.settle()
        return [t for t in told(journal, seen) if t[0] in ("renamed", "died")]

    assert asyncio.run(scene()) == [("renamed", "machine-one:alpha", "machine-one:beta")]


@pytest.mark.parametrize(
    ("late", "told", "reads"),
    [(2, ("chat.answered", "done"), 3), (fleet_module.ASKS - 1, ("chat.answered", "done"), fleet_module.ASKS), (fleet_module.ASKS, ("chat.halted", "unread"), fleet_module.ASKS)],
)
def test_an_answer_not_written_yet_is_no_error_and_is_read_again_until_it_is_or_he_is_told(watcher, chats, journal, quick, monkeypatch, late, told, reads):
    chats.statuses = {"machine-one:alpha": status()}

    async def last(chat):
        chats.read.append(("last", chat))
        if chats.read.count(("last", chat)) <= late:
            raise Unanswered("alpha has not answered yet")
        return "done"

    monkeypatch.setattr(chats, "last", last)
    asyncio.run(step(watcher, ([chat("machine-one", "alpha", "working")], [])))
    seen = journal.last_seq
    asyncio.run(step(watcher, ([chat("machine-one", "alpha", "idle")], [])))
    assert [(e["kind"], e.get("head", e.get("how"))) for e in events(journal, seen)] == [("fleet.change", None), told]
    assert chats.read.count(("last", "machine-one:alpha")) == reads


MACHINE_OUTAGES = [  # (seconds since the step before, whether machine-two is down) and the errors journaled of it
    ([(179, True), (1, False)], []),
    ([(180, True), (3, True), (3, False), (3, False)], ["timed out", None]),
    ([(100, True), (3, False), (177, True), (3, False), (100, True)], []),  # flapping
    ([(100, True), (80, True), (3, False), (177, True), (3, True)], ["timed out", None, "timed out"]),
]


@pytest.mark.parametrize(("steps", "told"), MACHINE_OUTAGES)
def test_a_machine_that_cannot_be_listed_keeps_its_chats_and_is_told_once_it_has_lasted(chats, journal, clock, tmp_path, monkeypatch, steps, told):
    now = [50.0]
    monkeypatch.setattr(fleet_module, "time", SimpleNamespace(monotonic=lambda: now[0], time=clock))
    watcher = Fleet(chats, journal, Ledger(journal, tmp_path / "ledger.json"), clock=clock)
    alpha, beta = chat("machine-one", "alpha"), chat("machine-two", "beta")
    asyncio.run(step(watcher, ([alpha, beta], [])))
    seen = journal.last_seq
    for seconds, down in steps:
        now[0] += seconds
        failures = [{"machine": "machine-two", "error": 'timed out: {"chats": 1}'}] if down else []
        asyncio.run(step(watcher, ([alpha] if down else [alpha, beta], failures)))
        assert watcher.failures() == ([{"machine": "machine-two", "error": "timed out"}] if down else [])
        assert sorted(watcher.rows()) == ["machine-one:alpha", "machine-two:beta"]
    assert events(journal, seen) == [{"kind": "fleet.fault", "machine": "machine-two", "error": error} for error in told]


def test_a_machine_the_first_snapshot_gives_as_failed_is_taken_back_when_it_answers(watcher, journal):
    asyncio.run(step(watcher, ([], [{"machine": "machine-two", "error": "timed out"}])))
    asyncio.run(step(watcher, ([], [])))
    assert [e["failures"] for e in events(journal) if e["kind"] == "fleet.snapshot"] == [[{"machine": "machine-two", "error": "timed out"}]]
    assert [e for e in events(journal) if e["kind"] == "fleet.fault"] == [{"kind": "fleet.fault", "machine": "machine-two", "error": None}]


LIST_TROUBLE = "I cannot read the list of your chats right now. I keep trying."
OUTAGES = [  # (seconds since the step before, the listing's failure or None for a good one), the (text, over) journaled
    ([(2, "timed out"), (177, "no fleet")], []),
    ([(2, "timed out"), (178, "timed out")], [(LIST_TROUBLE, None)]),
    ([(100, "a"), (100, "b"), (500, "c")], [(LIST_TROUBLE, None)]),  # told once an outage
    ([(100, "a"), (1, None), (100, "b"), (1, None), (100, "c"), (1, None)], []),  # flapping
    ([(200, "a"), (5, None), (5, None)], [(LIST_TROUBLE, None), (LIST_TROUBLE, True)]),
    ([(200, "a"), (5, None), (100, "a"), (100, "a")], [(LIST_TROUBLE, None), (LIST_TROUBLE, True), (LIST_TROUBLE, None)]),
]


@pytest.mark.parametrize(("steps", "told"), OUTAGES)
def test_a_listing_that_fails_is_told_once_it_has_lasted_and_is_over_with_the_next_good_one(chats, journal, clock, tmp_path, monkeypatch, steps, told):
    now = [50.0]
    monkeypatch.setattr(fleet_module, "time", SimpleNamespace(monotonic=lambda: now[0], time=clock))
    watcher = Fleet(chats, journal, Ledger(journal, tmp_path / "ledger.json"), clock=clock)
    good = ([chat("machine-one", "alpha")], [])
    asyncio.run(step(watcher, good))
    seen = journal.last_seq
    for seconds, failure in steps:
        now[0] += seconds
        if failure is None:
            asyncio.run(step(watcher, good))
        else:
            with pytest.raises(ChatError) as failed:
                asyncio.run(step(watcher, ChatError(failure)))
            assert str(failed.value) == failure
    assert [(e["text"], e.get("over")) for e in events(journal, seen) if e["kind"] == "error"] == told
    assert list(watcher.rows()) == ["machine-one:alpha"]


def test_the_log_keeps_each_cause_of_a_listing_failure_once_without_the_chats(watcher):
    logged = []
    sink = logger.add(lambda line: logged.append(line.record["message"]), level="WARNING")
    try:
        for words in ('unknown shape: {"chats": 1}', 'unknown shape: {"chats": 2}', "timed out after 20 s", "timed out after 30 s", "[Errno 2] no pfm", "pfm chat ls did not answer in JSON: 'alpha Split the export'"):
            with pytest.raises(ChatError):
                asyncio.run(step(watcher, ChatError(words)))
    finally:
        logger.remove(sink)
    assert logged == [f"fleet: the chat list could not be read: {one}" for one in ("unknown shape", "timed out after 20 s", "[Errno 2] no pfm", "pfm chat ls did not answer in JSON")]


@pytest.mark.parametrize(("gap", "snapshots"), [(599, 1), (600, 2)])
def test_the_whole_fleet_is_a_snapshot_every_ten_minutes(watcher, journal, clock, gap, snapshots):
    asyncio.run(step(watcher, ([chat("machine-one", "alpha")], [])))
    clock.t += gap
    asyncio.run(step(watcher, ([chat("machine-one", "alpha")], [])))
    assert [e["kind"] for e in events(journal)].count("fleet.snapshot") == snapshots


def test_a_database_that_could_not_be_watched_is_over_once_it_can(journal, watcher, tmp_path, monkeypatch):
    database = tmp_path / "crosschat" / "crosschat.db"
    database.parent.mkdir()
    database.write_text("no database, whatever its name says")
    monkeypatch.setenv("CROSSCHAT_STATE", str(database.parent))
    monkeypatch.setattr(fleet_module, "DB_AGAIN", 0.01)
    monkeypatch.setattr(fleet_module.faults, "ONCE", 0.0)

    def told():
        return [(e["text"], e.get("over")) for e in events(journal) if e["kind"] == "error"]

    async def until(count):
        for _ in range(500):
            if len(told()) == count:
                return
            await asyncio.sleep(0.01)
        raise AssertionError(f"{count} errors expected, journaled: {told()}")

    async def scenario():
        run = asyncio.ensure_future(watcher._watch_db())
        try:
            await until(1)
            database.unlink()
            sqlite3.connect(database).execute("create table t (x)")
            await until(2)
        finally:
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)

    asyncio.run(scenario())
    said = "I may notice changes in your chats a little later than usual."
    assert told() == [(said, None), (said, True)]


def test_a_change_of_crosschats_database_lists_at_once(chats, journal, watcher, tmp_path, monkeypatch):
    database = tmp_path / "crosschat" / "crosschat.db"
    database.parent.mkdir()
    writer = sqlite3.connect(database, isolation_level=None)
    writer.execute("create table t (x)")
    monkeypatch.setenv("CROSSCHAT_STATE", str(database.parent))
    monkeypatch.setenv("CITADEL_FLEET_SECONDS", "60")
    monkeypatch.setattr(fleet_module, "DB_POLL", 0.01)
    listed = []
    real = chats.list

    async def counting():
        listed.append(1)
        return await real()

    chats.list = counting
    chats.listings = [([chat("machine-one", "alpha")], [])]

    async def scenario():
        run = asyncio.ensure_future(watcher.run())
        try:
            for _ in range(200):
                if listed:
                    break
                await asyncio.sleep(0.01)
            assert len(listed) == 1
            await asyncio.sleep(0.1)  # the watcher is now waiting out its 60 s
            assert len(listed) == 1
            writer.execute("insert into t values (1)")
            for _ in range(300):
                if len(listed) == 2:
                    break
                await asyncio.sleep(0.01)
            assert len(listed) == 2
        finally:
            run.cancel()

    asyncio.run(scenario())


def test_a_call_before_the_first_listing_waits_for_one_and_never_lists_twice(watcher, chats):
    chats.listings = [([chat("machine-one", "alpha")], []), ([chat("machine-one", "alpha"), chat("machine-one", "beta")], [])]
    asyncio.run(watcher.listed())
    assert sorted(watcher.rows()) == ["machine-one:alpha"]
    asyncio.run(watcher.listed())
    assert sorted(watcher.rows()) == ["machine-one:alpha"]


STARTED = "2025-12-21T06:00:00Z"
STARTED_AT = 1766296800.0


@pytest.mark.parametrize(
    ("state", "given", "since", "line"),
    [
        ("idle", status(idle=7200), T0 - 7200, "alpha · machine-one · idle since "),
        ("idle", status(), None, "alpha · machine-one · idle, since when unknown"),
        ("dead", status(idle=4_590_000), T0 - 4_590_000, "1 dead: alpha"),
        ("dead", status(idle=0), None, "1 dead: alpha"),  # pfm's 0 for one it knows no time of
        ("working", status(turn_started_at=STARTED, idle=5), STARTED_AT, "alpha · machine-one · working since "),
        ("working", status(idle=5), None, "alpha · machine-one · working"),
    ],
)
def test_a_chats_time_is_pfms_to_say_and_never_the_first_sight_of_it(watcher, chats, state, given, since, line):
    chats.statuses = {"machine-one:alpha": given}
    asyncio.run(step(watcher, ([chat("machine-one", "alpha", state)], [])))  # an engine's first listing, as after a restart
    assert watcher.rows()["machine-one:alpha"]["since"] == since
    shown = watcher.ledger.fleet_map(watcher.rows(), now=T0, history=False).split("\n")[-1].strip()
    assert shown.startswith(line) and (since is not None or shown == line), shown


def test_a_status_that_could_not_be_read_is_read_again(watcher, chats, clock):
    alpha = ([chat("machine-one", "alpha", "dead")], [])
    asyncio.run(step(watcher, alpha))
    chats.statuses = {"machine-one:alpha": status(engine="cc", model="m9", idle=900)}
    clock.t += 29
    asyncio.run(step(watcher, alpha))
    assert watcher.rows()["machine-one:alpha"]["model"] is None
    clock.t += 1
    asyncio.run(step(watcher, alpha))
    row = watcher.rows()["machine-one:alpha"]
    assert (row["engine"], row["model"], row["since"]) == ("cc", "m9", T0 + 30 - 900)


def test_only_a_chat_of_this_machine_has_its_transcripts_size(watcher, chats):
    chats.statuses = {f"{machine}:alpha": status(size=48211) for machine in ("machine-one", "machine-two")}
    asyncio.run(step(watcher, ([chat("machine-one", "alpha"), chat("machine-two", "alpha")], [])))
    assert [watcher.rows()[f"{m}:alpha"]["work"] for m in ("machine-one", "machine-two")] == [48211, None]


ME = "machine-one"
UID, SEAT, OTHER = "019f0000-0000-7000-8000-00000000000a", "seat:cc-1", "019f0000-0000-7000-8000-00000000000b"
LABEL = "unnamed chat in x"


def bare(handle=UID, state="working", session="cc-1"):
    return {**chat(ME, handle, state), "name": LABEL, "nameless": True, "key": f"{ME}:{handle}", "session": session}


def named(state="working"):
    return {**chat(ME, "shop", state), "key": f"{ME}:{UID}", "session": "cc-1"}


def listing(*rows):
    return (list(rows), [])


GONE = listing()
UNREAD = ([], [{"machine": ME, "error": "ssh: timed out"}])
FAILED = ChatError("pfm chat ls timed out after 25 s")
DEAD, DEAD_SEAT = f"DEAD (unnamed) id={UID}", f"DEAD (unnamed) id={SEAT}"
EXIT = f"EXIT (unnamed) id={UID}"
SHOP, STANDIN, SEEN_UID = "SEEN shop working", f"SEEN fix the crawler working id={UID}", f"SEEN (unnamed) working id={UID}"

RENAMED = [("renamed", f"{ME}:{UID}", f"{ME}:shop"), ("shop", ["name"], "working")]
IS_SHOP = [f"{LABEL} is now called shop"]
RESEATED = [("renamed", f"{ME}:{SEAT}", f"{ME}:{UID}"), (UID, ["name"], "working")]
DIED = [(UID, [], None), ("died", UID, "")]
TWO_NEW = [(OTHER, ["new"], "working"), (UID, ["new"], "working"), (SEAT, [], None), ("died", SEAT, "")]

# (the chat first listed, whether its session was read, watcher lines and listings in turn, the journal, what he is told, whom "tell me" is on)
NAMELESS_LIVES = {
    "the listing names it first": (bare(), False, [listing(named()), DEAD, SHOP], RENAMED, IS_SHOP, "shop"),
    "DEAD first": (bare(), False, [DEAD, SHOP, listing(named())], RENAMED, IS_SHOP, "shop"),
    "SEEN first": (bare(), False, [SHOP, DEAD, listing(named())], RENAMED, IS_SHOP, "shop"),
    "the listing between DEAD and SEEN": (bare(), False, [DEAD, listing(named()), SHOP], RENAMED, IS_SHOP, "shop"),
    "DEAD first, its session read": (bare(), True, [DEAD, SHOP, listing(named())], RENAMED, IS_SHOP, "shop"),
    "SEEN first, its session read": (bare(), True, [SHOP, DEAD, listing(named())], RENAMED, IS_SHOP, "shop"),
    "the listing first, its session read": (bare(), True, [listing(named()), DEAD, SHOP, listing(named())], RENAMED, IS_SHOP, "shop"),
    "the stand-in changes, DEAD first": (bare(), False, [DEAD, STANDIN, listing(bare())], [], [], UID),
    "the stand-in changes, SEEN first": (bare(), True, [STANDIN, DEAD, listing(bare())], [], [], UID),
    "listed with no new name": (bare(), False, [DEAD, listing(bare())], [], [], UID),
    "seat to conversation id, lines first": (bare(SEAT), False, [DEAD_SEAT, SEEN_UID, listing(bare())], RESEATED, [], UID),
    "seat to conversation id, the listing first": (bare(SEAT), False, [listing(bare()), DEAD_SEAT, SEEN_UID], RESEATED, [], UID),
    "a seat of another terminal closed as a chat opened": (
        bare(SEAT, session="cc-9"), False, [DEAD_SEAT, listing(bare())],
        [(UID, ["new"], "working"), (SEAT, [], None), ("died", SEAT, "")], [f"new chat {LABEL} · {ME} · working", f"{LABEL} died mid-work"], SEAT,
    ),
    "two chats open in one terminal as a seat closes": (
        bare(SEAT), False, [listing(bare(OTHER), bare())], TWO_NEW,
        [f"new chat {LABEL} · {ME} · working", f"new chat {LABEL} · {ME} · working", f"{LABEL} died mid-work"], SEAT,
    ),
    "a real end": (bare(), False, [EXIT, GONE], DIED, [f"{LABEL} died mid-work"], UID),
    "a real end, its session read": (bare(), True, [DEAD, GONE], DIED, [f"{LABEL} died mid-work"], UID),
    "a real end of a chat at rest": (bare(state="idle"), False, [DEAD, GONE], [(UID, [], None)], [f"{LABEL} closed"], UID),
    "the machine unread in between": (bare(), False, [DEAD, UNREAD, FAILED, GONE], DIED, [f"{LABEL} died mid-work"], UID),
    "the machine unread, then the new name": (bare(), False, [DEAD, UNREAD, listing(named()), SHOP], RENAMED, IS_SHOP, "shop"),
    "a real end after a rename": (
        bare(), False, [DEAD, SHOP, listing(named()), "EXIT shop", GONE],
        [*RENAMED, ("shop", CHANGED, "dead"), ("died", "shop", ""), ("shop", [], None)], ["shop closed", "shop died mid-work"], "shop",
    ),
    "a real end before the name is listed": (bare(), False, [DEAD, SHOP, "EXIT shop", GONE], DIED, [f"{LABEL} died mid-work"], UID),
}


@pytest.mark.parametrize(("first", "read", "then", "lines", "hears", "watched"), NAMELESS_LIVES.values(), ids=NAMELESS_LIVES)
def test_a_chat_without_a_name_is_told_of_truly(watcher, chats, journal, monkeypatch, tmp_path, first, read, then, lines, hears, watched):
    monkeypatch.setattr(chat_door, "_labels", {f"{ME}:{UID}": LABEL, f"{ME}:{SEAT}": LABEL, f"{ME}:{OTHER}": LABEL})
    chats.statuses = {f"{ME}:{name}": status(session_id="s-1") for name in (UID, SEAT, "shop")} if read else {}
    lanes = SimpleNamespace(lanes=[], focused="main", wait=lambda *a: None)
    engine = SimpleNamespace(ledger=watcher.ledger, fleet=watcher, lanes=lanes, watchers={}, teller=SimpleNamespace(told_since_answer=lambda name: False))
    news = news_module.News(engine, tmp_path / "news.json")

    async def scene():
        await step(watcher, listing(first))
        watcher.listen(ME)
        say(watcher, f"SEEN (unnamed) {first['state']} id={first['key'].partition(':')[2]}")
        journal.append("watch", chat=first["id"], on=True, by="voice")
        seen = journal.last_seq
        journal.subscribe(news.on)
        for item in then:
            if isinstance(item, str):
                say(watcher, item)
                await watcher.settle()
            else:
                try:
                    await step(watcher, item)
                except ChatError:
                    pass
        return [t for t in told(journal, seen) if "engine" not in t[1]]

    assert asyncio.run(scene()) == lines
    loud = [news_module.line(news.loud, news_module.GISTS)] if news.loud else []
    assert [*news.silent.values(), *loud] == hears
    assert [w["chat"] for w in watcher.ledger.state["watches"]] == [f"{ME}:{watched}"]


@pytest.mark.parametrize("listed", ["unknown", "idle"])
def test_an_end_line_of_a_named_chat_is_a_death_whatever_the_listing_then_says(watcher, chats, journal, listed):
    chats.statuses = {f"{ME}:shop": status(session_id="s-1")}

    async def scene():
        await step(watcher, listing(named()))
        watcher.listen(ME)
        say(watcher, SHOP)
        seen = journal.last_seq
        chats.listings = [listing(named(listed))]
        say(watcher, "EXIT shop")
        await watcher.settle()
        return [t for t in told(journal, seen) if "engine" not in t[1]]

    assert asyncio.run(scene()) == [("shop", CHANGED, "dead"), ("shop", CHANGED, listed), ("died", "shop", "")]


def test_an_answer_read_while_its_chat_was_named_is_told_under_the_name(watcher, chats, journal):
    chats.statuses = {f"{ME}:{name}": status() for name in (UID, "shop")}
    chats.answers = {f"{ME}:{name}": "done" for name in (UID, "shop")}

    async def scene():
        await step(watcher, listing(bare()))
        watcher.listen(ME)
        journal.append("watch", chat=f"{ME}:{UID}", on=True, by="voice")
        say(watcher, f"IDLE (unnamed) id={UID}")  # its read is under way when the name comes
        chats.listings = [listing(named("idle"))]
        await watcher.refresh()
        await watcher.settle()

    asyncio.run(scene())
    assert [(e["chat"], e["watched"]) for e in events(journal) if e["kind"] == "chat.answered"] == [(f"{ME}:shop", True)]


@pytest.mark.parametrize(
    ("line", "state"),
    [("WORKING release id=nightly", "working"), ("EXIT release id=nightly", "dead")],
)
def test_a_name_ending_like_an_id_is_still_the_name(watcher, chats, journal, line, state):
    async def scene():
        await step(watcher, listing(chat(ME, "release id=nightly", "blocked")))
        watcher.listen(ME)
        say(watcher, line)
        await watcher.settle()

    asyncio.run(scene())
    assert watcher.rows()[f"{ME}:release id=nightly"]["state"] == state
