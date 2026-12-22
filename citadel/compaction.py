"""Compaction: a lane's frontier brought up to date by one text-model call, and the wake text that follows.

- run: `await run(engine, lane)` updates the lane's frontier from what was said since its last compaction
  and returns the new wake text; the caller reconnects the session fresh (no handle) with it.
- wake: the wake text of a lane without a compaction (a fresh call: standing orders, frontier, fleet, last turns).
- CompactionFailed: what run raises after journaling why; the session simply goes on uncompacted.

Caps: the transcript sent is the newest TRANSCRIPT_CAP characters; the frontier kept is memory.CAP.
"""

from __future__ import annotations

import json
import re
from typing import Any

from citadel import key, memory, remember
from citadel.ledger import TOLD, history_on
from citadel.voice import env_int

TRANSCRIPT_CAP = 60_000
TURNS_CAP = 4_000  # characters of the lane's last turns the wake holds, verbatim
DEED_ARGS, DEED_RESULT, ANSWER_HEAD = 200, 400, 600
MIN_PROOF = 12  # characters of transcript a goal's closing must quote
# shortcut: a finish is told by these words, so a promise ("Adding it now") never closes a goal; upgrade when a real finish worded otherwise is dropped.
FINISHED = re.compile(r"\b(done|built|merged|committed|fixed|live|written|finished|works|resolved|implemented|shipped|installed|restarted)\b", re.I)

SYSTEM = f"""You keep the memory of one conversation between a voice assistant, Citadel, and its owner, who runs a fleet of coding-agent chats through it. The memory is a frontier: numbered items in sections.

- goals: what the owner wants done in this conversation.
- decisions: his rulings, each with its undo (how to reverse it).
- findings: facts learned: numbers, names, results, each with where it came from.
- done: what finished, with how it was verified.
- waiting: what waits on whom: a watched chat, an open question to him.
- next: one line, the very next step.

You get the current frontier as JSON and the transcript since it was last updated ("He:" the owner, "You:" the voice, "Tool:" a tool call and its result, "Chat:" a watched chat's answer, "News:" what a chat told the voice). Return `check` first, then only the changes as ops: add (section, title of 2 to 4 words, text), edit (section, n, and the new title and text), remove (section, n; every section but goals), close (a goal's n, and proof: the exact words of the He, Chat, News or Tool line that show it finished, dropped or replaced), and next (one line, or an empty string to leave it).

`check` has one row for every goal, in order: `line` is the exact words of the one He, Chat, News or Tool line that shows that very goal finished (or dropped or replaced), or an empty string when none does; `why` is one short sentence saying whether that line reports the goal done, or only announces, promises or hands it on; `shows_finished` is true only when it reports the goal done. A line that says "adding it now", "I will", "sent", "instructed" or "started" announces work and shows nothing finished. `close` holds only the goals whose row is true, with that line as proof.

Keep what a reader starting fresh needs to carry on: his goals and rulings in his own words, facts with their numbers and names, results. Drop chatter, greetings and what is already kept. Close a goal in two cases only. Finished: a chat's answer or news says that very goal is built, merged, live, committed or fixed, a tool result shows it, or he says it works. Dropped: he said to drop it, or a later goal he gave takes its place. A closed goal moves to done with your proof by itself: add no done item for it. Every other goal stays: a promise ("I'll do it now"), work handed to a chat, a turn still running, a mention, or an answer about something else is no finish. Edit an item whose facts changed instead of adding a second. The frontier, rendered, must stay under {memory.CAP} characters: merge or remove done items first. Write every item so it stands alone."""

_ITEM = {"section": {"type": "string", "enum": list(memory.SECTIONS)}, "title": {"type": "string"}, "text": {"type": "string"}}
SCHEMA = {
    "type": "object",
    "properties": {
        "check": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"n": {"type": "integer"}, "line": {"type": "string"}, "why": {"type": "string"}, "shows_finished": {"type": "boolean"}},
                "required": ["n", "line", "why", "shows_finished"],
            },
        },
        "add": {"type": "array", "items": {"type": "object", "properties": _ITEM, "required": ["section", "title", "text"]}},
        "edit": {
            "type": "array",
            "items": {"type": "object", "properties": {**_ITEM, "n": {"type": "integer"}}, "required": ["section", "n", "title", "text"]},
        },
        "remove": {
            "type": "array",
            "items": {"type": "object", "properties": {"section": _ITEM["section"], "n": {"type": "integer"}}, "required": ["section", "n"]},
        },
        "close": {
            "type": "array",
            "items": {"type": "object", "properties": {"n": {"type": "integer"}, "proof": {"type": "string"}}, "required": ["n", "proof"]},
        },
        "next": {"type": "string"},
    },
    "required": ["check", "add", "edit", "remove", "close", "next"],
}


def closed(ops: dict[str, Any], goals: list[dict[str, Any]], seen: str) -> dict[str, Any]:
    """`ops` with each goal it closes moved to done, its proof beside it, so a goal closed wrongly is still on
    record. A closing is dropped unless its `check` row says the goal is finished and its proof is quoted in a
    line of `seen` (the transcript sent) other than the voice's own ("You:") that is his ("He:") or holds a
    finishing word; a plain removal of a goal is dropped."""
    lines = [" ".join(line.split()) for line in seen.split("\n") if not line.startswith("You:")]
    held = {goal["n"]: goal for goal in goals}
    shown = {row.get("n") for row in ops.get("check") or [] if row.get("shows_finished") is True}
    add, remove = list(ops.get("add") or []), [one for one in ops.get("remove") or [] if one.get("section") != "goals"]
    for one in ops.get("close") or []:
        goal, proof = held.pop(one.get("n"), None), " ".join(str(one.get("proof") or "").split())
        quoted = [line for line in lines if proof in line]
        if goal and goal["n"] in shown and len(proof) >= MIN_PROOF and quoted and (quoted[0].startswith("He:") or FINISHED.search(proof)):
            remove.append({"section": "goals", "n": goal["n"]})
            add.append({"section": "done", "title": goal["title"], "text": f"{goal['text']} Closed on: {proof}"})
    return {**ops, "add": add, "remove": remove}


class CompactionFailed(RuntimeError):
    """The text call or its answer failed; the failure is journaled as an `error` event."""


def transcript(journal: Any, lane: str, since: int, known: dict[str, str] | None = None) -> list[str]:
    """The lane's conversation after journal seq `since`, one line each: He, You, Tool, and for main the
    fleet's Chat answers and News. A call belongs to the lane its `call.start` names (none: `main`); `known` maps calls whose start is before `since`."""
    lanes = dict(known or {})
    said: dict[tuple[str, int], int] = {}
    deeds: dict[tuple[str, int], tuple[str, dict]] = {}
    lines: list[str] = []
    for event in journal.read(since):
        kind, call = event["kind"], event.get("call")
        if lane == "main" and kind in ("chat.answered", "chat.told"):  # fleet news carries no call: it belongs to the owner's main lane
            lines.append(f"Chat: {event['chat']} answered: {' '.join(event['head'].split())[:ANSWER_HEAD]}" if kind == "chat.answered" else f"News: {event['sender']} told the voice: {event['text'][:ANSWER_HEAD]}")
            continue
        if kind == "call.start":
            lanes[call] = event.get("lane", "main")
        if call is None or lanes.get(call, "main") != lane:
            continue
        if kind == "user.typed" or (kind == "user.words" and event["final"]):
            lines.append(f"He: {event['text']}")
        elif kind == "voice.words":
            at = said.get((call, event["turn"]))
            if at is None:  # the words of a turn grow: one line, its latest text
                said[(call, event["turn"])] = len(lines)
                lines.append("")
            lines[said[(call, event["turn"])]] = f"You: {event['text']}"
        elif kind == "deed.start":
            deeds[(call, event["deed"])] = (event["tool"], event["args"])
        elif kind == "deed.end":
            tool, args = deeds.pop((call, event["deed"]), (event["tool"], {}))
            asked = json.dumps(args, ensure_ascii=False)[:DEED_ARGS]
            lines.append(f"Tool: {tool} {asked} -> {'' if event['ok'] else 'FAILED '}{(event['full'] or event['result'])[:DEED_RESULT]}")
    return [line for line in lines if line]


def newest(lines: list[str], cap: int) -> list[str]:
    """The newest lines whose joined text fits `cap`."""
    kept, size = [], 0
    for line in reversed(lines):
        size += len(line) + 1
        if size > cap and kept:
            break
        kept.append(line[-cap:])
    return kept[::-1]


def lane_known(engine: Any, lane: str) -> dict[str, str]:
    return {engine.call.id: lane} if engine.call else {}


def wake(engine: Any, lane: str = "main", closing: bool = False, turns: list[str] | None = None) -> str:
    """The text a session starts from: standing orders, the memories' lines, the lane's frontier, the fleet and, with `closing`,
    the last turns (`turns`, else the ledger's)."""
    rows = list(engine.fleet.rows().values())
    return TOLD + engine.ledger.wake(
        rows, env_int("CITADEL_WAKE_CHARS", 24000), history=history_on(), closing=closing, frontier=[*engine.memories.index(), *engine.memory.lines(lane)], turns=turns
    )


async def run(engine: Any, lane: str = "main") -> str:
    """Updates `lane`'s frontier from its conversation since the last compaction, journals `memory.compact`
    and returns the new wake text, which ends with the lane's last turns verbatim. Raises CompactionFailed."""
    store = engine.memory
    memories = remember.start(engine, lane)  # beside this call, and past it when this one fails
    frontier = store.view(lane)
    seq = engine.journal.last_seq
    lines = transcript(engine.journal, lane, frontier["compacted_seq"], lane_known(engine, lane))
    window = engine.call.window if engine.call else None
    sent = "\n".join(newest(lines, TRANSCRIPT_CAP))
    user = (
        f"Current frontier (JSON):\n{json.dumps({s: frontier[s] for s in (*memory.SECTIONS, 'next')}, ensure_ascii=False)}\n\n"
        f"Transcript since it was last updated:\n" + sent
    )
    try:
        ops = await engine.adapter.text(engine.key, SYSTEM, user, SCHEMA)
    except Exception as error:
        text = key.redact(f"compaction of lane {lane} failed: {type(error).__name__}: {error}")
        engine.journal.append("error", where="compaction", text=text)
        raise CompactionFailed(text) from error
    counts = store.apply(lane, closed(ops, frontier["goals"], sent), seq)
    engine.journal.append(
        "memory.compact", lane=lane, call=engine.call.id if engine.call else None, window=window, chars=store.chars(lane), **counts
    )
    await remember.settle(memories)
    spoken = [line for line in lines if line.startswith(("He:", "You:"))]
    return wake(engine, lane, closing=True, turns=newest(spoken, TURNS_CAP) if spoken else None)
