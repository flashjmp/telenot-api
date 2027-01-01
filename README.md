<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/flashjmp/telenot-api/main/docs/images/logo-dark.png">
    <img src="https://raw.githubusercontent.com/flashjmp/telenot-api/main/docs/images/logo.png" width="408" alt="Telenot">
  </picture>
</p>

# Telenot API

**English** | [Deutsch](https://github.com/flashjmp/telenot-api/blob/main/README.de.md)

Standalone asynchronous Python API for the Telenot Complex 400H, firmware **35.74**,
over a TCP-to-serial bridge. No runtime dependencies; independent of Home Assistant.

Points and names are read from the panel. Discovery, monitoring, arming, disarming, alarm
reset and setting the clock are verified on firmware 35.74. The protocol follows the
SmartHome/J openHAB binding 4.3.x, see [Credits](#credits).

> This is an unofficial project, not affiliated with Telenot. It controls an alarm system:
> read [Safety](#safety) first.

## Install

Python 3.11 or newer:

```bash
pip install telenot-api
```

For development, in a clone of the project: `pip install -e ".[dev]"`, then `pytest`.

## Connection

The bridge must be a TCP server set to **9600 baud, 8 data bits, no parity, 1 stop
bit**, with GMS enabled in CompasX. The default port is `1234`; change it with
`--port` or `TelenotConfig(port=...)`. The openHAB documentation uses `4116`.

## Monitoring

```bash
python -m telenot_api.monitor 192.0.2.10 --config telenot.json --capture capture.txt
python -m telenot_api.monitor 192.0.2.10 --discovery discovery.json --config telenot.json
```

The panel sends states only to a client that acknowledges its telegrams, so monitoring
sends that one frame. Use `--listen-only` if another client already acknowledges the
panel; otherwise no states arrive. Only one client should acknowledge at a time.

### Your installation file

`telenot.json` holds everything specific to your system; see
[examples/telenot.json](https://github.com/flashjmp/telenot-api/blob/main/examples/telenot.json).
It works without a discovery result, or adds to one. Mistakes are reported when it is
loaded. **It describes your alarm system, so don't publish it.**

```json
{
  "schema_version": 1,
  "triggers": { "Berechtigung 001": "Anna" },
  "security_areas": { "1": "Haus" },
  "doors": { "Haustür": ["0x0518", "0x0519", "0x051a"] },
  "points": {
    "MELDEBEREICHE:89": { "name": "Fenster Dachboden" },
    "MELDEBEREICHE:85": { "fallback_name": "Terrassentür" },
    "MELDEGRUPPEN:B2": { "hidden": true }
  }
}
```

| Entry | Meaning |
|---|---|
| `points` → `name` | Always used, even if the panel has another name |
| `points` → `fallback_name` | Used only if the panel provides no name of its own |
| `points` → `hidden` | Leaves the point out |
| `points` → `inverted` | Default `true`: the point is active when its bit is 0 |
| `triggers` | Who armed or disarmed, exactly as the panel reports it |
| `security_areas` | Names of the Sicherungsbereiche |
| `doors` | Outputs that switch when the reader at a door is used. Its LEDs and buzzer: `0x0510`–`0x0512` for reader 1, `0x0518`–`0x051a` for reader 2 |

All sections are optional. Point IDs are shown in the monitor output. Without either file,
only the status of Sicherungsbereich 1 is available.

### Security areas and events

`client.security_areas["1"]` has the current `state`: `disarmed`, `internally_armed`,
`externally_armed`, `alarm` or `unknown`. An active alarm outranks the arming state.

`reset_needed` is true if the area is disarmed but its alarm is still active. The area
can't be armed until the alarm is reset.

`area_changed` also has `probable_door`: the door whose outputs were switched at the last
arming or disarming. It was right in all recorded tests, but is `None` if both doors
were used within about 10 seconds. **Don't use it for access decisions.**

`panel_event` reports who did what and when. The panel delivers queued events late, so
**ignore events with `stale` set in automations**, and take the current state from
`security_areas`. The panel reports local time; set `TelenotConfig(timezone=...)` if the
computer uses another zone.

```python
import asyncio
from pathlib import Path
from telenot_api import DiscoveryResult, Installation, TelenotClient, TelenotConfig

async def main():
    installation = Installation.load(Path("telenot.json"))
    mapping = installation.build_mapping(DiscoveryResult.load(Path("discovery.json")))
    client = TelenotClient(TelenotConfig(host="192.0.2.10"), mapping, installation)
    client.events.on("state_changed", lambda p: print(p["name"], p["state"]))
    await client.run_forever()

asyncio.run(main())
```

Events: `connection`, `raw_stream_data`, `gms_frame`, `gms_tx`, `point_update`,
`state_changed`, `area_changed`, `output_changed`, `panel_event`, `command`, `status_received`.
The panel repeats its complete state every 3.4 seconds, so all values are current shortly
after connecting. If no telegram arrives for 60 seconds (`idle_timeout`), `run_forever()`
reconnects. Current values are in `client.mapped_points`, and those of the
outputs in `client.outputs`. `state` is true when a point is active
or open.

## Discovery

```bash
python -m telenot_api.discover 192.0.2.10 --config telenot.json --output discovery.json
```

Discovery **transmits** to the panel, so read [Safety](#safety) first. It requests the
used points, then the names at about 6 seconds each (7 minutes for 64). `--debug` prints every telegram.

Illustrative output:

```text
Discovered Telenot system

SICHERUNGSBEREICHE
  0x40  Sicherungsbereich 1  [no name from panel]

MELDEBEREICHE
  0x80  Haustür Riegel
  0x89  Fenster Dachboden  [name from your file]

MELDEGRUPPEN
  0x00  Haustür Riegel  -> Meldebereich 1

PROBABLY UNUSED MELDEBEREICHE (hidden from monitoring)
  0x8F  Meldebereich 16
```

If the panel only returns `Meldebereich N`, the name from `--config` is used, if any. Areas
that also have no security area are hidden; `monitor --all` shows them.

| Exit code | Meaning |
|---|---|
| 0 | Complete |
| 1 | Connection or file error |
| 2 | Incomplete; saved as `discovery.partial.json`, so a complete file is kept |

### JSON format

```json
{
  "schema_version": 2,
  "created_at": "2026-01-01T12:00:00+00:00",
  "complete": true,
  "points": [
    {
      "address": "0x0570",
      "position": "0x80",
      "type": "meldebereich",
      "name": "Haustür Riegel",
      "name_source": "panel",
      "panel_name": "Haustür Riegel",
      "raw_name": "526965676c...",
      "reporting_area": 1,
      "security_area_mask": "0xfe",
      "unassigned": false,
      "error": null
    }
  ],
  "unused": [],
  "errors": []
}
```

- `address` is the panel address; `position` is the number in the point ID.
- `type` is `meldegruppe`, `meldebereich`, `sicherungsbereich` or `output`.
- `name` is the panel's or your name; `panel_name` is what the panel returned. The panel names
  several contacts of a keypad or reader alike, so the output and the mapping add the
  meaning, for example `Bedient. Adr.01 Deckelkontakt`.
- `reporting_area` is the assigned Meldebereich and `security_area_mask` the security
  areas (bit 0 clear = area 1). Both are interpretations.
- Version 1 files from 0.4.0 still load, but hide no areas.
- `name_source` is `panel`, `static_mapping` (your installation file) or `none`. Fallback names are never
  presented as panel names.

## Commands

All commands are verified on firmware 35.74.

```bash
python -m telenot_api.command 192.0.2.10 arm-internal    # or arm-external, disarm, reset-alarm, set-clock
```

The command shows the frame and sends it only after you type the command's name. In code:

```python
client = TelenotClient(TelenotConfig(host="192.0.2.10", enable_commands=True))
receiver = asyncio.create_task(client.run_forever())
# ... once client.security_areas["1"] has a state:
await client.arm_internally(area=1)
```

`set_clock()` sets the panel to this computer's local time, or to `timezone` in
`TelenotConfig` (`--timezone`). It is only sent when you call it, and only while all known
areas are disarmed without alarm. Success means the panel accepted it; check the time at
the keypad.

- `CommandNotAllowed`: refused, nothing was sent. For example, a contact is open.
- `CommandFailed`: not sent, rejected or not confirmed. If its `sent` flag is true, check
  the panel before trying again.
- Do not await a command inside an event listener; start a separate task.

If the panel does not answer a command, it is sent again, up to three times in total
(`command_attempts`). Commands normally wait for the panel's next poll, up to about 3 seconds.
`TelenotConfig(immediate_commands=True)` or `--immediate` skips that wait, and the panel then
reports the new state after about 0.5 instead of 3.4 seconds. Verified on firmware 35.74 for
arming internally and disarming.

Details and safeguards: [docs/commands.md](https://github.com/flashjmp/telenot-api/blob/main/docs/commands.md).

## Limitations

- Only tested with one Complex 400H, firmware 35.74, with one Sicherungsbereich.
- Points have no state until the first state telegram after connecting.
- Faults follow openHAB and have not been recorded.
- Sicherungsbereiche are found by number only. The meaning of some outputs is derived, see
  [docs/protocol-audit.md](https://github.com/flashjmp/telenot-api/blob/main/docs/protocol-audit.md#outputs). Installers can wire them differently.
- Feature status: [docs/implementation-status.md](https://github.com/flashjmp/telenot-api/blob/main/docs/implementation-status.md).

## Safety

- Monitoring sends only acknowledgements. Discovery also sends two read requests.
- Commands are off by default. Bypass does not exist in the package.
- The panel asks for **no PIN**: anyone who can reach the bridge can disarm the system.
  Restrict access to it, and ask for a code in your own user interface.
- Acknowledging tells the panel its telegrams were received, so queued events may count
  as delivered to this client. Run discovery while disarmed, with no other GMS client connected.
- Discovery stops if a new alarm or arming event arrives. Old queued events are skipped.
- Never expose the bridge to the internet. It is a bidirectional alarm-system interface.

## Credits

Many thanks to the people whose work made this possible:

- **Ronny Grun** ([rogrun](https://github.com/rogrun)) for the Telenot binding of
  [SmartHome/J openHAB](https://github.com/smarthomej/addons). The protocol implementation
  is based on it.
- **Michel Munzert** ([michelde](https://github.com/michelde)) for
  [michelde/telenot](https://github.com/michelde/telenot), the original adapter that this work
  started from.

- **benji2k2** for the logo files, taken from
  [benji2k2/ha_telenot](https://github.com/benji2k2/ha_telenot) (Apache License 2.0).

TELENOT and its logo are trademarks of TELENOT ELECTRONIC GmbH and only identify the supported
alarm system. This project is not affiliated with or endorsed by the company.

## Licence

[Eclipse Public License 2.0](https://github.com/flashjmp/telenot-api/blob/main/LICENSE). The
protocol implementation is ported from the SmartHome/J openHAB binding, which has the same
licence. See [NOTICE](https://github.com/flashjmp/telenot-api/blob/main/NOTICE).
