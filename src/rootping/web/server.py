"""Kleiner HTTP-Server für die Weboberfläche (ADR-015, ``docs/weboberflaeche.md``).

Aufbau:

- :class:`WebApp` beantwortet eine Anfrage (Pfad rein, :class:`Response` raus),
  ganz ohne Netzwerk. So lassen sich alle Seiten und Schnittstellen direkt
  testen.
- :func:`serve` hängt ``WebApp`` an einen ``ThreadingHTTPServer`` aus der
  Standardbibliothek. Mehr braucht ein Werkzeug für einen einzelnen Rechner nicht.

Die Oberfläche selbst ist eine statische Seite (``static/``), die ihre Daten
als JSON von ``/api/...`` holt. Jede API-Anfrage öffnet die Datenbank **nur
lesend** und ruft ausschließlich Werkzeuge aus :mod:`rootping.tools` auf.

Sicherheit: Standardmäßig nur auf ``127.0.0.1``. Der ``Host``-Kopf wird
geprüft (Schutz gegen DNS-Rebinding: eine fremde Webseite könnte sonst über
einen eigenen Namen auf ``127.0.0.1`` zeigen und die Messdaten lesen). Nur
``GET`` und ``HEAD``; eine strenge Content-Security-Policy erlaubt nur eigene
Skripte.

Ausnahme vom reinen Lesen sind zwei ``POST``-Schnittstellen für den KI-Agenten
(``docs/weboberflaeche.md``, Abschnitt „KI-Agent“): Anbieter und Schlüssel
speichern (``/api/agent``) und eine Störung diagnostizieren lassen
(``/api/incidents/<id>/agent``). Sie verlangen den Kopf ``X-RootPing: 1`` und
JSON. Eine fremde Webseite kann beides nicht ohne CORS-Vorabfrage senden, und
die beantwortet der Server nicht.
"""

import json
import logging
import os
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Any, override
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ConfigDict, Field

from rootping import __version__, tools
from rootping.analysis.report import parse_since
from rootping.storage import MigrationError, Storage
from rootping.timeutil import from_iso, utc_now

log = logging.getLogger(__name__)

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})
"""Namen, unter denen der Server auf dem eigenen Rechner immer erreichbar ist."""

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
}
"""Erlaubte statische Dateitypen. Andere Dateien liefert der Server nicht aus."""

SECURITY_HEADERS = {
    # Nur eigene Skripte und Stile; uPlot setzt Stile per JavaScript (daher 'unsafe-inline'
    # nur für Stile). Keine fremden Quellen, kein Einbetten in fremde Seiten.
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
"""Kopfzeilen, die jede Antwort bekommt."""


class WebSettings(BaseModel):
    """Abschnitt ``[web]`` der Konfiguration.

    Attributes:
        host: Adresse, an die der Server bindet. ``127.0.0.1`` = nur dieser
            Rechner. ``0.0.0.0`` macht die Messdaten im ganzen Netz lesbar
            und schaltet die Prüfung des ``Host``-Kopfs ab; nur bewusst nutzen.
        port: TCP-Port.
        refresh_seconds: So oft lädt die Oberfläche neue Daten (0 = nie automatisch).
        max_points: Höchstzahl Punkte pro Linie im Verlauf. Mehr ist genauer, aber langsamer.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)
    refresh_seconds: int = Field(default=10, ge=0, le=3600)
    max_points: int = Field(default=600, ge=50, le=5000)


@dataclass(frozen=True)
class Response:
    """Antwort auf eine Anfrage.

    Attributes:
        status: HTTP-Status.
        body: Inhalt.
        content_type: MIME-Typ.
        headers: Zusätzliche Kopfzeilen.
    """

    status: HTTPStatus
    body: bytes
    content_type: str = "application/json; charset=utf-8"
    headers: dict[str, str] = field(default_factory=dict[str, str])


class ApiError(Exception):
    """Fehler mit HTTP-Status und Meldung für Menschen."""

    def __init__(self, status: HTTPStatus, message: str) -> None:
        """Merkt sich Status und Meldung.

        Args:
            status: HTTP-Status der Antwort.
            message: Meldung, die die Oberfläche anzeigt.
        """
        super().__init__(message)
        self.status = status
        self.message = message


def _json(data: Any, status: HTTPStatus = HTTPStatus.OK) -> Response:
    """Baut eine JSON-Antwort; Pydantic-Modelle werden mit ``model_dump`` umgewandelt."""

    def plain(value: Any) -> Any:
        if isinstance(value, BaseModel):
            return value.model_dump(mode="json")
        if isinstance(value, list):
            return [plain(v) for v in value]  # pyright: ignore[reportUnknownVariableType]
        return value

    body = json.dumps(plain(data), ensure_ascii=False).encode("utf-8")
    return Response(status, body, headers={"Cache-Control": "no-store"})


class Query:
    """Liest und prüft Parameter aus der URL (``?limit=50&probe=dns_lookup``)."""

    def __init__(self, raw: str) -> None:
        """Zerlegt den Query-String.

        Args:
            raw: Teil der URL nach dem ``?``.
        """
        self._values = {k: v[-1] for k, v in parse_qs(raw, keep_blank_values=True).items()}

    def text(self, name: str) -> str | None:
        """Gibt einen Parameter als Text zurück oder ``None``, wenn er fehlt oder leer ist."""
        value = self._values.get(name, "").strip()
        return value or None

    def integer(self, name: str, default: int) -> int:
        """Gibt einen ganzzahligen Parameter zurück.

        Raises:
            ApiError: Wenn der Wert keine ganze Zahl ist.
        """
        value = self.text(name)
        if value is None:
            return default
        try:
            return int(value)
        except ValueError as err:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"{name} muss eine ganze Zahl sein.") from err

    def flag(self, name: str) -> bool:
        """Gibt ``True`` zurück für ``1``, ``true``, ``ja`` oder ``yes``."""
        return (self.text(name) or "").lower() in {"1", "true", "ja", "yes"}

    def window(self, now: datetime, earliest: datetime | None) -> tuple[datetime, datetime]:
        """Liest ein Zeitfenster: ``start``/``end`` (ISO 8601) oder ``since`` (``24h``, ``all``).

        Ohne Angabe gelten die letzten 24 Stunden. ``since=all`` beginnt bei der
        ältesten Messung.

        Raises:
            ApiError: Bei unverständlichen Angaben.
        """
        try:
            end = self._time("end") or now
            start = self._time("start")
            if start is None:
                since = parse_since(self.text("since") or "24h", end)
                start = since if since is not None else (earliest or end - timedelta(hours=1))
        except ValueError as err:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(err)) from err
        if start >= end:
            start = end - timedelta(minutes=1)
        return start, end

    def _time(self, name: str) -> datetime | None:
        """Liest einen ISO-8601-Zeitpunkt; ohne Zeitzone gilt UTC nicht, sondern Fehler."""
        value = self.text(name)
        if value is None:
            return None
        # Ein unkodiertes "+" der Zeitzone kommt in URLs als Leerzeichen an.
        ts = datetime.fromisoformat(value.replace(" ", "+").replace("Z", "+00:00"))
        if ts.tzinfo is None:
            raise ValueError(f"{name} braucht eine Zeitzone, z. B. 2026-12-01T10:00:00Z.")
        return from_iso(ts.isoformat())


Handler = Callable[[Storage, "Query", datetime], Response]
"""Beantwortet eine API-Route: Datenbank, URL-Parameter und „jetzt“ rein, Antwort raus."""


class WebApp:
    """Beantwortet Anfragen der Weboberfläche, unabhängig vom HTTP-Server.

    Args:
        settings: Gesamte Konfiguration (Datenbankpfad, Schwellen, ``[web]``).
        clock: Liefert „jetzt“ (in Tests fest).
    """

    def __init__(self, settings: Any, clock: Callable[[], datetime] = utc_now) -> None:
        """Merkt sich Konfiguration und Uhr und legt die Routen fest."""
        self._settings = settings
        self._clock = clock
        self._keystore_path: Any = None  # Tests setzen eine eigene Datei
        self._routes: dict[str, Handler] = {
            "overview": self._overview,
            "series": self._series,
            "measurements": self._measurements,
            "incidents": self._incidents,
            "contexts": self._contexts,
            "events": self._events,
            "compare": self._compare,
            "stats": self._stats,
            "heatmap": self._heatmap,
        }

    @property
    def web(self) -> WebSettings:
        """Der Abschnitt ``[web]`` der Konfiguration."""
        return self._settings.web

    def allowed_host(self, host_header: str | None) -> bool:
        """Prüft den ``Host``-Kopf gegen die Namen dieses Rechners (Schutz gegen DNS-Rebinding).

        Args:
            host_header: Wert des Kopfs, z. B. ``127.0.0.1:8765``.

        Returns:
            ``True``, wenn die Anfrage beantwortet werden darf.
        """
        if self.web.host in {"0.0.0.0", "::"}:
            return True
        if not host_header:
            return False
        name = host_header.strip().lower()
        # Port abschneiden; IPv6 steht in Klammern: [::1]:8765
        name = name[: name.find("]") + 1] if name.startswith("[") else name.rsplit(":", 1)[0]
        return name in LOCAL_HOSTS or name == self.web.host.lower()

    def handle(
        self,
        method: str,
        target: str,
        host_header: str | None = None,
        body: bytes = b"",
        headers: dict[str, str] | None = None,
    ) -> Response:
        """Beantwortet eine Anfrage.

        Args:
            method: HTTP-Methode.
            target: Pfad samt Query, z. B. ``/api/incidents?limit=10``.
            host_header: Wert des ``Host``-Kopfs.
            body: Inhalt (nur bei ``POST``).
            headers: Weitere Köpfe (Kleinbuchstaben), nur für ``POST`` geprüft.

        Returns:
            Die fertige Antwort (nie eine Ausnahme).
        """
        try:
            if method not in {"GET", "HEAD", "POST"}:
                raise ApiError(HTTPStatus.METHOD_NOT_ALLOWED, "Methode nicht erlaubt.")
            if not self.allowed_host(host_header):
                raise ApiError(HTTPStatus.FORBIDDEN, "Unbekannter Host.")
            url = urlsplit(target)
            path = url.path
            if method == "POST":
                return self._post(path, body, headers or {})
            if path in {"/", "/index.html"}:
                return self._static("index.html")
            if path.startswith("/static/"):
                return self._static(path.removeprefix("/static/"))
            if path.startswith("/api/"):
                return self._api(path.removeprefix("/api/"), Query(url.query))
            raise ApiError(HTTPStatus.NOT_FOUND, "Nicht gefunden.")
        except ApiError as err:
            return _json({"error": err.message}, err.status)
        except Exception:
            log.exception("Fehler bei %s %s", method, target)
            return _json(
                {"error": "Interner Fehler, Details im Log."}, HTTPStatus.INTERNAL_SERVER_ERROR
            )

    # --- Statische Dateien --------------------------------------------------------

    def _static(self, name: str) -> Response:
        """Liefert eine Datei aus ``web/static`` (nur bekannte Typen, kein Ordnerwechsel)."""
        parts = name.split("/")
        suffix = "." + name.rsplit(".", 1)[-1] if "." in name else ""
        if any(p in {"", ".", ".."} or "\\" in p for p in parts) or suffix not in CONTENT_TYPES:
            raise ApiError(HTTPStatus.NOT_FOUND, "Nicht gefunden.")
        entry = resources.files("rootping.web").joinpath("static", *parts)
        if not entry.is_file():
            raise ApiError(HTTPStatus.NOT_FOUND, "Nicht gefunden.")
        return Response(HTTPStatus.OK, entry.read_bytes(), CONTENT_TYPES[suffix])

    # --- API ----------------------------------------------------------------------

    def _api(self, route: str, query: Query) -> Response:
        """Verteilt eine API-Anfrage; öffnet dafür die Datenbank nur lesend."""
        now = self._clock()
        if route == "settings":
            return self._settings_view()
        if route == "agent":
            return _json(self._agent_view())
        name, _, rest = route.partition("/")
        handler: Handler
        if name == "incidents" and rest:
            handler = partial(self._incident, rest)
        elif name in self._routes and not rest:
            handler = self._routes[name]
        else:
            raise ApiError(HTTPStatus.NOT_FOUND, "Unbekannte Schnittstelle.")

        path = self._settings.database_path()
        if not path.is_file():
            raise ApiError(
                HTTPStatus.SERVICE_UNAVAILABLE,
                f"Noch keine Datenbank unter {path}. Erst 'rootping run' starten.",
            )
        try:
            with Storage.open(path, read_only=True) as storage:
                return handler(storage, query, now)
        except ValueError as err:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(err)) from err
        except MigrationError as err:
            raise ApiError(HTTPStatus.SERVICE_UNAVAILABLE, str(err)) from err
        except sqlite3.OperationalError as err:
            log.warning("Datenbank nicht lesbar: %s", err)
            raise ApiError(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "Die Datenbank ist nicht lesbar oder hat ein älteres Schema. "
                "Einmal 'rootping run' mit dieser Version starten.",
            ) from err

    def _overview(self, storage: Storage, query: Query, now: datetime) -> Response:
        """``/api/overview``: Gerät, aktueller Stand je Messreihe, letzte Störungen."""
        minutes = query.integer("lookback", 60)
        return _json(
            tools.get_overview(storage, self._settings.thresholds, now, lookback_minutes=minutes)
        )

    def _series(self, storage: Storage, query: Query, now: datetime) -> Response:
        """``/api/series``: verdichteter Verlauf für die Diagramme."""
        start, end = query.window(now, storage.earliest_measurement_ts())
        points = query.integer("points", self.web.max_points)
        return _json(
            tools.get_series(storage, self._settings.thresholds, start, end, max_points=points)
        )

    def _measurements(self, storage: Storage, query: Query, now: datetime) -> Response:
        """``/api/measurements``: einzelne Runden mit Bewertung, zum Blättern."""
        start, end = query.window(now, storage.earliest_measurement_ts())
        return _json(
            tools.get_measurements(
                storage,
                self._settings.thresholds,
                start,
                end,
                probe=query.text("probe"),
                target=query.text("target"),
                only_anomalous=query.flag("anomalous"),
                limit=query.integer("limit", 100),
                offset=query.integer("offset", 0),
            )
        )

    def _incidents(self, storage: Storage, query: Query, now: datetime) -> Response:
        """``/api/incidents``: Störungen mit Diagnosen, neueste zuerst."""
        return _json(
            tools.list_incidents(
                storage, now, limit=query.integer("limit", 50), offset=query.integer("offset", 0)
            )
        )

    def _incident(self, raw_id: str, storage: Storage, query: Query, now: datetime) -> Response:
        """``/api/incidents/<id>``: eine Störung mit Diagnosen, Netz und Diagnose-Fenster."""
        del query  # bewusst ungenutzt
        if not raw_id.isdigit():
            raise ApiError(HTTPStatus.NOT_FOUND, "Unbekannte Störung.")
        rules = self._settings.rules
        detail = tools.get_incident(
            storage,
            int(raw_id),
            now,
            window_before_s=rules.window_before_seconds,
            window_after_s=rules.window_after_seconds,
        )
        if detail is None:
            raise ApiError(HTTPStatus.NOT_FOUND, f"Störung #{raw_id} gibt es nicht.")
        return _json(detail)

    def _contexts(self, storage: Storage, query: Query, now: datetime) -> Response:
        """``/api/contexts``: alle Geräte und Netze, in denen gemessen wurde."""
        del query, now  # bewusst ungenutzt
        return _json(tools.list_network_contexts(storage))

    def _events(self, storage: Storage, query: Query, now: datetime) -> Response:
        """``/api/events``: Messlücken, Netzwechsel, Start und Stopp im Zeitfenster."""
        start, end = query.window(now, storage.earliest_measurement_ts())
        return _json(tools.get_events(storage, start, end))

    def _compare(self, storage: Storage, query: Query, now: datetime) -> Response:
        """``/api/compare``: Regeln gegen KI (Schichten, Übereinstimmung)."""
        del now  # bewusst ungenutzt
        return _json(tools.compare_diagnoses(storage, recent=query.integer("recent", 50)))

    def _stats(self, storage: Storage, query: Query, now: datetime) -> Response:
        """``/api/stats``: Kennzahlen je Messreihe (Perzentile, Spitzen, Verlust)."""
        start, end = query.window(now, storage.earliest_measurement_ts())
        return _json(tools.get_stream_stats(storage, self._settings.thresholds, start, end))

    def _heatmap(self, storage: Storage, query: Query, now: datetime) -> Response:
        """``/api/heatmap``: auffällige Runden nach Wochentag und Stunde (``probes=a,b``)."""
        start, end = query.window(now, storage.earliest_measurement_ts())
        raw = query.text("probes")
        probes = [p for p in (raw or "").split(",") if p] or [
            "ping_gateway",
            "ping_internet",
            "dns_lookup",
        ]
        return _json(
            tools.get_heatmap(storage, self._settings.thresholds, start, end, probes=probes)
        )

    def _settings_view(self) -> Response:
        """``/api/settings``: Schwellen und Einstellungen, die die Bewertung bestimmen."""
        s = self._settings
        return _json(
            {
                "version": __version__,
                "database": str(s.database_path()),
                "thresholds": s.thresholds.model_dump(mode="json"),
                "incidents": s.incidents.model_dump(mode="json"),
                "rules": s.rules.model_dump(mode="json"),
                "probes": s.probes.model_dump(mode="json"),
                "web": s.web.model_dump(mode="json"),
            }
        )

    # --- KI-Agent: die einzigen schreibenden Schnittstellen -------------------------

    def _agent_view(self) -> dict[str, Any]:
        """Anbieter zur Auswahl und ob ein Schlüssel hinterlegt ist (nie der Schlüssel selbst)."""
        from rootping.agent import keystore  # erst hier: die Seiten ohne Agent brauchen ihn nicht

        return keystore.describe(self._settings.agent)

    def _post(self, path: str, body: bytes, headers: dict[str, str]) -> Response:
        """Beantwortet ``POST``: nur mit ``X-RootPing: 1`` und JSON (Schutz gegen fremde Seiten)."""
        if headers.get("x-rootping") != "1":
            raise ApiError(HTTPStatus.FORBIDDEN, "Kopf X-RootPing fehlt.")
        if not headers.get("content-type", "").startswith("application/json"):
            raise ApiError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Nur JSON.")
        if len(body) > MAX_POST_BYTES:
            raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Zu groß.")
        try:
            data = json.loads(body or b"{}")
        except ValueError as err:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Ungültiges JSON.") from err
        if not isinstance(data, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "Erwartet ein JSON-Objekt.")
        if path == "/api/agent":
            return self._save_agent(data)
        parts = path.split("/")
        if len(parts) == 5 and parts[:3] == ["", "api", "incidents"] and parts[4] == "agent":
            return self._run_agent(parts[3], data)
        raise ApiError(HTTPStatus.NOT_FOUND, "Unbekannte Schnittstelle.")

    def _save_agent(self, data: dict[str, Any]) -> Response:
        """``POST /api/agent``: Anbieter wählen und optional den Schlüssel speichern."""
        from rootping.agent import keystore

        provider = data.get("provider")
        key = data.get("api_key")
        if not isinstance(provider, str) or (key is not None and not isinstance(key, str)):
            raise ApiError(HTTPStatus.BAD_REQUEST, "provider (Text) und api_key (Text) erwartet.")
        try:
            keystore.save(provider, key, self._keystore_path)
        except ValueError as err:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(err)) from err
        agent = self._settings.agent.model_copy(
            update={"provider": provider, "model": "", "base_url": "", "api_key_env": ""}
        )
        self._settings = self._settings.model_copy(update={"agent": agent})
        return _json(self._agent_view())

    def _run_agent(self, raw_id: str, data: dict[str, Any]) -> Response:
        """``POST /api/incidents/<id>/agent``: den Agenten diagnostizieren lassen (dauert).

        Läuft im Thread der Anfrage; ein zweiter Auftrag gleichzeitig wird
        abgelehnt, damit kein Gratis-Kontingent doppelt verbraucht wird.
        """
        from rootping.agent import providers
        from rootping.agent.loop import AgentError
        from rootping.agent.runs import diagnose_and_save
        from rootping.service import build_probes

        try:
            incident_id = int(raw_id)
        except ValueError as err:
            raise ApiError(HTTPStatus.BAD_REQUEST, "Störungsnummer ungültig.") from err
        path = self._settings.database_path()
        if not path.is_file():
            raise ApiError(HTTPStatus.SERVICE_UNAVAILABLE, "Noch keine Datenbank.")
        if not _AGENT_LOCK.acquire(blocking=False):
            raise ApiError(HTTPStatus.CONFLICT, "Der Agent arbeitet gerade schon an einer Störung.")
        try:
            agent = providers.select(self._settings.agent, None)
            settings = self._settings.model_copy(update={"agent": agent})
            chosen = providers.create_provider(agent)
            probes = build_probes(settings) if data.get("live", True) else []
            diagnosis = diagnose_and_save(path, settings, incident_id, chosen, probes=probes)
        except providers.ProviderError as err:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(err)) from err
        except AgentError as err:
            raise ApiError(HTTPStatus.BAD_GATEWAY, str(err)) from err
        except Exception as err:
            log.exception("Agent-Diagnose der Störung %s gescheitert", incident_id)
            raise ApiError(HTTPStatus.BAD_GATEWAY, f"Agent gescheitert: {err}") from err
        finally:
            _AGENT_LOCK.release()
        return _json({"ok": True, "diagnosis_id": diagnosis.id, "model": agent.resolved_model()})


_AGENT_LOCK = threading.Lock()
"""Höchstens eine Agent-Diagnose zur Zeit (Gratis-Kontingente, Kosten)."""

MAX_POST_BYTES = 16_384
"""Obergrenze für den Inhalt eines ``POST``."""


class _Handler(BaseHTTPRequestHandler):
    """Verbindet ``http.server`` mit :class:`WebApp`."""

    app: WebApp
    server_version = f"RootPing/{__version__}"

    def _send(self, head_only: bool) -> None:
        """Beantwortet die aktuelle Anfrage über ``WebApp``."""
        body = b""
        if self.command == "POST":
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(min(length, MAX_POST_BYTES + 1))
        headers = {k.lower(): v for k, v in self.headers.items()}
        response = self.app.handle(self.command, self.path, self.headers.get("Host"), body, headers)
        self.send_response(response.status)
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(response.body)))
        for key, value in {**SECURITY_HEADERS, **response.headers}.items():
            self.send_header(key, value)
        self.end_headers()
        if not head_only:
            self.wfile.write(response.body)

    def do_GET(self) -> None:
        """Beantwortet GET."""
        self._send(head_only=False)

    def do_HEAD(self) -> None:
        """Beantwortet HEAD (ohne Inhalt)."""
        self._send(head_only=True)

    def do_POST(self) -> None:
        """Beantwortet POST (nur die Schnittstellen des KI-Agenten, siehe :meth:`WebApp._post`)."""
        self._send(head_only=False)

    @override
    def log_message(self, format: str, *args: Any) -> None:
        """Schreibt Zugriffe ins Log (Stufe DEBUG) statt auf stderr."""
        log.debug("%s %s", self.address_string(), format % args)


class _Server(ThreadingHTTPServer):
    """``ThreadingHTTPServer`` ohne ``SO_REUSEADDR`` unter Windows.

    Unter Windows erlaubt ``SO_REUSEADDR`` einem zweiten Prozess, sich an
    denselben Port zu binden; Anfragen landen dann beim falschen Server.
    Ohne die Option meldet der zweite Start „Port belegt“, und
    ``rootping start`` nimmt den nächsten freien Port.
    """

    allow_reuse_address = os.name != "nt"


def make_server(app: WebApp) -> ThreadingHTTPServer:
    """Erzeugt den HTTP-Server, gebunden an ``[web] host`` und ``port``.

    Jede Anfrage läuft in einem eigenen Thread mit eigener Datenbankverbindung;
    SQLite im WAL-Modus erlaubt das neben dem schreibenden Messdienst.

    Args:
        app: Die Anwendung.

    Returns:
        Der noch nicht laufende Server (``serve_forever()`` startet ihn).

    Raises:
        OSError: Wenn der Port schon belegt ist.
    """
    handler = type("Handler", (_Handler,), {"app": app})
    server = _Server((app.web.host, app.web.port), handler)
    server.daemon_threads = True
    return server
