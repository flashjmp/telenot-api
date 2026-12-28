"""Read-only discovery of configured points and their names.

Transmits only the three frames in ``protocol/requests.py``: at most one per
valid panel telegram, and requests only in reply to a poll. The exchange is
ported from the openHAB binding and verified on firmware 35.74.
"""
import asyncio
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone

from .config import TelenotConfig
from .discovery_result import (
    DiscoveredPoint,
    DiscoveryResult,
    NameSource,
    PointType,
)
from .events import EventBus
from .exceptions import TelenotConnectionError
from .installation import Installation
from .panel_events import event_payload, is_stale
from .protocol import GMSFrame, GMSStreamDecoder, parse_message
from .protocol.records import (
    AREA_BASE,
    INPUT_BASE,
    PanelAck,
    PanelEvent,
    PointInfo,
    PointNotUsed,
    Poll,
    UnknownMessage,
    UsedPoints,
    without_stale_polls,
)
from .protocol.requests import (
    ACK,
    IDLE_BEFORE_SENDING,
    USED_POINTS_REQUEST,
    point_info_request,
)
from .transport import TCPTransport

_USED_POINTS = -1  # pending marker for the used-points request


@dataclass(slots=True, frozen=True)
class DiscoverySettings:
    reply_timeout: float = 15.0
    attempts: int = 3
    overall_timeout: float = 900.0
    idle_before_request: float = IDLE_BEFORE_SENDING

    def __post_init__(self) -> None:
        if self.reply_timeout <= 0 or self.overall_timeout <= 0 or self.attempts < 1:
            raise ValueError("timeouts must be positive and attempts at least 1")


class DiscoverySession:
    """One discovery run on its own connection.

    Events: ``raw_stream_data`` (received bytes), ``gms_tx`` (sent frame),
    ``progress`` (text), ``step`` (names ``done`` and ``total``) and ``panel_event``.
    The panel delivers an event only once, so an event received here will not reach a
    ``TelenotClient``; its ``trigger`` is the panel's own text.
    Connection failure raises ``TelenotConnectionError``; any later problem yields a
    partial result with ``errors`` filled in.
    """

    def __init__(
        self,
        config: TelenotConfig,
        fallback_names: dict[int, str] | None = None,
        settings: DiscoverySettings | None = None,
    ) -> None:
        self.events = EventBus()
        self._config = config
        self._settings = settings or DiscoverySettings()
        self._fallback = fallback_names or {}
        self._transport = TCPTransport(config.host, config.port, config.connect_timeout)
        self._reset()

    def _reset(self) -> None:
        self._result = DiscoveryResult()
        self._decoder = GMSStreamDecoder()
        self._used_blocks: set[int] = set()
        self._queue: deque[int] = deque([_USED_POINTS])
        self._pending: int | None = None
        self._sent_at = 0.0
        self._last_frame = 0.0
        self._idle = 0.0
        self._attempts = 0
        self._stopped = False

    @property
    def _finished(self) -> bool:
        return self._stopped or (self._pending is None and not self._queue)

    async def run(self) -> DiscoveryResult:
        self._reset()
        await self._transport.connect()
        try:
            async with asyncio.timeout(self._settings.overall_timeout):
                for stale in await self._transport.drain_backlog(self._config.read_size):
                    await self._emit_raw(stale)
                self._last_frame = asyncio.get_running_loop().time()
                while not self._finished:
                    await self._receive()
        except TimeoutError:
            self._result.errors.append("overall timeout reached before discovery finished")
        except TelenotConnectionError as exc:
            self._result.errors.append(f"connection lost: {exc}")
        finally:
            await self._transport.disconnect()
        self._finalize()
        return self._result

    async def _emit_raw(self, data: bytes) -> None:
        await self.events.emit("raw_stream_data", {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "byte_count": len(data),
            "bytes": data,
            "hex": data.hex(" "),
        })

    async def _receive(self) -> None:
        silent = asyncio.get_running_loop().time() - self._last_frame
        data = await self._transport.receive(
            self._config.read_size, max(self._config.idle_timeout - silent, 0)
        )
        if not data:
            raise TelenotConnectionError("TCP bridge closed the connection")
        await self._emit_raw(data)
        for frame in without_stale_polls(self._decoder.feed(data)):
            await self._handle(frame)
            if self._finished:
                return

    async def _handle(self, frame: GMSFrame) -> None:
        if not frame.checksum_valid:
            await self._progress(f"ignored frame with invalid checksum: {frame.hex}")
            return
        now = asyncio.get_running_loop().time()
        self._idle, self._last_frame = now - self._last_frame, now
        message = parse_message(frame)
        match message:
            case PanelAck():
                return
            case Poll():
                await self._send(self._next_request() or ACK)
                return
            case UsedPoints():
                self._add_used(message)
            case PointInfo():
                self._add_name(message)
            case PointNotUsed():
                self._mark_unused()
            case PanelEvent():
                await self.events.emit("panel_event", event_payload(
                    message, frame.hex, datetime.now(timezone.utc).isoformat(),
                    self._config, Installation(),
                ))
                text = f"{message.action.value} at {message.time or 'unknown time'}"
                if is_stale(message, self._config):
                    await self._progress(f"skipped old event: {text}")
                elif message.security_relevant:
                    self._result.errors.append(f"stopped: alarm or arming event, {text}")
                    self._stopped = True
                else:
                    await self._progress(f"event: {text}")
            case UnknownMessage():
                await self._progress(f"unrecognised telegram ({message.reason}): {frame.hex}")
        await self._send(ACK)
        if self._used_blocks and isinstance(message, (UsedPoints, PointInfo, PointNotUsed)):
            total = len(self._result.unused) + sum(
                point.type.nameable for point in self._result.points.values()
            )
            open_requests = len(self._queue) + (self._pending is not None)
            await self.events.emit("step", {
                "done": max(total - open_requests, 0), "total": total
            })
        if isinstance(message, PointInfo):
            await self._progress(
                f"0x{message.address:04x}  {message.name}  ({len(self._queue)} remaining)"
            )

    def _next_request(self) -> bytes | None:
        """The request for this poll, or None while a reply is outstanding."""
        now = asyncio.get_running_loop().time()
        if self._pending is not None:
            if now - self._sent_at < self._settings.reply_timeout:
                return None
            if self._attempts >= self._settings.attempts:
                self._give_up(self._pending)
        if self._pending is None:
            if not self._queue:
                return None
        if self._idle < self._settings.idle_before_request:
            return None  # the panel still has telegrams to deliver
        if self._pending is None:
            self._pending = self._queue.popleft()
            self._attempts = 0
        self._attempts += 1
        self._sent_at = now
        if self._pending == _USED_POINTS:
            return USED_POINTS_REQUEST
        return point_info_request(self._pending)

    def _give_up(self, pending: int) -> None:
        self._pending = None
        if pending == _USED_POINTS:
            for base, label in ((INPUT_BASE, "Meldegruppen"), (AREA_BASE, "area")):
                if base not in self._used_blocks:
                    self._result.errors.append(f"no used-points reply for the {label} block")
            return
        self._result.points[pending].error = "no reply to name request"
        self._result.errors.append(f"0x{pending:04x}: no reply to name request")

    def _add_used(self, message: UsedPoints) -> None:
        if message.base in self._used_blocks:
            return
        self._used_blocks.add(message.base)
        for address in message.addresses:
            point_type = PointType.from_address(address)
            if point_type is None:
                continue
            if point_type is PointType.SECURITY_AREA:
                address -= address % 8  # eight status bits per area
            if address in self._result.points:
                continue
            self._result.points[address] = DiscoveredPoint(address, point_type)
            if point_type.nameable:
                self._queue.append(address)
        if self._pending == _USED_POINTS and self._used_blocks == {INPUT_BASE, AREA_BASE}:
            self._pending = None

    def _add_name(self, message: PointInfo) -> None:
        point = self._result.points.get(message.address)
        if point is None and message.address in self._result.unused:
            # A late "not used" reply was attributed to this point; the name wins.
            self._result.unused.discard(message.address)
            point = DiscoveredPoint(message.address, PointType.from_address(message.address))
            self._result.points[message.address] = point
        if point is None:
            self._result.errors.append(f"0x{message.address:04x}: unexpected name reply")
            return
        point.raw_name = message.raw_name
        point.panel_name = message.name or None
        point.name = point.panel_name
        point.reporting_area = message.reporting_area
        point.security_area_mask = message.security_area_mask
        point.name_source = NameSource.PANEL if message.name else NameSource.NONE
        point.error = None if message.name else "panel returned an empty name"
        if self._pending == message.address:
            self._pending = None

    def _mark_unused(self) -> None:
        if self._pending is None or self._pending == _USED_POINTS:
            return
        self._result.points.pop(self._pending, None)
        self._result.unused.add(self._pending)
        self._pending = None

    def _finalize(self) -> None:
        for point in self._result.points.values():
            if not point.type.nameable:
                continue
            if point.name is None:
                point.error = point.error or "name not retrieved"
            elif not point.has_default_name:
                continue
            if point.address in self._fallback:
                point.name = self._fallback[point.address]
                point.name_source = NameSource.STATIC_MAPPING
        self._result.complete = not self._result.errors and self._finished

    async def _send(self, frame: bytes) -> None:
        await self._transport.send(frame)
        await self.events.emit("gms_tx", {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "bytes": frame,
            "hex": frame.hex(" "),
        })

    async def _progress(self, text: str) -> None:
        await self.events.emit("progress", text)
