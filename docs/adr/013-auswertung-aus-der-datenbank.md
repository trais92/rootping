# ADR-013: Auswertung liest aus der Datenbank, live und nachträglich mit demselben Code

- **Status:** vorgeschlagen
- **Datum:** 2026-11-29

## Kontext
Sprint 2 bringt Störungserkennung und Regel-Diagnose ([erkennung.md](../erkennung.md)). Dafür musste entschieden werden, **woher** die Auswertung ihre Messwerte bekommt und **wann** sie läuft. Drei Anforderungen:

1. Im Messdienst sollen Störungen sofort erkannt und gespeichert werden (später löst das den Agenten aus).
2. Kai will Schwellen an seinen echten Daten ausprobieren können, ohne etwas kaputt zu machen; auf seinem PC sammelt RootPing seit Sprint 1 echte Daten.
3. Im Labor (Sprint 3) und in der Auswertung (Sprint 5) muss dasselbe Ergebnis herauskommen, egal ob live oder später nachgerechnet. Sonst ist der Vergleich KI vs. Regeln nicht reproduzierbar.

## Entscheidung
1. **Die Auswertung liest aus der Datenbank**, nicht aus dem Speicher des Schedulers. Ein `Analyzer` merkt sich, bis zu welcher ID er `measurements` und `events` gelesen hat, und verarbeitet bei jedem Aufruf nur das Neue.
2. **Live:** Der Messdienst ruft den `Analyzer` nach jeder gespeicherten Runde auf (im selben asyncio-Event-Loop, also nie gleichzeitig mit einem anderen Schreibzugriff). Ergebnisse gehen in `incidents` und `diagnoses`.
3. **Nachträglich:** `rootping analyze` öffnet die Datenbank **nur lesend** und benutzt denselben `Analyzer` mit einer Senke im Speicher. Es wird nichts gespeichert.
4. **Fachlogik ohne Datenbank:** Stufe 1 (`anomaly`), Stufe 2 (`detector`) und die Regeln (`rules`) sind reine Funktionen bzw. eine Zustandsmaschine ohne Datenbank. Nur `engine` kennt `storage`.
5. **Der Scheduler speichert `service_start` und `service_stop`**, damit die Erkennung nach einem Start nicht die ersten Runden bewertet und eine offene Störung beim Beenden sauber schließt.

## Betrachtete Alternativen
- **Ergebnisse direkt vom Scheduler an die Erkennung geben (im Speicher):** etwas schneller, aber nachträgliches Auswerten bräuchte einen zweiten Weg, der sich mit der Zeit vom ersten unterscheidet. Ereignisse wie Messlücken müssten doppelt verteilt werden.
- **Nur nachträglich (z. B. `rootping analyze --save` als geplanter Task):** einfach, aber Störungen würden erst Minuten später sichtbar, und ein zweiter Prozess müsste schreiben, während der Messdienst schreibt.
- **Auffälligkeit pro Runde fest speichern (Spalte in `measurements`):** schnellere Abfragen, aber geänderte Schwellen würden alte Daten nicht mehr treffen. Das widerspricht [diagnose.md](../diagnose.md) („beim Abfragen berechnet“).

## Konsequenzen
- `rootping analyze` zeigt genau, was der Messdienst mit denselben Einstellungen erkannt hätte. Ein Test prüft live (Runde für Runde) gegen nachträglich (alles auf einmal).
- Kai kann Schwellen an echten Daten testen, ohne die echte Datenbank zu verändern.
- Der Messdienst liest beim Start nur neue Zeilen. Alte Messungen bekommen keine gespeicherten Störungen; dafür gibt es `analyze`.
- Weil Ping-Runden erst nach ~10 s gespeichert werden, ihr Zeitstempel aber der Beginn ist, kommen Zeilen nicht streng zeitlich geordnet an. Der Detektor zählt deshalb pro Messreihe, und der Motor sortiert jeden Stapel nach Zeit.
- Die Diagnose wartet, bis alle Runden ihres Zeitfensters gespeichert sind (`interval + 2 × timeout` der langsamsten Messart).
- Ein Fehler in der Auswertung wird geloggt und hält die Messungen nie an.
