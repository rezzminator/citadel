"""The wake word on the real model, which the first run downloads into ~/.cache/citadel-tests.

The recordings are synthetic voices at 16 kHz. Each is played at eight places against the encoder's chunks of 0.32 s:
a word heard at some of them only is a word he has to say twice.
"""

import wave
from pathlib import Path

import pytest

from citadel import ear

RECORDINGS = Path(__file__).parent / "fixtures" / "ear"
PIECE = 640  # 20 ms, as the line delivers it


@pytest.fixture(scope="module")
def model():
    return ear.model_get(Path.home() / ".cache" / "citadel-tests")


@pytest.mark.parametrize(
    ("said", "recording", "wakes"),
    [
        ("Citadel", "samantha_word", 1),  # "Citadel"
        ("Citadel", "eddy_word", 1),
        ("Citadel", "daniel_word", 1),
        ("Citadel", "anna_word", 1),  # a German voice
        ("Citadel", "rishi_ask", 1),  # "Citadel, what is running?"
        ("Citadel", "samantha_near", 0),  # "Sit it down on the table."
        ("Citadel", "daniel_near", 0),  # "He sat at Dell all day."
        ("Citadel", "karen_other", 0),  # "Open the window, Jupiter is up."
        ("jupiter", "karen_other", 1),  # another wake word, by its spelling
        ("jupiter", "samantha_word", 0),
    ],
)
def test_the_word_wakes_wherever_it_falls(model, said, recording, wakes):
    with wave.open(str(RECORDINGS / f"{recording}.wav")) as file:
        speech = file.readframes(file.getnframes())
    spotter = ear.Spotter(model, said)
    heard = []
    for place in range(0, 16, 2):
        spotter.reset()
        line = bytes(PIECE * (25 + place)) + speech + bytes(PIECE * 50)
        heard.append(sum(spotter.hears(line[at : at + PIECE]) for at in range(0, len(line), PIECE)))
    assert heard == [wakes] * 8, recording
