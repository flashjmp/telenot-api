# Panel commands

**Status: all five commands are verified on firmware 35.74.**

Frame: `68 09 09 68 73 01 05 02 00 <address> 02 <code> CS 16`. Address = `0x0528 + 8 × area`
plus the offset below. No PIN is part of any frame.

| Command | Offset | Code | Frame for Sicherungsbereich 1 | Evidence |
|---|---|---|---|---|
| Disarm | 0 | `E1` | `68 09 09 68 73 01 05 02 00 05 30 02 E1 93 16` | Production script, openHAB |
| Arm internally | 1 | `62` | `68 09 09 68 73 01 05 02 00 05 31 02 62 15 16` | Production script, openHAB |
| Arm externally | 2 | `61` | `68 09 09 68 73 01 05 02 00 05 32 02 61 15 16` | Production script, openHAB |
| Reset alarm | 3 | `52` | `68 09 09 68 73 01 05 02 00 05 33 02 52 07 16` | openHAB, verified live |

"Production script" is a private JavaScript service that used the same frames on the test
panel. For the reset, see [alarm-reset.md](alarm-reset.md). The API sends commands on its
existing connection in reply to a poll, as discovery does. For an exception, see
[Immediate sending](#immediate-sending-option).

## Timing

While the panel has telegrams to deliver, it polls again at once after each one. It then
pauses for about 3 seconds. From a recording:

| Command | Sent after | Panel acknowledged | Result |
|---|---|---|---|
| Arm internally | 0.06 s | No | Ignored |
| Arm internally | 3.15 s | After 0.04 s | Armed 3.4 s after sending |
| Disarm | 3.10 s | After 0.04 s | Disarmed 3.4 s after sending |

All 64 name requests of the recorded discovery were also sent after about 3 s. The API
therefore sends only after 2 s without telegrams. None of the eleven commands sent this way
was ignored.

If the panel does not acknowledge a command, the API sends it again, up to three times in
total (`TelenotConfig.command_attempts`). It first waits for a new area status, because the
panel may have acted and only its acknowledgement got lost. A repeat therefore follows about
6.5 s after the attempt before it. Repeating is tested against a simulated panel only.

### Immediate sending (option)

With `TelenotConfig(immediate_commands=True)` or `command --immediate`, the first attempt does
not wait for a poll. It is sent once nothing was received or sent for 0.4 s. The frames and all safeguards below stay the same.

- The panel has 0.5 s to acknowledge. A poll that arrives in this time has probably crossed
  the command and gets no extra acknowledgement.
- If the panel ignores the command, it is repeated as described above, in reply to a poll.

Recorded on firmware 35.74, arming internally and disarming:

| | In reply to a poll (2 commands) | Immediate (6 commands) |
|---|---|---|
| Panel acknowledged after | 0.04–0.06 s | 0.04–0.06 s |
| Panel polled again after | 3.1 s | 0.08–0.10 s |
| New area status after | 3.4 s | 0.49–0.52 s |

So the panel delivers the event and the new state at once if a command arrives during its
pause, but waits for a full pause if the command answers a poll. All six commands were
accepted at the first attempt. **Not recorded:** external arming, reset and clock, commands later
in the pause (all six followed 0.4 s after a status), and a command that crosses a poll.

[benji2k2/ha_telenot](https://github.com/benji2k2/ha_telenot) also sends this way.

## Safeguards

- Off unless `TelenotConfig(enable_commands=True)`.
- Needs an area status received on this connection within the last 15 seconds.
- Arming only if the area is disarmed, has no alarm and reports ready. This is checked
  again when sending. Disarming is not restricted.
- One command at a time. It is repeated only if the panel did not answer at all and the new
  area status still allows it; never after an acknowledgement, a negative reply or a lost
  connection. If the area already has the requested state, nothing is sent.
- Reset only if the area is disarmed with an active alarm.
- If the panel sends anything else before acknowledging, that attempt counts as
  ignored.
- Clock only on request, never on a schedule, and only if all known areas are disarmed
  without alarm. Years outside 2026–2099 are refused.
- Success means the area status shows the requested state. Otherwise `CommandFailed` is
  raised, and its `sent` flag tells whether the panel may still have acted.

## Set the clock

From openHAB (`TelenotCommand.setDateTime`):

`68 0B 0B 68 73 01 07 50 <year> <weekday> <month> <day> <hour> <minute> <second> CS 16`

Local time, year without century, weekday Monday = 0 to Sunday = 6.

Verified once, on a Monday: afterwards date, time and weekday were correct at the keypad,
and the clock was at most 2 s slow. In the panel's own time records, this position is
always `14`, whatever the weekday.

The panel has no status for its clock, so the API can only report that it accepted the
command. The next event shows the panel's time. After the first use on another
panel, check the weekday at the keypad, because time programs may depend on it.

A user interface should ask for a code to disarm, because the panel does not.
