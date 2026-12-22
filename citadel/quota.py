"""The provider's limits: what this Citadel spent, measured against a line that moves on evidence.

- Quota: replays the journal, then follows it; per (adapter, model, limit) the entries still inside
  the window and the line. view(now) is the `quota` event's body; say(now) its sentences.
- words: the sentences of a view, for the voice's `limit` tool and `citadel status`.

The line is the published number; a refusal below it sets it to what was spent when it came (basis `refused`)
until more is served. The most one window served past the published number is kept as `highest`, never as a limit.
Every window is rolling.
shortcut: every window is rolling; a provider that resets on the clock (a daily limit at midnight) is
counted as the stricter rolling window, upgrade when an adapter needs it.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from citadel import adapter as adapters
from citadel.adapter import Refusal
from citadel.ledger import _clock, ago

Key = tuple[str, str]  # (adapter name, model id)


class _Meter:
    def __init__(self, limit: adapters.Limit):
        self.limit = limit
        self.entries: list[list[float]] = []  # [t, n], ascending by t
        self.line = limit.amount
        self.basis, self.basis_t = "published", None
        self.hold: float | None = None
        self.highest: tuple[int, float] | None = None  # the most one window served past the published figure, and when

    def inside(self, now: float) -> list[list[float]]:
        """The entries that still count at `now`: an entry counts while now - t < seconds."""
        self.entries = [e for e in self.entries if now - e[0] < self.limit.seconds]
        return self.entries

    def used(self, now: float) -> int:
        return int(sum(n for _, n in self.inside(now)))

    def add(self, t: float, n: int) -> None:
        if n <= 0:
            return
        self.entries.append([t, n])
        spent = self.used(t)
        if spent > self.limit.amount and spent > (self.highest or (0, 0))[0]:
            self.highest = (spent, t)
        if self.basis == "refused" and spent > self.line:  # it served more than it once refused: the published figure again
            self.line, self.basis, self.basis_t = self.limit.amount, "published", None

    def refused(self, t: float, retry: float | None) -> None:
        spent = self.used(t)
        if 0 < spent < self.limit.amount:  # a refusal above the published figure lifts nothing
            self.line, self.basis, self.basis_t = spent, "refused", t
        self.hold = t + retry if retry else None

    def view(self, now: float) -> dict[str, Any]:
        entries = self.inside(now)
        used = int(sum(n for _, n in entries))
        steps: list[list[float]] = []
        left = used
        for t, n in entries:
            left -= int(n)
            back = round(t + self.limit.seconds, 3)
            if steps and steps[-1][0] == back:
                steps[-1][1] = left
            else:
                steps.append([back, left])
        limit = self.limit
        return {
            "limit": limit.id,
            "label": limit.label,
            "counts": limit.counts,
            "seconds": limit.seconds,
            "published": limit.amount,
            "line": self.line,
            "basis": self.basis,
            "basis_t": self.basis_t,
            "highest": self.highest[0] if self.highest else None,
            "highest_t": self.highest[1] if self.highest else None,
            "used": used,
            "steps": steps,
            "hold": self.hold if self.hold and self.hold > now else None,
            "source": limit.source,
        }


class Quota:
    """Journal events in, meters out. `adapter` and `model` are what the engine runs now; `load` finds
    the adapter a recorded call named (the registry's `load`, replaced in tests)."""

    def __init__(self, journal: Any, adapter: Any, model: str, load: Callable[[str], Any] = adapters.load):
        self.journal, self._load = journal, load
        self.adapter, self.model = adapter, model
        self._meters: dict[Key, dict[str, _Meter]] = {}
        self._calls: dict[str, Key] = {}  # call -> what it ran on
        self._open: list[str] = []  # open calls, newest last
        # shortcut: replays every day file though only the longest window (a day) can move a meter; read
        # from the day files inside that window once the journal's start-up read gets slow.
        for event in journal.read(since=0):
            self._on(event, live=False)
        self._stop = journal.subscribe(lambda event: self._on(event, live=True))

    def close(self) -> None:
        self._stop()

    def use(self, adapter: Any, model: str) -> None:
        """The engine changed adapter or model: the view follows, and the page hears it."""
        self.adapter, self.model = adapter, model
        self._write((adapter.name, model), None)

    def view(self, now: float) -> dict[str, Any]:
        return self._view((self.adapter.name, self.model), now)

    def say(self, now: float) -> str:
        return words(self.view(now), now)

    # -- following the journal --------------------------------------------------------------------

    def _adapter(self, name: str) -> Any:
        if name == self.adapter.name:
            return self.adapter
        try:
            return self._load(name)
        except ValueError:  # an adapter a recorded call used and this install no longer has
            return None

    def _of(self, key: Key) -> dict[str, _Meter]:
        if key not in self._meters:
            found = self._adapter(key[0])
            model = found.model_of(key[1]) if found else None
            self._meters[key] = {limit.id: _Meter(limit) for limit in (model.limits if model else ())}
        return self._meters[key]

    def _view(self, key: Key, now: float) -> dict[str, Any]:
        found = self._adapter(key[0])
        return {
            "adapter": key[0],
            "provider": found.provider if found else key[0],
            "model": key[1],
            "meters": [meter.view(now) for meter in self._of(key).values()],
        }

    def _write(self, key: Key, t: float | None) -> None:
        self.journal.append("quota", **self._view(key, t or time.time()))

    def _on(self, event: dict[str, Any], live: bool) -> None:
        kind, t = event["kind"], event["t"]
        changed: Key | None = None
        if kind == "call.start":
            key = (event.get("adapter") or adapters.DEFAULT, event["model"])
            self._calls[event["call"]] = key
            self._open.append(event["call"])
            changed = key
        elif kind == "call.end":
            if event["call"] in self._open:
                self._open.remove(event["call"])
        elif kind == "usage" and event.get("call") in self._calls:
            changed = key = self._calls[event["call"]]
            found = self._adapter(key[0])
            tokens = event.get("tokens")
            if tokens is None and found:
                tokens = found.tokens(event)
            for meter in self._of(key).values():
                meter.add(t, int(tokens or 0) if meter.limit.counts == "tokens" else 1 if meter.limit.counts == "turns" else 0)
        elif kind == "session.state" and event["state"] == "ready" and event.get("call") in self._calls:
            changed = key = self._calls[event["call"]]
            for meter in self._of(key).values():
                if meter.limit.counts == "sessions":
                    meter.add(t, 1)
        elif kind == "error" and event["where"] == "voice" and self._open:
            key = self._calls[self._open[-1]]
            found = self._adapter(key[0])
            held = event.get("refusal")  # older journals hold the provider's words as the text instead
            refusal = Refusal(held["limit"], held["retry"]) if held else found.refusal(event["text"]) if found else None
            meters = self._of(key)
            if refusal and meters:
                meter = meters.get(refusal.limit or "") or max(
                    meters.values(), key=lambda m: m.used(t) / m.line if m.line else 0
                )
                meter.refused(t, refusal.retry)
                changed = key
        if live and changed:
            self._write(changed, t)


def _n(value: float) -> str:
    return f"{int(value):,}"


def _units(n: float, counts: str) -> str:
    return f"{_n(n)} {counts[:-1] if int(n) == 1 else counts}"


def words(view: dict[str, Any] | None, now: float) -> str:
    """The view's meters as sentences, one paragraph each."""
    if not view or not view["meters"]:
        return "No limits are known for this model." if view else "No limits are known."
    provider, said = view["provider"], []
    for m in view["meters"]:
        steps = [s for s in m["steps"] if s[0] > now]
        used = m["used"]
        for t, after in m["steps"]:
            if t <= now:
                used = after
        left = max(0, m["line"] - used)
        label = m["label"][0].upper() + m["label"][1:]
        line = [f"{label}: {_n(used)} used, {_n(left)} left of {_n(m['line'])}."]
        if m["basis"] == "refused":
            line.append(f"{provider} publishes {_n(m['published'])}, and refused at {_n(m['line'])} at {_clock(m['basis_t'])}.")
        else:
            line.append(f"{provider} publishes {_n(m['published'])}.")
        if m.get("highest"):
            line.append(f"The most that ever passed is {_n(m['highest'])}, at {_clock(m['highest_t'])}: not a limit.")
        if m["hold"] and m["hold"] > now:
            line.append(f"{provider} said to wait until {_clock(m['hold'])}, {ago(m['hold'] - now)} from now.")
        if steps:
            first_back = used - steps[0][1]
            if len(steps) == 1:
                line.append(f"All of it comes back in {ago(steps[0][0] - now)}.")
            else:
                line.append(
                    f"The next {_units(first_back, m['counts'])} {'comes' if int(first_back) == 1 else 'come'} back in {ago(steps[0][0] - now)}; "
                    f"all of it in {ago(steps[-1][0] - now)}."
                )
        said.append(" ".join(line))
    return "\n".join(said)
