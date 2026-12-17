"""Einstellungen des KI-Agenten: Abschnitt ``[agent]`` der Konfiguration (``docs/agent.md``).

Anbieter, Modell, Gründlichkeit, Grenzen und Preise stehen hier und nicht im
Code der Schleife. Wer einen anderen Anbieter oder ein anderes Modell
ausprobieren will, ändert nur die Konfiguration (oder ``--provider`` und
``--model`` auf der Kommandozeile).
"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Effort = Literal["low", "medium", "high", "xhigh", "max"]
"""Gründlichkeit des Modells (``output_config.effort`` bei Claude, ``reasoning_effort`` sonst)."""

ProviderName = Literal["gemini", "mistral", "groq", "deepseek", "openrouter", "ollama", "anthropic"]
"""Anbieter, die RootPing kennt (ADR-018)."""

ResponseFormat = Literal["json_schema", "json_object", "none"]
"""Wie OpenAI-kompatible Anbieter um JSON gebeten werden (``response_format``)."""


@dataclass(frozen=True)
class ProviderPreset:
    """Feste Angaben zu einem Anbieter.

    Attributes:
        label: Name für Menschen.
        base_url: Adresse der OpenAI-kompatiblen Schnittstelle (leer bei Claude).
        api_key_env: Umgebungsvariable mit dem Schlüssel (leer = kein Schlüssel nötig).
        model: Standardmodell; leer = muss in ``[agent] model`` stehen.
        effort: Ob der Anbieter ``reasoning_effort`` versteht.
        key_url: Wo man einen Schlüssel bekommt.
        free: Ob es eine kostenlose Stufe gibt.
        max_rows: Obergrenze für ``[agent] max_rows`` (0 = keine), wegen enger
            Token-Limits der Gratis-Stufe.
        max_tokens: Obergrenze für ``[agent] max_tokens`` (0 = keine), aus demselben Grund.
        json_with_tools: Ob der Dienst ``response_format`` zusammen mit Werkzeugen
            erlaubt. Wenn nicht, steht das Schema nur im System-Prompt.
    """

    label: str
    base_url: str
    api_key_env: str
    model: str
    effort: bool
    key_url: str
    free: bool
    max_rows: int = 0
    max_tokens: int = 0
    json_with_tools: bool = True


PRESETS: dict[str, ProviderPreset] = {
    "mistral": ProviderPreset(
        label="Mistral",
        base_url="https://api.mistral.ai/v1",
        api_key_env="MISTRAL_API_KEY",
        model="mistral-small-latest",
        effort=False,
        key_url="https://console.mistral.ai/api-keys",
        # Seit Ende 2026 enthält der kostenlose Modus keine API mehr (HTTP 402,
        # docs.mistral.ai, "Usage and limits"); API nur mit Guthaben oder Abo.
        free=False,
        max_rows=30,  # Gratis-Kontingente zählen Tokens; kleinere Werkzeug-Antworten
    ),
    "gemini": ProviderPreset(
        label="Google Gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        api_key_env="GEMINI_API_KEY",
        model="gemini-3.8-flash",
        effort=True,
        key_url="https://aistudio.google.com/apikey",
        free=True,
        max_rows=30,  # Gratis-Kontingente zählen Tokens; kleinere Werkzeug-Antworten
    ),
    "groq": ProviderPreset(
        label="Groq",
        base_url="https://api.groq.com/openai/v1",
        api_key_env="GROQ_API_KEY",
        model="openai/gpt-oss-120b",
        effort=True,
        key_url="https://console.groq.com/keys",
        free=True,
        # Gratis-Stufe: 8 000 Tokens pro Minute; eine Anfrage darf samt max_tokens
        # nicht größer sein. Reicht nur für kurze Diagnosen (docs/agent.md).
        max_rows=15,
        max_tokens=2048,
        # Groq: "json mode cannot be combined with tool/function calling" (HTTP 400).
        json_with_tools=False,
    ),
    "deepseek": ProviderPreset(
        label="DeepSeek",
        base_url="https://api.deepseek.com",
        api_key_env="DEEPSEEK_API_KEY",
        model="deepseek-flash",
        effort=False,
        key_url="https://platform.deepseek.com/api_keys",
        # Kein Gratis-Kontingent, aber sehr günstig (Guthaben aufladen): eine
        # Diagnose mit rund 60 000 Tokens kostet etwa 1 bis 2 Cent (Stand 12/2026).
        free=False,
        max_rows=30,
    ),
    "openrouter": ProviderPreset(
        label="OpenRouter",
        base_url="https://openrouter.ai/api/v1",
        api_key_env="OPENROUTER_API_KEY",
        model="",
        effort=False,
        key_url="https://openrouter.ai/keys",
        free=True,
        max_rows=30,  # Gratis-Kontingente zählen Tokens; kleinere Werkzeug-Antworten
    ),
    "ollama": ProviderPreset(
        label="Ollama (lokal)",
        base_url="http://localhost:11434/v1",
        api_key_env="",
        model="",
        effort=False,
        key_url="https://ollama.com/download",
        free=True,
    ),
    "anthropic": ProviderPreset(
        label="Anthropic Claude",
        base_url="",
        api_key_env="ANTHROPIC_API_KEY",
        model="claude-opus-5-5",
        effort=True,
        key_url="https://platform.claude.com",
        free=False,
    ),
}
"""Anbieter mit Adresse, Schlüssel und Standardmodell (Stand 17.12.2026).

Standard ist DeepSeek: kostenpflichtig, aber etwa 1 bis 2 Cent pro Diagnose,
und ohne die engen Limits der Gratis-Stufen. Die Gratis-Stufen reichten in
den Labor-Läufen am 09.12.2026 nicht: Groq erlaubt 8 000 Tokens pro Minute
(eine Anfrage des Agenten ist größer), Gemini war nach einer Diagnose
erschöpft, Mistral hat im kostenlosen Modus keine API mehr. Sie bleiben
wählbar (ADR-018).

Modellnamen ändern sich; das Standardmodell lässt sich mit ``[agent] model``
oder ``--model`` überschreiben. OpenRouter und Ollama haben kein Standardmodell,
weil das Angebot dort ständig wechselt bzw. vom eigenen Rechner abhängt.
"""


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
    # DeepSeek berechnet keinen Cache-Schreibzugriff; Preise der Hauptzeit (teurer als nachts).
    "deepseek-flash": ModelPrice(input=0.3, output=1.2, cache_write=0.3, cache_read=0.006),
}
"""Preisliste von Anthropic, abgerufen am 08.12.2026 (platform.claude.com, „Pricing“),
und von DeepSeek, abgerufen am 17.12.2026 (api-docs.deepseek.com, „Models & Pricing“).

Haiku 5.5: Preise für Anfragen bis 100 000 Tokens; größere Anfragen kommen
bei RootPing nicht vor.
"""


class AgentSettings(BaseModel):
    """Abschnitt ``[agent]``: Anbieter, Modell, Grenzen und Kosten des KI-Agenten.

    Attributes:
        provider: Anbieter (:data:`PRESETS`). Standard ist DeepSeek: günstig und
            ohne enge Limits; die Gratis-Stufen reichen für den Agenten nicht (ADR-018).
        model: Modell-ID beim Anbieter; leer = Standardmodell des Anbieters.
        base_url: Andere Adresse der OpenAI-kompatiblen Schnittstelle (z. B.
            Ollama auf einem anderen Rechner); leer = Adresse des Anbieters.
        api_key_env: Andere Umgebungsvariable für den Schlüssel; leer = die des Anbieters.
        response_format: Wie OpenAI-kompatible Anbieter um JSON gebeten werden.
            ``json_schema`` (Standard) gibt das Schema mit; ``json_object`` oder
            ``none`` für Modelle, die das nicht können. Das Schema steht dann
            nur im Prompt, geprüft wird die Antwort immer.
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

    provider: ProviderName = "deepseek"
    model: str = ""
    base_url: str = ""
    api_key_env: str = ""
    response_format: ResponseFormat = "json_schema"
    effort: Effort = "high"
    max_tool_calls: int = Field(default=12, ge=0, le=50)
    max_tokens: int = Field(default=16000, ge=1024, le=64000)
    timeout_seconds: float = Field(default=300, gt=0)
    max_rows: int = Field(default=100, ge=10, le=1000)
    daily_budget_usd: float = Field(default=2.0, ge=0)
    eval_budget_usd: float = Field(default=5.0, ge=0)
    prices: dict[str, ModelPrice] = Field(default_factory=lambda: dict(DEFAULT_PRICES))

    @property
    def preset(self) -> ProviderPreset:
        """Feste Angaben des gewählten Anbieters."""
        return PRESETS[self.provider]

    @property
    def effective_max_rows(self) -> int:
        """``max_rows``, begrenzt durch den Anbieter."""
        cap = self.preset.max_rows
        return min(self.max_rows, cap) if cap else self.max_rows

    @property
    def effective_max_tokens(self) -> int:
        """``max_tokens``, begrenzt durch den Anbieter."""
        cap = self.preset.max_tokens
        return min(self.max_tokens, cap) if cap else self.max_tokens

    def resolved_model(self, override: str | None = None) -> str:
        """Modell für eine Diagnose: ``--model``, sonst ``[agent] model``, sonst Standard.

        Raises:
            ValueError: Der Anbieter hat kein Standardmodell und keins ist gesetzt.
        """
        model = override or self.model or self.preset.model
        if not model:
            raise ValueError(
                f"Für {self.preset.label} gibt es kein Standardmodell: "
                "[agent] model oder --model setzen (docs/agent.md, Anbieter)."
            )
        return model
