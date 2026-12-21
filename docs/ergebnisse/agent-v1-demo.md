# KI-Agent gegen Regeln: erster Lauf (agent-v1, Demo)

Erstellt 21.12.2026 · 14 Demo-Läufe (Simulation, 14 Szenarien × 1) auf Windows · Programmstand: `agent-v1` (Commit 5e6afde) · Modell: `deepseek-flash`, eine Diagnose je Störung

**Treffer: Regeln 11 von 14, Agent 13 von 14. Kosten 0,056 US-Dollar, Laufzeit 63 s, keine Fehler.**

> **Einschränkung:** Das ist eine Vorschau, nicht die Auswertung nach [auswertung.md](../auswertung.md). Der Prompt durfte mit der Demo eingestellt werden ([agent.md](../agent.md)), das Ergebnis ist also eher zu günstig. Ein Lauf je Szenario ist außerdem wenig. Aussagekräftig ist erst der Vergleich auf den 42 echten Laborläufen von [labor-baseline-v1.md](labor-baseline-v1.md).

Erzeugt mit:

```text
rootping lab demo <ordner>
rootping lab agent <ordner> --budget 1.5
rootping lab summary <ordner>
rootping lab report <ordner>
```

## Zusammenfassung

| Vergleich | Regeln | Agent |
|---|---|---|
| Störungen mit beiden Diagnosen (12) | 10 | 12 |
| Läufe ohne Störung (2, Agent nicht gefragt) | 1 | 1 |
| Alle Läufe (14) | 11 | 13 |

In `normal` und `grenzwert` entsteht keine Störung. Der Agent wird dort nicht gefragt und zählt wie die Regeln (`normal` richtig, `grenzwert` falsch).

## Pro Szenario

| # | Szenario | erwartet | Regeln | Agent (weitere Ursachen) | Sicherheit | Werkzeuge | Tokens ein/aus | Kosten $ | Dauer s |
|---|---|---|---|---|---|---|---|---|---|
| 1 | `normal` | `keine_stoerung` | keine Störung ✓ | – | – | – | – | – | – |
| 2 | `heimnetz_verlust` | `heimnetz` | heimnetz ✓ | heimnetz ✓ | 0,82 | 5 | 26.897 / 1.739 | 0,0045 | 10 |
| 3 | `heimnetz_jitter` | `heimnetz` | heimnetz ✓ | heimnetz ✓ | 0,86 | 3 | 28.664 / 2.356 | 0,0064 | 11 |
| 4 | `provider_verlust` | `provider` | provider ✓ | provider ✓ | 0,88 | 3 | 17.601 / 1.434 | 0,0038 | 8 |
| 5 | `provider_latenz` | `provider` | provider ✓ | provider ✓ | 0,88 | 3 | 12.265 / 1.800 | 0,0039 | 8 |
| 6 | `ziel_verlust` | `ziel` | ziel ✓ | ziel ✓ | 0,93 | 2 | 9.808 / 859 | 0,0022 | 6 |
| 7 | `dns_aus` | `dns` | dns ✓ | dns ✓ | 0,95 | 7 | 19.300 / 1.906 | 0,0041 | 8 |
| 8 | `dns_langsam` | `dns` | dns ✓ | dns ✓ | 0,82 | 3 | 18.731 / 1.200 | 0,0031 | 6 |
| 9 | `kombiniert` | `provider+dns` | dns ✗ | provider (dns) ✓ | 0,60 | 4 | 21.115 / 9.164 | 0,0130 | 39 |
| 10 | `aussetzer` | `provider` | provider ✓ | provider ✓ | 0,72 | 4 | 22.141 / 2.295 | 0,0047 | 11 |
| 11 | `router_ping_langsam` | `keine_stoerung` | heimnetz ✗ | keine_stoerung ✓ | 0,85 | 2 | 11.983 / 991 | 0,0030 | 5 |
| 12 | `dns_router_aus` | `dns` | dns ✓ | dns ✓ | 0,92 | 2 | 9.361 / 801 | 0,0020 | 4 |
| 13 | `bufferbloat` | `provider` | provider ✓ | provider ✓ | 0,82 | 5 | 26.375 / 2.423 | 0,0059 | 10 |
| 14 | `grenzwert` | `provider` | keine Störung ✗ | – | – | – | – | – | – |

Summe: 224.241 Eingabe- und 26.968 Ausgabe-Tokens, 0,0564 US-Dollar (Listenpreis Hauptzeit), 125 s reine Diagnosezeit (drei Läufe gleichzeitig, daher 63 s Gesamtzeit). Keine Diagnose hatte unbelegte Verweise, keine erreichte ein Limit.

## Konfusionsmatrix des Agenten

Nur die 12 diagnostizierten Störungen. Zeilen: erwartete Hauptschicht, Spalten: Antwort des Agenten.

| erwartet \ Agent | `heimnetz` | `provider` | `ziel` | `dns` | `keine_stoerung` |
|---|---|---|---|---|---|
| `heimnetz` | **2** | · | · | · | · |
| `provider` | · | **5** | · | · | · |
| `ziel` | · | · | **1** | · | · |
| `dns` | · | · | · | **3** | · |
| `keine_stoerung` | · | · | · | · | **1** |

Die Fehler der Regeln liegen in denselben Szenarien wie in [labor-baseline-v1.md](labor-baseline-v1.md) (9, 11, 14).

## Wo sich Regeln und Agent unterscheiden

**`router_ping_langsam`** (erwartet: keine Störung). Die Regeln melden `heimnetz`, weil der Ping zum Router langsam ist. Der Agent sieht, dass beide Internet-Ziele über denselben Router sauber bleiben (p50 0,5 ms, 0 % Verlust), und folgert: Der Router beantwortet nur seine eigenen Test-Pings spät, der Verkehr selbst ist nicht betroffen.

**`kombiniert`** (erwartet: Provider und DNS). Die Regeln nennen nur `dns` (ADR-003: eine Ursache). Der Agent nennt `provider` als Hauptursache und `dns` als weitere: Der leichte Paketverlust hinter dem Router erklärt nicht, dass DNS-Antworten mit rund 200 ms etwa 400-mal langsamer sind als die Pings. Mit 0,60 war das seine unsicherste Diagnose und mit 39 s und 9.164 Ausgabe-Tokens auch die teuerste.

**`grenzwert`** (erwartet: Provider). Beide verfehlt. Die Erkennung schlägt nicht an, also gibt es keine Störung, die der Agent diagnostizieren könnte. Das ist eine Grenze der Erkennung, nicht der Diagnose.

## Beobachtungen

- Der Agent belegt seine Aussagen mit konkreten Messrunden und vergleicht Router-, Internet- und DNS-Werte im selben Zeitfenster. Folgestörungen (z. B. langsames DNS bei hoher Leitungslatenz in `bufferbloat` und `provider_latenz`) ordnet er als Folge ein, nicht als eigene Ursache.
- Kosten pro Diagnose: 0,2 bis 1,3 Cent, im Mittel knapp 0,5 Cent. Das liegt unter der Schätzung von 1 bis 2 Cent aus [agent.md](../agent.md).
- Die Sicherheit ist bei Treffern hoch (0,72 bis 0,95), nur im kombinierten Fall niedriger. Ob sie zur tatsächlichen Trefferquote passt (Kalibrierung), lässt sich erst mit mehr Läufen sagen.
