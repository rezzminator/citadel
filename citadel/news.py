"""News of the fleet for the voice: every change it takes in silently, and the few it says by itself.

- News.on: a journal event becomes news. Finished, waiting on him, quiet, failed or died → aloud; every other change → silent.
- News.back: what he missed while no call heard it, as one summary; News.catch_up: the silent changes he missed.
- The level he chose (`news.level`: all, needs, none; for every chat or one) and what he missed live in {state}/news.json.

Changes close together travel as one line, at the next pause. A chat he asked to hear once (`watch`) is told by the engine,
so its answer is no news here.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

from loguru import logger

from citadel import keyboard

GATHER = 3.0  # seconds changes are gathered into one line
PAUSE = 1.5  # seconds neither side has spoken
LOOK = 0.25
VOICE_WAIT = 8.0  # seconds the voice may take to begin saying what it was told
GIST = 240  # characters of an answer or a question
GISTS = 3  # more finished chats than this are told by name alone
AWAY_GISTS = 2
NAMED = 8
SILENT = "[citadel] Silent: "
SAY = "News: "
LEVELS = {"all": "all its news aloud", "needs": "aloud only when it needs him", "none": "nothing aloud"}
LIFT = 'his "tell me everything" is the news tool with level all'
SAID = {"waits": "waits on him", "quiet": "went quiet mid-work", "error": "stopped on an error", "died": "died mid-work", "unread": "finished, its answer could not be read"}
DONE = ("finished", "unread")


def _name(chat: str) -> str:
    return chat.partition(":")[2]


def _gist(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= GIST else line[: GIST - 1] + "…"


def _said(chat: str, how: str, text: str) -> str:
    return f"{_name(chat)} {SAID.get(how, how)}" + (f": {_gist(text)}" if text else "")


def line(items: dict[str, dict[str, str]], gists: int) -> str:
    """One line for what several chats did; past `gists` finished chats, those are names only."""
    done = {chat: item for chat, item in items.items() if item["how"] == "finished"}
    parts = []
    if len(done) > gists:
        names = [_name(chat) for chat in done]
        more = f" and {len(names) - NAMED} more" if len(names) > NAMED else ""
        parts.append(f"{', '.join(names[:NAMED])}{more} finished")
        items = {chat: item for chat, item in items.items() if chat not in done}
    return "; ".join([_said(chat, item["how"], item["text"]) for chat, item in items.items()] + parts)


class News:
    """`engine` holds call (the open one or None), journal, ledger and fleet."""

    def __init__(self, engine: Any, path: Path):
        self.engine, self.path = engine, Path(path)
        try:
            kept = json.loads(self.path.read_text(encoding="utf-8"))
            self.level: str = kept["level"]
            self.chats: dict[str, str] = dict(kept["chats"])
            self.away: dict[str, dict[str, str]] = dict(kept["away"])
        except FileNotFoundError:
            self.level, self.chats, self.away = "all", {}, {}
        except (OSError, ValueError, KeyError, TypeError) as error:  # a torn file is no fresh start: say so
            raise RuntimeError(f"the news settings cannot be read ({self.path}): {error}") from error
        self.silent: dict[str, str] = {}  # chat → its newest state, not yet taken in by the voice
        self.loud: dict[str, dict[str, str]] = {}  # chat → {how, text}, not yet said
        self._delivery: asyncio.Task | None = None
        self._limits_told: str | None = None  # the call that knows the levels he set before it

    # -- events in -----------------------------------------------------------------------------------

    def on(self, event: dict[str, Any]) -> None:
        kind = event["kind"]
        if kind == "fleet.change":
            self._changed(event)
        elif kind == "chat.answered":
            self.silent.pop(event["chat"], None)
            if not event["watched"]:
                self._add(event["chat"], "finished", event["head"], self._level_of(event["chat"]) == "all")
        elif kind == "chat.halted":
            self.silent.pop(event["chat"], None)
            level = self._level_of(event["chat"])
            asked = self.engine.ledger.watched(event["chat"])  # "tell me when this one answers" is owed the reason it does not
            self._add(event["chat"], event["how"], event["text"], asked or level == "all" or (level == "needs" and event["how"] not in DONE))
        elif kind == "chat.renamed":
            old, now = event["chat"], event["now"]
            for held in (self.chats, self.away, self.loud):
                if old in held:
                    held[now] = held.pop(old)
            self.silent.pop(old, None)
            self.silent[now] = f"{_name(old)} is now called {_name(now)}"
            self._save()
        elif kind == "news.level":
            return self._level_set(event["level"], event["chat"])
        else:
            return
        if (self.silent or self.loud) and (self._delivery is None or self._delivery.done()):
            self._delivery = asyncio.ensure_future(self._deliver())

    def _changed(self, event: dict[str, Any]) -> None:
        chat, row = event["chat"], event["row"]
        if row is None:
            self.silent[chat] = f"{_name(chat)} closed"
            self._settled(chat)
        elif "new" in event["changed"] or "state" in event["changed"]:
            new = "new chat " if "new" in event["changed"] else ""
            self.silent[chat] = f"{new}{row['name']} · {row['machine']} · {row['state']}"
            if row["state"] in ("working", "dead", "lost"):
                self._settled(chat)

    def _settled(self, chat: str) -> None:
        """The chat went on, or is gone: what it waited for is over."""
        for held in (self.loud, self.away):
            if chat in held and held[chat]["how"] not in (*DONE, "died"):
                del held[chat]
                self._save()

    def _add(self, chat: str, how: str, text: str, aloud: bool) -> None:
        if aloud:
            self.loud[chat] = {"how": how, "text": text}
        else:
            self.silent[chat] = _said(chat, how, text)

    def _level_of(self, chat: str) -> str:
        return self.chats.get(chat, self.level)

    def _level_set(self, level: str, chat: str | None) -> None:
        if chat:
            self.chats[chat] = level
        else:
            self.level = level
            if level == "all":
                self.chats.clear()
        self._save()

    # -- to the voice ----------------------------------------------------------------------------------

    async def _deliver(self) -> None:
        """Hands over what gathered, at a pause; with no call to hear it, what is for his ears waits for his return."""
        try:
            await asyncio.sleep(GATHER)
            while self.silent or self.loud:
                call = self.engine.call
                if self.loud and (call is None or call.closed or call.quiet):
                    self.away.update(self.loud)
                    self.loud.clear()
                    self._save()
                if call is None or call.closed:
                    return  # the silent changes stay, one a chat, for the next call
                if not self._pause(call):
                    await asyncio.sleep(LOOK)
                    continue
                if self.loud:
                    await self._own_chat()
                if self.engine.call is not call or not self._pause(call):
                    continue
                if not await self.catch_up(call):
                    return  # the session takes nothing now: the next change tries again
                if self.loud and not call.quiet:
                    text = SAY + line(self.loud, GISTS)
                    self.loud.clear()
                    await call.tell(text, touch=False)
                    self.engine.journal.append("news", call=call.id, text=text, aloud=True)
                    since = time.monotonic()
                    while not call.voice_on and not call.closed and time.monotonic() - since < VOICE_WAIT:
                        await asyncio.sleep(LOOK)
        except Exception:
            logger.exception("news could not be handed to the voice")
            self.engine.journal.append("error", where="voice", text="News of the chats could not be handed to the voice; see the engine's log.")

    @staticmethod
    def _pause(call: Any) -> bool:
        return not (call.voice_on or call.user_on or call.running or call.owes) and time.time() - call.spoke >= PAUSE

    async def _own_chat(self) -> None:
        """What the chat he types in himself did is no news to him."""
        name = await asyncio.to_thread(keyboard.chat_at)
        for chat in [chat for chat in self.loud if name and chat == f"{self.engine.fleet.machine}:{name}"]:
            item = self.loud.pop(chat)
            self._add(chat, item["how"], item["text"], aloud=False)

    async def catch_up(self, call: Any) -> bool:
        """The silent changes given to the open session, which answers nothing to them; whether it took them."""
        limits = self._limits() if self._limits_told != call.id else ""
        if not self.silent and not limits:
            return True
        given = dict(self.silent)
        text = SILENT + "; ".join([*([limits] if limits else []), *given.values()])
        if not await call.adapter.inform(call.llm, text):
            return False
        self._limits_told = call.id
        for chat, said in given.items():
            if self.silent.get(chat) == said:  # one that changed meanwhile goes with the next line
                del self.silent[chat]
        self.engine.journal.append("news", call=call.id, text=text, aloud=False)
        return True

    def _limits(self) -> str:
        """The levels he set, for a call that did not hear him set them; empty when he hears everything."""
        if self.level == "all" and not self.chats:
            return ""
        return ", ".join([f"every chat: {LEVELS[self.level]}", *(f"{_name(chat)}: {LEVELS[level]}" for chat, level in self.chats.items()), LIFT])

    def back(self) -> str | None:
        """What he missed, as one summary, handed over once."""
        if not self.away:
            return None
        text = line(self.away, AWAY_GISTS)
        self.away.clear()
        self._save()
        return text

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
            json.dump({"level": self.level, "chats": self.chats, "away": self.away}, file, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)
