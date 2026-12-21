# Architektur (Stand Sprint 5)

> Stand 08.12.2026 · beschreibt den Code unter `src/rootping/` · gehört zu [projektplan.md](projektplan.md)

Diese Seite ist die Landkarte des Codes: welche Module es gibt, wer wen aufruft und wo man etwas ändert. Die Gründe für die großen Entscheidungen stehen in den [ADRs](adr/README.md).

## Überblick

```mermaid
flowchart LR
  cli["cli.py<br>run · check · status · analyze · diagnose · web"] --> service["service.py"]
  cli --> config["config.py<br>TOML + Umgebung"]
  service --> sched["scheduler.py<br>Takt · Sicherheitsnetz"]
  service --> reg["probes/__init__.py<br>PROBES-Liste"]
  reg --> ping["probes/ping.py<br>ping_gateway · ping_internet"]
  reg --> dnsp["probes/dns.py<br>dns_lookup"]
  ping --> icmp["net/icmp.py<br>echo()"]
  ping -.->|nur Namensziele| res["net/resolve.py<br>resolve_ipv4()"]
  dnsp --> dnsq["net/dns_query.py<br>query()"]
  icmp --> plat["platform/<br>linux.py · windows.py"]
  ping -. Router .-> plat
  sched -. Router .-> plat
  sched -- ProbeResult --> storage[("storage/<br>SQLite")]
  service --> engine["analysis/engine.py<br>Analyzer"]
  sched -. nach jeder Runde .-> engine
  engine --> anomaly["analysis/anomaly.py<br>Stufe 1"]
  engine --> detector["analysis/detector.py<br>Stufe 2"]
  engine --> rules["analysis/rules.py<br>Regel-Baseline"]
  engine <--> storage
  cli -. status · analyze .-> report["analysis/report.py<br>Texte"]
  report --> engine
  cli -. web .-> web["web/server.py<br>Weboberfläche"]
  web --> tools["tools/<br>lesende Werkzeuge"]
  tools --> storage
  cli -. diagnose --agent .-> agent["agent/<br>Claude-Agent"]
  agent --> tools
  agent --> prov["agent/providers/<br>DeepSeek · Gemini · Claude …"]
  prov -. HTTPS .-> llm(("Sprachmodell"))
```

**Lesart:** Pfeile zeigen „ruft auf“. Die Probes geben ihre Ergebnisse an den Scheduler zurück; der Scheduler schreibt Messungen und Ereignisse über `storage` in die Datenbank. Nach jeder Runde liest der `Analyzer` das Neue und schreibt Störungen und Diagnosen, im selben Event-Loop, also nie gleichzeitig mit dem Scheduler ([ADR-013](adr/013-auswertung-aus-der-datenbank.md)).

## Module

| Modul | Aufgabe | Ändern, wenn … | Doku |
|---|---|---|---|
| `cli.py` | Befehle `run`, `check`, `status`, `analyze`, `diagnose`, `web`, `start`, `log`, nur Ein- und Ausgabe | ein Befehl dazukommt | [entwicklung.md](entwicklung.md), [erkennung.md](erkennung.md#befehle) |
| `config.py` | Konfiguration lesen und prüfen (pydantic-settings) | eine Einstellung dazukommt | [konfiguration.md](konfiguration.md) |
| `service.py` | Baut aus der Konfiguration Probes, Scheduler und Analyzer und startet sie | selten | [messdienst.md](messdienst.md) |
| `scheduler.py` | Fester Takt, Fehlerfang, Messlücken, Netzwechsel, Speichern | sich am Ablauf etwas ändert | [messdienst.md](messdienst.md) |
| `probes/base.py` | Schnittstelle `Probe`, `ProbeResult`, `ProbeSettings` | nie ohne ADR | [probes.md](probes.md) |
| `probes/ping.py` | Ping-Runde: 1 Echo pro Sekunde, Zusammenfassung | sich die Ping-Messung ändert | [ping.md](ping.md) |
| `probes/summary.py` | Reine Rechnung: Mittelwert, Maximum, Verlust, Jitter | sich eine Kennzahl ändert | [diagnose.md](diagnose.md#jitter-definition) |
| `probes/dns.py` | DNS-Runde: eine Abfrage pro Server | sich die DNS-Messung ändert | [dns.md](dns.md) |
| `net/icmp.py` | Ein einzelnes Echo, gleich auf beiden Systemen | der Ping-Weg wechselt | [ping.md](ping.md) |
| `net/dns_query.py` | Eine DNS-Abfrage mit fester Fehlerart | sich die Fehlerarten ändern | [dns.md](dns.md) |
| `net/resolve.py` | Namen über das Betriebssystem auflösen (nur Ping-Ziele mit `allow_hostnames`) | sich die Auflösung ändert | [ping.md](ping.md#websites-gezielt-testen) |
| `platform/` | Alles Betriebssystem-Spezifische (Ping, Router, VPN, DNS-Server der Karte) | Windows- oder Linux-Verhalten | [ping.md](ping.md), [netzwerk.md](netzwerk.md) |
| `storage/` | Einziger Datenbankzugriff, Migrationen | sich das Schema ändert | [datenmodell.md](datenmodell.md) |
| `analysis/model.py` | Datentypen: Messung, Ereignis, Störung, Diagnose, Wertelisten (`Layer`, `Source`, `EndReason`) | ein Feld dazukommt | [datenmodell.md](datenmodell.md) |
| `analysis/anomaly.py` | Stufe 1: Ist eine Runde auffällig? Schwellen `[thresholds]` | sich eine Schwelle oder Kennzahl ändert | [erkennung.md](erkennung.md#stufe-1-auffälligkeit) |
| `analysis/detector.py` | Stufe 2: Beginn und Ende einer Störung (Zustandsmaschine) | sich Öffnen oder Schließen ändert | [erkennung.md](erkennung.md#stufe-2-störungen) |
| `analysis/rules.py` | Regel-Baseline: Entscheidungsbaum, Texte, Empfehlungen | sich eine Regel ändert | [erkennung.md](erkennung.md#die-regel-baseline) |
| `analysis/engine.py` | Liest neue Zeilen, verbindet die Schritte, schreibt in eine Senke (Datenbank oder Speicher) | selten | [ADR-013](adr/013-auswertung-aus-der-datenbank.md) |
| `analysis/report.py` | Texte für `status`, `analyze` und `diagnose` | sich die Ausgabe ändert | [erkennung.md](erkennung.md#befehle) |
| `tools/` | Lese-Schicht: lesende Werkzeuge über die Datenbank, feste Rückgabetypen (Pydantic); `tools/live.py` misst auf Wunsch jetzt (`ping_now`, `dns_lookup_now`) | ein Werkzeug dazukommt | [werkzeuge.md](werkzeuge.md) |
| `agent/` | KI-Agent: Einstellungen, Antwortschema, Werkzeugkasten, Prompt, Schleife, Speichern und Laborläufe (`runs.py`) | sich Prompt, Werkzeuge oder Limits ändern | [agent.md](agent.md) |
| `agent/providers/` | Anbieter des Sprachmodells: gemeinsame Schnittstelle, Claude (SDK), OpenAI-kompatible Dienste (Standardbibliothek) | ein Anbieter dazukommt | [agent.md](agent.md#anbieter), [ADR-018](adr/018-anbieter-waehlbar-standard-kostenlos.md) |
| `web/` | Weboberfläche: Server (`server.py`) und statische Seite (`static/`) | sich eine Seite oder Route ändert | [weboberflaeche.md](weboberflaeche.md) |
| `lab/` | Störungslabor: Szenarien, Namespaces und `tc`, Laborlauf, Demo-Simulation, Vorschau, Befehle `rootping lab …`; läuft getrennt vom Messdienst | sich ein Szenario oder das Labornetz ändert | [labor.md](labor.md) |
| `logsetup.py` | Logging in Konsole (stderr) und Datei | selten | – |
| `journal.py` | Netz-Logbuch `network.log`: lesbare Textdatei mit Auffälligkeiten, Störungen, Diagnosen und regelmäßigem Status | sich Inhalt oder Format des Logbuchs ändert | [logbuch.md](logbuch.md) |
| `timeutil.py` | Zeitstempel in UTC und genau einem Format | nie | [datenmodell.md](datenmodell.md) |

## Regeln, die der Code einhält

1. **Messen und Speichern sind getrennt.** Eine Probe kennt keine Datenbank. Dadurch läuft sie unverändert im Labor und ist ohne Datenbank testbar.
2. **Betriebssystem-Unterschiede stecken nur in `platform/`.** Der Rest weiß nicht, ob er unter Windows oder Linux läuft.
3. **Keine fest verdrahteten Werte.** Ziele, Intervalle und Timeouts kommen aus der Konfiguration. Ausnahme mit Begründung: der feste Echo-Abstand von 1 s ([ADR-006](adr/006-ping-ueber-betriebssystem-schnittstellen.md)).
4. **Ein Thread, ein Event-Loop.** Alles läuft in `asyncio`. Einzige Ausnahme: der blockierende Windows-Ping läuft über `asyncio.to_thread`. Deshalb gibt es nie zwei gleichzeitige Schreibzugriffe auf die Datenbank, auch nicht durch die Störungserkennung.
5. **Fachlogik ohne Datenbank.** Auffälligkeit, Störungserkennung und Regeln sind reine Funktionen bzw. eine Zustandsmaschine. Nur `analysis/engine.py` kennt `storage`. So laufen dieselben Regeln live, nachträglich (`rootping analyze`) und später beim Agenten.
6. **Fehler sind Daten.** Ein nicht erreichbares Ziel ist kein Absturz, sondern eine Zeile mit `ok = 0` und einem festen Fehlercode ([datenmodell.md](datenmodell.md#fehlercodes)).
7. **Kein Code ohne Doku.** ruff prüft in der CI, dass jedes Modul und jede öffentliche Funktion einen Docstring hat.
8. **Tests ohne Internet.** Netzwerkaufrufe werden in Tests ersetzt. Echte Pings gehen nur an `127.0.0.1`, echte DNS-Abfragen nur an einen Test-Server auf `127.0.0.1`.

## Oberflächen: Weboberfläche, Agent und MCP

> Oberfläche und Lese-Werkzeuge sind seit Sprint 3 gebaut, Agent und Live-Werkzeuge seit Sprint 5; der MCP-Server folgt in Sprint 6. Entscheidung zu den Werkzeugen: [ADR-014](adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md).

```mermaid
flowchart LR
  agent["agent/<br>Schleife · Limits"] --> tools
  mcp["mcp_server.py<br>stdio"] --> tools
  web["web/<br>lokale Oberfläche"] --> tools
  tools["tools/<br>lesend · live"] --> storage[("storage/<br>nur lesen")]
  tools -. nur live .-> probes["probes/"]
  tools --> analysis["analysis/<br>Erkennung · Regeln"]
```

**Grundsatz:** Agent, MCP-Server und Weboberfläche sind nur *Oberflächen*. Sie lesen ausschließlich über das Paket `tools/`, nie direkt über `storage`. Einzige Schreibstelle des Agenten ist das Speichern seiner fertigen Diagnose in `agent/runs.py` (`add_diagnosis`, wie die Regeln). Neue Fähigkeiten entstehen als Werkzeug in `tools/` und stehen dann allen drei zur Verfügung.

### Agent (seit Sprint 5 gebaut)

`rootping diagnose ID --agent` und `rootping lab agent` rufen `agent/loop.py`: eine eigene Schleife, die über `agent/providers/` mit dem gewählten Sprachmodell spricht (Standard DeepSeek, etwa 1 bis 2 Cent pro Diagnose), die Werkzeuge aus `agent/toolbox.py` (eine dünne Hülle um `tools/`) aufruft und am Ende eine geprüfte Diagnose zurückgibt. Ablauf, Prompt, Anbieter, Kosten: [agent.md](agent.md), Entscheidungen: [ADR-008](adr/008-agent-mit-messages-api.md), [ADR-017](adr/017-agent-erste-nachricht-und-antwort.md), [ADR-018](adr/018-anbieter-waehlbar-standard-kostenlos.md).

### Weboberfläche (seit Sprint 3 gebaut)

`rootping web` startet einen kleinen Server (`web/server.py`, Standardbibliothek), der die Werkzeuge aus `tools/` als JSON ausliefert, dazu eine statische Seite mit Diagrammen (uPlot). Nur `127.0.0.1`, nur lesend. Seiten, Schnittstelle und Erweitern: [weboberflaeche.md](weboberflaeche.md), Entscheidung: [ADR-015](adr/015-weboberflaeche-standardbibliothek-und-uplot.md).

## Sicherheit

| Thema | Umsetzung |
|---|---|
| Rechte | Ping ohne Admin bzw. root ([ping.md](ping.md)); RootPing braucht nie erhöhte Rechte. |
| Unterprozesse | Keine. Ping und Router-Erkennung laufen über Betriebssystem-Schnittstellen. |
| Eingaben | Ping- und DNS-Ziele müssen IPv4-Adressen sein, geprüft beim Start ([ADR-011](adr/011-ping-ziele-adressen-namen-nur-auf-wunsch.md)). |
| Datenbank | Werte nur über Platzhalter (`?`), nie in SQL-Text eingesetzt. Einzige Ausnahme: die Versionsnummer beim Migrieren, eine aus dem Dateinamen geprüfte Zahl. `STRICT`-Tabellen prüfen Typen. Ein Nur-Lesen-Modus für spätere Werkzeuge ist vorhanden. |
| Geheimnisse | Keine im Code oder in der Konfiguration. `config.toml` und `*.db` stehen in `.gitignore`, weil sie echte Netzwerkdaten enthalten. |
| Weboberfläche | Nur `127.0.0.1`, nur GET, Datenbank nur lesend, Prüfung des `Host`-Kopfs, Content-Security-Policy ([weboberflaeche.md](weboberflaeche.md#sicherheit)). |
| Lieferkette | `uv.lock` mit Hashes, 7 Tage Cooldown, Dependabot mit Cooldown, Actions auf SHA gepinnt, zizmor in der CI. |
