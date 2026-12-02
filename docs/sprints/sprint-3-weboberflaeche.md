# Sprint 3: Weboberfläche

> Zeitraum: ab 02.12.2026 · gehört zu [projektplan.md](../projektplan.md#7-sprintplan) · Doku: [weboberflaeche.md](../weboberflaeche.md), [werkzeuge.md](../werkzeuge.md) · Entscheidungen: [ADR-014](../adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md), [ADR-015](../adr/015-weboberflaeche-standardbibliothek-und-uplot.md)

## Ziel

Alles, was RootPing misst und erkennt, ist in einer lokalen Weboberfläche übersichtlich zu finden: Verlauf mit Schwellen, Störungen, Regel-Diagnosen mit Begründung und Belegen, Geräte und Netze. Die Oberfläche ist nur lesend, startet mit einem Befehl und läuft unter Windows und Linux. Sie baut auf der Lese-Schicht `tools/`, die Agent und MCP-Server später mitbenutzen. KI-Diagnosen fehlen noch, haben aber schon ihren festen Platz.

## Warum jetzt

Messungen, Störungen und Regel-Diagnosen gibt es seit Sprint 2, nur in der Konsole. Mit der Oberfläche lassen sich echte Daten schneller verstehen (Schwellen einstellen, Störungen nachvollziehen), und das Projekt ist früh vorführbar. Die Lese-Werkzeuge entstehen ohnehin für den Agenten, nur früher ([projektplan.md](../projektplan.md#7-sprintplan)).

## Umfang

| Nr. | Punkt | Ergebnis |
|---|---|---|
| 1 | Lese-Schicht `tools/` nach ADR-014 | 13 lesende Werkzeuge mit Pydantic-Modellen, geprüften Eingaben, Tests |
| 2 | Lesefunktionen in `storage` | Störung einzeln, Seiten, Diagnosen mehrerer Störungen, Verlauf verdichtet in SQLite, Kontexte mit Nutzung, Ereignisse im Fenster |
| 3 | Technik-Entscheidung | ADR-015: Standardbibliothek + statische Seite + uPlot, keine neue Python-Abhängigkeit |
| 4 | Server und Befehl | `rootping web` (`--port`, `--no-browser`), `[web]` in der Konfiguration, nur `127.0.0.1`, nur lesend |
| 5 | Seiten | Übersicht, Verlauf, Störungen, Störungsdetail, Messrunden, Netz und Geräte, Auswertung, Einstellungen |
| 6 | Vorbereitung KI | Diagnosen je Quelle nebeneinander, Spalte „KI-Agent“, Seite „Auswertung“ mit Übereinstimmung; füllt sich automatisch mit `source = 'agent'` |
| 7 | Doku | weboberflaeche.md, werkzeuge.md, Konfiguration, Architektur, README, diese Seite |

## Nicht im Umfang

- Schreiben aus der Oberfläche (Schwellen ändern, Störungen bestätigen): bewusst nur lesend.
- KI-Diagnose selbst (Sprint 5), Labor-Auswertung mit Trefferquote und Konfusionsmatrix (Sprint 6).
- Filter „nur ein Gerät“ über alle Seiten: Jedes Gerät hat seine eigene Datenbank; Netzwechsel auf einem Gerät stehen unter „Netz und Geräte“. Kommt bei Bedarf in den Backlog.
- Zugriff aus dem Netz, Anmeldung, HTTPS.

## Akzeptanzkriterien

- [x] `rootping web` startet unter Windows und Linux ohne zusätzliche Pakete und öffnet den Browser; ohne Datenbank erklärt die Seite, was fehlt.
- [x] Verlauf zeigt Latenz (Mittel und Spitze), Verlust, Jitter und DNS je Messreihe mit Schwellen, Störungen und Ereignissen; lange Zeiträume bleiben schnell (höchstens `max_points` Punkte pro Linie).
- [x] Jede Störung zeigt Auslöser, auslösende Werte, Gerät und Netz, Regel-Diagnose mit Ursache, Sicherheit, Empfehlung und Belegen; Belege springen zur Runde.
- [x] Jede Zahl der Übersicht führt mit einem Klick zu den Runden dahinter.
- [x] Gerät, eigene IP, Router und VPN sind auf jeder Seite sichtbar.
- [x] Eine Diagnose mit `source = 'agent'` erscheint ohne Codeänderung in Liste, Detail und Auswertung (Test `test_compare_counts_agent_diagnoses_without_code_change`).
- [x] Die Oberfläche greift nur über `tools/` auf Daten zu, die Datenbank nur im Nur-Lesen-Modus.
- [x] Fremder `Host`-Kopf → 403, alles außer GET/HEAD → 405, keine Dateien außerhalb von `static/`.
- [x] Hell und dunkel, nutzbar bis Handy-Breite.

## Definition of Done

Wie im [Projektplan](../projektplan.md#8-arbeitsweise): Akzeptanzkriterien erfüllt, Tests für neue Logik, CI grün auf Windows und Linux, Docstrings und Doku aktualisiert, keine fest verdrahteten Werte (`[web]`), keine echten Netzwerkdaten im Repo, per Pull Request gemergt.

## Abschluss

| Punkt | Stand |
|---|---|
| Ergebnis | Alle Punkte aus dem Umfang umgesetzt (PR „Sprint 3: Weboberfläche“). Zusätzlich: Seite Kennzahlen (Perzentile, Lag-Spitzen, Heatmap), Zustandsstreifen in der Übersicht, Zeitleiste im Störungsdetail, Status im Tab, Browser-Meldungen, CSV-Export. Nach der ersten Rückmeldung (PR „Weboberfläche auf Englisch“, PR „Diagnose durchgehend Englisch“): Oberfläche und Regel-Diagnose-Texte auf Englisch, Zustand nur als Symbol mit Legende, Diagnose-Ansicht mit Kernaussage, Ebenen Router → Internet → DNS, Schritten und Tabelle der schlimmsten Runden. |
| Tests | 56 neue Tests (`test_tools.py`, `test_web.py`, `test_cli.py`); Oberfläche von Hand gegen simulierte Störungen geprüft, hell, dunkel und schmal. |
| Abhängigkeiten | keine neue Python-Abhängigkeit; uPlot 1.6.31 als Datei unter `web/static/vendor/` (MIT). |
| Offen | nichts; mit echten Daten auf einem Windows-Rechner geprüft, ADR-015 angenommen. |
| Erkenntnisse | Die Belege der Regel-Diagnose enthalten Zeitstempel in UTC als Text. Die Oberfläche rechnet sie beim Anzeigen in Ortszeit um; `rootping analyze --details` zeigt weiter UTC (Kandidat für den Backlog). Für Online-Spiele sagen p95/p99, Lag-Spitzen und die Heatmap nach Uhrzeit mehr als Mittelwerte; dafür kam die Seite Kennzahlen hinzu. Eine Diagnose als langer Satz voller Zahlen ist schwer zu lesen; Kernaussage, Ebenen und Tabellen getrennt darzustellen hilft mehr als ein besser formulierter Satz. |
