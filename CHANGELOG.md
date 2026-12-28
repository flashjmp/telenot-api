# Changelog

## 1.0.0b1

First public release. Discovery, monitoring, arming, disarming, alarm reset and setting the
clock are verified on a Complex 400H with firmware 35.74.

New since the private version 0.9.1:

- Reconnects if no valid telegram arrives for 60 seconds (`TelenotConfig.idle_timeout`).
  Before, a bridge that lost power left old states looking current. Discovery ends with
  an error in that case.
- Discovery reports received events with `panel_event`, because the panel sends each only once.
- `status_received` event after each complete state telegram.
- Discovery reports numeric progress with the `step` event.
- `TelenotConfig.timezone` also accepts a `tzinfo` object.
- States of the outputs in `client.outputs` and the `output_changed` event.
- Contacts of keypads and readers that share a name now show their meaning.
- `status_internal_signal_horn` is now `alarm_buzzer`, as compasX describes this bit.
- `TelenotConfig.firmware` is gone, because it had no effect. `Firmware3368Profile` is now
  `GMSProfile`. Earlier versions named firmware 33.68 by mistake; the panel has 35.74.
- Type information is included (`py.typed`).
- Licence changed from Apache 2.0 to EPL 2.0, because the protocol implementation is ported
  from the SmartHome/J openHAB binding.
