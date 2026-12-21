"""Tests für das Netz-Logbuch (``network.log``)."""

from datetime import timedelta
from pathlib import Path

import pytest

from rootping import journal as journal_module
from rootping import service
from rootping.analysis.anomaly import ThresholdsSettings
from rootping.analysis.engine import Notice
from rootping.analysis.model import Diagnosis, EndReason, Incident, Layer, Source
from rootping.config import Settings
from rootping.journal import Journal, JournalSettings
from rootping.platform import NetworkContext
from rootping.probes.base import ProbeResult
from rootping.timeutil import utc_now
from tests.conftest import FakeProbe


def make(tmp_path: Path, **kwargs: object) -> Journal:
    settings = JournalSettings(file=tmp_path / "network.log", **kwargs)  # pyright: ignore[reportArgumentType]
    return Journal(settings, ThresholdsSettings())


def lines(journal: Journal) -> list[str]:
    """Alle Einträge ohne die Kopfzeilen."""
    text = journal.path.read_text(encoding="utf-8")
    return [line for line in text.splitlines() if not line.startswith("#")]


def internet(latency: float, loss: float = 0.0, ok: bool = True) -> ProbeResult:
    return ProbeResult(
        "ping_internet",
        "1.1.1.1",
        utc_now(),
        ok=ok,
        latency_ms=latency,
        loss_pct=loss,
        jitter_ms=2.0,
        max_ms=latency + 5,
    )


def test_default_path_is_in_the_log_folder(isolated_log_dir: Path) -> None:
    assert JournalSettings().path() == isolated_log_dir / "network.log"


def test_new_file_starts_with_an_explanation(tmp_path: Path) -> None:
    j = make(tmp_path)
    j.close()
    head = j.path.read_text(encoding="utf-8").splitlines()[0]
    assert head.startswith("# RootPing")
    # Beim zweiten Öffnen kommt die Erklärung nicht noch einmal.
    make(tmp_path).close()
    text = j.path.read_text(encoding="utf-8")
    assert text.count("# RootPing") == 1


def test_start_lists_place_and_thresholds(tmp_path: Path) -> None:
    j = make(tmp_path)
    j.start("Gerät PC-01")
    j.close()
    first, second = lines(j)
    assert "| DIENST    | - | Messdienst gestartet" in first
    assert "Gerät PC-01" in first
    assert "ping_internet ø>60 max>100 Verlust>0 Jitter>10" in second


def test_good_rounds_only_count_and_bad_rounds_are_written(tmp_path: Path) -> None:
    j = make(tmp_path)
    j.results([internet(15), internet(18)])
    j.results([internet(75, loss=10)])
    [line] = lines(j)
    assert "| AUFFÄLLIG | ping_internet 1.1.1.1 |" in line
    assert "ø 75 ms > 60 ms" in line
    assert "Verlust 10 % > 0 %" in line
    assert "Jitter 2.0 ms" in line  # alle Messwerte, nicht nur die verletzten
    j.close()


def test_status_summarizes_each_stream(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = utc_now()
    monkeypatch.setattr(journal_module, "utc_now", lambda: now)
    j = make(tmp_path, status_minutes=5)
    j.results([internet(10)])
    j.results([internet(20)])
    assert lines(j) == []  # Zeitfenster noch nicht vorbei
    monkeypatch.setattr(journal_module, "utc_now", lambda: now + timedelta(minutes=5))
    j.results([internet(90)])
    status = [line for line in lines(j) if "STATUS" in line]
    assert len(status) == 1
    assert "ping_internet 1.1.1.1 | letzte 5 min 00 s: ø 40 ms, max 95 ms" in status[0]
    assert "1/3 auffällig" in status[0]
    j.close()


def test_status_can_be_switched_off(tmp_path: Path) -> None:
    j = make(tmp_path, status_minutes=0)
    j.results([internet(10)])
    j.stop()
    j.close()
    assert not any("STATUS" in line for line in lines(j))


def test_incident_and_diagnosis_are_written(tmp_path: Path) -> None:
    start = utc_now()
    inc = Incident(7, start, {"rule": "anhaltend", "probe": "ping_gateway", "target": "auto"})
    diagnosis = Diagnosis(
        incident_id=7,
        source=Source.RULES,
        layer=Layer.HEIMNETZ,
        cause="Router antwortet verzögert",
        recommendation="Router neu starten",
        confidence=0.8,
        evidence=[],
        duration_ms=3,
        created_ts=start + timedelta(minutes=1),
    )
    closed = Incident(
        7, start, inc.trigger, end_ts=start + timedelta(seconds=90), end_reason=EndReason.RESOLVED
    )
    j = make(tmp_path)
    j.notice(Notice("opened", inc))
    j.notice(Notice("diagnosed", inc, diagnosis))
    j.notice(Notice("closed", closed))
    j.close()
    text = "\n".join(lines(j))
    assert "| STÖRUNG   | ping_gateway auto | Störung #7 beginnt (anhaltend auffällig)" in text
    assert (
        f"Regel-Diagnose: Ebene {Layer.HEIMNETZ}, Sicherheit 0.80 – Router antwortet verzögert"
        in text
    )
    assert "Störung #7, Empfehlung: Router neu starten" in text
    assert "Störung #7 endet nach 1 min 30 s (wieder unauffällig)" in text


def test_gap_and_network_change(tmp_path: Path) -> None:
    j = make(tmp_path)
    j.event("gap", {"gap_seconds": 600})
    j.event("network_change", {"from": {"gateway": "192.168.1.1", "interface": "eth0"}, "to": None})
    j.event("service_start", None)  # steht schon als DIENST-Zeile drin
    j.close()
    gap, change = lines(j)
    assert "| LÜCKE     | - | keine Messungen für 10 min 00 s" in gap
    assert "Netzwechsel: Router 192.168.1.1 (eth0) → kein Netz" in change


def test_old_files_are_kept_when_the_log_grows(tmp_path: Path) -> None:
    j = make(tmp_path, max_mb=0.001, backups=2)
    for _ in range(50):
        j.results([internet(200)])
    j.close()
    assert (tmp_path / "network.log.1").is_file()
    assert not (tmp_path / "network.log.3").exists()


async def test_service_writes_the_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_log_dir: Path
) -> None:
    monkeypatch.setattr(service, "build_probes", lambda settings: [FakeProbe()])
    monkeypatch.setattr(
        "rootping.platform.current_network",
        lambda: NetworkContext("192.168.1.1", "eth0", host="PC-01"),
    )
    await service.run_service(Settings(database=tmp_path / "s.db"), rounds=2)
    text = (isolated_log_dir / "network.log").read_text(encoding="utf-8")
    assert "Messdienst gestartet" in text
    assert "Gerät PC-01" in text
    assert "Messdienst beendet" in text
    assert "STATUS    | fake a" in text  # Zusammenfassung beim Beenden


async def test_service_without_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_log_dir: Path
) -> None:
    monkeypatch.setattr(service, "build_probes", lambda settings: [FakeProbe()])
    settings = Settings(database=tmp_path / "s.db", journal={"enabled": False})  # pyright: ignore[reportArgumentType]
    await service.run_service(settings, rounds=1)
    assert not (isolated_log_dir / "network.log").exists()
