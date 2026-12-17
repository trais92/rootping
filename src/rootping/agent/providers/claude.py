"""Anbieter Anthropic Claude über die Messages API (ADR-008, ADR-017).

Nutzt das offizielle SDK ``anthropic``. Besonderheiten gegenüber anderen
Anbietern:

- strukturierte Ausgabe über ``output_config.format`` mit dem JSON-Schema der
  Antwort, Gründlichkeit über ``output_config.effort``;
- automatisches Prompt-Caching (``cache_control`` auf oberster Ebene): Jede
  Anfrage liest den Verlauf der vorigen aus dem Cache und zahlt dafür nur
  einen Bruchteil;
- die Antwort des Modells wird unverändert angehängt (auch Denk-Blöcke), weil
  das Modell sie in der nächsten Anfrage genau so braucht.

Zugangsdaten sucht das SDK selbst (``ANTHROPIC_API_KEY`` oder ``ant auth login``).
Für Tests lässt sich der Client ersetzen: Alles mit ``messages.create`` wie im
SDK funktioniert.
"""

from dataclasses import dataclass, field
from typing import Any

import anthropic

from rootping.agent.providers.base import ProviderError, TokenUsage, ToolResult, ToolUse, Turn
from rootping.agent.settings import AgentSettings

SETUP_HINT = (
    "Keine Zugangsdaten für die Claude API gefunden. Entweder 'ant auth login' "
    "ausführen oder einen API-Schlüssel in der Umgebungsvariable ANTHROPIC_API_KEY "
    "setzen (docs/agent.md, Anbieter)."
)
"""Meldung, wenn das SDK keine Zugangsdaten findet."""

_STOPS = {
    "tool_use": "tool_use",
    "end_turn": "end",
    "max_tokens": "max_tokens",
    "refusal": "refusal",
}


def create_client() -> anthropic.Anthropic:
    """Legt den SDK-Client an und prüft vorher, dass es Zugangsdaten gibt.

    Ohne diese Prüfung scheitert erst die erste Anfrage, und das mit einem
    wenig hilfreichen ``TypeError``.

    Raises:
        ProviderError: Das SDK findet weder Schlüssel noch Token noch Profil.
    """
    try:
        client = anthropic.Anthropic()
    except anthropic.AnthropicError as err:
        raise ProviderError(f"{SETUP_HINT} ({err})") from err
    if not (client.api_key or client.auth_token or client.credentials):
        raise ProviderError(SETUP_HINT)
    return client


@dataclass
class ClaudeProvider:
    """Claude über die Messages API.

    Attributes:
        client: SDK-Client (oder Test-Double mit ``messages.create``).
        settings: Abschnitt ``[agent]`` (Effort, max_tokens, Zeitlimit).
    """

    client: Any
    settings: AgentSettings = field(default_factory=AgentSettings)
    name: str = "anthropic"

    @property
    def sdk(self) -> str:
        """SDK und Version."""
        return f"anthropic {anthropic.__version__}"

    def start(
        self,
        *,
        model: str,
        system: str,
        first_message: str,
        tools: list[dict[str, Any]],
        answer_schema: dict[str, Any],
    ) -> ClaudeChat:
        """Beginnt ein Gespräch (siehe :class:`~rootping.agent.providers.base.Provider`)."""
        request: dict[str, Any] = {
            "model": model,
            "max_tokens": self.settings.effective_max_tokens,
            "system": [{"type": "text", "text": system}],
            "tools": tools,
            "output_config": {
                "effort": self.settings.effort,
                "format": {"type": "json_schema", "schema": answer_schema},
            },
            "cache_control": {"type": "ephemeral"},
            "timeout": self.settings.timeout_seconds,
        }
        return ClaudeChat(self.client, request, [{"role": "user", "content": first_message}])


@dataclass
class ClaudeChat:
    """Ein Gespräch über die Messages API.

    Attributes:
        client: SDK-Client.
        request: Feste Teile jeder Anfrage (Modell, System, Werkzeuge, …).
        messages: Verlauf im Format der Messages API.
    """

    client: Any
    request: dict[str, Any]
    messages: list[dict[str, Any]]

    def send(self, *, force_answer: bool) -> Turn:
        """Stellt die nächste Anfrage; ``force_answer`` setzt ``tool_choice = none``."""
        request = {**self.request, "messages": self.messages}
        if force_answer:
            request["tool_choice"] = {"type": "none"}
        try:
            response = self.client.messages.create(**request)
        except anthropic.AnthropicError as err:
            raise ProviderError(api_error_text(err)) from err
        content = response.content
        if response.stop_reason == "tool_use":
            self.messages.append({"role": "assistant", "content": content})
        stop = _STOPS.get(response.stop_reason, "other")
        detail = None
        if stop == "refusal":
            details = getattr(response, "stop_details", None)
            detail = getattr(details, "category", None) if details else None
        elif stop == "other":
            detail = str(response.stop_reason)
        u = response.usage
        return Turn(
            stop=stop,  # type: ignore[arg-type]  # Werte aus _STOPS
            tool_uses=[
                ToolUse(block.id, block.name, dict(block.input))
                for block in content
                if block.type == "tool_use"
            ],
            text="".join(block.text for block in content if block.type == "text").strip(),
            usage=TokenUsage(
                u.input_tokens or 0,
                u.cache_creation_input_tokens or 0,
                u.cache_read_input_tokens or 0,
                u.output_tokens or 0,
            ),
            served_model=getattr(response, "model", None),
            detail=detail,
        )

    def add_results(self, results: list[ToolResult], note: str | None) -> None:
        """Alle Ergebnisse gehen in **einer** Nachricht zurück, der Hinweis als Text dahinter."""
        content: list[dict[str, Any]] = [
            {
                "type": "tool_result",
                "tool_use_id": r.tool_use.id,
                "content": r.text,
                "is_error": r.is_error,
            }
            for r in results
        ]
        if note:
            content.append({"type": "text", "text": note})
        self.messages.append({"role": "user", "content": content})


def api_error_text(err: anthropic.AnthropicError) -> str:
    """Verständliche Meldung zu einem Fehler der Claude API."""
    if isinstance(err, anthropic.AuthenticationError):
        return (
            "Anmeldung bei der Claude API fehlgeschlagen. API-Schlüssel in der "
            "Umgebungsvariable ANTHROPIC_API_KEY prüfen (docs/agent.md, Anbieter)."
        )
    if isinstance(err, anthropic.RateLimitError):
        return "Die Claude API meldet zu viele Anfragen. Später erneut versuchen."
    if isinstance(err, anthropic.APIConnectionError):
        return "Keine Verbindung zur Claude API (Internet oder Proxy prüfen)."
    if isinstance(err, anthropic.APIStatusError):
        return f"Fehler der Claude API ({err.status_code}): {err.message}"
    return f"Fehler der Claude API: {err}"
