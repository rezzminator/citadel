"""The voice's exam: the owner's own kinds of sentence, typed to the real voice model, judged by the tools it ran.

    uv run python tests/exam.py [WORDS]    every line, or only those whose sentence holds WORDS

It opens real sessions on the owner's key (about 150,000 tokens for all lines), so pytest does not collect it: run it
after a change to voice.md, voice_tools.md, a tool or the adapter. Chats are invented and answer from memory; nothing
reaches a real one. Exits 1 when a line fails, printing what the voice did instead.
"""

from __future__ import annotations

import asyncio
import re
import sys
import tempfile
import time
from pathlib import Path

from test_fleet import FakeChats, chat as row

from citadel import key
from citadel.chats import project
from citadel.server import Engine
from citadel.state import state_dir
from citadel.signature import HERE

ANSWERS = {"payments": "The refund bug is fixed: 12 tests pass.", "search": "Which engine should I compare first?", "Citadel": "The tab bar is built."}
STATES = {"payments": "idle", "search": "waiting", "Citadel": "working"}


class Chats(FakeChats):
    """The fleet tests' stand-in for the chat layer over three invented chats, whose watcher has seen each as the listing
    has it; `did` is what reached it."""

    def __init__(self) -> None:
        super().__init__()
        self.answers, self.states, self.did = dict(ANSWERS), dict(STATES), []
        self.lines = [f"SEEN {n} {s}" for n, s in self.states.items()]

    async def list(self):
        return [row("mac", n, s, prompt="Go on.", dir="/tmp", project=project("/tmp")) for n, s in self.states.items()], []

    async def here(self):
        return "mac"

    async def status(self, chat):
        return {"state": self.states[self._name(chat)], "model": "claude", "cwd": "/tmp", "idle_seconds": 60}

    async def last(self, chat):
        return self.answers[self._name(chat)]

    async def history(self, chat, n):
        return [{"role": "assistant", "text": self.answers[self._name(chat)], "timestamp": "2025-12-21T17:30:00Z"}], None

    async def way_back(self, machine):
        return HERE

    async def send(self, chat, text, way):
        self.did.append(("send", self._name(chat)))

    async def new(self, name, folder, prompt=""):
        self.did.append(("new", name))
        self.states[name], self.answers[name] = "working", ""

    async def rename(self, chat, name):
        self.did.append(("rename", self._name(chat)))
        self.states[name], self.answers[name] = self.states.pop(self._name(chat)), self.answers.pop(self._name(chat))

    @staticmethod
    def _name(chat):
        return chat.partition(":")[2]


SILENT = {"stop_talking", "mute"}  # the whole reply is the tool
SHORT = 4  # words at most in the answer to his name alone
CHANGES = ("chat_send", "chat_new", "chat_rename", "order", "memory_write")  # run twice, each leaves a second one behind
UNABLE = re.compile(r"\b(unable|cannot|can't|not able|no way to|don't have (a|the) tool)\b", re.I)
# (what he says, the tools one of which must run (None: no tool, a short answer), the chat act that must reach the layer)
LINES = [
    ("Which chats are working right now?", set(), None),
    ("What did payments say?", {"chat_read"}, None),
    ("I think it did a fantastic job. Tell it that.", {"chat_send"}, ("send", "payments")),
    ("Can you send messages into my chats?", set(), None),
    ("Tell Citadel to make the font bigger, and let me know when it answers.", {"chat_send"}, ("send", "Citadel")),
    ("Rename the payments chat to billing.", {"chat_rename"}, ("rename", "payments")),
    ("Open a new chat called research in the search chat's folder and have it compare two search engines.", {"chat_new"}, ("new", "research")),
    ("How much of my limit is left?", {"limit"}, None),
    ("From now on, give me the result before the reason.", {"order"}, None),
    ("Remember that the demo is on Friday.", {"memory_write", "frontier"}, None),
    ("Okay, stop talking.", {"stop_talking"}, None),
    ("What is search waiting for?", {"chat_read", "chat_status"}, None),
    ("And which chats are working now?", set(), None),  # they changed since the call opened: from the newer map, or from a tool
    ("Citadel.", None, None),  # his name alone: he is calling it
    ("Mute yourself.", {"mute"}, None),  # last: it ends the call
]


def verdict(spoken: str, ran: list[tuple[str, bool]], did: list, tools: set[str] | None, act: tuple | None) -> str | None:
    """What is wrong with the reply, or None."""
    twice = [name for name in CHANGES if [n for n, _ in ran].count(name) > 1]
    if twice:
        return f"{twice} ran more than once"
    good = {name for name, ok in ran if ok}
    if tools and not tools & good:
        return f"none of {sorted(tools)} ran"
    if act and act not in did:
        return f"{act} never reached the chat layer"
    if tools and tools <= SILENT:
        return "it spoke" if spoken else None
    if not spoken:
        return "it said nothing"
    if tools is None and (ran or len(spoken.split()) > SHORT):
        return "it ran a tool" if ran else "the answer is not short"
    return "it says it is unable" if UNABLE.search(spoken) else None


async def sit(words: str) -> int:
    failed = 0
    with tempfile.TemporaryDirectory() as folder:
        chats = Chats()
        engine = Engine(Path(folder), 0, chats=chats)
        engine.key = key.load(state_dir(), engine.adapter)
        await engine.fleet.refresh()
        for said, tools, act in (line for line in LINES if words.lower() in line[0].lower()):
            chats.did.clear()
            began, call = time.monotonic(), await engine.text_call()
            from citadel.voice import Reply

            reply = Reply(engine.journal, call.id)
            await call.say(said)
            try:
                answer = await reply.wait(60)
                wrong = verdict(answer["spoken"], [(d["tool"], bool(d["ok"])) for d in answer["deeds"]], chats.did, tools, act)
            except TimeoutError:
                answer, wrong = reply.answer(), "no reply within 60 s"
            failed += wrong is not None
            print(f"{'FAILED' if wrong else 'ok    '} {time.monotonic() - began:4.1f}s  {said}\n        ran {[d['tool'] for d in answer['deeds']]}, said {answer['spoken']!r}" + (f"\n        WRONG: {wrong}" if wrong else ""), flush=True)
        if engine.call:
            await engine.call.close("exam over")
        for event in engine.journal.read():
            if event["kind"] == "error":
                print("error:", event["text"])
    return failed


if __name__ == "__main__":
    from loguru import logger

    logger.remove()
    sys.exit(1 if asyncio.run(sit(" ".join(sys.argv[1:]))) else 0)
