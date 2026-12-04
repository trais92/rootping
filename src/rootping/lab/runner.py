"""Ein Laborlauf von Anfang bis Ende und der Weg in die Namespaces.

Ablauf eines Laufs (``docs/labor.md``)::

    Netz aufbauen → Dienste starten → rootping run im Client
    → vorher (normal) → Störungsphase → nachher (normal)
    → rootping beenden → Netz abbauen → lab_runs speichern

**Ohne root:** Das Labor startet sich selbst noch einmal mit ``unshare`` in
einem eigenen Benutzer-, Netzwerk- und Mount-Namespace (:func:`enter_namespaces`).
Darin ist es „root“, aber nur für die eigenen, leeren Netze; das echte Netz des
Rechners sieht und ändert es nicht. Endet der Prozess, verschwindet alles,
auch nach einem Absturz.
"""

import json
import logging
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import IO, NoReturn

from rootping import __version__
from rootping.analysis.model import LabRun
from rootping.lab import topology as topo
from rootping.lab.scenarios import Action, Fault, Scenario
from rootping.lab.topology import LabError, Topology
from rootping.storage import Storage
from rootping.timeutil import utc_now

log = logging.getLogger(__name__)

INSIDE_ENV = "ROOTPING_LAB_INSIDE"
"""Umgebungsvariable: gesetzt, wenn das Labor schon getrennt läuft (Namespaces, Container)."""

STOP_TIMEOUT_S = 30.0
"""So lange darf ``rootping run`` nach Strg+C zum Beenden brauchen."""

TICK_S = 0.25
"""Takt, in dem die Störungsphase zeitweise Störungen (``Pulse``) an- und ausschaltet."""

STARTUP_S = 1.0
"""Wartezeit nach dem Start der Hilfsdienste, bis sie lauschen."""


@dataclass(frozen=True)
class Phases:
    """Dauer der Phasen eines Laufs in Sekunden (``docs/diagnose.md``: je etwa 3 Minuten).

    Attributes:
        before_s: Normalbetrieb vor der Störung.
        during_s: Störungsphase.
        after_s: Normalbetrieb nach der Störung.
        long_s: Störungsphase bei Szenarien mit ``long_run`` (``normal``: 15 Minuten).
    """

    before_s: float = 120
    during_s: float = 180
    after_s: float = 120
    long_s: float = 900

    def during_for(self, scenario: Scenario) -> float:
        """Gibt die Dauer der Störungsphase für ein Szenario zurück."""
        return self.long_s if scenario.long_run else self.during_s


def inside_namespaces() -> bool:
    """Gibt zurück, ob dieser Prozess schon in den Labor-Namespaces läuft."""
    return os.environ.get(INSIDE_ENV) == "1"


def enter_namespaces(argv: list[str]) -> NoReturn:
    """Startet RootPing mit denselben Argumenten neu, in eigenen Namespaces.

    ``unshare`` legt einen Benutzer-Namespace (``--map-root-user``: man ist
    darin root, draußen der normale Benutzer), einen leeren Netzwerk-Namespace
    und einen Mount-Namespace an. ``--kill-child`` beendet alles darin, wenn
    ``unshare`` selbst beendet wird.

    Args:
        argv: Argumente für ``rootping`` (ohne Programmnamen).
    """
    env = os.environ | {INSIDE_ENV: "1"}
    cmd = ["unshare", "--user", "--map-root-user", "--net", "--mount", "--fork"]
    cmd += ["--kill-child", "--", sys.executable, "-m", "rootping", *argv]
    log.debug("Labor: %s", " ".join(cmd))
    os.execvpe("unshare", cmd, env)


def prepare_mounts(runner: topo.Runner = topo.run_command) -> None:
    """Legt ein leeres ``/run`` an, nur in diesem Mount-Namespace.

    ``ip netns`` speichert seine Namespaces unter ``/run/netns``. Das echte
    ``/run`` gehört root; ein eigenes, leeres ``/run`` (tmpfs) ist nur in
    diesem Prozess sichtbar und verschwindet mit ihm.
    """
    runner(["mount", "-t", "tmpfs", "rootping-lab", "/run"])


def lab_config(database: Path) -> str:
    """Erzeugt die Konfiguration von ``rootping run`` im Labor.

    Nur Ziele und Datenbank weichen vom Standard ab; Schwellen, Erkennung und
    Regeln sind die Standardwerte, also genau der Stand, der ausgewertet wird.

    Args:
        database: Pfad der Datenbank dieses Laufs.
    """
    return (
        "# Erzeugt vom RootPing-Labor (docs/labor.md). Nur die Ziele weichen vom Standard ab.\n"
        f"database = {json.dumps(str(database))}\n\n"
        "[probes.ping_internet]\n"
        f'targets = ["{topo.ZIEL_A}", "{topo.ZIEL_B}"]\n\n'
        "[probes.dns_lookup]\n"
        f'targets = ["gateway", "{topo.DNS}"]\n'
    )


def git_version() -> str:
    """Gibt den Git-Stand zurück (z. B. ``baseline-v1-3-gabc123``) oder ``""``."""
    try:
        done = subprocess.run(
            ["git", "describe", "--always", "--dirty", "--tags"],
            capture_output=True,
            text=True,
            check=False,
            cwd=Path(__file__).parent,
        )
    except OSError:
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


class Services:
    """Die Hilfsdienste im Labor: zwei DNS-Server, Upload-Senke und Upload.

    Args:
        topology: Das Labornetz.
        output: Datei für die Ausgaben aller Dienste.
        python: Python-Programm, mit dem die Dienste laufen.
    """

    DEFAULT = ("dns", "router_dns", "sink")
    """Dienste, die während des ganzen Laufs laufen (außer ein Szenario hält sie an)."""

    def __init__(self, topology: Topology, output: IO[str] | None, python: str) -> None:
        """Merkt sich Netz, Ausgabe und Python-Programm."""
        self._topology = topology
        self._output = output
        dns, traffic = (
            [python, "-m", "rootping.lab.dnsserver"],
            [python, "-m", "rootping.lab.traffic"],
        )
        port = str(topo.UPLOAD_PORT)
        # Dienst → (Namespace, Befehl)
        self._commands: dict[str, tuple[str, list[str]]] = {
            "dns": ("dns", [*dns, "--listen", topo.DNS, "--answer", topo.ZIEL_A]),
            "router_dns": ("router", [*dns, "--listen", topo.ROUTER, "--forward", topo.DNS]),
            "sink": ("ziel_a", [*traffic, "sink", "--listen", topo.ZIEL_A, "--port", port]),
            "upload": ("client", [*traffic, "upload", "--to", topo.ZIEL_A, "--port", port]),
        }
        self._running: dict[str, subprocess.Popen[str]] = {}

    def start(self, name: str) -> None:
        """Startet einen Dienst (läuft er schon, passiert nichts)."""
        if name in self._running:
            return
        node, args = self._commands[name]
        self._running[name] = self._topology.popen(node, args, self._output)

    def stop(self, name: str) -> None:
        """Hält einen Dienst an (läuft er nicht, passiert nichts)."""
        process = self._running.pop(name, None)
        if process is not None:
            stop_process(process, timeout=5)

    def stop_all(self) -> None:
        """Hält alle Dienste an."""
        for name in list(self._running):
            self.stop(name)


ACTION_EFFECTS: dict[Action, tuple[str, bool]] = {
    Action.STOP_DNS: ("dns", False),
    Action.STOP_ROUTER_DNS: ("router_dns", False),
    Action.UPLOAD: ("upload", True),
}
"""Aktion → (Dienst, während der Störung an?). Nach der Störung gilt das Gegenteil."""


def stop_process(process: subprocess.Popen[str], timeout: float) -> None:
    """Beendet einen Prozess wie mit Strg+C; hilft das nicht, hart.

    Args:
        process: Der Prozess.
        timeout: Sekunden Wartezeit nach Strg+C.
    """
    if process.poll() is not None:
        return
    process.send_signal(signal.SIGINT)
    try:
        process.wait(timeout)
    except subprocess.TimeoutExpired:
        log.warning("Prozess %d reagiert nicht auf Strg+C, wird beendet", process.pid)
        process.kill()
        process.wait()


Progress = Callable[[str], None]
"""Bekommt kurze Fortschrittsmeldungen für die Konsole."""


class LabRunner:
    """Führt Laborläufe aus: ein Szenario, eine Datenbank.

    Args:
        out_dir: Ordner für Datenbank, Konfiguration und Ausgaben jedes Laufs.
        phases: Dauer der Phasen.
        topology: Das Labornetz (Tests setzen eine Fälschung ein).
        python: Python-Programm für ``rootping run`` und die Hilfsdienste.
        sleep: Wartefunktion (Tests ersetzen sie).
        monotonic: Uhr für Wartezeiten (Tests ersetzen sie).
        on_progress: Fortschrittsmeldungen.
    """

    def __init__(
        self,
        out_dir: Path,
        phases: Phases,
        *,
        topology: Topology | None = None,
        python: str = sys.executable,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        on_progress: Progress | None = None,
    ) -> None:
        """Merkt sich die Einstellungen."""
        self.out_dir = out_dir
        self.phases = phases
        self.topology = topology or Topology()
        self.python = python
        self._sleep = sleep
        self._monotonic = monotonic
        self._progress = on_progress or (lambda _text: None)

    def run(self, scenario: Scenario, repeat: int = 1) -> Path:
        """Führt einen Laborlauf aus und speichert ihn in einer eigenen Datenbank.

        Args:
            scenario: Das Szenario.
            repeat: Nummer der Wiederholung (nur für Dateiname und ``params``).

        Returns:
            Pfad der Datenbank des Laufs.

        Raises:
            LabError: Ein Schritt ist fehlgeschlagen oder ``rootping run`` ist abgestürzt.
        """
        stamp = utc_now().strftime("%Y%m%d-%H%M%S")
        base = self.out_dir / f"{stamp}-{scenario.number:02d}-{scenario.name}-{repeat}"
        db_path = base.with_suffix(".db")
        config_path = base.with_suffix(".toml")
        self.out_dir.mkdir(parents=True, exist_ok=True)
        config_path.write_text(lab_config(db_path), encoding="utf-8")
        during_s = self.phases.during_for(scenario)

        self.topology.teardown()  # Reste eines abgebrochenen Laufs
        self.topology.setup()
        with base.with_suffix(".log").open("w", encoding="utf-8") as output:
            services = Services(self.topology, output, self.python)
            measuring: subprocess.Popen[str] | None = None
            try:
                for name in Services.DEFAULT:
                    services.start(name)
                self._sleep(STARTUP_S)
                measuring = self.topology.popen(
                    "client",
                    [self.python, "-m", "rootping", "run", "--config", str(config_path)],
                    output,
                )
                self._progress(f"vorher: {self.phases.before_s:g} s normal")
                self._wait(self.phases.before_s, measuring)
                self._progress(f"Störung: {', '.join(scenario.describe())} ({during_s:g} s)")
                start = utc_now()
                self._disturb(scenario, services, during_s, measuring)
                end = utc_now()
                self._progress(f"nachher: {self.phases.after_s:g} s normal")
                self._wait(self.phases.after_s, measuring)
            finally:
                if measuring is not None:
                    stop_process(measuring, STOP_TIMEOUT_S)
                services.stop_all()
                self.topology.teardown()

        with Storage.open(db_path) as storage:
            storage.add_lab_run(
                LabRun(
                    scenario=scenario.name,
                    expected_layer=scenario.expected,
                    expected_other=list(scenario.expected_other),
                    start_ts=start,
                    end_ts=end,
                    params=self._params(scenario, repeat),
                )
            )
        return db_path

    def _params(self, scenario: Scenario, repeat: int) -> dict[str, object]:
        """Was zum Lauf gespeichert wird: Störungen, Phasen, Programmstand."""
        return {
            "number": scenario.number,
            "repeat": repeat,
            "faults": scenario.describe(),
            "phases": asdict(self.phases),
            "rootping": __version__,
            "git": git_version(),
        }

    def _wait(self, seconds: float, measuring: subprocess.Popen[str]) -> None:
        """Wartet und prüft dabei, dass ``rootping run`` noch läuft."""
        deadline = self._monotonic() + seconds
        while (left := deadline - self._monotonic()) > 0:
            self._check_alive(measuring)
            self._sleep(min(left, 1.0))
        self._check_alive(measuring)

    @staticmethod
    def _check_alive(measuring: subprocess.Popen[str]) -> None:
        """Bricht ab, wenn ``rootping run`` nicht mehr läuft."""
        code = measuring.poll()
        if code is not None:
            raise LabError(
                f"rootping run im Labor wurde beendet (Code {code}); siehe .log des Laufs."
            )

    def _disturb(
        self,
        scenario: Scenario,
        services: Services,
        during_s: float,
        measuring: subprocess.Popen[str],
    ) -> None:
        """Störungsphase: Störungen setzen, Dienste umschalten, am Ende alles zurück."""
        steady = [f for f in scenario.faults if f.pulse is None]
        pulsed = [f for f in scenario.faults if f.pulse is not None]
        try:
            for fault in steady:
                self.topology.apply(fault)
            for action in scenario.actions:
                name, on = ACTION_EFFECTS[action]
                (services.start if on else services.stop)(name)
            if pulsed:
                self._pulse(pulsed, during_s, measuring)
            else:
                self._wait(during_s, measuring)
        finally:
            for fault in scenario.faults:
                self.topology.clear(fault.link)
            for action in scenario.actions:
                name, on = ACTION_EFFECTS[action]
                (services.stop if on else services.start)(name)

    def _pulse(
        self, faults: list[Fault], during_s: float, measuring: subprocess.Popen[str]
    ) -> None:
        """Schaltet zeitweise Störungen im Takt ihres ``Pulse`` an und aus."""
        started = self._monotonic()
        active: dict[str, bool] = {}
        while (elapsed := self._monotonic() - started) < during_s:
            self._check_alive(measuring)
            for fault in faults:
                assert fault.pulse is not None
                want = fault.pulse.active(elapsed)
                if active.get(fault.link) != want:
                    if want:
                        self.topology.apply(fault)
                    else:
                        self.topology.clear(fault.link)
                    active[fault.link] = want
            self._sleep(TICK_S)


def timestamp(ts: datetime) -> str:
    """Formatiert einen Zeitpunkt kurz in Ortszeit für die Konsole."""
    return ts.astimezone().strftime("%H:%M:%S")
