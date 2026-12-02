"""Regel-Baseline: Welche Schicht ist schuld? Ein fester Entscheidungsbaum.

Die Regeln sind bewusst einfach und deterministisch: gleiche Messwerte, gleiches
Ergebnis (``docs/diagnose.md``, „Regel-Baseline“; ADR-003). Sie sind die
Vergleichsgröße für den Claude-Agenten ab Sprint 5.

Ablauf (Details und Begründung: ``docs/erkennung.md``):

1. Alle Messrunden im **Zeitfenster** der Störung werden mit Stufe 1 bewertet:
   von ``window_before_seconds`` vor ihrem Beginn bis ``window_after_seconds``
   nach der auslösenden Runde, nur aus demselben Netzwerk-Kontext
   (:func:`diagnosis_window`).
2. Pro Messreihe (Probe + Ziel) wird gezählt, wie viele Runden auffällig sind.
   Eine Messreihe ist **gestört**, wenn mindestens ``layer_share`` ihrer
   Runden auffällig sind. So kippt ein einzelner Ausreißer am Router die
   Diagnose nicht.
3. Von unten nach oben, die erste gestörte Schicht gewinnt:
   Router gestört → ``heimnetz``; Internet-Ziele gestört → ``provider``,
   außer nur einzelne sind gestört und die übrigen sauber (unter
   ``clean_share``) → ``ziel``; DNS gestört → ``dns``.
4. Keine Schicht gestört: Gab es nach der auslösenden Runde keine auffällige
   Runde mehr → ``keine_stoerung`` (kurzer Ausreißer), sonst ``unklar``.

Die Regeln nennen immer nur **eine** Ursache (``other_layers`` bleibt leer).
Das ist die gewollte Schwäche, an der sich der Agent messen lassen soll.

Eine neue Probe braucht einen Eintrag in :data:`PROBE_LAYERS` und
:data:`PROBE_LABELS`; ohne Eintrag wird sie in der Diagnose nicht berücksichtigt.

Die gespeicherten Texte (Ursache, Empfehlung, Belege) sind **englisch**, wie die
Weboberfläche. Die Ursache ist kurz und ohne Zahlen; die Zahlen stehen in den
Belegen. Die Empfehlung besteht aus Schritten, getrennt durch Zeilenumbrüche.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from rootping.analysis.anomaly import ThresholdsSettings, assess, number
from rootping.analysis.model import Assessment, Layer, Measurement, Violation
from rootping.timeutil import to_iso


class RulesSettings(BaseModel):
    """Abschnitt ``[rules]``: Zeitfenster und Grenze für „Schicht gestört“.

    Attributes:
        window_before_seconds: So viele Sekunden vor dem Beginn der Störung
            (erste auffällige Runde) fließen in die Diagnose ein. Klein halten:
            Ein langes Stück „vorher“ verdünnt den Anteil auffälliger Runden.
        window_after_seconds: So viele Sekunden nach der auslösenden Runde.
            Die Diagnose wartet, bis diese Messungen gespeichert sind.
        layer_share: Anteil auffälliger Runden (0 bis 1), ab dem eine
            Messreihe als gestört gilt.
        clean_share: Anteil auffälliger Runden, unter dem eine Messreihe als
            sauber gilt. ``ziel`` heißt „nur einzelne Ziele gestört, die übrigen
            sauber“. Liegen die übrigen dazwischen, sind sie mitbetroffen, und
            das Ergebnis ist ``provider``.
        max_evidence: Höchstzahl einzelner Messungen, die als Beleg gespeichert werden.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    window_before_seconds: float = Field(default=30, ge=0)
    window_after_seconds: float = Field(default=60, ge=0)
    layer_share: float = Field(default=0.25, gt=0, le=1)
    clean_share: float = Field(default=0.1, ge=0, le=1)
    max_evidence: int = Field(default=5, ge=0)


PROBE_LAYERS: dict[str, str] = {
    "ping_gateway": "heimnetz",
    "ping_internet": "internet",
    "dns_lookup": "dns",
}
"""Welche Probe welche Schicht misst. ``internet`` wird zu ``provider`` oder ``ziel``."""

PROBE_LABELS: dict[str, str] = {
    "ping_gateway": "Ping router",
    "ping_internet": "Ping internet",
    "dns_lookup": "DNS",
}
"""Lesbare Namen der Probes für Belege (englisch, wie die Weboberfläche)."""

METRIC_NAMES: dict[str, str] = {
    "latency_ms": "avg",
    "max_ms": "max",
    "loss_pct": "loss",
    "jitter_ms": "jitter",
}
"""Kurze englische Namen der Kennzahlen für Belege."""

RECOMMENDATIONS: dict[Layer, str] = {
    Layer.HEIMNETZ: (
        "Move closer to the router or test with a LAN cable.\n"
        "Check cables and restart the router.\n"
        "The problem is in front of the internet line, so the provider cannot help."
    ),
    Layer.PROVIDER: (
        "Check the provider's status page for known outages.\n"
        "Reconnect or restart the router.\n"
        "If it persists, contact the provider and show these measurements."
    ),
    Layer.ZIEL: (
        "Your own line is fine, nothing to fix at home.\nWait, or pick another server or target."
    ),
    Layer.DNS: (
        "Check the affected DNS server (router, Pi-hole).\nTemporarily use another DNS server."
    ),
    Layer.KEINE_STOERUNG: "Nothing to do: it was only a short blip.",
    Layer.UNKLAR: ("Keep watching.\nA traceroute or the agent's diagnosis can bring more clarity."),
}
"""Feste Empfehlung pro Ergebnis: Schritte, getrennt durch Zeilenumbrüche."""

VPN_RECOMMENDATION = (
    "A VPN is active: switch the VPN server, or turn the VPN off briefly and compare.\n"
    "Good without VPN: the VPN is the cause. Still bad: it is the provider.\n"
    "If it persists, contact the provider and show these measurements."
)
"""Empfehlung für ``provider``, wenn der Internetverkehr über ein VPN läuft."""


@dataclass
class StreamSummary:
    """Zusammenfassung einer Messreihe im Zeitfenster.

    Attributes:
        probe: Name der Probe.
        target: Ziel.
        rounds: Bewertbare Runden (ohne ``UNKNOWN``).
        anomalous: Davon auffällig.
        flagged: Auffällige Runden mit ihren Verletzungen, in zeitlicher Reihenfolge.
    """

    probe: str
    target: str
    rounds: int = 0
    anomalous: int = 0
    flagged: list[tuple[Measurement, list[Violation]]] = field(
        default_factory=list[tuple[Measurement, list[Violation]]]
    )

    @property
    def share(self) -> float:
        """Anteil auffälliger Runden (0 bis 1); 0 ohne Runden."""
        return self.anomalous / self.rounds if self.rounds else 0.0

    def disturbed(self, rules: RulesSettings) -> bool:
        """Ob die Messreihe als gestört gilt (Anteil mindestens ``layer_share``)."""
        return self.rounds > 0 and self.share >= rules.layer_share

    def label(self) -> str:
        """Lesbarer Name, z. B. ``"Ping internet 1.1.1.1"``."""
        return f"{PROBE_LABELS.get(self.probe, self.probe)} {self.target}"

    def describe(self) -> str:
        """Kurzbeschreibung, z. B. ``"Ping internet 1.1.1.1: 6 of 15 rounds anomalous (…)"``."""
        text = f"{self.label()}: {self.anomalous} of {self.rounds} rounds anomalous"
        details = self._worst_values()
        return f"{text} ({details})" if details else text

    def _worst_values(self) -> str:
        """Schlimmste Werte je Kennzahl, z. B. ``"loss up to 40 %, error timeout ×2"``."""
        worst: dict[str, float] = {}
        errors: Counter[str] = Counter()
        for _, found in self.flagged:
            for v in found:
                if v.metric == "error":
                    errors[str(v.value)] += 1
                elif isinstance(v.value, float | int):
                    worst[v.metric] = max(worst.get(v.metric, v.value), float(v.value))
        parts: list[str] = []
        for metric, value in worst.items():
            unit = "%" if metric == "loss_pct" else "ms"
            parts.append(f"{METRIC_NAMES.get(metric, metric)} up to {number(value)} {unit}")
        parts += [f"error {code} ×{count}" for code, count in errors.most_common()]
        return ", ".join(parts)


@dataclass(frozen=True)
class RuleResult:
    """Ergebnis der Regel-Baseline, noch ohne Störungsnummer und Zeitstempel.

    Attributes:
        layer: Hauptursache.
        cause: Ursache in ein bis zwei kurzen Sätzen (englisch, ohne Zahlen).
        recommendation: Empfehlung als Schritte, getrennt durch Zeilenumbrüche.
        confidence: Anteil auffälliger Runden der entscheidenden Messreihen
            oder ``None`` bei ``keine_stoerung`` und ``unklar``.
        evidence: Belege, je ``{"measurement_id": int | None, "note": str}``.
    """

    layer: Layer
    cause: str
    recommendation: str
    confidence: float | None
    evidence: list[dict[str, Any]]


def diagnosis_window(
    start_ts: datetime, detected_ts: datetime, rules: RulesSettings
) -> tuple[datetime, datetime]:
    """Gibt das Zeitfenster zurück, dessen Messungen in die Diagnose einfließen.

    Args:
        start_ts: Beginn der Störung (erste auffällige Runde der auslösenden Messreihe).
        detected_ts: Die Runde, mit der die Störung erkannt wurde.
        rules: Abschnitt ``[rules]``.

    Returns:
        Beginn und Ende (einschließlich).
    """
    return (
        start_ts - timedelta(seconds=rules.window_before_seconds),
        detected_ts + timedelta(seconds=rules.window_after_seconds),
    )


def summarize_streams(
    measurements: Sequence[Measurement], thresholds: ThresholdsSettings
) -> dict[tuple[str, str], StreamSummary]:
    """Bewertet alle Runden und fasst sie pro Messreihe zusammen.

    Args:
        measurements: Messrunden, beliebige Reihenfolge.
        thresholds: Schwellen aus der Konfiguration.

    Returns:
        Zusammenfassung pro (Probe, Ziel), sortiert nach Probe und Ziel.
    """
    summaries: dict[tuple[str, str], StreamSummary] = {}
    for m in sorted(measurements, key=lambda m: (m.ts, m.id)):
        state, found = assess(m, thresholds)
        if state is Assessment.UNKNOWN:
            continue
        summary = summaries.setdefault(m.stream, StreamSummary(m.probe, m.target))
        summary.rounds += 1
        if state is Assessment.ANOMALOUS:
            summary.anomalous += 1
            summary.flagged.append((m, found))
    return dict(sorted(summaries.items()))


def diagnose(
    measurements: Sequence[Measurement],
    thresholds: ThresholdsSettings,
    rules: RulesSettings,
    *,
    detected_ts: datetime,
    gateway: str | None = None,
    vpn: str = "",
) -> RuleResult:
    """Bestimmt die Ursache einer Störung nach dem Entscheidungsbaum.

    Args:
        measurements: Alle Runden im Zeitfenster aus dem Netzwerk-Kontext der Störung.
        thresholds: Schwellen aus der Konfiguration.
        rules: Abschnitt ``[rules]`` der Konfiguration.
        detected_ts: Zeitpunkt der Runde, die die Störung ausgelöst hat.
        gateway: Adresse des Heimrouters (um den Router-DNS zu erkennen) oder ``None``.
        vpn: Name des VPN-Adapters oder ``""`` (ändert Text und Empfehlung bei ``provider``).

    Returns:
        Das Ergebnis mit Ursache, Empfehlung, Sicherheit und Belegen.
    """
    summaries = summarize_streams(measurements, thresholds)
    by_layer: dict[str, list[StreamSummary]] = {}
    for summary in summaries.values():
        layer = PROBE_LAYERS.get(summary.probe)
        if layer is not None:
            by_layer.setdefault(layer, []).append(summary)

    def disturbed(layer: str) -> list[StreamSummary]:
        return [s for s in by_layer.get(layer, []) if s.disturbed(rules)]

    overview = [{"measurement_id": None, "note": s.describe()} for s in summaries.values()]

    def result(layer: Layer, cause: str, decisive: list[StreamSummary], **kw: Any) -> RuleResult:
        confidence = (
            round(max(s.share for s in decisive), 2) if decisive and layer in _CERTAIN else None
        )
        evidence = overview + _worst_rounds(decisive, rules.max_evidence)
        recommendation = kw.get("recommendation", RECOMMENDATIONS[layer])
        return RuleResult(layer, cause, recommendation, confidence, evidence)

    # 1. Heimnetz: Alles läuft über den Router; ist er gestört, ist er die Ursache.
    if gateway_bad := disturbed("heimnetz"):
        return result(
            Layer.HEIMNETZ,
            "The connection to your router is disturbed. Internet and DNS run through the "
            "router, so the home network is the cause.",
            gateway_bad,
        )

    # 2. Internet: nur einzelne Ziele gestört und die übrigen sauber → Ziel, sonst Provider.
    internet = by_layer.get("internet", [])
    if internet_bad := disturbed("internet"):
        others = [s for s in internet if s not in internet_bad]
        if others and all(s.share < rules.clean_share for s in others):
            names = " and ".join(s.target for s in internet_bad)
            verb = "is" if len(internet_bad) == 1 else "are"
            return result(
                Layer.ZIEL,
                f"Only {names} {verb} disturbed; the other internet targets and the router "
                "are fine. The problem is at that target or on the way there, not on your line.",
                internet_bad,
            )
        behind = (
            f"at the provider or the VPN ({vpn})" if vpn else "at your internet line or provider"
        )
        which = (
            "All internet targets are disturbed"
            if not others
            else "Some internet targets are disturbed and the others are affected too"
        )
        return result(
            Layer.PROVIDER,
            f"{which}, while the router is fine. The problem is behind the router, {behind}.",
            internet_bad,
            recommendation=VPN_RECOMMENDATION if vpn else RECOMMENDATIONS[Layer.PROVIDER],
        )

    # 3. DNS: Router-DNS allein oder alle DNS-Server.
    dns_all = by_layer.get("dns", [])
    if dns_bad := disturbed("dns"):
        if len(dns_bad) == len(dns_all) and len(dns_all) > 1:
            which = "All DNS servers are"
        elif gateway is not None and all(s.target == gateway for s in dns_bad):
            which = "The router's DNS is"
        else:
            which = "Some DNS servers are" if len(dns_bad) > 1 else "One DNS server is"
        return result(
            Layer.DNS,
            f"{which} slow or failing, while the pings are fine. Websites may load slowly; "
            "games that are already connected are not affected.",
            dns_bad,
        )

    # 4. Keine Schicht gestört: kurzer Ausreißer oder unklar.
    later = [m for s in summaries.values() for m, _ in s.flagged if m.ts > detected_ts]
    percent = f"{rules.layer_share:.0%}"
    if not later:
        return result(
            Layer.KEINE_STOERUNG,
            f"Only a short blip: no stream was anomalous in at least {percent} of its rounds, "
            "and no anomalous round followed the triggering one.",
            [],
        )
    return result(
        Layer.UNKLAR,
        f"There are anomalous rounds, but no stream was anomalous in at least {percent} of its "
        "rounds. The measurements are not enough for a clear cause.",
        [s for s in summaries.values() if s.anomalous],
    )


_CERTAIN = {Layer.HEIMNETZ, Layer.PROVIDER, Layer.ZIEL, Layer.DNS}
"""Ergebnisse, für die eine Sicherheit berechnet wird."""


def _worst_rounds(summaries: Sequence[StreamSummary], limit: int) -> list[dict[str, Any]]:
    """Wählt die auffälligsten Einzelrunden als Belege aus.

    Reihenfolge: mehr Verletzungen zuerst, dann mehr Verlust, dann höhere Antwortzeit.
    """
    flagged = [(m, found) for s in summaries for m, found in s.flagged]
    flagged.sort(
        key=lambda item: (
            -len(item[1]),
            -(item[0].loss_pct or 0),
            -(item[0].max_ms or item[0].latency_ms or 0),
            item[0].id,
        )
    )
    return [
        {
            "measurement_id": m.id,
            "note": f"{PROBE_LABELS.get(m.probe, m.probe)} {m.target} at {to_iso(m.ts)}: "
            + ", ".join(_violation_text(v) for v in found),
        }
        for m, found in flagged[:limit]
    ]


def _violation_text(violation: Violation) -> str:
    """Verletzung auf Englisch, z. B. ``"loss 20 % > 0 %"`` (wie in der Weboberfläche)."""
    if violation.metric == "error":
        return f"error {violation.value}"
    unit = "%" if violation.metric == "loss_pct" else "ms"
    name = METRIC_NAMES.get(violation.metric, violation.metric)
    limit = number(violation.threshold or 0)
    return f"{name} {number(float(violation.value))} {unit} > {limit} {unit}"
