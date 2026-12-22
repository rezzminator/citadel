"""The signature under every message Citadel sends to a chat: who wrote it, how, and the way back to the owner's ear.

- signed: his words, a blank line, then the signature; the receiver is a chat called `name`.
- WayBack: how that chat reaches `citadel tell`: HERE (on this machine), WayBack(host) (over ssh to this machine),
  or NONE, where it answers in its own final message.
- OPENING: the signature's first words; the Claude Code plugin knows a message of Citadel by them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

TOOL = "mcp__citadel__tell_owner"
OPENING = "— Citadel, the owner's voice command center"
WHO = (
    f"{OPENING}. He said this aloud and it was transcribed: a strange word may be misheard, "
    'and "you" may mean Citadel\'s voice. He listens and does not read: '
)
FORM = "the result, a blocker, or a question only he can settle, in one or two plain spoken sentences, no paths or ids."


@dataclass(frozen=True)
class WayBack:
    host: str | None = None  # the ssh host that is this machine, as the chat's machine knows it
    none: bool = False


HERE = WayBack()
NONE = WayBack(none=True)


def _route(name: str, way: WayBack) -> str:
    said = re.sub(r"[^\w .:/@+-]", "", name)  # inside two layers of shell quotes
    if way.none:
        return f"end your turn with your answer as its final message, which Citadel reads and tells him: {FORM}"
    if way.host:
        return f"tell him by this shell command: echo \"…\" | ssh {way.host} \"~/.local/bin/citadel tell --from '{said}' -\". Tell him {FORM}"
    return f"tell him with the tool {TOOL}, or, only if you have no such tool, by the shell command: citadel tell --from '{said}' \"…\". Tell him {FORM}"


def signed(words: str, name: str, way: WayBack) -> str:
    if re.match(r"\s*[^\w\s\"'“‘(\[]", words):  # a first character such as / ! # - is a command to a composer or a flag to pfm
        words = f"He said: {words.strip()}"
    return f"{words}\n\n{WHO}{_route(name, way)}"
