# ADR-018: Anbieter des Sprachmodells wählbar, Standard DeepSeek

- **Status:** vorgeschlagen
- **Datum:** 2026-12-08, geändert 2026-12-17 (Standard DeepSeek statt Gemini)
- **Ändert:** [ADR-008](008-agent-mit-messages-api.md) (dort: nur Claude über die Messages API) und Entscheidung E5 in [tech-stack.md](../tech-stack.md)

## Kontext

ADR-008 hat den Agenten fest auf Claude gebaut. Die Claude API ist kostenpflichtig und unabhängig von einem claude.ai-Abo; wer RootPing ausprobieren will, müsste erst Guthaben kaufen. RootPing soll aber auf jedem PC ohne Hürden ausprobierbar sein, auch für die KI-Diagnose.

Recherche zu kostenlosen Angeboten mit Werkzeugaufrufen (Stand 08.12.2026):

| Anbieter | Gratis | Limits gratis | Karte | Training mit Eingaben | Quelle |
|---|---|---|---|---|---|
| Groq | ja | 30/min, 1.000/Tag, 8.000 Tokens/min, 200.000 Tokens/Tag | nein | nein | [Groq Rate Limits](https://console.groq.com/docs/rate-limits), [Vergleich](https://openrouter.ai/blog/tutorials/free-llm-apis-compared/) |
| Mistral (Experiment) | ja, mit Handynummer | laut Vergleich etwa 2.000/Tag | nein | **ja** | [Mistral Hilfe](https://help.mistral.ai/en/articles/455206-how-can-i-try-the-api-for-free-with-the-experiment-plan), [Vergleich](https://www.activepieces.com/blog/mistral-api-free-tier-limits-models-credits-2026) |
| Google Gemini | Flash-Modelle ja, Pro seit April 2026 nein | je Projekt; Berichte: 10/min, 250/Tag | nein | EU/UK/CH: nein, sonst ja | [Preise](https://ai.google.dev/gemini-api/docs/pricing), [Bedingungen](https://ai.google.dev/gemini-api/terms_preview), [Bericht](https://freeainews.com/news/google-gemini-api-free-tier-tightened-pro-models-now-paid/) |
| OpenRouter (`:free`) | ja | 20/min, 50/Tag ohne Guthaben | nein | je nach Modell | [Bericht](https://www.truefoundry.com/blog/openrouter-free-models-whats-actually-free-and-what-it-costs-you) |
| Ollama | ja, lokal | Rechenleistung des PCs | – | nein | – |
| Anthropic Claude | nein | – | Guthaben | nein | Claude Console |

Alle außer Claude bieten dieselbe Schnittstelle „Chat Completions“ an (OpenAI-kompatibel).

## Entscheidung

1. Der Agent spricht über eine kleine Schnittstelle (`agent/providers/base.py`: `Provider.start` → `Chat.send` / `Chat.add_results`) mit dem Anbieter. Die Schleife kennt keinen Anbieter mehr.
2. Zwei Umsetzungen: **Claude** über das SDK `anthropic` (unverändert wie in ADR-008 und ADR-017) und **OpenAI-kompatibel** über die Standardbibliothek (`urllib.request`), ohne zusätzliche Abhängigkeit.
3. Auswahl in `[agent] provider` bzw. `--provider`: `groq`, `mistral`, `gemini`, `openrouter`, `ollama`, `anthropic`. Adresse, Umgebungsvariable des Schlüssels und Standardmodell stehen als Tabelle im Code (`PRESETS`), überschreibbar mit `base_url`, `api_key_env`, `model`.
4. **Standard ist Gemini** (Flash-Modelle): kostenlos ohne Karte und ohne Handynummer, Werkzeuge, in der EU keine Nutzung zum Training. Zuerst war Groq Standard (offizielle, aktuelle Limits). Der erste echte Lauf am 09.12.2026 zeigte aber: Groq erlaubt gratis nur 8.000 Tokens pro Minute, und schon eine einzelne Anfrage des Agenten (System-Prompt, Werkzeuge, Verlauf, Antwortlänge) ist mit 8.200 bis 11.000 Tokens größer. Groq bleibt für kurze Diagnosen wählbar. Die Gratis-Limits von Gemini wurden 2026 gekürzt und sind je Projekt im AI Studio zu sehen.
   **Änderung 17.12.2026: Standard ist DeepSeek** (`deepseek-flash`, kostenpflichtig). Am 09.12.2026 war das Gemini-Kontingent nach einer einzigen Diagnose (rund 60.000 Tokens) erschöpft, und der kostenlose Modus von Mistral enthält keine API mehr (HTTP 402). Keine Gratis-Stufe trägt damit eine Vorführung mit mehreren Diagnosen. DeepSeek kostet etwa 1 bis 2 Cent pro Diagnose ([Preise](https://api-docs.deepseek.com/quick_start/pricing)), kennt Werkzeugaufrufe und braucht nur aufgeladenes Guthaben. Die Gratis-Anbieter bleiben wählbar.
5. Gratis-Stufen werden robust behandelt: Warten und Wiederholen bei HTTP 429/503 (mit `Retry-After`), Obergrenzen für `max_rows` und `max_tokens` bei Groq (8.000 Tokens pro Minute), Fortsetzen von `lab agent` am nächsten Tag.
6. Die Auswertung bleibt mit Claude (Opus, Sonnet, Haiku 5.5) geplant, wenn Guthaben vorhanden ist; zusätzlich kann jeder Anbieter mitlaufen. Jede Diagnose speichert `details.provider`.

## Betrachtete Alternativen

- **Nur Claude (bisher):** beste Werkzeugnutzung und Prompt-Caching, aber ohne Guthaben gar keine KI-Diagnose.
- **Mistral als Standard:** großzügigere Limits, aber Handynummer nötig und Training mit den Eingaben als Bedingung. Als Option wählbar.
- **Groq als Standard (zuerst gewählt):** offizielle Limits, keine Handynummer, aber 8.000 Tokens pro Minute reichen für den Agenten nicht.
- **Ollama als Standard:** völlig gratis und privat, braucht aber Installation, viel Speicher und liefert mit kleinen Modellen schwächere Diagnosen.
- **SDK `openai` oder ein Framework wie LiteLLM:** bequemer, aber eine große zusätzliche Abhängigkeit für eine einzige Anfrageart. Chat Completions mit der Standardbibliothek sind rund 100 Zeilen.

## Konsequenzen

- Die KI-Diagnose braucht im Standard ein wenig Guthaben bei DeepSeek; mit einem Gratis-Schlüssel (Gemini, Groq) geht sie eingeschränkt auch ohne Kosten. Die Weboberfläche erklärt Schlüssel und Kosten in einem kleinen Info-Fenster.
- Ergebnisse verschiedener Anbieter sind nicht direkt vergleichbar; die Auswertung trennt nach Modell (`model`) und Anbieter (`details.provider`).
- Für DeepSeek stehen Preise in `DEFAULT_PRICES`, sodass Kosten und Budgets greifen. Bei Gratis-Stufen entstehen keine Kostenangaben (`cost_usd` leer), Budgets greifen dort nicht; die Limits der Dienste begrenzen stattdessen.
- Gratis-Bedingungen ändern sich ohne Ankündigung. Die Tabelle oben und in [agent.md](../agent.md#anbieter) gibt den Stand mit Datum an.
- Neue OpenAI-kompatible Anbieter brauchen nur einen Eintrag in `PRESETS`.
