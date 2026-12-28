"""Unassigned Meldebereiche and older documents. SYNTHETIC data."""
import pytest
from synthetic import FakePanel, point_info
from test_discovery import FAST

from telenot_api import DiscoveryResult, DiscoverySession, TelenotConfig
from telenot_api.discover import format_result


class Panel(FakePanel):
    """Names map to (name, security area mask, Meldebereich)."""

    def _reply(self, frame):
        address = int.from_bytes(frame[9:11])
        if address in self.names and frame[11] == 0x73:
            return [point_info(address, *self.names[address])]
        return super()._reply(frame)


async def discover(names):
    areas = [a for a in names if a >= 0x0500]
    async with Panel([a for a in names if a < 0x0500], areas, names) as panel:
        return await DiscoverySession(TelenotConfig("127.0.0.1", panel.port), settings=FAST).run()


@pytest.mark.parametrize("name,mask,hidden", [
    (b"Meldebereich 16", 0xFF, True), (b"Garage", 0xFF, False), (b"Meldebereich 16", 0xFE, False),
])
async def test_only_default_named_unassigned_areas_are_hidden(name, mask, hidden):
    result = await discover({0x057F: (name, mask, 16)})
    assert result.complete and result.points[0x057F].unassigned is hidden
    for include, count in ((False, 0 if hidden else 1), (True, 1)):
        mapping = result.to_mapping(include_unassigned=include)
        assert len(next(g for g in mapping if g.key == "MELDEBEREICHE").positions) == count
    assert ("PROBABLY UNUSED" in format_result(result)) is hidden


async def test_two_line_name_assignment_and_version_1_document():
    result = await discover({
        0x0019: (b"Fenster Bad     ", 0xFE, 10), 0x00B3: (b"Service-Bedient.Taste", 0xFE, 0),
    })
    assert result.points[0x00B3].name == "Service-Bedient. Taste"
    assert "Fenster Bad  -> Meldebereich 10" in format_result(result)
    document = result.to_dict() | {"schema_version": 1}
    for item in document["points"]:
        for key in ("panel_name", "reporting_area", "security_area_mask", "unassigned"):
            del item[key]
    loaded = DiscoveryResult.from_dict(document)
    assert loaded.points[0x0019].panel_name == "Fenster Bad"
    assert not any(p.unassigned for p in loaded.points.values())
