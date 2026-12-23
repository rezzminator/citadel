import asyncio
import json
import os
import shutil
import signal
import sys
import tempfile
from contextlib import aclosing, suppress
from pathlib import Path

import pytest

from citadel import chats, herdr, watcher

PFM = """#!/bin/sh
if [ "$2" = self ]; then echo machine-one; else echo "machine-two  far-host  ok  0.104.0  protocol 1"; [ ! -e "$(dirname "$0")/one-down" ] || { echo "machine-three: timed out"; exit 1; }; fi
"""
HERDR = """#!/bin/sh
cat "$(dirname "$0")/sessions"
[ ! -e "$(dirname "$0")/refused" ] || { echo "no server" >&2; exit 1; }
"""
# The other machine is this one: a forward is a link to the socket it names.
SSH = """#!/usr/bin/env python3
import os, sys, time
here, args = os.path.dirname(os.path.abspath(__file__)), sys.argv[1:]
with open(os.path.join(here, "ssh.log"), "a") as log:
    log.write(f"{os.getpid()} {' '.join(args)}\\n")
if "-N" not in args:
    os.execv("/bin/sh", ["/bin/sh", "-c", args[-1]])
if os.path.exists(os.path.join(here, "unreachable")):
    sys.exit("Connection refused")
for n, arg in enumerate(args):
    if arg == "-L":
        near, far = args[n + 1].split(":")
        os.symlink(far, near)
time.sleep(60)
"""


class Herdr:
    """A Herdr session's socket: one request a connection, the status of a pane told only to who named that pane."""

    def __init__(self, path):
        self.path, self.agents, self.listening, self.refuses = str(path), [], [], None
        self.hangs = False  # it takes a request and says nothing
        self.meanwhile = None  # what changes between a reading and the subscription after it, told to no one

    async def open(self):
        self.server = await asyncio.start_unix_server(self._answer, self.path)

    def put(self, pane, status, told=True, **more):
        known = [a for a in self.agents if a["pane_id"] == pane]
        agent = known[0] if known else {"pane_id": pane, "agent": "claude"}
        agent.update(agent_status=status, **more)
        if not known:
            self.agents.append(agent)
        event = {"type": "pane.agent_status_changed", "pane_id": pane} if known else {"type": "pane.agent_detected"}
        for subscriptions, writer in self.listening if told else ():
            if event in subscriptions:
                writer.write(json.dumps({"event": event["type"], "data": {"pane_id": pane}}).encode() + b"\n")

    async def _answer(self, reader, writer):
        request = json.loads(await reader.readline())
        if self.refuses == request["method"]:
            answer = {"error": {"code": "invalid_request", "message": "no"}}
        elif request["method"] == "agent.list":
            answer = {"result": {"type": "agent_list", "agents": self.agents}}
        else:
            if self.meanwhile:
                self.meanwhile()
                self.meanwhile = None
            self.listening.append((request["params"]["subscriptions"], writer))
            answer = {"result": {"type": "subscription_started"}}
        if self.hangs:
            return
        writer.write(json.dumps({"id": request["id"], **answer}).encode() + b"\n")
        if request["method"] == "agent.list":
            writer.close()


@pytest.fixture
def host(monkeypatch):
    """A folder with two Herdr sessions' sockets, and the pfm, herdr and ssh that lead to them; a short path, as sockets need."""
    folder = Path(tempfile.mkdtemp(prefix="citadel-test-", dir="/tmp"))
    for name, text in (("pfm", PFM), ("herdr", HERDR), ("ssh", SSH)):
        (folder / name).write_text(text)
        (folder / name).chmod(0o755)
    sessions = [{"name": n, "running": n != "old", "socket_path": f"{folder}/{n}.sock"} for n in ("default", "second", "old")]
    (folder / "sessions").write_text(json.dumps({"sessions": sessions}))
    monkeypatch.setenv("CITADEL_PFM", str(folder / "pfm"))
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    yield folder
    shutil.rmtree(folder)


def forwarder(host):
    """(pid, arguments) of the ssh that holds the sockets."""
    lines = (host / "ssh.log").read_text().splitlines() if (host / "ssh.log").exists() else []
    return next(((int(line.split()[0]), line.split()[1:]) for line in lines if " -N " in line), None)


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def until(condition, what):
    for _ in range(1000):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"{what} did not happen within 10 seconds")


FAR = "-S none -o ConnectTimeout=20 -o ServerAliveInterval=15 -o ServerAliveCountMax=4 -o BatchMode=yes -N -o ExitOnForwardFailure=yes".split()


@pytest.mark.parametrize("machine", ["machine-one", "machine-two"])
def test_each_change_herdr_tells_is_a_full_reading_of_every_running_session(host, monkeypatch, machine):
    monkeypatch.setattr(herdr, "READ_AGAIN", 60)  # only what Herdr tells brings a reading
    (host / "one-down").touch()  # another machine that does not answer keeps nobody from this one

    async def scene():
        first, second = Herdr(host / "default.sock"), Herdr(host / "second.sock")
        await first.open()
        await second.open()
        first.put("w1:p1", "working", agent_session={"kind": "id", "value": "s-1"}, terminal_title_stripped="alpha", terminal_title="◐ alpha")
        second.put("w1:p1", "working", terminal_title_stripped="beta")
        second.meanwhile = lambda: second.put("w1:p1", "done", told=False, completion_seq=7)
        alpha = {"session": "s-1", "name": "alpha", "status": "working", "completion": None}
        beta = {"session": None, "name": "beta", "status": "done", "completion": 7}

        async def reads(readings, wanted):
            async for reading in readings:
                if reading == wanted:
                    return
                last = reading
            raise AssertionError(f"it ended with {last}")

        async with aclosing(chats.herd(machine)) as readings, asyncio.timeout(20):
            await reads(readings, [alpha, beta])
            second.put("w1:p1", "idle")  # he looked at it
            await reads(readings, [alpha, {**beta, "status": "idle"}])
            first.put("w1:p2", "working", terminal_title_stripped="gamma")
            await reads(readings, [alpha, (gamma := {"session": None, "name": "gamma", "status": "working", "completion": None}), {**beta, "status": "idle"}])
            await until(lambda: len(first.listening) == 2, "the new pane's subscription")
            first.put("w1:p2", "blocked")
            await reads(readings, [alpha, {**gamma, "status": "blocked"}, {**beta, "status": "idle"}])
            if machine == "machine-two":
                pid, args = forwarder(host)
                assert args[: len(FAR)] == FAR and args[-1] == "far-host" and alive(pid)
                folder = Path(args[len(FAR) + 1].split(":")[0]).parent
        if machine == "machine-two":
            await until(lambda: not alive(pid), "the end of ssh")
            assert not folder.exists()
        else:
            assert forwarder(host) is None

    asyncio.run(scene())


def test_a_change_herdr_does_not_tell_is_read_all_the_same(host, monkeypatch):
    monkeypatch.setattr(herdr, "READ_AGAIN", 0.05)

    async def scene():
        first, second = Herdr(host / "default.sock"), Herdr(host / "second.sock")
        await first.open()
        await second.open()
        first.put("w1:p1", "done")
        async with aclosing(chats.herd("machine-one")) as readings, asyncio.timeout(20):
            assert (await anext(readings))[0]["status"] == "done"
            first.put("w1:p1", "idle", told=False)
            async for reading in readings:
                if reading[0]["status"] == "idle":
                    break
            monkeypatch.setattr(herdr, "SESSIONS_AGAIN", 0)
            (host / "sessions").write_text('{"sessions": []}')  # his second session was closed, or another opened
            async for _ in readings:
                pass

    asyncio.run(scene())


LOST = [  # (what goes wrong, the machine, the words)
    ("events end", "machine-one", "Herdr's events ended: it closed them"),
    ("agent.list", "machine-one", 'Herdr refused agent.list: {"code": "invalid_request", "message": "no"}'),
    ("events.subscribe", "machine-one", 'Herdr refused events.subscribe: {"code": "invalid_request", "message": "no"}'),
    ("no session", "machine-two", "no Herdr runs there"),
    ("odd", "machine-one", "herdr session list has an unknown shape: '[]'"),
    ("refused", "machine-two", "no server"),
    ("unreachable", "machine-two", "ssh far-host ended: Connection refused"),
    ("nothing", "machine-nine", "pfm links no machine called machine-nine"),
    ("one-down", "machine-three", "machine-two  far-host  ok  0.104.0  protocol 1\nmachine-three: timed out"),
]


@pytest.mark.parametrize(("fault", "machine", "words"), LOST)
def test_herdr_lost_is_told_with_its_reason(host, monkeypatch, fault, machine, words):
    monkeypatch.setattr(herdr, "READ_AGAIN", 0.05)
    if fault in ("no session", "odd"):
        (host / "sessions").write_text('{"sessions": []}' if fault == "no session" else "[]")
    if fault in ("refused", "unreachable", "one-down"):
        (host / fault).touch()

    async def scene():
        first, second = Herdr(host / "default.sock"), Herdr(host / "second.sock")
        await first.open()
        await second.open()
        first.put("w1:p1", "working")
        second.refuses = fault
        async with asyncio.timeout(20):
            async for _ in chats.herd(machine):
                if fault == "events end":
                    for _, writer in second.listening:
                        writer.close()

    with pytest.raises(chats.ChatError) as lost:
        asyncio.run(scene())
    assert str(lost.value) == words


def test_a_herdr_that_is_gone_is_an_error_of_the_door(host):
    with pytest.raises(chats.ChatError, match="^Herdr could not be read: FileNotFoundError: "):
        asyncio.run(anext(chats.herd("machine-one")))


@pytest.mark.parametrize("machine", ["machine-one", "machine-two"])
def test_herdr_is_read_again_by_itself_after_every_loss(host, monkeypatch, machine):
    monkeypatch.setattr(herdr, "READ_AGAIN", 0.05)
    monkeypatch.setattr(herdr, "ANSWER", 0.3)
    monkeypatch.setattr(herdr, "CONNECT", 2.0)
    monkeypatch.setattr(watcher, "REST", 0.05)
    read, let_go = [], []

    class Told:
        def herded(self, of, agents):
            read.append((of, [agent["status"] for agent in agents]))

        def unherded(self, of):
            let_go.append(of)

    async def scene():
        first, second = Herdr(host / "default.sock"), Herdr(host / "second.sock")
        await first.open()
        await second.open()
        first.put("w1:p1", "working")
        run = asyncio.ensure_future(watcher.Herdsman(chats, Told(), machine).run())
        try:
            await until(lambda: (machine, ["working"]) in read, "the first reading")
            # Herdr starts anew: its server goes with every connection, and is back at the same path
            first.server.close()
            for _, writer in first.listening:
                writer.close()
            Path(first.path).unlink(missing_ok=True)
            await until(lambda: let_go, "the end of its hold")
            await first.open()
            first.put("w1:p1", "done", told=False)
            await until(lambda: (machine, ["done"]) in read, "a reading of the new server")
            first.hangs = True  # a machine asleep, or a line gone dead without a word
            let_go.clear()
            await until(lambda: let_go, "the end of the silent one's hold")
            first.hangs = False
            first.put("w1:p1", "blocked", told=False)
            await until(lambda: (machine, ["blocked"]) in read, "a reading after the silence")
            if machine == "machine-two":
                held = [int(line.split()[0]) for line in (host / "ssh.log").read_text().splitlines() if " -N " in line]
                assert [pid for pid in held if alive(pid)] == held[-1:]  # none is left of the ways before
                os.kill(held[-1], signal.SIGKILL)
                for near in (part.split(":")[0] for part in (host / "ssh.log").read_text().splitlines()[-1].split() if part.endswith(".sock")):
                    os.unlink(near)  # what goes with a real one
                first.put("w1:p1", "idle", told=False)
                await until(lambda: (host / "ssh.log").read_text().count(" -N ") > len(held), "a new way")
            else:
                first.put("w1:p1", "idle", told=False)
            await until(lambda: (machine, ["idle"]) in read, "a reading over the new way")
        finally:
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
        if machine == "machine-two":
            pid = [int(line.split()[0]) for line in (host / "ssh.log").read_text().splitlines() if " -N " in line][-1]
            await until(lambda: not alive(pid), "the end of ssh")

    asyncio.run(scene())


def test_a_reader_that_ends_takes_the_command_it_waits_for_along(host, monkeypatch):
    (host / "herdr").write_text("#!/bin/sh\nexec sleep 60\n")

    async def scene():
        run = asyncio.ensure_future(anext(chats.herd("machine-two")))
        await until(lambda: (host / "ssh.log").exists() and "\n" in (host / "ssh.log").read_text(), "the ssh that asks for the sessions")
        pid = int((host / "ssh.log").read_text().split()[0])
        assert alive(pid)
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)
        await until(lambda: not alive(pid), "its end")

    asyncio.run(scene())


ORPHAN = """
import asyncio
from citadel import chats
async def main():
    async for agents in chats.herd("machine-two"):
        print(len(agents), flush=True)
asyncio.run(main())
"""


def test_no_ssh_outlives_a_killed_engine(host):
    async def scene():
        first, second = Herdr(host / "default.sock"), Herdr(host / "second.sock")
        await first.open()
        await second.open()
        engine = await asyncio.create_subprocess_exec(sys.executable, "-c", ORPHAN, stdout=asyncio.subprocess.PIPE)
        try:
            assert await asyncio.wait_for(engine.stdout.readline(), 20) == b"0\n"
            pid, args = forwarder(host)
            assert alive(pid)
        finally:
            with suppress(ProcessLookupError):
                engine.kill()  # SIGKILL: nothing of its own runs any more
            await engine.wait()
        await until(lambda: not alive(pid), "the end of ssh")
        shutil.rmtree(Path(args[len(FAR) + 1].split(":")[0]).parent, ignore_errors=True)

    asyncio.run(scene())
