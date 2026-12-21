"""The macOS side of the keeper: a per-user launchd agent that starts it at login and again whenever it ends.

- install, uninstall: the agent's plist written and loaded, or unloaded and removed.
- label, plist_file, plist: its name (one agent a port), its file and content.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path

from citadel import keeper

GONE_SECONDS = 15  # for launchd to let go of the agent it is told to drop


def label() -> str:
    """One agent a port, so a scratch engine's agent never replaces the owner's."""
    return "dev.citadel.engine" + ("" if keeper.port() == 4711 else f".{keeper.port()}")


def plist_file() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{label()}.plist"


def plist(repo: Path, state: Path, environ: dict[str, str]) -> bytes:
    """The agent, with the installing shell's PATH and CITADEL_* settings: launchd's own PATH holds none of the tools.
    A key given in the environment is never written: the file is plain text."""
    env = {name: value for name, value in environ.items() if name in ("PATH", "XDG_STATE_HOME", "LANG") or name.startswith("CITADEL_")}
    env["PATH"] = ":".join(dict.fromkeys(env.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin").split(":")))
    return plistlib.dumps(
        {
            "Label": label(),
            "ProgramArguments": [str(repo / ".venv" / "bin" / "python"), "-m", "citadel.keeper"],
            "WorkingDirectory": str(repo),
            "EnvironmentVariables": env,
            "RunAtLoad": True,
            "KeepAlive": True,
            "ProcessType": "Interactive",  # a voice call: no background throttling
            "StandardOutPath": str(state / "keeper.log"),
            "StandardErrorPath": str(state / "keeper.log"),
        }
    )


def _launchctl(*words: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *words], capture_output=True, text=True)


def _unload() -> None:
    target = f"gui/{os.getuid()}/{label()}"
    _launchctl("bootout", target)
    deadline = time.monotonic() + GONE_SECONDS
    while _launchctl("print", target).returncode == 0:
        if time.monotonic() > deadline:
            raise ValueError(f"macOS did not let go of {label()} within {GONE_SECONDS} seconds; run the command again")
        time.sleep(0.2)


def install(repo: Path, state: Path) -> None:
    """The agent on `repo`, in place of the one there was; the engine itself is not touched."""
    if sys.platform != "darwin":
        raise ValueError("only macOS has launchd; elsewhere keep `python -m citadel.keeper` running from your own supervisor")
    if not (repo / ".venv" / "bin" / "python").exists():
        raise ValueError(f"{repo} has no .venv: run `uv sync` there first")
    _unload()
    state.mkdir(parents=True, exist_ok=True)
    plist_file().parent.mkdir(parents=True, exist_ok=True)
    plist_file().write_bytes(plist(repo, state, dict(os.environ)))
    done = _launchctl("bootstrap", f"gui/{os.getuid()}", str(plist_file()))
    if done.returncode != 0:
        raise ValueError(f"macOS refused {plist_file()}: {done.stderr.strip()}")


def uninstall(state: Path) -> bool:
    """The agent and the keeper's files gone, the engine left as it is; False when none was installed."""
    if sys.platform != "darwin":
        raise ValueError("only macOS has launchd")
    was = plist_file().exists()
    _unload()
    plist_file().unlink(missing_ok=True)
    for name in ("keeper.json", "keeper.lock", "keeper.log", "serve.err", "dev.lock"):
        (state / name).unlink(missing_ok=True)
    return was
