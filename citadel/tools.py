"""The voice's tools: each a schema the model sees and a handler that answers in plain words.

- TOOLS: the list; Tool, Result, Ctx: the shapes the call wrapper uses.
- cut: the one rule that keeps a long text inside CITADEL_READ_CAP.
- resolve: the spoken chat name -> its id, with one fresh listing for a name no row carries yet.

A handler raises nothing: a failure is a Result with ok False whose text says what failed.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import wraps
from typing import Any

from loguru import logger

from citadel import chats as chat_door
from citadel.ledger import ago, history_on

HISTORY_ENTRIES = 6
TOOL_INPUT = 120
STILL_WORKING = (
    "STATE: this chat is working right now; below is what it has written so far in a turn still running, "
    "which may be a progress line, not a finished answer."
)
SENDER = (
    "From Citadel, the owner's voice command center, written from what he said aloud. "
    'Where it says "you" he may have meant Citadel.'
)


@dataclass
class Result:
    text: str
    full: str | None = None  # the uncut text when `text` was cut
    chat: str | None = None  # the resolved chat id
    ok: bool = True


@dataclass
class Ctx:
    chats: Any
    fleet: Any
    ledger: Any
    journal: Any
    call: str
    pointed: Any = None  # a chat id or None, or a function returning one
    quota: Any = None  # the engine's Quota, None where no engine runs

    def point(self) -> str | None:
        return self.pointed() if callable(self.pointed) else self.pointed


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Awaitable[Result]]


def cut(text: str, chat: str | None = None) -> Result:
    """The text, or its first two thirds and last third of CITADEL_READ_CAP around a line saying what was cut."""
    cap = int(os.environ.get("CITADEL_READ_CAP", "6000"))
    if len(text) <= cap:
        return Result(text, chat=chat)
    head = cap * 2 // 3
    tail = cap - head
    gone = len(text) - head - tail
    note = f"\n[… {gone} characters cut; ask for history or a narrower read …]\n"
    return Result(text[:head] + note + text[len(text) - tail :], full=text, chat=chat)


def _failed(text: str, chat: str | None = None) -> Result:
    return Result(text, chat=chat, ok=False)


def _safe(handler: Callable[..., Awaitable[Result]]) -> Callable[..., Awaitable[Result]]:
    @wraps(handler)
    async def run(ctx: Ctx, **args: Any) -> Result:
        try:
            return await handler(ctx, **args)
        except chat_door.NoSuchChat as error:
            return _failed(str(error))
        except chat_door.ChatError as error:
            return _failed(f"The chat layer failed: {error}")
        except Exception as error:  # a handler raises nothing: the voice hears what broke
            return _failed(f"{handler.__name__} failed: {type(error).__name__}: {error}")

    return run


async def resolve(ctx: Ctx, spoken: str) -> str:
    """The chat id `spoken` means; a name no row carries is looked for once more after a fresh listing."""
    try:
        return chat_door.resolve(spoken, ctx.fleet.rows(), ctx.point())
    except chat_door.NotListed:  # the rows may be older than the chat: one fresh listing, then the answer stands
        await ctx.fleet.refresh()
        return chat_door.resolve(spoken, ctx.fleet.rows(), ctx.point())


def _name(chat: str) -> str:
    return chat.partition(":")[2]


@_safe
async def fleet(ctx: Ctx) -> Result:
    await ctx.fleet.refresh()
    return cut("\n".join(ctx.ledger.fleet_section(ctx.fleet.rows(), history=history_on())))


@_safe
async def chat_read(ctx: Ctx, chat: str = "", what: str = "last", n: int = HISTORY_ENTRIES) -> Result:
    chat_id = await resolve(ctx, chat)
    if what == "history":
        entries, _ = await ctx.chats.history(chat_id, n)
        if not entries:
            return Result(f"{_name(chat_id)} has no messages yet.", chat=chat_id)
        return cut("\n".join(_entry(e) for e in entries), chat_id)
    if what != "last":
        return _failed(f"what must be last or history, not {what!r}.", chat_id)
    answer = await ctx.chats.last(chat_id)
    row = ctx.fleet.rows().get(chat_id)
    prefix = STILL_WORKING + "\n\n" if row and row["state"] == "working" else ""
    return cut(prefix + answer, chat_id)


def _entry(entry: dict[str, Any]) -> str:
    """One history entry as a line; the layer also lists the chat's tool calls, which carry no text."""
    if entry["role"] == "tool":
        return f"Tool: {entry.get('tool')} {_cut_input(entry.get('input'))}"
    return f"{'He' if entry['role'] == 'user' else 'It'}: {entry.get('text', '')}"


def _cut_input(text: Any) -> str:
    text = str(text or "")
    return text if len(text) <= TOOL_INPUT else text[:TOOL_INPUT] + "…"


@_safe
async def chat_send(ctx: Ctx, chat: str = "", prompt: str = "", tell_me: bool = False) -> Result:
    chat_id = await resolve(ctx, chat)
    try:
        await ctx.chats.send(chat_id, f"{SENDER}\n\n{prompt}")
    except chat_door.Unconfirmed as error:
        if tell_me:
            ctx.journal.append("watch", chat=chat_id, on=True, by="voice")
        return _failed(f"Sent to {_name(chat_id)}, but its arrival is unconfirmed: read the chat before sending again. ({error})", chat_id)
    except chat_door.ChatError as error:
        return _failed(f"NOT delivered to {_name(chat_id)}: {error}", chat_id)
    if tell_me:
        ctx.journal.append("watch", chat=chat_id, on=True, by="voice")
    return Result(f"Sent to {_name(chat_id)}.", chat=chat_id)


async def _folder(ctx: Ctx, folder: str) -> str | Result:
    """The folder a new chat starts in, or a failed Result saying why none."""
    spoken = folder.strip()
    if not spoken:
        row = ctx.fleet.rows().get(ctx.point() or "") or {}
        if not row.get("dir"):  # his home folder asks a fresh chat to trust it, so it is never the guess
            return _failed("Which folder should it start in? Name a folder or one of his chats: nothing started.")
        spoken = row["dir"]
    elif not spoken.startswith(("/", "~")):
        try:
            spoken = ctx.fleet.rows()[await resolve(ctx, spoken)].get("dir") or spoken
        except chat_door.NoSuchChat:  # no chat of that name: it is a path
            pass
    path = os.path.expanduser(spoken)
    return path if os.path.isdir(path) else _failed(f"No folder {path}: nothing started.")


@_safe
async def chat_new(ctx: Ctx, name: str = "", folder: str = "", prompt: str = "") -> Result:
    name = name.strip()
    if not name:
        return _failed("A new chat needs a name: nothing started.")
    await ctx.fleet.refresh()
    here = await ctx.chats.here()
    if any(r["machine"] == here and r["name"] == name for r in ctx.fleet.rows().values()):
        return _failed(f"A chat called {name} is already running here: nothing started.")
    path = await _folder(ctx, folder)
    if isinstance(path, Result):
        return path
    await ctx.chats.new(name, path, f"{SENDER}\n\n{prompt}" if prompt else "")
    chat_id = f"{here}:{name}"
    try:
        blocked = (await ctx.chats.status(chat_id)).get("state") == "blocked"
    except Exception as err:  # the start stands; only the follow-up look failed
        logger.warning(f"chat_new: status of {chat_id} after its start could not be read: {err}")
        blocked = False
    waits = " It is waiting on the Mac for him to answer a question on its screen, such as trusting that folder." if blocked else ""
    return Result(f"Started the chat {name} in {path}.{waits}", chat=chat_id)


@_safe
async def chat_status(ctx: Ctx, chat: str = "") -> Result:
    chat_id = await resolve(ctx, chat)
    status = await ctx.chats.status(chat_id)
    row = ctx.fleet.rows().get(chat_id) or {}
    seconds = time.time() - row["since"] if "since" in row else status.get("idle_seconds") or 0
    prompt = (row.get("last_prompt") or "")[:120]
    return Result(
        f"{_name(chat_id)} is {status.get('state')} for {ago(seconds)}. Model: {status.get('model')}. "
        f"Folder: {status.get('cwd') or row.get('dir')}. Last prompt: \"{prompt}\"",
        chat=chat_id,
    )


def _memory(kind: str, ctx: Ctx, op: str, text: str, n: int, chat_id: str | None) -> Result:
    """The order or note change shared by both tools: add takes the next number, edit and remove name one."""
    state = ctx.ledger.state["orders" if kind == "memory.order" else "notes"]
    word = "order" if kind == "memory.order" else "note"
    article = "An" if word == "order" else "A"
    if op not in ("add", "edit", "remove"):
        return _failed(f"op must be add, edit or remove, not {op!r}.")
    if op == "add":
        if not text:
            return _failed(f"{article} {word} needs its words.")
        n = ctx.ledger.next_n
    else:
        held = next((item for item in state if item["n"] == n), None)
        if held is None:
            return _failed(f"There is no {word} [{n}].")
        if op == "edit" and not text:
            return _failed(f"Editing {word} [{n}] needs its new words.")
        chat_id = held.get("chat")
    fields = dict(op=op, n=n, text=None if op == "remove" else text)
    ctx.journal.append(kind, **fields, **({"chat": chat_id} if kind == "memory.note" else {}))
    return Result({"add": f"Noted as [{n}].", "edit": f"Changed [{n}].", "remove": f"Removed [{n}]."}[op])


@_safe
async def note(ctx: Ctx, op: str = "add", text: str = "", chat: str = "", n: int = 0) -> Result:
    chat_id = await resolve(ctx, chat) if chat else None
    return _memory("memory.note", ctx, op, text, n, chat_id)


@_safe
async def order(ctx: Ctx, op: str = "add", text: str = "", n: int = 0) -> Result:
    return _memory("memory.order", ctx, op, text, n, None)


@_safe
async def watch(ctx: Ctx, chat: str = "", on: bool = True) -> Result:
    chat_id = await resolve(ctx, chat)
    ctx.journal.append("watch", chat=chat_id, on=on, by="voice")
    text = f"I will tell you when {_name(chat_id)} answers." if on else f"No longer waiting on {_name(chat_id)}."
    return Result(text, chat=chat_id)


_WHO = {
    "user.words": "He said",
    "user.typed": "He typed",
    "voice.words": "You said",
    "voice.thought": "You thought",
    "deed.start": "You did",
    "deed.end": "It came back",
    "memory.order": "Standing order",
    "memory.note": "Note",
    "memory.gist": "You told him",
    "chat.answered": "A chat answered",
    "chat.told": "A chat told you",
    "error": "A failure",
}


@_safe
async def recall(ctx: Ctx, query: str = "") -> Result:
    hits = await asyncio.to_thread(ctx.journal.search, query)
    if not hits:
        return Result("Nothing in the journal matches that.")
    lines = [
        f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(hit['t']))} {_WHO.get(hit['kind'], hit['kind'])}: {hit['text']}"
        for hit in hits
    ]
    return cut("\n".join(lines))


def _schema(properties: dict[str, Any], required: tuple[str, ...] = ()) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(required)}


_CHAT = {"type": "string", "description": "the chat's name as the owner said it, or 'this chat' for the one he points at"}

@_safe
async def limit(ctx: Ctx) -> Result:
    if ctx.quota is None:
        return _failed("No limit is tracked: the engine holds no quota.")
    return Result(ctx.quota.say(time.time()))


TOOLS = [
    Tool(
        "fleet",
        "Lists every chat on every machine with its state and how long. Use it when the owner asks what is running or before you pick a chat.",
        _schema({}),
        fleet,
    ),
    Tool(
        "chat_read",
        "Reads a chat: its newest answer (a working chat's is still being written), or with what=history its latest messages. Use it when the owner asks what a chat said or did.",
        _schema(
            {
                "chat": _CHAT,
                "what": {"type": "string", "enum": ["last", "history"]},
                "n": {"type": "integer", "description": "how many messages for history, default 6"},
            },
            ("chat",),
        ),
        chat_read,
    ),
    Tool(
        "chat_send",
        "Sends a prompt into a chat at once: a complete instruction that stands alone for a reader who heard nothing of this call. With tell_me true you will hear that chat's next answer when it arrives.",
        _schema(
            {"chat": _CHAT, "prompt": {"type": "string"}, "tell_me": {"type": "boolean"}},
            ("chat", "prompt"),
        ),
        chat_send,
    ),
    Tool(
        "chat_new",
        "Starts a new Claude chat on this Mac. Use it when the owner asks to open, start or create a new chat or session; folder is a path or a chat's name (default: the pointed chat's folder), prompt its first instruction.",
        _schema(
            {
                "name": {"type": "string", "description": "the new chat's name"},
                "folder": {"type": "string", "description": "a path, or the name of a chat whose folder to use"},
                "prompt": {"type": "string"},
            },
            ("name",),
        ),
        chat_new,
    ),
    Tool(
        "chat_status",
        "Tells a chat's state, how long it has been so, its model, folder and the start of its last prompt. Use it for a quick look without reading its answer.",
        _schema({"chat": _CHAT}, ("chat",)),
        chat_status,
    ),
    Tool(
        "note",
        "Keeps, edits or removes a note the owner wants remembered, on one chat or on none. An add answers the note's number; edit and remove take that number.",
        _schema(
            {
                "op": {"type": "string", "enum": ["add", "edit", "remove"]},
                "text": {"type": "string"},
                "chat": _CHAT,
                "n": {"type": "integer"},
            },
            ("op",),
        ),
        note,
    ),
    Tool(
        "order",
        "Keeps, edits or removes a standing order: how the owner wants you to behave from now on, in his words. An add answers its number.",
        _schema(
            {"op": {"type": "string", "enum": ["add", "edit", "remove"]}, "text": {"type": "string"}, "n": {"type": "integer"}},
            ("op",),
        ),
        order,
    ),
    Tool(
        "watch",
        "Starts or stops waiting for a chat's next answer, which you then tell the owner. Use it when he says tell me when it is done.",
        _schema({"chat": _CHAT, "on": {"type": "boolean"}}, ("chat", "on")),
        watch,
    ),
    Tool(
        "recall",
        "Searches everything said and done in earlier calls for the words of the query. Use it when the owner refers to something you no longer hold.",
        _schema({"query": {"type": "string"}}, ("query",)),
        recall,
    ),
    Tool(
        "limit",
        "Tells how much of the provider's limit is used, how much is left and when it comes back. Use it when the owner asks about his quota, limit or usage.",
        _schema({}),
        limit,
    ),
]
