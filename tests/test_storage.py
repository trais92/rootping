"""Tests für die Speicherung: Migrationen, Schreiben, Lesen, Schutzmechanismen."""

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from rootping.analysis.model import Diagnosis, EndReason, Layer, Source
from rootping.platform import NetworkContext
from rootping.probes.base import ProbeResult
from rootping.storage import EventType, MigrationError, Storage
from rootping.storage.database import load_migrations

TS = datetime(2026, 11, 27, 10, 0, 0, 123000, tzinfo=UTC)


def result(**overrides: object) -> ProbeResult:
    values: dict[str, object] = {
        "probe": "ping_internet",
        "target": "1.1.1.1",
        "ts": TS,
        "ok": True,
        "latency_ms": 12.5,
        "loss_pct": 10.0,
        "jitter_ms": 1.5,
        "max_ms": 20.0,
        "error": None,
    }
    values.update(overrides)
    return ProbeResult(**values)  # pyright: ignore[reportArgumentType]


def test_new_database_is_migrated(storage: Storage) -> None:
    assert storage.schema_version() == len(load_migrations()) >= 1


def test_reopening_does_not_migrate_twice(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite"
    Storage.open(path).close()
    with Storage.open(path) as again:
        assert again.schema_version() == len(load_migrations())


def test_wal_mode_is_active(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite"
    Storage.open(path).close()
    with sqlite3.connect(path) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()


def test_save_and_read_measurement(storage: Storage) -> None:
    ctx = storage.context_id_for(NetworkContext("192.168.1.1", "eth0"), TS)
    storage.save_measurements([result()], ctx)
    [row] = storage.recent_measurements()
    assert row["ts"] == "2026-11-27T10:00:00.123Z"
    assert row["ok"] == 1
    assert row["latency_ms"] == 12.5
    assert row["context_id"] == ctx


def test_measurement_without_network_has_no_context(storage: Storage) -> None:
    storage.save_measurements([result(ok=False, error="no_gateway", target="auto")], None)
    assert storage.recent_measurements()[0]["context_id"] is None


def test_known_network_reuses_context(storage: Storage) -> None:
    home = NetworkContext("192.168.1.1", "eth0")
    first = storage.context_id_for(home, TS)
    other = storage.context_id_for(NetworkContext("10.8.0.1", "tun0"), TS)
    assert storage.context_id_for(home, TS) == first != other


def test_strict_table_rejects_wrong_type(storage: Storage) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        storage.save_measurements([result(latency_ms="schnell")], None)


def test_loss_outside_range_is_rejected(storage: Storage) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        storage.save_measurements([result(loss_pct=120.0)], None)


def test_failed_insert_leaves_nothing_behind(storage: Storage) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        storage.save_measurements([result(), result(loss_pct=-1.0)], None)
    assert storage.recent_measurements() == []


def test_events_store_details_as_json(storage: Storage) -> None:
    storage.add_event(EventType.GAP, TS, None, {"gap_seconds": 3600})
    [event] = storage.events()
    assert event["type"] == "gap"
    assert event["details"] == {"gap_seconds": 3600}


def test_naive_timestamp_is_rejected(storage: Storage) -> None:
    with pytest.raises(ValueError, match="ohne Zeitzone"):
        storage.save_measurements([result(ts=datetime(2026, 1, 1))], None)  # noqa: DTZ001


def test_read_only_cannot_write(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite"
    Storage.open(path).close()
    with Storage.open(path, read_only=True) as ro:
        assert ro.recent_measurements() == []
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            ro.save_measurements([result()], None)


def test_read_does_not_block_later_write_after_foreign_commit(tmp_path: Path) -> None:
    """Lesen, dann schreibt eine andere Verbindung, dann selbst schreiben: kein „locked“."""
    path = tmp_path / "db.sqlite"
    with Storage.open(path) as first, Storage.open(path) as second:
        assert first.recent_measurements() == []
        second.save_measurements([result(target="8.8.8.8")], None)
        first.save_measurements([result()], None)
        # Auch in der Gegenrichtung (Messdienst liest nach jeder Runde).
        assert second.measurement_count() == 2
        first.save_measurements([result()], None)
        second.add_event(EventType.GAP, TS, None)
        assert first.measurement_count() == 3


def test_database_from_newer_version_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "db.sqlite"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 999")
    conn.close()
    with pytest.raises(MigrationError, match="999"):
        Storage.open(path)


def test_migration_files_are_numbered_without_gaps() -> None:
    numbers = [number for number, _ in load_migrations()]
    assert numbers == list(range(1, len(numbers) + 1))


# --- Sprint 2: Störungen und Diagnosen ------------------------------------------


def make_diagnosis(incident_id: int) -> Diagnosis:
    return Diagnosis(
        incident_id=incident_id,
        source=Source.RULES,
        layer=Layer.PROVIDER,
        cause="Alle Internet-Ziele gestört",
        recommendation="Provider prüfen",
        confidence=0.5,
        evidence=[{"measurement_id": None, "note": "Verlust 30 % – ü"}],
        duration_ms=3,
        created_ts=TS,
    )


def test_incident_roundtrip(storage: Storage) -> None:
    ctx = storage.context_id_for(NetworkContext("192.168.1.1", "eth0"), TS)
    incident_id = storage.open_incident(TS, {"probe": "ping_internet", "rule": "anhaltend"}, ctx)
    [open_one] = storage.open_incidents()
    assert open_one.id == incident_id
    assert open_one.end_ts is None
    assert open_one.end_reason is None
    assert open_one.trigger == {"probe": "ping_internet", "rule": "anhaltend"}

    end = TS + timedelta(minutes=3)
    storage.close_incident(incident_id, end, EndReason.RESOLVED)
    storage.close_incident(incident_id, end + timedelta(hours=1), EndReason.GAP)  # schon zu
    [closed] = storage.incidents()
    assert storage.open_incidents() == []
    assert (closed.end_ts, closed.end_reason) == (end, EndReason.RESOLVED)


def test_end_ts_and_end_reason_only_together(storage: Storage) -> None:
    incident_id = storage.open_incident(TS, {}, None)
    with pytest.raises(sqlite3.IntegrityError):
        storage._conn.execute(
            "UPDATE incidents SET end_ts = '2026-01-01' WHERE id = ?", (incident_id,)
        )


def test_diagnosis_roundtrip_keeps_umlauts_and_lists(storage: Storage) -> None:
    incident_id = storage.open_incident(TS, {}, None)
    assert storage.incidents_without_diagnosis(Source.RULES)[0].id == incident_id
    storage.add_diagnosis(make_diagnosis(incident_id))
    [d] = storage.diagnoses(incident_id)
    assert d.id is not None
    assert d.layer is Layer.PROVIDER
    assert d.other_layers == []
    assert d.evidence == [{"measurement_id": None, "note": "Verlust 30 % – ü"}]
    assert d.model is None
    assert d.cost_usd is None
    assert storage.incidents_without_diagnosis(Source.RULES) == []
    assert len(storage.incidents_without_diagnosis(Source.AGENT)) == 1


def test_diagnosis_needs_an_existing_incident(storage: Storage) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        storage.add_diagnosis(make_diagnosis(999))


def test_reading_measurements_for_analysis(storage: Storage) -> None:
    rows = [result(ts=TS + timedelta(seconds=s), target=t) for s in (0, 10, 20) for t in ("a", "b")]
    storage.save_measurements(rows, None)
    assert storage.last_ids() == (6, 0)
    after = storage.measurements_after(2, limit=3)
    assert [m.id for m in after] == [3, 4, 5]
    assert after[0].ts == TS + timedelta(seconds=10)
    assert after[0].ok is True
    assert after[0].loss_pct == 10.0
    window = storage.measurements_between(TS + timedelta(seconds=10), TS + timedelta(seconds=20))
    assert len(window) == 4
    assert storage.first_id_since(TS + timedelta(seconds=15)) == 4
    assert storage.first_id_since(TS + timedelta(hours=1)) == 6  # nichts mehr: ans Ende
    assert storage.latest_measurement_ts() == TS + timedelta(seconds=20)


def test_reading_events_for_analysis(storage: Storage) -> None:
    storage.add_event(EventType.SERVICE_START, TS, None)
    storage.add_event(EventType.GAP, TS + timedelta(minutes=5), None)
    assert [e.type for e in storage.events_after(0)] == ["service_start", "gap"]
    assert [e.type for e in storage.events_after(1)] == ["gap"]
    assert storage.event_id_before(TS + timedelta(minutes=1)) == 1


def test_context_lookup(storage: Storage) -> None:
    ctx = storage.context_id_for(NetworkContext("192.168.1.1", "Ethernet 2", "wg0"), TS)
    assert storage.context(ctx) == NetworkContext("192.168.1.1", "Ethernet 2", "wg0")
    assert storage.context(None) is None
    assert storage.context(999) is None


def test_old_database_is_migrated_and_keeps_its_measurements(tmp_path: Path) -> None:
    # Bestehende Installation: Datenbank aus Sprint 1 (Schema 1) mit echten Messungen.
    path = tmp_path / "alt.db"
    conn = sqlite3.connect(path)
    conn.executescript(load_migrations()[0][1] + "\nPRAGMA user_version = 1;")
    conn.execute(
        "INSERT INTO measurements (ts, probe, target, ok, latency_ms) "
        "VALUES ('2026-11-28T10:00:00.000Z', 'ping_internet', '1.1.1.1', 1, 20.0)"
    )
    conn.commit()
    conn.close()
    with Storage.open(path, read_only=True) as old:
        assert not old.has_incident_tables()  # nur lesend: keine Migration
    with Storage.open(path) as migrated:
        assert migrated.has_incident_tables()
        assert migrated.recent_measurements()[0]["latency_ms"] == 20.0


def test_context_keeps_host_and_local_ip(storage: Storage) -> None:
    laptop = NetworkContext("192.168.1.1", "WLAN", host="LAPTOP", local_ip="192.168.1.50")
    pc = NetworkContext("192.168.1.1", "WLAN", host="PC", local_ip="192.168.1.20")
    a = storage.context_id_for(laptop, TS)
    b = storage.context_id_for(pc, TS)
    assert a != b  # gleiches Netz, anderes Gerät = anderer Kontext
    assert storage.context_id_for(laptop, TS + timedelta(hours=1)) == a
    assert storage.context(a) == laptop


def test_device_migration_keeps_context_ids_and_references(tmp_path: Path) -> None:
    # Datenbank mit Schema 2 (Sprint 2) mit Kontext, Messung, Ereignis und Störung,
    # die alle auf network_contexts verweisen. Migration 003 baut die Tabelle neu.
    path = tmp_path / "schema2.db"
    conn = sqlite3.connect(path)
    for number, sql in load_migrations()[:2]:
        conn.executescript(f"{sql}\nPRAGMA user_version = {number};")
    conn.execute(
        "INSERT INTO network_contexts (id, gateway, interface, vpn, first_seen) "
        "VALUES (7, '192.168.1.1', 'Ethernet', '', '2026-11-28T10:00:00.000Z')"
    )
    conn.execute(
        "INSERT INTO measurements (ts, probe, target, ok, latency_ms, context_id) "
        "VALUES ('2026-11-28T10:00:00.000Z', 'ping_internet', '1.1.1.1', 1, 20.0, 7)"
    )
    conn.commit()
    conn.close()
    with Storage.open(path) as migrated:
        assert migrated.schema_version() == len(load_migrations())
        assert migrated.recent_measurements()[0]["context_id"] == 7
        assert migrated.context(7) == NetworkContext("192.168.1.1", "Ethernet")
        # Fremdschlüssel gelten nach der Migration wieder.
        with pytest.raises(sqlite3.IntegrityError):
            migrated.save_measurements([result()], 999)
