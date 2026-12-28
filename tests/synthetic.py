"""SYNTHETIC panel frames, built from the structures in the openHAB 4.3.x source.

None of these are captures from a real panel.
"""
import asyncio
from datetime import datetime

from telenot_api.protocol import GMSStreamDecoder
from telenot_api.protocol.requests import ACK, USED_POINTS_REQUEST, point_info_request
from telenot_api.protocol.stream import build_frame

POLL = build_frame(b"\x40\x02")
PANEL_ACK = ACK
NOT_USED = bytes.fromhex("68 06 06 68 73 02 02 11 00 19 A1 16")
DISARMED_EVENT = build_frame(bytes.fromhex("73 02 05 02 01 05 30 01 E1"))
BATTERY_EVENT = build_frame(bytes.fromhex("73 02 05 02 00 00 14 01 33"))


def event(payload: str, when: datetime, trigger: bytes = b"Test") -> bytes:
    """Layout as captured, with invented contents."""
    stamp = bytes((when.year - 2000, 0x14, *when.timetuple()[1:6]))
    return build_frame(
        b"\x73\x02\x05\x02" + bytes.fromhex(payload) + b"\x07\x50" + stamp
        + bytes((len(trigger), 0x54)) + trigger
    )


def used_points(base: int, kind: int, addresses, size: int) -> bytes:
    bits = bytearray(b"\xff" * size)
    for address in addresses:
        bits[(address - base) // 8] &= ~(1 << (address - base) % 8) & 0xFF
    payload = b"\x00" + base.to_bytes(2) + bytes((kind,)) + bytes(bits)
    return build_frame(b"\x73\x02" + bytes((len(payload), 0x24)) + payload)


def point_info(address: int, raw_name: bytes, mask: int = 0xFE, area: int = 0) -> bytes:
    """Reply layout as captured from firmware 35.74, with invented contents."""
    info = b"\x01" + address.to_bytes(2) + bytes((0x73, mask, area))
    return build_frame(
        b"\x73\x02" + bytes((len(info), 0x0C)) + info + bytes((len(raw_name), 0x54)) + raw_name
    )


class FakePanel:
    """Minimal scripted panel. Records any frame that is not on the approved list."""

    def __init__(self, inputs, areas, names, *, mode="plain", drop=(), extra=(), limit=None):
        self.inputs, self.areas, self.names = inputs, areas, names
        self.mode, self.drop, self.extra = mode, set(drop), list(extra)
        self.limit = limit  # close the connection after this many name replies
        self.received: list[bytes] = []
        self.violations: list[bytes] = []
        self.polls = 0

    async def __aenter__(self):
        self.server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_):
        self.server.close()

    def _reply(self, frame: bytes) -> list[bytes]:
        if frame == USED_POINTS_REQUEST:
            if "used" in self.drop:
                return []
            return [
                used_points(0x0000, 0x71, self.inputs, 160),
                used_points(0x0500, 0x72, self.areas, 30),
            ]
        address = int.from_bytes(frame[9:11])
        try:
            approved = frame == point_info_request(address)
        except ValueError:
            approved = False
        if not approved:
            self.violations.append(frame)
            return []
        if address in self.drop:
            return []
        if address in self.names:
            return [point_info(address, self.names[address])]
        return [NOT_USED]

    async def _write(self, writer, frames):
        if self.mode == "combined":
            writer.write(b"".join(frames))
        elif self.mode == "split":
            for frame in frames:
                for start in range(0, len(frame), 5):
                    writer.write(frame[start:start + 5])
                    await writer.drain()
                    await asyncio.sleep(0)
        else:
            for frame in frames:
                writer.write(frame)
        await writer.drain()

    async def _client(self, reader, writer):
        decoder, answered = GMSStreamDecoder(), 0
        # The real panel polls every 3 s, so the line is quiet after connecting.
        await asyncio.sleep(0.3)
        try:
            while True:
                frames = [self.extra.pop(0)] if self.extra else []
                await self._write(writer, [*frames, POLL])
                self.polls += 1
                try:
                    data = await asyncio.wait_for(reader.read(4096), 0.02)
                except TimeoutError:
                    continue
                if not data:
                    return
                for frame in decoder.feed(data):
                    self.received.append(frame.data)
                    if frame.data == ACK:
                        continue
                    if self.limit is not None and answered >= self.limit:
                        return
                    answered += frame.data != USED_POINTS_REQUEST
                    await self._write(writer, [PANEL_ACK, *self._reply(frame.data)])
        except OSError:
            pass
        finally:
            writer.close()


def status_telegram(base: int, active=()) -> bytes:
    """State bitmap laid out as captured: sizes, unused areas and the last record."""
    size, kind = (30, 1) if base == 0 else (46, 2)
    bits = bytearray(b"\xff" * size)
    if base:
        bits[1] = 0xFB
        bits[6:14] = b"\x9e" * 8  # disarmed and ready
    for address in active:
        bits[(address - base) // 8] &= ~(1 << (address - base) % 8) & 0xFF
    payload = b"\x00" + base.to_bytes(2) + bytes((kind,)) + bytes(bits)
    return build_frame(
        b"\x73\x02" + bytes((len(payload), 0x24)) + payload
        + bytes.fromhex("06 56 99 99 99 ff ff ff")
    )


GROUPS_STATUS = status_telegram(0x0000, active=[0x0000])
AREAS_STATUS = status_telegram(0x0500, active=[0x0570])
