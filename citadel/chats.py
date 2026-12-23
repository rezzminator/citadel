"""The chat door: the only code that runs the chat layer (`pfm chat`, binary named by CITADEL_PFM).

- list, status, last, history, send, new: one pfm command each; a failure raises ChatError with the layer's words.
- label: what a chat without a name is called; called, listed_as: the words for a chat id, never a pfm id; worded: a
  text of pfm's with each of its ids replaced by those words.
- resolve: a spoken chat name and the fleet's rows -> one chat id, or NoSuchChat naming the closest.
- way_back: how a chat of a machine reaches this one's `citadel` command.
- project, project_root: the project a chat's folder belongs to, and that project's folder.
- work: the transcript size of a chat on this machine, of its newest copy.
- turn_started: pfm's `turn_started_at` as epoch seconds. unnamed: whether an id is of a chat pfm lists without a name.
- watching: pfm's watcher over every chat of this machine, line by line; parse_watch reads a line.
- herd: Herdr's readings of a machine's agents (herdr.py).
- command, command_there, tethered: a program run to its end, here or on another machine; one that lives until its reader ends.
- asks: whether a chat at rest finished, waits on him, or was stopped, from its status.
- dialog: the question on a chat's screen, which its transcript holds only once it is answered.

A chat id is `machine:name`, of a chat without a name `machine:{pfm's id}`; the layer addresses a chat here by the
part after the machine and one elsewhere by the whole. A row pfm gives an id carries it as `key`, which a new name keeps,
and as `session` the terminal session it runs in, which a new id keeps.
"""

from __future__ import annotations

import asyncio
import difflib
import glob
import json
import os
import re
import signal
import time
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing, asynccontextmanager
from datetime import datetime
from typing import Any

from loguru import logger

from citadel import herdr, signature

_list = list  # `list` below is the door's own function
LIST_TIMEOUT = 45  # pfm gives each linked machine 15 s, then says which one failed: a shorter wait here loses them all
TIMEOUT = 30
NEW_TIMEOUT = 120  # pfm chat new waits up to 30 s for the TUI to draw, then a step per rename and prompt
ROW_PROMPT = 200
_THIS = {"", "this", "this chat", "this one", "here"}
_ERROR_KEYS = ("error", "reason", "message", "why", "detail", "text")
_here: dict[str, str] = {}  # pfm binary -> this machine's name
WAY_SECONDS = 600  # how long a way back found, or found missing, is trusted
_ways: dict[tuple[str, str], tuple[float, signature.WayBack]] = {}  # (pfm binary, machine) -> (when, the way)
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5"]
# A connection of its own, not one shared with his other ssh calls; a line gone silent ends it within a minute.
SSH_ALONE = ["ssh", "-S", "none", "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4", "-o", "BatchMode=yes"]
SENDER = "Citadel"  # the sender's session Citadel states on every call, as pfm's ledger keeps it
REPLY = "citadel tell"  # pfm ends a message with `to reply: call "{this}" <message>`: the command that reaches him
# pfm's words for a prompt typed or handed over with its submission unknown (its typed_unconfirmed results),
# and the deadline cutting a send off: the prompt may be in the chat.
_UNKNOWN = ("unconfirmed", "could not confirm", "do not retry blindly", "submit cancelled", "confirmation failed", "timed out after")
# Dies with the engine: the shell holds the engine's pipe, and its end (a SIGKILL included) kills the whole group;
# pfm left alone outlives its reader.
_TETHER = '"$@" </dev/null & exec >&-; cat >/dev/null; kill -9 0'
_WATCH_STATES = {"WORKING": "working", "IDLE": "idle", "BLOCKED": "blocked", "QUIET": "quiet", "EXIT": "dead", "DEAD": "dead"}
_WATCH_FIELD = re.compile(r' (idle_seconds|turn_started_at|quiet_seconds|error|lost_note|state_source|last|answer|answer_error)=("(?:[^"\\]|\\.)*"|\S+)$')
_WATCH_ID = re.compile(r' id=([^\s"]+)$')  # ends the line of a chat without a name, never a quoted text
_CHOICE = re.compile(r"^\s*❯\s*\d+\.\s")
_CHOICE_FOOT = re.compile(r"(enter to select|esc to cancel)", re.IGNORECASE)
_RULE = re.compile(r"^\s*[─━╌]{10,}")
_QUESTION = re.compile(r'"question":\s*"((?:[^"\\]|\\.)*)')
_WORKTREES = ("/.claude/worktrees/", "/.worktrees/")
HOME_PROJECT = "home"
_UNNAMED = "(unnamed"  # how the id of a chat without a name begins: pfm gives no handle to reach it by
_NO_CHAT = "(no prompt)"  # pfm's name for an entry with no transcript
_FIRST_WORDS = 8
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_HANDLE = re.compile(rf"seat:.+|{_UUID}", re.IGNORECASE)  # pfm's durable handles, never spoken
_ID_IN_WORDS = re.compile(rf"(?<![\w-])(?:[\w.-]+:)??(?:seat:[\w-]+(?:\.[\w-]+)*|{_UUID})(?![\w-])", re.IGNORECASE)
_NOT_LIVE = ("dead", "lost", "resumable")
_labels: dict[str, str] = {}  # chat id -> label, of every chat listed without a name: a gone one is still spoken of
_numbers: dict[str, dict[str, tuple[str | None, int]]] = {}  # pfm binary -> chat id -> (project, its number)


def label(of: str | None, number: int) -> str:
    """What a chat without a name is called."""
    return "unnamed chat" + (f" {number}" if number > 1 else "") + (f" in {of}" if of else "")


def called(chat_id: str) -> str:
    """The words for a chat: its name, of one without a name its label."""
    if chat_id in _labels:
        return _labels[chat_id]
    if _HANDLE.fullmatch(chat_id):  # pfm's bare word for a chat
        return next((words for held, words in _labels.items() if held.partition(":")[2] == chat_id), label(None, 1))
    head, colon, tail = chat_id.partition(":")
    name = tail if colon else head
    return label(None, 1) if _HANDLE.fullmatch(name) else name


def listed_as(chat_id: str) -> str:
    """A chat among several: its id, of one without a name its label and machine."""
    said = called(chat_id)
    head, colon, tail = chat_id.partition(":")
    return chat_id if said == (tail if colon else head) else f"{said} on {chat_id.partition(':')[0]}"


def unided(text: str) -> str:
    """Words that name a chat, every id in them said as `called` says it."""
    return _ID_IN_WORDS.sub(lambda found: called(found[0]), text)


def worded(text: str) -> str:
    """pfm's error words: only the id of a listed nameless chat takes its label; one inside a path stays."""
    ids: dict[str, str] = {}
    for chat_id in _numbers.get(_pfm(), {}):
        for form in (chat_id, chat_id.partition(":")[2]):
            ids.setdefault(form.lower(), _labels[chat_id])  # one id on two machines: the first
    if not ids:
        return text
    forms = "|".join(map(re.escape, sorted(ids, key=len, reverse=True)))
    return re.sub(rf"(?<![\w/\\-])(?:{forms})(?![\w/-]|\.\w)", lambda found: ids[found[0].lower()], text, flags=re.IGNORECASE)


def _reworded(text: str) -> str:
    """`worded`, with pfm's own words kept in the log where they differ."""
    said = worded(text)
    if said != text:
        logger.warning(f"pfm's own words: {text}")
    return said


def _number(rows: _list[dict[str, Any]], down: set[str]) -> None:
    """Labels the rows without a name that pfm gave an id: a chat keeps its number while it is listed."""
    held = _numbers.setdefault(_pfm(), {})
    listed = {row["id"] for row in rows if row.get("nameless")}
    for chat_id in [chat_id for chat_id in held if chat_id not in listed and chat_id.partition(":")[0] not in down]:
        del held[chat_id]
    worded = {row["name"].partition(":")[0] for row in rows if unnamed(row["id"])}  # labels of rows pfm gave no id
    for row in rows:
        if not row.get("nameless"):
            continue
        if row["id"] not in held or held[row["id"]][0] != row["project"]:
            taken = {number for of, number in held.values() if of == row["project"]}
            held[row["id"]] = (row["project"], next(n for n in range(1, len(held) + len(worded) + 2) if n not in taken and label(row["project"], n) not in worded))
        row["name"] = _labels[row["id"]] = label(*held[row["id"]])


def unread(chat_id: str) -> str:
    """What he is told when its answer could not be read."""
    return f"I could not read what {called(chat_id)} answered. Ask me to read it again."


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


async def _run(*args: str, timeout: float = TIMEOUT, group: str = "chat", env: dict[str, str] | None = None, answers: Callable[[str], bool] | None = None) -> str:
    return await command([_pfm(), group, *args], f"pfm {group} {args[0]}", timeout, env, answers)


async def command(command: _list[str], said: str, timeout: float, env: dict[str, str] | None = None, answers: Callable[[str], bool] | None = None, reads: bool = False) -> str:
    """What it printed; ChatError when it fails, unless `answers` finds its answer in what it printed. One that only
    `reads` is ended with its caller; any other is left to finish what it does."""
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
    except asyncio.CancelledError:
        if reads and proc.returncode is None:
            proc.kill()  # not waited for: what it started may hold its pipes
        raise
    text, errors = out.decode(errors="replace"), err.decode(errors="replace")
    if proc.returncode and not (answers and answers(text)):
        raise ChatError(_reworded((errors or text).strip()) or f"{said} failed with exit {proc.returncode}")
    return text


def _answers(shape: Callable[[Any], bool]) -> Callable[[str], bool]:
    """Whether a command that exited non-zero printed its answer all the same, as pfm does for a machine that failed or a dead chat."""

    def answers(printed: str) -> bool:
        try:
            return shape(json.loads(printed))
        except ValueError:
            return False

    return answers


async def _json(*args: str, timeout: float = TIMEOUT, shape: Callable[[Any], bool] = lambda _: False) -> Any:
    out = await _run(*args, timeout=timeout, answers=_answers(shape))
    try:
        return json.loads(out)
    except ValueError as error:
        raise ChatError(f"pfm chat {args[0]} did not answer in JSON: {worded(out)[:200].strip()!r}") from error


def _failure(entry: Any) -> dict[str, str]:
    if isinstance(entry, dict) and isinstance(entry.get("machine"), str):
        for key in _ERROR_KEYS:
            if isinstance(entry.get(key), str):
                return {"machine": entry["machine"], "error": _reworded(entry[key])}
    if isinstance(entry, str) and ": " in entry:
        machine, why = entry.split(": ", 1)
        return {"machine": machine, "error": _reworded(why)}
    return {"machine": "?", "error": _reworded(json.dumps(entry, ensure_ascii=False))}


async def list() -> tuple[list[dict[str, Any]], list[dict[str, str]]]:  # noqa: A001 - the spec's name
    """(rows, failures): every chat of every machine; a machine that could not be listed is a failure."""
    data = await _json("ls", "--all", "--json", timeout=LIST_TIMEOUT, shape=lambda data: isinstance(data, dict) and "chats" in data)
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
        handle = chat["id"] if isinstance(chat.get("id"), str) and chat["id"] else None
        if not name and handle:
            if chat["state"] in _NOT_LIVE or (chat["state"] == "unknown" and not chat.get("session")):  # no pane, no chat
                continue
            ident = handle
        elif not name:
            if chat["state"] in ("dead", "lost") or not of:  # nothing live to speak of
                continue
            n = nameless[(chat["machine"], of)] = nameless.get((chat["machine"], of), 0) + 1
            number = f" {n}" if n > 1 else ""
            ident = f"{_UNNAMED} {of}{number})"  # stays while its words change
            words = " ".join(prompt.split()[:_FIRST_WORDS]) if isinstance(prompt, str) else ""
            name = label(of, n) + (f": {words}" if words else "")
        rows.append(
            {
                "id": f"{chat['machine']}:{ident}",
                "machine": chat["machine"],
                "name": name,
                "state": chat["state"],
                "dir": chat.get("dir"),
                "project": of,
                "last_prompt": prompt[:ROW_PROMPT] if isinstance(prompt, str) else None,
                **({"key": f"{chat['machine']}:{handle}"} if handle else {}),
                **({"session": chat["session"]} if handle and isinstance(chat.get("session"), str) and chat["session"] else {}),
                **({"nameless": True} if handle and not chat["name"] else {}),
            }
        )
    failures = [_failure(entry) for entry in data.get("failures") or []]
    _number(rows, {failure["machine"] for failure in failures})
    return rows, failures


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
    """ChatError for a chat pfm does not find; a dead one has a status."""
    found = lambda data: isinstance(data, dict) and data.get("state") not in (None, "not-found")  # noqa: E731
    return await _json("status", await address(chat_id), "--json", shape=found)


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


async def _host(machine: str) -> str | None:
    """The ssh host of a machine pfm links; None for one it does not."""
    # it exits non-zero when any machine it links does not answer, those that do listed all the same
    return _links(await _run("ls", group="link", answers=lambda printed: machine in _links(printed))).get(machine)


async def command_there(host: str, line: str) -> str:
    """What `line`, which only reads, prints on the machine."""
    return await command([*SSH, host, line], f"ssh {host}", TIMEOUT, reads=True)


async def _way_over(machine: str) -> signature.WayBack:
    try:
        there = await _host(machine)
        back = _links(await command_there(there, "pfm link ls")).get(await here()) if there else None
        if back and re.fullmatch(r"[\w.@-]+", back):
            await command_there(there, f"{' '.join(SSH)} {back} test -x .local/bin/citadel")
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
    async with tethered([_pfm(), "chat", "watch", "*", "--transitions", "--quiet-after", str(quiet_seconds)]) as (proc, errors):
        while line := await proc.stdout.readline():
            if line.strip():
                yield line.decode(errors="replace").rstrip("\n")
    raise ChatError(f"pfm chat watch ended: {errors.result() or 'it said nothing'}")


async def herd(machine: str) -> AsyncIterator[_list[dict[str, Any]]]:
    """Herdr's readings of the agents on `machine` (herdr.agents); raises ChatError when it is lost."""
    host = None
    if machine != await here():
        host = await _host(machine)
        if host is None:
            raise ChatError(f"pfm links no machine called {machine}")
    async with aclosing(herdr.agents(host)) as readings:
        async for reading in readings:
            yield reading


@asynccontextmanager
async def tethered(command: _list[str]) -> AsyncIterator[tuple[asyncio.subprocess.Process, asyncio.Task]]:
    """A long-lived program and the end of what it says on stderr, whole once it ended; gone when this ends or the engine does."""
    pipe = asyncio.subprocess.PIPE
    try:
        proc = await asyncio.create_subprocess_exec("/bin/sh", "-c", _TETHER, "sh", *command, stdin=pipe, stdout=pipe, stderr=pipe, start_new_session=True)
    except OSError as error:
        raise ChatError(f"the chat layer could not be started: {error}") from error
    errors = asyncio.ensure_future(_tail(proc.stderr))
    try:
        yield proc, errors
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass  # already gone
        await proc.wait()
        await errors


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
    if found := _WATCH_ID.search(rest):  # only as the line's last field: a stand-in name may hold the same words
        fields["id"], rest = found[1], rest[: found.start()]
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
    before, _, after = rest.rpartition(" on ")  # as `listed_as` says it: "{label} on {machine}"
    labelled = any(row.get("nameless") and _said(row["name"]) == _said(before) for row in rows)  # only a label is said with its machine
    if not on and labelled and _said(after) in machines and not any(_said(row["name"]) == _said(rest) for row in rows):
        on, rest = _said(after), before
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
        raise NoSuchChat(f"More than one chat fits “{spoken}”: {', '.join(map(listed_as, ids))}. Name the machine or point at one.")
    by_name: dict[str, _list[str]] = {}
    for row in pool:
        by_name.setdefault(_said(row["name"]), []).append(row["id"])
    near = [i for name in difflib.get_close_matches(low, sorted(by_name), n=3, cutoff=0.0) for i in sorted(by_name[name])][:3]
    tail_text = f" Closest: {', '.join(map(listed_as, near))}." if near else ""
    raise NotListed(f"No chat is called “{spoken}”.{tail_text}")

