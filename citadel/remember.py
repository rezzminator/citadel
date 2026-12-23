"""The safety net under the voice's own memory writing: one text-model call each time a lane is compacted.

- start: begins the call beside the compaction and returns its task; it outlives a compaction that failed or gave up.
- settle: waits for that task a bounded time, so the wake that follows holds what it wrote.
- SYSTEM, SCHEMA: its prompt and the answer's shape; apply: the answer turned into writes, each held to its quote.

It writes and corrects memories, and never forgets one. A failure is journaled as an `error` event, the call goes
on, and the same words are read again at the lane's next compaction.
"""

from __future__ import annotations

import asyncio
from typing import Any

from citadel import faults, key
from citadel.memories import LINE_CAP, TEXT_CAP, Memories, slug

SETTLE = 8.0  # seconds a compaction that is done waits for the memories
TEXTS_CAP = 30_000  # characters of whole memories the call is given, newest use first
FORGOTTEN_SHOWN = 50
MIN_QUOTE = 8

SYSTEM = f"""You keep the lasting memories of Citadel, a voice assistant, about its owner, who runs a fleet of coding-agent chats through it. Every later conversation starts with one line per memory, and Citadel opens a memory's full text when it needs it. The aim: the owner never says the same thing twice.

You get the memories as they stand, those the owner had forgotten, and a transcript ("He:" the owner, "You:" Citadel, "Tool:" a tool call and its result, "Chat:" and "News:" what a coding chat said). Citadel writes memories itself while it talks. Return in `write` only what it missed or what is out of date; an empty list is the usual answer.

A memory is something that will still matter in a conversation weeks from now: a lasting fact about him, his people or his projects; a preference; his correction of what Citadel did; a decision that outlives this conversation; a thing learned the hard way about a chat or project.

These are not memories:
- what the memories already hold, in any wording
- what a tool can look up: which chats run, their state, what a chat answered, how much of the limit is left
- a task, its progress, a question, what was sent to a chat
- a remark of the moment: his mood, the weather, what he is doing now
- a rule for how Citadel speaks or acts from now on; that is a standing order, kept elsewhere
- a password, key or token
- anything he asked to forget, or that is on the forgotten list

Examples:
- "He: My brother Tomas runs the server room, ask him before anything is unplugged." → a memory.
- "He: Ugh, it is raining again, I need a coffee." → nothing.
- "He: Tell payments to fix the refund bug." → nothing.
- "He: No, the demo is on Monday, not Friday.", with a memory that says Friday → that memory, under its own name, with Monday.

Each item of `write`:
- quote: the exact words of the one He, Chat or News line it rests on.
- name: 2 to 5 words. To correct a memory, its exact name; the new text replaces the old, so carry over what still holds.
- line: the memory in one sentence of at most {LINE_CAP} characters that stands alone, with the fact itself in it.
- text: the whole of it, for a reader who heard nothing: the fact, the reason and the details he gave; at most {TEXT_CAP} characters.
- about: the chat or project it concerns, or an empty string."""

_S = {"type": "string"}
FIELDS = ("quote", "name", "line", "text", "about")
SCHEMA = {
    "type": "object",
    "properties": {"write": {"type": "array", "items": {"type": "object", "properties": dict.fromkeys(FIELDS, _S), "required": list(FIELDS)}}},
    "required": ["write"],
}


def _asked(memories: Memories, transcript: str) -> tuple[str, set[str]]:
    """The user text, and the names whose whole text it holds: only those may be replaced."""
    whole, names, size = [], set(), 0
    kept = memories.all()[0]
    for one in kept:
        size += len(one.text)
        if size > TEXTS_CAP:
            break
        whole.append(one.whole())
        names.add(slug(one.name))
    lines = [one.shown() for one in kept if slug(one.name) not in names]
    gone = [one.shown() for one in memories.forgotten()[:FORGOTTEN_SHOWN]]
    return (
        "The memories, whole:\n\n" + ("\n\n".join(whole) or "none yet")
        + ("\n\nMore memories, one line each; these cannot be corrected here:\n" + "\n".join(lines) if lines else "")
        + "\n\nForgotten at his word:\n" + ("\n".join(gone) or "none")
        + "\n\nThe transcript:\n" + transcript
    ), names


def apply(memories: Memories, answer: dict[str, Any], transcript: str, known: set[str]) -> int:
    """The answer's items written by "compaction"; returns how many. Dropped: an item whose quote is in no He, Chat
    or News line, one the store refuses, a forgotten name, and a correction of a memory the call was not shown whole."""
    lines = [" ".join(line.split()) for line in transcript.split("\n") if line.startswith(("He:", "Chat:", "News:"))]
    barred = {slug(one.name) for one in memories.forgotten()}
    written = 0
    for item in answer.get("write") or []:
        quote, name = " ".join(str(item.get("quote") or "").split()), str(item.get("name") or "")
        if len(quote) < MIN_QUOTE or not any(quote in line for line in lines) or slug(name) in barred:
            continue
        if memories.get(name) and slug(name) not in known:
            continue
        try:
            memories.write(name, str(item.get("line") or ""), str(item.get("text") or ""), str(item.get("about") or ""), by="compaction")
            written += 1
        except ValueError:  # over a cap or a secret: it is not kept
            continue
    return written


async def _run(engine: Any, lane: str, since: int) -> None:
    from citadel import compaction

    memories = engine.memories
    try:
        seq = engine.journal.last_seq
        lines = compaction.transcript(engine.journal, lane, since, compaction.lane_known(engine))
        if any(line.startswith(("He:", "Chat:", "News:")) for line in lines):
            sent = "\n".join(compaction.newest(lines, compaction.TRANSCRIPT_CAP))
            user, known = _asked(memories, sent)
            apply(memories, await engine.adapter.text(engine.key, SYSTEM, user, SCHEMA), sent, known)
        memories.heard_set(lane, seq)
        faults.over(engine.journal, "memories")
    except Exception as error:
        raw = key.redact(f"the memories of lane {lane} were not looked over: {type(error).__name__}: {error}")
        faults.say(engine.journal, "memories", faults.notes(engine.adapter, raw), raw)


def start(engine: Any, lane: str) -> asyncio.Task:
    """One look a lane at a time: while the last one still waits on the provider, it is that one."""
    if running := engine.memories.looks.get(lane):
        return running
    frontier, heard = engine.memory.view(lane), engine.memories.heard()
    since = max(heard.get(lane, frontier["compacted_seq"]), frontier["reset_seq"])
    if lane not in heard:  # kept before the call, so a first one that fails is made good
        engine.memories.heard_set(lane, since)
    task = asyncio.ensure_future(_run(engine, lane, since))
    engine.memories.looks[lane] = task
    task.add_done_callback(lambda done: engine.memories.looks.pop(lane, None))
    return task


async def settle(task: asyncio.Task) -> None:
    await asyncio.wait({task}, timeout=SETTLE)
