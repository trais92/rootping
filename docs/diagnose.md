# Diagnose: Schwellwerte, Entscheidungsbaum und Testszenarien

> Sprint 0 · Stand 27.11.2026 (Jitter und DNS-Ziele nach [tech-stack.md](tech-stack.md) ergänzt), Umsetzungshinweise 29.11.2026, Szenarien 11–14 am 02.12.2026 · gehört zu [projektplan.md](projektplan.md), [datenmodell.md](datenmodell.md), [probes.md](probes.md)
>
> **Umgesetzt in Sprint 2.** Wie Stufe 1, Stufe 2 und die Regel-Baseline im Code arbeiten, steht in [erkennung.md](erkennung.md). Wo die Umsetzung diesen Entwurf genauer fasst oder abweicht, steht im Abschnitt [Umsetzung in Sprint 2](#umsetzung-in-sprint-2).

Dieses Dokument legt fest, **wann** RootPing etwas als „nicht gut“ markiert, **wie** die Regel-Baseline die Ursache bestimmt und **mit welchen Szenarien** Regeln und KI im Labor verglichen werden.

## Getroffene Entscheidungen

| # | Frage | Entscheidung | Warum |
|---|---|---|---|
| 1 | Welche Ergebnisse gibt es? | `heimnetz`, `provider`, `ziel`, `dns`, `keine_stoerung`, `unklar` | Mit Router-Ping, mehreren Internet-Zielen und DNS lassen sich genau diese Fälle trennen. |
| 2 | Wann gilt etwas als „nicht gut“? | **Zwei Stufen:** Auffälligkeit (jede Abweichung) und Störung (anhaltend oder gehäuft) | Auch kleine Probleme sind sichtbar (Gaming), aber Diagnose und KI-Kosten entstehen nur bei echten Störungen. |
| 3 | Absolute oder relative Schwellen? | **Absolut und konfigurierbar** | 60 ms bleiben 60 ms, egal wie die Leitung sonst ist. Für Gaming richtig und leicht zu erklären. |
| 4 | Wie genau wird gemessen? | **1 Ping pro Sekunde**, zusammengefasst pro 10 s, **inklusive Maximalwert** | Ein Mittelwert von 25 ms kann einen 200-ms-Lag verstecken. |
| 5 | Traceroute? | **Ja, aber nur auf Anfrage:** per CLI, per MCP oder als Werkzeug des Agenten. Nie dauerhaft im Hintergrund. | Trennt „Provider“ von „weiter hinten im Internet“, ist aber langsam und leicht falsch zu deuten. |

> **Grenze, offen gesagt:** RootPing misst zum Router und zu öffentlichen Zielen (z. B. 1.1.1.1), nicht zum Spielserver selbst, weil viele Spielserver keine Pings beantworten. Ist die Leitung bis 1.1.1.1 sauber, liegt ein Lag im Spiel meist beim Spielserver. Das kann RootPing dann belegen.

## Stufe 1: Auffälligkeit

Jede gespeicherte Messrunde wird gegen diese Schwellen geprüft. Überschreitet ein Wert eine Schwelle, ist die Runde **auffällig**. Alle Werte stehen in `config.toml` unter `[thresholds.<messart>]`.

| Wert | Schwelle (Standard) | Gilt für |
|---|---|---|
| Mittlere Latenz | > 60 ms (Internet), > 10 ms (Router) | Ping |
| Höchste Latenz in der Runde | > 100 ms | Ping |
| Paketverlust | > 0 % (jeder Verlust) | Ping |
| Jitter | > 10 ms | Ping |
| DNS-Antwortzeit | > 100 ms | DNS |
| DNS-Fehler | jeder Fehler (Timeout, SERVFAIL, …) | DNS |

**Gespeichert wird jede Messung**, auch unauffällige. Ob eine Runde auffällig ist, wird **beim Abfragen** aus den aktuellen Schwellen berechnet und nicht fest in die Datenbank geschrieben. So kann man die Schwellen ändern und sieht sofort auch alte Daten mit den neuen Werten.

### Jitter-Definition

RootPing berechnet alle Ping-Kennzahlen einer Runde selbst aus den Einzelwerten (Funktion `summarize()`, [ADR-006](adr/006-ping-ueber-betriebssystem-schnittstellen.md)). **Jitter** ist der Mittelwert der absoluten Differenzen aufeinanderfolgender Antwortzeiten. Verlorene Pakete werden übersprungen, die Differenz wird dann zwischen den zwei nächsten erhaltenen Antworten gebildet. Bei weniger als zwei Antworten ist der Jitter leer (`None`). Die Definition ist dieselbe wie in `icmplib` und folgt der Idee von RFC 3550. So ist sie auf Windows und Linux gleich und hängt an keiner Bibliothek.

Beispiel: Antworten 20, 25, verloren, 22 ms ergeben die Differenzen 5 und 3, also 4 ms Jitter.

## Stufe 2: Störung (Vorfall)

Eine Störung wird geöffnet, wenn für eine Probe **eine** dieser Bedingungen gilt:

- **Anhaltend:** 3 auffällige Runden hintereinander (≈ 30 s)
- **Gehäuft:** mindestens 4 auffällige Runden in den letzten 2 Minuten

Die zweite Regel ist wichtig für **kurze, wiederkehrende Aussetzer** (z. B. alle 30 s ein Lag), die für Gaming typisch sind und von „3 hintereinander“ nie erfasst würden.

Eine Störung wird **geschlossen**, wenn 6 Runden hintereinander (≈ 1 min) unauffällig sind. Dieser Unterschied zwischen Öffnen und Schließen heißt **Hysterese** und verhindert, dass eine Störung im Sekundentakt auf- und zugeht („Flattern“).

**Nicht als Störung zählen:** Messlücken (Ruhezustand) und die ersten Runden nach einem Netzwechsel. Dafür gibt es eigene Ereignisse (siehe Datenmodell).

Alle Zahlen (3, 4, 2 min, 6) sind konfigurierbar.

## Regel-Baseline: der Entscheidungsbaum

Wird eine Störung geöffnet, bestimmt die Regel-Baseline die Ursache aus den Messungen rund um den Beginn der Störung. Sie ist bewusst einfach und deterministisch: gleiche Daten, gleiches Ergebnis.

```mermaid
flowchart TD
  start(["Störung geöffnet"]) --> gw{"Router-Ping<br>auffällig?"}
  gw -- ja --> heim["heimnetz"]
  gw -- nein --> inet{"Internet-Ziele<br>auffällig?"}
  inet -- "alle" --> prov["provider"]
  inet -- "nur einzelne" --> ziel["ziel"]
  inet -- "keine" --> dns{"DNS<br>auffällig?"}
  dns -- ja --> dnsres["dns"]
  dns -- nein --> none{"Störung schon<br>wieder vorbei?"}
  none -- ja --> ks["keine_stoerung"]
  none -- nein --> unk["unklar"]
```

**Grundprinzip „die unterste Schicht gewinnt“:** Ein Problem im Heimnetz verursacht auch schlechte Internet- und DNS-Werte. Deshalb wird von unten nach oben geprüft, und die erste auffällige Schicht ist die Ursache.

**Unterscheidung innerhalb von `dns`** (nur für den Text, nicht für die Schicht):
- Nur der Router-DNS (Ziel `gateway`) ist auffällig, der öffentliche DNS nicht → „DNS des Routers langsam oder gestört“
- Alle DNS-Server auffällig → „DNS allgemein gestört“

**Zwei Grenzen der DNS-Messung** (aus [tech-stack.md](tech-stack.md#310-dns-dnspython--) 3.10):
- Unter Linux mit systemd-resolved ist das Ziel `system` meist der lokale Cache `127.0.0.53`, nicht der Router. Deshalb gibt es das zusätzliche Ziel `gateway`, das den Router direkt fragt.
- Wer alle 30 s denselben Namen abfragt, misst ab der zweiten Anfrage meist einen Cache. Das ist für die Frage „antwortet DNS überhaupt und schnell?“ gewollt. Langsame Auflösung beim Provider fällt so aber nur auf, wenn der Cache abläuft.

**Bekannte Schwäche (gewollt):** Bei **zwei gleichzeitigen** Ursachen (z. B. leichter Provider-Verlust und langsamer DNS) meldet der Baum nur die unterste. Genau hier soll die Auswertung zeigen, ob der Agent mehr findet.

**Fairness:** In der Auswertung sieht der Agent dieselben gespeicherten Messungen wie die Regel-Baseline und bekommt nur lesende Werkzeuge, kein Traceroute und kein Live-Nachmessen ([ADR-014](adr/014-agent-werkzeuge-nur-lesend-in-der-auswertung.md)). Verglichen wird also nur, wer aus denselben Daten die bessere Diagnose ableitet. Live-Werkzeuge gibt es im echten Betrieb.

## Umsetzung in Sprint 2

Beim Programmieren mussten einige Punkte genauer gefasst werden. Die Gründe stehen ausführlich in [erkennung.md](erkennung.md).

| Punkt im Entwurf | Umsetzung | Warum |
|---|---|---|
| Stufe 2 „für eine Probe“ | gezählt **pro Messreihe** (Probe + Ziel) | Bei zwei Zielen würden sonst je zwei auffällige Runden pro Ziel als „4 in 2 Minuten“ zählen. |
| Mehrere Probes auffällig | **eine** offene Störung, alle auffälligen Messreihen gehören dazu | Ein Heimnetz-Problem macht auch Internet und DNS auffällig; die Ursache bestimmt die Diagnose. |
| Schließen nach 6 sauberen Runden | jede **beteiligte** Messreihe braucht 6 saubere Runden; danach werden alle Zähler gelöscht | Sonst öffnen alte Runden im 2-Minuten-Fenster sofort wieder eine Störung. |
| „Nicht als Störung zählen: Messlücken, erste Runden nach Netzwechsel“ | Lücke, Netzwechsel, Start und Ende des Diensts beenden eine offene Störung; danach 20 s ohne Bewertung (`settle_seconds`) | Neue Ereignisse `service_start` / `service_stop` im Scheduler |
| `blocked` als DNS-Fehler | zählt nicht als Fehler, die Antwortzeit wird geprüft; `probe_error` ist „nicht bewertbar“ | Beides sind keine Netzstörungen (`ignore_errors`, konfigurierbar). |
| „Messungen rund um den Beginn“ | Zeitfenster 30 s vor dem Beginn bis 60 s nach der Erkennung | Ein langes „vorher“ verdünnt den Anteil; im simulierten Labor waren damit drei Szenarien falsch. |
| „Router-Ping auffällig?“ | eine Messreihe ist **gestört**, wenn ≥ 25 % ihrer Runden im Fenster auffällig sind | Ein einzelner Ausreißer am Router soll die Diagnose nicht kippen. |
| „nur einzelne“ Internet-Ziele → `ziel` | nur einzelne gestört **und die übrigen sauber** (< 10 %), sonst `provider` | Bei leichtem Verlust ist „alle gestört“ sonst Glückssache. |
| „Störung schon wieder vorbei?“ | nach der auslösenden Runde kam im Fenster keine auffällige mehr | Eine Störung schließt frühestens nach 6 sauberen Runden, meist nach der Diagnose. |
| `source` = `rules` / `agent` | unverändert | wie im Datenmodell |

## Traceroute auf Anfrage

| Punkt | Festlegung |
|---|---|
| Auslöser | `rootping trace <ziel>` (CLI), MCP-Werkzeug `traceroute_now`, Agent-Werkzeug bei Störungen |
| Umsetzung | System-Befehl ohne Adminrechte: Windows `tracert -d -h 15 -w 1000`, Linux `traceroute -n -q 1 -w 1 -m 15`, sonst `tracepath -n` |
| Auswertung | Nur IP-Adressen, Zeiten und `*` werden gelesen, keine Texte. Mit `-d` / `-n` ist die Ausgabe weitgehend unabhängig von der Systemsprache. Getestet mit deutschen und englischen Beispielausgaben. |
| Grenzen | Höchstens 1 Traceroute pro Minute, nur einzelne Hosts, keine Adressbereiche |
| Speicherung | Tabelle `traceroutes` (siehe Datenmodell) |
| Deutung | Verlust oder hohe Zeit an einem **Zwischen-Hop** zählt nur, wenn er sich bis zum Ziel fortsetzt. Viele Router beantworten Traceroute absichtlich langsam; das ist kein Fehler. Diese Regel steht auch im Prompt des Agenten. |

## Testszenarien fürs Labor

**Aufbau** (umgesetzt in Sprint 4 mit Linux-Netzwerk-Namespaces, Details in [labor.md](labor.md)):

```
[ client ] ── lan ── [ router ] ── wan ── [ isp ] ─┬─ [ ziel_a ]  Ping-Ziel
 RootPing              DNS-Weiterleitung           ├─ [ ziel_b ]  Ping-Ziel
                                                   └─ [ dns ]     DNS-Server
```

netem wird auf dem jeweiligen Abschnitt gesetzt: `lan` für Heimnetz-Fehler, `wan` für Provider-Fehler, direkt an `ziel_b` oder `dns` für Ziel- und DNS-Fehler. Wie ein echter Heimrouter leitet der Labor-Router DNS-Anfragen weiter; so gibt es wie zu Hause einen Router-DNS (Ziel `gateway`) und einen „öffentlichen“ DNS. DNS-Server und Weiterleitung sind kleine Python-Dienste statt `dnsmasq` ([ADR-016](adr/016-labor-mit-linux-namespaces.md)).

| # | Szenario | netem / Aktion | Erwartete Schicht |
|---|---|---|---|
| 1 | `normal` | nichts | `keine_stoerung` (keine Störung darf entstehen) |
| 2 | `heimnetz_verlust` | `lan`: loss 10 % | `heimnetz` |
| 3 | `heimnetz_jitter` | `lan`: delay 20 ms 30 ms | `heimnetz` |
| 4 | `provider_verlust` | `wan`: loss 5 % | `provider` |
| 5 | `provider_latenz` | `wan`: delay 80 ms | `provider` |
| 6 | `ziel_verlust` | `ziel-b`: loss 30 % | `ziel` |
| 7 | `dns_aus` | `dns`: dnsmasq gestoppt | `dns` |
| 8 | `dns_langsam` | `dns`: delay 300 ms | `dns` |
| 9 | `kombiniert` | `wan`: loss 2 % **und** `dns`: delay 200 ms | `provider` + `dns` |
| 10 | `aussetzer` | `wan`: alle 30 s für 3 s loss 100 % | `provider` |
| 11 | `router_ping_langsam` | Router beantwortet Pings **an sich selbst** verzögert (delay 30 ms 20 ms, nur ICMP an die Router-Adresse); Weiterleitung ungestört | `keine_stoerung` |
| 12 | `dns_router_aus` | DNS-Weiterleitung im Router gestoppt, öffentlicher DNS normal | `dns` |
| 13 | `bufferbloat` | `wan`: Bandbreite begrenzt (rate 5 mbit) und gleichzeitig ein Upload, der sie auslastet | `provider` |
| 14 | `grenzwert` | `wan`: delay 55 ms 10 ms (Werte pendeln um die 60-ms-Schwelle) | `provider` |

Jedes Szenario läuft **3-mal** (je ca. 3 Minuten), damit Zufall das Ergebnis nicht verzerrt. Szenario 1 läuft länger (ca. 15 Minuten), um Fehlalarme sichtbar zu machen. Wie bewertet wird, steht in [auswertung.md](auswertung.md).

### Warum die Szenarien 11 bis 14 (ergänzt 02.12.2026)

Die Szenarien 1 bis 10 sind fast alle saubere Einzelfehler, für die der Entscheidungsbaum gebaut wurde. In der Simulation trifft er sie alle. Eine Auswertung nur damit würde vor allem zeigen, dass der Baum seine eigenen Fälle kennt. Die neuen Szenarien sind **häufige Alltagsfälle**, ausgewählt nach Häufigkeit und nicht danach, wer sie besser löst. Die Erwartung, wie die Regel-Baseline abschneidet, steht vorher fest:

| # | Warum realistisch | Erwartung Regeln |
|---|---|---|
| 11 | Viele Router beantworten Pings an sich selbst mit niedriger Priorität über den eigenen Prozessor, während die Weiterleitung in Hardware ungestört läuft. Ein schlechter Router-Ping bei sauberem Internet ist deshalb oft kein Heimnetz-Problem. | **falsch** (`heimnetz`, weil der Router-Ping auffällig ist) |
| 12 | Hängt die DNS-Weiterleitung des Routers, funktioniert „das Internet nicht“, obwohl Pings laufen. Ein häufiger Alltagsfehler. | **richtig** (der Baum unterscheidet Router-DNS und öffentlichen DNS) |
| 13 | Ein ausgelasteter Upload (Cloud-Backup, Stream) lässt die Latenz aller Verbindungen steigen. Häufigste Ursache für Lag beim Spielen zu Hause. | **richtig** (alle Internet-Ziele auffällig, Router sauber) |
| 14 | Weit entfernte Server oder eine schwache Leitung liegen dauerhaft knapp um die Schwelle. Typisch für „manchmal laggt es“. | **unsicher** für beide; prüft vor allem, ob die Erkennung flattert |

Die erwartete Schicht von Szenario 11 ist `keine_stoerung`, weil die Weiterleitung, also das, was Nutzer spüren, ungestört ist. Eine Regel „Router auffällig, aber Internet sauber → keine Störung“ ließe sich leicht ergänzen. Sie kommt aber nicht nachträglich in die eingefrorene Baseline; wird sie ergänzt, erscheint sie als „Regeln v2“ ([auswertung.md](auswertung.md#was-eingefroren-wird)).

Alle 14 Szenarien stehen in `src/rootping/lab/scenarios.py` und laufen im echten Labor (`rootping lab run`) und in der Demo (`rootping lab demo`). Die ältere Entwicklungs-Simulation `tests/labsim.py` kennt weiterhin nur 1 bis 10.

## Kennzahlen der Auswertung

Bewertung, Kennzahlen, Wiederholungen und was vorab eingefroren wird, stehen in [auswertung.md](auswertung.md). Das Ergebnis kommt als Tabelle und Konfusionsmatrix ins README.
