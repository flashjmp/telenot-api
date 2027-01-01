"""CLI: send one command to the panel after asking for confirmation."""
import argparse
import asyncio
import sys
from pathlib import Path

from .client import TelenotClient
from .commands import CommandType, clock_frame, command_frame
from .config import TelenotConfig
from .discovery_result import DiscoveryResult
from .exceptions import TelenotError
from .installation import Installation
from .mapping import MappingGroup
from .panel_events import local_now

_NAMES = {
    "disarm": CommandType.DISARM,
    "arm-internal": CommandType.ARM_INTERNAL,
    "arm-external": CommandType.ARM_EXTERNAL,
    "reset-alarm": CommandType.RESET_ALARM,
    "set-clock": CommandType.SET_CLOCK,
}


async def send(
    config: TelenotConfig,
    command: CommandType,
    area: int,
    capture: Path | None = None,
    mapping: tuple[MappingGroup, ...] | None = None,
    installation: Installation | None = None,
) -> None:
    client = TelenotClient(config, mapping=mapping, installation=installation)
    capture_file = capture.open("a", encoding="utf-8") if capture else None

    def log(direction, event):
        if capture_file:
            capture_file.write(f"{event['timestamp']}  {direction}  {event['hex']}\n")
            capture_file.flush()

    ready = asyncio.Event()

    def on_area(event):
        if event["state"] != event["previous_state"]:
            reset = ", RESET NEEDED" if event["reset_needed"] else ""
            print(f"[AREA]  {event['name']}: {event['state']}{reset}")
        if event["area"] == area:
            ready.set()

    client.events.on("raw_stream_data", lambda e: log("RB" if e["backlog"] else "RX", e))
    client.events.on("gms_tx", lambda e: log("TX", e))
    client.events.on("area_changed", on_area)
    client.events.on("command", lambda e: print(f"[COMMAND] {e['command']}: {e['status']}"))
    client.events.on("panel_event", lambda e: print(
        f"[EVENT] {e['action']}  by {e['trigger']}  at {e['panel_time']}"
        + ("  [OLD]" if e["stale"] else "")
    ))
    try:
        await client.connect()
        receiver = asyncio.create_task(client.run())
        try:
            waiter = asyncio.create_task(ready.wait())
            await asyncio.wait(
                {receiver, waiter}, timeout=20, return_when=asyncio.FIRST_COMPLETED
            )
            waiter.cancel()
            if receiver.done():
                await receiver
            await client.execute(command, area)
        finally:
            receiver.cancel()
            await asyncio.gather(receiver, return_exceptions=True)
    finally:
        await client.disconnect()
        if capture_file:
            capture_file.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Send ONE command to the alarm panel"
    )
    parser.add_argument("host", help="IP address or hostname of the TCP-to-serial bridge")
    parser.add_argument("command", choices=_NAMES)
    parser.add_argument("--area", type=int, default=1, help="Sicherungsbereich (default 1)")
    parser.add_argument("--port", type=int, default=1234)
    parser.add_argument(
        "--timezone", help="Panel time zone, e.g. Europe/Berlin (default: this computer's)"
    )
    parser.add_argument("--config", type=Path, help="Your installation file (JSON)")
    parser.add_argument(
        "--discovery", type=Path,
        help="For areas other than 1, unless security_areas in --config lists them",
    )
    parser.add_argument(
        "--immediate", action="store_true",
        help="Do not wait for the panel's next poll (about 3 to 6 s faster)",
    )
    parser.add_argument("--capture", type=Path, help="Append timestamped RX/TX hex to this file")
    args = parser.parse_args(argv)
    command = _NAMES[args.command]
    try:
        config = TelenotConfig(
            host=args.host, port=args.port, enable_commands=True, timezone=args.timezone,
            immediate_commands=args.immediate,
        )
        if command is CommandType.SET_CLOCK:
            now = local_now(config)
            frame, target = clock_frame(now), f"to the current time, now {now:%a %d.%m.%Y %H:%M:%S}"
        else:
            frame, target = command_frame(command, args.area), f"Sicherungsbereich {args.area}"
        installation = Installation.load(args.config) if args.config else Installation()
        mapping = installation.build_mapping(
            DiscoveryResult.load(args.discovery) if args.discovery else None
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print(f"This changes the alarm system at {args.host}:{args.port}.")
    print(f"  {args.command}, {target}:  {frame.hex(' ')}")
    try:
        if input(f"Type '{args.command}' to send it: ").strip() != args.command:
            print("Cancelled. Nothing was sent.")
            return 1
        asyncio.run(
            send(config, command, args.area, args.capture, mapping, installation)
        )
    except EOFError:
        print("\nCancelled. Nothing was sent.")
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted. Check the state at the panel.", file=sys.stderr)
        return 130
    except (TelenotError, OSError) as exc:
        print(f"Failed: {exc}", file=sys.stderr)
        return 1
    if command is CommandType.SET_CLOCK:
        print("Done: the panel accepted the command. Check its time at the keypad.")
    else:
        print("Done: the panel reports the requested state.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
