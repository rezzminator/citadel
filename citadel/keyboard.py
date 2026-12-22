"""Which chat he is typing in himself: the focused Herdr pane, while its terminal is in front and a key was just pressed.

- chat_at: that chat's name and conversation id, as far as the pane says them, or None when he types elsewhere or it cannot be told.

shortcut: macOS with Herdr only; elsewhere every chat is announced. Upgrade when another host has a pane to ask.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys

from loguru import logger

TYPING = 30  # seconds since his last key or mouse move
_faults: set[str] = set()


def _run(*command: str) -> str:
    return subprocess.run(command, capture_output=True, text=True, timeout=3, check=True).stdout


def chat_at() -> tuple[str, ...] | None:
    if sys.platform != "darwin" or not shutil.which("herdr"):
        return None
    try:
        return _chat_at()
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError) as error:
        if str(error) not in _faults:  # once each
            _faults.add(str(error))
            logger.warning(f"the chat he types in cannot be told, so it is announced like any other: {error}")
        return None


def _chat_at() -> tuple[str, ...] | None:
    idle = re.search(r'"HIDIdleTime" = (\d+)', _run("ioreg", "-c", "IOHIDSystem", "-r", "-d", "1"))
    if not idle:
        raise ValueError("ioreg names no HIDIdleTime")
    if int(idle[1]) >= TYPING * 1_000_000_000:
        return None
    front = re.search(r"pid\"?\s*=\s*(\d+)", _run("lsappinfo", "info", "-only", "pid", _run("lsappinfo", "front").strip()))
    if not front:
        raise ValueError("lsappinfo names no front app")
    parents, clients = {}, []
    for line in _run("ps", "-axo", "pid=,ppid=,comm=").splitlines():
        pid, parent, command = line.split(None, 2)
        parents[pid] = parent
        if command.rsplit("/", 1)[-1] == "herdr":
            clients.append(pid)
    if not any(_under(pid, front[1], parents) for pid in clients):
        return None
    panes = json.loads(_run("herdr", "pane", "list"))["result"]["panes"]
    pane = next((pane for pane in panes if pane.get("focused")), {})
    said = (pane.get("label") or pane.get("terminal_title_stripped"), (pane.get("agent_session") or {}).get("value"))
    return tuple(word for word in said if word) or None


def _under(pid: str, ancestor: str, parents: dict[str, str]) -> bool:
    while pid in parents and pid != ancestor:
        pid = parents[pid]
    return pid == ancestor
