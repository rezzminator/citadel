"""Hot reload for the engine and the page while they are being built: `citadel dev`.

- watch: the loop; every change on disk that settles and passes the tests goes live by one restart.
- stamps: the watched files and when each last changed.
- spoken_lately: whether a restart would cut into a conversation.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from loguru import logger

from citadel import app, keeper

REPO = Path(__file__).parents[1]
WATCHED = ("citadel/**/*.py", "citadel/**/*.md", *(f"{name}**/*" if name.endswith("/") else name for name in app.PAGE_SOURCES))
SETTLE = 10  # seconds without another change before the tests run
UNSPOKEN = 30  # seconds neither side has spoken before a restart
LOOK = 1.0  # seconds between looks


def stamps(repo: Path) -> dict[str, float]:
    found = {path for pattern in WATCHED for path in repo.glob(pattern) if path.is_file()}
    return {str(path.relative_to(repo)): path.stat().st_mtime for path in sorted(found)}


def spoken_lately(call: dict[str, Any] | None) -> bool:
    return bool(call) and call["unspoken"] < UNSPOKEN


def checks(repo: Path, changed: set[str]) -> list[tuple[list[str], Path]]:
    """The tests a change must pass, each with the folder it runs in."""
    steps = []
    if any(name.startswith("citadel/") for name in changed):
        steps.append(([sys.executable, "-m", "ruff", "check", "-q", "citadel", "tests"], repo))
        steps.append(([sys.executable, "-m", "pytest", "-q", "-x"], repo))
    if any(name.startswith("page/") for name in changed):
        if changed & {"page/package.json", "page/bun.lock"}:
            steps.append((["bun", "install"], repo / "page"))
        steps.append((["bun", "test"], repo / "page"))
    return steps


def passes(repo: Path, changed: set[str]) -> bool:
    env = {name: value for name, value in os.environ.items() if not name.startswith("CITADEL_")}  # the running engine's key and state are not the tests'
    for step, where in checks(repo, changed):
        done = subprocess.run(step, cwd=where, env=env, capture_output=True, text=True)
        if done.returncode != 0:
            say(f"not live: `{' '.join(step[-3:])}` failed\n" + "\n".join((done.stdout + done.stderr).strip().splitlines()[-15:]))
            return False
    return True


def say(text: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {text}", flush=True)


def engine_since(state: Path) -> float:
    """When the running engine started; without one, any moment is later."""
    return keeper.engine_file(state).stat().st_mtime if keeper.engine_found(state) else float("inf")


def watch(state: Path, restart: Callable[[Path], None], repo: Path = REPO, kept: int | None = None) -> None:
    """`kept`: the pid of the keeper that started it; it leaves when that keeper is gone or its own code changed, and a new one follows."""
    from citadel.cli import request

    held = keeper.lock(state / "dev.lock", wait=kept is not None)
    if not held:
        raise keeper.Failed("a hot reload already runs here; it writes to dev.log beside engine.log")
    since = engine_since(state)
    live = {name: at for name, at in stamps(repo).items() if at <= since}  # what the running engine is taken to run
    owed: set[str] = set()  # changed and not live yet: a later change is tested with them, since a restart takes both
    say(f"watching {repo}")
    while True:
        time.sleep(LOOK)
        if kept is not None and os.getppid() != kept:
            return
        now = stamps(repo)
        changed = {name for name in live.keys() | now.keys() if live.get(name) != now.get(name)}
        if not changed or time.time() - max(now.values()) < SETTLE:
            continue
        say(f"changed: {', '.join(sorted(changed))}")
        live = now  # a change that fails its tests waits for the next one
        owed |= changed
        if not passes(repo, owed):
            continue
        try:
            while stamps(repo) == now and spoken_lately(request(state, "GET", "/api/state")["call"]):
                time.sleep(LOOK)
        except keeper.Failed as error:  # no engine answers: nobody is speaking to it
            logger.warning(f"dev: the engine's state could not be read before the restart: {error}")
        if stamps(repo) != now:
            continue
        if keeper.stopped(state):
            say("the engine is stopped: this goes live when it is started")
            continue
        own_code = any(name.endswith(".py") for name in owed)
        for last in (False, True):  # a restart that failed halfway may have left no engine: the second one starts it
            try:
                restart(state)
                say("live")
                owed.clear()
                break
            except keeper.Failed as error:
                say(f"the restart failed{'' if last else ', trying once more'}: {error}")
        if kept is not None and own_code:
            return
