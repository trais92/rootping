"""Baut den Messdienst aus der Konfiguration zusammen und startet ihn.

Bindeglied zwischen CLI und den Bausteinen: Konfiguration → Probes →
Scheduler → Speicherung → Störungserkennung → Netz-Logbuch (``journal.py``).
Die CLI (``cli.py``) bleibt dadurch dünn, und Tests können den Dienst ohne Kommandozeile starten.
"""

import logging
from collections.abc import Callable, Sequence
from typing import Any

from rootping import platform
from rootping.analysis.engine import Analyzer, IncidentSink, Notice
from rootping.config import Settings
from rootping.journal import Journal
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
    hält aber nie die Messungen an. Ist ``[journal] enabled`` gesetzt (Standard),
    schreibt der Dienst außerdem das lesbare Netz-Logbuch (``docs/logbuch.md``).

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
    journal = _open_journal(settings)
    with Storage.open(settings.database_path()) as storage:
        analyzer: Analyzer | None = None
        if settings.incidents.enabled:
            receivers = [c for c in (on_notice, journal.notice if journal else None) if c]
            notify = _fan_out(receivers) if receivers else None
            analyzer = build_analyzer(settings, storage, storage, probes, notify)
            analyzer.resume()
        else:
            log.info("Störungserkennung ist in der Konfiguration abgeschaltet")

        def after_round(results: Sequence[ProbeResult]) -> None:
            if on_results is not None:
                on_results(results)
            if journal is not None:
                _safely(journal.results, results)
            if analyzer is not None:
                try:
                    analyzer.process_new()
                except Exception:
                    log.exception("Fehler in der Störungserkennung; die Messungen laufen weiter")

        scheduler = Scheduler(
            probes,
            storage,
            gap_seconds=settings.service.gap_seconds,
            on_results=after_round,
            on_event=journal.event if journal is not None else None,
        )
        try:
            await scheduler.run(rounds=rounds)
        finally:
            if analyzer is not None:
                try:
                    analyzer.process_new()  # service_stop verarbeiten: offene Störung beenden
                except Exception:
                    log.exception("Fehler in der Störungserkennung beim Beenden")
            if journal is not None:
                _safely(journal.stop)
                journal.close()


def _open_journal(settings: Settings) -> Journal | None:
    """Öffnet das Netz-Logbuch; ohne Logbuch (abgeschaltet, nicht schreibbar) ``None``.

    Ein Logbuch, das nicht geöffnet werden kann, ist kein Grund, nicht zu messen.
    """
    if not settings.journal.enabled:
        return None
    try:
        journal = Journal(settings.journal, settings.thresholds)
    except OSError as err:
        log.warning("Netz-Logbuch %s nicht schreibbar: %s", settings.journal.path(), err)
        return None
    _safely(journal.start, _place())
    log.info("Netz-Logbuch: %s", journal.path)
    return journal


def _place() -> str | None:
    """Beschreibt Gerät und Netz beim Start, z. B. ``Gerät PC-01, IP 192.168.1.20, Router …``."""
    try:
        context = platform.current_network()
    except Exception:
        return None
    if context is None:
        return "kein Netz erkannt"
    parts = [f"Gerät {context.host or '?'}", f"IP {context.local_ip or '?'}"]
    parts.append(f"Router {context.gateway} über {context.interface}")
    if context.vpn:
        parts.append(f"VPN {context.vpn}")
    return ", ".join(parts)


def _fan_out(callbacks: Sequence[Callable[[Notice], None]]) -> Callable[[Notice], None]:
    """Gibt eine Meldung an mehrere Empfänger weiter; ein Fehler stört die anderen nicht."""

    def call_all(notice: Notice) -> None:
        for callback in callbacks:
            _safely(callback, notice)

    return call_all


def _safely(function: Callable[..., object], *args: object) -> None:
    """Ruft eine Funktion auf und loggt jeden Fehler, statt ihn weiterzugeben."""
    try:
        function(*args)
    except Exception:
        name = getattr(function, "__name__", function)
        log.exception("Fehler in %s; die Messungen laufen weiter", name)
