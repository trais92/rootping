# Laborbericht: Regel-Baseline

Erstellt 08.12.2026 15:16 · 42 echte Laborläufe (14 Szenarien × 3, netem in WSL2) · Programmstand: baseline-v1

**Treffer der Regeln: 33 von 42 Läufen (79 %), Fehlalarme: 0.**

Treffer = die Regel-Diagnose der ersten Störung in der Störungsphase nennt die erwartete Hauptschicht; bei `keine_stoerung` darf keine Störung entstehen oder die Regeln sagen selbst `keine_stoerung` (`docs/auswertung.md`).

## Pro Szenario

| # | Szenario | erwartet | Läufe | Treffer | Regeln sagten | Erkennung (Median) | Fehlalarme |
|---|---|---|---|---|---|---|---|
| 1 | `normal` | `keine_stoerung` | 3 | 3/3 | keine_stoerung ×3 | – | 0 |
| 2 | `heimnetz_verlust` | `heimnetz` | 3 | 3/3 | heimnetz ×3 | 50 s | 0 |
| 3 | `heimnetz_jitter` | `heimnetz` | 3 | 3/3 | heimnetz ×3 | 20 s | 0 |
| 4 | `provider_verlust` | `provider` | 3 | 3/3 | provider ×3 | 50 s | 0 |
| 5 | `provider_latenz` | `provider` | 3 | 3/3 | provider ×3 | 20 s | 0 |
| 6 | `ziel_verlust` | `ziel` | 3 | 3/3 | ziel ×3 | 20 s | 0 |
| 7 | `dns_aus` | `dns` | 3 | 3/3 | dns ×3 | 60 s | 0 |
| 8 | `dns_langsam` | `dns` | 3 | 3/3 | dns ×3 | 60 s | 0 |
| 9 | `kombiniert` | `provider+dns` | 3 | 0/3 | dns ×3 | 60 s | 0 |
| 10 | `aussetzer` | `provider` | 3 | 3/3 | provider ×3 | 60 s | 0 |
| 11 | `router_ping_langsam` | `keine_stoerung` | 3 | 0/3 | heimnetz ×3 | 20 s | 0 |
| 12 | `dns_router_aus` | `dns` | 3 | 3/3 | dns ×3 | 60 s | 0 |
| 13 | `bufferbloat` | `provider` | 3 | 3/3 | provider ×3 | 20 s | 0 |
| 14 | `grenzwert` | `provider` | 3 | 0/3 | keine_stoerung ×3 | – | 0 |

## Konfusionsmatrix

Zeilen: erwartete Hauptschicht, Spalten: Antwort der Regeln (Anzahl Läufe).

| erwartet \ Regeln | `heimnetz` | `provider` | `ziel` | `dns` | `keine_stoerung` |
|---|---|---|---|---|---|
| `heimnetz` | **6** | · | · | · | · |
| `provider` | · | **12** | · | 3 | 3 |
| `ziel` | · | · | **3** | · | · |
| `dns` | · | · | · | **9** | · |
| `keine_stoerung` | 3 | · | · | · | **3** |

Fett = richtig. Kombinierte Szenarien zählen mit ihrer Hauptschicht (die unterste beteiligte Schicht); die Regeln nennen nie mehrere Ursachen (ADR-003).

## Einordnung

- Alle 11 sauberen Einzelfehler werden in allen 3 Läufen richtig zugeordnet, ohne einen Fehlalarm, auch nicht in 45 Minuten Normalbetrieb.
- Die 3 Fehlschläge sind systematisch (jeweils 3 von 3) und genau die vorab erwarteten (`docs/diagnose.md`, Szenarien 9, 11, 14):
  - `kombiniert`: zwei Ursachen, die Regeln nennen nur DNS.
  - `router_ping_langsam`: nur der Router antwortet langsam auf Pings, die Regeln melden Heimnetz.
  - `grenzwert`: Werte um die 60-ms-Schwelle, die Erkennung schlägt nicht an.
- Die Demo-Simulation sagte genau dieses Ergebnis voraus (33/42, dieselben Fehler).
- Hier soll die KI-Diagnose (Sprint 5) zeigen, ob sie Mehrwert bringt.
