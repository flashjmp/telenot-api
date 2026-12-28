"""The user's installation file: points, names, people, doors (JSON).

Everything specific to one installation lives in this file, never in the
package. It works without a discovery result, or in addition to one.
See ``telenot.json`` for an example and README.md for the format.
"""
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path

from .discovery_result import DiscoveryResult, NameSource, PointType, security_area_positions
from .mapping import MappingGroup, Position

SCHEMA_VERSION = 1

_POINT_ID = re.compile(r"([A-Z]+):([0-9A-F]{2,3})")
# Group: (byte offset, frame kind, valid positions)
_GROUPS = {
    "SICHERUNGSBEREICHE": (10, "areas", range(0x40, 0x80)),
    "MELDEBEREICHE": (10, "areas", range(0x80, 0x100)),
    "MELDEGRUPPEN": (12, "groups", range(0x000, 0x500)),
}
_OUTPUTS = range(0x0500, 0x0530)


@dataclass(frozen=True, slots=True)
class PointSettings:
    """``name`` always wins; ``fallback_name`` is used if the panel has no real name."""
    name: str | None = None
    fallback_name: str | None = None
    inverted: bool | None = None
    hidden: bool = False


@dataclass(frozen=True, slots=True)
class Installation:
    points: dict[str, PointSettings] = field(default_factory=dict)
    triggers: dict[str, str] = field(default_factory=dict)
    security_areas: dict[int, str] = field(default_factory=dict)
    doors: dict[str, frozenset[int]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> "Installation":
        """Raise ``ValueError`` with a readable reason if the file is invalid."""
        return cls.from_dict(
            json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
        )

    @classmethod
    def from_dict(cls, data: dict) -> "Installation":
        _check_keys(
            data, {"schema_version", "points", "triggers", "security_areas", "doors"}, "the file"
        )
        if data.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(f"schema_version must be {SCHEMA_VERSION}")
        points = {}
        for key, value in _table(data, "points").items():
            point_id = _normalize_id(key)
            if point_id in points:
                raise ValueError(f"point {point_id} is listed twice")
            points[point_id] = _parse_point(point_id, value)
        areas = {}
        for key, name in _table(data, "security_areas").items():
            if key not in {str(number) for number in range(1, 9)}:
                raise ValueError(f"security_areas: {key!r} is not a number from 1 to 8")
            areas[int(key)] = _text(name, f"security_areas {key}")
        return cls(
            points=points,
            triggers={
                key.strip(): _text(name, f"triggers {key!r}")
                for key, name in _table(data, "triggers").items()
            },
            security_areas=areas,
            doors=_parse_doors(_table(data, "doors")),
        )

    def build_mapping(
        self, discovery: DiscoveryResult | None = None, include_unassigned: bool = False
    ) -> tuple[MappingGroup, ...]:
        """Points from the discovery result, if any, combined with this file.

        Without discovery, the status bits of the configured security areas are
        included, or of area 1 if none is configured.
        """
        entries: dict[str, dict[int, Position]] = {group: {} for group in _GROUPS}
        panel_named: set[str] = set()
        if discovery is not None:
            for group in discovery.to_mapping(include_unassigned):
                entries[group.key] = {p.hex: p for p in group.positions}
            panel_named = {
                f"{group}:{point.position:02X}"
                for group, kind in (
                    ("MELDEBEREICHE", PointType.REPORTING_AREA),
                    ("MELDEGRUPPEN", PointType.REPORTING_GROUP),
                )
                for point in discovery.of_type(kind)
                if point.name_source is NameSource.PANEL and not point.has_default_name
            }
        if not entries["SICHERUNGSBEREICHE"]:
            for number in self.security_areas or (1,):
                for position in security_area_positions(number, f"Sicherungsbereich {number}"):
                    entries["SICHERUNGSBEREICHE"][position.hex] = position
        for number, name in self.security_areas.items():
            for position in security_area_positions(number, name):
                if position.hex in entries["SICHERUNGSBEREICHE"]:
                    entries["SICHERUNGSBEREICHE"][position.hex] = position

        for key, settings in self.points.items():
            group, _, number = key.partition(":")
            positions, bit = entries[group], int(number, 16)
            if settings.hidden:
                positions.pop(bit, None)
                continue
            position = positions.get(bit) or Position(bit, key, True)
            name = settings.name
            if name is None and key not in panel_named:
                name = settings.fallback_name
            positions[bit] = replace(
                position,
                name=name or position.name,
                inverted=(
                    position.inverted if settings.inverted is None else settings.inverted
                ),
            )
        return tuple(
            MappingGroup(group, group, offset, kind, tuple(
                position for _, position in sorted(entries[group].items())
            ))
            for group, (offset, kind, _) in _GROUPS.items()
        )

    def fallback_names(self) -> dict[int, str]:
        """Panel address to name, for points whose name the panel does not provide."""
        names = {}
        for key, settings in self.points.items():
            group, _, number = key.partition(":")
            name = settings.fallback_name or settings.name
            if name and group != "SICHERUNGSBEREICHE":
                base = 0x0500 - 0x10 if group == "MELDEBEREICHE" else 0
                names[base + int(number, 16)] = name
        return names

    def trigger_name(self, trigger: str) -> str:
        return self.triggers.get(trigger, trigger)

    def security_area_name(self, number: int) -> str:
        return self.security_areas.get(number, f"Sicherungsbereich {number}")

    def probable_door(self, active_outputs: Iterable[int]) -> str | None:
        """The only door with an active output, or None if there is none or several."""
        active = set(active_outputs)
        doors = [name for name, outputs in self.doors.items() if outputs & active]
        return doors[0] if len(doors) == 1 else None


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        keys = [key for key, _ in pairs]
        raise ValueError(f"listed twice: {next(k for k in keys if keys.count(k) > 1)!r}")
    return result


def _check_keys(data: object, allowed: set[str], where: str) -> None:
    if not isinstance(data, dict):
        raise ValueError(f"{where} must be a JSON object")
    if unknown := set(data) - allowed:
        raise ValueError(f"{where} has unknown entries: {', '.join(sorted(unknown))}")


def _table(data: dict, key: str) -> dict:
    table = data.get(key, {})
    if not isinstance(table, dict):
        raise ValueError(f"{key} must be a JSON object")
    return table


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: expected a non-empty text")
    return value


def _normalize_id(key: str) -> str:
    match = _POINT_ID.fullmatch(key.upper())
    if not match or match[1] not in _GROUPS or int(match[2], 16) not in _GROUPS[match[1]][2]:
        raise ValueError(f"invalid point ID {key!r}; expected for example MELDEBEREICHE:80")
    return f"{match[1]}:{int(match[2], 16):02X}"


def _parse_point(key: str, value: object) -> PointSettings:
    _check_keys(value, {"name", "fallback_name", "inverted", "hidden"}, f"point {key}")
    for flag in ("inverted", "hidden"):
        if flag in value and not isinstance(value[flag], bool):
            raise ValueError(f"point {key}: {flag} must be true or false")
    for text in ("name", "fallback_name"):
        if text in value:
            _text(value[text], f"point {key}: {text}")
    return PointSettings(**value)


def _parse_doors(table: dict) -> dict[str, frozenset[int]]:
    doors: dict[str, frozenset[int]] = {}
    for name, outputs in table.items():
        try:
            addresses = frozenset(int(output, 16) for output in outputs)
        except (TypeError, ValueError):
            addresses = frozenset()
        if not addresses or not all(address in _OUTPUTS for address in addresses):
            raise ValueError(
                f"doors {name!r}: expected a list of outputs from \"0x0500\" to \"0x052f\""
            )
        if any(addresses & other for other in doors.values()):
            raise ValueError(f"doors {name!r}: an output belongs to two doors")
        doors[name] = addresses
    return doors
