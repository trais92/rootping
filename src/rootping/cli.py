"""Kommandozeile von RootPing (Typer).

Befehle:

- ``rootping run``: Messdienst starten (läuft bis Strg+C), mit Störungserkennung.
- ``rootping check``: Umgebung prüfen: Konfiguration, Ping-Rechte, Router,
  ein paar Test-Pings und je eine DNS-Abfrage. Gedacht als erster Schritt auf einem neuen Rechner,
  z. B. für den Windows-Test ohne Adminrechte (``docs/ping.md``).
- ``rootping status``: aktueller Stand, letzte Stunde und letzte Störungen (nur lesend).
- ``rootping analyze``: Störungserkennung und Regel-Diagnose über alte Messungen
  nachspielen, z. B. um neue Schwellen auszuprobieren (nur lesend, speichert nichts).
- ``rootping web``: lokale Weboberfläche mit Verlauf, Störungen und Diagnosen
  starten (nur lesend, ``docs/weboberflaeche.md``).
- ``rootping start``: Messdienst und Weboberfläche zusammen starten und den Browser
  öffnen; Standard beim Doppelklick auf ``rootping.exe`` (``docs/windows-exe.md``).
- ``rootping diagnose <störung>``: Diagnosen einer Störung zeigen; mit
  ``--agent`` diagnostiziert der KI-Agent sie und speichert das Ergebnis
  (``docs/agent.md``).
- ``rootping log``: Pfad und letzte Zeilen des Netz-Logbuchs ``network.log``,
  einer lesbaren Textdatei mit allen Auffälligkeiten (``docs/logbuch.md``).
- ``rootping lab …``: Störungslabor mit netem (nur Linux/WSL2), Befehle in
  ``rootping/lab/cli.py`` (``docs/labor.md``).

Die CLI enthält keine Logik, sie ruft nur ``config``, ``service``, ``platform``,
``analysis``, ``agent`` und ``web`` auf. Ausgaben an den Menschen gehen über ``typer.echo``.
"""

import asyncio
import logging
import threading
import time
import webbrowser
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated

import typer

from rootping import __version__, launcher, platform
from rootping.agent import keystore
from rootping.analysis import report
from rootping.analysis.engine import MemorySink, Notice
from rootping.config import ConfigError, Settings, default_config_path, load_settings
from rootping.lab.cli import lab_app
from rootping.logsetup import setup_logging
from rootping.net import icmp, resolve
from rootping.probes.base import ProbeResult
from rootping.probes.dns import DnsProbe
from rootping.probes.ping import ECHO_PERIOD_S, fixed_rate_echoes, is_ipv4
from rootping.service import build_analyzer, build_probes, run_service
from rootping.storage import MigrationError, Storage
from rootping.timeutil import utc_now
from rootping.web.server import WebApp, make_server

app = typer.Typer(
    help="RootPing: misst Ping zum Router und ins Internet und speichert alles in SQLite.",
    no_args_is_help=True,
    add_completion=False,
)

app.add_typer(lab_app, name="lab")

log = logging.getLogger(__name__)

ConfigOption = Annotated[
    Path | None,
    typer.Option("--config", "-c", help="Konfigurationsdatei (TOML). Standard: siehe 'check'."),
]

CHECK_ECHOES = 3
"""Anzahl Test-Echos pro Ziel bei ``rootping check``."""


def _load(config: Path | None) -> Settings:
    """Lädt die Konfiguration oder beendet mit einer verständlichen Meldung (Exit-Code 2).

    Anbieter und Schlüssel aus der Seite „Settings“ der Weboberfläche kommen
    dazu (``agent/keystore.py``).
    """
    try:
        settings = load_settings(config)
        return settings.model_copy(update={"agent": keystore.apply(settings.agent)})
    except ConfigError as err:
        typer.echo(f"Fehler in der Konfiguration:\n{err}", err=True)
        raise typer.Exit(code=2) from err


def _format_result(result: ProbeResult) -> str:
    """Formatiert ein Ergebnis als eine lesbare Zeile für die Konsole."""

    def ms(value: float | None) -> str:
        return "–" if value is None else f"{value:.1f} ms"

    head = f"{result.probe:<14} {result.target:<15}"
    if not result.ok:
        return f"{head} FEHLER: {result.error}"
    parts = [f"ø {ms(result.latency_ms):>9}"]
    # Nur Werte zeigen, die es für diese Messart gibt (DNS hat z. B. keinen Verlust).
    if result.max_ms is not None:
        parts.append(f"max {ms(result.max_ms):>9}")
    if result.loss_pct is not None:
        parts.append(f"Verlust {result.loss_pct:>5.1f} %")
    if result.jitter_ms is not None:
        parts.append(f"Jitter {ms(result.jitter_ms):>9}")
    return f"{head} {'  '.join(parts)}"


def _print_results(results: Sequence[ProbeResult]) -> None:
    """Gibt die Ergebnisse einer Runde in der Konsole aus."""
    for result in results:
        typer.echo(_format_result(result))


def _print_notice(notice: Notice) -> None:
    """Gibt eine Meldung der Störungserkennung hervorgehoben in der Konsole aus."""
    typer.echo(f">>> {report.notice_text(notice)}")


def _open_read_only(settings: Settings) -> Storage:
    """Öffnet die Datenbank nur lesend oder beendet mit einer Meldung (Exit-Code 1)."""
    path = settings.database_path()
    if not path.is_file():
        typer.echo(f"Keine Datenbank unter {path}. Erst 'rootping run' starten.", err=True)
        raise typer.Exit(code=1)
    try:
        return Storage.open(path, read_only=True)
    except MigrationError as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(code=1) from err


@app.command()
def run(
    config: ConfigOption = None,
    rounds: Annotated[
        int | None,
        typer.Option(min=1, help="Nach so vielen Runden pro Messung beenden (Standard: endlos)."),
    ] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Mehr Details.")] = False,
) -> None:
    """Startet den Messdienst. Beenden mit Strg+C."""
    settings = _load(config)
    log_file = setup_logging("run", verbose=verbose)
    problem = platform.ping_permission_problem()
    if problem:
        typer.echo(problem, err=True)
        raise typer.Exit(code=3)

    typer.echo(f"RootPing {__version__} – Datenbank: {settings.database_path()}")
    typer.echo(f"Log-Datei: {log_file}. Beenden mit Strg+C.")
    try:
        asyncio.run(
            run_service(settings, rounds=rounds, on_results=_print_results, on_notice=_print_notice)
        )
    except KeyboardInterrupt:
        typer.echo("Beendet.")


@app.command()
def check(config: ConfigOption = None) -> None:
    """Prüft Konfiguration, Ping-Rechte und Router und testet Ping und DNS."""
    settings = _load(config)
    config_path = config or default_config_path()
    source = config_path if config_path.is_file() else f"{config_path} (nicht vorhanden)"
    typer.echo(f"RootPing {__version__}")
    typer.echo(f"Konfiguration: {source}")
    typer.echo(f"Datenbank:     {settings.database_path()}")
    typer.echo(f"Netz-Logbuch:  {settings.journal.path()}")

    problem = platform.ping_permission_problem()
    if problem:
        typer.echo(f"\nPing-Rechte:   FEHLT\n{problem}", err=True)
        raise typer.Exit(code=3)
    typer.echo("Ping-Rechte:   OK (ohne Admin/root)")

    context = platform.current_network()
    if context is None:
        typer.echo("Router:        nicht gefunden (keine Standardroute, kein Netz?)")
    else:
        typer.echo(f"Gerät:         {context.host or '?'}, eigene IP {context.local_ip or '?'}")
        typer.echo(f"Router:        {context.gateway} über {context.interface}")
        if context.vpn:
            typer.echo(
                f"VPN:           aktiv über {context.vpn}. Gemessen wird trotzdem der "
                "Heimrouter oben; DNS nur über den VPN-DNS (docs/netzwerk.md)."
            )
        else:
            typer.echo("VPN:           keins erkannt")
        if context.dns_servers:
            typer.echo(f"DNS-Server:    {', '.join(context.dns_servers)}")

    asyncio.run(_test_network(settings, context))


async def _test_network(settings: Settings, context: platform.NetworkContext | None) -> None:
    """Sendet für ``check`` ein paar Test-Pings und je eine DNS-Abfrage und zeigt das Ergebnis."""
    ping_settings = settings.probes.ping_internet
    targets = [context.gateway] if context else []
    targets += ping_settings.targets
    typer.echo(f"\nTest-Ping, je {CHECK_ECHOES} Echos:")
    for target in targets:
        address = target
        if not is_ipv4(target):
            try:
                address = await resolve.resolve_ipv4(target, ping_settings.timeout)
            except resolve.ResolveError:
                typer.echo(f"  {target:<15} FEHLER: Name nicht auflösbar (resolve_failed)")
                continue
            typer.echo(f"  {target} = {address}")
        rtts = await fixed_rate_echoes(
            icmp.echo,
            address,
            count=CHECK_ECHOES,
            period=ECHO_PERIOD_S,
            timeout=ping_settings.timeout,
        )
        shown = ", ".join("verloren" if rtt is None else f"{rtt:.1f} ms" for rtt in rtts)
        typer.echo(f"  {target:<15} {shown}")

    dns_probe = DnsProbe(settings.probes.dns_lookup, route=lambda: context)
    typer.echo(f"\nTest-DNS (Abfrage {settings.probes.dns_lookup.query}):")
    for target in dns_probe.targets():
        result = await dns_probe.measure(target)
        if result.ok:
            shown = f"{result.latency_ms:.1f} ms"
        elif result.error == "blocked":
            shown = (
                f"WARNUNG: Antwort nach {result.latency_ms:.1f} ms, aber der Name wird "
                "blockiert (Pi-hole?). Bitte 'query' in der Konfiguration ändern."
            )
        else:
            shown = f"FEHLER: {result.error}"
        typer.echo(f"  {target:<15} {shown}")


@app.command()
def status(config: ConfigOption = None) -> None:
    """Zeigt den aktuellen Stand, die letzte Stunde und die letzten Störungen."""
    settings = _load(config)
    typer.echo(f"RootPing {__version__} – Datenbank: {settings.database_path()}")
    with _open_read_only(settings) as storage:
        for line in report.status_lines(storage, settings.thresholds, utc_now()):
            typer.echo(line)


@app.command()
def analyze(
    config: ConfigOption = None,
    since: Annotated[
        str,
        typer.Option(help="Zeitraum bis jetzt, z. B. 30m, 24h, 7d oder all (alles)."),
    ] = "24h",
    details: Annotated[
        bool, typer.Option("--details", "-d", help="Auch Empfehlungen und Belege zeigen.")
    ] = False,
) -> None:
    """Spielt Störungserkennung und Regel-Diagnose über alte Messungen nach (speichert nichts).

    Gedacht zum Ausprobieren: Schwellen in der Konfiguration ändern, dann
    'rootping analyze' erneut aufrufen und vergleichen.
    """
    settings = _load(config)
    now = utc_now()
    try:
        start = report.parse_since(since, now)
    except ValueError as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(code=2) from err
    with _open_read_only(settings) as storage:
        sink = MemorySink()
        analyzer = build_analyzer(settings, storage, sink, build_probes(settings))
        analyzer.start_at(start)
        analyzer.process_new()
        analyzer.finish()
        period = "alle Messungen" if start is None else f"seit {report.local(start)}"
        lines = report.analyze_lines(analyzer.stats, sink, period=period, now=now, details=details)
    for line in lines:
        typer.echo(line)


@app.command()
def web(
    config: ConfigOption = None,
    port: Annotated[
        int | None, typer.Option(min=1, max=65535, help="Port (Standard: [web] port, 8765).")
    ] = None,
    browser: Annotated[
        bool, typer.Option("--browser/--no-browser", help="Browser automatisch öffnen.")
    ] = True,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Mehr Details.")] = False,
) -> None:
    """Startet die Weboberfläche (nur lesend). Beenden mit Strg+C.

    Läuft neben 'rootping run' und zeigt Verlauf, Störungen, Diagnosen und
    Netze. Standardmäßig nur auf diesem Rechner erreichbar (127.0.0.1).
    """
    settings = _load(config)
    if port is not None:
        settings = settings.model_copy(
            update={"web": settings.web.model_copy(update={"port": port})}
        )
    log_file = setup_logging("web", verbose=verbose)
    application = WebApp(settings)
    try:
        server = make_server(application)
    except OSError as err:
        typer.echo(
            f"Port {settings.web.port} ist nicht verfügbar ({err.strerror}). "
            "Anderen Port mit --port wählen.",
            err=True,
        )
        raise typer.Exit(code=1) from err

    host = settings.web.host
    shown = "127.0.0.1" if host in {"0.0.0.0", "::"} else host
    url = f"http://{shown}:{settings.web.port}/"
    typer.echo(f"RootPing {__version__} – Weboberfläche: {url}")
    typer.echo(f"Datenbank: {settings.database_path()} (nur lesend)")
    if host not in {"127.0.0.1", "localhost", "::1"}:
        typer.echo(f"WARNUNG: gebunden an {host}, die Messdaten sind im Netz lesbar.", err=True)
    if not settings.database_path().is_file():
        typer.echo("Hinweis: Noch keine Datenbank. Erst 'rootping run' starten.", err=True)
    typer.echo(f"Log-Datei: {log_file}. Beenden mit Strg+C.")
    if browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        typer.echo("Beendet.")
    finally:
        server.server_close()


def _wait_forever() -> None:
    """Wartet bis Strg+C (kurze Schritte: Windows unterbricht ein langes ``wait()`` nicht)."""
    while True:
        time.sleep(0.5)


@app.command()
def start(
    config: ConfigOption = None,
    browser: Annotated[
        bool, typer.Option("--browser/--no-browser", help="Browser automatisch öffnen.")
    ] = True,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Mehr Details.")] = False,
) -> None:
    """Startet Messdienst und Weboberfläche zusammen und öffnet den Browser.

    Läuft schon ein Messdienst (frische Messungen in der Datenbank), wird nur
    die Oberfläche gestartet. Ist der Port belegt, wird der nächste genommen.
    Beenden mit Strg+C oder durch Schließen des Fensters.
    """
    settings = _load(config)
    log_file = setup_logging("start", verbose=verbose)
    typer.echo(f"RootPing {__version__}")
    typer.echo(f"Datenbank: {settings.database_path()}")
    try:
        server = launcher.start_web(settings)
    except OSError as err:
        typer.echo(f"Kein freier Port ab {settings.web.port} ({err.strerror}).", err=True)
        raise typer.Exit(code=1) from err
    url = launcher.web_url(server)
    threading.Thread(target=server.serve_forever, name="web", daemon=True).start()
    typer.echo(f"Weboberfläche: {url}")
    typer.echo(f"Log-Datei: {log_file}. Beenden mit Strg+C.")
    if browser:
        webbrowser.open(url)

    running = launcher.measurement_running(
        settings.database_path(), utc_now(), launcher.fresh_limit(settings)
    )
    problem = None if running else platform.ping_permission_problem()
    try:
        if running:
            typer.echo("Messdienst läuft bereits, hier wird nur die Oberfläche angezeigt.")
            _wait_forever()
        elif problem:
            typer.echo(f"Messen nicht möglich: {problem}", err=True)
            typer.echo("Die Oberfläche zeigt die vorhandenen Messungen.")
            _wait_forever()
        else:
            typer.echo("Messdienst gestartet. Erste Werte nach etwa 10 Sekunden.")
            asyncio.run(run_service(settings, on_notice=_print_notice))
    except KeyboardInterrupt:
        typer.echo("Beendet.")
    finally:
        server.shutdown()
        server.server_close()


@app.command("log")
def show_log(
    lines: Annotated[
        int, typer.Option("--lines", "-n", min=0, help="So viele letzte Zeilen zeigen.")
    ] = 30,
    config: ConfigOption = None,
) -> None:
    """Zeigt Pfad und letzte Zeilen des Netz-Logbuchs (lesbare Textdatei, docs/logbuch.md).

    Das Logbuch schreibt der Messdienst (``run``, ``start``). Die Datei kann man
    in jedem Editor öffnen oder einem Sprachmodell zum Auswerten geben.
    """
    settings = _load(config)
    path = settings.journal.path()
    typer.echo(f"Netz-Logbuch: {path}")
    if not path.is_file():
        typer.echo("Noch keine Einträge. Das Logbuch entsteht beim ersten 'rootping run'.")
        return
    if lines:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
        typer.echo("")
        for line in content[-lines:]:
            typer.echo(line)


DatabaseOption = Annotated[
    Path | None,
    typer.Option(
        "--database", "--db", help="Andere Datenbank als in der Konfiguration, z. B. ein Laborlauf."
    ),
]


@app.command()
def diagnose(
    incident: Annotated[int, typer.Argument(help="Nummer der Störung (siehe 'status' oder Web).")],
    agent: Annotated[
        bool, typer.Option("--agent", help="Den KI-Agenten diagnostizieren lassen.")
    ] = False,
    provider: Annotated[
        str | None,
        typer.Option(help="Anderer Anbieter als [agent] provider: deepseek, gemini, groq, …"),
    ] = None,
    model: Annotated[str | None, typer.Option(help="Anderes Modell als [agent] model.")] = None,
    live: Annotated[
        bool,
        typer.Option("--live/--no-live", help="Darf der Agent jetzt nachmessen (Ping, DNS)?"),
    ] = True,
    database: DatabaseOption = None,
    config: ConfigOption = None,
) -> None:
    """Zeigt die Diagnosen einer Störung; mit --agent diagnostiziert der KI-Agent sie.

    Der Agent liest die gespeicherten Messungen mit denselben Werkzeugen wie die
    Weboberfläche, kann (mit --live) Router, Internet-Ziele und DNS jetzt
    nachmessen und speichert seine Diagnose neben der Regel-Diagnose. Braucht
    einen Schlüssel des Anbieters (Standard: DeepSeek, kostenpflichtig, etwa
    1 bis 2 Cent pro Diagnose), siehe docs/agent.md.
    """
    settings = _load(config)
    if database is not None:
        settings = settings.model_copy(update={"database": database})
    path = settings.database_path()
    if agent:
        _run_agent(settings, path, incident, provider=provider, model=model, live=live)
    with _open_read_only(settings) as storage:
        diagnoses = storage.diagnoses(incident) if storage.has_incident_tables() else []
        found = storage.incident(incident) if storage.has_incident_tables() else None
        if found is None:
            typer.echo(f"Störung #{incident} gibt es in {path} nicht.", err=True)
            raise typer.Exit(code=1)
        typer.echo(report.incident_line(found, utc_now()))
    if not diagnoses:
        typer.echo("Noch keine Diagnose.")
    for d in diagnoses if not agent else diagnoses[-1:]:
        typer.echo("")
        for line in report.diagnosis_report(d):
            typer.echo(line)


def _run_agent(
    settings: Settings,
    path: Path,
    incident: int,
    *,
    provider: str | None,
    model: str | None,
    live: bool,
) -> None:
    """Lässt den Agenten diagnostizieren und speichert; beendet bei Fehlern mit Meldung."""
    # Erst hier importiert: Die übrigen Befehle brauchen den Agenten nicht.
    from rootping.agent import providers
    from rootping.agent.loop import AgentError
    from rootping.agent.runs import diagnose_and_save

    if not path.is_file():
        typer.echo(f"Keine Datenbank unter {path}.", err=True)
        raise typer.Exit(code=1)
    setup_logging("diagnose")
    try:
        agent = providers.select(settings.agent, provider, model)
        settings = settings.model_copy(update={"agent": agent})
        typer.echo(
            f"Agent diagnostiziert Störung #{incident} mit {agent.preset.label}, "
            f"Modell {agent.resolved_model()} …"
        )
        chosen = providers.create_provider(agent)
        probes = build_probes(settings) if live else []
        diagnose_and_save(path, settings, incident, chosen, probes=probes)
    except providers.ProviderError as err:
        typer.echo(f"Diagnose nicht möglich: {err}", err=True)
        raise typer.Exit(code=1) from err
    except AgentError as err:
        typer.echo(f"Diagnose fehlgeschlagen: {err}", err=True)
        raise typer.Exit(code=1) from err


@app.callback()
def main() -> None:
    """RootPing – Netzwerk-Diagnose mit Messwerten statt Raten."""
