"""CLI: discover configured points and names, and save them as JSON."""
import argparse
import asyncio
import json
import sys
from pathlib import Path

from .config import TelenotConfig
from .discovery import DiscoverySession, DiscoverySettings
from .discovery_result import DiscoveryResult, NameSource, PointType
from .installation import Installation
from .exceptions import TelenotConnectionError
from .protocol.requests import ACK, USED_POINTS_REQUEST, point_info_request

_HEADINGS = (
    (PointType.SECURITY_AREA, "SICHERUNGSBEREICHE"),
    (PointType.REPORTING_AREA, "MELDEBEREICHE"),
    (PointType.REPORTING_GROUP, "MELDEGRUPPEN"),
    (PointType.OUTPUT, "OUTPUTS"),
)


def format_result(result: DiscoveryResult) -> str:
    lines = ["Discovered Telenot system" + ("" if result.complete else " (INCOMPLETE)")]
    for point_type, heading in _HEADINGS:
        points = [p for p in result.of_type(point_type) if not p.unassigned]
        if not points:
            continue
        lines += ["", heading]
        for point in points:
            note = {
                NameSource.PANEL: "",
                NameSource.STATIC_MAPPING: "  [name from your file]",
                NameSource.NONE: "  [no name from panel]",
            }[point.name_source]
            area = ""
            if point_type is PointType.REPORTING_GROUP and point.reporting_area:
                area = f"  -> Meldebereich {point.reporting_area}"
            lines.append(f"  0x{point.position:02X}  {point.label}{area}{note}")
    unassigned = [p for p in result.of_type(PointType.REPORTING_AREA) if p.unassigned]
    if unassigned:
        lines += ["", "PROBABLY UNUSED MELDEBEREICHE (hidden from monitoring)"]
        lines += [f"  0x{p.position:02X}  {p.label}" for p in unassigned]
    if result.unused:
        lines += ["", f"Reported as not used: {len(result.unused)}"]
    if result.errors:
        lines += ["", "ERRORS", *(f"  {error}" for error in result.errors)]
    return "\n".join(lines)


def output_path(path: Path, result: DiscoveryResult) -> Path:
    """Keep an incomplete result from replacing an earlier complete one."""
    return path if result.complete else path.with_name(f"{path.stem}.partial{path.suffix}")


async def discover(
    config: TelenotConfig,
    settings: DiscoverySettings,
    capture: Path | None,
    debug: bool,
    installation: Installation,
) -> DiscoveryResult:
    session = DiscoverySession(config, installation.fallback_names(), settings)
    capture_file = capture.open("a", encoding="utf-8") if capture else None

    def log(direction: str, event: dict) -> None:
        line = f"{event['timestamp']}  {direction}  {event['hex']}"
        if debug:
            print(line)
        if capture_file:
            capture_file.write(line + "\n")
            capture_file.flush()

    session.events.on("raw_stream_data", lambda event: log("RX", event))
    session.events.on("gms_tx", lambda event: log("TX", event))
    session.events.on("progress", print)
    try:
        return await session.run()
    finally:
        if capture_file:
            capture_file.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Discover Telenot points and names (read requests only)"
    )
    parser.add_argument("host", help="IP address or hostname of the TCP-to-serial bridge")
    parser.add_argument("--port", type=int, default=1234)
    parser.add_argument("--config", type=Path, help="Installation file with fallback names")
    parser.add_argument("--output", type=Path, default=Path("discovery.json"))
    parser.add_argument("--capture", type=Path, help="Append timestamped RX/TX hex to this file")
    parser.add_argument("--timeout", type=float, default=900.0, help="Overall limit in seconds")
    parser.add_argument("--debug", action="store_true", help="Print every RX/TX telegram")
    args = parser.parse_args(argv)
    try:
        config = TelenotConfig(host=args.host, port=args.port)
        settings = DiscoverySettings(overall_timeout=args.timeout)
        installation = Installation.load(args.config) if args.config else Installation()
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print("Discovery transmits only these frames:")
    print(f"  acknowledge          {ACK.hex(' ')}")
    print(f"  request used points  {USED_POINTS_REQUEST.hex(' ')}")
    print(f"  request point name   {point_info_request(0).hex(' ')}  (address varies)")
    try:
        result = asyncio.run(
            discover(config, settings, args.capture, args.debug, installation)
        )
    except (TelenotConnectionError, OSError) as exc:
        print(f"Discovery failed: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nStopped. No result saved.", file=sys.stderr)
        return 130
    print("\n" + format_result(result))
    path = output_path(args.output, result)
    try:
        result.save(path)
    except OSError as exc:
        print(f"Could not save {path}: {exc}", file=sys.stderr)
        print(json.dumps(result.to_dict(), ensure_ascii=False))
        return 1
    print(f"\nSaved to {path}")
    return 0 if result.complete else 2


if __name__ == "__main__":
    sys.exit(main())
