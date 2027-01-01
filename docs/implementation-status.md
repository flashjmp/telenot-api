# Implementation status

| Feature | Status |
|---|---|
| TCP client, reconnect, framing, raw capture | Implemented, tested |
| Checksum validation | Implemented, verified with the real capture |
| Meldegruppen and Meldebereiche live states | Implemented, verified with the real capture |
| Disarmed, internally and externally armed, readiness, alarm, buzzer | Implemented, verified live |
| Fault bit | Implemented from openHAB; not captured while active |
| Discovery of used points and names | Implemented, verified on firmware 35.74 |
| Names of Sicherungsbereiche | Not supported; openHAB never requests them |
| Output states | Implemented; meanings derived, see [protocol-audit.md](protocol-audit.md#outputs) |
| Arming and disarming events | Implemented, verified with real events |
| Alarm events, set and cleared | Implemented, verified with a real alarm |
| Fault events | Implemented from openHAB; not captured |
| Reset needed | Implemented, verified with a real alarm |
| Door used for arming | Derived from the readers' LEDs and buzzers; right in all recorded tests |
| Monitoring with acknowledgements | Implemented, verified on firmware 35.74 |
| MB disable state | Not decoded |
| Alarm reset command | Implemented, verified on firmware 35.74 |
| Disarm, arm internally, arm externally | Implemented, verified on firmware 35.74 |
| Set the clock | Implemented, verified on firmware 35.74 |
| Repeating unanswered commands | Implemented, tested with a simulated panel only |
| Immediate sending (option) | Implemented, verified on firmware 35.74 for arming internally and disarming |
| Reconnect after silence | Implemented, tested with a simulated bridge |
| Bypass | Not implemented |

Until the first state telegram arrives, a point has no entry in `client.mapped_points`.

## Open

- Fault events have not been recorded yet.
- Systems with several Sicherungsbereiche and other firmware versions are untested.

See [protocol-audit.md](protocol-audit.md) for evidence.
