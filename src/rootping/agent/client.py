"""API-Client für den Agenten anlegen und vorher prüfen, ob Zugangsdaten da sind.

Das Anthropic-SDK sucht die Zugangsdaten selbst: Umgebungsvariable
``ANTHROPIC_API_KEY`` (oder ``ANTHROPIC_AUTH_TOKEN``) oder ein Profil aus
``ant auth login``. Findet es nichts, scheitert erst die erste Anfrage, und das
mit einem wenig hilfreichen ``TypeError``. :func:`create_client` prüft das
vorher und gibt eine Meldung mit Abhilfe (``docs/agent.md``, „Einrichten“).
"""

import anthropic

from rootping.agent.loop import AgentError

SETUP_HINT = (
    "Keine Zugangsdaten für die Claude API gefunden. Entweder 'ant auth login' "
    "ausführen oder einen API-Schlüssel in der Umgebungsvariable ANTHROPIC_API_KEY "
    "setzen (docs/agent.md, Einrichten)."
)
"""Meldung, wenn das SDK keine Zugangsdaten findet."""


def create_client() -> anthropic.Anthropic:
    """Legt den Client an (Zugangsdaten wie im SDK üblich) und prüft, dass es welche gibt.

    Raises:
        AgentError: Das SDK findet weder Schlüssel noch Token noch Profil.
    """
    try:
        client = anthropic.Anthropic()
    except anthropic.AnthropicError as err:
        raise AgentError(f"{SETUP_HINT} ({err})") from err
    if not (client.api_key or client.auth_token or client.credentials):
        raise AgentError(SETUP_HINT)
    return client
