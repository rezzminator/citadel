"""The whole path: a watcher line → the journal → the voice's context (silent) or what it is told to say."""

import asyncio
import re
import time
from types import SimpleNamespace

import pytest
from test_fleet import FakeChats, chat, say, status, step

from citadel import news, told, voice
from citadel.fleet import Fleet
from citadel.journal import Journal
from citadel.ledger import Ledger
from citadel.lanes import Lanes
from citadel.news import News
from citadel.told import Teller


class Call:
    """An open call he hears, as the queue meets it: what the session takes in silently, what the voice is told and says."""

    id, lane, mode = "c-1", "main", "audio"
    idle, hears = voice.Call.idle, voice.Call.hears

    def __init__(self, journal):
        self.journal = journal
        self.closed = self.asleep = self.quiet = self.voice_on = self.user_on = self._owed = self._compacting = False
        self.returned = False
        self.running, self.spoke = 0, 0.0
        self.told, self.taken, self.takes = [], [], True
        self.gate = SimpleNamespace(shut=False)
        self.llm, self.adapter = SimpleNamespace(seeded=asyncio.Event()), SimpleNamespace(inform=self.inform)
        self.llm.seeded.set()

    async def inform(self, llm, text):
        if self.takes:
            self.taken.append(text)
        return self.takes

    async def pass_on(self, text):
        self.told.append(text)
        for on in (True, False):
            self.journal.append("voice.speaking", call=self.id, turn=len(self.told), on=on)


class Scene:
    """An engine's fleet and news over fake chats: alpha, beta, gamma and delta on machine-one."""

    def __init__(self, folder):
        self.folder = folder
        self.chats = FakeChats()
        self.journal = Journal(folder / "journal")
        self.ledger = Ledger(self.journal, folder / "ledger.json")
        self.fleet = Fleet(self.chats, self.journal, self.ledger)
        self.call, self.state, self.watchers = Call(self.journal), folder, {}
        self.lanes = Lanes(folder / "lanes.json", self.journal, lambda lane: 0)
        self.news, self.teller = News(self, folder / "news.json"), Teller(self)
        self.journal.subscribe(self.news.on)
        self.journal.subscribe(self.teller._on)
        for name in ("alpha", "beta", "gamma", "delta"):
            self.chats.answers[f"machine-one:{name}"] = f"The {name} work is done."
            self.chats.statuses[f"machine-one:{name}"] = status(last="A done")

    async def open(self, state="working"):
        await step(self.fleet, ([chat("machine-one", name, state) for name in ("alpha", "beta", "gamma", "delta")], []))
        self.fleet.listen("machine-one")
        say(self.fleet, *(f"SEEN {name} {state}" for name in ("alpha", "beta", "gamma", "delta")))

    async def hear(self, *lines):
        say(self.fleet, *lines)
        await self.fleet.settle()
        await self.delivered()

    async def delivered(self):
        for _ in range(5):  # more looks than any scene has things to say
            await self.teller.step()

    def asks(self, name, question):
        self.chats.statuses[f"machine-one:{name}"] = status(last='T AskUserQuestion|{"questions":[{"question":"%s"}]}' % question)


@pytest.fixture
def scene(tmp_path, monkeypatch):
    monkeypatch.setattr(news, "GATHER", 0.0)
    monkeypatch.setattr(told, "PAUSE", 0.0)
    return Scene(tmp_path)


def marked(text):
    """The expected line with the chats' own words between their marks."""
    return re.sub(r"(The \w+ work is done\.|Ship it\?|api_error)", r"<<<\1>>>", text)


KINDS = [  # (state before, watcher lines, what the voice takes in silently, what it is told to say)
    ("idle", ["WORKING alpha"], ["alpha · machine-one · working"], []),
    ("working", ["IDLE alpha"], [], ["alpha finished: The alpha work is done."]),
    ("working", ["IDLE beta"], [], ["beta waits on him: Ship it?"]),
    ("working", ["BLOCKED beta"], [], ["beta waits on him: Ship it?"]),
    ("working", ["QUIET alpha quiet_seconds=900"], [], ["alpha went quiet mid-work"]),
    ("working", ["IDLE alpha error=api_error"], [], ["alpha stopped on an error: api_error"]),
    ("working", ["EXIT alpha"], [], ["alpha died mid-work"]),
    ("idle", ["EXIT alpha"], ["alpha · machine-one · dead"], []),
    ("working", ["IDLE alpha", "IDLE beta", "EXIT gamma"], [], ["beta waits on him: Ship it?", "alpha finished: The alpha work is done.; gamma died mid-work"]),
    ("working", ["QUIET alpha quiet_seconds=900", "EXIT gamma", "IDLE delta"], [], ["delta finished: The delta work is done.; gamma died mid-work; alpha went quiet mid-work"]),
    ("working", ["IDLE alpha", "IDLE gamma", "IDLE delta"], [], ["alpha finished: The alpha work is done.; gamma finished: The gamma work is done.; delta finished: The delta work is done."]),
    ("idle", ["WORKING alpha", "WORKING gamma"], ["alpha · machine-one · working; gamma · machine-one · working"], []),
]


@pytest.mark.parametrize(("before", "lines", "silent", "aloud"), KINDS)
def test_each_change_reaches_the_voice_once_and_only_what_he_must_know_is_said(scene, before, lines, silent, aloud):
    async def run():
        scene.asks("beta", "Ship it?")
        await scene.open(before)
        await scene.hear(*lines)

    asyncio.run(run())
    assert scene.call.taken == [marked(f"[citadel] Silent: {text}") for text in silent]
    assert scene.call.told == [marked(f"News: {text}") for text in aloud]
    assert [(e["text"], e["aloud"]) for e in scene.journal.read(0) if e["kind"] == "news"] == [(t, False) for t in scene.call.taken] + [(t, True) for t in scene.call.told]
    assert (scene.news.loud, News(scene, scene.folder / "news.json").away) == ({}, {})  # said: nothing of it is left to say after a restart


LIFT = 'his "tell me everything" is the news tool with level all'
LEVELS = [  # (the levels he set, how a new call learns them, what is said of alpha finishing and beta asking, what is taken in silently)
    ([("none", "machine-one:alpha")], ["every chat: all its news aloud, alpha: nothing aloud, "], ["beta waits on him: Ship it?"], ["alpha finished: The alpha work is done."]),
    ([("needs", None)], ["every chat: aloud only when it needs him, "], ["beta waits on him: Ship it?"], ["alpha finished: The alpha work is done."]),
    ([("none", None)], ["every chat: nothing aloud, "], [], ["alpha finished: The alpha work is done.; beta waits on him: Ship it?"]),
    ([("none", None), ("all", "machine-one:alpha")], ["every chat: nothing aloud, alpha: all its news aloud, "], ["alpha finished: The alpha work is done."], ["beta waits on him: Ship it?"]),
    ([("none", "machine-one:alpha"), ("all", None)], [], ["beta waits on him: Ship it?", "alpha finished: The alpha work is done."], []),
]


@pytest.mark.parametrize(("levels", "limits", "aloud", "silent"), LEVELS)
def test_the_level_he_chose_holds_after_a_restart(tmp_path, scene, levels, limits, aloud, silent):
    async def run():
        for level, name in levels:
            scene.journal.append("news.level", level=level, chat=name)
        again = Scene(tmp_path)
        again.asks("beta", "Ship it?")
        await again.open()
        await again.hear("IDLE alpha", "IDLE beta")
        again.journal.append("chat.renamed", chat="machine-one:gamma", now="machine-one:omega")  # the levels are told once a call
        await again.delivered()
        return again

    again = asyncio.run(run())
    assert again.call.told == [marked(f"News: {text}") for text in aloud]
    first = "; ".join([text + LIFT for text in limits] + silent)
    assert again.call.taken == [marked(f"[citadel] Silent: {text}") for text in ([first] if first else []) + ["gamma is now called omega"]]


def test_a_chat_he_asked_to_hear_is_told_at_any_level_its_question_too(scene):
    async def run():
        scene.journal.append("news.level", level="none", chat=None)
        for name in ("alpha", "beta"):
            scene.journal.append("watch", chat=f"machine-one:{name}", on=True, by="voice")
        scene.asks("beta", "Ship it?")
        await scene.open()
        await scene.hear("IDLE alpha", "IDLE beta")

    asyncio.run(run())
    assert [e["watched"] for e in scene.journal.read(0) if e["kind"] == "chat.answered"] == [True]
    assert (scene.call.told, scene.call.taken) == ([marked("News: beta waits on him: Ship it?"), marked("News: alpha answered: The alpha work is done.")], [f"[citadel] Silent: every chat: nothing aloud, {LIFT}"])


def test_an_answer_he_asked_for_in_a_tab_closed_since_is_told_in_the_open_one(scene):
    async def run():
        scene.journal.append("watch", chat="machine-one:alpha", on=True, by="voice")
        scene.watchers["machine-one:alpha"] = "l-20261221-120000"
        await scene.open()
        await scene.hear("IDLE alpha")

    asyncio.run(run())
    assert scene.call.told == ["News: alpha answered: <<<The alpha work is done.>>>"]


def test_a_name_on_two_machines_silences_neither_chats_finish(scene):
    async def run():
        await scene.open()
        listing = [chat("machine-one", name, "working") for name in ("alpha", "beta", "gamma", "delta")] + [chat("machine-two", "alpha", "idle")]
        await step(scene.fleet, (listing, []))
        scene.teller.store.keep("I need a word.", "alpha")
        await scene.hear("IDLE alpha")

    asyncio.run(run())
    assert "News: alpha finished: <<<The alpha work is done.>>>" in scene.call.told, scene.call.told


@pytest.mark.parametrize(("where", "aloud", "silent"), [(("alpha",), [], ["alpha finished: The alpha work is done."]), (("title", "alpha"), [], ["alpha finished: The alpha work is done."]), (("beta",), ["alpha finished: The alpha work is done."], [])])
def test_the_chat_he_types_in_is_not_announced(scene, monkeypatch, where, aloud, silent):
    monkeypatch.setattr(news.keyboard, "chat_at", lambda: where)

    async def run():
        await scene.open()
        await scene.hear("IDLE alpha")

    asyncio.run(run())
    assert scene.call.told == [marked(f"News: {text}") for text in aloud]
    assert scene.call.taken == [marked(f"[citadel] Silent: {text}") for text in silent]


@pytest.mark.parametrize("busy", ["voice_on", "user_on", "running", "_owed", "spoke"])
def test_nothing_is_handed_over_until_both_are_silent(scene, monkeypatch, busy):
    monkeypatch.setattr(told, "PAUSE", 0.05)

    async def run():
        await scene.open()
        setattr(scene.call, busy, time.time() + 3600 if busy == "spoke" else True)
        say(scene.fleet, "IDLE alpha", "WORKING beta", "IDLE beta")
        await scene.fleet.settle()
        await scene.delivered()
        early = (list(scene.call.told), list(scene.call.taken))
        setattr(scene.call, busy, 0)
        await scene.delivered()
        return early

    assert asyncio.run(run()) == ([], [])
    assert scene.call.told == [marked("News: alpha finished: The alpha work is done.; beta finished: The beta work is done.")]


@pytest.mark.parametrize("away", ["no call", "quiet", "typed call"])
def test_what_he_missed_is_one_summary_on_his_return_after_a_restart_too(tmp_path, scene, away):
    async def run():
        scene.asks("beta", "Ship it?")
        scene.asks("delta", "Drop it?")
        await scene.open()
        call = scene.call
        if away == "no call":
            scene.call = None
        elif away == "quiet":
            call.quiet = True
        else:  # a typed line opened a call without sound
            call.mode = "text"
        await scene.hear("IDLE alpha", "IDLE beta")
        await scene.hear("WORKING alpha", "IDLE alpha", "EXIT gamma", "IDLE delta")
        await scene.hear("WORKING delta")  # he answered it himself: it waits no more
        assert call.told == []
        spoken = []
        for _ in range(2):  # the second engine has nothing left to say
            again = Scene(tmp_path)
            again.call.returned = True
            await again.delivered()
            spoken.append(again.call.told)
        return spoken

    missed = "Held for him until now: beta waits on him: Ship it?; alpha finished: The alpha work is done.; gamma died mid-work"
    assert asyncio.run(run()) == [[marked(missed)], []]


def test_changes_a_session_did_not_take_go_with_the_next(scene):
    async def run():
        await scene.open("idle")
        scene.call.takes = False
        await scene.hear("WORKING alpha")
        scene.call.takes = True
        await scene.hear("WORKING beta")

    asyncio.run(run())
    assert scene.call.taken == ["[citadel] Silent: alpha · machine-one · working; beta · machine-one · working"]


@pytest.mark.parametrize(
    ("finished", "text"),
    [
        (2, "a finished: <<<1>>>; b finished: <<<2>>>"),
        (3, "z waits on him; a, b, c finished"),
        (9, "z waits on him; a, b, c, d, e, f, g, h and 1 more finished"),
    ],
)
def test_many_finished_chats_are_names_alone(finished, text):
    items = {f"m:{name}": {"how": "finished", "text": str(n)} for n, name in enumerate("abcdefghi"[:finished], 1)}
    if finished > 2:
        items["m:z"] = {"how": "waits", "text": ""}
    assert news.line(items, 2) == text


def test_news_he_did_not_hear_follows_the_chats_new_name(scene):
    items = {"machine-one:old": {"how": "waits", "text": "Ship it?"}}
    scene.news.loud.update(items)
    scene.news.said(items)  # begun aloud
    scene.journal.append("chat.renamed", chat="machine-one:old", now="machine-one:omega")
    scene.news.unsaid(items, False)
    assert scene.news.loud == {"machine-one:omega": {"how": "waits", "text": "Ship it?"}}


def test_a_torn_file_is_refused(tmp_path):
    (tmp_path / "news.json").write_text("{")
    with pytest.raises(RuntimeError) as refused:
        News(None, tmp_path / "news.json")
    assert str(refused.value).startswith(f"the news settings cannot be read ({tmp_path / 'news.json'}): ")
