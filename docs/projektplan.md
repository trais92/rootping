# RootPing – Projektplan (Lite-Version)

> Erstellt 26.11.2026 in Sprint 0 · zuletzt aktualisiert 02.12.2026 (nach Sprint 2)
> Umfang: 6 Sprints à 1 Woche, ca. 10 Stunden pro Sprint, plus Sprint 0 (Theorie)

**Pitch:** *„Mein Agent findet heraus, warum dein Internet hakt, und ich habe gemessen, wie oft er recht hat.“*

---

## 1. Ziel

**Problem:** „Das Internet hakt“, aber woran liegt es? Am Router, am Provider oder am DNS? Ohne Messdaten bleibt nur Raten.

**Lösung:** RootPing misst im Hintergrund wenige, aussagekräftige Werte, speichert sie in SQLite und erkennt Störungen. Bei einer Störung grenzt ein Claude-Agent die Ursache Schicht für Schicht ein und belegt jede Aussage mit Messwerten. Über einen MCP-Server kann man dieselben Daten aus Claude Desktop oder Claude Code heraus befragen.

**Das Herzstück:** Eine Störungssimulation (`tc netem` in Linux-Namespaces, [labor.md](labor.md)) erzeugt Fehler mit bekannter Ursache. Damit wird gemessen, wie oft der KI-Agent die richtige Ursache findet, im Vergleich zu einem einfachen regelbasierten Entscheidungsbaum.

**Schwerpunkte:**
- Agent mit Werkzeugen (Tool Use) und MCP-Server praktisch umgesetzt
- KI wird **nicht blind vertraut**, sondern mit einer Auswertung gegen eine Baseline geprüft
- Strukturierte Fehlereingrenzung wie im IT-Betrieb
- Saubere Projektarbeit: Plan, Entscheidungen (ADRs), Tests, CI auf Windows und Linux

> **Warum so schlank?** Der Originalplan hatte 8 Sprints, 5 Schichten, 3 Betriebssysteme und ein Dashboard. Die Lite-Version behält Windows und Linux, streicht den Rest. Wichtiger als Funktionsfülle ist, dass das Projekt *fertig* wird und schnell zu verstehen ist. Die Auswertung „KI vs. Regeln“ ist das, was es von hundert anderen Ping-Tools unterscheidet. Alles andere ist Beiwerk.

---

## 2. Umfang

| In v1 | Nicht in v1 (bewusst gestrichen) |
|---|---|
| Ping zum Router (Gateway automatisch erkannt) | WLAN-Werte (stark plattformabhängig) |
| Ping zu 2–3 Internet-Zielen | macOS, Autostart als Dienst (Windows wie Linux) |
| DNS-Abfragen gegen System-DNS und einen öffentlichen DNS | Dauerhaftes Traceroute, HTTPS-Prüfungen, ARP-Geräteliste |
| Traceroute **auf Anfrage** (CLI, MCP, Agent), *optional, wenn Zeit bleibt* | |
| Gaming-taugliche Messung: 1 Ping/s, Maximalwert, absolute Schwellen | |
| SQLite-Speicherung | Bearbeiten über die Oberfläche (sie zeigt nur an) |
| Störungserkennung mit festen Schwellwerten | Normalwerte nach Tageszeit (braucht Wochen an Daten) |
| Regel-Baseline (Entscheidungsbaum) | Wochenbericht, Desktop-Benachrichtigungen |
| Claude-Agent mit Werkzeugen | Releases für alle Systeme |
| MCP-Server (gleiche Werkzeuge) | |
| Störungslabor (netem in Linux-Namespaces, Docker für Windows, Demo für alle) und Auswertung | |
| Lokale Weboberfläche, nur lesend (Verlauf, Störungen, Diagnosen, Auswertung), vorgezogen in Sprint 3 | |

Zielplattformen: **Windows und Linux**. RootPing selbst (Messungen, Erkennung, Agent, MCP) läuft auf beiden. Das Störungslabor braucht einen Linux-Kern, denn `tc netem` gibt es nur unter Linux; unter Windows läuft es in Docker Desktop oder WSL2. Ohne beides zeigt `rootping lab demo` die Szenarien simuliert ([ADR-016](adr/016-labor-mit-linux-namespaces.md)).

**Was Windows konkret bedeutet:**
- Plattformabhängiges ist in einem kleinen Modul gekapselt (`platform/windows.py`, `platform/linux.py`). Das betrifft vor allem die **Gateway-Erkennung** (Linux: `/proc/net/route`, Windows: `GetAdaptersAddresses` + `GetBestRoute`, beides ohne Unterprozess, siehe [netzwerk.md](netzwerk.md)).
- **Ping ohne Adminrechte:** unter Windows über die Windows-ICMP-API wie `ping.exe` (ADR-006). Ein kurzer Spike in Sprint 1 auf einem Windows-Rechner ohne Admin bestätigt das. Notlösung: System-`ping` aufrufen.
- Dateipfade (Datenbank, Konfiguration) über `platformdirs`, nicht fest verdrahtet.
- CI testet jeden PR auf **Windows und Linux**.

---

## 3. Messungen

| Messung | Was | Intervall (Vorschlag) | Bibliothek |
|---|---|---|---|
| `ping_gateway` | Latenz (Mittel und Maximum), Paketverlust, Jitter zum Router | 1 Ping/s, zusammengefasst alle 10 s | Windows-ICMP-API bzw. `icmplib` (ADR-006) |
| `ping_internet` | dasselbe zu 2–3 Zielen (z. B. 1.1.1.1, 9.9.9.9) | 1 Ping/s, zusammengefasst alle 10 s | Windows-ICMP-API bzw. `icmplib` |
| `dns_lookup` | Antwortzeit, Erfolg, Fehlerart (Timeout, SERVFAIL, NXDOMAIN) pro DNS-Server | 30 s | `dnspython` |

**Warum genau diese drei?** Sie reichen für die wichtigste Unterscheidung: *Heimnetz kaputt* (Router-Ping schlecht) vs. *Provider/Internet kaputt* (Router gut, Internet schlecht) vs. *DNS kaputt* (Pings gut, DNS schlecht). Mehr Messungen machen den Agenten nicht klüger, nur das Projekt größer.

**Auch fürs Gaming:** Jeder Wert, der nicht dem guten Zustand entspricht, wird markiert, z. B. schon ein Ping über 60 ms oder ein einzelnes verlorenes Paket. Dafür gibt es zwei Stufen, *Auffälligkeit* und *Störung*, mit absoluten, konfigurierbaren Schwellen. Details in [diagnose.md](diagnose.md).

**Traceroute auf Anfrage:** per `rootping trace`, über MCP oder als Werkzeug des Agenten bei einer Störung. Nie dauerhaft im Hintergrund, weil es langsam ist und fremde Router belastet. Optional: Für die Auswertung spielt es keine Rolle ([ADR-014](adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md)), deshalb kommt es nur, wenn am Ende Zeit bleibt.

Jede Messung speichert zusätzlich den **Netzwerk-Kontext** (Gateway-IP, Interface). So lässt sich ein Netzwechsel (anderes WLAN, VPN an) von einer echten Störung unterscheiden.

---

## 4. Architektur

```mermaid
flowchart LR
  subgraph rp["RootPing"]
    probes["Messungen<br>(Plugins)"]
    db[("SQLite")]
    detect["Störungserkennung<br>(Schwellwerte)"]
    tools["Werkzeuge<br>(gemeinsam)"]
    rules["Regel-Baseline"]
    agent["Claude-Agent"]
    mcp["MCP-Server"]
  end
  net(("Router · Internet · DNS<br>oder Labor"))
  claude[("Claude API")]
  client["Claude Desktop / Code"]

  probes --> net
  probes --> db --> detect
  detect -- Vorfall --> rules
  detect -- Vorfall --> agent
  agent --> tools --> db
  agent --> claude
  client -- MCP --> mcp --> tools
```

**Kernideen**
1. **Messungen sind austauschbare Plugins** mit gemeinsamer Schnittstelle. Wichtig für das Labor: Dieselben Messungen laufen gegen das echte Netz oder gegen die Container, nur die Ziele kommen aus der Konfiguration.
2. **Erst Regeln, dann KI.** Die Erkennung „da stimmt was nicht“ ist simple Statistik ohne KI. Claude wird nur gefragt, *warum*. Das ist günstig, testbar und nachvollziehbar.
3. **Ein Werkzeugsatz, drei Nutzer.** Agent, MCP-Server und Weboberfläche rufen dieselben Python-Funktionen im Paket `tools/` auf (z. B. `get_measurements`, `get_incident`, `ping_now`, `dns_lookup_now`), siehe [ADR-014](adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md).
4. **Diagnose als strukturierte Antwort:** betroffene Schicht, Ursache, Belege (Messwerte), Sicherheit, Empfehlung. Nur so kann man KI und Regeln automatisch vergleichen.
5. **Leicht änderbar (Grundregel).** Kleine Module mit klaren Schnittstellen, keine fest verdrahteten Werte (Ziele, Intervalle, Schwellwerte, Modell kommen aus der Konfiguration), Datenbankschema mit Versionsnummer und Migrationen. Wer eine Messung, eine Regel oder ein Werkzeug ändern will, soll nur eine Stelle anfassen müssen.
6. **Kein Code ohne Doku.** Jedes Modul hat einen Docstring (wofür ist es da?), jede öffentliche Funktion einen Docstring mit Parametern und Rückgabe, und jede Komponente eine kurze Seite unter `docs/`.

---

## 5. Auswertung (Herzstück)

**Aufbau des Labors (Idee, wird in Sprint 0 verfeinert):**

```
[ client ]  ──►  [ router ]  ──►  [ internet ]
 RootPing        netem auf          Ping-Ziel
                 den Interfaces     + DNS-Server (z. B. dnsmasq)
```

- Jedes **Szenario** hat eine erwartete Ursache (Ground Truth), z. B. „Verlust im Heimnetz“, „hohe Latenz beim Provider“, „DNS antwortet nicht“, „DNS langsam“, „alles normal“.
- Pro Szenario laufen RootPing-Messungen ein paar Minuten und landen in einer eigenen Datenbank. Danach diagnostizieren **Regel-Baseline** und **Claude-Agent** dieselben gespeicherten Vorfälle, der Agent mit mehreren Modellen und Wiederholungen.
- **Kennzahlen:** richtige Schicht (Trefferquote, Konfusionsmatrix), Überdiagnosen, Fehlalarme im Normalbetrieb, Kosten und Dauer pro Diagnose.
- **Vorab festgelegt:** Bewertung, Wiederholungen und eingefrorene Stände von Regeln und Prompt stehen in [auswertung.md](auswertung.md), bevor es Ergebnisse gibt.

**Ehrliche Erwartung:** Bei sauberen Einzelfehlern wird die Regel-Baseline wahrscheinlich genauso gut sein, und das ist ein legitimes Ergebnis. Spannend wird es bei **kombinierten, kurzen oder mehrdeutigen Störungen** (z. B. leichter Verlust plus langsamer DNS, Störung nur alle 30 s, ein Router, der Pings an sich selbst langsam beantwortet). Dort soll die Auswertung zeigen, ob die KI echten Mehrwert bringt. Die Szenarien sind nach Häufigkeit im Alltag gewählt, nicht danach, wer sie besser löst ([diagnose.md](diagnose.md#warum-die-szenarien-11-bis-14-ergänzt-02122026)).

---

## 6. Technik

> **Aktualisiert 27.11.2026:** Die ausführliche Prüfung aller Technik-Entscheidungen mit Quellen steht in [tech-stack.md](tech-stack.md), angenommen am 27.11.2026 (ADR 006–010). Die Tabelle ist die Kurzfassung davon.

| Bereich | Wahl | Kurz begründet |
|---|---|---|
| Sprache | Python 3.14+ (entwickelt auf 3.15), `uv`, `ruff`, Pyright, `pytest`, `prek` | Aktuell, mit getesteter Untergrenze (ADR-007) |
| Messungen | Ping: Windows-ICMP-API (`ctypes`) bzw. Linux-Ping-Socket (`icmplib`), fester 1-s-Takt; DNS: `dnspython` | Ping ohne Admin auf beiden Systemen, präzise DNS-Fehlerarten (ADR-006) |
| Konfiguration | TOML, geprüft mit `pydantic-settings` | Fehler fallen beim Start auf (ADR-010) |
| Speicherung | SQLite (Standardbibliothek) | Keine Installation, eine Datei |
| CLI | `typer` | `rootping run`, `check`, `status`, `analyze` (später `trace`) |
| KI | Anthropic Python SDK 2.x, Messages API mit eigener Agent-Schleife, Modell konfigurierbar | Tool Use, strukturierte Ausgabe, voll erklärbar (ADR-008) |
| MCP | Offizielles MCP Python SDK 2.x, nur stdio, nur lesend | Werkzeuge wiederverwenden (ADR-009) |
| Labor | Linux-Netzwerk-Namespaces + `tc netem`, ohne root; Docker-Image für Windows; Demo-Simulation | Reproduzierbare Störungen, für jeden ausprobierbar (ADR-016) |
| Plattform | `platformdirs`, eigenes `platform/`-Modul | Windows und Linux sauber getrennt |
| CI | GitHub Actions (Windows + Linux) | Tests bei jedem PR auf beiden Systemen |

---

## 7. Sprintplan

| Sprint | Ziel | Ergebnis |
|---|---|---|
| 0 | Theorie | Datenmodell, Probe-Schnittstelle, Entscheidungsbaum mit Szenarien, ADRs |
| 1 | Erste Messwerte | Gerüst + CI (Windows + Linux), Ping-Spike auf Windows, drei Messungen, SQLite, `rootping run` |
| 2 | Erkennen und Regeln | Vorfallerkennung, Regel-Baseline, `rootping status` und `analyze`, Szenarien als Simulation |
| 3 | Oberfläche | Lese-Werkzeuge in `tools/` ([ADR-014](adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md)), darauf eine lokale Weboberfläche, nur lesend: Übersicht, Verlauf mit Schwellen und Störungen, Störungen mit Regel-Diagnose, Netz und Geräte ([architektur.md](architektur.md#oberflächen-weboberfläche-agent-und-mcp)). Spalte „Agent“ und Seite „Auswertung“ bleiben leer, bis es Daten dafür gibt |
| 4 | Störungslabor | **Zuerst ein Spike (½ Tag):** netem unter Windows. Danach Topologie aus Linux-Namespaces ([ADR-016](adr/016-labor-mit-linux-namespaces.md)), 14 Szenarien mit netem, ein Lauf = eine Datenbank, `rootping lab demo` für Rechner ohne Linux, Docker-Image, Regeln gegen echte netem-Störungen, Stand `baseline-v1` einfrieren |
| 5 | KI-Diagnose | In dieser Reihenfolge: Agent-Schleife mit Limits über die Werkzeuge aus `tools/`, dazu die Live-Werkzeuge, `rootping diagnose --agent`, Stand `agent-v1` einfrieren, Auswertungslauf |
| 6 | Beweisen | Auswertung (Tabelle + Konfusionsmatrix pro Szenario), Agent-Diagnosen und Auswertung in der Oberfläche, MCP-Server über `tools/`, README mit Demo. Traceroute nur, wenn Zeit bleibt |

**Stand Sprint 1 (27.11.2026):** Gerüst, CI (Windows + Linux × Python 3.14 + 3.15), alle drei Messungen, SQLite und `rootping run` sind umgesetzt (PR #3), dazu `rootping check` für den Windows-Test ohne Admin. Dieser Test lief am 27.11.2026 auf einem Windows-Rechner ohne Adminrechte erfolgreich ([ping.md](ping.md#test-ohne-adminrechte)). Überblick über den Code: [architektur.md](architektur.md).

**Windows kostet etwa 4–6 Stunden extra**, vor allem in Sprint 1 (zweites CI-System, Gateway-Erkennung, Ping-Spike). Deshalb wandert `rootping status` in Sprint 2, und der Puffer im letzten Sprint wird kleiner.

**Stand Sprint 2 (29.11.2026):** Reihenfolge getauscht (29.11.): Erkennen und Regeln kamen vor das Labor. Umgesetzt sind Auffälligkeit, Störungserkennung, Regel-Baseline, `rootping status` und `rootping analyze` sowie alle 10 Szenarien als Simulation ([erkennung.md](erkennung.md), [ADR-013](adr/013-auswertung-aus-der-datenbank.md)).

**Warum die Reihenfolge getauscht wurde:** Ursprünglich kam das Labor zuerst, weil es das größte technische Risiko ist. Mit der Erkennung zuerst kann RootPing aber schon jetzt im Alltag echte Störungen festhalten, und die Regeln lassen sich an echten Daten einstellen (`rootping analyze`). Das Labor (nach der Umplanung vom 02.12.2026 in Sprint 4) prüft dann fertige Regeln gegen echte netem-Störungen, statt auf sie zu warten. Das Risiko bleibt: Hakt das Labor, fehlt die Zeit am Ende. Gegenmaßnahme: Die Szenarien sind schon als Simulation da (`tests/labsim.py`), sodass die Auswertung notfalls auf Simulation plus echten Daten beruht.

**Stand Sprint 4 (03.12.2026):** Der Spike ergab: Auf einem typischen Windows-Rechner fehlt Docker, aber netem läuft in WSL2 sogar ohne root in einem eigenen Namespace. Das Labor besteht deshalb aus Linux-Netzwerk-Namespaces statt Docker-Containern und braucht kein root ([ADR-016](adr/016-labor-mit-linux-namespaces.md)). Damit auch andere es auf ihrem eigenen Windows-PC ausprobieren können, gibt es zwei weitere Wege: `rootping lab demo` (dieselben Szenarien simuliert, ohne jede Installation) und ein Docker-Image mit demselben Labor-Code. Details in [labor.md](labor.md) und der [Sprint-Doku](sprints/sprint-4-stoerungslabor.md).

**Stand Sprint 5 (08.12.2026):** Der Agent ist gebaut: eine eigene Schleife mit Limits für Werkzeugaufrufe, Tokens und Kosten, ein wählbares Sprachmodell (Standard seit 17.12.2026 DeepSeek, etwa 1 bis 2 Cent pro Diagnose; auch Gemini, Mistral, Groq, OpenRouter, Ollama und Claude, [ADR-018](adr/018-anbieter-waehlbar-standard-kostenlos.md)), dieselben Lese-Werkzeuge wie die Oberfläche und zwei Live-Werkzeuge, die nur konfigurierte Ziele messen. `rootping diagnose ID --agent` speichert die Diagnose neben der Regel-Diagnose; `rootping lab agent` diagnostiziert alle Störungen der Laborläufe und `rootping lab summary` zeigt Regeln und Agent nebeneinander ([agent.md](agent.md), [ADR-017](adr/017-agent-erste-nachricht-und-antwort.md), [Sprint-Doku](sprints/sprint-5-ki-diagnose.md)). Der MCP-Server bleibt in Sprint 6.

**Anpassung nach Sprint 2 (02.12.2026):**
- **Szenarien 11 bis 14** ergänzt: Alltagsfälle, die nicht nur aus sauberen Einzelfehlern bestehen ([diagnose.md](diagnose.md#warum-die-szenarien-11-bis-14-ergänzt-02122026)).
- **Bewertung vorab festgelegt** ([auswertung.md](auswertung.md)).
- **Agent in der Auswertung nur mit lesenden Werkzeugen**, gemeinsames Paket `tools/` ([ADR-014](adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md)).
- **Neuer Sprint 3: Weboberfläche, vorgezogen.** Sie zeigt alles, was die CLI zeigt, übersichtlich an einer Stelle und macht das Projekt früh vorführbar. Messungen, Störungen und Regel-Diagnosen gibt es schon, die KI kommt später dazu. Labor, KI-Diagnose und Auswertung rücken je einen Sprint nach hinten (jetzt 4, 5 und 6).
- **Die Oberfläche baut die Lese-Werkzeuge in `tools/`**, die Agent und MCP-Server später mitbenutzen. Damit ist Sprint 3 keine Nebenstrecke: Die Werkzeugschicht entsteht ohnehin, nur früher.
- **KI-Sprint entlastet:** Der MCP-Server wandert in den letzten Sprint, Traceroute wird optional. Ohne Auswertung fehlt das Herzstück, ohne Traceroute fehlt wenig.
- **Das Labor beginnt mit einem Spike** für netem unter Windows, mit GitHub Actions als Ausweg.
- **Preis der Umplanung:** Das Labor, das größte technische Risiko, rückt nach hinten. Gegenmaßnahmen: Spike am ersten Labor-Tag, Szenarien schon als Simulation, Puffer im letzten Sprint.

---

## 8. Arbeitsweise

Klassischer Rahmen (dieser Plan, Meilensteine, Risiken, ADRs) plus **Kanban mit Wochen-Iterationen**:

- **Board:** GitHub Projects mit Spalten *Backlog · Diese Woche · In Arbeit · Fertig*, WIP-Limit 2
- **Montag (15 Min.):** Wochenziel festlegen, Karten nach „Diese Woche“ ziehen
- **Sonntag (10 Min.):** kurze Retro mit drei Zeilen (gut / nicht gut / ändern) im [Journal](journal.md)
- **Entscheidungen:** als ADR in `docs/adr/` (kurz: Kontext, Entscheidung, Konsequenzen)

**Definition of Done**
- Akzeptanzkriterien erfüllt
- Tests für neue Logik, CI grün auf Windows und Linux
- Dokumentiert: Docstrings für Module und öffentliche Funktionen, betroffene Seite unter `docs/` aktualisiert (kein Code ohne Doku)
- Leicht änderbar: keine fest verdrahteten Werte, Konfigurierbares steht in der Konfiguration
- Keine Geheimnisse und keine echten Netzwerkdaten (eigene IPs, SSIDs) im Repo
- Per Pull Request gemergt

---

## 9. Risiken

| Risiko | Gegenmaßnahme |
|---|---|
| Ping ohne Adminrechte klappt auf Windows nicht | Windows-ICMP-API statt `icmplib` (ADR-006, laut Microsoft-Doku ohne Admin); Spike gleich in Sprint 1 auf einem Windows-Rechner ohne Admin; Notlösung System-`ping` |
| Systembefehle liefern je nach Sprache andere Ausgaben (deutsches vs. englisches Windows) | Wo möglich Bibliotheken oder strukturierte Ausgaben (PowerShell-Objekte) statt Text parsen |
| Traceroute wird falsch gedeutet (Router antworten absichtlich langsam) | Verlust an Zwischen-Hops zählt nur, wenn er bis zum Ziel anhält; Regel steht im Agent-Prompt |
| Traceroute-Ausgabe unterscheidet sich je System und Sprache | Nur IPs und Zeiten lesen (`-d`/`-n`), Tests mit deutschen und englischen Beispielausgaben |
| Labor mit netem funktioniert nicht wie gedacht (Rechte, Docker-Netzwerke, WSL2-Kernel unter Windows) | **Eingetreten nur teilweise:** Spike am 03.12.2026, Lösung mit Namespaces ohne root (ADR-016). Ursprüngliche Gegenmaßnahmen: Container mit `NET_ADMIN`; Ausweg: Labor läuft in GitHub Actions auf Ubuntu (netem verfügbar, Lauf zugleich als Nachweis); notfalls nur ein Container mit netem auf dem eigenen Interface; Szenarien gibt es schon als Simulation |
| Auswertung wird unbewusst auf das Ergebnis zugeschnitten | Bewertung, Szenarien und erwartete Schichten vorab festgelegt; Regeln und Prompt vor den Laborläufen eingefroren ([auswertung.md](auswertung.md)) |
| Messungen laufen nur gegen das echte Netz | Ziele immer aus der Konfiguration, nie fest im Code (Probe-Schnittstelle) |
| Fehlalarme durch Laptop-Ruhezustand | Zeitsprünge erkennen, als „Messlücke“ markieren statt als Störung |
| Fehlalarme durch Netz- oder VPN-Wechsel | Netzwerk-Kontext pro Messung speichern; Wechsel ist ein eigenes Ereignis |
| Normalwerte nach Tageszeit brauchen Wochen an Daten | In v1 feste Schwellwerte + kurzer gleitender Median |
| API-Kosten | KI nur bei Vorfällen, Höchstzahl pro Tag, Ausgabenlimit in der Anthropic Console, Kosten pro Diagnose loggen |
| Datenschutz | Nur zusammengefasste Werte an die API, private IPs durch Platzhalter ersetzt |
| Umfang wächst | Liste „Nicht in v1“ (Abschnitt 2) ist verbindlich; neue Ideen in den Backlog |

---

## 10. Sprint 0: was noch zu klären ist

Diese Themen gehen wir einzeln durch. Jedes endet als Markdown-Datei unter `docs/`:

1. **Datenmodell** für Messungen, Vorfälle und Diagnosen → [datenmodell.md](datenmodell.md) ✓
2. **Probe-Schnittstelle** (wie sieht ein Messungs-Plugin aus?) → [probes.md](probes.md) ✓
3. **Entscheidungsbaum + Testszenarien** (Regel-Baseline und Ground Truth fürs Labor) → [diagnose.md](diagnose.md) ✓
4. **Erste ADRs:** z. B. SQLite statt Zeitreihen-DB, `icmplib` statt System-`ping`, Windows + Linux mit Labor nur unter Linux, Regeln vor KI, Traceroute auf Anfrage → [adr/](adr/README.md) ✓
