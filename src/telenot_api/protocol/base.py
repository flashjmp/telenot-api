"""Result of decoding a telegram."""

from dataclasses import dataclass


@dataclass(slots=True, frozen=True)
class DecodedMessage:
    message_type: str
    raw: bytes
    hex_payload: str
    fields: dict[str, object]
