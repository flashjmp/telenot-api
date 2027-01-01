"""Arming, disarming and reset against a SYNTHETIC panel."""
import asyncio
from datetime import datetime

import pytest
from synthetic import GROUPS_STATUS, NOT_USED, POLL

from telenot_api import (
    CommandFailed,
    CommandNotAllowed,
    CommandType,
    TelenotClient,
    TelenotConfig,
)
from telenot_api import command as cli
from telenot_api.commands import clock_frame, command_frame
from telenot_api.protocol import GMSStreamDecoder
from telenot_api.protocol.requests import ACK
from telenot_api.protocol.stream import build_frame

DISARM, INTERNAL, EXTERNAL, RESET = (
    CommandType.DISARM, CommandType.ARM_INTERNAL, CommandType.ARM_EXTERNAL,
    CommandType.RESET_ALARM,
)
CLOCK = CommandType.SET_CLOCK
NOW = datetime(2026, 12, 28, 15, 4, 5)  # a Monday
# Area status bytes, 0 = active. The first two were captured from the real panel.
READY, INTERNALLY_ARMED, NOT_READY = 0x9E, 0x9D, 0xFE
EXTERNALLY_ARMED, DISARMED_ALARM, ARMED_ALARM = 0x9B, 0x96, 0xF5
EFFECT = {
    command_frame(DISARM, 1): READY,
    command_frame(INTERNAL, 1): INTERNALLY_ARMED,
    command_frame(EXTERNAL, 1): EXTERNALLY_ARMED,
    command_frame(RESET, 1): READY,
    clock_frame(NOW): READY,
}


def status(value: int) -> bytes:
    payload = b"\x00\x05\x00\x02" + b"\xff" * 6 + bytes((value,)) + b"\xff" * 39
    return build_frame(b"\x73\x02" + bytes((len(payload), 0x24)) + payload)


class Panel:
    """Behaves as recorded: after an acknowledged poll it sends a status, polls
    again at once for the next telegram, then pauses. It acknowledges commands
    sent after the pause and ignores those sent in reply to the quick poll.
    """

    def __init__(self, value, reaction="obey", lost=0, lost_acks=0):
        self.value, self.reaction = value, reaction
        self.lost = lost  # commands that never reach the panel
        self.lost_acks = lost_acks  # commands carried out, but the ACK gets lost
        # What happens to a command during the pause: "obey", "ignore", or None if the panel
        # reads it only after its next poll, so that both cross.
        self.unprompted: str | None = None
        self.pause = 0.1
        self.immediate: list[bytes] = []
        self.commands: list[bytes] = []
        self.ignored: list[bytes] = []

    async def __aenter__(self):
        self.server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_):
        self.server.close()

    async def _client(self, reader, writer):
        decoder = GMSStreamDecoder()

        async def ask(telegram):
            writer.write(telegram)
            while not (frames := decoder.feed(await reader.readexactly(1))):
                pass
            return frames[0].data

        async def rest():
            if self.unprompted is None:
                await asyncio.sleep(self.pause)
                return
            try:
                async with asyncio.timeout(self.pause):
                    while True:
                        for frame in decoder.feed(await reader.readexactly(1)):
                            self.immediate.append(frame.data)
                            if self.unprompted == "obey":
                                writer.write(ACK)
                                self.value = EFFECT[frame.data]
            except TimeoutError:
                pass

        await asyncio.sleep(0.3)
        try:
            while True:
                await rest()
                answer = await ask(POLL)
                if answer != ACK:
                    self.commands.append(answer)
                    if self.reaction == "close":
                        return
                    if self.lost:
                        self.lost -= 1
                        continue
                    if self.lost_acks:
                        self.lost_acks -= 1
                    else:
                        writer.write(ACK)
                    if self.reaction == "reject":
                        assert await ask(NOT_USED) == ACK
                    elif self.reaction == "obey":
                        self.value = EFFECT[answer]
                    continue
                assert await ask(status(self.value)) == ACK
                answer = await ask(POLL)
                if answer != ACK:
                    self.ignored.append(answer)
                    continue
                assert await ask(GROUPS_STATUS) == ACK
        except (OSError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()


@pytest.fixture(autouse=True)
def short_pause(monkeypatch):
    monkeypatch.setattr("telenot_api.client.IDLE_BEFORE_SENDING", 0.05)


async def execute(panel, *commands, wait_for_status=True, **options):
    """Run commands in order; return the client, emitted statuses and last error."""
    options = {"enable_commands": True, "command_timeout": 1} | options
    async with panel:
        client = TelenotClient(TelenotConfig("127.0.0.1", panel.port, **options))
        log, seen, error = [], asyncio.Event(), None
        client.events.on("command", lambda e: log.append((e["command"], e["status"])))
        client.events.on("area_changed", lambda _: seen.set())
        await client.connect()
        task = asyncio.create_task(client.run())
        if wait_for_status:
            await asyncio.wait_for(seen.wait(), 3)
        else:
            await asyncio.sleep(0)
        try:
            for command in commands:
                await client.execute(command)
        except (CommandFailed, CommandNotAllowed) as exc:
            error = exc
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await client.disconnect()
    return client, log, error


def test_frames_match_production_script_and_openhab():
    assert command_frame(DISARM, 1) == bytes.fromhex("6809096873010502000530 02E1 93 16")
    assert command_frame(INTERNAL, 1) == bytes.fromhex("6809096873010502000531 0262 15 16")
    assert command_frame(EXTERNAL, 1) == bytes.fromhex("6809096873010502000532 0261 15 16")
    assert command_frame(DISARM, 8)[9:11] == (1320 + 8 * 8).to_bytes(2)
    assert command_frame(RESET, 1) == bytes.fromhex("6809096873010502000533 0252 07 16")
    assert len(CommandType) == 5
    for area in (0, 9):
        with pytest.raises(ValueError):
            command_frame(DISARM, area)


async def test_arm_and_disarm_are_each_sent_once_and_confirmed():
    panel = Panel(READY)
    client, log, error = await execute(panel, INTERNAL, DISARM, EXTERNAL, DISARM)
    assert error is None
    assert panel.commands == [
        command_frame(c, 1) for c in (INTERNAL, DISARM, EXTERNAL, DISARM)
    ]
    assert [s for _, s in log] == ["sent", "confirmed"] * 4
    assert client.security_areas["1"].state == "disarmed"


@pytest.mark.parametrize("value,command,reason", [
    (NOT_READY, INTERNAL, "not ready"), (NOT_READY, EXTERNAL, "not ready"),
    (DISARMED_ALARM, INTERNAL, "alarm"), (INTERNALLY_ARMED, EXTERNAL, "not disarmed"),
])
async def test_impossible_arming_is_refused(value, command, reason):
    panel = Panel(value)
    _, _, error = await execute(panel, command)
    assert isinstance(error, CommandNotAllowed) and reason in str(error)
    assert panel.commands == []


async def test_disarm_works_during_an_alarm():
    panel = Panel(ARMED_ALARM)
    _, _, error = await execute(panel, DISARM)
    assert error is None and panel.commands == [command_frame(DISARM, 1)]


async def test_reset_after_disarming():
    panel = Panel(DISARMED_ALARM)
    client, log, error = await execute(panel, RESET)
    assert error is None and panel.commands == [command_frame(RESET, 1)]
    assert [s for _, s in log] == ["sent", "confirmed"]
    assert client.security_areas["1"].reset_needed is False


@pytest.mark.parametrize("value,refused", [(ARMED_ALARM, True), (READY, False)])
async def test_reset_is_not_sent_while_armed_or_without_alarm(value, refused):
    panel = Panel(value)
    _, _, error = await execute(panel, RESET)
    assert isinstance(error, CommandNotAllowed) is refused
    assert panel.commands == []


async def test_ignored_command_is_reported_after_three_attempts(monkeypatch):
    # Until 1.0.0b1 the first ignored attempt was final.
    monkeypatch.setattr("telenot_api.client.IDLE_BEFORE_SENDING", 0)  # as in 0.8.0
    panel = Panel(READY)
    started = asyncio.get_running_loop().time()
    _, log, error = await execute(panel, INTERNAL, command_timeout=10)
    assert isinstance(error, CommandFailed) and "did not acknowledge" in str(error)
    assert panel.ignored == [command_frame(INTERNAL, 1)] * 3 and panel.commands == []
    assert [s for _, s in log] == ["sent"] * 3 + ["failed"]
    assert asyncio.get_running_loop().time() - started < 3


@pytest.mark.parametrize("command,value", [
    (INTERNAL, READY), (DISARM, EXTERNALLY_ARMED), (RESET, DISARMED_ALARM),
])
async def test_unanswered_command_is_repeated(command, value):
    panel = Panel(value, lost=2)
    _, log, error = await execute(panel, command, command_timeout=5)
    assert error is None and panel.commands == [command_frame(command, 1)] * 3
    assert [s for _, s in log] == ["sent"] * 3 + ["confirmed"]


async def test_unanswered_clock_command_is_repeated(fixed_time):
    panel = Panel(READY, lost=1)
    _, _, error = await execute(panel, CLOCK, command_timeout=5)
    assert error is None and panel.commands == [clock_frame(NOW)] * 2


async def test_attempts_are_configurable():
    panel = Panel(READY, lost=9)
    _, _, error = await execute(panel, INTERNAL, command_attempts=1, command_timeout=5)
    assert isinstance(error, CommandFailed) and error.sent and len(panel.commands) == 1
    with pytest.raises(ValueError, match="command_attempts"):
        TelenotConfig(host="x", command_attempts=0)


async def test_no_repeat_if_only_the_acknowledgement_was_lost():
    panel = Panel(READY, lost_acks=1)
    _, log, error = await execute(panel, INTERNAL, command_timeout=5)
    assert error is None and panel.commands == [command_frame(INTERNAL, 1)]
    assert [s for _, s in log] == ["sent", "confirmed"]


async def test_no_repeat_once_the_status_rules_it_out():
    class Opened(Panel):
        @property
        def value(self):  # a window opens after the first attempt
            return NOT_READY if self.commands else READY

        @value.setter
        def value(self, _):
            pass

    panel = Opened(READY, lost=9)
    _, log, error = await execute(panel, INTERNAL, command_timeout=5)
    assert isinstance(error, CommandFailed) and error.sent and "not ready" in str(error)
    assert panel.commands == [command_frame(INTERNAL, 1)]


def test_clock_frame_matches_openhab():
    # Expected bytes follow TelenotCommand.setDateTime(): weekday Monday = 0.
    assert clock_frame(NOW) == bytes.fromhex("680B0B68 73010750 1A 00 0C 1C 0F 04 05 25 16")
    assert clock_frame(datetime(2027, 1, 3, 0, 0))[9] == 6  # Sunday
    for year in (1970, 2025, 2100):
        with pytest.raises(ValueError, match="implausible"):
            clock_frame(datetime(year, 1, 1))
    with pytest.raises(ValueError):
        command_frame(CLOCK, 1)


@pytest.fixture
def fixed_time(monkeypatch):
    monkeypatch.setattr("telenot_api.client.local_now", lambda _: NOW)


async def test_clock_is_sent_once_and_reported_as_accepted(fixed_time):
    panel = Panel(READY)
    _, log, error = await execute(panel, CLOCK)
    assert error is None and panel.commands == [clock_frame(NOW)]
    assert log == [("set_clock", "sent"), ("set_clock", "confirmed")]


@pytest.mark.parametrize("value", [INTERNALLY_ARMED, EXTERNALLY_ARMED, DISARMED_ALARM])
async def test_clock_is_refused_while_armed_or_in_alarm(fixed_time, value):
    panel = Panel(value)
    _, _, error = await execute(panel, CLOCK)
    assert isinstance(error, CommandNotAllowed) and panel.commands == []


async def test_clock_rejected_by_the_panel(fixed_time):
    panel = Panel(READY, "reject")
    _, _, error = await execute(panel, CLOCK)
    assert isinstance(error, CommandFailed) and "negative reply" in str(error)
    assert len(panel.commands) == 1


async def test_clock_is_not_sent_with_an_implausible_date(monkeypatch):
    monkeypatch.setattr("telenot_api.client.local_now", lambda _: datetime(1970, 1, 1))
    panel = Panel(READY)
    _, _, error = await execute(panel, CLOCK)
    assert isinstance(error, CommandNotAllowed) and panel.commands == []


async def test_requested_state_already_reached_sends_nothing():
    panel = Panel(READY)
    _, log, error = await execute(panel, DISARM)
    assert error is None and panel.commands == [] and log == []


async def test_disabled_by_default():
    assert TelenotConfig(host="x").enable_commands is False
    panel = Panel(INTERNALLY_ARMED)
    _, _, error = await execute(panel, DISARM, enable_commands=False)
    assert isinstance(error, CommandNotAllowed) and panel.commands == []
    with pytest.raises(ValueError):
        TelenotConfig(host="x", enable_commands=True, acknowledge=False)


async def test_no_command_without_status_or_connection():
    _, _, error = await execute(Panel(READY), DISARM, wait_for_status=False)
    assert isinstance(error, CommandNotAllowed) and "status" in str(error)
    client = TelenotClient(TelenotConfig(host="x", enable_commands=True))
    with pytest.raises(CommandNotAllowed, match="not receiving"):
        await client.disarm()


async def test_outdated_status_is_refused(monkeypatch):
    monkeypatch.setattr("telenot_api.client._STATUS_MAX_AGE", -1)
    panel = Panel(INTERNALLY_ARMED)
    _, _, error = await execute(panel, DISARM)
    assert isinstance(error, CommandNotAllowed) and panel.commands == []


@pytest.fixture
def short_times(monkeypatch):
    monkeypatch.setattr("telenot_api.client.QUIET_BEFORE_COMMAND", 0.03)
    monkeypatch.setattr("telenot_api.client.ANSWER_TIME", 0.05)


@pytest.mark.parametrize("command,value", [
    (INTERNAL, READY), (DISARM, EXTERNALLY_ARMED), (RESET, DISARMED_ALARM),
])
async def test_immediate_command_does_not_wait_for_a_poll(short_times, command, value):
    panel = Panel(value)
    panel.unprompted, panel.pause = "obey", 0.4
    _, log, error = await execute(panel, command, immediate_commands=True, command_timeout=3)
    assert error is None
    assert panel.immediate == [command_frame(command, 1)] and panel.commands == []
    assert [s for _, s in log] == ["sent", "confirmed"]


async def test_immediate_clock_command(short_times, fixed_time):
    panel = Panel(READY)
    panel.unprompted, panel.pause = "obey", 0.4
    _, _, error = await execute(panel, CLOCK, immediate_commands=True, command_timeout=3)
    assert error is None and panel.immediate == [clock_frame(NOW)]


async def test_ignored_immediate_command_is_repeated_as_answer_to_a_poll(short_times):
    panel = Panel(READY)
    panel.unprompted, panel.pause = "ignore", 0.2
    _, log, error = await execute(panel, INTERNAL, immediate_commands=True, command_timeout=5)
    assert error is None
    assert panel.immediate == panel.commands == [command_frame(INTERNAL, 1)]
    assert [s for _, s in log] == ["sent", "sent", "confirmed"]


async def test_immediate_command_that_crosses_a_poll_is_not_repeated(monkeypatch):
    monkeypatch.setattr("telenot_api.client.QUIET_BEFORE_COMMAND", 0.03)
    panel = Panel(READY)
    _, log, error = await execute(panel, INTERNAL, immediate_commands=True, command_timeout=3)
    assert error is None and panel.commands == [command_frame(INTERNAL, 1)]
    assert [s for _, s in log] == ["sent", "confirmed"]


async def test_commands_wait_for_a_poll_by_default(short_times):
    assert TelenotConfig(host="x").immediate_commands is False
    panel = Panel(READY)
    panel.unprompted = "obey"
    _, _, error = await execute(panel, INTERNAL, command_timeout=3)
    assert error is None and panel.immediate == []
    assert panel.commands == [command_frame(INTERNAL, 1)]


async def test_impossible_immediate_arming_is_refused(short_times):
    panel = Panel(NOT_READY)
    panel.unprompted = "obey"
    _, _, error = await execute(panel, INTERNAL, immediate_commands=True)
    assert isinstance(error, CommandNotAllowed) and panel.immediate == panel.commands == []


@pytest.mark.parametrize("reaction,text", [
    ("ignore", "did not confirm"), ("reject", "negative reply"), ("close", "connection lost"),
])
async def test_answered_command_is_never_repeated(reaction, text):
    panel = Panel(READY, reaction)
    _, log, error = await execute(panel, INTERNAL)
    assert isinstance(error, CommandFailed) and error.sent and text in str(error)
    assert panel.commands == [command_frame(INTERNAL, 1)]
    assert [s for _, s in log] == ["sent", "failed"]


async def test_readiness_is_checked_again_when_sending():
    panel = Panel(READY)
    async with panel:
        client = TelenotClient(
            TelenotConfig("127.0.0.1", panel.port, enable_commands=True, command_timeout=1)
        )
        seen = asyncio.Event()
        client.events.on("area_changed", lambda _: seen.set())
        task = asyncio.create_task(client.run())
        await asyncio.wait_for(seen.wait(), 3)
        order = asyncio.create_task(client.arm_internally())
        await asyncio.sleep(0)
        client.security_areas["1"].ready_to_arm_internally = False
        with pytest.raises(CommandNotAllowed, match="not ready"):
            await order
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await client.disconnect()
    assert panel.commands == []


async def test_second_command_and_listener_calls_are_refused():
    panel, errors = Panel(READY, "ignore"), []
    async with panel:
        client = TelenotClient(
            TelenotConfig("127.0.0.1", panel.port, enable_commands=True, command_timeout=0.3)
        )
        seen = asyncio.Event()

        async def listener(_):
            try:
                await client.arm_internally()
            except CommandNotAllowed as exc:
                errors.append(str(exc))
            seen.set()

        client.events.on("area_changed", listener)
        task = asyncio.create_task(client.run())
        await asyncio.wait_for(seen.wait(), 3)
        first = asyncio.create_task(client.arm_internally())
        await asyncio.sleep(0)
        with pytest.raises(CommandNotAllowed, match="in progress"):
            await client.arm_externally()
        with pytest.raises(CommandFailed):
            await first
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await client.disconnect()
    assert "listener" in errors[0]
    assert panel.commands == [command_frame(INTERNAL, 1)]


async def test_cli_needs_typed_confirmation(monkeypatch, capsys):
    async with Panel(READY) as panel:
        arguments = ["127.0.0.1", "arm-internal", "--port", str(panel.port)]
        monkeypatch.setattr("builtins.input", lambda _: "yes")
        assert await asyncio.to_thread(cli.main, arguments) == 1
        assert panel.commands == []
        monkeypatch.setattr("builtins.input", lambda _: "arm-internal")
        assert await asyncio.to_thread(cli.main, arguments) == 0
        assert panel.commands == [command_frame(INTERNAL, 1)]
    assert "Done" in capsys.readouterr().out
