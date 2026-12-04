# Störungserkennung und Regel-Diagnose

> Sprint 2 · Stand 29.11.2026 · Code: `src/rootping/analysis/` · Grundlage: [diagnose.md](diagnose.md) (Sprint 0) · Entscheidung: [ADR-013](adr/013-auswertung-aus-der-datenbank.md)

Diese Seite erklärt, wie RootPing aus den gespeicherten Messungen **Störungen** erkennt und wie die **Regel-Baseline** ihre Ursache bestimmt. [diagnose.md](diagnose.md) legt die Idee fest (zwei Stufen, Entscheidungsbaum, Szenarien); hier steht, wie sie umgesetzt ist, mit allen Details, die beim Programmieren entschieden werden mussten.

## Überblick

```mermaid
flowchart LR
  db[("measurements<br>events")] --> engine["engine.py<br>liest neue Zeilen"]
  engine --> anomaly["anomaly.py<br>Stufe 1: Runde auffällig?"]
  anomaly --> detector["detector.py<br>Stufe 2: Störung beginnt/endet"]
  detector --> engine
  engine --> rules["rules.py<br>Entscheidungsbaum"]
  engine --> sink[("incidents<br>diagnoses")]
```

| Schritt | Modul | Frage | Art |
|---|---|---|---|
| Stufe 1 | `anomaly.py` | Ist **diese eine Runde** auffällig? | reine Funktion |
| Stufe 2 | `detector.py` | Beginnt oder endet gerade eine **Störung**? | Zustandsmaschine |
| Diagnose | `rules.py` | Welche **Schicht** ist schuld? | reine Funktion |
| Motor | `engine.py` | Liest aus der Datenbank, verbindet die drei, schreibt Ergebnisse | einziges Modul mit Datenbank |

Die drei fachlichen Schritte kennen keine Datenbank und kein Netzwerk. Deshalb sind sie mit wenigen Zeilen Testcode prüfbar, und der Agent in Sprint 5 kann dieselben Bausteine benutzen.

## Stufe 1: Auffälligkeit

Jede Messrunde wird gegen **absolute Schwellen** geprüft, getrennt pro Messart. Auffällig ist ein Wert, der **größer** als seine Schwelle ist.

| Messart | ø Latenz | max | Verlust | Jitter |
|---|---|---|---|---|
| `ping_gateway` (Router) | > 10 ms | > 100 ms | > 0 % | > 10 ms |
| `ping_internet` | > 60 ms | > 100 ms | > 0 % | > 10 ms |
| `dns_lookup` | > 100 ms | – | – | – |

Dazu kommt: **Jeder Fehlercode** (`timeout`, `no_reply`, `servfail`, …) macht eine Runde auffällig. Ausnahmen stehen in `ignore_errors`:

| Fehler | Warum er nicht zählt | Folge |
|---|---|---|
| `blocked` | Der Testname wird von einem Werbeblocker (Pi-hole) gesperrt. Die Antwort kam aber, das Netz funktioniert. | Die Runde wird nach ihrer Antwortzeit bewertet. |
| `probe_error` | Ein Fehler im Programm, keine Netzstörung (Details im Log). | Die Runde ist **nicht bewertbar** (`unknown`): Sie zählt weder für noch gegen eine Störung. |

**Beispiele:**

| Runde | Ergebnis | Grund |
|---|---|---|
| Internet 1.1.1.1: ø 22 ms, max 48 ms, 0 % Verlust | unauffällig | |
| Internet 1.1.1.1: ø 61 ms | auffällig | ø 61 ms > 60 ms |
| Internet 1.1.1.1: ø 60 ms | unauffällig | genau auf der Schwelle zählt noch als gut |
| Router: ø 12 ms | auffällig | Router-Schwelle ist 10 ms |
| Internet: ø 25 ms, max 230 ms | auffällig | ein einzelner Lag, der im Mittelwert verschwindet |
| Internet: 1 von 10 Echos verloren | auffällig | Verlust 10 % > 0 % |
| DNS: Fehler `blocked`, 8 ms | unauffällig | Antwort kam schnell |

**Nicht gespeichert:** Ob eine Runde auffällig ist, wird jedes Mal neu berechnet. Ändert man eine Schwelle, gilt sie sofort auch für alte Daten (`rootping status`, `rootping analyze`). Gespeichert werden nur die Störungen und Diagnosen, die der Messdienst live erkannt hat.

## Stufe 2: Störungen

### Gezählt wird pro Messreihe

Eine **Messreihe** ist eine Messart mit einem Ziel, z. B. `ping_internet → 1.1.1.1`. Jede Messreihe hat ihre eigenen Zähler. So wird jede Runde genau einmal gezählt, und eine Messreihe mit 30 s pro Runde (DNS) wird nicht mit einer mit 10 s (Ping) vermischt.

> **Abweichung von diagnose.md:** Dort steht „für eine Probe“. Pro Messreihe ist genauer: Bei zwei Internet-Zielen würden sonst je zwei auffällige Runden pro Ziel schon als „4 in 2 Minuten“ zählen.

### Öffnen

Eine Störung beginnt, sobald **eine** Messreihe eine dieser Bedingungen erfüllt:

| Regel | Standard | Wofür |
|---|---|---|
| **anhaltend** | 3 auffällige Runden hintereinander | Dauerprobleme (bei Ping ≈ 30 s) |
| **gehäuft** | 4 auffällige Runden in 120 s | kurze, wiederkehrende Lags, z. B. alle 30 s ein Aussetzer (typisch beim Online-Spiel) |

- **Beginn** (`start_ts`) ist die **erste** auffällige Runde der auslösenden Folge, nicht der Moment der Erkennung. So misst die spätere Auswertung die „Zeit bis zur Erkennung“ richtig.
- Der Moment der Erkennung steht im Auslöser (`trigger.detected_ts`).
- Eine unbewertbare Runde (`probe_error`) unterbricht eine Folge nicht.

### Nur eine Störung zur Zeit

Ist eine Störung offen, werden alle weiteren auffälligen Messreihen ihr zugeordnet (`involved`). Grund: Ein Problem im Heimnetz macht auch Internet und DNS auffällig. Drei getrennte Störungen für dieselbe Ursache wären falsch. **Welche** Schicht schuld ist, entscheidet erst die Regel-Diagnose.

### Schließen (Hysterese)

Eine Störung endet, wenn **jede beteiligte Messreihe** 6 unauffällige Runden hintereinander hatte. Das Ende (`end_ts`) ist der Zeitpunkt, an dem sich die letzte dieser Messreihen erholt hat (ihre erste saubere Runde).

Danach werden alle Zähler gelöscht. Ohne diesen Schritt würden die alten auffälligen Runden, die noch im 120-s-Fenster liegen, mit einer einzigen neuen Runde sofort wieder eine Störung öffnen („Flattern“).

Messreihen, die während der Störung nie auffällig waren, halten das Schließen nicht auf.

### Was eine Störung sofort beendet

| Ereignis | Wer es speichert | `end_reason` |
|---|---|---|
| Messlücke (Ruhezustand, Uhr springt) | Scheduler: `gap` | `gap` |
| Anderes Netz, VPN an/aus, Kabel gezogen | Scheduler: `network_change` | `network_change` |
| Messdienst startet oder endet | Scheduler: `service_start` / `service_stop` (neu in Sprint 2) | `service_stop` |

Das Ende ist dann die letzte Messung vor dem Ereignis. Danach werden alle Zähler zurückgesetzt, und Runden werden **20 s lang nicht bewertet** (`settle_seconds`): Direkt nach dem Aufwachen oder einem WLAN-Wechsel gehen oft ein, zwei Pakete verloren, bis ARP und DHCP fertig sind. Das ist keine Störung.

Fehlt `service_stop` (Absturz, Stromausfall), beendet der nächste Start die offene Störung mit dem Zeitpunkt der letzten gespeicherten Messung.

### Beispiel: zeitlicher Ablauf

```
Zeit (s)   0   10   20   30   40   50   60   70   80   90  100  110
1.1.1.1    ok  ok   X    X    X    ok   ok   ok   ok   ok   ok   ...
                    ^         ^    ^                        ^
                    Beginn    |    erholt (end_ts)          6. saubere Runde:
                              erkannt (detected_ts)         Störung endet
```

### Gleichzeitigkeit und Reihenfolge

Eine Ping-Runde dauert ~10 s und wird erst danach gespeichert; ihr Zeitstempel ist aber der **Beginn**. Eine DNS-Runde wird sofort gespeichert. In der Datenbank folgen die IDs deshalb nicht genau der Zeit. Das ist unproblematisch, weil:

- jede Messreihe für sich in der richtigen Reihenfolge ankommt,
- der Motor einen gelesenen Stapel nach Zeitstempel sortiert,
- Runden, die **vor** einem Netzwechsel begannen, aber erst danach ankommen, ignoriert werden.

## Die Regel-Baseline

### Zeitfenster

Die Diagnose bewertet alle Runden aus dem Netzwerk-Kontext der Störung

- ab **30 s vor dem Beginn** (`window_before_seconds`)
- bis **60 s nach der Erkennung** (`window_after_seconds`).

Sie wartet, bis diese Runden sicher gespeichert sind: Ende des Fensters plus die längste Dauer einer Runde (`interval + 2 × timeout` der langsamsten Messart, Standard 36 s). Wird die Störung vorher durch Lücke, Netzwechsel oder Stopp beendet, wird sofort diagnostiziert.

> **Warum nicht „120 s davor“?** Das war der erste Entwurf (120 s vor bis 30 s nach dem Beginn). Im simulierten Labor hat er sich nicht bewährt: Der Beginn ist ja schon die erste auffällige Runde. Ein langes Stück „vorher“ enthält deshalb nur normale Runden und verdünnt den Anteil. `heimnetz_verlust` und `aussetzer` wurden damit bei 5 von 5 Startwerten falsch diagnostiziert, `provider_verlust` bei 3 von 5. Mit dem jetzigen Fenster sind alle Einzelfehler richtig (Tabelle unten).

### Gestört oder nicht?

Pro Messreihe wird gezählt, wie viele Runden im Fenster auffällig sind:

| Begriff | Bedingung (Standard) | Zweck |
|---|---|---|
| **gestört** | Anteil ≥ 25 % (`layer_share`) | Ein einzelner Ausreißer am Router kippt die Diagnose nicht. |
| **sauber** | Anteil < 10 % (`clean_share`) | Nur dann gilt ein Ziel als „nicht betroffen“ (wichtig für `ziel`). |

### Entscheidungsbaum

Von unten nach oben, die erste gestörte Schicht gewinnt:

```mermaid
flowchart TD
  start(["Zeitfenster bewertet"]) --> gw{"Router-Ping<br>gestört?"}
  gw -- ja --> heim["heimnetz"]
  gw -- nein --> inet{"Internet-Ziele<br>gestört?"}
  inet -- "einzelne, übrige sauber" --> ziel["ziel"]
  inet -- "sonst (alle, oder übrige mitbetroffen)" --> prov["provider"]
  inet -- keine --> dns{"DNS<br>gestört?"}
  dns -- ja --> dnsres["dns"]
  dns -- nein --> later{"nach der Erkennung noch<br>auffällige Runden?"}
  later -- nein --> ks["keine_stoerung"]
  later -- ja --> unk["unklar"]
```

| Ergebnis | Bedingung | Beispiel-Ursache |
|---|---|---|
| `heimnetz` | Router-Ping gestört | „The connection to your router is disturbed. Internet and DNS run through the router, so the home network is the cause.“ |
| `provider` | Internet gestört, Router nicht | „All internet targets are disturbed, while the router is fine. The problem is behind the router, at your internet line or provider.“ Mit VPN: „… at the provider or the VPN (wg0).“ |
| `ziel` | nur einzelne Internet-Ziele gestört **und** die übrigen sauber | „Only 9.9.9.9 is disturbed; the other internet targets and the router are fine. …“ |
| `dns` | Pings nicht gestört, DNS gestört | Router-DNS allein / alle DNS-Server / ein DNS-Server |
| `keine_stoerung` | nichts gestört, und nach der auslösenden Runde kam keine auffällige mehr | kurzer Ausreißer |
| `unklar` | nichts gestört, aber es kommen weiter vereinzelte auffällige Runden | „The measurements are not enough for a clear cause.“ |

**Zwei Feinheiten, die der Entwurf offen ließ:**

1. **`provider` oder `ziel` bei zwei Zielen.** „Alle Ziele gestört“ ist bei leichtem Verlust Glückssache: Bei 5 % Verlust pro Paket ist eine 10-Echo-Runde nur zu 40 % auffällig, und ein Ziel rutscht schnell unter 25 %. Deshalb heißt `ziel` jetzt „einzelne gestört **und** die übrigen sauber“. Ist das andere Ziel mitbetroffen (zwischen 10 % und 25 %), ist es `provider`.
2. **„Störung schon wieder vorbei?“** Eine Störung schließt frühestens nach 6 sauberen Runden, also meist nach der Diagnose. Deshalb ist die Frage umgesetzt als: „Gab es nach der auslösenden Runde im Fenster noch eine auffällige Runde?“

Bei nur **einem** Internet-Ziel gibt es kein `ziel`, denn man kann nicht vergleichen. Dann ist es immer `provider`.

### Was gespeichert wird

| Feld | Inhalt bei den Regeln |
|---|---|
| `source` | `rules` (der Agent schreibt später `agent` in dieselbe Tabelle) |
| `layer` | eines der sechs Ergebnisse |
| `other_layers` | immer leer: Die Regeln nennen nur eine Ursache. **Gewollte Schwäche**, an der sich der Agent messen soll. |
| `cause` | ein bis zwei kurze Sätze auf Englisch, ohne Zahlen (die stehen in `evidence`) |
| `recommendation` | feste Empfehlung pro Ergebnis auf Englisch (`RECOMMENDATIONS` in `rules.py`), Schritte durch Zeilenumbrüche getrennt; bei `provider` mit VPN eine eigene |
| `confidence` | Anteil auffälliger Runden der entscheidenden Messreihe (höchster Wert); bei `keine_stoerung` und `unklar` leer. Das ist **keine** echte Wahrscheinlichkeit, sondern „wie deutlich war das Signal“. |
| `evidence` | erst eine Zeile pro Messreihe („Ping internet 1.1.1.1: 6 of 12 rounds anomalous (loss up to 10 %)“, ohne `measurement_id`), dann bis zu 5 der schlimmsten Einzelrunden mit `measurement_id`; Zeitstempel darin in UTC |
| `duration_ms` | Dauer der Diagnose (Regeln: wenige Millisekunden) |
| `model`, `tokens_in`, `tokens_out`, `cost_usd` | leer, nur für den Agenten |

## Live und nachträglich: derselbe Code

| | Live im Messdienst | Nachträglich |
|---|---|---|
| Befehl | `rootping run` | `rootping analyze` |
| Datenbank | lesen und schreiben | **nur lesen** |
| Ergebnisse | Tabellen `incidents`, `diagnoses` und Konsole | nur Konsole |
| Wann | nach jeder gespeicherten Runde | auf Abruf, über einen Zeitraum |
| Wofür | Störungen festhalten, später Agent auslösen | Schwellen an echten Daten ausprobieren |

Beide nutzen den `Analyzer` aus `engine.py`; der Unterschied ist nur die **Senke** (Datenbank oder Speicher). Dadurch zeigt `analyze` genau, was der Messdienst mit denselben Einstellungen erkannt hätte. Ein Test prüft, dass live (Runde für Runde) und nachträglich (alles auf einmal) dieselben Störungen und Diagnosen ergeben. Begründung: [ADR-013](adr/013-auswertung-aus-der-datenbank.md).

Ein Fehler in der Auswertung wird im Messdienst geloggt, hält aber **nie** die Messungen an.

Beim Start liest der Messdienst nur neue Zeilen. Alte Messungen (z. B. aus der Zeit vor Sprint 2) werden nicht nachträglich in die Tabellen geschrieben; dafür gibt es `rootping analyze`.

## Befehle

### `rootping status`

Zeigt den aktuellen Stand und die letzten Störungen. Öffnet die Datenbank nur lesend und kann deshalb laufen, während der Messdienst misst.

```
RootPing 0.1.0 – Datenbank: C:\Users\…\AppData\Local\rootping\rootping.db
Letzte Messung: 29.11. 14:03:20 (vor 4 s)

Aktueller Stand (letzte Runde je Messreihe):
  dns_lookup     10.5.0.2        OK         ø 18.0 ms
  ping_gateway   192.168.1.1   OK         ø 0.0 ms  max 1.0 ms  Verlust 0.0 %  Jitter 0.1 ms
  ping_internet  1.1.1.1         AUFFÄLLIG  Verlust 10 % > 0 %
  ping_internet  9.9.9.9         OK         ø 24.3 ms  max 31.0 ms  Verlust 0.0 %  Jitter 2.1 ms

Letzte Stunde (auffällige Runden):
  dns_lookup     10.5.0.2             0 von    120    0.0%
  ping_gateway   192.168.1.1        1 von    360    0.3%  (max 1×)
  ping_internet  1.1.1.1              9 von    360    2.5%  (Verlust 8×, max 2×)
  ping_internet  9.9.9.9              4 von    360    1.1%  (Verlust 4×)

Letzte Störungen (neueste zuerst):
  #4  29.11. 13:10:00 – 29.11. 13:14:20 (4 min 20 s, wieder unauffällig), ausgelöst durch ping_internet → 1.1.1.1, gehaeuft
    rules: provider, Sicherheit 0.57 – Alle Internet-Ziele sind gestört (…), der Router ist nicht gestört. …
```

(Beispielwerte.) Zeiten sind in der Ortszeit des Rechners, gespeichert wird UTC.

### `rootping analyze`

Spielt Erkennung und Diagnose über alte Messungen nach und **speichert nichts**.

```bash
rootping analyze                  # letzte 24 Stunden
rootping analyze --since 7d       # letzte 7 Tage (auch 30m, 12h, all)
rootping analyze --since all -d   # alles, mit Empfehlungen und Belegen
```

Typischer Ablauf zum Einstellen der Schwellen:

1. `rootping analyze --since 7d` → z. B. 40 Störungen, fast alle `heimnetz` wegen `max` am Router.
2. In `config.toml` `[thresholds.ping_gateway] max_ms = 150` setzen.
3. `rootping analyze --since 7d` erneut → vergleichen. Ist es besser, läuft der Messdienst ab dem nächsten Start mit dem neuen Wert.

## Ergebnis im simulierten Labor

Vor dem echten Labor (Sprint 4, [labor.md](labor.md)) entstand diese Simulation: `tests/labsim.py` simuliert die Labor-Topologie auf Ebene einzelner Echos: netem-artige Verzögerung, Schwankung und Verlust pro Abschnitt (`lan`, `wan`, Ziel, DNS-Dienst), Zusammenfassung mit derselben `summarize()` wie im echten Dienst, Speicherreihenfolge wie im echten Dienst. Jeder Lauf: 2 min normal, 3 min Störung, 2 min normal.

Ergebnis mit Standardeinstellungen, **20 Zufalls-Startwerte pro Szenario**:

| # | Szenario | Erwartet | Regel-Diagnose (von 20) | Erkannt nach (Median) |
|---|---|---|---|---|
| 1 | `normal` (15 min) | keine Störung | 0 Fehlalarme | – |
| 2 | `heimnetz_verlust` | heimnetz | heimnetz 20 | 20 s |
| 3 | `heimnetz_jitter` | heimnetz | heimnetz 20 | 20 s |
| 4 | `provider_verlust` | provider | provider 20 | 60 s |
| 5 | `provider_latenz` | provider | provider 20 | 20 s |
| 6 | `ziel_verlust` | ziel | ziel 20 | 20 s |
| 7 | `dns_aus` | dns | dns 20 | 60 s |
| 8 | `dns_langsam` | dns | dns 20 | 60 s |
| 9 | `kombiniert` | provider **+ dns** | dns 12, provider 5, ziel 3 | 60 s |
| 10 | `aussetzer` | provider | provider 20 | 60 s |

„Erkannt nach“ = Beginn der auslösenden Runde minus Beginn der Störung; gespeichert ist sie ~10 s später.

**Wie das zu lesen ist:**

- Bei **sauberen Einzelfehlern** sind die Regeln in der Simulation fehlerfrei. Das war zu erwarten ([projektplan.md](projektplan.md), „Ehrliche Erwartung“).
- **Szenario 9** zeigt die gewollte Schwäche: Die zweite Ursache fehlt immer, und bei leichtem Provider-Verlust gewinnt oft der deutlichere DNS-Fehler oder ein Ziel wirkt zufällig allein betroffen. Genau hier soll der Agent zeigen, ob er mehr kann.
- **Grenze der Simulation:** Das simulierte Normal hat keinen Verlust und kaum Schwankung. Ein echtes WLAN hat beides. Die Fehlalarm-Quote gilt also nur für die Simulation. Wie die Schwellen im echten Netz wirken, zeigt `rootping analyze` mit echten Daten; das echte Labor folgt in Sprint 4.

Die Tests (`tests/test_lab_scenarios.py`) prüfen jedes Szenario mit 3 Startwerten.

## Ändern

| Ich will … | Stelle |
|---|---|
| eine Schwelle ändern | `config.toml`, `[thresholds.<messart>]`; nur den einen Wert eintragen, die anderen behalten ihren Standard. Ausprobieren mit `rootping analyze`. |
| eine Kennzahl nicht prüfen | Schwelle sehr hoch setzen, z. B. `max_ms = 100000` oder `loss_pct = 100` (TOML kennt kein „leer“). |
| empfindlicher oder träger erkennen | `[incidents]`: `open_consecutive`, `open_burst_count`, `open_burst_seconds`, `close_clean_rounds` |
| die Diagnose strenger oder lockerer machen | `[rules]`: `layer_share`, `clean_share`, Zeitfenster |
| die Erkennung im Messdienst abschalten | `[incidents] enabled = false` |
| einen Fehlercode nicht als Störung werten | `[thresholds] ignore_errors` |
| eine **neue Messart** auswerten | Feld in `ThresholdsSettings` (`anomaly.py`) und `config.example.toml`; Eintrag in `PROBE_LAYERS` und `PROBE_LABELS` (`rules.py`). Ein Test prüft, dass jede Probe Schwellen hat. |
| eine **neue Regel** im Baum | `diagnose()` in `rules.py`; Reihenfolge = Priorität. Dazu ein Test in `test_rules.py` und das Szenario in `labsim.py`. |
| einen Empfehlungstext ändern | `RECOMMENDATIONS` in `rules.py` |

## Bekannte Grenzen

- **Feste Schwellen, keine Normalwerte.** Eine Leitung, die immer 70 ms hat, ist dauerhaft auffällig. Für Gaming ist das gewollt ([diagnose.md](diagnose.md), Entscheidung 3).
- **Nur eine Ursache.** Siehe Szenario 9.
- **Router-Schwankung im WLAN.** WLAN-Energiesparen erzeugt manchmal kurze Spitzen am Router. Wenn das im echten Betrieb oft `heimnetz` auslöst, `max_ms` oder `jitter_ms` des Routers anheben.
- **DNS ist langsam erkannt.** Bei 30 s pro Runde braucht „3 hintereinander“ 60–90 s.
- **Alte Daten** aus der Zeit vor Sprint 2 bekommen keine gespeicherten Störungen, nur `rootping analyze`.
