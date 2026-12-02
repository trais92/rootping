"""Lese-Schicht: reine, nur lesende Werkzeuge über die Datenbank (ADR-014).

Weboberfläche, später Claude-Agent und MCP-Server greifen nur über dieses
Paket auf Messdaten zu, nie direkt auf ``rootping.storage``. Die Werkzeuge
stehen in :mod:`rootping.tools.read`, ihre festen Rückgabetypen in
:mod:`rootping.tools.models`. Beschreibung: ``docs/werkzeuge.md``.
"""

from rootping.tools.read import (
    compare_diagnoses,
    get_diagnoses,
    get_events,
    get_heatmap,
    get_incident,
    get_measurements,
    get_network_context,
    get_overview,
    get_rule_diagnosis,
    get_series,
    get_stream_stats,
    list_incidents,
    list_network_contexts,
)

__all__ = [
    "compare_diagnoses",
    "get_diagnoses",
    "get_events",
    "get_heatmap",
    "get_incident",
    "get_measurements",
    "get_network_context",
    "get_overview",
    "get_rule_diagnosis",
    "get_series",
    "get_stream_stats",
    "list_incidents",
    "list_network_contexts",
]
