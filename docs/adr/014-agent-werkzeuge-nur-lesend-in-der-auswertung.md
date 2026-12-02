# ADR-014: Gemeinsames Modul `tools/`, in der Auswertung nur lesende Werkzeuge

- **Status:** angenommen (02.12.2026)
- **Datum:** 2026-12-02

## Kontext
Der Agent (Sprint 5) soll eine Störung mit Werkzeugen eingrenzen ([ADR-008](008-agent-mit-messages-api.md)). Dieselben Werkzeuge nutzen die Weboberfläche (Sprint 3, entsteht als Erstes) und der MCP-Server ([ADR-009](009-mcp-sdk-2.md)). Zwei Fragen waren noch offen:

1. **Wo liegen die Werkzeuge?** ADR-008 nennt eine Datei `tools.py`. Bei sechs bis acht Werkzeugen mit Prüfung der Eingaben und Begrenzungen wird daraus schnell eine lange Datei.
2. **Welche Werkzeuge darf der Agent in der Auswertung nutzen?** Live-Werkzeuge wie `ping_now`, `dns_lookup_now` oder Traceroute messen das Netz *jetzt*. Die Auswertung soll aber gespeicherte Labordaten nachträglich diagnostizieren ([ADR-013](013-auswertung-aus-der-datenbank.md)): einmal messen, dann jede Störung mit Regeln und mehreren Modellen mehrfach diagnostizieren. Wenn diagnostiziert wird, läuft das Szenario nicht mehr. Ein Live-Werkzeug würde dann ein gesundes Netz messen, und das Ergebnis wäre irreführend.

Den Agenten live während des Szenarios diagnostizieren zu lassen, löst das Problem, kostet aber viel Zeit: Jede Kombination aus Modell und Wiederholung bräuchte einen eigenen Laborlauf (14 Szenarien × 3 Läufe × 3 Modelle × ca. 7 Minuten ≈ 15 Stunden reine Laufzeit), und Regeln und Agent sähen nie genau dieselben Daten.

## Entscheidung
1. **Ein Paket `src/rootping/tools/`** mit reinen Funktionen über `Storage` (Nur-Lesen-Modus) bzw. über die Probes. Ein Werkzeug pro Funktion, mit Docstring, geprüften Eingaben und festem Rückgabetyp (Pydantic-Modell). Agent, MCP-Server und Weboberfläche rufen **nur** dieses Paket auf, nie `storage` direkt.
2. **Zwei Gruppen von Werkzeugen:**
   - *Lesend* (Datenbank): z. B. `get_incident`, `get_measurements` (Zeitfenster, Probe, Ziel), `get_events`, `get_network_context`, `get_rule_diagnosis`.
   - *Live* (misst das Netz): `ping_now`, `dns_lookup_now`, später `traceroute_now`.
3. **In der Auswertung bekommt der Agent nur die lesenden Werkzeuge.** Er sieht damit dieselben Daten wie die Regel-Baseline, und jede Diagnose ist mit derselben Datenbank wiederholbar. `get_rule_diagnosis` ist in der Auswertung ebenfalls gesperrt, damit der Agent die Regeln nicht abschreibt.
4. **Im echten Betrieb** (CLI, MCP) sind auch die Live-Werkzeuge erlaubt, mit den Limits aus der Konfiguration.
5. **Der Agent läuft zuerst nur auf Abruf** (`rootping diagnose --agent <störung>`) und noch nicht automatisch im Messdienst. Ein automatischer Start bei jeder Störung kommt erst nach der Auswertung, wenn Kosten und Nutzen bekannt sind.
6. **Labordaten bleiben verborgen:** Kein Werkzeug gibt Szenario-Namen, erwartete Ursachen oder die Tabelle `lab_runs` heraus.

## Betrachtete Alternativen
- **Live-Auswertung mit allen Werkzeugen:** am realistischsten, aber etwa 15 Stunden Laborzeit statt 5, nicht wiederholbar, und Regeln und Agent sehen verschiedene Daten. Möglich bleibt sie als **Zusatzversuch** an wenigen Szenarien, getrennt ausgewiesen („Agent mit Live-Werkzeugen“).
- **Live-Werkzeuge in der Auswertung mit gespeicherten Antworten** (Aufzeichnen beim Laborlauf, Abspielen bei der Diagnose): technisch möglich, aber man müsste vorher wissen, welche Werkzeuge der Agent mit welchen Argumenten aufruft. Zu viel Aufwand für v1.
- **Eine Datei `tools.py`** wie in ADR-008: reicht für drei Werkzeuge, wird bei acht unübersichtlich. Die Entscheidung von ADR-008 (eine gemeinsame Werkzeugschicht für Agent und MCP) bleibt, nur die Form ändert sich.

## Konsequenzen
- Der Vergleich KI gegen Regeln ist fair und wiederholbar: gleiche Daten, gleiche Störungen, nur der Entscheider wechselt.
- Traceroute spielt für die Hauptauswertung keine Rolle mehr und kann ohne Schaden ans Ende rutschen ([projektplan.md](../projektplan.md#7-sprintplan)).
- Die Frage „Hilft es dem Agenten, live nachzumessen?“ beantwortet die Hauptauswertung nicht. Das steht als Grenze in [auswertung.md](../auswertung.md).
- ADR-008 bleibt gültig; dieses ADR präzisiert dort nur „Werkzeuge kommen aus `tools.py`“.
