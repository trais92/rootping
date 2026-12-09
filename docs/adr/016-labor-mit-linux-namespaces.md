# ADR-016: Störungslabor mit Linux-Netzwerk-Namespaces statt Docker

- **Status:** angenommen (09.12.2026)
- **Datum:** 2026-12-03
- **Ergänzt:** [ADR-002](002-windows-und-linux.md) (dort: „Labor in Linux-Containern, unter Windows über Docker Desktop“)

## Kontext

Das Labor braucht `tc netem`, und das gibt es nur im Linux-Kernel. Geplant war Docker Compose mit einem Container pro Knoten, unter Windows über Docker Desktop. Der Spike zu Beginn von Sprint 4 hat auf einem typischen Windows-11-Rechner ergeben:

- Docker Desktop ist nicht installiert; WSL2 mit Ubuntu dagegen schon (Kernel 6.18, `sch_netem` als Modul).
- `sudo` braucht dort ein Passwort.
- **netem funktioniert in WSL2 ohne root**, in einem eigenen Benutzer- und Netzwerk-Namespace (`unshare -rn`): 50 ms Verzögerung und 10 % Verlust wirkten genau wie eingestellt.
- Werkzeuge unter Windows (z. B. clumsy, basiert auf WinDivert) brauchen Adminrechte und stören den echten Netzverkehr des Rechners.

Ein Container ist technisch auch nur ein Bündel von Namespaces. Für das Labor wird nur der Netzwerk-Teil gebraucht.

## Entscheidung

Das Labor baut seine Knoten (Client, Router, Provider, zwei Ziele, DNS) als **Linux-Netzwerk-Namespaces**, verbunden mit `veth`-Paaren, gesteuert mit `ip` und `tc` aus `iproute2`. Das Labor startet sich selbst mit `unshare --user --map-root-user --net --mount` neu und braucht dadurch **kein root und kein Docker**. Die Hilfsdienste (DNS-Server, DNS-Weiterleitung, Upload-Last) sind kleine Python-Module in `rootping.lab`, gebaut auf `dnspython`. Unter Linux und in CI läuft es direkt, unter Windows in WSL2 oder mit demselben Code in einem Docker-Container (`lab/Dockerfile`, für alle ohne Linux-Kenntnisse).

Damit jeder das Labor auch **ohne Linux, WSL oder Docker** ausprobieren kann, gibt es zusätzlich `rootping lab demo`: dieselben Szenarien, das Netz aber simuliert (`lab/sim.py`), Erkennung und Regeln echt. Für die Auswertung zählen nur echte Läufe.

## Betrachtete Alternativen

- **Docker Compose mit einem Container pro Knoten (bisheriger Plan):** braucht Docker auch unter Linux und in WSL, Images für jeden Knoten und Compose-Netze. Stattdessen bleibt Docker ein optionaler Weg: **ein** Container, in dem das Namespace-Labor unverändert läuft.
- **clumsy / WinDivert unter Windows:** braucht Adminrechte, stört den echten Netzverkehr des Rechners und kennt keine Knoten: Router-, Provider- und DNS-Fehler lassen sich nicht sauber trennen, ein DNS-Ausfall gar nicht. Nicht reproduzierbar in CI.
- **Labor nur in GitHub Actions:** wäre der Ausweg gewesen. Bleibt als Nachweis erhalten (Workflow `labor.yml`), aber Laborläufe sind auch lokal möglich.
- **dnsmasq als DNS-Server:** müsste mit `sudo apt install` nachinstalliert werden. Ein DNS-Server mit `dnspython` sind rund hundert Zeilen, ohne Installation.

## Konsequenzen

- Unter Linux und WSL nichts zu installieren außer RootPing selbst; keine Adminrechte, keine Images. Unter Windows ohne WSL: Demo sofort, echte Störungen mit Docker Desktop.
- Das echte Netz des Rechners bleibt unberührt: Alles läuft in leeren Namespaces, die mit dem Prozess verschwinden, auch nach einem Absturz.
- Im Labor misst RootPing mit dem **Linux-Ping** (`icmplib`), nicht mit dem Windows-Ping. Ausgewertet werden Erkennung und Diagnose; die sind auf beiden Systemen derselbe Code. Der Windows-Ping ist schon im Alltag getestet.
- Ubuntu ab 24.04 erlaubt Benutzer-Namespaces ohne root nur mit einer Einstellung (`kernel.apparmor_restrict_unprivileged_userns`); WSL2 braucht sie nicht. Steht in der Fehlersuche von [labor.md](../labor.md).
- Die Störungen sitzen auf je einer Richtung eines Abschnitts (Antwortweg). Das reicht für Verlust, Verzögerung und Schwankung, ist aber eine bewusste Vereinfachung ([labor.md](../labor.md#grenzen)).
