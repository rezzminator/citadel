"""The journal: the append-only record of everything that happens, one JSON line per event.

- Journal.append: the only way an event comes to exist; assigns seq and t, writes, tells subscribers.
- Journal.subscribe: a callback for every later event, in order.
- Journal.read: events by seq range; Journal.before: where the last days begin.
- Journal.calls, Journal.call: the calls on record, and one call's events for replay.
- Journal.deeds: the tools the voice ran, newest first.
- Journal.search: recall, the events whose words hold the most of a query.

One file per local day, `YYYY-MM-DD.jsonl`; seq rises by one per event across files and restarts.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from citadel import events, key

log = logging.getLogger("citadel.journal")

Event = dict[str, Any]


class Journal:
    def __init__(
        self,
        directory: Path,
        clock: Callable[[], float] = time.time,
        redact: Callable[[str], str] = key.redact,
    ):
        self._dir = Path(directory)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._redact = redact
        self._lock = threading.RLock()
        self._subscribers: list[Callable[[Event], None]] = []
        self._undelivered: deque[Event] = deque()
        self._delivering = False
        self._scans: dict[Path, tuple[int, list[Event]]] = {}
        files = self._files()
        if files and files[-1].stat().st_size:
            with open(files[-1], "rb+") as file:
                file.seek(-1, 2)
                if file.read(1) != b"\n":  # a crash tore the last line: end it, so the next event stands alone
                    file.write(b"\n")
        self.last_seq = 0
        for path in reversed(files):  # the newest file may hold no event yet
            seqs = [event["seq"] for event in self._lines([path])]
            if seqs:
                self.last_seq = max(seqs)
                break

    def append(self, kind: str, **fields: Any) -> Event:
        """Records one event and returns it; safe from any thread.

        An append made inside a subscriber is written at once and delivered after the event being
        delivered, so every subscriber sees events in seq order.
        """
        made = events.make(kind, **fields)
        with self._lock:
            event = {"seq": self.last_seq + 1, "t": round(self._clock(), 3), **made}
            line = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            safe = self._redact(line)
            if safe != line:
                line, event = safe, json.loads(safe)
            day = time.strftime("%Y-%m-%d", time.localtime(event["t"]))
            with open(self._dir / f"{day}.jsonl", "a", encoding="utf-8") as file:
                file.write(line + "\n")
            self.last_seq = event["seq"]
            self._undelivered.append(event)
            if not self._delivering:
                self._delivering = True
                try:
                    while self._undelivered:
                        self._deliver(self._undelivered.popleft())
                finally:
                    self._delivering = False
        return event

    def _deliver(self, event: Event) -> None:
        for subscriber in list(self._subscribers):
            try:
                subscriber(event)
            except Exception:
                log.exception("a subscriber failed on event %s (%s)", event["seq"], event["kind"])

    def subscribe(self, subscriber: Callable[[Event], None]) -> Callable[[], None]:
        """Calls `subscriber(event)` for every event appended from now on; returns the unsubscribe."""
        with self._lock:
            self._subscribers.append(subscriber)

        def unsubscribe() -> None:
            with self._lock:
                if subscriber in self._subscribers:
                    self._subscribers.remove(subscriber)

        return unsubscribe

    def read(self, since: int = 0, until: int | None = None) -> Iterator[Event]:
        """Events with since < seq <= until, oldest first."""
        files = self._files()
        start = 0
        for index, path in enumerate(files):  # the last file whose first event is not past `since`
            first = next(self._lines([path]), None)
            if first is not None and first["seq"] <= since:
                start = index
        for event in self._lines(files[start:]):
            if until is not None and event["seq"] > until:
                return
            if event["seq"] > since:
                yield event

    def before(self, days: int) -> int:
        """The seq just before the first event of the newest `days` files."""
        first = next(self._lines(self._files()[-days:]), None)
        return first["seq"] - 1 if first else 0

    def calls(self) -> list[Event]:
        """Every call on record, newest first: its span, mode and how much happened in it."""
        found: dict[str, Event] = {}
        for path in self._files():
            for event in self._scan(path):
                kind, call = event["kind"], event["call"]
                if kind == "call.start":
                    found[call] = {
                        "call": call,
                        "lane": event.get("lane", "main"),
                        "start": event["t"],
                        "end": None,
                        "reason": None,
                        "mode": event["mode"],
                        "turns": 0,
                        "deeds": 0,
                        "first_seq": event["seq"],
                        "last_seq": None,
                    }
                elif call in found:
                    if kind == "call.end":
                        found[call]["end"], found[call]["reason"], found[call]["last_seq"] = event["t"], event["reason"], event["seq"]
                    elif kind == "deed.start":
                        found[call]["deeds"] += 1
                    else:
                        found[call]["turns"] += 1
        return sorted(found.values(), key=lambda call: call["first_seq"], reverse=True)

    def deeds(self) -> Iterator[Event]:
        """Every deed.start on record, newest first."""
        for path in reversed(self._files()):
            yield from (event for event in reversed(self._scan(path)) if event["kind"] == "deed.start")

    def call(self, call_id: str) -> Iterator[Event]:
        """One call's events, with the events of no call (fleet, memory) that fell inside it."""
        span = next((call for call in self.calls() if call["call"] == call_id), None)
        if span is None:
            raise KeyError(f"no call {call_id!r} in the journal")
        for event in self.read(span["first_seq"] - 1, span["last_seq"]):
            if event.get("call", call_id) == call_id:
                yield event

    def search(self, query: str, limit: int = 8) -> list[Event]:
        """The events whose words hold the most of the query's words, then the newest.

        Each hit: {"seq", "t", "kind", "call", "text"}; text is at most 400 characters around the
        first word found.
        """
        words = [word for word in query.lower().split() if len(word) > 1]
        if not words:
            return []
        hits: list[tuple[int, int, Event]] = []
        spoken: dict[tuple[str, int], Event] = {}  # a turn's words arrive growing: keep the last
        # shortcut: a linear scan of every file, upgrade to an index once the journal passes ~200 MB
        for event in self._lines(self._files()):
            if event["kind"] == "voice.words":
                spoken[(event["call"], event["turn"])] = event
                continue
            self._score(event, words, hits)
        for event in spoken.values():
            self._score(event, words, hits)
        hits.sort(key=lambda hit: (-hit[0], -hit[1]))
        return [hit[2] for hit in hits[:limit]]

    @staticmethod
    def _score(event: Event, words: list[str], hits: list[tuple[int, int, Event]]) -> None:
        text = events.text_of(event)
        if not text:
            return
        low = text.lower()
        found = [word for word in words if word in low]
        if not found:
            return
        at = max(0, min(low.index(word) for word in found) - 80)
        hits.append(
            (
                len(found),
                event["seq"],
                {
                    "seq": event["seq"],
                    "t": event["t"],
                    "kind": event["kind"],
                    "call": event.get("call"),
                    "text": text[at : at + 400],
                },
            )
        )

    def _files(self) -> list[Path]:
        return sorted(self._dir.glob("????-??-??.jsonl"))

    def _lines(self, files: list[Path]) -> Iterator[Event]:
        for path in files:
            with open(path, encoding="utf-8") as file:
                for number, line in enumerate(file, 1):
                    try:
                        yield json.loads(line)
                    except ValueError:  # a line torn by a crash mid-write
                        log.warning("unreadable journal line skipped: %s:%d", path, number)

    def _scan(self, path: Path) -> list[Event]:
        """The call-shaping events of one file (starts, ends, deeds, the owner's turns), kept by size."""
        size = path.stat().st_size
        kept = self._scans.get(path)
        if kept and kept[0] == size:
            return kept[1]
        shaping = []
        for event in self._lines([path]):
            kind = event["kind"]
            turn = kind == "user.typed" or (kind == "user.words" and event["final"])
            if kind in ("call.start", "call.end", "deed.start") or turn:
                shaping.append(event)
        self._scans[path] = (size, shaping)
        return shaping
