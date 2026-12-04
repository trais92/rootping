"""Die 14 Laborszenarien aus ``docs/diagnose.md`` als Daten.

Ein Szenario besteht aus Störungen (``Fault``: ``tc netem`` auf einem Abschnitt
des Labornetzes) und Aktionen (DNS-Dienst anhalten, Upload starten). Die
erwartete Schicht (Ground Truth) steht hier und in der Tabelle in
``docs/diagnose.md``; ein Test hält beide gleich.

Ein neues Szenario ist ein neuer Eintrag in :data:`SCENARIOS`. Welche
Abschnitte es gibt, steht in :data:`rootping.lab.topology.LINKS`.
"""

from dataclasses import dataclass, field
from enum import StrEnum

from rootping.analysis.model import Layer


@dataclass(frozen=True)
class Pulse:
    """Störung, die immer wieder kurz an- und ausgeht (Szenario ``aussetzer``).

    Attributes:
        every_s: Abstand zwischen zwei Aussetzern in Sekunden.
        for_s: Dauer eines Aussetzers in Sekunden.
    """

    every_s: float
    for_s: float

    def active(self, elapsed_s: float) -> bool:
        """Gibt zurück, ob die Störung ``elapsed_s`` Sekunden nach ihrem Beginn gerade wirkt."""
        return elapsed_s % self.every_s < self.for_s


@dataclass(frozen=True)
class Fault:
    """Eine Störung mit ``tc netem`` auf einem Abschnitt.

    Attributes:
        link: Abschnitt, z. B. ``"wan"`` (siehe :data:`rootping.lab.topology.LINKS`).
        netem: Parameter für ``tc qdisc … netem``, z. B. ``"loss 5%"``.
        only_router_icmp: Nur ICMP-Pakete mit der Router-Adresse als Absender
            stören (Szenario ``router_ping_langsam``). Alles andere, auch die
            Weiterleitung, bleibt ungestört.
        pulse: Nur zeitweise wirksam, sonst durchgehend.
    """

    link: str
    netem: str
    only_router_icmp: bool = False
    pulse: Pulse | None = None


class Action(StrEnum):
    """Aktionen neben netem, die während der Störungsphase laufen."""

    STOP_DNS = "stop_dns"
    """Den „öffentlichen“ DNS-Server anhalten."""
    STOP_ROUTER_DNS = "stop_router_dns"
    """Die DNS-Weiterleitung im Router anhalten."""
    UPLOAD = "upload"
    """Ein Upload vom Client, der die Leitung auslastet."""


@dataclass(frozen=True)
class Scenario:
    """Ein Laborszenario.

    Attributes:
        number: Nummer wie in ``docs/diagnose.md``.
        name: Name wie in ``docs/diagnose.md``.
        expected: Erwartete Hauptursache (Ground Truth).
        faults: netem-Störungen während der Störungsphase.
        actions: Weitere Aktionen während der Störungsphase.
        expected_other: Weitere erwartete Ursachen (nur kombinierte Szenarien).
        long_run: Läuft länger, damit Fehlalarme sichtbar werden (Szenario ``normal``).
    """

    number: int
    name: str
    expected: Layer
    faults: tuple[Fault, ...] = ()
    actions: tuple[Action, ...] = ()
    expected_other: tuple[Layer, ...] = field(default=())
    long_run: bool = False

    def describe(self) -> list[str]:
        """Beschreibt die Störungen als kurze Texte, z. B. ``"wan: loss 5%"``."""
        parts = []
        for fault in self.faults:
            text = f"{fault.link}: {fault.netem}"
            if fault.only_router_icmp:
                text += " (nur ICMP vom Router)"
            if fault.pulse:
                text += f" (alle {fault.pulse.every_s:g} s für {fault.pulse.for_s:g} s)"
            parts.append(text)
        parts += [f"Aktion: {action.value}" for action in self.actions]
        return parts or ["keine Störung"]


SCENARIOS: list[Scenario] = [
    Scenario(1, "normal", Layer.KEINE_STOERUNG, long_run=True),
    Scenario(2, "heimnetz_verlust", Layer.HEIMNETZ, (Fault("lan", "loss 10%"),)),
    Scenario(3, "heimnetz_jitter", Layer.HEIMNETZ, (Fault("lan", "delay 20ms 30ms"),)),
    Scenario(4, "provider_verlust", Layer.PROVIDER, (Fault("wan", "loss 5%"),)),
    Scenario(5, "provider_latenz", Layer.PROVIDER, (Fault("wan", "delay 80ms"),)),
    Scenario(6, "ziel_verlust", Layer.ZIEL, (Fault("ziel_b", "loss 30%"),)),
    Scenario(7, "dns_aus", Layer.DNS, actions=(Action.STOP_DNS,)),
    Scenario(8, "dns_langsam", Layer.DNS, (Fault("dns", "delay 300ms"),)),
    Scenario(
        9,
        "kombiniert",
        Layer.PROVIDER,
        (Fault("wan", "loss 2%"), Fault("dns", "delay 200ms")),
        expected_other=(Layer.DNS,),
    ),
    Scenario(
        10,
        "aussetzer",
        Layer.PROVIDER,
        (Fault("wan", "loss 100%", pulse=Pulse(every_s=30, for_s=3)),),
    ),
    Scenario(
        11,
        "router_ping_langsam",
        Layer.KEINE_STOERUNG,
        (Fault("lan", "delay 30ms 20ms", only_router_icmp=True),),
    ),
    Scenario(12, "dns_router_aus", Layer.DNS, actions=(Action.STOP_ROUTER_DNS,)),
    Scenario(
        13,
        "bufferbloat",
        Layer.PROVIDER,
        # Warteschlange von 100 Paketen bei 5 Mbit/s: bis etwa 240 ms Verzögerung.
        (Fault("upload", "rate 5mbit limit 100"),),
        actions=(Action.UPLOAD,),
    ),
    Scenario(14, "grenzwert", Layer.PROVIDER, (Fault("wan", "delay 55ms 10ms"),)),
]
"""Alle Szenarien in der Reihenfolge von ``docs/diagnose.md``."""


def find(names: list[str]) -> list[Scenario]:
    """Sucht Szenarien nach Name oder Nummer.

    Args:
        names: Namen (``"dns_aus"``), Nummern (``"7"``) oder ``"all"`` für alle.

    Returns:
        Die Szenarien in der angegebenen Reihenfolge.

    Raises:
        KeyError: Ein Name oder eine Nummer ist unbekannt.
    """
    if names == ["all"]:
        return list(SCENARIOS)
    by_key = {s.name: s for s in SCENARIOS} | {str(s.number): s for s in SCENARIOS}
    found = []
    for name in names:
        if name not in by_key:
            raise KeyError(name)
        found.append(by_key[name])
    return found
