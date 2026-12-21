"""The wake word: while Citadel is muted, a small model on this machine listens for his word and nothing else.

- Ear: the pipeline stage before everything that hears; awake it passes the microphone on, asleep it keeps it here
  and calls `on_word` when the word is said. What he said with the word is replayed into the call once it runs.
- Spotter: the word in a stream of audio, by sherpa-onnx's open-vocabulary keyword model.
- word: the wake word (CITADEL_WAKE_WORD, default Citadel; 0 turns it off).
- model_get: the model's files, downloaded once into {state}/models and checked against MODEL_SHA.

Nothing the ear hears asleep is journaled, kept past KEEP_SECONDS or sent anywhere.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tarfile
import tempfile
import urllib.request
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from loguru import logger
from pipecat.frames.frames import Frame, InputAudioRawFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

RATE = 16000
MODEL = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
MODEL_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/{MODEL}.tar.bz2"
MODEL_SHA = "f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a"
FILES = "epoch-12-avg-2-chunk-16-left-64.int8.onnx"
DOWNLOAD_SECONDS = 60
KEEP_SECONDS = 1.6  # the word itself and the breath before it
WAKING_SECONDS = 30  # what is kept of his words while the session opens
DEFAULT_WORD = "Citadel"
# How the model hears the word in the accents it was tried on (tests/test_ear.py): it writes what it hears, not what is meant.
HEARD_AS = {"CITADEL": ()}
SCORE, THRESHOLD = 2.0, 0.1


def word() -> str:
    said = os.environ.get("CITADEL_WAKE_WORD", "").strip() or DEFAULT_WORD
    return "" if said == "0" else said


def model_get(state: Path) -> Path:
    """The model's directory, downloaded when it is not there. Raises OSError or ValueError saying why it cannot be."""
    home = Path(state) / "models"
    found = home / MODEL
    if found.is_dir():
        return found
    home.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=home) as scratch:
        packed = Path(scratch) / "model.tar.bz2"
        with urllib.request.urlopen(MODEL_URL, timeout=DOWNLOAD_SECONDS) as answer, packed.open("wb") as file:
            shutil.copyfileobj(answer, file)
        digest = hashlib.sha256(packed.read_bytes()).hexdigest()
        if digest != MODEL_SHA:
            raise ValueError(f"{MODEL_URL} is not the file expected (sha256 {digest})")
        with tarfile.open(packed) as tar:
            tar.extractall(scratch, filter="data")
        os.replace(Path(scratch) / MODEL, found)
    logger.info(f"the wake word's model is in {found}")
    return found


class Spotter:
    def __init__(self, model: Path, said: str) -> None:
        import sentencepiece
        import sherpa_onnx

        pieces = sentencepiece.SentencePieceProcessor(model_file=str(model / "bpe.model"))
        name = " ".join(said.upper().split())
        lines = [" ".join(pieces.encode(one, out_type=str)) for one in (name, *HEARD_AS.get(name, ()))]
        with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8") as keywords:
            keywords.write("\n".join(lines) + "\n")
            keywords.flush()
            self._spotter = sherpa_onnx.KeywordSpotter(
                tokens=str(model / "tokens.txt"),
                encoder=str(model / f"encoder-{FILES}"),
                decoder=str(model / f"decoder-{FILES}"),
                joiner=str(model / f"joiner-{FILES}"),
                num_threads=1,
                keywords_file=keywords.name,
                keywords_score=SCORE,
                keywords_threshold=THRESHOLD,
                provider="cpu",
            )
        self.reset()

    def reset(self) -> None:
        self._stream = self._spotter.create_stream()

    def hears(self, pcm: bytes) -> bool:
        """Whether the word ended in this piece of 16 kHz PCM16 mono, with all the pieces before it."""
        self._stream.accept_waveform(RATE, np.frombuffer(pcm, np.int16).astype(np.float32) / 32768)
        while self._spotter.is_ready(self._stream):
            self._spotter.decode_stream(self._stream)
            if self._spotter.get_result(self._stream):
                self.reset()
                return True
        return False


class Ear(FrameProcessor):
    """`spotter()` is the Spotter once its model is there, else None: then only the button wakes the call."""

    def __init__(self, spotter: Callable[[], Any], on_word: Callable[[], None]) -> None:
        super().__init__()
        self._spotter, self._on_word = spotter, on_word
        self.asleep = False
        self._waking = False  # the word was said: what follows it is kept until open()
        self._kept: deque[InputAudioRawFrame] = deque()
        self._seconds = 0.0

    def sleep(self) -> None:
        self.asleep, self._waking = True, False
        self._forget()
        spotter = self._spotter()
        if spotter:
            spotter.reset()

    async def open(self) -> None:
        """Awake: what he said from the word on goes into the call first, then the microphone as it comes."""
        if not self.asleep:
            return
        while self._waking and self._kept:  # what arrives meanwhile joins the end of the line
            await self.push_frame(self._kept.popleft())
        self.asleep = self._waking = False
        self._forget()

    def _forget(self) -> None:
        self._kept.clear()
        self._seconds = 0.0

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        await super().process_frame(frame, direction)
        if not (self.asleep and isinstance(frame, InputAudioRawFrame)):
            await self.push_frame(frame, direction)
            return
        self._kept.append(frame)
        self._seconds += len(frame.audio) / (2 * frame.num_channels * frame.sample_rate)
        while self._seconds > (WAKING_SECONDS if self._waking else KEEP_SECONDS) and len(self._kept) > 1:
            gone = self._kept.popleft()
            self._seconds -= len(gone.audio) / (2 * gone.num_channels * gone.sample_rate)
        spotter = None if self._waking else self._spotter()
        if spotter and spotter.hears(frame.audio):
            self._waking = True
            self._on_word()
