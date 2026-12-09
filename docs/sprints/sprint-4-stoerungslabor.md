# Sprint 4: Störungslabor

> Zeitraum: ab 03.12.2026 · gehört zu [projektplan.md](../projektplan.md#7-sprintplan) · Doku: [labor.md](../labor.md), Szenarien: [diagnose.md](../diagnose.md#testszenarien-fürs-labor) · Entscheidung: [ADR-016](../adr/016-labor-mit-linux-namespaces.md)

## Ziel

Netzwerkstörungen mit bekannter Ursache lassen sich gezielt und wiederholbar erzeugen: Verlust und Schwankung im Heimnetz, Verlust und Latenz beim Provider, ein einzelnes schlechtes Ziel, DNS-Ausfall und langsamer DNS, kombinierte und kurze Störungen. Darin läuft der unveränderte Messdienst mit Erkennung und Regel-Diagnose. Jeder Lauf ist eine eigene Datenbank mit der erwarteten Ursache (`lab_runs`). Das ist die Grundlage für die KI-Diagnose (Sprint 5) und die Auswertung (Sprint 6). Das Labor soll auch für andere auf einem normalen Windows-PC ausprobierbar sein.

## Warum jetzt

Erkennung und Regeln gibt es seit Sprint 2, bisher nur gegen eine Simulation und echte Alltagsdaten geprüft. Ohne Labor fehlt die Ground Truth: Bei echten Störungen weiß niemand sicher, wo die Ursache lag. Der Agent in Sprint 5 braucht dieselben Läufe, damit KI und Regeln an denselben Daten verglichen werden.

## Spike: netem unter Windows

| Frage | Ergebnis (03.12.2026, Windows 11) |
|---|---|
| Docker Desktop vorhanden? | nein |
| WSL2? | ja, Ubuntu, Kernel 6.18, `sch_netem` als Modul |
| netem ohne root? | **ja**, in `unshare -rn` (eigener Benutzer- und Netzwerk-Namespace); Verzögerung und Verlust wie eingestellt |
| clumsy / WinDivert? | nicht vorhanden; bräuchte Adminrechte und stört das echte Netz |

Folge: Labor aus Linux-Netzwerk-Namespaces ohne root statt Docker Compose ([ADR-016](../adr/016-labor-mit-linux-namespaces.md)). Damit es auch ohne Linux-Kenntnisse geht: Demo-Simulation für jeden Rechner und ein Docker-Image mit demselben Labor-Code.

## Umfang

| Nr. | Punkt | Ergebnis |
|---|---|---|
| 1 | Spike netem unter Windows | siehe oben, ADR-016 |
| 2 | Labornetz | 6 Namespaces (Client, Router, Provider, 2 Ziele, DNS), `veth`, Routen, Weiterleitung; Abschnitte `lan`, `wan`, `upload`, `ziel_b`, `dns` (`lab/topology.py`) |
| 3 | Hilfsdienste ohne Installation | DNS-Server und DNS-Weiterleitung mit `dnspython`, Upload-Last per TCP (`lab/dnsserver.py`, `lab/traffic.py`) |
| 4 | 14 Szenarien als Daten | `lab/scenarios.py`, Test hält sie gleich mit der Tabelle in diagnose.md; inklusive Filter „nur ICMP vom Router“ (11), Aussetzer (10), Bufferbloat (13) |
| 5 | Laborlauf | `rootping lab run`: Netz aufbauen, `rootping run` im Client, vorher/Störung/nachher, eigene Datenbank, `lab_runs` (Migration 004), ohne root |
| 6 | Prüfung und Vorschau | `rootping lab check` (Aufbau, Ping, DNS, netem, Filter), `rootping lab summary` (Treffer, Erkennungszeit, Fehlalarme), `rootping lab report` (Tabelle pro Szenario, Konfusionsmatrix, Markdown) |
| 7 | Für alle ausprobierbar | `rootping lab demo` (Simulation, Sekunden, jedes System), `lab/Dockerfile` (echtes netem unter Windows mit Docker Desktop) |
| 8 | Nachweis | Workflow `labor.yml`: Labor und Docker-Image auf einem Ubuntu-Runner ohne root |
| 9 | Doku | labor.md, ADR-016, Datenmodell, Diagnose, Projektplan, Architektur, README, diese Seite |

## Nicht im Umfang

- Die vollständigen Laborläufe (14 Szenarien × 3, etwa 5,5 Stunden) und die Auswertung: Sie laufen nach dem Einfrieren von `baseline-v1`, die Bewertung nach [auswertung.md](../auswertung.md) kommt in Sprint 6.
- Agent-Diagnose der Laborläufe (Sprint 5).
- Laborläufe in der Weboberfläche als eigene Seite (Sprint 6, Seite „Auswertung“).
- Ein fertiges Image in einer Registry: Das Repository ist privat; bis dahin wird das Image lokal gebaut.

## Akzeptanzkriterien

- [x] `rootping lab check` meldet unter Linux ohne root für jeden Schritt OK oder FEHLER mit Messwert.
- [x] Ein Laborlauf schreibt eine eigene Datenbank mit Messungen, Störungen, Regel-Diagnosen und einer Zeile in `lab_runs`; alle Störungen haben `lab_run_id`.
- [x] Nach einem Lauf (auch nach Fehler oder Abbruch) bleiben keine Namespaces oder Prozesse zurück; das echte Netz bleibt unberührt.
- [x] Die 14 Szenarien im Code entsprechen der Tabelle in diagnose.md (Test).
- [x] `rootping lab demo` läuft unter Windows und Linux ohne zusätzliche Programme.
- [x] Workflow `labor.yml` grün: Labor ohne root, zwei kurze Läufe richtig zugeordnet, Labor im Docker-Container.
- [x] `rootping lab check` auf einem Windows-Rechner in WSL2 erfolgreich (08.12.2026: alle Schritte OK, netem 100 ms → 100,2 ms; kurzer Lauf `provider_latenz` richtig nach 20 s).
- [x] Git-Tag `baseline-v1` gesetzt (auf den Merge des Labors), bevor der erste vollständige Laborlauf startet.

## Definition of Done

Wie im [Projektplan](../projektplan.md#8-arbeitsweise): Akzeptanzkriterien erfüllt, Tests für neue Logik, CI grün auf Windows und Linux, Docstrings und Doku aktualisiert, keine fest verdrahteten Werte (Phasen als Optionen, Netz und Szenarien als Tabellen), keine echten Netzwerkdaten im Repo, per Pull Request gemergt.

## Ergebnis der Laborläufe (08.12.2026)

42 echte Laborläufe mit `baseline-v1` (14 Szenarien × 3, netem in WSL2, etwa 5,5 Stunden): **Regeln 33 von 42 richtig, 0 Fehlalarme.** Die 3 Fehlschläge sind systematisch und genau die vorab erwarteten (Szenarien 9, 11, 14). Bericht: [ergebnisse/labor-baseline-v1.md](../ergebnisse/labor-baseline-v1.md).

## Zwischenstand

| Punkt | Stand |
|---|---|
| Erste echte Läufe | Workflow `labor.yml` auf Ubuntu ohne root: alle Prüfschritte OK (netem 100 ms → Ping 100,3 ms; Filter: Router 50,2 ms, Ziel A 0,1 ms), `provider_latenz` nach 20 s und `dns_router_aus` nach 80 s richtig erkannt, keine Fehlalarme; dieselbe Prüfung im Docker-Container ebenfalls OK. Zusätzlich in einer Linux-Umgebung ohne netem-Modul: `dns_router_aus` und `dns_aus` richtig. |
| Demo, alle 14 Szenarien | 11 von 14 Treffern der Regeln, wie vorab erwartet: `kombiniert` nennt nur eine Ursache, `router_ping_langsam` wird als Heimnetz fehlgedeutet, `grenzwert` bleibt meist unter der Schwelle (diagnose.md, Szenarien 9, 11, 14). |
| Erkenntnis | Kurze Störungsphasen reichen für DNS nicht: DNS wird alle 30 s gemessen, eine Störung braucht 3 auffällige Runden hintereinander oder 4 in 2 Minuten. Unter etwa 150 s Störung wird ein DNS-Ausfall nicht erkannt. |
