"""Tests der KI-Agent-Schnittstellen der Weboberfläche und der Schlüsseldatei.

Die Oberfläche ist sonst nur lesend; hier geht es um die zwei ``POST``-Wege
(Anbieter/Schlüssel speichern, Störung diagnostizieren) und ihren Schutz.
"""

import json
import os
import shutil
from http import HTTPStatus
from pathlib import Path

import pytest

from rootping.agent import keystore, providers
from rootping.config import Settings
from rootping.storage import Storage
from rootping.web.server import WebApp
from tests.test_agent import ScriptedClient, answer_message, good_answer, provider_db  # noqa: F401

HOST = "127.0.0.1:8765"
JSON_HEADERS = {"content-type": "application/json", "x-rootping": "1"}


@pytest.fixture(autouse=True)
def no_real_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    for preset in keystore.PRESETS.values():
        if preset.api_key_env:
            monkeypatch.delenv(preset.api_key_env, raising=False)


def make_app(database: Path, keys: Path) -> WebApp:
    app = WebApp(Settings(database=database))
    app._keystore_path = keys
    return app


def post(app: WebApp, target: str, body: object, headers: dict[str, str] | None = None):
    return app.handle("POST", target, HOST, json.dumps(body).encode(), headers or JSON_HEADERS)


def test_post_needs_the_rootping_header(tmp_path: Path) -> None:
    app = make_app(tmp_path / "x.db", tmp_path / "keys.json")
    response = post(
        app, "/api/agent", {"provider": "mistral"}, {"content-type": "application/json"}
    )
    assert response.status == HTTPStatus.FORBIDDEN
    response = post(app, "/api/agent", {"provider": "mistral"}, {"x-rootping": "1"})
    assert response.status == HTTPStatus.UNSUPPORTED_MEDIA_TYPE
    assert not (tmp_path / "keys.json").exists()


def test_other_post_routes_are_unknown(tmp_path: Path) -> None:
    app = make_app(tmp_path / "x.db", tmp_path / "keys.json")
    assert post(app, "/api/overview", {}).status == HTTPStatus.NOT_FOUND


def test_save_provider_and_key_never_returns_the_key(tmp_path: Path) -> None:
    keys = tmp_path / "keys.json"
    app = make_app(tmp_path / "x.db", keys)
    response = post(app, "/api/agent", {"provider": "mistral", "api_key": "abcd-1234-SECRET"})
    assert response.status == HTTPStatus.OK
    assert b"SECRET" not in response.body
    state = json.loads(response.body)
    assert state["provider"] == "mistral"
    mistral = next(p for p in state["providers"] if p["name"] == "mistral")
    assert mistral["has_key"]
    assert mistral["key_hint"] == "…CRET"
    assert os.environ["MISTRAL_API_KEY"] == "abcd-1234-SECRET"
    assert keystore.load(keys) == {
        "provider": "mistral",
        "keys": {"MISTRAL_API_KEY": "abcd-1234-SECRET"},
    }
    # GET zeigt denselben Stand, ebenfalls ohne Schlüssel
    got = app.handle("GET", "/api/agent", HOST)
    assert got.status == HTTPStatus.OK
    assert b"SECRET" not in got.body


def test_bad_provider_or_key_is_refused(tmp_path: Path) -> None:
    app = make_app(tmp_path / "x.db", tmp_path / "keys.json")
    assert post(app, "/api/agent", {"provider": "nope"}).status == HTTPStatus.BAD_REQUEST
    assert (
        post(app, "/api/agent", {"provider": "gemini", "api_key": "a b"}).status
        == HTTPStatus.BAD_REQUEST
    )


def test_apply_loads_keys_and_provider(tmp_path: Path) -> None:
    keys = tmp_path / "keys.json"
    keystore.save("groq", "gsk_test_1234", keys)
    os.environ.pop("GROQ_API_KEY")
    agent = keystore.apply(Settings().agent, keys)
    assert agent.provider == "groq"
    assert os.environ["GROQ_API_KEY"] == "gsk_test_1234"


def test_environment_variable_wins_over_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keys = tmp_path / "keys.json"
    keystore.save("gemini", "from-file-123", keys)
    monkeypatch.setenv("GEMINI_API_KEY", "from-env-456")
    keystore.apply(Settings().agent, keys)
    assert os.environ["GEMINI_API_KEY"] == "from-env-456"


def test_broken_key_file_is_ignored(tmp_path: Path) -> None:
    keys = tmp_path / "keys.json"
    keys.write_text("{kaputt", encoding="utf-8")
    assert keystore.load(keys) == {"provider": None, "keys": {}}


def test_run_agent_without_key_explains_what_is_missing(tmp_path: Path, provider_db: Path) -> None:  # noqa: F811
    db = tmp_path / "run.db"
    shutil.copy(provider_db, db)
    app = make_app(db, tmp_path / "keys.json")
    response = post(app, "/api/incidents/1/agent", {"live": False})
    assert response.status == HTTPStatus.BAD_REQUEST
    assert "DEEPSEEK_API_KEY" in json.loads(response.body)["error"]


def test_run_agent_saves_a_diagnosis(
    tmp_path: Path,
    provider_db: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = tmp_path / "run.db"
    shutil.copy(provider_db, db)
    client = ScriptedClient(answer_message(good_answer()))
    monkeypatch.setattr(providers, "create_provider", lambda settings: client)
    app = make_app(db, tmp_path / "keys.json")
    response = post(app, "/api/incidents/1/agent", {"live": False})
    assert response.status == HTTPStatus.OK, response.body
    with Storage.open(db, read_only=True) as storage:
        assert [d.source for d in storage.diagnoses(1)][-1] == "agent"


def test_run_agent_bad_incident_number(tmp_path: Path) -> None:
    app = make_app(tmp_path / "x.db", tmp_path / "keys.json")
    assert post(app, "/api/incidents/abc/agent", {}).status == HTTPStatus.BAD_REQUEST
