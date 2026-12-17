# Datenmodell

> Sprint 0 · Stand 26.11.2026, ergänzt 27.11.2026 (Sprint 1) 29.11.2026 (Sprint 2) und 01.12.2026 (Gerät im Kontext) · gehört zu [projektplan.md](projektplan.md)
>
> **Umgesetzt in Sprint 1** (Migration `001_initial.sql`): `measurements`, `network_contexts`, `events`.
> **Umgesetzt in Sprint 2** (Migration `002_incidents_diagnoses.sql`): `incidents`, `diagnoses` und ein Index auf `measurements (ts)`. Wie sie gefüllt werden: [erkennung.md](erkennung.md).
> **Ergänzt am 01.12.2026** (Migration `003_device_in_context.sql`): `network_contexts` merkt sich auch Rechnername und eigene IP.
> `lab_runs` und `incidents.lab_run_id` gibt es seit Migration 004 (Sprint 4, [labor.md](labor.md)); `traceroutes` folgt als eigene Migration, wenn es gebraucht wird.

RootPing speichert alles in **einer SQLite-Datei**. Dieses Dokument beschreibt, welche Tabellen es gibt, warum sie so aussehen und wie man sie später ändert.

## Getroffene Entscheidungen

| # | Frage | Entscheidung | Warum |
|---|---|---|---|
| 1 | Eine Tabelle für alle Messungen oder eine pro Messart? | **Eine Tabelle** `measurements` mit festen Spalten | Nur drei Messarten; Abfragen bleiben einfach. Nachteil: Bei DNS bleiben `loss_pct` und `jitter_ms` leer. |
| 2 | Jedes Ping-Paket oder nur die Zusammenfassung? | **Zusammenfassung pro Messrunde** (z. B. 5 Pakete → Mittelwert, Verlust, Jitter) | Spart Platz (Faktor 5), reicht für die Diagnose. |
| 3 | Diagnosen von Regeln und KI getrennt? | **Eine Tabelle** `diagnoses` mit Spalte `source` (`rules` / `agent`) | Der Vergleich KI vs. Regeln ist eine einzige SQL-Abfrage. |

Weitere kleinere Festlegungen:
- **Zeitstempel** als Text im Format ISO 8601 in UTC (z. B. `2026-11-26T11:56:00.123Z`). Lesbar, sortierbar, keine Zeitzonen-Verwirrung zwischen Windows und Linux. Umrechnung in Ortszeit erst bei der Anzeige.
- **Feste Wertelisten** (z. B. `probe`, `layer`) stehen als Text in der Datenbank und werden im Python-Code über `Enum` geprüft. So bleibt die Datenbank lesbar, und eine neue Messart braucht keine Schemaänderung.
- **Flexible Details** (Belege, Ereignis-Infos) als JSON-Text. SQLite kann JSON direkt abfragen (`json_extract`).

## Überblick

```mermaid
erDiagram
  network_contexts ||--o{ measurements : "gemessen in"
  incidents ||--o{ diagnoses : "wird diagnostiziert von"
  lab_runs |o--o{ incidents : "erzeugt (nur im Labor)"
  network_contexts ||--o{ events : "betrifft"
  incidents |o--o{ traceroutes : "angefordert bei"
```

| Tabelle | Inhalt | Wer schreibt |
|---|---|---|
| `measurements` | Ergebnis jeder Messrunde | Messungen (Probes) |
| `network_contexts` | In welchem Netz wurde gemessen (Heimrouter, Netzwerkkarte, VPN) | Messdienst |
| `events` | Besondere Ereignisse: Messlücke (Ruhezustand), Netzwechsel | Messdienst |
| `incidents` | Erkannte Störungen (Beginn, Ende, Auslöser) | Störungserkennung |
| `diagnoses` | Diagnose zu einem Vorfall, von Regeln oder KI | Regel-Baseline, Agent |
| `lab_runs` | Labor-Durchläufe mit erwarteter Ursache (Ground Truth) | Störungslabor |
| `traceroutes` | Traceroute-Ergebnisse, nur auf Anfrage | CLI, MCP, Agent |

## Tabellen im Detail

### `measurements`

| Spalte | Typ | Beispiel | Bedeutung |
|---|---|---|---|
| `id` | INTEGER PK | 4711 | |
| `ts` | TEXT | `2026-11-26T11:56:00.123Z` | Zeitpunkt der Messrunde (UTC) |
| `probe` | TEXT | `ping_gateway` | Welche Messung (`ping_gateway`, `ping_internet`, `dns_lookup`) |
| `target` | TEXT | `1.1.1.1` | Ziel: Host oder DNS-Server |
| `ok` | INTEGER (0/1) | 1 | Hat die Messung grundsätzlich funktioniert? |
| `latency_ms` | REAL | 12.4 | Ping: mittlere Antwortzeit; DNS: Antwortzeit der Abfrage |
| `loss_pct` | REAL, leer erlaubt | 0.0 | Paketverlust in Prozent (nur Ping) |
| `jitter_ms` | REAL, leer erlaubt | 1.8 | Schwankung der Antwortzeit (nur Ping) |
| `max_ms` | REAL, leer erlaubt | 48.0 | Höchste Antwortzeit in der Runde (nur Ping). Zeigt kurze Lags, die im Mittelwert verschwinden. |
| `error` | TEXT, leer erlaubt | `timeout` | Fehlerart, z. B. `timeout`, `servfail`, `nxdomain`, `unreachable` |
| `context_id` | INTEGER FK, leer erlaubt | 3 | Verweis auf `network_contexts`; leer, wenn kein Netz erkannt wurde (keine Standardroute) |

Index auf `(probe, ts)`, weil fast jede Abfrage lautet: „Werte von Messung X im Zeitraum Y“.

#### Fehlercodes

`error` enthält nur feste, kurze Codes, nie freien Text (wichtig für Regeln und, später, für den KI-Prompt):

| Code | Messung | Bedeutung |
|---|---|---|
| `no_reply` | Ping | Keine einzige Antwort in der Runde (`ok = 0`, `loss_pct = 100`) |
| `no_gateway` | Ping, DNS | Kein Router erkannt (kein Netz oder VPN ohne Router) |
| `timeout`, `nxdomain`, `noanswer`, `servfail`, `dns_error` | DNS | siehe [dns.md](dns.md) |
| `blocked` | DNS | Testname wird von einem Werbeblocker gesperrt (Antwort `0.0.0.0`); `latency_ms` ist trotzdem gefüllt |
| `no_system_dns` | DNS | Kein DNS-Server im Betriebssystem eingerichtet |
| `resolve_failed` | Ping | Ziel ist ein Name (`allow_hostnames`) und ließ sich nicht auflösen; `loss_pct` bleibt leer |
| `probe_error` | alle | Fehler im Programm oder Zeitlimit überschritten; Details im Log |

Ein Ping mit teilweisem Verlust ist `ok = 1` ohne `error`; der Verlust steht in `loss_pct`.

### `network_contexts`

| Spalte | Typ | Beispiel | Bedeutung |
|---|---|---|---|
| `id` | INTEGER PK | 3 | |
| `gateway` | TEXT | `192.168.1.1` | Adresse des Heimrouters, auch bei aktivem VPN |
| `interface` | TEXT | `Ethernet 2` | Netzwerkkarte zum Heimrouter (lesbarer Name) |
| `vpn` | TEXT, Standard `''` | `wg0` | VPN-Karte, über die der Internetverkehr läuft; leer ohne VPN ([netzwerk.md](netzwerk.md)) |
| `host` | TEXT, Standard `''` | `LAPTOP-01` | Name des Rechners, auf dem RootPing misst; leer = unbekannt (Daten vor Migration 003) |
| `local_ip` | TEXT, Standard `''` | `192.168.1.45` | Eigene IPv4-Adresse auf dem Weg zum Heimrouter; leer = unbekannt |
| `first_seen` | TEXT | `2026-11-26T08:00:00Z` | Wann dieser Kontext zum ersten Mal auftrat |

**Festlegung aus Sprint 1, erweitert am 01.12.2026:** `(gateway, interface, vpn, host, local_ip)` ist eindeutig (ADR-012). Ursprünglich waren es nur die ersten drei Spalten. RootPing kann auf mehreren Rechnern laufen (z. B. PC und Laptop), und bei jeder Messung soll klar sein, auf welchem Gerät und in welcher Umgebung sie entstand. Deshalb gehören Rechnername und eigene IP dazu: Gleiches Netz auf einem anderen Gerät ist ein anderer Kontext, und eine neue eigene IP (z. B. neue Zuteilung durch den Router) ist ein Netzwechsel mit Ereignis. Migration 003 baut die Tabelle dafür neu auf (SQLite kann `UNIQUE` nicht ändern); die IDs und damit alle Verweise bleiben gleich. Kehrt man in ein bekanntes Netz zurück (z. B. abends wieder ins Heim-WLAN), wird die bestehende Zeile wiederverwendet. So landen alle Messungen aus dem Heimnetz unter einem Kontext.

**Warum eine eigene Tabelle?** Gateway und Interface ändern sich selten. Statt sie in jeder Messung zu wiederholen, steht dort nur die Nummer. Ändert sich der Kontext (VPN an, anderes WLAN), entsteht ein Ereignis `network_change` und, falls das Netz neu ist, eine neue Zeile. Die Störungserkennung vergleicht nur Messungen aus demselben Kontext und vermeidet so Fehlalarme.

### `events`

| Spalte | Typ | Beispiel | Bedeutung |
|---|---|---|---|
| `id` | INTEGER PK | 12 | |
| `ts` | TEXT | | Zeitpunkt |
| `type` | TEXT | `gap` | `gap` (Messlücke, z. B. Ruhezustand), `network_change`, `service_start` oder `service_stop` (Start und ordentliches Ende des Messdiensts, seit Sprint 2) |
| `context_id` | INTEGER FK, leer erlaubt | 3 | Betroffener Netzwerk-Kontext |
| `details` | TEXT (JSON) | `{"gap_seconds": 3600}` | Zusätzliche Infos |

### `incidents`

| Spalte | Typ | Beispiel | Bedeutung |
|---|---|---|---|
| `id` | INTEGER PK | 7 | |
| `start_ts` | TEXT | | Beginn der Störung: erste auffällige Runde der auslösenden Messreihe |
| `end_ts` | TEXT, leer erlaubt | | Ende (leer, solange sie andauert) |
| `end_reason` | TEXT, leer erlaubt | `resolved` | Warum sie endete: `resolved` (wieder unauffällig), `gap`, `network_change`, `service_stop`. Nur zusammen mit `end_ts` gefüllt (CHECK). *Neu in Sprint 2.* |
| `trigger` | TEXT (JSON) | siehe unten | Was die Erkennung ausgelöst hat |
| `context_id` | INTEGER FK, leer erlaubt | 3 | In welchem Netz (leer ohne Netz) |
| `lab_run_id` | INTEGER FK, leer erlaubt | 2 | Nur im Labor: zu welchem Laborlauf die Störung gehört. Angelegt mit Migration 004 (`ALTER TABLE … ADD COLUMN`); außerhalb des Labors immer leer. |

Beispiel für `trigger`:

```json
{"probe": "ping_internet", "target": "1.1.1.1", "rule": "gehaeuft",
 "measurement_id": 4711, "detected_ts": "2026-11-29T13:10:40.000Z",
 "violations": [{"metric": "loss_pct", "value": 20.0, "threshold": 0}]}
```

`rule` ist `anhaltend` oder `gehaeuft`, `detected_ts` der Zeitpunkt der Runde, mit der die Störung erkannt wurde (für die Kennzahl „Zeit bis zur Erkennung“).

Pro Netzwerk-Kontext ist höchstens eine Störung gleichzeitig offen ([erkennung.md](erkennung.md#nur-eine-störung-zur-zeit)).

### `diagnoses`

| Spalte | Typ | Beispiel | Bedeutung |
|---|---|---|---|
| `id` | INTEGER PK | 21 | |
| `incident_id` | INTEGER FK | 7 | Zu welchem Vorfall |
| `source` | TEXT | `agent` | `rules` oder `agent` |
| `layer` | TEXT | `provider` | Hauptursache: `heimnetz`, `provider`, `ziel`, `dns`, `keine_stoerung`, `unklar` |
| `other_layers` | TEXT (JSON), Standard `[]` | `["dns"]` | Weitere gleichzeitige Ursachen (z. B. Szenario „kombiniert“). Die Regeln füllen das nie. |
| `cause` | TEXT | „Paketverlust ab dem Provider, Router unauffällig“ | Ursache in einem Satz |
| `confidence` | REAL, leer erlaubt | 0.8 | Sicherheit 0 bis 1. Bei den Regeln: Anteil auffälliger Runden der entscheidenden Messreihe; leer bei `keine_stoerung` und `unklar` |
| `evidence` | TEXT (JSON) | `[{"measurement_id": 4711, "note": "30 % Verlust zu 1.1.1.1"}]` | Belege mit Verweis auf Messwerte; `measurement_id` leer bei Zusammenfassungen einer Messreihe |
| `recommendation` | TEXT | „Provider-Störung prüfen“ | Empfehlung |
| `model` | TEXT, leer erlaubt | `claude-…` | Nur Agent: verwendetes Modell |
| `tokens_in` / `tokens_out` | INTEGER, leer erlaubt | | Nur Agent: Tokenverbrauch |
| `cost_usd` | REAL, leer erlaubt | 0.004 | Nur Agent: Kosten |
| `duration_ms` | INTEGER | 3200 | Dauer der Diagnose |
| `created_ts` | TEXT | | Zeitpunkt |
| `details` | TEXT (JSON), Standard `{}` | `{"prompt_version": "agent-v1", "tool_calls": [...]}` | Seit Migration 005. Nur Agent: Prompt-Version, Modus, Effort, ausgeliefertes Modell, SDK-Version, Werkzeugaufrufe, Tokens nach Art, nicht belegte Belege ([agent.md](agent.md#was-gespeichert-wird)). Die Regeln lassen es leer |

`tokens_in` zählt beim Agenten alle Eingabe-Tokens, auch die aus dem Prompt-Cache; die Aufteilung steht in `details.usage`. Auswerten lässt sich `details` direkt in SQLite, z. B. `json_extract(details, '$.prompt_version')`.

### `lab_runs`

| Spalte | Typ | Beispiel | Bedeutung |
|---|---|---|---|
| `id` | INTEGER PK | 2 | |
| `scenario` | TEXT | `provider_verlust` | Name des Szenarios ([diagnose.md](diagnose.md#testszenarien-fürs-labor)) |
| `expected_layer` | TEXT | `provider` | Ground Truth (Hauptursache) |
| `expected_other` | TEXT (JSON), Standard `[]` | `["dns"]` | Weitere erwartete Ursachen |
| `start_ts` / `end_ts` | TEXT | | Beginn und Ende der **Störungsphase** (nicht des ganzen Laufs) |
| `params` | TEXT (JSON) | `{"faults": ["wan: loss 5%"], "repeat": 1, "git": "baseline-v1"}` | Störungen, Nummer der Wiederholung, Dauer der Phasen, Programmstand; `mode: "simulation"` bei `rootping lab demo` |

### `traceroutes`

| Spalte | Typ | Beispiel | Bedeutung |
|---|---|---|---|
| `id` | INTEGER PK | 5 | |
| `ts` | TEXT | | Zeitpunkt |
| `target` | TEXT | `1.1.1.1` | Ziel |
| `requested_by` | TEXT | `agent` | `cli`, `mcp` oder `agent` |
| `incident_id` | INTEGER FK, leer erlaubt | 7 | Bei welcher Störung (falls vorhanden) |
| `hops` | TEXT (JSON) | `[{"nr": 1, "ip": "192.168.1.1", "ms": [1.2]}, {"nr": 2, "ip": null, "ms": []}]` | Hops; `ip: null` = keine Antwort (`*`) |
| `reached` | INTEGER (0/1) | 1 | Ziel erreicht? |
| `duration_ms` | INTEGER | 14500 | Dauer |

## Beispiel: der Vergleich als eine Abfrage

```sql
-- Trefferquote pro Quelle (Regeln vs. Agent) über alle Labor-Durchläufe
SELECT d.source,
       COUNT(*)                                        AS diagnosen,
       AVG(d.layer = r.expected_layer)                 AS trefferquote,
       SUM(d.cost_usd)                                 AS kosten_usd
FROM diagnoses d
JOIN incidents i ON i.id = d.incident_id
JOIN lab_runs  r ON r.id = i.lab_run_id
GROUP BY d.source;
```

## Datenmenge und Aufbewahrung

Mit den Standard-Intervallen (Router + 3 Internet-Ziele, je 1 Ping pro Sekunde, zusammengefasst alle 10 s; 2 DNS-Server alle 30 s) entstehen etwa **40.000 Zeilen pro Tag**, grob 4 MB. Bei einer Aufbewahrung von 30 Tagen (konfigurierbar) bleibt die Datei bei rund 120 MB. Ältere Messungen werden täglich gelöscht; Vorfälle und Diagnosen bleiben.

## Änderbarkeit: Schema-Versionen

- Die aktuelle Schema-Version steht in SQLite selbst (`PRAGMA user_version`).
- Jede Änderung ist eine kleine nummerierte SQL-Datei unter `rootping/storage/migrations/` (z. B. `002_add_ipv6_column.sql`).
- Beim Start prüft RootPing die Version und spielt fehlende Migrationen der Reihe nach ein.
- Der restliche Code greift **nur über das Modul `storage`** auf die Datenbank zu. Wer später z. B. auf PostgreSQL wechseln will, ändert nur dieses Modul.

## Offen für spätere Themen

- Welche Schwellwerte lösen einen Vorfall aus? → [diagnose.md](diagnose.md), umgesetzt in Sprint 2: [erkennung.md](erkennung.md). Ob eine Runde „auffällig“ ist, wird beim Abfragen aus den Schwellen berechnet und nicht gespeichert, damit geänderte Schwellen auch für alte Daten gelten.
- Wie liefert eine Probe ihr Ergebnis an `storage`? → `docs/probes.md`
