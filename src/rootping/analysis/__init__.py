"""Auswertung der Messungen: Auffälligkeit, Störungen und Regel-Diagnose (Sprint 2).

Aufbau in vier Schritten, jeder in einem eigenen Modul (``docs/erkennung.md``):

1. ``anomaly``: Ist eine einzelne Messrunde auffällig? (Stufe 1, reine Funktion)
2. ``detector``: Wann beginnt und endet eine Störung? (Stufe 2, Zustandsmaschine)
3. ``rules``: Welche Schicht ist schuld? (Regel-Baseline, reine Funktion)
4. ``engine``: Liest neue Zeilen aus der Datenbank, verbindet 1–3 und
   speichert Störungen und Diagnosen.

Nur ``engine`` kennt die Datenbank. Die Schritte 1–3 sind ohne Datenbank und
ohne Netzwerk testbar. Gemeinsame Datentypen stehen in ``model``.

Dieses Paket importiert bewusst nichts automatisch, damit ``storage`` die
Datentypen aus ``model`` nutzen kann, ohne einen Import-Kreis zu erzeugen.
"""
