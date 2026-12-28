"""GMS frame classification and mapped bitmap decoding."""
import re
from .base import DecodedMessage
from .stream import GMSFrame
from ..mapping import MappingGroup


class GMSProfile:
    _patterns = {
        "reporting_areas": re.compile(r"^.*6860606873025424000500020(.*?)16$", re.I),
        "reporting_groups": re.compile(r"^689393687302872400000001(.*?)16$", re.I),
    }

    def __init__(self, mapping: tuple[MappingGroup, ...] = ()) -> None:
        self.mapping = mapping

    def classify_hex_message(self, hex_message: str) -> str:
        normalized = re.sub(r"\s+", "", hex_message).lower()
        for message_type, pattern in self._patterns.items():
            if pattern.match(normalized):
                return message_type
        return "unknown"

    def decode_message(self, raw_message: bytes) -> DecodedMessage:
        return DecodedMessage("unknown", raw_message, raw_message.hex(), {})

    def decode_frame(self, frame: GMSFrame) -> list[dict[str, object]]:
        if frame.kind == "unknown":
            return []
        updates: list[dict[str, object]] = []
        # Stop at the end of the bitmap record; a timestamp record follows it.
        bitmap_end = min(8 + frame.data[6], len(frame.data) - 2)
        for group in self.mapping:
            if group.frame_kind != frame.kind:
                continue
            for position in group.positions:
                bit_address = position.hex
                byte_index = group.offset + bit_address // 8
                bit_index = bit_address % 8
                if byte_index >= bitmap_end:
                    continue
                raw_bit = bool(frame.data[byte_index] & (1 << bit_index))
                state = not raw_bit if position.inverted else raw_bit
                updates.append({
                    "key": f"{group.key}:{position.hex:02X}",
                    "group": group.key,
                    "group_name": group.name,
                    "address": position.hex,
                    "name": position.name,
                    "raw": raw_bit,
                    "inverted": position.inverted,
                    "state": state,
                    "frame_kind": frame.kind,
                    "frame_hex": frame.hex,
                    "byte_offset": byte_index,
                    "bit_index": bit_index,
                })
        return updates
