"""``rootping lab check``: Prüft in etwa 30 Sekunden, ob das Labor auf diesem Rechner läuft.

Schritte: Netz aufbauen, Pings und DNS durch das Labornetz, eine netem-Störung
(Verzögerung im Provider-Abschnitt) und der Filter für ICMP vom Router
(Szenario ``router_ping_langsam``). Jeder Schritt meldet OK oder FEHLER mit
Messwert, damit man sieht, woran es liegt (``docs/labor.md``, „Fehlersuche“).
"""

import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass

from rootping.lab import topology as topo
from rootping.lab.runner import STARTUP_S, Services
from rootping.lab.scenarios import Fault
from rootping.lab.topology import LabError, Topology

TEST_DELAY_MS = 100
"""Verzögerung, mit der netem geprüft wird."""

ROUTER_DELAY_MS = 50
"""Verzögerung für den Test „nur ICMP vom Router“."""

FAST_MS = 20.0
"""Darunter gilt eine Antwort im Labor als ungestört (ohne Störung meist unter 1 ms)."""


@dataclass(frozen=True)
class Step:
    """Ergebnis eines Prüfschritts.

    Attributes:
        name: Was geprüft wurde.
        ok: Ob es geklappt hat.
        detail: Messwert oder Fehlermeldung.
    """

    name: str
    ok: bool
    detail: str


Measure = Callable[[str, str], str]
"""Misst im Client: (``"ping"`` oder ``"dns"``, Ziel) → Ergebniszeile von ``lab.measure``."""


def client_measure(python: str) -> Measure:
    """Gibt eine Messfunktion zurück, die ``rootping.lab.measure`` im Client ausführt."""

    def measure(kind: str, target: str) -> str:
        args = topo.in_ns("client", [python, "-m", "rootping.lab.measure", kind, target])
        done = subprocess.run(args, capture_output=True, text=True, check=False, timeout=30)
        if done.returncode != 0:
            return f"fehler {done.stderr.strip().splitlines()[-1:] or done.returncode}"
        return done.stdout.strip()

    return measure


def _ms(value: str) -> float | None:
    """Liest eine Zahl aus einer Ergebniszeile; ``None`` bei Verlust oder Fehler."""
    try:
        return float(value)
    except ValueError:
        return None


def run_check(
    python: str,
    topology: Topology | None = None,
    measure: Measure | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> list[Step]:
    """Führt alle Prüfschritte aus und baut das Netz danach wieder ab.

    Args:
        python: Python-Programm für Hilfsdienste und Messungen.
        topology: Das Labornetz (Tests setzen eine Fälschung ein).
        measure: Messfunktion (Tests setzen eine Fälschung ein).
        sleep: Wartefunktion.

    Returns:
        Die Schritte in Reihenfolge. Nach einem fehlgeschlagenen Aufbau endet die Liste.
    """
    topology = topology or Topology()
    measure = measure or client_measure(python)
    steps: list[Step] = []
    topology.teardown()
    try:
        topology.setup()
    except LabError as err:
        topology.teardown()
        return [Step("Netz aufbauen (ip netns, veth)", False, str(err))]
    steps.append(Step("Netz aufbauen (ip netns, veth)", True, f"{len(topo.NODES)} Namespaces"))

    services = Services(topology, None, python)
    try:
        for name in ("dns", "router_dns"):
            services.start(name)
        sleep(STARTUP_S)
        steps += _basic(measure)
        steps.append(_netem(topology, measure))
        steps.append(_router_icmp(topology, measure))
    finally:
        services.stop_all()
        topology.teardown()
    return steps


def _basic(measure: Measure) -> list[Step]:
    """Pings und DNS ohne Störung."""
    steps = []
    for name, target in (("Router", topo.ROUTER), ("Ziel A", topo.ZIEL_A), ("Ziel B", topo.ZIEL_B)):
        value = measure("ping", target)
        ok = (ms := _ms(value)) is not None and ms < FAST_MS
        steps.append(
            Step(f"Ping {name} ({target})", ok, f"{value} ms" if ms is not None else value)
        )
    for name, server in (("Router-DNS", topo.ROUTER), ("DNS", topo.DNS)):
        value = measure("dns", server)
        ok = _ms(value) is not None
        steps.append(Step(f"{name} ({server})", ok, f"{value} ms" if ok else value))
    return steps


def _netem(topology: Topology, measure: Measure) -> Step:
    """Verzögerung im Provider-Abschnitt muss im Ping zu Ziel A ankommen."""
    name = f"netem: {TEST_DELAY_MS} ms im Provider-Abschnitt"
    try:
        topology.apply(Fault("wan", f"delay {TEST_DELAY_MS}ms"))
        value = measure("ping", topo.ZIEL_A)
    except LabError as err:
        return Step(name, False, str(err))
    finally:
        topology.clear("wan")
    ms = _ms(value)
    ok = ms is not None and ms >= TEST_DELAY_MS * 0.9
    return Step(name, ok, f"Ping Ziel A {value} ms" if ms is not None else value)


def _router_icmp(topology: Topology, measure: Measure) -> Step:
    """Nur Pings an den Router werden langsam, die Weiterleitung nicht (prio + u32)."""
    name = f"Filter: nur ICMP vom Router +{ROUTER_DELAY_MS} ms"
    try:
        topology.apply(Fault("lan", f"delay {ROUTER_DELAY_MS}ms", only_router_icmp=True))
        router, ziel = measure("ping", topo.ROUTER), measure("ping", topo.ZIEL_A)
    except LabError as err:
        return Step(name, False, str(err))
    finally:
        topology.clear("lan")
    r_ms, z_ms = _ms(router), _ms(ziel)
    ok = r_ms is not None and z_ms is not None and r_ms >= ROUTER_DELAY_MS * 0.9 and z_ms < FAST_MS
    return Step(name, ok, f"Router {router} ms, Ziel A {ziel} ms")
