<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/logo-dark.png">
    <img src="docs/images/logo.png" width="408" alt="Telenot">
  </picture>
</p>

# Telenot API

[English](README.md) | **Deutsch**

Eigenständige asynchrone Python-API für die Telenot Complex 400H, Firmware **35.74**, über eine
TCP-Seriell-Bridge. Keine Laufzeitabhängigkeiten, unabhängig von Home Assistant.

Punkte und Namen werden aus der Zentrale gelesen. Erkennung, Überwachung, Scharf- und
Unscharfschalten, Alarmrückstellung und das Stellen der Uhr sind mit Firmware 35.74 geprüft.
Das Protokoll folgt dem openHAB-Binding 4.3.x von SmartHome/J, siehe
[Danksagung](#danksagung).

> Dies ist ein inoffizielles Projekt ohne Verbindung zu Telenot. Es steuert eine Alarmanlage:
> Lies zuerst den Abschnitt [Sicherheit](#sicherheit).

Die Dokumente im Ordner `docs` gibt es nur auf Englisch.

## Installation

Python 3.11 oder neuer:

```bash
pip install telenot-api
```

Für die Entwicklung in einem Klon des Projekts: `pip install -e ".[dev]"`, dann `pytest`.

## Verbindung

Die Bridge muss ein TCP-Server sein, eingestellt auf **9600 Baud, 8 Datenbits, keine Parität,
1 Stoppbit**. GMS muss in compasX aktiviert sein. Der Standardport ist `1234`; ändern lässt er
sich mit `--port` oder `TelenotConfig(port=...)`. Die openHAB-Dokumentation verwendet `4116`.

## Überwachung

```bash
python -m telenot_api.monitor 192.0.2.10 --config telenot.json --capture capture.txt
python -m telenot_api.monitor 192.0.2.10 --discovery discovery.json --config telenot.json
```

Die Zentrale sendet Zustände nur an einen Client, der ihre Telegramme quittiert. Die
Überwachung sendet deshalb genau dieses eine Telegramm. `--listen-only` ist für den Fall
gedacht, dass bereits ein anderer Client quittiert; sonst kommen keine Zustände an. Es sollte
immer nur ein Client quittieren.

### Deine Installationsdatei

`telenot.json` enthält alles, was deine Anlage ausmacht; siehe
[examples/telenot.json](examples/telenot.json). Sie funktioniert ohne Erkennung oder ergänzt
deren Ergebnis. Fehler werden beim Laden gemeldet. **Sie beschreibt deine Alarmanlage, also
veröffentliche sie nicht.**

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

| Eintrag | Bedeutung |
|---|---|
| `points` → `name` | Wird immer verwendet, auch wenn die Zentrale einen anderen Namen hat |
| `points` → `fallback_name` | Wird nur verwendet, wenn die Zentrale keinen eigenen Namen liefert |
| `points` → `hidden` | Lässt den Punkt weg |
| `points` → `inverted` | Standard `true`: Der Punkt ist aktiv, wenn sein Bit 0 ist |
| `triggers` | Wer geschaltet hat, genau so geschrieben, wie die Zentrale es meldet |
| `security_areas` | Namen der Sicherungsbereiche |
| `doors` | Ausgänge, die schalten, wenn der Leser an einer Tür benutzt wird. Seine LEDs und sein Summer: `0x0510`–`0x0512` bei Leser 1, `0x0518`–`0x051a` bei Leser 2 |

Alle Abschnitte sind optional. Die IDs der Punkte stehen in der Ausgabe der Überwachung. Ohne
beide Dateien ist nur der Status von Sicherungsbereich 1 verfügbar.

### Sicherungsbereiche und Ereignisse

`client.security_areas["1"]` enthält den aktuellen `state`: `disarmed`, `internally_armed`,
`externally_armed`, `alarm` oder `unknown`. Ein anstehender Alarm hat Vorrang vor dem
Scharfzustand.

`reset_needed` ist wahr, wenn der Bereich unscharf ist, der Alarm aber noch ansteht. Der Bereich
lässt sich erst nach der Rückstellung wieder scharf schalten.

`area_changed` enthält außerdem `probable_door`: die Tür, deren Ausgänge beim letzten Schalten
aktiv waren. Das stimmte in allen aufgezeichneten Tests, ist aber `None`, wenn beide Türen
innerhalb von etwa 10 Sekunden benutzt wurden. **Nicht für Zutrittsentscheidungen verwenden.**

`panel_event` meldet, wer was wann getan hat. Die Zentrale liefert gespeicherte Ereignisse
verspätet, also **Ereignisse mit gesetztem `stale` in Automationen ignorieren** und den
aktuellen Zustand aus `security_areas` nehmen. Die Zentrale meldet Ortszeit; verwendet der
Rechner eine andere Zeitzone, `TelenotConfig(timezone=...)` setzen.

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

Ereignisse: `connection`, `raw_stream_data`, `gms_frame`, `gms_tx`, `point_update`,
`state_changed`, `area_changed`, `output_changed`, `panel_event`, `command`, `status_received`.
Die Zentrale wiederholt ihren vollständigen Zustand alle 3,4 Sekunden, daher sind kurz nach dem
Verbinden alle Werte aktuell. Kommt 60 Sekunden lang kein Telegramm (`idle_timeout`), verbindet
sich `run_forever()` neu. Die aktuellen Werte stehen in `client.mapped_points`, die der Ausgänge
in `client.outputs`. `state` ist wahr, wenn ein Punkt aktiv oder offen ist.

## Erkennung

```bash
python -m telenot_api.discover 192.0.2.10 --config telenot.json --output discovery.json
```

Die Erkennung **sendet** an die Zentrale, also zuerst [Sicherheit](#sicherheit) lesen. Sie fragt
die belegten Punkte ab und dann deren Namen, je etwa 6 Sekunden (7 Minuten für 64). `--debug`
gibt jedes Telegramm aus.

Beispielhafte Ausgabe:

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

Liefert die Zentrale nur `Meldebereich N`, wird der Name aus `--config` verwendet, falls
vorhanden. Bereiche, die außerdem keinem Sicherungsbereich zugeordnet sind, werden ausgeblendet;
`monitor --all` zeigt sie.

| Exit-Code | Bedeutung |
|---|---|
| 0 | Vollständig |
| 1 | Verbindungs- oder Dateifehler |
| 2 | Unvollständig; gespeichert als `discovery.partial.json`, eine vollständige Datei bleibt also erhalten |

### JSON-Format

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

- `address` ist die Adresse in der Zentrale, `position` die Nummer in der ID des Punkts.
- `type` ist `meldegruppe`, `meldebereich`, `sicherungsbereich` oder `output`.
- `name` ist der Name der Zentrale oder dein eigener; `panel_name` ist, was die Zentrale
  geliefert hat. Sie benennt mehrere Kontakte eines Bedienteils oder Lesers gleich, deshalb
  ergänzen Ausgabe und Zuordnung die Bedeutung, etwa `Bedient. Adr.01 Deckelkontakt`.
- `reporting_area` ist der zugeordnete Meldebereich, `security_area_mask` die
  Sicherungsbereiche (Bit 0 gelöscht = Bereich 1). Beides sind Deutungen.
- Dateien der Version 1 aus 0.4.0 lassen sich weiter laden, blenden aber keine Bereiche aus.
- `name_source` ist `panel`, `static_mapping` (deine Installationsdatei) oder `none`.
  Ersatznamen werden nie als Namen der Zentrale ausgegeben.

## Befehle

Alle Befehle sind mit Firmware 35.74 geprüft.

```bash
python -m telenot_api.command 192.0.2.10 arm-internal    # oder arm-external, disarm, reset-alarm, set-clock
```

Das Programm zeigt das Telegramm und sendet es erst, wenn du den Namen des Befehls eingibst. Im
Code:

```python
client = TelenotClient(TelenotConfig(host="192.0.2.10", enable_commands=True))
receiver = asyncio.create_task(client.run_forever())
# ... sobald client.security_areas["1"] einen Zustand hat:
await client.arm_internally(area=1)
```

`set_clock()` stellt die Zentrale auf die Ortszeit dieses Rechners oder auf `timezone` in
`TelenotConfig` (`--timezone`). Gesendet wird nur auf Aufruf und nur, solange alle bekannten
Bereiche unscharf und ohne Alarm sind. Erfolg bedeutet, dass die Zentrale den Befehl angenommen
hat; die Uhrzeit am Bedienteil prüfen.

- `CommandNotAllowed`: abgelehnt, nichts wurde gesendet. Zum Beispiel ist ein Kontakt offen.
- `CommandFailed`: nicht gesendet, zurückgewiesen oder nicht bestätigt. Ist `sent` wahr, vor
  einem neuen Versuch die Zentrale prüfen.
- Einen Befehl nicht in einem Ereignis-Listener abwarten, sondern einen eigenen Task starten.

Antwortet die Zentrale nicht auf einen Befehl, wird er erneut gesendet, insgesamt bis zu dreimal
(`command_attempts`). Normalerweise warten Befehle auf die nächste Abfrage der Zentrale, bis zu
etwa 3 Sekunden. `TelenotConfig(immediate_commands=True)` oder `--immediate` überspringt diese
Wartezeit, und die Zentrale meldet den neuen Zustand dann nach etwa 0,5 statt 3,4 Sekunden. Mit
Firmware 35.74 geprüft für internes Scharfschalten und Unscharfschalten.

Einzelheiten und Schutzmaßnahmen: [docs/commands.md](docs/commands.md) (Englisch).

## Einschränkungen

- Nur mit einer Complex 400H, Firmware 35.74, mit einem Sicherungsbereich getestet.
- Punkte haben bis zum ersten Statustelegramm nach dem Verbinden keinen Zustand.
- Störungen folgen openHAB und wurden nicht aufgezeichnet.
- Sicherungsbereiche werden nur mit ihrer Nummer gefunden. Die Bedeutung einiger Ausgänge ist
  abgeleitet, siehe [docs/protocol-audit.md](docs/protocol-audit.md#outputs). Errichter können
  sie anders belegen.
- Stand der Funktionen: [docs/implementation-status.md](docs/implementation-status.md).

## Sicherheit

- Die Überwachung sendet nur Quittungen. Die Erkennung sendet zusätzlich zwei Leseabfragen.
- Befehle sind standardmäßig aus. Eine Sperrfunktion gibt es im Paket nicht.
- Die Zentrale verlangt **keine PIN**: Wer die Bridge erreicht, kann die Anlage unscharf
  schalten. Den Zugriff einschränken und in der eigenen Oberfläche einen Code verlangen.
- Eine Quittung sagt der Zentrale, dass ihre Telegramme angekommen sind. Gespeicherte Ereignisse
  können damit als an diesen Client zugestellt gelten. Die Erkennung bei unscharfer Anlage und
  ohne anderen verbundenen GMS-Client ausführen.
- Die Erkennung endet, wenn ein neuer Alarm oder eine Schaltung gemeldet wird. Alte gespeicherte
  Ereignisse werden übersprungen.
- Die Bridge nie aus dem Internet erreichbar machen. Sie ist eine Schnittstelle zur Alarmanlage,
  die in beide Richtungen arbeitet.

## Danksagung

Vielen Dank an alle, deren Arbeit dieses Projekt möglich gemacht hat:

- **Ronny Grun** ([rogrun](https://github.com/rogrun)) für das Telenot-Binding von
  [SmartHome/J openHAB](https://github.com/smarthomej/addons). Die Protokollimplementierung
  beruht darauf.
- **Michel Munzert** ([michelde](https://github.com/michelde)) für
  [michelde/telenot](https://github.com/michelde/telenot), den ursprünglichen Adapter, mit dem
  diese Arbeit begann.
- **benji2k2** für die Logo-Dateien aus
  [benji2k2/ha_telenot](https://github.com/benji2k2/ha_telenot) (Apache License 2.0).

TELENOT und das Logo sind Marken der TELENOT ELECTRONIC GmbH und bezeichnen nur die unterstützte
Alarmanlage. Das Projekt steht in keiner Verbindung zu dem Unternehmen und wird nicht von ihm
unterstützt.

## Lizenz

[Eclipse Public License 2.0](LICENSE). Die Protokollimplementierung ist vom openHAB-Binding von
SmartHome/J portiert, das dieselbe Lizenz hat. Siehe [NOTICE](NOTICE).
