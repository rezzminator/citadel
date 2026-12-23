"""The fleet's links: who messaged whom in the last day, from pfm's message ledger and Citadel's own sends.

- Links.run: forever; reads again when pfm's ledger changes, a chat comes or goes, Citadel sends, or a minute passes,
  and journals `fleet.links` when the object differs from the last one.
- Links.view: the last object (`GET /api/state` carries it).
- join: the pure join of ledger rows, Citadel's sends and the listed chats into that object.
- read_ledger: pfm's ledger rows of the window, read-only.

pfm's ledger holds this Mac's messages only; Citadel's sends sit there too, whatever sender the row states,
so each is paired with its journal entry and counts once. A row names a chat by its name of that moment, its
session id or its pane.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from citadel import faults
from citadel.chats import REPLY, SENDER, ChatError
from citadel.state import pfm_db

log = logging.getLogger("citadel.links")

CITADEL = "citadel"  # the id Citadel itself takes in a link
WINDOW = 86400  # pfm's link window: a day
HOUR = 3600
TEXT = 200
PAIRED = 120  # seconds between Citadel's journal send and its ledger row that make them one message
RECHECK = 60  # the hour slides: read again at least this often
DB_POLL = 1.0
SENDS = {"chat_send": "call", "chat_new": "spawn"}


def read_ledger(path: Path, since: float) -> list[dict[str, Any]]:
    """The ledger's messages since `since` (epoch seconds), oldest first; raises OSError or sqlite3.Error."""
    if not path.exists():
        raise FileNotFoundError(f"pfm's message ledger is missing: {path}")
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT at_ns, kind, sender_session, sender_label, sender_uuid, target, receiver_socket, receiver_pane, message FROM comms"
            " WHERE at_ns >= ? AND kind IN ('call', 'spawn') ORDER BY at_ns",
            (int(since * 1e9),),
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def _version(path: Path) -> list[tuple[int, int] | None]:
    """The ledger's file and its write-ahead log, where a write lands first, each as (changed, size); None: not there."""

    def stamp(file: str) -> tuple[int, int] | None:
        try:
            found = os.stat(file)
        except OSError:
            return None
        return found.st_mtime_ns, found.st_size

    return [stamp(f"{path}{end}") for end in ("", "-wal")]


def join(
    ledger: list[dict[str, Any]],
    sends: list[dict[str, Any]],
    rows: dict[str, dict[str, Any]],
    sessions: dict[str, str],
    here: str | None,
    now: float,
    fault: str | None,
) -> dict[str, Any]:
    """The links object. `ledger`: pfm's rows; `sends`: Citadel's own [{t, to, kind, text}]; `rows`: the chats listed
    now; `sessions`: session id → chat."""
    names = {row["name"]: chat for chat, row in rows.items() if row["machine"] == here}
    names.update({chat.partition(":")[2]: chat for chat, row in rows.items() if row["machine"] == here and row.get("nameless")})  # pfm may name it by its id
    folded: dict[str, set[str]] = {}
    for name, found in names.items():
        folded.setdefault(name.casefold(), set()).add(found)

    def chat(word: str) -> str | None:
        """The listed chat a ledger word names; its name in other capitals too, as after a rename, when only one fits."""
        near = folded.get(word.casefold(), set())
        return word if word in rows else names.get(word) or sessions.get(word) or (next(iter(near)) if len(near) == 1 else None)

    panes: dict[tuple[str, str], list[tuple[int, str]]] = {}  # a receiver's pane → when it held which chat
    for row in ledger:
        found = chat(row["target"])
        if found and row["receiver_pane"]:
            panes.setdefault((row["receiver_socket"], row["receiver_pane"]), []).append((row["at_ns"], found))

    def receiver(row: dict[str, Any]) -> str | None:
        """The row's target, or, when it is a pane, or a session or name since gone, the chat that pane held nearest in time."""
        held = panes.get((row["receiver_socket"], row["receiver_pane"]), [])
        return chat(row["target"]) or min(held, key=lambda at: abs(at[0] - row["at_ns"]), default=(0, None))[1]

    def sent_to(target: str | None) -> str | None:
        """The listed chat a send of Citadel went to: its id of that moment, which a rename since has changed."""
        machine, _, name = (target or "").partition(":")
        return target if target in rows else chat(name) if machine == here else None

    messages: list[tuple[str | None, str | None, str, float, str, str, str]] = []  # … and each end's word in the ledger
    own = [{**send, "to": sent_to(send["to"])} for send in sends if send["t"] >= now - WINDOW]
    for row in ledger:
        t, text = row["at_ns"] / 1e9, row["message"]
        to = receiver(row)
        twins = [s for s in own if not s.get("paired") and (s["to"] == to or (s["to"] is None and s["text"])) and s["kind"] == row["kind"] and s["text"].strip() in text and abs(s["t"] - t) <= PAIRED]
        if twins:  # one message, whatever sender the row states: the journal's words, the ledger's time
            twin = min(twins, key=lambda s: abs(s["t"] - t))
            twin["paired"] = True
            messages.append((CITADEL, to, row["kind"], t, twin["text"], "", row["target"]))
            continue
        if row["sender_session"] == SENDER and row["sender_label"] in ("", REPLY):  # its own call, with no send on record
            messages.append((CITADEL, to, row["kind"], t, text, "", row["target"]))
            continue
        stated = [row[field] for field in ("sender_label", "sender_session", "sender_uuid") if row[field]]
        sender = next(filter(None, map(chat, stated)), None)
        messages.append((sender, to, row["kind"], t, text, stated[0] if stated else "", row["target"]))
    messages += [(CITADEL, s["to"], s["kind"], s["t"], s["text"], "", "") for s in own if not s.get("paired")]
    links: dict[tuple[str, str, str], dict[str, Any]] = {}
    hour: dict[str, int] = {}
    unplaced = 0
    gone: dict[tuple, dict[str, Any]] = {}  # one end no longer listed: counted and named, never drawn
    for sender, to, kind, t, text, sender_word, to_word in sorted(messages, key=lambda m: m[3]):
        if sender is None or to is None:
            unplaced += 1
            from_name, to_name = sender_word if sender is None else "", to_word if to is None else ""
            if (sender or to) and (from_name or to_name):
                key = (sender, to, from_name, to_name, kind)
                entry = gone.setdefault(key, {"from": sender, "to": to, "from_name": from_name, "to_name": to_name, "kind": kind, "count": 0, "last": 0, "text": ""})
                entry["count"] += 1
                entry["last"], entry["text"] = int(t), text.strip()[:TEXT]
            continue
        link = links.setdefault((sender, to, kind), {"from": sender, "to": to, "kind": kind, "count": 0, "last": 0, "text": ""})
        link["count"] += 1
        link["last"], link["text"] = int(t), text.strip()[:TEXT]
        if t >= now - HOUR:
            for project in {(rows.get(sender) or {}).get("project"), rows[to].get("project")} - {None}:
                hour[project] = hour.get(project, 0) + 1
    ordered = sorted(links.values(), key=lambda link: (-link["last"], link["from"], link["to"], link["kind"]))
    return {"links": ordered, "hour": dict(sorted(hour.items())), "unplaced": unplaced, "gone": sorted(gone.values(), key=lambda g: -g["last"]), "fault": fault}


UNSHOWN = "I cannot show who is writing to whom right now. I keep trying."


class Links:
    def __init__(self, chats: Any, fleet: Any, journal: Any, clock: Any = time.time):
        self.chats, self.fleet, self.journal, self._clock = chats, fleet, journal, clock
        self._view: dict[str, Any] | None = None
        self._sends: dict[int, dict[str, Any]] = {}  # seq of deed.end → the send
        self._started: dict[tuple[str, int], tuple[str, dict, str | None]] = {}
        self._poke = asyncio.Event()
        self._here: str | None = None
        self._sessions: dict[str, str] = {}  # session id → chat, of this machine's chats
        self._asked: set[str] = set()  # chats whose session was read or could not be
        self._unsubscribe = journal.subscribe(self._on_event)

    def view(self) -> dict[str, Any] | None:
        return self._view

    def _on_event(self, event: dict[str, Any]) -> None:
        kind = event["kind"]
        if kind == "deed.start" and event["tool"] in SENDS:
            self._started[(event["call"], event["deed"])] = (event["tool"], event["args"], event["chat"])
        elif kind == "deed.end" and event["tool"] in SENDS:
            tool, args, chat = self._started.pop((event["call"], event["deed"]), (event["tool"], {}, None))
            if event["ok"]:
                if tool == "chat_new":
                    chat = f"{self._here}:{args.get('name', '').strip()}" if self._here else None
                text = args.get("prompt") or ""
                self._sends[event.get("seq", 0)] = {"t": event.get("t", 0.0), "to": chat, "kind": SENDS[tool], "text": text}
                self._poke.set()
        elif kind == "chat.renamed":
            for send in self._sends.values():
                if send["to"] == event["chat"]:
                    send["to"] = event["now"]
            self._poke.set()
        elif kind == "fleet.snapshot" or (kind == "fleet.change" and (event["row"] is None or "new" in event["changed"])):
            self._poke.set()

    def _history(self) -> None:
        """Citadel's sends of the window already on record, read once at the start."""
        since = self._clock() - WINDOW
        for event in self.journal.read():
            if event.get("t", 0) >= since or event["kind"] == "deed.start":
                self._on_event(event)

    async def _sessions_read(self) -> None:
        """The session id of each chat of this machine, asked once: a ledger row may name a chat by it."""
        rows = self.fleet.rows()
        self._asked &= rows.keys()
        self._sessions = {session: chat for session, chat in self._sessions.items() if chat in rows}
        for chat in [chat for chat, row in rows.items() if row["machine"] == self._here and chat not in self._asked]:
            self._asked.add(chat)
            try:
                session = (await self.chats.status(chat)).get("session_id")
            except ChatError as error:  # its messages still count where a row names it by name or pane
                log.warning(f"links: the session of {chat} could not be read: {error}")
                continue
            if session:
                self._sessions[session] = chat

    async def refresh(self) -> None:
        await self._sessions_read()
        now, path = self._clock(), pfm_db()
        try:
            if self._here is None:  # its messages name chats of this machine only: none could be placed
                ledger, fault = [], "this machine's name could not be read, so no message of pfm's ledger is placed"
            else:
                ledger, fault = await asyncio.to_thread(read_ledger, path, now - WINDOW), None
        except FileNotFoundError as error:
            ledger, fault = [], str(error)
        except (OSError, sqlite3.Error) as error:
            log.warning(f"pfm's message ledger {path} could not be read: {error}")
            ledger, fault = [], f"pfm's message ledger {path} could not be read: {error}"
        view = join(ledger, list(self._sends.values()), self.fleet.rows(), self._sessions, self._here, now, fault)
        if view != self._view:
            self._view = view
            self.journal.append("fleet.links", **view)

    async def run(self) -> None:
        try:
            self._here = await self.chats.here()
        except Exception as error:  # the links still come, unplaced; refresh says why
            log.warning(f"links: this machine's name could not be read: {error}")
        await asyncio.to_thread(self._history)
        await self.fleet.listed()  # before it every message would be unplaced
        watcher = asyncio.ensure_future(self._watch_db())
        try:
            while True:
                self._poke.clear()
                try:
                    await self.refresh()
                    faults.over(self.journal, "fleet", UNSHOWN)
                except Exception as error:  # the watcher outlives any one read's surprise
                    log.exception("links read failed")
                    faults.say(self.journal, "fleet", UNSHOWN, f"The links of the fleet could not be built: {error}")
                try:
                    await asyncio.wait_for(self._poke.wait(), RECHECK)
                except asyncio.TimeoutError:
                    pass
        finally:
            watcher.cancel()
            self._unsubscribe()

    async def _watch_db(self) -> None:
        """A change of pfm's ledger on disk reads it again."""
        path = pfm_db()
        version = _version(path)
        while True:
            await asyncio.sleep(DB_POLL)
            now = _version(path)
            if now != version:
                version = now
                self._poke.set()
