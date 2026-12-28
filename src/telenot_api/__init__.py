"""Public package interface."""

from .client import TelenotClient
from .mapping import MappingGroup, Position
from .commands import CommandType
from .config import TelenotConfig
from .exceptions import CommandFailed, CommandNotAllowed
from .discovery import DiscoverySession, DiscoverySettings
from .discovery_result import (
    OUTPUT_NAMES,
    DiscoveredPoint,
    DiscoveryResult,
    NameSource,
    PointType,
)
from .protocol.records import EventAction
from .installation import Installation, PointSettings
from .models import (
    AlarmEvent,
    MappedPoint,
    Output,
    ReportingArea,
    ReportingGroup,
    ReportingPoint,
    SecurityArea,
    SecurityAreaState,
    SystemState,
)

__all__ = [
    "TelenotClient",
    "MappingGroup",
    "Position",
    "TelenotConfig",
    "CommandType",
    "CommandFailed",
    "CommandNotAllowed",
    "DiscoverySession",
    "DiscoverySettings",
    "DiscoveredPoint",
    "DiscoveryResult",
    "NameSource",
    "OUTPUT_NAMES",
    "EventAction",
    "Installation",
    "PointSettings",
    "PointType",
    "AlarmEvent",
    "MappedPoint",
    "Output",
    "ReportingArea",
    "ReportingGroup",
    "ReportingPoint",
    "SecurityArea",
    "SecurityAreaState",
    "SystemState",
]
