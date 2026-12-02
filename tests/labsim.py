"""Simuliertes Störungslabor: erzeugt Messreihen für die 10 Szenarien aus ``docs/diagnose.md``.

Das echte Labor (Docker + netem) kommt in Sprint 3. Bis dahin simuliert dieses
Modul dieselbe Topologie auf Ebene einzelner Echos, damit Erkennung und
Regel-Diagnose schon jetzt gegen alle Szenarien getestet werden können:

    [ client ] ── lan ── [ router ] ── wan ── [ 1.1.1.1 ]   Ping-Ziel, DNS
                                              [ 9.9.9.9 ]   Ping-Ziel

Jeder Abschnitt (``lan``, ``wan``, ein einzelnes Ziel, der DNS-Dienst) hat
netem-artige Einstellungen: Verzögerung, Schwankung, Verlust. Ein Echo nimmt
alle Abschnitte auf seinem Weg mit. Die Ping-Runde wird mit derselben
``summarize()`` zusammengefasst wie im echten Messdienst. Der Zufall ist mit
einem festen Startwert gesät: Gleiche Eingabe, gleiche Messreihe.

Die Reihenfolge beim Speichern ist wie im echten Dienst: Eine Ping-Runde wird
erst nach ihren 10 Echos gespeichert, eine DNS-Runde sofort. Die IDs in der
Datenbank folgen also nicht genau den Zeitstempeln.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from rootping.analysis.model import Layer
from rootping.platform import NetworkContext
from rootping.probes.base import ProbeResult
from rootping.probes.summary import summarize
from rootping.storage import EventType, Storage

T0 = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)
"""Start jedes simulierten Laufs."""

ROUTER = "192.168.1.1"
INTERNET = ("1.1.1.1", "9.9.9.9")
DNS_PUBLIC = "1.1.1.1"
HOME = NetworkContext(ROUTER, "eth0")

PING_INTERVAL_S = 10
ECHOES = 10
DNS_INTERVAL_S = 30
PING_TIMEOUT_MS = 2000
DNS_TIMEOUT_MS = 3000


@dataclass(frozen=True)
class Netem:
    """Einstellungen eines Abschnitts wie bei ``tc netem``.

    Attributes:
        delay_ms: Zusätzliche Verzögerung.
        jitter_ms: Gleichverteilte Schwankung ± um die Verzögerung.
        loss: Verlustwahrscheinlichkeit pro Paket (0 bis 1).
        down: Zeitpunkte (Sekunden seit Start) → ob der Abschnitt gerade komplett ausfällt.
    """

    delay_ms: float = 0
    jitter_ms: float = 0
    loss: float = 0
    down: Callable[[float], bool] | None = None


@dataclass(frozen=True)
class Scenario:
    """Ein Laborszenario.

    Attributes:
        name: Name wie in ``docs/diagnose.md``.
        expected: Erwartete Hauptursache (Ground Truth).
        segments: netem pro Abschnitt: ``lan``, ``wan``, ``dns`` oder eine Ziel-Adresse.
        expected_other: Weitere erwartete Ursachen (nur Szenario 9).
    """

    name: str
    expected: Layer
    segments: dict[str, Netem] = field(default_factory=dict[str, Netem])
    expected_other: tuple[Layer, ...] = ()


def _every_30s_for_3s(t: float) -> bool:
    """Aussetzer: alle 30 s für 3 s komplett weg."""
    return t % 30 < 3


SCENARIOS: list[Scenario] = [
    Scenario("normal", Layer.KEINE_STOERUNG),
    Scenario("heimnetz_verlust", Layer.HEIMNETZ, {"lan": Netem(loss=0.10)}),
    Scenario("heimnetz_jitter", Layer.HEIMNETZ, {"lan": Netem(delay_ms=20, jitter_ms=30)}),
    Scenario("provider_verlust", Layer.PROVIDER, {"wan": Netem(loss=0.05)}),
    Scenario("provider_latenz", Layer.PROVIDER, {"wan": Netem(delay_ms=80)}),
    Scenario("ziel_verlust", Layer.ZIEL, {"9.9.9.9": Netem(loss=0.30)}),
    Scenario("dns_aus", Layer.DNS, {"dns": Netem(loss=1.0)}),
    Scenario("dns_langsam", Layer.DNS, {"dns": Netem(delay_ms=300)}),
    Scenario(
        "kombiniert",
        Layer.PROVIDER,
        {"wan": Netem(loss=0.02), "dns": Netem(delay_ms=200)},
        expected_other=(Layer.DNS,),
    ),
    Scenario("aussetzer", Layer.PROVIDER, {"wan": Netem(down=_every_30s_for_3s)}),
]
"""Die 10 Szenarien aus ``docs/diagnose.md``, Abschnitt „Testszenarien fürs Labor“."""


class LabSimulator:
    """Erzeugt Messrunden für ein Szenario und speichert sie wie der echte Messdienst."""

    def __init__(self, scenario: Scenario, seed: int = 1) -> None:
        """Bereitet die Simulation vor.

        Args:
            scenario: Das Szenario.
            seed: Startwert des Zufalls (für Wiederholungen mit anderem Zufall).
        """
        self.scenario = scenario
        self.rng = random.Random(f"{scenario.name}-{seed}")

    def _segment(self, name: str, t: float, active: bool) -> tuple[float, bool]:
        """Verzögerung und Verlust eines Abschnitts für ein Paket zur Zeit ``t``."""
        netem = self.scenario.segments.get(name) if active else None
        if netem is None:
            return 0.0, False
        if netem.down is not None and netem.down(t):
            return 0.0, True
        delay = netem.delay_ms + self.rng.uniform(-netem.jitter_ms, netem.jitter_ms)
        return max(0.0, delay), self.rng.random() < netem.loss

    def _path(self, segments: list[str], base_ms: float, t: float, active: bool) -> float | None:
        """Antwortzeit über mehrere Abschnitte oder ``None`` bei Verlust."""
        total = base_ms + self.rng.uniform(-0.3, 0.3) * max(1.0, base_ms / 10)
        for name in segments:
            delay, lost = self._segment(name, t, active)
            if lost:
                return None
            total += delay
        return max(0.1, total)

    def ping_round(self, target: str, start_s: float, active: bool) -> ProbeResult:
        """Simuliert eine Ping-Runde (10 Echos im Abstand von 1 s)."""
        if target == ROUTER:
            segments, base = ["lan"], 2.0
        else:
            segments, base = ["lan", "wan", target], 15.0
        rtts: list[float | None] = []
        for i in range(ECHOES):
            rtt = self._path(segments, base, start_s + i, active)
            rtts.append(rtt if rtt is not None and rtt <= PING_TIMEOUT_MS else None)
        s = summarize(rtts)
        probe = "ping_gateway" if target == ROUTER else "ping_internet"
        ts = T0 + timedelta(seconds=start_s)
        if s.received == 0:
            return ProbeResult(probe, target, ts, ok=False, loss_pct=100.0, error="no_reply")
        return ProbeResult(
            probe, target, ts, True, s.avg_ms, s.loss_pct, s.jitter_ms, s.max_ms, None
        )

    def dns_round(self, target: str, start_s: float, active: bool) -> ProbeResult:
        """Simuliert eine DNS-Abfrage beim Router-DNS oder beim öffentlichen DNS."""
        if target == ROUTER:
            segments, base = ["lan", "dns"], 5.0
        else:
            segments, base = ["lan", "wan", "dns"], 20.0
        latency = self._path(segments, base, start_s, active)
        ts = T0 + timedelta(seconds=start_s)
        if latency is None or latency > DNS_TIMEOUT_MS:
            return ProbeResult("dns_lookup", target, ts, ok=False, error="timeout")
        return ProbeResult("dns_lookup", target, ts, ok=True, latency_ms=latency)

    def run(
        self,
        storage: Storage,
        *,
        before_s: float = 120,
        during_s: float = 180,
        after_s: float = 120,
        on_saved: Callable[[], None] | None = None,
    ) -> tuple[datetime, datetime]:
        """Simuliert einen Lauf und speichert ihn: normal, gestört, wieder normal.

        Args:
            storage: Frische Datenbank.
            before_s: Sekunden ohne Störung am Anfang.
            during_s: Sekunden mit Störung.
            after_s: Sekunden ohne Störung am Ende.
            on_saved: Wird nach jeder gespeicherten Runde aufgerufen (wie im Messdienst).

        Returns:
            Beginn und Ende der Störungsphase.
        """
        total = before_s + during_s + after_s
        context_id = storage.context_id_for(HOME, T0)
        storage.add_event(EventType.SERVICE_START, T0, None)
        pending: list[tuple[float, int, ProbeResult]] = []
        order = 0

        def active(t: float) -> bool:
            return before_s <= t < before_s + during_s

        t = 0.0
        while t < total:
            for target in (ROUTER, *INTERNET):
                result = self.ping_round(target, t, active(t))
                saved_at = t + ECHOES + (0 if result.ok else PING_TIMEOUT_MS / 1000)
                pending.append((saved_at, order, result))
                order += 1
            t += PING_INTERVAL_S
        t = 0.0
        while t < total:
            for target in (ROUTER, DNS_PUBLIC):
                result = self.dns_round(target, t, active(t))
                pending.append((t + (result.latency_ms or DNS_TIMEOUT_MS) / 1000, order, result))
                order += 1
            t += DNS_INTERVAL_S
        for _, _, result in sorted(pending, key=lambda p: (p[0], p[1])):
            storage.save_measurements([result], context_id)
            if on_saved is not None:
                on_saved()
        storage.add_event(EventType.SERVICE_STOP, T0 + timedelta(seconds=total + 15), context_id)
        if on_saved is not None:
            on_saved()
        start = T0 + timedelta(seconds=before_s)
        return start, start + timedelta(seconds=during_s)
