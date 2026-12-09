"""Simuliertes Labor für ``rootping lab demo``: läuft überall, auch unter Windows, in Sekunden.

Das echte Labor braucht einen Linux-Kernel (netem). Die Demo rechnet dasselbe
Labornetz (``topology``) und dieselben Szenarien (``scenarios``) stattdessen
auf Ebene einzelner Pakete nach: Jedes Echo und jede DNS-Abfrage nimmt die
Verzögerung, Schwankung und den Verlust aller Abschnitte auf seinem Weg mit.
Die netem-Parameter der Szenarien werden dafür gelesen (``delay``, ``loss``,
``rate``/``limit``), nicht nachprogrammiert.

**Echt** sind danach alle Schritte von RootPing: Zusammenfassen der Ping-Runden
(``summarize``), Speichern, Erkennung, Regel-Diagnose (und später der Agent).
**Simuliert** ist nur das Netz. Die Ergebnisse sind deshalb eine Vorschau,
nicht die Auswertung: Die verbindlichen Laborläufe kommen aus dem echten Labor
(``docs/labor.md``, Abschnitt „Demo“).

Wege durch das Labornetz (wie in ``topology``)::

    Ping Router           lan
    Ping Ziel A / B       lan, wan, upload (+ ziel_b)
    DNS beim Router       lan, Weiterleitung, wan, upload, dns
    DNS-Server direkt     lan, wan, upload, dns
"""

import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from rootping import __version__
from rootping.analysis.model import LabRun
from rootping.config import Settings
from rootping.lab import topology as topo
from rootping.lab.runner import Phases, git_version
from rootping.lab.scenarios import Action, Fault, Scenario
from rootping.platform import NetworkContext
from rootping.probes.base import ProbeResult
from rootping.probes.summary import summarize
from rootping.service import build_analyzer, build_probes
from rootping.storage import EventType, Storage
from rootping.timeutil import utc_now

PING_INTERVAL_S = 10
ECHOES = 10
DNS_INTERVAL_S = 30
PING_TIMEOUT_MS = 2000
DNS_TIMEOUT_MS = 3000
BASE_MS = {"lan": 0.3, "wan": 0.2, "dns": 0.5}
"""Grundlatenz ohne Störung je Abschnitt, etwa wie im echten Labor (unter 1 ms)."""
PACKET_BITS = 1500 * 8
"""Größe eines vollen Pakets in der Warteschlange (``bufferbloat``)."""

CONTEXT = NetworkContext(topo.ROUTER, "lan0", host="rootping-demo", local_ip=topo.CLIENT)


@dataclass(frozen=True)
class NetemParams:
    """Die Teile eines netem-Befehls, die die Simulation kennt.

    Attributes:
        delay_ms: Verzögerung.
        jitter_ms: Schwankung ± um die Verzögerung (gleichverteilt).
        loss: Verlustwahrscheinlichkeit (0 bis 1).
        queue_ms: Längste Wartezeit in der Warteschlange bei ``rate``/``limit``
            (wirkt nur, solange ein Upload die Leitung füllt).
    """

    delay_ms: float = 0
    jitter_ms: float = 0
    loss: float = 0
    queue_ms: float = 0


def parse_netem(text: str) -> NetemParams:
    """Liest ``delay``, ``loss``, ``rate`` und ``limit`` aus netem-Parametern.

    Args:
        text: z. B. ``"delay 20ms 30ms"``, ``"loss 5%"``, ``"rate 5mbit limit 100"``.

    Raises:
        ValueError: Ein Teil ist unbekannt (dann müsste die Simulation erweitert werden).
    """
    words = text.split()
    delay = jitter = loss = 0.0
    rate_bits: float | None = None
    limit = 1000  # netem-Standard
    i = 0
    while i < len(words):
        word = words[i]
        if word == "delay":
            delay = _ms(words[i + 1])
            if i + 2 < len(words) and words[i + 2].endswith("ms"):
                jitter = _ms(words[i + 2])
                i += 1
            i += 2
        elif word == "loss":
            loss = float(words[i + 1].rstrip("%")) / 100
            i += 2
        elif word == "rate":
            rate_bits = float(words[i + 1].removesuffix("mbit")) * 1_000_000
            i += 2
        elif word == "limit":
            limit = int(words[i + 1])
            i += 2
        else:
            raise ValueError(f"netem-Parameter {word!r} kennt die Simulation nicht")
    queue = limit * PACKET_BITS / rate_bits * 1000 if rate_bits else 0.0
    return NetemParams(delay, jitter, loss, queue)


def _ms(value: str) -> float:
    """``"20ms"`` → 20.0."""
    return float(value.removesuffix("ms"))


class Simulator:
    """Rechnet Messrunden für ein Szenario aus und speichert sie wie der Messdienst.

    Args:
        scenario: Das Szenario.
        phases: Dauer der Phasen (wie im echten Labor).
        seed: Startwert des Zufalls; gleicher Startwert, gleicher Lauf.
    """

    def __init__(self, scenario: Scenario, phases: Phases, seed: int = 1) -> None:
        """Bereitet die Simulation vor."""
        self.scenario = scenario
        self.phases = phases
        self.rng = random.Random(f"{scenario.name}-{seed}")
        self.during_s = phases.during_for(scenario)
        self._faults = {f.link: (f, parse_netem(f.netem)) for f in scenario.faults}

    def _disturbed(self, t: float) -> bool:
        """Ob ``t`` Sekunden nach Start in der Störungsphase liegt."""
        return self.phases.before_s <= t < self.phases.before_s + self.during_s

    def _segment(self, link: str, t: float, *, router_icmp: bool = False) -> float | None:
        """Verzögerung eines Abschnitts zur Zeit ``t`` oder ``None`` bei Verlust."""
        delay = BASE_MS.get(link, 0.0) * self.rng.uniform(0.5, 1.5)
        found = self._faults.get(link)
        if found is None or not self._disturbed(t):
            return delay
        fault, netem = found
        if fault.only_router_icmp and not router_icmp:
            return delay
        if fault.pulse and not fault.pulse.active(t - self.phases.before_s):
            return delay
        if self.rng.random() < netem.loss:
            return None
        delay += max(0.0, netem.delay_ms + self.rng.uniform(-netem.jitter_ms, netem.jitter_ms))
        if netem.queue_ms and Action.UPLOAD in self.scenario.actions:
            delay += netem.queue_ms * self.rng.uniform(0.7, 1.0)
        return delay

    def _service_down(self, action: Action, t: float) -> bool:
        """Ob ein Dienst zur Zeit ``t`` durch eine Aktion des Szenarios angehalten ist."""
        return action in self.scenario.actions and self._disturbed(t)

    def _path(self, links: list[str], t: float, *, router_icmp: bool = False) -> float | None:
        """Antwortzeit über mehrere Abschnitte oder ``None`` bei Verlust."""
        total = 0.0
        for link in links:
            delay = self._segment(link, t, router_icmp=router_icmp)
            if delay is None:
                return None
            total += delay
        return total

    def ping_round(self, target: str, start_s: float, t0: datetime) -> ProbeResult:
        """Eine Ping-Runde mit 10 Echos im Abstand von 1 s."""
        if target == topo.ROUTER:
            links, probe = ["lan"], "ping_gateway"
        else:
            links = ["lan", "wan", "upload"] + (["ziel_b"] if target == topo.ZIEL_B else [])
            probe = "ping_internet"
        rtts: list[float | None] = []
        for i in range(ECHOES):
            rtt = self._path(links, start_s + i, router_icmp=target == topo.ROUTER)
            rtts.append(rtt if rtt is not None and rtt <= PING_TIMEOUT_MS else None)
        s = summarize(rtts)
        ts = t0 + timedelta(seconds=start_s)
        if s.received == 0:
            return ProbeResult(probe, target, ts, ok=False, loss_pct=100.0, error="no_reply")
        return ProbeResult(
            probe, target, ts, True, s.avg_ms, s.loss_pct, s.jitter_ms, s.max_ms, None
        )

    def dns_round(self, server: str, start_s: float, t0: datetime) -> ProbeResult:
        """Eine DNS-Abfrage beim Router (Weiterleitung) oder beim DNS-Server."""
        ts = t0 + timedelta(seconds=start_s)
        down = self._service_down(Action.STOP_DNS, start_s)
        if server == topo.ROUTER:
            down = down or self._service_down(Action.STOP_ROUTER_DNS, start_s)
        latency = None if down else self._path(["lan", "wan", "upload", "dns"], start_s)
        if latency is None or latency > DNS_TIMEOUT_MS:
            return ProbeResult("dns_lookup", server, ts, ok=False, error="timeout")
        return ProbeResult("dns_lookup", server, ts, ok=True, latency_ms=latency + 1.0)

    def run(self, storage: Storage, t0: datetime) -> tuple[datetime, datetime]:
        """Rechnet einen ganzen Lauf aus und speichert ihn in der Reihenfolge des Messdiensts.

        Eine Ping-Runde wird erst nach ihren 10 Echos gespeichert, eine DNS-Runde
        sofort; nach jeder gespeicherten Runde läuft die Erkennung wie live.

        Args:
            storage: Frische Datenbank.
            t0: Startzeitpunkt des Laufs.

        Returns:
            Beginn und Ende der Störungsphase.
        """
        total = self.phases.before_s + self.during_s + self.phases.after_s
        context_id = storage.context_id_for(CONTEXT, t0)
        storage.add_event(EventType.SERVICE_START, t0, None)
        pending: list[tuple[float, int, ProbeResult]] = []
        for t in range(0, int(total), PING_INTERVAL_S):
            for target in (topo.ROUTER, topo.ZIEL_A, topo.ZIEL_B):
                result = self.ping_round(target, t, t0)
                saved = t + ECHOES + (0 if result.ok else PING_TIMEOUT_MS / 1000)
                pending.append((saved, len(pending), result))
        for t in range(0, int(total), DNS_INTERVAL_S):
            for server in (topo.ROUTER, topo.DNS):
                result = self.dns_round(server, t, t0)
                wait = (result.latency_ms or DNS_TIMEOUT_MS) / 1000
                pending.append((t + wait, len(pending), result))

        settings = Settings()
        analyzer = build_analyzer(settings, storage, storage, build_probes(settings))
        analyzer.start_at(None)
        for _, _, result in sorted(pending, key=lambda p: (p[0], p[1])):
            storage.save_measurements([result], context_id)
            analyzer.process_new()
        storage.add_event(EventType.SERVICE_STOP, t0 + timedelta(seconds=total + 15), context_id)
        analyzer.process_new()
        analyzer.finish()
        start = t0 + timedelta(seconds=self.phases.before_s)
        return start, start + timedelta(seconds=self.during_s)


def run_demo(
    scenario: Scenario,
    out_dir: Path,
    phases: Phases,
    seed: int = 1,
    now: Callable[[], datetime] = utc_now,
) -> Path:
    """Simuliert einen Laborlauf und speichert ihn wie ein echter Lauf (mit ``lab_runs``).

    Der Lauf endet „jetzt“, damit er in der Weboberfläche als frisch erscheint.

    Args:
        scenario: Das Szenario.
        out_dir: Ordner für die Datenbank.
        phases: Dauer der Phasen.
        seed: Startwert des Zufalls (auch Nummer der Wiederholung).
        now: Uhr (Tests ersetzen sie).

    Returns:
        Pfad der Datenbank.
    """
    simulator = Simulator(scenario, phases, seed)
    total = phases.before_s + simulator.during_s + phases.after_s
    t0 = now() - timedelta(seconds=total)
    stamp = now().strftime("%Y%m%d-%H%M%S")
    path = out_dir / f"{stamp}-{scenario.number:02d}-{scenario.name}-{seed}-demo.db"
    path.unlink(missing_ok=True)
    with Storage.open(path) as storage:
        start, end = simulator.run(storage, t0)
        storage.add_lab_run(
            LabRun(
                scenario=scenario.name,
                expected_layer=scenario.expected,
                expected_other=list(scenario.expected_other),
                start_ts=start,
                end_ts=end,
                params={
                    "number": scenario.number,
                    "repeat": seed,
                    "mode": "simulation",
                    "faults": scenario.describe(),
                    "phases": {"before_s": phases.before_s, "during_s": simulator.during_s,
                               "after_s": phases.after_s},
                    "rootping": __version__,
                    "git": git_version(),
                },
            )
        )  # fmt: skip
    return path


def simulated_faults(scenario: Scenario) -> list[Fault]:
    """Gibt die Störungen eines Szenarios zurück; prüft dabei, dass die Simulation sie kennt.

    Raises:
        ValueError: Ein netem-Parameter ist der Simulation unbekannt.
    """
    for fault in scenario.faults:
        parse_netem(fault.netem)
    return list(scenario.faults)
