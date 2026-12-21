# ADR-017: Agent bekommt die Störung in der ersten Nachricht und antwortet strukturiert

- **Status:** vorgeschlagen
- **Datum:** 2026-12-08
- **Ergänzt:** [ADR-008](008-agent-mit-messages-api.md) (Schleife über die Messages API), [ADR-014](014-agent-werkzeuge-nur-lesend-in-der-auswertung.md) (nur lesende Werkzeuge in der Auswertung)

## Kontext

ADR-008 legt fest, *womit* der Agent gebaut wird (eigene Schleife, Messages API, strukturierte Ausgabe). Beim Bau in Sprint 5 waren weitere Fragen offen, die das Ergebnis der Auswertung direkt beeinflussen:

- Was steht in der ersten Nachricht, und was muss der Agent selbst über Werkzeuge holen?
- Wie wird die Antwort geprüft, und was passiert mit Belegen, die nicht stimmen?
- Was passiert, wenn das Modell ablehnt oder die Antwort abbricht?
- Wie wird verhindert, dass der Agent die Regel-Diagnose abschreibt?
- Wo stehen Werkzeugaufrufe, Tokens und Prompt-Version, ohne für jeden Wert eine neue Spalte anzulegen?

## Entscheidung

1. **Erste Nachricht mit Störung und Kennzahlen.** Der Agent bekommt sofort die Störung (wie `get_incident`) und die Kennzahlen jeder Messreihe im Diagnose-Fenster (wie `get_stream_stats`), dazu die Schwellen. Die Werkzeuge dienen zum Nachprüfen und Vertiefen. Das spart pro Diagnose zwei bis drei Anfragen, und jede Diagnose startet vom selben Stand.
2. **Diagnosen werden ausgeblendet.** Alles, was der Agent sieht (erste Nachricht und `list_incidents`), enthält keine gespeicherten Diagnosen. Die Regel-Diagnose gibt es nur im Alltag über ein eigenes Werkzeug (`get_rule_diagnosis`), nie in der Auswertung.
3. **Strukturierte Antwort, doppelt geprüft.** Die API erzwingt das JSON-Schema (`output_config.format`), danach prüft das Pydantic-Modell `AgentAnswer` die Inhalte (nur bekannte Schichten, keine Wiederholung der Hauptursache, Konfidenz zwischen 0 und 1). Werkzeuge sind `strict`.
4. **Belege werden gegengeprüft.** Eine Messrunden-ID, die der Agent nie von einem Werkzeug bekommen hat, wird nicht gespeichert (`measurement_id = null`) und in `details.unverified_evidence` gezählt.
5. **Kein automatischer Ersatz.** Bei `refusal`, `max_tokens`, einem API-Fehler oder einer ungültigen Antwort scheitert die Diagnose mit Meldung und den bis dahin angefallenen Kosten. Es gibt keinen Wechsel auf ein anderes Modell und keinen neuen Versuch innerhalb derselben Diagnose.
6. **Live-Werkzeuge nur auf konfigurierte Ziele.** `ping_now` und `dns_lookup_now` gibt es nur im Alltag und nur für Ziele, die in `[probes]` stehen. Der Agent kann keine beliebigen Adressen anpingen.
7. **Spalte `details` (JSON) statt vieler Spalten.** Migration 005 ergänzt `diagnoses.details` mit Prompt-Version, Modus, Effort, ausgeliefertem Modell, SDK-Version, Werkzeugaufrufen, Token-Aufschlüsselung und nicht belegten Belegen.
8. **Einstellungen:** Effort `high`, automatisches Prompt-Caching (`cache_control` auf oberster Ebene), kein Streaming. Nach der Höchstzahl an Werkzeugaufrufen folgt eine Anfrage mit `tool_choice = none` und dem Hinweis, jetzt zu antworten.

## Betrachtete Alternativen

- **Leere erste Nachricht, alles über Werkzeuge:** zeigt mehr „Agent-Verhalten“, kostet aber mehr Anfragen, und die Diagnosen hängen stärker davon ab, welche Werkzeuge der Agent zufällig zuerst ruft. Für die Auswertung schlechter vergleichbar.
- **Regel-Diagnose als Hinweis mitgeben:** würde die Trefferquote wahrscheinlich heben, misst aber nicht mehr, was der Agent selbst kann. Widerspricht ADR-014.
- **Server-seitiger Ersatz bei Ablehnung** (Fallback auf ein anderes Modell): Beta, und die Diagnose stünde in der Auswertung unter einem Modell, das sie nicht erstellt hat.
- **Antwort über ein Werkzeug „submit_diagnosis“:** wäre ohne erzwungenen Werkzeugaufruf nicht sicher, und den erlaubt Claude Opus 5.5 nicht. Strukturierte Ausgabe ist der vorgesehene Weg.
- **Streaming:** nützt bei einer Konsole ohne Zwischenausgabe nichts; die Antworten sind kurz, das Zeitlimit pro Anfrage reicht.
- **Eigene Spalten für jeden Messwert der Diagnose:** jede neue Kennzahl bräuchte eine Migration. Ausgewertet wird `details` mit `json_extract` direkt in SQLite.

## Konsequenzen

- Der Agent ist in der Auswertung schwerer zu „überlisten“ und leichter zu vergleichen; dafür zeigt die Auswertung weniger, wie gut er Daten selbst *findet*.
- Fehlgeschlagene Diagnosen sind sichtbar und kosten Geld, ohne Ergebnis. Das Labor bricht nach drei Fehlern in Folge ab.
- Der Code der Schleife steht in `agent/loop.py` (nicht wie in ADR-008 vermutet in `diagnose/agent.py`); ein Wechsel auf den Tool Runner betrifft nur diese Datei.
- Für andere Anbieter als Claude gilt dasselbe sinngemäß (Schema als `response_format` und im System-Prompt, Pydantic-Prüfung immer), siehe [ADR-018](018-anbieter-waehlbar-standard-kostenlos.md).
- Doku: [agent.md](../agent.md), [datenmodell.md](../datenmodell.md#diagnoses).
