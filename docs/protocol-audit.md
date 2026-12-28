# Protocol notes

Status labels: **captured** = seen in recordings from a real panel, which
are not published because they describe an alarm system; **openHAB** = ported from the SmartHome/J
source and not yet seen on this panel.

## Does the panel transmit configured names?

Yes. openHAB's `UsedContactInfoMessage.java` and `UsedMbMessage.java` extract the name
as text from the panel's reply. Verified on firmware 35.74: 64 of 64 names were read.

## Frame and records

`68 LEN LEN 68 <body> CS 16`, where `CS` is the sum of the body bytes modulo 256.
Captured: every recorded frame matches. Data bodies are `73 02` followed by records of
`[length][type][payload]`. The payload of a type `24` record is
`00 <address, 2 bytes> <kind> <bitmap>`, least significant bit first.

## Discovery exchange

| Direction | Frame | Meaning | Status |
|---|---|---|---|
| Panel → API | `68 02 02 68 40 02 42 16` | Poll (SEND_NORM) | captured |
| API → panel | `68 02 02 68 00 02 02 16` | Acknowledge | captured |
| API → panel | `68 09 09 68 73 02 05 10 00 00 00 71 24 1F 16` | Request used points | captured |
| Panel → API | type `24`, address `0000`, kind `71` | Used inputs, 0 = used | captured |
| Panel → API | type `24`, address `0500`, kind `72` | Used outputs, SB and MB, 0 = used | captured |
| API → panel | `68 09 09 68 73 02 05 10 00 <address> 73 0C CS 16` | Request one point's info | captured |
| Panel → API | type `0C` with address, then a name record | Configured name | captured |
| Panel → API | `68 06 06 68 73 02 02 11 00 19 A1 16` | Point not used | openHAB |

Names are ISO-8859-1 with á→ä, ï→ö and õ→ü, as in openHAB. Other special
characters are unverified, so the raw bytes are saved too.

## Point info reply

`06 0C <a> <address> 73 <b> <c>`, then the name record. openHAB ignores `a`, `b` and
`c`. Their meaning is an **interpretation** of one installation's data:

| Byte | Observed | Likely meaning |
|---|---|---|
| `c` | Meldegruppe `0x19` → 10, `0x1A` → 11, `0x28` → 13 | Assigned Meldebereich, 0 = none |
| `b` | `FE` on used areas, `FF` on Meldebereiche 16–32 | Security areas as bits, 0 = assigned |
| `a` | `00` exactly where `b` is `FF`, else `01` | Probably the security area number |

Names are 16-character display lines; longer names have several lines. Names are not
unique, so identify points by address.

## Acknowledgements and live states

The panel polls about every 3.1 s and sends data only after its poll is acknowledged:

| Recording | Acknowledged | After a poll |
|---|---|---|
| Passive | By another client | Data after 0.09 s |
| Discovery | By us | Data after 0.09 s |
| Monitoring without ACK | No | Only another poll: 383 polls, no data |

With acknowledgements, both state bitmaps repeat about every 3.4 s even without a change.

On connecting, about 255 polls (2 KB) arrived at once. The bridge evidently stores
telegrams while nobody is connected, so this backlog is not used for states.

## Addresses

| Address | Type | openHAB requests the name |
|---|---|---|
| `0x0000–0x04FF` | Meldegruppen inputs | yes |
| `0x0500–0x052F` | Outputs | no |
| `0x0530–0x056F` | Sicherungsbereiche 1–8, 8 status bits each | no |
| `0x0570–0x05EF` | Meldebereiche | yes |

Point IDs count area positions from byte 10, while the bitmap starts at
byte 12. Hence address = `0x0500 + position - 0x10`; position `0x80` is `0x0570`.
Meldegruppen positions equal their address.

The last status bit of a Sicherungsbereich (`0x0537` for area 1) is the alarm and fault
buzzer according to compasX. openHAB calls it the internal signal horn.

### Points with the same name

From the address table of a compasX export:

| Address | Meaning |
|---|---|
| `0x00A8`, `0x00A9` | Reader 1 and 2: sabotage |
| `0x00AA`, `0x00AB` | Reader 1 and 2: threat |
| `0x00B0`–`0x00B3` | Service keypad: cover contact, display cover contact, no answer, free key |
| `0x00B4`–`0x00B7` | Keypad 1: the same |

### Outputs

compasX lists the outputs without addresses. Their order there, the unused outputs and
the recordings fit together only as follows. **The order within a row is derived, not tested.**

| Address | Meaning | Recorded |
|---|---|---|
| `0x0508`, `0x0509` | Main alarm, continuous alarm (relays 1 and 2) | On from alarm to reset |
| `0x050A` | Disarmed (relay 3) | On while disarmed |
| `0x050B`–`0x050D` | Strobe, external siren 1 and 2 | On from alarm to disarming |
| `0x0510`–`0x0512` | Reader 1: green LED, red LED, buzzer | On when used there |
| `0x0513`, `0x0514`, `0x051B` | Lock coils | On while externally armed |
| `0x0515` | Reset pulse | On once at a manual reset |
| `0x0518`–`0x051A` | Reader 2: green LED, red LED, buzzer | On when used there |

Installers can assign relays and transistor outputs differently.

## openHAB architecture

The bridge sends the used-points request on connection, then one info request per
poll. Names become channel labels on the `input` and `output` Things. Its
discovery service lists only Sicherungsbereiche, by number. Thing and channel
types are static; names and used addresses come from the panel.

## Deliberate differences from openHAB

- Name replies are matched to points by their address, not by request order.
- Retries and timeouts are bounded. openHAB repeats indefinitely if a Meldebereich
  is reported as not used.
- Requests are sent only in reply to a poll. openHAB sends the first unprompted.
- Frames with an invalid checksum are never answered.
- An alarm or arming event ends discovery.
- The clock is set only on request. openHAB sets it on a schedule when `updateClock` is above 0.

## Events

Record `02` (`<a> <address> 01 <code>`), then a time record `50`, then a text record `54`
naming the trigger. The time is year, `14` (meaning unknown, see [commands.md](commands.md)), month, day, hour,
minute, second, in local time. All addresses below are for Sicherungsbereich 1.

| Address | Code | Meaning | Status |
|---|---|---|---|
| `0x0530` | `E1` | Disarmed | captured |
| `0x0531` | `62` | Internally armed | captured |
| `0x0532` | `61` | Externally armed | captured |
| any | `22` / `A2` | Alarm set / cleared | captured |
| `0x0010`–`0x0017` | various | Intrusion and faults | openHAB |

`Berechtigung NNN` as trigger identifies a person. The same number appeared at both doors.

The panel queues events until they are acknowledged. In one recording, events
arrived almost five hours late. Use the state bitmap for the current state, not events.
