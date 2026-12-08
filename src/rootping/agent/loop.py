"""Die Agent-Schleife: Messages API, Werkzeuge, strukturierte Antwort (ADR-008, ADR-017).

Ablauf einer Diagnose (:func:`diagnose`):

1. Störung, Diagnose-Fenster und Kennzahlen je Messreihe aus der Lese-Schicht
   holen und als erste Nachricht schicken (``prompt.incident_message``).
2. Schleife: Anfrage an die API. Will das Modell Werkzeuge benutzen
   (``stop_reason == "tool_use"``), führt der :class:`~rootping.agent.toolbox.Toolbox`
   sie aus, und alle Ergebnisse gehen in **einer** Nachricht zurück.
3. Ist die Höchstzahl Werkzeugaufrufe erreicht, wird die nächste Anfrage mit
   ``tool_choice = none`` gestellt: Das Modell muss jetzt antworten.
4. Die letzte Antwort folgt dem JSON-Schema aus ``answer.output_schema``
   (strukturierte Ausgabe) und wird mit Pydantic geprüft.

Die Schleife schreibt nichts in die Datenbank. Sie gibt eine fertige
:class:`~rootping.analysis.model.Diagnosis` zurück; speichern tut der Aufrufer
(``rootping diagnose`` bzw. ``rootping lab agent``).

Für Tests lässt sich der API-Client ersetzen: Alles, was ``messages.create``
wie das Anthropic-SDK anbietet, funktioniert (:class:`MessagesClient`).
"""

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

import anthropic
from pydantic import ValidationError

from rootping import tools
from rootping.agent.answer import AgentAnswer, output_schema
from rootping.agent.prompt import PROMPT_VERSION, SYSTEM_PROMPT, incident_message
from rootping.agent.settings import ModelPrice
from rootping.agent.toolbox import Mode, Toolbox
from rootping.analysis.model import Diagnosis, Source
from rootping.config import Settings
from rootping.probes.base import Probe
from rootping.storage import Storage
from rootping.timeutil import utc_now

LIMIT_NOTE = (
    "The tool limit for this diagnosis is reached. Do not call more tools; "
    "give your final diagnosis now with the data you have."
)
"""Hinweis an das Modell, wenn :attr:`AgentSettings.max_tool_calls` erreicht ist."""

MAX_REQUESTS_EXTRA = 3
"""So viele Anfragen mehr als Werkzeugaufrufe sind erlaubt (Sicherung gegen Endlosschleifen)."""


class MessagesClient(Protocol):
    """Ein Client mit ``messages.create`` wie im Anthropic-SDK (``anthropic.Anthropic``).

    Bewusst locker typisiert (``Any``): Das SDK hat für ``create`` viele
    Überladungen, und Tests setzen ein einfaches Double ein.
    """

    @property
    def messages(self) -> Any:
        """Zugang zur Messages API (``create(**request)`` gibt eine ``Message`` zurück)."""
        ...


@dataclass(frozen=True)
class TokenUsage:
    """Verbrauchte Tokens einer Diagnose, nach Art getrennt (verschiedene Preise).

    Attributes:
        input: Normale Eingabe.
        cache_write: In den Prompt-Cache geschriebene Eingabe.
        cache_read: Aus dem Prompt-Cache gelesene Eingabe.
        output: Ausgabe (einschließlich Nachdenken).
    """

    input: int = 0
    cache_write: int = 0
    cache_read: int = 0
    output: int = 0

    def plus(self, usage: Any) -> TokenUsage:
        """Addiert das ``usage``-Objekt einer API-Antwort."""
        return TokenUsage(
            self.input + (usage.input_tokens or 0),
            self.cache_write + (usage.cache_creation_input_tokens or 0),
            self.cache_read + (usage.cache_read_input_tokens or 0),
            self.output + (usage.output_tokens or 0),
        )

    @property
    def total_input(self) -> int:
        """Alle Eingabe-Tokens zusammen (für die Spalte ``tokens_in``)."""
        return self.input + self.cache_write + self.cache_read

    def cost(self, price: ModelPrice | None) -> float | None:
        """Kosten in US-Dollar oder ``None``, wenn der Preis des Modells unbekannt ist."""
        if price is None:
            return None
        return (
            self.input * price.input
            + self.cache_write * price.cache_write
            + self.cache_read * price.cache_read
            + self.output * price.output
        ) / 1_000_000

    def as_dict(self) -> dict[str, int]:
        """JSON-taugliche Form für ``diagnoses.details``."""
        return {
            "input": self.input,
            "cache_write": self.cache_write,
            "cache_read": self.cache_read,
            "output": self.output,
        }


class AgentError(Exception):
    """Die Diagnose ist gescheitert. Die Meldung ist für Menschen geschrieben.

    Attributes:
        cost_usd: Was bis zum Fehler schon verbraucht wurde (für Budgets), sonst ``None``.
    """

    def __init__(self, message: str, cost_usd: float | None = None) -> None:
        """Speichert Meldung und bisherige Kosten."""
        super().__init__(message)
        self.cost_usd = cost_usd


@dataclass(frozen=True)
class AgentResult:
    """Ergebnis einer Diagnose.

    Attributes:
        diagnosis: Fertig zum Speichern (``source = agent``, ``id`` noch leer).
        answer: Die geprüfte Antwort des Modells.
    """

    diagnosis: Diagnosis
    answer: AgentAnswer


def diagnose(
    client: MessagesClient,
    storage: Storage,
    settings: Settings,
    incident_id: int,
    *,
    mode: Mode,
    now: datetime | None = None,
    probes: Sequence[Probe[Any]] = (),
    model: str | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> AgentResult:
    """Lässt den Agenten eine Störung diagnostizieren.

    Args:
        client: API-Client (``anthropic.Anthropic()`` oder Test-Double).
        storage: Nur lesend geöffnete Datenbank.
        settings: Konfiguration (Abschnitte ``[agent]``, ``[thresholds]``, ``[rules]``).
        incident_id: Die Störung.
        mode: Betriebsart (welche Werkzeuge erlaubt sind).
        now: Bezugszeitpunkt; Standard: jetzt.
        probes: Probes für die Live-Werkzeuge (nur im Betrieb); leer = keine.
        model: Anderes Modell als in der Konfiguration (z. B. für die Auswertung).
        clock: Uhr für die Dauer (Tests ersetzen sie).

    Returns:
        Diagnose und geprüfte Antwort.

    Raises:
        AgentError: Störung unbekannt, API-Fehler, Abbruch durch das Modell
            oder ungültige Antwort.
    """
    agent = settings.agent
    model = model or agent.model
    price = agent.prices.get(model)
    now = now or utc_now()
    started = clock()

    detail = tools.get_incident(
        storage,
        incident_id,
        now,
        window_before_s=settings.rules.window_before_seconds,
        window_after_s=settings.rules.window_after_seconds,
    )
    if detail is None:
        raise AgentError(f"Störung #{incident_id} gibt es in dieser Datenbank nicht.")
    stats = tools.get_stream_stats(
        storage, settings.thresholds, detail.window_start, detail.window_end
    )
    toolbox = Toolbox(
        storage=storage,
        thresholds=settings.thresholds,
        now=now,
        mode=mode,
        max_rows=agent.max_rows,
        probes=probes if mode is Mode.OPERATION else (),
    )
    trigger_id = detail.incident.trigger.get("measurement_id")
    if isinstance(trigger_id, int):
        toolbox.seen_measurement_ids.add(trigger_id)

    definitions = toolbox.definitions()
    first = incident_message(detail, stats, settings.thresholds, live_tools=toolbox.live)
    messages: list[dict[str, Any]] = [{"role": "user", "content": first}]
    usage = TokenUsage()
    requests = 0
    limit_reached = False

    while True:
        if requests >= agent.max_tool_calls + MAX_REQUESTS_EXTRA:
            raise AgentError(f"Abbruch nach {requests} Anfragen ohne Antwort.", usage.cost(price))
        request: dict[str, Any] = {
            "model": model,
            "max_tokens": agent.max_tokens,
            "system": [{"type": "text", "text": SYSTEM_PROMPT}],
            "tools": definitions,
            "messages": messages,
            "output_config": {
                "effort": agent.effort,
                "format": {"type": "json_schema", "schema": output_schema()},
            },
            # Automatisches Prompt-Caching: Jede Anfrage liest den Verlauf der
            # vorigen aus dem Cache und zahlt dafür nur einen Bruchteil.
            "cache_control": {"type": "ephemeral"},
            "timeout": agent.timeout_seconds,
        }
        if limit_reached:
            request["tool_choice"] = {"type": "none"}
        try:
            response = client.messages.create(**request)
        except anthropic.AnthropicError as err:
            raise AgentError(_api_error_text(err), usage.cost(price)) from err
        requests += 1
        usage = usage.plus(response.usage)

        if response.stop_reason == "tool_use":
            # Die Antwort unverändert anhängen (auch Denk-Blöcke): Das Modell
            # braucht sie in der nächsten Anfrage genau so.
            messages.append({"role": "assistant", "content": response.content})
            results: list[dict[str, Any]] = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                text, is_error = toolbox.run(block.name, block.input)
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": text,
                        "is_error": is_error,
                    }
                )
            if len(toolbox.calls) >= agent.max_tool_calls:
                limit_reached = True
                results.append({"type": "text", "text": LIMIT_NOTE})
            messages.append({"role": "user", "content": results})
            continue
        if response.stop_reason == "end_turn":
            break
        raise AgentError(_stop_text(response), usage.cost(price))

    answer = _parse_answer(response, usage.cost(price))
    evidence, unverified = _evidence(answer, toolbox.seen_measurement_ids)
    cost = usage.cost(price)
    diagnosis = Diagnosis(
        incident_id=incident_id,
        source=Source.AGENT,
        layer=answer.layer,
        other_layers=list(answer.other_layers),
        cause=answer.cause.strip(),
        recommendation="\n".join(s.strip() for s in answer.recommendation_steps if s.strip()),
        confidence=answer.confidence,
        evidence=evidence,
        duration_ms=round((clock() - started) * 1000),
        created_ts=utc_now(),
        model=model,
        tokens_in=usage.total_input,
        tokens_out=usage.output,
        cost_usd=cost,
        details={
            "prompt_version": PROMPT_VERSION,
            "mode": mode.value,
            "effort": agent.effort,
            "served_model": getattr(response, "model", model),
            "sdk": f"anthropic {anthropic.__version__}",
            "api_requests": requests,
            "tool_limit_reached": limit_reached,
            "tool_calls": [call.as_dict() for call in toolbox.calls],
            "usage": usage.as_dict(),
            "unverified_evidence": unverified,
        },
    )
    return AgentResult(diagnosis=diagnosis, answer=answer)


def _parse_answer(response: Any, cost: float | None) -> AgentAnswer:
    """Liest die strukturierte Antwort aus den Text-Blöcken und prüft sie."""
    text = "".join(block.text for block in response.content if block.type == "text").strip()
    try:
        return AgentAnswer.model_validate(json.loads(text))
    except (json.JSONDecodeError, ValidationError) as err:
        raise AgentError(f"Antwort des Modells ist ungültig: {err}", cost) from err


def _evidence(answer: AgentAnswer, seen: set[int]) -> tuple[list[dict[str, Any]], int]:
    """Belege für die Datenbank; Rundennummern, die der Agent nie gesehen hat, werden entfernt.

    Returns:
        Die Belege und wie viele Rundennummern entfernt wurden.
    """
    evidence: list[dict[str, Any]] = []
    unverified = 0
    for item in answer.evidence:
        measurement_id = item.measurement_id
        if measurement_id is not None and measurement_id not in seen:
            measurement_id = None
            unverified += 1
        evidence.append({"measurement_id": measurement_id, "note": item.note.strip()})
    return evidence, unverified


def _stop_text(response: Any) -> str:
    """Meldung, wenn das Modell aus einem anderen Grund als „fertig“ aufgehört hat."""
    reason = response.stop_reason
    if reason == "max_tokens":
        return "Die Antwort war länger als max_tokens erlaubt ([agent] max_tokens erhöhen)."
    if reason == "refusal":
        details = getattr(response, "stop_details", None)
        category = getattr(details, "category", None) if details else None
        return f"Das Modell hat die Anfrage abgelehnt (Kategorie: {category or 'unbekannt'})."
    return f"Unerwarteter Abbruch der Antwort (stop_reason = {reason})."


def _api_error_text(err: anthropic.AnthropicError) -> str:
    """Verständliche Meldung zu einem Fehler der API."""
    if isinstance(err, anthropic.AuthenticationError):
        return (
            "Anmeldung bei der Claude API fehlgeschlagen. API-Schlüssel in der "
            "Umgebungsvariable ANTHROPIC_API_KEY prüfen (docs/agent.md, Einrichten)."
        )
    if isinstance(err, anthropic.RateLimitError):
        return "Die Claude API meldet zu viele Anfragen. Später erneut versuchen."
    if isinstance(err, anthropic.APIConnectionError):
        return "Keine Verbindung zur Claude API (Internet oder Proxy prüfen)."
    if isinstance(err, anthropic.APIStatusError):
        return f"Fehler der Claude API ({err.status_code}): {err.message}"
    return f"Fehler der Claude API: {err}"
