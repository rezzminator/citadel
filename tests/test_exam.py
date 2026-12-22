"""The voice exam's command line: what it refuses before and between its sentences. No voice model is asked."""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import exam
from citadel import voice

SCRIPT = Path(exam.__file__)
STARTED, ENDED = '{"kind": "call.start"}\n', '{"kind": "call.end"}\n'


@pytest.mark.parametrize(
    ("argv", "code", "error"),
    [
        (["--respct", "journal"], 2, "exam.py: error: unrecognized arguments: --respct"),
        (["no", "such", "sentence"], 1, "no sentence holds 'no such sentence': nothing was asked"),
    ],
)
def test_an_exam_that_would_ask_nothing_says_so(tmp_path, monkeypatch, argv, code, error):
    (tmp_path / "key").write_text("invented")
    monkeypatch.setenv("CITADEL_KEY_FILE", str(tmp_path / "key"))
    monkeypatch.setenv("CITADEL_STATE", str(tmp_path / "state"))
    done = subprocess.run([sys.executable, str(SCRIPT), *argv], capture_output=True, text=True, timeout=60)
    assert (done.returncode, (done.stderr.splitlines() or [""])[-1]) == (code, error)


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    """The exam's engine and voice replaced: `said` is what reached the voice, `closed` how its call ended; saying a
    sentence opens the owner's call in `journal`."""
    seen = SimpleNamespace(said=[], closed=[], journal=tmp_path / "journal")
    seen.journal.mkdir()

    class Engine:
        def __init__(self, folder, port, chats):
            async def refresh():
                pass

            self.memories = SimpleNamespace(write=lambda *a: None)
            self.fleet = SimpleNamespace(refresh=refresh)
            self.journal = SimpleNamespace(read=lambda: [])
            self.call = None

        async def text_call(self):
            async def say(text):
                seen.said.append(text)
                (seen.journal / "1.jsonl").write_text(STARTED)

            async def close(why):
                seen.closed.append(why)

            self.call = SimpleNamespace(id=1, say=say, close=close)
            return self.call

    class Reply:
        def __init__(self, journal, call):
            pass

        async def wait(self, seconds):
            return {"deeds": [], "spoken": "Citadel."}

    monkeypatch.setattr(exam, "Engine", Engine)
    monkeypatch.setattr(voice, "Reply", Reply)
    monkeypatch.setenv("CITADEL_PFM_DB", str(tmp_path / "pfm.db"))
    monkeypatch.setenv("CITADEL_KEY_FILE", str(tmp_path / "key"))
    return seen


@pytest.mark.parametrize(
    ("journal", "named", "refusal", "said"),
    [
        (STARTED, True, "a call is open in {}: no live run while the owner is on it", []),
        (STARTED, False, "a call is open in {}: no live run while the owner is on it", []),  # his own engine's, unasked
        (None, True, "no journal in {}: whether a call is open cannot be told, so no live run", []),
        # no call at the start, one opens while the first sentence is said: the second is never said
        (ENDED, True, "a call is open in {}: no live run while the owner is on it", ["Which chats are working right now?"]),
    ],
)
def test_the_exam_keeps_off_the_owners_call(stand_in, monkeypatch, journal, named, refusal, said):
    monkeypatch.setenv("CITADEL_STATE", str(stand_in.journal.parent))
    if journal:
        (stand_in.journal / "1.jsonl").write_text(journal)
    with pytest.raises(SystemExit) as stopped:
        exam.main(["chats", "are", "working", *(["--respect", str(stand_in.journal)] if named else [])])
    assert (str(stopped.value), stand_in.said) == (refusal.format(stand_in.journal), said)
    assert stand_in.closed == (["exam over"] if said else [])
