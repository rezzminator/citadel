"""The commands that start, stop and restart the engine, run on a real engine process."""

import json
import os
import socket
import subprocess
import time

import pytest

from citadel import cli
from citadel.cli import engine_found


@pytest.fixture
def state(tmp_path, monkeypatch):
    """A state directory whose engines run on their own port with no chats, no page window and an invented key."""
    pfm = tmp_path / "pfm"
    pfm.write_text('#!/bin/sh\ncase "$1" in link) echo mac;; *) echo \'{"chats": [], "failures": []}\';; esac\n')
    pfm.chmod(0o755)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    directory = tmp_path / "state"
    for name, value in {"CITADEL_STATE": directory, "CITADEL_PORT": port, "CITADEL_PFM": pfm, "CITADEL_LOG_DIR": tmp_path, "GEMINI_API_KEY": "invented"}.items():
        monkeypatch.setenv(name, str(value))

    monkeypatch.setattr(cli, "page_build", lambda page: None)
    monkeypatch.setattr(cli, "page_close", lambda: None)
    monkeypatch.setattr(cli, "page_open", lambda url, place: None)
    monkeypatch.setattr(cli.window, "live_read", lambda: None)
    monkeypatch.setattr(cli.window, "displays", lambda: [])
    monkeypatch.setattr(cli, "PAGE_SECONDS", 0)
    yield directory
    found = engine_found(directory)
    if found:
        args = subprocess.run(["ps", "-o", "args=", "-p", str(found["pid"])], capture_output=True, text=True).stdout
        if "citadel.cli serve" in args:
            os.kill(found["pid"], 9)


def test_one_process_restarts_the_engine_again_and_again_and_each_new_one_answers(state):
    """Hot reload lives in one process: every engine after the first is that process's own child."""
    state.mkdir()
    cli.up(state)
    pids, keys = [], []
    for _ in range(3):
        found = engine_found(state)
        pids.append(cli.request(state, "GET", "/api/state")["engine"]["pid"])
        keys.append(found["key"])
        began = time.monotonic()
        cli.restart(state)
        assert time.monotonic() - began < cli.STOP_SECONDS, "a restart must not wait out the stop's deadline"
    cli.stop(state)
    kinds = [json.loads(line)["kind"] for path in (state / "journal").glob("*.jsonl") for line in path.read_text().splitlines()]
    assert (len(set(pids)), len(set(keys)), engine_found(state)) == (3, 1, None)
    assert (kinds.count("engine.start"), kinds.count("engine.stop")) == (4, 4)


def test_the_usage_says_hanging_up_mutes(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    assert "hangup mute: end the current call and keep it ended" in " ".join(capsys.readouterr().out.split())


OPEN = {"call": "c-1", "mode": "audio", "adapter": "a", "model": "m", "voice": "v"}


@pytest.mark.parametrize(
    ("hearing", "line", "call"),
    [
        ({"microphone": "Desk Microphone", "level": -66.1, "state": "well", "text": ""}, ["hearing Desk Microphone, -66.1 dB now: well"], OPEN),
        ({"microphone": None, "level": -120.0, "state": "silent", "text": "The microphone gives no sound at all."}, ["hearing a microphone, -120 dB now: The microphone gives no sound at all."], OPEN),
        ({"microphone": None, "level": None, "state": "well", "text": ""}, [], None),  # no page's line is open
        ({"microphone": "Desk Microphone", "level": -66.1, "state": "quiet", "text": "Too quiet."}, ["hearing Desk Microphone, -66.1 dB now"], None),  # no call: no judgement
        (None, ["hearing unknown: this engine does not report it"], None),  # an engine of older code sends no such field
    ],
)
def test_the_status_says_what_the_engine_hears(monkeypatch, capsys, tmp_path, hearing, line, call):
    quota = {"adapter": "a", "provider": "P", "model": "m", "meters": []}
    monkeypatch.setattr(cli, "request", lambda *a: {"engine": {"pid": 1, "port": 2, "version": "3"}, "call": call, **({} if hearing is None else {"hearing": hearing}), "fleet": {"rows": [], "failures": []}, "quota": quota})
    cli.status(tmp_path)
    assert [one for one in capsys.readouterr().out.splitlines() if one.startswith("hearing")] == line


@pytest.mark.parametrize(
    ("changed", "later", "built"),
    [
        ("src/app.js", 1, True),
        ("src/app.js", 0, False),  # as old as the build
        ("index.html", 1, True),
        ("package.json", 1, True),
        ("bun.lock", 1, True),
        ("fixtures/journal.jsonl", 1, True),
        ("notes.md", 1, False),  # no part of the build
    ],
)
def test_the_page_is_rebuilt_when_something_it_is_built_from_is_newer(tmp_path, monkeypatch, changed, later, built):
    page = tmp_path / "page"
    for name in ("src/app.js", "index.html", "package.json", "bun.lock", "fixtures/journal.jsonl", "notes.md", "dist/index.html"):
        (page / name).parent.mkdir(parents=True, exist_ok=True)
        (page / name).write_text("x")
        os.utime(page / name, (1000, 1000))
    os.utime(page / changed, (1000 + later, 1000 + later))
    ran = []
    monkeypatch.setattr(cli.subprocess, "run", lambda step, cwd: ran.append(step) or subprocess.CompletedProcess(step, 0))
    cli.page_build(page)
    assert ran == ([["bun", "install"], ["bun", "run", "build"]] if built else [])
