"""Platform-neutral domain model aligned with the SmartHome/J Telenot concepts.

These are data containers, not claims that the current protocol decoder populates
all fields yet.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SecurityAreaState(StrEnum):
    UNKNOWN = "unknown"
    DISARMED = "disarmed"
    INTERNALLY_ARMED = "internally_armed"
    EXTERNALLY_ARMED = "externally_armed"
    ALARM = "alarm"
    # Not used as a state: a fault can coexist with any state, see SecurityArea.malfunction.
    MALFUNCTION = "malfunction"


@dataclass(slots=True)
class SecurityArea:
    address: str
    name: str = ""
    state: SecurityAreaState = SecurityAreaState.UNKNOWN
    disarmed: bool | None = None
    internally_armed: bool | None = None
    externally_armed: bool | None = None
    alarm: bool | None = None
    malfunction: bool | None = None
    ready_to_arm_internally: bool | None = None
    ready_to_arm_externally: bool | None = None
    alarm_buzzer: bool | None = None
    disarmed_datetime: datetime | None = None
    disarmed_contact: str | None = None
    internally_armed_datetime: datetime | None = None
    internally_armed_contact: str | None = None
    externally_armed_datetime: datetime | None = None
    externally_armed_contact: str | None = None
    alarm_datetime: datetime | None = None
    alarm_contact: str | None = None
    alarm_set_clear: bool | None = None
    last_updated: datetime = field(default_factory=utc_now)
    attributes: dict[str, object] = field(default_factory=dict)

    @property
    def reset_needed(self) -> bool:
        """Disarmed, but an alarm is still active. The area cannot be armed until
        the alarm is reset. An alarm raised while disarmed looks the same.
        """
        return bool(self.disarmed and self.alarm)


@dataclass(slots=True)
class ReportingArea:
    """Meldebereich (MB), with contact state and disable state."""
    address: str
    name: str = ""
    contact_mb: bool | None = None
    disabled: bool | None = None
    last_updated: datetime = field(default_factory=utc_now)
    attributes: dict[str, object] = field(default_factory=dict)


@dataclass(slots=True)
class ReportingPoint:
    """Meldepunkt (MP)."""
    address: str
    name: str = ""
    contact: bool | None = None
    last_updated: datetime = field(default_factory=utc_now)
    attributes: dict[str, object] = field(default_factory=dict)


@dataclass(slots=True)
class ReportingGroup:
    """Discovery-side reporting group descriptor (openHAB Thing type 'input')."""
    address: str
    name: str = ""
    attributes: dict[str, object] = field(default_factory=dict)


@dataclass(slots=True)
class Output:
    """State of an output, for display only. It can't be switched through this package."""
    address: str
    name: str = ""
    active: bool | None = None
    last_updated: datetime = field(default_factory=utc_now)
    attributes: dict[str, object] = field(default_factory=dict)


@dataclass(slots=True)
class EMAEvent:
    occurred_at: datetime | None = None
    contact: str | None = None
    set_clear: bool | None = None


@dataclass(slots=True)
class SystemState:
    intrusion: EMAEvent = field(default_factory=EMAEvent)
    battery_malfunction: EMAEvent = field(default_factory=EMAEvent)
    power_outage: EMAEvent = field(default_factory=EMAEvent)
    flasher_malfunction: EMAEvent = field(default_factory=EMAEvent)
    horn1_malfunction: EMAEvent = field(default_factory=EMAEvent)
    horn2_malfunction: EMAEvent = field(default_factory=EMAEvent)
    last_updated: datetime = field(default_factory=utc_now)
    attributes: dict[str, object] = field(default_factory=dict)


@dataclass(slots=True)
class AlarmEvent:
    timestamp: datetime
    security_area: str | None
    event_type: str
    source_address: str | None = None
    description: str | None = None
    raw_data: str | None = None

@dataclass(slots=True)
class MappedPoint:
    """Decoded point from a user-configured bitmap mapping."""
    key: str
    group: str
    address: int
    name: str
    state: bool | None = None
    raw_state: bool | None = None
    inverted: bool = False
    last_updated: datetime = field(default_factory=utc_now)
    attributes: dict[str, object] = field(default_factory=dict)
