"""Discovered points, their JSON form and their use as a live-state mapping."""
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path

from .mapping import MappingGroup, Position

SCHEMA_VERSION = 2

_DEFAULT_AREA_NAME = re.compile(r"Meldebereich \d+")

# Address layout: see docs/protocol-audit.md.
_AREA_BASE = 0x0500
_AREA_POSITION_SHIFT = 0x10  # point IDs count from byte 10, data starts at byte 12
_SECURITY_AREA_BITS = (
    "Unscharf", "Intern scharf", "Extern scharf", "Alarm", "Stoerung",
    "Intern Bereit", "Extern Bereit", "Alarmsummer",
)


# The panel gives several of these points the same name. The meanings are from the address
# table in a compasX export. Other addresses are left as they are.
_POINT_MEANINGS = {
    0x00A8: "Sabotage", 0x00A9: "Sabotage", 0x00AA: "Bedrohung", 0x00AB: "Bedrohung",
    0x00B0: "Deckelkontakt", 0x00B1: "Deckelkontakt Anzeige", 0x00B2: "keine Antwort",
    0x00B4: "Deckelkontakt", 0x00B5: "Deckelkontakt Anzeige", 0x00B6: "keine Antwort",
}

# Derived from the output list of a compasX export and from recordings; the order within
# a group of outputs that switch together is not tested. See docs/protocol-audit.md.
OUTPUT_NAMES = {
    0x0508: "Hauptalarm", 0x0509: "Daueralarm",
    0x050B: "Blitzleuchte", 0x050C: "Sirene 1", 0x050D: "Sirene 2",
    0x0510: "Leser 1 LED grün", 0x0511: "Leser 1 LED rot", 0x0512: "Leser 1 Summer",
    0x0515: "Rücksetzimpuls",
    0x0518: "Leser 2 LED grün", 0x0519: "Leser 2 LED rot", 0x051A: "Leser 2 Summer",
}


def output_label(address: int) -> str:
    name = OUTPUT_NAMES.get(address)
    return f"Output 0x{address:04x}" + (f" {name}" if name else "")


def security_area_positions(number: int, label: str) -> tuple[Position, ...]:
    """The eight status bits of a security area."""
    return tuple(
        Position(0x38 + 8 * number + bit, f"{label} {name}", True)
        for bit, name in enumerate(_SECURITY_AREA_BITS)
    )


class PointType(StrEnum):
    REPORTING_GROUP = "meldegruppe"
    OUTPUT = "output"
    SECURITY_AREA = "sicherungsbereich"
    REPORTING_AREA = "meldebereich"

    @classmethod
    def from_address(cls, address: int) -> "PointType | None":
        if 0x0000 <= address <= 0x04FF:
            return cls.REPORTING_GROUP
        if 0x0500 <= address <= 0x052F:
            return cls.OUTPUT
        if 0x0530 <= address <= 0x056F:
            return cls.SECURITY_AREA
        if 0x0570 <= address <= 0x05EF:
            return cls.REPORTING_AREA
        return None

    @property
    def nameable(self) -> bool:
        """Whether a name request for this type is backed by openHAB."""
        return self in (PointType.REPORTING_GROUP, PointType.REPORTING_AREA)


class NameSource(StrEnum):
    PANEL = "panel"
    STATIC_MAPPING = "static_mapping"  # from the installation file
    NONE = "none"


@dataclass(slots=True)
class DiscoveredPoint:
    """A point the panel reports as used. A security area uses its first bit address.

    ``name`` is the name to display, ``panel_name`` what the panel returned.
    See ``PointInfo`` for ``reporting_area`` and ``security_area_mask``.
    """
    address: int
    type: PointType
    name: str | None = None
    name_source: NameSource = NameSource.NONE
    raw_name: bytes | None = None
    error: str | None = None
    panel_name: str | None = None
    reporting_area: int | None = None
    security_area_mask: int | None = None

    @property
    def has_default_name(self) -> bool:
        """Whether the panel only returned the factory name of a Meldebereich."""
        return self.type is PointType.REPORTING_AREA and bool(
            self.panel_name and _DEFAULT_AREA_NAME.fullmatch(self.panel_name)
        )

    @property
    def unassigned(self) -> bool:
        """A Meldebereich with a factory name and no security area: probably unused."""
        return self.has_default_name and self.security_area_mask == 0xFF

    @property
    def position(self) -> int:
        """Number in the point ID, e.g. 0x80 for address 0x0570."""
        if self.type is PointType.REPORTING_GROUP:
            return self.address
        return self.address - _AREA_BASE + _AREA_POSITION_SHIFT

    @property
    def label(self) -> str:
        """Name to display; panel names that are not unique get their meaning added."""
        if self.name:
            meaning = _POINT_MEANINGS.get(self.address)
            if (
                meaning and self.name_source is NameSource.PANEL
                and meaning.casefold() not in self.name.casefold()
            ):
                return f"{self.name} {meaning}"
            return self.name
        if self.type is PointType.OUTPUT:
            return output_label(self.address)
        if self.type is PointType.SECURITY_AREA:
            return f"Sicherungsbereich {(self.address - 0x0530) // 8 + 1}"
        return f"{self.type.value.capitalize()} 0x{self.address:04x}"


@dataclass(slots=True)
class DiscoveryResult:
    points: dict[int, DiscoveredPoint] = field(default_factory=dict)
    unused: set[int] = field(default_factory=set)
    errors: list[str] = field(default_factory=list)
    complete: bool = False
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def of_type(self, point_type: PointType) -> list[DiscoveredPoint]:
        return [p for _, p in sorted(self.points.items()) if p.type is point_type]

    def to_mapping(self, include_unassigned: bool = False) -> tuple[MappingGroup, ...]:
        """Mapping for ``TelenotClient``. All points are active when their bit is 0."""
        security_areas = tuple(
            position
            for area in self.of_type(PointType.SECURITY_AREA)
            for position in security_area_positions(
                (area.address - 0x0530) // 8 + 1, area.label
            )
        )
        reporting_areas = tuple(
            Position(p.position, p.label, True)
            for p in self.of_type(PointType.REPORTING_AREA)
            if include_unassigned or not p.unassigned
        )
        reporting_groups = tuple(
            Position(p.position, p.label, True) for p in self.of_type(PointType.REPORTING_GROUP)
        )
        return (
            MappingGroup("SICHERUNGSBEREICHE", "SICHERUNGSBEREICHE", 10, "areas", security_areas),
            MappingGroup("MELDEBEREICHE", "MELDEBEREICHE", 10, "areas", reporting_areas),
            MappingGroup("MELDEGRUPPEN", "MELDEGRUPPEN", 12, "groups", reporting_groups),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": SCHEMA_VERSION,
            "created_at": self.created_at,
            "complete": self.complete,
            "points": [
                {
                    "address": f"0x{p.address:04x}",
                    "position": f"0x{p.position:02x}",
                    "type": p.type.value,
                    "name": p.name,
                    "name_source": p.name_source.value,
                    "panel_name": p.panel_name,
                    "raw_name": p.raw_name.hex() if p.raw_name is not None else None,
                    "reporting_area": p.reporting_area,
                    "security_area_mask": (
                        f"0x{p.security_area_mask:02x}"
                        if p.security_area_mask is not None else None
                    ),
                    "unassigned": p.unassigned,
                    "error": p.error,
                }
                for _, p in sorted(self.points.items())
            ],
            "unused": [f"0x{address:04x}" for address in sorted(self.unused)],
            "errors": self.errors,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "DiscoveryResult":
        """Load schema version 1 (release 0.4.0) or 2.

        Raise ``ValueError`` for anything that is not a valid discovery document.
        """
        version = data.get("schema_version") if isinstance(data, dict) else None
        if version not in (1, SCHEMA_VERSION):
            raise ValueError("expected a discovery document with schema_version 1 or 2")
        try:
            result = cls(
                unused={int(address, 16) for address in data["unused"]},
                errors=list(data["errors"]),
                complete=bool(data["complete"]),
                created_at=str(data["created_at"]),
            )
            for item in data["points"]:
                address = int(item["address"], 16)
                point_type = PointType(item["type"])
                if PointType.from_address(address) is not point_type:
                    raise ValueError(f"type and address disagree for {item['address']}")
                raw = item["raw_name"]
                point = DiscoveredPoint(
                    address, point_type, item["name"], NameSource(item["name_source"]),
                    bytes.fromhex(raw) if raw is not None else None, item["error"],
                )
                if version == 1:
                    if point.name_source is NameSource.PANEL:
                        point.panel_name = point.name
                else:
                    mask = item["security_area_mask"]
                    point.panel_name = item["panel_name"]
                    point.reporting_area = item["reporting_area"]
                    point.security_area_mask = int(mask, 16) if mask is not None else None
                result.points[address] = point
        except (KeyError, TypeError) as exc:
            raise ValueError(f"malformed discovery document: {exc!r}") from exc
        return result

    def save(self, path: Path) -> None:
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(temporary, path)

    @classmethod
    def load(cls, path: Path) -> "DiscoveryResult":
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))
