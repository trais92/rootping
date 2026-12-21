"""Startet Messdienst und Weboberfläche zusammen in einem Prozess (``rootping start``).

Gedacht für den Doppelklick auf ``rootping.exe`` und zum Vorführen: ein
Fenster, ein Befehl, der Browser öffnet sich von selbst. Die Bausteine sind
dieselben wie bei ``rootping run`` und ``rootping web``; hier werden sie nur
gemeinsam gestartet:

- Die Weboberfläche läuft in einem Hintergrund-Thread (``ThreadingHTTPServer``).
- Der Messdienst läuft im Haupt-Thread (``asyncio``), damit Strg+C ihn sauber beendet.

Zwei Messdienste dürfen nicht in dieselbe Datenbank schreiben (doppelte Runden).
Darum prüft :func:`measurement_running` vorher, ob es schon frische Messungen
gibt. Ist das der Fall, zeigt ``start`` nur die Oberfläche an.
"""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

from rootping.config import Settings
from rootping.storage import MigrationError, Storage
from rootping.web.server import WebApp, make_server

log = logging.getLogger(__name__)

PORT_ATTEMPTS = 10
"""So viele Ports ab ``[web] port`` werden probiert, falls der erste belegt ist."""


def fresh_limit(settings: Settings) -> timedelta:
    """Gibt zurück, wie alt die neueste Messung höchstens sein darf, um als „läuft“ zu gelten.

    Zwei Takte der langsamsten aktivierten Messung, mindestens 30 Sekunden.
    So zählt ein laufender Messdienst sicher als aktiv, ein beendeter nach
    kurzer Zeit nicht mehr.

    Args:
        settings: Geprüfte Konfiguration.
    """
    probes = settings.probes
    intervals = [
        getattr(probes, name).interval
        for name in type(probes).model_fields
        if getattr(probes, name).enabled
    ]
    return timedelta(seconds=max([30.0, *(2 * i for i in intervals)]))


def measurement_running(database: Path, now: datetime, limit: timedelta) -> bool:
    """Prüft, ob ein anderer Messdienst gerade in die Datenbank schreibt.

    Args:
        database: Pfad der Datenbank.
        now: Aktuelle Zeit (UTC).
        limit: Höchstalter der neuesten Messung (siehe :func:`fresh_limit`).

    Returns:
        ``True``, wenn die neueste Messung jünger als ``limit`` ist.
    """
    if not database.is_file():
        return False
    try:
        with Storage.open(database, read_only=True) as storage:
            latest = storage.latest_measurement_ts()
    except MigrationError:
        # Ältere oder neuere Datenbank: dann nicht selbst messen, nur anzeigen.
        log.warning("Datenbank %s hat einen anderen Stand, Messung wird nicht gestartet", database)
        return True
    return latest is not None and now - latest < limit


def start_web(
    settings: Settings, make: Callable[[WebApp], ThreadingHTTPServer] = make_server
) -> ThreadingHTTPServer:
    """Erzeugt den Webserver; ist der Port belegt, wird der nächste freie genommen.

    Args:
        settings: Geprüfte Konfiguration (``[web] host`` und ``port``).
        make: Fabrik für den Server (in Tests austauschbar).

    Returns:
        Der noch nicht laufende Server. Der tatsächliche Port steht in ``server_address``.

    Raises:
        OSError: Wenn keiner der :data:`PORT_ATTEMPTS` Ports frei ist.
    """
    first = settings.web.port
    error: OSError | None = None
    for port in range(first, first + PORT_ATTEMPTS):
        web = settings.web.model_copy(update={"port": port})
        try:
            return make(WebApp(settings.model_copy(update={"web": web})))
        except OSError as err:
            log.info("Port %s belegt (%s), versuche den nächsten", port, err.strerror)
            error = err
    assert error is not None
    raise error


def web_url(server: ThreadingHTTPServer) -> str:
    """Gibt die Adresse zurück, unter der die Oberfläche im Browser erreichbar ist."""
    host, port = server.server_address[:2]
    shown = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    return f"http://{shown}:{port}/"
