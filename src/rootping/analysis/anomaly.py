"""Stufe 1: Ist eine einzelne Messrunde auffällig?

Jede Runde wird gegen feste, absolute Schwellen geprüft, getrennt pro Probe
(``docs/diagnose.md``, „Stufe 1“). Das Ergebnis wird **nicht** gespeichert,
sondern bei Bedarf neu berechnet. So gelten geänderte Schwellen sofort auch für
alte Daten (``rootping status``, ``rootping analyze``).

Die Schwellen stehen in der Konfiguration unter ``[thresholds.<probe>]``.
Eine neue Probe bekommt ein neues Feld in :class:`ThresholdsSettings`; ein Test
prüft, dass die Namen zu ``PROBES`` passen.
"""

from pydantic import BaseModel, ConfigDict, Field

from rootping.analysis.model import Assessment, Measurement, Violation

METRICS = ("latency_ms", "max_ms", "loss_pct", "jitter_ms")
"""Geprüfte Kennzahlen, in dieser Reihenfolge (so erscheinen sie auch in Texten)."""


class MetricThresholds(BaseModel):
    """Schwellen für eine Probe. ``None`` heißt: diese Kennzahl nicht prüfen.

    Eine Runde ist auffällig, wenn ein Wert **größer** als seine Schwelle ist.
    ``loss_pct = 0`` bedeutet also „jeder Verlust ist auffällig“.

    In der Konfiguration ändert man nur einzelne Werte; die übrigen behalten
    ihren Standard (Unterklassen unten). Abschalten lässt sich eine Kennzahl,
    indem man die Schwelle sehr hoch setzt (z. B. ``max_ms = 100000``,
    ``loss_pct = 100``), denn TOML kennt kein „leer“.

    Attributes:
        latency_ms: Mittlere Antwortzeit (Ping) bzw. Antwortzeit (DNS).
        max_ms: Höchste Antwortzeit der Runde (nur Ping).
        loss_pct: Paketverlust in Prozent (nur Ping).
        jitter_ms: Schwankung der Antwortzeit (nur Ping).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    latency_ms: float | None = Field(default=None, ge=0)
    max_ms: float | None = Field(default=None, ge=0)
    loss_pct: float | None = Field(default=None, ge=0, le=100)
    jitter_ms: float | None = Field(default=None, ge=0)


class GatewayThresholds(MetricThresholds):
    """Standardschwellen für den Router: im eigenen Netz sind schon 10 ms im Mittel ungewöhnlich."""

    latency_ms: float | None = Field(default=10, ge=0)
    max_ms: float | None = Field(default=100, ge=0)
    loss_pct: float | None = Field(default=0, ge=0, le=100)
    jitter_ms: float | None = Field(default=10, ge=0)


class InternetThresholds(MetricThresholds):
    """Standardschwellen fürs Internet: 60 ms merkt man im Online-Spiel (Kai, 26.11.2026)."""

    latency_ms: float | None = Field(default=60, ge=0)
    max_ms: float | None = Field(default=100, ge=0)
    loss_pct: float | None = Field(default=0, ge=0, le=100)
    jitter_ms: float | None = Field(default=10, ge=0)


class DnsThresholds(MetricThresholds):
    """Standardschwelle für DNS: eine Antwort über 100 ms ist spürbar langsam."""

    latency_ms: float | None = Field(default=100, ge=0)


class ThresholdsSettings(BaseModel):
    """Abschnitt ``[thresholds]``: Schwellen pro Probe und Fehlercodes, die nicht zählen.

    Attributes:
        ignore_errors: Fehlercodes, die **keine** Netzstörung bedeuten.
            ``blocked``: Der Testname wird von einem Werbeblocker gesperrt, die
            Antwort kam aber (ein Einstellungsproblem, kein Netzproblem; die
            Antwortzeit wird trotzdem geprüft). ``probe_error``: ein Fehler im
            Programm, Details im Log.
        ping_gateway: Schwellen für den Ping zum Router.
        ping_internet: Schwellen für den Ping ins Internet.
        dns_lookup: Schwellen für DNS-Abfragen.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    ignore_errors: list[str] = Field(default_factory=lambda: ["blocked", "probe_error"])
    ping_gateway: GatewayThresholds = Field(default_factory=GatewayThresholds)
    ping_internet: InternetThresholds = Field(default_factory=InternetThresholds)
    dns_lookup: DnsThresholds = Field(default_factory=DnsThresholds)

    def for_probe(self, probe: str) -> MetricThresholds | None:
        """Gibt die Schwellen einer Probe zurück oder ``None``, wenn es keine gibt.

        Ohne Schwellen zählen für diese Probe nur Fehler.
        """
        value = getattr(self, probe, None)
        return value if isinstance(value, MetricThresholds) else None


def violations(m: Measurement, thresholds: ThresholdsSettings) -> list[Violation]:
    """Gibt alle Schwellen-Überschreitungen und Fehler einer Runde zurück.

    Args:
        m: Die Messrunde.
        thresholds: Die Schwellen aus der Konfiguration.

    Returns:
        Leere Liste, wenn die Runde unauffällig ist. Ein Fehler steht immer
        zuerst. Ein Fehler aus ``ignore_errors`` erscheint nicht.
    """
    found: list[Violation] = []
    error = m.error or (None if m.ok else "unknown")
    if error is not None and error not in thresholds.ignore_errors:
        found.append(Violation("error", error))
    limits = thresholds.for_probe(m.probe)
    if limits is None:
        return found
    for metric in METRICS:
        value: float | None = getattr(m, metric)
        limit: float | None = getattr(limits, metric)
        if value is not None and limit is not None and value > limit:
            found.append(Violation(metric, value, limit))
    return found


def assess(m: Measurement, thresholds: ThresholdsSettings) -> tuple[Assessment, list[Violation]]:
    """Bewertet eine Runde: unauffällig, auffällig oder nicht bewertbar.

    Nicht bewertbar ist eine Runde, deren Fehler in ``ignore_errors`` steht und
    die keinen einzigen Messwert hat (z. B. ``probe_error``). Sie zählt weder
    für noch gegen eine Störung. Eine ``blocked``-Runde hat dagegen eine
    Antwortzeit und wird danach bewertet.

    Args:
        m: Die Messrunde.
        thresholds: Die Schwellen aus der Konfiguration.

    Returns:
        Bewertung und die gefundenen Verletzungen.
    """
    found = violations(m, thresholds)
    if found:
        return Assessment.ANOMALOUS, found
    has_values = any(getattr(m, metric) is not None for metric in METRICS)
    if m.error is not None and not has_values:
        return Assessment.UNKNOWN, found
    return Assessment.CLEAN, found


METRIC_LABELS = {
    "latency_ms": "ø",
    "max_ms": "max",
    "loss_pct": "Verlust",
    "jitter_ms": "Jitter",
}
"""Kurze deutsche Namen der Kennzahlen für Texte."""


def describe(violation: Violation) -> str:
    """Formatiert eine Verletzung für Menschen, z. B. ``"Verlust 20 % > 0 %"``.

    Args:
        violation: Die Verletzung.

    Returns:
        Ein kurzer Text.
    """
    if violation.metric == "error":
        return f"Fehler {violation.value}"
    unit = "%" if violation.metric == "loss_pct" else "ms"
    label = METRIC_LABELS.get(violation.metric, violation.metric)
    value = float(violation.value)
    return f"{label} {number(value)} {unit} > {number(violation.threshold or 0)} {unit}"


def number(value: float) -> str:
    """Zahl kurz und lesbar: höchstens eine Nachkommastelle, ``12.0`` wird ``12``."""
    return f"{value:.1f}".removesuffix(".0")
