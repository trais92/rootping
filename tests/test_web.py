"""Tests der Weboberfläche: Antworten von ``WebApp`` ohne Netzwerk, dazu ein echter Server.

``WebApp.handle`` wird direkt aufgerufen; nur ein Test startet den
HTTP-Server auf 127.0.0.1, um Kopfzeilen und das Zusammenspiel zu prüfen.
"""

import json
import socket
import threading
import urllib.error
import urllib.request
from datetime import timedelta
from http import HTTPStatus
from pathlib import Path

import pytest

from rootping.config import Settings
from rootping.web.server import Response, WebApp, WebSettings, make_server
from tests.test_tools import END, T0, lab_db  # noqa: F401 - Fixture wird mitbenutzt

HOST = "127.0.0.1:8765"


def app_for(database: Path, **web: object) -> WebApp:
    """WebApp mit fester Uhr (Ende des simulierten Laufs)."""
    settings = Settings(database=database, web=WebSettings(**web))  # pyright: ignore[reportArgumentType]
    return WebApp(settings, clock=lambda: END)


def get(app: WebApp, target: str, host: str | None = HOST) -> Response:
    return app.handle("GET", target, host)


def body(response: Response) -> dict:
    return json.loads(response.body)


@pytest.fixture
def app(lab_db: Path) -> WebApp:  # noqa: F811 - Fixture aus test_tools
    return app_for(lab_db)


def test_index_and_static_files(app: WebApp) -> None:
    index = get(app, "/")
    assert index.status == HTTPStatus.OK
    assert index.content_type.startswith("text/html")
    assert b"js/app.js" in index.body
    script = get(app, "/static/js/app.js")
    assert script.status == HTTPStatus.OK
    assert script.content_type.startswith("text/javascript")
    assert get(app, "/static/vendor/uPlot.iife.min.js").status == HTTPStatus.OK


@pytest.mark.parametrize(
    "target",
    ["/static/../server.py", "/static/js/../../server.py", "/static/x.py", "/static/fehlt.js",
     "/static/js\\app.js", "/nirgends"],
)  # fmt: skip
def test_static_files_cannot_escape_the_folder(app: WebApp, target: str) -> None:
    assert get(app, target).status == HTTPStatus.NOT_FOUND


def test_only_reading_is_allowed(app: WebApp) -> None:
    assert app.handle("PUT", "/api/overview", HOST).status == HTTPStatus.METHOD_NOT_ALLOWED
    assert app.handle("POST", "/api/overview", HOST).status == HTTPStatus.FORBIDDEN
    assert app.handle("HEAD", "/api/overview", HOST).status == HTTPStatus.OK


@pytest.mark.parametrize("host", ["127.0.0.1:8765", "localhost:8765", "[::1]:8765", "LOCALHOST"])
def test_local_hosts_are_allowed(app: WebApp, host: str) -> None:
    assert get(app, "/api/overview", host).status == HTTPStatus.OK


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8765", None, ""])
def test_foreign_host_is_refused(app: WebApp, host: str | None) -> None:
    """Schutz gegen DNS-Rebinding: ein fremder Name auf 127.0.0.1 bekommt nichts."""
    assert get(app, "/api/overview", host).status == HTTPStatus.FORBIDDEN


def test_any_host_when_bound_to_all_interfaces(lab_db: Path) -> None:  # noqa: F811
    app = app_for(lab_db, host="0.0.0.0")
    assert get(app, "/api/overview", "rechner.lan:8765").status == HTTPStatus.OK


@pytest.mark.parametrize(
    "target",
    ["/api/overview", "/api/series?since=all", "/api/measurements?since=all&anomalous=1",
     "/api/incidents", "/api/incidents/1", "/api/contexts", "/api/events?since=all",
     "/api/compare", "/api/settings"],
)  # fmt: skip
def test_api_endpoints_answer_json(app: WebApp, target: str) -> None:
    response = get(app, target)
    assert response.status == HTTPStatus.OK, response.body
    assert response.content_type.startswith("application/json")
    assert response.headers["Cache-Control"] == "no-store"
    body(response)


def test_series_with_explicit_window(app: WebApp) -> None:
    start = T0.isoformat().replace("+00:00", "Z")
    end = (T0 + timedelta(minutes=5)).isoformat()
    data = body(get(app, f"/api/series?start={start}&end={end}"))
    assert data["bucket_seconds"] == 10
    assert data["series"]


def test_measurements_page_size(app: WebApp) -> None:
    data = body(get(app, "/api/measurements?since=all&limit=3&probe=ping_gateway"))
    assert len(data["items"]) == 3
    assert data["total"] > 3


@pytest.mark.parametrize(
    "target",
    ["/api/series?since=gestern", "/api/measurements?since=all&limit=abc",
     "/api/measurements?since=all&limit=0", "/api/series?start=2026-11-29T12:00:00"],
)  # fmt: skip
def test_bad_parameters_give_400(app: WebApp, target: str) -> None:
    response = get(app, target)
    assert response.status == HTTPStatus.BAD_REQUEST
    assert body(response)["error"]


def test_unknown_incident_and_route(app: WebApp) -> None:
    assert get(app, "/api/incidents/999").status == HTTPStatus.NOT_FOUND
    assert get(app, "/api/incidents/abc").status == HTTPStatus.NOT_FOUND
    assert get(app, "/api/unbekannt").status == HTTPStatus.NOT_FOUND


def test_missing_database_is_explained(tmp_path: Path) -> None:
    app = app_for(tmp_path / "fehlt.db")
    response = get(app, "/api/overview")
    assert response.status == HTTPStatus.SERVICE_UNAVAILABLE
    assert "rootping run" in body(response)["error"]
    assert not (tmp_path / "fehlt.db").exists()  # nur lesend: nichts angelegt
    assert get(app, "/api/settings").status == HTTPStatus.OK


def test_real_server_sends_security_headers(lab_db: Path) -> None:  # noqa: F811
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = make_server(app_for(lab_db, port=port))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/compare") as response:
            assert response.status == 200
            assert "default-src 'self'" in response.headers["Content-Security-Policy"]
            assert response.headers["X-Content-Type-Options"] == "nosniff"
            assert json.loads(response.read())["incidents_total"] == 1
        request = urllib.request.Request(f"http://127.0.0.1:{port}/api/compare", method="POST")
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(request)
        assert err.value.code == 403  # POST ohne X-RootPing
        err.value.close()
    finally:
        server.shutdown()
        server.server_close()


def test_stats_and_heatmap_routes(app: WebApp) -> None:
    stats = body(get(app, "/api/stats?since=all"))
    assert {s["probe"] for s in stats["streams"]} == {"ping_gateway", "ping_internet", "dns_lookup"}
    heat = body(get(app, "/api/heatmap?since=all&probes=dns_lookup"))
    assert heat["probes"] == ["dns_lookup"]
    assert len(heat["rounds"]) == 7
