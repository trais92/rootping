# Konfiguration

> Stand 29.11.2026 · Code: `src/rootping/config.py` · Entscheidung: [ADR-010](adr/010-konfiguration-pydantic-settings.md)

## Wo die Werte herkommen

Stärkste Quelle zuerst:

1. **Umgebungsvariablen** mit Präfix `ROOTPING_`, Ebenen getrennt durch `__`:
   `ROOTPING_PROBES__PING_INTERNET__TIMEOUT=3`. Listen als JSON: `ROOTPING_PROBES__PING_INTERNET__TARGETS='["8.8.8.8"]'`.
2. **TOML-Datei:** `rootping run --config datei.toml` oder, ohne Angabe, `config.toml` im Konfigurationsordner:
   - Windows: `%LOCALAPPDATA%\rootping\config.toml`
   - Linux: `~/.config/rootping/config.toml`
3. **Standardwerte** im Code. [`config.example.toml`](../config.example.toml) zeigt sie alle mit Kommentaren.

In die Datei kommen nur Werte, die man ändern will. `rootping check` zeigt, welche Datei gerade gilt.

## Prüfung beim Start

Jeder Abschnitt ist ein Pydantic-Modell. Unbekannte Schlüssel und falsche Werte sind ein Fehler, bevor irgendetwas gemessen wird:

```
Fehler in der Konfiguration:
Ungültige Konfiguration (C:\Users\<name>\AppData\Local\rootping\config.toml):
  - probes.ping_internet.intervall: Extra inputs are not permitted
```

## Alle Einstellungen

| Schlüssel | Standard | Bedeutung |
|---|---|---|
| `database` | Datenordner des Systems | Pfad der SQLite-Datei. Windows: `%LOCALAPPDATA%\rootping\rootping.db`, Linux: `~/.local/share/rootping/rootping.db` |
| `service.gap_seconds` | 30 | Uhr springt weiter → Messlücke (mindestens 5) |
| `probes.<name>.enabled` | true | Probe an oder aus |
| `probes.<name>.interval` | 10 (Ping), 30 (DNS) | Sekunden pro Runde; bei Ping ganze Zahl, weil 1 Echo pro Sekunde |
| `probes.<name>.timeout` | 2 (Ping), 3 (DNS) | Sekunden Wartezeit pro Echo bzw. Abfrage (höchstens 30) |
| `probes.ping_gateway.targets` | `["auto"]` | `"auto"` = Router erkennen, sonst IPv4-Adressen |
| `probes.ping_internet.targets` | `["1.1.1.1", "9.9.9.9"]` | IPv4-Adressen ([ADR-011](adr/011-ping-ziele-adressen-namen-nur-auf-wunsch.md)) |
| `probes.ping_internet.allow_hostnames` | `false` | `true` erlaubt Namen wie `www.ea.com` als Ziel ([ping.md](ping.md#websites-gezielt-testen)) |
| `probes.dns_lookup.targets` | `["gateway", "system", "1.1.1.1"]` | siehe [dns.md](dns.md) |
| `probes.dns_lookup.query` | `"example.com"` | abgefragter Name; blockt ein Pi-hole ihn, meldet RootPing `blocked` |
| `probes.dns_lookup.only_system_with_vpn` | `true` | bei aktivem VPN nur `system` messen ([dns.md](dns.md#vpn)) |

### Auswertung (seit Sprint 2)

Erklärung mit Beispielen: [erkennung.md](erkennung.md). Neue Werte am besten erst mit `rootping analyze` an alten Daten ausprobieren.

| Schlüssel | Standard | Bedeutung |
|---|---|---|
| `thresholds.ignore_errors` | `["blocked", "probe_error"]` | Fehlercodes, die keine Netzstörung sind |
| `thresholds.ping_gateway.*` | `latency_ms = 10`, `max_ms = 100`, `loss_pct = 0`, `jitter_ms = 10` | Schwellen für den Router; auffällig ist ein Wert **größer** als die Schwelle |
| `thresholds.ping_internet.*` | `latency_ms = 60`, `max_ms = 100`, `loss_pct = 0`, `jitter_ms = 10` | Schwellen fürs Internet (60 ms wegen Online-Spielen) |
| `thresholds.dns_lookup.latency_ms` | 100 | Antwortzeit der DNS-Abfrage |
| `incidents.enabled` | `true` | Störungserkennung im Messdienst an/aus |
| `incidents.open_consecutive` | 3 | so viele auffällige Runden hintereinander öffnen eine Störung |
| `incidents.open_burst_count` / `open_burst_seconds` | 4 / 120 | … oder so viele auffällige Runden in so vielen Sekunden |
| `incidents.close_clean_rounds` | 6 | so viele saubere Runden hintereinander beenden sie (pro beteiligter Messreihe) |
| `incidents.settle_seconds` | 20 | nach Start, Lücke oder Netzwechsel so lange nicht bewerten |
| `rules.window_before_seconds` / `window_after_seconds` | 30 / 60 | Zeitfenster der Diagnose: vor dem Beginn / nach der Erkennung |
| `rules.layer_share` | 0.25 | ab diesem Anteil auffälliger Runden ist eine Messreihe gestört |
| `rules.clean_share` | 0.1 | unter diesem Anteil ist sie sauber (`ziel` statt `provider`) |
| `rules.max_evidence` | 5 | so viele Einzelmessungen als Beleg |

In einem Abschnitt wie `[thresholds.ping_internet]` trägt man nur die Werte ein, die man ändern will; die anderen behalten ihren Standard. Eine Kennzahl schaltet man ab, indem man die Schwelle sehr hoch setzt (z. B. `max_ms = 100000`), weil TOML kein „leer“ kennt.

### Weboberfläche (seit Sprint 3)

Erklärung: [weboberflaeche.md](weboberflaeche.md). Änderungen gelten nach einem Neustart von `rootping web`.

| Schlüssel | Standard | Bedeutung |
|---|---|---|
| `web.host` | `"127.0.0.1"` | Adresse des Servers. Standard: nur dieser Rechner. `"0.0.0.0"` macht die Messdaten im ganzen Netz lesbar und schaltet die Prüfung des `Host`-Kopfs ab |
| `web.port` | 8765 | TCP-Port; einmalig auch per `rootping web --port` |
| `web.refresh_seconds` | 10 | so oft lädt die Oberfläche neue Daten (0 = nie automatisch, höchstens 3600) |
| `web.max_points` | 600 | höchstens so viele Punkte pro Linie im Verlauf (50 bis 5000) |

### Netz-Logbuch

Erklärung: [logbuch.md](logbuch.md). Anzeigen mit `rootping log`.

| Schlüssel | Standard | Bedeutung |
|---|---|---|
| `journal.enabled` | `true` | Messdienst schreibt das Logbuch `network.log` |
| `journal.file` | Log-Ordner des Systems | Pfad der Datei. Windows: `%LOCALAPPDATA%\rootping\Logs\network.log`, Linux: `~/.local/state/rootping/log/network.log` |
| `journal.status_minutes` | 5 | alle so vielen Minuten eine `STATUS`-Zeile pro Messreihe (0 = nie) |
| `journal.max_mb` | 5 | ab dieser Größe in MB beginnt eine neue Datei |
| `journal.backups` | 5 | so viele alte Dateien (`network.log.1` …) bleiben erhalten |

### KI-Agent (seit Sprint 5)

Erklärung: [agent.md](agent.md). Der Schlüssel des Anbieters kommt **nicht** aus dieser Datei, sondern aus einer Umgebungsvariable (z. B. `DEEPSEEK_API_KEY`) oder aus der Seite „Settings“ der Weboberfläche (Übersicht in [agent.md](agent.md#anbieter)).

| Schlüssel | Standard | Bedeutung |
|---|---|---|
| `agent.provider` | `"deepseek"` | Anbieter: `deepseek` (etwa 1 bis 2 Cent pro Diagnose), `gemini` (gratis, knappes Kontingent), `mistral`, `groq`, `openrouter`, `ollama`, `anthropic`; einmalig auch per `--provider` ([ADR-018](adr/018-anbieter-waehlbar-standard-kostenlos.md)) |
| `agent.model` | `""` | Modell beim Anbieter; leer = Standardmodell des Anbieters; einmalig auch per `--model` |
| `agent.base_url` | `""` | andere Adresse der OpenAI-kompatiblen Schnittstelle, z. B. `"http://pc:11434/v1"` für Ollama auf einem anderen Rechner |
| `agent.api_key_env` | `""` | andere Umgebungsvariable für den Schlüssel |
| `agent.response_format` | `"json_schema"` | wie OpenAI-kompatible Anbieter um JSON gebeten werden: `json_schema`, `json_object` oder `none` (für Modelle, die kein Schema können) |
| `agent.effort` | `"high"` | Gründlichkeit: `low`, `medium`, `high`, `xhigh`, `max` (mehr = gründlicher, langsamer bzw. teurer); OpenAI-kompatible Dienste kennen höchstens `high` |
| `agent.max_tool_calls` | 12 | höchstens so viele Werkzeugaufrufe pro Diagnose (0 bis 50); danach muss der Agent antworten |
| `agent.max_tokens` | 16000 | höchstens so viele Ausgabe-Tokens pro Anfrage (bei Groq höchstens 2048) |
| `agent.timeout_seconds` | 300 | Wartezeit pro Anfrage an die API |
| `agent.max_rows` | 100 | höchstens so viele Messrunden pro Werkzeugaufruf (hält Antworten und Kosten klein; bei DeepSeek, Gemini, Mistral, OpenRouter höchstens 30, bei Groq 15) |
| `agent.daily_budget_usd` | 2.0 | höchstens so viele US-Dollar pro Tag für `rootping diagnose --agent` (0 = kein Limit) |
| `agent.eval_budget_usd` | 5.0 | höchstens so viele US-Dollar pro `rootping lab agent` (0 = kein Limit; einmalig per `--budget`) |
| `agent.prices.<modell>.*` | DeepSeek Flash, Claude Opus, Sonnet, Haiku 5.5 | US-Dollar pro Million Tokens: `input`, `output`, `cache_write`, `cache_read`. Ohne Eintrag keine Kostenrechnung, dann greifen die Budgets nicht |

Preise ändern sich; aktuelle Werte stehen auf der Preisseite von Anthropic. Ein geänderter Preis gilt nur für neue Diagnosen, gespeicherte Kosten bleiben.

## Eine Einstellung hinzufügen

1. Feld im passenden Modell ergänzen (z. B. `PingSettings` in `probes/ping.py`), mit Standardwert, Prüfung (`Field(gt=0)` …) und Beschreibung im Docstring.
2. Dieselbe Zeile mit Kommentar in `config.example.toml` eintragen. Ein Test (`test_example_config_equals_defaults`) schlägt fehl, wenn Code und Beispieldatei auseinanderlaufen.
3. Diese Tabelle ergänzen.

**Warum stehen die Standardwerte im Code und nicht in einer mitgelieferten Datei?** So gibt es genau eine Quelle der Wahrheit, die Pyright und die Tests prüfen können. Die Beispieldatei ist Doku und wird gegen den Code getestet.
