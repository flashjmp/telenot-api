"""Monitoring with acknowledgements."""
import asyncio

import pytest
from example import INSTALLATION
from synthetic import AREAS_STATUS, BATTERY_EVENT, DISARMED_EVENT, GROUPS_STATUS, POLL

from telenot_api import TelenotClient, TelenotConfig
from telenot_api.exceptions import TelenotConnectionError
from telenot_api.protocol import GMSFrame
from telenot_api.protocol.requests import ACK
from telenot_api.protocol.stream import build_frame

GROUPS, AREAS = [GROUPS_STATUS], [AREAS_STATUS]


class AckPanel:
    """SYNTHETIC panel with the observed rule: one telegram per acknowledged poll.

    It polls again if a telegram is not acknowledged, then closes when done.
    """

    def __init__(self, telegrams, backlog=b"", idle_polls=3):
        self.telegrams, self.backlog, self.idle_polls = list(telegrams), backlog, idle_polls
        self.received = b""

    async def __aenter__(self):
        self.server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self.config = dict(host="127.0.0.1", port=self.server.sockets[0].getsockname()[1])
        return self

    async def __aexit__(self, *_):
        self.server.close()

    async def _ack(self, reader, timeout=0.4):
        try:
            data = await asyncio.wait_for(reader.readexactly(len(ACK)), timeout)
        except TimeoutError:
            return False
        self.received += data
        return data == ACK

    async def _client(self, reader, writer):
        try:
            if self.backlog:
                writer.write(self.backlog)
            await asyncio.sleep(0.4)
            while self.telegrams and self.idle_polls:
                writer.write(POLL)
                if not await self._ack(reader, 0.05):
                    self.idle_polls -= 1
                    continue
                writer.write(self.telegrams[0])
                if await self._ack(reader):
                    self.telegrams.pop(0)
                else:
                    self.idle_polls -= 1
        except (OSError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()


async def run(panel, **options):
    client, log = None, []
    async with panel:
        client = TelenotClient(TelenotConfig(**panel.config, **options), installation=INSTALLATION)
        for name in ("state_changed", "panel_event", "raw_stream_data", "gms_tx"):
            client.events.on(name, lambda event, name=name: log.append((name, event)))
        with pytest.raises(TelenotConnectionError):
            await asyncio.wait_for(client.run(), 5)
        await client.disconnect()
    return client, log


async def test_states_arrive_and_only_acks_are_sent():
    panel = AckPanel([GROUPS[0], AREAS[0], GROUPS[0], AREAS[0]])
    client, log = await run(panel)
    assert panel.telegrams == []
    assert panel.received == ACK * 8
    assert client.mapped_points["MELDEGRUPPEN:00"].state is True
    assert client.mapped_points["MELDEBEREICHE:80"].state is True
    changes = [event["key"] for name, event in log if name == "state_changed"]
    assert len(changes) == len(set(changes)) == len(client.mapped_points)


async def test_listen_only_sends_nothing():
    panel = AckPanel([GROUPS[0]])
    client, _ = await run(panel, acknowledge=False)
    assert panel.received == b"" and client.mapped_points == {}


async def test_backlog_is_reported_but_neither_decoded_nor_acknowledged():
    client, log = await run(AckPanel([AREAS[0]], backlog=POLL * 255 + GROUPS[0]))
    raw = [event for name, event in log if name == "raw_stream_data"]
    assert sum(e["byte_count"] for e in raw if e["backlog"]) == 255 * 8 + len(GROUPS[0])
    assert not any(key.startswith("MELDEGRUPPEN") for key in client.mapped_points)
    assert sum(name == "gms_tx" for name, _ in log) == 2


async def test_events_are_reported_and_acknowledged():
    panel = AckPanel([DISARMED_EVENT, BATTERY_EVENT])
    _, log = await run(panel)
    events = [event for name, event in log if name == "panel_event"]
    assert [e["security_relevant"] for e in events] == [True, False]
    assert panel.telegrams == []


async def test_invalid_checksum_is_not_acknowledged_but_unknown_telegram_is():
    client, sent = TelenotClient(TelenotConfig(host="unused")), []

    async def send(data):
        sent.append(data)

    client.transport.send = send
    corrupt = bytearray(GROUPS[0])
    corrupt[12] ^= 1
    await client._handle_frame(GMSFrame(bytes(corrupt)), "")
    assert sent == [] and client.mapped_points == {}
    await client._handle_frame(GMSFrame(ACK), "")
    assert sent == []
    await client._handle_frame(GMSFrame(build_frame(b"\x73\x02\x01\x77\x00")), "")
    assert sent == [ACK]


async def test_listener_failure_leaves_telegram_unacknowledged():
    client, sent = TelenotClient(TelenotConfig(host="unused")), []
    client.transport.send = sent.append

    def fail(_):
        raise RuntimeError("listener")

    client.events.on("panel_event", fail)
    with pytest.raises(RuntimeError):
        await client._handle_frame(GMSFrame(DISARMED_EVENT), "")
    assert sent == []


async def test_reconnect_resumes_and_drops_partial_frame():
    connections = 0

    async def serve(reader, writer):
        nonlocal connections
        connections += 1
        await asyncio.sleep(0.35)
        writer.write(GROUPS[0][:20] if connections == 1 else GROUPS[0])
        await writer.drain()
        await asyncio.sleep(0.05)
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    config = TelenotConfig(
        "127.0.0.1", server.sockets[0].getsockname()[1], reconnect_min_delay=0.01
    )
    client, done = TelenotClient(config, installation=INSTALLATION), asyncio.Event()
    client.events.on("state_changed", lambda _: done.set())
    task = asyncio.create_task(client.run_forever())
    await asyncio.wait_for(done.wait(), 5)
    await client.disconnect()
    await asyncio.wait([task], timeout=2)
    server.close()
    assert connections == 2 and task.done()


@pytest.mark.parametrize("telegram", [b"", b"\x68\x02\x02\x68\x40\x02\x00\x16"])
async def test_silent_bridge_is_reconnected(telegram):
    """Neither silence nor telegrams with a wrong checksum keep a connection alive."""
    connections = 0

    async def serve(reader, writer):
        nonlocal connections
        connections += 1
        try:
            while not reader.at_eof():
                writer.write(telegram)
                await writer.drain()
                await asyncio.sleep(0.05)
        except OSError:
            pass

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    client = TelenotClient(TelenotConfig(
        "127.0.0.1", server.sockets[0].getsockname()[1],
        reconnect_min_delay=0.01, idle_timeout=0.2,
    ))
    lost = []
    client.events.on("connection", lambda e: e["connected"] or lost.append(e.get("error")))
    task = asyncio.create_task(client.run_forever())
    async with asyncio.timeout(15):
        while connections < 2:
            await asyncio.sleep(0.02)
    await client.disconnect()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    server.close()
    assert "no valid telegram" in lost[0]


async def test_status_received_follows_the_update():
    client, seen = TelenotClient(TelenotConfig(host="unused", acknowledge=False)), []
    client.events.on(
        "status_received", lambda e: seen.append((e["kind"], client.security_areas["1"].state))
    )
    await client._handle_frame(GMSFrame(AREAS_STATUS), "")
    assert seen == [("areas", "disarmed")]
