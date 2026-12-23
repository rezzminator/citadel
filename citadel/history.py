"""The history: what every chat was doing, through the last days the journal holds.

- History.view: each chat's stretches of one state, the spans no engine watched, the answers and the orders.

It folds the journal once and afterwards only what came since, so asking again is cheap.
"""

from __future__ import annotations

import threading
from typing import Any

from citadel.journal import Event, Journal

DAYS = 14  # shortcut: older files are not read, upgrade to a stored summary when he wants to look further back
HEAD = 200  # characters kept of an answer or an order


class History:
    def __init__(self, journal: Journal):
        self._journal = journal
        self._lock = threading.Lock()
        self._seq: int | None = None  # the last event folded
        self._t = 0.0  # and when it was
        self._from: float | None = None
        self._chats: dict[str, dict[str, Any]] = {}
        self._gaps: list[list[float | None]] = []
        self._answers: list[list[Any]] = []
        self._orders: list[list[Any]] = []

    def view(self) -> dict[str, Any]:
        """{from, seq, gaps [[t0, t1]], chats {id: {name, project, machine, stretches}}, answers [[t, chat, head]], orders [[t, chat, text]]}.

        A stretch is [began, ended or null, state, whole]: `whole` says that its beginning was seen, and its end
        too once it has one, so its length is a turn's true length. The state is the fleet row's, `unseen` for a
        finished turn he has not looked at. A gap's end is null while it lasts.
        """
        with self._lock:
            if self._seq is None:
                self._seq = self._journal.before(DAYS)
            for event in self._journal.read(self._seq):
                self._fold(event)
                self._seq, self._t = event["seq"], event["t"]
            chats = {chat: {**kept, "stretches": [stretch[:] for stretch in kept["stretches"]]} for chat, kept in self._chats.items()}
            return {"from": self._from, "seq": self._seq, "gaps": [gap[:] for gap in self._gaps], "chats": chats, "answers": self._answers[:], "orders": self._orders[:]}

    def _fold(self, event: Event) -> None:
        kind, t = event["kind"], event["t"]
        if self._from is None:
            self._from = t
        if kind == "engine.stop":
            self._part(t)
        elif kind == "engine.start" and self._t:
            self._part(self._t)  # one that was killed wrote no stop
            self._gaps[-1][1] = t
        elif kind == "fleet.snapshot":
            rows = {row["id"]: row for row in event["chats"]}
            for chat in self._chats.keys() - rows.keys():
                self._close(chat, t, seen=False)
            for row in rows.values():
                self._stand(row, t)
        elif kind == "fleet.change":
            if event["row"]:
                self._stand(event["row"], t)
            else:
                self._close(event["chat"], t, seen=False)
        elif kind == "chat.renamed" and event["chat"] in self._chats:
            # the new name may be listed already: the chat that runs under it goes on, and what the old one did stands before
            was, now = event["chat"], event["now"]
            there = self._chats.get(now, {"stretches": []})
            if there["stretches"] and there["stretches"][-1][1] is None:
                self._close(was, t, seen=False)
            old = self._chats.pop(was)
            stretches = sorted(old["stretches"] + there["stretches"], key=lambda one: (one[1] is None, one[0]))
            self._chats[now] = {**old, **there, "name": now.partition(":")[2], "stretches": stretches}
            self._answers = [[at, now if chat == was else chat, head] for at, chat, head in self._answers]
            self._orders = [[at, now if chat == was else chat, text] for at, chat, text in self._orders]
        elif kind == "chat.answered":
            self._answers.append([t, event["chat"], event["head"][:HEAD]])
        elif kind == "deed.start" and event["tool"] == "chat_send" and event["chat"]:
            self._orders.append([t, event["chat"], str(event["args"].get("prompt", ""))[:HEAD]])

    def _part(self, t: float) -> None:
        """Nobody watches from `t` on."""
        for chat in self._chats:
            self._close(chat, t, seen=False)
        if not self._gaps or self._gaps[-1][1] is not None:
            self._gaps.append([t, None])

    def _stand(self, row: dict[str, Any], t: float) -> None:
        state = "unseen" if row["state"] == "idle" and row.get("seen") is False else row["state"]
        since = row["since"] if row["since"] is not None and row["since"] <= t else None
        kept = self._chats.setdefault(row["id"], {"stretches": []})
        kept.update(name=row["name"], project=row.get("project"), machine=row["machine"])
        stretches, first = kept["stretches"], t
        if stretches and stretches[-1][1] is None:
            last = stretches[-1]
            again = last[2] == state == "working" and since is not None and since > last[0] + 1  # a new turn on the heels of the last
            if last[2] != state or again:
                began = since if again else t
                self._close(row["id"], began, seen=True)
                stretches.append([began, None, state, True])
                return
            if last[3] or since is None or since > last[0] + 1:
                return
            first = stretches.pop()[0]  # since when it stands so was not known at first
        last = stretches[-1] if stretches else None
        if last and last[2] == state and since is not None and since <= last[1]:
            last[1], last[3] = None, abs(since - last[0]) < 2  # it stood so before the gap and stands so still
            return
        whole = since is not None and (last is None or since >= last[1])
        stretches.append([since if whole else first, None, state, whole])

    def _close(self, chat: str, t: float, seen: bool) -> None:
        last = self._chats[chat]["stretches"][-1] if chat in self._chats else None
        if last and last[1] is None:
            last[1], last[3] = t, last[3] and seen
