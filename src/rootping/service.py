"""Baut den Messdienst aus der Konfiguration zusammen und startet ihn.

Bindeglied zwischen CLI und den Bausteinen: Konfiguration → Probes →
Scheduler → Speicherung → Störungserkennung. Die CLI (``cli.py``) bleibt
dadurch dünn, und Tests können den Dienst ohne Kommandozeile starten.
"""

import logging
from collections.abc import Callable, Sequence
from typing import Any

from rootping.analysis.engine import Analyzer, IncidentSink, Notice
from rootping.config import Settings
from rootping.probes import PROBES, Probe, ProbeResult
from rootping.scheduler import ResultCallback, Scheduler
from rootping.storage import Storage

log = logging.getLogger(__name__)


def build_probes(settings: Settings) -> list[Probe[Any]]:
    """Erzeugt alle in der Konfiguration aktivierten Probes.

    Für jeden Eintrag in ``PROBES`` wird der gleichnamige Abschnitt
    ``[probes.<name>]`` gelesen. Ein Test stellt sicher, dass beide Listen
    zusammenpassen.

    Args:
        settings: Geprüfte Konfiguration.

    Returns:
        Die aktivierten Probes in der Reihenfolge von ``PROBES``.
    """
    probes: list[Probe[Any]] = []
    for name, probe_class in PROBES.items():
        probe_settings = getattr(settings.probes, name)
        if probe_settings.enabled:
            probes.append(probe_class(probe_settings))
        else:
            log.info("Probe %s ist in der Konfiguration abgeschaltet", name)
    return probes


def round_lag_seconds(probes: Sequence[Probe[Any]]) -> float:
    """Gibt zurück, wie lange es höchstens dauert, bis eine Runde gespeichert ist.

    Das ist die Zeitgrenze des Schedulers für eine Runde (``interval + 2 × timeout``)
    der langsamsten aktivierten Probe. Die Regel-Diagnose wartet so lange, damit
    alle Runden ihres Zeitfensters in der Datenbank stehen.

    Args:
        probes: Die aktivierten Probes.
    """
    return max((p.settings.interval + 2 * p.settings.timeout for p in probes), default=0.0)


def build_analyzer(
    settings: Settings,
    storage: Storage,
    sink: IncidentSink,
    probes: Sequence[Probe[Any]],
    on_notice: Callable[[Notice], None] | None = None,
) -> Analyzer:
    """Erzeugt den Analyse-Motor mit den Einstellungen aus der Konfiguration.

    Args:
        settings: Geprüfte Konfiguration.
        storage: Datenbank zum Lesen.
        sink: Wohin Störungen und Diagnosen gehen (im Messdienst die Datenbank selbst).
        probes: Die Probes, deren Takt die Wartezeit der Diagnose bestimmt.
        on_notice: Optionaler Aufruf für Meldungen (Störung beginnt/endet, Diagnose).
    """
    return Analyzer(
        storage,
        sink,
        thresholds=settings.thresholds,
        incidents=settings.incidents,
        rules=settings.rules,
        round_lag_seconds=round_lag_seconds(probes),
        on_notice=on_notice,
    )


async def run_service(
    settings: Settings,
    *,
    rounds: int | None = None,
    on_results: ResultCallback | None = None,
    on_notice: Callable[[Notice], None] | None = None,
) -> None:
    """Öffnet die Datenbank und lässt den Messdienst laufen.

    Ist ``[incidents] enabled`` gesetzt (Standard), läuft nach jeder
    gespeicherten Runde die Störungserkennung. Ein Fehler darin wird geloggt,
    hält aber nie die Messungen an.

    Args:
        settings: Geprüfte Konfiguration.
        rounds: Runden pro Probe; ``None`` = bis zum Abbruch.
        on_results: Optionaler Aufruf nach jeder gespeicherten Runde.
        on_notice: Optionaler Aufruf für Meldungen der Störungserkennung.
    """
    probes = build_probes(settings)
    if not probes:
        log.warning("Keine Probe aktiviert, nichts zu tun.")
        return
    with Storage.open(settings.database_path()) as storage:
        analyzer: Analyzer | None = None
        if settings.incidents.enabled:
            analyzer = build_analyzer(settings, storage, storage, probes, on_notice)
            analyzer.resume()
        else:
            log.info("Störungserkennung ist in der Konfiguration abgeschaltet")

        def after_round(results: Sequence[ProbeResult]) -> None:
            if on_results is not None:
                on_results(results)
            if analyzer is not None:
                try:
                    analyzer.process_new()
                except Exception:
                    log.exception("Fehler in der Störungserkennung; die Messungen laufen weiter")

        scheduler = Scheduler(
            probes, storage, gap_seconds=settings.service.gap_seconds, on_results=after_round
        )
        try:
            await scheduler.run(rounds=rounds)
        finally:
            if analyzer is not None:
                try:
                    analyzer.process_new()  # service_stop verarbeiten: offene Störung beenden
                except Exception:
                    log.exception("Fehler in der Störungserkennung beim Beenden")
