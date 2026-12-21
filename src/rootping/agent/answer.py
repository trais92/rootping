"""Die Antwort des Agenten: festes JSON-Schema für die API und Prüfung mit Pydantic.

Die Messages API erzwingt mit ``output_config.format`` (strukturierte Ausgabe),
dass die letzte Antwort genau diesem Schema folgt (ADR-008). Pydantic prüft
sie danach noch einmal, auch Dinge, die das Schema nicht ausdrücken kann
(Sicherheit zwischen 0 und 1, keine doppelte Schicht).

Das Schema steht bewusst ausgeschrieben da und wird nicht aus dem Modell
erzeugt: So sieht man genau, was an die API geht. Ein Test prüft, dass
Schema und Modell dieselben Felder haben.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from rootping.analysis.model import Layer

CAUSE_LAYERS = [Layer.HEIMNETZ, Layer.PROVIDER, Layer.ZIEL, Layer.DNS]
"""Schichten, die eine Ursache sein können (für ``other_layers``)."""


class Evidence(BaseModel):
    """Ein Beleg: ein Satz, wenn möglich mit der Nummer der Messrunde.

    Attributes:
        measurement_id: Nummer der Messrunde (``id`` aus den Werkzeugen) oder ``None``.
        note: Was die Runde zeigt, mit Zahlen.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    measurement_id: int | None
    note: str = Field(min_length=1)


class AgentAnswer(BaseModel):
    """Diagnose des Agenten, wie sie die API liefert.

    Attributes:
        layer: Hauptursache. Bei mehreren Ursachen die unterste Schicht.
        other_layers: Weitere, davon unabhängige Ursachen zur selben Zeit.
        cause: Ursache in einem Satz (englisch, wie die Weboberfläche).
        recommendation_steps: Ein bis vier konkrete Schritte.
        confidence: Wie sicher die Hauptursache stimmt (0 bis 1).
        evidence: Belege mit Zahlen.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    layer: Layer
    other_layers: list[Layer]
    cause: str = Field(min_length=1)
    recommendation_steps: list[str]
    confidence: float = Field(ge=0, le=1)
    evidence: list[Evidence]

    @field_validator("other_layers")
    @classmethod
    def _only_causes(cls, value: list[Layer]) -> list[Layer]:
        """Weitere Ursachen sind nur echte Schichten, ohne Wiederholung."""
        if any(layer not in CAUSE_LAYERS for layer in value):
            raise ValueError("other_layers darf nur heimnetz, provider, ziel oder dns enthalten")
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _no_duplicate_of_main(self) -> AgentAnswer:
        """Die Hauptursache steht nicht noch einmal in ``other_layers``."""
        if self.layer in self.other_layers:
            raise ValueError("other_layers wiederholt die Hauptursache")
        if self.layer not in CAUSE_LAYERS and self.other_layers:
            raise ValueError("ohne Ursache (keine_stoerung, unklar) keine weiteren Ursachen")
        return self


def output_schema() -> dict[str, Any]:
    """JSON-Schema der Antwort für ``output_config.format`` (strukturierte Ausgabe).

    Strukturierte Ausgabe verlangt ``additionalProperties: false`` und alle
    Felder in ``required``; Wertebereiche (0 bis 1) prüft danach Pydantic.
    """
    layers = [layer.value for layer in Layer]
    causes = [layer.value for layer in CAUSE_LAYERS]
    return {
        "type": "object",
        "properties": {
            "layer": {"type": "string", "enum": layers},
            "other_layers": {"type": "array", "items": {"type": "string", "enum": causes}},
            "cause": {"type": "string"},
            "recommendation_steps": {"type": "array", "items": {"type": "string"}},
            "confidence": {"type": "number"},
            "evidence": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "measurement_id": {"type": ["integer", "null"]},
                        "note": {"type": "string"},
                    },
                    "required": ["measurement_id", "note"],
                    "additionalProperties": False,
                },
            },
        },
        "required": [
            "layer",
            "other_layers",
            "cause",
            "recommendation_steps",
            "confidence",
            "evidence",
        ],
        "additionalProperties": False,
    }
