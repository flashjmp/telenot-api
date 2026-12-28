"""The user's installation file."""
import pytest
from example import INSTALLATION

from telenot_api import (
    DiscoveredPoint,
    DiscoveryResult,
    Installation,
    NameSource,
    PointType,
    TelenotClient,
    TelenotConfig,
)



def discovery():
    """SYNTHETIC discovery result."""
    result = DiscoveryResult(complete=True)
    for address, name in (
        (0x0000, "Haustür RK"), (0x0015, "Netz-Stoerung"), (0x00B2, "Service"),
        (0x0570, "Haustür"), (0x0579, "Speicher"), (0x0530, None),
    ):
        result.points[address] = DiscoveredPoint(
            address, PointType.from_address(address), name,
            NameSource.PANEL if name else NameSource.NONE,
        )
    return result


def names(installation, discovery=None, **options):
    return {
        f"{group.key}:{position.hex:02X}": position.name
        for group in installation.build_mapping(discovery, **options)
        for position in group.positions
    }


def make(**sections):
    return Installation.from_dict({"schema_version": 1, **sections})


def test_works_without_discovery():
    result = names(INSTALLATION)
    assert len(result) == 8 + 11 + 10
    assert result["MELDEBEREICHE:85"] == "Terrassentür"
    assert result["MELDEBEREICHE:89"] == "Fenster Dachboden"
    assert result["SICHERUNGSBEREICHE:40"] == "Sicherungsbereich 1 Unscharf"


def test_adds_to_discovery():
    result = names(INSTALLATION, discovery())
    assert result["MELDEBEREICHE:80"] == "Haustür"  # panel name beats fallback_name
    assert result["MELDEBEREICHE:89"] == "Fenster Dachboden"  # name beats everything
    assert result["MELDEGRUPPEN:15"] == "Netz-Stoerung"  # only known to the panel
    assert "MELDEGRUPPEN:B2" not in result


def test_default_panel_name_gives_way_to_fallback_name():
    found = discovery()
    point = found.points[0x0579]
    point.name = point.panel_name = "Meldebereich 10"
    settings = {"MELDEBEREICHE:89": {"fallback_name": "Dachboden"}}
    assert names(make(points=settings), found)["MELDEBEREICHE:89"] == "Dachboden"


def test_point_unknown_to_discovery_is_added_and_can_be_inverted():
    installation = make(points={"meldegruppen:1F0": {"name": "Neu", "inverted": False}})
    group = installation.build_mapping(discovery())[2]
    assert [(p.name, p.inverted) for p in group.positions if p.hex == 0x1F0] == [("Neu", False)]


def test_without_any_file_only_area_1_is_known():
    client = TelenotClient(TelenotConfig(host="unused"))
    assert client._area_numbers == [1]
    assert set(names(Installation())) == {f"SICHERUNGSBEREICHE:{bit:02X}" for bit in range(64, 72)}


def test_security_area_names():
    result = names(make(security_areas={"1": "Haus", "2": "Garage"}))
    assert result["SICHERUNGSBEREICHE:41"] == "Haus Intern scharf"
    assert result["SICHERUNGSBEREICHE:48"] == "Garage Unscharf"


@pytest.mark.parametrize("outputs,door", [
    ([0x0519], "Keller"), ([0x0510, 0x0500], "Haustür"), ([0x0500], None),
    ([0x0510, 0x0518], None),
])
def test_probable_door(outputs, door):
    assert INSTALLATION.probable_door(outputs) == door


@pytest.mark.parametrize("sections,reason", [
    ({"schema_version": 2}, "schema_version"),
    ({"point": {}}, "unknown entries: point"),
    ({"points": []}, "points must be"),
    ({"points": {"MELDEBEREICHE:10": {}}}, "invalid point ID"),
    ({"points": {"FENSTER:80": {}}}, "invalid point ID"),
    ({"points": {"MELDEBEREICHE:80": {}, "meldebereiche:80": {}}}, "listed twice"),
    ({"points": {"MELDEBEREICHE:80": "Tür"}}, "must be a JSON object"),
    ({"points": {"MELDEBEREICHE:80": {"nme": "Tür"}}}, "unknown entries: nme"),
    ({"points": {"MELDEBEREICHE:80": {"name": ""}}}, "non-empty text"),
    ({"points": {"MELDEBEREICHE:80": {"hidden": "yes"}}}, "true or false"),
    ({"triggers": {"Berechtigung 001": 1}}, "non-empty text"),
    ({"security_areas": {"9": "Haus"}}, "from 1 to 8"),
    ({"doors": {"Tür": ["0x0600"]}}, "list of outputs"),
    ({"doors": {"A": ["0x0510"], "B": ["0x0510"]}}, "two doors"),
])
def test_mistakes_are_explained(sections, reason):
    with pytest.raises(ValueError, match=reason):
        make(**sections)


@pytest.mark.parametrize("text", ['{"a": 1,}', '{"a": 1, "a": 2}', "[]"])
def test_broken_json_is_rejected(tmp_path, text):
    path = tmp_path / "telenot.json"
    path.write_text(text)
    with pytest.raises(ValueError):
        Installation.load(path)
