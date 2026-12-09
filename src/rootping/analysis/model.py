"""Datentypen der Auswertung: Messung, Ereignis, Störung, Diagnose und feste Wertelisten.

Die Klassen entsprechen den Tabellen ``measurements``, ``events``, ``incidents``
und ``diagnoses`` (``docs/datenmodell.md``). Sie sind unveränderlich
(``frozen``), damit kein Schritt der Auswertung versehentlich die Daten eines
anderen ändert. Feste Wertelisten sind ``StrEnum``: In der Datenbank stehen sie
als lesbarer Text, im Code prüft Python die erlaubten Werte.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


class Layer(StrEnum):
    """Ergebnis einer Diagnose: welche Schicht die (Haupt-)Ursache ist (``docs/diagnose.md``)."""

    HEIMNETZ = "heimnetz"
    """Problem zwischen Rechner und Router (WLAN, Kabel, Router selbst)."""
    PROVIDER = "provider"
    """Alle Internet-Ziele gestört, Router unauffällig: Anschluss, Provider oder VPN."""
    ZIEL = "ziel"
    """Nur einzelne Internet-Ziele gestört, die Leitung selbst ist sauber."""
    DNS = "dns"
    """Ping unauffällig, aber die Namensauflösung ist langsam oder fällt aus."""
    KEINE_STOERUNG = "keine_stoerung"
    """Nur ein kurzer Ausreißer, der schon wieder vorbei war."""
    UNKLAR = "unklar"
    """Die Messwerte reichen nicht für eine eindeutige Aussage."""


class Source(StrEnum):
    """Wer eine Diagnose erstellt hat (Spalte ``diagnoses.source``)."""

    RULES = "rules"
    """Die Regel-Baseline (``rootping.analysis.rules``)."""
    AGENT = "agent"
    """Der Claude-Agent (``rootping.agent``)."""


class EndReason(StrEnum):
    """Warum eine Störung beendet wurde (Spalte ``incidents.end_reason``)."""

    RESOLVED = "resolved"
    """Alle beteiligten Messungen waren lange genug wieder unauffällig."""
    GAP = "gap"
    """Messlücke (z. B. Ruhezustand): Was danach kommt, gehört nicht mehr dazu."""
    NETWORK_CHANGE = "network_change"
    """Anderes Netz oder VPN an/aus: Werte sind nicht mehr vergleichbar."""
    SERVICE_STOP = "service_stop"
    """Der Messdienst wurde beendet oder neu gestartet."""


class Assessment(StrEnum):
    """Bewertung einer einzelnen Messrunde (Stufe 1)."""

    CLEAN = "clean"
    """Alle Werte innerhalb der Schwellen."""
    ANOMALOUS = "anomalous"
    """Mindestens ein Wert über einer Schwelle oder ein Fehler."""
    UNKNOWN = "unknown"
    """Nicht bewertbar, z. B. ``probe_error`` (Programmfehler, keine Netzstörung)."""


@dataclass(frozen=True)
class Measurement:
    """Eine gespeicherte Messrunde (Zeile in ``measurements``).

    Attributes:
        id: Laufende Nummer in der Datenbank (0 in Tests ohne Datenbank).
        ts: Beginn der Runde (UTC).
        probe: Name der Probe, z. B. ``"ping_internet"``.
        target: Ziel, z. B. ``"1.1.1.1"``.
        ok: Hat die Messung grundsätzlich funktioniert?
        latency_ms: Mittlere Antwortzeit (Ping) bzw. Antwortzeit (DNS).
        loss_pct: Paketverlust in Prozent (nur Ping).
        jitter_ms: Schwankung der Antwortzeit (nur Ping).
        max_ms: Höchste Antwortzeit der Runde (nur Ping).
        error: Fester Fehlercode oder ``None``.
        context_id: Netzwerk-Kontext oder ``None`` ohne Netz.
    """

    id: int
    ts: datetime
    probe: str
    target: str
    ok: bool
    latency_ms: float | None = None
    loss_pct: float | None = None
    jitter_ms: float | None = None
    max_ms: float | None = None
    error: str | None = None
    context_id: int | None = None

    @property
    def stream(self) -> tuple[str, str]:
        """Messreihe, zu der die Runde gehört: (Probe, Ziel)."""
        return (self.probe, self.target)


@dataclass(frozen=True)
class Event:
    """Ein gespeichertes Ereignis (Zeile in ``events``), z. B. eine Messlücke.

    Attributes:
        id: Laufende Nummer in der Datenbank.
        ts: Zeitpunkt (UTC).
        type: Art, siehe ``rootping.storage.EventType``.
        context_id: Betroffener Netzwerk-Kontext oder ``None``.
    """

    id: int
    ts: datetime
    type: str
    context_id: int | None = None


@dataclass(frozen=True)
class Violation:
    """Ein Wert, der eine Schwelle überschreitet, oder ein Fehler.

    Attributes:
        metric: ``"latency_ms"``, ``"max_ms"``, ``"loss_pct"``, ``"jitter_ms"`` oder ``"error"``.
        value: Gemessener Wert; bei ``"error"`` der Fehlercode.
        threshold: Überschrittene Schwelle; bei ``"error"`` ``None``.
    """

    metric: str
    value: float | str
    threshold: float | None = None

    def as_dict(self) -> dict[str, Any]:
        """Gibt die Verletzung als JSON-taugliches Dictionary zurück (für ``trigger``)."""
        return {"metric": self.metric, "value": self.value, "threshold": self.threshold}


@dataclass(frozen=True)
class Incident:
    """Eine Störung (Zeile in ``incidents``).

    Attributes:
        id: Laufende Nummer in der Datenbank.
        start_ts: Erste auffällige Runde der auslösenden Messreihe.
        trigger: Was die Erkennung ausgelöst hat (siehe ``docs/erkennung.md``).
        context_id: Netzwerk-Kontext oder ``None``.
        end_ts: Ende oder ``None``, solange sie andauert.
        end_reason: Warum sie endete oder ``None``.
    """

    id: int
    start_ts: datetime
    trigger: dict[str, Any]
    context_id: int | None = None
    end_ts: datetime | None = None
    end_reason: EndReason | None = None


@dataclass(frozen=True)
class Diagnosis:
    """Eine Diagnose zu einer Störung (Zeile in ``diagnoses``).

    Attributes:
        incident_id: Zu welcher Störung.
        source: Regeln oder Agent.
        layer: Hauptursache.
        cause: Ursache in einem Satz.
        recommendation: Empfehlung in ein bis zwei Sätzen.
        confidence: Sicherheit 0 bis 1 oder ``None`` (siehe ``docs/erkennung.md``).
        evidence: Belege, je ``{"measurement_id": int | None, "note": str}``.
        other_layers: Weitere gleichzeitige Ursachen (die Regeln füllen das nie).
        duration_ms: Dauer der Diagnose in Millisekunden.
        created_ts: Zeitpunkt der Diagnose.
        model: Nur Agent: verwendetes Modell.
        tokens_in: Nur Agent: Eingabe-Tokens.
        tokens_out: Nur Agent: Ausgabe-Tokens.
        cost_usd: Nur Agent: Kosten.
        details: Nur Agent: wie die Diagnose entstand (Werkzeugaufrufe, Tokens
            nach Art, Gründlichkeit, SDK-Version; ``docs/agent.md``).
        id: Laufende Nummer in der Datenbank (``None`` vor dem Speichern).
    """

    incident_id: int
    source: Source
    layer: Layer
    cause: str
    recommendation: str
    confidence: float | None
    evidence: list[dict[str, Any]]
    duration_ms: int
    created_ts: datetime
    other_layers: list[Layer] = field(default_factory=list[Layer])
    model: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_usd: float | None = None
    details: dict[str, Any] = field(default_factory=dict[str, Any])
    id: int | None = None


@dataclass(frozen=True)
class LabRun:
    """Ein Laborlauf (Zeile in ``lab_runs``, ``docs/labor.md``).

    Attributes:
        scenario: Name des Szenarios, z. B. ``"provider_verlust"``.
        expected_layer: Erwartete Hauptursache (Ground Truth).
        start_ts: Beginn der Störungsphase.
        end_ts: Ende der Störungsphase.
        expected_other: Weitere erwartete Ursachen (kombinierte Szenarien).
        params: Störungen, Dauer der Phasen und Programmstand (als JSON gespeichert).
        id: Laufende Nummer in der Datenbank (``None`` vor dem Speichern).
    """

    scenario: str
    expected_layer: Layer
    start_ts: datetime
    end_ts: datetime
    expected_other: list[Layer] = field(default_factory=list[Layer])
    params: dict[str, Any] = field(default_factory=dict[str, Any])
    id: int | None = None
