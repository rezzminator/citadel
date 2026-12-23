"""The event contract: every kind of event Citadel records, and each kind's fields.

- make: the one constructor; refuses an unknown kind, a missing or extra field, a wrong type.
- KINDS: kind -> field -> accepted types; NULL among them marks a field that may be null.
- CHOICES: the fields that take one word of a fixed set.
- ROW, check_row: a fleet row.
- EXAMPLES: one filled event per kind.
- text_of: the words an event carries, which recall searches.

An event on disk is {"seq": 412, "t": 1766338801.204, "kind": "deed.start", ...the kind's fields};
the journal assigns seq and t.
"""

from __future__ import annotations

import json
from typing import Any


class ContractError(ValueError):
    """An event that breaks the contract."""


NULL = type(None)
_S, _I, _B, _N = (str,), (int,), (bool,), (int, float)
_SN, _IN, _NN = (str, NULL), (int, NULL), (int, float, NULL)

KINDS: dict[str, dict[str, tuple[type, ...]]] = {
    "engine.start": {"version": _S, "pid": _I, "port": _I},
    "engine.stop": {"reason": _S},
    "call.start": {"call": _S, "lane": _S, "adapter": _S, "mode": _S, "model": _S, "voice": _S, "context": _I, "trigger": _I},
    "call.end": {"call": _S, "reason": _S},
    "call.voice": {"call": _S, "voice": _S},
    "session.state": {"call": _S, "state": _S, "detail": _SN},
    "user.speaking": {"call": _S, "on": _B},
    "user.words": {"call": _S, "turn": _I, "text": _S, "add": _S, "final": _B},
    "user.echo": {"call": _S, "turn": _I, "text": _S},  # a line heard as his that was the voice heard back: not kept
    "user.typed": {"call": _S, "turn": _I, "text": _S},
    "voice.speaking": {"call": _S, "turn": _I, "on": _B},
    "voice.words": {"call": _S, "turn": _I, "text": _S, "add": _S},
    "voice.thought": {"call": _S, "turn": _I, "text": _S},
    "interrupt": {"call": _S, "turn": _I},
    "deed.start": {"call": _S, "deed": _I, "tool": _S, "args": (dict,), "chat": _SN},
    "deed.end": {
        "call": _S,
        "deed": _I,
        "tool": _S,
        "ok": _B,
        "seconds": _N,
        "result": _S,
        "full": _SN,
        "error": _SN,
    },
    "usage": {
        "call": _S,
        "prompt": _I,
        "completion": _I,
        "reasoning": _IN,
        "audio_in": _IN,
        "audio_out": _IN,
        "window": _I,
        "tokens": _I,
    },
    "memory.order": {"op": _S, "n": _I, "text": _SN},
    "memory.write": {"name": _S, "line": _S, "about": _SN, "by": _S},  # a memory written or corrected
    "memory.forget": {"name": _S, "by": _S},
    "memory.gist": {"chat": _S, "text": _S, "call": _S, "turn": _I, "shared": _B},
    "memory.anchor": {"call": _S, "reason": _S, "chars": _I, "window": _IN},
    "memory.map": {"call": _S, "chars": _I, "window": _IN},  # the changed fleet map went into the open session; no anchor, which the page shows and sounds
    "memory.frontier": {"lane": _S, "op": _S, "section": _S, "n": _I, "title": _SN, "text": _SN, "by": _S},
    "memory.compact": {"lane": _S, "call": _SN, "add": _I, "edit": _I, "remove": _I, "window": _IN, "chars": _I},
    "lanes": {"lanes": (list,), "focused": _S, "muted": _B},
    "memory.reset": {"lane": _S, "items": _I},  # he started the lane over: its frontier emptied, `items` set aside
    "hearing": {"call": _S, "state": _S, "microphone": _SN, "level": _NN, "text": _S},  # what the engine receives from his microphone changed; its level is in dB
    "hearing.minute": {"call": _S, "microphone": _SN, "quietest": _N, "loudest": _N},  # the levels (dB) of a minute's sound, or of what came before the call or the microphone changed
    "watch": {"chat": _S, "on": _B, "by": _S},
    "point": {"chat": _SN},
    "fleet.snapshot": {"chats": (list,), "failures": (list,)},
    "fleet.change": {"chat": _S, "row": (dict, NULL), "changed": (list,)},
    "fleet.fault": {"machine": _S, "error": _SN},
    # who messaged whom in the last day: links [{from, to, kind call|spawn, count, last, text}] between chats listed
    # now (`citadel` is Citadel), messages this hour by project, messages with an end no chat listed, why none could be read
    "fleet.links": {"links": (list,), "hour": (dict,), "unplaced": _I, "gone": (list,), "fault": _SN},
    "chat.answered": {"chat": _S, "head": _S, "chars": _I, "seconds": _NN, "watched": _B},
    "chat.halted": {"chat": _S, "how": _S, "text": _S},  # a turn that ended, or stands, without an answer; text: its question or error
    "news": {"call": _S, "text": _S, "aloud": _B},  # changes given to the voice; aloud: to pass on
    "news.level": {"chat": _SN, "level": _S},  # chat None: every chat
    "chat.renamed": {"chat": _S, "now": _S},  # both machine:name
    "chat.told": {"sender": _S, "text": _S},
    "error": {"where": _S, "text": _S},
    "quota": {"adapter": _S, "provider": _S, "model": _S, "meters": (list,)},
}

_OPS = {"add", "edit", "remove"}
CHOICES: dict[tuple[str, str], set[str]] = {
    ("call.start", "mode"): {"audio", "text"},
    ("session.state", "state"): {"connecting", "ready", "reconnecting", "lost"},
    ("memory.order", "op"): _OPS,
    ("memory.write", "by"): {"voice", "compaction"},
    ("memory.forget", "by"): {"voice", "page"},
    ("memory.anchor", "reason"): {"start", "window", "manual", "fresh"},  # fresh: a session started anew behind an open call (a lane switch, a compaction)
    ("memory.frontier", "op"): _OPS | {"next"},
    ("memory.frontier", "section"): {"goals", "decisions", "findings", "done", "waiting", "next"},
    ("memory.frontier", "by"): {"voice", "compaction"},
    ("hearing", "state"): {"well", "silent", "roaring", "quiet", "deaf"},
    ("watch", "by"): {"voice", "page", "engine"},
    ("chat.halted", "how"): {"waits", "quiet", "error", "died", "unread"},
    ("news.level", "level"): {"all", "needs", "none"},
}

# id is always machine:name; state is the chat layer's own word; since is when a working chat's turn began, else when
# the chat last answered or changed, null when unknown; work is the transcript's size in bytes where it can be read.
ROW: dict[str, tuple[type, ...]] = {
    "id": _S,
    "machine": _S,
    "name": _S,
    "state": _S,
    "dir": _SN,
    "project": _SN,
    "engine": _SN,
    "model": _SN,
    "last_prompt": _SN,
    "since": _NN,
    "work": _IN,
}
# a row pfm gave an id has `key` (the machine and that id, kept through a new name) and `session` (its terminal's, kept
# through a new id); one without a name is `nameless`; `seen` is false for a finished turn he has not looked at in his
# terminal, absent when Herdr does not hold the chat
ROW_OPTIONAL: dict[str, tuple[type, ...]] = {"key": _S, "session": _S, "nameless": _B, "seen": _B}

_ROW = {
    "id": "machine-two:alpha",
    "machine": "machine-two",
    "name": "alpha",
    "state": "working",
    "dir": "~/projects/x",
    "project": "x",
    "engine": "cc",
    "model": "some-model",
    "last_prompt": "Split the export by month.",
    "since": 1766338000.0,
    "work": 48211,
}

EXAMPLES: dict[str, dict[str, Any]] = {
    "engine.start": {"version": "0.1.0", "pid": 4242, "port": 4711},
    "engine.stop": {"reason": "stop"},
    "call.start": {
        "call": "c-1",
        "lane": "main",
        "adapter": "some-adapter",
        "mode": "audio",
        "model": "models/some-live",
        "voice": "Calm",
        "context": 131072,
        "trigger": 104857,
    },
    "call.end": {"call": "c-1", "reason": "hangup"},
    "call.voice": {"call": "c-1", "voice": "Calm"},
    "session.state": {"call": "c-1", "state": "ready", "detail": None},
    "user.speaking": {"call": "c-1", "on": True},
    "user.echo": {"call": "c-1", "turn": 2, "text": "the export is split by month"},
    "user.words": {"call": "c-1", "turn": 1, "text": "which chats", "add": " chats", "final": False},
    "user.typed": {"call": "c-1", "turn": 3, "text": "read alpha"},
    "voice.speaking": {"call": "c-1", "turn": 2, "on": True},
    "voice.words": {"call": "c-1", "turn": 2, "text": "Two are", "add": " are"},
    "voice.thought": {"call": "c-1", "turn": 2, "text": "He wants the list first."},
    "interrupt": {"call": "c-1", "turn": 2},
    "deed.start": {
        "call": "c-1",
        "deed": 1,
        "tool": "chat_read",
        "args": {"chat": "alpha", "what": "last"},
        "chat": "mac:alpha",
    },
    "deed.end": {
        "call": "c-1",
        "deed": 1,
        "tool": "chat_read",
        "ok": True,
        "seconds": 0.7,
        "result": "The export is split by month.",
        "full": None,
        "error": None,
    },
    "usage": {
        "call": "c-1",
        "prompt": 5120,
        "completion": 210,
        "reasoning": None,
        "audio_in": 96,
        "audio_out": 180,
        "window": 5120,
        "tokens": 5330,
    },
    "memory.order": {"op": "add", "n": 1, "text": "Answer in one or two short sentences."},
    "memory.write": {"name": "Export by month", "line": "He wants the export split by month, never by week.", "about": "alpha", "by": "voice"},
    "memory.forget": {"name": "Export by month", "by": "voice"},
    "memory.gist": {
        "chat": "mac:alpha",
        "text": "Alpha finished the export.",
        "call": "c-1",
        "turn": 4,
        "shared": False,
    },
    "memory.anchor": {"call": "c-1", "reason": "start", "chars": 5200, "window": None},
    "memory.map": {"call": "c-1", "chars": 1548, "window": 9800},
    "memory.frontier": {"lane": "main", "op": "add", "section": "goals", "n": 1, "title": "Export by month", "text": "Split the export by month.", "by": "voice"},
    "memory.compact": {"lane": "main", "call": "c-1", "add": 3, "edit": 2, "remove": 1, "window": 92400, "chars": 9800},
    "lanes": {"lanes": [{"id": "main", "name": "Citadel", "waiting": 0, "memory": 3}], "focused": "main", "muted": False},
    "memory.reset": {"lane": "main", "items": 7},
    "hearing": {"call": "c-1", "state": "silent", "microphone": "Desk Microphone", "level": -120.0, "text": "Desk Microphone gives no sound at all."},
    "hearing.minute": {"call": "c-1", "microphone": "Desk Microphone", "quietest": -66.2, "loudest": -31.0},
    "watch": {"chat": "mac:alpha", "on": True, "by": "voice"},
    "point": {"chat": None},
    "fleet.snapshot": {
        "chats": [_ROW],
        "failures": [{"machine": "machine-three", "error": "timed out"}],
    },
    "fleet.change": {"chat": "machine-two:alpha", "row": _ROW, "changed": ["state"]},
    "fleet.fault": {"machine": "machine-three", "error": "timed out"},
    "fleet.links": {
        "links": [{"from": "citadel", "to": "machine-two:alpha", "kind": "call", "count": 3, "last": 1766338000, "text": "Split the export by month."}],
        "hour": {"x": 3},
        "unplaced": 1,
        "gone": [],
        "fault": None,
    },
    "chat.answered": {
        "chat": "mac:alpha",
        "head": "The export is split by month.",
        "chars": 2210,
        "seconds": 95.0,
        "watched": True,
    },
    "chat.halted": {"chat": "mac:alpha", "how": "waits", "text": "By month or by week?"},
    "news": {"call": "c-20261221-183957", "text": "News: alpha waits on him: By month or by week?", "aloud": True},
    "news.level": {"chat": "mac:alpha", "level": "none"},
    "chat.renamed": {"chat": "mac:alpha", "now": "mac:exports"},
    "chat.told": {"sender": "alpha", "text": "The deploy needs your go."},
    "error": {"where": "fleet", "text": "The chat list could not be read: timed out."},
    "quota": {
        "adapter": "some-adapter",
        "provider": "Some Provider",
        "model": "models/some-live",
        "meters": [
            {
                "limit": "tokens-minute",
                "label": "tokens a minute",
                "counts": "tokens",
                "seconds": 60,
                "published": 65000,
                "line": 149838,
                "basis": "passed",
                "basis_t": 1766338861.3,
                "used": 149838,
                "steps": [[1766338878.2, 73905], [1766338921.3, 0]],
                "hold": None,
                "source": "Some Provider's rate-limit page, read 2026-12-21",
            }
        ],
    },
}


# Fields an event may leave out. `refusal`: {"limit", "retry"} of a provider's refusal, for the limit meter.
# `over`: the trouble this sentence told of has ended.
OPTIONAL: dict[str, dict[str, tuple[type, ...]]] = {"error": {"refusal": (dict,), "over": (bool,)}}


def _fits(value: Any, types: tuple[type, ...]) -> bool:
    if isinstance(value, bool):  # a bool is an int to Python, never to the contract
        return bool in types
    return isinstance(value, types)


def _check(what: str, spec: dict[str, tuple[type, ...]], fields: dict[str, Any]) -> None:
    missing = sorted(set(spec) - set(fields))
    if missing:
        raise ContractError(f"{what}: missing {missing}")
    extra = sorted(set(fields) - set(spec))
    if extra:
        raise ContractError(f"{what}: not in the contract {extra}")
    for name, types in spec.items():
        value = fields[name]
        if not _fits(value, types):
            wanted = " or ".join(t.__name__ for t in types)
            raise ContractError(f"{what}.{name}: {type(value).__name__} is not {wanted}")
        allowed = CHOICES.get((what, name))
        if allowed and value not in allowed:
            raise ContractError(f"{what}.{name}: {value!r} is not one of {sorted(allowed)}")


def check_row(row: dict[str, Any]) -> None:
    """Raises ContractError unless `row` is a fleet row."""
    _check("fleet row", {**ROW, **{name: types for name, types in ROW_OPTIONAL.items() if name in row}}, row)


def make(kind: str, **fields: Any) -> dict[str, Any]:
    """The event of `kind` with `fields`, in the contract's field order; raises ContractError."""
    spec = KINDS.get(kind)
    if spec is None:
        raise ContractError(f"unknown event kind {kind!r}")
    optional = {name: types for name, types in OPTIONAL.get(kind, {}).items() if name in fields}
    spec = {**spec, **optional}
    _check(kind, spec, fields)
    if kind == "fleet.snapshot":
        for row in fields["chats"]:
            check_row(row)
    if kind == "fleet.change" and fields["row"] is not None:
        check_row(fields["row"])
    return {"kind": kind, **{name: fields[name] for name in spec}}


def text_of(event: dict[str, Any]) -> str | None:
    """The words `event` carries, or None when it carries none worth recalling."""
    kind = event["kind"]
    if kind == "user.words":
        return event["text"] if event["final"] else None
    if kind == "error" and event.get("over"):
        return None
    if kind in ("user.typed", "voice.words", "voice.thought", "chat.told", "chat.halted", "news", "error", "memory.gist"):
        return event["text"]
    if kind in ("memory.order", "memory.note"):  # notes: journals from before the memories hold them
        return event["text"]
    if kind == "memory.frontier":
        return event["text"] and f"{event['title']}: {event['text']}"
    if kind == "deed.start":
        return f"{event['tool']} {json.dumps(event['args'], ensure_ascii=False)}"
    if kind == "deed.end":
        return event["full"] or event["result"]
    if kind == "chat.answered":
        return event["head"]
    return None
