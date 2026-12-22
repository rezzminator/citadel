"""News of the fleet for the voice: every change it takes in silently, and the few it says by itself.

- News.on: a journal event becomes news. Finished, waiting on him, quiet, failed or died → aloud; every other change → silent.
  The answer of a chat he asked to hear (`watch`) is news of the lane he asked in; one of a chat that told him itself is silent.
- News.loud, News.away: what is due aloud, and what he missed while no call reached his ear; the queue (told.py) says both.
- News.catch_up: the silent changes given to the open session, those of the time without one too.
- The level he chose (`news.level`: all, needs, none; for every chat or one) and what is not said yet live in {state}/news.json.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

from citadel import keyboard
from citadel.chats import called as _name
from citadel.told import quoted

GATHER = 3.0  # seconds changes are gathered into one line
GIST = 240  # characters of an answer or a question
GISTS = 3  # more finished chats than this are told by name alone
AWAY_GISTS = 2
NAMED = 8
SILENT = "[citadel] Silent: "
LEVELS = {"all": "all its news aloud", "needs": "aloud only when it needs him", "none": "nothing aloud"}
LIFT = 'his "tell me everything" is the news tool with level all'
SAID = {"waits": "waits on him", "quiet": "went quiet mid-work", "error": "stopped on an error", "died": "died mid-work", "unread": "finished, its answer could not be read"}
DONE = ("finished", "unread")
ORDER = ("waits", *DONE, "died", "error", "quiet")  # as they are said


def _gist(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= GIST else line[: GIST - 1] + "…"


def _said(chat: str, how: str, text: str) -> str:
    return f"{_name(chat)} {SAID.get(how, how)}" + (f": {quoted(_gist(text))}" if text else "")


def line(items: dict[str, dict[str, str]], gists: int, answers: list[str] = ()) -> str:
    """One line for what several chats did, in ORDER, a lane's `answers` before the finished; past `gists` finished chats, those are names only."""
    by_how = {how: [chat for chat in items if items[chat]["how"] == how] for how in ORDER}
    parts = {how: [_said(chat, how, items[chat]["text"]) for chat in chats] for how, chats in by_how.items()}
    if len(by_how["finished"]) > gists:
        names = [_name(chat) for chat in by_how["finished"]]
        more = f" and {len(names) - NAMED} more" if len(names) > NAMED else ""
        parts["finished"] = [f"{', '.join(names[:NAMED])}{more} finished"]
    parts["waits"] += answers
    return "; ".join(part for how in ORDER for part in parts[how])


class News:
    """`engine` holds journal, ledger, fleet, lanes, teller and watchers (chat → the lane it was watched in)."""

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
        self._since = 0.0  # when the oldest change not given yet came (monotonic)
        self._limits_told: str | None = None  # the call that knows the levels he set before it

    # -- events in -----------------------------------------------------------------------------------

    def on(self, event: dict[str, Any]) -> None:
        kind, idle = event["kind"], not (self.silent or self.loud)
        if kind == "fleet.change":
            self._changed(event)
        elif kind == "chat.answered":
            chat = event["chat"]
            self.silent.pop(chat, None)
            told = self._told_itself(chat)
            if event["watched"] and not told:
                self.engine.lanes.wait(self._lane_of(chat), f"{_name(chat)} answered: {quoted(event['head'])}")
            else:
                self._add(chat, "finished", event["head"], not told and self._level_of(chat) == "all")
        elif kind == "chat.halted":
            self.silent.pop(event["chat"], None)
            level = self._level_of(event["chat"])
            asked = self.engine.ledger.watched(event["chat"])  # "tell me when this one answers" is owed the reason it does not
            told = event["how"] in DONE and self._told_itself(event["chat"])
            self._add(event["chat"], event["how"], event["text"], not told and (asked or level == "all" or (level == "needs" and event["how"] not in DONE)))
        elif kind == "chat.renamed":
            old, now = event["chat"], event["now"]
            for held in (self.chats, self.away, self.loud):
                if old in held:
                    held[now] = held.pop(old)
            self.silent.pop(old, None)
            if _name(old) != _name(now):  # a new id alone is nothing to tell
                self.silent[now] = f"{_name(old)} is now called {_name(now)}"
            self._save()
        elif kind == "news.level":
            self._level_set(event["level"], event["chat"])
        if idle:
            self._since = time.monotonic()

    def _shared(self, name: str) -> bool:
        """Whether chats on two machines carry `name`: a message names its sender without the machine, so which one spoke cannot be told."""
        return sum(row["name"] == name for row in self.engine.fleet.rows().values()) > 1

    def _told_itself(self, chat: str) -> bool:
        return self.engine.teller.told_since_answer(_name(chat)) and not self._shared(_name(chat))

    def _lane_of(self, chat: str) -> str:
        """The lane he asked for the chat's answer in; the focused one when that is closed since."""
        lanes = self.engine.lanes
        lane = self.engine.watchers.get(chat)
        return lane if lane in {one["id"] for one in lanes.lanes} else lanes.focused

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
            self._save()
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

    def told(self, name: str) -> bool:
        """The chat called `name` tells him something itself: its finish still waiting here is the same news, and goes.
        One at work again speaks of a later turn. Whether one went."""
        if self._shared(name) or any(row["name"] == name and row["state"] in ("working", "quiet") for row in self.engine.fleet.rows().values()):
            return False
        gone = False
        for held in (self.loud, self.away):
            for chat in [chat for chat, item in held.items() if _name(chat) == name and item["how"] in DONE]:
                item, gone = held.pop(chat), True
                self._add(chat, item["how"], item["text"], aloud=False)
        for lane in self.engine.lanes.view()["lanes"]:
            answers = [text for text in self.engine.lanes.waiting(lane["id"]) if text.startswith(f"{name} answered: ")]
            if answers:
                self.engine.lanes.said(lane["id"], answers)
                gone = True
        self._save()
        return gone

    # -- to the voice ----------------------------------------------------------------------------------

    def due(self) -> bool:
        """Whether the changes gathered long enough to travel as one line."""
        return bool(self.silent or self.loud) and time.monotonic() - self._since >= GATHER

    def put_away(self, call: Any) -> None:
        """With no call he hears, what is for his ears waits for his return."""
        if self.loud and (call is None or call.closed or call.quiet or not call.hears):
            self.away.update(self.loud)
            self.loud.clear()
            self._save()

    def line(self, items: dict[str, dict[str, str]], answers: list[str], late: bool) -> str:
        return line(items, AWAY_GISTS if late else GISTS, answers)

    def said(self, items: dict[str, dict[str, str]]) -> None:
        for held in (self.loud, self.away):
            for chat, item in items.items():
                for now, kept in list(held.items()):  # one renamed since it was handed over is the same item
                    if kept is item or (now == chat and kept == item):  # one that changed meanwhile is news of its own
                        del held[now]
        self._save()

    def unsaid(self, items: dict[str, dict[str, str]], late: bool) -> None:
        for chat, item in items.items():
            (self.away if late else self.loud).setdefault(self.engine.fleet.current(chat), item)  # renamed since it was handed over
        self._save()

    async def own_chat(self) -> None:
        """What the chat he types in himself did is no news to him."""
        if not self.loud:
            return
        words = await asyncio.to_thread(keyboard.chat_at)  # its name, and its conversation id for one without a name
        mine = {f"{self.engine.fleet.machine}:{word}" for word in words or ()}
        for chat in [chat for chat in self.loud if chat in mine]:
            item = self.loud.pop(chat)
            self._add(chat, item["how"], item["text"], aloud=False)
        self._save()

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

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
            json.dump({"level": self.level, "chats": self.chats, "away": {**self.away, **self.loud}}, file, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)
