# RootPing

Ein schlankes Netzwerk-Diagnose-Tool mit KI-Agent. RootPing misst Ping (Router und Internet) und DNS, speichert die Werte in SQLite und lässt einen Claude-Agenten Störungen erkennen und erklären.

Über simulierte Netzwerkfehler (netem) wird verglichen, wie gut die KI gegenüber festen Regeln abschneidet.

> **Status:** Sprint 5 von 6 (KI-Diagnose, [Sprint-Doku](docs/sprints/sprint-5-ki-diagnose.md)). Der Messdienst misst Ping zum Router und ins Internet (1 Echo pro Sekunde, zusammengefasst alle 10 s mit Mittelwert, Höchstwert, Verlust und Jitter) und DNS, speichert alles in SQLite und erkennt Störungen. Eine Regel-Diagnose bestimmt die Ursache (Heimnetz, Provider, einzelnes Ziel oder DNS). `rootping web` zeigt alles in einer lokalen Weboberfläche. Das Störungslabor erzeugt echte Störungen mit bekannter Ursache (netem in Linux-Namespaces, unter Windows per Docker) und prüft daran Erkennung und Regeln; `rootping lab demo` zeigt dasselbe simuliert auf jedem Rechner. Ein KI-Agent diagnostiziert Störungen mit denselben Lese-Werkzeugen wie die Oberfläche (Sprachmodell wählbar, Standard kostenlos) (`rootping diagnose ID --agent`) und tritt im Labor gegen die Regeln an (`rootping lab agent`). Es folgt die Auswertung mit MCP-Server (Sprint 6), siehe [Projektplan](docs/projektplan.md).

## Schnellstart

**Windows ohne Installation:** `rootping.exe` herunterladen (Artefakt des Workflows „Windows-Exe“) und doppelklicken. Messung und Weboberfläche starten zusammen, der Browser öffnet sich ([docs/windows-exe.md](docs/windows-exe.md)).

**Mit uv:** Voraussetzung ist nur [uv](https://docs.astral.sh/uv/getting-started/installation/); uv lädt die passende Python-Version selbst.

```bash
git clone https://github.com/trais92/rootping
cd rootping
uv sync
uv run rootping check   # prüft Ping-Rechte, Router, Test-Ping und DNS
uv run rootping run     # Messdienst starten, Strg+C beendet
uv run rootping status  # aktueller Stand und letzte Störungen
uv run rootping log     # Netz-Logbuch: lesbare Textdatei mit allen Auffälligkeiten (docs/logbuch.md)
uv run rootping analyze --since 7d   # Erkennung über alte Daten nachspielen (speichert nichts)
uv run rootping start   # Messdienst + Weboberfläche zusammen, Browser öffnet sich
uv run rootping web     # nur die Weboberfläche im Browser: Verlauf, Störungen, Diagnosen (nur lesend)
uv run rootping lab demo   # Störungslabor simuliert: 14 Szenarien in Sekunden, auch unter Windows
```

KI-Diagnose, standardmäßig über DeepSeek (kostenpflichtig, etwa 1 bis 2 Cent pro Diagnose; Schlüssel von [platform.deepseek.com](https://platform.deepseek.com/api_keys) oder in der Weboberfläche unter „Settings“; andere Anbieter wie Gemini, Groq, Ollama oder Claude: [docs/agent.md](docs/agent.md#anbieter)):

```bash
export DEEPSEEK_API_KEY=…            # Windows: $env:DEEPSEEK_API_KEY = "…"
uv run rootping diagnose 7 --agent   # Störung 7 vom Agenten diagnostizieren lassen
uv run rootping lab agent            # Agent über alle Demo-Läufe, danach: uv run rootping lab summary
```

Entwickelt wird mit Python 3.15 (`.python-version`), unterstützt wird ab 3.14. Kann uv Python 3.15 nicht installieren, funktioniert alles auch mit 3.14: `uv sync --python 3.14`, danach `uv run --python 3.14 rootping …`.

## Voraussetzungen

- **Windows:** keine Adminrechte nötig, Ping läuft über die eingebaute Windows-ICMP-API wie bei `ping.exe`.
- **Linux:** Ping ohne root braucht die Kernel-Einstellung `net.ipv4.ping_group_range`, die die eigene Gruppe einschließt. Auf vielen Systemen (mit systemd) ist das schon so. Falls nicht, erklärt `rootping check` die Abhilfe ([docs/ping.md](docs/ping.md)).

## Dokumentation

| Thema | Seite |
|---|---|
| Ziel, Umfang, Sprints | [docs/projektplan.md](docs/projektplan.md) |
| Aufbau des Codes | [docs/architektur.md](docs/architektur.md) |
| Ping und DNS messen | [docs/ping.md](docs/ping.md), [docs/dns.md](docs/dns.md) |
| Messdienst (Takt, Lücken, Netzwechsel) | [docs/messdienst.md](docs/messdienst.md) |
| Weboberfläche, Lese-Werkzeuge | [docs/weboberflaeche.md](docs/weboberflaeche.md), [docs/werkzeuge.md](docs/werkzeuge.md) |
| Windows-Exe, `rootping start` | [docs/windows-exe.md](docs/windows-exe.md) |
| Störungen erkennen, Regel-Diagnose | [docs/erkennung.md](docs/erkennung.md), [docs/diagnose.md](docs/diagnose.md) |
| KI-Agent (Anbieter, Werkzeuge, Kosten) | [docs/agent.md](docs/agent.md) |
| Störungslabor (netem, Demo, Docker) | [docs/labor.md](docs/labor.md), Ergebnis: [docs/ergebnisse/labor-baseline-v1.md](docs/ergebnisse/labor-baseline-v1.md), KI gegen Regeln: [docs/ergebnisse/agent-v1-demo.md](docs/ergebnisse/agent-v1-demo.md) |
| Auswertung KI gegen Regeln | [docs/auswertung.md](docs/auswertung.md) |
| Konfiguration | [docs/konfiguration.md](docs/konfiguration.md), [config.example.toml](config.example.toml) |
| Datenbank | [docs/datenmodell.md](docs/datenmodell.md) |
| Entwickeln, testen, CI | [docs/entwicklung.md](docs/entwicklung.md) |
| Entscheidungen | [docs/adr/](docs/adr/README.md) |
| Technik-Recherche mit Quellen | [docs/tech-stack.md](docs/tech-stack.md) |
