"""The frontier: one lane's own memory, numbered items in sections, kept by the voice and by compaction.

- Memory: the store, `{directory}/{lane}.json`; the only code that reads or writes those files.
- Memory.change: one op on one item (the `frontier` tool's door); Memory.apply: a compaction's ops.
- Memory.reset: the lane started over; what it held is set aside in {directory}/reset/, never deleted.
- Memory.lines: the frontier as the wake's lines; Memory.chars: its size; Memory.view: its data for the page.
- SECTIONS, CAP: the sections in order, and the characters the frontier may hold after a compaction.

An item is {n, title, text, t, by}; numbers are per lane and never reused. `next` is one line, not an item.
Every change is journaled as a `memory.frontier` event, so the page's live feed shows it.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

SECTIONS = ("goals", "decisions", "findings", "done", "waiting")
LABELS = {
    "goals": "Goals (what he wants done in this lane)",
    "decisions": "Decisions (his rulings, each with its undo)",
    "findings": "Findings (facts learned, with where from)",
    "done": "Done (finished, with how it was verified)",
    "waiting": "Waiting (what waits on whom)",
}
CAP = 8000
TRIMMED = "done"  # the section a frontier over CAP loses its oldest items from


def _empty() -> dict[str, Any]:
    return {"next_n": 1, "compacted_seq": 0, "compacted_t": 0.0, "reset_seq": 0, **{s: [] for s in SECTIONS}, "next": None}


class Memory:
    def __init__(self, journal: Any, directory: Path):
        self.journal = journal
        self.directory = Path(directory)
        self._lock = threading.RLock()
        self.folds: dict[str, Any] = {}  # lane -> its compaction under way (citadel.compaction.fold)

    def _path(self, lane: str) -> Path:
        if not lane or "/" in lane or lane.startswith("."):
            raise ValueError(f"{lane!r} is no lane id")
        return self.directory / f"{lane}.json"

    def view(self, lane: str = "main") -> dict[str, Any]:
        """The lane's frontier as stored; an empty one for a lane with none yet."""
        try:
            found = json.loads(self._path(lane).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return _empty()
        except (OSError, ValueError) as error:  # a torn file is no empty frontier: say so
            raise RuntimeError(f"the frontier of lane {lane} cannot be read ({self._path(lane)}): {error}") from error
        return {**_empty(), **found}

    def all(self) -> dict[str, dict[str, Any]]:
        """Every lane's frontier by lane id, `main` among them even when empty: the page's seed."""
        lanes = {"main", *(path.stem for path in self.directory.glob("*.json"))}
        return {lane: self.view(lane) for lane in sorted(lanes)}

    def _save(self, lane: str, frontier: dict[str, Any]) -> None:
        path = self._path(lane)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + f".{os.getpid()}.tmp")
        temp.write_text(json.dumps(frontier, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temp, path)

    # -- one change ----------------------------------------------------------------------------------

    def change(self, lane: str, op: str, section: str = "", n: int = 0, title: str = "", text: str = "", by: str = "voice") -> int:
        """Adds, edits or removes one item, or sets `next`; returns the item's number (0 for `next`).
        Raises ValueError saying what is wrong with the request."""
        with self._lock:
            frontier = self.view(lane)
            number = self._change(frontier, op, section, n, title, text, by)
            self._save(lane, frontier)
            self._journal(lane, frontier, op, section, number, by)
            return number

    def _change(self, frontier: dict[str, Any], op: str, section: str, n: int, title: str, text: str, by: str) -> int:
        now = round(time.time(), 3)
        if op == "next":
            if not text:
                raise ValueError("next needs its line.")
            frontier["next"] = {"text": text, "t": now, "by": by}
            return 0
        if op not in ("add", "edit", "remove"):
            raise ValueError(f"op must be add, edit, remove or next, not {op!r}.")
        if section not in SECTIONS:
            raise ValueError(f"section must be one of {', '.join(SECTIONS)}, not {section!r}.")
        items = frontier[section]
        if op == "add":
            if not text:
                raise ValueError("An item needs its text.")
            n = frontier["next_n"]
            frontier["next_n"] = n + 1
            items.append({"n": n, "title": title or text[:30], "text": text, "t": now, "by": by})
            return n
        held = next((item for item in items if item["n"] == n), None)
        if held is None:
            raise ValueError(f"There is no item [{n}] in {section}.")
        if op == "remove":
            items.remove(held)
        else:
            if not (text or title):
                raise ValueError(f"Editing [{n}] needs a new title or text.")
            held.update(title=title or held["title"], text=text or held["text"], t=now, by=by)
        return n

    def _journal(self, lane: str, frontier: dict[str, Any], op: str, section: str, n: int, by: str) -> None:
        if op == "next":
            held, section = frontier["next"], "next"
            fields = dict(title=None, text=held["text"])
        elif op == "remove":
            fields = dict(title=None, text=None)
        else:
            held = next(item for item in frontier[section] if item["n"] == n)
            fields = dict(title=held["title"], text=held["text"])
        self.journal.append("memory.frontier", lane=lane, op=op, section=section, n=n, by=by, **fields)

    # -- a compaction's ops --------------------------------------------------------------------------

    def apply(self, lane: str, ops: dict[str, Any], seq: int, at: float | None = None) -> dict[str, int]:
        """The ops a compaction answered ({add, edit, remove: [...], next: str}) applied by "compaction", then
        the frontier trimmed to CAP from the oldest `done` items, then marked as compacted up to journal `seq`.
        An op naming an item that is gone (the voice removed it meanwhile) or a bad section is skipped, and so is
        an add that `closes` a goal gone or changed since: that goal stays in one place.
        `at` is when that compaction read the frontier: what was changed since is left as it is, and it is the
        time the frontier counts as compacted. Returns how many items were added, edited and removed."""
        counts = {"add": 0, "edit": 0, "remove": 0}
        with self._lock:
            held = self.view(lane)
            began = at if at is not None else float("inf")
            newer = {(section, item["n"]) for section in SECTIONS for item in held[section] if item["t"] > began}
            goals = {item["n"] for item in held["goals"]}
            for op in ("remove", "edit", "add"):
                for item in ops.get(op) or []:
                    try:
                        if op != "add" and (item.get("section"), item.get("n")) in newer:
                            continue
                        closes = item.get("closes")
                        if closes is not None and (closes not in goals or ("goals", closes) in newer):
                            continue
                        self.change(lane, op, str(item.get("section", "")), int(item.get("n") or 0), str(item.get("title") or ""), str(item.get("text") or ""), "compaction")
                        counts[op] += 1
                    except (ValueError, AttributeError, TypeError):
                        continue
            if ops.get("next") and not (held["next"] and held["next"]["t"] > began):
                self.change(lane, "next", text=str(ops["next"]), by="compaction")
            while self.chars(lane) > CAP and (oldest := next(iter(self.view(lane)[TRIMMED]), None)):
                self.change(lane, "remove", TRIMMED, oldest["n"], by="compaction")
                counts["remove"] += 1
            frontier = self.view(lane)
            frontier.update(compacted_seq=seq, compacted_t=at if at is not None else round(time.time(), 3))
            self._save(lane, frontier)
        return counts

    def reset(self, lane: str) -> None:
        """Empties the lane's frontier; nothing said before now is compacted or replayed into the lane again."""
        with self._lock:
            held = self.view(lane)
            items = sum(len(held[section]) for section in SECTIONS)
            if items or held["next"]:
                kept = self.directory / "reset" / f"{lane}.{time.strftime('%Y%m%d-%H%M%S')}.{held['next_n']}.json"
                kept.parent.mkdir(parents=True, exist_ok=True)
                kept.write_text(json.dumps(held, ensure_ascii=False, indent=1), encoding="utf-8")
            seq = self.journal.last_seq
            self._save(lane, {**_empty(), "compacted_seq": seq, "compacted_t": round(time.time(), 3), "reset_seq": seq})
            self.journal.append("memory.reset", lane=lane, items=items)

    # -- what reads it ---------------------------------------------------------------------------------

    def lines(self, lane: str = "main") -> list[str]:
        """The frontier as the wake's lines: a heading, then each section that holds items, then `next`."""
        frontier = self.view(lane)
        lines: list[str] = []
        for section in SECTIONS:
            if frontier[section]:
                lines.append(LABELS[section] + ":")
                lines += [f"[{i['n']}] {i['title']}: {i['text']}" for i in frontier[section]]
        if frontier["next"]:
            lines.append("Next: " + frontier["next"]["text"])
        return ["Your memory of this conversation, kept as he spoke (the frontier):", *lines] if lines else []

    def chars(self, lane: str = "main") -> int:
        return sum(len(line) + 1 for line in self.lines(lane))
