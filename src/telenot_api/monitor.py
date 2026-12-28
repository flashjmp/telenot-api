"""CLI utility to test the TCP bridge and save a raw GMS capture."""
import argparse
import asyncio
import logging
from pathlib import Path

from . import DiscoveryResult, Installation, TelenotClient, TelenotConfig
from .mapping import MappingGroup


async def monitor(
    config: TelenotConfig,
    capture: Path | None,
    mapping: tuple[MappingGroup, ...] | None = None,
    debug: bool = False,
    installation: Installation | None = None,
) -> None:
    client = TelenotClient(config, mapping=mapping, installation=installation)
    last_status = {}
    capture_file = capture.open("a", encoding="utf-8") if capture else None

    def log(direction, event):
        line = f"{event['timestamp']}  {direction}  {event['hex']}"
        if debug:
            print(line)
        if capture_file:
            # One line per socket read; not asserted to be a protocol frame.
            capture_file.write(line + "\n")
            capture_file.flush()

    def on_raw(event):
        # RB marks telegrams the bridge stored before we connected.
        log("RB" if event["backlog"] else "RX", event)

    def on_change(point):
        print(f"[STATE] {point['timestamp']}  {point['key']}  {point['name']}: {point['state']}")

    def on_area(area):
        status = area["state"] + (", RESET NEEDED" if area["reset_needed"] else "")
        armed = [f for f in ("disarmed", "internally_armed", "externally_armed") if area[f]]
        if last_status.get(area["area"]) != (status, armed):
            door = area["probable_door"]
            print(f"[AREA]  {area['timestamp']}  {area['name']}: {status}"
                  + (f"  (last operated, probably: {door})" if door else ""))
        last_status[area["area"]] = (status, armed)

    def on_event(event):
        state = {None: "", True: " (set)", False: " (cleared)"}[event["active"]]
        age = {None: "  [time unknown]", True: "  [OLD]", False: ""}[event["stale"]]
        parts = [event["area_name"], event["trigger"] and f"by {event['trigger']}",
                 event["panel_time"] and f"at {event['panel_time']}"]
        details = "  ".join(part for part in parts if part)
        print(f"[EVENT] {event['timestamp']}  {event['action']}{state}  {details}{age}")
        if event["action"] == "unknown":
            print(f"        {event['hex']}")

    client.events.on("connection", lambda event: print(f"[connection] {event}"))
    client.events.on("protocol_status", lambda event: print(f"[protocol] {event}"))
    client.events.on("raw_stream_data", on_raw)
    client.events.on("gms_tx", lambda event: log("TX", event))
    client.events.on("panel_event", on_event)
    client.events.on("area_changed", on_area)
    client.events.on("state_changed", on_change)

    try:
        await client.connect()
        mode = "Acknowledging telegrams" if config.acknowledge else "Listening only"
        print(f"Connected. {mode}; press Ctrl+C to stop.")
        await client.run()
    finally:
        await client.disconnect()
        if capture_file:
            capture_file.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Telenot Complex 400H TCP/GMS monitor")
    parser.add_argument("host", help="IP address or hostname of the TCP-to-serial bridge")
    parser.add_argument("--port", type=int, default=1234)
    parser.add_argument("--capture", type=Path, help="Append timestamped hex capture to this file")
    parser.add_argument("--discovery", type=Path, help="Use points from this discovery JSON file")
    parser.add_argument("--config", type=Path, help="Your installation file (JSON)")
    parser.add_argument(
        "--all", action="store_true", help="With --discovery: include probably unused areas"
    )
    parser.add_argument(
        "--listen-only", action="store_true",
        help="Send nothing. States then arrive only if another client acknowledges the panel",
    )
    parser.add_argument("--debug", action="store_true", help="Print every RX/TX telegram")
    args = parser.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO)
    try:
        installation = Installation.load(args.config) if args.config else Installation()
        discovery = DiscoveryResult.load(args.discovery) if args.discovery else None
    except (OSError, ValueError) as exc:
        parser.error(f"cannot load file: {exc}")
    mapping = installation.build_mapping(discovery, include_unassigned=args.all)
    if not args.config and not args.discovery:
        print("No --config or --discovery file: only security area 1 is shown.")
    try:
        config = TelenotConfig(
            host=args.host, port=args.port, acknowledge=not args.listen_only
        )
        asyncio.run(monitor(config, args.capture, mapping, args.debug, installation))
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
