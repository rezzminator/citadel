"""What brings Citadel back: a small process macOS keeps alive (launchd.py), holding the engine and the hot reload alive.

- keep: the loop (`python -m citadel.keeper`): starts what ended, waits longer after each quick death, honours a stop.
- kept, wish, wish_write, why_down: whether a keeper runs and what it says; what the owner asked for last; why no engine answers.
- engine_found, lock: the engine that runs now; the one-holder files that keep two engines or two reload loops apart.
- port: where the engine listens. Failed: what every verb raises.

Only the standard library: broken code elsewhere in the package must not stop the one process that can say so.
"""

from __future__ import annotations

import fcntl
import html
import json
import os
import re
import signal
import socketserver
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import IO, Any

from citadel.state import engine_file, log_file, state_dir

LOOK = 0.3  # seconds between looks
STEADY = 60  # seconds a process must have lived for its end to be no failed start
WAIT_MOST = 60  # seconds between tries at the most
TELL_AFTER = 3  # failed starts in a row before the page is told it needs its owner
STOPPED = "Citadel is stopped, as you asked. To start it, open Citadel from Spotlight or run `citadel up`."


class Failed(Exception):
    """A verb could not do its job; the message says why in words the owner can act on. It lives here because
    `python -m citadel.cli` loads cli.py twice, and a class of its own there would be two."""


def port() -> int:
    return int(os.environ.get("CITADEL_PORT", "4711"))


def engine_found(state: Path) -> dict[str, Any] | None:
    """engine.json of a live engine, else None. The pid's command line is read too: after a reboot another program may
    have the pid, and an ended child nobody reaped still has one."""
    try:
        found = json.loads(engine_file(state).read_text(encoding="utf-8"))
        args = subprocess.run(["ps", "-o", "args=", "-p", str(found["pid"])], capture_output=True, text=True).stdout
    except (FileNotFoundError, ValueError, KeyError):
        return None
    return found if "citadel" in args and "serve" in args else None


def lock(path: Path, wait: bool = False) -> IO[str] | None:
    """The file held by this process alone until it ends, None when another holds it (`wait`: until that one ends)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    file = open(path, "a", encoding="utf-8")
    try:
        fcntl.flock(file, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except BlockingIOError:
        file.close()
        return None
    return file


def _write(path: Path, text: str) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def wish(state: Path) -> tuple[str, int]:
    """What the owner asked for last, "up" or "stopped", and when: a new "up" also means try now."""
    path = state / "wish"
    try:
        return path.read_text(encoding="utf-8").strip(), path.stat().st_mtime_ns
    except FileNotFoundError:
        return "up", 0


def wish_write(state: Path, word: str) -> None:
    state.mkdir(parents=True, exist_ok=True)
    _write(state / "wish", word)


def stopped(state: Path) -> bool:
    return wish(state)[0] == "stopped"


def kept(state: Path) -> dict[str, Any] | None:
    """What the running keeper last wrote (pid, repo, fault), None when no keeper runs."""
    try:
        with open(state / "keeper.lock", encoding="utf-8") as file:
            fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return None
    except FileNotFoundError:
        return None
    except BlockingIOError:
        try:
            return json.loads((state / "keeper.json").read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):  # it began this moment
            return None


def why_down(state: Path) -> str:
    """Why no engine answers, in the owner's words."""
    if stopped(state):
        return STOPPED
    keeper = kept(state)
    if not keeper:
        return "no engine is running: start one with `citadel up`"
    if fault := keeper["fault"]:
        return f"{fault['text']} Failed starts in a row: {fault['tries']}; the next try is in {max(0, round(fault['next'] - time.time()))} s."
    return "the engine is starting; ask again in a few seconds"


def cause(code: int, said: str, repo: Path) -> str:
    """Why a start failed, from the exit code and what the engine said on stderr."""
    lines = [line.strip() for line in said.splitlines() if line.strip()]
    where = re.findall(r'File "([^"]+)", line (\d+)', said)
    if where:
        file, line = next((w for w in reversed(where) if w[0].startswith(f"{repo}/citadel/")), where[-1])
        return f"the code does not run: {lines[-1]} ({file}, line {line}). Fix that line."
    if told := [line for line in lines if line.startswith("citadel serve: ")]:  # libraries write there too
        return told[-1].removeprefix("citadel serve: ").rstrip(".") + "."
    if code < 0:
        return f"something ended it ({signal.Signals(-code).name}); {log_file()} holds its last words."
    return f"it ended with code {code}; {log_file()} holds the reason."


class Held:
    """One process the keeper starts again whenever it ends."""

    def __init__(self, verb: str, state: Path, repo: Path, output: Path):
        self.verb, self.state, self.repo, self.output = verb, state, repo, output
        self.child: subprocess.Popen | None = None
        self.since: float | None = None  # when the running one started, None while none runs
        self.wished = 0  # the stamp of the wish the keeper acts on; a fault carries it
        self.forgive()

    def forgive(self) -> None:
        """The next start is due now, whatever failed before."""
        self.tries, self.due, self.fault = 0, 0.0, None

    def start(self) -> None:
        self.output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if self.verb == "serve" else os.O_APPEND)
        out = os.open(self.output, flags, 0o600)
        try:
            # its own session: the keeper's end, and launchd clearing the keeper's process group, leave it running
            self.child = subprocess.Popen(
                [sys.executable, "-m", "citadel.cli", self.verb, "--kept", str(os.getpid())],
                cwd=self.repo, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL if self.verb == "serve" else out, stderr=out, start_new_session=True,
            )
        finally:
            os.close(out)
        self.since = time.time()

    def ended(self) -> None:
        """Counts the end just seen: at once after a steady life, else after 1, 2, 4… seconds, WAIT_MOST at the most."""
        now, code = time.time(), self.child.returncode if self.child else 0
        lived, self.since = now - (self.since or 0), None
        if lived >= STEADY:
            self.forgive()
        else:
            self.tries += 1
            self.due = now + min(WAIT_MOST, 2 ** (self.tries - 1))
            said = self.output.read_text(encoding="utf-8", errors="replace") if self.verb == "serve" and self.child else ""
            self.fault = {"text": f"Citadel cannot stay up: {cause(code, said, self.repo)}", "at": now, "tries": self.tries, "next": self.due, "wish": self.wished}
        say(f"{self.verb} ended (code {code}); next start in {max(0, round(self.due - now))} s" + (f": {self.fault['text']}" if self.fault else ""))
        self.child = None

    def tend(self, running: bool) -> None:
        if self.child and self.child.poll() is not None or self.since and not self.child and not running:
            self.ended()
        elif running and not self.since:  # started by another hand: adopted
            self.since = time.time()
        elif self.since and time.time() - self.since >= STEADY:
            self.forgive()
        if not running and not self.child and time.time() >= self.due:
            self.start()


class _Server(ThreadingHTTPServer):
    def server_bind(self) -> None:
        """Without HTTPServer's reverse name lookup between bind and listen: on macOS it can take over half a minute."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Answer:
    """Answers on the engine's port while no engine can: every request gets 503 and the reason, which the page shows."""

    def __init__(self) -> None:
        self.text = ""
        self.server: _Server | None = None

    def open(self, text: str) -> None:
        self.text = text
        if self.server:
            return
        answer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                api = self.path.startswith("/api/")
                body = json.dumps({"detail": answer.text}) if api else f'<!doctype html><meta charset="utf-8"><meta http-equiv="refresh" content="3"><title>Citadel</title><p>{html.escape(answer.text)}'
                data = body.encode()
                self.send_response(503)
                self.send_header("Content-Type", "application/json" if api else "text/html")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_POST = do_PATCH = do_DELETE = do_GET

            def log_message(self, *_: Any) -> None:
                pass

        try:
            self.server = _Server(("127.0.0.1", port()), Handler)
        except OSError:  # the engine still leaving, or the very program that took the port: tried again at the next look
            return
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def close(self) -> None:
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


def say(text: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}", flush=True)


def keep(state: Path, repo: Path) -> None:
    """Runs until its own code changes under it: launchd then starts the new one."""
    held = lock(state / "keeper.lock", wait=True)
    own = Path(__file__).stat().st_mtime_ns
    engine = Held("serve", state, repo, state / "serve.err")
    dev = Held("dev", state, repo, log_file().with_name("dev.log"))
    answer, asked, written = Answer(), wish(state), None
    say(f"keeping the engine and the hot reload of {repo} on port {port()} (pid {os.getpid()})")
    engine.wished = asked[1]
    while held:
        now = wish(state)
        running = engine_found(state) is not None
        if now != asked:
            asked = now
            engine.wished = asked[1]
            if Path(__file__).exists() and Path(__file__).stat().st_mtime_ns != own:
                say("the keeper's own code changed: leaving, for macOS to start the new one")
                return
            if not running:  # an end he asked for (a restart) is no failure
                engine.since = 0 if engine.since else None
            engine.forgive()
            if asked[0] == "stopped" and engine.child:
                engine.child.terminate()  # one still starting is in no engine.json, so `citadel stop` cannot see it
        if asked[0] == "stopped":
            if engine.child and engine.child.poll() is not None:
                engine.child = None
            if not running and not engine.child:
                engine.since = None
                answer.open(STOPPED)
        else:
            if answer.server and not engine.child and time.time() >= engine.due:
                answer.close()  # the port is the engine's again
            engine.tend(running)
            if engine.fault and engine.tries >= TELL_AFTER and not engine.child and not running:
                answer.open(f"{engine.fault['text']} It starts by itself once that is put right.")
        dev.tend(running=False)
        news = {"pid": os.getpid(), "repo": str(repo), "fault": engine.fault}
        if news != written:
            _write(state / "keeper.json", json.dumps(news))
            written = news
        time.sleep(LOOK)


if __name__ == "__main__":
    keep(state_dir(), Path(__file__).parents[1])
