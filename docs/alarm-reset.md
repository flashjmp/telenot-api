# Resetting the system after an alarm

**Status: implemented with the frame from openHAB and verified on firmware 35.74.**

openHAB has a reset command per Sicherungsbereich (`TelenotCommand.resetAlarm`, used
by the `resetAlarm` channel in `SBHandler.java`):

`68 09 09 68 73 01 05 02 00 <address> 02 52 CS 16`, address = `0x052B + 8 × area`

For Sicherungsbereich 1 (address `0x0533`, its alarm bit):

`68 09 09 68 73 01 05 02 00 05 33 02 52 07 16`

- It uses header `73 01` and record type `02`, like openHAB's arm and disarm commands.
  Our requests use `73 02` and type `10`. The commands differ in address and final code
  only: reset `52`, disarm `E1`, internally arm `62`, externally arm `61`.
- openHAB sends it without a PIN. This panel accepts it.
- openHAB sends it only when the panel is ready and does not check a reply. It treats
  the alarm as reset when an alarm event with code `A2` (cleared) arrives.
- The source does not say what happens if the area is still armed or a contact is
  still open.

## Recorded behaviour

| Step | Observation |
|---|---|
| Alarm | Event with code `22` per contact, then the alarm bit is on |
| Disarming | The alarm bit stays on and the area is not ready to arm |
| Reset at a keypad | Event with code `A2` per contact, alarm bit off, then ready again |
| Reset command | Acknowledged after 0.04 s, alarm bit off after 3.4 s, then the `A2` events |

So "disarmed with the alarm bit on" means a reset is needed. Alarmed Meldebereiche stay
active until the reset.

## Safeguards

The command is sent only if the area is disarmed with its alarm bit on. It is never sent
automatically or repeated. Success means the alarm bit is off.
