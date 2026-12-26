"""Tests des KI-Agenten (``rootping.agent``) ohne echte API: ein nachgebauter Client antwortet.

Der Client :class:`ScriptedClient` gibt vorgegebene Antworten in der Form des
Anthropic-SDK zurück (``Message`` mit ``tool_use``- oder Text-Blöcken) und merkt
sich jede Anfrage. So lässt sich prüfen, was an die API ginge, ohne Kosten und
ohne Netz. Die Datenbanken stammen aus dem simulierten Labor (``lab demo``).
Diese Datei prüft Schleife, Werkzeuge und Speichern über den Anbieter Claude;
die OpenAI-kompatiblen Anbieter prüft ``test_providers.py``.
"""

import json
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, override

import anthropic
import pytest
from anthropic.types import Message, TextBlock, ToolUseBlock, Usage
from pydantic import ValidationError
from typer.testing import CliRunner

from rootping import cli
from rootping.agent.answer import AgentAnswer, Evidence, output_schema
from rootping.agent.loop import LIMIT_NOTE, AgentError, TokenUsage, diagnose
from rootping.agent.prompt import PROMPT_VERSION, SYSTEM_PROMPT, incident_message
from rootping.agent.providers import claude as claude_module
from rootping.agent.providers.claude import ClaudeProvider
from rootping.agent.runs import BudgetError, diagnose_and_save, lab_tasks, run_lab_agent
from rootping.agent.settings import DEFAULT_PRICES, AgentSettings
from rootping.agent.toolbox import Mode, Toolbox, compact
from rootping.analysis.anomaly import ThresholdsSettings
from rootping.analysis.model import Diagnosis, Layer, Source
from rootping.config import Settings
from rootping.lab import runner, scenarios, sim, summary
from rootping.probes.base import Probe, ProbeResult, ProbeSettings
from rootping.storage import Storage
from rootping.timeutil import to_iso, utc_now
from rootping.tools import live

cli_runner = CliRunner()
THRESHOLDS = ThresholdsSettings()
MODEL = "claude-opus-5-5"


def claude_settings(**agent: Any) -> Settings:
    """Konfiguration mit Anbieter Claude (Standard wäre DeepSeek)."""
    return Settings(agent=AgentSettings(provider="anthropic", **agent))


# --- Nachgebauter API-Client -------------------------------------------------------


def tool_use(name: str, arguments: dict[str, Any], block_id: str = "toolu_1") -> Message:
    """Antwort, in der das Modell ein Werkzeug aufruft."""
    return Message(
        id="msg_tool",
        type="message",
        role="assistant",
        model=MODEL,
        content=[ToolUseBlock(id=block_id, type="tool_use", name=name, input=arguments)],
        stop_reason="tool_use",
        stop_sequence=None,
        usage=Usage(input_tokens=3000, output_tokens=200, cache_creation_input_tokens=1000),
    )


def answer_message(answer: dict[str, Any] | str, stop_reason: Any = "end_turn") -> Message:
    """Antwort mit der (strukturierten) Diagnose als Text."""
    text = answer if isinstance(answer, str) else json.dumps(answer)
    return Message(
        id="msg_end",
        type="message",
        role="assistant",
        model=MODEL,
        content=[TextBlock(type="text", text=text)],
        stop_reason=stop_reason,
        stop_sequence=None,
        usage=Usage(input_tokens=500, output_tokens=400, cache_read_input_tokens=4000),
    )


def good_answer(layer: str = "provider", **changes: Any) -> dict[str, Any]:
    """Eine gültige Antwort des Modells."""
    answer: dict[str, Any] = {
        "layer": layer,
        "other_layers": [],
        "cause": "Your internet line drops packets behind the router.",
        "recommendation_steps": ["Restart the router.", "Call the provider if it persists."],
        "confidence": 0.8,
        "evidence": [{"measurement_id": None, "note": "Both internet targets lose packets."}],
    }
    answer.update(changes)
    return answer


class ScriptedClient:
    """Test-Double für ``anthropic.Anthropic``: gibt vorgegebene Antworten der Reihe nach zurück.

    Ein Eintrag kann auch eine Funktion sein, die die Anfrage bekommt (für
    Antworten, die von der Anfrage abhängen) oder eine Ausnahme wirft.
    """

    def __init__(self, *script: Message | Callable[[dict[str, Any]], Message]) -> None:
        self.script = list(script)
        self.requests: list[dict[str, Any]] = []
        self.messages = self

    # Zugleich Anbieter für die Schleife: dieselbe Übersetzung wie ClaudeProvider.
    name = "anthropic"
    sdk = ClaudeProvider(None).sdk

    def start(self, **kwargs: Any) -> Any:
        return ClaudeProvider(self).start(**kwargs)

    def create(self, **request: Any) -> Message:
        # Kopie der Nachrichtenliste: die Schleife hängt danach weiter an.
        self.requests.append({**request, "messages": list(request["messages"])})
        step = self.script.pop(0)
        return step(request) if callable(step) else step


class EndlessClient(ScriptedClient):
    """Antwortet mit Diagnosen, so oft man fragt (für Laborläufe mit vielen Störungen)."""

    @override
    def create(self, **request: Any) -> Message:
        self.requests.append(request)
        return answer_message(good_answer())


# --- Datenbanken aus dem simulierten Labor -----------------------------------------


def demo_db(folder: Path, name: str, seed: int = 1) -> Path:
    """Simulierter Laborlauf eines Szenarios (Erkennung und Regeln echt)."""
    scenario = scenarios.find([name])[0]
    return sim.run_demo(scenario, folder, runner.Phases(), seed=seed)


@pytest.fixture(scope="module")
def provider_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Laborlauf „provider_verlust“ mit einer Störung und ihrer Regel-Diagnose."""
    return demo_db(tmp_path_factory.mktemp("agent"), "provider_verlust")


@pytest.fixture
def reader(provider_db: Path) -> Iterator[Storage]:
    """Die Datenbank nur lesend, wie der Agent sie bekommt."""
    with Storage.open(provider_db, read_only=True) as storage:
        yield storage


def window() -> dict[str, str]:
    """Zeitfenster um „jetzt“, das jeden frischen Demo-Lauf enthält."""
    now = utc_now()
    return {
        "start": to_iso(now - timedelta(days=1)),
        "end": to_iso(now + timedelta(days=1)),
    }


def first_incident(storage: Storage) -> int:
    """Nummer der ersten Störung."""
    return min(i.id for i in storage.incidents())


# --- Antwort und Schema ------------------------------------------------------------


def test_schema_and_model_have_the_same_fields() -> None:
    schema = output_schema()
    assert set(schema["properties"]) == set(AgentAnswer.model_fields)
    assert set(schema["required"]) == set(AgentAnswer.model_fields)
    item = schema["properties"]["evidence"]["items"]
    assert set(item["properties"]) == set(Evidence.model_fields)
    assert schema["additionalProperties"] is False


@pytest.mark.parametrize(
    "changes",
    [
        {"confidence": 1.5},
        {"other_layers": ["provider"]},  # wiederholt die Hauptursache
        {"other_layers": ["unklar"]},
        {"layer": "unklar", "other_layers": ["dns"]},
        {"cause": ""},
    ],
)
def test_answer_validation_rejects_nonsense(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AgentAnswer.model_validate(good_answer(**changes))


def test_answer_removes_duplicate_other_layers() -> None:
    answer = AgentAnswer.model_validate(good_answer(other_layers=["dns", "dns"]))
    assert answer.other_layers == [Layer.DNS]


def test_token_usage_cost_by_kind() -> None:
    usage = TokenUsage(input=1_000_000, cache_write=1_000_000, cache_read=1_000_000, output=1)
    assert usage.cost(DEFAULT_PRICES[MODEL]) == pytest.approx(4.0 + 5.0 + 0.2 + 20.0 / 1e6)
    assert usage.cost(None) is None
    assert usage.total_input == 3_000_000


def test_compact_rounds_nested_floats() -> None:
    assert compact({"a": [1.23456, {"b": 2.0}], "c": "x", "d": 3}) == {
        "a": [1.23, {"b": 2.0}],
        "c": "x",
        "d": 3,
    }


# --- Werkzeugkasten ----------------------------------------------------------------


def names(toolbox: Toolbox) -> list[str]:
    """Namen aller Werkzeuge, die der Agent sieht."""
    return [d["name"] for d in toolbox.definitions()]


class LiveProbe(Probe[ProbeSettings]):
    """Probe für Live-Werkzeuge: misst nichts, gibt einen festen Wert zurück."""

    def __init__(self, name: str, targets: list[str], latency: float = 5.0) -> None:
        super().__init__(ProbeSettings())
        self.name = name
        self._targets = targets
        self.latency = latency

    @override
    def targets(self) -> list[str]:
        return self._targets

    @override
    async def measure(self, target: str) -> ProbeResult:
        return ProbeResult(self.name, target, utc_now(), True, self.latency, 0.0, 1.0, 9.0)


LIVE_PROBES = [
    LiveProbe("ping_gateway", ["192.168.1.1"]),
    LiveProbe("ping_internet", ["1.1.1.1", "9.9.9.9"], latency=80.0),
    LiveProbe("dns_lookup", ["192.168.1.1", "1.1.1.1"]),
]


def test_evaluation_has_only_reading_tools(reader: Storage) -> None:
    toolbox = Toolbox(reader, THRESHOLDS, utc_now(), Mode.EVALUATION, probes=LIVE_PROBES)
    assert names(toolbox) == [
        "get_measurements",
        "get_stream_stats",
        "get_events",
        "list_incidents",
    ]
    text, is_error = toolbox.run("get_rule_diagnosis", {"incident_id": 1})
    assert is_error
    assert "unavailable" in text


def test_operation_adds_rule_diagnosis_and_live_tools_only_with_probes(reader: Storage) -> None:
    without = Toolbox(reader, THRESHOLDS, utc_now(), Mode.OPERATION)
    assert names(without)[-1] == "get_rule_diagnosis"
    with_live = Toolbox(reader, THRESHOLDS, utc_now(), Mode.OPERATION, probes=LIVE_PROBES)
    assert names(with_live)[-2:] == ["ping_now", "dns_lookup_now"]
    ping = next(d for d in with_live.definitions() if d["name"] == "ping_now")
    assert "192.168.1.1" in ping["description"]


def test_every_tool_is_strict_with_all_fields_required(reader: Storage) -> None:
    toolbox = Toolbox(reader, THRESHOLDS, utc_now(), Mode.OPERATION, probes=LIVE_PROBES)
    for definition in toolbox.definitions():
        schema = definition["input_schema"]
        assert definition["strict"] is True
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])


def test_get_measurements_limits_rows_and_remembers_ids(reader: Storage) -> None:
    toolbox = Toolbox(reader, THRESHOLDS, utc_now(), Mode.EVALUATION, max_rows=10)
    text, is_error = toolbox.run(
        "get_measurements",
        {
            **window(),
            "probe": "ping_internet",
            "target": None,
            "only_anomalous": False,
            "offset": 0,
        },
    )
    page = json.loads(text)
    assert not is_error
    assert len(page["items"]) == 10
    assert page["total"] > 10
    assert {m["probe"] for m in page["items"]} == {"ping_internet"}
    assert toolbox.seen_measurement_ids == {m["id"] for m in page["items"]}
    assert toolbox.calls[0].ok


@pytest.mark.parametrize(
    "arguments",
    [
        {"start": "gestern", "end": "2100-01-01T00:00:00Z"},
        {"start": "2026-12-01T00:00:00", "end": "2100-01-01T00:00:00Z"},  # ohne Zeitzone
        {"end": "2100-01-01T00:00:00Z"},
        {"start": "2100-01-01T00:00:00Z", "end": "2000-01-01T00:00:00Z"},  # Ende vor Beginn
    ],
)
def test_invalid_input_goes_back_as_error(reader: Storage, arguments: dict[str, Any]) -> None:
    toolbox = Toolbox(reader, THRESHOLDS, utc_now(), Mode.EVALUATION)
    text, is_error = toolbox.run("get_events", arguments)
    assert is_error
    assert "error" in json.loads(text)
    assert not toolbox.calls[0].ok


def test_list_incidents_never_shows_diagnoses(reader: Storage) -> None:
    assert reader.diagnoses(first_incident(reader))  # die Regeln haben diagnostiziert
    toolbox = Toolbox(reader, THRESHOLDS, utc_now(), Mode.OPERATION)
    text, _ = toolbox.run("list_incidents", {"limit": 5})
    items = json.loads(text)["items"]
    assert items
    assert all(item["diagnoses"] == [] for item in items)


def test_rule_diagnosis_in_operation(reader: Storage) -> None:
    toolbox = Toolbox(reader, THRESHOLDS, utc_now(), Mode.OPERATION)
    text, is_error = toolbox.run("get_rule_diagnosis", {"incident_id": first_incident(reader)})
    assert not is_error
    assert json.loads(text)["source"] == "rules"


def test_live_tools_measure_only_configured_targets(reader: Storage) -> None:
    toolbox = Toolbox(reader, THRESHOLDS, utc_now(), Mode.OPERATION, probes=LIVE_PROBES)
    text, is_error = toolbox.run("ping_now", {"target": "1.1.1.1"})
    result = json.loads(text)
    assert not is_error
    assert result["probe"] == "ping_internet"
    assert result["assessment"] == "anomalous"  # 80 ms > 60 ms
    text, is_error = toolbox.run("ping_now", {"target": "8.8.8.8"})
    assert is_error
    assert "nicht erlaubt" in json.loads(text)["error"]
    text, is_error = toolbox.run("dns_lookup_now", {"target": "192.168.1.1"})
    assert not is_error
    assert json.loads(text)["probe"] == "dns_lookup"


def test_allowed_targets_maps_target_to_probe() -> None:
    found = live.allowed_targets(LIVE_PROBES, live.PING_PROBES)
    assert found["192.168.1.1"].name == "ping_gateway"
    assert found["9.9.9.9"].name == "ping_internet"


# --- Prompt ------------------------------------------------------------------------


def test_first_message_has_incident_and_stats_but_no_diagnosis_or_scenario(
    reader: Storage,
) -> None:
    from rootping import tools

    incident_id = first_incident(reader)
    detail = tools.get_incident(reader, incident_id, utc_now())
    assert detail is not None
    stats = tools.get_stream_stats(reader, THRESHOLDS, detail.window_start, detail.window_end)
    text = incident_message(detail, stats, THRESHOLDS, live_tools=False)
    assert f"incident #{incident_id}" in text
    assert '"diagnoses":[]' in text
    assert "ping_internet" in text
    assert "provider_verlust" not in text
    assert "rules" not in text
    assert "Live tools" not in text
    assert "Live tools" in incident_message(detail, stats, THRESHOLDS, live_tools=True)


def test_system_prompt_is_fixed_text() -> None:
    # Kein Datum, keine Zahlen aus der Datenbank: sonst greift der Prompt-Cache nicht.
    assert "{" not in SYSTEM_PROMPT
    for layer in Layer:
        assert layer.value in SYSTEM_PROMPT


# --- Schleife ----------------------------------------------------------------------


def test_diagnosis_with_one_tool_call(reader: Storage) -> None:
    incident_id = first_incident(reader)
    client = ScriptedClient(
        tool_use("get_stream_stats", window()),
        answer_message(good_answer(other_layers=["dns"])),
    )
    result = diagnose(client, reader, claude_settings(), incident_id, mode=Mode.EVALUATION)
    d = result.diagnosis

    assert d.source is Source.AGENT
    assert d.layer is Layer.PROVIDER
    assert d.other_layers == [Layer.DNS]
    assert d.recommendation == "Restart the router.\nCall the provider if it persists."
    assert d.model == MODEL
    assert d.tokens_in == 3000 + 1000 + 500 + 4000
    assert d.tokens_out == 600
    expected = TokenUsage(3500, 1000, 4000, 600).cost(DEFAULT_PRICES[MODEL])
    assert d.cost_usd == pytest.approx(expected)
    assert d.details["prompt_version"] == PROMPT_VERSION
    assert d.details["mode"] == "evaluation"
    assert d.details["api_requests"] == 2
    assert [c["name"] for c in d.details["tool_calls"]] == ["get_stream_stats"]
    assert d.details["sdk"].startswith("anthropic ")

    first, second = client.requests
    assert first["model"] == MODEL
    assert first["output_config"]["effort"] == "high"
    assert first["output_config"]["format"]["schema"] == output_schema()
    assert first["cache_control"] == {"type": "ephemeral"}
    assert first["system"][0]["text"] == SYSTEM_PROMPT
    assert "tool_choice" not in first
    # Zweite Anfrage: Antwort des Modells unverändert, dann das Werkzeug-Ergebnis.
    assistant, results = second["messages"][1:]
    assert assistant["role"] == "assistant"
    [tool_result] = results["content"]
    assert tool_result["type"] == "tool_result"
    assert tool_result["tool_use_id"] == "toolu_1"
    assert tool_result["is_error"] is False
    assert "streams" in json.loads(tool_result["content"])


def test_tool_limit_forces_an_answer(reader: Storage) -> None:
    settings = claude_settings(max_tool_calls=1)
    client = ScriptedClient(tool_use("get_events", window()), answer_message(good_answer()))
    result = diagnose(client, reader, settings, first_incident(reader), mode=Mode.EVALUATION)
    second = client.requests[1]
    assert second["tool_choice"] == {"type": "none"}
    assert second["messages"][-1]["content"][-1] == {"type": "text", "text": LIMIT_NOTE}
    assert result.diagnosis.details["tool_limit_reached"] is True


def test_endless_tool_use_is_stopped(reader: Storage) -> None:
    settings = claude_settings(max_tool_calls=0)
    client = ScriptedClient(*[tool_use("get_events", window()) for _ in range(10)])
    with pytest.raises(AgentError, match="Abbruch"):
        diagnose(client, reader, settings, first_incident(reader), mode=Mode.EVALUATION)


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (answer_message("kein JSON"), "ungültig"),
        (answer_message(good_answer(confidence=2)), "ungültig"),
        (answer_message(good_answer(), stop_reason="max_tokens"), "max_tokens"),
        (answer_message(good_answer(), stop_reason="refusal"), "abgelehnt"),
    ],
)
def test_bad_answers_raise_agent_error_with_cost(
    reader: Storage, response: Message, message: str
) -> None:
    client = ScriptedClient(response)
    with pytest.raises(AgentError, match=message) as err:
        diagnose(client, reader, claude_settings(), first_incident(reader), mode=Mode.EVALUATION)
    assert err.value.cost_usd is not None
    assert err.value.cost_usd > 0


def test_api_error_becomes_agent_error(reader: Storage) -> None:
    def fail(_request: dict[str, Any]) -> Message:
        raise anthropic.APIConnectionError(request=_fake_request())

    with pytest.raises(AgentError, match="Keine Verbindung"):
        diagnose(ScriptedClient(fail), reader, claude_settings(), 1, mode=Mode.EVALUATION)


def _fake_request() -> Any:
    """HTTP-Anfrage, wie sie Fehlerklassen des SDK erwarten."""
    import httpx2

    return httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def test_unknown_incident(reader: Storage) -> None:
    with pytest.raises(AgentError, match="#999"):
        diagnose(ScriptedClient(), reader, claude_settings(), 999, mode=Mode.EVALUATION)


def test_unseen_measurement_ids_are_removed_from_evidence(reader: Storage) -> None:
    incident_id = first_incident(reader)
    detail_trigger = reader.incident(incident_id)
    assert detail_trigger is not None
    trigger_id = detail_trigger.trigger["measurement_id"]
    evidence = [
        {"measurement_id": trigger_id, "note": "trigger round"},
        {"measurement_id": 99999, "note": "made up"},
    ]
    client = ScriptedClient(answer_message(good_answer(evidence=evidence)))
    d = diagnose(client, reader, claude_settings(), incident_id, mode=Mode.EVALUATION).diagnosis
    assert [e["measurement_id"] for e in d.evidence] == [trigger_id, None]
    assert d.details["unverified_evidence"] == 1


def test_other_model_and_unknown_price(reader: Storage) -> None:
    client = ScriptedClient(answer_message(good_answer()))
    d = diagnose(
        client, reader, claude_settings(), first_incident(reader), mode=Mode.EVALUATION, model="x-1"
    ).diagnosis
    assert client.requests[0]["model"] == "x-1"
    assert d.model == "x-1"
    assert d.cost_usd is None


# --- Speichern, Budget, Labor ------------------------------------------------------


def test_diagnose_and_save_stores_agent_diagnosis(tmp_path: Path) -> None:
    path = demo_db(tmp_path, "dns_aus")
    with Storage.open(path, read_only=True) as storage:
        incident_id = first_incident(storage)
    client = ScriptedClient(answer_message(good_answer("dns")))
    saved = diagnose_and_save(path, claude_settings(), incident_id, client, probes=LIVE_PROBES)
    assert saved.id is not None
    with Storage.open(path, read_only=True) as storage:
        found = [d for d in storage.diagnoses(incident_id) if d.source is Source.AGENT]
    assert [d.layer for d in found] == [Layer.DNS]
    assert found[0].details["mode"] == "operation"
    assert found[0].details == saved.details
    # Im Betrieb sieht der Agent die Live-Werkzeuge und die Regel-Diagnose.
    tools_seen = [t["name"] for t in client.requests[0]["tools"]]
    assert {"get_rule_diagnosis", "ping_now"} <= set(tools_seen)


def test_diagnosis_is_saved_while_service_keeps_measuring(tmp_path: Path) -> None:
    """Der Messdienst speichert Runden, während das Modell antwortet: beide schreiben weiter."""
    path = demo_db(tmp_path, "dns_aus")
    with Storage.open(path) as service:
        incident_id = first_incident(service)
        before = service.measurement_count()

        class MeasuringClient(ScriptedClient):
            """Speichert vor jeder Antwort eine Messrunde, wie der laufende Messdienst."""

            @override
            def create(self, **request: Any) -> Message:
                service.save_measurements(
                    [ProbeResult("dns_lookup", "x", utc_now(), ok=True)], None
                )
                return super().create(**request)

        client = MeasuringClient(answer_message(good_answer("dns")))
        saved = diagnose_and_save(path, claude_settings(), incident_id, client)
        assert saved.id is not None
        service.save_measurements([ProbeResult("dns_lookup", "x", utc_now(), ok=True)], None)
        assert service.measurement_count() == before + 2


def test_daily_budget_stops_before_any_request(tmp_path: Path) -> None:
    path = demo_db(tmp_path, "dns_aus")
    settings = claude_settings(daily_budget_usd=0.01)
    with Storage.open(path) as storage:
        incident_id = first_incident(storage)
        expensive = Diagnosis(
            incident_id, Source.AGENT, Layer.DNS, "x", "y", 0.5, [], 10, utc_now(),
            model=MODEL, cost_usd=0.02,
        )  # fmt: skip
        storage.add_diagnosis(expensive)
    client = ScriptedClient()
    with pytest.raises(BudgetError, match="Tagesbudget"):
        diagnose_and_save(path, settings, incident_id, client)
    assert client.requests == []


@pytest.fixture
def lab_folder(tmp_path: Path) -> Path:
    """Drei simulierte Laborläufe: zwei mit Störung, einer ohne („normal“)."""
    for name in ("kombiniert", "router_ping_langsam", "normal"):
        demo_db(tmp_path, name)
    return tmp_path


def test_lab_tasks_skip_runs_without_incident(lab_folder: Path) -> None:
    labels = [task.label for task in lab_tasks(lab_folder)]
    assert len(labels) == 2
    assert not any("normal" in label for label in labels)


def test_run_lab_agent_uses_evaluation_mode_and_resumes(lab_folder: Path) -> None:
    client = EndlessClient()
    report = run_lab_agent(lab_folder, claude_settings(), client, models=[MODEL], repeat=2)
    assert (report.done, report.skipped, report.failed) == (4, 0, [])
    assert report.cost_usd > 0
    for request in client.requests:
        assert "get_rule_diagnosis" not in [t["name"] for t in request["tools"]]
    # Zweiter Aufruf: alles schon da, keine Anfrage.
    again = run_lab_agent(lab_folder, claude_settings(), EndlessClient(), models=[MODEL], repeat=2)
    assert (again.done, again.skipped) == (0, 2)


def test_run_lab_agent_stops_at_budget(lab_folder: Path) -> None:
    report = run_lab_agent(
        lab_folder, claude_settings(), EndlessClient(), models=[MODEL], repeat=3, budget_usd=0.02
    )
    assert report.stopped_by_budget
    assert report.done == 1


def test_run_lab_agent_stops_after_repeated_failures(lab_folder: Path) -> None:
    client = ScriptedClient(*[answer_message("kaputt") for _ in range(5)])
    report = run_lab_agent(lab_folder, claude_settings(), client, models=[MODEL], repeat=3)
    assert len(report.failed) == 3
    assert report.done == 0


def test_summary_shows_agent_verdicts_next_to_rules(lab_folder: Path) -> None:
    run_lab_agent(lab_folder, claude_settings(), EndlessClient(), models=[MODEL], repeat=1)
    results = summary.summarize_folder(lab_folder)
    by_name = {r.run.scenario: r for r in results}
    kombiniert = by_name["kombiniert"].agent
    assert [(v.model, v.layers, v.hits) for v in kombiniert] == [(MODEL, [Layer.PROVIDER], 1)]
    assert kombiniert[0].all_causes == 0  # dns fehlt
    assert by_name["router_ping_langsam"].agent[0].hits == 0
    assert by_name["normal"].agent == []
    # „normal“ ohne Störung wird getrennt gezählt (richtig, wie bei den Regeln).
    assert summary.agent_totals(results) == {MODEL: summary.AgentTotals(1, 2, 1, 1, 0)}


def test_names_all_causes() -> None:
    run = summary.LabRun("kombiniert", Layer.PROVIDER, utc_now(), utc_now(), [Layer.DNS])
    both = Diagnosis(1, Source.AGENT, Layer.PROVIDER, "c", "r", 0.5, [], 1, utc_now(),
                     other_layers=[Layer.DNS])  # fmt: skip
    assert summary.names_all_causes(run, both)
    assert not summary.names_all_causes(run, replace(both, other_layers=[]))


# --- Speicher ----------------------------------------------------------------------


def test_details_roundtrip_and_daily_cost(storage: Storage) -> None:
    now = utc_now()
    incident_id = storage.open_incident(now, {"probe": "x"}, None)
    d = Diagnosis(incident_id, Source.AGENT, Layer.DNS, "c", "r", 0.5, [], 1, now,
                  model=MODEL, cost_usd=0.25, details={"tool_calls": [{"name": "a"}]})  # fmt: skip
    storage.add_diagnosis(d)
    storage.add_diagnosis(replace(d, created_ts=now - timedelta(days=2)))
    [first, _] = storage.diagnoses(incident_id)
    assert first.details == {"tool_calls": [{"name": "a"}]}
    assert storage.agent_cost_since(now - timedelta(hours=1)) == pytest.approx(0.25)


# --- Kommandozeile -----------------------------------------------------------------


def test_cli_diagnose_shows_existing_diagnoses(provider_db: Path) -> None:
    result = cli_runner.invoke(cli.app, ["diagnose", "1", "--db", str(provider_db)])
    assert result.exit_code == 0, result.output
    assert "von rules" in result.output
    assert "provider" in result.output


def test_cli_diagnose_unknown_incident(provider_db: Path) -> None:
    result = cli_runner.invoke(cli.app, ["diagnose", "999", "--db", str(provider_db)])
    assert result.exit_code == 1
    assert "#999" in result.output


def test_cli_diagnose_with_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore_logging: None
) -> None:
    path = demo_db(tmp_path, "dns_aus")
    monkeypatch.setattr(
        claude_module, "create_client", lambda: ScriptedClient(answer_message(good_answer("dns")))
    )
    result = cli_runner.invoke(
        cli.app,
        ["diagnose", "1", "--agent", "--provider", "anthropic", "--no-live", "--db", str(path)],
    )
    assert result.exit_code == 0, result.output
    assert "von agent" in result.output
    assert "Kosten" in result.output


def test_cli_diagnose_agent_without_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore_logging: None
) -> None:
    path = demo_db(tmp_path, "dns_aus")
    nothing = SimpleNamespace(api_key=None, auth_token=None, credentials=None)
    monkeypatch.setattr(anthropic, "Anthropic", lambda: nothing)
    result = cli_runner.invoke(
        cli.app, ["diagnose", "1", "--agent", "--provider", "anthropic", "--db", str(path)]
    )
    assert result.exit_code == 1
    assert "ANTHROPIC_API_KEY" in result.output


def test_cli_lab_agent_and_summary(lab_folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(claude_module, "create_client", EndlessClient)
    result = cli_runner.invoke(
        cli.app, ["lab", "agent", str(lab_folder), "--provider", "anthropic"]
    )
    assert result.exit_code == 0, result.output
    assert "Neu: 2 Diagnosen" in result.output
    result = cli_runner.invoke(cli.app, ["lab", "summary", str(lab_folder)])
    assert "Treffer des Agenten (claude-opus-5-5): 1 von 2 Diagnosen" in result.output
    assert "Läufe ohne Störung: 1 von 1 richtig" in result.output
    assert "KI provider (1/1)" in result.output


def test_create_client_with_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    client = claude_module.create_client()
    assert client.api_key == "sk-ant-test"
