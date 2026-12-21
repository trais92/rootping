"""Gemeinsame Schnittstelle aller Anbieter (ADR-018).

Die Schleife in ``agent/loop.py`` kennt keinen Anbieter. Sie spricht mit einem
:class:`Provider`, der ein :class:`Chat` startet, und bekommt pro Anfrage einen
:class:`Turn` zurück: Werkzeugaufrufe oder die fertige Antwort, dazu Tokens und
den Grund, warum das Modell aufgehört hat. Wie die Nachrichten beim Anbieter
aussehen (Messages API von Anthropic, Chat Completions bei OpenAI-kompatiblen
Diensten), bleibt im jeweiligen Modul.

Ein neuer Anbieter mit einer ganz anderen Schnittstelle braucht nur eine
Klasse mit ``start`` und eine Chat-Klasse mit ``send`` und ``add_results``.
"""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from rootping.agent.settings import ModelPrice

Stop = Literal["tool_use", "end", "max_tokens", "refusal", "other"]
"""Warum das Modell aufgehört hat, vereinheitlicht über alle Anbieter."""


class ProviderError(Exception):
    """Fehler beim Anbieter (Anmeldung, Netz, Limit). Die Meldung ist für Menschen geschrieben."""


@dataclass(frozen=True)
class TokenUsage:
    """Verbrauchte Tokens, nach Art getrennt (verschiedene Preise).

    Anbieter ohne Prompt-Cache melden nur ``input`` und ``output``.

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

    def __add__(self, other: TokenUsage) -> TokenUsage:
        """Summe zweier Verbräuche."""
        return TokenUsage(
            self.input + other.input,
            self.cache_write + other.cache_write,
            self.cache_read + other.cache_read,
            self.output + other.output,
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


@dataclass(frozen=True)
class ToolUse:
    """Ein Werkzeugaufruf des Modells.

    Attributes:
        id: Kennung des Aufrufs (für die Antwort an das Modell).
        name: Name des Werkzeugs.
        input: Eingaben; bei unlesbarem JSON leer, dann steht der Fehler in ``error``.
        error: Warum die Eingaben nicht lesbar waren, sonst ``None``.
    """

    id: str
    name: str
    input: dict[str, Any]
    error: str | None = None


@dataclass(frozen=True)
class Turn:
    """Eine Antwort des Modells auf eine Anfrage.

    Attributes:
        stop: Warum das Modell aufgehört hat.
        tool_uses: Werkzeugaufrufe (bei ``stop == "tool_use"``).
        text: Text der Antwort (bei ``stop == "end"`` das JSON der Diagnose).
        usage: Tokens dieser einen Anfrage.
        served_model: Modell, das der Anbieter tatsächlich benutzt hat.
        detail: Zusatz zum Abbruchgrund (z. B. Kategorie einer Ablehnung).
    """

    stop: Stop
    tool_uses: list[ToolUse] = field(default_factory=list[ToolUse])
    text: str = ""
    usage: TokenUsage = TokenUsage()
    served_model: str | None = None
    detail: str | None = None


@dataclass(frozen=True)
class ToolResult:
    """Ergebnis eines Werkzeugaufrufs für die nächste Anfrage.

    Attributes:
        tool_use: Der Aufruf, zu dem das Ergebnis gehört.
        text: Ergebnis als JSON oder Fehlermeldung.
        is_error: Ob es ein Fehler ist.
    """

    tool_use: ToolUse
    text: str
    is_error: bool


class Chat(Protocol):
    """Ein laufendes Gespräch mit dem Modell über eine Diagnose."""

    def send(self, *, force_answer: bool) -> Turn:
        """Stellt die nächste Anfrage.

        Args:
            force_answer: Keine Werkzeuge mehr erlauben; das Modell muss antworten.

        Raises:
            ProviderError: Anmeldung, Netz, Limit oder anderer Fehler beim Anbieter.
        """
        ...

    def add_results(self, results: list[ToolResult], note: str | None) -> None:
        """Hängt die Ergebnisse der Werkzeugaufrufe (und einen Hinweis) an das Gespräch."""
        ...


class Provider(Protocol):
    """Ein Anbieter von Sprachmodellen (Claude, Gemini, Groq, …)."""

    name: str
    """Kurzname wie in ``[agent] provider``."""

    @property
    def sdk(self) -> str:
        """Bibliothek und Version für ``diagnoses.details`` (z. B. ``anthropic 2.15.0``)."""
        ...

    def start(
        self,
        *,
        model: str,
        system: str,
        first_message: str,
        tools: list[dict[str, Any]],
        answer_schema: dict[str, Any],
    ) -> Chat:
        """Beginnt ein Gespräch.

        Args:
            model: Modell-ID beim Anbieter.
            system: System-Prompt.
            first_message: Erste Nachricht (Störung und Kennzahlen).
            tools: Werkzeuge im Format von ``Toolbox.definitions`` (Name,
                Beschreibung, ``input_schema``); der Anbieter übersetzt sie.
            answer_schema: JSON-Schema der Antwort (``answer.output_schema``).
        """
        ...
