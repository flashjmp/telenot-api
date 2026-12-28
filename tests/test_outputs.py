"""Names of ambiguous points and output states. SYNTHETIC data."""
import pytest
from example import INSTALLATION

from telenot_api import (
    OUTPUT_NAMES,
    DiscoveredPoint,
    DiscoveryResult,
    Installation,
    NameSource,
    PointType,
    TelenotClient,
    TelenotConfig,
)
from telenot_api.discover import format_result
from telenot_api.protocol import GMSFrame
from telenot_api.protocol.stream import build_frame


def point(address, name, source=NameSource.PANEL):
    return DiscoveredPoint(
        address, PointType.from_address(address), name, source, panel_name=name
    )


@pytest.mark.parametrize("address,label", [
    (0xA8, "Leser Sabotage"), (0xA9, "Leser Sabotage"),
    (0xAA, "Leser Bedrohung"), (0xAB, "Leser Bedrohung"),
    (0xB0, "Leser Deckelkontakt"), (0xB1, "Leser Deckelkontakt Anzeige"),
    (0xB2, "Leser keine Antwort"), (0xB3, "Leser"),  # the panel names the key itself
    (0xB4, "Leser Deckelkontakt"), (0xB5, "Leser Deckelkontakt Anzeige"),
    (0xB6, "Leser keine Antwort"), (0xB7, "Leser"),
    (0xA7, "Leser"), (0xAC, "Leser"), (0xAF, "Leser"), (0xB8, "Leser"), (0x00, "Leser"),
])
def test_meaning_is_added_only_at_documented_addresses(address, label):
    result = DiscoveryResult({address: point(address, "Leser")}, complete=True)
    groups = next(g for g in result.to_mapping() if g.key == "MELDEGRUPPEN")
    assert groups.positions[0].name == label
    assert f"  {label}" in format_result(result)
    stored = result.to_dict()["points"][0]
    assert stored["name"] == stored["panel_name"] == "Leser"


def test_own_names_are_not_extended():
    result = DiscoveryResult({
        0xA8: point(0xA8, "Leser Sabotage"),
        0xA9: point(0xA9, "Mein Name", NameSource.STATIC_MAPPING),
        0xB0: point(0xB0, "Bedienteil"),
    }, complete=True)
    installation = Installation.from_dict({
        "schema_version": 1, "points": {"MELDEGRUPPEN:B0": {"name": "Klappe"}},
    })
    groups = next(
        g for g in installation.build_mapping(result) if g.key == "MELDEGRUPPEN"
    )
    assert [p.name for p in groups.positions] == ["Leser Sabotage", "Mein Name", "Klappe"]


def area_status(active):
    bits = bytearray(b"\xff" * 46)
    for address in active:
        bits[(address - 0x0500) // 8] &= ~(1 << (address - 0x0500) % 8) & 0xFF
    payload = b"\x00\x05\x00\x02" + bytes(bits)
    return GMSFrame(build_frame(b"\x73\x02" + bytes((len(payload), 0x24)) + payload))


async def test_output_states():
    client = TelenotClient(TelenotConfig(host="unused", acknowledge=False), None, INSTALLATION)
    changes = []
    client.events.on("output_changed", lambda e: changes.append((e["address"], e["active"])))
    await client._handle_frame(area_status({0x0530}), "")
    assert len(client.outputs) == 48 and len(changes) == 48
    assert not any(output.active for output in client.outputs.values())
    changes.clear()
    await client._handle_frame(area_status({0x0508, 0x050C, 0x0533}), "")
    assert changes == [(0x0508, True), (0x050C, True)]
    assert client.outputs["0x050c"].active is True
    assert client.outputs["0x050c"].name == f"Output 0x050c {OUTPUT_NAMES[0x050C]}"
    assert client.outputs["0x0500"].name == "Output 0x0500"
    await client._handle_frame(area_status({0x0508, 0x050C, 0x0533}), "")
    assert len(changes) == 2
