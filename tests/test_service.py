"""Tests für den Zusammenbau des Messdiensts mit Störungserkennung."""

from pathlib import Path

import pytest

from rootping import service
from rootping.analysis.engine import Analyzer
from rootping.config import Settings
from rootping.platform import NetworkContext
from rootping.storage import Storage
from tests.conftest import FakeProbe, FakeSettings


@pytest.fixture
def fake_service(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ersetzt die echten Probes und die Router-Erkennung durch Fälschungen."""
    monkeypatch.setattr(service, "build_probes", lambda settings: [FakeProbe()])
    monkeypatch.setattr(
        "rootping.platform.current_network", lambda: NetworkContext("192.168.1.1", "eth0")
    )


def settings(tmp_path: Path, **sections: object) -> Settings:
    return Settings(database=tmp_path / "s.db", **sections)  # pyright: ignore[reportArgumentType]


def test_round_lag_is_the_slowest_probe() -> None:
    probes = [
        FakeProbe(FakeSettings(interval=10, timeout=2)),
        FakeProbe(FakeSettings(interval=30, timeout=3)),
    ]
    assert service.round_lag_seconds(probes) == 36
    assert service.round_lag_seconds([]) == 0


@pytest.mark.usefixtures("fake_service")
async def test_error_in_analysis_never_stops_measuring(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(self: Analyzer) -> None:
        raise RuntimeError("absichtlicher Fehler in der Auswertung")

    monkeypatch.setattr(Analyzer, "process_new", broken)
    await service.run_service(settings(tmp_path), rounds=3)
    with Storage.open(tmp_path / "s.db") as db:
        assert len(db.recent_measurements(limit=100)) == 6


@pytest.mark.usefixtures("fake_service")
async def test_analysis_can_be_switched_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(Analyzer, "process_new", lambda self: calls.append("x"))
    await service.run_service(settings(tmp_path, incidents={"enabled": False}), rounds=2)
    assert calls == []


@pytest.mark.usefixtures("fake_service")
async def test_analysis_runs_after_every_round(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(Analyzer, "process_new", lambda self: calls.append("x"))
    await service.run_service(settings(tmp_path), rounds=2)
    assert len(calls) == 3  # 2 Runden + einmal beim Beenden (service_stop)
