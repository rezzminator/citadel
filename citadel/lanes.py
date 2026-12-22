"""The lanes: separate conversations (tabs on the page), one focused at a time, kept in {state}/lanes.json.

- Lanes: the store; add, rename, close, focus, mute, a lane's resumption handle, its waiting list.
  Every change is saved and journaled as one `lanes` event, so every open page follows it.
- MAIN: the lane every call before lanes belongs to (a call.start without `lane` reads as it).
- HANDLE_SECONDS: how long a saved resumption handle is trusted.
- sent_from: the lane whose voice last instructed a chat.
- last_call, closing_turns: a lane's newest call on record, and the words that closed it.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from citadel.chats import called

MAIN = "main"
MAIN_NAME = "Citadel"
NAME_MAX = 40
HANDLE_SECONDS = 2 * 3600


class LaneError(ValueError):
    """A lane change the store refuses: the words say why."""


def _main() -> dict[str, Any]:
    return {"id": MAIN, "name": MAIN_NAME, "handle": None, "handle_t": None, "model": None, "waiting": []}


class Lanes:
    """`memory_count(lane)` is how many items the lane's frontier holds, for the tabs."""

    def __init__(self, path: Path, journal: Any, memory_count: Callable[[str], int] = lambda lane: 0, clock: Callable[[], float] = time.time):
        self.path, self.journal, self.memory_count, self.clock = Path(path), journal, memory_count, clock
        self._lock = threading.RLock()
        try:
            found = json.loads(self.path.read_text(encoding="utf-8"))
            lanes = [{**_main(), **lane} for lane in found["lanes"] if isinstance(lane, dict) and lane.get("id")]
        except FileNotFoundError:
            found, lanes = {}, []
        except (OSError, ValueError, KeyError, TypeError) as error:  # a torn file is no fresh start: say so
            raise RuntimeError(f"the lanes cannot be read ({self.path}): {error}") from error
        self.lanes: list[dict[str, Any]] = lanes or [_main()]
        ids = [lane["id"] for lane in self.lanes]
        self.focused: str = found.get("focused") if found.get("focused") in ids else ids[0]
        self.muted: bool = bool(found.get("muted", False))

    # -- reading ---------------------------------------------------------------------------------------

    def get(self, lane: str) -> dict[str, Any]:
        found = next((one for one in self.lanes if one["id"] == lane), None)
        if found is None:
            raise KeyError(f"no lane {lane!r}")
        return found

    def view(self) -> dict[str, Any]:
        """What GET /api/lanes and the `lanes` event carry."""
        rows = [{"id": one["id"], "name": one["name"], "waiting": len(one["waiting"]), "memory": self.memory_count(one["id"])} for one in self.lanes]
        return {"lanes": rows, "focused": self.focused, "muted": self.muted}

    def handle_of(self, lane: str, model: str) -> str | None:
        """The lane's saved resumption handle when it is younger than HANDLE_SECONDS and was saved on `model`."""
        one = self.get(lane)
        fresh = one["handle_t"] is not None and self.clock() - one["handle_t"] < HANDLE_SECONDS
        return one["handle"] if one["handle"] and fresh and one["model"] == model else None

    # -- changing ------------------------------------------------------------------------------------

    def add(self, name: str) -> dict[str, Any]:
        """A new lane, last in the tabs and focused at once."""
        with self._lock:
            base = "l-" + time.strftime("%Y%m%d-%H%M%S", time.localtime(self.clock()))
            ids = {one["id"] for one in self.lanes}
            lane_id, n = base, 1
            while lane_id in ids:
                n += 1
                lane_id = f"{base}-{n}"
            made = {**_main(), "id": lane_id, "name": _name(name)}
            self.lanes.append(made)
            self.focused = lane_id
            self._save()
            return made

    def rename(self, lane: str, name: str) -> None:
        with self._lock:
            self.get(lane)["name"] = _name(name)
            self._save()

    def close(self, lane: str) -> str:
        """Takes the lane out of the tabs (its calls stay in the journal); returns the lane focused after.
        The last lane stays; closing the focused one focuses its left neighbour (the right one for the first)."""
        with self._lock:
            one = self.get(lane)
            if len(self.lanes) == 1:
                raise LaneError("the last tab cannot be closed")
            at = self.lanes.index(one)
            self.lanes.remove(one)
            if self.focused == lane:
                self.focused = self.lanes[max(0, at - 1)]["id"]
            self._save()
            return self.focused

    def focus(self, lane: str) -> bool:
        """Focuses `lane`; whether that changed anything."""
        with self._lock:
            self.get(lane)
            if self.focused == lane:
                return False
            self.focused = lane
            self._save()
            return True

    def mute(self, muted: bool) -> bool:
        """Whether that changed anything."""
        with self._lock:
            if self.muted == muted:
                return False
            self.muted = muted
            self._save()
            return True

    def handle_keep(self, lane: str, handle: str | None, model: str) -> None:
        """Saves the handle a lane's session can be resumed from (None keeps the one saved before)."""
        with self._lock:
            try:
                one = self.get(lane)
            except KeyError:  # closed while its session ran
                return
            if handle:
                one.update(handle=handle, handle_t=round(self.clock(), 3), model=model)
                self._save(journaled=False)

    def handle_drop(self, lane: str) -> None:
        """Forgets a lane's handle: its next session starts fresh."""
        with self._lock:
            one = self.get(lane)
            one.update(handle=None, handle_t=None, model=None)
            self._save(journaled=False)

    def wait(self, lane: str, text: str) -> None:
        """News for a lane that is not being heard: handed to its voice when it is next focused."""
        with self._lock:
            try:
                self.get(lane)["waiting"].append(text)
            except KeyError:
                return
            self._save()

    def waiting(self, lane: str) -> list[str]:
        """The lane's waiting news, left there; none for a lane that is closed."""
        with self._lock:
            return next((list(one["waiting"]) for one in self.lanes if one["id"] == lane), [])

    def said(self, lane: str, texts: list[str]) -> None:
        """Takes these texts off the lane's waiting news: the voice says them."""
        with self._lock:
            try:
                one = self.get(lane)
            except KeyError:
                return
            for text in texts:
                if text in one["waiting"]:
                    one["waiting"].remove(text)
            if texts:
                self._save()

    def take(self, lane: str) -> list[str]:
        """The lane's waiting news, emptied."""
        with self._lock:
            one = self.get(lane)
            found, one["waiting"] = one["waiting"], []
            if found:
                self._save()
            return found

    def _save(self, journaled: bool = True) -> None:
        data = {"lanes": self.lanes, "focused": self.focused, "muted": self.muted}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)
        if journaled:
            self.journal.append("lanes", **self.view())


def _name(name: Any) -> str:
    text = " ".join(str(name or "").split())
    if not text:
        raise LaneError("a tab needs a name")
    if len(text) > NAME_MAX:
        raise LaneError(f"a tab's name is at most {NAME_MAX} characters")
    return text


def last_call(journal: Any, lane: str, before: str | None = None) -> dict[str, Any] | None:
    """The lane's newest call on record other than `before` (the call now open), or None."""
    return next((call for call in journal.calls() if call["lane"] == lane and call["call"] != before), None)


def sent_from(journal: Any, name: str) -> str | None:
    """The lane whose voice last sent to, or started, the chat called `name`; None when none did.
    shortcut: a chat renamed since is not followed, its message goes to the open lane; follow chat.renamed if that bites."""
    for deed in journal.deeds():
        if (deed["tool"] == "chat_send" and called(deed["chat"] or "") == name) or (deed["tool"] == "chat_new" and deed["args"].get("name") == name):
            return next((call["lane"] for call in journal.calls() if call["call"] == deed["call"]), None)
    return None


def closing_turns(journal: Any, lane: str, call: dict[str, Any]) -> list[str]:
    """The spoken lines ("He: …", "You: …") of the lane from `call` on, oldest first."""
    from citadel import compaction

    lines = compaction.transcript(journal, lane, call["first_seq"] - 1)
    return [line for line in lines if line.startswith(("He:", "You:"))]
