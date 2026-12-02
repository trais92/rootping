# Auswertung: KI gegen Regeln

> Festgelegt 02.12.2026, **vor** dem ersten Laborlauf und vor dem Agenten · gehört zu [projektplan.md](projektplan.md#5-auswertung-herzstück), Szenarien: [diagnose.md](diagnose.md#testszenarien-fürs-labor), Werkzeuge: [ADR-014](adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md)

Diese Seite legt fest, **wie** verglichen wird, bevor es Ergebnisse gibt. Wer die Regeln erst nach den Zahlen festlegt, schneidet die Auswertung unbewusst auf das gewünschte Ergebnis zu. Ändert sich hier später etwas, wird es mit Datum und Grund im Abschnitt [Änderungen](#änderungen) vermerkt, und alte und neue Zahlen werden beide gezeigt.

## Ablauf

```mermaid
flowchart LR
  lab["Laborlauf<br>(Szenario, netem)"] --> db[("eigene Datenbank<br>pro Lauf")]
  db --> det["Erkennung<br>(wie im Messdienst)"]
  det --> inc["Störungen"]
  inc --> rules["Regel-Baseline"]
  inc --> agent["Agent<br>Opus · Sonnet · Haiku<br>je 3×"]
  rules --> score["Bewertung<br>gegen erwartete Schicht"]
  agent --> score
```

1. **Messen:** Jeder Laborlauf schreibt in eine eigene SQLite-Datei. Szenario, Start, Ende und erwartete Schicht stehen in `lab_runs`.
2. **Erkennen:** Dieselbe Erkennung wie im Messdienst öffnet die Störungen ([ADR-013](adr/013-auswertung-aus-der-datenbank.md)).
3. **Diagnostizieren:** Jede Störung wird von der Regel-Baseline einmal und vom Agenten mit jedem Modell dreimal diagnostiziert. Der Agent bekommt nur lesende Werkzeuge ([ADR-014](adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md)).
4. **Bewerten:** Ein Skript vergleicht jede Diagnose mit der erwarteten Schicht und schreibt die Kennzahlen.

## Was eingefroren wird

| Was | Wie | Warum |
|---|---|---|
| Regel-Baseline und Schwellen | Git-Tag `baseline-v1` vor dem ersten Laborlauf | Wer die Regeln nach einem Laborlauf verbessert, testet sie an den eigenen Prüfdaten. Eine verbesserte Fassung ist erlaubt, wird aber als eigene Spalte „Regeln v2“ gezeigt. |
| Prompt und Werkzeuge des Agenten | Git-Tag `agent-v1` vor dem ersten Auswertungslauf | Gleiches Argument für den Agenten. |
| Erwartete Schicht pro Szenario | Tabelle in [diagnose.md](diagnose.md#testszenarien-fürs-labor) | Steht fest, bevor ein Szenario zum ersten Mal läuft. |

Entwickelt und eingestellt werden Regeln und Prompt nur mit der Simulation (`tests/labsim.py`) und echten Alltagsdaten, nicht mit den Laborläufen.

## Wiederholungen und Modelle

| Punkt | Festlegung |
|---|---|
| Laborläufe | 3 pro Szenario; `normal` 3 × 15 Minuten, damit Fehlalarme sichtbar werden |
| Agent-Diagnosen | 3 pro Störung und Modell, weil Antworten nicht deterministisch sind ([ADR-008](adr/008-agent-mit-messages-api.md)) |
| Modelle | Opus 5.5, Sonnet 5.5, Haiku 5.5 (Entscheidung E6, [tech-stack.md](tech-stack.md)) |
| Budget | Höchstbetrag in der Konfiguration; der Lauf bricht ab, wenn er erreicht ist. Die Kosten werden nach den ersten 10 Diagnosen hochgerechnet, bevor der volle Lauf startet. |

## Bewertung

**Hauptschicht:** Eine Diagnose ist ein **Treffer**, wenn `layer` der erwarteten Schicht entspricht. Bei kombinierten Szenarien ist die erwartete Hauptschicht die **unterste** beteiligte Schicht, nach demselben Prinzip wie in der Regel-Baseline („die unterste Schicht gewinnt“).

**Alle Ursachen:** Bei kombinierten Szenarien zählt zusätzlich, ob `layer` und `other_layers` zusammen **genau** die beteiligten Schichten nennen.

**Überdiagnose:** Nennt eine Diagnose in `other_layers` eine Schicht, die im Szenario nicht gestört war, zählt das als Fehler. Sonst würde ein Agent, der vorsichtshalber alles aufzählt, belohnt.

**`unklar`:** zählt nicht als Treffer, wird aber getrennt gezählt. Ein ehrliches „unklar“ ist besser als eine sichere falsche Antwort; das zeigt die Kennzahl Kalibrierung.

## Kennzahlen

| Kennzahl | Bedeutung |
|---|---|
| **Trefferquote** | Anteil der Treffer bei der Hauptschicht, je Entscheider (Regeln, je Modell); bei Agent-Diagnosen mit Streuung über die 3 Wiederholungen |
| **Konfusionsmatrix** | Welche Schicht wurde mit welcher verwechselt? |
| **Alle Ursachen gefunden** | Nur kombinierte Szenarien |
| **Überdiagnosen** | Anzahl genannter, aber nicht beteiligter Schichten |
| **Anteil `unklar`** | getrennt von falschen Antworten |
| **Kalibrierung** | Liegt die Trefferquote bei hoher angegebener Sicherheit (`confidence`) höher als bei niedriger? |
| **Fehlalarme** | Störungen im Szenario `normal` (betrifft die Erkennung, nicht die Diagnose) |
| **Zeit bis zur Erkennung** | Vom Start der Störung bis zum Öffnen des Vorfalls |
| **Kosten und Dauer** | Pro Agent-Diagnose: Tokens, US-Dollar, Sekunden |

Ausgewiesen wird jede Kennzahl **gesamt und pro Szenario**. Ein Gesamtwert allein verdeckt, wo der Agent hilft und wo nicht.

## Grenzen, offen gesagt

- **Kein Live-Nachmessen:** Die Hauptauswertung beantwortet nicht, ob der Agent mit `ping_now` oder Traceroute besser würde. Dafür gibt es höchstens einen kleinen, getrennt ausgewiesenen Zusatzversuch ([ADR-014](adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md)).
- **Labor ist nicht Alltag:** netem erzeugt saubere, gleichmäßige Fehler. Echte WLAN-Störungen sind unregelmäßiger. Deshalb wird die Auswertung, soweit vorhanden, um echte Störungen aus dem Alltag ergänzt, dort aber ohne erwartete Schicht (nur Übereinstimmung Regeln und Agent).
- **Kleine Zahlen:** 14 Szenarien × 3 Läufe sind wenige Fälle. Unterschiede von ein, zwei Treffern sind kein Beleg.

## Änderungen

| Datum | Änderung | Grund |
|---|---|---|
| 02.12.2026 | erste Fassung | – |
