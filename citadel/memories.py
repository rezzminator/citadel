"""The memories: what the voice knows beyond one conversation, shared by every tab and call, one Markdown file each.

- Memories: the store, `{directory}/{name}.md`; the only code that reads or writes those files.
- Memories.write, open, forget: the three memory tools' doors; page and compaction use the same ones.
- Memories.index: one line a memory, newest use first, within INDEX_CAP: what every session starts with.
- Memories.search: the memories holding a query's words, for recall and for an open that names none.
- Memories.heard, heard_set: how far into the journal each lane was read for memories (citadel/remember.py).
- secret: whether a text looks like it holds a password, key or token; write refuses it.

A file is a header between `---` lines (name, line, about, written, changed, opened), then the full text. The
owner may edit one by hand: it is taken as it stands, lines he added to the header stay, and a file that cannot
be read is named and skipped. Nothing is deleted: a forgotten memory moves to forgotten/, a replaced text to replaced/.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from citadel import chats, key

LINE_CAP, TEXT_CAP, INDEX_CAP = 120, 4000, 4000
NAME_CAP = 60
HITS = 10  # memories a search by words lists
NEAR = 0.8  # how alike a spoken name and a memory's name must be to mean it
STAMPS = ("written", "changed", "opened")
HEADING = "Your memories, one line each, newest use first; memory_open gives the whole text:"
_FILE = re.compile(r"---[ \t]*\n(.*?)\n---[ \t]*(?:\n(.*))?\Z", re.S)

# shortcut: told by these shapes, so a secret said in plain words may pass and a harmless long code may be refused; upgrade when either is seen.
_SECRETS = (
    re.compile(r"\b(?:sk|pk|rk)[-_][\w-]{12,}|\bgh[pousr]_\w{16,}|\bgithub_pat_\w{16,}|\bglpat-[\w-]{16,}|\bxox[abprs]-[\w-]{10,}|\bA[KS]IA[0-9A-Z]{12,}|\bAIza[\w-]{20,}|\beyJ[\w-]{8,}\.[\w-]+|-----BEGIN [A-Z ]*PRIVATE KEY"),
    re.compile(r"(?=[A-Za-z0-9_+=]*[a-z])(?=[A-Za-z0-9_+=]*[A-Z])(?=[A-Za-z0-9_+=]*\d)[A-Za-z0-9_+=]{24,}"),  # upper, lower and digits in one long word
    re.compile(r"\b(?!(?:[0-9a-f]{40})\b)[0-9a-f]{32,}\b"),  # long hex; 40 characters are a commit's name
    re.compile(
        r"\b(?:pass(?:word|wort|code|phrase)|passwd)\b(?:\s+(?:for|of|to|on)\s[^.\n]{1,40}?)?\s*(?:\bis\b|\bist\b|\bwas\b|:|=)\s*"
        r"(?!(?:in|kept|stored|saved|at|on|under|not|never|with|the|too|wrong|expired|changed)\b)\S+", re.I),
    re.compile(r"\b(?:api[ -]?key|access[ -]?key|secret[ -]?key|private[ -]?key|secret|token|pin(?: code)?)\b(?:\s+(?:for|of|to|on)\s[^.\n]{1,40}?)?\s*(?:\bis\b|\bist\b|:|=)\s*(?=\S*\d)[^\s,.]{4,}", re.I),
)


def secret(text: str) -> bool:
    return key.redact(text) != text or any(shape.search(text) for shape in _SECRETS)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def slug(name: str) -> str:
    """What makes two names the same memory, and the file's name: the words in lower case, joined by hyphens."""
    return "-".join(re.findall(r"\w+", name.lower()))


def _flat(text: Any) -> str:
    return " ".join(str(text or "").split())


def _words(text: str) -> list[str]:
    return [word for word in re.findall(r"\w+", text.lower()) if len(word) > 2]


@dataclass
class Kept:
    """One memory as its file holds it."""

    path: Path
    head: dict[str, str]
    text: str
    mtime: int = 0

    @property
    def name(self) -> str:
        return self.head["name"]

    @property
    def line(self) -> str:
        return self.head["line"]

    @property
    def about(self) -> str:
        return self.head.get("about", "")

    def stamp(self, field: str) -> float:
        """The header's time as seconds; the file's own time where the header holds none that reads."""
        try:
            return datetime.fromisoformat(self.head.get(field, "")).timestamp()
        except ValueError:
            return self.mtime / 1e9 if field == "changed" else 0.0

    @property
    def used(self) -> tuple[float, int]:
        return max(self.stamp(field) for field in STAMPS), self.mtime

    def shown(self) -> str:
        """The memory's index line."""
        line = self.line if len(self.line) <= LINE_CAP else self.line[: LINE_CAP - 1] + "…"
        return f"- {self.name}{f' ({self.about})' if self.about else ''}: {line}"

    def whole(self) -> str:
        """The memory as the voice reads it."""
        dates = f"written {self.head.get('written', '')[:10] or 'by hand'}, changed {datetime.fromtimestamp(self.stamp('changed')).date()}"
        return f"{self.name}{f' ({self.about})' if self.about else ''}, {dates}:\n{self.line}\n\n{self.text}"

    def view(self) -> dict[str, Any]:
        """The memory's line for the page."""
        return {"name": self.name, "line": self.line, "about": self.about or None, "t": self.used[0]}


def _read(path: Path) -> Kept:
    """The memory `path` holds; ValueError says what is wrong with it."""
    try:
        raw, mtime = path.read_text(encoding="utf-8-sig"), path.stat().st_mtime_ns
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"it cannot be read ({error})") from error
    found = _FILE.match(raw)
    if not found:
        raise ValueError("it has no header between --- lines")
    head: dict[str, str] = {}
    for row in found[1].splitlines():
        field, colon, value = row.partition(":")
        if row.strip():
            if not colon:
                raise ValueError(f"its header line {row.strip()!r} has no colon")
            head[field.strip()] = value.strip()
    if not head.get("line"):
        raise ValueError("its header holds no line")
    head["name"] = head.get("name") or path.stem.replace("-", " ")
    return Kept(path, head, (found[2] or "").strip("\n"), mtime)


class Memories:
    def __init__(self, journal: Any, directory: Path):
        self.journal = journal
        self.directory = Path(directory)
        self.looks: dict[str, Any] = {}  # lane -> the look over its words under way (citadel.remember.start)
        self._lock = threading.RLock()
        journal.subscribe(self._on_event)

    def _on_event(self, event: dict[str, Any]) -> None:
        """A chat renamed, by the tool or outside it: its memories follow the words for it."""
        if event["kind"] == "chat.renamed" and chats.called(event["chat"]) != chats.called(event["now"]):
            self.renamed(chats.called(event["chat"]), chats.called(event["now"]))

    # -- the files -----------------------------------------------------------------------------------

    def all(self) -> tuple[list[Kept], list[tuple[str, str]]]:
        """Every memory, newest use first, and every file that is none: (file name, why)."""
        kept, broken = [], []
        for path in sorted(self.directory.glob("*.md")):
            try:
                kept.append(_read(path))
            except ValueError as error:
                broken.append((path.name, str(error)))
        return sorted(kept, key=lambda one: one.used, reverse=True), broken

    def get(self, name: str) -> Kept | None:
        """The memory of exactly this name, in any case and punctuation."""
        return next((one for one in self.all()[0] if slug(one.name) == slug(name)), None)

    def _put(self, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as file:
            file.write(text)
        os.replace(temp, path)

    def _save(self, kept: Kept) -> None:
        head = "\n".join(f"{field}: {value}" for field, value in kept.head.items())
        self._put(kept.path, f"---\n{head}\n---\n\n{kept.text}\n")

    @staticmethod
    def _free(directory: Path, stem: str) -> Path:
        """A file of `stem` that is not there yet: a broken file is never written over."""
        path, n = directory / f"{stem}.md", 2
        while path.exists():
            path, n = directory / f"{stem}-{n}.md", n + 1
        return path

    def _aside(self, kept: Kept, folder: str) -> None:
        self._put(self._free(self.directory / folder, kept.path.stem), kept.path.read_text(encoding="utf-8-sig"))

    # -- the three doors -----------------------------------------------------------------------------

    def write(self, name: str, line: str, text: str = "", about: str = "", by: str = "voice") -> Kept:
        """A memory written, or the one of that name replaced (its old text set aside, its `about` kept unless given).
        A line over LINE_CAP is cut and stands whole in the text. ValueError says why nothing was written."""
        name, line, text, about = _flat(name), _flat(line), str(text or "").strip(), _flat(about)
        if not 2 <= len(slug(name).split("-")) <= 5 or len(name) > NAME_CAP:
            raise ValueError("Not written: a memory's name is 2 to 5 words.")
        if not line:
            raise ValueError("Not written: a memory needs its one line.")
        if secret("\n".join((name, line, text, about))):
            raise ValueError("Not written: it looks like it holds a password, key or token. Those are never kept; write where it is kept instead.")
        if len(line) > LINE_CAP:
            text = text if line in text else f"{line}\n\n{text}".strip()
            line = line[: LINE_CAP - 1].rsplit(" ", 1)[0] + "…"
        text = text or line
        if len(text) > TEXT_CAP:
            raise ValueError(f"Not written: the text has {len(text)} characters; a memory holds at most {TEXT_CAP}.")
        with self._lock:
            old, now = self.get(name), _now()
            if old and (old.line, old.text, old.about) == (line, text, about or old.about):
                return old
            if old:
                self._aside(old, "replaced")
                kept = Kept(old.path, {**old.head, "line": line, "about": about or old.about, "changed": now}, text)
            else:
                kept = Kept(self._free(self.directory, slug(name)), {"name": name, "line": line, "about": about, "written": now, "changed": now, "opened": ""}, text)
            self._save(kept)
            self.journal.append("memory.write", name=kept.name, line=line, about=kept.about or None, by=by)
            return kept

    def open(self, words: str) -> Kept | list[Kept]:
        """The memory `words` name, marked as opened; else those that hold the words, best first."""
        with self._lock:
            found = self._named(words)
            hits = [] if found else self.search(words)
            if len(hits) == 1:
                found = hits[0]
            if not found:
                return hits
            found.head["opened"] = _now()
            self._save(found)
            return found

    def _named(self, words: str) -> Kept | None:
        """The memory whose name is `words`, else the only one whose name holds them all, else the most alike."""
        kept, asked = self.all()[0], slug(words)
        if not asked:
            return None
        names = {slug(one.name): one for one in reversed(kept)}
        if asked in names:
            return names[asked]
        holding = [one for name, one in names.items() if set(asked.split("-")) <= set(name.split("-"))]
        if len(holding) == 1:
            return holding[0]
        near = difflib.get_close_matches(asked, names, 1, NEAR)
        return names[near[0]] if near else None

    def search(self, query: str) -> list[Kept]:
        """The memories holding words of `query` in name, line, about or text: the most words first, then newest use."""
        words = set(_words(query))
        scored = []
        for one in self.all()[0]:
            held = f"{one.name}\n{one.line}\n{one.about}\n{one.text}".lower()
            scored.append((sum(word in held for word in words), one))
        return [one for points, one in sorted(scored, key=lambda pair: -pair[0]) if points][:HITS]

    def forget(self, name: str, by: str = "voice") -> Kept:
        """The memory moved to forgotten/. KeyError: none has that name."""
        with self._lock:
            found = self._named(name)
            if not found:
                raise KeyError(name)
            self._aside(found, "forgotten")
            found.path.unlink()
            self.journal.append("memory.forget", name=found.name, by=by)
            return found

    def renamed(self, old: str, now: str) -> None:
        """The memories about chat `old` follow it to its new name."""
        with self._lock:
            for one in self.all()[0]:
                if one.about and one.about.lower() == old.lower():
                    one.head["about"] = now
                    self._save(one)

    # -- what reads them -----------------------------------------------------------------------------

    def index(self) -> list[str]:
        """The start text's lines: the heading, a line a memory, how many did not fit, the files that cannot be read."""
        kept, broken = self.all()
        tail = [f"(Memory files that cannot be read, tell him when he asks about them: {', '.join(name for name, _ in broken)[:300]})"] if broken else []
        if not kept:
            return tail
        room = INDEX_CAP - sum(len(line) + 1 for line in (HEADING, *tail)) - 80  # 80: the line counting the rest
        lines: list[str] = []
        for one in kept:
            shown = one.shown()
            room -= len(shown) + 1
            if room < 0:
                break
            lines.append(shown)
        rest = len(kept) - len(lines)
        return [HEADING, *lines, *([f"({rest} more: memory_open with words finds them)"] if rest else []), *tail]

    def forgotten(self) -> list[Kept]:
        """What was forgotten and not written again, newest first."""
        found = []
        for path in sorted((self.directory / "forgotten").glob("*.md"), key=lambda p: p.stat().st_mtime_ns, reverse=True):
            try:
                found.append(_read(path))
            except ValueError:  # it was read when it was set aside; a hand broke it since, and it is no memory
                continue
        held = {slug(one.name) for one in self.all()[0]}
        return [one for one in found if slug(one.name) not in held]

    def changed_since(self, t: float) -> bool:
        """Whether a memory was written, corrected or forgotten after time `t`; the header's times are whole seconds."""
        aside = [path.stat().st_mtime for path in (self.directory / "forgotten").glob("*.md")]
        return any(at + 1 > t for at in [*aside, *(one.stamp("changed") for one in self.all()[0])])

    def heard(self) -> dict[str, int]:
        """The journal seq up to which each lane was read for memories."""
        try:
            return json.loads((self.directory / ".heard.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except ValueError:  # torn: each lane is read from its last compaction again
            return {}

    def heard_set(self, lane: str, seq: int) -> None:
        with self._lock:
            self._put(self.directory / ".heard.json", json.dumps({**self.heard(), lane: seq}))
