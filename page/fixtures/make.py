"""Writes journal.jsonl: one invented call, every event built by the contract's own constructor.

Run from the repository root: uv run python page/fixtures/make.py
The page plays it with ?fixture=1, so the view can be built and looked at without an engine.
"""

from __future__ import annotations

import json
import pathlib
import random

from citadel import adapter, events, tools
from citadel.quota import Quota

OUT = pathlib.Path(__file__).with_name("journal.jsonl")
T0 = 1766338200.0
CALL = "c-20261221-173000"
MEMORY = "He wants the parser to accept both date orders; the nine files stay as they are."
MODEL = "models/some-live"
CONTEXT, TRIGGER = 131072, 104857
rng = random.Random(7)
out: list[dict] = []
clock = T0
turn = 0
deed_n = 0
fleet_rows: dict[str, dict] = {}


class SomeAdapter(adapter.Adapter):
    """An invented provider: the limits the fixture's quota events are measured against."""

    name = "some-adapter"
    label = "Some Live"
    provider = "Somewhere"
    models = (
        adapter.Model(
            id=MODEL,
            label="Some Live",
            context=CONTEXT,
            trigger=TRIGGER,
            limits=(
                adapter.Limit("tokens-minute", "tokens a minute", "tokens", 30_000, 60, "an invented page, read 2026-12-21"),
                adapter.Limit("sessions-day", "sessions a day", "sessions", 20, 86_400, "an invented page, read 2026-12-21"),
            ),
        ),
    )
    model = MODEL


class Listening:
    """The journal Quota needs: it hears every event put writes, and the quota events it writes go back through put."""

    def __init__(self) -> None:
        self.listeners: list = []

    def read(self, since: int = 0):
        return iter(())

    def subscribe(self, listener):
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)

    def append(self, kind: str, **fields) -> None:
        put(kind, **fields)


JOURNAL = Listening()
SOME = SomeAdapter()


def put(kind: str, at: float | None = None, **fields) -> None:
    global clock
    if at is not None:
        clock = at
    out.append({"seq": len(out) + 1, "t": round(clock, 3), **events.make(kind, **fields)})
    for listener in list(JOURNAL.listeners):
        listener(out[-1])


def wait(seconds: float) -> None:
    global clock
    clock += seconds


PROJECTS = ("storefront", "importer", "atlas", "field-notes", "queue-worker")


def row(machine: str, name: str, project: str, state: str, work: int | None, prompt: str | None, age: float, model: str | None = "some-model") -> dict:
    return {
        "id": f"{machine}:{name}",
        "machine": machine,
        "name": name,
        "state": state,
        "dir": f"~/projects/{project}",
        "project": project,
        "engine": "cc" if model else None,
        "model": model,
        "last_prompt": prompt,
        "since": T0 - age,
        "work": work,
    }


HERE = [
    ("alpha", "working", 4_800_000, "Split the export by month.", 240),
    ("beta", "idle", 920_000, "Which date format does the import expect?", 7200),
    ("gamma", "idle", 2_300_000, "Draft the release notes.", 900),
    ("delta", "waiting", 610_000, "Run the migration on the copy first.", 400),
    ("epsilon", "idle", 150_000, "Summarise the meeting notes.", 86000),
    ("zeta", "working", 12_500_000, "Find why checkout is slow.", 95),
    ("eta", "idle", 64_000, None, 30000),
    ("theta", "dead", 3_100_000, "Compare the three search engines.", 172800),
    ("iota", "killed", 420_000, "Rename the config keys.", 260000),
    ("kappa", "killed", 88_000, None, 300000),
]
THERE = [
    ("lambda", "working"), ("mu", "idle"), ("nu", "idle"), ("xi", "working"), ("omicron", "idle"),
    ("pi", "waiting"), ("rho", "idle"), ("sigma", "idle"), ("tau", "working"), ("upsilon", "idle"),
    ("phi", "idle"), ("chi", "idle"), ("psi", "idle"), ("omega", "working"), ("aleph", "idle"),
    ("beth", "idle"), ("gimel", "idle"), ("daleth", "lost"), ("he", "killed"), ("waw", "killed"),
]
PROMPTS = ["Port the parser.", "Write the tests for the queue.", "Profile the cold start.", "Audit the retry path.", None]


def fleet() -> list[dict]:
    rows = [row("here", n, PROJECTS[i % 4], s, w, p, a) for i, (n, s, w, p, a) in enumerate(HERE)]
    for i, (name, state) in enumerate(THERE):
        rows.append(row("machine-two", name, PROJECTS[i % len(PROJECTS)], state, None, PROMPTS[i % len(PROMPTS)], rng.uniform(60, 90000), None if i % 3 else "some-model"))
    return rows


def change(rows: dict[str, dict], chat: str, **fields) -> None:
    rows[chat] = {**rows[chat], **fields, "since": clock}
    put("fleet.change", chat=chat, row=rows[chat], changed=sorted(fields))


def link(sender: str, to: str, kind: str, count: int, ago: float, text: str) -> dict:
    return {"from": sender, "to": to, "kind": kind, "count": count, "last": int(clock - ago), "text": text}


def links(*held: dict) -> None:
    """One `fleet.links`: `held` newest first; each link's messages all count in the last hour when its last one does."""
    projects = {r["id"]: r["project"] for r in fleet_rows.values()}
    hour: dict[str, int] = {}
    for one in held:
        if one["last"] >= clock - 3600:
            for project in {projects.get(one["from"]), projects[one["to"]]} - {None}:
                hour[project] = hour.get(project, 0) + one["count"]
    put("fleet.links", links=list(held), hour=dict(sorted(hour.items())), unplaced=1, fault=None)


def he_says(text: str) -> None:
    global turn
    turn += 1
    put("user.speaking", call=CALL, on=True)
    said = ""
    for word in text.split():
        wait(rng.uniform(0.16, 0.34))
        add = word if not said else " " + word
        said += add
        put("user.words", call=CALL, turn=turn, text=said, add=add, final=False)
    wait(0.35)
    put("user.words", call=CALL, turn=turn, text=said, add="", final=True)
    put("user.speaking", call=CALL, on=False)


def it_says(text: str, cut_after: int | None = None) -> int:
    global turn
    turn += 1
    wait(rng.uniform(0.5, 0.9))
    put("voice.speaking", call=CALL, turn=turn, on=True)
    said = ""
    for i, word in enumerate(text.split()):
        wait(rng.uniform(0.14, 0.3))
        add = word if not said else " " + word
        said += add
        put("voice.words", call=CALL, turn=turn, text=said, add=add)
        if cut_after is not None and i == cut_after:
            put("interrupt", call=CALL, turn=turn)
            break
    wait(0.2)
    put("voice.speaking", call=CALL, turn=turn, on=False)
    return turn


def deed(tool: str, args: dict, chat: str | None, seconds: float, result: str, ok: bool = True, full: str | None = None) -> None:
    global deed_n
    deed_n += 1
    wait(rng.uniform(0.3, 0.6))
    put("deed.start", call=CALL, deed=deed_n, tool=tool, args=args, chat=chat)
    wait(seconds)
    put("deed.end", call=CALL, deed=deed_n, tool=tool, ok=ok, seconds=seconds, result=result, full=full, error=None if ok else result)


def usage(window: int) -> None:
    spent = {"prompt": window, "completion": rng.randint(80, 300)}
    put("usage", call=CALL, **spent, reasoning=rng.randint(0, 120), audio_in=rng.randint(60, 240), audio_out=rng.randint(120, 480), window=window, tokens=SOME.tokens(spent))


def main() -> None:
    rows = fleet_rows
    rows.update({r["id"]: r for r in fleet()})
    Quota(JOURNAL, SOME, MODEL)
    put("engine.start", version="0.1.0", pid=4242, port=4711)
    put("fleet.snapshot", chats=list(rows.values()), failures=[])
    between = [
        link("here:alpha", "here:gamma", "call", 3, 420, "The export is split by month: name it so in the release notes."),
        link("here:zeta", "here:eta", "spawn", 1, 1500, "Time each query of the cart page and list the slowest five."),
        link("machine-two:xi", "machine-two:lambda", "call", 2, 9000, "The queue tests need the parser's new error type."),
    ]
    links(*between)
    put("memory.order", op="add", n=1, text="Answer in one or two short sentences.")
    wait(2)
    put("call.start", call=CALL, lane="main", adapter=SOME.name, mode="audio", model=MODEL, voice="Ember", context=CONTEXT, trigger=TRIGGER)
    put("session.state", call=CALL, state="connecting", detail=None)
    wait(0.8)
    put("session.state", call=CALL, state="ready", detail=None)
    put("memory.anchor", call=CALL, reason="start", chars=5200, window=None)
    wait(1.2)

    he_says("Which chats are working right now?")
    deed("fleet", {}, None, 0.9, "The fleet now (30 chats on 2 machines): here: alpha working 4 min, zeta working 2 min; machine-two: lambda, xi, tau, omega working.")
    it_says("Six are working: alpha and zeta here, and lambda, xi, tau and omega on machine two. Delta and pi are waiting on you.")
    usage(6100)
    wait(1.4)

    he_says("What did beta say last?")
    answer = "The import expects ISO dates, year first. Nine of the twelve failed files write the day first, so the parser reads the month from the day. I can make the parser accept both, or convert the nine files once. Which do you want?"
    deed("chat_read", {"chat": "beta", "what": "last"}, "here:beta", 0.7, answer)
    said = it_says("Beta found that nine of the twelve failed files write the day first. It asks whether to make the parser accept both, or convert those files once.")
    put("memory.gist", chat="here:beta", text="Beta found that nine of the twelve failed files write the day first. It asks whether to make the parser accept both, or convert those files once.", call=CALL, turn=said, shared=False)
    usage(7400)
    wait(1.0)

    he_says("Tell it to make the parser accept both, and tell me when it answers.")
    put("voice.thought", call=CALL, turn=turn + 1, text="He chose the parser change. Send it to beta as a full instruction and watch for the answer.")
    prompt = "Make the import parser accept both date orders: ISO year-first dates and day-first dates such as 31/01/2026. Keep the nine failed files as they are. Add a test for each order, rerun all twelve files, and report which still fail."
    deed("chat_send", {"chat": "beta", "prompt": prompt, "tell_me": True}, "here:beta", 0.5, "Sent to beta.")
    put("watch", chat="here:beta", on=True, by="voice")
    links(link("citadel", "here:beta", "call", 1, 1, prompt[:200]), *between)
    change(rows, "here:beta", state="working", last_prompt=prompt[:200])
    it_says("Sent. I will tell you when beta answers.")
    deed("memory_write", {"name": "Import date orders", "line": MEMORY, "text": MEMORY, "about": "beta"}, None, 0.05, "Remembered as “Import date orders”.")
    put("memory.write", name="Import date orders", line=MEMORY, about="beta", by="voice")
    usage(8300)
    wait(1.5)

    he_says("And how is the slow checkout hunt going on zeta?")
    long_answer = "Found it. The cart page asks the database for each product on its own: 214 queries where one would do. " * 40
    cut = long_answer[:400] + "\n[… 3,800 characters cut; search the chat, or read its outline and then exact entries …]\n" + long_answer[-200:]
    deed("chat_read", {"chat": "zeta", "what": "last"}, "here:zeta", 1.1, tools.STILL_WORKING + "\n\n" + cut, full=long_answer)
    said = it_says("Zeta is still working. Its last finished answer says the cart page runs two hundred and fourteen queries where one would do, and a joined query takes the page from about two seconds to a hundred and forty milliseconds, which is a very large", cut_after=30)
    put("memory.gist", chat="here:zeta", text="Zeta found the cart page runs 214 queries where one would do.", call=CALL, turn=said, shared=False)
    usage(11900)

    he_says("Good, enough. Ask the one called sigmoid for its status.")
    deed("chat_status", {"chat": "sigmoid"}, None, 0.2, "No chat is called sigmoid. The closest are sigma (machine-two) and psi (machine-two).", ok=False)
    it_says("There is no chat called sigmoid. Did you mean sigma on machine two?")
    usage(12400)
    wait(0.8)

    put("fleet.fault", machine="machine-two", error="timed out (no answer before the deadline)")
    put("error", where="fleet", text="machine-two could not be listed: timed out (no answer before the deadline).")
    wait(3.0)
    put("fleet.fault", machine="machine-two", error=None)
    change(rows, "machine-two:xi", state="idle")
    put("chat.answered", chat="machine-two:xi", head="The queue tests are written: 14 pass, and one found a real bug in the retry counter.", chars=1840, seconds=312.0, watched=False)
    wait(2.0)

    turn_typed = turn + 1
    globals()["turn"] = turn_typed
    put("user.typed", call=CALL, turn=turn_typed, text="what did I ask beta at the start?")
    deed("recall", {"query": "beta date format"}, None, 0.15, "17:30:41 He: What did beta say last?\n17:31:02 You sent beta: Make the import parser accept both date orders…")
    it_says("You asked what beta said last, then had it make the parser accept both date orders.")
    usage(13800)
    wait(50)  # a quiet stretch: all but the last turn's spending leaves the minute's window

    put("session.state", call=CALL, state="reconnecting", detail="the session reached its hour")
    wait(1.4)
    put("session.state", call=CALL, state="ready", detail=None)
    put("memory.anchor", call=CALL, reason="window", chars=6100, window=7100)
    usage(7100)
    wait(1.0)

    change(rows, "here:beta", state="idle")
    head = "Done. The parser now accepts both date orders, with a test for each. All twelve files import; none fail."
    put("chat.answered", chat="here:beta", head=head, chars=1210, seconds=96.0, watched=True)
    put("watch", chat="here:beta", on=False, by="engine")
    it_says("Beta answered: the parser accepts both date orders now, and all twelve files import.")
    usage(7900)
    wait(1.0)

    put("chat.told", sender="alpha", text="The export is split by month and waits for your go to ship.")
    change(rows, "here:alpha", state="waiting")
    it_says("Alpha says the export is split by month and waits for your go.")
    he_says("From now on, call me when anything waits on me for more than five minutes.")
    deed("order", {"op": "add", "text": "Tell him when a chat has waited on him for more than five minutes."}, None, 0.05, "Order [3] added.")
    put("memory.order", op="add", n=3, text="Tell him when a chat has waited on him for more than five minutes.")
    it_says("I will.")
    usage(8800)
    wait(1.5)
    put("call.end", call=CALL, reason="hangup")

    OUT.write_text("".join(json.dumps(ev, ensure_ascii=False) + "\n" for ev in out), encoding="utf-8")
    print(f"{OUT}: {len(out)} events, {out[-1]['t'] - out[0]['t']:.0f} s")


if __name__ == "__main__":
    main()
