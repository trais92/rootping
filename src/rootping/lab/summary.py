"""Vorschau auf das Ergebnis eines Laborlaufs: Hat die Regel-Diagnose richtig gelegen?

Das ist **nicht** die Auswertung aus ``docs/auswertung.md`` (die kommt in
Sprint 6, mit Agent, Konfusionsmatrix und allen Kennzahlen). Die Vorschau
zeigt nur, ob ein Lauf brauchbar ist: Wurde die Störung erkannt, was sagen die
Regeln, gab es Fehlalarme?

Zuordnung: Eine Störung gehört zur Störungsphase, wenn sie zwischen Beginn der
Phase und :data:`AFTER_PHASE_S` Sekunden nach ihrem Ende beginnt. Alle anderen
Störungen des Laufs sind Fehlalarme.

Treffer: Die Regel-Diagnose der ersten Störung in der Phase nennt die erwartete
Schicht. Bei erwarteter ``keine_stoerung`` ist es ein Treffer, wenn in der
Phase keine Störung entsteht oder die Regeln selbst ``keine_stoerung`` sagen.
"""

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from rootping.analysis.model import Diagnosis, Incident, LabRun, Layer, Source
from rootping.storage import Storage
from rootping.timeutil import from_iso

AFTER_PHASE_S = 60
"""So lange nach der Störungsphase zählt eine neue Störung noch zu ihr."""


@dataclass(frozen=True)
class RunSummary:
    """Ergebnis eines Laborlaufs auf einen Blick.

    Attributes:
        path: Datenbank des Laufs.
        run: Der Laborlauf aus ``lab_runs``.
        rules_layer: Schicht der Regel-Diagnose der ersten Störung in der Phase
            oder ``None``, wenn dort keine Störung entstand.
        hit: Ob die Regeln die erwartete Schicht genannt haben (siehe Modul-Docstring).
        detection_s: Sekunden vom Beginn der Phase bis zur Erkennung oder ``None``.
        in_phase: Anzahl Störungen in der Phase.
        false_alarms: Anzahl Störungen außerhalb der Phase.
    """

    path: Path
    run: LabRun
    rules_layer: Layer | None
    hit: bool
    detection_s: float | None
    in_phase: int
    false_alarms: int


def summarize(path: Path) -> RunSummary | None:
    """Liest einen Laborlauf (nur lesend) und fasst ihn zusammen.

    Args:
        path: Datenbank eines Laborlaufs.

    Returns:
        Die Zusammenfassung oder ``None``, wenn die Datei keinen Laborlauf enthält.
    """
    with Storage.open(path, read_only=True) as storage:
        runs = storage.lab_runs()
        if not runs:
            return None
        run = runs[-1]
        incidents = sorted(storage.incidents(limit=10_000), key=lambda i: i.start_ts)
        until = run.end_ts + timedelta(seconds=AFTER_PHASE_S)
        in_phase = [i for i in incidents if run.start_ts <= i.start_ts <= until]
        first = in_phase[0] if in_phase else None
        rules = _rules_diagnosis(storage.diagnoses(first.id)) if first else None
    rules_layer = rules.layer if rules else None
    if run.expected_layer is Layer.KEINE_STOERUNG:
        hit = first is None or rules_layer is Layer.KEINE_STOERUNG
    else:
        hit = rules_layer is run.expected_layer
    return RunSummary(
        path=path,
        run=run,
        rules_layer=rules_layer,
        hit=hit,
        detection_s=_detection_s(first, run) if first else None,
        in_phase=len(in_phase),
        false_alarms=len(incidents) - len(in_phase),
    )


def summarize_folder(folder: Path) -> list[RunSummary]:
    """Fasst alle Laborläufe (``*.db``) in einem Ordner zusammen, sortiert nach Dateiname."""
    found = (summarize(path) for path in sorted(folder.glob("*.db")))
    return [s for s in found if s is not None]


def _rules_diagnosis(diagnoses: list[Diagnosis]) -> Diagnosis | None:
    """Die (erste) Diagnose der Regel-Baseline."""
    return next((d for d in diagnoses if d.source is Source.RULES), None)


def _detection_s(incident: Incident, run: LabRun) -> float:
    """Sekunden vom Beginn der Störungsphase bis zur Erkennung (``trigger.detected_ts``)."""
    detected = incident.trigger.get("detected_ts")
    when = from_iso(detected) if isinstance(detected, str) else incident.start_ts
    return (when - run.start_ts).total_seconds()
