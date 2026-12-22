import time

import pytest

from citadel.journal import Journal
from citadel.quota import Quota, words

T0 = 1766338200.0  # 2025-12-21 17:30:00 UTC
REFUSED = "429 over the fake tokens limit, retry in 12s"


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


@pytest.fixture
def journal(tmp_path):
    clock = Clock()
    found = Journal(tmp_path / "journal", clock=clock)
    found.clock = clock
    return found


def start(journal, call="c-1", model="fake-1"):
    journal.append("call.start", call=call, lane="main", adapter="fake", mode="text", model=model, voice="Alto", context=4000, trigger=3200)


def spend(journal, tokens, call="c-1", at=None):
    if at is not None:
        journal.clock.now = at
    journal.append("usage", call=call, prompt=tokens - 40, completion=40, reasoning=None, audio_in=None, audio_out=None, window=tokens - 40, tokens=tokens)


def meters(view):
    return {m["limit"]: m for m in view["meters"]}


@pytest.mark.parametrize(("after", "used"), [(59, 1240), (60, 0), (61, 0)])
def test_a_turn_counts_against_the_window_until_the_window_has_passed(journal, adapter_fake, after, used):
    quota = Quota(journal, adapter_fake, "fake-1")
    start(journal)
    spend(journal, 1240)
    assert meters(quota.view(T0 + after))["tokens-minute"]["used"] == used


def test_the_view_live_and_the_view_replayed_from_the_journal_agree(journal, adapter_fake):
    live = Quota(journal, adapter_fake, "fake-1")
    start(journal)
    journal.append("session.state", call="c-1", state="ready", detail=None)
    spend(journal, 1240)
    spend(journal, 1240, at=T0 + 10)
    view = live.view(T0 + 20)
    assert view == {
        "adapter": "fake",
        "provider": "Fakery",
        "model": "fake-1",
        "meters": [
            {
                "limit": "tokens-minute",
                "label": "tokens a minute",
                "counts": "tokens",
                "seconds": 60,
                "published": 5000,
                "line": 5000,
                "basis": "published",
                "basis_t": None, "highest": None, "highest_t": None,
                "used": 2480,
                "steps": [[T0 + 60, 1240], [T0 + 70, 0]],
                "hold": None,
                "source": "the test's own numbers",
            },
            {
                "limit": "sessions-day",
                "label": "sessions a day",
                "counts": "sessions",
                "seconds": 86400,
                "published": 3,
                "line": 3,
                "basis": "published",
                "basis_t": None, "highest": None, "highest_t": None,
                "used": 1,
                "steps": [[T0 + 86400, 0]],
                "hold": None,
                "source": "the test's own numbers",
            },
        ],
    }
    written = [[m["used"] for m in e["meters"]] for e in journal.read() if e["kind"] == "quota"]
    assert written == [[0, 0], [0, 1], [1240, 1], [2480, 1]]
    assert Quota(journal, adapter_fake, "fake-1").view(T0 + 20) == view


def test_the_line_rises_when_the_provider_serves_past_it_and_settles_where_it_refuses(journal, adapter_fake):
    quota = Quota(journal, adapter_fake, "fake-1")
    start(journal)
    spend(journal, 3000)
    spend(journal, 3000, at=T0 + 10)
    passed = meters(quota.view(T0 + 11))["tokens-minute"]
    assert (passed["line"], passed["basis"], passed["highest"], passed["highest_t"]) == (5000, "published", 6000, T0 + 10)
    journal.clock.now = T0 + 65  # the turn at T0 has left the window: 3,000 still count
    journal.append("error", where="voice", text=REFUSED)
    refused = meters(quota.view(T0 + 66))["tokens-minute"]
    assert (refused["line"], refused["basis"], refused["basis_t"], refused["hold"]) == (3000, "refused", T0 + 65, T0 + 77)
    assert meters(quota.view(T0 + 78))["tokens-minute"]["hold"] is None


@pytest.mark.parametrize(
    ("text", "call_open", "tokens", "sessions"),
    [
        (REFUSED, True, (1240, "refused"), (3, "published")),  # names its limit
        ("429 over the fake quota", True, (5000, "published"), (1, "refused")),  # names none: the fullest meter, 1 of 3
        ("the socket closed", True, (5000, "published"), (3, "published")),  # no refusal
        (REFUSED, False, (5000, "published"), (3, "published")),  # no call open: nothing ran into the limit
    ],
)
def test_a_refusal_lands_on_the_limit_it_names_else_on_the_fullest_meter(journal, adapter_fake, text, call_open, tokens, sessions):
    quota = Quota(journal, adapter_fake, "fake-1")
    start(journal)
    journal.append("session.state", call="c-1", state="ready", detail=None)
    spend(journal, 1240)
    if not call_open:
        journal.append("call.end", call="c-1", reason="hangup")
    journal.append("error", where="voice", text=text)
    got = meters(quota.view(T0 + 1))
    assert ((got["tokens-minute"]["line"], got["tokens-minute"]["basis"]), (got["sessions-day"]["line"], got["sessions-day"]["basis"])) == (
        tokens,
        sessions,
    )


def test_each_model_keeps_its_own_meters_and_the_view_follows_the_model_in_use(journal, adapter_fake):
    journal.clock.now = now = time.time()  # use() writes its view at the wall clock
    quota = Quota(journal, adapter_fake, "fake-1")
    start(journal, "c-1", "fake-1")
    spend(journal, 1240, "c-1")
    journal.append("call.end", call="c-1", reason="hangup")
    start(journal, "c-2", "fake-2")
    spend(journal, 900, "c-2")
    spend(journal, 900, "c-2")
    one = quota.view(now + 1)
    assert (one["model"], [(m["limit"], m["used"]) for m in one["meters"]]) == ("fake-1", [("tokens-minute", 1240), ("sessions-day", 0)])
    quota.use(adapter_fake, "fake-2")
    two = quota.view(now + 1)
    assert (two["model"], [(m["limit"], m["used"]) for m in two["meters"]]) == ("fake-2", [("turns-hour", 2)])
    last = [e for e in journal.read() if e["kind"] == "quota"][-1]
    assert (last["model"], last["meters"][0]["used"]) == ("fake-2", 2)


def test_a_call_on_an_adapter_this_install_lacks_counts_against_nothing(journal, adapter_fake):
    quota = Quota(journal, adapter_fake, "fake-1")
    journal.append("call.start", call="c-1", lane="main", adapter="gone", mode="text", model="m", voice="v", context=4000, trigger=3200)
    spend(journal, 1240)
    assert [m["used"] for m in quota.view(T0 + 1)["meters"]] == [0, 0]
    assert [e["meters"] for e in journal.read() if e["kind"] == "quota" and e["adapter"] == "gone"] == [[], []]


@pytest.fixture
def utc(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def meter(**changed):
    return {
        "limit": "tokens-minute",
        "label": "tokens a minute",
        "counts": "tokens",
        "seconds": 60,
        "published": 5000,
        "line": 5000,
        "basis": "published",
        "basis_t": None, "highest": None, "highest_t": None,
        "used": 1240,
        "steps": [[T0 + 60, 0]],
        "hold": None,
        "source": "the test's own numbers",
    } | changed


@pytest.mark.parametrize(
    ("view", "now", "said"),
    [
        (None, T0, "No limits are known."),
        ({"provider": "Fakery", "meters": []}, T0, "No limits are known for this model."),
        (
            {"provider": "Fakery", "meters": [meter()]},
            T0 + 20,
            "Tokens a minute: 1,240 used, 3,760 left of 5,000. Fakery publishes 5,000. All of it comes back in 40 s.",
        ),
        (
            {"provider": "Fakery", "meters": [meter(used=2480, highest=6000, highest_t=T0 + 10, steps=[[T0 + 60, 1240], [T0 + 70, 0]], hold=T0 + 77)]},
            T0 + 20,
            "Tokens a minute: 2,480 used, 2,520 left of 5,000. Fakery publishes 5,000. The most that ever passed is 6,000, at 17:30: not a limit. "
            "Fakery said to wait until 17:31, 57 s from now. The next 1,240 tokens come back in 40 s; all of it in 50 s.",
        ),
        (  # the view was made before its first step came back: that step counts as back
            {"provider": "Fakery", "meters": [meter(used=2480, line=2480, basis="refused", basis_t=T0 + 65, steps=[[T0 + 60, 1240], [T0 + 70, 0]])]},
            T0 + 65,
            "Tokens a minute: 1,240 used, 1,240 left of 2,480. Fakery publishes 5,000, and refused at 2,480 at 17:31. "
            "All of it comes back in 5 s.",
        ),
        (
            {"provider": "Fakery", "meters": [meter(), meter(limit="sessions-day", label="sessions a day", counts="sessions", published=3, line=3, used=0, steps=[])]},
            T0 + 20,
            "Tokens a minute: 1,240 used, 3,760 left of 5,000. Fakery publishes 5,000. All of it comes back in 40 s.\n"
            "Sessions a day: 0 used, 3 left of 3. Fakery publishes 3.",
        ),
        (
            {"provider": "Fakery", "meters": [meter(limit="sessions-day", label="sessions a day", counts="sessions", seconds=86400, published=3, line=3, used=2, steps=[[T0 + 60, 1], [T0 + 70, 0]])]},
            T0 + 20,
            "Sessions a day: 2 used, 1 left of 3. Fakery publishes 3. The next 1 session comes back in 40 s; all of it in 50 s.",
        ),
    ],
)
def test_words_say_each_meter_in_sentences_the_voice_can_speak(utc, view, now, said):
    assert words(view, now) == said
