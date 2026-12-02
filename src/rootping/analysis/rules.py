"""Regel-Baseline: Welche Schicht ist schuld? Ein fester Entscheidungsbaum.

Die Regeln sind bewusst einfach und deterministisch: gleiche Messwerte, gleiches
Ergebnis (``docs/diagnose.md``, „Regel-Baseline“; ADR-003). Sie sind die
Vergleichsgröße für den Claude-Agenten ab Sprint 4.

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
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from rootping.analysis.anomaly import METRIC_LABELS, ThresholdsSettings, assess, describe, number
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
    "ping_gateway": "Router-Ping",
    "ping_internet": "Internet-Ping",
    "dns_lookup": "DNS",
}
"""Lesbare Namen der Probes für Ursache und Belege."""

RECOMMENDATIONS: dict[Layer, str] = {
    Layer.HEIMNETZ: (
        "WLAN-Empfang, Kabel und Router prüfen: näher an den Router, testweise per LAN-Kabel, "
        "Router neu starten. Das Problem liegt vor dem Internetanschluss."
    ),
    Layer.PROVIDER: (
        "Störungsmeldungen des Providers prüfen und den Router neu verbinden. Hält es an, "
        "den Provider mit diesen Messwerten kontaktieren."
    ),
    Layer.ZIEL: (
        "Die eigene Leitung ist in Ordnung. Abwarten oder ein anderes Ziel bzw. einen "
        "anderen Server wählen."
    ),
    Layer.DNS: (
        "Den betroffenen DNS-Server prüfen (Router, Pi-hole) oder vorübergehend einen "
        "anderen DNS-Server eintragen."
    ),
    Layer.KEINE_STOERUNG: "Nichts zu tun: Es war nur ein kurzer Ausreißer.",
    Layer.UNKLAR: (
        "Weiter beobachten. Für mehr Klarheit helfen ein Traceroute oder die Diagnose des Agenten."
    ),
}
"""Feste Empfehlung pro Ergebnis."""

VPN_RECOMMENDATION = (
    "Ein VPN ist aktiv: VPN-Server wechseln oder das VPN kurz ausschalten und vergleichen. "
    "Ist es ohne VPN gut, liegt es am VPN, sonst am Provider."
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
        """Lesbarer Name, z. B. ``"Internet-Ping 1.1.1.1"``."""
        return f"{PROBE_LABELS.get(self.probe, self.probe)} {self.target}"

    def describe(self) -> str:
        """Kurzbeschreibung, z. B. ``"Internet-Ping 1.1.1.1: 6 von 15 Runden auffällig (…)"``."""
        text = f"{self.label()}: {self.anomalous} von {self.rounds} Runden auffällig"
        details = self._worst_values()
        return f"{text} ({details})" if details else text

    def _worst_values(self) -> str:
        """Schlimmste Werte je Kennzahl, z. B. ``"Verlust bis 40 %, Fehler timeout ×2"``."""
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
            parts.append(f"{METRIC_LABELS.get(metric, metric)} bis {number(value)} {unit}")
        parts += [f"Fehler {code} ×{count}" for code, count in errors.most_common()]
        return ", ".join(parts)


@dataclass(frozen=True)
class RuleResult:
    """Ergebnis der Regel-Baseline, noch ohne Störungsnummer und Zeitstempel.

    Attributes:
        layer: Hauptursache.
        cause: Ursache in einem Satz.
        recommendation: Empfehlung.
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
            f"Die Verbindung zum Router ist gestört ({_join(gateway_bad)}). Weil Internet und "
            "DNS über den Router laufen, gilt das Heimnetz als Ursache.",
            gateway_bad,
        )

    # 2. Internet: nur einzelne Ziele gestört und die übrigen sauber → Ziel, sonst Provider.
    internet = by_layer.get("internet", [])
    if internet_bad := disturbed("internet"):
        others = [s for s in internet if s not in internet_bad]
        if others and all(s.share < rules.clean_share for s in others):
            names = ", ".join(s.target for s in internet_bad)
            return result(
                Layer.ZIEL,
                f"Nur {names} ist gestört ({_join(internet_bad)}), die übrigen Internet-Ziele "
                "sind sauber, der Router ist nicht gestört. Das Problem liegt beim Ziel oder "
                "auf dem Weg dorthin, nicht an der eigenen Leitung.",
                internet_bad,
            )
        behind = f"beim Provider oder beim VPN ({vpn})" if vpn else "beim Anschluss oder Provider"
        which = (
            "Alle Internet-Ziele sind gestört"
            if not others
            else "Ein Teil der Internet-Ziele ist gestört, die übrigen sind mitbetroffen"
        )
        return result(
            Layer.PROVIDER,
            f"{which} ({_join(internet)}), der Router ist nicht gestört. Das Problem liegt "
            f"hinter dem Router, {behind}.",
            internet_bad,
            recommendation=VPN_RECOMMENDATION if vpn else RECOMMENDATIONS[Layer.PROVIDER],
        )

    # 3. DNS: Router-DNS allein oder alle DNS-Server.
    dns_all = by_layer.get("dns", [])
    if dns_bad := disturbed("dns"):
        if len(dns_bad) == len(dns_all) and len(dns_all) > 1:
            which = "Alle DNS-Server sind"
        elif gateway is not None and all(s.target == gateway for s in dns_bad):
            which = "Der DNS des Routers ist"
        else:
            which = "Einzelne DNS-Server sind" if len(dns_bad) > 1 else "Ein DNS-Server ist"
        return result(
            Layer.DNS,
            f"{which} langsam oder gestört ({_join(dns_bad)}), die Pings sind nicht gestört.",
            dns_bad,
        )

    # 4. Keine Schicht gestört: kurzer Ausreißer oder unklar.
    later = [m for s in summaries.values() for m, _ in s.flagged if m.ts > detected_ts]
    percent = f"{rules.layer_share:.0%}"
    if not later:
        return result(
            Layer.KEINE_STOERUNG,
            "Nur ein kurzer Ausreißer: Keine Messreihe war in mindestens "
            f"{percent} ihrer Runden auffällig, und nach der auslösenden Runde kam keine "
            "auffällige mehr.",
            [],
        )
    return result(
        Layer.UNKLAR,
        f"Es gibt auffällige Runden, aber keine Messreihe war in mindestens {percent} ihrer "
        "Runden auffällig. Die Messwerte reichen nicht für eine eindeutige Ursache.",
        [s for s in summaries.values() if s.anomalous],
    )


_CERTAIN = {Layer.HEIMNETZ, Layer.PROVIDER, Layer.ZIEL, Layer.DNS}
"""Ergebnisse, für die eine Sicherheit berechnet wird."""


def _join(summaries: Sequence[StreamSummary]) -> str:
    """Verbindet die Kurzbeschreibungen mehrerer Messreihen mit Semikolon."""
    return "; ".join(s.describe() for s in summaries)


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
            "note": f"{PROBE_LABELS.get(m.probe, m.probe)} {m.target} um {to_iso(m.ts)}: "
            + ", ".join(describe(v) for v in found),
        }
        for m, found in flagged[:limit]
    ]
