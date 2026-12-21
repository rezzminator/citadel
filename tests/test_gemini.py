import io
import struct
import wave

import pytest

from citadel.adapter import Refusal
from citadel.adapter.gemini import Gemini, wav_bytes


def test_wav_bytes_reads_back_as_the_pcm_it_was_given():
    samples = [0, 1000, -1000, 32767, -32768]
    data = wav_bytes(struct.pack("<5h", *samples), 24000)
    assert data[:4] == b"RIFF"
    with wave.open(io.BytesIO(data)) as file:
        assert (file.getframerate(), file.getnchannels(), file.getsampwidth(), file.getnframes()) == (24000, 1, 2, 5)
        assert struct.unpack("<5h", file.readframes(5)) == tuple(samples)


@pytest.mark.parametrize(
    ("text", "refusal"),
    [
        (
            "429 RESOURCE_EXHAUSTED. Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_input_token_count, limit: 65000. Please retry in 17.535s.",
            Refusal("tokens-minute", 17.535),
        ),
        (
            "429 RESOURCE_EXHAUSTED. Quota exceeded for metric: generativelanguage.googleapis.com/generate_requests_per_model_per_day, limit: 20 'retryDelay': '41s'",
            Refusal("sessions-day", 41.0),
        ),
        ("429 RESOURCE_EXHAUSTED. Quota exceeded for metric: generate_requests_per_model, limit: 5", Refusal("sessions-minute", None)),
        ("429 RESOURCE_EXHAUSTED", Refusal(None, None)),
        ("the socket closed after 4290 ms", None),
        ("1011 internal error", None),
    ],
)
def test_a_refusal_names_the_limit_google_named_and_its_wait(text, refusal):
    assert Gemini().refusal(text) == refusal
