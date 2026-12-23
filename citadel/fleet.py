"""The fleet: Herdr's word, pfm's watcher and the chat listing become fleet events, one event a change; a finished answer becomes
chat.answered, a turn without one chat.halted.

A chat has one source of its state at a time: Herdr while it holds the chat, on any machine, so that Citadel and his
terminal show the same; else the watcher once it has seen the chat (named chats of this machine), else the listing (dead
chats, every chat while neither is reached). Of a chat Herdr holds, the watcher still tells what Herdr has no word for: gone
quiet, stopped on an error, ended. The listing always gives the rest of the row.

A row's `seen` is Herdr's too: false for a finished turn he has not looked at, absent when Herdr does not hold the chat.

- Fleet.run: forever; one listing, then CITADEL_FLEET_SECONDS of rest (cut short when crosschat's database changes).
- Fleet.refresh: one listing now. Fleet.rows, Fleet.failures: what is held. Fleet.snapshot: the whole fleet as one event.
- Fleet.listen, heard, unheard, disputed: the watcher's side (watcher.py). Fleet.herded, unherded: Herdr's.
- Fleet.settle: waits for the reads a listing started (status of a new chat, the last answer of one that finished).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import sqlite3
import time
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from citadel import faults
from citadel.chats import ChatError, Unanswered, turn_started, unnamed, unread
from citadel.watcher import Herdsman, Watcher

log = logging.getLogger("citadel.fleet")

SNAPSHOT_EVERY = 600
HEAD = 600
WATCHED = ("state", "name", "dir", "project", "last_prompt")
DB_POLL = 0.2
RESTED = ("idle", "waiting")
AT_WORK = ("working", "blocked", "quiet")
ENDED = ("dead", "lost")
HERD_STATES = {"working": "working", "blocked": "blocked", "done": "idle", "idle": "idle"}  # Herdr's word -> ours; its `unknown` holds nothing
BESIDE_HERDR = {("working", "quiet"), ("quiet", "working"), ("working", "working"), ("idle", "error")}  # (held, the watcher's) it may still say
_ID_ENDING = re.compile(r" id=(\S+)$")  # how a chat's own name may end, read off a line as pfm's id
SEEN_STATES = ("working", "blocked", "error", *RESTED)  # a listed chat in one of these is one the watcher sees
ASK_AGAIN = 5  # seconds before a turn whose end is not written yet is read again
ASKS = 12
READ_AGAIN = 30  # seconds before a status that could not be read is tried again


def crosschat_db() -> Path:
    state = os.environ.get("CROSSCHAT_STATE") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "crosschat"
    )
    return Path(state) / "crosschat.db"


LIST_OUTAGE = 180.0  # seconds without a good listing, of all machines or of one, before he is told
LIST_TROUBLE = "I cannot read the list of your chats right now. I keep trying."
WATCH_TROUBLE = "Watching your chats hit a problem. I keep trying."
LATE_TROUBLE = "I may notice changes in your chats a little later than usual."
DB_AGAIN = 60.0  # seconds before crosschat's database is tried again


def _cause(error: str) -> str:
    """The cause in a failure's words, without what pfm printed: that holds the chats themselves."""
    return re.split(r"\{|\[\s*[\[{\"]|(?<=in JSON):", error.strip().partition("\n")[0])[0].rstrip(" :'")[:200] or "no reason given"


class Fleet:
    def __init__(self, chats: Any, journal: Any, ledger: Any, clock: Callable[[], float] = time.time):
        self.chats, self.journal, self.ledger, self._clock = chats, journal, ledger, clock
        self._rows: dict[str, dict[str, Any]] = {}
        self._faults: dict[str, str] = {}
        self._started = False
        self._prompted: dict[str, float] = {}  # chat -> when a new prompt showed on a chat listed idle
        self._last_snapshot = 0.0
        self._listed_at = time.monotonic()  # the last good listing, the start before there is one
        self._listing_told = False  # this outage
        self._listing_causes: set[str] = set()  # logged already
        self._down: dict[str, float] = {}  # machine that cannot be listed -> its last good listing
        self._down_told: set[str] = set()  # of them, those journaled as a fleet.fault
        self._down_shown: set[str] = set()  # the machines the last snapshot gives as failed
        self._lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self._poke = asyncio.Event()
        self._heard: dict[str, str] = {}  # chat -> its state in its source's word; the row says blocked for an idle chat that asks him
        self._last: dict[str, str] = {}  # chat -> the end of its transcript as its status last showed it
        self._sessions: dict[str, str] = {}  # chat -> session id: a renamed chat keeps it
        self._filling: set[str] = set()
        self._seen: dict[str, float] = {}  # chat -> when the engine saw its state change, for a turn's length, never shown as its age
        self._unread: dict[str, float] = {}  # chat -> when its status could not be read
        self._renamed: set[str] = set()  # old names already journaled as renamed
        self._new_id: dict[str, str] = {}  # old id -> the one it was renamed to
        self._held_as: dict[str, str] = {}  # chat -> the name the watcher's last line about it gave it
        self.machine: str | None = None  # this machine while the watcher is listened to, and after
        self._listening = False
        self._watch: dict[str, str] = {}  # chat -> state, of the chats the watcher holds
        self._said: dict[str, float] = {}  # chat -> when the watcher last spoke of it (monotonic)
        self._early: dict[str, list[tuple]] = {}  # lines about chats not listed yet
        self._unseen: set[str] = set()  # chats of the first listing the watcher has not named: standing as they were, no news
        self._disputes: dict[str, tuple[tuple, float]] = {}  # chat -> ((chat, watcher's state, listing's), since)
        self._watcher = Watcher(chats, self, journal)
        self._herds: dict[str, list[dict[str, Any]]] = {}  # machine -> Herdr's last reading
        self._herd: dict[str, str] = {}  # chat -> its state as Herdr last gave it, of the chats Herdr holds
        self._ends: dict[str, asyncio.Task] = {}  # chat -> what tells the end of its last turn
        self._completed: dict[str, int] = {}  # chat -> Herdr's count at its last finished turn
        self._herdsmen: dict[str, asyncio.Task] = {}  # machine -> what reads its Herdr
        journal.subscribe(self._on_event)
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
            pass  # refresh logs it; the wake says the fleet could not be listed

    def snapshot(self) -> None:
        self._last_snapshot = self._clock()
        self._down_shown = set(self._faults)
        self.journal.append("fleet.snapshot", chats=list(self.rows().values()), failures=self.failures())

    async def settle(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks))

    async def refresh(self) -> None:
        """Lists now; a listing that fails is raised and the rows held stay. He is told once, after LIST_OUTAGE without a good one."""
        async with self._lock:
            begun = time.monotonic()
            try:
                listed, failures = await self.chats.list()
            except ChatError as error:
                self._unlisted(str(error))
                raise
            good_at, self._listed_at = self._listed_at, time.monotonic()
            if self._listing_told:
                self._listing_told = False
                self._listing_causes.clear()
                faults.over(self.journal, "fleet", LIST_TROUBLE)
            self._diff(listed, failures, begun)
            self._machines(good_at)

    def _unlisted(self, error: str) -> None:
        raw = f"the chat list could not be read: {_cause(error)}"
        self._cause_log(raw)
        if not self._listing_told and time.monotonic() - self._listed_at >= LIST_OUTAGE:
            self._listing_told = True
            faults.say(self.journal, "fleet", LIST_TROUBLE, raw)

    def _cause_log(self, raw: str) -> None:
        kind = re.sub(r"\d+", "#", raw)  # its numbers (seconds, pids) make it no other cause
        if kind not in self._listing_causes:
            self._listing_causes.add(kind)
            faults.log("fleet", LIST_TROUBLE, raw)

    def _machines(self, good_at: float) -> None:
        """Each machine this listing could not reach is journaled once, after LIST_OUTAGE without a good listing of it, and
        again when it answers. `good_at`: the good listing before this one."""
        for machine, error in self._faults.items():
            self._cause_log(f"{machine} could not be listed: {error}")
            if self._listed_at - self._down.setdefault(machine, good_at) >= LIST_OUTAGE and machine not in self._down_told:
                self._down_told.add(machine)
                self.journal.append("fleet.fault", machine=machine, error=error)
        for machine in [machine for machine in self._down if machine not in self._faults]:
            del self._down[machine]
            if machine in self._down_told | self._down_shown:
                self.journal.append("fleet.fault", machine=machine, error=None)
            self._down_told.discard(machine)
            self._down_shown.discard(machine)

    def _diff(self, listed: list[dict[str, Any]], failures: list[dict[str, str]], begun: float) -> None:
        now, first = self._clock(), not self._started
        down = {f["machine"]: _cause(f["error"]) for f in failures}
        events: list[tuple[str, dict[str, Any]]] = []
        self._faults = down
        answered, moved, added = [], [], []
        renamed = self._moved_on(listed)
        seen = set()
        for chat in listed:
            seen.add(chat["id"])
            row = self._rows.get(chat["id"])
            if row is None:
                row = self._rows[chat["id"]] = {**chat, "engine": None, "model": None, "since": None, "work": None}
                self._heard[chat["id"]] = chat["state"]
                self._renamed.discard(chat["id"])  # the name is taken again
                self._new_id.pop(chat["id"], None)
                self._refill(chat["id"])
                added.append(chat["id"])
                if first:
                    self._unseen.add(chat["id"])
                elif chat["state"] == "blocked":
                    moved.append((chat["id"], None, "blocked", 0.0, None))
                events.append(("fleet.change", dict(chat=chat["id"], row=dict(row), changed=["new"])))
                continue
            row.update({field: chat[field] for field in ("key", "session") if field in chat})
            before = self._heard[chat["id"]]
            owned = chat["id"] in self._herd or self._watch.get(chat["id"]) == before or self._said.get(chat["id"], begun) > begun  # a listing begun before the watcher spoke is older
            state = before if owned or (before, chat["state"]) == ("quiet", "working") else chat["state"]  # only the watcher tells quiet from working
            now_row = {**chat, "state": state}
            changed = [field for field in WATCHED if (before if field == "state" else row.get(field)) != now_row.get(field)]
            # An answer quicker than the rest between listings never shows as working: a new prompt on an idle chat
            # that is still idle one listing later has been answered.
            prompted = self._prompted.pop(chat["id"], None)
            if not owned and "state" not in changed and state in RESTED:
                if prompted is not None:
                    answered.append((chat["id"], now - prompted))
                if "last_prompt" in changed and chat["last_prompt"]:
                    self._prompted[chat["id"]] = now
            if now - self._unread.get(chat["id"], now) >= READ_AGAIN:
                self._refill(chat["id"])
            if not changed:
                if chat["id"] not in renamed:
                    continue
                changed = ["name"]  # its row comes again under the new id
            since = row["since"]
            began = since if since is not None else self._seen.get(chat["id"])
            lasted = None if began is None else now - began
            row.update({field: now_row.get(field) for field in changed})
            if "state" in changed:
                self._heard[chat["id"]] = state
                self._unseen.discard(chat["id"])  # it moved under the engine's eyes
                # a working chat's time is its turn's, an ended one's its last answer's: both are pfm's to say
                self._seen[chat["id"]] = now
                row["since"] = None if state == "working" or state in ENDED else now
                moved.append((chat["id"], before, state, lasted, None))
                if state == "working" or state in ENDED:
                    self._refill(chat["id"])
            events.append(("fleet.change", dict(chat=chat["id"], row=dict(row), changed=changed)))
        for chat, row in list(self._rows.items()):
            if chat not in seen and row["machine"] not in down:  # a machine that could not be listed has not lost its chats
                del self._rows[chat]
                self._prompted.pop(chat, None)
                self._last.pop(chat, None)
                self._unread.pop(chat, None)
                self._seen.pop(chat, None)
                self._watch.pop(chat, None)
                self._held_as.pop(chat, None)
                self._herd.pop(chat, None)
                self._completed.pop(chat, None)
                self._ends.pop(chat, None)
                self._unseen.discard(chat)
                faults.over(self.journal, "fleet", unread(chat))
                moved.append((chat, self._heard.pop(chat), "dead", 0.0, None))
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
            self._spawn(self._answer(chat, seconds, guessed=True))
        for move in moved:
            self._moved(*move)
        for machine in list(self._herds):
            self._gather(machine)
        self._compare(listed)
        for chat in renamed:
            self._refill(chat)
        for chat in (*added, *renamed):
            key = self._rows[chat].get("key")  # lines by its handle came before any by its name
            ending = _ID_ENDING.search(chat)
            as_id = f"{self.machine}:{ending[1]}" if ending else None
            for line in (*self._early.pop(key, []), *self._early.pop(chat, []), *self._early.pop(as_id, [])):
                self.heard(*line)

    def _moved_on(self, listed: list[dict[str, Any]]) -> list[str]:
        """A chat pfm lists under the same id and another name, one of the two without a name, or under a new id in the
        same terminal (`_reseated`): all that is held of it goes to the new id, and it is journaled as renamed, never as
        one chat gone and one new."""
        keys = {row["key"]: chat for chat, row in self._rows.items() if row.get("key")}
        present = {chat["id"] for chat in listed}
        reseated = self._reseated(listed)
        renamed = []
        for chat in listed:
            old, now = keys.get(chat.get("key")) or reseated.get(chat["id"]), chat["id"]
            if not old or old == now or old in present or now in self._rows or not (self._rows[old].get("nameless") or chat.get("nameless")):
                continue
            for held in (self._rows, self._heard, self._sessions, self._seen, self._unread, self._prompted, self._last, self._watch, self._said, self._held_as, self._herd, self._completed, self._ends):
                if old in held:
                    held[now] = held.pop(old)
            if old in self._unseen:
                self._unseen.discard(old)
                self._unseen.add(now)
            row = self._rows[now]
            row["id"] = now
            row.pop("nameless", None)
            if chat.get("nameless"):
                row["nameless"] = True
            self._renamed.discard(now)
            if old not in self._renamed:
                self.journal.append("chat.renamed", chat=old, now=now)
            renamed.append(now)
        return renamed

    def _reseated(self, listed: list[dict[str, Any]]) -> dict[str, str]:
        """new id -> old id of a chat without a name whose handle was its terminal's (a seat, else the session itself)
        until its conversation got an id: in one listing the handle leaves and one new chat stands on that machine and
        session. Two of either on one session cannot be told apart, so none of them is matched."""

        def terminal(row: dict[str, Any]) -> bool:
            handle = row["key"].partition(":")[2]
            return handle.startswith("seat:") or handle == row["session"]

        held = {row.get("key") for row in self._rows.values()}
        listed_keys, listed_ids = {chat.get("key") for chat in listed}, {chat["id"] for chat in listed}
        gone: dict[tuple[str, str], list[str]] = {}
        for old, row in self._rows.items():
            if row.get("nameless") and row.get("session") and old not in listed_ids and row["key"] not in listed_keys and terminal(row):
                gone.setdefault((row["machine"], row["session"]), []).append(old)
        new: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for chat in listed:
            if chat.get("key") and chat.get("session") and chat["id"] not in self._rows and chat["key"] not in held:
                new.setdefault((chat["machine"], chat["session"]), []).append(chat)
        return {
            chats[0]["id"]: gone[at][0]
            for at, chats in new.items()
            if len(chats) == 1 and len(gone.get(at, ())) == 1 and not chats[0]["key"].partition(":")[2].startswith("seat:")
        }

    def _moved(self, chat: str, before: str | None, state: str, seconds: float | None, why: str | None) -> None:
        """What a change of state means to him, once its event is journaled."""
        if state in RESTED and before in AT_WORK:
            self._ends[chat] = self._spawn(self._answer(chat, seconds))
        elif state == "blocked":
            self._spawn(self._blocked(chat))
        elif state in ("quiet", "error"):
            self._halted(chat, state, why or "")
        elif state in ENDED and before not in (*ENDED, None):
            self._spawn(self._ended(chat, before))

    def _halted(self, chat: str, how: str, text: str) -> None:
        self.journal.append("chat.halted", chat=chat, how=how, text=text[:HEAD])

    # -- the watcher's side ------------------------------------------------------------------------

    def listen(self, machine: str) -> None:
        self.machine, self._listening = machine, True

    def heard(self, word: str, name: str, state: str | None, fields: dict[str, str]) -> None:
        """One line of the watcher: its chat is the watcher's from here on. The end of a chat printed by its id ends
        nothing: pfm prints a new name, or a new stand-in, as one chat dead and one seen, so the next listing decides."""
        if word == "ERROR":  # the watcher cannot read this chat: the listing holds it
            log.warning("pfm's chat watcher: %s", name)
            chat = max((chat for chat in self._watch if name.startswith(chat.partition(":")[2])), key=len, default=None)
            self._watch.pop(chat, None)
            return
        chat, by_id = f"{self.machine}:{name}", "id" in fields
        if by_id:  # a chat without a name, printed under a stand-in: its handle says which
            handle = f"{self.machine}:{fields['id']}"
            held = next((held for held, row in self._rows.items() if row.get("key") == handle), None)
            own = f"{chat} id={fields['id']}"
            if held is None and own in self._rows:  # no row carries that id: the words are the end of its name
                chat, by_id = own, False
            else:
                chat = held or handle
        row = self._rows.get(chat)
        if by_id and state in ENDED:
            self._poke.set()
            if row is None:  # its lines under that name are over; one under another stands
                self._early[chat] = [line for line in self._early.pop(chat, []) if line[1] != name]
            elif self._held_as.get(chat, name) == name:  # held under another name since: this line is outdated
                self._watch.pop(chat, None)
                self._said[chat] = time.monotonic()  # a listing begun before this line is older
            return
        if row is None:
            if state in ENDED:  # the listing told its end first
                self._early.pop(chat, None)
            else:
                self._early.setdefault(chat, []).append((word, name, state, fields))
                self._poke.set()
            return
        self._said[chat] = time.monotonic()
        if state in ENDED:
            self._watch.pop(chat, None)
        else:
            self._watch[chat] = state
        self._held_as[chat] = name
        standing = chat in self._unseen and state in ("quiet", "error", "blocked")
        self._unseen.discard(chat)
        if chat in self._herd and state not in ENDED and (self._heard[chat], state) not in BESIDE_HERDR:
            return
        self._prompted.pop(chat, None)
        before, rested = self._heard[chat], word == "IDLE" and state == "idle"
        started = turn_started(fields.get("turn_started_at"))
        if state == before and not rested:
            if state == "working" and started is not None and row["since"] != started:
                self._show(chat, state, started)
            return
        idle = fields.get("idle_seconds")
        if state == "working":
            since = started
        elif idle is not None:
            since = self._clock() - float(idle)
        else:  # a change it saw happen is its own time; a chat merely seen is not
            since = None if word == "SEEN" or state in ENDED else self._clock()
        ended = since if since is not None else self._clock()
        began = row["since"] if row["since"] is not None else self._seen.get(chat)
        seconds = None if began is None else max(0.0, ended - began)
        if state != before:
            self._seen[chat] = ended
        self._heard[chat] = state
        self._show(chat, state, since)
        if rested:  # the watcher says IDLE only of a turn that ended, however short
            self._spawn(self._answer(chat, seconds))
        elif not standing:
            self._moved(chat, before, state, seconds, fields.get("error"))

    # -- Herdr's side ------------------------------------------------------------------------------

    def herded(self, machine: str, agents: list[dict[str, Any]]) -> None:
        """A full reading of the machine's Herdr (herdr.py)."""
        self._herds[machine] = agents
        self._gather(machine)

    def unherded(self, machine: str) -> None:
        """Herdr is out of reach: the watcher and the listing hold the machine's chats."""
        self._herds.pop(machine, None)
        self._gather(machine)

    def _gather(self, machine: str) -> None:
        """Every chat of the machine under its agent, or let go by Herdr."""
        held = self._matched(machine)
        for chat in [chat for chat in self._herd if chat not in held and chat.partition(":")[0] == machine]:
            del self._herd[chat]
            self._unseen.discard(chat)
            self._said[chat] = time.monotonic()  # a listing begun before this is older
            if self._rows[chat].pop("seen", None) is not None:
                self.journal.append("fleet.change", chat=chat, row=dict(self._rows[chat]), changed=["seen"])
        for chat, agent in held.items():
            self._herded(chat, agent)

    def _matched(self, machine: str) -> dict[str, dict[str, Any]]:
        """chat -> its agent: by the conversation's id, else by a name only one chat and one agent there carry. One the
        watcher or the listing says has ended is the listing's until it lists it live again."""
        rows = {chat: row for chat, row in self._rows.items() if row["machine"] == machine and self._heard[chat] not in ENDED}
        by_id = {session: chat for chat in rows if (session := self._sessions.get(chat) or (rows[chat].get("key") or "").partition(":")[2])}
        agents = [agent for agent in self._herds.get(machine, ()) if agent["status"] in HERD_STATES]
        held: dict[str, dict[str, Any]] = {}
        for agent in agents:
            if agent["session"] in by_id:
                held.setdefault(by_id[agent["session"]], agent)
        rest = [agent for agent in agents if agent["session"] not in by_id]
        for name, count in Counter(agent["name"] for agent in rest).items():
            named = [chat for chat, row in rows.items() if chat not in held and row["name"] == name and not row.get("nameless") and not unnamed(chat)]
            if count == 1 and len(named) == 1:
                held[named[0]] = next(agent for agent in rest if agent["name"] == name)
        return held

    def _herded(self, chat: str, agent: dict[str, Any]) -> None:
        row, state, seen = self._rows[chat], HERD_STATES[agent["status"]], agent["status"] != "done"
        last, before, counted = self._herd.get(chat), self._heard[chat], self._completed.get(chat)
        self._herd[chat] = state
        if agent["completion"] is not None:
            self._completed[chat] = agent["completion"]
        changed = ["seen"] if row.get("seen") != seen else []
        row["seen"] = seen
        # What the watcher said beside Herdr stands until Herdr's own word changes.
        moved = state != before and last != state and not (last is None and (before, state) in {("quiet", "working"), ("error", "idle")})
        now, began = self._clock(), row["since"] if row["since"] is not None else self._seen.get(chat)
        lasted = None if began is None else max(0.0, now - began)
        if moved:
            self._said[chat] = time.monotonic()
            self._prompted.pop(chat, None)
            self._seen[chat], self._heard[chat] = now, state
            if row["state"] != state:
                changed.insert(0, "state")
            # a change seen happen is its own time; a chat merely found so is pfm's to date
            row.update(state=state, since=None if last is None else now)
            if state == "working" or last is None:
                self._refill(chat)
        if changed:
            self.journal.append("fleet.change", chat=chat, row=dict(row), changed=changed)
        if moved:
            stood = chat in self._unseen and state == "blocked"  # so before the engine
            told = state == "idle" and counted is not None and self._completed[chat] == counted  # the end told before Herdr was lost
            if last is not None or not (stood or told):
                self._moved(chat, before, state, lasted, None)
        elif state == before == "idle" and counted is not None and self._completed[chat] > counted:
            self._ends[chat] = self._spawn(self._answer(chat, lasted, guessed=True, after=self._ends.get(chat)))  # a turn begun and ended between two readings

    def _show(self, chat: str, state: str, since: float | None) -> None:
        row = self._rows[chat]
        changed = ["state"] if row["state"] != state else ["since"] if state == "working" and row["since"] != since else []
        row.update(state=state, since=since)
        if changed:
            self.journal.append("fleet.change", chat=chat, row=dict(row), changed=changed)

    def unheard(self) -> None:
        """The watcher is gone: the listing holds every chat until it is back."""
        self._listening = False
        self._watch.clear()
        self._held_as.clear()
        self._early.clear()
        self._disputes.clear()
        self._poke.set()

    def _compare(self, listed: list[dict[str, Any]]) -> None:
        now, found = time.monotonic(), {}
        for chat in listed if self._listening else ():
            said, state = self._watch.get(chat["id"]), chat["state"]
            unheard = said is None and chat.get("nameless")  # the watcher has not named it: nothing to disagree with
            if unnamed(chat["id"]) or unheard or chat["machine"] != self.machine or state not in SEEN_STATES or said == state or (said, state) == ("quiet", "working"):
                continue
            dispute, since = self._disputes.get(chat["id"], (None, now))
            found[chat["id"]] = ((chat["id"], said, state), since if dispute == (chat["id"], said, state) else now)
        self._disputes = found

    def disputed(self, seconds: float, known: set[tuple]) -> tuple | None:
        """(chat, the watcher's state, the listing's) of a disagreement `seconds` old and not `known`: the watcher hangs."""
        now = time.monotonic()
        return next((dispute for dispute, since in self._disputes.values() if now - since >= seconds and dispute not in known), None)

    def _on_event(self, event: dict[str, Any]) -> None:
        if event["kind"] == "chat.renamed":
            self._renamed.add(event["chat"])
            self._new_id.pop(event["now"], None)  # a name taken again leads nowhere else
            self._new_id[event["chat"]] = event["now"]

    def current(self, chat: str) -> str:
        """The id a chat has now: a read begun before its new name ends under it."""
        while chat not in self._rows and chat in self._new_id:
            chat = self._new_id[chat]
        return chat

    def _spawn(self, coroutine: Any) -> asyncio.Task:
        task = asyncio.ensure_future(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _refill(self, chat: str) -> None:
        self._unread.pop(chat, None)
        if unnamed(chat):  # pfm has no handle to read it by
            return
        self._filling.add(chat)
        self._spawn(self._fill(chat))

    async def _status(self, chat: str) -> dict[str, Any]:
        """{} when it cannot be read.
        shortcut: such a chat keeps engine and model null; upgrade to an error event if that proves common"""
        async with self._reads:
            try:
                return await self.chats.status(chat)
            except ChatError as error:
                log.warning("the status of %s could not be read: %s", chat, error)
                return {}

    async def _fill(self, chat: str, status: dict[str, Any] | None = None) -> None:
        """The chat's status on its row: engine, model, the size of its transcript when it is on this machine, and
        `since`: the start of a working chat's turn, else its last answer (`idle_seconds`); null when pfm says neither.
        A status that could not be read is tried again after READ_AGAIN."""
        try:
            status = await self._status(chat) if status is None else status
        finally:
            self._filling.discard(chat)
        row = self._rows.get(chat)
        if row is None:
            return
        if not status:
            self._unread[chat] = self._clock()
            return
        self._unread.pop(chat, None)
        if isinstance(status.get("session_id"), str):
            self._sessions[chat] = status["session_id"]
        if isinstance(status.get("last"), str):
            self._last[chat] = status["last"]
        self._gather(row["machine"])  # its conversation's id is known now
        try:
            local = row["machine"] == await self.chats.here()
        except ChatError as error:
            log.warning("this machine's name could not be read, so no transcript size is taken: %s", error)
            local = False
        fields = {"engine": status.get("engine"), "model": status.get("model"), "work": self.chats.work(status) if local else None}
        idle = status.get("idle_seconds")
        if row["state"] == "working":
            started = turn_started(status.get("turn_started_at"))
            if started is not None:
                fields["since"] = started
        elif row["state"] != "blocked" and isinstance(idle, (int, float)) and (idle or row["state"] not in ENDED):  # of a dead chat, pfm's 0 means it does not know
            fields["since"] = self._clock() - idle
        changed = [field for field, value in fields.items() if row[field] != value]
        if changed:
            row.update(fields)
            self.journal.append("fleet.change", chat=chat, row=dict(row), changed=changed)

    async def _answer(self, chat: str, seconds: float | None, guessed: bool = False, after: asyncio.Task | None = None) -> None:
        """A turn ended: its answer, or the question it left standing; nothing when he stopped it himself, nor when a
        turn `guessed` from its prompt or Herdr's count left the transcript's end as it was. It waits for the telling of the
        turn before (`after`), so that one answer is not told twice."""
        if unnamed(chat):  # pfm has no handle to read it by
            return
        if after:
            await asyncio.wait({after})
        for again in range(ASKS):
            chat = self.current(chat)
            if again:
                await asyncio.sleep(ASK_AGAIN)
                chat = self.current(chat)
                if self._heard.get(chat) not in RESTED:
                    return  # it went on: the end of that turn is told
            status = await self._status(chat)
            if chat in self._herd and status.get("state") == "error":  # Herdr knows an errored turn only as an ended one
                if self._heard[chat] in RESTED:
                    self._heard[chat] = "error"
                    self._show(chat, "error", self._rows[chat]["since"])
                    self._halted(chat, "error", str(status.get("error") or ""))
                how, text = "error", ""  # told
                break
            if chat in self._herd and self._heard[chat] in AT_WORK:  # it went on at once, a rest too short for the watcher's samples: its next end is told
                return
            how, text = self.chats.asks(status)
            if guessed and status and status.get("last") == self._last.get(chat):
                return
            if how == "finished":
                try:
                    async with self._reads:
                        text = await self.chats.last(chat)
                    faults.over(self.journal, "fleet", unread(chat))
                except Unanswered:  # nothing failed: its transcript may lag
                    how = "unread"
                    continue
                except ChatError as error:
                    faults.say(self.journal, "fleet", unread(chat), f"The answer of {chat} could not be read: {error}")
                    self._halted(chat, "unread", "")
                    return
            if how not in ("open", "unwritten"):
                break
            asked = await self._dialog(chat)
            if asked is not None:
                how, text = "waits", asked or text
                break
        chat = self.current(chat)
        if how == "unread":
            self._halted(chat, "unread", "")
        elif how in ("waits", "open"):
            if self._heard.get(chat) in RESTED:
                # shortcut: a dialog he dismisses leaves the row blocked until the chat's next turn; upgrade when pfm reports dialogs
                if chat not in self._herd:  # there the row says what his terminal says; the voice tells him of the question all the same
                    self._show(chat, "blocked", self._clock())
                self._halted(chat, "waits", text)
        elif how == "finished":
            self.journal.append(
                "chat.answered",
                chat=chat,
                head=text[:HEAD],
                chars=len(text),
                seconds=None if seconds is None else round(seconds, 1),
                watched=self.ledger.watched(chat),
            )
        await self._fill(chat, status)  # its work has grown

    async def _dialog(self, chat: str) -> str | None:
        async with self._reads:
            try:
                return await self.chats.dialog(chat)
            except ChatError as error:
                log.warning("the screen of %s could not be read: %s", chat, error)
                return None

    async def _blocked(self, chat: str) -> None:
        how, text = self.chats.asks(await self._status(chat))
        if how != "waits":
            text = await self._dialog(self.current(chat)) or text
        chat = self.current(chat)
        if self._heard.get(chat) == "blocked":  # else he has let it go on meanwhile
            self._halted(chat, "waits", text)

    async def _ended(self, chat: str, before: str) -> None:
        """A chat that is gone was renamed when its session runs on under another name; else, at work, it died."""
        session = self._sessions.pop(chat, None)
        if session:
            try:
                await self.refresh()  # the new name is listed at once
            except ChatError:
                pass  # refresh says it once it lasts
            while self._filling:  # each ends with its status read or timed out
                await asyncio.sleep(0.05)
            if chat in self._renamed:
                return
            now = next((other for other, held in self._sessions.items() if held == session and other != chat and other in self._rows and self._heard[other] not in ENDED), None)
            if now:
                self.journal.append("chat.renamed", chat=chat, now=now)
                return
        if before in ("working", "quiet") and chat not in self._renamed and not unnamed(chat):  # one that waited on him was closed under his eyes
            self._halted(chat, "died", "")

    async def run(self) -> None:
        seconds = float(os.environ.get("CITADEL_FLEET_SECONDS", "3"))
        beside = [asyncio.ensure_future(self._watch_db()), asyncio.ensure_future(self._watcher.run())]
        try:
            while True:
                self._poke.clear()
                try:
                    await self.refresh()
                    faults.over(self.journal, "fleet", WATCH_TROUBLE)
                except ChatError:
                    pass  # refresh says it once it lasts
                except Exception as error:  # the watcher outlives any one listing's surprise
                    log.exception("fleet listing failed")
                    faults.say(self.journal, "fleet", WATCH_TROUBLE, f"The fleet watcher failed: {error}")
                await self._herdsmen_kept()
                try:
                    await asyncio.wait_for(self._poke.wait(), seconds)
                except asyncio.TimeoutError:
                    pass
        finally:
            beside += self._herdsmen.values()
            for task in beside:
                task.cancel()
            await asyncio.gather(*beside, return_exceptions=True)  # pfm's watcher is gone when this returns

    async def _herdsmen_kept(self) -> None:
        """One reader of Herdr for each machine with chats, which one that cannot be listed keeps; ended when they are gone."""
        try:
            await self.chats.here()  # which machine is this one decides how each is reached
        except ChatError:
            return  # told by the watcher, which needs the name too
        machines = {row["machine"] for row in self._rows.values()}
        for machine in machines - set(self._herdsmen):
            self._herdsmen[machine] = asyncio.ensure_future(Herdsman(self.chats, self, machine).run())
        for machine in set(self._herdsmen) - machines:
            task = self._herdsmen.pop(machine)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.unherded(machine)

    async def _watch_db(self) -> None:
        """A change of crosschat's database (its data_version, never a table) means a chat moved: list at once."""
        path = crosschat_db()
        if not path.exists():
            return
        told = False
        while True:
            try:
                with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)) as connection:
                    version = connection.execute("PRAGMA data_version").fetchone()[0]
                    told = False
                    faults.over(self.journal, "fleet", LATE_TROUBLE)
                    while True:
                        await asyncio.sleep(DB_POLL)
                        now = connection.execute("PRAGMA data_version").fetchone()[0]
                        if now != version:
                            version = now
                            self._poke.set()
            except sqlite3.Error as error:
                if not told:  # once, not at every try
                    told = True
                    faults.say(self.journal, "fleet", LATE_TROUBLE, f"crosschat's database could not be watched: {error}")
            await asyncio.sleep(DB_AGAIN)
