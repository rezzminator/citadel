"""Compaction: a lane's frontier brought up to date by one text-model call, and the wake text that follows.

- run: `await run(engine, lane)` updates the lane's frontier from what was said since its last compaction
  and returns the new wake text; the caller reconnects the session fresh (no handle) with it.
- fold: the lane's compaction as a task, one under way per lane; it outlives the call that asked for it.
- stop: cancels what fold started (a lane reset, the engine going down): the memory stays as it was.
- caught_up: the wake of a compacted lane, what was said meanwhile included.
- wake: the wake text of a lane without a compaction (a fresh call: standing orders, frontier, fleet, last turns).
- CompactionFailed: what run raises after journaling why; the session simply goes on uncompacted.

Caps: the transcript sent is the newest TRANSCRIPT_CAP characters; the frontier kept is memory.CAP.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

from loguru import logger

from citadel import faults, key, memory, remember
from citadel.chats import called, listed_as
from citadel.ledger import TOLD, history_on
from citadel.voice import env_int

TRANSCRIPT_CAP = 60_000
TURNS_CAP = 4_000  # characters of the lane's last turns the wake holds, verbatim
DEED_ARGS, DEED_RESULT, ANSWER_HEAD = 200, 1200, 1000
UNPROVEN = ("You:", "Tool: chat_send", "Tool: chat_new")  # lines sent without a number, so no wish can rest on them: the voice's own words, a message only passed on
ORDERED = "Tool: order"  # the voice wrote it down as a standing order
# shortcut: a sentence opening like this promises work, in English only; upgrade when a chat promises in another language and its goal closes.
PROMISE = re.compile(r"^(?:\W*[\w']+\W+){0,3}(?:adding|building|making|fixing|writing|starting|start|begin|working on|going to|will|\w+'ll)\b", re.I)
HEARD = " Last heard: "  # what an open goal's text ends with: how it stands, in the words of the line that said so
THINK = "medium"
PROOF_CAP = 300  # characters of the closing line a done item quotes

SYSTEM = f"""You bring the memory of one conversation up to date. The owner speaks with Citadel, his voice assistant, and runs a fleet of coding-agent chats through it. When the conversation is cut, this memory is all Citadel still knows of it.

You get the memory as JSON (numbered items in sections, and `next`) and the conversation since it was last updated, one line each, numbered when it can show how something stands: "He" is the owner, transcribed from speech, so a strange word may be misheard; "You" is Citadel's voice, which often calls work done that is only passed on; "Tool" is a tool call and its result, not numbered when it only passed a message on; "Chat" is a chat's own answer; "News" is what a chat told Citadel.

Answer these fields:

`wishes`: everything he wants done: first one row for each item of `goals`, in order, then one row for each new wish, `n` 0. Read every He line for wishes: what he asks to have built, changed, sent, found or shown is one, whoever it was handed to. Several lines about one thing are one row, in its latest form. Talk, a greeting, a question Citadel answered on the spot and an order to be quiet are none.
- title: 2 to 4 words. text: what he wants, and what he wants gone, in one or two clear sentences for a reader who heard none of it: his key words, numbers and names stay, the stumbling of speech goes; a yes to a proposal takes over what was proposed. Then the chat it was given to. For an item of `goals` that did not change, an empty string.
- asked: the number of the He line that asks for it or changes it, 0 for an item of `goals` he did not speak of.
- shown: the number of the last line that says how it stands: a chat's answer, news, what a tool read, or his own word on the result. Read to the end for it: the finish often comes long after the asking, in a list of other things. 0 when none does.
- words: the sentence of that line that says so, copied from its first word; an empty string when `shown` is 0.
- says: what those words say of this very wish: "a standing order" whenever one of the standing orders already says it, an item of `goals` too, with or without a line; else "nothing", "handed on", "announced" (someone will do it, or is doing it), "part done", "done" (it exists: built, running, answered, fixed, live), "he drops it", "he replaces it". Read the tense: "Adding it now: old chats will fade" is announced; "Old chats fade since this morning" is done. A line about another thing, however alike, says nothing.

`rulings`: how he wants things done from now on (always, never, use this and not that, a choice he made between options). `facts`: what was learned that he or Citadel will need again: numbers, names, places, results. Each row: `n` of the item it updates, or 0 for a new one; title; text, which stands alone; `line` it comes from.

`waiting`: the questions put to him: one row for each item of `waiting`, in order, then one for each new one, `n` 0. answer: what he answered, in his words with the thing it is about, or an empty string while he has not.

`remove`: items of `decisions` or `findings` that are no longer true or are settled.

`next`: the very next step, one line.

The standing orders are kept elsewhere and always known: what one of them says is no wish, ruling or fact here. Chats he neither asked for nor asked about are background: leave them out. The whole memory stays under {memory.CAP} characters."""

SAYS = ["nothing", "handed on", "announced", "part done", "done", "he drops it", "he replaces it", "a standing order"]
_KEPT = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {"n": {"type": "integer"}, "title": {"type": "string"}, "text": {"type": "string"}, "line": {"type": "integer"}},
        "required": ["n", "title", "text", "line"],
    },
}
SCHEMA = {
    "type": "object",
    "properties": {
        "wishes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "n": {"type": "integer"}, "title": {"type": "string"}, "text": {"type": "string"},
                    "asked": {"type": "integer"}, "shown": {"type": "integer"}, "words": {"type": "string"}, "says": {"type": "string", "enum": SAYS},
                },
                "required": ["n", "title", "text", "asked", "shown", "words", "says"],
            },
        },
        "rulings": _KEPT,
        "facts": _KEPT,
        "waiting": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"n": {"type": "integer"}, "title": {"type": "string"}, "text": {"type": "string"}, "answer": {"type": "string"}},
                "required": ["n", "title", "text", "answer"],
            },
        },
        "remove": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"section": {"type": "string", "enum": ["decisions", "findings"]}, "n": {"type": "integer"}},
                "required": ["section", "n"],
            },
        },
        "next": {"type": "string"},
    },
    "required": ["wishes", "rulings", "facts", "waiting", "remove", "next"],
}


def ordered_in(wish: str, orders: list[str]) -> bool:
    """Whether a standing order speaks of what `wish` speaks of: they share a word of 5 letters or more, by its first 5."""
    stems = [{word[:5] for word in re.findall(r"\w{5,}", text.casefold())} for text in (wish, " ".join(orders))]
    return bool(stems[0] & stems[1])


def _chats_own(n: int, sent: list[str]) -> bool:
    """Whether line `n` is a chat's words or a tool's: neither a wish nor a ruling of his can rest on one."""
    return 0 < n <= len(sent) and sent[n - 1].startswith(("Chat:", "News:", "Tool:"))


def changes(answer: dict[str, Any], frontier: dict[str, Any], sent: list[str], orders: list[str]) -> dict[str, Any]:
    """The model's `answer` as the ops Memory.apply takes. A wish leaves the goals only on the line it names:
    finished on a line that says so and is not the voice's own, dropped on a line of his; it moves to `done`
    with that line quoted, so a goal closed wrongly is still on record. A wish asked and finished since goes
    straight to `done`."""
    ops: dict[str, Any] = {"add": [], "edit": [], "remove": list(answer.get("remove") or []), "next": answer.get("next") or ""}
    held = {goal["n"]: goal for goal in frontier["goals"]}
    for wish in answer.get("wishes") or []:
        goal, n, says = held.get(wish["n"]), wish["shown"], wish["says"]
        proof = sent[n - 1] if 0 < n <= len(sent) and not sent[n - 1].startswith(UNPROVEN) else ""
        words = " ".join(wish["words"].split())[:PROOF_CAP] if proof else ""
        before, _, heard = (goal or {}).get("text", "").partition(HEARD)
        title, text = wish["title"] or (goal or {}).get("title", ""), wish["text"].partition(HEARD)[0] or before
        done = says == "done" and proof and not PROMISE.match(words) and (n > wish["asked"] or bool(goal)) and not (proof.startswith("He:") and proof.endswith("?"))
        dropped = says == "he drops it" and any(0 < at <= len(sent) and sent[at - 1].startswith("He:") for at in (n, wish["asked"]))
        ordered = (says == "a standing order" or proof.startswith(ORDERED)) and ordered_in(f"{title} {text}", orders)  # the model may call every goal one
        if not text or ((dropped or ordered) and not goal):
            continue
        if goal and (done or dropped or ordered):
            ops["remove"].append({"section": "goals", "n": goal["n"]})
        if ordered:
            continue
        if done or dropped:
            closes = {"closes": goal["n"]} if goal else {}  # added only if that goal is still the one read
            ops["add"].append({"section": "done", "title": title, "text": f"{text} {'Closed' if done else 'Dropped'} on: {words or proof[:PROOF_CAP] or sent[wish['asked'] - 1][:PROOF_CAP]}", **closes})
            continue
        if words and not proof.startswith("He:") and says != "nothing":
            heard = words
        text += HEARD + heard if heard else ""
        if not goal and _chats_own(wish["asked"], sent):
            continue
        if not goal:
            ops["add"].append({"section": "goals", "title": title, "text": text})
        elif (title, text) != (goal["title"], goal["text"]):
            ops["edit"].append({"section": "goals", "n": goal["n"], "title": title, "text": text})
    asked = {item["n"] for item in frontier["waiting"]}
    for row in answer.get("waiting") or []:
        if row["answer"]:
            ops["add"].append({"section": "decisions", "title": row["title"], "text": row["answer"]})
            if row["n"] in asked:
                ops["remove"].append({"section": "waiting", "n": row["n"]})
        elif row["text"]:
            ops["edit" if row["n"] in asked else "add"].append({"section": "waiting", "n": row["n"], "title": row["title"], "text": row["text"]})
    for field, section in (("rulings", "decisions"), ("facts", "findings")):
        numbers = {item["n"] for item in frontier[section]}
        for row in answer.get(field) or []:
            if section == "decisions" and _chats_own(row["line"], sent):
                continue
            if row["text"]:
                ops["edit" if row["n"] in numbers else "add"].append({"section": section, "n": row["n"], "title": row["title"], "text": row["text"]})
    return ops


class CompactionFailed(RuntimeError):
    """The text call or its answer failed; the failure is journaled as an `error` event."""


def transcript(journal: Any, lane: str, since: int, known: dict[str, str] | None = None, frontier: dict[str, Any] | None = None) -> list[str]:
    """The lane's conversation after journal seq `since`, one line each: He, You, Tool, and for main the
    fleet's Chat answers and News. A call belongs to the lane its `call.start` names (none: `main`); `known` maps calls whose start is before `since`."""
    lanes = dict(known or {})
    said: dict[tuple[str, int], int] = {}
    deeds: dict[tuple[str, int], tuple[str, dict]] = {}
    lines: list[str] = []
    for event in concerning(list(journal.read(since)), frontier or {s: [] for s in memory.SECTIONS}):
        kind, call = event["kind"], event.get("call")
        if lane == "main" and kind in ("chat.answered", "chat.told"):  # fleet news carries no call: it belongs to the owner's main lane
            lines.append(f"Chat: {listed_as(event['chat'])} answered: {' '.join(event['head'].split())[:ANSWER_HEAD]}" if kind == "chat.answered" else f"News: {event['sender']} told the voice: {event['text'][:ANSWER_HEAD]}")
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
    return [" ".join(line.split()) for line in lines if line]  # one line each: they are cited by number


def _name(chat: Any) -> str:
    """A chat's bare name, "mac:Shop" and "shop" alike."""
    text = str(chat or "")
    return (called(text) if ":" in text else text).strip().casefold()


def concerning(events: list[dict[str, Any]], frontier: dict[str, Any]) -> list[dict[str, Any]]:
    """`events` without the answers of chats he has nothing to do with here: kept are those the voice watched for
    him, sent to or read, and those his words or the frontier name."""
    used = {_name(name) for e in events if e["kind"] == "deed.start" for name in (e.get("chat"), e["args"].get("chat")) if name}
    named = " ".join([e["text"] for e in events if e["kind"] in ("user.words", "user.typed")] + [f"{i['title']} {i['text']}" for s in memory.SECTIONS for i in frontier[s]]).casefold()
    return [e for e in events if e["kind"] != "chat.answered" or e.get("watched") or _name(e["chat"]) in used or _name(e["chat"]) in named]


def newest(lines: list[str], cap: int) -> list[str]:
    """The newest lines whose joined text fits `cap`."""
    kept, size = [], 0
    for line in reversed(lines):
        size += len(line) + 1
        if size > cap and kept:
            break
        kept.append(line[-cap:])
    return kept[::-1]


def lane_known(engine: Any) -> dict[str, str]:
    """Every call's lane: a compaction outlives its call, whose start may lie before what it reads."""
    return {call["call"]: call["lane"] for call in engine.journal.calls()}


def _settled(task: asyncio.Task) -> None:
    """A compaction whose caller left has nobody to tell: CompactionFailed is journaled already, the rest is logged."""
    if not task.cancelled() and (error := task.exception()) and not isinstance(error, CompactionFailed):
        logger.opt(exception=error).error("a compaction failed")


def fold(engine: Any, lane: str) -> asyncio.Task:
    """The lane's compaction under way, else a new one. Await it shielded: only `stop` cancels it."""
    task = engine.memory.folds.get(lane)
    if task is None or task.done():
        task = engine.memory.folds[lane] = asyncio.ensure_future(run(engine, lane))
        task.add_done_callback(_settled)
    return task


async def stop(engine: Any, lane: str | None = None) -> None:
    """Cancels the compaction of `lane`, or of every lane; one not yet applied leaves the memory as it was."""
    folds = engine.memory.folds
    tasks = [folds.pop(name) for name in list(folds) if lane in (None, name)]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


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
    at = round(time.time(), 3)  # what is changed from here on is newer than the answer
    call = engine.call.id if engine.call else None  # he may hang up or mute while the text call runs
    frontier = store.view(lane)
    seq = engine.journal.last_seq
    lines = transcript(engine.journal, lane, frontier["compacted_seq"], lane_known(engine), frontier)
    window = engine.call.window if engine.call else None
    sent = newest(lines, TRANSCRIPT_CAP)
    orders = [order["text"] for order in engine.ledger.state["orders"]]
    user = (
        f"Standing orders:\n{json.dumps(orders, ensure_ascii=False)}\n\n"
        f"Current frontier (JSON):\n{json.dumps({s: frontier[s] for s in (*memory.SECTIONS, 'next')}, ensure_ascii=False)}\n\n"
        f"Transcript since it was last updated:\n" + "\n".join(line if line.startswith(UNPROVEN) else f"{n} {line}" for n, line in enumerate(sent, 1))
    )
    try:
        ops = changes(await engine.adapter.text(engine.key, SYSTEM, user, SCHEMA, think=THINK), frontier, sent, orders)
    except Exception as error:
        text = key.redact(f"compaction of lane {lane} failed: {type(error).__name__}: {error}")
        faults.say(engine.journal, "compaction", faults.notes(engine.adapter, text), text)
        raise CompactionFailed(text) from error
    counts = store.apply(lane, ops, seq, at)
    engine.journal.append(
        "memory.compact", lane=lane, call=call, window=window, chars=store.chars(lane), **counts
    )
    await remember.settle(memories)
    return caught_up(engine, lane, frontier["compacted_seq"])


def caught_up(engine: Any, lane: str, since: int) -> str:
    """The wake of a compacted lane: it ends with what was said after journal seq `since`, verbatim, read now, so
    what was said while the compaction ran is in it."""
    lines = transcript(engine.journal, lane, since, lane_known(engine))
    spoken = [line for line in lines if line.startswith(("He:", "You:"))]
    return wake(engine, lane, closing=True, turns=newest(spoken, TURNS_CAP) if spoken else None)
