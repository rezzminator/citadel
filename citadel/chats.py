"""The chat door: the only code that runs the chat layer (`pfm chat`, binary named by CITADEL_PFM).

- list, status, last, history, send, new: one pfm command each; a failure raises ChatError with the layer's words.
- resolve: a spoken chat name and the fleet's rows -> one chat id, or NoSuchChat naming the closest.
- way_back: how a chat of a machine reaches this one's `citadel` command.
- project, project_root: the project a chat's folder belongs to, and that project's folder.
- work: the transcript size of a chat on this machine.

A chat id is `machine:name`; the layer addresses a chat here by its bare name and one elsewhere as
`machine:name`.
"""

from __future__ import annotations

import asyncio
import difflib
import glob
import json
import os
import re
import time
from typing import Any

from loguru import logger

from citadel import signature

_list = list  # `list` below is the door's own function
LIST_TIMEOUT = 25
TIMEOUT = 30
NEW_TIMEOUT = 120  # pfm chat new waits up to 30 s for the TUI to draw, then a step per rename and prompt
ROW_PROMPT = 200
_THIS = {"", "this", "this chat", "this one", "here"}
_ERROR_KEYS = ("error", "reason", "message", "why", "detail", "text")
_here: dict[str, str] = {}  # pfm binary -> this machine's name
WAY_SECONDS = 600  # how long a way back found, or found missing, is trusted
_ways: dict[tuple[str, str], tuple[float, signature.WayBack]] = {}  # (pfm binary, machine) -> (when, the way)
SENDER = "Citadel"  # the sender's session Citadel states on every call, as pfm's ledger keeps it
REPLY = "citadel tell"  # pfm ends a message with `to reply: call "{this}" <message>`: the command that reaches him
# pfm's words for a prompt typed or handed over with its submission unknown (its typed_unconfirmed results),
# and the deadline cutting a send off: the prompt may be in the chat.
_UNKNOWN = ("unconfirmed", "could not confirm", "do not retry blindly", "submit cancelled", "confirmation failed", "timed out after")
_WORKTREES = ("/.claude/worktrees/", "/.worktrees/")
HOME_PROJECT = "home"


def project_root(folder: str | None) -> str | None:
    """The folder of the project `folder` sits in: a worktree's path cut back to its repository."""
    if not folder:
        return None
    for mark in _WORKTREES:
        folder = folder.split(mark, 1)[0]
    return folder.rstrip("/") or "/"


def project(folder: str | None) -> str | None:
    """A project's name: its root's last folder; the home folder itself is `home`; no folder is None."""
    root = project_root(folder)
    if root is None:
        return None
    if root in ("~", os.path.expanduser("~").rstrip("/")):
        return HOME_PROJECT
    return os.path.basename(root) or root


class ChatError(Exception):
    """The chat layer failed; the text is its own words."""


class Unconfirmed(ChatError):
    """A send that went out with its arrival unknown: the prompt may be in the chat."""


class NoSuchChat(Exception):
    """No single chat fits the spoken name; the text names the closest candidates."""


class NotListed(NoSuchChat):
    """No row carries the spoken name; a chat born since the last listing is not in the rows yet."""


def _pfm() -> str:
    return os.environ.get("CITADEL_PFM", "pfm")


async def _run(*args: str, timeout: float = TIMEOUT, group: str = "chat", env: dict[str, str] | None = None) -> str:
    return await _command([_pfm(), group, *args], f"pfm {group} {args[0]}", timeout, env)


async def _command(command: _list[str], said: str, timeout: float, env: dict[str, str] | None = None) -> str:
    try:
        proc = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, **env} if env else None,
        )
    except OSError as error:
        raise ChatError(f"the chat layer could not be started: {error}") from error
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise ChatError(f"{said} timed out after {timeout:g} s") from None
    text, errors = out.decode(errors="replace"), err.decode(errors="replace")
    if proc.returncode:
        raise ChatError((errors or text).strip() or f"{said} failed with exit {proc.returncode}")
    return text


async def _json(*args: str, timeout: float = TIMEOUT) -> Any:
    out = await _run(*args, timeout=timeout)
    try:
        return json.loads(out)
    except ValueError as error:
        raise ChatError(f"pfm chat {args[0]} did not answer in JSON: {out[:200].strip()!r}") from error


def _failure(entry: Any) -> dict[str, str]:
    # shortcut: the shape of a `failures` entry was never observed (the list was empty): an object with
    # a machine and an error text, or "machine: why"; upgrade when a real entry is recorded.
    if isinstance(entry, dict) and isinstance(entry.get("machine"), str):
        for key in _ERROR_KEYS:
            if isinstance(entry.get(key), str):
                return {"machine": entry["machine"], "error": entry[key]}
    if isinstance(entry, str) and ": " in entry:
        machine, why = entry.split(": ", 1)
        return {"machine": machine, "error": why}
    return {"machine": "?", "error": json.dumps(entry, ensure_ascii=False)}


async def list() -> tuple[list[dict[str, Any]], list[dict[str, str]]]:  # noqa: A001 - the spec's name
    """(rows, failures): every chat of every machine; a machine that could not be listed is a failure."""
    data = await _json("ls", "--all", "--json", timeout=LIST_TIMEOUT)
    if not isinstance(data, dict) or not isinstance(data.get("chats"), _list):
        raise ChatError(f"the chat listing has an unknown shape: {json.dumps(data)[:200]}")
    rows = []
    for chat in data["chats"]:
        if not isinstance(chat, dict) or not all(isinstance(chat.get(field), str) for field in ("machine", "name", "state")):
            raise ChatError(f"the chat listing holds a row without machine, name or state: {json.dumps(chat)[:200]}")
        if not chat["name"]:  # a pane with no chat in it: no name to read it by or send it to
            continue
        prompt = chat.get("lastPrompt")
        rows.append(
            {
                "id": f"{chat['machine']}:{chat['name']}",
                "machine": chat["machine"],
                "name": chat["name"],
                "state": chat["state"],
                "dir": chat.get("dir"),
                "project": project(chat.get("dir")),
                "last_prompt": prompt[:ROW_PROMPT] if isinstance(prompt, str) else None,
            }
        )
    return rows, [_failure(entry) for entry in data.get("failures") or []]


async def here() -> str:
    """This machine's own name, as `pfm link self` says it."""
    if _pfm() not in _here:
        name = (await _run("self", group="link", timeout=TIMEOUT)).strip()
        if not name:
            raise ChatError("pfm link self printed no machine name")
        _here[_pfm()] = name
    return _here[_pfm()]


async def address(chat_id: str) -> str:
    machine, _, name = chat_id.partition(":")
    return name if machine == await here() else chat_id


async def status(chat_id: str) -> dict[str, Any]:
    return await _json("status", await address(chat_id), "--json")


async def last(chat_id: str) -> str:
    """The last finished answer, whole."""
    return (await _run("last", await address(chat_id))).strip()


async def history(chat_id: str, n: int) -> tuple[list[dict[str, Any]], str | None]:
    """(entries [{role, text, timestamp}], the transcript's path)."""
    data = await _json("read", await address(chat_id), "--tail", str(n), "--condensed", "--json")
    return data.get("entries") or [], data.get("path")


async def way_back(machine: str) -> signature.WayBack:
    """How a chat on `machine` reaches this machine's `citadel`: here, over an ssh host that machine already has for this
    one (tried from there, with `citadel` found at its end), or none; WAY_SECONDS old at most."""
    if machine == await here():
        return signature.HERE
    kept = _ways.get((_pfm(), machine))
    if not kept or time.monotonic() - kept[0] > WAY_SECONDS:
        kept = _ways[(_pfm(), machine)] = (time.monotonic(), await _way_over(machine))
    return kept[1]


def _links(listed: str) -> dict[str, str]:
    """`pfm link ls`: link name -> ssh host."""
    return {cells[0]: cells[1] for cells in (line.split() for line in listed.splitlines()) if len(cells) > 1}


async def _way_over(machine: str) -> signature.WayBack:
    ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5"]
    try:
        there = _links(await _run("ls", group="link")).get(machine)
        back = _links(await _command([*ssh, there, "pfm link ls"], f"ssh {there}", TIMEOUT)).get(await here()) if there else None
        if back and re.fullmatch(r"[\w.@-]+", back):
            await _command([*ssh, there, f"{' '.join(ssh)} {back} test -x .local/bin/citadel"], f"ssh {there}", TIMEOUT)
            return signature.WayBack(back)
    except ChatError as error:
        logger.warning(f"no way back from {machine} to this machine, its chats answer in their final message: {error}")
    return signature.NONE


async def send(chat_id: str, text: str, way: signature.WayBack = signature.HERE) -> None:
    target = await address(chat_id)
    # Stated, so pfm neither calls Citadel unsigned nor signs with the chat the engine was started from.
    sender = {"CHAT_SENDER_SESSION": SENDER, "CHAT_SENDER_SID": "", "CHAT_SENDER_LABEL": "" if way.none else REPLY}
    try:
        await _run("call", "--allow-unsigned", target, text, timeout=TIMEOUT, env=sender)
    except ChatError as error:
        if any(words in str(error) for words in _UNKNOWN):
            raise Unconfirmed(str(error)) from None
        raise


async def new(name: str, folder: str, prompt: str = "") -> str:
    """Starts a chat called `name` on this machine in `folder`, its first prompt `prompt` when given; pfm's words."""
    return (await _run("new", "--name", name, "--cwd", folder, *([prompt] if prompt else []), timeout=NEW_TIMEOUT)).strip()


async def rename(chat_id: str, name: str) -> str:
    """Gives the chat another name; pfm's words."""
    return (await _run("name", await address(chat_id), name)).strip()


def work(status_object: dict[str, Any]) -> int | None:
    """Bytes of the chat's transcript, found as `{session_id}.jsonl` under CITADEL_TRANSCRIPTS; else None."""
    session = status_object.get("session_id")
    if not isinstance(session, str) or not session or "/" in session:
        return None
    roots = os.environ.get("CITADEL_TRANSCRIPTS", "~/.claude/projects:~/.cc/*/projects").split(":")
    for root in roots:
        for path in glob.glob(os.path.join(os.path.expanduser(root), "*", f"{session}.jsonl")):
            return os.path.getsize(path)
    return None


def _said(text: str) -> str:
    """A name as it is spoken: no capitals, underscores or dashes."""
    return re.sub(r"[_\-\s]+", " ", text.strip().lower())


def resolve(spoken: str, rows: Any, pointed: str | None) -> str:
    """The id of the one chat `spoken` means; raises NoSuchChat naming the closest otherwise.

    Ported from the voice-command-center plugin's chat_name: exact name, then the spoken form, then a
    name that starts or extends the spoken one, then the one nearly spelled. The same name on two
    machines resolves only when the machine is spoken (`machine:name`) or one of them is pointed at.
    """
    rows = _list(rows.values() if isinstance(rows, dict) else rows)
    if _said(spoken) in _THIS:
        if pointed:
            return pointed
        raise NoSuchChat("No chat is pointed at: say which chat you mean.")
    machines = {_said(row["machine"]) for row in rows}
    head, colon, tail = spoken.partition(":")
    on = _said(head) if colon and _said(head) in machines else ""  # a colon inside a chat's own name stays
    rest = tail if on else spoken
    # A chat listed without a name cannot be spoken: its empty name would begin every name.
    pool = [row for row in rows if _said(row["name"]) and (not on or _said(row["machine"]) == on)]
    low = _said(rest)
    hits = (
        [row for row in pool if row["name"] == rest.strip()]
        or [row for row in pool if _said(row["name"]) == low]
        or [row for row in pool if _said(row["name"]).startswith(low) or low.startswith(_said(row["name"]))]
    )
    if len({row["id"] for row in hits}) != 1:
        close = difflib.get_close_matches(low, sorted({_said(row["name"]) for row in pool}), n=2, cutoff=0.8)
        hits = [row for row in pool if _said(row["name"]) in close] if len(close) == 1 else []
    ids = sorted({row["id"] for row in hits})
    if len(ids) == 1:
        return ids[0]
    if pointed in ids:
        return pointed
    if ids:
        raise NoSuchChat(f"More than one chat fits “{spoken}”: {', '.join(ids)}. Name the machine or point at one.")
    names = sorted({row["id"] for row in pool})
    near = difflib.get_close_matches(spoken.strip().lower(), names, n=3, cutoff=0.4) or [
        row["id"] for row in pool if low and low[0] == _said(row["name"])[:1]
    ][:3]
    tail_text = f" Closest: {', '.join(near)}." if near else ""
    raise NotListed(f"No chat is called “{spoken}”.{tail_text}")

