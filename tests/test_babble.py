"""Words the audio of a turn cannot have said are cut where Google's transcription enters, on the path a live call takes."""

import asyncio
from types import SimpleNamespace

import pytest
from pipecat.frames.frames import TTSTextFrame
from pipecat.services.google.gemini_live.llm import GeminiLiveLLMService

from citadel.adapter.gemini import Gemini

RATE = 24000
ENGLISH = ["I cannot report ", "further details", " until the session", " completes its current"]
# invented text in another script, at the length of the piece the owner met (480 with " update." before it)
BENGALI = ("িতীয় অধ্যায়ে নদীর ধারের গ্রামগুলোর গল্প আর ঋতুর বর্ণনা থাকবে। " * 10)[:472]
PERSIAN = "امروز سه گفتگو در حال کار هستند و یکی از آنها منتظر پاسخ شماست. " * 6


def replay(monkeypatch, turns):
    """(words that left the service, cuts reported) for [(seconds of audio, [transcript pieces])]."""
    out, cuts = [], []

    async def keep(self, frame, direction=None):
        if isinstance(frame, TTSTextFrame):
            out.append(frame.text)

    monkeypatch.setattr(GeminiLiveLLMService, "push_frame", keep)
    service = Gemini().service(key="k", model="models/gemini-4-live", voice="Charon", instruction="", tools=None, trigger=None, vocabulary=[], on_state=lambda *a: None, on_expired=lambda: None)
    service.on_babble = lambda *cut: cuts.append(cut)

    async def scene():
        for seconds, pieces in turns:
            data = SimpleNamespace(data=b"\x00\x00" * int(seconds * RATE), mime_type=f"audio/pcm;rate={service._sample_rate}")
            part = SimpleNamespace(inline_data=data, text=None, thought=False)
            content = SimpleNamespace(model_turn=SimpleNamespace(parts=[part]), grounding_metadata=None, output_transcription=None, turn_complete=False)
            await service._handle_msg_model_turn(SimpleNamespace(server_content=content))
            for text in pieces:
                content = SimpleNamespace(output_transcription=SimpleNamespace(text=text), grounding_metadata=None)
                await service._handle_msg_output_transcription(SimpleNamespace(server_content=content))
            service._bot_is_responding = False  # the turn is complete

    asyncio.run(scene())
    return out, cuts


@pytest.mark.parametrize(
    ("turns", "words", "cut"),
    [
        pytest.param([(4.1, [*ENGLISH, " update." + BENGALI])], [*ENGLISH, " update."], [(BENGALI, 4.1)], id="the call he heard"),
        pytest.param([(2.0, ["Yes."]), (30.0, [PERSIAN])], ["Yes.", PERSIAN], [], id="a long answer in Persian"),
        pytest.param([(2.0, [" update. " + "and the next chapter " * 10])], [" update."], [(" " + "and the next chapter " * 10, 2.0)], id="babble in his own language"),
        pytest.param([(4.0, ["a" * 180])], ["a" * 180], [], id="as much as the audio can carry"),
        pytest.param([(4.0, ["a" * 181])], [], [("a" * 181, 4.0)], id="one character more"),
        pytest.param([(1.0, ["Yes. ", "سلام"])], ["Yes. ", "سلام"], [], id="a short word of another script"),
        pytest.param([(1.0, ["ab " * 30, "নদী " * 5])], ["ab " * 30], [("নদী " * 5, 1.0)], id="a short piece of another script past the audio"),
    ],
)
def test_words_the_audio_cannot_have_said_never_leave_the_service(monkeypatch, turns, words, cut):
    out, cuts = replay(monkeypatch, turns)
    assert out == words
    assert [(text, round(seconds, 1)) for text, seconds in cuts] == cut
