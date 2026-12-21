import json

import pytest

from citadel.journal import Journal
from citadel.lanes import HANDLE_SECONDS, LaneError, Lanes

T0 = 1766338200.0  # 2025-12-21 17:30:00 UTC


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path, clock):
    return Lanes(tmp_path / "lanes.json", Journal(tmp_path / "journal"), lambda lane: 2 if lane == "main" else 0, clock)


def test_a_fresh_store_holds_the_main_lane_focused_and_unmuted(store):
    assert store.view() == {"lanes": [{"id": "main", "name": "Citadel", "waiting": 0, "memory": 2}], "focused": "main", "muted": False}


def test_lanes_focus_mute_and_waiting_news_come_back_from_the_file_and_each_change_is_journaled(tmp_path, store, clock):
    made = store.add("  Builds   and   tests ")
    clock.now += 1
    second = store.add("Builds and tests")
    store.rename("main", "Home")
    store.wait(made["id"], "alpha answered: done")
    store.focus(made["id"])
    store.mute(True)
    again = Lanes(tmp_path / "lanes.json", store.journal, lambda lane: 0, clock)
    assert (made["id"], second["id"]) == ("l-" + _stamp(T0), "l-" + _stamp(T0 + 1))
    assert again.view() == {
        "lanes": [
            {"id": "main", "name": "Home", "waiting": 0, "memory": 0},
            {"id": made["id"], "name": "Builds and tests", "waiting": 1, "memory": 0},
            {"id": second["id"], "name": "Builds and tests", "waiting": 0, "memory": 0},
        ],
        "focused": made["id"],
        "muted": True,
    }
    assert [(e["focused"], e["muted"], len(e["lanes"])) for e in store.journal.read() if e["kind"] == "lanes"] == [
        (made["id"], False, 2),
        (second["id"], False, 3),
        (second["id"], False, 3),
        (second["id"], False, 3),
        (made["id"], False, 3),
        (made["id"], True, 3),
    ]
    assert (again.take(made["id"]), again.take(made["id"])) == (["alpha answered: done"], [])


def test_two_lanes_added_in_one_second_get_their_own_ids(store):
    assert [store.add("A")["id"], store.add("B")["id"]] == ["l-" + _stamp(T0), "l-" + _stamp(T0) + "-2"]


@pytest.mark.parametrize(
    ("closed", "focused_before", "focused_after", "left"),
    [
        ("b", "b", "a", ["main", "a", "c"]),  # the focused lane: its left neighbour
        ("main", "main", "a", ["a", "b", "c"]),  # the first lane: the new first one
        ("c", "a", "a", ["main", "a", "b"]),  # another lane: focus stays
    ],
)
def test_closing_a_lane_focuses_its_left_neighbour_when_it_was_focused(store, closed, focused_before, focused_after, left):
    ids = {"main": "main"}
    for name in ("a", "b", "c"):
        ids[name] = store.add(name)["id"]
        store.clock.now += 1
    store.focus(ids[focused_before])
    assert store.close(ids[closed]) == ids[focused_after]
    assert [one["name"] for one in store.view()["lanes"]] == [("Citadel" if n == "main" else n) for n in left]


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (lambda s: s.close("main"), "the last tab cannot be closed"),
        (lambda s: s.add(""), "a tab needs a name"),
        (lambda s: s.add("   "), "a tab needs a name"),
        (lambda s: s.add("x" * 41), "a tab's name is at most 40 characters"),
        (lambda s: s.rename("main", "x" * 41), "a tab's name is at most 40 characters"),
    ],
)
def test_a_change_the_store_refuses_says_why_and_changes_nothing(store, change, said):
    with pytest.raises(LaneError) as refused:
        change(store)
    assert (str(refused.value), store.view()["lanes"][0]["name"], len(store.lanes)) == (said, "Citadel", 1)


def test_a_name_of_forty_characters_is_taken(store):
    assert store.add("x" * 40)["name"] == "x" * 40


@pytest.mark.parametrize(
    ("age", "model", "found"),
    [
        (0, "m-1", "h-1"),
        (HANDLE_SECONDS - 1, "m-1", "h-1"),
        (HANDLE_SECONDS, "m-1", None),  # two hours old: the server no longer keeps it
        (0, "m-2", None),  # saved on another model
    ],
)
def test_a_handle_is_trusted_for_two_hours_on_the_model_it_was_saved_on(store, clock, age, model, found):
    store.handle_keep("main", "h-1", "m-1")
    store.handle_keep("main", None, "m-1")  # a session that gave no handle keeps the one saved before
    clock.now += age
    assert store.handle_of("main", model) == found


def test_a_dropped_handle_is_gone(store):
    store.handle_keep("main", "h-1", "m-1")
    store.handle_drop("main")
    assert store.handle_of("main", "m-1") is None


def test_a_torn_file_is_an_error_not_a_fresh_start(tmp_path, clock):
    path = tmp_path / "lanes.json"
    path.write_text('{"lanes": [', encoding="utf-8")
    with pytest.raises(RuntimeError) as torn:
        Lanes(path, Journal(tmp_path / "journal"), clock=clock)
    assert str(torn.value).startswith(f"the lanes cannot be read ({path}): ")


def test_news_for_a_closed_lane_is_dropped_and_its_handle_ignored(store):
    made = store.add("gone")["id"]
    store.close(made)
    store.wait(made, "late news")
    store.handle_keep(made, "h-9", "m-1")
    assert json.loads(store.path.read_text())["lanes"] == [{"id": "main", "name": "Citadel", "handle": None, "handle_t": None, "model": None, "waiting": []}]


def _stamp(t):
    import time

    return time.strftime("%Y%m%d-%H%M%S", time.localtime(t))
