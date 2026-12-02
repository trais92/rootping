# ADR-015: Weboberfläche mit dem HTTP-Server der Standardbibliothek, statischen Seiten und uPlot

- **Status:** angenommen (02.12.2026)
- **Datum:** 2026-12-02

## Kontext
RootPing bekommt eine lokale Weboberfläche ([Sprint 3](../sprints/sprint-3-weboberflaeche.md)). Sie zeigt Verlauf, Störungen, Diagnosen und Netze, nur lesend, auf einem einzelnen Rechner unter Windows und Linux. Die Daten liefert die Lese-Schicht `tools/` ([ADR-014](014-agent-werkzeuge-nur-lesend-in-der-auswertung.md)). Gesucht war ein Aufbau, der

- ohne neue Laufzeit-Abhängigkeiten oder mit sehr wenigen auskommt (Lieferkette, `uv.lock`, Cooldown),
- keinen Build-Schritt braucht (kein Node.js, kein Bundler), damit `uv sync` und `rootping web` reichen,
- Zeitreihen mit Zehntausenden Punkten flüssig zeichnet,
- offline funktioniert (keine Skripte aus dem Internet) und
- von jemandem ohne Frontend-Erfahrung verstanden und geändert werden kann.

## Entscheidung
1. **Server:** `http.server.ThreadingHTTPServer` aus der Standardbibliothek, gebunden an `127.0.0.1`. Eine kleine Klasse `WebApp` beantwortet Anfragen ohne Netzwerk (gut testbar) und ruft nur `tools/` auf. Jede API-Anfrage öffnet die Datenbank im Nur-Lesen-Modus.
2. **Oberfläche:** eine statische Seite mit HTML, CSS und JavaScript-Modulen (ES-Module, kein Framework, kein Build). Sie holt ihre Daten als JSON von `/api/...`. Zustand steht nur in der Adresse (`#/verlauf?since=24h`), deshalb funktionieren Zurück-Taste und Lesezeichen.
3. **Diagramme:** [uPlot](https://github.com/leeoniya/uPlot) 1.6.31 (MIT, eine Datei, ca. 50 KB), **im Repo abgelegt** unter `src/rootping/web/static/vendor/` mit Lizenz. Keine Einbindung über ein CDN.
4. **Lange Zeiträume** verdichtet SQLite (`GROUP BY` auf gleich lange Abschnitte), sodass pro Linie höchstens `[web] max_points` Punkte übertragen werden.

## Betrachtete Alternativen
- **FastAPI oder Starlette mit uvicorn:** komfortabler (Routing, automatische OpenAPI-Doku), aber vier bis acht zusätzliche Pakete für sieben GET-Routen. Für ein lokales Werkzeug ohne Schreibzugriffe lohnt das nicht. Wird die Oberfläche später größer (Schreibzugriffe, Websockets), ist ein Wechsel einfach, weil die Logik in `tools/` liegt und `WebApp` nur verteilt.
- **Flask:** weniger Pakete als FastAPI, aber ebenfalls zusätzliche Abhängigkeiten ohne echten Gewinn gegenüber der Standardbibliothek.
- **Streamlit, Dash, NiceGUI:** schnell zu bauen, aber schwer (Dutzende Pakete, eigener Server mit Websockets), der Aufbau bleibt eine Blackbox, und Anpassungen an Layout und Tabellen sind mühsam.
- **React/Vue mit Build-Schritt:** mächtig, aber verlangt Node.js und eine zweite Werkzeugkette nur für die Oberfläche.
- **Chart.js:** verbreitet, aber bei Zehntausenden Punkten deutlich langsamer als uPlot; Zeitachsen brauchen einen Adapter.
- **Eigene SVG-Diagramme:** keine Abhängigkeit, aber Zoom, Fadenkreuz und Legende selbst zu bauen kostet mehr Code, als uPlot einbringt.
- **uPlot über ein CDN laden:** spart die Datei im Repo, funktioniert aber nicht offline und lädt bei jedem Aufruf fremden Code.

## Konsequenzen
- Keine neue Python-Abhängigkeit; `uv.lock` bleibt unverändert. Die einzige fremde Datei ist uPlot, mit fester Version und Lizenz im Ordner `vendor/`. Ein Update ist ein bewusster Austausch dieser Datei (Prüfsumme im PR nennen).
- `http.server` ist laut Python-Doku nicht für das offene Internet gedacht. Deshalb: Standard nur `127.0.0.1`, nur `GET`/`HEAD`, Prüfung des `Host`-Kopfs gegen DNS-Rebinding, strenge Content-Security-Policy, keine Schreibzugriffe. Wer `host = "0.0.0.0"` setzt, wird beim Start gewarnt.
- Das JavaScript wird nicht von ruff oder Pyright geprüft. Ausgleich: wenige, kleine Module mit Kommentaren, keine Abhängigkeiten, alle Texte über `textContent` (kein `innerHTML` mit Daten), und die Schnittstelle dahinter ist vollständig mit pytest getestet.
- Agent und MCP-Server (Sprint 5 und 6) nutzen dieselben Werkzeuge aus `tools/`, die Oberfläche ist nur eine weitere Oberfläche darauf.
