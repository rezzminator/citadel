import time

import pytest

from citadel.journal import Journal

T0 = 1766300000.0
DAY = 86400


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def day(t):
    return time.strftime("%Y-%m-%d", time.localtime(t))


def seqs(found):
    return [event["seq"] for event in found]


def test_seq_continues_across_a_reopen_and_a_day_change(tmp_path):
    clock = Clock(T0)
    journal = Journal(tmp_path, clock=clock)
    assert journal.last_seq == 0
    first = journal.append("engine.start", version="0.1.0", pid=1, port=4711)
    assert first == {
        "seq": 1,
        "t": T0,
        "kind": "engine.start",
        "version": "0.1.0",
        "pid": 1,
        "port": 4711,
    }

    clock.t = T0 + DAY
    reopened = Journal(tmp_path, clock=clock)
    assert reopened.last_seq == 1
    assert reopened.append("engine.stop", reason="stop")["seq"] == 2
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        f"{day(T0)}.jsonl",
        f"{day(T0 + DAY)}.jsonl",
    ]

    clock.t = T0 + 2 * DAY
    (tmp_path / f"{day(clock.t)}.jsonl").write_text("")  # created, then a crash before any event
    after_crash = Journal(tmp_path, clock=clock)
    assert after_crash.last_seq == 2
    assert after_crash.append("point", chat=None)["seq"] == 3
    assert seqs(Journal(tmp_path).read()) == [1, 2, 3]


def test_an_append_inside_a_subscriber_is_delivered_after_the_event_in_hand(tmp_path):
    journal = Journal(tmp_path, clock=Clock(T0))
    first_seen, last_seen = [], []

    def follows_up(event):
        first_seen.append(event["seq"])
        if event["kind"] == "point":
            journal.append("error", where="test", text="follow-up")

    def fails(event):
        raise RuntimeError("boom")

    journal.subscribe(follows_up)
    journal.subscribe(fails)
    stop = journal.subscribe(lambda event: last_seen.append(event["seq"]))

    journal.append("point", chat=None)
    assert first_seen == [1, 2]
    assert last_seen == [1, 2]

    stop()
    journal.append("point", chat="mac:alpha")
    assert first_seen == [1, 2, 3, 4]
    assert last_seen == [1, 2]


def test_read_is_since_exclusive_until_inclusive_across_files(tmp_path):
    clock = Clock(T0)
    journal = Journal(tmp_path, clock=clock)
    for n in range(1, 7):
        if n == 4:
            clock.t = T0 + DAY  # events 4 to 6 land in the second file
        journal.append("point", chat=f"mac:c{n}")

    assert seqs(journal.read()) == [1, 2, 3, 4, 5, 6]
    assert seqs(journal.read(since=2)) == [3, 4, 5, 6]
    assert seqs(journal.read(since=3)) == [4, 5, 6]
    assert seqs(journal.read(since=4)) == [5, 6]
    assert seqs(journal.read(since=2, until=4)) == [3, 4]
    assert seqs(journal.read(since=6)) == []


def test_calls_lists_each_call_and_call_slices_its_events(tmp_path):
    journal = Journal(tmp_path, clock=Clock(T0))
    journal.append("point", chat=None)  # 1
    journal.append("call.start", call="c-1", lane="main", mode="text", adapter="a", model="m", voice="v", context=4000, trigger=3200)  # 2
    journal.append("user.typed", call="c-1", turn=1, text="read alpha")  # 3
    journal.append("user.words", call="c-1", turn=2, text="and", add="and", final=False)  # 4
    journal.append(
        "deed.start", call="c-1", deed=1, tool="chat_read", args={"chat": "alpha"}, chat="mac:alpha"
    )  # 5
    journal.append("fleet.fault", machine="machine-two", error="timed out")  # 6
    journal.append("call.end", call="c-1", reason="hangup")  # 7
    journal.append("call.start", call="c-2", lane="l-20261221-120000", mode="audio", adapter="a", model="m", voice="v", context=4000, trigger=3200)  # 8
    journal.append("user.words", call="c-2", turn=1, text="hello", add="hello", final=True)  # 9

    first = {
        "call": "c-1",
        "lane": "main",
        "start": T0,
        "end": T0,
        "reason": "hangup",
        "mode": "text",
        "turns": 1,
        "deeds": 1,
        "first_seq": 2,
        "last_seq": 7,
    }
    second = {
        "call": "c-2",
        "lane": "l-20261221-120000",
        "start": T0,
        "end": None,
        "reason": None,
        "mode": "audio",
        "turns": 1,
        "deeds": 0,
        "first_seq": 8,
        "last_seq": None,
    }
    assert journal.calls() == [second, first]
    assert seqs(journal.call("c-1")) == [2, 3, 4, 5, 6, 7]
    assert seqs(journal.call("c-2")) == [8, 9]

    journal.append(
        "deed.end",
        call="c-1",
        deed=1,
        tool="chat_read",
        ok=True,
        seconds=9.0,
        result="late",
        full=None,
        error=None,
    )  # 10: a slow deed of the first call ends inside the second
    assert seqs(journal.call("c-2")) == [8, 9]
    journal.append("call.end", call="c-2", reason="hangup")  # 11
    assert seqs(journal.call("c-2")) == [8, 9, 11]
    assert journal.calls() == [{**second, "end": T0, "reason": "hangup", "last_seq": 11}, first]
    with pytest.raises(KeyError) as caught:
        list(journal.call("c-9"))
    assert caught.value.args == ("no call 'c-9' in the journal",)


def test_search_ranks_by_words_found_then_newest_and_reads_a_turn_once(tmp_path):
    journal = Journal(tmp_path, clock=Clock(T0))
    journal.append("user.typed", call="c-1", turn=1, text="split the export by month")  # 1
    journal.append("voice.words", call="c-1", turn=2, text="The export", add="The export")  # 2
    journal.append(
        "voice.words", call="c-1", turn=2, text="The export is split", add=" is split"
    )  # 3
    journal.append(
        "user.words", call="c-1", turn=3, text="export", add="export", final=False
    )  # 4
    journal.append("chat.told", sender="alpha", text="the deploy needs your go")  # 5
    journal.append(
        "deed.end",
        call="c-1",
        deed=1,
        tool="chat_read",
        ok=True,
        seconds=0.5,
        result="cut",
        full="the whole export answer by month",
        error=None,
    )  # 6
    journal.append("chat.told", sender="beta", text="x" * 200 + " needle " + "y" * 600)  # 7

    hits = journal.search("Export month")
    assert [(hit["seq"], hit["kind"]) for hit in hits] == [
        (6, "deed.end"),
        (1, "user.typed"),
        (3, "voice.words"),
    ]
    assert hits[0] == {
        "seq": 6,
        "t": T0,
        "kind": "deed.end",
        "call": "c-1",
        "text": "the whole export answer by month",
    }
    assert seqs(journal.search("export", limit=1)) == [6]
    assert journal.search("needle")[0]["text"] == "x" * 79 + " needle " + "y" * 313
    assert journal.search("needle")[0]["call"] is None
    assert journal.search("zebra") == []
    assert journal.search(" ") == []


def test_a_torn_line_costs_only_itself_and_a_redacted_word_never_reaches_the_file(tmp_path):
    journal = Journal(
        tmp_path, clock=Clock(T0), redact=lambda line: line.replace("s3cret", "[key]")
    )
    seen = []
    journal.subscribe(seen.append)
    event = journal.append("error", where="voice", text="rejected key s3cret")
    assert event["text"] == "rejected key [key]"
    assert seen == [event]

    path = tmp_path / f"{day(T0)}.jsonl"
    assert path.read_text().count("[key]") == 1
    assert "s3cret" not in path.read_text()

    with open(path, "a") as file:
        file.write('{"seq": 2, "t"')  # a crash mid-write
    reopened = Journal(tmp_path, clock=Clock(T0))
    assert reopened.last_seq == 1
    assert reopened.append("point", chat=None)["seq"] == 2
    assert seqs(reopened.read()) == [1, 2]
