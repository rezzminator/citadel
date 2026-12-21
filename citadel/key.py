"""The API key: read once, never shown.

- load: finds the adapter's key (its env variable, else the key file) and remembers it for redact.
- parse: the key out of a file's text, a bare key or an env-style `API_KEY=` line.
- redact: the one door every log line and journal line passes before it is written.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

_values: set[str] = set()  # every key loaded in this process: an open call may still use one the settings replaced


class KeyMissing(RuntimeError):
    """No usable key was found; the message names where one may live."""


def parse(raw: str) -> str:
    """The key in `raw`, or "" when it holds none."""
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    for line in lines:
        if line.startswith("API_KEY="):
            return line[len("API_KEY=") :].strip().strip("\"'")
    if len(lines) == 1 and not re.search(r"\s", lines[0]) and not re.match(r"[A-Za-z_]+=", lines[0]):
        return lines[0]
    return ""


def load(state_dir: Path, adapter: Any) -> str:
    """The adapter's key, from its `key_env` variable, else CITADEL_KEY_FILE, else {state}/{adapter.name}.key;
    raises KeyMissing naming the places."""
    path = Path(os.environ.get("CITADEL_KEY_FILE") or state_dir / f"{adapter.name}.key").expanduser()
    raw = os.environ.get(adapter.key_env, "") if adapter.key_env else ""
    places = f"{adapter.key_env} or {path}" if adapter.key_env else str(path)
    if not raw.strip():
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as error:
            raise KeyMissing(
                (f"no API key: set {adapter.key_env}, or put the key in {path} ({error.strerror})" if adapter.key_env
                 else f"no API key: put the key in {path} ({error.strerror})")
            ) from None
    found = parse(raw)
    if not found:
        raise KeyMissing(
            f"no API key: {places} must hold the bare key or a line API_KEY=..."
        )
    _values.add(found)
    return found


def redact(text: str) -> str:
    """`text` with every loaded key's value replaced by [key]."""
    for value in sorted(_values, key=len, reverse=True):  # a key inside another is replaced after it
        text = text.replace(value, "[key]")
    return text
