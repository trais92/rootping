# Messdienst (Scheduler)

> Stand 29.11.2026 · Code: `src/rootping/scheduler.py`, `service.py` · gehört zu [probes.md](probes.md), [erkennung.md](erkennung.md)

`rootping run` startet den Messdienst. Er läuft, bis man ihn mit Strg+C beendet, und zeigt jede gespeicherte Runde in der Konsole.

## Was beim Start passiert

1. Konfiguration lesen und prüfen (`config.py`). Fehler → Meldung mit Ort und Grund, Exit-Code 2.
2. Logging einrichten: Konsole (stderr) und Datei `run.log` im Log-Ordner des Systems.
3. Ping-Rechte prüfen. Fehlen sie → Erklärung mit Abhilfe, Exit-Code 3 ([ping.md](ping.md)).
4. Datenbank öffnen; fehlende Migrationen werden eingespielt ([datenmodell.md](datenmodell.md)).
5. Für jeden Eintrag in `PROBES`, der in der Konfiguration `enabled = true` hat, eine Probe erzeugen (`service.build_probes`).
6. Störungserkennung vorbereiten (`[incidents] enabled`, Standard an): eine offen gebliebene Störung aus dem letzten Lauf beenden, fehlende Regel-Diagnosen nachholen, ab den neuesten Zeilen weiterlesen ([erkennung.md](erkennung.md#live-und-nachträglich-derselbe-code)).
7. Netz-Logbuch `network.log` öffnen (`[journal] enabled`, Standard an) und Gerät und Schwellen hineinschreiben ([logbuch.md](logbuch.md)). Ist die Datei nicht schreibbar, wird trotzdem gemessen.
8. Scheduler starten; er speichert zuerst das Ereignis `service_start`. Jedes gespeicherte Ereignis (Lücke, Netzwechsel) meldet er über `on_event` auch ans Logbuch.

## Was der Scheduler tut

```mermaid
flowchart TD
  tick["Takt: Runde n startet bei n × interval"] --> ctx["Router prüfen<br>(Netzwechsel? → Ereignis)"]
  ctx --> targets["probe.targets()"]
  targets --> measure["alle Ziele gleichzeitig messen<br>(TaskGroup, Zeitlimit)"]
  measure --> save["storage.save_measurements()"]
  save --> show["Ausgabe in der Konsole"]
  show --> analyze["Störungserkennung:<br>neue Zeilen auswerten"]
  watch["Wächter: jede Sekunde Wanduhr prüfen"] -- "Sprung > gap_seconds" --> gap["Ereignis gap"]
```

| Aufgabe | Wie | Warum so |
|---|---|---|
| **Takt** | Eine Schleife pro Probe. Runde *n* startet *n* × `interval` Sekunden nach dem Start (`loop.time()`). | Kein Auseinanderlaufen, auch wenn eine Runde länger dauert als das Intervall. Eine Ping-Runde dauert 10 s plus Timeout des letzten Echos, Runden überlappen sich also kurz. Das ist gewollt. |
| **Sicherheitsnetz** | Jede Messung hat ein Zeitlimit von `interval + 2 × timeout` (ein `timeout` für eine mögliche Namensauflösung, eins für das letzte Echo). Ausnahme oder Zeitüberschreitung → Ergebnis mit `error = "probe_error"`, Details im Log. | Eine kaputte Probe darf die anderen nie anhalten. |
| **Messlücken** | Ein Wächter vergleicht jede Sekunde die Wanduhr (`time.time()`). Springt sie um mehr als `gap_seconds` (Standard 30), wird ein Ereignis `gap` gespeichert. Verpasste Runden werden übersprungen, nicht nachgeholt. | Nach dem Ruhezustand soll keine Störung gemeldet werden, sondern eine Lücke. Die Wanduhr läuft im Ruhezustand weiter, der asyncio-Takt unter Linux nicht ([tech-stack.md](tech-stack.md) 3.7). |
| **Netzwerk-Kontext** | Vor jeder Runde werden Heimrouter und VPN erkannt ([netzwerk.md](netzwerk.md)). Ändert sich etwas (anderes WLAN, VPN an/aus, Kabel gezogen), wird ein Ereignis `network_change` mit altem und neuem Kontext gespeichert. | Die spätere Störungserkennung vergleicht nur Messungen aus demselben Netz. |
| **Speichern** | Der Scheduler speichert jede Runde in einer Transaktion. | Ein einziger Event-Loop schreibt, keine Sperrkonflikte. |
| **Störungserkennung** | Nach jeder gespeicherten Runde liest der `Analyzer` die neuen Zeilen und speichert Störungen und Regel-Diagnosen ([erkennung.md](erkennung.md)). Ein Fehler darin wird geloggt, die Messungen laufen weiter. | Störungen sind sofort sichtbar und später der Auslöser für den Agenten. |
| **Start und Ende** | Ereignisse `service_start` und (beim ordentlichen Beenden) `service_stop`. | Die Erkennung bewertet die ersten Runden nach dem Start nicht und schließt eine offene Störung beim Beenden. |

## Ausgabe in der Konsole

```
ping_gateway   192.168.1.1   ø    2.3 ms  max    4.0 ms  Verlust   0.0 %  Jitter    0.8 ms
ping_internet  1.1.1.1         ø   14.1 ms  max   31.0 ms  Verlust  10.0 %  Jitter    3.2 ms
dns_lookup     192.168.1.1   ø   11.0 ms
dns_lookup     1.1.1.1         FEHLER: timeout
```

Beginnt oder endet eine Störung, erscheint eine hervorgehobene Zeile:

```
>>> Störung #4 beginnt 29.11. 14:10:00: ping_internet → 1.1.1.1 (gehäuft auffällig)
>>> Störung #4, Regel-Diagnose: provider – Alle Internet-Ziele sind gestört (…)
>>> Störung #4 endet 29.11. 14:14:20 (wieder unauffällig)
```

(Beispielwerte.) Die vollständigen Daten stehen in der Datenbank. `rootping status` zeigt den aktuellen Stand und die letzten Störungen, auch während der Messdienst läuft ([erkennung.md](erkennung.md#befehle)).

## Ändern

- **Neue Probe:** siehe [probes.md](probes.md#eine-neue-probe-hinzufügen). Der Scheduler bleibt unverändert.
- **Anderes Verhalten bei Lücken oder Netzwechsel:** nur `scheduler.py`.
- **Schneller Probelauf:** `rootping run --rounds 1` misst eine Runde pro Probe und beendet sich.
