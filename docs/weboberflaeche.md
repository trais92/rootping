# Weboberfläche

> Stand 02.12.2026 · Code: `src/rootping/web/`, `src/rootping/tools/` · Entscheidungen: [ADR-014](adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md), [ADR-015](adr/015-weboberflaeche-standardbibliothek-und-uplot.md) · Sprint: [Sprint 3](sprints/sprint-3-weboberflaeche.md)

Die Weboberfläche zeigt alles, was RootPing gespeichert hat, an einer Stelle: aktueller Zustand, Verlauf, Störungen mit Diagnosen, einzelne Messrunden, Netze und Geräte. Sie ist **nur lesend** und läuft neben dem Messdienst.

## Starten

```bash
uv run rootping run    # Messdienst (eigenes Fenster), falls er nicht schon läuft
uv run rootping web    # öffnet http://127.0.0.1:8765/ im Browser, Strg+C beendet
```

| Option | Bedeutung |
|---|---|
| `--port 9000` | anderer Port (Standard aus `[web] port`, 8765) |
| `--no-browser` | Browser nicht automatisch öffnen |
| `--config datei.toml` | andere Konfiguration (z. B. andere Datenbank) |
| `-v` | Zugriffe im Log zeigen |

Die Oberfläche liest dieselbe Datenbank wie `rootping status`. Gibt es noch keine, startet sie trotzdem und erklärt, dass erst `rootping run` laufen muss. Einstellungen: [konfiguration.md](konfiguration.md#weboberfläche-seit-sprint-3).

## Seiten

Die Oberfläche ist auf **Englisch** (Doku, CLI und gespeicherte Texte wie Diagnose-Ursachen und Belege bleiben Deutsch). Alle Bezeichnungen stehen in `js/format.js` bzw. direkt in den Seitenmodulen. Der Zustand einer Runde erscheint nur als **Symbol**: ✓ sauber, ▲ auffällig, ? unbekannt; die Bedeutung zeigen Tooltip und Legende unter der Tabelle. Ebenso ● = Störung läuft (bzw. aktueller Kontext), = und ≠ = Regeln und KI einig bzw. uneinig.

Oben stehen Gerät, eigene IP, Router und VPN der neuesten Messung, die Zeit der letzten Messung (Punkt grün, gelb bei über 2 Minuten, rot bei offener Störung), der **Zeitraum**, der Schalter **Live** (lädt alle `refresh_seconds` neu) und der Schalter **Notify**: Nach Zustimmung im Browser erscheint bei jeder neuen Störung eine Browser-Meldung, solange die Seite offen ist (ein Klick darauf öffnet die Störung). Bei offener Störung zeigen außerdem Tab-Titel („(1) Incident · …“) und Tab-Symbol (rot) den Zustand, auch wenn der Tab im Hintergrund liegt. Der Zeitraum gilt für History, Stats, Rounds und Network und bleibt beim Seitenwechsel erhalten.

| Seite (Adresse) | Was man dort findet | Woher die Daten kommen |
|---|---|---|
| **Overview** (`#/overview`) | Kopf mit Gesamturteil (✓ alles gut, ▲ auffällig oder offene Störung, ? keine aktuellen Messungen) und der Kette Router → Internet → DNS mit dem Zustand und der Antwortzeit der letzten Runde. Darunter Kacheln (Messreihen unauffällig, Anteil auffälliger Runden in der letzten Stunde, Störungen, gespeicherte Runden), Stand je Messreihe mit Begründung und **Zustandsstreifen** (jede Runde der letzten Stunde ein Strich, rot = auffällig; bei sehr vielen Runden gewinnt je Strich der schlechteste Zustand), Gerät und Netz, letzte Störungen mit Diagnose je Quelle, Diagramme der letzten Stunde. Banner bei offener Störung oder wenn keine Messungen mehr ankommen. | `get_overview`, `get_series` |
| **History** (`#/history`) | Sieben Diagramme: Router (Mittel und Spitze), Internet (Mittel je Ziel), Spitzen, Paketverlust, Jitter, DNS je Server, fehlgeschlagene Runden. Schwellen als rote gestrichelte Linien, Störungen als rote Bänder, Messlücken, Netzwechsel und Start/Stopp als graue Linien. Bereich mit der Maus ziehen = vergrößern (die Daten werden dann feiner nachgeladen). | `get_series` |
| **Stats** (`#/stats`) | Für Online-Spiele: Anteil der Zeit ohne Schwellen-Überschreitung je Internet-Ziel („Gaming-ready“), Lag-Spitzen pro Stunde, je Messreihe p50/p95/p99, Spitzen, Verlust, Jitter. Heatmap „When does it lag?“ nach Wochentag und Uhrzeit (Ortszeit) mit Summe je Stunde. Höchstens 31 Tage. | `get_stream_stats`, `get_heatmap` |
| **Incidents** (`#/incidents`) | Alle Störungen mit Dauer, Status, Auslöser und auslösenden Werten, Diagnose der Regeln und des KI-Agenten nebeneinander und ob beide übereinstimmen. Filter nach Status, Schicht und Messart. | `list_incidents` |
| **Incident #N** (`#/incident/N`) | Eckdaten, Gerät und Netz, **„What the measurements show“**: die Ebenen Router → Internet → DNS mit Symbol (▲ gestört, ~ mitbetroffen, ✓ sauber nach `[rules]`) und eine Tabelle je Messreihe (auffällige Runden, Anteil, schlimmste Werte), berechnet aus denselben Runden wie die Regeln (Fenster aus `window_before_seconds`/`window_after_seconds`). Darunter die Diagnosen als Karten nebeneinander: Kernaussage groß, Ursache als kurzer Text, Empfehlung als nummerierte Schritte, Sicherheit mit Erklärung, schlimmste Runden als Tabelle (überschrittene Werte rot, Schwelle im Tooltip). Bei den **Regeln** erzeugt die Oberfläche Ursache und Schritte selbst aus Ergebnis und Messreihen (`ruleExplanation` in `js/pages/incident.js`), damit auch ältere, deutsch gespeicherte Diagnosen englisch erscheinen; der gespeicherte Text bleibt unverändert. Bei der KI erscheinen Text, Belege, Modell, Tokens und Kosten wie gespeichert. **Zeitleiste** (eine Spur je Messreihe, jede Runde ein Strich an ihrer Zeit, gestrichelt Beginn, Erkennung und Ende; zeigt, welche Messreihe zuerst kippte), Diagramme im Diagnose-Fenster, Tabelle der Runden darin. Ein Klick auf „round #…“ in den Belegen springt zur Runde. | `get_incident`, `get_series`, `get_measurements` |
| **Rounds** (`#/rounds`) | Jede Runde einzeln, mit Bewertung nach den aktuellen Schwellen und Begründung. Filter nach Messreihe und „nur auffällige“, Blättern. **Download CSV** speichert alle Runden des Filters (höchstens 20 000, Semikolon als Trenner, Komma als Dezimalzeichen, Zeiten in UTC) für Excel oder eigene Auswertungen. Hierhin führen die Klicks aus der Übersicht. | `get_measurements` |
| **Network & devices** (`#/network`) | Alle Netzwerk-Kontexte (Gerät, eigene IP, Router, Netzwerkkarte, VPN, erste und letzte Messung, Anzahl), Ereignisse im Zeitraum. | `list_network_contexts`, `get_events` |
| **Evaluation** (`#/evaluation`) | Regeln gegen KI: Anzahl Diagnosen je Schicht und Quelle, wie viele Störungen beide diagnostiziert haben, Übereinstimmung, Vergleich je Störung. Platzhalter für die Labor-Auswertung (Sprint 6). | `compare_diagnoses` |
| **Settings** (`#/settings`) | Schwellen, Störungserkennung, Regel-Diagnose, Probes und `[web]`, wie sie gerade gelten. Nur Anzeige. | Konfiguration |

**KI-Diagnosen** (seit Sprint 5) entstehen mit `rootping diagnose ID --agent` oder `rootping lab agent` ([agent.md](agent.md)); die Oberfläche startet den Agenten nicht selbst, sie bleibt nur lesend. Regeln (`source = 'rules'`) und Agent (`source = 'agent'`) stehen in derselben Tabelle `diagnoses`. Gibt es eine Agent-Diagnose, füllen sich die Spalte „AI agent“, die rechte Karte auf der Detailseite (mit Modell, Tokens, Kosten und Zahl der Werkzeugaufrufe; bei mehreren die neueste) und die Seite „Evaluation“. Ohne Diagnose nennt die Karte den passenden Befehl.

Bewertungen (✓/▲) werden wie bei `rootping status` mit den **aktuellen** Schwellen berechnet. Nach einer Änderung in `config.toml` und einem Neustart von `rootping web` gelten die neuen Schwellen auch für alte Messungen. Störungen und Diagnosen dagegen sind gespeichert und ändern sich dadurch nicht.

## Aufbau

```mermaid
flowchart LR
  browser["Browser<br>static/index.html + js/"] -- "GET /api/..." --> server["web/server.py<br>WebApp"]
  server --> tools["tools/read.py<br>lesende Werkzeuge"]
  tools --> models["tools/models.py<br>Pydantic-Modelle"]
  tools --> storage[("storage/<br>Nur-Lesen-Modus")]
  tools --> anomaly["analysis/anomaly.py<br>Bewertung"]
  run["rootping run<br>Messdienst"] -- schreibt --> storage
```

- **`tools/`** ist die Lese-Schicht nach ADR-014: reine Funktionen über eine nur lesend geöffnete Datenbank, mit geprüften Eingaben (`ValueError` bei Unsinn) und festen Rückgabetypen. Beschreibung der Werkzeuge: [werkzeuge.md](werkzeuge.md).
- **`web/server.py`** übersetzt URL-Parameter in Werkzeug-Aufrufe und Ergebnisse in JSON. `WebApp.handle()` arbeitet ohne Netzwerk und ist deshalb direkt testbar; `make_server()` hängt sie an einen `ThreadingHTTPServer`. Jede Anfrage hat ihre eigene Datenbankverbindung (WAL erlaubt Lesen neben dem schreibenden Messdienst).
- **`web/static/`** ist die Seite selbst, ohne Build-Schritt:

| Datei | Aufgabe |
|---|---|
| `index.html` | Gerüst: Kopfleiste, Seitenleiste, Inhaltsbereich |
| `app.css` | alle Stile; Farben als Variablen, hell und dunkel |
| `js/app.js` | Einstieg: Seitenliste `PAGES`, Kopfleiste, Live-Modus, Seitenwechsel |
| `js/state.js` | Zustand in der Adresse (`#/history?since=24h`), Links, Filter |
| `js/api.js` | eine Funktion pro Schnittstelle |
| `js/format.js` | alle deutschen Bezeichnungen, Zahlen- und Zeitformate, Abzeichen |
| `js/dom.js` | `h()` baut Elemente, Texte immer über `textContent` |
| `js/charts.js` | uPlot-Diagramme mit Schwellen, Störungsbändern, Ereignissen, Zoom |
| `js/pages/*.js` | eine Datei pro Seite; `series-charts.js` legt fest, welche Kennzahl in welchem Diagramm steht |
| `vendor/` | uPlot 1.6.31 (MIT) mit Lizenz |

## Schnittstelle

Alle Antworten sind JSON, Zeiten ISO 8601 in UTC (`...Z`), Verlaufswerte in Unix-Sekunden. Zeitfenster gibt man entweder als `since` (`15m`, `24h`, `7d`, `all`) oder als `start`/`end` (ISO 8601 mit Zeitzone) an; ohne Angabe gelten 24 Stunden. Fehler kommen als `{"error": "..."}` mit Status 400 (ungültige Angabe), 403 (fremder Host), 404, 405 (nicht GET) oder 503 (keine Datenbank).

| Pfad | Parameter | Werkzeug |
|---|---|---|
| `/api/overview` | `lookback` (Minuten, Standard 60) | `get_overview` |
| `/api/series` | Zeitfenster, `points` (Standard `[web] max_points`) | `get_series` |
| `/api/measurements` | Zeitfenster, `probe`, `target`, `anomalous=1`, `limit`, `offset` | `get_measurements` |
| `/api/incidents` | `limit`, `offset` | `list_incidents` |
| `/api/incidents/<id>` | – | `get_incident` (Fenster aus `[rules]`) |
| `/api/contexts` | – | `list_network_contexts` |
| `/api/events` | Zeitfenster | `get_events` |
| `/api/compare` | `recent` | `compare_diagnoses` |
| `/api/stats` | Zeitfenster | `get_stream_stats` |
| `/api/heatmap` | Zeitfenster, `probes` (Komma-Liste, Standard alle) | `get_heatmap` |
| `/api/settings` | – | Konfiguration (Schwellen, Regeln, Probes, `[web]`) |

Die Schnittstelle eignet sich auch zum schnellen Nachsehen ohne Oberfläche, z. B. `curl http://127.0.0.1:8765/api/incidents?limit=5`.

## Sicherheit

| Thema | Umsetzung |
|---|---|
| Erreichbarkeit | Standard `127.0.0.1`: nur dieser Rechner. Andere Adressen nur bewusst über `[web] host`, mit Warnung beim Start. |
| Nur lesen | Datenbank im Nur-Lesen-Modus, nur `GET` und `HEAD`, keine Live-Messungen. |
| DNS-Rebinding | Der `Host`-Kopf muss `127.0.0.1`, `localhost`, `[::1]` oder der konfigurierte Host sein, sonst 403. So kann eine fremde Webseite die Messdaten nicht über einen eigenen Namen auf `127.0.0.1` auslesen. |
| Skripte | Content-Security-Policy erlaubt nur eigene Dateien; kein CDN, keine eingebetteten Skripte. Werte aus der Datenbank werden nie als HTML eingesetzt. |
| Statische Dateien | Nur bekannte Endungen aus dem Paketordner, kein `..`, keine Backslashes. |

## Erweitern

- **Neues Diagramm:** Eintrag in `CHARTS` in `js/pages/series-charts.js` (Messarten, Kennzahl, Einheit, Schwellen). Braucht es eine neue Kennzahl, kommt sie in `Storage.measurement_buckets` und `tools.models.Series`.
- **Neue Seite:** Modul unter `js/pages/` mit `export async function render(ctx)`, Eintrag in `PAGES` in `js/app.js`.
- **Neue Daten:** zuerst ein Werkzeug in `tools/read.py` mit Modell in `tools/models.py` und Test in `tests/test_tools.py`, dann eine Route in `WebApp` und eine Funktion in `js/api.js`. So steht das Werkzeug auch Agent und MCP-Server zur Verfügung.
- **Neue Messart, Schicht oder Quelle:** englische Bezeichnung in `js/format.js`. Fehlt sie, zeigt die Oberfläche den technischen Namen.
- **Farben:** nur in `app.css` (`--series-1` bis `--series-8`, `--ok`, `--warn`, `--bad`). Jede Messreihe behält ihre Farbe, solange die Seite offen ist.

## Testen

- `tests/test_tools.py`: alle Werkzeuge gegen eine simulierte Provider-Störung (`tests/labsim.py`), inklusive einer nachträglich eingefügten KI-Diagnose.
- `tests/test_web.py`: alle Routen, Fehlerfälle, Host-Prüfung, Pfade außerhalb von `static/`, ein echter Server für die Kopfzeilen.
- `tests/test_cli.py`: `rootping web` startet und meldet einen belegten Port.
- Die Oberfläche selbst wird von Hand geprüft: `rootping web` gegen eine Datenbank mit Störungen, jede Seite einmal hell und dunkel, einmal schmal (Handy-Breite).

## KI-Agent in der Oberfläche

Die Oberfläche ist nur lesend, mit einer Ausnahme für den KI-Agenten ([agent.md](agent.md)):

| Schnittstelle | Zweck |
|---|---|
| `GET /api/agent` | Anbieter zur Auswahl, gewählter Anbieter, ob ein Schlüssel hinterlegt ist (nur die letzten vier Zeichen) |
| `POST /api/agent` | Anbieter wählen und Schlüssel speichern (`agent-keys.json` im Benutzerprofil) |
| `POST /api/incidents/<id>/agent` | Agent diagnostiziert die Störung und speichert das Ergebnis; höchstens ein Auftrag gleichzeitig |

Beide `POST` verlangen JSON und den Kopf `X-RootPing: 1`. Eine fremde Webseite kann so einen Kopf nur nach einer CORS-Vorabfrage senden, die der Server nicht beantwortet; zusammen mit der Host-Prüfung kann also keine andere Seite Schlüssel ändern oder das Kontingent verbrauchen. Während der Agent arbeitet, pausiert die Live-Aktualisierung der Seite.
