"""What reaches the page when something fails: one plain sentence; the raw error goes to the engine log alone.

- cause: why a call to the provider failed, in words a non-programmer reads.
- log: the raw error to the engine log; hands back the sentence, for a place that shows it itself.
- say: journals the sentence as an `error` event and logs the raw error. The same sentence is journaled once
  a minute, so two failures of one cause at one moment show once.
- over: journals that the trouble a said sentence told of, or all of one place, has ended; the page takes its alarm down.
"""

from __future__ import annotations

import re
import time
import weakref
from typing import Any

from loguru import logger

from citadel import key

ONCE = 60.0  # seconds the same sentence is not journaled again
_said: weakref.WeakKeyDictionary[Any, dict[tuple[str, str], float]] = weakref.WeakKeyDictionary()  # journal -> (where, sentence) -> when
_TROUBLE = re.compile(r"\b(500|502|503|504)\b|unavailable|overloaded|internal error", re.I)
_REACH = re.compile(r"timeout|timed out|connect|network|resolve|unreachable", re.I)


def cause(adapter: Any, raw: str) -> str:
    provider = getattr(adapter, "provider", "the provider")
    refusal = getattr(adapter, "refusal", None)
    if refusal and refusal(raw) is not None:
        return f"{provider}'s free limit is used up for now"
    if _TROUBLE.search(raw):
        return f"{provider} is having trouble right now"
    if _REACH.search(raw):
        return f"{provider} cannot be reached right now"
    return "something went wrong"


def log(where: str, sentence: str, raw: str) -> str:
    logger.warning(key.redact(f"{where}: {raw}"))
    return sentence


def say(journal: Any, where: str, sentence: str, raw: str, **fields: Any) -> None:
    log(where, sentence, raw)
    said, now = _said.setdefault(journal, {}), time.monotonic()
    if now - said.get((where, sentence), float("-inf")) >= ONCE:
        said[where, sentence] = now
        journal.append("error", where=where, text=sentence, **fields)


def over(journal: Any, where: str, sentence: str | None = None) -> None:
    """`sentence`, or without one all that `where` said. Nothing is journaled for one never said, or said over already."""
    said = _said.get(journal, {})
    for one in [one for one in said if one[0] == where and sentence in (None, one[1])]:
        del said[one]
        journal.append("error", where=where, text=one[1], over=True)


def notes(adapter: Any, raw: str) -> str:
    """The sentence for a lane's notes that could not be brought up to date: compaction's and the memories' alike."""
    return f"My notes of this talk are not updated yet: {cause(adapter, raw)}. I try again by myself."
