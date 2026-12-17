"""Befehle ``rootping lab …`` für das Störungslabor (``docs/labor.md``).

- ``rootping lab list``: alle Szenarien mit Störung und erwarteter Ursache.
- ``rootping lab check``: prüft in etwa 30 Sekunden, ob das Labor hier läuft.
- ``rootping lab run <szenario …>``: Laborläufe, jeder in eine eigene Datenbank.
- ``rootping lab summary [ordner]``: Vorschau, ob Regeln und Agent richtig lagen (nur lesend).
- ``rootping lab agent [ordner]``: der KI-Agent diagnostiziert die Laborläufe,
  nur mit lesenden Werkzeugen (``docs/agent.md``, ADR-014).
- ``rootping lab report [ordner]``: Bericht über alle Läufe als Markdown: Tabelle
  pro Szenario und Konfusionsmatrix der Regeln (nur lesend).
- ``rootping lab demo [szenario …]``: dieselben Szenarien simuliert, in Sekunden,
  auf jedem Rechner (auch Windows ohne WSL).

``check`` und ``run`` laufen nur unter Linux, unter Windows in WSL2. Sie starten
sich selbst in eigenen Namespaces neu (``runner.enter_namespaces``); deshalb
sind sie ohne root möglich. ``list``, ``demo``, ``summary``, ``report`` und ``agent``
laufen überall.
"""

import sys
from pathlib import Path
from typing import Annotated

import typer

from rootping.lab import report, runner, scenarios, sim, summary
from rootping.lab.check import run_check
from rootping.lab.topology import LabError, check_tools
from rootping.timeutil import utc_now

lab_app = typer.Typer(
    help="Störungslabor: echte Störungen mit netem, nur unter Linux/WSL2 (docs/labor.md).",
    no_args_is_help=True,
)

DEFAULT_OUT = Path.home() / "rootping-lab"
"""Standardordner für die Datenbanken der Laborläufe."""

OutOption = Annotated[
    Path,
    typer.Option("--out", "-o", help="Ordner für die Datenbanken der Läufe."),
]


def _need_linux_namespaces() -> None:
    """Beendet mit Erklärung, wenn das Labor hier nicht laufen kann; sonst ab in die Namespaces."""
    if not sys.platform.startswith("linux"):
        typer.echo(
            "Das Labor braucht Linux (netem gibt es nur dort). Unter Windows in WSL2 "
            "starten, siehe docs/labor.md.",
            err=True,
        )
        raise typer.Exit(code=2)
    if runner.inside_namespaces():
        runner.prepare_mounts()
        return
    missing = check_tools()
    if missing:
        typer.echo(
            f"Es fehlen Programme: {', '.join(missing)} (Pakete util-linux und iproute2).",
            err=True,
        )
        raise typer.Exit(code=2)
    runner.enter_namespaces(sys.argv[1:])


@lab_app.command("list")
def list_scenarios() -> None:
    """Zeigt alle Szenarien mit Störung und erwarteter Ursache."""
    for s in scenarios.SCENARIOS:
        expected = "+".join([s.expected.value, *(layer.value for layer in s.expected_other)])
        typer.echo(f"{s.number:>2}  {s.name:<20} {expected:<15} {'; '.join(s.describe())}")


@lab_app.command()
def check() -> None:
    """Prüft, ob das Labor auf diesem Rechner läuft (Netz, Ping, DNS, netem, Filter)."""
    _need_linux_namespaces()
    steps = run_check(sys.executable)
    for step in steps:
        typer.echo(f"{'OK    ' if step.ok else 'FEHLER'}  {step.name}: {step.detail}")
    if not all(step.ok for step in steps):
        typer.echo("\nNicht alles klappt. Hilfe: docs/labor.md, Abschnitt Fehlersuche.", err=True)
        raise typer.Exit(code=1)
    typer.echo("\nDas Labor ist bereit.")


@lab_app.command()
def run(
    names: Annotated[
        list[str], typer.Argument(help="Szenarien (Name oder Nummer) oder 'all' für alle.")
    ],
    repeat: Annotated[int, typer.Option(min=1, help="Läufe pro Szenario.")] = 1,
    out: OutOption = DEFAULT_OUT,
    before: Annotated[float, typer.Option(min=0, help="Sekunden normal vorher.")] = 120,
    during: Annotated[float, typer.Option(min=1, help="Sekunden Störung.")] = 180,
    after: Annotated[float, typer.Option(min=0, help="Sekunden normal nachher.")] = 120,
    long: Annotated[
        float, typer.Option(min=1, help="Sekunden Störungsphase bei 'normal' (Fehlalarme).")
    ] = 900,
) -> None:
    """Führt Laborläufe aus. Jeder Lauf schreibt in eine eigene Datenbank im Ordner --out."""
    try:
        chosen = scenarios.find(names)
    except KeyError as err:
        typer.echo(f"Unbekanntes Szenario: {err.args[0]}. Liste: rootping lab list", err=True)
        raise typer.Exit(code=2) from err
    _need_linux_namespaces()
    phases = runner.Phases(before_s=before, during_s=during, after_s=after, long_s=long)
    lab = runner.LabRunner(out, phases, on_progress=lambda text: typer.echo(f"   {text}"))
    total = len(chosen) * repeat
    done = 0
    for scenario in chosen:
        for i in range(1, repeat + 1):
            done += 1
            seconds = phases.before_s + phases.during_for(scenario) + phases.after_s
            typer.echo(f"[{done}/{total}] {scenario.name} (Lauf {i}, ~{seconds / 60:.0f} min)")
            try:
                path = lab.run(scenario, i)
            except LabError as err:
                typer.echo(f"FEHLER: {err}", err=True)
                raise typer.Exit(code=1) from err
            result = summary.summarize(path)
            if result is not None:
                typer.echo(f"   {_summary_line(result)}")
    typer.echo(f"Fertig. Datenbanken in {out}. Übersicht: rootping lab summary {out}")


@lab_app.command()
def demo(
    names: Annotated[
        list[str] | None, typer.Argument(help="Szenarien (Name oder Nummer); Standard: alle.")
    ] = None,
    repeat: Annotated[int, typer.Option(min=1, help="Läufe pro Szenario.")] = 1,
    out: Annotated[
        Path, typer.Option("--out", "-o", help="Ordner für die Datenbanken der Läufe.")
    ] = DEFAULT_OUT / "demo",
) -> None:
    """Simuliert die Laborszenarien in Sekunden, auf jedem Rechner (auch Windows ohne WSL).

    Netz und Störungen sind gerechnet, Erkennung und Regel-Diagnose sind echt.
    Jeder Lauf ist eine Datenbank wie im echten Labor; ansehen z. B. mit
    'rootping web' und database = <Datei> in einer Konfiguration.
    """
    try:
        chosen = scenarios.find(names or ["all"])
    except KeyError as err:
        typer.echo(f"Unbekanntes Szenario: {err.args[0]}. Liste: rootping lab list", err=True)
        raise typer.Exit(code=2) from err
    out.mkdir(parents=True, exist_ok=True)
    results = []
    for scenario in chosen:
        for seed in range(1, repeat + 1):
            path = sim.run_demo(scenario, out, runner.Phases(), seed)
            result = summary.summarize(path)
            if result is not None:
                results.append(result)
                typer.echo(f"{scenario.number:>2} {scenario.name:<20} {_summary_line(result)}")
    hits = sum(r.hit for r in results)
    typer.echo(f"\nTreffer der Regeln: {hits} von {len(results)} (Simulation, Ordner {out})")
    typer.echo(f"KI-Agent dazu (kostet Geld): rootping lab agent {out}")
    typer.echo("Echte Störungen mit netem: rootping lab run (Linux/WSL2), siehe docs/labor.md.")


@lab_app.command("report")
def show_report(
    folder: Annotated[Path, typer.Argument(help="Ordner mit Laborläufen.")] = DEFAULT_OUT,
    output: Annotated[
        Path | None,
        typer.Option(
            "--output", "-o", help="Bericht zusätzlich in diese Markdown-Datei schreiben."
        ),
    ] = None,
) -> None:
    """Bericht über alle Läufe eines Ordners: pro Szenario und Konfusionsmatrix (nur lesend)."""
    if not folder.is_dir():
        typer.echo(f"Ordner nicht gefunden: {folder}", err=True)
        raise typer.Exit(code=1)
    text = report.markdown(summary.summarize_folder(folder), utc_now(), str(folder))
    typer.echo(text)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
        typer.echo(f"Gespeichert: {output}")


@lab_app.command("summary")
def show_summary(
    folder: Annotated[Path, typer.Argument(help="Ordner mit Laborläufen.")] = DEFAULT_OUT,
) -> None:
    """Zeigt je Laborlauf, ob Regeln und KI-Agent die erwartete Ursache fanden (nur lesend)."""
    if not folder.is_dir():
        typer.echo(f"Ordner nicht gefunden: {folder}", err=True)
        raise typer.Exit(code=1)
    results = summary.summarize_folder(folder)
    if not results:
        typer.echo(f"Keine Laborläufe in {folder}.")
        return
    for result in results:
        typer.echo(f"{result.path.stem:<45} {_summary_line(result)}")
    _print_totals(results)
    typer.echo("Vorschau; die Auswertung nach docs/auswertung.md folgt in Sprint 6.")


@lab_app.command("agent")
def agent(
    folder: Annotated[Path, typer.Argument(help="Ordner mit Laborläufen.")] = DEFAULT_OUT / "demo",
    provider: Annotated[
        str | None,
        typer.Option(help="Anderer Anbieter als [agent] provider: deepseek, gemini, groq, …"),
    ] = None,
    model: Annotated[
        list[str] | None,
        typer.Option("--model", "-m", help="Modell (mehrfach möglich); Standard: [agent] model."),
    ] = None,
    repeat: Annotated[int, typer.Option(min=1, help="Diagnosen je Störung und Modell.")] = 1,
    budget: Annotated[
        float | None,
        typer.Option(min=0, help="Höchstbetrag in US-Dollar (Standard: [agent] eval_budget_usd)."),
    ] = None,
    config: Annotated[
        Path | None, typer.Option("--config", "-c", help="Konfigurationsdatei (TOML).")
    ] = None,
) -> None:
    """Lässt den KI-Agenten die Laborläufe eines Ordners diagnostizieren.

    Der Agent bekommt nur lesende Werkzeuge und sieht weder Regel-Diagnose noch
    Szenario (ADR-014). Jede Diagnose wird in der Datenbank des Laufs gespeichert;
    schon vorhandene zählen mit, ein abgebrochener Lauf macht beim nächsten Aufruf
    weiter, auch nach einem Tageslimit der Gratis-Stufe. Braucht einen Schlüssel
    des Anbieters (Standard: DeepSeek, kostenpflichtig, etwa 1 bis 2 Cent pro
    Diagnose), siehe docs/agent.md.
    """
    # Erst hier importiert: Die übrigen Laborbefehle brauchen den Agenten nicht.
    from rootping.agent import providers
    from rootping.agent.runs import run_lab_agent
    from rootping.config import ConfigError, load_settings

    if not folder.is_dir():
        typer.echo(f"Ordner nicht gefunden: {folder}", err=True)
        raise typer.Exit(code=1)
    try:
        settings = load_settings(config)
    except ConfigError as err:
        typer.echo(f"Fehler in der Konfiguration:\n{err}", err=True)
        raise typer.Exit(code=2) from err
    try:
        agent = providers.select(settings.agent, provider, model[0] if model else None)
        chosen = providers.create_provider(agent)
    except providers.ProviderError as err:
        typer.echo(str(err), err=True)
        raise typer.Exit(code=1) from err
    settings = settings.model_copy(update={"agent": agent})
    models = model or [agent.resolved_model()]
    typer.echo(f"Anbieter: {agent.preset.label}, Modelle: {', '.join(models)}")
    report = run_lab_agent(
        folder,
        settings,
        chosen,
        models=models,
        repeat=repeat,
        budget_usd=budget,
        on_progress=typer.echo,
    )
    typer.echo(
        f"\nNeu: {report.done} Diagnosen, übersprungen: {report.skipped}, "
        f"Fehler: {len(report.failed)}, Kosten: {report.cost_usd:.3f} $"
        + (" (Budget erreicht)" if report.stopped_by_budget else "")
    )
    typer.echo(f"Vergleich mit den Regeln: rootping lab summary {folder}")
    if report.failed:
        raise typer.Exit(code=1)


def _print_totals(results: list[summary.RunSummary]) -> None:
    """Gesamtzeile: Treffer der Regeln und je Modell des Agenten, Fehlalarme."""
    hits = sum(r.hit for r in results)
    alarms = sum(r.false_alarms for r in results)
    typer.echo(f"\nTreffer der Regeln: {hits} von {len(results)}, Fehlalarme: {alarms}")
    for model, t in summary.agent_totals(results).items():
        line = f"Treffer des Agenten ({model}): {t.hits} von {t.diagnoses} Diagnosen"
        if t.quiet_runs:
            line += f"; Läufe ohne Störung: {t.quiet_hits} von {t.quiet_runs} richtig (wie Regeln)"
        if t.missing:
            line += f"; noch ohne Diagnose: {t.missing} Störungen"
        typer.echo(line)


def _summary_line(result: summary.RunSummary) -> str:
    """Eine Zeile: erwartet, Regeln, Treffer, Erkennungszeit, Fehlalarme, Agent je Modell."""
    expected = result.run.expected_layer.value
    rules = result.rules_layer.value if result.rules_layer else "keine Störung"
    detection = f"{result.detection_s:.0f} s" if result.detection_s is not None else "–"
    mark = "Treffer" if result.hit else "falsch "
    line = (
        f"erwartet {expected:<14} Regeln {rules:<14} {mark}  "
        f"Erkennung {detection:>5}  Fehlalarme {result.false_alarms}"
    )
    for verdict in result.agent:
        layers = ",".join(layer.value for layer in verdict.layers)
        line += f"  KI {layers} ({verdict.hits}/{len(verdict.layers)})"
    return line
