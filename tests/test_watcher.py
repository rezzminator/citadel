import asyncio
import os
import stat

import pytest
from loguru import logger

from citadel import chats, watcher
from citadel.journal import Journal
from citadel.watcher import Herdsman, Watcher

PFM = """#!/usr/bin/env python3
import os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
if sys.argv[1] == "link":
    print("machine-one"); sys.exit()
runs = os.path.join(here, "runs")
with open(runs, "a") as log:
    log.write(f"{os.getpid()} {' '.join(sys.argv[1:])}\\n")
n = len(open(runs).read().splitlines())
print(open(os.path.join(here, "lines")).read(), end="", flush=True)
if n == 1 and os.path.exists(os.path.join(here, "dies")):
    sys.stderr.write("the socket is gone"); sys.exit(3)
time.sleep(60)
"""


class Fleet:
    def __init__(self):
        self.lines, self.machine, self.lost, self.wrong = [], None, 0, None

    def listen(self, machine):
        self.machine = machine

    def heard(self, *line):
        self.lines.append(line)

    def unheard(self):
        self.lost += 1

    def disputed(self, seconds, known):
        return self.wrong if self.wrong not in known else None


@pytest.fixture
def pfm(tmp_path, monkeypatch):
    script = tmp_path / "pfm"
    script.write_text(PFM)
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    (tmp_path / "lines").write_text("SEEN alpha idle idle_seconds=4\n")
    monkeypatch.setenv("CITADEL_PFM", str(script))
    monkeypatch.setattr(watcher, "REST", 0.01)
    monkeypatch.setattr(watcher, "LOOK", 0.02)
    return tmp_path


def runs(folder):
    path = folder / "runs"
    return [line.split(" ", 1) for line in path.read_text().splitlines()] if path.exists() else []


def alive(pid):
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    return True


async def until(condition, what):
    for _ in range(1000):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"{what} did not happen within 10 seconds")


LOST_SAID = "I lost sight of your chats for a moment. I am starting to watch them again."


def errors(journal):
    return [(e["text"], e.get("over", False)) for e in journal.read(0) if e["kind"] == "error"]


async def watched(pfm, fleet, journal, scene):
    run = asyncio.ensure_future(Watcher(chats, fleet, journal).run())
    try:
        await scene()
    finally:
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)
    await until(lambda: not any(alive(pid) for pid, _ in runs(pfm)), "every watcher's end")


NAMED = ("SEEN alpha working", ("SEEN", "alpha", "working", {}))
NAMELESS = ("SEEN (unnamed) working id=seat:cc-1", ("SEEN", "(unnamed)", "working", {"id": "seat:cc-1"}))
LOST = [  # (what goes wrong with the first watcher, the reason told, the next one's line and what the fleet hears)
    ("dies", "pfm chat watch ended: the socket is gone", NAMELESS),
    ("prints", "pfm chat watch printed an unknown line: 'MOVED alpha'", NAMED),
    ("hangs", "it hangs: machine-one:alpha is working, the watcher holds it idle", NAMED),
]


@pytest.mark.parametrize(("fault", "why", "after"), LOST)
def test_a_watcher_lost_is_told_with_its_reason_and_started_again_alone(pfm, tmp_path, fault, why, after):
    logged: list[str] = []
    sink = logger.add(lambda line: logged.append(line.record["message"]))
    fleet, journal = Fleet(), Journal(tmp_path / "journal")
    if fault == "dies":
        (pfm / "dies").touch()
    if fault == "prints":
        (pfm / "lines").write_text("MOVED alpha\n")
    if fault == "hangs":
        fleet.wrong = ("machine-one:alpha", "idle", "working")

    async def scene():
        await until(lambda: fleet.lost >= 1, "the loss")
        (pfm / "lines").write_text(f"{after[0]}\n")
        await until(lambda: any(line[2] == "working" for line in fleet.lines), "the next watcher's line")
        pids = [pid for pid, _ in runs(pfm)]
        assert [alive(pid) for pid in pids] == [False] * (len(pids) - 1) + [True]

    asyncio.run(watched(pfm, fleet, journal, scene))
    assert (errors(journal), [line for line in logged if why in line][:1] != []) == ([(LOST_SAID, False), (LOST_SAID, True)], True)
    logger.remove(sink)
    assert {args for _, args in runs(pfm)} == {"chat watch * --transitions --quiet-after 900"}
    assert fleet.lines[-1] == after[1]


def test_the_waits_between_watchers_double_to_their_limit(monkeypatch, tmp_path):
    class Gone:
        async def here(self):
            raise chats.ChatError("no pfm")

    monkeypatch.setattr(Watcher, "rest_max", 5.0)
    rests = []

    async def sleep(seconds):
        rests.append(seconds)
        if len(rests) == 5:
            raise asyncio.CancelledError

    monkeypatch.setattr(watcher.asyncio, "sleep", sleep)
    journal = Journal(tmp_path)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(Watcher(Gone(), Fleet(), journal).run())
    assert rests == [1.0, 2.0, 4.0, 5.0, 5.0]
    assert errors(journal) == [(LOST_SAID, False)]


ORPHAN = """
import asyncio, sys
from citadel import chats
async def main():
    async for line in chats.watching(900):
        print(line, flush=True)
asyncio.run(main())
"""


def test_no_watcher_outlives_a_killed_engine(pfm):
    async def scene():
        import sys

        engine = await asyncio.create_subprocess_exec(sys.executable, "-c", ORPHAN, stdout=asyncio.subprocess.PIPE)
        try:
            assert await asyncio.wait_for(engine.stdout.readline(), 20) == b"SEEN alpha idle idle_seconds=4\n"
            pid = runs(pfm)[0][0]
            assert alive(pid)
        finally:
            engine.kill()  # SIGKILL: nothing of its own runs any more
            await engine.wait()
        await until(lambda: not alive(pid), "the watcher's end")

    asyncio.run(scene())


def test_a_reading_of_herdr_lost_is_tried_again_before_its_chats_are_let_go(monkeypatch):
    lost, reading = chats.ChatError("Herdr's events ended: it closed them"), [{"session": "s-1"}]
    attempts = [[reading, lost], [reading], [reading, ValueError("odd")], *[[lost]] * 5]
    heard, logged = [], []

    class Chats:
        async def herd(self, machine):
            for item in attempts.pop(0):
                if isinstance(item, Exception):
                    raise item
                yield item

    class Told:
        def herded(self, machine, agents):
            heard.append((machine, agents))

        def unherded(self, machine):
            heard.append(machine)

    async def sleep(seconds):
        heard.append(seconds)
        if not attempts:
            raise asyncio.CancelledError

    monkeypatch.setattr(watcher.asyncio, "sleep", sleep)
    sink = logger.add(lambda line: logged.append(line.record["message"]), level="WARNING")
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(Herdsman(Chats(), Told(), "machine-two").run())
    logger.remove(sink)
    read = ("machine-two", reading)
    # the first loss lets nothing go; one after another does, and the rests end at a minute
    assert heard == [read, 1.0, read, "machine-two", 2.0, read, "machine-two", 4.0, "machine-two", 8.0, "machine-two", 16.0, "machine-two", 32.0, "machine-two", 60.0, "machine-two", 60.0]
    said = "the reading of Herdr on machine-two"
    assert [line for line in logged if "stopped" in line] == [
        f"{said} stopped: Herdr's events ended: it closed them; it starts again in 1 s",
        f"{said} stopped: other sessions run; it starts again in 2 s",
        f"{said} stopped: ValueError: odd; it starts again in 4 s",
        f"{said} stopped: Herdr's events ended: it closed them; it starts again in 8 s",
        f"{said} stopped: Herdr's events ended: it closed them; it starts again in 16 s",
        f"{said} stopped: Herdr's events ended: it closed them; it starts again in 32 s",
        *[f"{said} stopped: Herdr's events ended: it closed them; it starts again in 60 s"] * 2,
    ]
