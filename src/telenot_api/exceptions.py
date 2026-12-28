"""Library-specific exceptions."""


class TelenotError(Exception):
    """Base exception."""


class TelenotConnectionError(TelenotError):
    """TCP connection or stream failure."""


class ProtocolError(TelenotError):
    """Malformed or unsupported protocol data."""


class CommandNotAllowed(TelenotError):
    """The command was refused. Nothing was sent."""


class CommandFailed(TelenotError):
    """The command was not sent in time, was rejected or was not confirmed.

    If ``sent`` is true, the panel may still have carried it out.
    """

    def __init__(self, message: str, sent: bool) -> None:
        super().__init__(message)
        self.sent = sent
