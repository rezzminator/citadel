"""What the voice says to the owner by itself, all through one queue: what chats tell him, and the news of the fleet.

- Told: the store, one file per message under {state}/told/. A sender only adds files (`keep`), with or without an
  engine running; the engine alone changes them after.
- Teller: the queue. At an idle moment it hands the open call one thing and waits until the voice has said it: a chat's own
  message first, then the chats that wait on him, then the rest of the news (news.py says what is due) in one line. The first
  line after he was away is one summary of everything. What the voice did not say to him stays, and is handed over again.
- Refused: a message that is not kept, with the reason.
- quoted: a chat's words between marks they cannot close.
- answer, sentence: what `citadel tell` prints, as an object {"id", "state", "why"?} and in words.

A message's `state` on disk: kept, handed (given to the voice), begun (the voice is saying it), spoken.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

from loguru import logger

from citadel.chats import called, unided

TEXT_MAX = 1500  # characters: more is no spoken message
SENDER_MAX = 60
TICK = 0.5  # seconds between looks for something new and an idle moment
PAUSE = 1.5  # seconds of silence before anything is handed over
HANDED_WAIT = 30  # seconds the voice has to begin what it was handed
CUT_EARLY = 2.0  # an interruption this soon after the voice began means he did not hear it
TRIES = 3  # hand-overs in one call before it waits for the next call
OLD = 60  # seconds a message waited before its age is told
KEEP_DAYS = 7  # how long a spoken message can still be asked about
AWAY = "Held for him until now: "
SAY = "News: "


class Refused(Exception):
    """The message is not kept; the text says why."""


def answer(message_id: str | None, state: str, why: str | None = None) -> dict[str, Any]:
    return {"id": message_id, "state": state, **({"why": why} if why else {})}


def sentence(found: dict[str, Any]) -> str:
    """The same answer in words, for a model or a person."""
    why = found.get("why")
    return {
        "spoken": "He was told it" + (f" ({why})." if why else "."),
        "next": f"Kept as {found['id']}: a call is open, and it is said at the next pause.",
        "waiting": f"Kept as {found['id']}, not said yet: {why}. It is said at the next chance; do not send it again.",
        "refused": f"Not kept: {why}.",
    }[found["state"]]


class Told:
    def __init__(self, state: Path):
        self.dir = Path(state) / "told"
        self.unread: set[str] = set()  # files that cannot be read, each named in the log once

    def keep(self, text: str, sender: str, session: str | None = None) -> str:
        """Writes the message down and returns its id; one still waiting with the same words from the same sender is
        that message. Raises Refused."""
        text = text.strip()
        if not text:
            raise Refused("there is nothing to say: the text is empty")
        if len(text) > TEXT_MAX:
            raise Refused(f"too long to be said aloud ({len(text)} characters, at most {TEXT_MAX}): send one or two spoken sentences")
        sender = re.sub(r"[<>\s]+", " ", unided(sender)).strip()[:SENDER_MAX] or "a chat"
        for one in self.all():
            if (one["sender"], one["text"]) == (sender, text) and one["state"] != "spoken":
                return one["id"]
        message = {"id": f"t_{secrets.token_hex(4)}", "t": time.time(), "sender": sender, "session": session, "text": text, "state": "kept", "why": None, "answered": False}
        try:
            self.save(message)
        except OSError as error:
            raise Refused(f"it could not be written down: {error}") from error
        return message["id"]

    def save(self, message: dict[str, Any]) -> None:
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.dir / f"{message['id']}.json"
        tmp = path.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
            json.dump(message, file, ensure_ascii=False)
        os.replace(tmp, path)

    def get(self, message_id: str) -> dict[str, Any] | None:
        if not re.fullmatch(r"t_[0-9a-f]+", message_id):
            return None
        try:
            return json.loads((self.dir / f"{message_id}.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None

    def all(self) -> list[dict[str, Any]]:
        """Every message on disk, oldest first."""
        found = []
        for path in self.dir.glob("t_*.json"):
            try:
                found.append(json.loads(path.read_text(encoding="utf-8")))
            except FileNotFoundError:  # pruned meanwhile
                continue
            except ValueError as error:
                if path.stem not in self.unread:  # once: the queue looks twice a second
                    self.unread.add(path.stem)
                    logger.error(f"a chat's message cannot be read ({path}): {error}")
        return sorted(found, key=lambda one: (one["t"], one["id"]))

    def prune(self) -> None:
        for one in self.all():
            if one["state"] == "spoken" and time.time() - one["t"] > KEEP_DAYS * 86400:
                (self.dir / f"{one['id']}.json").unlink(missing_ok=True)


def quoted(text: str) -> str:
    """A chat's words between marks its own text cannot close: voice.md says what the marks mean."""
    return "<<<" + re.sub(r"<{3,}|>{3,}", "…", text) + ">>>"


def handed_words(message: dict[str, Any]) -> str:
    """What the voice is given of a chat's message: who speaks, then its words."""
    from citadel.ledger import ago

    age = time.time() - message["t"]
    late = f", sent {ago(age)} ago" if age > OLD else ""
    said = quoted(f"\n{message['text']}\n")
    return f'The chat "{message["sender"]}" has this to tell him{late}. Say it now in a sentence or two, opening with who speaks.\n{said}'


class Teller:
    """`engine` holds journal, lanes, news, call and state. What the voice holds (`now`) is a message, or a line of news
    ({"id": None, "text", "said" (the text without its opening), "lane", "lines", "items", "late", "names"}), whose parts stay on disk until the voice begins it."""

    def __init__(self, engine: Any):
        self.engine, self.store = engine, Told(engine.state)
        self.waiting: dict[str, dict[str, Any]] = {}  # id → message not yet spoken
        self.now: dict[str, Any] | None = None
        self._seen: set[str] = set()  # ids taken in, spoken ones too
        self._call: Any = None  # the call `now` was handed to, and its id then: a call that changes lanes changes ids
        self._call_id = ""
        self._handed = self._begun = 0.0
        self._cut: str | None = None  # when his interruption cut the voice off: early or late
        self._he_spoke = False
        self._words: dict[int, str] = {}
        self._tries: dict[tuple[str, str], int] = {}  # (message or line, call) → hand-overs
        self._told: set[str] = set()  # the chats that told him something since their last answer

    # -- the engine's life ----------------------------------------------------------------------------

    def start(self) -> None:
        self.store.prune()
        for one in self.store.all():
            if "lane" in one and not one.get("answered", True):  # no lane: not taken in yet, take_in judges it; its chat has not finished since: that answer stays unannounced over a restart
                self._told.add(one["sender"])
            if one["state"] == "begun":  # the engine died while the voice was saying it: said once, never again
                self._set(one, "spoken", "the call ended while it was being said")
            elif one["state"] == "handed":
                self._set(one, "kept")
        self.take_in()
        self._unsubscribe = self.engine.journal.subscribe(self._on)
        self._task = asyncio.ensure_future(self._run())

    async def stop(self) -> None:
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)
        self._unsubscribe()

    async def _run(self) -> None:
        while True:
            try:
                await self.step()
            except Exception:  # one bad look must not end the loop: what waits stays on disk
                logger.exception("the voice could not be handed what waits for him")
            await asyncio.sleep(TICK)

    # -- taking in and answering ------------------------------------------------------------------------

    def take_in(self, ended: str | None = None) -> None:
        """The files no look has met yet: each is put on record once and queued with the lane that instructed its chat.
        `ended`: the chat whose answer is being judged now, which its new message belongs to."""
        from citadel.lanes import sent_from

        if {path.stem for path in self.store.dir.glob("t_*.json")} <= self._seen | self.store.unread:
            return
        for one in self.store.all():
            if one["id"] in self._seen:
                continue
            self._seen.add(one["id"])
            if one["state"] == "spoken":
                continue
            self.waiting[one["id"]] = one
            if "lane" not in one:
                one["lane"] = sent_from(self.engine.journal, one["sender"])
                one["answered"] = one["sender"] != ended and self.engine.news.told(one["sender"])
                self.store.save(one)
                self.engine.journal.append("chat.told", sender=one["sender"], text=one["text"])
                if not one["answered"]:
                    self._told.add(one["sender"])

    def view(self, message_id: str) -> dict[str, Any] | None:
        """The message's state as `citadel tell --json` prints it, or None for an id not on disk."""
        self.take_in()
        one = self.waiting.get(message_id)
        if one is None:
            one = self.store.get(message_id)
            return one and answer(message_id, "spoken", one["why"])
        why = None if one is self.now else self._held(one)
        return answer(message_id, "waiting", why) if why else answer(message_id, "next")

    def told_since_answer(self, chat: str) -> bool:
        """Whether the chat called `chat` told him something since its last answer; asked once per answer."""
        self.take_in(ended=chat)
        if chat not in self._told:
            return False
        self._told.discard(chat)
        for one in self.store.all():
            if one["sender"] == chat and not one.get("answered", True):
                one = self.waiting.get(one["id"], one)
                one["answered"] = True
                self.store.save(one)
        return True

    def _held(self, one: dict[str, Any]) -> str | None:
        """Why the message waits for more than the next pause, in plain words."""
        call, lanes = self.engine.call, self.engine.lanes
        if lanes.muted:  # a line typed meanwhile opens a call he does not hear
            return "muted"
        if not call or call.closed:
            return "no call is open"
        if call.quiet:
            return "he asked for silence"
        if one["lane"] not in (None, call.lane) and one["lane"] in {lane["id"] for lane in lanes.lanes}:
            return "he is on another tab"
        if self._tries.get((one["id"], call.id), 0) >= TRIES:
            return "the voice did not say it on this call"
        return None

    # -- handing over -------------------------------------------------------------------------------------

    async def step(self) -> None:
        self.take_in()
        call, news = self.engine.call, self.engine.news
        if self.now:
            if not self._begun and (self._call is not call or call.closed or call.quiet or time.monotonic() - self._handed > HANDED_WAIT):
                self._back()
            return
        news.put_away(call)
        if not self._free(call):
            return
        due = call.returned or news.due()
        if due:
            if not await news.catch_up(call):
                return  # the session takes nothing now
            if call.hears:
                await news.own_chat()
            if not self._free(call):
                return
        one = next((one for one in self.waiting.values() if self._held(one) is None), None) or self._line(call, due)
        if one is None:
            call.returned = False
            return
        key = (one["id"] or one["said"], call.id)
        self._call, self._handed, self._begun = call, time.monotonic(), 0.0
        self._cut, self._he_spoke, self._words, self._call_id = None, False, {}, call.id
        self._tries[key] = self._tries.get(key, 0) + 1
        self.now = one
        self._set(one, "handed")
        if one["id"]:
            await call.pass_on(handed_words(one))
        else:
            self.engine.journal.append("news", call=call.id, text=one["text"], aloud=True)
            await call.pass_on(one["text"])

    def _free(self, call: Any) -> bool:
        return call is not None and self.engine.call is call and call.idle(PAUSE)

    def _line(self, call: Any, due: bool) -> dict[str, Any] | None:
        """The news to say next on `call`: the lane's own, and, where he hears the call, the fleet's."""
        news, lanes = self.engine.news, self.engine.lanes
        if lanes.muted:
            return None
        lines, late = lanes.waiting(call.lane), call.returned
        items = {**news.away, **(news.loud if due else {})} if call.hears else {}
        late = late or any(chat in news.away for chat in items)
        waits = {chat: item for chat, item in items.items() if item["how"] == "waits"}
        if waits and not late:
            lines, items = [], waits
        if not (lines or items):
            return None
        said = news.line(items, lines, late)
        if self._tries.get((said, call.id), 0) >= TRIES:
            return None
        names = [called(chat) for chat in items] + [line.partition(" answered: ")[0] for line in lines if " answered: " in line]
        return {"id": None, "text": (AWAY if late else SAY) + said, "said": said, "lane": call.lane, "lines": lines, "items": items, "late": late, "names": names}

    def _on(self, event: dict[str, Any]) -> None:
        """What the call's events say of what the voice holds."""
        one = self.now
        if one is None or event.get("call") != self._call_id:
            return
        kind = event["kind"]
        if kind == "voice.words":
            self._words[event["turn"]] = event["text"]
        elif kind in ("user.words", "user.typed") and not self._begun and event.get("add", event["text"]):
            self._he_spoke = True
        elif kind == "interrupt" and self._begun:
            self._cut = "early" if time.monotonic() - self._begun < CUT_EARLY else "late"
        elif kind == "voice.speaking" and event["on"] and not self._begun:
            self._begun = time.monotonic()
            self._set(one, "begun")
        elif kind == "voice.speaking" and not event["on"] and self._begun:
            if self._cut == "early" or (self._he_spoke and not self._names(one)):  # not heard, or that turn answered him instead
                self._back()
            else:
                self._done("he cut it short" if self._cut else None)
        elif kind == "call.end":
            self._done("the call ended while it was being said") if self._begun else self._back()

    def _names(self, one: dict[str, Any]) -> bool:
        """Whether the voice's words since the hand-over name the sender, or a chat of the news; news of no chat cannot be told from an answer."""
        said = " ".join(self._words.values()).lower()
        names = [one["sender"]] if one["id"] else one["names"]
        return not names or any(all(word in said for word in re.findall(r"\w+", name.lower())) for name in names)

    def _set(self, one: dict[str, Any], state: str, why: str | None = None) -> None:
        was, one["state"], one["why"] = one.get("state"), state, why
        if one["id"]:
            self.store.save(one)
        elif state == "begun":  # off the disk as the voice begins: an engine that dies now does not say it again
            self._call.returned = False
            self.engine.news.said(one["items"])
            self.engine.lanes.said(one["lane"], one["lines"])
        elif state == "kept" and was == "begun":  # he did not hear it
            self.engine.news.unsaid(one["items"], one["late"])
            for line in one["lines"]:
                self.engine.lanes.wait(one["lane"], line)

    def _back(self) -> None:
        one, self.now = self.now, None
        self._set(one, "kept")

    def _done(self, why: str | None = None) -> None:
        one, self.now = self.now, None
        self.waiting.pop(one["id"], None)
        self._set(one, "spoken", why)
