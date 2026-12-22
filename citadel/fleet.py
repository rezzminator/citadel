"""The fleet watcher: the chat listing, diffed, becomes fleet events; a finished answer becomes chat.answered.

- Fleet.run: forever; one listing, then CITADEL_FLEET_SECONDS of rest (cut short when crosschat's database changes).
- Fleet.refresh: one listing now. Fleet.rows, Fleet.failures: what is held. Fleet.snapshot: the whole fleet as one event.
- Fleet.settle: waits for the reads a listing started (status of a new chat, the last answer of one that finished).
"""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from citadel.chats import ChatError, Unanswered

log = logging.getLogger("citadel.fleet")

SNAPSHOT_EVERY = 600
HEAD = 600
READ_AGAIN = 10  # listings a chat that stopped working without an answer is read again at: its transcript may lag
WATCHED = ("state", "dir", "last_prompt")
DB_POLL = 0.2


def crosschat_db() -> Path:
    state = os.environ.get("CROSSCHAT_STATE") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "crosschat"
    )
    return Path(state) / "crosschat.db"


class Fleet:
    def __init__(self, chats: Any, journal: Any, ledger: Any, clock: Callable[[], float] = time.time):
        self.chats, self.journal, self.ledger, self._clock = chats, journal, ledger, clock
        self._rows: dict[str, dict[str, Any]] = {}
        self._faults: dict[str, str] = {}
        self._started = False
        self._prompted: dict[str, float] = {}  # chat -> when a new prompt showed on a chat listed idle
        self._unread: dict[str, tuple[float, int]] = {}  # chat -> its answer's seconds and the listings left to read it at
        self._last_snapshot = 0.0
        self._listing_error: str | None = None
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self._poke = asyncio.Event()
        self._reads = asyncio.Semaphore(6)  # slow status and last reads of other machines, a few at a time

    def rows(self) -> dict[str, dict[str, Any]]:
        return {chat: dict(row) for chat, row in self._rows.items()}

    def failures(self) -> list[dict[str, str]]:
        return [{"machine": machine, "error": error} for machine, error in self._faults.items()]

    async def listed(self) -> None:
        """Lists once if no listing has come in yet: a call opened right after the engine starts sees the fleet."""
        if self._started:
            return
        try:
            await self.refresh()
        except ChatError:
            pass  # journaled once by refresh; the wake says the fleet could not be listed

    def snapshot(self) -> None:
        self._last_snapshot = self._clock()
        self.journal.append("fleet.snapshot", chats=list(self.rows().values()), failures=self.failures())

    async def settle(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks))

    async def refresh(self) -> None:
        """Lists now; a listing that fails is journaled once and raised, the rows held stay."""
        async with self._lock:
            try:
                listed, failures = await self.chats.list()
            except ChatError as error:
                if str(error) != self._listing_error:  # once, not every few seconds
                    self.journal.append("error", where="fleet", text=f"The chat list could not be read: {error}")
                self._listing_error = str(error)
                raise
            self._listing_error = None
            self._diff(listed, failures)

    def _diff(self, listed: list[dict[str, Any]], failures: list[dict[str, str]]) -> None:
        now, first = self._clock(), not self._started
        down = {f["machine"]: f["error"] for f in failures}
        events: list[tuple[str, dict[str, Any]]] = []
        if not first:
            events += [("fleet.fault", dict(machine=m, error=e)) for m, e in down.items() if m not in self._faults]
            events += [("fleet.fault", dict(machine=m, error=None)) for m in self._faults if m not in down]
        self._faults = down
        answered = []
        seen = set()
        for chat in listed:
            seen.add(chat["id"])
            row = self._rows.get(chat["id"])
            if row is None:
                row = self._rows[chat["id"]] = {**chat, "engine": None, "model": None, "since": now, "work": None}
                self._spawn(self._fill(chat["id"]))
                events.append(("fleet.change", dict(chat=chat["id"], row=dict(row), changed=["new"])))
                continue
            changed = [field for field in WATCHED if row[field] != chat[field]]
            waiting = self._unread.pop(chat["id"], None)  # work it begins now ends in an answer of its own
            if waiting and not changed:
                self._spawn(self._answer(chat["id"], *waiting))
            # An answer quicker than the rest between listings never shows as working: a new prompt on an idle chat
            # that is still idle one listing later has been answered.
            prompted = self._prompted.pop(chat["id"], None)
            if "state" not in changed and chat["state"] in ("idle", "waiting"):
                if prompted is not None:
                    answered.append((chat["id"], now - prompted))
                if "last_prompt" in changed:
                    self._prompted[chat["id"]] = now
            if not changed:
                continue
            before, since = row["state"], row["since"]
            row.update({field: chat[field] for field in changed})
            if "state" in changed:
                row["since"] = now
                if before == "working" and chat["state"] in ("idle", "waiting"):
                    answered.append((chat["id"], now - since))
            events.append(("fleet.change", dict(chat=chat["id"], row=dict(row), changed=changed)))
        for chat, row in list(self._rows.items()):
            if chat not in seen and row["machine"] not in down:  # a machine that could not be listed has not lost its chats
                del self._rows[chat]
                self._prompted.pop(chat, None)
                events.append(("fleet.change", dict(chat=chat, row=None, changed=[])))
        if first:
            self._started = True
            self.snapshot()
        else:
            for kind, fields in events:
                self.journal.append(kind, **fields)
            if now - self._last_snapshot >= SNAPSHOT_EVERY:
                self.snapshot()
        for chat, seconds in answered:
            self._spawn(self._answer(chat, seconds))

    def _spawn(self, coroutine: Any) -> None:
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _fill(self, chat: str) -> None:
        """Reads the chat's status once: engine, model, the size of its transcript, and, for a chat not working,
        when it last did anything (`idle_seconds`), so `since` is the chat's own last activity, not when the engine first saw it."""
        async with self._reads:
            try:
                status = await self.chats.status(chat)
            except ChatError:
                return  # shortcut: a chat whose status cannot be read keeps engine and model null; upgrade to an error event if that proves common
        row = self._rows.get(chat)
        if row is None:
            return
        fields = {"engine": status.get("engine"), "model": status.get("model"), "work": self.chats.work(status)}
        idle = status.get("idle_seconds")
        if isinstance(idle, (int, float)) and row["state"] != "working":
            fields["since"] = self._clock() - idle
        changed = [field for field, value in fields.items() if row[field] != value]
        if changed:
            row.update(fields)
            self.journal.append("fleet.change", chat=chat, row=dict(row), changed=changed)

    async def _answer(self, chat: str, seconds: float, again: int = READ_AGAIN) -> None:
        try:
            async with self._reads:
                text = await self.chats.last(chat)
        except Unanswered:
            if again:
                self._unread[chat] = (seconds, again - 1)
            return
        except ChatError as error:
            self.journal.append("error", where="fleet", text=f"The answer of {chat} could not be read: {error}")
            return
        self.journal.append(
            "chat.answered",
            chat=chat,
            head=text[:HEAD],
            chars=len(text),
            seconds=round(seconds, 1),
            watched=self.ledger.watched(chat),
        )
        await self._fill(chat)  # its work has grown

    async def run(self) -> None:
        seconds = float(os.environ.get("CITADEL_FLEET_SECONDS", "3"))
        watcher = asyncio.ensure_future(self._watch_db())
        try:
            while True:
                self._poke.clear()
                try:
                    await self.refresh()
                except ChatError:
                    pass  # journaled once by refresh
                except Exception as error:  # the watcher outlives any one listing's surprise
                    log.exception("fleet listing failed")
                    self.journal.append("error", where="fleet", text=f"The fleet watcher failed: {error}")
                try:
                    await asyncio.wait_for(self._poke.wait(), seconds)
                except asyncio.TimeoutError:
                    pass
        finally:
            watcher.cancel()

    async def _watch_db(self) -> None:
        """A change of crosschat's database (its data_version, never a table) means a chat moved: list at once."""
        path = crosschat_db()
        if not path.exists():
            return
        try:
            connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
            version = connection.execute("PRAGMA data_version").fetchone()[0]
            while True:
                await asyncio.sleep(DB_POLL)
                now = connection.execute("PRAGMA data_version").fetchone()[0]
                if now != version:
                    version = now
                    self._poke.set()
        except sqlite3.Error as error:
            self.journal.append("error", where="fleet", text=f"crosschat's database could not be watched: {error}")
