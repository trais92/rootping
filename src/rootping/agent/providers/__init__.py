"""Anbieter von Sprachmodellen für den Agenten (ADR-018).

Welcher Anbieter benutzt wird, steht in ``[agent] provider`` (oder
``--provider``). Standard ist DeepSeek (günstig, kostenpflichtig). Zur Auswahl:

=============  ===========================================  =====================
Anbieter       Schnittstelle                                Schlüssel
=============  ===========================================  =====================
``deepseek``   OpenAI-kompatibel (``openai_compat.py``)      ``DEEPSEEK_API_KEY``
``gemini``     OpenAI-kompatibel                             ``GEMINI_API_KEY``
``mistral``    OpenAI-kompatibel                             ``MISTRAL_API_KEY``
``groq``       OpenAI-kompatibel                             ``GROQ_API_KEY``
``openrouter`` OpenAI-kompatibel                             ``OPENROUTER_API_KEY``
``ollama``     OpenAI-kompatibel, lokal                      keiner
``anthropic``  Messages API über das SDK (``claude.py``)     ``ANTHROPIC_API_KEY``
=============  ===========================================  =====================

Adressen und Standardmodelle stehen in :data:`rootping.agent.settings.PRESETS`.
Ein weiterer OpenAI-kompatibler Dienst braucht nur einen Eintrag dort (und im
``Literal`` :data:`~rootping.agent.settings.ProviderName`).
"""

from rootping.agent.providers.base import (
    Chat,
    Provider,
    ProviderError,
    TokenUsage,
    ToolResult,
    ToolUse,
    Turn,
)
from rootping.agent.settings import PRESETS, AgentSettings

__all__ = [
    "Chat",
    "Provider",
    "ProviderError",
    "TokenUsage",
    "ToolResult",
    "ToolUse",
    "Turn",
    "create_provider",
    "select",
]


def create_provider(settings: AgentSettings) -> Provider:
    """Legt den Anbieter aus ``[agent]`` an und prüft vorher die Zugangsdaten.

    Raises:
        ProviderError: Schlüssel fehlt (mit Hinweis, wo es einen gibt).
    """
    if settings.provider == "anthropic":
        from rootping.agent.providers.claude import ClaudeProvider, create_client

        return ClaudeProvider(create_client(), settings)
    from rootping.agent.providers.openai_compat import OpenAICompatibleProvider

    provider = OpenAICompatibleProvider(settings.provider, settings.preset, settings)
    provider.check_key()
    return provider


def select(
    settings: AgentSettings, provider: str | None, model: str | None = None
) -> AgentSettings:
    """``[agent]`` mit anderem Anbieter (``--provider``) und Modell (``--model``).

    Beim Wechsel des Anbieters gilt dessen Standardmodell, außer ``model`` ist gesetzt;
    ``base_url`` und ``api_key_env`` aus der Konfiguration gelten dann nicht mehr.

    Raises:
        ProviderError: Unbekannter Anbieter oder kein Modell bestimmbar.
    """
    update: dict[str, str] = {}
    if provider and provider != settings.provider:
        if provider not in PRESETS:
            raise ProviderError(
                f"Unbekannter Anbieter {provider!r}. Möglich: {', '.join(PRESETS)}."
            )
        update = {"provider": provider, "model": "", "base_url": "", "api_key_env": ""}
    if model:
        update["model"] = model
    chosen = settings.model_copy(update=update) if update else settings
    try:
        chosen.resolved_model()
    except ValueError as err:
        raise ProviderError(str(err)) from err
    return chosen
