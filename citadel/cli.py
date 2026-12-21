"""The `citadel` command: up, serve, app, launch, ask, say, tell, hangup, status, stop, log, check, mcp.

Every verb but serve, up and check talks to the running engine over HTTP with the page token
from engine.json; `citadel` alone is `citadel up`.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from citadel import adapter as adapters
from citadel import app, key, told, window
from citadel.quota import words
from citadel.state import CARRY_ON, PAGE, carry_on_mark, engine_file, log_file, settings_load, state_dir

START_SECONDS = 30
STOP_SECONDS = 15


class Failed(Exception):
    """A verb could not do its job; the message says why in words the owner can act on."""


def engine_found(state: Path) -> dict[str, Any] | None:
    """engine.json of a live engine, else None."""
    try:
        found = json.loads(engine_file(state).read_text(encoding="utf-8"))
        os.kill(found["pid"], 0)
    except (OSError, ValueError, KeyError):
        return None
    return found


def request(state: Path, method: str, path: str, payload: dict | None = None, timeout: float = 30) -> Any:
    found = engine_found(state)
    if not found:
        raise Failed("no engine is running: start one with `citadel up`")
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        f"http://127.0.0.1:{found['port']}{path}",
        data=data,
        method=method,
        headers={"X-Citadel-Key": found["key"], "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as answer:
            return json.loads(answer.read() or b"null")
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")
        with_detail = json.loads(detail).get("detail", detail) if detail.startswith("{") else detail
        raise Failed(f"the engine answered {error.code}: {with_detail}") from None
    except (urllib.error.URLError, TimeoutError) as error:
        raise Failed(f"the engine did not answer: {getattr(error, 'reason', error)}") from None


PAGE_SECONDS = 8  # for the open page to find a restarted engine; it retries every 2 s at the slowest


def page_build() -> None:
    """bun install and bun run build in page/ when page/dist is missing or older than page/src."""
    if not (PAGE / "package.json").exists():
        return
    src = [p.stat().st_mtime for p in (PAGE / "src").rglob("*") if p.is_file()]
    dist = [p.stat().st_mtime for p in (PAGE / "dist").rglob("*") if p.is_file()]
    if dist and (not src or max(dist) >= max(src)):
        return
    for step in (["bun", "install"], ["bun", "run", "build"]):
        if subprocess.run(step, cwd=PAGE).returncode != 0:
            raise Failed(f"the page did not build: `{' '.join(step)}` failed in {PAGE}")


def page_open(url: str, place: dict[str, Any] | None = None) -> None:
    """Opens the page window, at `place` (the saved bounds; None: the browser's default) and in full screen when it was (System Events does the placing: Brave ignores its flags when it is already running)."""
    if sys.platform == "darwin":
        flags = ["--autoplay-policy=no-user-gesture-required", *window.browser_args(place)]
        if subprocess.run(["open", "-na", "Brave Browser", "--args", f"--app={url}", *flags], capture_output=True).returncode == 0:
            if place:
                window.place_set(place)
            return
        subprocess.run(["open", url], check=False)
    else:
        import webbrowser

        webbrowser.open(url)


# Every Brave window whose title starts with the page's title "Citadel"; their pages hold a dead engine's key.
# shortcut: matched by title, so a Brave tab titled "Citadel…" by another site closes too; match the page URL if that bites.
PAGE_CLOSE = """tell application "System Events"
    set closed to 0
    repeat with proc in (every process whose name starts with "Brave")
        repeat while closed < 20 and (exists (first window of proc whose name starts with "Citadel"))
            click (first button of (first window of proc whose name starts with "Citadel") whose subrole is "AXCloseButton")
            set closed to closed + 1
            delay 0.2
        end repeat
    end repeat
    return closed
end tell"""


def page_close() -> None:
    """Closes the pages of an engine that is gone: on macOS through System Events; elsewhere each page closes itself
    once the new engine refuses its key."""
    if sys.platform != "darwin":
        return
    done = subprocess.run(["osascript", "-e", PAGE_CLOSE], capture_output=True, text=True)
    if done.returncode != 0:
        print(f"the old Citadel windows could not be closed ({done.stderr.strip()}); close them by hand", file=sys.stderr)


def page_place(state: Path) -> dict[str, Any] | None:
    """Where the next window opens: the saved bounds when their display is still there."""
    return window.placement(window.load(state), window.displays())


def page_back(state: Path) -> bool:
    """Whether an open page found the new engine with its old key within PAGE_SECONDS; it then reloads itself in place."""
    deadline = time.monotonic() + PAGE_SECONDS
    while time.monotonic() < deadline:
        if request(state, "GET", "/api/state")["engine"]["pages"]:
            return True
        time.sleep(0.3)
    return False


def up(state: Path, again: bool = False) -> None:
    """The engine, started when none runs, and a page on it. `again` (a restart): the open page stays and reloads."""
    found = engine_found(state)
    if not found:
        key.load(state, adapters.load(settings_load(state)["adapter"]))  # a missing key is said here, not in a background log
        page_build()
        if live := window.live_read():  # the window's real place, before it closes: more exact than the page's last report
            window.save(state, live)
        if not again:
            page_close()  # a new engine: every open page holds the old key
        child = subprocess.Popen(
            [sys.executable, "-m", "citadel.cli", "serve"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        deadline = time.monotonic() + START_SECONDS
        while True:
            if child.poll() is not None:
                raise Failed(f"the engine stopped while starting; see {log_file()}")
            found = engine_found(state)
            if found and found["pid"] == child.pid:
                try:
                    request(state, "GET", "/api/state", timeout=2)
                    break
                except Failed:
                    pass
            if time.monotonic() > deadline:
                raise Failed(f"the engine did not answer within {START_SECONDS} seconds; see {log_file()}")
            time.sleep(0.3)
    if not (again and page_back(state)):
        if again:
            page_close()
        page_open(f"http://127.0.0.1:{found['port']}/#k={found['key']}", page_place(state))
    print(f"Citadel is up: pid {found['pid']}, port {found['port']}")


PAGE_RAISE = """tell application "System Events"
    repeat with proc in (every process whose name starts with "Brave")
        if exists (first window of proc whose name starts with "Citadel") then
            set frontmost of proc to true
            perform action "AXRaise" of (first window of proc whose name starts with "Citadel")
            return "raised"
        end if
    end repeat
    return ""
end tell"""


def launch(state: Path, repo: Path) -> None:
    """What the Citadel.app launcher runs: raise the window when the engine runs `repo`'s HEAD; else build what changed
    since the engine's commit and restart (a running engine) or start (none)."""
    now, found = app.head(repo), engine_found(state)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    if found and now and found.get("commit") == now:
        if sys.platform == "darwin" and subprocess.run(["osascript", "-e", PAGE_RAISE], capture_output=True, text=True).stdout.strip() == "raised":
            print(f"{stamp} engine runs {now[:9]}: window raised")
        else:
            page_open(f"http://127.0.0.1:{found['port']}/#k={found['key']}", page_place(state))
            print(f"{stamp} engine runs {now[:9]}: no window was open, opened one")
        return
    changed = app.changed_files(repo, found["commit"], now) if found and found.get("commit") and now else ["uv.lock", "page/src/"]
    for step in app.launch_steps(changed, shutil.which("uv") or "uv", shutil.which("bun") or "bun"):
        print(f"{stamp} build: {' '.join(step)}")
        if subprocess.run(step, cwd=repo if step[0] != "bun" else PAGE).returncode != 0:
            raise Failed(f"`{' '.join(step)}` failed; see {state / 'app.log'}")
    print(f"{stamp} {'restart' if found else 'start'} on {(now or '?')[:9]}")
    (restart if found else up)(state)


def install_app(directory: Path | None) -> None:
    try:
        bundle = app.install(directory or Path.home() / "Applications", app.main_checkout(Path(__file__).parent), state_dir(), state_pinned="CITADEL_STATE" in os.environ)
    except (ValueError, subprocess.CalledProcessError) as error:
        raise Failed(str(error)) from None
    print(f"installed {bundle}; its launcher runs the develop build of {app.main_checkout(Path(__file__).parent)}")


def restart(state: Path) -> None:
    """The engine stopped and started on the code on disk: its first call carries on the last call's conversation,
    and the open page, whose key the new engine keeps, reloads where it is."""
    found = engine_found(state)
    stop(state)
    carry_on_mark(state, found["key"] if found else "")
    up(state, again=True)


def stop(state: Path) -> None:
    found = engine_found(state)
    if not found:
        print("no engine is running")
        return
    pid = found["pid"]
    args = subprocess.run(["ps", "-o", "args=", "-p", str(pid)], capture_output=True, text=True).stdout
    if "citadel" not in args:
        raise Failed(f"engine.json names pid {pid}, which is not a Citadel engine; remove {engine_file(state)} by hand")
    os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + STOP_SECONDS
    while time.monotonic() < deadline:
        with contextlib.suppress(ChildProcessError):  # not this process's child
            os.waitpid(pid, os.WNOHANG)  # `citadel dev` started it: an ended child still answers kill(0) until it is reaped
        try:
            os.kill(pid, 0)
        except OSError:
            break
        time.sleep(0.2)
    else:
        raise Failed(f"the engine (pid {pid}) did not stop within {STOP_SECONDS} seconds")
    engine_file(state).unlink(missing_ok=True)
    print(f"stopped the engine (pid {pid})")


def status(state: Path) -> None:
    found = request(state, "GET", "/api/state")
    engine, call, fleet = found["engine"], found["call"], found["fleet"]
    print(f"engine  pid {engine['pid']}, port {engine['port']}, version {engine['version']}")
    print(f"call    {call['call']} ({call['mode']}, {call['adapter']}, {call['model']}, {call['voice']}{', told to be silent' if call.get('quiet') else ''})" if call else "call    none open")
    states: dict[str, int] = {}
    for row in fleet["rows"]:
        states[row["state"]] = states.get(row["state"], 0) + 1
    machines = len({row["machine"] for row in fleet["rows"]})
    counts = ", ".join(f"{n} {s}" for s, n in sorted(states.items()))
    print(f"fleet   {len(fleet['rows'])} chats on {machines} machines" + (f": {counts}" if counts else ""))
    for failure in fleet["failures"]:
        print(f"        {failure['machine']} could not be listed: {failure['error']}")
    for n, line in enumerate(words(found["quota"], time.time()).splitlines()):
        print(("limit   " if n == 0 else "        ") + line)


def tell(state: Path, text: str, sender: str | None, session: str | None = None) -> dict[str, Any]:
    """The one door every chat's message to the owner passes: written down, then handed to the engine when one runs.
    Raises told.Refused when nothing was kept."""
    message = told.Told(state).keep(text, sender or whoami(), session)
    return _tell_state(state, message, lambda: request(state, "POST", "/api/tell", {"id": message}, timeout=10))


def tell_status(state: Path, message: str) -> dict[str, Any]:
    if told.Told(state).get(message) is None:
        raise told.Refused(f"no message {message} is on record")
    return _tell_state(state, message, lambda: request(state, "GET", f"/api/tell/{message}", timeout=10))


def _tell_state(state: Path, message: str, ask: Any) -> dict[str, Any]:
    running = engine_found(state) is not None
    try:
        return ask()
    except Failed:  # on disk it is safe: the next engine, or this one's next look, says it
        kept = told.Told(state).get(message)
        if kept and kept["state"] == "spoken":
            return told.answer(message, "spoken", kept["why"])
        return told.answer(message, "waiting", "Citadel does not answer right now" if running else "Citadel is restarting" if (state / CARRY_ON).exists() else "Citadel is not running")


def whoami() -> str:
    """The name of the chat this command runs in, as pfm derives it; "shell" outside any chat."""
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        done = subprocess.run([os.environ.get("CITADEL_PFM", "pfm"), "whoami", "--label"], capture_output=True, text=True, timeout=10)
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.strip()
    return "shell"


def line_of(event: dict[str, Any]) -> str:
    """One readable line for an event."""
    stamp = time.strftime("%H:%M:%S", time.localtime(event["t"]))
    kind = event["kind"]
    if kind in ("user.words", "voice.words"):
        if kind == "user.words" and not event["final"]:
            return ""
        who = "he" if kind == "user.words" else "voice"
        return f"{stamp} {who}: {event['text']}" if kind == "user.words" else f"{stamp} {who}+ {event['add']}"
    if kind == "user.typed":
        return f"{stamp} he typed: {event['text']}"
    if kind == "deed.start":
        return f"{stamp} deed {event['deed']} {event['tool']} {json.dumps(event['args'], ensure_ascii=False)}"
    if kind == "deed.end":
        mark = "ok" if event["ok"] else "FAILED"
        return f"{stamp} deed {event['deed']} {event['tool']} {mark} {event['seconds']}s: {event['result'][:160]}"
    rest = {k: v for k, v in event.items() if k not in ("seq", "t", "kind", "call", "chats")}
    return f"{stamp} {kind} " + " ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in rest.items())


def follow(state: Path, back: int = 20) -> None:
    from websockets.sync.client import connect

    found = engine_found(state)
    if not found:
        raise Failed("no engine is running: start one with `citadel up`")
    since = max(0, request(state, "GET", "/api/state")["seq"] - back)
    with connect(f"ws://127.0.0.1:{found['port']}/api/events?since={since}&k={found['key']}") as socket:
        for message in socket:
            event = json.loads(message)
            if "hello" in event:
                continue
            line = line_of(event)
            if line:
                print(line, flush=True)


def check(state: Path) -> bool:
    """uv and bun present, the key present, the chat layer answers, one session of the adapter connects."""
    from citadel import chats, voice

    settings = settings_load(state)
    adapter = adapters.load(settings["adapter"])
    rows: list[tuple[str, str | None]] = []
    for tool in ("uv", "bun"):
        rows.append((tool, None if shutil.which(tool) else "not on PATH"))
    try:
        api_key = key.load(state, adapter)
        rows.append(("key", None))
    except key.KeyMissing as error:
        api_key = ""
        rows.append(("key", str(error)))
    try:
        listed, failures = asyncio.run(chats.list())
        rows.append((f"chat layer ({len(listed)} chats, {len(failures)} machines failed)", None))
    except Exception as error:
        rows.append(("chat layer", f"`pfm chat ls --all --json` failed: {error}"))
    model, session = settings["model"], f"{adapter.label} session ({settings['model']})"
    if api_key:
        try:
            asyncio.run(adapter.check(api_key, model))
            rows.append((session, None))
        except Exception as error:
            said = key.redact(str(error))
            rows.append((session, voice.quota_said(adapter) + said if adapter.refusal(said) else said))
    else:
        rows.append((session, "not tried: no key"))
    for name, failure in rows:
        print(f"ok      {name}" if failure is None else f"FAILED  {name}: {failure}")
    return all(failure is None for _, failure in rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="citadel", description="A voice command center for a fleet of coding-agent chats.")
    verbs = parser.add_subparsers(dest="verb")
    verbs.add_parser("up", help="start the engine in the background and open the page")
    verbs.add_parser("serve", help="the engine in the foreground")
    app_verb = verbs.add_parser("app", help="install Citadel.app (Spotlight finds it); its launcher runs the latest develop build")
    app_verb.add_argument("--dir", type=Path, help="where to install it, default ~/Applications")
    verbs.add_parser("launch", help="what the Citadel.app launcher runs: raise the window, or build what changed and restart")
    for name, what in (("ask", "type a line and print what the voice answered"), ("say", "type a line into the call")):
        verbs.add_parser(name, help=what).add_argument("text", nargs="+")
    tell_verb = verbs.add_parser("tell", help="have the voice tell the owner something; it waits on disk until said")
    tell_verb.add_argument("text", nargs="*", help="what to say; - reads it from stdin")
    tell_verb.add_argument("--from", dest="sender", help="who speaks, default the chat this runs in")
    tell_verb.add_argument("--session", help="the speaking chat's session id")
    tell_verb.add_argument("--json", action="store_true", help='print {"id", "state", "why"}')
    tell_verb.add_argument("--status", metavar="ID", help="where a message sent before stands")
    verbs.add_parser("mcp", help="serve tell_owner over MCP on stdin and stdout, for a chat's engine")
    for name, what in (
        ("hangup", "mute: end the current call and keep it ended"),
        ("status", "engine, call and fleet counts"),
        ("stop", "stop the engine"),
        ("restart", "stop and start again on the code on disk: the open page reloads in place and the new call carries on the last one"),
        ("dev", "hot reload: each change on disk that passes the tests goes live by a restart, once nobody has spoken for a while"),
        ("log", "follow the journal"),
        ("check", "the tools, the key, the chat layer and one session of the voice model"),
    ):
        verbs.add_parser(name, help=what)
    args = parser.parse_args(argv)
    state = state_dir()
    verb = args.verb or "up"
    try:
        if verb == "up":
            up(state)
        elif verb == "app":
            install_app(args.dir)
        elif verb == "launch":
            launch(state, Path(__file__).parents[1])
        elif verb == "serve":
            running = engine_found(state)
            if running:  # a second engine would take over engine.json, fail to bind, then remove it
                raise Failed(f"an engine already runs (pid {running['pid']}, port {running['port']}); stop it first")
            from citadel.server import serve  # the voice library, a second to import: only the engine loads it

            serve()
        elif verb == "ask":
            found = request(state, "POST", "/api/ask", {"text": " ".join(args.text)}, timeout=200)
            print(found["spoken"])
            for deed in found["deeds"]:
                mark = "ok" if deed["ok"] else "FAILED"
                print("  " + " ".join(str(part) for part in (deed["tool"], deed["chat"], mark, f"{deed['seconds']}s") if part))
        elif verb == "say":
            print(request(state, "POST", "/api/say", {"text": " ".join(args.text)})["call"])
        elif verb == "tell":
            try:
                found = tell_status(state, args.status) if args.status else tell(state, sys.stdin.read() if args.text == ["-"] else " ".join(args.text), args.sender, args.session)
            except told.Refused as error:
                found = told.answer(None, "refused", str(error))
            print(json.dumps(found, ensure_ascii=False) if args.json else told.sentence(found))
            return int(found["state"] == "refused")
        elif verb == "mcp":
            from citadel import mcp

            mcp.serve()
        elif verb == "hangup":
            closed = request(state, "POST", "/api/hangup")["call"]
            print(f"hung up {closed}" if closed else "no call was open")
        elif verb == "status":
            status(state)
        elif verb == "stop":
            stop(state)
        elif verb == "restart":
            restart(state)
        elif verb == "dev":
            from citadel import dev

            dev.watch(state, restart)
        elif verb == "log":
            follow(state)
        elif verb == "check":
            return 0 if check(state) else 1
    except (Failed, key.KeyMissing, ValueError) as error:
        print(f"citadel {verb}: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
