"""Lokale Weboberfläche: ``rootping web`` (ADR-015, ``docs/weboberflaeche.md``).

``server.py`` beantwortet Anfragen und liefert die statische Seite aus
``static/`` aus; alle Daten kommen nur lesend aus :mod:`rootping.tools`.
"""
