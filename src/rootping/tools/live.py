"""Live-Werkzeuge: messen das Netz **jetzt**, mit denselben Probes wie der Messdienst (ADR-014).

Im echten Betrieb darf der Agent damit nachmessen, z. B. ob eine Störung noch
anhält. In der Auswertung sind sie gesperrt, weil das Szenario dann längst
vorbei ist und ein Live-Wert ein gesundes Netz zeigen würde.

Sicherheit: Gemessen werden nur Ziele, die ohnehin in der Konfiguration
stehen (Router, Internet-Ziele, DNS-Server). Das Ergebnis wird **nicht**
gespeichert; die Datenbank bleibt die des Messdiensts.
"""

from collections.abc import Sequence
from typing import Any

from rootping.analysis.anomaly import ThresholdsSettings, assess
from rootping.analysis.model import Measurement
from rootping.probes.base import Probe, ProbeResult
from rootping.tools.models import LiveMeasurementOut
from rootping.tools.read import violation_out

PING_PROBES = ("ping_gateway", "ping_internet")
"""Probes, die :func:`ping_now` benutzt."""

DNS_PROBE = "dns_lookup"
"""Probe, die :func:`dns_lookup_now` benutzt."""


def allowed_targets(probes: Sequence[Probe[Any]], names: Sequence[str]) -> dict[str, Probe[Any]]:
    """Ordnet jedem erlaubten Ziel die Probe zu, die es misst.

    Args:
        probes: Die Probes aus der Konfiguration (``service.build_probes``).
        names: Welche Probes in Frage kommen, z. B. :data:`PING_PROBES`.

    Returns:
        Ziel → Probe, z. B. ``{"192.168.1.1": <ping_gateway>, "1.1.1.1": <ping_internet>}``.
    """
    found: dict[str, Probe[Any]] = {}
    for probe in probes:
        if probe.name in names:
            for target in probe.targets():
                found.setdefault(target, probe)
    return found


async def _measure(
    probes: Sequence[Probe[Any]],
    names: Sequence[str],
    target: str,
    thresholds: ThresholdsSettings,
) -> LiveMeasurementOut:
    """Misst eine Runde gegen ein erlaubtes Ziel und bewertet sie mit den aktuellen Schwellen."""
    allowed = allowed_targets(probes, names)
    probe = allowed.get(target)
    if probe is None:
        choices = ", ".join(sorted(allowed)) or "keine"
        raise ValueError(f"Ziel '{target}' ist nicht erlaubt. Erlaubt: {choices}.")
    result = await probe.measure(target)
    return _out(result, thresholds)


def _out(result: ProbeResult, thresholds: ThresholdsSettings) -> LiveMeasurementOut:
    """Wandelt ein Probe-Ergebnis in das Ausgabemodell mit Bewertung um."""
    m = Measurement(
        id=0,
        ts=result.ts,
        probe=result.probe,
        target=result.target,
        ok=result.ok,
        latency_ms=result.latency_ms,
        loss_pct=result.loss_pct,
        jitter_ms=result.jitter_ms,
        max_ms=result.max_ms,
        error=result.error,
    )
    state, found = assess(m, thresholds)
    return LiveMeasurementOut(
        ts=m.ts,
        probe=m.probe,
        target=m.target,
        ok=m.ok,
        latency_ms=m.latency_ms,
        loss_pct=m.loss_pct,
        jitter_ms=m.jitter_ms,
        max_ms=m.max_ms,
        error=m.error,
        assessment=state.value,
        violations=[violation_out(v) for v in found],
    )


async def ping_now(
    probes: Sequence[Probe[Any]], target: str, thresholds: ThresholdsSettings
) -> LiveMeasurementOut:
    """Pingt den Router oder ein Internet-Ziel jetzt (eine Runde, Standard 10 Echos in 10 s).

    Args:
        probes: Die Probes aus der Konfiguration.
        target: Router-Adresse oder ein Ziel aus ``[probes.ping_internet]``.
        thresholds: Aktuelle Schwellen für die Bewertung.

    Raises:
        ValueError: Das Ziel steht nicht in der Konfiguration.
    """
    return await _measure(probes, PING_PROBES, target, thresholds)


async def dns_lookup_now(
    probes: Sequence[Probe[Any]], target: str, thresholds: ThresholdsSettings
) -> LiveMeasurementOut:
    """Stellt jetzt eine DNS-Abfrage an einen der konfigurierten DNS-Server.

    Args:
        probes: Die Probes aus der Konfiguration.
        target: Adresse eines DNS-Servers aus ``[probes.dns_lookup]`` (Router,
            System-DNS oder öffentlicher DNS, bereits in Adressen übersetzt).
        thresholds: Aktuelle Schwellen für die Bewertung.

    Raises:
        ValueError: Das Ziel steht nicht in der Konfiguration.
    """
    return await _measure(probes, (DNS_PROBE,), target, thresholds)
