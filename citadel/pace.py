"""The voice's sound on the line, whole and at the pace it is heard, also after the page or the engine stood still.

On a loaded machine either one stands still for seconds. pipecat then spoils the answer in two ways, mended here:

- Track: pipecat's counts from the moment it opened and sends all the time it missed at once, as silence. The browser holds
  that in front of the next answer, which comes that much later. This one goes on from now.
- Client: pipecat's throws the sound away while the page's last ping is over 3 s old, so an answer that began right after a
  standstill was never heard. This one asks the connection itself.
- SmallWebRTCTransport: pipecat's, using both.
"""

from __future__ import annotations

import time
from typing import Any

from pipecat.transports.smallwebrtc import transport
from pipecat.transports.smallwebrtc.transport import RawAudioTrack, SmallWebRTCClient, SmallWebRTCTransport

__all__ = ["Client", "SmallWebRTCTransport", "Track"]

LATE = 0.05  # seconds behind that are caught up; more is let go


class Track(RawAudioTrack):
    async def recv(self) -> Any:
        late = time.time() - self._start - self._timestamp / self._sample_rate  # pipecat private
        if self._timestamp and late > LATE:
            self._start += late
        return await super().recv()


class Client(SmallWebRTCClient):
    async def write_audio_frame(self, frame: Any) -> bool:
        if self.is_closing or not self._audio_output_track or self._webrtc_connection.pc.connectionState != "connected":  # pipecat private
            return False
        await self._audio_output_track.add_audio_bytes(frame.audio)
        return True


transport.RawAudioTrack = Track  # the transport makes both by these names and takes no others
transport.SmallWebRTCClient = Client
