import os

import pytest

from citadel import key, memories
from citadel.journal import Journal
from citadel.memories import HEADING, INDEX_CAP, Memories, secret


@pytest.fixture
def journal(tmp_path):
    return Journal(tmp_path / "journal")


@pytest.fixture
def store(journal, tmp_path):
    return Memories(journal, tmp_path / "memories")


@pytest.fixture
def clock(monkeypatch):
    """The store's clock: each reading is a minute after the last."""
    minutes = iter(range(60))
    monkeypatch.setattr(memories, "_now", lambda: f"2025-12-21T07:{next(minutes):02}:00+00:00")


def names(store):
    return [one.name for one in store.all()[0]]


def test_a_memory_is_a_markdown_file_with_a_header_and_its_text(store, clock, tmp_path):
    store.write("Demo day", "The demo is on Friday.", "On Friday at ten.\n\n---\nTwo guests.", "alpha")
    path = tmp_path / "memories" / "demo-day.md"
    assert path.read_text() == (
        "---\nname: Demo day\nline: The demo is on Friday.\nabout: alpha\nwritten: 2025-12-21T07:00:00+00:00\n"
        "changed: 2025-12-21T07:00:00+00:00\nopened: \n---\n\nOn Friday at ten.\n\n---\nTwo guests.\n"
    )
    assert path.stat().st_mode & 0o777 == 0o600
    assert store.get("DEMO, day").text == "On Friday at ten.\n\n---\nTwo guests."


def test_writing_a_name_again_replaces_it_keeps_its_first_date_and_chat_and_sets_the_old_text_aside(store, clock, journal, tmp_path):
    store.write("Demo day", "The demo is on Friday.", "At ten.", "alpha")
    kept = store.write("demo day", "The demo is on Monday.", "At nine.")
    assert (names(store), kept.line, kept.text, kept.about, kept.head["written"][14:16], kept.head["changed"][14:16]) == (
        ["Demo day"], "The demo is on Monday.", "At nine.", "alpha", "00", "01",
    )
    assert "At ten." in (tmp_path / "memories" / "replaced" / "demo-day.md").read_text()
    store.write("Demo day", "The demo is on Monday.", "At nine.")  # said twice, written once
    assert [(e["name"], e["line"], e["about"], e["by"]) for e in journal.read()] == [
        ("Demo day", "The demo is on Friday.", "alpha", "voice"),
        ("Demo day", "The demo is on Monday.", "alpha", "voice"),
    ]


def test_a_file_he_edited_is_taken_as_it_stands_and_a_broken_one_is_named_and_never_written_over(store, clock, tmp_path):
    folder = tmp_path / "memories"
    folder.mkdir()
    (folder / "his-dog.md").write_text("\ufeff---\r\nline: His dog is called Bruno: a beagle.\r\nmood: good\r\n---\r\nBruno is nine.\r\n", newline="")
    (folder / "demo-day.md").write_text("The demo is on Friday.")
    (folder / "no-line.md").write_text("---\nname: No line\n---\n")
    (folder / "bytes.md").write_bytes(b"\xff\xfe\x00")
    kept, broken = store.all()
    assert [(one.name, one.line, one.text) for one in kept] == [("his dog", "His dog is called Bruno: a beagle.", "Bruno is nine.")]
    assert [file for file, _ in broken] == ["bytes.md", "demo-day.md", "no-line.md"]
    assert [why for _, why in broken[1:]] == ["it has no header between --- lines", "its header holds no line"]
    assert store.open("his dog").head["mood"] == "good"
    assert "mood: good\n" in (folder / "his-dog.md").read_text()
    store.write("Demo day", "The demo is on Monday.")
    assert ((folder / "demo-day.md").read_text(), store.get("demo day").path.name) == ("The demo is on Friday.", "demo-day-2.md")
    assert store.index()[-1] == "(Memory files that cannot be read, tell him when he asks about them: bytes.md, demo-day.md, no-line.md)"


@pytest.mark.parametrize(
    ("name", "line", "text", "why"),
    [
        ("Demo", "x", "", "Not written: a memory's name is 2 to 5 words."),
        ("one two three four five", "x", "", None),
        ("one two three four five six", "x", "", "Not written: a memory's name is 2 to 5 words."),
        ("../../ledger json", "x", "", None),
        ("Demo day", " ", "", "Not written: a memory needs its one line."),
        ("Demo day", "x", "y" * 4000, None),
        ("Demo day", "x", "y" * 4001, "Not written: the text has 4001 characters; a memory holds at most 4000."),
    ],
)
def test_a_memory_outside_its_bounds_is_refused_with_the_reason(store, journal, tmp_path, name, line, text, why):
    if why is None:
        assert store.write(name, line, text).path.parent == tmp_path / "memories"
        return
    with pytest.raises(ValueError) as caught:
        store.write(name, line, text)
    assert (str(caught.value), names(store), list(journal.read())) == (why, [], [])


@pytest.mark.parametrize(("length", "shown"), [(120, 120), (121, 120)])
def test_a_line_over_120_characters_is_cut_and_stands_whole_in_the_text(store, length, shown):
    line = "word " * 23 + "x" * (length - 115)
    kept = store.write("Long line", line, "The rest.")
    assert (len(kept.line) <= shown, kept.line.endswith("…"), kept.text) == (True, length > 120, f"{line}\n\nThe rest." if length > 120 else "The rest.")


@pytest.mark.parametrize(
    ("text", "refused"),
    [
        ("The wifi password is bluehorse", True),
        ("Password for the router: bluehorse", True),
        ("His PIN is 4821", True),
        ("The API key is k3-99-ab", True),
        ("Use sk-proj-abcdef1234567890", True),
        ("Token ghp_abcdefghijklmnop1234", True),
        ("-----BEGIN OPENSSH PRIVATE KEY-----", True),
        ("Login with Zk3vQ9xLm2Tr8WbN5yHc1PdA", True),
        ("0123456789abcdef0123456789abcdef", True),
        ("The key loaded here is loaded-key-value", True),
        ("The password is kept in the vault", False),
        ("The password reset page is slow", False),
        ("The token limit is 65,000 a minute", False),
        ("He fixed it in commit 0123456789abcdef0123456789abcdef01234567", False),
        ("The secret of a good demo is a short one", False),
    ],
)
def test_a_text_that_looks_like_a_secret_is_refused(store, monkeypatch, text, refused):
    monkeypatch.setattr(key, "_values", {"loaded-key-value"})
    assert secret(text) is refused
    if refused:
        with pytest.raises(ValueError, match="looks like it holds a password, key or token"):
            store.write("Some thing", "A harmless line.", text)
        assert names(store) == []


def test_open_takes_the_nearest_name_else_the_only_holder_else_lists_those_that_hold_the_words(store, clock):
    store.write("Demo day", "The demo is on Friday.", "Bring the red cable.")
    store.write("Demo guests", "Two guests come.", "Ada and Bo.")
    store.write("Coffee order", "He drinks it black.")
    opened = {words: found.name if not isinstance(found := store.open(words), list) else [one.name for one in found] for words in (
        "demo day", "Demo-Day!", "guests", "cofee order", "who brings the red cable", "demo", "zebra", "")}
    assert opened == {
        "demo day": "Demo day", "Demo-Day!": "Demo day", "guests": "Demo guests", "cofee order": "Coffee order",
        "who brings the red cable": "Demo day", "demo": ["Demo day", "Demo guests"], "zebra": [], "": [],
    }


def test_the_index_holds_the_newest_use_first(store, clock):
    assert store.index() == []
    store.write("Demo day", "The demo is on Friday.", about="alpha")
    store.write("Coffee order", "He drinks it black.")
    assert store.index() == [HEADING, "- Coffee order: He drinks it black.", "- Demo day (alpha): The demo is on Friday."]
    store.open("demo day")
    assert store.index()[1] == "- Demo day (alpha): The demo is on Friday."


def test_an_index_over_its_cap_names_how_many_are_left_out(store):
    for n in range(40):
        store.write(f"Memory number {n}", "x" * 120)
    lines = store.index()
    assert len("\n".join(lines)) <= INDEX_CAP
    assert lines[-1] == f"({40 - (len(lines) - 2)} more: memory_open with words finds them)"
    assert len(lines) - 2 > 25


def test_a_forgotten_memory_is_set_aside_and_known_as_forgotten_until_written_again(store, clock, tmp_path):
    store.write("Demo day", "The demo is on Friday.")
    store.write("Coffee order", "He drinks it black.")
    with pytest.raises(KeyError):
        store.forget("zebra stripes")
    store.forget("Demo day")
    assert (names(store), [one.name for one in store.forgotten()]) == (["Coffee order"], ["Demo day"])
    assert (tmp_path / "memories" / "forgotten" / "demo-day.md").exists()
    store.write("Demo day", "The demo is on Monday.")
    assert store.forgotten() == []


@pytest.mark.parametrize(("moment", "changed"), [(1766300400.0, True), (1766300402.0, False)])  # 07:00:00 is 1766300400
def test_changed_since_sees_a_write_from_that_moment_on(store, clock, moment, changed):
    store.write("Demo day", "The demo is on Friday.")
    assert store.changed_since(moment) is changed


def test_changed_since_sees_a_memory_forgotten(store, clock, tmp_path):
    store.write("Demo day", "The demo is on Friday.")
    store.forget("Demo day")
    aside = tmp_path / "memories" / "forgotten" / "demo-day.md"
    os.utime(aside, (5000, 5000))
    assert (store.changed_since(4000), store.changed_since(6000)) == (True, False)
