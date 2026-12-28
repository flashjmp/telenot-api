"""Age and description of panel events.

The panel queues events while nobody acknowledges them, so an event can arrive
hours late. Its time stamp is local time without a zone.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .config import TelenotConfig
from .installation import Installation
from .protocol.records import PanelEvent


def local_now(config: TelenotConfig) -> datetime:
    zone = ZoneInfo(config.timezone) if isinstance(config.timezone, str) else config.timezone
    return datetime.now(zone).replace(tzinfo=None)


def is_stale(event: PanelEvent, config: TelenotConfig) -> bool | None:
    """Whether the event is older than ``event_max_age``; None if its time is unknown."""
    if event.time is None:
        return None
    return local_now(config) - event.time > timedelta(seconds=config.event_max_age)


def event_payload(
    event: PanelEvent, telegram: str, timestamp: str, config: TelenotConfig,
    installation: Installation,
) -> dict[str, object]:
    """What listeners of ``panel_event`` receive."""
    return {
        "timestamp": timestamp,
        "action": event.action.value,
        "active": event.active,
        "area": event.area,
        "area_name": installation.security_area_name(event.area) if event.area else None,
        "panel_time": event.time.isoformat() if event.time else None,
        "stale": is_stale(event, config),
        "trigger": installation.trigger_name(event.trigger) if event.trigger else None,
        "trigger_id": event.trigger,
        "security_relevant": event.security_relevant,
        "address": event.address,
        "payload": event.payload.hex(" "),
        "hex": telegram,
    }
