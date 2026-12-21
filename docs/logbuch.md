# Netz-Logbuch (`network.log`)

> Stand 21.12.2026 · Code: `src/rootping/journal.py` · gehört zu [messdienst.md](messdienst.md), [erkennung.md](erkennung.md)

Der Messdienst schreibt neben der Datenbank eine schlichte Textdatei: das **Netz-Logbuch**. Darin steht alles, was im Netz auffällt, eine Zeile pro Eintrag, in Ortszeit. Die Datei lässt sich ohne RootPing lesen: im Editor, mit `grep` oder `Select-String`, oder indem man sie einem Sprachmodell gibt („Werte das RootPing-Logbuch aus: Was war gestern Abend los?“).

Die Datenbank bleibt die eigentliche Quelle. Das Logbuch ist eine lesbare Zusammenfassung daraus und unabhängig von der Auswertung in RootPing selbst.

## Wo die Datei liegt

| System | Pfad |
|---|---|
| Windows | `%LOCALAPPDATA%\rootping\Logs\network.log` |
| Linux | `~/.local/state/rootping/log/network.log` |

`rootping log` zeigt den Pfad und die letzten 30 Zeilen (`-n 100` für mehr). `rootping check` zeigt den Pfad ebenfalls. Ein anderer Ort lässt sich mit `[journal] file` einstellen.

Wird die Datei größer als `max_mb` (Standard 5 MB), beginnt eine neue; die alten heißen `network.log.1`, `network.log.2` usw. (neueste zuerst), bis `backups` (Standard 5). Bei etwa 100 bis 300 KB pro Tag reicht das für mehrere Monate.

## Aufbau

Jede neue Datei beginnt mit ein paar Kommentarzeilen (`#`), die den Aufbau erklären. Danach hat jede Zeile vier Spalten:

```
Zeit (Ortszeit, mit Zeitzone) | ART | Messreihe Ziel | Text
```

| ART | Wann | Text |
|---|---|---|
| `DIENST` | Start und Ende des Messdiensts | beim Start Version, Gerät, eigene IP, Router und alle Schwellen |
| `STATUS` | alle `status_minutes` (Standard 5) und beim Beenden, pro Messreihe | Mittelwert, Höchstwert, Verlust, fehlgeschlagene und auffällige Runden im Zeitraum |
| `AUFFÄLLIG` | jede Messrunde, die eine Schwelle überschreitet oder fehlschlägt | welche Schwellen überschritten sind, danach alle Messwerte der Runde |
| `STÖRUNG` | Beginn und Ende einer Störung ([erkennung.md](erkennung.md#stufe-2-störungen)) | Nummer, Regel (anhaltend / gehäuft), Dauer und Grund des Endes |
| `DIAGNOSE` | Regel-Diagnose einer Störung | Ebene (`heimnetz`, `provider`, `ziel`, `dns` …), Sicherheit, Ursache, Empfehlung |
| `NETZ` | anderer Router, andere Netzwerkkarte, VPN an oder aus | alter und neuer Router |
| `LÜCKE` | keine Messungen, z. B. im Ruhezustand | Dauer der Lücke |

Unauffällige Runden stehen nicht einzeln drin, nur gezählt in den `STATUS`-Zeilen. So bleibt die Datei klein, und man sieht trotzdem den Normalzustand: Fehlen `STATUS`-Zeilen, lief der Messdienst nicht.

Die Zeit einer `AUFFÄLLIG`-Zeile ist der Beginn der Messrunde. Eine Ping-Runde dauert 10 Sekunden und wird erst danach geschrieben; Zeilen können deshalb um einige Sekunden aus der Reihenfolge fallen.

## Beispiel

```
# RootPing Netz-Logbuch
# …
2026-12-21 19:02:10+01:00 | DIENST    | - | Messdienst gestartet (RootPing 0.1.0, Gerät PC-01, IP 192.168.1.20, Router 192.168.1.1 über Ethernet)
2026-12-21 19:02:10+01:00 | DIENST    | - | Schwellen: ping_gateway ø>10 max>100 Verlust>0 Jitter>10; ping_internet ø>60 max>100 Verlust>0 Jitter>10; dns_lookup ø>100 (ms bzw. %)
2026-12-21 19:07:10+01:00 | STATUS    | ping_internet 1.1.1.1 | letzte 5 min 00 s: ø 17.8 ms, max 31 ms, Verlust 0 %, 0/30 auffällig
2026-12-21 19:31:40+01:00 | AUFFÄLLIG | ping_internet 1.1.1.1 | ø 84.2 ms > 60 ms, max 182 ms > 100 ms | Werte: ø 84.2 ms  max 182.0 ms  Verlust 0.0 %  Jitter 8.1 ms
2026-12-21 19:32:00+01:00 | STÖRUNG   | ping_internet 1.1.1.1 | Störung #3 beginnt (anhaltend auffällig)
2026-12-21 19:33:30+01:00 | DIAGNOSE  | - | Störung #3, Regel-Diagnose: Ebene provider, Sicherheit 0.80 – …
2026-12-21 19:33:30+01:00 | DIAGNOSE  | - | Störung #3, Empfehlung: …
2026-12-21 19:36:10+01:00 | STÖRUNG   | - | Störung #3 endet nach 4 min 30 s (wieder unauffällig)
```

## Mit einem Sprachmodell auswerten

Die Kopfzeilen erklären Spalten, Abkürzungen und dass eine einzelne auffällige Runde noch keine Störung ist. Ein Modell braucht deshalb keine weitere Erklärung. Gut funktionieren Fragen mit Zeitraum, z. B. „Was ist zwischen 19 und 21 Uhr passiert, und lag es am Router, am Anschluss oder am DNS?“. Für längere Zeiträume reicht oft ein Ausschnitt (`rootping log -n 500`) oder nur die Zeilen `STÖRUNG`, `DIAGNOSE` und `STATUS`.

## Was nicht drinsteht

- **Diagnosen des KI-Agenten:** Sie entstehen auf Anfrage in der Weboberfläche oder mit `rootping diagnose ID --agent`, oft in einem anderen Prozess. Sie stehen in der Datenbank und in der Oberfläche.
- **Technische Meldungen von RootPing** (Fehler im Programm, Migrationen, Ports): Die stehen wie bisher in `run.log`, `start.log` usw. im selben Ordner.

Nur der Messdienst (`rootping run`, `rootping start`) schreibt das Logbuch. Unter Windows kann eine Datei nicht umbenannt werden, solange ein anderer Prozess sie offen hat ([tech-stack.md](tech-stack.md), Abschnitt 3.15); mit einem einzigen Schreiber klappt das Rotieren zuverlässig.

## Einstellungen

Abschnitt `[journal]`, siehe [konfiguration.md](konfiguration.md#netz-logbuch).

## Ändern

- Neue Zeilenart: Methode in `Journal` ergänzen, aus `service.run_service` aufrufen, Tabelle oben und `HEADER` in `journal.py` erweitern.
- Was als auffällig gilt, steuern allein die Schwellen `[thresholds]` ([erkennung.md](erkennung.md#stufe-1-auffälligkeit)); das Logbuch nutzt dieselbe Bewertung (`anomaly.assess`) wie die Störungserkennung.
