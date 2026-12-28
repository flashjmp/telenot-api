"""Discovery against a SYNTHETIC fake panel; not evidence of real panel behaviour."""
import asyncio
import json

import pytest
from example import INSTALLATION
from synthetic import BATTERY_EVENT, DISARMED_EVENT, FakePanel, point_info

from telenot_api import DiscoveryResult, DiscoverySession, DiscoverySettings, TelenotConfig
from telenot_api.discover import format_result, main, output_path
from telenot_api.discovery_result import NameSource
from telenot_api.exceptions import TelenotConnectionError
from telenot_api.protocol.requests import USED_POINTS_REQUEST

INPUTS = [0x0000, 0x0001, 0x0100]
AREAS = [0x0500, 0x0530, 0x0531, 0x0570, 0x0571]
NAMES = {
    0x0000: b"Panel RK", 0x0001: b"Panel MK", 0x0100: b"K\xf5che",
    0x0570: b"Panel Riegel", 0x0571: b"Panel Magnet",
}
FAST = DiscoverySettings(reply_timeout=0.1, attempts=2, overall_timeout=5, idle_before_request=0)


async def run(panel: FakePanel, settings=FAST) -> DiscoveryResult:
    async with panel:
        config = TelenotConfig(host="127.0.0.1", port=panel.port)
        result = await DiscoverySession(config, INSTALLATION.fallback_names(), settings).run()
    assert panel.violations == []
    return result


@pytest.mark.parametrize("mode", ["plain", "split", "combined"])
async def test_full_discovery(mode):
    panel = FakePanel(INPUTS, AREAS, NAMES, mode=mode, extra=[BATTERY_EVENT])
    result = await run(panel)
    assert result.complete and result.errors == []
    assert sorted(result.points) == [0x0000, 0x0001, 0x0100, 0x0500, 0x0530, 0x0570, 0x0571]
    assert {a: result.points[a].name for a in NAMES} == {
        0x0000: "Panel RK", 0x0001: "Panel MK", 0x0100: "Küche",
        0x0570: "Panel Riegel", 0x0571: "Panel Magnet",
    }
    assert all(result.points[a].name_source is NameSource.PANEL for a in NAMES)
    assert result.points[0x0530].name is None
    assert result.points[0x0530].name_source is NameSource.NONE
    assert panel.received.count(USED_POINTS_REQUEST) == 1
    assert len(panel.received) <= panel.polls * 4


async def test_numeric_progress():
    panel, steps = FakePanel(INPUTS, AREAS, NAMES), []
    async with panel:
        session = DiscoverySession(TelenotConfig("127.0.0.1", panel.port), settings=FAST)
        session.events.on("step", steps.append)
        await session.run()
    done = [step["done"] for step in steps]
    assert done == sorted(done) and steps[-1] == {"done": 5, "total": 5}


async def test_silent_bridge_ends_discovery():
    async def serve(reader, writer):
        await reader.read()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    config = TelenotConfig(
        "127.0.0.1", server.sockets[0].getsockname()[1], idle_timeout=0.2
    )
    result = await DiscoverySession(config, settings=FAST).run()
    server.close()
    assert not result.complete and "no valid telegram" in result.errors[0]


async def test_unused_points_are_skipped_in_both_blocks():
    names = {k: v for k, v in NAMES.items() if k not in (0x0001, 0x0570)}
    result = await run(FakePanel(INPUTS, AREAS, names))
    assert result.complete
    assert result.unused == {0x0001, 0x0570}
    assert not result.unused & set(result.points)


async def test_missing_and_empty_names_fall_back_and_say_so():
    result = await run(FakePanel(INPUTS, AREAS, {**NAMES, 0x0571: b"  "}, drop=[0x0000, 0x0100]))
    assert not result.complete
    first = result.points[0x0000]
    assert (first.name, first.name_source) == ("Haustür Riegel", NameSource.STATIC_MAPPING)
    assert first.error == "no reply to name request"
    empty = result.points[0x0571]
    assert (empty.name, empty.name_source) == ("Haustür Kontakt", NameSource.STATIC_MAPPING)
    unmapped = result.points[0x0100]
    assert (unmapped.name, unmapped.name_source) == (None, NameSource.NONE)
    assert "INCOMPLETE" in format_result(result)
    assert "[name from your file]" in format_result(result)


async def test_no_used_points_reply_ends_with_errors():
    panel = FakePanel(INPUTS, AREAS, NAMES, drop=["used"])
    result = await run(panel)
    assert not result.complete and result.points == {} and len(result.errors) == 2
    assert panel.received.count(USED_POINTS_REQUEST) == FAST.attempts


async def test_disconnect_returns_partial_result():
    result = await run(FakePanel(INPUTS, AREAS, NAMES, limit=2))
    assert not result.complete
    assert any("connection lost" in error for error in result.errors)
    assert sum(p.name_source is NameSource.PANEL for p in result.points.values()) == 2


async def test_overall_timeout():
    settings = DiscoverySettings(reply_timeout=10, overall_timeout=0.6, idle_before_request=0)
    result = await run(FakePanel(INPUTS, AREAS, NAMES, drop=["used"]), settings)
    assert any("overall timeout" in error for error in result.errors)


async def test_arming_event_stops_requests():
    panel, events = FakePanel(INPUTS, AREAS, NAMES, extra=[DISARMED_EVENT]), []
    async with panel:
        session = DiscoverySession(TelenotConfig("127.0.0.1", panel.port), settings=FAST)
        session.events.on("panel_event", events.append)
        result = await session.run()
    assert [e["action"] for e in events] == ["disarmed"]
    assert not result.complete and "alarm or arming" in result.errors[0]
    assert USED_POINTS_REQUEST not in panel.received


async def test_corrupt_name_is_never_accepted():
    corrupt = bytearray(point_info(0x0000, b"Wrong"))
    corrupt[-4] ^= 1
    result = await run(FakePanel(INPUTS, AREAS, NAMES, extra=[bytes(corrupt)]))
    assert result.complete and result.points[0x0000].name == "Panel RK"


async def test_repeated_discovery_has_no_duplicates():
    async with FakePanel(INPUTS, AREAS, NAMES) as panel:
        session = DiscoverySession(TelenotConfig("127.0.0.1", panel.port), settings=FAST)
        first, second = await session.run(), await session.run()
    assert first is not second and first.points == second.points
    keys = [(g.key, p.hex) for g in second.to_mapping() for p in g.positions]
    assert len(keys) == len(set(keys)) == 8 + 5


async def test_connection_failure_raises():
    async with FakePanel([], [], {}) as panel:
        port = panel.port
    with pytest.raises(TelenotConnectionError):
        await DiscoverySession(TelenotConfig("127.0.0.1", port), settings=FAST).run()


async def test_json_round_trip_and_partial_path(tmp_path):
    result = await run(FakePanel(INPUTS, AREAS, NAMES))
    path = tmp_path / "discovery.json"
    result.save(path)
    loaded = DiscoveryResult.load(path)
    assert loaded == result and loaded.to_mapping() == result.to_mapping()
    assert output_path(path, result) == path
    result.complete = False
    assert output_path(path, result).name == "discovery.partial.json"


@pytest.mark.parametrize("change", [
    {"schema_version": 99}, {"points": None}, {"points": [{"address": "0x0000"}]},
    {"unused": ["zz"]}, {"schema_version": None},
])
def test_invalid_json_documents_are_rejected(change):
    document = {**DiscoveryResult().to_dict(), **change}
    with pytest.raises(ValueError):
        DiscoveryResult.from_dict(json.loads(json.dumps(document)))


async def test_request_waits_until_the_panel_is_idle():
    settings = DiscoverySettings(overall_timeout=0.7, idle_before_request=5)
    panel = FakePanel(INPUTS, AREAS, NAMES)
    result = await run(panel, settings)
    assert not result.complete and USED_POINTS_REQUEST not in panel.received


async def test_cli(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("telenot_api.discover.DiscoverySettings", lambda **_: FAST)
    output, capture = tmp_path / "result.json", tmp_path / "raw.txt"
    async with FakePanel(INPUTS, AREAS, NAMES) as panel:
        code = await asyncio.to_thread(main, [
            "127.0.0.1", "--port", str(panel.port),
            "--output", str(output), "--capture", str(capture),
        ])
    assert code == 0 and DiscoveryResult.load(output).complete
    assert "0x80  Panel Riegel" in capsys.readouterr().out
    assert "  TX  68 09 09 68" in capture.read_text() and "  RX  " in capture.read_text()
