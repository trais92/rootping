"""Diagnosen des Agenten ausführen und speichern: im Betrieb und in der Labor-Auswertung.

- :func:`diagnose_and_save`: eine Störung in der Mess-Datenbank (``rootping
  diagnose --agent``), mit Tagesbudget, im Betrieb mit allen Werkzeugen.
- :func:`run_lab_agent`: alle Laborläufe eines Ordners (``rootping lab agent``),
  nur mit lesenden Werkzeugen, mit Budget für den ganzen Lauf. Schon
  vorhandene Diagnosen werden mitgezählt; ein abgebrochener Lauf lässt sich
  also einfach erneut starten und macht dort weiter.

Der Agent liest immer über eine **nur lesend** geöffnete Verbindung (ADR-014).
Geschrieben wird nur die fertige Diagnose, über eine zweite Verbindung.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from rootping.agent.loop import AgentError, diagnose
from rootping.agent.providers import Provider
from rootping.agent.toolbox import Mode
from rootping.analysis.model import Diagnosis, Source
from rootping.config import Settings
from rootping.lab import summary
from rootping.probes.base import Probe
from rootping.storage import Storage
from rootping.timeutil import utc_now

MAX_FAILURES_IN_A_ROW = 3
"""Nach so vielen gescheiterten Diagnosen hintereinander endet ein Laborlauf (z. B. kein Netz)."""


class BudgetError(AgentError):
    """Das Budget ist aufgebraucht; es wurde keine Anfrage gestellt."""


def day_start(now: datetime) -> datetime:
    """Beginn des Tages (Mitternacht in Ortszeit) für das Tagesbudget."""
    local = now.astimezone()
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def diagnose_and_save(
    path: Path,
    settings: Settings,
    incident_id: int,
    provider: Provider,
    *,
    probes: Sequence[Probe[Any]] = (),
    model: str | None = None,
    now: datetime | None = None,
) -> Diagnosis:
    """Diagnostiziert eine Störung der Mess-Datenbank und speichert das Ergebnis.

    Args:
        path: Pfad der Datenbank.
        settings: Konfiguration.
        incident_id: Die Störung.
        provider: Anbieter des Sprachmodells.
        probes: Probes für Live-Werkzeuge; leer = ohne Live-Messung.
        model: Anderes Modell als in der Konfiguration.
        now: Jetzt (Tests ersetzen es).

    Returns:
        Die gespeicherte Diagnose (mit ``id``).

    Raises:
        BudgetError: Das Tagesbudget ``[agent] daily_budget_usd`` ist erreicht.
        AgentError: Die Diagnose ist gescheitert.
    """
    now = now or utc_now()
    limit = settings.agent.daily_budget_usd
    with Storage.open(path) as writer:  # bringt auch das Schema auf Stand
        spent = writer.agent_cost_since(day_start(now))
        if limit and spent >= limit:
            raise BudgetError(
                f"Tagesbudget erreicht: heute schon {spent:.2f} $ von {limit:.2f} $ "
                "([agent] daily_budget_usd)."
            )
        with Storage.open(path, read_only=True) as reader:
            result = diagnose(
                provider,
                reader,
                settings,
                incident_id,
                mode=Mode.OPERATION,
                now=now,
                probes=probes,
                model=model,
            )
        diagnosis_id = writer.add_diagnosis(result.diagnosis)
    return _with_id(result.diagnosis, diagnosis_id)


def _with_id(diagnosis: Diagnosis, diagnosis_id: int) -> Diagnosis:
    """Kopie der Diagnose mit Datenbank-ID."""
    return replace(diagnosis, id=diagnosis_id)


@dataclass(frozen=True)
class LabTask:
    """Eine Störung eines Laborlaufs, die der Agent diagnostizieren soll.

    Attributes:
        path: Datenbank des Laufs.
        incident_id: Erste Störung in der Störungsphase.
        label: Kurzname für die Ausgabe (Dateiname ohne Endung).
    """

    path: Path
    incident_id: int
    label: str


@dataclass
class LabAgentReport:
    """Ergebnis von :func:`run_lab_agent`.

    Attributes:
        done: Neu erstellte Diagnosen.
        skipped: Übersprungene Aufgaben, weil schon genug Diagnosen da waren.
        failed: Gescheiterte Diagnosen mit Meldung.
        cost_usd: Kosten der neuen Diagnosen (auch gescheiterter, soweit bekannt).
        stopped_by_budget: Ob der Lauf wegen des Budgets vorzeitig endete.
    """

    done: int = 0
    skipped: int = 0
    failed: list[str] = field(default_factory=list[str])
    cost_usd: float = 0.0
    stopped_by_budget: bool = False


def lab_tasks(folder: Path) -> list[LabTask]:
    """Findet in allen Laborläufen eines Ordners die erste Störung der Störungsphase.

    Läufe ohne Störung in der Phase fehlen: Dort gibt es nichts zu diagnostizieren.
    """
    tasks = []
    for result in summary.summarize_folder(folder):
        if result.incident_id is not None:
            tasks.append(LabTask(result.path, result.incident_id, result.path.stem))
    return tasks


def run_lab_agent(
    folder: Path,
    settings: Settings,
    provider: Provider,
    *,
    models: Sequence[str],
    repeat: int = 1,
    budget_usd: float | None = None,
    on_progress: Callable[[str], None] = lambda _text: None,
) -> LabAgentReport:
    """Lässt den Agenten alle Laborläufe eines Ordners diagnostizieren (nur lesende Werkzeuge).

    Jede Störung bekommt je Modell ``repeat`` Diagnosen. Was schon in der
    Datenbank steht, zählt mit; es werden nur fehlende Diagnosen erstellt.

    Args:
        folder: Ordner mit Laborläufen (``*.db``).
        settings: Konfiguration.
        provider: Anbieter des Sprachmodells.
        models: Modelle, z. B. ``["openai/gpt-oss-120b"]``.
        repeat: Diagnosen je Störung und Modell.
        budget_usd: Höchstbetrag für diesen Aufruf; ``None`` = ``[agent] eval_budget_usd``,
            0 = kein Limit.
        on_progress: Bekommt eine Zeile je Diagnose (für die Konsole).

    Returns:
        Was getan wurde und was es gekostet hat.
    """
    limit = settings.agent.eval_budget_usd if budget_usd is None else budget_usd
    report = LabAgentReport()
    last_cost = 0.0
    failures_in_a_row = 0
    for task in lab_tasks(folder):
        for model in models:
            existing = _existing(task, model)
            if existing >= repeat:
                report.skipped += 1
                continue
            for i in range(existing + 1, repeat + 1):
                # Vor jeder Diagnose prüfen, ob noch eine (so teuer wie die letzte) hineinpasst.
                if limit and report.cost_usd + last_cost > limit:
                    report.stopped_by_budget = True
                    on_progress(f"Budget von {limit:.2f} $ erreicht, Lauf endet.")
                    return report
                try:
                    diagnosis = _lab_diagnosis(task, settings, provider, model)
                except AgentError as err:
                    report.failed.append(f"{task.label} ({model}, {i}): {err}")
                    report.cost_usd += err.cost_usd or 0.0
                    on_progress(f"{task.label:<45} {model:<18} FEHLER: {err}")
                    failures_in_a_row += 1
                    if failures_in_a_row >= MAX_FAILURES_IN_A_ROW:
                        on_progress(f"{failures_in_a_row} Fehler hintereinander, Lauf endet.")
                        return report
                    continue
                failures_in_a_row = 0
                last_cost = diagnosis.cost_usd or 0.0
                report.cost_usd += last_cost
                report.done += 1
                on_progress(
                    f"{task.label:<45} {model:<18} {diagnosis.layer.value:<14} "
                    f"Sicherheit {diagnosis.confidence or 0:.2f}  "
                    f"{len(diagnosis.details.get('tool_calls', []))} Werkzeuge  "
                    f"{last_cost:.3f} $"
                )
    return report


def _existing(task: LabTask, model: str) -> int:
    """Anzahl vorhandener Agent-Diagnosen dieses Modells für die Störung."""
    with Storage.open(task.path, read_only=True) as storage:
        found = storage.diagnoses(task.incident_id)
    return sum(1 for d in found if d.source is Source.AGENT and d.model == model)


def _lab_diagnosis(task: LabTask, settings: Settings, provider: Provider, model: str) -> Diagnosis:
    """Eine Diagnose im Auswertungsmodus erstellen und in der Datenbank des Laufs speichern."""
    with Storage.open(task.path) as writer:
        with Storage.open(task.path, read_only=True) as reader:
            result = diagnose(
                provider,
                reader,
                settings,
                task.incident_id,
                mode=Mode.EVALUATION,
                now=_lab_now(reader),
                model=model,
            )
        diagnosis_id = writer.add_diagnosis(result.diagnosis)
    return _with_id(result.diagnosis, diagnosis_id)


def _lab_now(storage: Storage) -> datetime:
    """Bezugszeit eines Laborlaufs: kurz nach der letzten Messung.

    So ist jede Diagnose eines Laufs unabhängig davon, wann sie entsteht
    (wiederholbar), und alle Störungen des Laufs sind abgeschlossen.
    """
    last = storage.latest_measurement_ts()
    return (last or utc_now()) + timedelta(minutes=1)
