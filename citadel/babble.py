"""Babble: transcript text the audio of a turn cannot have said. Gemini Live has been seen to end a short spoken
sentence with hundreds of characters of a text it never voiced.

- Turn: one spoken turn's audio and words; `words(piece)` splits a piece into what stays and what is cut.

The audio judges; a script the conversation has not used is only added evidence and cuts nothing by itself.
"""

from __future__ import annotations

import re
import unicodedata

PER_SECOND, SLACK = 25, 80  # characters a second of speech carries at the most (fast speech is about 20), and the room over it
LONG = 100  # a transcript piece is a few words; one this long past the audio is not speech


def _script(char: str) -> str | None:
    """The script of a letter or a vowel mark ("LATIN", "BENGALI"), None for anything else."""
    if unicodedata.category(char)[0] not in "LM":
        return None
    name = unicodedata.name(char, "").split(" ")[0]
    return None if name in ("", "COMBINING", "VARIATION") else name


class Turn:
    def __init__(self, scripts: set[str]):
        self.scripts = scripts  # the conversation's, shared by its turns
        self.seconds = 0.0
        self.chars = 0
        self.cut = False

    def words(self, piece: str) -> tuple[str, str]:
        """(kept, cut) of one transcript piece."""
        room = self.seconds * PER_SECOND + SLACK - self.chars
        keep = piece
        if len(piece) > room:
            foreign = next((i for i, char in enumerate(piece) if self.scripts and _script(char) not in (None, *self.scripts)), None)
            if self.cut or len(piece) > LONG or foreign is not None:
                sentence = re.match(r"[^.!?]*[.!?]", piece)
                keep = piece[:foreign] if foreign is not None else sentence.group() if sentence else ""
                if len(keep) > room:
                    keep = ""
        self.cut = self.cut or keep != piece
        self.chars += len(keep)
        self.scripts.update(filter(None, map(_script, keep)))
        return keep, piece[len(keep) :]
