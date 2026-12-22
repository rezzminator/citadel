import pytest

from citadel import events

ROW = events.EXAMPLES["fleet.change"]["row"]


def test_every_kind_has_an_example_that_make_returns_in_contract_order():
    assert events.KINDS, "the contract lists no kinds"
    for kind in events.KINDS:
        example = events.EXAMPLES[kind]
        made = events.make(kind, **dict(reversed(example.items())))
        assert made == {"kind": kind, **example}, kind
        assert list(made) == ["kind", *events.KINDS[kind]], kind


def test_every_field_of_every_kind_is_required():
    for kind, spec in events.KINDS.items():
        for name in spec:
            fields = {k: v for k, v in events.EXAMPLES[kind].items() if k != name}
            with pytest.raises(events.ContractError) as caught:
                events.make(kind, **fields)
            assert str(caught.value) == f"{kind}: missing ['{name}']"


@pytest.mark.parametrize(
    "kind, fields, message",
    [
        ("deed.launch", {}, "unknown event kind 'deed.launch'"),
        (
            "call.end",
            {"call": "c-1", "reason": "hangup", "mood": "fine"},
            "call.end: not in the contract ['mood']",
        ),
        ("user.speaking", {"call": "c-1", "on": 1}, "user.speaking.on: int is not bool"),
        ("interrupt", {"call": "c-1", "turn": True}, "interrupt.turn: bool is not int"),
        ("call.end", {"call": None, "reason": "x"}, "call.end.call: NoneType is not str"),
        ("point", {"chat": 7}, "point.chat: int is not str or NoneType"),
        (
            "call.start",
            {"call": "c-1", "lane": "main", "adapter": "a", "mode": "video", "model": "m", "voice": "v", "context": 4000, "trigger": 3200},
            "call.start.mode: 'video' is not one of ['audio', 'text']",
        ),
        (
            "fleet.change",
            {"chat": "mac:alpha", "row": {**ROW, "work": "big"}, "changed": []},
            "fleet row.work: str is not int or NoneType",
        ),
        (
            "fleet.snapshot",
            {"chats": [ROW, {"id": "mac:alpha"}], "failures": []},
            "fleet row: missing ['dir', 'engine', 'last_prompt', 'machine', 'model', 'name', 'project', "
            "'since', 'state', 'work']",
        ),
    ],
)
def test_make_refuses_what_breaks_the_contract(kind, fields, message):
    with pytest.raises(events.ContractError) as caught:
        events.make(kind, **fields)
    assert str(caught.value) == message


def test_a_chat_that_left_the_fleet_is_a_change_with_no_row():
    assert events.make("fleet.change", chat="mac:alpha", row=None, changed=[]) == {
        "kind": "fleet.change",
        "chat": "mac:alpha",
        "row": None,
        "changed": [],
    }


@pytest.mark.parametrize(
    "kind, changes, text",
    [
        ("user.words", {"final": True}, "which chats"),
        ("user.words", {"final": False}, None),
        ("user.typed", {}, "read alpha"),
        ("voice.words", {}, "Two are"),
        ("deed.start", {}, 'chat_read {"chat": "alpha", "what": "last"}'),
        ("deed.end", {}, "The export is split by month."),
        ("deed.end", {"full": "the uncut answer"}, "the uncut answer"),
        ("chat.answered", {}, "The export is split by month."),
        ("memory.order", {}, "Answer in one or two short sentences."),
        ("memory.order", {"op": "remove", "text": None}, None),
        ("memory.write", {}, None),  # recall reads the memory itself, as it stands
        ("memory.frontier", {}, "Export by month: Split the export by month."),
        ("memory.frontier", {"op": "remove", "title": None, "text": None}, None),
        ("chat.halted", {}, "By month or by week?"),
        ("news", {}, "News: alpha waits on him: By month or by week?"),
        ("chat.told", {}, "The deploy needs your go."),
        ("usage", {}, None),
        ("fleet.fault", {}, None),
    ],
)
def test_text_of_is_the_words_recall_searches(kind, changes, text):
    event = events.make(kind, **{**events.EXAMPLES[kind], **changes})
    assert events.text_of(event) == text


def test_a_note_in_a_journal_from_before_the_memories_is_still_found():
    assert events.text_of({"kind": "memory.note", "op": "add", "n": 2, "chat": None, "text": "Ask about dates."}) == "Ask about dates."
