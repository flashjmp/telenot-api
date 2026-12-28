"""Decoding of status telegrams and of every point in the installation file."""
import pytest
from example import INSTALLATION, MAPPING
from test_records import status_frames

from telenot_api import TelenotClient, TelenotConfig
from telenot_api.discovery_result import (
    DiscoveredPoint,
    DiscoveryResult,
    NameSource,
    PointType,
)
from telenot_api.protocol import GMSFrame, GMSProfile
from telenot_api.protocol.stream import build_frame

ENTRIES = [(group, position) for group in MAPPING for position in group.positions]


def bitmap(kind: str, position_byte: int = 0, value: int = 0xFF) -> GMSFrame:
    size, base, code = (30, 0, 1) if kind == "groups" else (46, 0x0500, 2)
    payload = bytearray(b"\x00" + base.to_bytes(2) + bytes((code,)) + b"\xff" * size)
    if position_byte:
        payload[position_byte - 8] = value
    return GMSFrame(build_frame(b"\x73\x02" + bytes((len(payload), 0x24)) + bytes(payload)))


@pytest.mark.parametrize(
    "group,position", ENTRIES, ids=[f"{g.key}-{p.hex:02X}" for g, p in ENTRIES]
)
def test_every_mapping_entry_reads_its_own_bit(group, position):
    byte = group.offset + position.hex // 8
    for raw in (False, True):
        value = 0xFF if raw else 0xFF & ~(1 << position.hex % 8)
        frame = bitmap(group.frame_kind, byte, value)
        updates = {u["key"]: u for u in GMSProfile(MAPPING).decode_frame(frame)}
        update = updates[f"{group.key}:{position.hex:02X}"]
        assert update["raw"] is raw
        assert update["state"] is (raw != position.inverted)


def discovered() -> DiscoveryResult:
    """SYNTHETIC result: the points of the installation file, as if named by the panel."""
    result = DiscoveryResult(complete=True)
    for address, name in INSTALLATION.fallback_names().items():
        result.points[address] = DiscoveredPoint(
            address, PointType.from_address(address), name, NameSource.PANEL
        )
    result.points[0x0530] = DiscoveredPoint(0x0530, PointType.SECURITY_AREA)
    return result


def test_fallback_names():
    names = INSTALLATION.fallback_names()
    assert len(names) == 11 + 10  # B2 is hidden and has no name
    assert names[0x0570] == "Haustür Riegel"
    assert names[0x0000] == "Haustür Riegel"


def test_discovered_mapping_decodes_like_static_mapping():
    static, dynamic = GMSProfile(MAPPING), GMSProfile(discovered().to_mapping())
    compared = 0
    for frame in status_frames():
        old = {u["key"]: (u["name"], u["state"]) for u in static.decode_frame(frame)}
        new = {u["key"]: (u["name"], u["state"]) for u in dynamic.decode_frame(frame)}
        points = {
            k for k in old if k.startswith("MELDEGRUPPEN") or k >= "MELDEBEREICHE:80"
            and k.startswith("MELDEBEREICHE")
        }
        assert {k: old[k] for k in points} == {k: new[k] for k in points}
        compared += len(points)
    assert compared == 11 + 10


def test_security_area_polarity():
    frame = next(f for f in status_frames() if f.kind == "areas")
    updates = GMSProfile(discovered().to_mapping()).decode_frame(frame)
    active = [u["name"] for u in updates if u["group"] == "SICHERUNGSBEREICHE" and u["state"]]
    assert active == [
        f"Sicherungsbereich 1 {name}" for name in ("Unscharf", "Intern Bereit", "Extern Bereit")
    ]


def test_decoding_stops_before_timestamp_record():
    result = DiscoveryResult(
        points={a: DiscoveredPoint(a, PointType.REPORTING_GROUP) for a in (239, 240)}
    )
    frame = next(f for f in status_frames() if f.kind == "groups")
    updates = GMSProfile(result.to_mapping()).decode_frame(frame)
    assert [u["address"] for u in updates] == [239]


async def test_client_ignores_states_from_corrupt_frames():
    client = TelenotClient(TelenotConfig(host="unused", acknowledge=False), MAPPING)
    good = next(f for f in status_frames() if f.kind == "groups").data
    bad = bytearray(good)
    bad[12] ^= 0x01
    chunks = [bytes(bad), good, b""]
    frames, sent = [], []

    class Transport:
        connected = True

        async def drain_backlog(self, size):
            return []

        async def receive(self, size, timeout=None):
            return chunks.pop(0)

        async def send(self, data):
            sent.append(data)

    client.transport = Transport()
    client.events.on("gms_frame", frames.append)
    with pytest.raises(Exception, match="closed the connection"):
        await client.run()
    assert [f["checksum_valid"] for f in frames] == [False, True]
    changed = client.mapped_points["MELDEGRUPPEN:00"]
    assert changed.state is True  # value from the intact frame
    assert sent == []  # listen-only never transmits
