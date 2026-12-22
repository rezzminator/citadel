"""The chat door: the only code that runs the chat layer (`pfm chat`, binary named by CITADEL_PFM).

- list, status, last, history, send, new: one pfm command each; a failure raises ChatError with the layer's words.
- resolve: a spoken chat name and the fleet's rows -> one chat id, or NoSuchChat naming the closest.
- way_back: how a chat of a machine reaches this one's `citadel` command.
- project, project_root: the project a chat's folder belongs to, and that project's folder.
- work: the transcript size of a chat on this machine, of its newest copy.
- turn_started: pfm's `turn_started_at` as epoch seconds. unnamed: whether an id is of a chat pfm lists without a name.
- watching: pfm's watcher over every chat of this machine, line by line; parse_watch reads a line.
- asks: whether a chat at rest finished, waits on him, or was stopped, from its status.
- dialog: the question on a chat's screen, which its transcript holds only once it is answered.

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
import signal
from collections.abc import AsyncIterator
import time
from datetime import datetime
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
# Dies with the engine: the shell holds the engine's pipe, and its end (a SIGKILL included) kills the whole group;
# pfm left alone outlives its reader.
_TETHER = '"$@" </dev/null & exec >&-; cat >/dev/null; kill -9 0'
_WATCH_STATES = {"WORKING": "working", "IDLE": "idle", "BLOCKED": "blocked", "QUIET": "quiet", "EXIT": "dead", "DEAD": "dead"}
_WATCH_FIELD = re.compile(r' (idle_seconds|turn_started_at|quiet_seconds|error|lost_note|state_source)=("(?:[^"\\]|\\.)*"|\S+)$')
_CHOICE = re.compile(r"^\s*❯\s*\d+\.\s")
_CHOICE_FOOT = re.compile(r"(enter to select|esc to cancel)", re.IGNORECASE)
_RULE = re.compile(r"^\s*[─━╌]{10,}")
_QUESTION = re.compile(r'"question":\s*"((?:[^"\\]|\\.)*)')
_WORKTREES = ("/.claude/worktrees/", "/.worktrees/")
HOME_PROJECT = "home"
_UNNAMED = "(unnamed"  # how the id of a chat without a name begins: pfm gives no handle to reach it by
_NO_CHAT = "(no prompt)"  # pfm's name for an entry with no transcript
_FIRST_WORDS = 8


def unnamed(chat_id: str) -> bool:
    return chat_id.partition(":")[2].startswith(_UNNAMED)


def turn_started(value: Any) -> float | None:
    """An RFC 3339 stamp as epoch seconds; None when absent or unreadable."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        logger.warning(f"pfm's turn_started_at is no RFC 3339 time: {value!r}")
        return None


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


class Unanswered(ChatError):
    """The chat has given no answer yet: nothing failed."""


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
    rows: _list[dict[str, Any]] = []
    nameless: dict[tuple[str, str], int] = {}  # (machine, project) -> how many without a name so far
    for chat in data["chats"]:
        if not isinstance(chat, dict) or not all(isinstance(chat.get(field), str) for field in ("machine", "name", "state")):
            raise ChatError(f"the chat listing holds a row without machine, name or state: {json.dumps(chat)[:200]}")
        if chat["name"] == _NO_CHAT and chat["state"] == "unknown":  # no pane and no transcript
            continue
        prompt, name = chat.get("lastPrompt"), chat["name"]
        of = project(chat.get("dir"))
        ident = name
        if not name:
            if chat["state"] in ("dead", "lost") or not of:  # nothing live to speak of
                continue
            n = nameless[(chat["machine"], of)] = nameless.get((chat["machine"], of), 0) + 1
            number = f" {n}" if n > 1 else ""
            ident = f"{_UNNAMED} {of}{number})"  # stays while its words change
            words = " ".join(prompt.split()[:_FIRST_WORDS]) if isinstance(prompt, str) else ""
            name = f"unnamed chat{number} in {of}" + (f": {words}" if words else "")
        rows.append(
            {
                "id": f"{chat['machine']}:{ident}",
                "machine": chat["machine"],
                "name": name,
                "state": chat["state"],
                "dir": chat.get("dir"),
                "project": of,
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
    if unnamed(chat_id):
        raise ChatError("this chat has no name yet, and pfm gives no other handle to read it or send to it")
    machine, _, name = chat_id.partition(":")
    return name if machine == await here() else chat_id


async def status(chat_id: str) -> dict[str, Any]:
    return await _json("status", await address(chat_id), "--json")


async def last(chat_id: str) -> str:
    """The last finished answer, whole. Unanswered: there is none yet."""
    try:
        return (await _run("last", await address(chat_id))).strip()
    except ChatError as error:
        if re.search(r"has not (answered|written a transcript) yet", str(error)):
            raise Unanswered(str(error)) from None
        raise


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


async def watching(quiet_seconds: int) -> AsyncIterator[str]:
    """The lines of one `pfm chat watch` over every chat of this machine; raises ChatError when it ends by itself."""
    command = [_pfm(), "chat", "watch", "*", "--transitions", "--quiet-after", str(quiet_seconds)]
    pipe = asyncio.subprocess.PIPE
    try:
        proc = await asyncio.create_subprocess_exec("/bin/sh", "-c", _TETHER, "sh", *command, stdin=pipe, stdout=pipe, stderr=pipe, start_new_session=True)
    except OSError as error:
        raise ChatError(f"the chat layer could not be started: {error}") from error
    errors = asyncio.ensure_future(_tail(proc.stderr))
    try:
        while line := await proc.stdout.readline():
            if line.strip():
                yield line.decode(errors="replace").rstrip("\n")
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass  # already gone
        await proc.wait()
        said = await errors
    raise ChatError(f"pfm chat watch ended: {said or 'it said nothing'}")


async def _tail(stream: asyncio.StreamReader) -> str:
    kept = b""
    while chunk := await stream.read(4096):
        kept = (kept + chunk)[-500:]
    return kept.decode(errors="replace").strip()


def parse_watch(line: str) -> tuple[str, str, str | None, dict[str, str]]:
    """(word, chat name, state, fields) of a watcher line; ChatError for one it does not know. An ERROR has no state,
    and its name runs on into the cause."""
    word, _, rest = line.strip().partition(" ")
    fields = {}
    while found := _WATCH_FIELD.search(" " + rest):
        fields[found[1]] = found[2].strip('"')
        rest = rest[: found.start() - 1] if found.start() else ""
    state = _WATCH_STATES.get(word)
    if word == "SEEN":
        rest, _, state = rest.rpartition(" ")
    if not rest or not (state or word == "ERROR"):
        raise ChatError(f"pfm chat watch printed an unknown line: {line[:200]!r}")
    return word, rest, "error" if state == "idle" and "error" in fields else state, fields


def _unescaped(text: str) -> str:
    """The words of a JSON string's inside, which pfm may have cut within an escape."""
    try:
        return json.loads(f'"{text}"', strict=False)
    except ValueError:
        return re.sub(r"\\u?[0-9a-fA-F]{0,4}", " ", text).strip()


def asks(status_object: dict[str, Any]) -> tuple[str, str]:
    """What the end of a resting chat's transcript says: ("finished", ""), ("waits", its question), ("stopped", "") by
    him, ("open", what it waits for) for a turn whose end is not written: a dialog, or a transcript running late, or
    ("unwritten", "") before its first turn is. A status that could not be read ({}) hides no answer: finished."""
    last = status_object.get("last")
    if not isinstance(last, str):
        return ("unwritten" if status_object else "finished"), ""
    role, _, text = last.partition(" ")
    if role == "T":
        tool, _, given = text.partition("|")
        if tool == "AskUserQuestion":
            return "waits", " ".join(map(_unescaped, _QUESTION.findall(given)))
        return "open", f"a go for its {tool} call"
    if text.startswith(("[turn aborted", "[Request interrupted")) or (role == "U" and text.startswith(("<", "/"))):
        return "stopped", ""
    return ("open", "") if role == "U" else ("finished", "")


async def dialog(chat_id: str) -> str | None:
    """The words over an open list of choices on the chat's screen; None when none is open."""
    lines = [line for line in (await _run("capture", await address(chat_id))).splitlines() if line.strip()]
    chosen = max((n for n, line in enumerate(lines) if _CHOICE.match(line)), default=None)
    if chosen is None or not any(_CHOICE_FOOT.search(line) for line in lines[chosen:]):
        return None
    top = max((n for n, line in enumerate(lines[:chosen]) if _RULE.match(line)), default=chosen - 2)
    words = [line.strip() for line in lines[top + 1 : chosen]]
    return " ".join(words[1:] if len(words) > 1 else words)  # the first line is the dialog's title


def work(status_object: dict[str, Any]) -> int | None:
    """Bytes of the chat's transcript, found as `{session_id}.jsonl` under CITADEL_TRANSCRIPTS; else None."""
    session = status_object.get("session_id")
    if not isinstance(session, str) or not session or "/" in session:
        return None
    roots = os.environ.get("CITADEL_TRANSCRIPTS", "~/.claude/projects:~/.cc/*/projects").split(":")
    found: _list[str] = []
    for root in roots:
        found += glob.glob(os.path.join(os.path.expanduser(root), "*", f"{session}.jsonl"))
    return os.path.getsize(max(found, key=os.path.getmtime)) if found else None


def _said(text: str) -> str:
    """A name as it is spoken: no capitals, underscores or dashes."""
    return re.sub(r"[_\-\s]+", " ", text.strip().lower())


def resolve(spoken: str, rows: Any, pointed: str | None) -> str:
    """The id of the one chat `spoken` means; raises NoSuchChat naming the closest otherwise.

    Tried in order: exact name, then the spoken form, then a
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
    if not hits and len(low) >= 8:  # a chat without a name is also spoken of by its words alone
        hits = [row for row in pool if unnamed(row["id"]) and low in _said(row["name"])]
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
    by_name: dict[str, _list[str]] = {}
    for row in pool:
        by_name.setdefault(_said(row["name"]), []).append(row["id"])
    near = [i for name in difflib.get_close_matches(low, sorted(by_name), n=3, cutoff=0.0) for i in sorted(by_name[name])][:3]
    tail_text = f" Closest: {', '.join(near)}." if near else ""
    raise NotListed(f"No chat is called “{spoken}”.{tail_text}")

