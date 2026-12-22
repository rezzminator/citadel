"""The ledger: Citadel's memory, recorded fact and the voice's own words, never a model's summary.

- Ledger.apply: the pure state change one event makes.
- Ledger.observe: live only; apply, then append the events that follow (a gist, a watch ending).
- Ledger.rebuild: the state again from the journal, through apply alone.
- Ledger.wake: the text the voice starts from, cut to a budget from the bottom up.
- Ledger.fleet_section, Ledger.fleet_map: the fleet map as lines and as text (wake, `fleet` tool, injection); ago: a duration as words.
- history_on: whether the voice hears past calls (CITADEL_WAKE_HISTORY).

State is kept in `ledger.json` (a cache of the journal: `seq` is the last event applied, so a restart
replays only what came after).
"""

from __future__ import annotations

import copy
import json
import os
import threading
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from citadel.chats import called, unided
from citadel.state import write_private
from citadel.told import quoted

SENT_KEPT, ANSWERED_KEPT, TURNS_KEPT = 20, 10, 12
FLEET_GIST = 140
TOLD = "[citadel] "  # voice.md: a message starting so comes from the command center, not from him
SENT_SHOWN = 300
MAP_CHARS = 2500  # the map's links give way, oldest first, past this
LINK_TEXT = 60
LINKS_SHOWN = 3600  # the map's message lines: links last used this recently
_SAVE_SKIPPED = {"voice.words"}  # saved when the turn ends instead: a word at a time would rewrite the file per word (a non-final user.words too)


def history_on() -> bool:
    """Whether the voice hears past calls (the storylines, the last call's closing turns, what it last said
    of each chat): only when CITADEL_WAKE_HISTORY=1; each call starts fresh otherwise."""
    return os.environ.get("CITADEL_WAKE_HISTORY") == "1"


def ago(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min"
    if seconds < 86400:
        return f"{seconds // 3600} h"
    return f"{seconds // 86400} d"


def _clock(t: float) -> str:
    return time.strftime("%H:%M", time.localtime(t))


def _short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


def _empty() -> dict[str, Any]:
    return {
        "seq": 0,
        "next_n": 1,
        "orders": [],
        "storylines": {},
        "watches": [],
        "last_turns": [],
        "voice_turn": None,  # [call, turn] of the voice entry in last_turns that is still growing
        "call": None,  # the open call, or None
    }


def _story() -> dict[str, Any]:
    return {"gist": None, "sent": [], "answered": [], "read_at": None, "unheard": 0}


class Ledger:
    def __init__(self, journal: Any, path: Path):
        self.journal = journal
        self.path = Path(path)
        self._lock = threading.RLock()
        self._deeds: dict[tuple[str, int], tuple[str, dict, str | None]] = {}
        self._faults: dict[str, str] = {}
        self._links: dict[str, Any] | None = None  # the last fleet.links
        self._reads: list[str] = []  # chats a chat_read finished for since the last voice turn ended
        self.state = _empty()
        loaded = self._load()
        if loaded is None:
            self.rebuild(journal)
        else:
            self.state = loaded
            for event in journal.read(since=loaded["seq"]):
                self.apply(event)
            self._reads = []
            self._save()
        journal.subscribe(self.observe)

    @property
    def next_n(self) -> int:
        """The number the next order takes."""
        return self.state["next_n"]

    def watched(self, chat: str) -> bool:
        return any(watch["chat"] == chat for watch in self.state["watches"])

    # -- the state ---------------------------------------------------------------------------------

    def apply(self, event: dict[str, Any]) -> None:
        with self._lock:
            self._apply(event)
            self.state["seq"] = event.get("seq", self.state["seq"])

    def _apply(self, event: dict[str, Any]) -> None:
        state, kind, t = self.state, event["kind"], event.get("t", 0.0)
        if kind == "memory.order":
            self._item(state["orders"], event)
        elif kind == "memory.gist":
            story = state["storylines"].setdefault(event["chat"], _story())
            story["gist"] = {"t": t, "call": event["call"], "text": event["text"], "shared": event["shared"]}
        elif kind == "watch":
            state["watches"] = [w for w in state["watches"] if w["chat"] != event["chat"]]
            if event["on"]:
                state["watches"].append({"chat": event["chat"], "t": t, "by": event["by"]})
        elif kind == "deed.start":
            self._deeds[(event["call"], event["deed"])] = (event["tool"], event["args"], event["chat"])
        elif kind == "deed.end":
            tool, args, chat = self._deeds.pop((event["call"], event["deed"]), (event["tool"], {}, None))
            if event["ok"] and chat and tool == "chat_send":
                sent = state["storylines"].setdefault(chat, _story())["sent"]
                sent.append({"t": t, "call": event["call"], "text": args.get("prompt", "")})
                del sent[:-SENT_KEPT]
            elif event["ok"] and chat and tool == "chat_read":
                story = state["storylines"].setdefault(chat, _story())
                story["read_at"], story["unheard"] = t, 0
                if chat not in self._reads:
                    self._reads.append(chat)
        elif kind == "chat.answered":
            story = state["storylines"].setdefault(event["chat"], _story())
            story["answered"].append({"t": t, "head": event["head"], "chars": event["chars"]})
            del story["answered"][:-ANSWERED_KEPT]
            if state["call"] is None:
                story["unheard"] += 1
        elif kind == "memory.reset":  # a conversation started over is not carried on into the next call
            state["last_turns"], state["voice_turn"] = [], None
        elif kind == "chat.renamed":
            old, now = event["chat"], event["now"]
            if old in state["storylines"]:
                state["storylines"][now] = state["storylines"].pop(old)
            for item in state["watches"]:
                if item["chat"] == old:
                    item["chat"] = now
            self._reads = [now if chat == old else chat for chat in self._reads]
            self._deeds = {key: (tool, args, now if chat == old else chat) for key, (tool, args, chat) in self._deeds.items()}
        elif kind == "user.typed" or (kind == "user.words" and event["final"]):
            self._turn("owner", event["text"])
        elif kind == "voice.words":
            turns = state["last_turns"]
            if state["voice_turn"] == [event["call"], event["turn"]]:
                turns[-1]["text"] = event["text"]
            else:
                self._turn("voice", event["text"])
                state["voice_turn"] = [event["call"], event["turn"]]
        elif kind == "call.start":
            state["call"] = event["call"]
        elif kind == "call.end":
            if state["call"] == event["call"]:
                state["call"] = None
        elif kind == "fleet.fault":
            self._faults.pop(event["machine"], None)
            if event["error"] is not None:
                self._faults[event["machine"]] = event["error"]
        elif kind == "fleet.snapshot":
            self._faults = {f["machine"]: f["error"] for f in event["failures"]}
        elif kind == "fleet.links":
            self._links = {k: event.get(k, []) if k == "gone" else event[k] for k in ("links", "hour", "unplaced", "gone", "fault")}

    def _item(self, items: list[dict[str, Any]], event: dict[str, Any]) -> None:
        n, op = event["n"], event["op"]
        if op == "add":
            items.append({"n": n, "t": event.get("t", 0.0), "text": event["text"]})
            self.state["next_n"] = max(self.state["next_n"], n + 1)
        elif op == "edit":
            for item in items:
                if item["n"] == n:
                    item["text"] = event["text"]
        else:
            items[:] = [item for item in items if item["n"] != n]

    def _turn(self, who: str, text: str) -> None:
        turns = self.state["last_turns"]
        turns.append({"who": who, "text": text})
        del turns[:-TURNS_KEPT]
        self.state["voice_turn"] = None

    def observe(self, event: dict[str, Any]) -> None:
        """The journal's subscriber: apply, save, then append what follows from the event."""
        kind = event["kind"]
        with self._lock:
            self.apply(event)
            if kind not in _SAVE_SKIPPED and not (kind == "user.words" and not event["final"]):
                self._save()
            follow: list[tuple[str, dict[str, Any]]] = []
            if kind == "voice.speaking" and not event["on"]:
                spoken = self.state["last_turns"][-1]["text"] if self.state["voice_turn"] == [event["call"], event["turn"]] else ""
                if self._reads and spoken:
                    for chat in self._reads:
                        follow.append(
                            ("memory.gist", dict(chat=chat, text=spoken, call=event["call"], turn=event["turn"], shared=len(self._reads) > 1))
                        )
                    self._reads = []
            elif kind == "chat.answered" and self.watched(event["chat"]):
                follow.append(("watch", dict(chat=event["chat"], on=False, by="engine")))
        for next_kind, fields in follow:
            self.journal.append(next_kind, **fields)

    def rebuild(self, journal: Any = None) -> dict[str, Any]:
        """The state again from the journal, through apply alone; returns it."""
        with self._lock:
            self.state, self._deeds, self._faults, self._reads = _empty(), {}, {}, []
            for event in (journal or self.journal).read():
                self.apply(event)
            self._reads = []
            self._save()
            return self.state

    def _load(self) -> dict[str, Any] | None:
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return state if isinstance(state, dict) and state.keys() == _empty().keys() else None

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        write_private(self.path, json.dumps(self.state, ensure_ascii=False))

    # -- the wake ----------------------------------------------------------------------------------

    def fleet_map(self, rows: Any, now: float | None = None, history: bool = True) -> str:
        """The fleet map as the voice reads it, whole."""
        return "\n".join(self.fleet_section(rows, now, history))

    def fleet_section(self, rows: Any, now: float | None = None, history: bool = True) -> list[str]:
        """The fleet map as lines: each project, liveliest first, with its chats (machine, state, since when; dead ones
        only named), then the messages between chats of the last hour; `history` adds what the voice last said of
        each. Clock times, never ages: the text changes only when something happened. Links give way, oldest first,
        past MAP_CHARS."""
        now = time.time() if now is None else now
        rows = list(rows.values() if isinstance(rows, dict) else rows)
        with self._lock:
            faults, links, storylines = dict(self._faults), self._links, copy.deepcopy(self.state["storylines"])
        hour = (links or {}).get("hour") or {}
        by_project: dict[str | None, list[dict[str, Any]]] = {}
        for row in rows:
            by_project.setdefault(row.get("project"), []).append(row)

        def liveliness(project: str | None) -> tuple:
            chats = by_project[project]
            working = sum(row["state"] == "working" for row in chats)
            alive = [row["since"] for row in chats if row["state"] != "dead" and row["since"] is not None]
            return (-hour.get(project or "", 0), -working, -max(alive, default=0.0), project is None, project or "")

        machines = {row["machine"] for row in rows} | set(faults)
        lines = [f"The fleet map now ({len(rows)} chats in {len(set(by_project) - {None})} projects on {len(machines)} machines; liveliest project first; a chat is name · machine · state since when):"]
        lines += [f"{machine} could not be listed: {error}" for machine, error in sorted(faults.items())]
        for project in sorted(by_project, key=liveliness):
            busy = hour.get(project or "", 0)
            lines.append((project or "(no folder)") + (f" ({busy} messages this hour)" if busy else ""))
            chats = by_project[project]
            for row in sorted((r for r in chats if r["state"] != "dead"), key=lambda r: (-(r["since"] or 0), r["name"])):
                gist = (storylines.get(row["id"]) or {}).get("gist")
                said = f'You last said: "{_short(gist["text"], FLEET_GIST)}"' if gist else "not read yet"
                if row["since"] is not None:
                    state = f"{row['state']} since {_when(row['since'], now)}"
                else:
                    state = row["state"] if row["state"] == "working" else f"{row['state']}, since when unknown"
                lines.append(f"  {row['name']} · {row['machine']} · {state}" + (f" · {said}" if history else ""))
            dead = sorted(row["name"] for row in chats if row["state"] == "dead")
            if dead:
                lines.append(f"  {len(dead)} dead: {', '.join(dead)}")
        return lines + _link_lines(links, {row["id"]: row["name"] for row in rows}, now, MAP_CHARS - len("\n".join(lines)) - 1)

    def wake(
        self,
        rows: Any,
        budget_chars: int,
        now: float | None = None,
        history: bool = True,
        closing: bool = False,
        frontier: list[str] = (),
        turns: list[str] | None = None,
    ) -> str:
        """The text the voice starts from; each section is cut from the bottom up to fit the budget. Without
        `history` it holds no past call: no storylines, no closing turns, nothing the voice said before;
        `closing` adds back only the last call's closing turns, so a call after a restart carries on that conversation.
        `frontier` is the memories' lines and the lane's own, set after the standing orders; `turns` replaces the closing turns with a lane's own."""
        now = time.time() if now is None else now
        with self._lock:
            state = copy.deepcopy(self.state)
        stamp = time.strftime("%A %Y-%m-%d %H:%M", time.localtime(now))
        sections: list[tuple[list[str], list[str], str]] = [  # (heading lines, items, label of a section with no heading)
            ([], [f"CITADEL WAKE, {stamp}"], "CITADEL WAKE:"),
            (["Standing orders, his words, binding:"], [f"[{o['n']}] {o['text']}" for o in state["orders"]], ""),
        ]
        sections.append(([], list(frontier), ""))
        fleet = self.fleet_section(rows, now, history)
        sections.append(([], fleet, "The fleet now:"))
        if history:
            sections.append((["Storylines you worked on, newest first:"], self._storylines(state), ""))
        waiting = [f"{called(w['chat'])} (since {_clock(w['t'])})" for w in state["watches"]]
        label = "Waiting on an answer he asked to hear:"
        sections.append(([], [label + " " + ", ".join(waiting)] if waiting else [], label))
        heard = [
            f"{called(chat)} ({s['unheard']} {'answer' if s['unheard'] == 1 else 'answers'})"
            for chat, s in state["storylines"].items()
            if s["unheard"]
        ]
        label = "Answered while no call was open:"
        sections.append(([], [label + " " + ", ".join(heard)] if heard else [], label))
        if history or closing:
            if turns is None:
                turns = [f"{'He' if t['who'] == 'owner' else 'You'}: {t['text']}" for t in state["last_turns"]]
            sections.append((["The last call's closing turns, verbatim:"], turns, ""))
        return _fit(sections, budget_chars, oldest_first={len(sections) - 1} if history or closing else set())

    @staticmethod
    def _storylines(state: dict[str, Any]) -> list[str]:
        def latest(chat: str, story: dict[str, Any]) -> float:
            stamps = [story["gist"]["t"]] if story["gist"] else []
            stamps += [e["t"] for e in story["sent"][-1:] + story["answered"][-1:]]
            return max(stamps, default=0.0)

        found = []
        for chat, story in state["storylines"].items():
            parts = []
            if story["sent"]:
                parts.append(f'you sent {_clock(story["sent"][-1]["t"])}: "{_short(story["sent"][-1]["text"], SENT_SHOWN)}"')
            if story["answered"]:
                a = story["answered"][-1]
                parts.append(f'it answered {_clock(a["t"])} ({a["chars"]} characters): "{a["head"]}"')
            if story["gist"]:
                parts.append(f'you told him: "{story["gist"]["text"]}"')
            if parts:
                machine = chat.partition(":")[0]
                found.append((latest(chat, story), f"{called(chat)} ({machine}): " + "; ".join(parts)))
        return [line for _, line in sorted(found, key=lambda f: -f[0])]


def _when(t: float, now: float) -> str:
    """A clock time today, a date before."""
    return _clock(t) if time.localtime(t)[:3] == time.localtime(now)[:3] else time.strftime("%d %b", time.localtime(t))


def _link_lines(links: dict[str, Any] | None, names: dict[str, str], now: float, room: int) -> list[str]:
    """The messages between chats of the last LINKS_SHOWN seconds, newest first, as many as `room` characters hold."""
    if links is None:
        return []
    if links["fault"]:
        return ["Messages between chats unknown: pfm's record of them could not be read."]
    shown = [link for link in [*links["links"], *links.get("gone", ())] if link["last"] >= now - LINKS_SHOWN]
    if not shown:
        return []
    head = "Messages between chats, last hour (counts over a day):"
    lines = []
    for link in sorted(shown, key=lambda link: -link["last"]):
        sender, receiver = (
            f"{unided(link[end + '_name'])} (no longer listed)" if link[end] is None else names.get(link[end], "Citadel" if link[end] == "citadel" else called(link[end]))
            for end in ("from", "to")
        )
        did = f"started {receiver}" if link["kind"] == "spawn" else f"sent {receiver} {link['count']} message{'s' * (link['count'] != 1)}"
        lines.append(f'  {sender} {did}, last {_clock(link["last"])}: {quoted(_short(" ".join(link["text"].split()), LINK_TEXT))}')
    while lines and len(head) + sum(len(line) + 1 for line in lines) + 1 > room:
        lines.pop()  # the oldest first
    return [head, *lines] if lines else []


def _render(sections: Iterable[tuple[list[str], list[str], str, int]]) -> str:
    lines: list[str] = []
    for head, items, label, dropped in sections:
        note = f"({dropped} more: use recall)"
        if not items and not dropped:  # nothing to say: no heading either
            continue
        if not head and not items:  # a headless section cut whole: the note says whose
            lines.append(f"{label} {note}")
            continue
        lines += head + items + ([note] if dropped else [])
    return "\n".join(lines)


def _fit(sections: list[tuple[list[str], list[str], str]], budget: int, oldest_first: set[int] = frozenset()) -> str:
    """Drops items from the bottom section up until the text fits; a cut section ends with its count.
    A section in `oldest_first` (the closing turns) loses its first items, the others their last."""
    shown = [[head, list(items), label, 0] for head, items, label in sections]
    for index in reversed(range(1, len(shown))):  # the title stays
        section = shown[index]
        while len(_render(shown)) > budget and section[1]:
            section[1].pop(0 if index in oldest_first else -1)
            section[3] += 1
    text = _render(shown)
    return text if len(text) <= budget else text[:budget]
