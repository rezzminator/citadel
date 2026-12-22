import asyncio
import logging
import sqlite3
import time

import pytest

from citadel import links
from citadel.chats import ChatError
from citadel.journal import Journal
from citadel.ledger import Ledger
from citadel.links import Links, join, read_ledger

NOW = 1766300000.0
ROWS = {
    f"{machine}:{name}": {"id": f"{machine}:{name}", "machine": machine, "name": name, "project": project}
    for machine, name, project in [("mac", "alpha", "shop"), ("mac", "beta", "site"), ("mac", "gamma", "shop"), ("mini", "delta", None)]
}
AROUND = "Some words before.\n\nFix it.\n\nSome words after."  # what pfm records around his words


def said(ago, sender, target, message, kind="call", session="", uuid="", pane=""):
    return {"at_ns": int((NOW - ago) * 1e9), "kind": kind, "sender_session": session, "sender_label": sender, "sender_uuid": uuid, "target": target, "receiver_socket": "/s", "receiver_pane": pane, "message": message}


def sent(ago, to, text, kind="call"):
    return {"t": NOW - ago, "to": to, "kind": kind, "text": text}


def link(sender, to, count, ago, text, kind="call"):
    return {"from": sender, "to": to, "kind": kind, "count": count, "last": int(NOW - ago), "text": text}


@pytest.mark.parametrize(
    ("ledger", "sends", "wanted", "hour", "unplaced"),
    [
        pytest.param(
            [said(3601, "alpha", "beta", "first"), said(3600, "alpha", "beta", " second ")], [],
            [link("mac:alpha", "mac:beta", 2, 3600, "second")], {"shop": 1, "site": 1}, 0,
            id="messages of a pair add up, the hour counts only its own, once per project of its two ends",
        ),
        pytest.param([said(5, "alpha", "gamma", "x")], [], [link("mac:alpha", "mac:gamma", 1, 5, "x")], {"shop": 1}, 0, id="within one project a message counts once"),
        pytest.param(
            [said(9, "", "beta", "x", session="alpha"), said(8, "mini:delta", "alpha", "y")], [],
            [link("mini:delta", "mac:alpha", 1, 8, "y"), link("mac:alpha", "mac:beta", 1, 9, "x")], {"shop": 2, "site": 1}, 0,
            id="a sender named by its session, or by its machine and name",
        ),
        pytest.param([said(9, "alpha", "beta", "go", kind="spawn"), said(8, "alpha", "beta", "x")], [],
            [link("mac:alpha", "mac:beta", 1, 8, "x"), link("mac:alpha", "mac:beta", 1, 9, "go", "spawn")], {"shop": 2, "site": 2}, 0, id="a start is its own link"),
        pytest.param([said(9, "alpha", "delta", "x"), said(8, "gone", "beta", "x"), said(7, "", "beta", "typed by hand")], [], [], {}, 3,
            id="an unlisted sender or receiver, another machine's bare name and an unsigned message are unplaced"),
        pytest.param([said(9, "citadel tell", "beta", "x", session="Citadel"), said(8, "", "beta", "y", session="Citadel"), said(7, "alpha", "beta", "z", session="Citadel")], [],
            [link("mac:alpha", "mac:beta", 1, 7, "z"), link("citadel", "mac:beta", 2, 8, "y")], {"shop": 1, "site": 3}, 0,
            id="a row Citadel stated as its own is Citadel's even with no send of it on record"),
        *[
            pytest.param([said(120, sender, "beta", AROUND)], [sent(0, "mac:beta", "Fix it.")],
                [link("citadel", "mac:beta", 1, 120, "Fix it.")], {"site": 1}, 0, id=f"Citadel's send and its row are one message, the row's sender {sender!r}")
            for sender in ("", "Citadel", "a voice", "alpha")
        ],
        pytest.param([said(9, "", "Beta", "go", pane="p1"), said(8, "", "old", "x y", pane="p1"), said(7, "", "gone", "z", pane="p2")],
            [sent(9, "mac:Beta", "go"), sent(8, "mac:old", "x"), sent(7, "mac:gone", "z")],
            [link("citadel", "mac:beta", 2, 8, "x")], {"site": 2}, 1, id="a send to a chat renamed or gone since still counts once"),
        pytest.param([said(121, "", "beta", AROUND)], [sent(0, "mac:beta", "Fix it.")],
            [link("citadel", "mac:beta", 1, 0, "Fix it.")], {"site": 1}, 1, id="an unsigned row too far from the send is another, unplaced message"),
        pytest.param([said(60, "", "beta", AROUND), said(50, "", "beta", "typed by hand"), said(1, "", "beta", AROUND)], [sent(61, "mac:beta", "Fix it."), sent(0, "mac:beta", "Fix it.")],
            [link("citadel", "mac:beta", 2, 1, "Fix it.")], {"site": 2}, 1, id="the same words sent twice are two, each with its nearest row"),
        pytest.param([said(9, "old name", "5e55", "x", uuid="5e55"), said(8, "ALPHA", "Beta", "y")], [],
            [link("mac:alpha", "mac:beta", 1, 8, "y"), link("mac:gamma", "mac:gamma", 1, 9, "x")], {"shop": 2, "site": 1}, 0, id="a chat named by its session, or in other capitals"),
        pytest.param([said(9, "alpha", "beta", "a", pane="p1"), said(7, "alpha", "p1", "b", pane="p1"), said(3, "beta", "gone", "c", pane="p1"), said(2, "beta", "gamma", "d", pane="p1"), said(1, "alpha", "p2", "e", pane="p2")], [],
            [link("mac:beta", "mac:gamma", 2, 2, "d"), link("mac:alpha", "mac:beta", 2, 7, "b")], {"shop": 4, "site": 4}, 1, id="an unknown target is the chat its pane held nearest in time"),
        pytest.param([], [sent(86400, "mini:delta", "in"), sent(86401, "mini:delta", "out"), sent(1, "mac:gone", "x")],
            [link("citadel", "mini:delta", 1, 86400, "in")], {}, 1, id="a send to another machine is known from the journal alone, for a day"),
        pytest.param([said(5, "alpha", "beta", "w" * 201)], [], [link("mac:alpha", "mac:beta", 1, 5, "w" * 200)], {"shop": 1, "site": 1}, 0, id="the text is cut at 200"),
    ],
)  # fmt: skip
def test_the_links_join_the_ledger_and_citadels_own_sends(ledger, sends, wanted, hour, unplaced):
    view = join(ledger, sends, ROWS, {"5e55": "mac:gamma"}, "mac", NOW, None)
    view.pop("gone")  # its own test
    assert view == {"links": wanted, "hour": hour, "unplaced": unplaced, "fault": None}


def ledger_make(path, *rows):
    """pfm's table, with `rows` as `said` makes them; the connection stays open so writes stay in the write-ahead log."""
    db = sqlite3.connect(path, isolation_level=None)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute(
        "CREATE TABLE comms(id INTEGER PRIMARY KEY, at_ns INTEGER, kind TEXT, sender_session TEXT, sender_label TEXT, sender_uuid TEXT, target TEXT, receiver_socket TEXT, receiver_pane TEXT, message TEXT)"
    )
    ledger_add(db, *rows)
    return db


def ledger_add(db, *rows):
    db.executemany(
        "INSERT INTO comms(at_ns, kind, sender_session, sender_label, sender_uuid, target, receiver_socket, receiver_pane, message)"
        " VALUES(:at_ns, :kind, :sender_session, :sender_label, :sender_uuid, :target, :receiver_socket, :receiver_pane, :message)",
        rows,
    )


def test_the_ledger_is_read_from_the_windows_start_oldest_first_without_group_rows(tmp_path):
    db = ledger_make(tmp_path / "pfm.db", said(1, "a", "b", "new"), said(100, "a", "b", "edge"), said(101, "a", "b", "old"), said(2, "a", "b", "all", kind="group"))
    assert [row["message"] for row in read_ledger(tmp_path / "pfm.db", NOW - 100)] == ["edge", "new"]
    db.close()


class FakeFleet:
    async def listed(self):
        pass

    def rows(self):
        return ROWS


class FakeChats:
    def __init__(self, here="mac"):
        self.name = here

    async def here(self):
        if self.name is None:
            raise RuntimeError("no name")
        return self.name

    async def status(self, chat):
        if chat == "mac:beta":
            raise ChatError("no status")
        return {"session_id": "5e55" if chat == "mac:gamma" else None}


async def until(condition, what):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, f"{what} did not happen within 5 seconds"
        await asyncio.sleep(0.01)


def seen(journal):
    return [{k: v for k, v in e.items() if k not in ("seq", "t", "kind")} for e in journal.read() if e["kind"] == "fleet.links"]


def deed(journal, n, tool, args, chat, ok=True):
    journal.append("deed.start", call="c-1", deed=n, tool=tool, args=args, chat=chat)
    journal.append("deed.end", call="c-1", deed=n, tool=tool, ok=ok, seconds=1.0, result="r", full=None, error=None if ok else "r")


def watch(tmp_path, monkeypatch, scene, here="mac"):
    monkeypatch.setenv("CITADEL_PFM_DB", str(tmp_path / "pfm.db"))
    monkeypatch.setattr(links, "DB_POLL", 0.01)
    journal = Journal(tmp_path / "journal", clock=lambda: NOW)

    async def run():
        door = Links(FakeChats(here), FakeFleet(), journal, clock=lambda: NOW)
        task = asyncio.ensure_future(door.run())
        try:
            await scene(journal, door)
        finally:
            task.cancel()
            await asyncio.wait([task], timeout=5)
        others = asyncio.all_tasks() - {asyncio.current_task()}
        assert (task.cancelled(), [t for t in others if not t.cancelling()]) == (True, [])

    asyncio.run(run())
    return seen(journal)


def test_the_links_are_journaled_when_they_change_and_only_then(tmp_path, monkeypatch):
    """Sends on record before the start count, a write to pfm's ledger and a send of now each bring a new object, a renewed listing none."""
    db = ledger_make(tmp_path / "pfm.db", said(9, "alpha", "beta", "one"))
    before = Journal(tmp_path / "journal", clock=lambda: NOW)
    deed(before, 1, "chat_send", {"chat": "beta", "prompt": "hello"}, "mac:beta")
    deed(before, 2, "chat_send", {"chat": "beta", "prompt": "never arrived"}, "mac:beta", ok=False)

    async def scene(journal, door):
        await until(lambda: len(seen(journal)) == 1, "the first links")
        journal.append("fleet.snapshot", chats=[], failures=[])
        ledger_add(db, said(3, "alpha", "beta", "two"), said(2, "alpha", "5e55", "by session"))
        await until(lambda: len(seen(journal)) == 2, "the links after a write")
        deed(journal, 3, "chat_new", {"name": "gamma", "prompt": "go"}, None)
        await until(lambda: len(seen(journal)) == 3, "the links after a start")
        journal.append("chat.renamed", chat="mac:beta", now="mini:delta")
        await until(lambda: len(seen(journal)) == 4, "the links after a rename")
        assert door.view() == seen(journal)[-1]

    found = watch(tmp_path, monkeypatch, scene)
    db.close()
    hello, go = link("citadel", "mac:beta", 1, 0, "hello"), link("citadel", "mac:gamma", 1, 0, "go", "spawn")
    one, two = link("mac:alpha", "mac:beta", 1, 9, "one"), link("mac:alpha", "mac:beta", 2, 3, "two")
    session = link("mac:alpha", "mac:gamma", 1, 2, "by session")
    assert [view["links"] for view in found] == [[hello, one], [hello, session, two], [hello, go, session, two], [go, {**hello, "to": "mini:delta"}, session, two]]


@pytest.mark.parametrize(
    ("here", "make", "fault"),
    [
        ("mac", lambda path: None, "pfm's message ledger is missing: {}"),
        ("mac", lambda path: path.write_text("no database " * 100), "pfm's message ledger {} could not be read: file is not a database"),
        (None, lambda path: None, "this machine's name could not be read, so no message of pfm's ledger is placed"),
    ],
)
def test_a_ledger_that_cannot_be_read_is_a_fault_beside_citadels_own_sends(tmp_path, monkeypatch, caplog, here, make, fault):
    caplog.set_level(logging.CRITICAL, "citadel.links")
    make(tmp_path / "pfm.db")
    deed(Journal(tmp_path / "journal", clock=lambda: NOW), 1, "chat_send", {"chat": "beta", "prompt": "hello"}, "mac:beta")

    async def scene(journal, door):
        await until(lambda: seen(journal), "the first links")

    found = watch(tmp_path, monkeypatch, scene, here)
    assert found == [{"links": [link("citadel", "mac:beta", 1, 0, "hello")], "hour": {"site": 1}, "unplaced": 0, "gone": [], "fault": fault.format(tmp_path / "pfm.db")}]


def test_a_message_whose_one_end_is_no_longer_listed_is_counted_and_told_as_such(tmp_path):
    view = join([said(9, "alpha", "news-one", "go"), said(8, "alpha", "news-one", "again"), said(7, "old-boss", "beta", "x")], [], ROWS, {}, "mac", NOW, None)
    assert [(g["from"], g["from_name"], g["to"], g["to_name"], g["count"], g["text"]) for g in view["gone"]] == [
        (None, "old-boss", "mac:beta", "", 1, "x"),
        ("mac:alpha", "", None, "news-one", 2, "again"),
    ]
    assert view["unplaced"] == 3
    ledger = Ledger(Journal(tmp_path / "journal"), tmp_path / "ledger.json")
    ledger.apply({"kind": "fleet.links", **view})
    rows = {chat: {"id": chat, "state": "idle", "since": None, **row} for chat, row in ROWS.items()}
    told = ledger.fleet_map(rows, now=NOW, history=False)
    assert "alpha sent news-one (no longer listed) 2 messages" in told
    assert "old-boss (no longer listed) sent beta 1 message" in told
