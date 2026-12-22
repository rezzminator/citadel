"""The voice's sound on the line after the page or the engine stood still."""

import asyncio
from types import SimpleNamespace

import pytest
from pipecat.frames.frames import OutputAudioRawFrame
from pipecat.transports.base_transport import TransportParams

from citadel import pace

RATE = 24000


@pytest.mark.parametrize(
    ("stood", "sent"),
    [
        (0.0, [10, 20, 30, 40, 50, 60, 70, 80]),
        (0.055, [0, 0, 0, 0, 0, 5, 15, 25]),  # a short one is caught up
        (0.065, [0, 10, 20, 30, 40, 50, 60, 70]),
        (3.0, [0, 10, 20, 30, 40, 50, 60, 70]),  # a long one is let go: no burst for the browser to hold before the answer
    ],
)
def test_after_the_engine_stood_still_the_sound_goes_on_at_its_pace(monkeypatch, stood, sent):
    clock = [1000.0]

    async def sleep(seconds):
        clock[0] += seconds

    for module in (pace, pace.transport):
        monkeypatch.setattr(module, "time", SimpleNamespace(time=lambda: clock[0]))
    monkeypatch.setattr(pace.transport, "asyncio", SimpleNamespace(sleep=sleep))

    async def scene():
        track = pace.transport.RawAudioTrack(RATE)  # the name the transport makes it by
        for _ in range(5):
            await track.recv()
        clock[0] += stood
        began, found = clock[0], []
        for _ in sent:
            await track.recv()
            found.append(round((clock[0] - began) * 1000))
        return found

    assert asyncio.run(scene()) == sent


@pytest.mark.parametrize(("state", "written"), [("connected", True), ("closed", False)])
def test_an_answer_is_sent_while_the_line_stands_though_the_page_has_not_pinged(state, written):
    class Connection:
        """A line whose page's last ping is over 3 s old."""

        pc = SimpleNamespace(connectionState=state)

        def event_handler(self, name):
            return lambda handler: handler

        def is_connected(self):
            return False

    async def scene():
        client = pace.SmallWebRTCTransport(webrtc_connection=Connection(), params=TransportParams(audio_out_enabled=True))._client
        client._audio_output_track = track = pace.transport.RawAudioTrack(RATE)
        writing = asyncio.ensure_future(client.write_audio_frame(OutputAudioRawFrame(audio=b"\x10\x00" * (RATE // 100), sample_rate=RATE, num_channels=1)))
        await asyncio.sleep(0)
        frame = await track.recv()
        return await writing, frame.to_ndarray().max().item()

    assert asyncio.run(scene()) == (written, 16 if written else 0)
