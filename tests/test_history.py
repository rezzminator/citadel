from citadel.history import DAYS, History
from citadel.journal import Journal

T0 = 1766300000.0


def row(name, state, since=None, **more):
    return {"id": f"here:{name}", "machine": "here", "name": name, "state": state, "dir": "~/x", "project": "atlas", "engine": "cc", "model": "m", "last_prompt": None, "since": since, "work": None, **more}


class Story:
    """A journal told in seconds after T0."""

    def __init__(self, tmp_path):
        self.t = T0
        self.journal = Journal(tmp_path, clock=lambda: self.t)

    def at(self, t, kind, **fields):
        self.t = T0 + t
        self.journal.append(kind, **fields)

    def change(self, t, chat, state, since=None, **more):
        made = row(chat, state, since if since is None else T0 + since, **more)
        self.at(t, "fleet.change", chat=made["id"], row=made, changed=["state"])


def told(view, chat):
    return [[t0 - T0, None if t1 is None else t1 - T0, state, whole] for t0, t1, state, whole in view["chats"][f"here:{chat}"]["stretches"]]


def test_the_stretches_follow_the_fleet_through_turns_gaps_and_new_names(tmp_path):
    story = Story(tmp_path)
    story.at(0, "engine.start", version="0", pid=1, port=1)
    story.at(1, "fleet.snapshot", chats=[row("map", "idle", T0 - 500, seen=True), row("ink", "working"), row("old", "dead")], failures=[])
    story.change(10, "map", "working", 10)
    story.change(40, "map", "working", 35)  # a second turn followed the first before anyone saw it rest
    story.change(60, "map", "idle", 60, seen=False)
    story.change(70, "map", "idle", 60, seen=True)
    story.change(80, "ink", "blocked", 80)
    history = History(story.journal)
    history.view()
    story.at(90, "chat.answered", chat="here:map", head="h" * 300, chars=300, seconds=25.0, watched=False)
    story.at(95, "deed.start", call="c", deed=1, tool="chat_send", args={"prompt": "go on"}, chat="here:ink")
    story.at(100, "engine.stop", reason="stop")
    story.at(200, "engine.start", version="0", pid=2, port=1)
    story.at(201, "fleet.snapshot", chats=[row("map", "idle", T0 + 60, seen=True), row("ink", "working", T0 + 150)], failures=[])
    story.at(210, "chat.renamed", chat="here:ink", now="here:proof")
    story.at(220, "engine.start", version="0", pid=3, port=1)  # the second engine was killed
    story.at(221, "fleet.change", chat="here:map", row=None, changed=["gone"])

    view = history.view()

    assert told(view, "map") == [[-500, 10, "idle", True], [10, 35, "working", True], [35, 60, "working", True], [60, 70, "unseen", True], [70, 210, "idle", False]]
    assert told(view, "proof") == [[1, 80, "working", False], [80, 100, "blocked", False], [150, 210, "working", False]]
    assert told(view, "old") == [[1, 100, "dead", False]]
    assert {chat: (kept["name"], kept["project"], kept["machine"]) for chat, kept in view["chats"].items()} == {
        "here:map": ("map", "atlas", "here"),
        "here:proof": ("proof", "atlas", "here"),
        "here:old": ("old", "atlas", "here"),
    }
    assert view["gaps"] == [[T0 + 100, T0 + 200], [T0 + 210, T0 + 220]]
    assert view["answers"] == [[T0 + 90, "here:map", "h" * 200]]
    assert view["orders"] == [[T0 + 95, "here:proof", "go on"]]
    assert (view["from"], view["seq"]) == (T0, story.journal.last_seq)
    assert history.view() == view == History(story.journal).view()


def test_it_reads_the_last_days_only(tmp_path):
    story = Story(tmp_path)
    for day in range(DAYS + 1):
        story.at(day * 86400, "engine.start", version="0", pid=day, port=1)
    assert History(story.journal).view()["from"] == T0 + 86400


def test_a_beginning_told_later_corrects_the_stretch(tmp_path):
    story = Story(tmp_path)
    story.at(0, "engine.start", version="0", pid=1, port=1)
    story.change(10, "map", "working", 10)
    story.change(20, "ink", "idle", 20)
    story.at(100, "engine.stop", reason="stop")
    story.at(200, "engine.start", version="0", pid=2, port=1)
    for chat in ("map", "ink", "new"):  # a listing knows the state, not since when
        story.change(201, chat, "working")
    story.change(204, "map", "working", 10)
    story.change(204, "ink", "working", 150)

    view = History(story.journal).view()

    assert told(view, "map") == [[10, None, "working", True]]
    assert told(view, "ink") == [[20, 100, "idle", False], [150, None, "working", True]]
    assert told(view, "new") == [[201, None, "working", False]]


def test_a_chat_renamed_onto_a_listed_one_leaves_that_one_running(tmp_path):
    story = Story(tmp_path)
    story.change(10, "map", "working", 10)
    story.at(20, "chat.answered", chat="here:map", head="done", chars=4, seconds=1.0, watched=False)
    story.change(30, "map", "dead", 30)
    story.change(25, "proof", "working", 25)
    story.at(40, "chat.renamed", chat="here:map", now="here:proof")
    story.change(60, "proof", "idle", 60, seen=True)

    view = History(story.journal).view()

    assert list(view["chats"]) == ["here:proof"]
    assert told(view, "proof") == [[10, 30, "working", True], [30, 40, "dead", False], [25, 60, "working", True], [60, None, "idle", True]]
    assert view["answers"] == [[T0 + 20, "here:proof", "done"]]


def test_a_running_chat_renamed_to_a_name_used_before_goes_on(tmp_path):
    story = Story(tmp_path)
    story.change(10, "proof", "idle", 10, seen=True)
    story.at(20, "fleet.change", chat="here:proof", row=None, changed=["gone"])
    story.change(50, "map", "working", 50)
    story.at(60, "chat.renamed", chat="here:map", now="here:proof")

    assert told(History(story.journal).view(), "proof") == [[10, 20, "idle", False], [50, None, "working", True]]
