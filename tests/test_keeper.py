"""The keeper on real engine processes: whatever ends one, another answers; what he stopped stays stopped."""

import contextlib
import json
import os
import plistlib
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from citadel import cli
from test_cli import state  # noqa: F401 - the fixture

BACK = 30  # seconds an engine may be gone on a machine busy with other suites; alone it takes 2 to 5

# What a chat does: start Citadel, then live on. No window is opened, no page is built.
CHAT = """
import sys, time
from citadel import cli, server
cli.page_build = cli.page_close = cli.page_open = lambda *_: None
cli.window.live_read = lambda: None
cli.window.displays = lambda: []
cli.up(server.state_dir())
print("up", flush=True)
time.sleep(600)
"""


def until(what, holds, seconds=BACK):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if found := holds():
            return found
        time.sleep(0.1)
    raise AssertionError(f"not within {seconds} s: {what}")


def answering(state):  # noqa: F811
    try:
        return cli.request(state, "GET", "/api/state", timeout=2)
    except cli.Failed:
        return None


@pytest.fixture
def keeper_run(state, tmp_path):  # noqa: F811
    """Starts keepers the way macOS does, and ends the last one before the engine is cleaned up."""
    running = []

    def run():
        with open(tmp_path / "keeper.log", "a") as log:
            running.append(subprocess.Popen([sys.executable, "-m", "citadel.keeper"], cwd=Path(cli.__file__).parents[1], stdout=log, stderr=log, start_new_session=True))
        return running[-1]

    yield run
    for one in running:
        # what it started outlives it: an engine still starting is in no engine.json yet
        children = subprocess.run(["pgrep", "-P", str(one.pid)], capture_output=True, text=True).stdout.split()
        one.kill()
        one.wait()
        for pid in map(int, children):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)


def journal(state):  # noqa: F811
    return [json.loads(line)["kind"] for path in (state / "journal").glob("*.jsonl") for line in path.read_text().splitlines()]


@pytest.mark.parametrize("sign", [signal.SIGTERM, signal.SIGKILL, signal.SIGSEGV])
def test_the_engine_outlives_the_chat_that_started_it_and_comes_back_when_it_dies(state, keeper_run, sign):  # noqa: F811
    keeper_run()
    chat = subprocess.Popen([sys.executable, "-c", CHAT], stdout=subprocess.PIPE, text=True, start_new_session=True)
    try:
        said = [line.strip() for line in iter(chat.stdout.readline, "up\n") if line]
        assert said[-1].startswith("Citadel is up: pid "), said
        first = answering(state)["engine"]["pid"]
        cli.request(state, "POST", "/api/mute", {"muted": True})
        key = cli.engine_found(state)["key"]
    finally:
        os.killpg(chat.pid, signal.SIGKILL)
        chat.wait()
    assert answering(state)["engine"]["pid"] == first
    os.kill(first, sign)
    back = until("another engine answers", lambda: (found := answering(state)) and found["engine"]["pid"] != first and found)
    assert (cli.engine_found(state)["key"], back["lanes"]["muted"]) == (key, True)
    assert journal(state).count("engine.start") == 2


def test_a_stopped_engine_stays_stopped_until_up_and_a_new_keeper_takes_over_the_one_that_runs(state, keeper_run):  # noqa: F811
    first = keeper_run()
    engine = until("the engine answers", lambda: answering(state))["engine"]
    first.kill()
    first.wait()
    second = keeper_run()
    until("the second keeper runs", lambda: (cli.keeper.kept(state) or {}).get("pid") == second.pid)
    cli.restart(state)
    third = answering(state)["engine"]["pid"]
    assert (third != engine["pid"], journal(state).count("engine.start")) == (True, 2)

    cli.stop(state)
    page = f"http://127.0.0.1:{engine['port']}/api/state"

    def told():
        try:
            urllib.request.urlopen(page, timeout=2)
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())["detail"]
        except urllib.error.URLError:
            return None

    assert until("the page is told", told) == (503, cli.keeper.STOPPED)
    with pytest.raises(cli.Failed, match="^Citadel is stopped, as you asked"):
        cli.status(state)
    assert (journal(state).count("engine.start"), cli.engine_found(state)) == (2, None)
    cli.up(state)
    assert (answering(state) is not None, journal(state).count("engine.start")) == (True, 3)


def test_the_page_is_told_however_long_the_name_lookup_takes(state, monkeypatch):  # noqa: F811
    """A reverse lookup of 127.0.0.1 can take over half a minute on macOS: nothing may wait for one before listening."""
    over = threading.Event()
    monkeypatch.setattr(socket, "getfqdn", lambda *_: (over.wait(), "localhost")[1])
    answer = cli.keeper.Answer()
    opening = threading.Thread(target=answer.open, args=(cli.keeper.STOPPED,), daemon=True)

    def told():
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{cli.keeper.port()}/api/state", timeout=2)
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())["detail"]
        except urllib.error.URLError:
            return None

    opening.start()
    try:
        assert until("the page is told", told) == (503, cli.keeper.STOPPED)
    finally:
        over.set()
        opening.join(BACK)
        answer.close()


@pytest.mark.parametrize("ended", ["on the wish before", "on the new wish"])
def test_up_reports_only_an_end_the_keeper_saw_on_the_wish_up_wrote(state, monkeypatch, ended):  # noqa: F811
    """A restart: the keeper has read the old wish and is still looking when the engine ends and `up` writes the new one.
    What it concludes then is no failure of this start; an end it sees once it has read the new wish is."""
    looking, asked, told, over = (threading.Event() for _ in range(4))
    engine = {"pid": 1, "port": 1, "key": "invented"}
    stale = ended == "on the wish before"
    keeper_looks, up_looks = [], []

    def keeper_look(_):
        keeper_looks.append(None)
        look = len(keeper_looks)
        if look == 1:
            return engine
        if look == 2:
            looking.set()
            assert asked.wait(BACK), "up wrote no wish"
            return None if stale else engine
        if not stale and look < 5:  # reads the new wish and starts one, then sees that it ended
            return None
        told.set()  # what the looks before concluded is written
        over.wait(BACK)
        raise SystemExit  # ends the keeper's thread

    def start(held):
        if held.verb == "serve":
            held.output.write_text("citadel serve: no voice")
            held.child, held.since = SimpleNamespace(poll=lambda: 1, returncode=1), time.time()

    def up_look(_):
        up_looks.append(None)
        if len(up_looks) == 1:
            return None
        if len(up_looks) == 2:
            asked.set()
            assert told.wait(BACK), "the keeper said nothing"
            return None
        return engine

    monkeypatch.setattr(cli.keeper, "engine_found", keeper_look)
    monkeypatch.setattr(cli.keeper.Held, "start", start)
    monkeypatch.setattr(cli, "engine_found", up_look)
    monkeypatch.setattr(cli, "ready", lambda _: None)
    monkeypatch.setattr(cli, "request", lambda *_, **__: {})
    def keep():
        with contextlib.suppress(SystemExit):
            cli.keeper.keep(state, Path(cli.__file__).parents[1])

    thread = threading.Thread(target=keep, daemon=True)
    thread.start()
    try:
        assert looking.wait(BACK), "the keeper did not look"
        if stale:
            cli.up(state, again=True, window_too=False)
            why = "it ended with code 0"
        else:
            with pytest.raises(cli.Failed, match="^Citadel cannot stay up: no voice. It keeps trying.$"):
                cli.up(state, again=True, window_too=False)
            why = "no voice."
        fault = cli.keeper.kept(state)["fault"]
        assert fault["text"].startswith(f"Citadel cannot stay up: {why}"), fault
    finally:
        over.set()
        thread.join(BACK)


@pytest.mark.parametrize("lacking", ["key", "port"])
def test_an_engine_that_cannot_start_says_why_and_starts_once_that_is_put_right(state, keeper_run, monkeypatch, lacking):  # noqa: F811
    port = int(os.environ["CITADEL_PORT"])
    taken = socket.socket()
    if lacking == "port":
        taken.bind(("127.0.0.1", port))
        taken.listen()
        why = f"port {port} is taken by "
    else:
        monkeypatch.delenv("GEMINI_API_KEY")
        monkeypatch.delenv("CITADEL_KEY_FILE", raising=False)
        why = f"no API key: set GEMINI_API_KEY, or put the key in {state / 'gemini.key'} (No such file or directory)."
    keeper_run()
    fault = until("the reason", lambda: (cli.keeper.kept(state) or {}).get("fault"))
    assert fault["text"].startswith(f"Citadel cannot stay up: {why}"), fault
    with pytest.raises(cli.Failed) as failed:
        cli.status(state)
    assert str(failed.value).startswith(fault["text"])
    taken.close()
    if lacking == "key":
        state.joinpath("gemini.key").write_text("invented")
    until("the engine answers", lambda: answering(state))


def test_quick_deaths_are_tried_again_later_and_later_and_a_steady_life_starts_over(tmp_path, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(cli.keeper.time, "time", lambda: clock[0])
    held = cli.keeper.Held("serve", tmp_path, tmp_path, tmp_path / "serve.err")
    waits = []
    for lived in (59, 1, 1, 1, 1, 1, 1, 1, 60, 1):
        held.since = clock[0]
        clock[0] += lived
        held.ended()
        waits.append(max(0, held.due - clock[0]))
    assert waits == [1, 2, 4, 8, 16, 32, 60, 60, 0, 1]


TRACE = 'Traceback (most recent call last):\n  File "/lib/runpy.py", line 9, in run\n  File "/repo/citadel/voice.py", line 41\n    def (\nSyntaxError: invalid syntax\n'


@pytest.mark.parametrize(
    ("code", "said", "why"),
    [
        (1, TRACE, "the code does not run: SyntaxError: invalid syntax (/repo/citadel/voice.py, line 41). Fix that line."),
        (1, "INFO a library\ncitadel serve: port 5 is taken by nc (pid 7): quit that program\n", "port 5 is taken by nc (pid 7): quit that program."),
        (-9, "INFO a library\n", "something ended it (SIGKILL); /logs/engine.log holds its last words."),
        (3, "", "it ended with code 3; /logs/engine.log holds the reason."),
    ],
)
def test_a_failed_start_is_said_in_plain_words(monkeypatch, code, said, why):
    monkeypatch.setenv("CITADEL_LOG_DIR", "/logs")
    assert cli.keeper.cause(code, said, Path("/repo")) == why


@pytest.mark.parametrize(("port", "label"), [("4711", "dev.citadel.engine"), ("4999", "dev.citadel.engine.4999")])
def test_the_agent_runs_the_checkout_it_was_installed_from_and_holds_no_key(monkeypatch, port, label):
    monkeypatch.setenv("CITADEL_PORT", port)
    made = plistlib.loads(cli.launchd.plist(Path("/repo"), Path("/state"), {"PATH": "/a:/b:/a", "CITADEL_PORT": port, "GEMINI_API_KEY": "invented", "OTHER": "x"}))
    assert made == {
        "Label": label,
        "ProgramArguments": ["/repo/.venv/bin/python", "-m", "citadel.keeper"],
        "WorkingDirectory": "/repo",
        "EnvironmentVariables": {"PATH": "/a:/b", "CITADEL_PORT": port},
        "RunAtLoad": True,
        "KeepAlive": True,
        "ProcessType": "Interactive",
        "StandardOutPath": "/state/keeper.log",
        "StandardErrorPath": "/state/keeper.log",
    }


def test_the_keeper_loads_nothing_that_broken_code_could_stop():
    done = subprocess.run([sys.executable, "-c", "import sys, citadel.keeper; print(*sys.modules)"], capture_output=True, text=True, check=True)
    loaded = done.stdout.split()
    ours = sorted(name for name in loaded if name.split(".")[0] == "citadel")
    assert (ours, "loguru" in loaded) == (["citadel", "citadel.keeper", "citadel.state"], False)
