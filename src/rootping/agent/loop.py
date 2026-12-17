"""Die Agent-Schleife: Anbieter, Werkzeuge, strukturierte Antwort (ADR-008, ADR-017, ADR-018).

Ablauf einer Diagnose (:func:`diagnose`):

1. Störung, Diagnose-Fenster und Kennzahlen je Messreihe aus der Lese-Schicht
   holen und als erste Nachricht schicken (``prompt.incident_message``).
2. Schleife: Anfrage an den Anbieter. Will das Modell Werkzeuge benutzen,
   führt der :class:`~rootping.agent.toolbox.Toolbox` sie aus, und alle
   Ergebnisse gehen zusammen zurück.
3. Ist die Höchstzahl Werkzeugaufrufe erreicht, muss das Modell mit der
   nächsten Anfrage antworten (keine Werkzeuge mehr erlaubt).
4. Die letzte Antwort ist JSON nach ``answer.output_schema`` und wird mit
   Pydantic geprüft.

Die Schleife kennt keinen Anbieter: Sie spricht mit einem
:class:`~rootping.agent.providers.Provider` (DeepSeek, Gemini, Claude, …).
Sie schreibt nichts in die Datenbank, sondern gibt eine fertige
:class:`~rootping.analysis.model.Diagnosis` zurück; speichern tut der Aufrufer
(``rootping diagnose`` bzw. ``rootping lab agent``).
"""

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from rootping import tools
from rootping.agent.answer import AgentAnswer, output_schema
from rootping.agent.prompt import PROMPT_VERSION, SYSTEM_PROMPT, incident_message
from rootping.agent.providers import Provider, ProviderError, TokenUsage, ToolResult, Turn
from rootping.agent.toolbox import Mode, Toolbox
from rootping.analysis.model import Diagnosis, Source
from rootping.config import Settings
from rootping.probes.base import Probe
from rootping.storage import Storage
from rootping.timeutil import utc_now

__all__ = ["AgentError", "AgentResult", "TokenUsage", "diagnose"]

LIMIT_NOTE = (
    "The tool limit for this diagnosis is reached. Do not call more tools; "
    "give your final diagnosis now with the data you have."
)
"""Hinweis an das Modell, wenn :attr:`AgentSettings.max_tool_calls` erreicht ist."""

MAX_REQUESTS_EXTRA = 3
"""So viele Anfragen mehr als Werkzeugaufrufe sind erlaubt (Sicherung gegen Endlosschleifen)."""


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
    provider: Provider,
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
        provider: Anbieter (``providers.create_provider`` oder Test-Double).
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
        AgentError: Störung unbekannt, Fehler beim Anbieter, Abbruch durch das
            Modell oder ungültige Antwort.
    """
    agent = settings.agent
    try:
        model = agent.resolved_model(model)
    except ValueError as err:
        raise AgentError(str(err)) from err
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
        max_rows=agent.effective_max_rows,
        probes=probes if mode is Mode.OPERATION else (),
    )
    trigger_id = detail.incident.trigger.get("measurement_id")
    if isinstance(trigger_id, int):
        toolbox.seen_measurement_ids.add(trigger_id)

    usage = TokenUsage()
    requests = 0
    limit_reached = False
    try:
        chat = provider.start(
            model=model,
            system=SYSTEM_PROMPT,
            first_message=incident_message(
                detail, stats, settings.thresholds, live_tools=toolbox.live
            ),
            tools=toolbox.definitions(),
            answer_schema=output_schema(),
        )
        while True:
            if requests >= agent.max_tool_calls + MAX_REQUESTS_EXTRA:
                raise AgentError(
                    f"Abbruch nach {requests} Anfragen ohne Antwort.", usage.cost(price)
                )
            turn = chat.send(force_answer=limit_reached)
            requests += 1
            usage = usage + turn.usage
            if turn.stop != "tool_use":
                break
            results = []
            for use in turn.tool_uses:
                if use.error:
                    results.append(ToolResult(use, f"Invalid tool input: {use.error}", True))
                    continue
                text, is_error = toolbox.run(use.name, use.input)
                results.append(ToolResult(use, text, is_error))
            note = None
            if len(toolbox.calls) >= agent.max_tool_calls:
                limit_reached = True
                note = LIMIT_NOTE
            chat.add_results(results, note)
    except ProviderError as err:
        raise AgentError(str(err), usage.cost(price)) from err

    if turn.stop != "end":
        raise AgentError(_stop_text(turn), usage.cost(price))
    answer = _parse_answer(turn.text, usage.cost(price))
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
            "provider": provider.name,
            "mode": mode.value,
            "effort": agent.effort,
            "served_model": turn.served_model or model,
            "sdk": provider.sdk,
            "api_requests": requests,
            "tool_limit_reached": limit_reached,
            "tool_calls": [call.as_dict() for call in toolbox.calls],
            "usage": usage.as_dict(),
            "unverified_evidence": unverified,
        },
    )
    return AgentResult(diagnosis=diagnosis, answer=answer)


def _parse_answer(text: str, cost: float | None) -> AgentAnswer:
    """Liest die JSON-Antwort und prüft sie."""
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


def _stop_text(turn: Turn) -> str:
    """Meldung, wenn das Modell aus einem anderen Grund als „fertig“ aufgehört hat."""
    if turn.stop == "max_tokens":
        return "Die Antwort war länger als max_tokens erlaubt ([agent] max_tokens erhöhen)."
    if turn.stop == "refusal":
        return f"Das Modell hat die Anfrage abgelehnt (Kategorie: {turn.detail or 'unbekannt'})."
    return f"Unerwarteter Abbruch der Antwort (Grund: {turn.detail or turn.stop})."
