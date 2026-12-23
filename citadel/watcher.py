"""What tells the fleet of a change as it happens, kept alive: pfm's own chat watcher, and Herdr on each machine.

- Watcher.run, Herdsman.run: forever; one at a time. One that ends is logged with its reason and started again after a
  wait that doubles up to its `rest_max`; the listing holds the fleet meanwhile.
- Watcher: one long `pfm chat watch` over every chat of this machine; it ends too when it hangs or prints a line nobody
  knows; its loss is journaled, and that it is back with the next one's first line.
- Herdsman: Herdr's readings of one machine's agents. Its loss is the log's alone: what is seen of the chats stays whole.
  It rests a minute at most, so that Herdr is read again soon after a sleep or an outage.
"""

from __future__ import annotations

import asyncio
import time
from contextlib import aclosing
from typing import Any

from loguru import logger

from citadel import faults
from citadel.chats import ChatError, parse_watch
from citadel.state import quiet_seconds

REST = 1.0
LOST = "I lost sight of your chats for a moment. I am starting to watch them again."
HANG = 60  # seconds the listing may contradict the watcher; pfm samples every 10
LOOK = 2.0


class _Kept:
    what: str  # as the log names it
    steady = 600  # one that lived this long starts the waits over
    rest_max = 300.0

    async def _watch(self) -> str:
        """One from its start to its end; why it ended."""
        raise NotImplementedError

    def _lost(self, why: str, told: str | None, rest: float) -> None:
        """It ended for `why` and starts again in `rest` seconds; `told` is the reason of the end before."""

    async def run(self) -> None:
        rest, told = REST, None
        while True:
            began = time.monotonic()
            why = await self._watch()
            if time.monotonic() - began >= self.steady:
                rest, told = REST, None
            logger.warning(f"{self.what} stopped: {why}; it starts again in {rest:g} s")
            self._lost(why, told, rest)
            told = why
            await asyncio.sleep(rest)
            rest = min(rest * 2, self.rest_max)


class Herdsman(_Kept):
    steady, rest_max = 30, 60.0

    def __init__(self, chats: Any, fleet: Any, machine: str):
        self.chats, self.fleet, self.machine = chats, fleet, machine
        self.what = f"the reading of Herdr on {machine}"
        self._read = False

    def _lost(self, why: str, told: str | None, rest: float) -> None:
        if not self._read or rest > REST:  # one lost once is first tried again: until then what it said stands
            self.fleet.unherded(self.machine)

    async def _watch(self) -> str:
        self._read = False
        try:
            async with aclosing(self.chats.herd(self.machine)) as readings:
                async for agents in readings:
                    self.fleet.herded(self.machine, agents)
                    self._read = True
            return "other sessions run"
        except ChatError as error:
            return str(error)
        except Exception as error:  # it outlives any one reading's surprise
            logger.exception(f"{self.what} failed")
            return f"{type(error).__name__}: {error}"


class Watcher(_Kept):
    what = "pfm's chat watcher"

    def __init__(self, chats: Any, fleet: Any, journal: Any):
        self.chats, self.fleet, self.journal = chats, fleet, journal
        self.quiet = quiet_seconds()
        self._reads = False  # a line came since the last loss
        self._known: set[tuple[str, str | None, str]] = set()  # disagreements a fresh watcher repeated: pfm's own two views, no hang

    def _lost(self, why: str, told: str | None, rest: float) -> None:
        self.fleet.unheard()
        if self._reads or why != told:  # once, not at every try
            self._reads = False
            faults.say(self.journal, "fleet", LOST, f"pfm's chat watcher stopped: {why}; it is started again")

    async def _watch(self) -> str:
        reading = asyncio.ensure_future(self._read())
        try:
            while not reading.done():
                await asyncio.wait({reading}, timeout=LOOK)
                wrong = None if reading.done() else self.fleet.disputed(HANG, self._known)
                if wrong:
                    self._known.add(wrong)
                    chat, said, listed = wrong
                    return f"it hangs: {chat} is {listed}, the watcher holds it {said or 'unseen'}"
            await reading
            return "it ended"
        except ChatError as error:
            return str(error)
        except Exception as error:  # the watcher outlives any one line's surprise
            logger.exception("pfm's chat watcher failed")
            return f"{type(error).__name__}: {error}"
        finally:
            reading.cancel()
            await asyncio.gather(reading, return_exceptions=True)

    async def _read(self) -> None:
        self.fleet.listen(await self.chats.here())
        async with aclosing(self.chats.watching(self.quiet)) as lines:
            async for line in lines:
                word, name, state, fields = parse_watch(line)
                if state == "working" and float(fields.get("quiet_seconds", 0)) >= self.quiet:
                    state = "quiet"
                self.fleet.heard(word, name, state, fields)
                self._reads = True
                faults.over(self.journal, "fleet", LOST)
