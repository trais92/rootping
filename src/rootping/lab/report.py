"""Bericht über viele Laborläufe: Tabelle pro Szenario und Konfusionsmatrix der Regeln.

Baut auf der Vorschau pro Lauf auf (``summary.summarize``) und fasst einen
ganzen Ordner zusammen, z. B. alle 14 Szenarien × 3 Läufe. Ausgabe als Markdown,
damit der Bericht direkt in die Doku oder ein README passt.

Bewertet wird hier nur die **Regel-Baseline** nach den Regeln aus
``docs/auswertung.md`` (Hauptschicht, Fehlalarme, Zeit bis zur Erkennung).
Der Vergleich mit dem Agenten kommt in Sprint 6 dazu. Läufe aus der Demo
(``params.mode = "simulation"``) und echte Läufe werden nie gemischt: Ein
Bericht zeigt, welche Art er enthält, und warnt bei einem gemischten Ordner.
"""

import statistics
from collections import Counter
from dataclasses import dataclass
from datetime import datetime

from rootping.analysis.model import Layer
from rootping.lab.scenarios import SCENARIOS
from rootping.lab.summary import RunSummary

LAYERS: tuple[Layer, ...] = (
    Layer.HEIMNETZ,
    Layer.PROVIDER,
    Layer.ZIEL,
    Layer.DNS,
    Layer.KEINE_STOERUNG,
    Layer.UNKLAR,
)
"""Reihenfolge der Schichten in der Konfusionsmatrix."""


@dataclass(frozen=True)
class ScenarioRow:
    """Zusammenfassung aller Läufe eines Szenarios.

    Attributes:
        number: Nummer des Szenarios.
        name: Name des Szenarios.
        expected: Erwartete Hauptschicht (bei kombinierten Szenarien mit ``+``).
        runs: Anzahl Läufe.
        hits: Anzahl Treffer der Regeln.
        answers: Was die Regeln gesagt haben, mit Häufigkeit.
        detection_s: Median der Zeit bis zur Erkennung oder ``None``.
        false_alarms: Fehlalarme über alle Läufe.
    """

    number: int
    name: str
    expected: str
    runs: int
    hits: int
    answers: Counter[Layer]
    detection_s: float | None
    false_alarms: int


def answer(result: RunSummary) -> Layer:
    """Antwort der Regeln für einen Lauf; keine Störung erkannt zählt als ``keine_stoerung``."""
    return result.rules_layer or Layer.KEINE_STOERUNG


def mode(result: RunSummary) -> str:
    """``"simulation"`` für Demo-Läufe, sonst ``"netem"``."""
    return "simulation" if result.run.params.get("mode") == "simulation" else "netem"


def scenario_rows(results: list[RunSummary]) -> list[ScenarioRow]:
    """Fasst die Läufe pro Szenario zusammen, in der Reihenfolge von ``SCENARIOS``.

    Szenarien ohne Lauf fehlen in der Liste.
    """
    rows = []
    for scenario in SCENARIOS:
        runs = [r for r in results if r.run.scenario == scenario.name]
        if not runs:
            continue
        times = [r.detection_s for r in runs if r.detection_s is not None]
        expected = "+".join(
            [scenario.expected.value, *(layer.value for layer in scenario.expected_other)]
        )
        rows.append(
            ScenarioRow(
                number=scenario.number,
                name=scenario.name,
                expected=expected,
                runs=len(runs),
                hits=sum(r.hit for r in runs),
                answers=Counter(answer(r) for r in runs),
                detection_s=statistics.median(times) if times else None,
                false_alarms=sum(r.false_alarms for r in runs),
            )
        )
    return rows


def confusion(results: list[RunSummary]) -> dict[Layer, Counter[Layer]]:
    """Konfusionsmatrix: erwartete Hauptschicht → Antworten der Regeln mit Häufigkeit."""
    matrix: dict[Layer, Counter[Layer]] = {}
    for r in results:
        matrix.setdefault(r.run.expected_layer, Counter())[answer(r)] += 1
    return matrix


def markdown(results: list[RunSummary], created: datetime, source: str) -> str:
    """Erzeugt den Bericht als Markdown.

    Args:
        results: Zusammenfassungen der Läufe (``summary.summarize_folder``).
        created: Zeitpunkt des Berichts (für die Kopfzeile).
        source: Woher die Läufe stammen (Ordner), für die Kopfzeile.

    Returns:
        Der Bericht; leer bis auf einen Hinweis, wenn es keine Läufe gibt.
    """
    if not results:
        return f"# Laborbericht\n\nKeine Laborläufe in `{source}`.\n"
    modes = sorted({mode(r) for r in results})
    versions = sorted({str(r.run.params.get("git") or "unbekannt") for r in results})
    hits = sum(r.hit for r in results)
    alarms = sum(r.false_alarms for r in results)
    lines = [
        "# Laborbericht: Regel-Baseline",
        "",
        f"Erstellt {created.astimezone():%d.%m.%Y %H:%M} aus `{source}` · "
        f"Art: {', '.join(modes)} · Programmstand: {', '.join(versions)}",
        "",
    ]
    if len(modes) > 1:
        lines += [
            "> **Achtung:** Der Ordner enthält simulierte und echte Läufe. "
            "Für die Auswertung zählen nur echte Läufe (`docs/labor.md`).",
            "",
        ]
    lines += [
        f"**Treffer der Regeln: {hits} von {len(results)} Läufen "
        f"({hits / len(results):.0%}), Fehlalarme: {alarms}.**",
        "",
        "Treffer = die Regel-Diagnose der ersten Störung in der Störungsphase nennt die "
        "erwartete Hauptschicht; bei `keine_stoerung` darf keine Störung entstehen "
        "oder die Regeln sagen selbst `keine_stoerung` (`docs/auswertung.md`).",
        "",
        "## Pro Szenario",
        "",
        "| # | Szenario | erwartet | Läufe | Treffer | Regeln sagten "
        "| Erkennung (Median) | Fehlalarme |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in scenario_rows(results):
        said = ", ".join(f"{layer.value} ×{n}" for layer, n in row.answers.most_common())
        detection = f"{row.detection_s:.0f} s" if row.detection_s is not None else "–"
        lines.append(
            f"| {row.number} | `{row.name}` | `{row.expected}` | {row.runs} | "
            f"{row.hits}/{row.runs} | {said} | {detection} | {row.false_alarms} |"
        )
    matrix = confusion(results)
    used = [
        layer for layer in LAYERS if layer in matrix or any(layer in c for c in matrix.values())
    ]
    lines += [
        "",
        "## Konfusionsmatrix",
        "",
        "Zeilen: erwartete Hauptschicht, Spalten: Antwort der Regeln (Anzahl Läufe).",
        "",
        "| erwartet \\ Regeln | " + " | ".join(f"`{layer.value}`" for layer in used) + " |",
        "|---|" + "---|" * len(used),
    ]
    for expected in used:
        if expected not in matrix:
            continue
        cells = []
        for said in used:
            n = matrix[expected][said]
            cells.append(f"**{n}**" if said is expected and n else str(n) if n else "·")
        lines.append(f"| `{expected.value}` | " + " | ".join(cells) + " |")
    lines += [
        "",
        "Fett = richtig. Kombinierte Szenarien zählen mit ihrer Hauptschicht (die unterste "
        "beteiligte Schicht); die Regeln nennen nie mehrere Ursachen (ADR-003).",
        "",
    ]
    return "\n".join(lines)
