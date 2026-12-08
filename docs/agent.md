# KI-Agent: Störungen mit Claude diagnostizieren

> Stand 08.12.2026 · Code: `src/rootping/agent/`, Live-Werkzeuge: `src/rootping/tools/live.py` · Entscheidungen: [ADR-008](adr/008-agent-mit-messages-api.md), [ADR-014](adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md), [ADR-017](adr/017-agent-erste-nachricht-und-antwort.md)

Bei einer Störung grenzt ein Claude-Agent die Ursache Schicht für Schicht ein. Er liest die gespeicherten Messungen mit denselben Werkzeugen wie die Weboberfläche, kann im Betrieb Router, Internet-Ziele und DNS nachmessen und schreibt seine Diagnose in dieselbe Tabelle wie die Regel-Baseline (`diagnoses`, Spalte `source = agent`). Die Weboberfläche zeigt beide Diagnosen nebeneinander.

## Einrichten

Der Agent braucht Zugang zur Claude API (ein Konto in der Claude Console, unabhängig von claude.ai). Zwei Wege:

1. **Anmeldung im Browser, ohne Schlüssel:** `ant auth login` (Kommandozeile der Claude API). Das SDK findet die Anmeldung danach von selbst.
2. **API-Schlüssel** in der Umgebungsvariable `ANTHROPIC_API_KEY`:
   - Windows (PowerShell, für die aktuelle Sitzung): `$env:ANTHROPIC_API_KEY = "sk-ant-…"`; dauerhaft: `setx ANTHROPIC_API_KEY "sk-ant-…"` und ein neues Fenster öffnen.
   - Linux: `export ANTHROPIC_API_KEY=sk-ant-…`

Der Schlüssel gehört nie in `config.toml` oder ins Repository. Fehlt der Zugang, meldet RootPing das vor der ersten Anfrage mit genau diesem Hinweis.

## Benutzung

```
uv run rootping diagnose 7                 # Diagnosen der Störung #7 zeigen (Regeln, Agent)
uv run rootping diagnose 7 --agent         # Agent diagnostizieren lassen und speichern
uv run rootping diagnose 7 --agent --no-live --model claude-sonnet-5-5
uv run rootping diagnose 1 --db pfad/zu/laborlauf.db   # andere Datenbank, z. B. ein Laborlauf

uv run rootping lab demo                   # 14 simulierte Laborläufe (Sekunden, kostenlos)
uv run rootping lab agent                  # Agent diagnostiziert jede Störung darin (kostet Geld)
uv run rootping lab summary ~/rootping-lab/demo   # Regeln und Agent im Vergleich
```

`lab agent` nimmt standardmäßig den Ordner der Demo. Mit `--model` (mehrfach möglich) laufen mehrere Modelle, mit `--repeat 3` drei Diagnosen je Störung und Modell, mit `--budget 2` höchstens 2 US-Dollar. Schon vorhandene Diagnosen zählen mit: Ein abgebrochener Lauf macht beim nächsten Aufruf dort weiter.

## Ablauf einer Diagnose

```mermaid
sequenceDiagram
  participant CLI as rootping diagnose / lab agent
  participant Loop as agent/loop.py
  participant API as Claude API
  participant Tools as agent/toolbox.py → tools/
  CLI->>Loop: Störung, Betriebsart
  Loop->>Tools: get_incident + get_stream_stats (Diagnose-Fenster)
  Loop->>API: System-Prompt, Werkzeuge, erste Nachricht
  loop bis die Antwort fertig ist
    API-->>Loop: tool_use (ein oder mehrere Werkzeuge)
    Loop->>Tools: ausführen (Fehler gehen als is_error zurück)
    Loop->>API: alle Ergebnisse in einer Nachricht
  end
  API-->>Loop: Diagnose als JSON (strukturierte Ausgabe)
  Loop-->>CLI: Diagnosis (source = agent) → speichern
```

1. **Erste Nachricht:** die Störung (Beginn, Ende, Auslöser, Gerät und Netz, Ereignisse), das Diagnose-Fenster und die Kennzahlen jeder Messreihe in diesem Fenster, dazu die Schwellen. Damit kann der Agent oft schon urteilen; die Werkzeuge nutzt er zum Nachprüfen ([ADR-017](adr/017-agent-erste-nachricht-und-antwort.md)).
2. **Schleife** (`loop.py`, etwa 60 Zeilen): Anfrage an die Messages API; bei `stop_reason = tool_use` die Werkzeuge ausführen und alle Ergebnisse in **einer** Nachricht zurückschicken. Die Antwort des Modells wird unverändert angehängt (auch Denk-Blöcke).
3. **Grenzen:** Nach `max_tool_calls` Werkzeugaufrufen geht die nächste Anfrage mit `tool_choice = none` und dem Hinweis, jetzt zu antworten. Eine zweite Sicherung bricht nach `max_tool_calls + 3` Anfragen ab.
4. **Antwort:** Die API erzwingt das JSON-Schema aus `answer.py` (`output_config.format`); Pydantic prüft danach, was das Schema nicht ausdrücken kann (Sicherheit 0 bis 1, keine doppelte Schicht).
5. **Belege prüfen:** Nennt der Agent eine Messrunde, die er nie gesehen hat, wird die Nummer entfernt und gezählt (`details.unverified_evidence`). So zeigt die Weboberfläche keine erfundenen Verweise.

## Werkzeuge und Betriebsarten

| Werkzeug | Liefert | Auswertung | Betrieb |
|---|---|---|---|
| `get_measurements` | einzelne Runden mit Bewertung, höchstens `max_rows` je Aufruf, Filter nach Messart, Ziel, nur auffällige | ✓ | ✓ |
| `get_stream_stats` | Kennzahlen je Messreihe für ein Zeitfenster (Perzentile, Spitzen, Verlust) | ✓ | ✓ |
| `get_events` | Messlücken, Netzwechsel, Start/Stopp | ✓ | ✓ |
| `list_incidents` | frühere und spätere Störungen, **ohne** Diagnosen | ✓ | ✓ |
| `get_rule_diagnosis` | Diagnose der Regel-Baseline als zweite Meinung | – | ✓ |
| `ping_now` | eine Ping-Runde jetzt (Router oder konfiguriertes Internet-Ziel) | – | ✓ (außer `--no-live`) |
| `dns_lookup_now` | eine DNS-Abfrage jetzt an einen konfigurierten Server | – | ✓ (außer `--no-live`) |

- **Auswertung** (`rootping lab agent`): nur lesende Werkzeuge, keine Regel-Diagnose. Der Agent sieht dieselben Daten wie die Regeln und kann sie nicht abschreiben ([ADR-014](adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md)). Kein Werkzeug gibt Szenario oder erwartete Ursache heraus.
- **Betrieb** (`rootping diagnose --agent`): zusätzlich Regel-Diagnose und Live-Werkzeuge. Live gemessen werden nur Ziele aus der Konfiguration; das Ergebnis wird nicht gespeichert.
- In beiden Arten entfernt der Werkzeugkasten alle Diagnosen aus Störungen, die er herausgibt. Sonst könnte der Agent über `list_incidents` die Regeln oder eigene frühere Antworten lesen.
- Alle Werkzeuge sind `strict`: Die API prüft die Eingaben gegen das Schema. Ungültige Zeiten oder Ziele gehen als Fehler (`is_error`) an den Agenten zurück, damit er es anders versuchen kann.
- Kommazahlen werden auf zwei Stellen gerundet, bevor sie an die API gehen (spart Tokens, ändert keine Aussage).

## Der Prompt

`agent/prompt.py`, englisch wie die Weboberfläche, fester Text (kein Datum, keine Zahlen), damit der Prompt-Cache greift. Inhalt:

1. **Messaufbau:** was `ping_gateway`, `ping_internet` und `dns_lookup` messen und wann eine Runde auffällig ist.
2. **Ergebnisse:** die sechs Schichten aus [diagnose.md](diagnose.md) und wann welche gilt.
3. **Regeln für das Ergebnis:** Die unterste gestörte Schicht ist die Hauptursache. Eine weitere Schicht gehört nur dann in `other_layers`, wenn sie ein **eigenes** Problem hat, das die Hauptursache nicht erklärt; Überdiagnosen zählen als Fehler ([auswertung.md](auswertung.md#bewertung)). Lieber `unklar` als eine sichere falsche Antwort.
4. **Netzwerk-Wissen,** das ein Entscheidungsbaum nicht hat: Router beantworten Pings an sich selbst oft nachrangig; Verlust nur hinter dem Router spricht für den Provider; Werte, die um eine Schwelle pendeln, sind trotzdem eine Verschlechterung; wiederkehrende kurze Totalausfälle und volle Uploads (Bufferbloat) sind typische Leitungsprobleme; fällt nur der DNS des Routers aus, ist es `dns`.
5. **Arbeitsweise und Form der Antwort.**

**Offen gesagt:** Punkt 4 beschreibt allgemein bekannte Netzwerk-Zusammenhänge. Einige davon entsprechen Alltagsfällen, die auch als Szenarien im Labor stehen (9 bis 14 in [diagnose.md](diagnose.md#testszenarien-fürs-labor)); diese Szenarien wurden genau deshalb ausgewählt, weil sie häufig sind. Der Prompt enthält keine Szenario-Namen, keine Labor-Adressen und keine Zahlen aus den Szenarien. Eingestellt wird er nur mit der Demo und echten Alltagsdaten, nicht mit den echten Laborläufen. Für die Auswertung wird der Stand als Git-Tag `agent-v1` eingefroren ([auswertung.md](auswertung.md#was-eingefroren-wird)); jede Diagnose speichert `details.prompt_version`.

## Die Antwort

| Feld | Inhalt |
|---|---|
| `layer` | Hauptursache: `heimnetz`, `provider`, `ziel`, `dns`, `keine_stoerung`, `unklar` |
| `other_layers` | weitere, davon unabhängige Ursachen (nur `heimnetz`, `provider`, `ziel`, `dns`) |
| `cause` | ein Satz für Laien, ohne Zahlen |
| `recommendation_steps` | ein bis vier Schritte; gespeichert als Text mit Zeilenumbrüchen (wie bei den Regeln) |
| `confidence` | Wahrscheinlichkeit (0 bis 1), dass `layer` stimmt |
| `evidence` | zwei bis fünf Belege mit Zahlen, wenn möglich mit Nummer der Messrunde |

## Was gespeichert wird

Eine Zeile in `diagnoses` mit `source = agent`, Modell, Tokens (`tokens_in` = alle Eingabe-Tokens einschließlich Cache), Kosten und Dauer. Dazu seit Migration 005 die Spalte `details` ([datenmodell.md](datenmodell.md#diagnoses)):

```json
{
  "prompt_version": "agent-v1", "mode": "evaluation", "effort": "high",
  "served_model": "claude-opus-5-5", "sdk": "anthropic 2.15.0",
  "api_requests": 3, "tool_limit_reached": false,
  "tool_calls": [{"name": "get_measurements", "input": {"…": "…"}, "ok": true, "result_chars": 8120}],
  "usage": {"input": 2100, "cache_write": 6900, "cache_read": 13800, "output": 1450},
  "unverified_evidence": 0
}
```

Damit ist jede Diagnose nachvollziehbar: welche Werkzeuge mit welchen Eingaben, wie viel aus dem Cache kam, welcher Stand von Prompt und SDK.

## Kosten und Limits

Alle Werte stehen unter `[agent]` in der Konfiguration ([konfiguration.md](konfiguration.md#ki-agent-seit-sprint-5)).

| Einstellung | Standard | Wirkung |
|---|---|---|
| `model` | `claude-opus-5-5` | Modell; für die Auswertung zusätzlich Sonnet 5.5 und Haiku 5.5 (Entscheidung E6) |
| `effort` | `high` | Gründlichkeit; eine Diagnose wägt mehrere Messreihen ab |
| `max_tool_calls` | 12 | danach muss der Agent antworten |
| `max_rows` | 100 | Runden je Aufruf von `get_measurements` |
| `daily_budget_usd` | 2.0 | `rootping diagnose` fragt die API nicht mehr, wenn heute schon so viel ausgegeben wurde (Summe `cost_usd` in der Datenbank) |
| `eval_budget_usd` | 5.0 | `rootping lab agent` hört auf, bevor die nächste Diagnose den Betrag überschreiten würde |
| `prices` | Preisliste vom 08.12.2026 | US-Dollar pro Million Tokens, getrennt nach Eingabe, Cache schreiben, Cache lesen, Ausgabe |

**Prompt-Caching:** Jede Anfrage setzt `cache_control` (automatisches Caching). Ab der zweiten Anfrage einer Diagnose kommen System-Prompt, Werkzeuge und Verlauf aus dem Cache und kosten bei Opus 5.5 und Sonnet 5.5 nur 5 % des normalen Preises. Ob das wirkt, zeigt `details.usage.cache_read`.

**Ablehnung durch das Modell** (`stop_reason = refusal`): Die Diagnose scheitert mit Meldung, es gibt **keinen** automatischen Wechsel auf ein anderes Modell. Sonst stünde in der Auswertung eine Diagnose unter einem Modell, das sie nicht erstellt hat ([ADR-017](adr/017-agent-erste-nachricht-und-antwort.md)).

## Grenzen

- **Kein Traceroute:** Das Werkzeug `traceroute_now` ist geplant ([ADR-005](adr/005-traceroute-auf-anfrage.md)), aber noch nicht gebaut.
- **Nur auf Abruf:** Der Agent läuft noch nicht automatisch bei jeder Störung im Messdienst. Das kommt erst, wenn die Auswertung Kosten und Nutzen zeigt ([ADR-014](adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md), Punkt 5).
- **Nicht deterministisch:** Zwei Diagnosen derselben Störung können sich unterscheiden. Deshalb diagnostiziert die Auswertung jede Störung mehrmals ([auswertung.md](auswertung.md#wiederholungen-und-modelle)).
- **Live-Werkzeuge messen die Gegenwart:** Ist die Störung vorbei, zeigen sie ein gesundes Netz. Der Prompt weist darauf hin.
- **Ältere RootPing-Versionen:** `rootping diagnose --agent` bringt die Datenbank auf Schema 5. Ein älterer Messdienst, der danach neu startet, meldet dann „Datenbank ist neuer“; also zuerst den Messdienst aktualisieren.

## Erweitern

**Werkzeug hinzufügen:**
1. Funktion in `tools/` ([werkzeuge.md](werkzeuge.md#ein-werkzeug-hinzufügen)).
2. In `agent/toolbox.py` eine Beschreibung in `Toolbox.definitions()` (englisch, mit Wann und Wofür) und einen Fall in `Toolbox._dispatch()`. Live-Werkzeuge nur in der Betriebsart `operation`.
3. Test in `tests/test_agent.py`, Tabelle oben ergänzen, `PROMPT_VERSION` erhöhen.

**Anderes Modell:** `[agent] model` in der Konfiguration oder `--model` auf der Kommandozeile; für die Kostenberechnung einen Eintrag unter `[agent.prices.<modell>]`.

**Andere Schleife** (z. B. Tool Runner des SDK oder Managed Agents): betrifft nur `agent/loop.py`; Werkzeugkasten, Prompt und Antwort bleiben ([ADR-008](adr/008-agent-mit-messages-api.md)).

## Tests

`tests/test_agent.py` läuft ohne API und ohne Kosten: Ein nachgebauter Client (`ScriptedClient`) gibt vorgegebene Antworten in der Form des SDK zurück und merkt sich jede Anfrage. Geprüft werden unter anderem: welche Werkzeuge in welcher Betriebsart sichtbar sind, dass keine Diagnose und kein Szenario-Name an den Agenten geht, die Grenze für Werkzeugaufrufe, Fehler und Ablehnungen, Kosten nach Token-Art, Tagesbudget und Budget der Auswertung, das Weitermachen nach Abbruch und die Vorschau in `lab summary`.
