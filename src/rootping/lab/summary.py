"""Vorschau auf das Ergebnis eines Laborlaufs: Haben Regeln und KI-Agent richtig gelegen?

Das ist **nicht** die Auswertung aus ``docs/auswertung.md`` (die kommt in
Sprint 6, mit Konfusionsmatrix und allen Kennzahlen). Die Vorschau zeigt, ob
ein Lauf brauchbar ist und wie Regeln und Agent grob abschneiden: Wurde die
Störung erkannt, was sagen die Regeln, was sagt der Agent (je Modell), gab
es Fehlalarme?

Zuordnung: Eine Störung gehört zur Störungsphase, wenn sie zwischen Beginn der
Phase und :data:`AFTER_PHASE_S` Sekunden nach ihrem Ende beginnt. Alle anderen
Störungen des Laufs sind Fehlalarme. Diagnostiziert und bewertet wird die
**erste** Störung in der Phase (:func:`phase_incidents`).

Treffer (für Regeln und Agent gleich, :func:`is_hit`): Die Diagnose der ersten
Störung in der Phase nennt die erwartete Schicht. Bei erwarteter
``keine_stoerung`` ist es ein Treffer, wenn in der Phase keine Störung
entsteht oder die Diagnose selbst ``keine_stoerung`` sagt.

Alle Ursachen (nur Agent, nur kombinierte Szenarien sind interessant):
``layer`` und ``other_layers`` nennen zusammen genau die erwarteten Schichten.
"""

from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from rootping.analysis.model import Diagnosis, Incident, LabRun, Layer, Source
from rootping.storage import Storage
from rootping.timeutil import from_iso

AFTER_PHASE_S = 60
"""So lange nach der Störungsphase zählt eine neue Störung noch zu ihr."""


@dataclass(frozen=True)
class AgentVerdict:
    """Was der Agent mit einem Modell zur ersten Störung der Phase gesagt hat.

    Attributes:
        model: Modell-ID.
        layers: Hauptursache jeder Diagnose (eine je Wiederholung), älteste zuerst.
        hits: Davon Treffer.
        all_causes: Diagnosen, die genau alle erwarteten Schichten nennen.
        cost_usd: Kosten aller Diagnosen dieses Modells (``None`` = unbekannt).
    """

    model: str
    layers: list[Layer]
    hits: int
    all_causes: int
    cost_usd: float | None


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
        incident_id: Erste Störung in der Phase oder ``None``.
        agent: Diagnosen des Agenten je Modell (leer, solange er nicht lief).
    """

    path: Path
    run: LabRun
    rules_layer: Layer | None
    hit: bool
    detection_s: float | None
    in_phase: int
    false_alarms: int
    incident_id: int | None = None
    agent: list[AgentVerdict] = field(default_factory=list[AgentVerdict])


def phase_incidents(storage: Storage, run: LabRun) -> tuple[list[Incident], int]:
    """Störungen in der Störungsphase (älteste zuerst) und Anzahl aller Störungen des Laufs."""
    incidents = sorted(storage.incidents(limit=10_000), key=lambda i: i.start_ts)
    until = run.end_ts + timedelta(seconds=AFTER_PHASE_S)
    in_phase = [i for i in incidents if run.start_ts <= i.start_ts <= until]
    return in_phase, len(incidents)


def is_hit(run: LabRun, layer: Layer | None) -> bool:
    """Ob eine Diagnose mit Hauptursache ``layer`` ein Treffer ist (``None`` = keine Störung)."""
    if run.expected_layer is Layer.KEINE_STOERUNG:
        return layer is None or layer is Layer.KEINE_STOERUNG
    return layer is run.expected_layer


def names_all_causes(run: LabRun, diagnosis: Diagnosis) -> bool:
    """Ob ``layer`` und ``other_layers`` zusammen genau die erwarteten Schichten nennen."""
    named = {diagnosis.layer, *diagnosis.other_layers}
    return named == {run.expected_layer, *run.expected_other}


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
        in_phase, total = phase_incidents(storage, run)
        first = in_phase[0] if in_phase else None
        diagnoses = storage.diagnoses(first.id) if first else []
    rules = next((d for d in diagnoses if d.source is Source.RULES), None)
    rules_layer = rules.layer if rules else None
    return RunSummary(
        path=path,
        run=run,
        rules_layer=rules_layer,
        hit=is_hit(run, rules_layer),
        detection_s=_detection_s(first, run) if first else None,
        in_phase=len(in_phase),
        false_alarms=total - len(in_phase),
        incident_id=first.id if first else None,
        agent=_agent_verdicts(run, diagnoses),
    )


def summarize_folder(folder: Path) -> list[RunSummary]:
    """Fasst alle Laborläufe (``*.db``) in einem Ordner zusammen, sortiert nach Dateiname."""
    found = (summarize(path) for path in sorted(folder.glob("*.db")))
    return [s for s in found if s is not None]


@dataclass(frozen=True)
class AgentTotals:
    """Zählung des Agenten über mehrere Läufe, für ein Modell.

    Attributes:
        hits: Richtige Diagnosen.
        diagnoses: Alle Diagnosen.
        quiet_hits: Läufe ohne Störung in der Phase, die richtig sind
            (erwartet ``keine_stoerung``); hier gibt es nichts zu diagnostizieren,
            gezählt wird wie bei den Regeln.
        quiet_runs: Läufe ohne Störung in der Phase.
        missing: Läufe mit Störung, für die dieses Modell noch keine Diagnose hat
            (z. B. weil ein Limit den Lauf beendet hat).
    """

    hits: int
    diagnoses: int
    quiet_hits: int
    quiet_runs: int
    missing: int


def agent_totals(results: list[RunSummary]) -> dict[str, AgentTotals]:
    """Treffer des Agenten je Modell über mehrere Läufe.

    Diagnosen und Läufe ohne Störung werden getrennt gezählt, damit eine
    Zeile wie „1 von 1“ nicht mit Läufen vermischt wird, in denen der Agent
    gar nichts zu tun hatte. Läufe mit Störung ohne Diagnose stehen unter
    ``missing``.
    """
    models = sorted({v.model for r in results for v in r.agent})
    totals: dict[str, AgentTotals] = {}
    for model in models:
        hits = diagnoses = quiet_hits = quiet_runs = missing = 0
        for r in results:
            verdict = next((v for v in r.agent if v.model == model), None)
            if verdict is not None:
                hits += verdict.hits
                diagnoses += len(verdict.layers)
            elif r.incident_id is None:
                quiet_hits += int(r.hit)
                quiet_runs += 1
            else:
                missing += 1
        totals[model] = AgentTotals(hits, diagnoses, quiet_hits, quiet_runs, missing)
    return totals


def _agent_verdicts(run: LabRun, diagnoses: list[Diagnosis]) -> list[AgentVerdict]:
    """Fasst die Agent-Diagnosen einer Störung je Modell zusammen."""
    by_model: dict[str, list[Diagnosis]] = {}
    for d in diagnoses:
        if d.source is Source.AGENT:
            by_model.setdefault(d.model or "?", []).append(d)
    verdicts = []
    for model, found in sorted(by_model.items()):
        costs = [d.cost_usd for d in found]
        verdicts.append(
            AgentVerdict(
                model=model,
                layers=[d.layer for d in found],
                hits=sum(is_hit(run, d.layer) for d in found),
                all_causes=sum(names_all_causes(run, d) for d in found),
                cost_usd=None if None in costs else sum(c or 0.0 for c in costs),
            )
        )
    return verdicts


def _detection_s(incident: Incident, run: LabRun) -> float:
    """Sekunden vom Beginn der Störungsphase bis zur Erkennung (``trigger.detected_ts``)."""
    detected = incident.trigger.get("detected_ts")
    when = from_iso(detected) if isinstance(detected, str) else incident.start_ts
    return (when - run.start_ts).total_seconds()
