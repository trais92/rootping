"""Einstellungen des KI-Agenten: Abschnitt ``[agent]`` der Konfiguration (``docs/agent.md``).

Modell, Gründlichkeit, Grenzen und Preise stehen hier und nicht im Code der
Schleife. Wer ein anderes Modell ausprobieren will, ändert nur die
Konfiguration (oder ``--model`` auf der Kommandozeile).
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Effort = Literal["low", "medium", "high", "xhigh", "max"]
"""Gründlichkeit des Modells (``output_config.effort`` der Messages API)."""


class ModelPrice(BaseModel):
    """Preis eines Modells in US-Dollar pro Million Tokens.

    Attributes:
        input: Normale Eingabe-Tokens.
        output: Ausgabe-Tokens (einschließlich Nachdenken).
        cache_write: Eingabe, die in den Prompt-Cache geschrieben wird (5 Minuten).
        cache_read: Eingabe, die aus dem Prompt-Cache gelesen wird.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    input: float = Field(ge=0)
    output: float = Field(ge=0)
    cache_write: float = Field(ge=0)
    cache_read: float = Field(ge=0)


DEFAULT_PRICES: dict[str, ModelPrice] = {
    "claude-opus-5-5": ModelPrice(input=4.0, output=20.0, cache_write=5.0, cache_read=0.2),
    "claude-sonnet-5-5": ModelPrice(input=2.0, output=10.0, cache_write=2.5, cache_read=0.1),
    "claude-haiku-5-5": ModelPrice(input=0.1, output=0.5, cache_write=0.125, cache_read=0.01),
}
"""Preisliste von Anthropic, abgerufen am 08.12.2026 (platform.claude.com, „Pricing“).

Haiku 5.5: Preise für Anfragen bis 100 000 Tokens; größere Anfragen kommen
bei RootPing nicht vor.
"""


class AgentSettings(BaseModel):
    """Abschnitt ``[agent]``: Modell, Grenzen und Kosten des KI-Agenten.

    Attributes:
        model: Modell-ID der Messages API.
        effort: Gründlichkeit (``low`` bis ``max``). ``high`` lohnt sich für
            eine Diagnose, die mehrere Messreihen gegeneinander abwägt.
        max_tool_calls: Höchstzahl Werkzeugaufrufe pro Diagnose. Danach muss der
            Agent mit dem antworten, was er hat.
        max_tokens: Höchstzahl Ausgabe-Tokens pro Anfrage an die API.
        timeout_seconds: Wartezeit pro Anfrage an die API.
        max_rows: Höchstzahl Messrunden, die ein Werkzeugaufruf zurückgibt.
            Begrenzt, wie viel der Agent auf einmal liest (Kosten).
        daily_budget_usd: Höchstbetrag pro Tag für Diagnosen in einer
            Datenbank (``rootping diagnose``). 0 = kein Limit.
        eval_budget_usd: Höchstbetrag für einen Auswertungslauf im Labor
            (``rootping lab agent``). 0 = kein Limit.
        prices: Preise je Modell. Fehlt ein Modell, werden keine Kosten
            berechnet und die Budgets greifen nicht.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    model: str = "claude-opus-5-5"
    effort: Effort = "high"
    max_tool_calls: int = Field(default=12, ge=0, le=50)
    max_tokens: int = Field(default=16000, ge=1024, le=64000)
    timeout_seconds: float = Field(default=300, gt=0)
    max_rows: int = Field(default=100, ge=10, le=1000)
    daily_budget_usd: float = Field(default=2.0, ge=0)
    eval_budget_usd: float = Field(default=5.0, ge=0)
    prices: dict[str, ModelPrice] = Field(default_factory=lambda: dict(DEFAULT_PRICES))
