# Werkzeuge (Lese-Schicht `tools/`)

> Stand 08.12.2026 · Code: `src/rootping/tools/` · Entscheidungen: [ADR-014](adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md), [ADR-017](adr/017-agent-erste-nachricht-und-antwort.md)

Weboberfläche, Claude-Agent ([agent.md](agent.md)) und später der MCP-Server lesen Messdaten **nur** über diese Werkzeuge, nie direkt über `storage`. Jedes Werkzeug ist eine Funktion in `tools/read.py`:

- Erstes Argument ist eine **nur lesend** geöffnete Datenbank: `Storage.open(path, read_only=True)`.
- Eingaben werden geprüft; Unsinn (Beginn nach Ende, Zeitpunkt ohne Zeitzone, `limit = 0`) löst `ValueError` mit einer Meldung für Menschen aus.
- Rückgabe ist ein festes Pydantic-Modell aus `tools/models.py`. `model_dump(mode="json")` macht JSON daraus.
- „Auffällig“ wird mit den **aktuellen** Schwellen berechnet (wie `rootping status`), nicht gespeichert.
- Kein Werkzeug gibt Daten des Störungslabors heraus (Szenario-Namen, erwartete Ursachen).

Dazu kommen seit Sprint 5 zwei **Live-Werkzeuge** in `tools/live.py`, die das Netz jetzt messen. Sie schreiben nichts in die Datenbank und messen nur Ziele, die in `[probes]` konfiguriert sind (ein anderes Ziel löst `ValueError` aus). Der Agent bekommt sie nur im Alltag, nie in der Auswertung.

## Übersicht

| Werkzeug | Liefert | Wichtigste Eingaben | Genutzt von |
|---|---|---|---|
| `get_overview` | `Overview`: Gerät, Stand je Messreihe, Zähler der letzten Minuten, `timeline` (ein Zeichen je Runde: `c` sauber, `a` auffällig, `u` unbekannt), letzte Störungen | Schwellen, `now`, `lookback_minutes` | Übersicht, Kopfleiste |
| `get_series` | `SeriesResult`: verdichteter Verlauf je Messreihe (Mittel, Spitze, Verlust, Jitter, Fehler), Störungen und Ereignisse im Fenster, Schwellen | Zeitfenster, `max_points` | Verlauf, Diagramme |
| `get_stream_stats` | `StatisticsResult`: je Messreihe Perzentile p50/p95/p99, Spitzen, Lag-Spitzen über `max_ms`, Verlust, Jitter p95, Anteil sauber | Zeitfenster (höchstens 31 Tage, länger wird gekürzt) | Kennzahlen |
| `get_heatmap` | `Heatmap`: auffällige Runden nach Wochentag × Stunde in Ortszeit | Zeitfenster (höchstens 31 Tage), `probes` | Kennzahlen |
| `get_measurements` | `MeasurementPage`: einzelne Runden mit Bewertung, neueste zuerst | Zeitfenster, `probe`, `target`, `only_anomalous`, `limit`, `offset` | Messrunden, Störungsdetail; Agent |
| `get_events` | `list[EventOut]`: Messlücken, Netzwechsel, Start/Stopp | Zeitfenster | Netz und Geräte; Agent |
| `list_incidents` | `IncidentList`: Störungen mit allen Diagnosen, neueste zuerst | `limit`, `offset` | Störungen |
| `get_incident` | `IncidentDetail`: Störung, Diagnosen, Gerät/Netz, Diagnose-Fenster, Ereignisse darin | ID, Fenster aus `[rules]` | Störungsdetail; Agent |
| `get_diagnoses` | `list[DiagnosisOut]` einer Störung, optional nur eine Quelle | ID, `source` (`rules`/`agent`) | – |
| `get_rule_diagnosis` | neueste Regel-Diagnose oder `None` | ID | Agent im Betrieb (in der Auswertung gesperrt, ADR-014) |
| `get_network_context` | `NetworkContextOut` oder `None` | Kontext-ID | Agent |
| `list_network_contexts` | alle Kontexte mit Anzahl, erster und letzter Messung | – | Netz und Geräte |
| `compare_diagnoses` | `Comparison`: Diagnosen je Quelle und Schicht, Übereinstimmung, Vergleich je Störung | `recent` | Auswertung |
| `ping_now` (live) | `list[LiveMeasurementOut]`: eine frische Ping-Runde je Ziel, mit Bewertung | Ziele (nur konfigurierte), Schwellen | Agent im Betrieb |
| `dns_lookup_now` (live) | `list[LiveMeasurementOut]`: eine frische DNS-Abfrage je Server, mit Bewertung | DNS-Server (nur konfigurierte), Schwellen | Agent im Betrieb |

## Beispiel

```python
from rootping import tools
from rootping.config import load_settings
from rootping.storage import Storage
from rootping.timeutil import utc_now

settings = load_settings()
with Storage.open(settings.database_path(), read_only=True) as storage:
    page = tools.list_incidents(storage, utc_now(), limit=5)
    for incident in page.items:
        rules = [d for d in incident.diagnoses if d.source == "rules"]
        print(incident.id, rules[-1].layer if rules else "-")
```

## Ein Werkzeug hinzufügen

1. Falls neue Daten nötig sind: Lesefunktion in `storage/database.py` (dort steht alles SQL).
2. Rückgabemodell in `tools/models.py` (neue Felder hinten, mit Standardwert).
3. Funktion in `tools/read.py` mit Docstring, Prüfung der Eingaben und Eintrag in `__all__`; Export in `tools/__init__.py`.
4. Test in `tests/test_tools.py`.
5. Diese Tabelle ergänzen. Soll die Weboberfläche es nutzen: Route in `web/server.py`, Funktion in `web/static/js/api.js` ([weboberflaeche.md](weboberflaeche.md#erweitern)).
