"""Die 10 Laborszenarien aus ``docs/diagnose.md`` als Simulation: Erkennung + Regel-Diagnose.

Vorgeschmack auf Labor und Auswertung (Sprint 4 und 6): Jedes Szenario läuft mit
drei Zufalls-Startwerten durch die echte Kette (Speicherung → Analyse-Motor →
Detektor → Regeln). Erwartet wird die Hauptursache aus der Tabelle in
``docs/diagnose.md``. Ausnahme: Szenario 9 („kombiniert“) hat zwei Ursachen,
die Regeln nennen nur eine (gewollte Schwäche, ADR-003).
"""

from pathlib import Path

import pytest

from rootping.analysis.engine import MemorySink
from rootping.analysis.model import Layer
from rootping.config import Settings
from rootping.service import build_analyzer, build_probes
from rootping.storage import Storage
from tests.labsim import SCENARIOS, LabSimulator, Scenario

SEEDS = (1, 2, 3)


def simulate(tmp_path: Path, scenario: Scenario, seed: int) -> MemorySink:
    """Simuliert einen Lauf und spielt ihn mit den Standardeinstellungen nach."""
    settings = Settings()
    with Storage.open(tmp_path / f"{scenario.name}-{seed}.db") as storage:
        during = 900 if scenario.expected is Layer.KEINE_STOERUNG else 180
        LabSimulator(scenario, seed).run(storage, during_s=during)
        sink = MemorySink()
        analyzer = build_analyzer(settings, storage, sink, build_probes(settings))
        analyzer.start_at(None)
        analyzer.process_new()
        analyzer.finish()
    return sink


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize(
    "scenario", [s for s in SCENARIOS if s.name != "kombiniert"], ids=lambda s: s.name
)
def test_scenario_is_detected_and_diagnosed(tmp_path: Path, scenario: Scenario, seed: int) -> None:
    sink = simulate(tmp_path, scenario, seed)
    if scenario.expected is Layer.KEINE_STOERUNG:
        assert sink.incidents == {}, "Szenario normal: kein Fehlalarm in 15 Minuten"
        return
    assert sink.incidents, "Störung wurde nicht erkannt"
    first = next(d for d in sink.diagnoses if d.incident_id == 1)
    assert first.layer is scenario.expected, first.cause


@pytest.mark.parametrize("seed", SEEDS)
def test_combined_scenario_rules_find_only_one_cause(tmp_path: Path, seed: int) -> None:
    scenario = next(s for s in SCENARIOS if s.name == "kombiniert")
    sink = simulate(tmp_path, scenario, seed)
    first = next(d for d in sink.diagnoses if d.incident_id == 1)
    # Provider-Verlust (2 %) und langsamer DNS: Die Regeln nennen höchstens eine der
    # beiden. Bei 20 Startwerten: 12 × dns, 5 × provider, 3 × ziel (docs/erkennung.md).
    assert first.layer in {Layer.PROVIDER, Layer.DNS, Layer.ZIEL}
    assert first.other_layers == []


def test_simulation_is_reproducible(tmp_path: Path) -> None:
    scenario = next(s for s in SCENARIOS if s.name == "provider_verlust")
    a = simulate(tmp_path / "a", scenario, 7)
    b = simulate(tmp_path / "b", scenario, 7)
    assert [d.cause for d in a.diagnoses] == [d.cause for d in b.diagnoses]
