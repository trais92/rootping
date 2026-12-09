"""KI-Diagnose: ein Claude-Agent grenzt die Ursache einer Störung mit Werkzeugen ein (Sprint 5).

Module (Beschreibung: ``docs/agent.md``, Entscheidungen: ADR-008, ADR-014, ADR-017):

- :mod:`rootping.agent.settings`: Abschnitt ``[agent]`` der Konfiguration.
- :mod:`rootping.agent.toolbox`: welche Werkzeuge der Agent bekommt und wie sie laufen.
- :mod:`rootping.agent.prompt`: System-Prompt und erste Nachricht.
- :mod:`rootping.agent.answer`: Schema und Prüfung der Antwort.
- :mod:`rootping.agent.loop`: die Schleife über die Messages API.
- :mod:`rootping.agent.runs`: Diagnosen speichern, Budgets, Labor-Auswertung.

Das Paket importiert hier bewusst nichts, damit ``rootping.config`` die
Einstellungen laden kann, ohne das Anthropic-SDK zu laden.
"""
