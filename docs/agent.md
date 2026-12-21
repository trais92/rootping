# KI-Agent: Störungen mit einem Sprachmodell diagnostizieren

> Stand 17.12.2026 · Code: `src/rootping/agent/`, Anbieter: `src/rootping/agent/providers/`, Live-Werkzeuge: `src/rootping/tools/live.py` · Entscheidungen: [ADR-008](adr/008-agent-mit-messages-api.md), [ADR-014](adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md), [ADR-017](adr/017-agent-erste-nachricht-und-antwort.md), [ADR-018](adr/018-anbieter-waehlbar-standard-kostenlos.md)

Bei einer Störung grenzt ein KI-Agent die Ursache Schicht für Schicht ein. Er liest die gespeicherten Messungen mit denselben Werkzeugen wie die Weboberfläche, kann im Betrieb Router, Internet-Ziele und DNS nachmessen und schreibt seine Diagnose in dieselbe Tabelle wie die Regel-Baseline (`diagnoses`, Spalte `source = agent`). Die Weboberfläche zeigt beide Diagnosen nebeneinander.

Das Sprachmodell dahinter ist wählbar. Standard ist **DeepSeek**: kostenpflichtig, aber mit etwa 1 bis 2 Cent pro Diagnose sehr günstig und ohne die engen Limits der Gratis-Stufen. Die Gratis-Stufen (Gemini, Groq, OpenRouter) bleiben wählbar, reichen aber nur für ein, zwei Diagnosen ([Kosten und Limits](#kosten-und-limits)). Die Regel-Diagnose ist immer kostenlos.

## Anbieter

| `provider` | Kosten | Schlüssel (Umgebungsvariable) | Standardmodell | Bemerkung |
|---|---|---|---|---|
| `gemini` | gratis für Flash-Modelle, ohne Karte; Kontingent nach etwa einer Diagnose erschöpft | `GEMINI_API_KEY`, von [aistudio.google.com](https://aistudio.google.com/apikey) | `gemini-3.8-flash` | Limits je Projekt (im AI Studio); in der EU kein Training, sonst schon |
| `mistral` | kostenpflichtig (Guthaben oder Abo); der kostenlose Modus enthält seit Ende 2026 keine API mehr (HTTP 402) | `MISTRAL_API_KEY`, von [console.mistral.ai](https://console.mistral.ai/api-keys) | `mistral-small-latest` | |
| `deepseek` (**Standard**) | kostenpflichtig, sehr günstig (Guthaben aufladen; eine Diagnose ≈ 1 bis 2 Cent) | `DEEPSEEK_API_KEY`, von [platform.deepseek.com](https://platform.deepseek.com/api_keys) | `deepseek-flash` | Werkzeugaufrufe ja; Preise nachts (UTC) günstiger |
| `groq` | gratis, ohne Karte | `GROQ_API_KEY`, von [console.groq.com/keys](https://console.groq.com/keys) | `openai/gpt-oss-120b` | Gratis: 30 Anfragen/min, 1.000/Tag, aber nur **8.000 Tokens pro Minute** (eine Anfrage samt Antwortlänge darf nicht größer sein) und 200.000/Tag; reicht nur für kurze Diagnosen mit wenigen Werkzeugaufrufen. Keine Nutzung zum Training |
| `openrouter` | gratis für Modelle mit `:free` | `OPENROUTER_API_KEY`, von [openrouter.ai/keys](https://openrouter.ai/keys) | – (`model` setzen) | 50 Anfragen/Tag ohne Guthaben; Training je nach Modell |
| `ollama` | gratis, lokal | keiner | – (`model` setzen) | läuft auf dem eigenen Rechner, nichts verlässt ihn; braucht einen kräftigen PC, kleine Modelle diagnostizieren schwächer |
| `anthropic` | kostenpflichtig (Guthaben in der Claude Console) | `ANTHROPIC_API_KEY` oder `ant auth login` | `claude-opus-5-5` | Maßstab der Auswertung (Entscheidung E6); Prompt-Caching |

Stand der Limits und Bedingungen: 08.12.2026 (DeepSeek: 17.12.2026), Quellen in [ADR-018](adr/018-anbieter-waehlbar-standard-kostenlos.md). Gratis-Stufen ändern sich ohne Ankündigung. Ohne hinterlegte Zahlung kann ein Gratis-Schlüssel nichts kosten; schlimmstenfalls meldet der Dienst „Limit erreicht“.

**Einrichten (Standard DeepSeek):** Auf [platform.deepseek.com](https://platform.deepseek.com) ein Konto anlegen, unter „Top up“ etwas Guthaben aufladen (wenige Dollar reichen für Hunderte Diagnosen), unter „API keys“ einen Schlüssel erzeugen. Dann entweder in der Weboberfläche hinterlegen (unten) oder in die Umgebungsvariable:

- Windows (PowerShell, aktuelle Sitzung): `$env:DEEPSEEK_API_KEY = "…"`; dauerhaft: `setx DEEPSEEK_API_KEY "…"` und ein neues Fenster öffnen.
- Linux: `export DEEPSEEK_API_KEY=…`

**Gratis ausprobieren (Gemini):** Im Google AI Studio „Create API key“ wählen (keine Abrechnung einrichten, dann bleibt es gratis), `GEMINI_API_KEY` setzen und `provider = "gemini"` wählen. Das Kontingent reicht für etwa eine Diagnose am Tag.

**Ohne Befehle (Weboberfläche):** Unter „Settings“ → „AI agent“ den Anbieter aus der Liste wählen, den Schlüssel einfügen und „Save“ drücken. RootPing speichert beides in `agent-keys.json` im Benutzerprofil neben `config.toml` (nie im Repository) und gibt den Schlüssel nie an die Oberfläche zurück. Danach in einer Störung „Run AI diagnosis“ drücken. Der Link „ⓘ API keys & costs“ neben dem Schlüssel erklärt in einem kleinen Fenster, was ein API-Schlüssel ist und was eine Diagnose kostet. Eine gesetzte Umgebungsvariable hat Vorrang vor der Datei. Code: `agent/keystore.py`, Schnittstellen in `web/server.py`.

Anderer Anbieter: `provider = "mistral"` unter `[agent]` in `config.toml` oder einmalig `--provider mistral`. Der Schlüssel gehört nie in `config.toml` oder ins Repository. Fehlt er, sagt RootPing vor der ersten Anfrage, welche Variable fehlt und wo es einen Schlüssel gibt.

**Ollama:** [ollama.com](https://ollama.com/download) installieren, ein Modell mit Werkzeug-Unterstützung laden (z. B. `ollama pull qwen3`), dann `provider = "ollama"` und `model = "qwen3"`. Läuft Ollama auf einem anderen Rechner: `base_url = "http://<rechner>:11434/v1"`.

**Weitere Dienste mit OpenAI-kompatibler Schnittstelle** lassen sich über `base_url` und `api_key_env` anbinden (z. B. mit `provider = "openrouter"` als Grundlage), oder dauerhaft mit einem Eintrag in `PRESETS` (`agent/settings.py`).

## Benutzung

```
uv run rootping diagnose 7                 # Diagnosen der Störung #7 zeigen (Regeln, Agent)
uv run rootping diagnose 7 --agent         # Agent diagnostizieren lassen und speichern
uv run rootping diagnose 7 --agent --provider mistral --no-live
uv run rootping diagnose 7 --agent --provider anthropic --model claude-sonnet-5-5
uv run rootping diagnose 1 --db pfad/zu/laborlauf.db   # andere Datenbank, z. B. ein Laborlauf

uv run rootping lab demo                   # 14 simulierte Laborläufe (Sekunden, kostenlos)
uv run rootping lab agent                  # Agent diagnostiziert jede Störung darin
uv run rootping lab summary ~/rootping-lab/demo   # Regeln und Agent im Vergleich
```

`lab agent` nimmt standardmäßig den Ordner der Demo. Mit `--provider` ein anderer Anbieter, mit `--model` (mehrfach möglich) mehrere Modelle, mit `--repeat 3` drei Diagnosen je Störung und Modell, mit `--budget 2` höchstens 2 US-Dollar (nur bei Anbietern mit Preisliste). Schon vorhandene Diagnosen zählen mit: Ein abgebrochener Lauf, etwa wegen eines Tageslimits der Gratis-Stufe, macht beim nächsten Aufruf dort weiter.

## Ablauf einer Diagnose

```mermaid
sequenceDiagram
  participant CLI as rootping diagnose / lab agent
  participant Loop as agent/loop.py
  participant API as Anbieter (Gemini, Claude, …)
  participant Tools as agent/toolbox.py → tools/
  CLI->>Loop: Störung, Betriebsart
  Loop->>Tools: get_incident + get_stream_stats (Diagnose-Fenster)
  Loop->>API: System-Prompt, Werkzeuge, erste Nachricht
  loop bis die Antwort fertig ist
    API-->>Loop: tool_use (ein oder mehrere Werkzeuge)
    Loop->>Tools: ausführen (Fehler gehen als is_error zurück)
    Loop->>API: alle Ergebnisse zurück
  end
  API-->>Loop: Diagnose als JSON
  Loop-->>CLI: Diagnosis (source = agent) → speichern
```

1. **Erste Nachricht:** die Störung (Beginn, Ende, Auslöser, Gerät und Netz, Ereignisse), das Diagnose-Fenster und die Kennzahlen jeder Messreihe in diesem Fenster, dazu die Schwellen. Damit kann der Agent oft schon urteilen; die Werkzeuge nutzt er zum Nachprüfen ([ADR-017](adr/017-agent-erste-nachricht-und-antwort.md)).
2. **Schleife** (`loop.py`): Anfrage an den Anbieter; will das Modell Werkzeuge, werden sie ausgeführt und alle Ergebnisse zurückgeschickt. Die Schleife kennt keinen Anbieter: Wie Nachrichten und Werkzeuge beim jeweiligen Dienst aussehen, übersetzt `providers/claude.py` (Messages API) bzw. `providers/openai_compat.py` (Chat Completions).
3. **Grenzen:** Nach `max_tool_calls` Werkzeugaufrufen geht die nächste Anfrage ohne Werkzeuge (`tool_choice = none`) und mit dem Hinweis, jetzt zu antworten. Eine zweite Sicherung bricht nach `max_tool_calls + 3` Anfragen ab.
4. **Antwort:** JSON nach dem Schema aus `answer.py`. Claude erzwingt es über `output_config.format`, OpenAI-kompatible Dienste über `response_format` (falls das Modell es kann); zusätzlich steht es im System-Prompt. Pydantic prüft danach jede Antwort, auch was das Schema nicht ausdrücken kann (Sicherheit 0 bis 1, keine doppelte Schicht).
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
- Bei Claude sind alle Werkzeuge `strict`: Die API prüft die Eingaben gegen das Schema. Bei allen Anbietern gilt: Ungültige Zeiten, Ziele oder unlesbares JSON gehen als Fehler an den Agenten zurück, damit er es anders versuchen kann.
- Kommazahlen werden auf zwei Stellen gerundet, bevor sie an die API gehen (spart Tokens, ändert keine Aussage).

## Der Prompt

`agent/prompt.py`, englisch wie die Weboberfläche, für alle Anbieter gleich, fester Text (kein Datum, keine Zahlen), damit der Prompt-Cache greift. Inhalt:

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
  "prompt_version": "agent-v1", "provider": "anthropic", "mode": "evaluation", "effort": "high",
  "served_model": "claude-opus-5-5", "sdk": "anthropic 2.15.0",
  "api_requests": 3, "tool_limit_reached": false,
  "tool_calls": [{"name": "get_measurements", "input": {"…": "…"}, "ok": true, "result_chars": 8120}],
  "usage": {"input": 2100, "cache_write": 6900, "cache_read": 13800, "output": 1450},
  "unverified_evidence": 0
}
```

Damit ist jede Diagnose nachvollziehbar: welcher Anbieter, welche Werkzeuge mit welchen Eingaben, wie viel aus dem Cache kam, welcher Stand von Prompt und SDK. Bei OpenAI-kompatiblen Anbietern steht unter `sdk` die Schnittstelle (`chat-completions urllib …`).

## Kosten und Limits

Alle Werte stehen unter `[agent]` in der Konfiguration ([konfiguration.md](konfiguration.md#ki-agent-seit-sprint-5)).

| Einstellung | Standard | Wirkung |
|---|---|---|
| `provider` | `deepseek` | Anbieter (Tabelle oben) |
| `model` | leer | Modell; leer = Standardmodell des Anbieters |
| `base_url`, `api_key_env` | leer | andere Adresse bzw. Umgebungsvariable (z. B. Ollama auf einem anderen Rechner) |
| `response_format` | `json_schema` | `json_object` oder `none` für Modelle, die kein Schema können. Groq erlaubt JSON-Modus nicht zusammen mit Werkzeugen; dort steht das Schema nur im System-Prompt. Lehnt ein anderer Dienst die Kombination ab (HTTP 400), fragt RootPing einmal ohne nach |
| `effort` | `high` | Gründlichkeit; eine Diagnose wägt mehrere Messreihen ab |
| `max_tool_calls` | 12 | danach muss der Agent antworten |
| `max_rows` | 100 | Runden je Aufruf von `get_measurements` (bei DeepSeek, Gemini, Mistral, OpenRouter höchstens 30, bei Groq 15, wegen Token-Kontingenten und Kosten) |
| `max_tokens` | 16000 | Ausgabe-Tokens je Anfrage (bei Groq höchstens 2048) |
| `daily_budget_usd` | 2.0 | `rootping diagnose` fragt die API nicht mehr, wenn heute schon so viel ausgegeben wurde (Summe `cost_usd` in der Datenbank) |
| `eval_budget_usd` | 5.0 | `rootping lab agent` hört auf, bevor die nächste Diagnose den Betrag überschreiten würde |
| `prices` | Claude-Preise vom 08.12.2026, DeepSeek vom 17.12.2026 | US-Dollar pro Million Tokens, getrennt nach Eingabe, Cache schreiben, Cache lesen, Ausgabe. Ohne Eintrag (Gratis-Stufen) keine Kosten und keine Budgets |

**Limits der Gratis-Stufen:** Meldet ein Dienst „zu viele Anfragen“ (HTTP 429) oder „überlastet“ (503), wartet RootPing so lange, wie der Dienst sagt (sonst 10, 20, 40 … Sekunden, höchstens 2 Minuten) und versucht es bis zu viermal erneut. Zeitüberschreitungen werden zweimal wiederholt. Ist das Tageskontingent erreicht, scheitert die Diagnose mit der vollständigen Meldung des Dienstes; `lab agent` endet nach drei Fehlern in Folge und macht beim nächsten Aufruf weiter.

**Wie weit Gratis-Kontingente reichen:** Eine Diagnose mit sechs Werkzeugaufrufen brauchte im ersten echten Lauf (Gemini, 09.12.2026) rund 60.000 Eingabe-Tokens, weil jede Anfrage den bisherigen Verlauf mitschickt. Danach war das Gratis-Kontingent erschöpft. Ein Vergleich über alle Demo-Läufe braucht mit einer Gratis-Stufe deshalb mehrere Tage (`lab agent` täglich neu starten) oder eine Stufe mit Abrechnung. Seitdem liefern Werkzeuge bei Gemini, Mistral und OpenRouter höchstens 30 Messrunden je Aufruf (bei Groq 15).

**Was eine Diagnose mit DeepSeek kostet:** rund 60.000 Eingabe- und einige Tausend Ausgabe-Tokens. Bei 0,30 US-Dollar pro Million Eingabe-Tokens und 1,20 pro Million Ausgabe-Tokens (Hauptzeit, `deepseek-flash`, Stand 17.12.2026; nachts und am Wochenende die Hälfte) sind das etwa 1 bis 2 Cent, ein Labor-Lauf über 14 Störungen etwa 20 bis 30 Cent. RootPing rechnet mit den Preisen der Hauptzeit, schätzt also eher zu hoch; `daily_budget_usd` begrenzt die Ausgaben. Gemessen am 21.12.2026 in der Demo: 9.000 bis 29.000 Eingabe-Tokens und 0,2 bis 1,3 Cent pro Diagnose, 0,056 US-Dollar für 12 Diagnosen ([agent-v1-demo.md](ergebnisse/agent-v1-demo.md)).

**Prompt-Caching (Claude):** Jede Anfrage setzt `cache_control` (automatisches Caching). Ab der zweiten Anfrage einer Diagnose kommen System-Prompt, Werkzeuge und Verlauf aus dem Cache und kosten bei Opus 5.5 und Sonnet 5.5 nur 5 % des normalen Preises. Ob das wirkt, zeigt `details.usage.cache_read`.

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

**Weiterer Anbieter:** Ist er OpenAI-kompatibel, reicht ein Eintrag in `PRESETS` und im `Literal` `ProviderName` (`agent/settings.py`), dazu eine Zeile in der Tabelle oben. Eine ganz andere Schnittstelle braucht ein Modul in `agent/providers/` mit `start()` und einer Chat-Klasse mit `send()` und `add_results()` (`providers/base.py`).

**Andere Schleife** (z. B. Tool Runner des SDK oder Managed Agents): betrifft nur `agent/loop.py` und die Anbieter; Werkzeugkasten, Prompt und Antwort bleiben ([ADR-008](adr/008-agent-mit-messages-api.md)).

## Tests

`tests/test_agent.py` läuft ohne API und ohne Kosten: Ein nachgebauter Client (`ScriptedClient`) gibt vorgegebene Antworten in der Form des SDK zurück und merkt sich jede Anfrage. Geprüft werden unter anderem: welche Werkzeuge in welcher Betriebsart sichtbar sind, dass keine Diagnose und kein Szenario-Name an den Agenten geht, die Grenze für Werkzeugaufrufe, Fehler und Ablehnungen, Kosten nach Token-Art, Tagesbudget und Budget der Auswertung, das Weitermachen nach Abbruch und die Vorschau in `lab summary`.

`tests/test_providers.py` prüft die OpenAI-kompatiblen Anbieter mit einem nachgebauten Dienst (`FakeServer`): Übersetzung von Werkzeugen und Schema, Werkzeugaufrufe und -ergebnisse, Warten bei Limits, Fehlermeldungen, fehlende Schlüssel, Auswahl des Anbieters und die Kommandozeile.
