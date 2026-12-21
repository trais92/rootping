"""Tests der OpenAI-kompatiblen Anbieter (Groq, Mistral, Gemini, OpenRouter, Ollama).

Statt echter HTTP-Anfragen antwortet ein :class:`FakeServer` mit vorbereiteten
Antworten im Format von Chat Completions und merkt sich jede Anfrage. Kein
Netz, kein Schlüssel, keine Kosten.
"""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from rootping import cli
from rootping.agent import providers
from rootping.agent.answer import output_schema
from rootping.agent.loop import LIMIT_NOTE, AgentError, diagnose
from rootping.agent.providers.openai_compat import (
    HttpResponse,
    OpenAICompatibleProvider,
    _usage,
    portable_schema,
    tool_definitions,
)
from rootping.agent.settings import PRESETS, AgentSettings
from rootping.agent.toolbox import Mode
from rootping.analysis.model import Layer
from rootping.config import Settings
from rootping.lab import runner, scenarios, sim
from rootping.storage import Storage
from tests.test_agent import first_incident, good_answer, window

cli_runner = CliRunner()


# --- Nachgebauter Dienst -----------------------------------------------------------


def completion(
    content: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    finish: str = "stop",
    prompt_tokens: int = 1200,
    cached: int = 0,
) -> HttpResponse:
    """Antwort von ``/chat/completions``."""
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    body = {
        "model": "served-model-1",
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": 300,
            "prompt_tokens_details": {"cached_tokens": cached},
        },
    }
    return HttpResponse(200, {}, json.dumps(body))


def call(name: str, arguments: dict[str, Any] | str, call_id: str = "call_1") -> dict[str, Any]:
    """Ein Werkzeugaufruf im Format von Chat Completions (Eingaben als JSON-Text)."""
    raw = arguments if isinstance(arguments, str) else json.dumps(arguments)
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": raw}}


def answer(layer: str = "provider", **changes: Any) -> HttpResponse:
    """Antwort mit der fertigen Diagnose."""
    return completion(json.dumps(good_answer(layer, **changes)))


class FakeServer:
    """Ersetzt die HTTP-Anfragen: gibt Antworten der Reihe nach zurück, merkt sich alles.

    Ein Eintrag kann auch eine Ausnahme sein; sie wird dann geworfen.
    """

    def __init__(self, *script: HttpResponse | Exception) -> None:
        self.script = list(script)
        self.requests: list[dict[str, Any]] = []
        self.headers: list[dict[str, str]] = []
        self.urls: list[str] = []
        self.sleeps: list[float] = []

    def post(self, url: str, data: bytes, headers: dict[str, str], timeout: float) -> HttpResponse:
        assert timeout > 0
        self.urls.append(url)
        self.headers.append(headers)
        self.requests.append(json.loads(data))
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    def provider(self, name: str = "groq", **agent: Any) -> OpenAICompatibleProvider:
        settings = AgentSettings(provider=name, **agent)  # type: ignore[arg-type]
        return OpenAICompatibleProvider(
            name, settings.preset, settings, transport=self.post, sleep=self.sleeps.append
        )


@pytest.fixture(autouse=True)
def keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Testschlüssel für alle Anbieter."""
    for preset in PRESETS.values():
        if preset.api_key_env:
            monkeypatch.setenv(preset.api_key_env, "test-key")


@pytest.fixture(scope="module")
def provider_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Laborlauf „provider_verlust“ (simuliert)."""
    scenario = scenarios.find(["provider_verlust"])[0]
    return sim.run_demo(scenario, tmp_path_factory.mktemp("prov"), runner.Phases(), seed=1)


@pytest.fixture
def reader(provider_db: Path) -> Iterator[Storage]:
    """Die Datenbank nur lesend."""
    with Storage.open(provider_db, read_only=True) as storage:
        yield storage


def settings_for(name: str = "groq", **agent: Any) -> Settings:
    """Konfiguration mit dem Anbieter ``name``."""
    return Settings(agent=AgentSettings(provider=name, **agent))  # type: ignore[arg-type]


# --- Übersetzung -------------------------------------------------------------------


def test_portable_schema_turns_type_lists_into_any_of() -> None:
    schema = {
        "type": "object",
        "properties": {
            "probe": {"type": ["string", "null"], "enum": ["a", "b", None], "description": "d"},
            "offset": {"type": "integer"},
        },
    }
    out = portable_schema(schema)
    probe = out["properties"]["probe"]
    assert probe == {
        "anyOf": [{"type": "string", "enum": ["a", "b"]}, {"type": "null"}],
        "description": "d",
    }
    assert out["properties"]["offset"] == {"type": "integer"}


def test_tool_definitions_use_function_format() -> None:
    tools = [{"name": "t", "description": "x", "strict": True, "input_schema": {"type": "object"}}]
    assert tool_definitions(tools) == [
        {"type": "function", "function": {"name": "t", "description": "x",
                                           "parameters": {"type": "object"}}}
    ]  # fmt: skip


def test_no_type_list_reaches_the_service(reader: Storage) -> None:
    server = FakeServer(answer())
    diagnose(server.provider(), reader, settings_for(), first_incident(reader),
             mode=Mode.EVALUATION)  # fmt: skip
    assert '"null"]' not in json.dumps(server.requests[0]["tools"])


# --- Schleife über Chat Completions ------------------------------------------------


def test_diagnosis_with_tool_call(reader: Storage) -> None:
    server = FakeServer(
        completion(tool_calls=[call("get_stream_stats", window())], finish="tool_calls"),
        answer(other_layers=["dns"]),
    )
    result = diagnose(server.provider(), reader, settings_for(), first_incident(reader),
                      mode=Mode.EVALUATION)  # fmt: skip
    d = result.diagnosis
    assert d.layer is Layer.PROVIDER
    assert d.other_layers == [Layer.DNS]
    assert d.model == "openai/gpt-oss-120b"
    assert d.cost_usd is None  # Gratis-Stufe: kein Preis hinterlegt
    assert d.tokens_in == 2400
    assert d.tokens_out == 600
    assert d.details["provider"] == "groq"
    assert d.details["served_model"] == "served-model-1"
    assert d.details["sdk"].startswith("chat-completions")

    first, second = server.requests
    assert server.urls[0] == "https://api.groq.com/openai/v1/chat/completions"
    assert server.headers[0]["Authorization"] == "Bearer test-key"
    assert first["model"] == "openai/gpt-oss-120b"
    assert first["reasoning_effort"] == "high"
    assert first["max_tokens"] == 2048  # Obergrenze von Groq
    # Groq erlaubt JSON-Modus nicht zusammen mit Werkzeugen: Schema nur im Prompt.
    assert "response_format" not in first
    assert first["messages"][0]["role"] == "system"
    assert "Answer schema" in first["messages"][0]["content"]
    assert "tool_choice" not in first
    assistant, tool = second["messages"][2:]
    assert assistant["tool_calls"][0]["id"] == "call_1"
    assert tool == {"role": "tool", "tool_call_id": "call_1", "content": tool["content"]}
    assert "streams" in json.loads(tool["content"])


def test_tool_calls_with_finish_reason_stop_still_run(reader: Storage) -> None:
    server = FakeServer(
        completion(tool_calls=[call("get_events", window())], finish="stop"), answer()
    )
    d = diagnose(server.provider(), reader, settings_for(), first_incident(reader),
                 mode=Mode.EVALUATION).diagnosis  # fmt: skip
    assert [c["name"] for c in d.details["tool_calls"]] == ["get_events"]


def test_invalid_tool_arguments_go_back_as_error(reader: Storage) -> None:
    server = FakeServer(
        completion(tool_calls=[call("get_events", "{kaputt")], finish="tool_calls"), answer()
    )
    diagnose(server.provider(), reader, settings_for(), first_incident(reader),
             mode=Mode.EVALUATION)  # fmt: skip
    tool = server.requests[1]["messages"][-1]
    assert tool["role"] == "tool"
    assert tool["content"].startswith("ERROR: Invalid tool input")


def test_tool_limit_sets_tool_choice_none(reader: Storage) -> None:
    server = FakeServer(
        completion(tool_calls=[call("get_events", window())], finish="tool_calls"), answer()
    )
    settings = settings_for(max_tool_calls=1)
    d = diagnose(server.provider(max_tool_calls=1), reader, settings, first_incident(reader),
                 mode=Mode.EVALUATION).diagnosis  # fmt: skip
    second = server.requests[1]
    assert second["tool_choice"] == "none"
    assert second["messages"][-1] == {"role": "user", "content": LIMIT_NOTE}
    assert d.details["tool_limit_reached"] is True


def test_answer_in_code_fence_and_cached_tokens(reader: Storage) -> None:
    fenced = "```json\n" + json.dumps(good_answer("dns")) + "\n```"
    server = FakeServer(completion(fenced, prompt_tokens=1000, cached=600))
    d = diagnose(server.provider(), reader, settings_for(), first_incident(reader),
                 mode=Mode.EVALUATION).diagnosis  # fmt: skip
    assert d.layer is Layer.DNS
    assert d.details["usage"] == {"input": 400, "cache_write": 0, "cache_read": 600,
                                  "output": 300}  # fmt: skip


@pytest.mark.parametrize(
    ("response_format", "expected"),
    [("json_object", {"type": "json_object"}), ("none", None)],
)
def test_response_format_setting(
    reader: Storage, response_format: str, expected: dict[str, str] | None
) -> None:
    server = FakeServer(answer())
    provider = server.provider("mistral", response_format=response_format)
    diagnose(provider, reader, settings_for(), first_incident(reader), mode=Mode.EVALUATION)
    assert server.requests[0].get("response_format") == expected


def test_json_mode_rejected_with_tools_falls_back(reader: Storage) -> None:
    refused = HttpResponse(
        400, {}, '{"error": {"message": "json mode cannot be combined with tool calling"}}'
    )
    server = FakeServer(
        refused,
        completion(tool_calls=[call("get_events", window())], finish="tool_calls"),
        answer(),
    )
    d = diagnose(server.provider("gemini"), reader, settings_for("gemini"),
                 first_incident(reader), mode=Mode.EVALUATION).diagnosis  # fmt: skip
    assert d.layer is Layer.PROVIDER
    assert server.requests[0]["response_format"]["json_schema"]["schema"] == output_schema()
    assert "response_format" not in server.requests[1]
    assert "response_format" not in server.requests[2]  # bleibt für das ganze Gespräch weg


def test_mistral_has_no_reasoning_effort(reader: Storage) -> None:
    server = FakeServer(answer())
    diagnose(server.provider("mistral"), reader, settings_for("mistral"),
             first_incident(reader), mode=Mode.EVALUATION)  # fmt: skip
    first = server.requests[0]
    assert server.urls[0] == "https://api.mistral.ai/v1/chat/completions"
    assert first["model"] == "mistral-small-latest"
    assert "reasoning_effort" not in first
    assert first["max_tokens"] == 16000


# --- Fehler und Limits -------------------------------------------------------------


def test_rate_limit_waits_and_retries(reader: Storage) -> None:
    limited = HttpResponse(429, {"retry-after": "7"}, '{"error": {"message": "slow down"}}')
    server = FakeServer(limited, HttpResponse(503, {}, ""), answer())
    diagnose(server.provider(), reader, settings_for(), first_incident(reader),
             mode=Mode.EVALUATION)  # fmt: skip
    assert server.sleeps == [7.0, 20.0]
    assert len(server.requests) == 3


def test_rate_limit_gives_up_after_retries(reader: Storage) -> None:
    limited = HttpResponse(429, {}, '{"error": {"message": "daily limit"}}')
    server = FakeServer(*[limited] * 5)
    with pytest.raises(AgentError, match="Limit der Gratis-Stufe"):
        diagnose(server.provider(), reader, settings_for(), first_incident(reader),
                 mode=Mode.EVALUATION)  # fmt: skip
    assert len(server.sleeps) == 4


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (HttpResponse(401, {}, '{"error": {"message": "bad key"}}'), "Schlüssel prüfen"),
        (HttpResponse(404, {}, '[{"error": "no model"}]'), "Modellname"),
        (HttpResponse(200, {}, "kein json"), "kein JSON"),
        (HttpResponse(200, {}, '{"choices": []}'), "Unerwartete Antwort"),
        (completion("Ich weiß es nicht."), "ungültig"),
        (completion(json.dumps(good_answer()), finish="length"), "max_tokens"),
        (completion("", finish="content_filter"), "abgelehnt"),
    ],
)
def test_errors_become_agent_errors(reader: Storage, response: HttpResponse, message: str) -> None:
    server = FakeServer(response)
    with pytest.raises(AgentError, match=message):
        diagnose(server.provider(), reader, settings_for(), first_incident(reader),
                 mode=Mode.EVALUATION)  # fmt: skip


def test_timeout_is_retried_and_full_error_shown(reader: Storage) -> None:
    message = (
        "You exceeded your current quota.\\n"
        "* Quota exceeded for metric: input_token_count, limit: 250000"
    )
    body = json.dumps([{"error": {"code": 429, "message": message}}])
    quota = HttpResponse(429, {}, body)
    server = FakeServer(TimeoutError("The read operation timed out"), *[quota] * 5)
    with pytest.raises(AgentError, match="limit: 250000") as err:
        diagnose(server.provider("gemini"), reader, settings_for("gemini"),
                 first_incident(reader), mode=Mode.EVALUATION)  # fmt: skip
    assert "[{" not in str(err.value)
    assert len(server.requests) == 6  # 1 Zeitüberschreitung + 1 + 4 Wiederholungen


def test_connection_reset_is_retried(reader: Storage) -> None:
    import urllib.error

    reset = urllib.error.URLError(ConnectionResetError(10054, "forcibly closed by the remote host"))
    server = FakeServer(reset, answer())
    result = diagnose(server.provider("deepseek"), reader, settings_for("deepseek"),
                      first_incident(reader), mode=Mode.EVALUATION)  # fmt: skip
    assert result.diagnosis.layer == "provider"
    assert len(server.requests) == 2
    assert server.sleeps == [2.0]
    assert server.urls[0] == "https://api.deepseek.com/chat/completions"


def test_connection_error(reader: Storage) -> None:
    server = FakeServer(OSError("Name or service not known"))
    with pytest.raises(AgentError, match="Keine Verbindung zu Groq"):
        diagnose(server.provider(), reader, settings_for(), first_incident(reader),
                 mode=Mode.EVALUATION)  # fmt: skip


# --- Auswahl und Zugangsdaten ------------------------------------------------------


def test_default_provider_is_deepseek_with_prices() -> None:
    agent = AgentSettings()
    assert agent.provider == "deepseek"
    assert not agent.preset.free
    assert agent.resolved_model() == "deepseek-flash"
    # Preis hinterlegt, damit Kosten und Tagesbudget greifen.
    assert "deepseek-flash" in agent.prices
    assert agent.effective_max_rows == 30
    gemini = AgentSettings(provider="gemini")
    assert gemini.preset.free
    assert gemini.resolved_model() == "gemini-3.8-flash"
    groq = AgentSettings(provider="groq")
    assert (groq.effective_max_rows, groq.effective_max_tokens) == (15, 2048)


def test_missing_key_names_variable_and_where_to_get_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MISTRAL_API_KEY")
    with pytest.raises(providers.ProviderError, match=r"MISTRAL_API_KEY.*console\.mistral\.ai"):
        providers.create_provider(AgentSettings(provider="mistral"))


def test_ollama_needs_no_key_but_a_model(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(providers.ProviderError, match="kein Standardmodell"):
        providers.select(AgentSettings(), "ollama")
    agent = providers.select(AgentSettings(), "ollama", "qwen3")
    provider = providers.create_provider(agent)
    assert provider.name == "ollama"
    assert isinstance(provider, OpenAICompatibleProvider)
    assert provider.check_key() is None
    assert provider.base_url == "http://localhost:11434/v1"


def test_select_resets_provider_specific_values() -> None:
    mine = AgentSettings(provider="ollama", model="qwen3", base_url="http://pc:11434/v1")
    agent = providers.select(mine, "groq")
    assert (agent.model, agent.base_url) == ("", "")
    assert agent.resolved_model() == "openai/gpt-oss-120b"
    assert providers.select(mine, None) is mine
    with pytest.raises(providers.ProviderError, match="Möglich"):
        providers.select(mine, "foo")


def test_own_base_url_and_key_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MY_KEY", "abc")
    settings = AgentSettings(
        provider="openrouter",
        model="x/y:free",
        base_url="https://proxy.example/v1/",
        api_key_env="MY_KEY",
    )
    provider = providers.create_provider(settings)
    assert isinstance(provider, OpenAICompatibleProvider)
    assert provider.base_url == "https://proxy.example/v1"
    assert provider.check_key() == "abc"


# --- Kommandozeile -----------------------------------------------------------------


def test_cli_diagnose_with_groq(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore_logging: None
) -> None:
    scenario = scenarios.find(["dns_aus"])[0]
    path = sim.run_demo(scenario, tmp_path, runner.Phases(), seed=1)
    server = FakeServer(answer("dns"))

    def fake(agent: AgentSettings) -> OpenAICompatibleProvider:
        return OpenAICompatibleProvider(agent.provider, agent.preset, agent, transport=server.post)

    monkeypatch.setattr(providers, "create_provider", fake)
    result = cli_runner.invoke(
        cli.app, ["diagnose", "1", "--agent", "--provider", "groq", "--no-live", "--db", str(path)]
    )
    assert result.exit_code == 0, result.output
    assert "Groq" in result.output
    assert "von agent" in result.output


def test_cli_diagnose_without_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore_logging: None
) -> None:
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    scenario = scenarios.find(["dns_aus"])[0]
    path = sim.run_demo(scenario, tmp_path, runner.Phases(), seed=1)
    result = cli_runner.invoke(cli.app, ["diagnose", "1", "--agent", "--db", str(path)])
    assert result.exit_code == 1
    assert "DEEPSEEK_API_KEY" in result.output
    assert "platform.deepseek.com" in result.output


def test_usage_reads_deepseek_cache_field() -> None:
    """DeepSeek meldet Cache-Treffer als ``prompt_cache_hit_tokens``."""
    usage = _usage({"prompt_tokens": 1000, "prompt_cache_hit_tokens": 800, "completion_tokens": 50})
    assert (usage.input, usage.cache_read, usage.output) == (200, 800, 50)
