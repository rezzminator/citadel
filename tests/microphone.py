"""A page's audio line without a browser: a WebRTC client whose microphone plays silence and the wavs it is told to say."""

from __future__ import annotations

import asyncio
import contextlib
import fractions
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np
from aiortc import MediaStreamTrack, RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from av import AudioFrame

RATE = 16000
STEP = RATE // 50


class _Track(MediaStreamTrack):
    kind = "audio"

    def __init__(self) -> None:
        super().__init__()
        self.left = np.zeros(0, np.int16)
        self.sent, self.began = 0, None

    async def recv(self) -> AudioFrame:
        self.began = self.began or time.monotonic()
        await asyncio.sleep(max(0, self.began + self.sent / RATE - time.monotonic()))
        piece, self.left = self.left[:STEP], self.left[STEP:]
        frame = AudioFrame.from_ndarray(np.pad(piece, (0, STEP - len(piece))).reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate, frame.pts, frame.time_base = RATE, self.sent, fractions.Fraction(1, RATE)
        self.sent += STEP
        return frame


class Microphone:
    """`http` is an httpx.AsyncClient on the engine carrying the page's key."""

    def __init__(self, http: Any) -> None:
        self.http, self.track, self.peer = http, _Track(), RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.heard = 0  # audio frames the engine played
        self._ears: list[asyncio.Task] = []

    async def __aenter__(self) -> Microphone:
        self.peer.addTrack(self.track)
        self.peer.createDataChannel("rtvi")
        self.peer.on("track", lambda track: self._ears.append(asyncio.ensure_future(self._listen(track))))
        await self.peer.setLocalDescription(await self.peer.createOffer())
        offer = {"sdp": self.peer.localDescription.sdp, "type": self.peer.localDescription.type}
        answer = (await self.http.post("/api/offer", json=offer)).raise_for_status().json()
        await self.peer.setRemoteDescription(RTCSessionDescription(answer["sdp"], answer["type"]))
        return self

    async def __aexit__(self, *_: Any) -> None:
        for ear in self._ears:
            ear.cancel()
        await self.peer.close()

    async def _listen(self, track: Any) -> None:
        with contextlib.suppress(Exception):  # MediaStreamError: the line ended
            while True:
                await track.recv()
                self.heard += 1

    async def say(self, wav: Path) -> None:
        with wave.open(str(wav)) as file:
            assert (file.getframerate(), file.getnchannels(), file.getsampwidth()) == (RATE, 1, 2), f"{wav} is not 16 kHz mono PCM16"
            self.track.left = np.frombuffer(file.readframes(file.getnframes()), np.int16)
        while len(self.track.left):
            await asyncio.sleep(0.02)
