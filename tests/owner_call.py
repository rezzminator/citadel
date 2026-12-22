"""The exams' guard of the owner's call: a live exam shares the key's quota with his engine and can break it."""

from __future__ import annotations

import contextlib
import json
from pathlib import Path

from citadel.state import state_dir


def journalled(folder: Path) -> list[dict]:
    """The events of the journal in `folder`, oldest first."""
    found = []
    for file in sorted(folder.glob("*.jsonl")):
        for line in file.read_text(encoding="utf-8").splitlines():
            with contextlib.suppress(ValueError):  # the line being written now
                found.append(json.loads(line))
    return found


def owners_journal() -> Path | None:
    """The journal of the owner's own engine on this machine; None when it never kept one."""
    folder = state_dir() / "journal"
    return folder if any(folder.glob("*.jsonl")) else None


def respect(journal: Path | None) -> None:
    """Ends the exam while a call is open in `journal`, the folder of the owner's engine; None: nothing to respect."""
    if journal is None:
        return
    if not any(journal.glob("*.jsonl")):
        raise SystemExit(f"no journal in {journal}: whether a call is open cannot be told, so no live run")
    calls = [e["kind"] for e in journalled(journal) if e.get("kind") in ("call.start", "call.end")]
    if calls[-1:] == ["call.start"]:
        raise SystemExit(f"a call is open in {journal}: no live run while the owner is on it")
