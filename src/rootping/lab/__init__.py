"""Störungslabor: echte Netzwerkstörungen mit ``tc netem`` in Linux-Netzwerk-Namespaces.

Das Labor baut ein kleines Netz aus Namespaces nach (Client, Router, Provider,
zwei Ping-Ziele, ein DNS-Server), startet darin den echten Messdienst
``rootping run`` und stört gezielt einzelne Abschnitte. Jeder Lauf schreibt in
eine eigene Datenbank und hält in ``lab_runs`` fest, welches Szenario lief und
welche Ursache erwartet wird. Ablauf und Begründung: ``docs/labor.md`` und
ADR-016.

Module:

- ``topology``: Adressen, Namespaces, Verbindungen und ``tc``-Befehle.
- ``scenarios``: die 14 Szenarien aus ``docs/diagnose.md`` als Daten.
- ``runner``: ein Laborlauf von Anfang bis Ende, Einstieg in die Namespaces.
- ``summary``: kurze Vorschau, ob die Regeln die erwartete Ursache finden.
- ``dnsserver``, ``traffic``: kleine Hilfsdienste, die in den Namespaces laufen.

Läuft nur unter Linux (unter Windows in WSL2), ohne root und ohne Docker.
"""
