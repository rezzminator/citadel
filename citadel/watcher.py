"""pfm's own chat watcher kept alive: one long `pfm chat watch` over every chat of this machine, its lines handed to the fleet.

- Watcher.run: forever; one watcher process at a time. One that dies, hangs or prints a line nobody knows is logged and
  journaled with its reason, and started again after a wait that doubles up to REST_MAX; the listing holds the fleet meanwhile.
"""

from __future__ import annotations

import asyncio
import os
import time
from contextlib import aclosing
from typing import Any

from loguru import logger

from citadel.chats import ChatError, parse_watch

QUIET_SECONDS = 900  # a chat working this long without a word has gone quiet
REST, REST_MAX = 1.0, 300.0
STEADY = 600  # a watcher that lived this long starts the waits over
HANG = 60  # seconds the listing may contradict the watcher; pfm samples every 10
LOOK = 2.0


class Watcher:
    def __init__(self, chats: Any, fleet: Any, journal: Any):
        self.chats, self.fleet, self.journal = chats, fleet, journal
        self.quiet = int(os.environ.get("CITADEL_QUIET_SECONDS") or QUIET_SECONDS)
        self._known: set[tuple[str, str | None, str]] = set()  # disagreements a fresh watcher repeated: pfm's own two views, no hang

    async def run(self) -> None:
        rest, told = REST, None
        while True:
            began = time.monotonic()
            why = await self._watch()
            self.fleet.unheard()
            if time.monotonic() - began >= STEADY:
                rest, told = REST, None
            logger.warning(f"pfm's chat watcher stopped: {why}; it starts again in {rest:g} s")
            if why != told:  # once, not at every try
                self.journal.append("error", where="fleet", text=f"pfm's chat watcher stopped: {why}; it is started again")
            told = why
            await asyncio.sleep(rest)
            rest = min(rest * 2, REST_MAX)

    async def _watch(self) -> str:
        """One watcher from its start to its end; why it ended."""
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
