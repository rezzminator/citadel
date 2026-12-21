"""The `citadel` command: up, serve, ask, say, tell, hangup, status, stop, log, check.

Every verb but serve, up and check talks to the running engine over HTTP with the page token
from engine.json; `citadel` alone is `citadel up`.
"""

from __future__ import annotations

import argparse
import asyncio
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
from citadel import key
from citadel.quota import words
from citadel.server import CARRY_ON, PAGE, engine_file, serve, settings_load, state_dir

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


def page_open(url: str) -> None:
    if sys.platform == "darwin":
        if subprocess.run(["open", "-na", "Brave Browser", "--args", f"--app={url}", "--autoplay-policy=no-user-gesture-required"], capture_output=True).returncode == 0:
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


def up(state: Path) -> None:
    found = engine_found(state)
    if not found:
        key.load(state, adapters.load(settings_load(state)["adapter"]))  # a missing key is said here, not in a background log
        page_build()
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
                raise Failed(f"the engine stopped while starting; see {state / 'engine.log'}")
            found = engine_found(state)
            if found and found["pid"] == child.pid:
                try:
                    request(state, "GET", "/api/state", timeout=2)
                    break
                except Failed:
                    pass
            if time.monotonic() > deadline:
                raise Failed(f"the engine did not answer within {START_SECONDS} seconds; see {state / 'engine.log'}")
            time.sleep(0.3)
    page_open(f"http://127.0.0.1:{found['port']}/#k={found['key']}")
    print(f"Citadel is up: pid {found['pid']}, port {found['port']}")


def restart(state: Path) -> None:
    """The development restart: the engine's first call carries on the last call's conversation, and the old page,
    refused by the new engine's key, closes itself."""
    stop(state)
    (state / CARRY_ON).touch()
    up(state)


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
    print(f"call    {call['call']} ({call['mode']}, {call['adapter']}, {call['model']}, {call['voice']})" if call else "call    none open")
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
    for name, what in (("ask", "type a line and print what the voice answered"), ("say", "type a line into the call")):
        verbs.add_parser(name, help=what).add_argument("text", nargs="+")
    tell_verb = verbs.add_parser("tell", help="have the voice tell the owner something")
    tell_verb.add_argument("text", nargs="+")
    tell_verb.add_argument("--from", dest="sender", default="shell")
    for name, what in (
        ("hangup", "close the open call"),
        ("status", "engine, call and fleet counts"),
        ("stop", "stop the engine"),
        ("restart", "stop, start again and open a fresh page: the old page closes itself and the new call carries on the last one"),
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
        elif verb == "serve":
            running = engine_found(state)
            if running:  # a second engine would take over engine.json, fail to bind, then remove it
                raise Failed(f"an engine already runs (pid {running['pid']}, port {running['port']}); stop it first")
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
            request(state, "POST", "/api/tell", {"sender": args.sender, "text": " ".join(args.text)})
        elif verb == "hangup":
            closed = request(state, "POST", "/api/hangup")["call"]
            print(f"hung up {closed}" if closed else "no call was open")
        elif verb == "status":
            status(state)
        elif verb == "stop":
            stop(state)
        elif verb == "restart":
            restart(state)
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
