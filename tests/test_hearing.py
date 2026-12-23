"""What the engine makes of the sound that reaches it, below the audio line (tests/test_audio.py has the line)."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from microphone import RATE, at_level, hiss, samples_of
from pipecat.audio.vad.vad_analyzer import VADState

from citadel import hearing
from citadel.journal import Journal

SPEECH = Path(__file__).parent / "fixtures" / "speech.wav"
NAMES = {
    "well": "",
    "silent": "Desk Microphone gives no sound at all. Citadel keeps opening it again; check that it is plugged in and not muted, or pick another input in the Mac's Sound settings.",
    "roaring": "Desk Microphone gives one constant roar, and your voice drowns in it. Turn its input volume down, or unplug it and plug it in again.",
    "quiet": "Your voice arrives too quietly from Desk Microphone. Move closer, or turn its input volume up in the Mac's Sound settings.",
    "deaf": "Your voice arrives, but the voice model does not react to it. A new session is open: please say it again.",
}

JUDGED = [  # (each 0.2 s level that comes, or an act), the states journaled
    ([-66] * 100, []),  # nobody talks: no alarm
    ([-120] * 14, []),
    ([-120] * 15, ["silent"]),
    ([-90] * 15, ["silent"]),
    ([-89.9] * 15, []),
    ([-120] * 40 + [-66], ["silent", "well"]),
    ([-9] * 14 + [-66] + [-9] * 14, []),  # he shouts, and draws breath
    ([-9] * 15 + [-26], ["roaring", "well"]),
    ([-25] * 15, ["roaring"]),
    ([-25.1] * 15, []),
    (["spoke -52.1"], ["quiet"]),
    (["spoke -52"], []),
    (["spoke -53.9 0.8"], []),  # one soft moment
    (["spoke -60 2", "spoke -60 1.8"], []),
    (["spoke -60 2", "spoke -60 2"], ["quiet"]),
    (["spoke -60 2", "spoke -40", "spoke -60 2"], []),
    (["spoke -60 2", "later 31", "spoke -60 2"], []),  # old soft words do not add up
    (["spoke -40", "spoke -53.9", "no call"], []),  # loud speech, one soft moment, then mute
    (["spoke -40", "later 59", "spoke -60"], []),
    (["spoke -40", "later 61", "spoke -60"], ["quiet"]),
    (["spoke -60", "spoke -61", "spoke -40"], ["quiet", "well"]),
    ([-120] * 15 + ["spoke -60"], ["silent"]),
    (["deaf", -66, "answered", "answered"], ["deaf", "well"]),
    (["no call"] + [-120] * 40, []),  # muted: nothing is judged
]


@pytest.mark.parametrize(("comes", "states"), JUDGED)
def test_the_microphone_is_judged_by_its_level_and_each_change_is_said_once(tmp_path, monkeypatch, comes, states):
    now = [1000.0]
    monkeypatch.setattr(hearing, "time", SimpleNamespace(monotonic=lambda: now[0]))
    journal = Journal(tmp_path)
    call = ["c-1"]
    judge = hearing.Hearing(journal, lambda: call[0])
    judge.named("Desk Microphone")
    for one in comes:
        if one == "no call":
            call[0] = None
        elif isinstance(one, str):
            name, *given = one.split()
            if name == "later":
                now[0] += float(given[0])
            elif name == "spoke":
                judge.spoke(float(given[0]), float(given[1]) if len(given) > 1 else 5.0)
            else:
                getattr(judge, name)()
        else:
            judge.heard(one)
    assert [(e["state"], e["text"]) for e in journal.read() if e["kind"] == "hearing"] == [(state, NAMES[state]) for state in states]


@pytest.mark.parametrize("ends", ["mute", "another call"])
def test_a_judgement_ends_with_its_call(tmp_path, ends):
    call = ["c-1"]
    judge = hearing.Hearing(Journal(tmp_path), lambda: call[0])
    judge.named("Desk Microphone")
    judge.heard(-60)
    judge.spoke(-60, 5.0)
    assert judge.view() == {"microphone": "Desk Microphone", "level": -60, "state": "quiet", "text": NAMES["quiet"]}
    call[0] = None if ends == "mute" else "c-2"
    clean = {"microphone": "Desk Microphone", "level": -60, "state": "well", "text": ""}
    assert judge.view() == clean  # before the next sound too
    judge.heard(-60)
    assert judge.view() == clean


MINUTES = [  # (each level that comes, or an act), the (call, microphone, quietest, loudest) journaled
    ([-66] * 299 + [-31.04], []),  # the minute is written once the next one begins
    ([-66] * 299 + [-31.04, -50], [("c-1", "Desk Microphone", -66.0, -31.0)]),
    ([-66, -64, "closed", "closed"], [("c-1", "Desk Microphone", -66.0, -64.0)]),
    ([-66, "named", -40, "closed"], [("c-1", "Desk Microphone", -66.0, -66.0), ("c-1", "Headset", -40.0, -40.0)]),
    ([-66, "c-2", -40, "closed"], [("c-1", "Desk Microphone", -66.0, -66.0), ("c-2", "Desk Microphone", -40.0, -40.0)]),
    ([-66, None, -40, "closed"], [("c-1", "Desk Microphone", -66.0, -66.0)]),
    ([None] + [-40] * 301, []),
]


@pytest.mark.parametrize(("comes", "minutes"), MINUTES)
def test_every_minute_of_a_call_leaves_what_the_microphone_brought(tmp_path, comes, minutes):
    journal = Journal(tmp_path)
    call = ["c-1"]
    judge = hearing.Hearing(journal, lambda: call[0])
    judge.named("Desk Microphone")
    for one in comes:
        if one == "closed":
            judge.closed()
        elif one == "named":
            judge.named("Headset")
        elif one is None or isinstance(one, str):
            call[0] = one
        else:
            judge.heard(one)
    assert [(e["call"], e["microphone"], e["quietest"], e["loudest"]) for e in journal.read() if e["kind"] == "hearing.minute"] == minutes


def turns_of(sound):
    """The turns the detector makes in `sound`: (seconds of the start, seconds of the end or None)."""

    async def run():
        voice = hearing.Voice()
        voice.set_sample_rate(RATE)
        found, step = [], RATE // 50
        for n in range(0, len(sound) - step, step):
            state = await voice.analyze_audio(sound[n : n + step].tobytes())
            if state is VADState.SPEAKING and (not found or found[-1][1] is not None):
                found.append((n / RATE, None))
            elif state is VADState.QUIET and found and found[-1][1] is None:
                found[-1] = (found[-1][0], n / RATE)
        return found

    return asyncio.run(run())


def hum(level, seconds):
    t = np.arange(RATE * seconds) / RATE
    return at_level(sum(np.sin(2 * np.pi * 50 * k * t) / k for k in range(1, 20)), level)


@pytest.mark.parametrize(
    ("level", "noise"),
    [(-30, hiss(-66, 12)), (-45, hiss(-66, 12)), (-58, hiss(-66, 12)), (-25, hum(-30, 12)), (-12, hum(-15, 12)), (-20, hiss(-30, 12))],
    ids=["usual", "quiet", "very quiet", "hum", "roar", "hiss"],
)
def test_a_turn_ends_soon_after_his_last_word_whatever_lies_under_it(level, noise):
    said = samples_of(SPEECH)
    loud = np.flatnonzero(np.abs(said) > 0.02 * np.abs(said).max())
    said = at_level(said[loud[0] : loud[-1] + 1], level)
    began, last = 5.0, 5.0 + len(said) / RATE
    sound = noise.astype(np.int32)
    sound[5 * RATE : 5 * RATE + len(said)] += said
    turns = turns_of(np.clip(sound, -32768, 32767).astype(np.int16))
    assert len(turns) == 1, turns
    assert began <= turns[0][0] <= began + 1.3 and last <= turns[0][1] <= last + 1.0, (turns, last)


def test_a_steady_noise_alone_is_no_turn():
    assert (turns_of(hum(-9, 8)), turns_of(hiss(-20, 8))) == ([], [])


@pytest.mark.parametrize(("given", "seconds"), [(None, 0.6), ("", 0.6), ("900", 0.9)])
def test_the_silence_that_ends_a_turn_is_overridable(monkeypatch, given, seconds):
    monkeypatch.delenv("CITADEL_SILENCE_MS", raising=False)
    if given is not None:
        monkeypatch.setenv("CITADEL_SILENCE_MS", given)
    assert hearing.Voice().params.stop_secs == seconds


def test_a_quiet_voice_is_raised_and_a_loud_one_left_alone():
    from pipecat.frames.frames import InputAudioRawFrame
    from pipecat.processors.frame_processor import FrameDirection

    async def raised(levels):
        louder, out = hearing.Louder(), []

        async def push(frame, direction):
            out.append(round(hearing.level_of(frame.audio)))

        louder.push_frame = push
        for level in levels:
            await louder.process_frame(InputAudioRawFrame(hiss(level).tobytes(), RATE, 1), FrameDirection.DOWNSTREAM)
        return out

    assert asyncio.run(raised([-66, -50, -20, -50])) == [-36, -26, -20, -50]
