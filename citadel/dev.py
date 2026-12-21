"""Hot reload for the engine and the page while they are being built: `citadel dev`.

- watch: the loop; every change on disk that settles and passes the tests goes live by one restart.
- stamps: the watched files and when each last changed.
- spoken_lately: whether a restart would cut into a conversation.
"""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from loguru import logger

REPO = Path(__file__).parents[1]
WATCHED = ("citadel/**/*.py", "citadel/**/*.md", "page/src/**/*", "page/index.html")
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
        steps.append((["bun", "test"], repo / "page"))
    return steps


def passes(repo: Path, changed: set[str]) -> bool:
    for step, where in checks(repo, changed):
        done = subprocess.run(step, cwd=where, capture_output=True, text=True)
        if done.returncode != 0:
            say(f"not live: `{' '.join(step[-3:])}` failed\n" + "\n".join((done.stdout + done.stderr).strip().splitlines()[-15:]))
            return False
    return True


def say(text: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {text}", flush=True)


def watch(state: Path, restart: Callable[[Path], None], repo: Path = REPO) -> None:
    from citadel.cli import Failed, request

    live = stamps(repo)  # what the running engine is taken to run
    say(f"watching {repo}")
    while True:
        time.sleep(LOOK)
        now = stamps(repo)
        changed = {name for name in live.keys() | now.keys() if live.get(name) != now.get(name)}
        if not changed or time.time() - max(now.values()) < SETTLE:
            continue
        say(f"changed: {', '.join(sorted(changed))}")
        live = now  # a change that fails its tests waits for the next one
        if not passes(repo, changed):
            continue
        try:
            while stamps(repo) == now and spoken_lately(request(state, "GET", "/api/state")["call"]):
                time.sleep(LOOK)
        except Failed as error:  # no engine answers: nobody is speaking to it
            logger.warning(f"dev: the engine's state could not be read before the restart: {error}")
        if stamps(repo) != now:
            continue
        for last in (False, True):  # a restart that failed halfway may have left no engine: the second one starts it
            try:
                restart(state)
                say("live")
                break
            except Failed as error:
                say(f"the restart failed{'' if last else ', trying once more'}: {error}")
