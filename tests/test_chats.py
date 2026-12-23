import asyncio
import json
import os
import stat
import time

import pytest

from citadel import chats

SCRIPT = """#!/usr/bin/env python3
import json, os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
argv = sys.argv[1:]
with open(os.path.join(here, "calls.log"), "a") as log:
    log.write(json.dumps(argv) + "\\n")
plan = json.load(open(os.path.join(here, "plan.json")))
step = plan.get(" ".join(argv[:2]) if argv[0] == "link" else argv[1], {"code": 99, "err": "unplanned " + " ".join(argv)})
time.sleep(step.get("sleep", 0))
sys.stdout.write(step.get("out", ""))
sys.stderr.write(step.get("err", ""))
sys.exit(step.get("code", 0))
"""


@pytest.fixture
def pfm(tmp_path, monkeypatch):
    """A fake `pfm` behind CITADEL_PFM: `plan(...)` says what each verb prints; `calls()` what it was run with."""
    script = tmp_path / "pfm"
    script.write_text(SCRIPT)
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("CITADEL_PFM", str(script))
    steps = {"link self": {"out": "machine-one\n"}}

    def plan(**verbs):
        steps.update({verb.replace("_", " ") if verb == "link_self" else verb: step for verb, step in verbs.items()})
        (tmp_path / "plan.json").write_text(json.dumps(steps))

    def calls():
        return [json.loads(line) for line in (tmp_path / "calls.log").read_text().splitlines()]

    plan()
    plan.calls = calls
    return plan


def run(coroutine):
    return asyncio.run(coroutine)


def row(machine, name, state="idle"):
    return {"id": f"{machine}:{name}", "machine": machine, "name": name, "state": state}


ROWS = [
    row("machine-one", "kappa notes files"),
    row("machine-one", "omega command center"),
    row("machine-one", "alpha"),
    row("machine-one", "alpha_drafts", "dead"),
    row("machine-one", "beta"),
    row("machine-one", "beta drafts"),
    row("machine-one", "gamma:rr"),
    row("machine-one", "UI_FLOW"),
    row("machine-two", "UI_FLOW"),
    row("machine-two", "gamification techniques for learning languages", "blocked"),
    row("machine-two", ""),  # a chat its machine lists without a name
]

RESOLVED = [
    ("kappa notes files", "machine-one:kappa notes files"),  # listed: itself
    ("kappa notes file", "machine-one:kappa notes files"),  # the listing's cut name
    ("kappa", "machine-one:kappa notes files"),  # a spoken beginning
    ("omega comand center", "machine-one:omega command center"),  # misheard by a letter
    ("alpha", "machine-one:alpha"),  # listed, though another name starts with it
    ("ALPHA", "machine-one:alpha"),  # spoken without capitals
    ("alpha-drafts", "machine-one:alpha_drafts"),  # a dash for an underscore
    ("alph", "machine-one:alpha"),  # two chats start with it, one nearly spelled by it
    ("bet", "machine-one:beta"),
    ("gamma:rr", "machine-one:gamma:rr"),  # a colon that is part of the name
    ("machine-one:kappa", "machine-one:kappa notes files"),  # the machine spoken
    ("Machine Two:ui flow", "machine-two:UI_FLOW"),  # the same name on two machines: the machine decides
    ("gamification-techniques", "machine-two:gamification techniques for learning languages"),
    ("machine-two:gamification techniques for learning languages", "machine-two:gamification techniques for learning languages"),
]

REFUSED = [
    ("ui flow", "More than one chat fits “ui flow”: machine-one:UI_FLOW, machine-two:UI_FLOW. Name the machine or point at one."),
    ("al", "No chat is called “al”. Closest: machine-one:alpha, machine-one:beta, machine-one:alpha_drafts."),
    ("b", "No chat is called “b”. Closest: machine-one:beta, machine-one:beta drafts, machine-one:UI_FLOW."),
    ("payroll", "No chat is called “payroll”. Closest: machine-one:kappa notes files, machine-one:alpha, machine-one:gamma:rr."),
    ("this", "No chat is pointed at: say which chat you mean."),
    ("", "No chat is pointed at: say which chat you mean."),
]


@pytest.mark.parametrize(("spoken", "chat"), RESOLVED)
def test_resolve_names_the_one_chat_spoken(spoken, chat):
    assert chats.resolve(spoken, ROWS, None) == chat


@pytest.mark.parametrize(("spoken", "words"), REFUSED)
def test_resolve_refuses_what_no_single_chat_fits(spoken, words):
    with pytest.raises(chats.NoSuchChat) as refused:
        chats.resolve(spoken, ROWS, None)
    assert str(refused.value) == words


@pytest.mark.parametrize("spoken", ["this", "this chat", "this one", "here", ""])
def test_resolve_takes_the_pointed_chat_for_this(spoken):
    assert chats.resolve(spoken, ROWS, "machine-two:UI_FLOW") == "machine-two:UI_FLOW"


def test_resolve_lets_the_pointed_chat_settle_a_name_on_two_machines():
    assert chats.resolve("ui flow", ROWS, "machine-two:UI_FLOW") == "machine-two:UI_FLOW"
    assert chats.resolve("ui flow", {r["id"]: r for r in ROWS}, "machine-one:UI_FLOW") == "machine-one:UI_FLOW"
    with pytest.raises(chats.NoSuchChat):  # a pointed chat that is not among the candidates settles nothing
        chats.resolve("ui flow", ROWS, "machine-one:alpha")


def test_resolve_names_the_closest_chats_when_none_fits():
    with pytest.raises(chats.NoSuchChat) as refused:
        chats.resolve("gama", [row("machine-one", "delta"), row("machine-one", "gamma:rr")], None)
    assert str(refused.value) == "No chat is called “gama”. Closest: machine-one:gamma:rr, machine-one:delta."


LISTING = {
    "chats": [
        {
            "machine": "machine-one",
            "name": "alpha",
            "session": "alpha",
            "state": "working",
            "presence": "native",
            "dir": "~/projects/x",
            "lastPrompt": "p" * 250,
        },
        {"machine": "machine-two", "name": "beta", "session": "beta", "state": "idle", "presence": "native", "dir": None},
        # a live chat without a name: shown by its project
        {"machine": "machine-one", "name": "", "session": "/run/herdr.sock", "state": "idle", "presence": "native", "dir": "~/projects/x"},
    ],
    "failures": [],
}


def test_list_reads_every_chat_of_every_machine(pfm):
    pfm(ls={"out": json.dumps(LISTING)})
    rows, failures = run(chats.list())
    assert rows == [
        {"id": "machine-one:alpha", "machine": "machine-one", "name": "alpha", "state": "working", "dir": "~/projects/x", "project": "x", "last_prompt": "p" * 200},
        {"id": "machine-two:beta", "machine": "machine-two", "name": "beta", "state": "idle", "dir": None, "project": None, "last_prompt": None},
        {"id": "machine-one:(unnamed x)", "machine": "machine-one", "name": "unnamed chat in x", "state": "idle", "dir": "~/projects/x", "project": "x", "last_prompt": None},
    ]
    assert failures == []
    assert pfm.calls() == [["chat", "ls", "--all", "--json"]]


@pytest.mark.parametrize(
    ("folder", "root", "name"),
    [
        ("~/projects/acme/acme-hub", "~/projects/acme/acme-hub", "acme-hub"),
        ("~/projects/x/", "~/projects/x", "x"),
        ("~/projects/x/.worktrees/feature-a", "~/projects/x", "x"),
        ("~/projects/x/.worktrees/feature-a/sub", "~/projects/x", "x"),
        ("~/projects/x/.claude/worktrees/agent-1", "~/projects/x", "x"),
        ("/srv/repo/.worktrees/a", "/srv/repo", "repo"),
        ("~", "~", "home"),
        ("~/", "~", "home"),
        ("HOME", "HOME", "home"),
        ("/", "/", "/"),
        (None, None, None),
        ("", None, None),
    ],
)
def test_a_folder_belongs_to_the_project_of_its_repository(folder, root, name):
    home = os.path.expanduser("~")
    folder = home if folder == "HOME" else folder
    assert (chats.project_root(folder), chats.project(folder)) == ((home if root == "HOME" else root), name)


TIMED_OUT = {"machine": "machine-two", "error": "machine-two: timed out (no answer before the deadline)"}  # as pfm prints it, exit 1
FAILURES = [
    (TIMED_OUT, TIMED_OUT),
    ({"machine": "machine-two", "error": "timed out"}, {"machine": "machine-two", "error": "timed out"}),
    ({"machine": "machine-two", "reason": "unreachable"}, {"machine": "machine-two", "error": "unreachable"}),
    ("machine-two: link down", {"machine": "machine-two", "error": "link down"}),
    ({"host": "machine-two"}, {"machine": "?", "error": '{"host": "machine-two"}'}),
    (7, {"machine": "?", "error": "7"}),
]


@pytest.mark.parametrize(("entry", "failure"), FAILURES)
def test_list_reports_a_machine_it_could_not_list_as_a_failure(pfm, entry, failure):
    alpha = {"machine": "machine-one", "name": "alpha", "session": "alpha", "state": "working", "presence": "native", "dir": "~/projects/x", "lastPrompt": "go"}
    read = {"id": "machine-one:alpha", "machine": "machine-one", "name": "alpha", "state": "working", "dir": "~/projects/x", "project": "x", "last_prompt": "go"}
    for code in (0, 1):  # pfm exits non-zero for the machine that failed, its listing whole
        pfm(ls={"out": json.dumps({"chats": [alpha], "failures": [entry]}), "err": "pfm chat ls: machine-two: timed out\n", "code": code})
        assert run(chats.list()) == ([read], [failure])


FAILED_LISTINGS = [
    ({"code": 1, "err": "pfm: no fleet\n"}, "pfm: no fleet"),
    ({"code": 1, "out": "only stdout words"}, "only stdout words"),
    ({"code": 3}, "pfm chat ls failed with exit 3"),
    ({"code": 1, "out": '{"chats": [', "err": "cut off\n"}, "cut off"),
    ({"code": 1, "out": '{"error": "no fleet"}'}, '{"error": "no fleet"}'),
    ({"out": "not json"}, "pfm chat ls did not answer in JSON: 'not json'"),
    ({"out": "[]"}, "the chat listing has an unknown shape: []"),
    ({"out": '{"chats": [{"machine": "machine-one", "state": "idle"}]}'}, 'the chat listing holds a row without machine, name or state: {"machine": "machine-one", "state": "idle"}'),
    ({"sleep": 5}, "pfm chat ls timed out after 0.3 s"),
]


@pytest.mark.parametrize(("step", "words"), FAILED_LISTINGS)
def test_list_raises_when_the_listing_itself_fails(pfm, monkeypatch, step, words):
    if "sleep" in step:  # only the listing that never answers runs against a short deadline
        monkeypatch.setattr(chats, "LIST_TIMEOUT", 0.3)
    pfm(ls=step)
    with pytest.raises(chats.ChatError) as failed:
        run(chats.list())
    assert str(failed.value) == words


def test_list_raises_when_the_chat_layer_cannot_start(monkeypatch, tmp_path):
    monkeypatch.setenv("CITADEL_PFM", str(tmp_path / "missing"))
    with pytest.raises(chats.ChatError, match="^the chat layer could not be started: "):
        run(chats.list())


def test_commands_address_a_chat_here_by_its_name_and_one_elsewhere_by_machine_and_name(pfm):
    status = {"name": "alpha", "state": "idle", "idle_seconds": 4, "engine": "cc", "model": "m", "cwd": "~/projects/x", "session_id": "s-1", "last": "x"}
    entries = [{"role": "user", "text": "hi", "timestamp": "t1"}, {"role": "assistant", "text": "hello", "timestamp": "t2"}]
    pfm(
        status={"out": json.dumps(status)},
        last={"out": "The whole answer.\nSecond line.\n"},
        read={"out": json.dumps({"engine": "cc", "entries": entries, "name": "alpha", "path": "/p/a.jsonl", "truncated": False})},
        call={"out": "sent\n"},
        new={"out": "started fresh\n"},
        name={"out": "renamed alpha\n"},
    )
    assert run(chats.status("machine-one:alpha")) == status
    assert run(chats.last("machine-two:alpha")) == "The whole answer.\nSecond line."
    assert run(chats.history("machine-one:alpha", 4)) == (entries, "/p/a.jsonl")
    assert run(chats.send("machine-two:alpha", "do it now")) is None
    assert run(chats.send("machine-one:gamma:rr", "x")) is None
    assert run(chats.new("fresh", "/w/x", "go")) == "started fresh"
    assert run(chats.new("bare", "/w/y")) == "started fresh"
    assert run(chats.rename("machine-one:alpha", "month export")) == "renamed alpha"
    assert run(chats.rename("machine-two:alpha", "beta")) == "renamed alpha"
    assert pfm.calls() == [
        ["link", "self"],
        ["chat", "status", "alpha", "--json"],
        ["chat", "last", "machine-two:alpha"],
        ["chat", "read", "alpha", "--tail", "4", "--condensed", "--json"],
        ["chat", "call", "--allow-unsigned", "machine-two:alpha", "do it now"],
        ["chat", "call", "--allow-unsigned", "gamma:rr", "x"],
        ["chat", "new", "--name", "fresh", "--cwd", "/w/x", "go"],
        ["chat", "new", "--name", "bare", "--cwd", "/w/y"],
        ["chat", "name", "alpha", "month export"],
        ["chat", "name", "machine-two:alpha", "beta"],
    ]


STATUSES = [  # (pfm's exit, what it prints, its words on stderr, what a reader gets)
    (3, {"name": "alpha", "state": "dead", "idle_seconds": 0, "engine": "cc", "last": "A done", "lost_note": "retired"}, "", None),
    (4, {"name": "alpha", "state": "not-found", "idle_seconds": 0, "engine": ""}, 'pfm chat: no chat named "alpha"\n', 'pfm chat: no chat named "alpha"'),
    (1, {"machine": "machine-two"}, "unreachable\n", "unreachable"),
    (1, [], "unreachable\n", "unreachable"),
]


@pytest.mark.parametrize(("code", "printed", "err", "words"), STATUSES)
def test_a_dead_chats_status_is_a_status_and_a_missing_chats_is_none(pfm, code, printed, err, words):
    pfm(status={"code": code, "out": json.dumps(printed), "err": err})
    if words is None:
        assert run(chats.status("machine-two:alpha")) == printed
        return
    with pytest.raises(chats.ChatError) as failed:
        run(chats.status("machine-two:alpha"))
    assert str(failed.value) == words


def test_a_new_chat_runs_on_its_own_deadline_longer_than_a_commands(pfm, monkeypatch):
    assert chats.NEW_TIMEOUT > 30 + 2 * 15  # pfm chat new waits 30 s for the screen to draw, then 15 s per step
    monkeypatch.setattr(chats, "NEW_TIMEOUT", 0.3)
    pfm(new={"sleep": 5})
    with pytest.raises(chats.ChatError) as failed:
        run(chats.new("fresh", "/w/x"))
    assert str(failed.value) == "pfm chat new timed out after 0.3 s"


def test_send_raises_with_the_layers_words_when_it_refuses(pfm):
    pfm(call={"code": 1, "err": "refusing to send: chat is dead\n"})
    with pytest.raises(chats.ChatError) as failed:
        run(chats.send("machine-one:alpha", "hello"))
    assert (type(failed.value), str(failed.value)) == (chats.ChatError, "refusing to send: chat is dead")


@pytest.mark.parametrize(
    "words",
    [
        'herdr agent.prompt for "w1:p2" unconfirmed: i/o timeout',
        'typed text into "w1:p2" but could not confirm submission after 3 Enter attempts',
        'typing into "w1:p2" failed after 2 command chunk(s): exit 1 — the composer may hold part of the text and nothing was submitted; do not retry blindly',
        "Herdr raw submit cancelled: context canceled",
        "Herdr raw confirmation failed: no echo",
        "pfm chat call timed out after 0.3 s",
    ],
)
def test_send_whose_arrival_is_unknown_raises_unconfirmed(pfm, monkeypatch, words):
    if words.startswith("pfm chat call timed out"):
        monkeypatch.setattr(chats, "TIMEOUT", 0.3)
        pfm(call={"sleep": 5})
    else:
        pfm(call={"code": 1, "err": words + "\n"})
    with pytest.raises(chats.ChatError) as failed:
        run(chats.send("machine-one:alpha", "hello"))
    assert (type(failed.value), str(failed.value)) == (chats.Unconfirmed, words)


def test_a_machine_name_that_cannot_be_read_is_an_error_never_a_guess(pfm):
    pfm(link_self={"code": 1, "err": "no links\n"}, last={"out": "x"})
    with pytest.raises(chats.ChatError) as failed:
        run(chats.last("machine-one:alpha"))
    assert str(failed.value) == "no links"


def test_work_finds_the_transcript_of_a_session_and_its_size(tmp_path, monkeypatch):
    first, second = tmp_path / "one" / "projects", tmp_path / "two" / "projects"
    (first / "-p-a").mkdir(parents=True)
    (second / "-p-b").mkdir(parents=True)
    (second / "-p-b" / "s-2.jsonl").write_bytes(b"x" * 1234)
    (first / "-p-a" / "s-1.jsonl").write_bytes(b"")
    monkeypatch.setenv("CITADEL_TRANSCRIPTS", f"{first}:{tmp_path}/t*/projects")
    assert chats.work({"session_id": "s-2"}) == 1234
    assert chats.work({"session_id": "s-1"}) == 0
    assert chats.work({"session_id": "s-3"}) is None
    assert chats.work({"session_id": "../s-2"}) is None
    assert chats.work({"session_id": None}) is None


@pytest.mark.parametrize(
    ("said", "raised"),
    [
        ("alpha has not answered yet", chats.Unanswered),
        ("alpha has not written a transcript yet", chats.Unanswered),
        ("alpha could not be reached", chats.ChatError),
    ],
)
def test_a_chat_without_an_answer_yet_is_told_from_a_read_that_failed(pfm, said, raised):
    pfm(link_self={"out": "machine-one\n"}, last={"code": 1, "err": said})
    with pytest.raises(chats.ChatError) as failed:
        run(chats.last("machine-two:alpha"))
    assert (type(failed.value), str(failed.value)) == (raised, said)


RULE = "─" * 40
ASKED = [  # (the chat's screen, the question open on it)
    (f"❯ Ask me\n  Thought for 4s\n{RULE}\n  Ask · Banner color\n\n  Red or blue for the banner?\n  Pick one.\n\n  ❯ 1. Red\n    2. Blue\n  ↑/↓ to navigate · enter to select · esc to cancel\n{RULE}\n", "Red or blue for the banner? Pick one."),
    (f"{RULE}\n  Proceed?\n  ❯ 1. Yes\n    2. No\n  Esc to cancel\n", "Proceed?"),
    (f"❯ 1. fix the parser\n  Done.\n{RULE}\n❯\n{RULE}\n  bypass permissions on\n", None),  # his own numbered prompt
    (f"{RULE}\n❯\n{RULE}\n", None),
]


@pytest.mark.parametrize(("screen", "question"), ASKED)
def test_an_open_dialog_is_read_from_the_screen(pfm, screen, question):
    pfm(capture={"out": screen})
    assert run(chats.dialog("machine-one:alpha")) == question


WATCH_LINES = [
    ("SEEN alpha: a b working", ("SEEN", "alpha: a b", "working", {})),
    ("SEEN alpha idle idle_seconds=4 error=api_error", ("SEEN", "alpha", "error", {"idle_seconds": "4", "error": "api_error"})),
    ('IDLE alpha one idle_seconds=2 lost_note="its pane = gone"', ("IDLE", "alpha one", "idle", {"idle_seconds": "2", "lost_note": "its pane = gone"})),
    ("QUIET alpha quiet_seconds=901", ("QUIET", "alpha", "quiet", {"quiet_seconds": "901"})),
    ("EXIT alpha", ("EXIT", "alpha", "dead", {})),
    ("ERROR alpha its pane cannot be read", ("ERROR", "alpha its pane cannot be read", None, {})),
    ("SEEN (unnamed) idle idle_seconds=60 id=019f0000-0000-7000-8000-00000000000a", ("SEEN", "(unnamed)", "idle", {"idle_seconds": "60", "id": "019f0000-0000-7000-8000-00000000000a"})),
    ("WORKING fix the crawler that starves turn_started_at=2026-01-01T00:00:00Z id=seat:cc-1", ("WORKING", "fix the crawler that starves", "working", {"turn_started_at": "2026-01-01T00:00:00Z", "id": "seat:cc-1"})),
    ("EXIT why is id=5 gone id=seat:cc-1", ("EXIT", "why is id=5 gone", "dead", {"id": "seat:cc-1"})),
    ('IDLE alpha idle_seconds=2 last="see id=x there"', ("IDLE", "alpha", "idle", {"idle_seconds": "2", "last": "see id=x there"})),
    ('IDLE alpha idle_seconds=2 last="see id=x"', ("IDLE", "alpha", "idle", {"idle_seconds": "2", "last": "see id=x"})),
    ('IDLE (unnamed) idle_seconds=2 answer="see id=x" id=seat:cc-1', ("IDLE", "(unnamed)", "idle", {"idle_seconds": "2", "answer": "see id=x", "id": "seat:cc-1"})),
]


@pytest.mark.parametrize(("line", "read"), WATCH_LINES)
def test_a_watcher_line_is_read_whole(line, read):
    assert chats.parse_watch(line) == read


@pytest.mark.parametrize("line", ["MOVED alpha", "SEEN alpha", "WORKING", ""])
def test_a_watcher_line_nobody_knows_is_an_error(line):
    with pytest.raises(chats.ChatError) as unknown:
        chats.parse_watch(line)
    assert str(unknown.value) == f"pfm chat watch printed an unknown line: {line!r}"


def test_a_live_chat_without_a_name_is_listed_and_spoken_of_and_an_entry_with_no_chat_is_not(monkeypatch):
    listed = [
        {"machine": "machine-two", "name": "", "state": "idle", "dir": "~/projects/leetcode", "lastPrompt": "fix the crawler that starves"},
        {"machine": "machine-two", "name": "", "state": "idle", "dir": "~/projects/leetcode"},
        {"machine": "machine-two", "name": "(no prompt)", "state": "unknown"},
    ]

    async def answer(*args, **kwargs):
        return {"chats": listed}

    monkeypatch.setattr(chats, "_json", answer)
    rows, _ = asyncio.run(chats.list())
    assert [(r["id"], r["name"]) for r in rows] == [
        ("machine-two:(unnamed leetcode)", "unnamed chat in leetcode: fix the crawler that starves"),
        ("machine-two:(unnamed leetcode 2)", "unnamed chat 2 in leetcode"),
    ]
    for spoken in ("unnamed chat in leetcode", "the crawler that starves"):
        assert chats.resolve(spoken, rows, None) == "machine-two:(unnamed leetcode)"
    with pytest.raises(chats.ChatError, match="no name yet"):
        asyncio.run(chats.status(rows[0]["id"]))


def listing(monkeypatch, listed, failures=()):
    async def answer(*args, **kwargs):
        return {"chats": listed, "failures": [*failures]}

    monkeypatch.setattr(chats, "_json", answer)
    return asyncio.run(chats.list())[0]


def new(ident, name="", machine="attic", state="idle", folder="~/projects/shop", session="cc-1"):
    return {"machine": machine, "id": ident, "name": name, "session": session, "state": state, **({"dir": folder} if folder else {})}


ONE, TWO, THREE = (f"019f0000-0000-7000-8000-00000000000{n}" for n in "abc")


def test_a_nameless_chat_with_an_id_is_labelled_by_project_and_addressed_by_its_id(pfm):
    pfm(ls={"out": json.dumps({"chats": [new(ONE), new(TWO, machine="machine-one"), new("seat:x", folder=None), new(THREE, "beta")]})}, status={"out": "{}"})
    rows, _ = asyncio.run(chats.list())
    assert [(r["id"], r["name"], r.get("nameless"), r["key"]) for r in rows] == [
        (f"attic:{ONE}", "unnamed chat in shop", True, f"attic:{ONE}"),
        (f"machine-one:{TWO}", "unnamed chat 2 in shop", True, f"machine-one:{TWO}"),
        ("attic:seat:x", "unnamed chat", True, "attic:seat:x"),
        ("attic:beta", "beta", None, f"attic:{THREE}"),
    ]
    for chat in rows[:2]:
        asyncio.run(chats.status(chat["id"]))
    assert [c for c in pfm.calls() if "status" in c] == [["chat", "status", f"attic:{ONE}", "--json"], ["chat", "status", TWO, "--json"]]
    assert chats.resolve("unnamed chat 2 in shop", rows, None) == f"machine-one:{TWO}"
    assert [chats.called(r["id"]) for r in rows] == ["unnamed chat in shop", "unnamed chat 2 in shop", "unnamed chat", "beta"]
    assert chats.called(f"gone:{THREE[:-1]}d") == "unnamed chat"
    assert chats.listed_as(f"attic:{ONE}") == "unnamed chat in shop on attic"


def test_pfms_own_words_reach_no_one_with_an_id_and_a_label_on_a_machine_is_taken(pfm, monkeypatch):
    monkeypatch.setattr(chats, "_labels", {})
    pfm(ls={"out": json.dumps({"chats": [new(ONE), new(ONE, machine="machine-one")], "failures": ["den: no chat seat:cc-1 there"]})}, status={"code": 1, "err": f"pfm: chat attic:{ONE} ({ONE}) is gone, try {TWO}"})
    rows, failures = asyncio.run(chats.list())
    with pytest.raises(chats.ChatError) as failed:
        asyncio.run(chats.status(f"attic:{ONE}"))
    assert str(failed.value) == f"pfm: chat unnamed chat in shop (unnamed chat in shop) is gone, try {TWO}"
    assert failures == [{"machine": "den", "error": "no chat seat:cc-1 there"}]
    assert chats.resolve("unnamed chat in shop on attic", rows, None) == f"attic:{ONE}"


@pytest.mark.parametrize(
    "words",
    [
        f'"shop" is dead (engine claude, session {TWO})',
        f'"shop" matches 2 chats in the roster; address by thread id: thread id {TWO} thread id {THREE}',
        f"read chat transcript /tmp/p/{TWO}.jsonl",
        f"read chat transcript /tmp/p/{ONE}.jsonl",  # a listed nameless chat's own: a path stays whole
        f"session:{TWO} is gone",
    ],
)
def test_pfms_words_keep_every_id_but_a_listed_nameless_chats(pfm, words):
    pfm(ls={"out": json.dumps({"chats": [new(ONE)]})}, status={"code": 1, "err": words})
    asyncio.run(chats.list())
    with pytest.raises(chats.ChatError) as failed:
        asyncio.run(chats.status(f"attic:{ONE}"))
    assert str(failed.value) == words


def test_a_shortened_name_holding_on_a_machine_is_matched_whole():
    rows = [row("mac", "port-on-devbox-bugs"), row("devbox", "portal")]
    assert chats.resolve("port on devbox", rows, None) == "mac:port-on-devbox-bugs"


def test_a_label_a_row_without_an_id_holds_is_not_given_again(pfm, monkeypatch):
    rows = listing(monkeypatch, [{"machine": "mac", "name": "", "state": "idle", "dir": "~/projects/shop", "lastPrompt": "old words"}, new(ONE)])
    assert [r["name"] for r in rows] == ["unnamed chat in shop: old words", "unnamed chat 2 in shop"]


def test_a_nameless_chats_number_stays_while_it_is_listed(pfm, monkeypatch):
    names = lambda rows: {r["id"][-1]: r["name"] for r in rows}
    assert names(listing(monkeypatch, [new(ONE), new(TWO)])) == {"a": "unnamed chat in shop", "b": "unnamed chat 2 in shop"}
    assert names(listing(monkeypatch, [new(THREE), new(TWO)])) == {"c": "unnamed chat in shop", "b": "unnamed chat 2 in shop"}
    listing(monkeypatch, [], failures=["attic: unreachable"])
    assert names(listing(monkeypatch, [new(TWO), new(THREE)])) == {"b": "unnamed chat 2 in shop", "c": "unnamed chat in shop"}


@pytest.mark.parametrize(
    "entry, shown",
    [
        (new(ONE, state="unknown", session=""), 0),  # no pane to hold a chat
        (new(ONE, name="(no prompt)", state="unknown", session=""), 0),
        (new(ONE, state="unknown"), 1),
        (new(ONE, state="booting"), 1),
        (new(ONE, state="dead"), 0),
        (new(ONE, state="lost"), 0),
        (new(ONE, state="resumable"), 0),
    ],
)
def test_a_pane_that_holds_no_chat_stays_out(pfm, monkeypatch, entry, shown):
    assert len(listing(monkeypatch, [entry])) == shown


def test_a_name_nothing_carries_is_answered_with_the_three_closest():
    rows = [{"id": f"m:{n}", "machine": "m", "name": n} for n in ("IRONMAN", "BLOG", "trading", "RELEASE")]
    with pytest.raises(chats.NotListed) as said:
        chats.resolve("zzz ironing", rows, None)
    assert str(said.value).split("Closest: ")[1].rstrip(".").split(", ")[0] == "m:IRONMAN"
    assert len(str(said.value).split("Closest: ")[1].split(", ")) == 3


def test_the_transcripts_size_is_its_newest_copys(tmp_path, monkeypatch):
    for age, folder, size in ((1000, "old", 6), (10, "new", 65)):
        path = tmp_path / folder / "p" / "s1.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text("x" * size)
        os.utime(path, (time.time() - age, time.time() - age))
    monkeypatch.setenv("CITADEL_TRANSCRIPTS", f"{tmp_path / 'old'}:{tmp_path / 'new'}")
    assert chats.work({"session_id": "s1"}) == 65
