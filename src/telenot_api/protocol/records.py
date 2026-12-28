"""GMS body parsing: checksum, records and typed messages.

Verified by captures from firmware 35.74: checksum, poll, state bitmaps, record
layout, used-point bitmaps and point info (names), and arming and disarming
events. Ported from the SmartHome/J openHAB binding 4.3.x and not yet captured:
the "not used" reply, alarm events and fault events.
"""
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from .stream import GMSFrame

INPUT_BASE = 0x0000
AREA_BASE = 0x0500

POLL_BODY = b"\x40\x02"
ACK_BODY = b"\x00\x02"
DATA_HEADER = b"\x73\x02"

_RECORD_EVENT = 0x02
_RECORD_INFO = 0x0C
_RECORD_NEGATIVE = 0x11
_RECORD_BITMAP = 0x24

_RECORD_TIME = 0x50
_RECORD_TEXT = 0x54

_DISPLAY_LINE = 16
_SECURITY_AREA_BITS = range(0x0530, 0x0570)


class EventAction(StrEnum):
    EXTERNALLY_ARMED = "externally_armed"
    INTERNALLY_ARMED = "internally_armed"
    DISARMED = "disarmed"
    ALARM = "alarm"
    INTRUSION = "intrusion"
    BATTERY_MALFUNCTION = "battery_malfunction"
    POWER_OUTAGE = "power_outage"
    FLASHER_MALFUNCTION = "flasher_malfunction"
    HORN1_MALFUNCTION = "horn1_malfunction"
    HORN2_MALFUNCTION = "horn2_malfunction"
    COMMUNICATION_FAULT = "communication_fault"
    RESTART = "restart"
    UNKNOWN = "unknown"


_ARMING_ACTIONS = {
    0x61: EventAction.EXTERNALLY_ARMED,
    0x62: EventAction.INTERNALLY_ARMED,
    0xE1: EventAction.DISARMED,
}
# First four payload bytes, as listed in openHAB's TelenotMsgType.
_SYSTEM_ACTIONS = {
    b"\x01\x00\x10\x01": EventAction.INTRUSION,
    b"\x00\x00\x11\x01": EventAction.HORN1_MALFUNCTION,
    b"\x00\x00\x12\x01": EventAction.HORN2_MALFUNCTION,
    b"\x00\x00\x13\x01": EventAction.FLASHER_MALFUNCTION,
    b"\x00\x00\x14\x01": EventAction.BATTERY_MALFUNCTION,
    b"\x00\x00\x15\x01": EventAction.POWER_OUTAGE,
    b"\x00\x00\x17\x01": EventAction.COMMUNICATION_FAULT,
}
_SYSTEM_SET_CODES = {0x22, 0x30, 0x32, 0x33, 0x34}
_SECURITY_ACTIONS = {
    *_ARMING_ACTIONS.values(), EventAction.ALARM, EventAction.INTRUSION,
}


@dataclass(slots=True, frozen=True)
class Record:
    type: int
    payload: bytes


@dataclass(slots=True, frozen=True)
class Poll:
    """SEND_NORM: the panel offers us the chance to transmit."""


@dataclass(slots=True, frozen=True)
class PanelAck:
    """CONF_ACK: the panel acknowledged our frame."""


@dataclass(slots=True, frozen=True)
class StateBitmap:
    base: int
    data: bytes


@dataclass(slots=True, frozen=True)
class UsedPoints:
    base: int
    addresses: tuple[int, ...]


@dataclass(slots=True, frozen=True)
class PointInfo:
    """A point's name. The last two fields are our interpretation of captured
    replies; openHAB ignores these bytes. They are None if the layout differs.
    """
    address: int
    name: str
    raw_name: bytes
    reporting_area: int | None = None  # assigned Meldebereich number, 0 = none
    security_area_mask: int | None = None  # bit n is 0 if assigned to area n + 1


@dataclass(slots=True, frozen=True)
class PointNotUsed:
    """Negative reply. It carries no address."""


@dataclass(slots=True, frozen=True)
class PanelEvent:
    """``active`` tells set from cleared, for alarms and faults only.
    ``time`` is the panel's local time.
    """
    payload: bytes
    action: EventAction
    active: bool | None = None
    area: int | None = None
    time: datetime | None = None
    trigger: str | None = None

    @property
    def address(self) -> int:
        return int.from_bytes(self.payload[1:3])

    @property
    def security_relevant(self) -> bool:
        return self.action in _SECURITY_ACTIONS


@dataclass(slots=True, frozen=True)
class UnknownMessage:
    reason: str


Message = (
    Poll | PanelAck | StateBitmap | UsedPoints | PointInfo | PointNotUsed
    | PanelEvent | UnknownMessage
)


def parse_records(body: bytes) -> tuple[Record, ...]:
    """Return the complete records after the ``73 02`` header.

    Parsing stops at the first record that does not fit in the body, so a
    truncated record is never returned.
    """
    records: list[Record] = []
    if body[:2] != DATA_HEADER:
        return ()
    index = 2
    while index + 2 <= len(body):
        end = index + 2 + body[index]
        if end > len(body):
            break
        records.append(Record(body[index + 1], body[index + 2:end]))
        index = end
    return tuple(records)


def decode_name(raw: bytes) -> str:
    """Decode a name with openHAB's character replacements.

    Long names consist of 16-character display lines, joined here by a space.
    """
    text = raw.decode("iso-8859-1").replace("á", "ä").replace("ï", "ö").replace("õ", "ü")
    lines = (text[i:i + _DISPLAY_LINE] for i in range(0, len(text), _DISPLAY_LINE))
    return " ".join(line for part in lines if (line := part.strip(" \x00")))


def clear_bits(data: bytes) -> tuple[int, ...]:
    """Bit addresses that are 0, least significant bit first."""
    return tuple(i for i in range(len(data) * 8) if not data[i // 8] >> (i % 8) & 1)


def without_stale_polls(frames: list[GMSFrame]) -> list[GMSFrame]:
    """Drop all but the last poll of one read; queued polls need only one answer."""
    polls = [i for i, f in enumerate(frames) if f.checksum_valid and f.body == POLL_BODY]
    stale = set(polls[:-1])
    return [frame for i, frame in enumerate(frames) if i not in stale]


def _parse_event(payload: bytes, details: tuple[Record, ...]) -> PanelEvent:
    address, code = int.from_bytes(payload[1:3]), payload[4]
    action, active = EventAction.UNKNOWN, None
    area = (address - 0x0530) // 8 + 1 if address in _SECURITY_AREA_BITS else None
    if payload[:4] in _SYSTEM_ACTIONS:
        action, active = _SYSTEM_ACTIONS[payload[:4]], code in _SYSTEM_SET_CODES
    elif payload[3] == 0x01 and code in _ARMING_ACTIONS:
        action = _ARMING_ACTIONS[code]
    elif payload[3] == 0x01 and code in (0x22, 0xA2):
        action, active = EventAction.ALARM, code == 0x22
        area = payload[0] or area  # openHAB reads the alarm's area from this byte
    elif address == 0xFFFF and payload[3:] == b"\x01\x53":
        action = EventAction.RESTART
    by_type = {record.type: record.payload for record in reversed(details)}
    text = by_type.get(_RECORD_TEXT)
    return PanelEvent(
        payload, action, active, area, _parse_time(by_type.get(_RECORD_TIME)),
        (decode_name(text) or None) if text else None,
    )


def _parse_time(raw: bytes | None) -> datetime | None:
    """Year, an unknown byte (0x14 so far), month, day, hour, minute, second."""
    if raw is None or len(raw) != 7:
        return None
    try:
        return datetime(2000 + raw[0], *raw[2:7])
    except ValueError:
        return None


def parse_message(frame: GMSFrame) -> Message:
    """Classify a frame. The caller must check ``frame.checksum_valid`` first."""
    body = frame.body
    if body == POLL_BODY:
        return Poll()
    if body == ACK_BODY:
        return PanelAck()
    records = parse_records(body)
    if not records:
        return UnknownMessage("no complete record")
    first = records[0]
    payload = first.payload

    if first.type == _RECORD_BITMAP and len(payload) > 4 and payload[0] == 0:
        base = int.from_bytes(payload[1:3])
        data = payload[4:]
        if (base, payload[3]) in {(INPUT_BASE, 0x01), (AREA_BASE, 0x02)}:
            return StateBitmap(base, data)
        if (base, payload[3]) in {(INPUT_BASE, 0x71), (AREA_BASE, 0x72)}:
            return UsedPoints(base, tuple(base + bit for bit in clear_bits(data)))
    elif first.type == _RECORD_INFO and len(payload) >= 3:
        if len(records) < 2:
            return UnknownMessage("point info without a complete name record")
        raw_name = records[1].payload
        known_layout = len(payload) == 6 and payload[3] == 0x73
        return PointInfo(
            int.from_bytes(payload[1:3]), decode_name(raw_name), raw_name,
            reporting_area=payload[5] if known_layout else None,
            security_area_mask=payload[4] if known_layout else None,
        )
    elif first.type == _RECORD_NEGATIVE and payload == b"\x00\x19":
        return PointNotUsed()
    elif first.type == _RECORD_EVENT and len(payload) == 5:
        return _parse_event(payload, records[1:])
    return UnknownMessage(f"unsupported record type 0x{first.type:02x}")
