"""The five approved commands: disarm, arm internally, arm externally, reset the alarm
and set the clock.

All are verified on firmware 35.74. The reset and clock frames come from the openHAB
binding 4.3.x. No other command can be built.
``TelenotClient`` decides whether and when one is sent.
"""
import asyncio
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from .exceptions import CommandNotAllowed
from .models import SecurityArea
from .protocol.stream import build_frame


class CommandType(StrEnum):
    DISARM = "disarm"
    ARM_INTERNAL = "arm_internal"
    ARM_EXTERNAL = "arm_external"
    RESET_ALARM = "reset_alarm"
    SET_CLOCK = "set_clock"  # for the whole panel, not for one area


# (address offset within the area, code, SecurityArea flag, value that confirms success)
_COMMANDS = {
    CommandType.DISARM: (0, 0xE1, "disarmed", True),
    CommandType.ARM_INTERNAL: (1, 0x62, "internally_armed", True),
    CommandType.ARM_EXTERNAL: (2, 0x61, "externally_armed", True),
    CommandType.RESET_ALARM: (3, 0x52, "alarm", False),
}


def command_frame(command: CommandType, area: int) -> bytes:
    if command not in _COMMANDS:
        raise ValueError(f"{command} does not address a security area")
    if not 1 <= area <= 8:
        raise ValueError("security area must be between 1 and 8")
    offset, code, *_ = _COMMANDS[command]
    address = 0x0528 + 8 * area + offset
    return build_frame(
        b"\x73\x01\x05\x02\x00" + address.to_bytes(2) + bytes((0x02, code))
    )


def clock_frame(now: datetime) -> bytes:
    """Frame for local time ``now``, with weekday Monday = 0 as in openHAB."""
    if not 2026 <= now.year <= 2099:
        raise ValueError(f"implausible year {now.year}; check this computer's clock")
    return build_frame(b"\x73\x01\x07\x50" + bytes((
        now.year - 2000, now.weekday(), now.month, now.day, now.hour, now.minute, now.second
    )))


def is_done(command: CommandType, area: SecurityArea) -> bool:
    *_, flag, expected = _COMMANDS[command]
    return getattr(area, flag) is expected


def check_allowed(command: CommandType, area: SecurityArea) -> None:
    """Refuse what the area status rules out. Disarming is never refused here."""
    if command is CommandType.DISARM:
        return
    if command is CommandType.RESET_ALARM:
        if not area.reset_needed:
            raise CommandNotAllowed("disarm the area before resetting the alarm")
        return
    if area.alarm:
        raise CommandNotAllowed("the area reports an alarm")
    if not area.disarmed:
        raise CommandNotAllowed("the area is not disarmed")
    ready = (
        area.ready_to_arm_internally if command is CommandType.ARM_INTERNAL
        else area.ready_to_arm_externally
    )
    if not ready:
        raise CommandNotAllowed(
            "the panel is not ready for this arming mode; a contact or motion detector "
            "may be active"
        )


@dataclass(slots=True)
class PendingCommand:
    type: CommandType
    area: int
    future: asyncio.Future
    sent: bool = False  # at least once; the panel may have received it
    accepted: bool = False  # acknowledged by the panel; never sent again after that
    attempts: int = 0
    waiting: bool = False  # sent, and the panel has not answered yet
    sent_at: float = 0.0  # loop time of the last attempt
    answer_time: float = 0.0  # other telegrams may precede the ACK for this long

    def may_be_answered(self, now: float) -> bool:
        """Whether another telegram may only have crossed the command on the way."""
        return self.waiting and now - self.sent_at < self.answer_time
