"""The API key: read once, never shown.

- load: finds the key (GEMINI_API_KEY, else the key file) and remembers it for redact.
- parse: the key out of a file's text, a bare key or an env-style `API_KEY=` line.
- redact: the one door every log line and journal line passes before it is written.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

_value = ""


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


def load(state_dir: Path) -> str:
    """The key, from GEMINI_API_KEY or the key file; raises KeyMissing naming both places."""
    global _value
    path = Path(os.environ.get("CITADEL_KEY_FILE") or state_dir / "gemini.key").expanduser()
    raw = os.environ.get("GEMINI_API_KEY", "")
    if not raw.strip():
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as error:
            raise KeyMissing(
                f"no API key: set GEMINI_API_KEY, or put the key in {path} ({error.strerror})"
            ) from None
    found = parse(raw)
    if not found:
        raise KeyMissing(
            f"no API key: GEMINI_API_KEY or {path} must hold the bare key or a line API_KEY=..."
        )
    _value = found
    return found


def redact(text: str) -> str:
    """`text` with the loaded key's value replaced by [key]."""
    return text.replace(_value, "[key]") if _value else text
