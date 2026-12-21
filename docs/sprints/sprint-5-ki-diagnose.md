# Sprint 5: KI-Diagnose

> Zeitraum: ab 08.12.2026 · gehört zu [projektplan.md](../projektplan.md#7-sprintplan) · Doku: [agent.md](../agent.md), Werkzeuge: [werkzeuge.md](../werkzeuge.md) · Entscheidungen: [ADR-008](../adr/008-agent-mit-messages-api.md), [ADR-014](../adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md), [ADR-017](../adr/017-agent-erste-nachricht-und-antwort.md), [ADR-018](../adr/018-anbieter-waehlbar-standard-kostenlos.md)

## Ziel

Ein KI-Agent diagnostiziert Störungen: Er liest die Messungen über die Lese-Werkzeuge aus `tools/`, misst im Betrieb bei Bedarf nach und schreibt eine strukturierte Diagnose (`source = agent`) in dieselbe Tabelle wie die Regeln. Ein erster Vergleich KI gegen Regeln läuft über die Labor-Demo. Der Agent bleibt schlank: eine eigene Schleife, feste Limits, nachvollziehbare Kosten. Das Sprachmodell ist wählbar, Standard ist ein kostenloser Anbieter, damit jeder die KI-Diagnose ohne Bezahlung ausprobieren kann.

## Warum jetzt

Seit Sprint 4 gibt es Störungen mit bekannter Ursache (Labor und Demo). Damit lässt sich der Agent an denselben Daten wie die Regeln messen. Die verbindliche Auswertung mit allen Kennzahlen und der MCP-Server folgen in Sprint 6; dafür muss der Agent vorher stehen und als `agent-v1` eingefroren sein.

## Umfang

| Nr. | Punkt | Ergebnis |
|---|---|---|
| 1 | Einstellungen | `[agent]` in der Konfiguration: Modell, Effort, Limits für Werkzeugaufrufe, Tokens, Zeit und Zeilen, Tages- und Auswertungsbudget, Preise je Modell (`agent/settings.py`) |
| 2 | Antwort | Pydantic-Modell `AgentAnswer` mit Prüfungen, JSON-Schema für die strukturierte Ausgabe (`agent/answer.py`) |
| 3 | Werkzeugkasten | `agent/toolbox.py`: lesende Werkzeuge (`get_measurements`, `get_stream_stats`, `get_events`, `list_incidents`), im Betrieb zusätzlich `get_rule_diagnosis`, `ping_now`, `dns_lookup_now`; strikte Schemas, Zeilenlimit, Diagnosen ausgeblendet |
| 4 | Live-Werkzeuge | `tools/live.py`: eine frische Messrunde nur für konfigurierte Ziele, mit Bewertung, ohne Speichern |
| 5 | Prompt | `agent/prompt.py`, Version `agent-v1`: Schichten, Regeln für das Ergebnis, allgemeines Netzwerkwissen, Arbeitsweise; erste Nachricht mit Störung und Kennzahlen |
| 6 | Schleife | `agent/loop.py`: Messages API, Werkzeugaufrufe gesammelt zurück, Grenze mit `tool_choice = none`, Abbruchgründe, Tokens und Kosten mit Prompt-Cache, Belege gegengeprüft |
| 7 | Speichern | Migration 005 (`diagnoses.details`), `agent/runs.py` mit Tagesbudget |
| 8 | Befehle | `rootping diagnose ID [--agent] [--model] [--live/--no-live] [--db]`, `rootping lab agent [ordner] [--model …] [--repeat] [--budget]`; `rootping lab summary` zeigt Regeln und Agent |
| 9 | Anbieter wählbar | `agent/providers/`: gemeinsame Schnittstelle, Claude (SDK), OpenAI-kompatibel (Standardbibliothek) für DeepSeek (Standard seit 17.12.2026), Gemini, Mistral, Groq, OpenRouter, Ollama; Warten bei Limits der Gratis-Stufen; `--provider` ([ADR-018](../adr/018-anbieter-waehlbar-standard-kostenlos.md)) |
| 10 | Tests | 77 neue Tests ohne Netz und ohne Schlüssel (`tests/test_agent.py` mit nachgebautem Claude-Client, `tests/test_providers.py` mit nachgebautem Chat-Completions-Dienst) |
| 11 | Doku | agent.md, ADR-017, ADR-018, Werkzeuge, Datenmodell, Konfiguration, Architektur, Labor, Projektplan, README, diese Seite |

## Nicht im Umfang

- MCP-Server (Sprint 6).
- Traceroute als Werkzeug ([ADR-005](../adr/005-traceroute-auf-anfrage.md)); bleibt optional.
- Automatische Agent-Diagnose bei jeder Störung im Messdienst. Erst wenn die Auswertung Kosten und Nutzen zeigt.
- Verbindliche Auswertung mit Konfusionsmatrix und allen Kennzahlen nach [auswertung.md](../auswertung.md) (Sprint 6).
- Agent-Diagnosen per Knopf in der Weboberfläche: Die Oberfläche bleibt nur lesend ([ADR-015](../adr/015-weboberflaeche-standardbibliothek-und-uplot.md)); sie zeigt gespeicherte Agent-Diagnosen und verweist auf den Befehl.

## Akzeptanzkriterien

- [x] `rootping diagnose ID --agent` diagnostiziert eine Störung und speichert sie mit Modell, Tokens, Kosten, Dauer und Werkzeugaufrufen.
- [x] Fehlt der Schlüssel des Anbieters, sagt RootPing das vor der ersten Anfrage, mit Abhilfe (Variable und wo es einen Schlüssel gibt).
- [x] Ohne Bezahlung nutzbar: Standard ist ein kostenloser Anbieter; Limits der Gratis-Stufe führen zu Warten statt Absturz (Tests).
- [x] In der Auswertung (`rootping lab agent`) sieht der Agent weder Regel-Diagnosen noch Szenario-Daten und hat keine Live-Werkzeuge (Test).
- [x] Werkzeugaufrufe, Tokens und Kosten sind begrenzt; Tages- und Auswertungsbudget greifen (Tests).
- [x] Belege mit Messrunden, die der Agent nie gesehen hat, werden nicht gespeichert (Test).
- [x] Ein abgebrochener `lab agent` macht beim nächsten Aufruf weiter.
- [x] Alle Tests laufen ohne Netz und ohne API-Schlüssel; CI grün auf Windows und Linux.
- [x] Erster Vergleich über die 14 Demo-Läufe mit einem echten Sprachmodell (DeepSeek, [Ergebnis](../ergebnisse/agent-v1-demo.md)).
- [x] Git-Tag `agent-v1` gesetzt, bevor der erste echte Auswertungslauf startet (21.12.2026, Commit 5e6afde).

## Definition of Done

Wie im [Projektplan](../projektplan.md#8-arbeitsweise): Akzeptanzkriterien erfüllt, Tests für neue Logik, CI grün auf Windows und Linux, Docstrings und Doku aktualisiert, keine fest verdrahteten Werte (Modell, Limits und Preise in der Konfiguration), keine Schlüssel und keine echten Netzwerkdaten im Repo, per Pull Request gemergt.

## Zwischenstand

| Punkt | Stand |
|---|---|
| Ende-zu-Ende ohne API | Mit nachgebautem Client über alle 14 Demo-Läufe: Diagnosen gespeichert, `lab summary` zeigt Regeln und Agent nebeneinander, `diagnose --db` gibt die volle Diagnose aus. Die erste Nachricht hat rund 3.300 Zeichen. |
| Regeln in der Demo | 11 von 14 (wie in Sprint 4). `grenzwert` erzeugt keine Störung; dort hat auch der Agent nichts zu diagnostizieren und kann nur durch die Erkennung „richtig“ sein. |
| Erwartete Kosten | Mit dem Standard DeepSeek (seit 17.12.2026, vorher Gemini) etwa 1 bis 2 Cent pro Diagnose, mit den Gratis-Stufen keine. Mit Claude Opus 5.5 grob 0,10 bis 0,20 US-Dollar pro Diagnose, die 13 Störungen der Demo also etwa 1 bis 3 US-Dollar. Gemessene Werte folgen mit dem ersten echten Lauf. |
| Anbieter | Recherche der Gratis-Stufen am 08.12.2026 (ADR-018). Zuerst wurde Groq Standard (offizielle, aktuelle Limits, keine Handynummer). Ende-zu-Ende-Test gegen einen lokalen Chat-Completions-Server: Werkzeugaufruf, Warten nach HTTP 429 und gespeicherte Diagnose funktionieren. |
| Erster echter Lauf (09.12.2026) | Labor-Demo auf einem Windows-Laptop: Regeln 11 von 14, keine Fehlalarme. Agent mit Groq: zuerst HTTP 400, weil Groq JSON-Modus und Werkzeuge nicht zusammen erlaubt (behoben: Schema dann nur im Prompt, sonst Nachfrage ohne `response_format`); danach HTTP 413, weil jede Anfrage (8.200 bis 11.000 Tokens samt Antwortlänge) über dem Gratis-Limit von 8.000 Tokens pro Minute liegt. Folge: Gemini wird Standard, Groq bleibt für kurze Diagnosen wählbar. |
| Lauf mit Gemini (09.12.2026) | Erste echte KI-Diagnose: `provider_verlust` → provider, Sicherheit 0,95 (richtig; Regeln: provider, 0,50), 6 Werkzeugaufrufe, rund 60.000 Eingabe-Tokens, 11 Minuten. Danach war das Gratis-Kontingent erschöpft (HTTP 429), die übrigen Läufe folgen an weiteren Tagen. Folgen: weniger Messrunden je Werkzeugaufruf bei Gratis-Anbietern, vollständige Fehlermeldungen, Wiederholung nach Zeitüberschreitung, klarere Zählung in `lab summary`. |
| Standard DeepSeek (17.12.2026) | Keine Gratis-Stufe trägt mehrere Diagnosen (Gemini nach einer erschöpft, Mistral ohne Gratis-API, Groq zu enge Token-Grenze). Standard daher `deepseek` (`deepseek-flash`), Preise in `DEFAULT_PRICES`, damit Kosten und Budgets greifen. In der Weboberfläche erklärt ein kleines Info-Fenster unter „Settings“ API-Schlüssel und Kosten. |
| Erster Vergleich (21.12.2026) | Demo auf Windows mit `deepseek-flash`, Stand `agent-v1`: Regeln 11 von 14, Agent 13 von 14. Der Agent trifft zusätzlich `router_ping_langsam` und `kombiniert`; `grenzwert` verfehlen beide, weil keine Störung erkannt wird. 0,056 US-Dollar für 12 Diagnosen, 63 s. Details: [agent-v1-demo.md](../ergebnisse/agent-v1-demo.md). Offen: derselbe Vergleich auf den 42 echten Laborläufen (baseline-v1). |
