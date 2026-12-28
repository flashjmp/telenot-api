"""Data model of a point mapping. ``installation.py`` builds it.

The hexadecimal position is a bit address: byte_index = position // 8,
bit_index = position % 8. The configured offset is the start of that bitmap
inside the corresponding GMS telegram.
"""
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Position:
    hex: int
    name: str
    inverted: bool = False


@dataclass(frozen=True, slots=True)
class MappingGroup:
    key: str
    name: str
    offset: int
    frame_kind: str
    positions: tuple[Position, ...]
