import pytest
from synthetic import (
    AREAS_STATUS,
    BATTERY_EVENT,
    DISARMED_EVENT,
    GROUPS_STATUS,
    NOT_USED,
    POLL,
    point_info,
    used_points,
)

from telenot_api.protocol import GMSFrame, GMSStreamDecoder, parse_message
from telenot_api.protocol.records import (
    PanelAck,
    PanelEvent,
    PointInfo,
    PointNotUsed,
    Poll,
    StateBitmap,
    UnknownMessage,
    UsedPoints,
    parse_records,
)
from telenot_api.protocol.requests import ACK, USED_POINTS_REQUEST, point_info_request
from telenot_api.protocol.stream import build_frame


def status_frames() -> list[GMSFrame]:
    """SYNTHETIC: what the panel sends every 3.4 s when it is acknowledged."""
    return GMSStreamDecoder().feed(POLL + GROUPS_STATUS + POLL + AREAS_STATUS)


def test_status_telegrams():
    frames = status_frames()
    assert [len(frame.data) for frame in frames] == [8, 52, 8, 68]
    assert all(frame.checksum_valid for frame in frames)
    assert [type(parse_message(frame)) for frame in frames] == [Poll, StateBitmap] * 2


def test_requests_match_openhab_constants():
    assert ACK == bytes.fromhex("6802026800020216")
    assert USED_POINTS_REQUEST == bytes.fromhex("680909687302051000000071241f16")
    assert point_info_request(0x0570) == bytes.fromhex("6809096873020510000570730c7e16")


@pytest.mark.parametrize("address", [-1, 0x0500, 0x0530, 0x056F, 0x05F0, 0xFFFF])
def test_info_request_rejects_addresses_openhab_never_requests(address):
    with pytest.raises(ValueError):
        point_info_request(address)


def test_synthetic_messages():
    assert parse_message(GMSFrame(POLL)) == Poll()
    assert parse_message(GMSFrame(ACK)) == PanelAck()
    assert parse_message(GMSFrame(NOT_USED)) == PointNotUsed()
    assert parse_message(GMSFrame(used_points(0, 0x71, [0, 9, 0x4FF], 160))) == UsedPoints(
        0, (0, 9, 0x4FF)
    )
    assert parse_message(GMSFrame(point_info(0x0570, b"T\xf5r  "))) == PointInfo(
        0x0570, "Tür", b"T\xf5r  ", 0, 0xFE
    )
    disarmed = parse_message(GMSFrame(DISARMED_EVENT))
    assert isinstance(disarmed, PanelEvent) and disarmed.security_relevant
    battery = parse_message(GMSFrame(BATTERY_EVENT))
    assert isinstance(battery, PanelEvent) and not battery.security_relevant


def test_truncated_and_malformed_bodies_are_not_guessed():
    info = GMSFrame(point_info(0x0570, b"Name")).body
    for length in range(len(info)):
        message = parse_message(GMSFrame(build_frame(info[:length])))
        assert not isinstance(message, PointInfo)
    assert parse_records(b"") == ()
    assert isinstance(parse_message(GMSFrame(build_frame(b"\x73\x02\xff\x24\x00"))), UnknownMessage)


def test_corrupted_frame_fails_checksum():
    frame = bytearray(point_info(0x0570, b"Name"))
    frame[-4] ^= 1
    assert not GMSFrame(bytes(frame)).checksum_valid
