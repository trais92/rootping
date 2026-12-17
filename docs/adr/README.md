# Architecture Decision Records (ADRs)

Ein ADR hält **eine** wichtige Entscheidung fest: Was war die Ausgangslage, was wurde entschieden, was folgt daraus? So lässt sich später nachvollziehen, *warum* etwas so ist, auch wenn man es längst vergessen hat.

**Regeln:**
- Ein ADR pro Entscheidung, fortlaufend nummeriert, kurz (eine Bildschirmseite).
- Ein angenommenes ADR wird nicht umgeschrieben. Ändert sich die Entscheidung, gibt es ein neues ADR, das das alte „ersetzt“.
- Status: *vorgeschlagen*, *angenommen*, *ersetzt durch ADR-xxx*.

| Nr. | Titel | Status |
|---|---|---|
| [001](001-sqlite.md) | SQLite als Speicher | angenommen |
| [002](002-windows-und-linux.md) | Windows und Linux, Labor nur unter Linux | angenommen |
| [003](003-erst-regeln-dann-ki.md) | Erst Regeln, dann KI | angenommen |
| [004](004-ping-ohne-adminrechte.md) | Ping ohne Adminrechte mit icmplib | ersetzt durch 006 |
| [005](005-traceroute-auf-anfrage.md) | Traceroute nur auf Anfrage | angenommen |
| [006](006-ping-ueber-betriebssystem-schnittstellen.md) | Ping über die Schnittstellen des Betriebssystems, mit festem Takt | angenommen (ersetzt 004) |
| [007](007-werkzeugkette.md) | Werkzeugkette (Python, uv, ruff, Pyright, prek) | angenommen |
| [008](008-agent-mit-messages-api.md) | Claude-Agent über die Messages API mit eigener Schleife | angenommen, geändert durch 018 |
| [009](009-mcp-sdk-2.md) | MCP-Server mit dem offiziellen SDK 2.x, nur stdio, nur lesend | angenommen |
| [010](010-konfiguration-pydantic-settings.md) | Konfiguration in TOML, geprüft mit pydantic-settings | angenommen |
| [011](011-ping-ziele-adressen-namen-nur-auf-wunsch.md) | Ping- und DNS-Ziele sind IPv4-Adressen; Namen nur auf Wunsch | angenommen |
| [012](012-vpn-heimrouter-und-vpn-dns.md) | Bei VPN den Heimrouter messen und DNS nur über den VPN-DNS | angenommen |
| [013](013-auswertung-aus-der-datenbank.md) | Auswertung liest aus der Datenbank, live und nachträglich mit demselben Code | angenommen |
| [014](014-agent-werkzeuge-nur-lesend-in-der-auswertung.md) | Gemeinsames Modul `tools/`, in der Auswertung nur lesende Werkzeuge | angenommen |
| [015](015-weboberflaeche-standardbibliothek-und-uplot.md) | Weboberfläche mit dem HTTP-Server der Standardbibliothek, statischen Seiten und uPlot | angenommen |
| [016](016-labor-mit-linux-namespaces.md) | Störungslabor mit Linux-Netzwerk-Namespaces statt Docker, Demo für alle | angenommen |
| [017](017-agent-erste-nachricht-und-antwort.md) | Agent bekommt die Störung in der ersten Nachricht und antwortet strukturiert | vorgeschlagen |
| [018](018-anbieter-waehlbar-standard-kostenlos.md) | Anbieter des Sprachmodells wählbar, Standard DeepSeek (zuvor Gemini) | vorgeschlagen |

Vorlage für neue ADRs: [000-vorlage.md](000-vorlage.md)
