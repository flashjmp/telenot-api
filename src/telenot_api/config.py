"""Configuration for a Telenot TCP-to-serial bridge."""
from dataclasses import dataclass
from datetime import tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(slots=True, frozen=True)
class TelenotConfig:
    host: str
    port: int = 1234
    connect_timeout: float = 10.0
    reconnect_min_delay: float = 1.0
    reconnect_max_delay: float = 30.0
    enable_commands: bool = False  # allow arming and disarming
    command_timeout: float = 30.0  # seconds to send a command and see it confirmed
    # How often a command is sent if the panel does not answer it. 1 means never repeated.
    command_attempts: int = 3
    # Send commands as soon as the line is quiet instead of waiting for the next poll. The
    # panel then reports the new state after 0.5 s instead of 3.4 s. Repeats wait for a poll.
    immediate_commands: bool = False
    # The panel sends states only to a client that acknowledges its telegrams.
    # Disable only if another client on the same bridge already does so.
    acknowledge: bool = True
    # Reconnect if no valid telegram arrives for this long. The panel polls every 3 s.
    idle_timeout: float = 60.0
    # The panel reports local time. None uses this computer's time zone. A name is
    # looked up on disk; pass a tzinfo object to avoid that in an event loop.
    timezone: str | tzinfo | None = None
    event_max_age: float = 300.0  # seconds until an event counts as stale
    read_size: int = 4096

    def __post_init__(self) -> None:
        if not self.host.strip():
            raise ValueError("host must not be empty")
        if not 1 <= self.port <= 65535:
            raise ValueError("port must be between 1 and 65535")
        if self.connect_timeout <= 0:
            raise ValueError("connect_timeout must be positive")
        if self.reconnect_min_delay <= 0:
            raise ValueError("reconnect_min_delay must be positive")
        if self.reconnect_max_delay < self.reconnect_min_delay:
            raise ValueError("reconnect_max_delay must be >= reconnect_min_delay")
        if self.command_timeout <= 0:
            raise ValueError("command_timeout must be positive")
        if self.command_attempts < 1:
            raise ValueError("command_attempts must be at least 1")
        if self.enable_commands and not self.acknowledge:
            raise ValueError("commands need acknowledge=True; they are sent in reply to a poll")
        if self.event_max_age <= 0:
            raise ValueError("event_max_age must be positive")
        if self.idle_timeout <= 0:
            raise ValueError("idle_timeout must be positive")
        if isinstance(self.timezone, str):
            try:
                ZoneInfo(self.timezone)
            except (ZoneInfoNotFoundError, ValueError, OSError) as exc:
                raise ValueError(f"unknown time zone: {self.timezone}") from exc
        if self.read_size < 1:
            raise ValueError("read_size must be positive")
