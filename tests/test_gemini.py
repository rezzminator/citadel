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


def _settings(monkeypatch, silence=None):
    from citadel.adapter import gemini

    if silence is None:
        monkeypatch.delenv("CITADEL_SILENCE_MS", raising=False)
    else:
        monkeypatch.setenv("CITADEL_SILENCE_MS", silence)
    service = Gemini().service(key="k", model="models/gemini-4-live", voice="Charon", instruction="", tools=None, trigger=None, vocabulary=["alpha"], on_state=lambda *a: None)
    assert isinstance(service, gemini.Live)
    return service


@pytest.mark.parametrize(("silence", "ms"), [(None, 600), ("900", 900), ("", 600)])
def test_the_turn_taking_is_quick_to_end_slow_to_start_and_the_silence_is_overridable(monkeypatch, silence, ms):
    vad = _settings(monkeypatch, silence)._settings.vad
    assert (vad.start_sensitivity.value, vad.end_sensitivity.value, vad.prefix_padding_ms, vad.silence_duration_ms) == (
        "START_SENSITIVITY_LOW",
        "END_SENSITIVITY_HIGH",
        200,
        ms,
    )


@pytest.mark.parametrize(("terms", "sent"), [(["alpha", "gitter"], ["alpha", "gitter"]), ([], None)])
def test_the_vocabulary_biases_the_input_transcription_and_none_leaves_pipecats_default(monkeypatch, terms, sent):
    import asyncio

    from google.genai.types import AudioTranscriptionConfig, LiveConnectConfig
    from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService

    seen = []

    async def base(self, config):
        seen.append(config.input_audio_transcription)

    monkeypatch.setattr(GeminiLiveLLMService, "_connection_task_handler", base)
    service = _settings(monkeypatch)
    service._vocabulary = terms
    config = LiveConnectConfig(input_audio_transcription=AudioTranscriptionConfig())
    asyncio.run(service._connection_task_handler(config))
    assert [t.custom_vocabulary for t in seen] == [sent]
