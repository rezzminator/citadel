"""The `citadel` command: up, serve, install, uninstall, app, launch, ask, say, tell, hangup, status, stop, restart, dev, log, check, mcp.

Every verb but serve, up and check talks to the running engine over HTTP with the page token
from engine.json; `citadel` alone is `citadel up`.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import http.client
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

from citadel import adapter as adapters, chats
from citadel import app, key, keeper, launchd, told, window
from citadel.keeper import Failed, engine_found
from citadel.quota import words
from citadel.state import CARRY_ON, carry_on_mark, engine_file, log_file, settings_load, state_dir

REPO = Path(__file__).parents[1]
START_SECONDS = 30
STOP_SECONDS = 15


def request(state: Path, method: str, path: str, payload: dict | None = None, timeout: float = 30) -> Any:
    found = engine_found(state)
    if not found:
        raise Failed(keeper.why_down(state))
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
    except (OSError, http.client.HTTPException) as error:  # gone, or ended halfway through its answer
        raise Failed(f"the engine did not answer: {getattr(error, 'reason', error)}") from None


PAGE_SECONDS = 8  # for the open page to find a restarted engine; it retries every 2 s at the slowest


def page_build(page: Path) -> None:
    """bun install and bun run build in `page` when its dist is missing or older than what it is built from (app.PAGE_SOURCES)."""
    if not (page / "package.json").exists():
        return
    built_from = [page / name.removeprefix("page/") for name in app.PAGE_SOURCES]
    src = [p.stat().st_mtime for one in built_from for p in (one.rglob("*") if one.is_dir() else [one]) if p.is_file()]
    dist = [p.stat().st_mtime for p in (page / "dist").rglob("*") if p.is_file()]
    if dist and (not src or max(dist) >= max(src)):
        return
    for step in (["bun", "install"], ["bun", "run", "build"]):
        if subprocess.run(step, cwd=page).returncode != 0:
            raise Failed(f"the page did not build: `{' '.join(step)}` failed in {page}")


def page_open(url: str, place: dict[str, Any] | None = None) -> None:
    """Opens the page window, at `place` (the saved bounds; None: the browser's default) and in full screen when it was (System Events does the placing: Brave ignores its flags when it is already running)."""
    if sys.platform == "darwin":
        profile = window.profile_pick(url)
        flags = [*([f"--profile-directory={profile}"] if profile else []), "--autoplay-policy=no-user-gesture-required", *window.browser_args(place)]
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
            set w to a reference to (first window of proc whose name starts with "Citadel")
            click (first button of w whose subrole is "AXCloseButton")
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


def page_fresh(state: Path) -> None:
    """Closes the open page windows, their place saved first: the window's real place is more exact than the page's last report."""
    if live := window.live_read():
        window.save(state, live)
    page_close()


def repo_served(state: Path) -> Path:
    """The checkout the engine runs from: the keeper's, else this one."""
    keeping = keeper.kept(state)
    return Path(keeping["repo"]) if keeping else REPO


def ready(state: Path) -> None:
    """What a start needs, seen to while the old engine still runs."""
    if not keeper.kept(state):  # the keeper's engine finds its key in the keeper's environment, not in this one
        key.load(state, adapters.load(settings_load(state)["adapter"]))
    page_build(repo_served(state) / "page")


def up(state: Path, again: bool = False, window_too: bool = True) -> None:
    """The engine, started when none runs (by the keeper when there is one), and a page on it. `again` (a restart): the
    open page stays and reloads; without `window_too` no window opens when no page came back."""
    found = engine_found(state)
    if found:
        keeper.wish_write(state, "up")
    else:
        ready(state)
        if not again:
            page_fresh(state)
        keeping, child = keeper.kept(state), None
        keeper.wish_write(state, "up")
        asked = keeper.wish(state)[1]
        if not keeping:
            child = subprocess.Popen(
                [sys.executable, "-m", "citadel.cli", "serve"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        deadline = time.monotonic() + START_SECONDS
        while True:
            found = engine_found(state)
            if found:
                try:
                    request(state, "GET", "/api/state", timeout=2)
                    break
                except Failed:
                    pass
            elif child and child.poll() is not None:
                raise Failed(f"the engine stopped while starting; see {log_file()}")
            fault = (keeper.kept(state) or {}).get("fault")
            if fault and fault.get("wish") == asked:  # an older wish's fault is what this one asks to try again
                raise Failed(f"{fault['text']} It keeps trying.")
            if time.monotonic() > deadline:
                raise Failed(f"the engine did not answer within {START_SECONDS} seconds; see {log_file()}")
            time.sleep(0.3)
    if window_too and not (again and page_back(state)):
        if again:
            page_fresh(state)
        page_open(f"http://127.0.0.1:{found['port']}/#k={found['key']}", page_place(state))
    print(f"Citadel is up: pid {found['pid']}, port {found['port']}")


PAGE_RAISE = """tell application "System Events"
    repeat with proc in (every process whose name starts with "Brave")
        if exists (first window of proc whose name starts with "Citadel") then
            set w to a reference to (first window of proc whose name starts with "Citadel")
            set frontmost of proc to true
            perform action "AXRaise" of w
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
    changed = app.changed_files(repo, found["commit"], now) if found and found.get("commit") and now else app.EVERYTHING
    for step in app.launch_steps(changed, shutil.which("uv") or "uv", shutil.which("bun") or "bun"):
        print(f"{stamp} build: {' '.join(step)}")
        if subprocess.run(step, cwd=repo / "page" if Path(step[0]).name == "bun" else repo).returncode != 0:
            raise Failed(f"`{' '.join(step)}` failed; see {state / 'app.log'}")
    print(f"{stamp} {'restart' if found else 'start'} on {(now or '?')[:9]}")
    (restart if found else up)(state)


def install_app(directory: Path | None) -> None:
    try:
        bundle = app.install(directory or Path.home() / "Applications", app.main_checkout(Path(__file__).parent), state_dir(), state_pinned="CITADEL_STATE" in os.environ)
    except (ValueError, subprocess.CalledProcessError) as error:
        raise Failed(str(error)) from None
    print(f"installed {bundle}; it starts Citadel from {repo_served(state_dir())}")


def restart(state: Path, window_too: bool = True) -> None:
    """The engine stopped and started on the code on disk: its first call carries on the last call's conversation,
    and the open page, whose key the new engine keeps, reloads where it is."""
    ready(state)
    found = engine_found(state)
    if found or not (engine_file(state).exists() or (state / CARRY_ON).exists()):  # one that died left its own key
        carry_on_mark(state, found["key"] if found else "")
    if found:
        end(state, found["pid"])
    up(state, again=True, window_too=window_too)


def end(state: Path, pid: int) -> None:
    """The engine gone: asked first, killed when it does not go within STOP_SECONDS."""
    for sign, seconds in ((signal.SIGTERM, STOP_SECONDS), (signal.SIGKILL, 5)):
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, sign)
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            with contextlib.suppress(ChildProcessError):  # not this process's child
                os.waitpid(pid, os.WNOHANG)
            if (engine_found(state) or {}).get("pid") != pid:
                print(f"stopped the engine (pid {pid})")
                return
            time.sleep(0.1)
    raise Failed(f"the engine (pid {pid}) did not stop, not even when killed")


def stop(state: Path) -> None:
    """The engine stopped, and kept stopped until `up`, the app or a restart."""
    keeper.wish_write(state, "stopped")
    found = engine_found(state)
    if found:
        end(state, found["pid"])
    else:
        print("no engine is running")
    engine_file(state).unlink(missing_ok=True)
    (state / CARRY_ON).unlink(missing_ok=True)  # the next call starts afresh


def install(state: Path) -> None:
    """macOS keeps the engine and the hot reload of this checkout running; one installed from another checkout moves here."""
    adapter = adapters.load(settings_load(state)["adapter"])
    given = os.environ.pop(adapter.key_env, None) if adapter.key_env else None
    try:
        key.load(state, adapter)
    except key.KeyMissing as error:
        raise Failed(f"{error}" + (f". {adapter.key_env} is set in this shell only: macOS starts the engine without it" if given else "")) from None
    page_build(REPO / "page")
    launchd.install(REPO, state)
    deadline = time.monotonic() + START_SECONDS
    while (keeper.kept(state) or {}).get("repo") != str(REPO):
        if time.monotonic() > deadline:
            raise Failed(f"macOS did not start the keeper within {START_SECONDS} seconds; see {state / 'keeper.log'}")
        time.sleep(0.2)
    restart(state)  # one that ran before may run another checkout's code
    print(f"macOS keeps Citadel running from {REPO} ({launchd.label()}); `citadel uninstall` ends that")


def uninstall(state: Path) -> None:
    was = launchd.uninstall(state)
    left = engine_found(state)
    print(("macOS no longer keeps Citadel running" if was else "macOS was not keeping Citadel running") + (f"; the engine (pid {left['pid']}) runs on until `citadel stop`" if left else ""))


def status(state: Path) -> None:
    found = request(state, "GET", "/api/state")
    engine, call, fleet = found["engine"], found["call"], found["fleet"]
    print(f"engine  pid {engine['pid']}, port {engine['port']}, version {engine['version']}")
    keeping = keeper.kept(state)
    print(f"kept    by macOS, from {keeping['repo']}" if keeping else "kept    no: once it ends it stays down; `citadel install` changes that")
    print(f"call    {call['call']} ({call['mode']}, {call['adapter']}, {call['model']}, {call['voice']}{', told to be silent' if call.get('quiet') else ''})" if call else "call    none open")
    heard = found.get("hearing")
    if heard is None:  # an engine of older code, still running
        print("hearing unknown: this engine does not report it")
    elif heard["level"] is not None:
        judged = f": {heard['text'] or 'well'}" if call else ""  # the microphone is judged only in a call
        print(f"hearing {heard['microphone'] or 'a microphone'}, {heard['level']:g} dB now{judged}")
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
    said = (f"{k}={json.dumps(chats.listed_as(v) if k in ('chat', 'now') and v else v, ensure_ascii=False)}" for k, v in rest.items())
    return f"{stamp} {kind} " + " ".join(said)


def follow(state: Path, back: int = 20) -> None:
    from websockets.sync.client import connect

    found = engine_found(state)
    if not found:
        raise Failed(keeper.why_down(state))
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
    serve_verb = verbs.add_parser("serve", help="the engine in the foreground")
    verbs.add_parser("install", help="macOS keeps the engine and the hot reload of this checkout running, from login on; run it in another checkout to move there")
    verbs.add_parser("uninstall", help="undo install; the engine runs on until it is stopped")
    app_verb = verbs.add_parser("app", help="install Citadel.app (Spotlight finds it): it starts Citadel on the newest code of the checkout `install` keeps")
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
        ("stop", "stop the engine; it stays stopped until up, the app or a restart"),
        ("restart", "stop and start again on the code on disk: the open page reloads in place and the new call carries on the last one"),
        ("dev", "hot reload: each change on disk that passes the tests goes live by a restart, once nobody has spoken for a while"),
        ("log", "follow the journal"),
        ("check", "the tools, the key, the chat layer and one session of the voice model"),
    ):
        added = verbs.add_parser(name, help=what)
        if name == "dev":
            added.add_argument("--kept", type=int, metavar="KEEPER", help=argparse.SUPPRESS)
    serve_verb.add_argument("--kept", type=int, metavar="KEEPER", help=argparse.SUPPRESS)  # the pid of the keeper that starts it
    args = parser.parse_args(argv)
    state = state_dir()
    verb = args.verb or "up"
    try:
        if verb == "up":
            up(state)
        elif verb == "app":
            install_app(args.dir)
        elif verb == "launch":
            launch(state, repo_served(state))
        elif verb == "serve":
            running = engine_found(state)
            if running:  # a second engine would take over engine.json, fail to bind, then remove it
                raise Failed(f"an engine already runs (pid {running['pid']}, port {running['port']}); stop it first")
            if not args.kept and keeper.kept(state):
                raise Failed("macOS keeps the engine here: use `citadel up`, or `citadel uninstall` first")
            # the voice library, a second to import: only the engine loads it. Outside the try: broken code must leave its traceback for the keeper
            from citadel.server import serve

            try:
                serve()
            except key.KeyMissing:
                raise
            except Exception as error:  # the keeper reads this line; the traceback is in engine.log
                raise Failed(key.redact(str(error) or type(error).__name__)) from None
        elif verb == "install":
            install(state)
        elif verb == "uninstall":
            uninstall(state)
        elif verb == "ask":
            found = request(state, "POST", "/api/ask", {"text": " ".join(args.text)}, timeout=200)
            print(found["spoken"])
            for deed in found["deeds"]:
                mark = "ok" if deed["ok"] else "FAILED"
                print("  " + " ".join(str(part) for part in (deed["tool"], deed["chat"] and chats.listed_as(deed["chat"]), mark, f"{deed['seconds']}s") if part))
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

            dev.watch(state, lambda state: restart(state, window_too=False), kept=args.kept)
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
