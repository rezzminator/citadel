"""Herdr's own word on every agent of a machine: the status his terminal shows, read over its socket.

- agents(host): a full reading of the machine's running Herdr sessions at the start, at each change Herdr tells and every
  READ_AGAIN seconds; ends when other sessions run, raises ChatError when Herdr or the way to it is lost.
  A reading is a list of {session: the conversation's id, name, status, completion}: `done` is finished and not looked at,
  `idle` looked at; completion counts up at each finished turn.

Another machine's sockets are forwarded here by one ssh that runs nothing over there, so nothing can stay behind on it.
Herdr is only read: no focus, no prompt, no mark.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import tempfile
import time
from collections.abc import AsyncIterator
from typing import Any

from citadel import chats  # the chat door hands this module on; its names are read when a call runs

READ_AGAIN = 10.0
SESSIONS_AGAIN = 300.0  # another Herdr session may have been opened or closed
ANSWER = 10.0  # seconds Herdr has for one answer
CONNECT = 25.0
LINE = 2**24  # bytes of one answer
# pane.agent_status_changed is told of one named pane; these tell that there are other panes to name
_EVENTS = ("pane.agent_detected", "pane.created", "pane.closed", "pane.exited", "pane.moved")


async def agents(host: str | None) -> AsyncIterator[list[dict[str, Any]]]:
    running, looked = await _sessions(host), time.monotonic()
    if not running:
        raise chats.ChatError("no Herdr runs there")
    told = asyncio.Event()
    ears: dict[str, tuple[set[str], asyncio.Task]] = {}  # socket -> (the panes named to it, its reader)
    async with _near(host, running) as sockets:
        try:
            while True:
                told.clear()
                found = [await _ask(socket, "agent.list") for socket in sockets]
                listed = [agent for result in found for agent in result["agents"]]
                for socket, result in zip(sockets, found, strict=True):
                    panes = {agent["pane_id"] for agent in result["agents"]}
                    held, reader = ears.get(socket, (None, None))
                    if reader and reader.done():
                        raise chats.ChatError(f"Herdr's events ended: {reader.exception() or 'it closed them'}")
                    if held != panes:
                        ears[socket] = (panes, await _listen(socket, panes, told))
                        told.set()  # what happened before it listened is in the next reading
                        if reader:
                            reader.cancel()
                yield [_agent(agent) for agent in listed]
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(told.wait(), READ_AGAIN)
                if time.monotonic() - looked > SESSIONS_AGAIN:
                    if await _sessions(host) != running:
                        return
                    looked = time.monotonic()
        except (OSError, KeyError, TypeError, ValueError, asyncio.TimeoutError) as error:
            raise chats.ChatError(f"Herdr could not be read: {type(error).__name__}: {error}") from error
        finally:
            for _, reader in ears.values():
                reader.cancel()
            await asyncio.gather(*(reader for _, reader in ears.values()), return_exceptions=True)


def _agent(agent: dict[str, Any]) -> dict[str, Any]:
    return {
        "session": (agent.get("agent_session") or {}).get("value"),
        "name": agent.get("terminal_title_stripped"),
        "status": agent["agent_status"],
        "completion": agent.get("completion_seq"),
    }


async def _sessions(host: str | None) -> list[str]:
    """The socket paths of the machine's running Herdr sessions."""
    out = await (chats.command_there(host, "herdr session list --json") if host else chats.command(["herdr", "session", "list", "--json"], "herdr session list", chats.TIMEOUT))
    try:
        return sorted(session["socket_path"] for session in json.loads(out)["sessions"] if session["running"])
    except (ValueError, KeyError, TypeError) as error:
        raise chats.ChatError(f"herdr session list has an unknown shape: {out[:200]!r}") from error


@contextlib.asynccontextmanager
async def _near(host: str | None, sockets: list[str]) -> AsyncIterator[list[str]]:
    """The sockets as this machine reaches them."""
    if host is None:
        yield sockets
        return
    folder = tempfile.mkdtemp(prefix="citadel-herdr-")
    near = [os.path.join(folder, str(n)) for n in range(len(sockets))]
    forwards = [part for here, there in zip(near, sockets, strict=True) for part in ("-L", f"{here}:{there}")]
    try:
        async with chats.tethered([*chats.SSH_ALONE, "-N", "-o", "ExitOnForwardFailure=yes", *forwards, host]) as (ssh, errors):
            ended, deadline = asyncio.ensure_future(ssh.stdout.read()), time.monotonic() + CONNECT
            try:
                while not (up := all(map(os.path.exists, near))) and not ended.done():
                    if time.monotonic() > deadline:
                        raise chats.ChatError(f"ssh {host} did not connect within {CONNECT:g} s")
                    await asyncio.sleep(0.05)
                if up:
                    yield near
            finally:
                ended.cancel()
        if not up:
            raise chats.ChatError(f"ssh {host} ended: {errors.result() or 'it said nothing'}")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


async def _call(socket: str, method: str, params: dict[str, Any]) -> tuple[Any, asyncio.StreamReader, asyncio.StreamWriter]:
    """One request on a connection of its own, as Herdr takes them; the caller closes it."""
    reader, writer = await asyncio.open_unix_connection(socket, limit=LINE)
    try:
        writer.write(json.dumps({"id": "citadel", "method": method, "params": params}).encode() + b"\n")
        line = await reader.readline()
        if not line:
            raise chats.ChatError(f"Herdr closed the connection before it answered {method}")
        answer = json.loads(line)
        if "result" not in answer:
            raise chats.ChatError(f"Herdr refused {method}: {json.dumps(answer.get('error'))[:200]}")
        return answer["result"], reader, writer
    except BaseException:
        writer.close()
        raise


async def _ask(socket: str, method: str) -> Any:
    result, _, writer = await asyncio.wait_for(_call(socket, method, {}), ANSWER)
    writer.close()
    return result


async def _listen(socket: str, panes: set[str], told: asyncio.Event) -> asyncio.Task:
    """Subscribed when this returns; the task sets `told` at each event and at its end."""
    subscriptions = [{"type": kind} for kind in _EVENTS] + [{"type": "pane.agent_status_changed", "pane_id": pane} for pane in sorted(panes)]
    _, reader, writer = await asyncio.wait_for(_call(socket, "events.subscribe", {"subscriptions": subscriptions}), ANSWER)

    async def read() -> None:
        try:
            while await reader.readline():
                told.set()
        finally:
            writer.close()
            told.set()

    return asyncio.ensure_future(read())
