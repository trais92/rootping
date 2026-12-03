"""Das Labornetz: Namespaces, Verbindungen, Adressen und ``tc``-Befehle.

Aufbau (jeder Kasten ist ein eigener Linux-Netzwerk-Namespace)::

    [client] ─lan─ [router] ─wan─ [isp] ─┬─ [ziel_a]  10.20.1.10  Ping-Ziel, Upload-Senke
    10.10.1.10     10.10.1.1             ├─ [ziel_b]  10.20.2.10  Ping-Ziel
    RootPing       DNS-Weiterleitung     └─ [dns]     10.20.3.53  „öffentlicher“ DNS

Der Router leitet Pakete weiter und beantwortet DNS-Anfragen, indem er sie an
den DNS-Server weitergibt, wie ein Heimrouter. ``isp`` steht für den Provider
und das Internet dahinter. Die Namespaces haben keine Verbindung nach draußen:
Alle Pakete bleiben im Labor.

**Wo netem wirkt:** ``tc`` wirkt nur auf ausgehende Pakete einer Karte. Jeder
Abschnitt in :data:`LINKS` nennt deshalb die Karte, auf der seine Störung
sitzt, meist in Richtung Client (Antworten). Für einen Ping zählt die Hin- und
Rückrichtung zusammen; eine Richtung reicht, um Verlust, Verzögerung und
Schwankung zu erzeugen.

Alle Befehle sind normale ``ip``- und ``tc``-Aufrufe aus ``iproute2``. Wer das
Netz ändern will, ändert die Tabellen in diesem Modul.
"""

import logging
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import IO

from rootping.lab.scenarios import Fault

log = logging.getLogger(__name__)

NS_PREFIX = "rp-"
"""Vorsilbe der Namespace-Namen, damit sie nicht mit anderen kollidieren."""

CLIENT = "10.10.1.10"
ROUTER = "10.10.1.1"
ZIEL_A = "10.20.1.10"
ZIEL_B = "10.20.2.10"
DNS = "10.20.3.53"
UPLOAD_PORT = 5001
"""TCP-Port der Upload-Senke auf ``ziel_a`` (Szenario ``bufferbloat``)."""

NODES = ("client", "router", "isp", "ziel_a", "ziel_b", "dns")
"""Alle Namespaces des Labors."""


@dataclass(frozen=True)
class Veth:
    """Eine Verbindung (virtuelles Kabel, ``veth``) zwischen zwei Namespaces.

    Attributes:
        a: Namespace am einen Ende.
        a_dev: Name der Karte dort.
        a_addr: Adresse mit Präfixlänge, z. B. ``"10.10.1.10/24"``.
        b: Namespace am anderen Ende.
        b_dev: Name der Karte dort.
        b_addr: Adresse mit Präfixlänge.
    """

    a: str
    a_dev: str
    a_addr: str
    b: str
    b_dev: str
    b_addr: str


VETHS: tuple[Veth, ...] = (
    Veth("client", "lan0", f"{CLIENT}/24", "router", "lan0", f"{ROUTER}/24"),
    Veth("router", "wan0", "10.10.2.2/24", "isp", "wan0", "10.10.2.1/24"),
    Veth("isp", "za0", "10.20.1.1/24", "ziel_a", "eth0", f"{ZIEL_A}/24"),
    Veth("isp", "zb0", "10.20.2.1/24", "ziel_b", "eth0", f"{ZIEL_B}/24"),
    Veth("isp", "dns0", "10.20.3.1/24", "dns", "eth0", f"{DNS}/24"),
)
"""Alle Verbindungen des Labors."""

ROUTES: dict[str, tuple[tuple[str, str], ...]] = {
    "client": (("default", ROUTER),),
    "router": (("default", "10.10.2.1"),),
    "isp": (("10.10.1.0/24", "10.10.2.2"),),
    "ziel_a": (("default", "10.20.1.1"),),
    "ziel_b": (("default", "10.20.2.1"),),
    "dns": (("default", "10.20.3.1"),),
}
"""Routen pro Namespace: (Ziel, über)."""

FORWARDING = ("router", "isp")
"""Namespaces, die Pakete weiterleiten (``net.ipv4.ip_forward = 1``)."""

LINKS: dict[str, tuple[str, str]] = {
    "lan": ("router", "lan0"),  # Heimnetz: Router → Client
    "wan": ("isp", "wan0"),  # Provider: Internet → Router
    "upload": ("router", "wan0"),  # Provider, Senderichtung: Router → Internet
    "ziel_b": ("ziel_b", "eth0"),  # nur ein Ping-Ziel: Antworten von ziel_b
    "dns": ("dns", "eth0"),  # DNS-Server: seine Antworten
}
"""Abschnitte, die ein Szenario stören kann: Name → (Namespace, Karte)."""

Runner = Callable[[Sequence[str]], None]
"""Führt einen Befehl aus und wirft bei Fehler eine Ausnahme. Tests setzen eine Fälschung ein."""


def ns(node: str) -> str:
    """Gibt den Namen des Namespace für einen Knoten zurück, z. B. ``rp-client``."""
    return f"{NS_PREFIX}{node}"


def in_ns(node: str, args: Sequence[str]) -> list[str]:
    """Baut einen Befehl, der ``args`` im Namespace ``node`` ausführt."""
    return ["ip", "netns", "exec", ns(node), *args]


def _sysctl(node: str, key: str, value: str) -> list[str]:
    """Setzt eine Kernel-Einstellung im Namespace (ohne das Programm ``sysctl``)."""
    path = "/proc/sys/" + key.replace(".", "/")
    return in_ns(node, ["sh", "-c", f"echo '{value}' > {path}"])


def setup_commands() -> list[list[str]]:
    """Alle Befehle, die das Labornetz aufbauen, in der richtigen Reihenfolge."""
    cmds = [f"ip netns add {ns(node)}".split() for node in NODES]
    cmds += [f"ip -n {ns(node)} link set lo up".split() for node in NODES]
    for v in VETHS:
        cmds.append(
            f"ip link add {v.a_dev} netns {ns(v.a)} type veth "
            f"peer name {v.b_dev} netns {ns(v.b)}".split()
        )
        for node, dev, addr in ((v.a, v.a_dev, v.a_addr), (v.b, v.b_dev, v.b_addr)):
            cmds.append(f"ip -n {ns(node)} addr add {addr} dev {dev}".split())
            cmds.append(f"ip -n {ns(node)} link set {dev} up".split())
    for node, routes in ROUTES.items():
        for dest, via in routes:
            cmds.append(f"ip -n {ns(node)} route add {dest} via {via}".split())
    for node in FORWARDING:
        cmds.append(_sysctl(node, "net.ipv4.ip_forward", "1"))
    # Ping ohne root im Client (wie auf einem normalen Rechner, docs/ping.md). Im
    # Labor-Namespace gibt es nur die Gruppe 0, deshalb der Bereich "0 0".
    cmds.append(_sysctl("client", "net.ipv4.ping_group_range", "0 0"))
    return cmds


def teardown_commands() -> list[list[str]]:
    """Befehle, die alle Namespaces wieder entfernen (Fehler dabei sind egal)."""
    return [["ip", "netns", "del", ns(node)] for node in NODES]


def fault_commands(fault: Fault) -> list[list[str]]:
    """Befehle, die eine Störung auf ihrem Abschnitt setzen.

    Normalfall: ``netem`` direkt als Wurzel der Karte. Bei ``only_router_icmp``
    sortiert ein ``prio``-Verteiler mit Filter nur ICMP-Pakete vom Router in
    eine eigene Klasse mit netem; alles andere geht ungestört durch.

    Args:
        fault: Die Störung.

    Raises:
        KeyError: Der Abschnitt ist unbekannt.
    """
    node, dev = LINKS[fault.link]
    tc = in_ns(node, ["tc"])
    if not fault.only_router_icmp:
        return [[*tc, *f"qdisc replace dev {dev} root netem {fault.netem}".split()]]
    priomap = " ".join(["0"] * 16)  # ohne Filter landet alles in Klasse 1:1 (ungestört)
    return [
        [*tc, *f"qdisc replace dev {dev} root handle 1: prio bands 3 priomap {priomap}".split()],
        [*tc, *f"qdisc add dev {dev} parent 1:3 handle 30: netem {fault.netem}".split()],
        [
            *tc,
            *f"filter add dev {dev} parent 1: protocol ip prio 1 u32 match ip src {ROUTER}/32 "
            "match ip protocol 1 0xff flowid 1:3".split(),
        ],
    ]


def clear_commands(link: str) -> list[list[str]]:
    """Befehle, die jede Störung auf einem Abschnitt entfernen."""
    node, dev = LINKS[link]
    return [in_ns(node, ["tc", "qdisc", "del", "dev", dev, "root"])]


def run_command(args: Sequence[str]) -> None:
    """Führt einen Befehl aus; bei Fehler mit der Ausgabe des Befehls in der Meldung.

    Raises:
        LabError: Der Befehl ist fehlgeschlagen oder nicht vorhanden.
    """
    log.debug("Labor: %s", " ".join(args))
    try:
        done = subprocess.run(args, capture_output=True, text=True, check=False)
    except OSError as err:
        raise LabError(f"Befehl nicht ausführbar: {' '.join(args)} ({err})") from err
    if done.returncode != 0:
        output = (done.stderr or done.stdout).strip()
        raise LabError(f"Befehl fehlgeschlagen: {' '.join(args)}\n  {output}")


class LabError(RuntimeError):
    """Ein Schritt im Labor ist fehlgeschlagen. Die Meldung ist für Menschen geschrieben."""


class Topology:
    """Baut das Labornetz auf und ab und setzt Störungen.

    Args:
        runner: Führt Befehle aus; Standard :func:`run_command`.
    """

    def __init__(self, runner: Runner = run_command) -> None:
        """Merkt sich, wie Befehle ausgeführt werden."""
        self._run = runner

    def setup(self) -> None:
        """Baut alle Namespaces, Verbindungen und Routen auf."""
        for cmd in setup_commands():
            self._run(cmd)

    def teardown(self) -> None:
        """Entfernt alle Namespaces; was schon fehlt, wird übersprungen."""
        for cmd in teardown_commands():
            try:
                self._run(cmd)
            except LabError:
                log.debug("Namespace war schon entfernt: %s", cmd[-1])

    def apply(self, fault: Fault) -> None:
        """Setzt eine Störung."""
        for cmd in fault_commands(fault):
            self._run(cmd)

    def clear(self, link: str) -> None:
        """Entfernt die Störung eines Abschnitts; ist keine gesetzt, passiert nichts."""
        for cmd in clear_commands(link):
            try:
                self._run(cmd)
            except LabError:
                log.debug("Keine Störung auf %s", link)

    def popen(
        self, node: str, args: Sequence[str], output: IO[str] | None
    ) -> subprocess.Popen[str]:
        """Startet ein Programm im Hintergrund im Namespace ``node``.

        Args:
            node: Namespace, z. B. ``"client"``.
            args: Programm und Argumente.
            output: Datei für Ausgabe und Fehlerausgabe; ``None`` = verwerfen.

        Returns:
            Der laufende Prozess.
        """
        target = output if output is not None else subprocess.DEVNULL
        log.debug("Labor startet in %s: %s", node, " ".join(args))
        return subprocess.Popen(
            in_ns(node, args), stdout=target, stderr=subprocess.STDOUT, text=True
        )


def check_tools() -> list[str]:
    """Prüft, ob die nötigen Programme da sind.

    Returns:
        Fehlende Programme (leer = alles da).
    """
    return [tool for tool in ("unshare", "mount", "ip", "tc") if shutil.which(tool) is None]
