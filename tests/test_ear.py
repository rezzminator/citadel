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
        ("Citadel", "word_heart", 1),  # "Citadel"
        ("Citadel", "word_michael", 1),
        ("Citadel", "word_george", 1),  # a British voice
        ("Citadel", "word_dora", 1),  # a Spanish voice
        ("Citadel", "ask_alpha", 1),  # "Citadel, what is running?"
        ("Citadel", "near_table_heart", 0),  # "Sit it down on the table."
        ("Citadel", "near_dell_george", 0),  # "He sat at Dell all day."
        ("Citadel", "other_jupiter_emma", 0),  # "Open the window, Jupiter is up."
        ("jupiter", "other_jupiter_emma", 1),  # another wake word, by its spelling
        ("jupiter", "word_heart", 0),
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
