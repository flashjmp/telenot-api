"""Incremental GMS telegram framing for the captured 68 LEN LEN 68 ... 16 form."""
from dataclasses import dataclass


def checksum(body: bytes) -> int:
    """Sum of the body bytes modulo 256."""
    return sum(body) & 0xFF


def build_frame(body: bytes) -> bytes:
    return bytes((0x68, len(body), len(body), 0x68)) + body + bytes((checksum(body), 0x16))


@dataclass(slots=True, frozen=True)
class RawStreamChunk:
    data: bytes


@dataclass(slots=True, frozen=True)
class GMSFrame:
    data: bytes

    @property
    def hex(self) -> str:
        return self.data.hex(" ")

    @property
    def body(self) -> bytes:
        return self.data[4:-2]

    @property
    def checksum_valid(self) -> bool:
        return len(self.data) >= 8 and checksum(self.body) == self.data[-2]

    @property
    def kind(self) -> str:
        # Captured 0x3e frames carry 0x32 at byte 6; 0x2e frames carry 0x22.
        if len(self.data) > 6 and self.data[6] == 0x32:
            return "areas"
        if len(self.data) > 6 and self.data[6] == 0x22:
            return "groups"
        return "unknown"


class GMSStreamDecoder:
    """Split TCP chunks into complete frames, retaining partial trailing bytes.

    The frame length observed in captures is the second byte plus six bytes
    (start, two length bytes, start marker, header/body, end marker).
    """
    def __init__(self, max_frame_length: int = 512) -> None:
        self._buffer = bytearray()
        self.max_frame_length = max_frame_length

    def feed(self, data: bytes) -> list[GMSFrame]:
        if data:
            self._buffer.extend(data)
        frames: list[GMSFrame] = []
        while True:
            start = self._buffer.find(b"\x68")
            if start < 0:
                self._buffer.clear()
                break
            if start:
                del self._buffer[:start]
            if len(self._buffer) < 4:
                break
            length = self._buffer[1]
            if self._buffer[2] != length or self._buffer[3] != 0x68:
                del self._buffer[0]
                continue
            total = length + 6
            if total < 8 or total > self.max_frame_length:
                del self._buffer[0]
                continue
            if len(self._buffer) < total:
                break
            candidate = bytes(self._buffer[:total])
            if candidate[-1] != 0x16:
                del self._buffer[0]
                continue
            frames.append(GMSFrame(candidate))
            del self._buffer[:total]
        return frames

    @property
    def buffered_bytes(self) -> int:
        return len(self._buffer)
