# Störungslabor

> Sprint 4 · Stand 03.12.2026 · gehört zu [projektplan.md](projektplan.md#5-auswertung-herzstück), Szenarien: [diagnose.md](diagnose.md#testszenarien-fürs-labor), Bewertung: [auswertung.md](auswertung.md), Entscheidung: [ADR-016](adr/016-labor-mit-linux-namespaces.md) · Code: `src/rootping/lab/`

Das Labor erzeugt **echte Netzwerkstörungen mit bekannter Ursache**: Verlust im Heimnetz, Latenz beim Provider, DNS-Ausfall und so weiter. Darin läuft der unveränderte Messdienst `rootping run` mit Erkennung und Regel-Diagnose. Am Ende steht pro Lauf eine Datenbank, in der neben Messungen, Störungen und Diagnosen auch steht, **was** gestört wurde (`lab_runs`). Daraus entsteht in Sprint 6 die Auswertung KI gegen Regeln.

## Drei Wege, das Labor zu starten

| Weg | Für wen | Störungen | Dauer | Voraussetzung |
|---|---|---|---|---|
| `rootping lab demo` | jeden, sofort, auch Windows | **simuliert**, Erkennung und Regeln echt | Sekunden | nur RootPing |
| `rootping lab run` mit Docker | Windows/macOS ohne Linux-Kenntnisse | **echt** (netem) | Minuten je Lauf | Docker Desktop |
| `rootping lab run` direkt | Linux, WSL2, CI | **echt** (netem) | Minuten je Lauf | Linux-Kernel, kein root |

Windows selbst kann echte Paketstörungen nur mit Adminrechten und einem Treiber erzeugen (z. B. WinDivert), und das stört dann das echte Netz des Rechners ([ADR-016](adr/016-labor-mit-linux-namespaces.md)). Deshalb gibt es unter Windows zwei Wege: die Demo ohne jede Installation, oder echte Störungen in Docker Desktop, das einen Linux-Kern unsichtbar mitbringt. Alle Wege nutzen dieselben Szenarien und schreiben Datenbanken im selben Format.

## Aufbau

Jeder Kasten ist ein eigener Linux-Netzwerk-Namespace, also ein eigener, leerer Netzwerkstapel mit eigenen Karten, Adressen und Routen. Die Verbindungen sind virtuelle Kabel (`veth`).

```mermaid
flowchart LR
  client["client<br>10.10.1.10<br>rootping run"]
  router["router<br>10.10.1.1<br>DNS-Weiterleitung"]
  isp["isp<br>Provider + Internet"]
  za["ziel_a<br>10.20.1.10<br>Ping-Ziel, Upload-Senke"]
  zb["ziel_b<br>10.20.2.10<br>Ping-Ziel"]
  dns["dns<br>10.20.3.53<br>DNS-Server"]
  client -- lan --- router -- wan --- isp
  isp --- za
  isp --- zb
  isp --- dns
```

- **client** misst wie ein Rechner zu Hause: Router-Ping (Gateway automatisch erkannt), Ping zu `ziel_a` und `ziel_b`, DNS beim Router (`gateway`) und beim DNS-Server.
- **router** leitet Pakete weiter und beantwortet DNS-Anfragen, indem er sie an `dns` weitergibt, wie ein Heimrouter.
- **isp** steht für Provider und Internet.
- Keine Verbindung nach draußen: Alle Pakete bleiben im Labor, das echte Netz des Rechners ist unberührt.

### Wo die Störungen sitzen

`tc` wirkt nur auf Pakete, die eine Karte verlassen. Jeder Abschnitt hat deshalb eine feste Karte (`LINKS` in `lab/topology.py`):

| Abschnitt | Karte | Wirkt auf | Szenarien |
|---|---|---|---|
| `lan` | Router → Client | alles, was beim Client ankommt | 2, 3, 11 |
| `wan` | Internet → Router | alles aus dem Internet | 4, 5, 9, 10, 14 |
| `upload` | Router → Internet | alles, was ins Internet geht | 13 |
| `ziel_b` | Antworten von `ziel_b` | nur dieses Ziel | 6 |
| `dns` | Antworten des DNS-Servers | DNS (auch über die Weiterleitung) | 8, 9 |

Für einen Ping zählt Hin- und Rückweg zusammen; eine Richtung reicht, um Verlust, Verzögerung und Schwankung zu erzeugen.

**Sonderfälle:**
- `router_ping_langsam` (11): Nur ICMP-Pakete mit der Router-Adresse als Absender werden verzögert. Dafür sortiert ein `prio`-Verteiler mit `u32`-Filter genau diese Pakete in eine Klasse mit netem; die Weiterleitung bleibt ungestört.
- `aussetzer` (10): Das Labor schaltet `loss 100%` alle 30 s für 3 s an und wieder aus.
- `dns_aus` (7) und `dns_router_aus` (12): Der DNS-Server bzw. die Weiterleitung im Router wird angehalten und nach der Störungsphase neu gestartet.
- `bufferbloat` (13): Die Senderichtung wird auf 5 Mbit/s mit einer Warteschlange von 100 Paketen begrenzt (bis etwa 240 ms Wartezeit), und der Client lädt ohne Pause per TCP zu `ziel_a` hoch.

## Ablauf eines Laufs

```mermaid
flowchart LR
  a["Netz aufbauen"] --> b["Dienste starten<br>DNS, Weiterleitung, Senke"]
  b --> c["rootping run<br>im Client"]
  c --> d["vorher<br>120 s normal"]
  d --> e["Störung<br>180 s"]
  e --> f["nachher<br>120 s normal"]
  f --> g["rootping beenden<br>Netz abbauen"]
  g --> h["lab_runs speichern"]
```

1. Das Labor baut die Namespaces auf und startet die Hilfsdienste.
2. Im Client startet `rootping run` mit einer erzeugten Konfiguration: Nur Ziele und Datenbank weichen vom Standard ab. **Schwellen, Erkennung und Regeln sind die Standardwerte**, also genau der Stand, der ausgewertet wird.
3. Nach der Phase „vorher“ setzt das Labor die Störungen des Szenarios, nach der Störungsphase nimmt es sie zurück. Beginn und Ende werden sekundengenau festgehalten.
4. Nach der Phase „nachher“ wird `rootping run` wie mit Strg+C beendet (Ereignis `service_stop`), danach das Netz abgebaut.
5. In die Datenbank des Laufs kommt eine Zeile in `lab_runs` (Szenario, erwartete Schicht, Beginn und Ende der Störung, Störungen, Programmstand). Alle Störungen dieser Datenbank bekommen `lab_run_id`.

Das Szenario `normal` hat statt der Störungsphase 15 Minuten Normalbetrieb, damit Fehlalarme sichtbar werden ([auswertung.md](auswertung.md#wiederholungen-und-modelle)).

**Dateien pro Lauf** im Ordner `--out` (Standard `~/rootping-lab`), z. B. `20261203-104847-04-provider_verlust-1`:

| Datei | Inhalt |
|---|---|
| `.db` | Datenbank des Laufs, gleiches Schema wie im Alltag; lesbar mit `rootping status`, `analyze` und `web` (`--config` mit `database = …`) |
| `.toml` | Konfiguration, mit der `rootping run` im Labor lief |
| `.log` | Ausgaben von `rootping run` und den Hilfsdiensten |

## Ohne root und ohne Docker

`rootping lab check` und `rootping lab run` starten sich selbst noch einmal mit

```
unshare --user --map-root-user --net --mount --fork --kill-child -- python -m rootping lab …
```

- `--user --map-root-user`: In diesem Benutzer-Namespace ist das Labor „root“, aber nur für eigene Namespaces. Außerhalb bleibt es der normale Benutzer; Dateien gehören ihm.
- `--net`: Das Labor selbst sitzt in einem leeren Netz und sieht das echte nicht.
- `--mount`: Ein eigenes, leeres `/run` (tmpfs), damit `ip netns` seine Namespaces ablegen kann, ohne das echte `/run` zu brauchen.
- `--kill-child`: Endet das Labor, endet alles darin, auch nach einem Absturz. Es bleiben keine Namespaces oder Prozesse zurück.

Warum Namespaces statt Docker: [ADR-016](adr/016-labor-mit-linux-namespaces.md).

## Einrichten

**Linux:** `iproute2` und `util-linux` sind fast immer installiert. RootPing wie gewohnt mit `uv` einrichten ([entwicklung.md](entwicklung.md)).

**Windows (WSL2):** Für alle, die WSL2 ohnehin haben; sonst Demo oder Docker. Das Labor läuft in der Linux-Umgebung von Windows, nicht in Windows selbst.

1. In PowerShell prüfen, dass WSL2 mit einer Distribution da ist: `wsl -l -v` (Spalte VERSION = 2). Sonst `wsl --install` (einmalig, mit Neustart).
2. WSL öffnen (`wsl`) und `uv` installieren: `curl -LsSf https://astral.sh/uv/install.sh | sh`, danach ein neues Terminal.
3. Repository **im Linux-Dateisystem** klonen, z. B. nach `~/rootping`. Ein Repository unter `/mnt/c/...` geht auch, ist aber deutlich langsamer, und SQLite mit WAL ist auf `/mnt/c` nicht zuverlässig. Deshalb liegen die Laborläufe standardmäßig unter `~/rootping-lab`.
4. `uv run rootping lab check`

Die Mess-Datenbank von Windows (`%LOCALAPPDATA%\rootping`) wird dabei nicht angefasst; das Labor schreibt nur in seinen eigenen Ordner.

## Demo: ohne Linux, in Sekunden

```
uv run rootping lab demo              # alle 14 Szenarien
uv run rootping lab demo dns_aus 5    # einzelne Szenarien
```

Die Demo rechnet dasselbe Labornetz und dieselben Szenarien auf Ebene einzelner Pakete nach (`lab/sim.py`): Jedes Echo und jede DNS-Abfrage nimmt Verzögerung, Schwankung und Verlust aller Abschnitte auf seinem Weg mit. Die netem-Parameter der Szenarien werden dafür gelesen, nicht nachprogrammiert; kennt die Simulation einen Parameter nicht, bricht sie mit einer Meldung ab.

**Echt** ist danach alles, was RootPing tut: Ping-Runden zusammenfassen, speichern, erkennen, Regel-Diagnose und, mit `rootping lab agent`, der KI-Agent. **Simuliert** ist nur das Netz. Jeder Lauf ist eine Datenbank wie im echten Labor, mit `params.mode = "simulation"`, im Ordner `~/rootping-lab/demo`. Für die Auswertung zählen nur echte Laborläufe; die Demo zeigt, wie das Labor arbeitet, und dient beim Entwickeln.

## Mit Docker (Windows, macOS)

Docker Desktop bringt einen Linux-Kern mit. Darin läuft das Labor unverändert; man sieht davon nur einen Befehl. Im Hauptordner des Repositorys:

```
docker build -f lab/Dockerfile -t rootping-lab .
docker run --rm --privileged rootping-lab check
docker run --rm --privileged -v "${PWD}/rootping-lab:/root/rootping-lab" rootping-lab run all --repeat 3
```

Die Datenbanken landen im Ordner `rootping-lab` neben dem Repository und lassen sich unter Windows mit `rootping lab summary rootping-lab` oder der Weboberfläche ansehen.

`--privileged` ist nötig, weil das Labor im Container Netzwerk-Namespaces anlegt und netem setzt. Das betrifft nur die virtuelle Maschine von Docker Desktop, nicht das Netz von Windows. Im Container startet sich RootPing nicht noch einmal mit `unshare` (Umgebungsvariable `ROOTPING_LAB_INSIDE=1` im Image), weil er schon vom Rechner getrennt ist.

## Befehle

| Befehl | Was |
|---|---|
| `rootping lab list` | alle Szenarien mit Störung und erwarteter Schicht |
| `rootping lab demo [szenario …]` | dieselben Szenarien simuliert, auf jedem Rechner, in Sekunden |
| `rootping lab check` | prüft in etwa 30 Sekunden Aufbau, Pings, DNS, netem und den Filter für Szenario 11 |
| `rootping lab run provider_verlust` | ein Lauf (Name oder Nummer, mehrere möglich) |
| `rootping lab run all --repeat 3` | alle Szenarien je dreimal ([auswertung.md](auswertung.md): etwa 5,5 Stunden) |
| `rootping lab agent [ordner]` | KI-Agent diagnostiziert jede Störung der Läufe (Schlüssel des Anbieters nötig, Standard DeepSeek, etwa 1 bis 2 Cent pro Diagnose, [agent.md](agent.md#anbieter)); Optionen `--provider`, `--model` (mehrfach), `--repeat`, `--budget` |
| `rootping lab summary [ordner]` | Vorschau pro Lauf: erwartet, Regeln, Treffer, Zeit bis zur Erkennung, Fehlalarme, dazu die Schichten des Agenten, falls vorhanden |
| `rootping lab report [ordner] -o bericht.md` | Bericht über alle Läufe als Markdown: Tabelle pro Szenario und Konfusionsmatrix der Regeln |

Optionen von `run`: `--repeat`, `--out`, `--before`, `--during`, `--after` (Sekunden je Phase, Standard 120/180/120) und `--long` (Störungsphase von `normal`, Standard 900). Für schnelle Versuche reichen kürzere Phasen, aber mindestens etwa 150 s Störung: DNS wird nur alle 30 s gemessen, und eine Störung braucht 3 auffällige Runden hintereinander oder 4 in 2 Minuten ([erkennung.md](erkennung.md)).

`summary` und `report` sind eine **Vorschau**. `report` fasst mehrere Läufe pro Szenario zusammen (Treffer, Antworten der Regeln, Median der Erkennungszeit, Fehlalarme) und zeigt die Konfusionsmatrix der Regeln; er nennt Art (`netem` oder `simulation`) und Programmstand und warnt, wenn ein Ordner beides mischt. Für beide gilt: Treffer heißt, die Regel-Diagnose der ersten Störung in der Störungsphase (bis 60 s danach) nennt die erwartete Schicht; bei erwarteter `keine_stoerung` darf keine Störung entstehen. In `summary` gilt dasselbe für den Agenten mit seiner Diagnose derselben Störung; am Ende steht je Modell „Treffer des Agenten“ (Diagnosen, getrennt davon Läufe ohne Störung und Störungen, die noch keine Diagnose haben). Die verbindliche Bewertung mit Agent, Konfusionsmatrix und allen Kennzahlen folgt in Sprint 6 nach [auswertung.md](auswertung.md).

## Wichtig für die Auswertung

- **Regeln vor dem ersten echten Lauf einfrieren** (Git-Tag `baseline-v1`, [auswertung.md](auswertung.md#was-eingefroren-wird)). Jeder Lauf speichert in `params.git` den Programmstand, z. B. `baseline-v1` oder `baseline-v1-2-gabc1234`. So lässt sich später prüfen, mit welchem Stand ein Lauf entstand.
- `rootping lab check` und kurze Versuchsläufe (wie in CI) sind kein Problem; sie dienen dem Aufbau, nicht dem Einstellen der Regeln.
- Regeln werden nicht anhand von Laborläufen verbessert. Eine verbesserte Fassung erscheint als eigene Spalte „Regeln v2“.

## Grenzen

- **Linux-Ping statt Windows-Ping:** Im Labor misst RootPing immer mit dem Linux-Code. Erkennung und Diagnose sind auf beiden Systemen gleich; der Windows-Ping ist im Alltag getestet ([ADR-016](adr/016-labor-mit-linux-namespaces.md)).
- **Eine Richtung:** Jede Störung sitzt auf einer Richtung eines Abschnitts (siehe Tabelle oben).
- **Sauberer als der Alltag:** netem stört gleichmäßig und ohne Muster. Echte WLAN-Störungen sind unregelmäßiger ([auswertung.md](auswertung.md#grenzen-offen-gesagt)).
- **Grundlatenz fast null:** Im Labor dauert ein Ping ohne Störung unter 1 ms, zu Hause eher 10 bis 20 ms. Die Werte der Szenarien (z. B. 80 ms beim Provider) sind deshalb absolute Zuschläge.
- **DNS ohne Zwischenspeicher:** Der Labor-DNS antwortet mit TTL 0 und die Weiterleitung speichert nichts. Jede Messung fragt also wirklich bis zum DNS-Server durch ([diagnose.md](diagnose.md#regel-baseline-der-entscheidungsbaum): im Alltag misst man oft einen Cache).

## Fehlersuche

| Meldung | Ursache und Abhilfe |
|---|---|
| `unshare: write failed /proc/self/uid_map: Operation not permitted` oder `unshare failed: Operation not permitted` | Benutzer-Namespaces ohne root sind gesperrt. Ubuntu ab 24.04: `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0` (gilt bis zum Neustart). WSL2 braucht das nicht. |
| `Error: Specified qdisc kind is unknown.` | Das Kernel-Modul fehlt (`sch_netem`, für Szenario 11 auch `sch_prio` und `cls_u32`). Prüfen mit `modinfo sch_netem`; auf Ubuntu-Servern steckt es im Paket `linux-modules-extra-$(uname -r)`. Der WSL2-Kernel bringt es mit. |
| `Es fehlen Programme: ip, tc` | Paket `iproute2` installieren. |
| `rootping run im Labor wurde beendet` | Steht in der `.log`-Datei des Laufs, meist mit Grund (z. B. Ping-Rechte). |
| `Das Labor braucht Linux` | Aufruf unter Windows: `rootping lab demo`, Docker (siehe oben) oder WSL2. |

## Änderbarkeit

| Ich will … | Datei |
|---|---|
| ein Szenario ändern oder ergänzen | `lab/scenarios.py` (Liste `SCENARIOS`) und die Tabelle in [diagnose.md](diagnose.md#testszenarien-fürs-labor); ein Test hält beide gleich |
| Adressen, Knoten oder Abschnitte ändern | `lab/topology.py` (Tabellen `VETHS`, `ROUTES`, `LINKS`) |
| die Dauer der Phasen ändern | Optionen von `rootping lab run`, Standardwerte in `runner.Phases` |
| was zu einem Lauf gespeichert wird | `LabRunner._params` in `lab/runner.py`, Tabelle `lab_runs` ([datenmodell.md](datenmodell.md#lab_runs)) |
| die Vorschau ändern | `lab/summary.py` (pro Lauf), `lab/report.py` (Bericht) |
| die Demo genauer machen (z. B. ein neuer netem-Parameter) | `lab/sim.py` (`parse_netem`, `Simulator`) |
| das Docker-Image ändern | `lab/Dockerfile` |

## Nachweis in CI

Der Workflow `.github/workflows/labor.yml` läuft bei Änderungen an Labor, Messungen, Auswertung oder Speicherung (und von Hand). Er führt auf einem Ubuntu-Runner ohne root `rootping lab check` aus und dann zwei kurze Läufe (`provider_latenz`, `dns_router_aus`). Beide müssen die Regeln richtig zuordnen, ohne Fehlalarm. Danach baut er das Docker-Image und führt `rootping lab check` im Container aus. Diese Läufe zählen nicht zur Auswertung.
