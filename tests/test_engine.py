"""Tests für den Analyse-Motor: live in die Datenbank und nachträglich in den Speicher."""

from datetime import timedelta
from pathlib import Path

from rootping.analysis.engine import Analyzer, MemorySink, Notice
from rootping.analysis.model import EndReason, Layer, Source
from rootping.config import Settings
from rootping.platform import NetworkContext
from rootping.probes.base import ProbeResult
from rootping.storage import EventType, Storage
from tests.labsim import SCENARIOS, T0, LabSimulator

SETTINGS = Settings()
HOME = NetworkContext("192.168.1.1", "eth0", vpn="NordLynx")


def analyzer(storage: Storage, sink: object, notices: list[Notice] | None = None) -> Analyzer:
    return Analyzer(
        storage,
        sink,  # pyright: ignore[reportArgumentType]
        thresholds=SETTINGS.thresholds,
        incidents=SETTINGS.incidents,
        rules=SETTINGS.rules,
        round_lag_seconds=14,
        on_notice=notices.append if notices is not None else None,
    )


def save(storage: Storage, context_id: int, t: float, loss: float, target: str = "1.1.1.1") -> None:
    ts = T0 + timedelta(seconds=t)
    ok = loss < 100
    storage.save_measurements(
        [
            ProbeResult(
                "ping_internet",
                target,
                ts,
                ok,
                15.0 if ok else None,
                loss,
                1.0 if ok else None,
                17.0 if ok else None,
                None if ok else "no_reply",
            )
        ],
        context_id,
    )


def outage(storage: Storage, *, until: float = 400) -> int:
    """Speichert: 60 s gut, 60 s Ausfall beider Ziele, dann gut bis ``until``."""
    ctx = storage.context_id_for(HOME, T0)
    storage.add_event(EventType.SERVICE_START, T0, None)
    for t in range(0, int(until), 10):
        loss = 100.0 if 60 <= t < 120 else 0.0
        save(storage, ctx, t, loss, "1.1.1.1")
        save(storage, ctx, t, loss, "9.9.9.9")
    return ctx


def test_live_mode_stores_incident_and_rule_diagnosis(storage: Storage) -> None:
    notices: list[Notice] = []
    engine = analyzer(storage, storage, notices)
    engine.resume()
    ctx = outage(storage)
    engine.process_new()

    [inc] = storage.incidents()
    assert inc.start_ts == T0 + timedelta(seconds=60)
    assert inc.end_reason is EndReason.RESOLVED
    assert inc.end_ts == T0 + timedelta(seconds=120)
    assert inc.context_id == ctx
    [diag] = storage.diagnoses(inc.id)
    assert diag.source is Source.RULES
    assert diag.layer is Layer.PROVIDER
    assert "VPN (NordLynx)" in diag.cause  # Kontext mit VPN aus der Datenbank
    assert diag.evidence
    assert diag.duration_ms >= 0
    assert sorted(n.kind for n in notices) == ["closed", "diagnosed", "opened"]


def test_processing_twice_does_not_duplicate(storage: Storage) -> None:
    engine = analyzer(storage, storage)
    engine.resume()
    outage(storage)
    engine.process_new()
    engine.process_new()
    assert len(storage.incidents()) == 1
    assert len(storage.diagnoses(1)) == 1


def test_live_round_by_round_equals_replay(tmp_path: Path) -> None:
    # Live (nach jeder gespeicherten Runde) und nachträglich (alles auf einmal)
    # ergeben dieselben Störungen und Diagnosen.
    scenario = next(s for s in SCENARIOS if s.name == "aussetzer")
    with Storage.open(tmp_path / "x.db") as storage:
        live = analyzer(storage, storage)
        live.resume()
        LabSimulator(scenario, 1).run(storage, on_saved=live.process_new)
        replay = MemorySink()
        engine = analyzer(storage, replay)
        engine.start_at(None)
        engine.process_new()
        engine.finish()
        stored = storage.incidents()[::-1]
        stored_layers = [d.layer for inc in stored for d in storage.diagnoses(inc.id)]
    assert stored, "live wurde keine Störung erkannt"
    assert [(i.start_ts, i.end_ts, i.end_reason) for i in stored] == [
        (i.start_ts, i.end_ts, i.end_reason) for i in replay.incidents.values()
    ]
    assert stored_layers == [d.layer for d in replay.diagnoses]


def test_resume_closes_dangling_incident_and_diagnoses_it(storage: Storage) -> None:
    ctx = outage(storage, until=130)  # Ausfall, dann Abbruch ohne Ende der Störung
    first = analyzer(storage, storage)
    first.start_at(None)
    first.process_new()  # beginnt die Störung, Diagnose wartet noch
    [inc] = storage.open_incidents()
    assert storage.diagnoses(inc.id) == []

    restarted = analyzer(storage, storage)
    restarted.resume()
    [closed] = storage.incidents()
    assert closed.end_reason is EndReason.SERVICE_STOP
    assert closed.end_ts == T0 + timedelta(seconds=120)  # letzte Messung
    assert [d.layer for d in storage.diagnoses(closed.id)] == [Layer.PROVIDER]
    assert closed.context_id == ctx


def test_resume_reads_only_new_rows(storage: Storage) -> None:
    outage(storage)  # alte Daten
    engine = analyzer(storage, storage)
    engine.resume()
    engine.process_new()
    assert storage.incidents() == []  # alte Daten nur mit „rootping analyze“


def test_replay_writes_nothing(tmp_path: Path) -> None:
    path = tmp_path / "x.db"
    with Storage.open(path) as storage:
        outage(storage)
    with Storage.open(path, read_only=True) as read_only:
        sink = MemorySink()
        engine = analyzer(read_only, sink)
        engine.start_at(None)
        engine.process_new()
        engine.finish()
        assert len(sink.incidents) == 1
        assert read_only.incidents() == []
    stats = engine.stats[("ping_internet", "1.1.1.1")]
    assert stats.rounds == 40
    assert stats.anomalous == 6
    assert stats.metrics["error:no_reply"] == 6


def test_start_at_skips_older_rows(storage: Storage) -> None:
    outage(storage)
    sink = MemorySink()
    engine = analyzer(storage, sink)
    engine.start_at(T0 + timedelta(seconds=200))
    engine.process_new()
    assert sink.incidents == {}
    assert engine.stats[("ping_internet", "1.1.1.1")].rounds == 20


def test_service_stop_event_closes_open_incident(storage: Storage) -> None:
    ctx = outage(storage, until=130)
    storage.add_event(EventType.SERVICE_STOP, T0 + timedelta(seconds=135), ctx)
    sink = MemorySink()
    engine = analyzer(storage, sink)
    engine.start_at(None)
    engine.process_new()
    [inc] = sink.incidents.values()
    assert inc.end_reason is EndReason.SERVICE_STOP
    assert len(sink.diagnoses) == 1  # beendet → sofort diagnostiziert


def test_diagnosis_waits_for_the_full_window(storage: Storage) -> None:
    ctx = storage.context_id_for(HOME, T0)
    engine = analyzer(storage, storage)
    engine.resume()
    for t in range(0, 100, 10):  # Ausfall ab 60 s, erkannt bei 80 s
        save(storage, ctx, t, 100.0 if t >= 60 else 0.0)
    engine.process_new()
    [inc] = storage.incidents()
    assert storage.diagnoses(inc.id) == []  # Fenster endet bei 80 + 60 s, plus 14 s
    for t in range(100, 160, 10):
        save(storage, ctx, t, 100.0)
    engine.process_new()
    assert storage.diagnoses(inc.id) == []
    save(storage, ctx, 160, 100.0)
    engine.process_new()
    assert len(storage.diagnoses(inc.id)) == 1


def test_memory_sink_numbers_from_one() -> None:
    sink = MemorySink()
    first = sink.open_incident(T0, {}, None)
    sink.close_incident(first, T0, EndReason.GAP)
    assert first == 1
    assert sink.incidents[1].end_reason is EndReason.GAP
