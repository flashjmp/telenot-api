"""High-level asynchronous Telenot client.

Decodes state bitmaps with the active mapping. It transmits the acknowledgement
the panel needs before it sends states (``config.acknowledge``) and, only if
``config.enable_commands`` is set, arming, disarming, reset and clock commands.
Discovery lives in ``discovery.py``.
"""
import asyncio
import logging
from datetime import datetime, timezone

from .commands import (
    CommandType,
    PendingCommand,
    check_allowed,
    clock_frame,
    command_frame,
    is_done,
)
from .config import TelenotConfig
from .events import EventBus
from .exceptions import CommandFailed, CommandNotAllowed, TelenotConnectionError
from .models import (
    EMAEvent,
    MappedPoint,
    Output,
    ReportingArea,
    ReportingGroup,
    ReportingPoint,
    SecurityArea,
    SecurityAreaState,
    SystemState,
)
from .discovery_result import output_label
from .installation import Installation
from .mapping import MappingGroup
from .panel_events import event_payload, local_now
from .protocol import GMSFrame, GMSProfile, GMSStreamDecoder, parse_message
from .protocol.records import (
    Message,
    AREA_BASE,
    EventAction,
    PanelAck,
    PanelEvent,
    PointNotUsed,
    Poll,
    StateBitmap,
    UnknownMessage,
    clear_bits,
    without_stale_polls,
)
from .protocol.requests import ACK, ANSWER_TIME, IDLE_BEFORE_SENDING, QUIET_BEFORE_COMMAND
from .transport import TCPTransport

_LOGGER = logging.getLogger(__name__)
_STATUS_MAX_AGE = 15.0  # seconds; the panel repeats the status every 3.4 s
_POINT_FIELDS = {"key", "group", "address", "name", "state", "raw", "inverted"}


# SecurityArea attributes in bit order; a bit is active when it is 0.
_AREA_FLAGS = (
    "disarmed", "internally_armed", "externally_armed", "alarm", "malfunction",
    "ready_to_arm_internally", "ready_to_arm_externally", "alarm_buzzer",
)


def _area_state(area: SecurityArea) -> SecurityAreaState:
    """An alarm outranks the arming state, which stays visible in the flags."""
    if area.alarm:
        return SecurityAreaState.ALARM
    if area.externally_armed:
        return SecurityAreaState.EXTERNALLY_ARMED
    if area.internally_armed:
        return SecurityAreaState.INTERNALLY_ARMED
    if area.disarmed:
        return SecurityAreaState.DISARMED
    return SecurityAreaState.UNKNOWN


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class TelenotClient:
    """``mapping`` defaults to what ``installation`` defines without discovery.

    To add a discovery result, pass ``installation.build_mapping(discovery)``.
    """

    def __init__(
        self,
        config: TelenotConfig,
        mapping: tuple[MappingGroup, ...] | None = None,
        installation: Installation | None = None,
    ) -> None:
        self.installation = installation or Installation()
        if mapping is None:
            mapping = self.installation.build_mapping()
        # Bits 0x40-0x7F of the areas bitmap hold eight status bits per security area.
        self._area_numbers = sorted({
            position.hex // 8 - 7
            for group in mapping if group.key == "SICHERUNGSBEREICHE"
            for position in group.positions
        }) or [1]
        self.config = config
        self.transport = TCPTransport(config.host, config.port, config.connect_timeout)
        self.events = EventBus()
        self.profile = GMSProfile(mapping=mapping)
        self.stream_decoder = GMSStreamDecoder()
        self.mapped_points: dict[str, MappedPoint] = {}
        self.security_areas: dict[str, SecurityArea] = {}
        self.reporting_areas: dict[str, ReportingArea] = {}
        self.reporting_points: dict[str, ReportingPoint] = {}
        self.reporting_groups: dict[str, ReportingGroup] = {}
        self.outputs: dict[str, Output] = {}
        self.system_state = SystemState()
        self._stopping = asyncio.Event()
        self._command: PendingCommand | None = None
        self._area_seen: dict[int, float] = {}  # loop time of the last status
        self._run_task: asyncio.Task | None = None
        self._last_frame = 0.0  # loop time of the last valid telegram
        self._last_traffic = 0.0  # loop time of the last bytes in either direction
        self._handling = False  # received bytes are being processed

    @property
    def connected(self) -> bool:
        return self.transport.connected

    async def connect(self) -> None:
        await self.transport.connect()
        await self.events.emit("connection", {
            "connected": True, "host": self.config.host, "port": self.config.port
        })

    async def disconnect(self) -> None:
        self._stopping.set()
        await self.transport.disconnect()
        await self.events.emit("connection", {"connected": False})

    async def run(self) -> None:
        """Receive telegrams until stopped or closed.

        Unless ``config.acknowledge`` is off, each valid telegram is answered
        with an ACK, after its listeners have run. A pending command takes the
        place of the ACK for one poll.
        """
        self._run_task = asyncio.current_task()
        self._area_seen.clear()
        try:
            await self._run()
        finally:
            self._run_task = None
            self._area_seen.clear()
            if self._command is not None:
                self._fail_command("connection lost")

    async def _run(self) -> None:
        if not self.connected:
            await self.connect()
        self.stream_decoder = GMSStreamDecoder()
        await self.events.emit("protocol_status", {
            "state": "mapped_read_only",
            "acknowledge": self.config.acknowledge,
        })
        # Telegrams stored by the bridge may be old: report them, but do not
        # decode or acknowledge them.
        for data in await self.transport.drain_backlog(self.config.read_size):
            await self._emit_raw(data, backlog=True)
        self._last_frame = self._last_traffic = asyncio.get_running_loop().time()
        while not self._stopping.is_set():
            silent = asyncio.get_running_loop().time() - self._last_frame
            data = await self.transport.receive(
                self.config.read_size, max(self.config.idle_timeout - silent, 0)
            )
            if not data:
                await self.events.emit("connection", {
                    "connected": False, "reason": "peer_closed"
                })
                raise TelenotConnectionError("TCP bridge closed the connection")
            self._last_traffic = asyncio.get_running_loop().time()
            self._handling = True
            try:
                timestamp = await self._emit_raw(data, backlog=False)
                for frame in without_stale_polls(self.stream_decoder.feed(data)):
                    await self._handle_frame(frame, timestamp)
            finally:
                self._handling = False

    async def _emit_raw(self, data: bytes, backlog: bool) -> str:
        timestamp = _now()
        await self.events.emit("raw_stream_data", {
            "timestamp": timestamp,
            "byte_count": len(data),
            "bytes": data,
            "hex": data.hex(" "),
            "backlog": backlog,
        })
        return timestamp

    async def _handle_frame(self, frame: GMSFrame, timestamp: str) -> None:
        await self.events.emit("gms_frame", {
            "timestamp": timestamp,
            "byte_count": len(frame.data),
            "kind": frame.kind,
            "bytes": frame.data,
            "hex": frame.hex,
            "checksum_valid": frame.checksum_valid,
        })
        if not frame.checksum_valid:
            _LOGGER.warning("Ignoring GMS frame with invalid checksum: %s", frame.hex)
            return
        now = asyncio.get_running_loop().time()
        idle, self._last_frame = now - self._last_frame, now
        message = parse_message(frame)
        self._check_acceptance(message)
        if isinstance(message, PanelAck):
            return
        if isinstance(message, StateBitmap):
            await self._update_points(frame, timestamp)
            if message.base == AREA_BASE:
                await self._update_outputs(message.data, timestamp)
                await self._update_areas(message.data, timestamp)
            await self.events.emit("status_received", {"timestamp": timestamp, "kind": frame.kind})
        elif isinstance(message, PanelEvent):
            await self._report_event(message, frame, timestamp)
        elif isinstance(message, UnknownMessage):
            _LOGGER.warning("Unrecognised telegram (%s): %s", message.reason, frame.hex)
        if (
            isinstance(message, Poll) and idle >= IDLE_BEFORE_SENDING
            and await self._send_command()
        ):
            return
        if isinstance(message, Poll) and self._command and self._command.may_be_answered(now):
            return  # it crossed an immediate command, which answers the poll
        if self.config.acknowledge:
            await self._send(ACK)

    async def _send(self, frame: bytes) -> None:
        self._last_traffic = asyncio.get_running_loop().time()
        await self.transport.send(frame)
        await self.events.emit("gms_tx", {
            "timestamp": _now(), "bytes": frame, "hex": frame.hex(" ")
        })

    async def disarm(self, area: int = 1) -> None:
        await self.execute(CommandType.DISARM, area)

    async def arm_internally(self, area: int = 1) -> None:
        await self.execute(CommandType.ARM_INTERNAL, area)

    async def arm_externally(self, area: int = 1) -> None:
        await self.execute(CommandType.ARM_EXTERNAL, area)

    async def reset_alarm(self, area: int = 1) -> None:
        await self.execute(CommandType.RESET_ALARM, area)

    async def set_clock(self) -> None:
        """Set the panel to this computer's time, or ``config.timezone`` if given.

        Success means only that the panel accepted the command. The panel shows its
        time in the next ``panel_event``.
        """
        await self.execute(CommandType.SET_CLOCK)

    async def execute(self, command: CommandType, area: int = 1) -> None:
        """Send one command and wait until the area status confirms it.
        ``SET_CLOCK`` ignores ``area``; see ``set_clock()``.

        ``run()`` must be active in another task. If the panel does not answer
        the command, it is sent again, up to ``config.command_attempts`` times in
        total. It is never repeated once the panel has answered or the connection
        was lost. Returns at once if the area already has the requested state.
        Raises ``CommandNotAllowed`` if nothing was sent, or ``CommandFailed`` if
        it could not be sent or confirmed.
        """
        if not self.config.enable_commands:
            raise CommandNotAllowed("commands are disabled; set enable_commands=True")
        if self._run_task is None:
            raise CommandNotAllowed("the client is not receiving")
        if asyncio.current_task() is self._run_task:
            raise CommandNotAllowed("start commands in their own task, not in a listener")
        if self._command is not None:
            raise CommandNotAllowed("another command is still in progress")
        if command is CommandType.SET_CLOCK:
            area = 0  # the whole panel
        if self._is_done_or_allowed(command, area):
            return

        future = asyncio.get_running_loop().create_future()
        pending = self._command = PendingCommand(command, area, future)
        try:
            async with asyncio.timeout(self.config.command_timeout):
                if self.config.immediate_commands:
                    await self._send_when_quiet(pending)
                await future
        except TimeoutError:
            reason = (
                "sent, but the panel did not confirm it; check the state at the panel"
                if pending.sent else "the panel did not poll in time; nothing was sent"
            )
            await self._emit_command(pending, "failed")
            raise CommandFailed(reason, pending.sent) from None
        except (CommandFailed, CommandNotAllowed):
            await self._emit_command(pending, "failed")
            raise
        finally:
            if self._command is pending:
                self._command = None
        await self._emit_command(pending, "confirmed")

    def _is_done_or_allowed(self, command: CommandType, area: int) -> bool:
        """True if there is nothing to do; raise ``CommandNotAllowed`` if refused."""
        if command is CommandType.SET_CLOCK:
            for state in map(self._current_area, self._area_numbers):
                if state.alarm or not state.disarmed:
                    raise CommandNotAllowed(
                        f"{state.name} must be disarmed and without alarm to set the clock"
                    )
            return False
        state = self._current_area(area)
        if is_done(command, state):
            return True
        check_allowed(command, state)
        return False

    def _current_area(self, number: int) -> SecurityArea:
        """The area, if its status was received recently on this connection."""
        seen = self._area_seen.get(number)
        if seen is None or asyncio.get_running_loop().time() - seen > _STATUS_MAX_AGE:
            raise CommandNotAllowed(f"no current status for security area {number}")
        return self.security_areas[str(number)]

    async def _send_when_quiet(self, pending: PendingCommand) -> None:
        """First attempt without waiting for a poll, unless a suitable poll comes first."""
        while not pending.sent and not pending.future.done():
            wait = self._last_traffic + QUIET_BEFORE_COMMAND - asyncio.get_running_loop().time()
            if wait > 0 or self._handling:
                await asyncio.sleep(max(wait, 0.01))
                continue
            pending.answer_time = ANSWER_TIME
            try:
                await self._send_command()
            except TelenotConnectionError:
                self._fail_command("connection lost")

    async def _send_command(self) -> bool:
        """Send the pending command, after checking it again."""
        pending = self._command
        if (
            pending is None or pending.accepted or pending.waiting or pending.future.done()
            or not self._status_since_last_attempt(pending)
        ):
            return False
        try:
            if self._is_done_or_allowed(pending.type, pending.area):
                pending.future.set_result(None)
                return False
            frame = (
                clock_frame(local_now(self.config)) if pending.type is CommandType.SET_CLOCK
                else command_frame(pending.type, pending.area)
            )
        except (CommandNotAllowed, ValueError) as exc:
            if pending.sent:
                self._fail_command(f"the panel did not answer, and a repeat was refused: {exc}")
            else:
                pending.future.set_exception(CommandNotAllowed(str(exc)))
            return False
        # Set first: a failed write may still reach the panel.
        pending.sent = pending.waiting = True
        pending.attempts += 1
        if pending.attempts > 1:
            pending.answer_time = 0.0  # repeats answer a poll
        pending.sent_at = asyncio.get_running_loop().time()
        _LOGGER.warning(
            "Sending command %s for area %d (attempt %d of %d)",
            pending.type.value, pending.area, pending.attempts, self.config.command_attempts,
        )
        await self._send(frame)
        await self._emit_command(pending, "sent")
        return True

    def _status_since_last_attempt(self, pending: PendingCommand) -> bool:
        """Repeat only after a newer status: the panel may have acted, and only its
        acknowledgement got lost.
        """
        if not pending.sent:
            return True
        areas = [pending.area] if pending.area else self._area_numbers
        return all(self._area_seen.get(area, 0.0) > pending.sent_at for area in areas)

    def _check_acceptance(self, message: Message) -> None:
        """The panel acknowledges a command it accepts before sending anything else."""
        pending = self._command
        if pending is None or not pending.sent:
            return
        if isinstance(message, PointNotUsed):
            self._fail_command("the panel answered with a negative reply")
        elif isinstance(message, PanelAck):
            pending.accepted, pending.waiting = True, False
        elif pending.waiting and not pending.may_be_answered(self._last_frame):
            pending.waiting = False
            if pending.attempts >= self.config.command_attempts:
                self._fail_command(
                    "the panel did not acknowledge the command and probably ignored it"
                )
        elif (
            pending.accepted and pending.type is CommandType.SET_CLOCK
            and isinstance(message, StateBitmap) and not pending.future.done()
        ):
            pending.future.set_result(None)  # accepted, and no negative reply followed

    def _fail_command(self, reason: str) -> None:
        pending = self._command
        if pending is not None and not pending.future.done():
            advice = "check the state at the panel" if pending.sent else "nothing was sent"
            pending.future.set_exception(CommandFailed(f"{reason}; {advice}", pending.sent))

    async def _emit_command(self, pending: PendingCommand, status: str) -> None:
        await self.events.emit("command", {
            "timestamp": _now(),
            "command": pending.type.value,
            "area": pending.area or None,
            "status": status,
            "sent": pending.sent,
            "attempt": pending.attempts,
        })

    def _area(self, number: int) -> SecurityArea:
        return self.security_areas.setdefault(str(number), SecurityArea(
            address=str(number), name=self.installation.security_area_name(number)
        ))

    async def _update_outputs(self, data: bytes, timestamp: str) -> None:
        """The first six bytes hold the outputs 0x0500-0x052F; active when the bit is 0."""
        active = {AREA_BASE + bit for bit in clear_bits(data[:6])}
        for address in range(AREA_BASE, AREA_BASE + 8 * len(data[:6])):
            key, state = f"0x{address:04x}", address in active
            output = self.outputs.setdefault(key, Output(key, output_label(address)))
            output.last_updated = datetime.now(timezone.utc)
            if output.active != state:
                output.active = state
                await self.events.emit("output_changed", {
                    "timestamp": timestamp, "address": address,
                    "name": output.name, "active": state,
                })

    async def _update_areas(self, data: bytes, timestamp: str) -> None:
        for number in self._area_numbers:
            index = 5 + number  # area 1 is at 0x0530, the seventh byte
            if index >= len(data):
                continue
            area = self._area(number)
            flags = {name: not data[index] >> bit & 1 for bit, name in enumerate(_AREA_FLAGS)}
            changed = any(getattr(area, name) != value for name, value in flags.items())
            armed_flags = _AREA_FLAGS[:3]
            if area.disarmed is not None and any(
                getattr(area, name) != flags[name] for name in armed_flags
            ):
                # An arming device briefly switches its own outputs.
                area.attributes["probable_door"] = self.installation.probable_door(
                    AREA_BASE + bit for bit in clear_bits(data[:6])
                )
            for name, value in flags.items():
                setattr(area, name, value)
            previous, area.state = area.state, _area_state(area)
            area.last_updated = datetime.now(timezone.utc)
            self._area_seen[number] = asyncio.get_running_loop().time()
            pending = self._command
            if (
                pending and pending.sent and pending.area == number
                and not pending.future.done() and is_done(pending.type, area)
            ):
                pending.future.set_result(None)
            if changed:
                await self.events.emit("area_changed", {
                    "timestamp": timestamp,
                    "area": number,
                    "name": area.name,
                    "state": area.state.value,
                    "previous_state": previous.value,
                    "reset_needed": area.reset_needed,
                    "probable_door": area.attributes.get("probable_door"),
                    **flags,
                })

    async def _report_event(
        self, event: PanelEvent, frame: GMSFrame, timestamp: str
    ) -> None:
        _LOGGER.info("Panel event %s: %s", event.action.value, frame.hex)
        trigger = self.installation.trigger_name(event.trigger) if event.trigger else None
        action = event.action.value
        if hasattr(self.system_state, action):
            setattr(self.system_state, action, EMAEvent(event.time, trigger, event.active))
            self.system_state.last_updated = datetime.now(timezone.utc)
        elif event.area in self._area_numbers and hasattr(SecurityArea, f"{action}_datetime"):
            area = self._area(event.area)
            last = getattr(area, f"{action}_datetime")
            if event.time and (last is None or event.time >= last):
                setattr(area, f"{action}_datetime", event.time)
                setattr(area, f"{action}_contact", trigger)
                if event.action is EventAction.ALARM:
                    area.alarm_set_clear = event.active
        await self.events.emit("panel_event", event_payload(
            event, frame.hex, timestamp, self.config, self.installation
        ))

    async def _update_points(self, frame: GMSFrame, timestamp: str) -> None:
        for update in self.profile.decode_frame(frame):
            key = str(update["key"])
            previous = self.mapped_points.get(key)
            point = MappedPoint(
                key=key,
                group=str(update["group"]),
                address=int(update["address"]),
                name=str(update["name"]),
                state=bool(update["state"]),
                raw_state=bool(update["raw"]),
                inverted=bool(update["inverted"]),
                attributes={k: v for k, v in update.items() if k not in _POINT_FIELDS},
            )
            self.mapped_points[key] = point
            changed = previous is None or previous.state != point.state
            payload = {**update, "timestamp": timestamp, "changed": changed}
            await self.events.emit("point_update", payload)
            if changed:
                await self.events.emit("state_changed", payload)

    async def run_forever(self) -> None:
        """Reconnect with exponential backoff; suitable for long-running consumers."""
        delay = self.config.reconnect_min_delay
        while not self._stopping.is_set():
            try:
                await self.connect()
                delay = self.config.reconnect_min_delay
                await self.run()
            except (TelenotConnectionError, OSError) as exc:
                if self._stopping.is_set():
                    break
                _LOGGER.warning("Telenot connection interrupted: %s", exc)
                await self.transport.disconnect()
                await self.events.emit("connection", {
                    "connected": False, "error": str(exc)
                })
                try:
                    await asyncio.wait_for(self._stopping.wait(), timeout=delay)
                except asyncio.TimeoutError:
                    pass
                delay = min(delay * 2, self.config.reconnect_max_delay)

    async def __aenter__(self) -> "TelenotClient":
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        await self.disconnect()
