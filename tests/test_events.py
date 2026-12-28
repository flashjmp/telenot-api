"""Events, security area status and user configuration."""
from datetime import datetime, timedelta, timezone

import pytest
from example import INSTALLATION, MAPPING
from synthetic import FakePanel, event
from test_discovery import AREAS, FAST, INPUTS, NAMES
from test_discovery import run as run_discovery

from telenot_api import EventAction, TelenotClient, TelenotConfig
from telenot_api import panel_events
from telenot_api.protocol import GMSFrame, parse_message
from telenot_api.protocol.records import PanelEvent
from telenot_api.protocol.stream import build_frame


async def test_events_doors_and_reset():  # SYNTHETIC sequence, as recorded in a real alarm
    client, log = TelenotClient(
        TelenotConfig(host="unused", acknowledge=False), MAPPING, INSTALLATION
    ), []
    for name in ("panel_event", "area_changed"):
        client.events.on(name, lambda item, name=name: log.append((name, item)))
    now = datetime.now().replace(microsecond=0)

    async def receive(frame):
        await client._handle_frame(GMSFrame(frame), "")

    def area(value, outputs=()):
        data = bytearray(b"\xff" * 46)
        data[6] = value
        for output in outputs:
            data[(output - 0x0500) // 8] &= ~(1 << output % 8) & 0xFF
        return build_frame(b"\x73\x02\x32\x24\x00\x05\x00\x02" + bytes(data))

    await receive(area(0x9E))
    await receive(event("00 05 32 01 61", now, b"Berechtigung 001"))
    await receive(area(0x9B, [0x0518]))
    await receive(area(0xF3))
    await receive(event("00 05 30 01 e1", now, b"Berechtigung 002"))
    await receive(area(0x96, [0x0511]))
    await receive(area(0x9E))
    steps = [
        (i["state"], i["reset_needed"], i["probable_door"]) for n, i in log if n == "area_changed"
    ]
    assert steps == [
        ("disarmed", False, None), ("externally_armed", False, "Keller"),
        ("alarm", False, "Keller"), ("alarm", True, "Haustür"), ("disarmed", False, "Haustür"),
    ]
    events = [i for n, i in log if n == "panel_event"]
    assert [(e["action"], e["trigger"], e["trigger_id"], e["stale"]) for e in events] == [
        ("externally_armed", "Anna", "Berechtigung 001", False),
        ("disarmed", "Ben", "Berechtigung 002", False),
    ]
    assert client.security_areas["1"].disarmed_contact == "Ben"


@pytest.mark.parametrize("byte,state", [  # SYNTHETIC; a bit is active when 0
    (0b11111110, "disarmed"), (0b11111101, "internally_armed"), (0b11111011, "externally_armed"),
    (0b11110011, "alarm"), (0b11110110, "alarm"), (0b11101110, "disarmed"), (0xFF, "unknown"),
])
async def test_area_state_priority(byte, state):
    client = TelenotClient(TelenotConfig(host="unused", acknowledge=False))
    data = b"\xff" * 6 + bytes((byte,)) + b"\xff" * 39
    payload = b"\x00\x05\x00\x02" + data
    await client._handle_frame(
        GMSFrame(build_frame(b"\x73\x02" + bytes((len(payload), 0x24)) + payload)), ""
    )
    assert client.security_areas["1"].state == state


@pytest.mark.parametrize("payload,action,active,area", [  # SYNTHETIC, codes from openHAB
    ("01 00 06 01 22", EventAction.ALARM, True, 1),
    ("02 00 06 01 a2", EventAction.ALARM, False, 2),
    ("01 00 10 01 22", EventAction.INTRUSION, True, None),
    ("00 00 14 01 33", EventAction.BATTERY_MALFUNCTION, True, None),
    ("00 00 15 01 b3", EventAction.POWER_OUTAGE, False, None),
    ("00 05 3a 01 61", EventAction.EXTERNALLY_ARMED, None, 2),
    ("00 ff ff 01 53", EventAction.RESTART, None, None),
    ("00 00 01 09 99", EventAction.UNKNOWN, None, None),
])
def test_event_codes(payload, action, active, area):
    message = parse_message(GMSFrame(event(payload, datetime(2026, 1, 2, 3, 4, 5))))
    assert isinstance(message, PanelEvent)
    assert (message.action, message.active, message.area) == (action, active, area)
    assert (message.time, message.trigger) == (datetime(2026, 1, 2, 3, 4, 5), "Test")


async def test_system_event_updates_system_state():
    client = TelenotClient(TelenotConfig(host="unused", acknowledge=False))
    when = datetime(2026, 1, 2, 3, 4, 5)
    await client._handle_frame(GMSFrame(event("00 00 15 01 33", when)), "")
    assert client.system_state.power_outage.occurred_at == when
    assert client.system_state.power_outage.set_clear is True


def test_invalid_event_time_is_unknown():
    frame = bytearray(event("00 05 30 01 e1", datetime(2026, 1, 2)))
    frame[17] = 13  # month
    message = parse_message(GMSFrame(build_frame(bytes(frame[4:-2]))))
    assert message.time is None
    assert panel_events.is_stale(message, TelenotConfig(host="unused")) is None


async def test_discovery_skips_old_events_but_stops_on_new_ones():
    now = datetime.now()
    old = event("00 05 32 01 61", now - timedelta(hours=5))
    assert (await run_discovery(FakePanel(INPUTS, AREAS, NAMES, extra=[old]), FAST)).complete
    new = event("00 05 32 01 61", now)
    result = await run_discovery(FakePanel(INPUTS, AREAS, NAMES, extra=[new]), FAST)
    assert not result.complete and "externally_armed" in result.errors[0]


def test_invalid_time_zone_is_rejected():
    with pytest.raises(ValueError):
        TelenotConfig(host="x", timezone="Nowhere/Land")


def test_time_zone_object_is_used_directly():
    zone = timezone(timedelta(hours=5))
    now = panel_events.local_now(TelenotConfig(host="x", timezone=zone))
    assert abs(datetime.now(zone).replace(tzinfo=None) - now) < timedelta(seconds=5)
